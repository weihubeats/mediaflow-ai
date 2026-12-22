"""Editorial Quality Engine 升级验收：10 维诊断、分级门禁与真实局部修订。

测试重点不是诊断函数返回了什么，而是 FinalQualityGateStage 的最终报告与正文：
修订前/后差异、事实台账保护、每问题最多 2 次尝试、已修复/未修复/需人工终态。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from mediaflow.evidence.models import EvidenceItem, EvidenceStore
from mediaflow.generation.context import StageInputView
from mediaflow.generation.profiles import platform_profile_for
from mediaflow.generation.schemas import (
    ArticleOutline,
    AuthorProfile,
    EditorialBrief,
    RevisionReport,
    TaskConfig,
)
from mediaflow.generation.stages.validation import FinalQualityGateStage
from mediaflow.generation.text import content_hash, count_words
from mediaflow.markdown.normalizer import normalize_markdown
from mediaflow.quality.deterministic import (
    analyze_structure_quality,
    check_factual_rules,
)

FIXTURE = Path(__file__).parent / "fixtures" / "openidea_quality_regression.json"


def _fixture() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _store() -> EvidenceStore:
    data = _fixture()
    return EvidenceStore(items=[EvidenceItem(**item) for item in data["evidence"]])


def _brief() -> EditorialBrief:
    return EditorialBrief(
        target_reader="希望尝试新 IDE 的开发者",
        reader_problem="启动慢、内存占用高",
        reader_payoff="判断 OpenIDEA 是否值得试",
        core_message="保留 IDEA 工作流并降低启动与内存成本",
        article_angle="从项目方 Benchmark 与插件边界给判断",
        hook="OpenIDEA 值不值得试？",
        author_conclusion=(
            "我的判断是：如果你重视 IDEA 操作习惯并愿意先验证插件预览能力，"
            "OpenIDEA 值得小范围试用。"
        ),
    )


class GateRuntime:
    def __init__(
        self,
        *,
        fix_content: str | None = None,
        fixed_issue_ids: list[str] | None = None,
        editorial_issues: list[dict[str, Any]] | None = None,
    ):
        self.fix_content = fix_content
        self.fixed_issue_ids = fixed_issue_ids or []
        self.editorial_issues = editorial_issues or []
        self.calls: list[str] = []

    async def complete_json(self, prompt_key: str, variables: dict[str, Any]):
        self.calls.append(prompt_key)
        if prompt_key == "gen_editorial_quality":
            return {"summary": "编辑审查完成", "issues": self.editorial_issues}, None
        if prompt_key == "gen_platform_quality":
            return {"summary": "平台审查完成", "issues": []}, None
        if prompt_key == "gen_quality_fix":
            return {
                "content": self.fix_content
                if self.fix_content is not None
                else variables.get("article_content", ""),
                "fixed_issue_ids": self.fixed_issue_ids,
                "changes": [],
                "notes": [],
            }, None
        return {}, None


def _inputs(content: str, *, article_type: str = "project_recommendation") -> StageInputView:
    store = _store()
    profile = platform_profile_for("markdown_blog", None)
    target_words = max(300, count_words(content))
    return StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材",
                target_words=target_words,
                platform="markdown_blog",
                article_type=article_type,
            ),
            "author_profile": AuthorProfile(),
            "platform_profile": profile,
            "editorial_brief": _brief(),
            "article_outline": ArticleOutline(title="OpenIDEA 值不值得试？", sections=[]),
            "evidence_store": store,
            "factual_validation": check_factual_rules(content, store),
            "structural_validation": analyze_structure_quality(
                content,
                target_words=target_words,
                platform_profile=profile,
            ),
            "revision_report": RevisionReport(
                content=content,
                title="OpenIDEA 值不值得试？",
                word_count=count_words(content),
            ),
        }
    )


def _run(content: str, runtime: GateRuntime | None = None, *, article_type: str = "project_recommendation"):
    return asyncio.run(
        FinalQualityGateStage().run(_inputs(content, article_type=article_type), runtime or GateRuntime())
    )


def _numbers(text: str) -> list[str]:
    import re

    return sorted(re.findall(r"\d+(?:\.\d+)?", text))


def test_fixed_openidea_regression_report_exposes_ten_dimensions_and_actionability():
    content = _fixture()["content"]
    report = _run(content)
    assert report.status == "PASSED"
    assert report.issues == []
    assert report.actionability is not None
    assert report.actionability.passed is True
    assert report.actionability.issues == []
    assert {item.action_type for item in report.actionability.items} >= {
        "install_command",
        "download_link",
    }
    assert all(item.verification_status == "verified" for item in report.actionability.items)
    assert [item.key for item in report.dimensions] == [
        "factual_accuracy",
        "section_increment",
        "duplicate_viewpoints",
        "source_expression_naturalness",
        "author_viewpoint_clarity",
        "reader_value",
        "practical_completeness",
        "technical_depth",
        "language_naturalness",
        "conclusion_validity",
    ]
    assert all(item.finding and item.suggested_action for item in report.dimensions)
    assert report.revised_content == content
    assert report.content_hash == content_hash(content)
    assert report.termination_reason == "no_issues"


def test_repeated_project_source_qualification_is_fixed_with_before_after_diff():
    base = _fixture()["content"]
    content = base + (
        "\n\n## 来源说明\n\n"
        "项目方声称插件 API 仍处于预览阶段，尚未经过独立实测，需要自行验证。"
        "项目方声称部分扩展点尚未稳定，需要自行验证。\n\n"
        "项目方声称预览能力需要按阶段评估，需要自行验证。"
    )
    report = _run(content, GateRuntime())
    assert report.revised_content != content
    assert "需要自行验证" in content
    assert report.revised_content.count("需要自行验证") < content.count("需要自行验证")
    assert "项目方声称" in content
    assert report.revised_content.count("项目方声称") < content.count("项目方声称")
    assert _numbers(report.revised_content) == _numbers(content)
    source_issue = next(
        item for item in report.issues if item.code == "quality_source_qualification_repetition"
    )
    assert source_issue.dimension == "source_expression_naturalness"
    assert source_issue.gate_level == "WARNING"
    assert source_issue.revision_status == "fixed"
    assert source_issue.attempts == 1
    attempt = next(item for item in report.revision_attempts if item.issue_id == source_issue.issue_id)
    assert attempt.changed is True
    assert attempt.before != attempt.after
    assert "before" in attempt.diff and "after" in attempt.diff
    assert source_issue.issue_id in report.fixed_issue_ids
    assert source_issue.issue_id not in report.manual_required_issue_ids
    outcome = next(item for item in report.outcomes if item.issue_id == source_issue.issue_id)
    assert outcome.status == "fixed"


def test_multi_section_repeated_recommendation_is_removed_locally():
    content = (
        "## 先给结论\n\n"
        "OpenIDEA 是一个用 Rust 编写的开源 IDE，兼容 IntelliJ IDEA 的快捷键、工具窗口与工作流，支持 60 多种语言。\n\n"
        "## 项目方公布的数据\n\n"
        "根据项目方 Benchmark 公布的数据，打开项目时 OpenIDEA 为 0.9 秒，IntelliJ IDEA 为 3.1 秒。\n\n"
        "内存占用方面，OpenIDEA 为 169 MB，IntelliJ IDEA 为 2011 MB。这些数字来自项目方公开材料，尚未经过独立实测。\n\n"
        "## 上手路径\n\n"
        "安装方式为 `brew install --cask l0ng-ai/tap/openidea`，官网 https://openidea.sh 提供下载。\n\n"
        "对希望保留 IDEA 操作习惯的开发者来说，OpenIDEA 值得优先试用。\n\n"
        "## 结论\n\n"
        "对希望保留 IDEA 操作习惯的开发者来说，OpenIDEA 值得优先试用。\n\n"
        "如果依赖稳定的插件生态，建议先在独立环境验证，再决定是否长期使用。\n\n"
        "我的判断是：如果你重视 IDEA 工作流，OpenIDEA 更适合小范围试用；"
        "读完你能判断它是否适合自己的插件生态，并据此安排下一步验证。\n\n"
        "在长期采用前，建议先核对团队对插件稳定性和维护成本的承受力，再决定是否迁移。"
    )
    report = _run(content, GateRuntime())
    assert content.count("OpenIDEA 值得优先试用") == 2
    assert report.revised_content != content
    assert report.revised_content.count("OpenIDEA 值得优先试用") == 1
    assert _numbers(report.revised_content) == _numbers(content)
    duplicate = next(
        item for item in report.issues if item.dimension == "duplicate_viewpoints"
    )
    assert duplicate.revision_status == "fixed"
    assert duplicate.attempts == 1
    assert duplicate.gate_level == "WARNING"
    assert duplicate.issue_id in report.fixed_issue_ids
    attempt = next(item for item in report.revision_attempts if item.issue_id == duplicate.issue_id)
    assert attempt.changed is True
    assert attempt.before != attempt.after
    assert report.termination_reason == "all_issues_fixed"


def test_opening_ending_repeat_is_rewritten_to_new_conclusion():
    data = _fixture()
    base = data["content"]
    opening = "OpenIDEA 试图把熟悉的 IDEA 工作流带到一个更轻量的 IDE 里。"
    first_para = "OpenIDEA 是一个用 Rust 编写的开源 IDE，兼容 IntelliJ IDEA 的快捷键、工具窗口与工作流，支持 60 多种语言。"
    last_para = "如果依赖稳定的插件生态，建议先在独立环境验证，再决定是否长期使用。"
    assert first_para in base and last_para in base
    content = base.replace(first_para, opening, 1).replace(last_para, opening, 1)
    report = _run(content, GateRuntime())
    assert report.revised_content != content
    assert report.revised_content.count(opening) == 1
    assert report.revised_content.rstrip().endswith("值得小范围试用。")
    assert _numbers(report.revised_content) == _numbers(content)
    issues = [
        item
        for item in report.issues
        if item.code == "quality_duplicate_opening_ending"
    ]
    assert issues and all(item.revision_status == "fixed" for item in issues)
    assert all(item.attempts == 1 for item in issues)
    assert any(
        item.changed and item.before != item.after for item in report.revision_attempts
    )
    assert not report.manual_required_issue_ids


def test_factually_correct_but_mechanical_expression_is_naturalized():
    content = _fixture()["content"] + (
        "\n\n综上所述，OpenIDEA 的启动与内存数据值得关注。"
        "值得注意的是，插件 API 仍处于预览阶段。"
        "综上所述，它更适合希望保留 IDEA 工作习惯的开发者。"
    )
    report = _run(content, GateRuntime())
    assert report.revised_content != content
    assert "综上所述" not in report.revised_content
    assert "值得注意的是" not in report.revised_content
    assert _numbers(report.revised_content) == _numbers(content)
    language_issues = [
        item for item in report.issues if item.code == "quality_language_mechanical"
    ]
    assert language_issues
    assert all(item.revision_status == "fixed" for item in language_issues)
    assert all(item.gate_level == "WARNING" for item in language_issues)
    assert any(item.changed for item in report.revision_attempts)
    assert report.actionability is not None and report.actionability.passed is True


def test_factually_incorrect_but_natural_expression_is_blocked_not_rewritten():
    content = _fixture()["content"] + (
        "\n\n打开项目只需 0.1 秒，这个结果来自独立实测，并且可以直接用于生产。"
        "它完全兼容所有插件生态，没有任何限制。"
    )
    runtime = GateRuntime()
    report = _run(content, runtime)
    assert report.revised_content.strip() == normalize_markdown(content).normalized.strip()
    assert report.status == "BLOCKED"
    assert report.blocked is True
    assert report.publishable is False
    blockers = [item for item in report.blockers if item.severity == "blocker"]
    assert blockers
    assert any(item.category == "factual" for item in blockers)
    assert any(item.code in {"unverified_number", "official_claim_as_measured"} for item in blockers)
    assert all(item.gate_level == "BLOCKER" for item in blockers)
    assert report.fixed_issue_ids == []
    assert report.manual_required_issue_ids
    assert any(
        item.code in {"unverified_number", "official_claim_as_measured"}
        for item in report.outcomes
        if item.status == "manual_required"
    )
    assert not any(item.code == "quality_language_mechanical" for item in report.issues)
    assert report.termination_reason == "manual_required_remaining"


def test_section_without_independent_value_gets_local_revision_not_whole_rewrite():
    base = _fixture()["content"]
    duplicated = "根据项目方 Benchmark 公布的数据，打开项目时 OpenIDEA 为 0.9 秒，IntelliJ IDEA 为 3.1 秒。"
    content = base + (
        "\n\n## 重复章节\n\n"
        + duplicated
        + "\n\n这些数字来自项目方公开材料，尚未经过独立实测。"
    )
    replacement = (
        "在插件扩展能力上，OpenIDEA 的 API 仍处于预览阶段，部分扩展点尚未稳定；"
        "我的判断是：如果你的工作流依赖成熟插件生态，应先把预览阶段风险纳入选型，"
        "再决定是否小范围试用。"
    )
    # 模型只返回目标章节局部修订，其他段落保持原样
    def fixed_content(variables: dict[str, Any]) -> str:
        article = str(variables.get("article_content") or "")
        heading_at = article.find("## 重复章节")
        if heading_at < 0:
            return article
        return article[:heading_at] + "## 重复章节\n\n" + replacement
    class LocalRuntime(GateRuntime):
        async def complete_json(self, prompt_key: str, variables: dict[str, Any]):
            self.calls.append(prompt_key)
            if prompt_key == "gen_editorial_quality":
                return {"summary": "编辑审查完成", "issues": []}, None
            if prompt_key == "gen_platform_quality":
                return {"summary": "平台审查完成", "issues": []}, None
            if prompt_key == "gen_quality_fix":
                return {
                    "content": fixed_content(variables),
                    "fixed_issue_ids": [],
                    "changes": [],
                    "notes": [],
                }, None
            return {}, None

    runtime = LocalRuntime()
    report = _run(content, runtime)
    assert report.revised_content != content
    assert replacement in report.revised_content
    assert "## 重复章节" in report.revised_content
    # 其他章节与数字事实保持不变（局部修订，不是整篇重写）
    assert "## 项目方公布的数据" in report.revised_content
    assert set(_numbers(report.revised_content)) == set(_numbers(content))
    section_issues = [
        item for item in report.issues if item.dimension == "section_increment"
    ]
    assert section_issues
    assert any(item.revision_status == "fixed" for item in section_issues)
    assert all(item.gate_level == "WARNING" for item in section_issues)
    assert any(item.changed and item.before != item.after for item in report.revision_attempts)
    assert "gen_quality_fix" in runtime.calls
    # 最多 2 次自动修订
    assert all(item.attempts <= 2 for item in report.issues)
    assert report.revision_rounds <= 2
