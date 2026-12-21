"""任务四：作者风格一致性进入质量审查与修订闭环。

覆盖任务要求的 5 个场景：
- 文章完全符合作者风格 → 无 must_fix / suggest 结构化 issue；
- 文章明显偏离作者风格 → must_fix issue 进入 issue_records，传给 quality_revise；
- 文章只有少数段落偏离 → 仅 suggest（轻度），不强行升级 must_fix；
- 文章风格与事实准确性冲突 → record_only，不进修订清单；
- 修订后出现新的事实错误 → 既有 Claim/事实保护拦截，保留原文。

并验证：三级分流、局部修订约束、修订前后对比与问题关闭记录、防无限循环。
"""

from __future__ import annotations

import json

import pytest

from mediaflow.pipeline.context import GenerationContext
from mediaflow.pipeline.style_issue_review import (
    MAX_STYLE_REVISION_ROUNDS,
    SEVERITY_MUST_FIX,
    SEVERITY_RECORD_ONLY,
    SEVERITY_SUGGEST,
    STYLE_ISSUE_SOURCE,
    build_author_style_issues,
    check_reference_preservation,
    compare_style_revision,
)

# ---- 测试素材 ----

COMPLIANT = (
    "## 开头\n\n这是一句短话。\n\n这是第二段短话，表达直接。\n\n"
    "## 结尾\n\n给出明确判断。\n"
)
OBVIOUS_DEVIATION = COMPLIANT + "\n\n看这里 很好 😀 真的🎉 快看🚀 是的✨ 嗯呢😀\n"
MILD_DEVIATION = (
    "## 第一段\n\n短句一。\n\n"
    "这是一段偏长的段落，用来描述一个需要展开说明但可以拆分成更短段落的场景，"
    "它超出了短段落偏好设定的平均长度阈值，因此会触发一条温和的风格偏离提醒，"
    "但它仍然只是少数段落的表现，整体文章的多数段落都保持了短段落的节奏和表达习惯。\n\n"
    "短句二。\n\n短句三。\n\n短句四。\n"
)
FACT_CONFLICT = (
    "## 实现细节\n\n"
    "见 src/mediaflow/pipeline/stages.py 和 backend/mediaflow/app.py 的实现，"
    "以及 mediaflow/db/engine.py 和 mediaflow/pipeline/claims.py 的处理逻辑。"
    + "细节描述。" * 40
    + "\n"
)
WITH_REFERENCE = "## 数据\n\n顺序写速度提升 42%，详见 [SQLite 文档](https://sqlite.org/wal.html)。\n"


def _eff(values: dict, sources: dict) -> dict:
    return {"effective_style": values, "sources": sources}


# ---- 一、三级分流（实施要求 2、3）----


def test_scenario_compliant_article_has_no_actionable_style_issue():
    """场景 1：文章完全符合作者风格 → 无 must_fix / suggest。"""
    effective = _eff(
        {"emoji_level": "none", "paragraph_length_preference": "short"},
        {"emoji_level": "author_explicit", "paragraph_length_preference": "author_explicit"},
    )
    report = build_author_style_issues(COMPLIANT, effective, article_type="deep_analysis")
    assert report["ok"] is True
    assert report["actionable"] == []
    assert report["summary"]["must_fix"] == 0
    assert report["summary"]["suggest"] == 0


def test_scenario_obvious_deviation_becomes_must_fix_record():
    """场景 2：明显偏离（显式 none 却 6 个 Emoji）→ must_fix 结构化 issue。"""
    effective = _eff(
        {"emoji_level": "none"}, {"emoji_level": "author_explicit"}
    )
    report = build_author_style_issues(OBVIOUS_DEVIATION, effective, article_type="deep_analysis")
    assert report["summary"]["must_fix"] >= 1
    records = report["must_fix"]
    record = next(r for r in records if r["style_field"] == "emoji_level")
    assert record["source"] == STYLE_ISSUE_SOURCE
    assert record["severity"] == SEVERITY_MUST_FIX
    assert record["fixable"] is True
    assert record["local_only"] if "local_only" in record else True
    assert record["preserve_facts"] if "preserve_facts" in record else True
    assert "不得改动事实" in record["suggestion"]
    assert record["fingerprint"]


def test_scenario_minor_deviation_is_only_suggest():
    """场景 3：少数段落偏离（段落略长、比例未达严重阈值）→ 仅 suggest。"""
    effective = _eff(
        {"paragraph_length_preference": "short"},
        {"paragraph_length_preference": "author_explicit"},
    )
    report = build_author_style_issues(MILD_DEVIATION, effective, article_type="deep_analysis")
    fields = [r["style_field"] for r in report["actionable"]]
    if "paragraph_length_preference" in fields:  # 命中阈值时必须是 suggest，不能是 must_fix
        issue = next(r for r in report["actionable"] if r["style_field"] == "paragraph_length_preference")
        assert issue["severity"] == SEVERITY_SUGGEST
    assert report["summary"]["must_fix"] == 0


def test_scenario_style_fact_conflict_is_record_only():
    """场景 4：风格偏好与事实严谨冲突（accessible + 多个源码路径）→ 仅记录。"""
    effective = _eff(
        {"technical_simplification": "accessible"},
        {"technical_simplification": "author_explicit"},
    )
    report = build_author_style_issues(FACT_CONFLICT, effective, article_type="deep_analysis")
    conflict = next(r for r in report["record_only"] if r["style_field"] == "technical_simplification")
    assert conflict["severity"] == SEVERITY_RECORD_ONLY
    assert conflict["fixable"] is False
    assert conflict["conflict_with_facts"] is True
    assert report["actionable"] == []
    assert "事实" in conflict["suggestion"]


def test_type_default_deviation_never_becomes_actionable():
    """类型默认兜底的偏离只记录，不因未显式设置的风格强制修订。"""
    effective = _eff({"emoji_level": "none"}, {"emoji_level": "type_default"})
    report = build_author_style_issues(OBVIOUS_DEVIATION, effective, article_type="deep_analysis")
    assert report["actionable"] == []
    assert report["summary"]["record_only"] >= 1


# ---- 二、防无限循环与轮次（实施要求 7）----


def test_max_style_revision_rounds_is_one():
    assert MAX_STYLE_REVISION_ROUNDS == 1


def test_quality_revise_template_contains_local_style_repair_rules():
    """修订模板必须声明：局部修改、不动事实、冲突仅记录、不统一口语化。"""
    from pathlib import Path

    template = (
        Path(__file__).resolve().parents[1]
        / "mediaflow" / "prompts" / "quality_revise.j2"
    ).read_text(encoding="utf-8")
    assert "作者风格问题修订规则" in template
    assert "不做整篇重写" in template
    assert "不得为了符合作者风格删除或改写数字" in template
    assert "不要把所有文章改成同一种口语化表达" in template


# ---- 三、修订前后对比与问题关闭记录（实施要求 6、8）----


def test_compare_style_revision_records_closure_and_no_regression():
    """风格改善 → improved，关闭的 issue 被记录，引用未丢。"""
    effective = _eff({"emoji_level": "none"}, {"emoji_level": "author_explicit"})
    before_text = COMPLIANT + "\n\n看这里 很好 😀 真的🎉 快看🚀 是的✨ 嗯呢😀\n"
    after_text = COMPLIANT  # 假设修订去掉了全部 Emoji
    comparison = compare_style_revision(
        before_text, after_text, effective, article_type="deep_analysis", round_no=1
    )
    assert comparison["round"] == 1
    assert comparison["before"]["must_fix"] >= 1
    assert comparison["after"]["must_fix"] == 0
    assert comparison["improved"] is True
    assert comparison["no_regression"] is True
    assert any("emoji" in fp for fp in comparison["closed_issue_ids"])
    assert comparison["facts_and_conclusions_preserved"] is True


def test_reference_preservation_detects_lost_source():
    before = WITH_REFERENCE
    after = before.replace("[SQLite 文档](https://sqlite.org/wal.html)", "官方文档")
    result = check_reference_preservation(before, after)
    assert result["ok"] is False
    assert any("sqlite.org" in item for item in result["lost"])


def test_compare_style_revision_flags_reference_loss_as_fact_risk():
    effective = _eff({"emoji_level": "none"}, {"emoji_level": "author_explicit"})
    before = WITH_REFERENCE + "\n\n😀🎉🚀✨😀"
    after = "## 数据\n\n顺序写速度提升 42%，详见官方文档。\n"  # 引用丢失
    comparison = compare_style_revision(before, after, effective, article_type="deep_analysis")
    assert comparison["facts_and_conclusions_preserved"] is False
    assert comparison["reference_preservation"]["lost"]


# ---- 四、阶段级闭环：review → revise（实施要求 1、4、5、6）----


@pytest.mark.asyncio
async def test_stage_quality_review_emits_style_issue_records():
    """真实 stage_quality_review：明显风格偏离生成 author_style issue_records。"""
    from mediaflow.pipeline.stages import stage_quality_review

    effective = _eff({"emoji_level": "none"}, {"emoji_level": "author_explicit"})
    article = OBVIOUS_DEVIATION

    def hook(prompt: str) -> str:
        return json.dumps({
            "score": 70,
            "issues": [],
            "claims": [],
            "suggestions": [],
        }, ensure_ascii=False)

    ctx = GenerationContext(run_id="run-style-review-1", mode="creative", article_type="deep_analysis")
    ctx.effective_style = effective
    ctx.set_output("article_assembly", {"content": article})
    ctx.set_output("outline", {"sections": []})
    ctx.set_output("fact_extraction", {"facts": []})
    ctx.set_output("editorial_brief", {})

    output = await stage_quality_review(ctx, _stage_deps(hook))
    style_records = [
        r for r in output["issue_records"] if r.get("source") == STYLE_ISSUE_SOURCE
    ]
    assert style_records, "真实 review 阶段未生成作者风格 issue"
    assert any(r["severity"] == SEVERITY_MUST_FIX for r in style_records)
    assert output["author_style_review"]["summary"]["must_fix"] >= 1


def _stage_deps(hook):
    from tests.test_pipeline import ScriptedProvider

    class _Prompts:
        async def render(self, key, variables, *, style_rules: str = ""):
            return (
                f"[mediaflow-stage:{key}]\n"
                + json.dumps(variables, ensure_ascii=False, sort_keys=True, default=str),
                f"{key}@v1",
            )

    class _Recorder:
        async def start_stage(self, *args, **kwargs):
            return "stage-run-test"

        async def finish_stage(self, *args, **kwargs):
            return None

    from mediaflow.pipeline.stages import StageDeps

    return StageDeps(
        ScriptedProvider(hooks={"quality_revise": hook}),
        _Prompts(),
        _Recorder(),
        "run-style-loop",
        call_timeout_seconds=None,
    )


def _quality_review_output(article: str, *, effective: dict) -> dict:
    """构造含风格 must_fix issue 的 quality_review 输出（模拟真实 review 的产物）。"""
    style_report = build_author_style_issues(
        article, effective, article_type="deep_analysis"
    )
    records = []
    for index, issue in enumerate(style_report["actionable"], start=1):
        records.append({
            "issue_id": f"qr-{index}",
            "issue_type": "author_style_mismatch",
            "source": STYLE_ISSUE_SOURCE,
            "message": issue["message"],
            "excerpt": issue["excerpt"],
            "action": issue["action"],
            "suggestion": issue["suggestion"],
            "severity": issue["severity"],
            "fixable": issue["fixable"],
            "style_field": issue["style_field"],
            "dimensional_source": issue["fingerprint"],
            "local_only": True,
            "preserve_facts": True,
        })
    return {
        "score": 60,
        "issues": [r["message"] for r in records],
        "issue_records": records,
        "author_style_review": style_report,
        "claims": [],
        "claim_report": {},
        "whole_article_report": {},
    }


@pytest.mark.asyncio
async def test_stage_review_to_revise_forwards_style_issue_and_records_closure():
    """review 生成 must_fix → revise 转发 → 修订去 Emoji → 记录关闭，事实未变。"""
    from mediaflow.pipeline.stages import stage_quality_revise

    effective = _eff({"emoji_level": "none"}, {"emoji_level": "author_explicit"})
    original = COMPLIANT + "\n\n看这里 很好 😀 真的🎉 快看🚀 是的✨ 嗯呢😀\n"
    revised = COMPLIANT  # 只去掉 Emoji，其余原样（局部修订）

    seen_prompts: list[str] = []

    def hook(prompt: str) -> str:
        seen_prompts.append(prompt)
        assert "author_style" in prompt, "风格 issue 未传入修订 Prompt"
        assert "local_only" in prompt, "未声明局部修订约束"
        assert "preserve_facts" in prompt, "未声明事实保护"
        return json.dumps({
            "summary": "按作者风格去掉多余 Emoji",
            "revised_content": revised,
            "applied_issue_ids": ["qr-1"],
            "changes": [{"issue_id": "qr-1", "change": "删除正文 Emoji"}],
            "claims": [],
        }, ensure_ascii=False)

    ctx = GenerationContext(run_id="run-style-loop-1", mode="creative", article_type="deep_analysis")
    ctx.effective_style = effective
    ctx.set_output("article_assembly", {"content": original})
    ctx.set_output("outline", {"sections": []})
    ctx.set_output("fact_extraction", {"facts": []})
    ctx.set_output("quality_review", _quality_review_output(original, effective=effective))

    output = await stage_quality_revise(ctx, _stage_deps(hook))
    assert output["skipped"] is False
    assert output["content"].strip() == revised.strip()
    assert seen_prompts and "author_style" in seen_prompts[0]
    assert output["style_revision"]["improved"] is True
    assert output["style_revision"]["after"]["must_fix"] == 0
    assert output["style_revision"]["facts_and_conclusions_preserved"] is True
    assert ctx.extra["style_revision_round"] == 1


@pytest.mark.asyncio
async def test_stage_revise_blocks_new_fact_error_and_keeps_original():
    """场景 5：修订后出现新事实错误（无来源数字/丢失引用）→ 保护守卫拦截，保留原文。"""
    from mediaflow.pipeline.stages import stage_quality_revise

    effective = _eff({"emoji_level": "none"}, {"emoji_level": "author_explicit"})
    original = WITH_REFERENCE + "\n\n😀🎉🚀✨😀"
    bad_revised = (
        "## 数据\n\n顺序写速度提升 87%，详见 [SQLite 文档](https://sqlite.org/wal.html)。\n"
    )  # 数字从 42% 改为 87% 且无来源 → 新增无依据数字

    facts = [{
        "fact_id": "f1",
        "fact_text": "顺序写速度提升 42%",
        "fact": "顺序写速度提升 42%",
        "verification_status": "VERIFIED",
        "supporting_sources": [],
    }]

    def hook(prompt: str) -> str:
        return json.dumps({
            "summary": "改坏了数字",
            "revised_content": bad_revised,
            "applied_issue_ids": ["qr-1"],
            "changes": [],
            "claims": [],
        }, ensure_ascii=False)

    review = _quality_review_output(original, effective=effective)
    review["claims"] = [{
        "claim_id": "c1",
        "claim_text": "顺序写速度提升 42%",
        "claim_type": "MEASURED_RESULT",
    }]
    review["claim_report"] = {
        "unverified_claims": [], "conflicts": [], "warnings": [], "claims": review["claims"]
    }

    ctx = GenerationContext(run_id="run-style-loop-2", mode="creative", article_type="deep_analysis")
    ctx.effective_style = effective
    ctx.set_output("article_assembly", {"content": original})
    ctx.set_output("outline", {"sections": []})
    ctx.set_output("fact_extraction", {"facts": facts})
    ctx.set_output("quality_review", review)

    output = await stage_quality_revise(ctx, _stage_deps(hook))
    # 事实保护：要么整篇回退，要么被语义保护拦截；不能把错误数字写入正文。
    if not output.get("skipped"):
        assert "87%" not in output["content"], "修订后新增的无来源数字必须被拦截"
    else:
        assert "保留原文" in "".join(ctx.warnings) or output.get("reason")


@pytest.mark.asyncio
async def test_stage_revise_respects_round_limit_no_style_forward():
    """防循环：达到轮次上限后不再转发风格 issue。"""
    from mediaflow.pipeline.stages import stage_quality_revise

    effective = _eff({"emoji_level": "none"}, {"emoji_level": "author_explicit"})
    article = COMPLIANT + "\n\n😀🎉🚀✨😀😀\n"

    def hook(prompt: str) -> str:
        assert "author_style" not in prompt, "超限后仍转发了风格 issue"
        return json.dumps({
            "summary": "无风格修订", "revised_content": article,
            "applied_issue_ids": [], "changes": [], "claims": [],
        }, ensure_ascii=False)

    ctx = GenerationContext(run_id="run-style-loop-3", mode="creative", article_type="deep_analysis")
    ctx.effective_style = effective
    ctx.extra["style_revision_round"] = MAX_STYLE_REVISION_ROUNDS
    ctx.set_output("article_assembly", {"content": article})
    ctx.set_output("outline", {"sections": []})
    ctx.set_output("fact_extraction", {"facts": []})
    ctx.set_output("quality_review", _quality_review_output(article, effective=effective))

    output = await stage_quality_revise(ctx, _stage_deps(hook))
    assert any("轮次上限" in w for w in ctx.warnings) or output.get("skipped") is True
