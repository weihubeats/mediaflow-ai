"""Prompt 03 管线可靠性测试：故障注入、重试语义、Token/费用统计与上下文管理。

覆盖：
- Provider 超时 / 空内容 / 非法 JSON 的错误分类与失败尝试记账；
- 阶段执行中取消（asyncio.CancelledError）与恢复；
- 服务重启（任务 RUNNING 残留 + StageRun RUNNING 残留）恢复且不重复已完成阶段；
- 章节写作中途失败保留已完成章节、恢复只补写缺失章节；
- 文章落库后崩溃重跑不重复创建文章/版本；
- 大纲修改后恢复：下游阶段失效、保留告警、不重跑上游；
- 从指定阶段重跑：该阶段自身及其下游全部失效；
- 单章节重生成：只调用一次模型、标题不重调、Token 累计正确；
- Token / 费用统计口径：按用户价格表计算，未配置价格不虚构成本；
- 价格表设置校验与替换；
- 上下文安全截断（不切断代码块/引用块）、按章节选素材、截断告警与 context_report。
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest

from mediaflow.models.pipeline import GenerationRun, StageRun
from mediaflow.models.task import TaskRecord
from mediaflow.pipeline.context import safe_truncate, split_markdown_blocks
from mediaflow.pipeline.cost import (
    compute_cost,
    lookup_price,
    normalize_pricing,
    validate_pricing,
)
from mediaflow.pipeline.runner import PipelineRunner
from mediaflow.services.article_service import ArticleService
from mediaflow.tasks.worker import TaskWorker
from tests.test_pipeline import _wait_run_status


def _create_payload(**overrides) -> dict:
    payload = {
        "mode": "creative",
        "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
        "manual_title": "性能优化工具",
        "target_words": 1200,
    }
    payload.update(overrides)
    return payload


async def _create_run(client, **overrides) -> tuple[str, str]:
    resp = await client.post("/api/v1/pipeline/runs", json=_create_payload(**overrides))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return body["run"]["id"], body["task"]["id"]


async def _wait_task_status(client, task_id: str, timeout: float = 15.0) -> dict:
    """等待任务进入终态（run 状态更新与任务状态更新存在先后，避免竞态断言）。"""
    task: dict = {}
    for _ in range(int(timeout * 10)):
        task = (await client.get(f"/api/v1/tasks/{task_id}")).json()
        if task["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return task
        await asyncio.sleep(0.1)
    return task


# ---------------------------------------------------------------------------
# 一、阶段重试语义：故障注入
# ---------------------------------------------------------------------------


async def test_provider_timeout_classified_and_failed_stage_resumable(client, scripted_provider):
    """AI 调用超时：StageRun 标 timeout，run FAILED；重试只重跑失败阶段及下游。"""
    resp = await client.put("/api/v1/settings/ai", json={"timeout_seconds": 0.15})
    assert resp.status_code == 200

    async def hang(prompt: str) -> str:
        await asyncio.sleep(5)
        return "{}"

    scripted_provider.hooks["understand"] = hang
    run_id, _task_id = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "FAILED"
    assert "阶段 understand 失败" in run["error_message"]
    assert "超时" in run["error_message"]

    rows = [s for s in run["stage_runs"] if s["stage_key"] == "understand"]
    assert len(rows) == 1
    assert rows[0]["status"] == "FAILED"
    assert rows[0]["error_code"] == "timeout"
    assert rows[0]["attempt"] == 1
    assert rows[0]["provider_name"] == "scripted"
    assert rows[0]["model"] == "scripted-1"
    assert rows[0]["duration_ms"] is not None and rows[0]["duration_ms"] >= 0

    obs = run["observability"]
    assert obs["current_stage"] == "understand"
    assert obs["failure"]["stage_key"] == "understand"
    assert obs["failure"]["error_code"] == "timeout"
    assert obs["current_retry_count"] == 0
    assert "understand" in obs["remaining_stages"]
    assert "source_analysis" in obs["completed_stages"]

    # 恢复：只重跑 understand 及其下游，fact_extraction 不重复调用
    scripted_provider.hooks.pop("understand")
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    rows = [s for s in run["stage_runs"] if s["stage_key"] == "understand"]
    assert [r["attempt"] for r in rows] == [1, 2]
    assert [r["status"] for r in rows] == ["FAILED", "SUCCESS"]
    assert run["retry_count"] == 1
    assert run["observability"]["retry_count"] == 1
    assert run["observability"]["current_retry_count"] == 0
    assert len(scripted_provider.prompts.get("fact_extraction", [])) == 1


async def test_provider_empty_response_records_tokens_on_failed_attempt(client, scripted_provider):
    """Provider 返回空内容：error_code=empty_response，失败尝试的真实 Token 仍入账。"""
    scripted_provider.hooks["understand"] = lambda prompt: ""
    run_id, _ = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "FAILED"
    assert "空内容" in run["error_message"]

    row = next(s for s in run["stage_runs"] if s["stage_key"] == "understand")
    assert row["status"] == "FAILED"
    assert row["error_code"] == "empty_response"
    assert row["input_tokens"] is not None and row["input_tokens"] > 0
    assert row["output_tokens"] == 0
    assert row["estimated_cost"] is None  # 未配置价格
    # run 汇总包含失败尝试已产生的 Token
    assert run["total_input_tokens"] == row["input_tokens"]
    assert run["total_output_tokens"] == row["output_tokens"]
    assert run["estimated_cost"] is None
    summary = next(s for s in run["stage_summaries"] if s["stage_key"] == "understand")
    assert summary["failed_calls"] == 1
    assert summary["error_code"] == "empty_response"
    assert summary["input_tokens"] == row["input_tokens"]


async def test_provider_invalid_json_classified_and_resumable(client, scripted_provider):
    """AI 返回非法 JSON：error_code=invalid_json；恢复后 attempt 独立记录。"""
    scripted_provider.hooks["understand"] = lambda prompt: "抱歉，我无法输出 JSON"
    run_id, _ = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "FAILED"
    assert "非法 JSON" in run["error_message"]

    row = next(s for s in run["stage_runs"] if s["stage_key"] == "understand")
    assert row["status"] == "FAILED"
    assert row["error_code"] == "invalid_json"
    assert row["input_tokens"] is not None and row["input_tokens"] > 0
    assert run["observability"]["failure"]["error_code"] == "invalid_json"

    scripted_provider.hooks.pop("understand")
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    rows = [s for s in run["stage_runs"] if s["stage_key"] == "understand"]
    assert [r["attempt"] for r in rows] == [1, 2]
    assert rows[1]["status"] == "SUCCESS"
    # 两次尝试的 Token 都计入 run 汇总
    assert run["total_input_tokens"] == sum(
        int(r["input_tokens"] or 0) for r in run["stage_runs"]
    )


async def test_cancel_during_stage_call_marks_cancelled_and_resumable(client, scripted_provider):
    """阶段执行中取消（硬中断 CancelledError）：RUNNING 调用标 CANCELLED，已完成阶段保留。"""
    container = client._transport.app.state.container
    await container.worker.stop()

    started = asyncio.Event()
    gate = asyncio.Event()

    async def slow_understand(prompt: str) -> str:
        started.set()
        await gate.wait()
        return "{}"

    scripted_provider.hooks["understand"] = slow_understand
    run_id, _ = await _create_run(client)

    runner = PipelineRunner(container.session_factory)
    task = asyncio.create_task(runner.execute(run_id))
    await asyncio.wait_for(started.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    assert run["status"] == "CANCELLED"
    assert "source_analysis" in run["completed_stages"]
    rows = [s for s in run["stage_runs"] if s["stage_key"] == "understand"]
    assert len(rows) == 1
    assert rows[0]["status"] == "CANCELLED"
    assert rows[0]["error_code"] == "cancelled"
    assert run["observability"]["failure"]["error_code"] == "cancelled"
    assert run["observability"]["failure"]["status"] == "CANCELLED"

    # 恢复：取消的阶段重新以新 attempt 执行，之前阶段不重复调用
    scripted_provider.hooks.pop("understand")
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resp.status_code == 200
    assert await runner.execute(run_id) == "SUCCESS"
    run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    assert run["status"] == "SUCCESS"
    rows = [s for s in run["stage_runs"] if s["stage_key"] == "understand"]
    assert [r["attempt"] for r in rows] == [1, 2]
    assert [r["status"] for r in rows] == ["CANCELLED", "SUCCESS"]
    assert len(scripted_provider.prompts.get("fact_extraction", [])) == 1


async def test_service_restart_recovers_run_and_marks_interrupted_stage(client, scripted_provider):
    """服务突然退出：任务/运行/阶段 RUNNING 残留，重启后恢复且不重复已完成阶段。"""
    container = client._transport.app.state.container
    await container.worker.stop()
    scripted_provider.fail_stages = {"writing"}
    run_id, task_id = await _create_run(client)
    runner = PipelineRunner(container.session_factory)
    assert await runner.execute(run_id) == "FAILED"

    # 模拟进程在 writing 的 AI 调用中被杀：任务 RUNNING、run RUNNING、遗留 RUNNING StageRun
    async with container.session_factory() as session:
        task = await session.get(TaskRecord, task_id)
        task.status = "RUNNING"
        task.attempts = 1
        run_row = await session.get(GenerationRun, run_id)
        run_row.status = "RUNNING"
        run_row.current_stage = "writing"
        session.add(
            StageRun(
                run_id=run_id,
                stage_key="writing",
                attempt=2,
                call_index=1,
                item_key="section-1",
                status="RUNNING",
                template_key="article",
                template_version="1",
                model="scripted-1",
                provider_name="scripted",
            )
        )
        await session.commit()

    understand_calls = len(scripted_provider.prompts.get("understand", []))
    scripted_provider.fail_stages = set()

    worker = TaskWorker(
        container.session_factory,
        container.hub,
        concurrency=2,
        poll_interval=0.05,
        run_recovery=True,
        retry_backoff_base_seconds=0.2,
    )
    await worker.start()
    try:
        run = await _wait_run_status(client, run_id)
        assert run["status"] == "SUCCESS", run.get("error_message")
        task_now = await _wait_task_status(client, task_id)
        assert task_now["status"] == "SUCCESS"
    finally:
        await worker.stop()

    # 重启后已完成的 understand 没有被重新调用
    assert len(scripted_provider.prompts.get("understand", [])) == understand_calls
    writing_rows = [s for s in run["stage_runs"] if s["stage_key"] == "writing"]
    # attempt 1（真实失败 1 次调用）+ attempt 2（崩溃残留，重启收尾为 interrupted）
    # + attempt 3（恢复成功，4 个章节各 1 次调用）
    assert sorted(r["attempt"] for r in writing_rows) == [1, 2, 3, 3, 3, 3]
    interrupted = next(r for r in writing_rows if r["attempt"] == 2)
    assert interrupted["status"] == "FAILED"
    assert interrupted["error_code"] == "interrupted"
    assert "中断" in interrupted["error_message"]
    assert all(
        r["status"] == "SUCCESS" for r in writing_rows if r["attempt"] == 3
    )
    assert run["retry_count"] == 2
    assert run["article_id"]


async def test_section_writing_failure_keeps_completed_sections(client, scripted_provider):
    """某个章节写作失败：已完成章节不丢失，恢复时只补写缺失章节。"""
    calls = {"n": 0}

    def flaky_writing(prompt: str) -> str:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("模拟第二章写作失败")
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        return f"### {title}\n\n第 {calls['n']} 次生成内容，性能提升 42%。" + "正文内容。" * 20

    scripted_provider.hooks["writing"] = flaky_writing
    run_id, _ = await _create_run(client, target_words=1600)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "FAILED"
    assert "阶段 writing 失败" in run["error_message"]
    partial = run["stage_outputs"]["_writing_partial"]["sections"]
    assert [s["section_id"] for s in partial] == ["section-1"]
    first_content = partial[0]["content"]
    assert "第 1 次生成内容" in first_content
    assert "writing" not in run["completed_stages"]

    rows = [s for s in run["stage_runs"] if s["stage_key"] == "writing"]
    assert [(r["attempt"], r["call_index"], r["status"]) for r in rows] == [
        (1, 1, "SUCCESS"),
        (1, 2, "FAILED"),
    ]
    assert rows[1]["error_code"] == "provider_error"

    # 恢复：只补写第 2/3/4 章，第 1 章复用
    prompts_before = len(scripted_provider.prompts.get("writing", []))
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    resumed_prompts = scripted_provider.prompts.get("writing", [])[prompts_before:]
    assert len(resumed_prompts) == 3
    assert all("正在写：第 1/" not in p for p in resumed_prompts)
    sections = run["stage_outputs"]["writing"]["sections"]
    assert len(sections) == 4
    assert sections[0]["content"] == first_content
    assert "_writing_partial" not in run["stage_outputs"]
    writing_rows = [s for s in run["stage_runs"] if s["stage_key"] == "writing"]
    # attempt 1：第 1 章成功 + 第 2 章失败；attempt 2：只补写第 2/3/4 章
    assert [r["attempt"] for r in writing_rows] == [1, 1, 2, 2, 2]
    assert run["retry_count"] == 1


# ---------------------------------------------------------------------------
# 一（续）：落库幂等 / 大纲修改 / 指定阶段重跑 / 单章重生成
# ---------------------------------------------------------------------------


async def test_crash_after_article_persist_does_not_duplicate_article_or_version(
    client, scripted_provider
):
    """最终文章已落库但任务/运行状态尚未更新时崩溃：重跑不重复创建文章和版本。"""
    container = client._transport.app.state.container
    await container.worker.stop()
    run_id, _ = await _create_run(client)
    runner = PipelineRunner(container.session_factory)
    assert await runner.execute(run_id) == "SUCCESS"

    run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    article_id = run["article_id"]
    assert article_id
    articles_before = (await client.get("/api/v1/articles")).json()["total"]
    versions_before = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    calls_before = len(scripted_provider.calls)

    # 模拟 persist_ai_result 已提交、finish_run(SUCCESS) 未执行时进程崩溃
    async with container.session_factory() as session:
        row = await session.get(GenerationRun, run_id)
        row.status = "RUNNING"
        row.error_message = None
        await session.commit()

    assert await runner.execute(run_id) == "SUCCESS"
    run_after = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    assert run_after["status"] == "SUCCESS"
    assert run_after["article_id"] == article_id
    # 所有阶段输出都已存在：不重复调用模型
    assert len(scripted_provider.calls) == calls_before
    # 不重复创建文章/版本
    articles_after = (await client.get("/api/v1/articles")).json()["total"]
    assert articles_after == articles_before
    versions_after = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    assert len(versions_after) == len(versions_before)

    # 已完成 run 再次执行：幂等直接返回
    assert await runner.execute(run_id) == "SUCCESS"
    assert len(scripted_provider.calls) == calls_before


async def test_persist_ai_result_idempotent_at_service_level(app):
    """ArticleService.persist_ai_result 幂等：同内容重复落库不新增版本。"""
    service = ArticleService(app.state.container.session_factory)
    first = await service.persist_ai_result(
        article_id=None, title="标题", content="正文 42%", note="test"
    )
    assert first["version_created"] is True
    second = await service.persist_ai_result(
        article_id=first["article_id"], title="标题", content="正文 42%", note="test"
    )
    assert second["article_id"] == first["article_id"]
    assert second["version_created"] is False
    assert second["backup_created"] is False

    third = await service.persist_ai_result(
        article_id=first["article_id"], title="新标题", content="新的正文 43%", note="test"
    )
    assert third["article_id"] == first["article_id"]
    assert third["version_created"] is True
    versions = await service.list_versions(first["article_id"])
    assert len(versions) == 2


async def test_edit_outline_invalidates_downstream_and_preserves_warnings(
    client, scripted_provider
):
    """编辑大纲后重新执行：writing 及下游失效重跑，上游不重跑，告警保留。"""
    run_id, _ = await _create_run(client, target_words=1500)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    article_id = run["article_id"]
    warnings_before = list(run["stage_outputs"].get("_warnings") or [])
    understand_calls = len(scripted_provider.prompts.get("understand", []))
    outline_calls = len(scripted_provider.prompts.get("outline", []))
    writing_calls = len(scripted_provider.prompts.get("writing", []))

    new_outline = {
        "sections": [
            {"section_id": "section-1", "title": "新的第一章", "purpose": "p",
             "key_points": ["42%"], "source_references": [], "estimated_length": 700},
            {"section_id": "section-2", "title": "新的第二章", "purpose": "p",
             "key_points": ["WAL"], "source_references": [], "estimated_length": 400},
            {"section_id": "section-3", "title": "新的第三章", "purpose": "p",
             "key_points": ["安装"], "source_references": [], "estimated_length": 400},
        ]
    }
    resp = await client.put(f"/api/v1/pipeline/runs/{run_id}/outline", json=new_outline)
    assert resp.status_code == 200
    edited = resp.json()
    assert edited["status"] == "PENDING"
    assert edited["stage_outputs"]["outline"]["sections"][0]["title"] == "新的第一章"
    # outline 之后的阶段产物（含未完成章节草稿）被丢弃
    for key in ("outline_review", "writing", "article_assembly", "title_generation",
                "quality_review", "deai", "final_validation", "_writing_partial"):
        assert key not in edited["stage_outputs"]
    # 告警保留
    assert edited["stage_outputs"].get("_warnings", []) == warnings_before
    # 明确要求从 writing 重跑，不残留单章重生成载荷
    assert edited["extra"]["start_stage"] == "writing"
    assert "regen_section" not in edited["extra"]

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    # 上游阶段不重跑
    assert len(scripted_provider.prompts.get("understand", [])) == understand_calls
    assert len(scripted_provider.prompts.get("outline", [])) == outline_calls
    # writing 按新大纲 3 章重跑
    assert len(scripted_provider.prompts.get("writing", [])) - writing_calls == 3
    sections = run["stage_outputs"]["writing"]["sections"]
    assert [s["title"] for s in sections] == ["新的第一章", "新的第二章", "新的第三章"]
    # 同一文章更新（不新建文章）
    assert run["article_id"] == article_id
    assert run["extra"].get("start_stage") is None
    writing_rows = [s for s in run["stage_runs"] if s["stage_key"] == "writing"]
    assert [r["attempt"] for r in writing_rows][-3:] == [2, 2, 2]


async def test_resume_from_stage_invalidates_stage_and_downstream(client, scripted_provider):
    """用户明确要求从某阶段重跑：该阶段自身及其下游阶段输出全部失效。"""
    container = client._transport.app.state.container
    await container.worker.stop()
    run_id, _ = await _create_run(client)
    runner = PipelineRunner(container.session_factory)
    assert await runner.execute(run_id) == "SUCCESS"
    understand_calls = len(scripted_provider.prompts.get("understand", []))
    outline_calls = len(scripted_provider.prompts.get("outline", []))

    resp = await client.post(
        f"/api/v1/pipeline/runs/{run_id}/resume", json={"from_stage": "outline"}
    )
    assert resp.status_code == 200
    body = resp.json()["run"]
    assert body["status"] == "PENDING"
    assert body["extra"]["start_stage"] == "outline"
    kept = set(body["stage_outputs"].keys()) - {"_warnings"}
    assert kept == {"source_analysis", "understand", "article_type_selection", "source_research",
                    "fact_extraction", "angle_selection", "editorial_brief"}
    assert "outline" not in body["stage_outputs"]

    assert await runner.execute(run_id) == "SUCCESS"
    run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    assert run["status"] == "SUCCESS"
    assert len(scripted_provider.prompts.get("understand", [])) == understand_calls
    assert len(scripted_provider.prompts.get("outline", [])) == outline_calls + 1
    # 上游复用，outline 之后全部重跑
    assert len(scripted_provider.prompts.get("writing", [])) == 8
    outline_rows = [s for s in run["stage_runs"] if s["stage_key"] == "outline"]
    assert [r["attempt"] for r in outline_rows] == [1, 2]


async def test_regenerate_single_section_preserves_others_and_skips_titles(
    client, scripted_provider
):
    """单章节重生成：只调用一次模型、标题不重调、其它章节内容不变、Token 累计正确。"""
    counter = {"n": 0}

    def writing_hook(prompt: str) -> str:
        counter["n"] += 1
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        return f"### {title}\n\n第 {counter['n']} 版正文，性能提升 42%。" + "正文内容。" * 20

    scripted_provider.hooks["writing"] = writing_hook
    run_id, _ = await _create_run(client, target_words=1600)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    article_id = run["article_id"]
    sections_before = {
        s["section_id"]: s["content"] for s in run["stage_outputs"]["writing"]["sections"]
    }
    title_calls_before = len(scripted_provider.prompts.get("title_generation", []))
    writing_calls_before = len(scripted_provider.prompts.get("writing", []))
    tokens_before = run["total_input_tokens"]
    versions_before = len(
        (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    )

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/sections/section-2/regenerate")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    # 只重写 1 个章节，标题候选不重新调用
    assert len(scripted_provider.prompts.get("writing", [])) - writing_calls_before == 1
    assert len(scripted_provider.prompts.get("title_generation", [])) == title_calls_before
    assert "正在写：第 2/" in scripted_provider.prompts["writing"][-1]
    assert run["stage_outputs"]["writing"]["regenerated_only"] == "section-2"
    sections_after = {
        s["section_id"]: s["content"] for s in run["stage_outputs"]["writing"]["sections"]
    }
    assert sections_after["section-1"] == sections_before["section-1"]
    assert sections_after["section-3"] == sections_before["section-3"]
    assert sections_after["section-4"] == sections_before["section-4"]
    assert sections_after["section-2"] != sections_before["section-2"]
    # 一次性 regen_section 载荷已消费
    assert "regen_section" not in run["extra"]
    assert "_writing_partial" not in run["stage_outputs"]
    # writing 阶段新尝试独立记录，item_key 指向目标章节
    writing_rows = [s for s in run["stage_runs"] if s["stage_key"] == "writing"]
    assert [r["attempt"] for r in writing_rows] == [1, 1, 1, 1, 2]
    assert writing_rows[-1]["item_key"] == "section-2"
    assert writing_rows[-1]["call_index"] == 1
    summary = next(s for s in run["stage_summaries"] if s["stage_key"] == "writing")
    assert summary["attempts"] == 2
    assert summary["retry_count"] == 1
    title_summary = next(
        s for s in run["stage_summaries"] if s["stage_key"] == "title_generation"
    )
    assert title_summary["attempts"] == 1
    # Token 汇总包含历史阶段与新调用
    assert run["total_input_tokens"] > tokens_before
    assert run["total_input_tokens"] == sum(
        int(r["input_tokens"] or 0) for r in run["stage_runs"]
    )
    assert run["article_id"] == article_id
    versions_after = len(
        (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    )
    assert versions_after == versions_before + 1


async def test_regenerate_section_failure_then_resume_reruns_target_only(
    client, scripted_provider
):
    """单章重生成失败后恢复：不能因旧 writing 输出齐全就跳过，只重写目标章节。"""
    counter = {"n": 0}
    fail_target = {"flag": False}

    def writing_hook(prompt: str) -> str:
        counter["n"] += 1
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        if fail_target["flag"] and title == "核心设计":
            raise RuntimeError("重生成章节失败")
        return f"### {title}\n\n第 {counter['n']} 版正文，性能提升 42%。" + "正文内容。" * 20

    scripted_provider.hooks["writing"] = writing_hook
    run_id, _ = await _create_run(client, target_words=1600)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    before = {
        s["section_id"]: s["content"] for s in run["stage_outputs"]["writing"]["sections"]
    }
    title_calls = len(scripted_provider.prompts.get("title_generation", []))

    fail_target["flag"] = True
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/sections/section-2/regenerate")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "FAILED"
    assert "重生成章节失败" in run["error_message"]
    assert run["extra"].get("regen_section") == "section-2"

    fail_target["flag"] = False
    calls_before = len(scripted_provider.prompts.get("writing", []))
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    new_prompts = scripted_provider.prompts.get("writing", [])[calls_before:]
    assert len(new_prompts) == 1
    assert "正在写：第 2/" in new_prompts[0]
    assert len(scripted_provider.prompts.get("title_generation", [])) == title_calls
    after = {
        s["section_id"]: s["content"] for s in run["stage_outputs"]["writing"]["sections"]
    }
    assert after["section-1"] == before["section-1"]
    assert after["section-3"] == before["section-3"]
    assert after["section-4"] == before["section-4"]
    assert after["section-2"] != before["section-2"]
    assert "regen_section" not in run["extra"]


# ---------------------------------------------------------------------------
# 二、Token 与费用统计
# ---------------------------------------------------------------------------


async def test_token_and_cost_accounting_with_price_table(client, scripted_provider):
    """配置模型价格表后：每阶段 Token/耗时/模型/Provider/费用与单篇累计费用口径一致。"""
    pricing = {
        "default_currency": "USD",
        "models": {
            "scripted": {
                "scripted-1": {"input_per_million": 2.0, "output_per_million": 8.0}
            }
        },
    }
    resp = await client.put("/api/v1/settings/pricing", json=pricing)
    assert resp.status_code == 200

    run_id, _ = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    token_rows = [
        s for s in run["stage_runs"]
        if s["input_tokens"] is not None or s["output_tokens"] is not None
    ]
    assert token_rows
    for row in token_rows:
        assert row["provider_name"] == "scripted"
        assert row["model"] == "scripted-1"
        assert row["duration_ms"] is not None and row["duration_ms"] >= 0
        assert row["estimated_cost"] is not None
        assert row["currency"] == "USD"

    total_in = sum(int(r["input_tokens"] or 0) for r in run["stage_runs"])
    total_out = sum(int(r["output_tokens"] or 0) for r in run["stage_runs"])
    assert run["total_input_tokens"] == total_in
    assert run["total_output_tokens"] == total_out

    expected_cost = round(
        sum(
            (int(r["input_tokens"] or 0) / 1_000_000) * 2.0
            + (int(r["output_tokens"] or 0) / 1_000_000) * 8.0
            for r in token_rows
        ),
        8,
    )
    assert run["estimated_cost"] == pytest.approx(expected_cost)
    assert run["currency"] == "USD"
    assert run["total_duration_ms"] == sum(int(r["duration_ms"] or 0) for r in run["stage_runs"])

    # 每阶段汇总（Token/耗时/模型/Provider/费用/重试）；本地确定性阶段无模型调用
    summaries = {s["stage_key"]: s for s in run["stage_summaries"]}
    assert {"understand", "fact_extraction", "writing", "title_generation", "deai"} <= set(summaries)
    for stage_key, summary in summaries.items():
        stage_rows = [r for r in run["stage_runs"] if r["stage_key"] == stage_key]
        rows = [r for r in token_rows if r["stage_key"] == stage_key]
        assert summary["duration_ms"] == sum(int(r["duration_ms"] or 0) for r in stage_rows)
        assert summary["calls"] == len(stage_rows)
        if not rows:
            assert summary["has_ai"] is False
            assert summary["estimated_cost"] is None
            continue
        assert summary["has_ai"] is True
        assert summary["input_tokens"] == sum(int(r["input_tokens"] or 0) for r in rows)
        assert summary["output_tokens"] == sum(int(r["output_tokens"] or 0) for r in rows)
        assert summary["provider_name"] == "scripted"
        assert summary["model"] == "scripted-1"
        assert summary["estimated_cost"] == pytest.approx(
            round(sum(float(r["estimated_cost"] or 0) for r in rows), 8)
        )
        assert summary["retry_count"] == 0

    # run 级成本汇总
    cost = run["cost"]
    assert cost["run"]["priced"] is True
    assert cost["run"]["estimated_cost"] == pytest.approx(expected_cost)
    assert cost["run"]["input_tokens"] == total_in
    assert cost["run"]["output_tokens"] == total_out
    assert cost["run"]["provider_name"] == "scripted"
    assert cost["run"]["model"] == "scripted-1"
    assert cost["article"]["runs_count"] == 1
    assert cost["article"]["estimated_cost"] == pytest.approx(expected_cost)
    assert cost["article"]["priced"] is True

    # 单篇文章累计费用接口
    article_cost = (
        await client.get(f"/api/v1/pipeline/articles/{run['article_id']}/cost")
    ).json()
    assert article_cost["article_id"] == run["article_id"]
    assert article_cost["runs_count"] == 1
    assert article_cost["total_input_tokens"] == total_in
    assert article_cost["total_output_tokens"] == total_out
    assert article_cost["estimated_cost"] == pytest.approx(expected_cost)
    assert article_cost["priced"] is True


async def test_unpriced_run_shows_tokens_without_fabricated_cost(client, scripted_provider):
    """未配置模型价格：只展示 Token，estimated_cost 保持 null，不虚构成本。"""
    run_id, _ = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    assert run["total_input_tokens"] > 0
    assert run["total_output_tokens"] > 0
    assert run["estimated_cost"] is None
    assert run["currency"] == ""
    assert run["cost"]["run"]["priced"] is False
    assert run["cost"]["run"]["estimated_cost"] is None
    assert all(s["estimated_cost"] is None for s in run["stage_summaries"])
    assert run["cost"]["article"]["priced"] is False
    assert run["cost"]["article"]["estimated_cost"] is None
    assert run["cost"]["article"]["unpriced_runs"] == 1


async def test_regenerate_titles_records_stage_run_and_updates_totals(
    client, scripted_provider, monkeypatch
):
    """重新生成标题也通过 StageRun 记账：新 attempt、Token/费用/重试次数汇总更新。"""
    import mediaflow.ai.factory as factory_mod

    monkeypatch.setattr(factory_mod, "build_provider", lambda config: scripted_provider)
    pricing = {
        "default_currency": "USD",
        "models": {
            "scripted": {
                "scripted-1": {"input_per_million": 2.0, "output_per_million": 8.0}
            }
        },
    }
    await client.put("/api/v1/settings/pricing", json=pricing)

    run_id, _ = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    tokens_before = run["total_input_tokens"]

    resp = await client.post(
        f"/api/v1/pipeline/runs/{run_id}/titles/regenerate", json={"instruction": "更口语"}
    )
    assert resp.status_code == 200
    after = resp.json()
    rows = [s for s in after["stage_runs"] if s["stage_key"] == "title_generation"]
    assert [r["attempt"] for r in rows] == [1, 2]
    assert rows[1]["status"] == "SUCCESS"
    assert rows[1]["item_key"] == "titles"
    assert rows[1]["call_index"] == 1
    assert rows[1]["input_tokens"] is not None and rows[1]["input_tokens"] > 0
    assert rows[1]["estimated_cost"] is not None
    assert after["total_input_tokens"] > tokens_before
    assert after["total_input_tokens"] == sum(
        int(r["input_tokens"] or 0) for r in after["stage_runs"]
    )
    assert after["retry_count"] == 1
    assert after["estimated_cost"] == pytest.approx(
        round(sum(float(r["estimated_cost"] or 0) for r in after["stage_runs"]), 8)
    )
    summary = next(s for s in after["stage_summaries"] if s["stage_key"] == "title_generation")
    assert summary["attempts"] == 2
    assert summary["retry_count"] == 1


async def test_regenerate_titles_timeout_and_invalid_json_classified(
    client, scripted_provider, monkeypatch
):
    """重新生成标题：超时/非法 JSON 分类正确，失败尝试 Token 入账且 run 汇总更新。"""
    import mediaflow.ai.factory as factory_mod

    monkeypatch.setattr(factory_mod, "build_provider", lambda config: scripted_provider)
    await client.put("/api/v1/settings/ai", json={"timeout_seconds": 0.15})
    run_id, _ = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"

    async def hang(prompt: str) -> str:
        await asyncio.sleep(5)
        return "{}"

    scripted_provider.hooks["title_generation"] = hang
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/titles/regenerate", json={})
    assert resp.status_code == 422
    after = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    rows = [s for s in after["stage_runs"] if s["stage_key"] == "title_generation"]
    assert rows[-1]["status"] == "FAILED"
    assert rows[-1]["error_code"] == "timeout"
    assert after["retry_count"] == 1

    scripted_provider.hooks["title_generation"] = lambda prompt: "不是 JSON"
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/titles/regenerate", json={})
    assert resp.status_code == 422
    after = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    rows = [s for s in after["stage_runs"] if s["stage_key"] == "title_generation"]
    assert [r["attempt"] for r in rows] == [1, 2, 3]
    assert rows[-1]["error_code"] == "invalid_json"
    assert rows[-1]["input_tokens"] is not None and rows[-1]["input_tokens"] > 0
    assert after["total_input_tokens"] == sum(
        int(r["input_tokens"] or 0) for r in after["stage_runs"]
    )
    assert after["retry_count"] == 2

    scripted_provider.hooks.pop("title_generation")
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/titles/regenerate", json={})
    assert resp.status_code == 200
    final = resp.json()
    rows = [s for s in final["stage_runs"] if s["stage_key"] == "title_generation"]
    assert [r["attempt"] for r in rows] == [1, 2, 3, 4]
    assert rows[-1]["status"] == "SUCCESS"
    assert final["retry_count"] == 3


async def test_pricing_settings_validation_and_replace(client):
    """价格表设置：严格校验非法价格、models 整体替换便于删除条目。"""
    defaults = (await client.get("/api/v1/settings/pricing")).json()
    assert defaults == {"default_currency": "USD", "models": {}}

    resp = await client.put(
        "/api/v1/settings/pricing",
        json={
            "default_currency": "cny",
            "models": {
                "openai": {
                    "gpt-4o-mini": {"input_per_million": "0.15", "output_per_million": 0.6}
                }
            },
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["default_currency"] == "CNY"
    assert body["models"]["openai"]["gpt-4o-mini"] == {
        "input_per_million": 0.15,
        "output_per_million": 0.6,
        "currency": "",
    }

    # 负数/非数字/非对象 -> 422 且不覆盖旧配置
    for bad_payload in (
        {"models": {"openai": {"gpt-4o-mini": {"input_per_million": -1, "output_per_million": 0.6}}}},
        {"models": {"openai": {"gpt-4o-mini": "free"}}},
        {"models": {"openai": "invalid"}},
        {"models": []},
    ):
        bad = await client.put("/api/v1/settings/pricing", json=bad_payload)
        assert bad.status_code == 422, bad_payload
    still = (await client.get("/api/v1/settings/pricing")).json()
    assert still["models"]["openai"]["gpt-4o-mini"]["input_per_million"] == 0.15

    # models 整体替换：传空对象即可删除全部条目
    replaced = await client.put("/api/v1/settings/pricing", json={"models": {}})
    assert replaced.status_code == 200
    assert replaced.json()["models"] == {}
    assert replaced.json()["default_currency"] == "CNY"


def test_cost_helpers_never_invent_prices():
    """费用函数：未配置价格返回 (None, "")；配置后按每百万 Token 单价精确计算。"""
    assert compute_cost({}, "openai", "gpt-4o", 1000, 500) == (None, "")
    assert lookup_price(
        {"models": {"openai": {"gpt-4o": {"input_per_million": 1, "output_per_million": 2}}}},
        "openai",
        "other-model",
    ) is None
    pricing = {
        "default_currency": "USD",
        "models": {
            "openai": {
                "gpt-4o": {"input_per_million": 2.5, "output_per_million": 10}
            }
        },
    }
    cost, currency = compute_cost(pricing, "openai", "gpt-4o", 1_000_000, 500_000)
    assert currency == "USD"
    assert cost == pytest.approx(7.5)
    cost_cny, currency_cny = compute_cost(
        {
            "default_currency": "USD",
            "models": {
                "openai": {
                    "gpt-4o": {
                        "input_per_million": 2,
                        "output_per_million": 4,
                        "currency": "CNY",
                    }
                }
            },
        },
        "openai",
        "gpt-4o",
        1_000_000,
        0,
    )
    assert currency_cny == "CNY"
    assert cost_cny == pytest.approx(2.0)

    with pytest.raises(ValueError):
        validate_pricing(
            {"models": {"openai": {"gpt-4o": {"input_per_million": "x", "output_per_million": 1}}}}
        )
    normalized = normalize_pricing(
        {
            "models": {
                "openai": {"bad": {"input_per_million": -1, "output_per_million": 1}},
                "x": {"ok": {"input_per_million": 1, "output_per_million": 1}},
            }
        }
    )
    assert normalized["models"] == {
        "x": {"ok": {"input_per_million": 1.0, "output_per_million": 1.0, "currency": ""}}
    }


async def test_aggregate_usage_does_not_sum_mixed_currencies(app):
    """不同币种的费用不可直接相加：混合币种时 estimated_cost 为 None（不虚构合计）。"""
    from mediaflow.pipeline.recorder import StageRecorder

    factory = app.state.container.session_factory
    recorder = StageRecorder(factory)
    async with factory() as session:
        run = GenerationRun(mode="creative", target_words=1000)
        session.add(run)
        await session.commit()
        run_id = run.id

    first = await recorder.start_stage(
        run_id, "understand", attempt=1, template_key="understand",
        template_version="1", model="m1", provider_name="p1",
    )
    await recorder.finish_stage(
        first, status="SUCCESS", input_tokens=100, output_tokens=50,
        estimated_cost=0.1, currency="USD",
    )
    second = await recorder.start_stage(
        run_id, "outline", attempt=1, template_key="outline",
        template_version="1", model="m2", provider_name="p2",
    )
    await recorder.finish_stage(
        second, status="SUCCESS", input_tokens=200, output_tokens=100,
        estimated_cost=0.2, currency="CNY",
    )
    usage = await recorder.aggregate_usage(run_id)
    assert usage["input_tokens"] == 300
    assert usage["output_tokens"] == 150
    assert usage["estimated_cost"] is None
    assert usage["currency"] == ""
    assert usage["mixed_currency"] is True


async def test_local_stages_record_attempts_duration_and_failure(client):
    """本地确定性阶段同样记录 StageRun：耗时可观测、失败可定位、重试独立 attempt。"""
    import mediaflow.pipeline.stages as stages_mod

    run_id, _ = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    for key in ("source_analysis", "article_assembly", "final_validation"):
        rows = [s for s in run["stage_runs"] if s["stage_key"] == key]
        assert len(rows) == 1
        row = rows[0]
        assert row["status"] == "SUCCESS"
        assert row["template_key"] == ""
        assert row["template_version"] == "local"
        assert row["provider_name"] == ""
        assert row["input_tokens"] is None and row["output_tokens"] is None
        assert row["duration_ms"] is not None and row["duration_ms"] >= 0
        summary = next(s for s in run["stage_summaries"] if s["stage_key"] == key)
        assert summary["has_ai"] is False
        assert summary["estimated_cost"] is None
        assert summary["duration_ms"] == row["duration_ms"]
    # 本地阶段不污染 Prompt 版本记录
    for key in ("source_analysis", "article_assembly", "final_validation"):
        assert key not in run["prompt_versions"]

    # 注入本地阶段失败：StageRun 记录 stage_error，observability.failure 可定位
    original = stages_mod.STAGE_FUNCTIONS["article_assembly"]

    async def boom(ctx, deps):
        raise RuntimeError("组装失败")

    stages_mod.STAGE_FUNCTIONS["article_assembly"] = boom
    try:
        fail_run_id, _ = await _create_run(client)
        failed = await _wait_run_status(client, fail_run_id)
    finally:
        stages_mod.STAGE_FUNCTIONS["article_assembly"] = original
    assert failed["status"] == "FAILED"
    assert "阶段 article_assembly 失败" in failed["error_message"]
    failed_rows = [s for s in failed["stage_runs"] if s["stage_key"] == "article_assembly"]
    assert len(failed_rows) == 1
    assert failed_rows[0]["status"] == "FAILED"
    assert failed_rows[0]["error_code"] == "stage_error"
    assert "组装失败" in failed_rows[0]["error_message"]
    failure = failed["observability"]["failure"]
    assert failure["stage_key"] == "article_assembly"
    assert failure["error_code"] == "stage_error"
    assert failure["attempt"] == 1

    # 恢复：本地阶段以新 attempt 重跑，其余已完成阶段不重复
    resp = await client.post(f"/api/v1/pipeline/runs/{fail_run_id}/resume")
    assert resp.status_code == 200
    resumed = await _wait_run_status(client, fail_run_id)
    assert resumed["status"] == "SUCCESS", resumed.get("error_message")
    rows = [s for s in resumed["stage_runs"] if s["stage_key"] == "article_assembly"]
    assert [r["attempt"] for r in rows] == [1, 2]
    assert [r["status"] for r in rows] == ["FAILED", "SUCCESS"]
    assert resumed["retry_count"] == 1


async def test_writing_partial_persisted_per_section_for_hard_crash_recovery(
    client, scripted_provider
):
    """章节写作逐章落库：第 2 章调用期间硬中断，恢复时只补写剩余章节。"""
    container = client._transport.app.state.container
    await container.worker.stop()
    started_second = asyncio.Event()
    gate = asyncio.Event()
    calls = {"n": 0}

    async def writing_hook(prompt: str) -> str:
        calls["n"] += 1
        if calls["n"] == 2:
            started_second.set()
            await gate.wait()
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        return f"### {title}\n\n第 {calls['n']} 次生成，性能提升 42%。" + "正文内容。" * 20

    scripted_provider.hooks["writing"] = writing_hook
    run_id, _ = await _create_run(client, target_words=1600)
    runner = PipelineRunner(container.session_factory)
    task = asyncio.create_task(runner.execute(run_id))
    await asyncio.wait_for(started_second.wait(), timeout=5)

    # 模拟进程在写第 2 章期间被硬杀：此刻 DB 已持久化第 1 章草稿
    async with container.session_factory() as session:
        row = await session.get(GenerationRun, run_id)
        partial = (row.stage_outputs or {}).get("_writing_partial", {}).get("sections", [])
        assert [s["section_id"] for s in partial] == ["section-1"]
        assert "第 1 次生成" in partial[0]["content"]

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    assert run["status"] == "CANCELLED"
    assert [
        s["section_id"] for s in run["stage_outputs"]["_writing_partial"]["sections"]
    ] == ["section-1"]

    gate.set()
    prompts_before = len(scripted_provider.prompts.get("writing", []))
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resp.status_code == 200
    assert await runner.execute(run_id) == "SUCCESS"
    run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    assert run["status"] == "SUCCESS"
    resumed_prompts = scripted_provider.prompts.get("writing", [])[prompts_before:]
    assert len(resumed_prompts) == 3
    assert all("正在写：第 1/" not in p for p in resumed_prompts)
    assert [s["section_id"] for s in run["stage_outputs"]["writing"]["sections"]] == [
        "section-1",
        "section-2",
        "section-3",
        "section-4",
    ]
    assert "_writing_partial" not in run["stage_outputs"]


async def test_mixed_currency_costs_not_merged_in_run_stage_and_article(
    client, scripted_provider, monkeypatch
):
    """多币种价格表：run/阶段/单篇文章费用均不合并，明确标记 mixed_currency。"""
    import mediaflow.ai.factory as factory_mod

    monkeypatch.setattr(factory_mod, "build_provider", lambda config: scripted_provider)
    usd = {
        "default_currency": "USD",
        "models": {"scripted": {"scripted-1": {"input_per_million": 2, "output_per_million": 8}}},
    }
    cny = {
        "default_currency": "CNY",
        "models": {"scripted": {"scripted-1": {"input_per_million": 2, "output_per_million": 8}}},
    }
    assert (await client.put("/api/v1/settings/pricing", json=usd)).status_code == 200
    run_id, _ = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS"
    assert run["estimated_cost"] is not None
    article_id = run["article_id"]

    # 切换币种后重新生成标题：新增 CNY 计费 StageRun
    assert (await client.put("/api/v1/settings/pricing", json=cny)).status_code == 200
    resp = await client.post(
        f"/api/v1/pipeline/runs/{run_id}/titles/regenerate", json={}
    )
    assert resp.status_code == 200
    after = resp.json()
    assert after["estimated_cost"] is None
    assert after["currency"] == ""
    assert after["cost"]["run"]["priced"] is False
    assert after["cost"]["run"]["mixed_currency"] is True
    title_summary = next(
        s for s in after["stage_summaries"] if s["stage_key"] == "title_generation"
    )
    assert title_summary["mixed_currency"] is True
    assert title_summary["estimated_cost"] is None
    assert title_summary["currency"] == ""
    understand_summary = next(
        s for s in after["stage_summaries"] if s["stage_key"] == "understand"
    )
    assert understand_summary["estimated_cost"] is not None
    assert understand_summary["currency"] == "USD"
    assert understand_summary["mixed_currency"] is False

    # 同一篇文章再跑一次 CNY 计价 run：单篇累计跨币种同样不合并
    resp2 = await client.post(
        "/api/v1/pipeline/runs",
        json={"mode": "creative", "article_id": article_id, "target_words": 800},
    )
    assert resp2.status_code == 200
    run2 = await _wait_run_status(client, resp2.json()["run"]["id"])
    assert run2["status"] == "SUCCESS", run2.get("error_message")
    article_cost = (
        await client.get(f"/api/v1/pipeline/articles/{article_id}/cost")
    ).json()
    assert article_cost["runs_count"] == 2
    assert article_cost["estimated_cost"] is None
    assert article_cost["currency"] == ""
    assert article_cost["priced"] is False
    assert article_cost["mixed_currency"] is True


# ---------------------------------------------------------------------------
# 三、上下文管理
# ---------------------------------------------------------------------------


def test_safe_truncate_skips_code_block_instead_of_cutting_inside():
    head = "开头段落内容。" * 5
    code = "```python\nprint('hello')\n" + "x = 1\n" * 10 + "```"
    tail = "结尾段落。" * 20
    text = head + "\n\n" + code + "\n\n" + tail
    budget = len(head) + 20  # 落点位于代码块内部

    clipped, info = safe_truncate(text, budget, "素材")
    assert info["truncated"] is True
    assert info["skipped_code_blocks"] >= 1
    assert info["protected_truncated"] is False
    body = clipped.split("\n\n[系统提示：")[0]
    assert body.startswith("开头段落内容")
    assert "```" not in body  # 代码块整块省略，不切一半
    assert "因上下文预算被截断" in clipped
    assert "已跳过 1 个代码块" in clipped
    assert f"原始长度 {len(text)} 字符" in clipped


def test_safe_truncate_skips_quote_block():
    head = "导语内容。" * 6
    quote = "\n".join(f"> 引用行 {i} 重要观点" for i in range(8))
    tail = "后续内容。" * 30
    text = head + "\n\n" + quote + "\n\n" + tail
    budget = len(head) + 10  # 落点位于引用块内部

    clipped, info = safe_truncate(text, budget, "素材")
    assert info["truncated"] is True
    assert info["skipped_quotes"] >= 1
    assert info["protected_truncated"] is False
    body = clipped.split("\n\n[系统提示：")[0]
    assert ">" not in body
    assert "已跳过 1 个引用块" in clipped


def test_safe_truncate_marks_protected_truncation_when_unavoidable():
    code = "```python\n" + "print('x')\n" * 40 + "```"
    clipped, info = safe_truncate(code, 100, "素材")
    assert info["truncated"] is True
    assert info["protected_truncated"] is True
    assert "含超出预算的代码块/引用块被截断" in clipped
    assert "内容不完整" in clipped


def test_safe_truncate_no_note_when_within_budget():
    text = "短素材 42%。"
    clipped, info = safe_truncate(text, 1000, "素材")
    assert clipped == text
    assert info["truncated"] is False
    assert info["kept_chars"] == len(text)


def test_split_markdown_blocks_keeps_code_fence_whole():
    text = "第一段\n\n```python\na = 1\n\nb = 2\n```\n\n第二段"
    blocks = split_markdown_blocks(text)
    assert len(blocks) == 3
    assert blocks[1].startswith("```python") and blocks[1].endswith("```")
    assert "a = 1\n\nb = 2" in blocks[1]


async def test_context_selection_truncation_warnings_and_report(client, scripted_provider):
    """长素材：按阶段截断、按章节选素材与事实，所有截断都有告警与 context_report。"""
    blocks = [
        "第一章 认识这个工具：性能提升 42%，WAL 模式让写入更快。" * 3,
        "核心设计：WAL 日志与 FTS5 索引，性能提升来自顺序写。" * 3,
        "上手实践：pip install demo 命令，快速验证 42% 提升。" * 3,
        "适合谁用：后端开发者与内容工具维护者。" * 3,
        "```python\nprint('demo')\n" + "value = 42\n" * 10 + "```",
        "无关附录：UNRELATED_FAR_MARKER " + "附录内容。" * 30,
    ]
    material = "\n\n".join(blocks)
    run_id, _ = await _create_run(
        client,
        manual_text=material,
        target_words=1200,
        budgets={
            "material_for_understand": 500,
            "material_for_writing": 320,
            "facts_for_writing": 50,
            "previous_context": 60,
        },
    )
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    # 理解阶段：超预算截断并附系统提示
    understand_prompt = scripted_provider.prompts["understand"][0]
    assert "因上下文预算被截断" in understand_prompt
    assert f"原始长度 {len(material)} 字符" in understand_prompt

    # 写作阶段：每章按主题选素材节选（非全文）+ 事实清单截断提示
    writing_prompts = scripted_provider.prompts.get("writing", [])
    assert len(writing_prompts) == 4
    for prompt in writing_prompts:
        assert "按本章主题从全部" in prompt
        assert "请勿假设未提供段落的内容" in prompt
    assert "UNRELATED_FAR_MARKER" not in writing_prompts[0]
    assert any("事实清单因上下文预算被截断" in p for p in writing_prompts)
    # 只传递必要的前文摘要（previous_context 预算 60）；固定开销含 EditorialBrief、
    # 章节职责字段、文章类型/风格指引与写作规则模板，不应随素材长度线性增长。
    # 统一作者风格上下文（任务二）是另一段固定开销（约 0.3-1KB，随配置字段多少浮动），
    # 同样不随素材长度增长，故在原有 9000 预留上放宽到 10500。
    assert len(writing_prompts[0]) < len(material) + 10500

    # 截断记录写入最终输出，并在 run 告警中明确提示
    final = run["stage_outputs"]["final_validation"]
    report = final["context_report"]
    assert any(e["stage"] == "understand" and e["kind"] == "truncation" for e in report)
    assert any(e["stage"] == "writing" and e["kind"] == "selection" for e in report)
    assert any(
        e["stage"] == "writing" and "facts_total" in e and e["facts_omitted"] >= 1
        for e in report
    )
    warnings = run["stage_outputs"].get("_warnings", [])
    assert any("上下文截断（understand·素材）" in w for w in warnings)
    assert any("上下文截断（writing·第1章事实清单）" in w for w in warnings)


# ---------------------------------------------------------------------------
# 去 AI 味降级与长文分块（生成质量 / 稳定性）
# ---------------------------------------------------------------------------


async def test_deai_timeout_degrades_without_failing_run(client, scripted_provider):
    """deai 超时不再让整次生成失败：保留组装原文并给出告警。"""
    await client.put("/api/v1/settings/ai", json={"timeout_seconds": 0.2})

    async def hang(prompt: str) -> str:
        await asyncio.sleep(5)
        return "不应返回"

    scripted_provider.hooks["deai"] = hang
    run_id, _task_id = await _create_run(client)
    run = await _wait_run_status(client, run_id)

    assert run["status"] == "SUCCESS", run.get("error_message")
    deai_output = run["stage_outputs"]["deai"]
    assert deai_output["skipped"] is True
    assert deai_output["reason"] == "degraded_all_chunks"
    assembled = run["stage_outputs"]["article_assembly"]["content"]
    final_content = run["stage_outputs"]["final_validation"]["content"]
    # 最终校验会去掉末尾句读标点（如「。」），其余正文原样保留
    assert assembled.strip().rstrip("。！？；：，、") in final_content
    assert any("去 AI 味" in w and "降级" in w for w in run["stage_outputs"]["_warnings"])
    rows = [s for s in run["stage_runs"] if s["stage_key"] == "deai"]
    assert rows and all(row["status"] == "SUCCESS" for row in rows)


async def test_deai_chunks_long_article_and_failed_chunk_keeps_original(
    client, scripted_provider
):
    """长文章按段分块去 AI 味：单块超时只回退该块，其余块正常改写。"""
    await client.put("/api/v1/settings/ai", json={"timeout_seconds": 0.4})
    long_section = (
        "### 章节\n\n" + ("这一段用于验证分块去 AI 味流程，包含足够长的正文内容。" * 12) + "\n\n"
    )

    def long_writing(prompt: str) -> str:
        import re as _re

        match = _re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        return f"### {title}\n\n" + (long_section * 2)

    def deai_hook(prompt: str):
        if "第 2/2 段" in prompt or "第 2/3 段" in prompt:
            async def hang():
                await asyncio.sleep(5)
                return "不应返回"

            return hang()
        body = prompt.split("文章全文：", 1)[-1].split("\n规则：", 1)[0].strip()
        return body

    scripted_provider.hooks["writing"] = long_writing
    scripted_provider.hooks["deai"] = deai_hook
    run_id, _task_id = await _create_run(client)
    run = await _wait_run_status(client, run_id, timeout=25.0)

    assert run["status"] == "SUCCESS", run.get("error_message")
    deai_prompts = scripted_provider.prompts.get("deai", [])
    assert len(deai_prompts) >= 2, "长文章应按段分块调用去 AI 味"
    assert any("段：只改写本段内容" in p for p in deai_prompts)
    deai_output = run["stage_outputs"]["deai"]
    assert deai_output["chunks"] >= 2
    assert deai_output["failed_chunks"] >= 1
    assert deai_output["skipped"] is False
    assembled = run["stage_outputs"]["article_assembly"]["content"]
    final_content = run["stage_outputs"]["final_validation"]["content"]
    # 失败块回退原文，其余块改写后拼接，正文长度与原文接近（未整篇丢失）
    assert len(final_content) >= len(assembled) * 0.9
    assert any("去 AI 味" in w and "降级" in w for w in run["stage_outputs"]["_warnings"])


def test_fact_selection_keeps_all_29_facts_within_budget():
    """事实清单预算足够：29 条事实（含证据摘录）完整注入 outline/writing/review。"""
    from mediaflow.pipeline.context import GenerationContext
    from mediaflow.pipeline.stages import _select_compact_facts

    facts = [
        {
            "fact_id": f"fact-{i}",
            "fact_text": f"RSCode 的覆盖度报告显示第 {i} 个功能域有 {i * 10} 个部件已验证。",
            "fact_type": "numeric",
            "verification_status": "UNVERIFIED",
            "evidence_type": "README",
            "source_title": "rokartur/rscode",
            "source_location": f"第 {i}-{i + 2} 行（段落 {i}）",
            "source_file_path": "README.md",
            "source_line_start": i,
            "source_line_end": i + 2,
            "source_url": "https://github.com/rokartur/rscode",
            "source_excerpt": "x" * 400,
            "verification_note": "未在来源中找到可靠证据",
        }
        for i in range(1, 30)
    ]
    ctx = GenerationContext(run_id="run-facts")
    for stage, budget_name in (
        ("outline", "facts_for_outline"),
        ("writing", "facts_for_writing"),
        ("quality_review", "facts_for_review"),
    ):
        selected, total = _select_compact_facts(
            ctx, stage, facts, ctx.budget(budget_name), "事实清单"
        )
        assert total == 29 and len(selected) == 29, f"{stage} 事实清单被截断"
        assert selected[0]["source_excerpt_truncated"] is True
    assert not ctx.context_report


async def test_provider_timeout_retries_once_then_succeeds(client, scripted_provider):
    """单次 AI 调用超时自动重试一次；重试成功时任务不失败。"""
    await client.put("/api/v1/settings/ai", json={"timeout_seconds": 0.15})
    attempts = {"count": 0}

    async def flaky_understand(prompt: str) -> str:
        attempts["count"] += 1
        if attempts["count"] == 1:
            await asyncio.sleep(5)
        return json.dumps(
            {
                "summary": "重试后成功的素材理解",
                "key_points": ["要点一"],
                "key_data": [{"value": "42% 提升", "context": "顺序写速度提升 42%"}],
                "key_entities": ["SQLite"],
                "technical_details": ["WAL 模式"],
                "architecture": "分层架构",
                "advantages": ["简单"],
                "limitations": ["单机"],
                "recommended_angles": [{"name": "性能解读", "reason": "数据扎实"}],
                "target_audience": "后端开发者",
                "category": "tech_share",
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["understand"] = flaky_understand
    run_id, _task_id = await _create_run(client)
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert attempts["count"] >= 2
    rows = [s for s in run["stage_runs"] if s["stage_key"] == "understand"]
    assert len(rows) == 1 and rows[0]["status"] == "SUCCESS"
