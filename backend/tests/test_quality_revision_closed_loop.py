"""任务四：质量修订闭环回归。

覆盖：
1. 内部事实 ID 识别 + 定向清理，且不误删正常数字/版本号/代码；
2. fact-13 这类内部编号不再被事实守卫当作硬数字；
3. 事实保护失败按段落回退，不整篇跳过质量修订；
4. 质量审查问题进入修订（重复段落可被修订）且记录修复状态；
5. 修订改变事实必须被事实守卫拦截；
6. 最终仍有严重问题（内部 fact ID 泄漏）阻止自动发布。
"""

from __future__ import annotations

import json
import re

from mediaflow.deai.snapshot import extract_snapshot
from mediaflow.pipeline.claims import _numbers, claim_aware_snapshot_check
from mediaflow.quality.fact_guard_repair import repair_fact_guard_violations
from mediaflow.quality.final_audit import run_final_audit
from mediaflow.quality.internal_fact_id import (
    find_internal_fact_ids,
    strip_internal_fact_ids,
)
from mediaflow.quality.publish_gate import (
    GATE_BLOCKED,
    REPORT_STATE_VALID,
    evaluate_publish_quality_gate,
)

# ---------------------------------------------------------------------------
# 1-2. 内部 fact ID 隔离与正常数字保护
# ---------------------------------------------------------------------------


def test_internal_fact_id_cleanup_keeps_normal_numbers_and_code():
    content = (
        "内存占用 169MB，速度提升 42%（fact-1），版本 v2.3.1。\n\n"
        "启动耗时 0.9 秒，详见 fact-13；配置写法见 `fact-2`。\n\n"
        "示例链接 https://example.com/fact-9 保持不变。"
    )
    assert find_internal_fact_ids(content) == ["fact-1", "fact-13"]
    result = strip_internal_fact_ids(content)
    cleaned = result["content"]
    assert result["changed"] is True
    assert result["removed"] == ["fact-1", "fact-13"]
    # 内部 ID 被清理（正文/括号引用），但代码与 URL 原样保留
    assert "（fact-1）" not in cleaned
    assert "详见 fact-13" not in cleaned
    assert "`fact-2`" in cleaned
    assert "https://example.com/fact-9" in cleaned
    # 正常数字、版本号不得误删
    assert "169MB" in cleaned
    assert "42%" in cleaned
    assert "v2.3.1" in cleaned
    assert "0.9 秒" in cleaned
    assert "()" not in cleaned and "（）" not in cleaned


def test_fact_id_numbers_are_not_treated_as_hard_facts():
    snapshot = extract_snapshot("内存 169MB，速度提升 42%（详见 fact-13）")
    assert any(token.startswith("169") for token in snapshot.numbers)
    assert "13" not in snapshot.numbers
    assert "18" not in _numbers("进度参见 fact-18，内存 2011MB")

    # 修订只是去掉了内部 ID 引用：不得误判「数字丢失」
    passed, failures, _warnings = claim_aware_snapshot_check(
        "速度提升 42%，详见 fact-13。",
        "速度提升 42%，这个结论来自基准测试。",
        [],
        {},
    )
    assert passed is True
    assert failures == []


def test_added_number_warning_parses_comma_separated_tokens():
    original = "内存占用 169MB。"
    revised = "内存占用 169MB，启动 0.9 秒，关闭 3.1 秒。"
    facts = [
        {"fact_text": "启动 0.9 秒", "source_excerpt": "启动 0.9 秒", "verification_status": "VERIFIED"},
        {"fact_text": "关闭 3.1 秒", "source_excerpt": "关闭 3.1 秒", "verification_status": "VERIFIED"},
    ]
    passed, failures, warnings = claim_aware_snapshot_check(original, revised, facts, {})
    assert passed is True
    assert failures == []
    assert any("已由事实清单/原文支持" in item for item in warnings)

    # 真正没有来源的新数字仍必须拦截
    passed2, failures2, _w2 = claim_aware_snapshot_check(
        original, "内存占用 169MB，启动 0.9 秒，关闭 3.1 秒。", facts[:1], {}
    )
    assert passed2 is False
    assert any("修订新增无来源事实（数字）" in item and "3.1" in item for item in failures2)


# ---------------------------------------------------------------------------
# 3. 段落级事实回退：不因一个事实丢失整篇失败
# ---------------------------------------------------------------------------


def test_fact_guard_repair_only_reverts_guilty_block():
    original = (
        "## 一\n\n内存占用 169MB。\n\n"
        "## 二\n\n速度提升 42%。\n\n"
        "## 三\n\n默认开启 WAL 模式。"
    )
    revised = (
        "## 一\n\n内存占用 169MB，比同类更轻。\n\n"
        "## 二\n\n速度提升 99%。\n\n"
        "## 三\n\n默认开启 WAL 模式。"
    )
    report = {
        "introduced_numbers": ["99%"],
        "fact_guard_failures": ["数字丢失: 42%", "修订新增无来源事实（数字）： 99%"],
        "introduced_risky_claims": [],
    }
    result = repair_fact_guard_violations(original, revised, report, stage="quality_revise")
    assert result["changed"] is True
    assert result["repairs"]
    assert "速度提升 42%" in result["content"]
    assert "99%" not in result["content"]
    # 另一段合法的润色被保留
    assert "比同类更轻" in result["content"]
    actions = {item["action"] for item in result["repairs"]}
    assert "revert_block_to_original" in actions


def test_fact_guard_repair_handles_new_inserted_block():
    original = "## 一\n\n默认开启 WAL 模式。\n\n## 二\n\n内存占用 169MB。"
    revised = (
        "## 一\n\n默认开启 WAL 模式。\n\n"
        "## 二\n\n内存占用 169MB。\n\n"
        "实测延迟 3.1 秒，远快于同类产品。"
    )
    report = {
        "introduced_numbers": ["3.1"],
        "fact_guard_failures": ["修订新增无来源事实（数字）： 3.1"],
        "introduced_risky_claims": [],
    }
    result = repair_fact_guard_violations(original, revised, report)
    assert result["changed"] is True
    assert "3.1" not in result["content"]
    assert "169MB" in result["content"]
    assert result["repairs"][0]["action"] == "remove_inserted_block"


# ---------------------------------------------------------------------------
# 集成测试：质量修订闭环
# ---------------------------------------------------------------------------


async def _post_and_wait(client, payload: dict) -> dict:
    resp = await client.post("/api/v1/pipeline/runs", json=payload)
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    import asyncio

    deadline = asyncio.get_event_loop().time() + 40.0
    while asyncio.get_event_loop().time() < deadline:
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run.get("status") in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
        await asyncio.sleep(0.05)
    raise AssertionError("run 超时未结束")


def _writing_hook_factory(numbers: str = "内存占用 169MB，速度提升 42%"):
    def hook(prompt: str) -> str:
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        return f"### {title}\n\n{numbers}，默认开启 WAL 模式。"

    return hook


def _review_hook(issues: list[str]):
    def hook(prompt: str) -> str:
        return json.dumps(
            {"score": 6.5, "issues": issues, "suggestions": ["按质量建议修订"]},
            ensure_ascii=False,
        )

    return hook


async def test_pipeline_scrubs_internal_fact_id_and_keeps_numbers(
    client, scripted_provider
):
    # 写作输出故意带入内部 fact ID
    scripted_provider.hooks["writing"] = _writing_hook_factory(
        "内存占用 169MB，速度提升 42%（fact-1），默认开启 WAL 模式"
    )

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        return json.dumps(
            {
                "summary": "清理内部事实 ID",
                "revised_content": content,
                "applied_issue_ids": ["qr-1"],
                "changes": [],
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["quality_review"] = _review_hook(["正文出现内部事实 ID"])
    scripted_provider.hooks["quality_revise"] = revise_hook
    run = await _post_and_wait(
        client,
        {
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。内存占用 169MB，速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    assert run["status"] == "SUCCESS", run.get("error_message")
    final = run["stage_outputs"]["final_validation"]
    content = final["content"]
    assert "fact-1" not in content
    assert "169MB" in content
    assert "42%" in content
    assert any(
        "内部事实 ID" in warning
        for warning in (run["stage_outputs"].get("_warnings") or [])
    )
    assert all(
        issue.get("issue_type") != "internal_fact_id" for issue in final["final_audit"]["issues"]
    )


async def test_quality_revise_keeps_other_fixes_when_one_paragraph_breaks_fact(
    client, scripted_provider
):
    scripted_provider.hooks["writing"] = _writing_hook_factory(
        "内存占用 169MB，速度提升 42%"
    )

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        # 一个段落改坏数字（42% → 四十），同时新增一个合法的编辑段落
        revised = content.replace("42%", "四十") + "\n\n这段补充了上手步骤：先安装再运行。"
        return json.dumps(
            {
                "summary": "精简表达并补上手步骤",
                "revised_content": revised,
                "applied_issue_ids": ["qr-1"],
                "changes": [],
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["quality_review"] = _review_hook(["重复表达较多"])
    scripted_provider.hooks["quality_revise"] = revise_hook
    run = await _post_and_wait(
        client,
        {
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。内存占用 169MB，速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    assert run["status"] == "SUCCESS", run.get("error_message")
    revise = run["stage_outputs"]["quality_revise"]
    assert revise["skipped"] is False
    assert revise.get("fact_guard_repairs")
    assert "42%" in revise["content"]
    assert "四十" not in revise["content"]
    assert "这段补充了上手步骤" in revise["content"]
    statuses = revise["issue_statuses"]
    assert statuses and statuses[0]["issue_id"] == "qr-1"
    assert statuses[0]["status"] == "fixed"
    assert revise["issue_status_summary"]["fixed"] == 1


async def test_quality_revise_applies_repetition_fix_and_tracks_status(
    client, scripted_provider
):
    def writing_hook(prompt: str) -> str:
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        return (
            f"### {title}\n\n"
            "这个工具把速度提升了 42%，默认开启 WAL 模式。\n\n"
            "这个工具把速度提升了 42%，默认开启 WAL 模式。"
        )

    scripted_provider.hooks["writing"] = writing_hook

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        duplicate = (
            "这个工具把速度提升了 42%，默认开启 WAL 模式。\n\n"
            "这个工具把速度提升了 42%，默认开启 WAL 模式。"
        )
        assert duplicate in content
        revised = content.replace(duplicate, "这个工具把速度提升了 42%，默认开启 WAL 模式。")
        return json.dumps(
            {
                "summary": "删除重复段落",
                "revised_content": revised,
                "applied_issue_ids": ["qr-1"],
                "changes": [],
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["quality_review"] = _review_hook(["段落大量重复"])
    scripted_provider.hooks["quality_revise"] = revise_hook
    run = await _post_and_wait(
        client,
        {
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    assert run["status"] == "SUCCESS", run.get("error_message")
    revise = run["stage_outputs"]["quality_revise"]
    assert revise["skipped"] is False
    assert revise["applied_issue_ids"] == ["qr-1"]
    duplicated = "这个工具把速度提升了 42%，默认开启 WAL 模式。\n\n这个工具把速度提升了 42%，默认开启 WAL 模式。"
    assert duplicated not in revise["content"]
    assert revise["content"].count("这个工具把速度提升了 42%") == 4
    assert revise["issue_statuses"][0]["status"] == "fixed"
    final = run["stage_outputs"]["final_validation"]
    assert final["issue_statuses"]["items"][0]["issue_id"] == "qr-1"


async def test_quality_revise_blocks_fact_change(client, scripted_provider):
    scripted_provider.hooks["writing"] = _writing_hook_factory(
        "内存占用 169MB，速度提升 42%"
    )

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        revised = content.replace("42%", "99%")
        return json.dumps(
            {
                "summary": "放大性能数字",
                "revised_content": revised,
                "applied_issue_ids": ["qr-1"],
                "changes": [],
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["quality_review"] = _review_hook(["表达不够自然"])
    scripted_provider.hooks["quality_revise"] = revise_hook
    run = await _post_and_wait(
        client,
        {
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。内存占用 169MB，速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    assert run["status"] == "SUCCESS", run.get("error_message")
    revise = run["stage_outputs"]["quality_revise"]
    # 唯一被改动的段落回退后等价原文 → 修订被拦截，不得落稿
    assert revise["skipped"] is True
    assert revise["reason"] == "fact_guard_failed"
    assert revise["fact_failures"]
    assert "42%" in revise["content"]
    assert "99%" not in revise["content"]
    assert revise["issue_statuses"][0]["status"] == "unfixable"
    assert "99%" not in run["stage_outputs"]["final_validation"]["content"]


# ---------------------------------------------------------------------------
# 6. 最终仍存在内部 ID 泄漏必须阻止自动发布
# ---------------------------------------------------------------------------


def test_publish_gate_blocks_when_internal_fact_id_survives_final_audit():
    content = "## 性能\n\n内存占用 169MB（fact-1），速度提升 42%。\n"
    audit = run_final_audit(content)
    assert audit["ok"] is False
    gate = evaluate_publish_quality_gate(
        creation_source="manual",
        report_state={
            "state": REPORT_STATE_VALID,
            "report": {"id": "r-1", "round": 1, "version_no": 1, "overall_score": 90.0, "grade": "A"},
            "report_body": {"overall_score": 90.0, "grade": "A", "issues": []},
            "latest_report": None,
            "stale_count": 0,
        },
        reference_report={"blockers": 0, "warnings": 0, "issues": []},
        content=content,
        final_audit=audit,
    )
    assert gate["status"] == GATE_BLOCKED
    assert gate["blocked"] is True
    assert gate["can_publish"] is False
    assert any(item["code"] == "internal_fact_id_leak" for item in gate["blockers"])
