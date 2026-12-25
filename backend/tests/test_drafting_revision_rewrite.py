"""Article Drafting 分章节生成与 Editorial Revision 多任务事实保护验收测试。"""

from __future__ import annotations

import json

from mediaflow.evidence.models import (
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
)
from mediaflow.generation.editorial_tasks import EDITORIAL_TASKS
from mediaflow.generation.fact_ledger import (
    apply_fact_protected_revision,
    build_fact_ledger,
    extract_fact_signals,
)
from mediaflow.generation.schemas import DraftSection, FactLedgerEntry
from tests.test_generation_pipeline import MANUAL_TEXT, wait_job


def _evidence_store() -> EvidenceStore:
    return EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-official",
                source_id="src-1",
                source_url="https://example.com/readme",
                file_path="README.md",
                content="打开项目 0.9 秒，比传统 IDE 快 10 倍，内存占用 169 MB。",
                claim="项目方公布：打开项目 0.9 秒，比传统 IDE 快 10 倍，内存占用 169 MB。",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                verification_status=VerificationStatus.UNVERIFIED,
                confidence=0.6,
                line_range=(1, 2),
                collected_at="2026-01-01T00:00:00Z",
            ),
            EvidenceItem(
                evidence_id="ev-source",
                source_id="src-1",
                source_url="https://example.com/repo",
                file_path="src/index.py",
                content="def build_index():\n    return 'hnsw'",
                claim="源码实现：build_index 使用 HNSW 索引（src/index.py:1-2）",
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                verification_status=VerificationStatus.VERIFIED,
                confidence=0.9,
                line_range=(1, 2),
                collected_at="2026-01-01T00:00:00Z",
            ),
        ]
    )


def _ledger_for(claim: str) -> list[FactLedgerEntry]:
    signals = extract_fact_signals(claim)
    return [
        FactLedgerEntry(
            fact_id="fact-001",
            original_claim=claim,
            evidence_ids=["ev-official"],
            criticality="critical",
            allowed_rewrites=["允许调整事实周围的表达，不改变事实信号"],
            section_id="sec-1",
            paragraph_index=1,
            **signals,
        )
    ]


def test_fact_ledger_builds_structured_entries_from_draft_and_evidence():
    section = DraftSection(
        id="sec-1",
        index=1,
        title="数据对比",
        content=(
            "据项目方公布，打开项目 0.9 秒，比传统 IDE 快 10 倍，内存占用 169 MB。\n\n"
            "源码实现中 build_index 使用 HNSW 索引。"
        ),
        evidence_ids=["ev-official", "ev-source"],
    )
    ledger = build_fact_ledger([section], _evidence_store())
    assert ledger
    official = next(item for item in ledger if "0.9" in item.original_claim)
    assert official.fact_id.startswith("fact-")
    assert "ev-official" in official.evidence_ids
    assert official.criticality == "critical"
    assert "0.9" in official.numbers and "169" in official.numbers
    assert official.units
    assert "传统 IDE" in official.comparison_objects
    assert official.source_qualifiers
    assert official.allowed_rewrites
    assert any("整篇文字相似" not in rule for rule in official.allowed_rewrites)
    assert any("数字" in rule and "单位" in rule for rule in official.allowed_rewrites)
    # Fact Ledger 只存结构化事实，不复制整段范文/全文
    assert len(official.original_claim) < 200


def test_fact_ledger_detects_all_fact_signal_changes_and_reverts_paragraph_locally():
    original = (
        "据项目方公布，打开项目 0.9 秒，比传统 IDE 快 10 倍，可能适合小团队，不能保证所有场景。"
    )
    revised_bad = (
        "打开项目 1.2 毫秒，比所有 IDE 快 100 倍，一定适合所有场景，可以保证效果。"
    )
    original_second = "如果每天都会用到，可以先从一个小项目试用。"
    revised_second = "如果你每天都会用到，不妨先拿一个小项目试用。"
    ledger = _ledger_for(original)
    result = apply_fact_protected_revision(
        f"{original}\n\n{original_second}",
        f"{revised_bad}\n\n{revised_second}",
        ledger,
        task="language_polish",
    )
    kinds = {item["kind"] for item in result.violations}
    assert {"number_changed", "unit_changed", "comparison_changed", "conclusion_expanded",
            "source_qualifier_lost", "negation_changed"} <= kinds
    assert result.reverted_count == 1
    assert original in result.content
    assert revised_bad not in result.content
    assert revised_second in result.content
    assert result.changed is True
    for violation in result.violations:
        assert violation["reason"]
        assert violation["fact_id"] == "fact-001"
        assert violation["reverted"] is True


def test_fact_ledger_protects_deletion_and_new_numbers():
    original = "据项目方公布，打开项目 0.9 秒，比传统 IDE 快 10 倍。"
    ledger = _ledger_for(original)
    # 删除含事实的段落 → 回退
    result = apply_fact_protected_revision(original, "", ledger, task="deduplication")
    assert result.content == original
    assert any(item["kind"] == "fact_removed" for item in result.violations)
    # 新增不存在的数字 → 丢弃新增段落
    inserted = "这一段新增了 999 倍提升。"
    result2 = apply_fact_protected_revision(
        original, f"{original}\n\n{inserted}", ledger, task="language_polish"
    )
    assert inserted not in result2.content
    assert any(item["kind"] == "unsupported_new_number" for item in result2.violations)
    # 允许调整事实周围的表达：只改写不涉及事实信号的句子可保留
    good = "据项目方公布，打开项目 0.9 秒，比传统 IDE 快 10 倍。对开发者来说，这种体验很直接。"
    result3 = apply_fact_protected_revision(original, good, ledger, task="language_polish")
    assert result3.content == good
    assert result3.violations == []


async def test_drafting_is_per_section_and_revision_runs_seven_tasks(
    client, scripted_provider
):
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 900,
            "word_mode": "target",
            "platform": "wechat",
            "article_type": "project_recommendation",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    artifacts = job["artifacts"]
    outline_sections = artifacts["outline_generation"]["sections"]
    draft = artifacts["article_drafting"]
    assert len(draft["sections"]) == len(outline_sections)
    assert len(draft["fact_ledger"]) > 0

    draft_calls = next(
        row for row in job["stage_runs"] if row["stage_key"] == "article_drafting"
    )["trace"]["calls"]
    assert len(draft_calls) == len(outline_sections)
    for call, outline_section, section in zip(
        draft_calls, outline_sections, draft["sections"], strict=True
    ):
        variables = call["variables_snapshot"]
        assert call["prompt_id"] == "gen_article_drafting"
        assert variables["section_id"] == outline_section["id"]
        assert variables["section_title"] == outline_section["section_title"]
        assert variables["section_index"] == outline_section["index"]
        assert variables["writing_goal"]
        assert variables["section_target_reader"]
        assert variables["key_message"] == outline_section["key_message"]
        assert variables["evidence_ids"] == outline_section["evidence_ids"]
        assert variables["word_budget"] > 0
        assert variables["section_context"]
        assert variables["previous_section"] is not None
        assert variables["next_section"] is not None
        assert "【本章可用证据清单】" in call["rendered_prompt"]
        assert "官方声明" in call["rendered_prompt"]
        assert "README 声称" in call["rendered_prompt"]
        assert section["id"] == outline_section["id"]
        assert section["writing_goal"] == variables["writing_goal"]
        assert section["target_reader"] == variables["section_target_reader"]
        assert section["key_message"] == outline_section["key_message"]
        assert section["evidence_ids"] == outline_section["evidence_ids"]
        assert section["word_budget"] == variables["word_budget"]
        assert section["context"] == variables["section_context"]
        assert section["previous_section"] == variables["previous_section"]
        assert section["next_section"] == variables["next_section"]
        # fact_ids 与事实账本按 section_id 严格对应：有事实条目的章节必须回填，
        # 没有数字/来源限定等事实信号的章节（如纯定位描述）允许为空。
        expected_fact_ids = [
            entry["fact_id"]
            for entry in draft["fact_ledger"]
            if entry["section_id"] == section["id"]
        ]
        assert section["fact_ids"] == expected_fact_ids

    assert any(section["fact_ids"] for section in draft["sections"])
    assert {entry["fact_id"] for entry in draft["fact_ledger"]} == {
        fact_id for section in draft["sections"] for fact_id in section["fact_ids"]
    }

    for entry in draft["fact_ledger"]:
        for field in (
            "fact_id",
            "original_claim",
            "evidence_ids",
            "criticality",
            "allowed_rewrites",
        ):
            assert field in entry
        assert entry["fact_id"]
        assert entry["original_claim"]
        assert entry["criticality"] in {"critical", "important", "normal"}
        assert entry["allowed_rewrites"]

    revision = artifacts["editorial_revision"]
    assert len(revision["task_results"]) == len(EDITORIAL_TASKS) == 7
    assert [item["task"] for item in revision["task_results"]] == [
        task["key"] for task in EDITORIAL_TASKS
    ]
    for task_result in revision["task_results"]:
        assert task_result["label"]
        assert task_result["changes"]
        for change in task_result["changes"]:
            assert change["range"]
            assert change["reason"]
        assert task_result["status"] in {"success", "partial", "no_change", "failed"}

    revision_calls = next(
        row for row in job["stage_runs"] if row["stage_key"] == "editorial_revision"
    )["trace"]["calls"]
    assert len(revision_calls) == 7
    assert [call["variables_snapshot"]["edit_task_key"] for call in revision_calls] == [
        task["key"] for task in EDITORIAL_TASKS
    ]
    for call in revision_calls:
        variables = call["variables_snapshot"]
        assert variables["edit_task_label"]
        assert variables["edit_task_instruction"]
        assert variables["fact_ledger"]
        assert "Fact Ledger" in call["rendered_prompt"]
        assert "修改范围" in call["rendered_prompt"]
        assert "修改原因" in call["rendered_prompt"]
    assert "2 倍" in revision["content"]
    assert revision["content"] != draft["content"] or revision["task_results"]


async def test_revision_task_failure_rolls_back_only_bad_paragraph(client, scripted_provider):
    def override(prompt: str) -> str:
        if "任务 key：language_polish" not in prompt:
            start = prompt.find("<<<ARTICLE>>>")
            end = prompt.find("<<<END_ARTICLE>>>", start)
            content = prompt[start + len("<<<ARTICLE>>>") : end].strip()
            task = prompt.split("任务 key：", 1)[1].splitlines()[0].strip()
            return json.dumps(
                {
                    "task": task,
                    "content": content,
                    "changes": [
                        {
                            "range": "无改动",
                            "description": "保留当前内容",
                            "reason": "当前任务无需修改",
                        }
                    ],
                },
                ensure_ascii=False,
            )
        start = prompt.find("<<<ARTICLE>>>")
        end = prompt.find("<<<END_ARTICLE>>>", start)
        content = prompt[start + len("<<<ARTICLE>>>") : end].strip()
        changed = content.replace("2 倍", "3 倍", 1).replace(
            "先看一个很具体的场景", "先看一个具体场景", 1
        )
        return json.dumps(
            {
                "task": "language_polish",
                "content": changed,
                "changes": [
                    {
                        "range": "第一段",
                        "description": "润色开场句",
                        "reason": "减少口语冗余",
                    },
                    {
                        "range": "数据段落",
                        "description": "调整数据表达",
                        "reason": "语言更紧凑",
                    },
                ],
            },
            ensure_ascii=False,
        )

    scripted_provider.overrides["gen_editorial_revision"] = override
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 900,
            "word_mode": "target",
            "platform": "wechat",
            "article_type": "project_recommendation",
        },
    )
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    revision = job["artifacts"]["editorial_revision"]
    assert "3 倍" not in revision["content"]
    assert "2 倍" in revision["content"]
    assert "先看一个具体场景" in revision["content"]
    language = next(
        item for item in revision["task_results"] if item["task"] == "language_polish"
    )
    assert language["status"] == "partial"
    assert language["failed_changes"]
    assert language["violations"]
    assert any(
        violation["kind"] == "number_changed"
        for violation in language["violations"]
    )
    assert revision["failed_changes"]
    assert any(
        item["reason"] for item in revision["failed_changes"] if item["task"] == "language_polish"
    )



async def test_title_optimization_updates_final_title_with_range_and_reason(
    client, scripted_provider
):
    def override(prompt: str) -> str:
        start = prompt.find("<<<ARTICLE>>>")
        end = prompt.find("<<<END_ARTICLE>>>", start)
        content = prompt[start + len("<<<ARTICLE>>>") : end].strip()
        task = prompt.split("任务 key：", 1)[1].splitlines()[0].strip()
        payload: dict[str, object] = {
            "task": task,
            "content": content,
            "changes": [
                {
                    "range": "文章标题",
                    "description": "优化标题",
                    "reason": "提升阅读吸引力",
                }
            ],
        }
        if task == "title_optimization":
            payload["title"] = "开源项目推荐：这个工具值得你试一次吗"
        return json.dumps(payload, ensure_ascii=False)

    scripted_provider.overrides["gen_editorial_revision"] = override
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 900,
            "word_mode": "target",
            "platform": "wechat",
            "article_type": "project_recommendation",
        },
    )
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    revision = job["artifacts"]["editorial_revision"]
    assert revision["title"] == "开源项目推荐：这个工具值得你试一次吗"
    # 最终发布标题以 TitleSet 标题引擎的选定候选为准；修订器改题仍保留在 revision 产物中。
    title_set = job["artifacts"]["title_set"]
    selected = next(
        item for item in title_set["candidates"]
        if item["id"] == title_set["selected_candidate_id"]
    )
    assert job["final_article"]["title"] == selected["title"]
    assert job["final_article"]["title_candidate_id"] == selected["id"]
    title_task = next(
        item for item in revision["task_results"] if item["task"] == "title_optimization"
    )
    assert any(change["range"] == "文章标题" and change["reason"] for change in title_task["changes"])
