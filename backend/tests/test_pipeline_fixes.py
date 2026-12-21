"""管线修复回归测试：长素材分块提取事实、大纲字数缩放与自动重写、
质量修订阶段（含事实保护）、重启中断任务同步收尾 run。

对应问题：长素材只喂前 27% 导致只覆盖前几位作者、大纲字数偏差不收敛、
quality_review 只给建议不落地、任务重试耗尽后 run 永久停在 RUNNING。
"""

from __future__ import annotations

import json
import re

from mediaflow.pipeline.stages import _merge_chunk_facts, _split_material_chunks
from mediaflow.pipeline.validators import validate_outline
from tests.test_pipeline import _wait_run_status

# ---------------------------------------------------------------------------
# 单元测试：分块与合并
# ---------------------------------------------------------------------------


def test_split_material_chunks_prefers_block_boundaries():
    blocks = [f"## 段落{i}\n\n" + ("内容" * 30) for i in range(6)]
    text = "\n\n".join(blocks)
    chunks, truncated = _split_material_chunks(text, chunk_chars=200, max_chunks=10)
    assert truncated is False
    assert len(chunks) > 1
    # 每个块不超过预算（允许边界开销）
    assert all(len(chunk) <= 210 for chunk in chunks)
    # 所有内容都被保留
    assert all(f"段落{i}" in "\n\n".join(chunks) for i in range(6))


def test_split_material_chunks_truncates_when_too_many_chunks():
    text = "\n\n".join(f"## 段落{i}\n\n" + ("内容" * 40) for i in range(20))
    chunks, truncated = _split_material_chunks(text, chunk_chars=200, max_chunks=3)
    assert truncated is True
    assert len(chunks) == 3
    assert "段落0" in chunks[0]
    assert "段落19" not in "\n\n".join(chunks)


def test_split_material_chunks_short_text_single_chunk():
    chunks, truncated = _split_material_chunks("短素材", chunk_chars=1000)
    assert chunks == ["短素材"]
    assert truncated is False


def test_merge_chunk_facts_round_robin_dedupe_and_renumber():
    merged = _merge_chunk_facts(
        [
            [{"fact_text": "A 事实"}, {"fact_text": "B 事实"}, {"fact_text": "C 事实"}],
            [{"fact_text": "a  事实"}, {"fact_text": "D 事实"}],
        ]
    )
    texts = [item["fact_text"] for item in merged]
    # 轮询交错：A（第 2 块的 a 事实重复被去重）→ B → D → C
    assert texts == ["A 事实", "B 事实", "D 事实", "C 事实"]
    assert [item["fact_id"] for item in merged] == [f"fact-{i}" for i in range(1, 5)]


def test_merge_chunk_facts_respects_limit():
    merged = _merge_chunk_facts(
        [[{"fact_text": f"事实{i}"} for i in range(10)]], limit=4
    )
    assert len(merged) == 4


# ---------------------------------------------------------------------------
# 单元测试：大纲字数缩放
# ---------------------------------------------------------------------------


def test_validate_outline_scales_estimated_length_on_large_drift():
    data = {
        "sections": [
            {"section_id": f"s{i}", "title": f"章节{i}", "estimated_length": 700}
            for i in range(1, 5)
        ]
    }
    outline = validate_outline(data, target_words=800)
    total = sum(s["estimated_length"] for s in outline["sections"])
    # 3000 → 800 偏差 3.75 倍，按比例缩放到目标附近
    assert abs(total - 800) <= 100
    assert all(s["estimated_length"] >= 80 for s in outline["sections"])
    assert "已按比例缩放" in outline["drift_warning"]


def test_validate_outline_keeps_length_when_within_range():
    data = {
        "sections": [
            {"section_id": f"s{i}", "title": f"章节{i}", "estimated_length": 500}
            for i in range(1, 5)
        ]
    }
    outline = validate_outline(data, target_words=2000)
    assert outline["estimated_total"] == 2000
    assert [s["estimated_length"] for s in outline["sections"]] == [500, 500, 500, 500]
    assert outline["drift_warning"] == ""


# ---------------------------------------------------------------------------
# 集成测试：长素材分块提取事实覆盖全文
# ---------------------------------------------------------------------------


async def test_long_material_fact_extraction_is_chunked_and_covers_tail(
    client, scripted_provider
):
    paragraphs = [
        f"## 作者{i:02d}\n\nMARKER-{i:02d} 认为：性能提升 {i}% ，"
        + (f"这是第 {i} 段详细说明文字。") * 22
        for i in range(1, 61)
    ]
    material = "\n\n".join(paragraphs)
    assert len(material) > 14000

    def fact_hook(prompt: str) -> str:
        markers = list(dict.fromkeys(re.findall(r"MARKER-\d+", prompt)))
        return json.dumps(
            {
                "facts": [
                    {
                        "fact": f"{m} 观点成立",
                        "fact_type": "claim",
                        "evidence": {
                            "evidence_type": "MANUAL_INPUT",
                            "source_excerpt": m,
                        },
                    }
                    for m in markers
                ],
                "commands": [],
                "code_snippets": [],
                "numbers": [],
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["fact_extraction"] = fact_hook
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={"mode": "creative", "manual_text": material, "target_words": 1200},
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    prompts = scripted_provider.prompts["fact_extraction"]
    assert len(prompts) > 1
    assert run["stage_outputs"]["fact_extraction"]["chunks"] == len(prompts)
    # 分块标记出现在 prompt 中，且末尾作者被覆盖（修复前只看前 27% 素材）
    assert "第 1/" in prompts[0] and f"第 {len(prompts)}/{len(prompts)} 段" in prompts[-1]
    assert "MARKER-60" in prompts[-1]
    facts_text = json.dumps(
        run["stage_outputs"]["fact_extraction"]["facts"], ensure_ascii=False
    )
    assert "MARKER-01" in facts_text
    assert "MARKER-60" in facts_text


# ---------------------------------------------------------------------------
# 集成测试：大纲审查未通过时自动重写
# ---------------------------------------------------------------------------


async def test_outline_review_auto_rewrites_outline_when_rejected(
    client, scripted_provider
):
    outline_prompts: list[str] = []

    def outline_hook(prompt: str) -> str:
        outline_prompts.append(prompt)
        return scripted_provider._canned("outline", prompt)

    scripted_provider.hooks["outline"] = outline_hook
    scripted_provider.hooks["outline_review"] = lambda prompt: json.dumps(
        {"ok": False, "issues": ["章节主题重复"], "revised_outline": None},
        ensure_ascii=False,
    )
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 2000,
        },
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    review = run["stage_outputs"]["outline_review"]
    assert review["ok"] is False
    assert review["revised"] is True
    assert review["auto_revised"] is True
    # 自动重写走 outline 模板，且 prompt 注入审查问题
    assert len(outline_prompts) == 2
    assert "章节主题重复" in outline_prompts[1]
    assert any("已按审查意见自动重写大纲" in w for w in run["stage_outputs"].get("_warnings") or [])


# ---------------------------------------------------------------------------
# 集成测试：质量修订阶段
# ---------------------------------------------------------------------------


def _install_revise_hooks(scripted_provider, revise_fn) -> None:
    scripted_provider.hooks["quality_review"] = lambda prompt: json.dumps(
        {"score": 6.5, "issues": ["重复表达较多"], "suggestions": ["精简重复表述"]},
        ensure_ascii=False,
    )
    scripted_provider.hooks["quality_revise"] = revise_fn


async def test_quality_revise_applies_revision(client, scripted_provider):
    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        revised = content + "\n\n本节表达已精简。"
        return json.dumps(
            {
                "summary": "精简重复表达",
                "revised_content": revised,
                "applied_issue_ids": ["qr-1"],
                "changes": [],
            },
            ensure_ascii=False,
        )

    _install_revise_hooks(scripted_provider, revise_hook)
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 2000,
        },
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    revise = run["stage_outputs"]["quality_revise"]
    assert revise["skipped"] is False
    assert revise["applied_issue_ids"] == ["qr-1"]
    assert "本节表达已精简" in revise["content"]
    # 去 AI 味基于修订后的正文继续
    assert "本节表达已精简" in run["stage_outputs"]["deai"]["content"]


async def test_quality_revise_keeps_original_when_fact_guard_fails(
    client, scripted_provider
):
    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        # 修订稿把数字 42% 改没了 → 事实保护必须拦截
        revised = content.replace("42%", "四十") + "\n\n本节表达已精简。"
        return json.dumps(
            {
                "summary": "改写数字",
                "revised_content": revised,
                "applied_issue_ids": ["qr-1"],
                "changes": [],
            },
            ensure_ascii=False,
        )

    _install_revise_hooks(scripted_provider, revise_hook)
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 2000,
        },
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    revise = run["stage_outputs"]["quality_revise"]
    # 事实保护不再整篇跳过：只回退改了数字的问题段落块，保留同一轮其它合格修订。
    assert revise["skipped"] is False
    assert revise.get("fact_guard_repairs"), "应记录段落级事实回退"
    assert "42%" in revise["content"]
    assert "四十" not in revise["content"]
    assert "本节表达已精简" in revise["content"]
    assert any("事实保护" in w for w in run["stage_outputs"].get("_warnings") or [])


async def test_quality_revise_skips_when_no_issues(client, scripted_provider):
    def clean_writing(prompt: str) -> str:
        title = (re.search(r"正在写：第 \d+/\d+ 章 —— (.+)", prompt) or [None, "章节"])[1].strip()
        if "认识这个工具" in title:
            return (
                "### 认识这个工具\n\n"
                "本章提出 42% 顺序写提升的可信度问题。源码中 `benchmark_data.py` 的记录显示，"
                "单次演示无法覆盖随机写场景，因此需要先核对测量口径。"
            )
        if "核心设计" in title:
            return (
                "### 核心设计\n\n"
                "WAL 模式下，`sqlite3` 先把日志写入 `wal` 文件再合并，因此事务提交路径更短。"
                "代价是随机写与大事务检查点开销。"
            )
        if "上手实践" in title:
            return (
                "### 上手实践\n\n"
                "验证时运行 `pip install demo` 并用 `wrk` 测试 1000 次写入。"
                "根据测试结果，如果随机写延迟超过 5ms，应谨慎采用。"
            )
        return (
            "### 适合谁用\n\n"
            "后端开发者可以先核对 `write_pattern` 与 42% 数据的适用条件。"
            "我的判断是：单机低并发场景可先试用，高随机写场景应观望。"
        )

    scripted_provider.hooks["writing"] = clean_writing
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 2000,
        },
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")
    revise = run["stage_outputs"]["quality_revise"]
    assert revise["skipped"] is True
    assert revise["reason"] == "no_issues"
    assert "quality_revise" not in scripted_provider.prompts


# ---------------------------------------------------------------------------
# 集成测试：重启恢复把重试耗尽的 run / stage 同步收尾
# ---------------------------------------------------------------------------


async def test_recover_running_marks_pipeline_run_failed_when_attempts_exhausted(app):
    from mediaflow.db.base import utcnow
    from mediaflow.models.pipeline import (
        RUN_FAILED,
        RUN_RUNNING,
        STAGE_FAILED,
        STAGE_RUNNING,
        GenerationRun,
        StageRun,
    )
    from mediaflow.models.task import TaskRecord
    from mediaflow.repositories.tasks import SqlAlchemyTaskRepository

    async with app.state.container.session_factory() as session:
        run = GenerationRun(mode="creative", status=RUN_RUNNING, current_stage="deai")
        session.add(run)
        await session.flush()
        stage = StageRun(
            run_id=run.id, stage_key="deai", status=STAGE_RUNNING, template_key="deai"
        )
        session.add(stage)
        task = TaskRecord(
            type="pipeline_generate",
            payload={"run_id": run.id},
            status="RUNNING",
            attempts=3,
            max_attempts=3,
        )
        session.add(task)
        await session.commit()
        run_id, task_id = run.id, task.id

    async with app.state.container.session_factory() as session:
        recovered = await SqlAlchemyTaskRepository(session).recover_running(utcnow())
        assert recovered >= 1

    async with app.state.container.session_factory() as session:
        task_row = await session.get(TaskRecord, task_id)
        assert task_row is not None and task_row.status == "FAILED"
        run_row = await session.get(GenerationRun, run_id)
        assert run_row is not None
        assert run_row.status == RUN_FAILED
        assert "重试次数已用尽" in (run_row.error_message or "")
        stage_rows = (
            await session.execute(
                StageRun.__table__.select().where(StageRun.run_id == run_id)
            )
        ).all()
        assert stage_rows and all(row.status == STAGE_FAILED for row in stage_rows)
        assert all(row.error_code == "interrupted" for row in stage_rows)
