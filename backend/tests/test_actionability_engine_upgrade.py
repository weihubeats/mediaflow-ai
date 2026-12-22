"""Actionability Engine 验收：操作内容真实、完整、可执行，且不强迫所有文章写安装步骤。"""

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
from mediaflow.generation.text import count_words
from mediaflow.quality.actionability import verify_actionability
from mediaflow.quality.deterministic import (
    analyze_structure_quality,
    check_factual_rules,
)

FIXTURE = Path(__file__).parent / "fixtures" / "openidea_quality_regression.json"


def _store() -> EvidenceStore:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return EvidenceStore(items=[EvidenceItem(**item) for item in data["evidence"]])


def _ui_store() -> EvidenceStore:
    items = list(_store().items)
    items.append(
        EvidenceItem(
            evidence_id="ev-doc-ui",
            evidence_type="external_evidence",
            verification_status="verified",
            claim="官方文档说明插件入口",
            content="Open Settings > Plugins, enable the extension and restart the IDE.",
            source_url="https://docs.openidea.sh/plugins",
        )
    )
    return EvidenceStore(items=items)


def _content() -> str:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["content"]


def test_real_install_and_start_commands_are_verified_against_evidence():
    content = (
        "## 上手\n\n"
        "运行 `brew install --cask l0ng-ai/tap/openidea` 完成安装，"
        "再运行 `openidea-plugin new` 创建插件项目。"
    )
    report = verify_actionability(content, _store(), article_type="project_recommendation")
    assert report.passed is True
    assert report.issues == []
    commands = [item for item in report.items if item.action_type in {"install_command", "start_command"}]
    assert len(commands) == 2
    assert all(item.verification_status == "verified" for item in commands)
    assert all(item.source_evidence_ids for item in commands)
    assert all(item.verification_note for item in commands)
    assert all(item.command for item in commands)


def test_install_method_without_command_is_flagged_and_suggests_supported_command():
    content = "## 安装方式\n\n支持通过 Homebrew 安装，安装过程很直接。"
    report = verify_actionability(content, _store(), article_type="project_recommendation")
    assert report.passed is False
    assert any(item.verification_status == "missing" for item in report.items)
    issue = next(item for item in report.issues if item.code == "actionability_missing_command")
    assert issue.category == "editorial"
    assert issue.dimension == "practical_completeness"
    assert issue.gate_level == "WARNING"
    assert issue.revision_required is True
    assert "brew install --cask l0ng-ai/tap/openidea" in issue.fix_suggestion


def test_nonexistent_cli_command_is_not_presented_as_executable():
    content = "## 上手\n\n运行 `brew install --cask unknown/tap/fake` 即可开始使用。"
    report = verify_actionability(content, _store(), article_type="project_recommendation")
    item = next(item for item in report.items if item.command)
    assert item.verification_status == "unsupported"
    assert item.source_evidence_ids == []
    issue = next(item for item in report.issues if item.code == "actionability_unsupported_command")
    assert issue.severity == "warning"
    assert "没有素材证据支持" in issue.message
    assert report.passed is False


def test_invalid_or_unsourced_download_url_is_flagged():
    invalid = verify_actionability(
        "## 下载\n\n从 https:// 下载安装包。",
        _store(),
        article_type="project_recommendation",
    )
    invalid_item = next(item for item in invalid.items if item.action_type == "download_link")
    assert invalid_item.verification_status == "invalid"
    assert invalid.issues
    assert invalid.issues[0].code == "actionability_invalid_url"
    assert invalid.issues[0].gate_level == "BLOCKER"
    assert invalid.passed is False

    unsourced = verify_actionability(
        "## 下载\n\n从 https://openidea.example/download 下载安装包。",
        _store(),
        article_type="project_recommendation",
    )
    source_item = next(item for item in unsourced.items if item.action_type == "download_link")
    assert source_item.verification_status == "unsupported"
    assert source_item.source_evidence_ids == []
    assert any(item.code == "actionability_unsupported_download_link" for item in unsourced.issues)


def test_ui_path_from_official_docs_is_verified_and_unknown_path_is_flagged():
    verified = verify_actionability(
        "## 使用\n\n打开 Settings → Plugins，然后启用扩展。",
        _ui_store(),
        article_type="project_recommendation",
    )
    assert verified.issues == []
    ui_item = next(item for item in verified.items if item.action_type == "ui_path")
    assert ui_item.verification_status == "verified"
    assert "ev-doc-ui" in ui_item.source_evidence_ids
    assert verified.passed is True

    unknown = verify_actionability(
        "## 使用\n\n打开 Settings → Advanced → Experimental Features 启用选项。",
        _ui_store(),
        article_type="project_recommendation",
    )
    bad_item = next(item for item in unknown.items if item.action_type == "ui_path")
    assert bad_item.verification_status == "unsupported"
    issue = next(
        item for item in unknown.issues if item.code == "actionability_unsupported_ui_path"
    )
    assert "不存在的功能入口" in issue.message


def test_time_promise_without_evidence_is_flagged_and_keeps_steps_requirement():
    report = verify_actionability(
        "## 上手\n\n十分钟就能上手 OpenIDEA，体验非常快。",
        _store(),
        article_type="project_recommendation",
    )
    item = next(item for item in report.items if item.action_type == "time_promise")
    assert item.verification_status == "unverified"
    assert item.source_evidence_ids == []
    issue = next(item for item in report.issues if item.code == "actionability_unverified_time_promise")
    assert issue.dimension == "practical_completeness"
    assert issue.revision_required is True
    assert "可执行步骤" in issue.fix_suggestion


def test_article_without_practical_section_does_not_get_false_actionability_issues():
    content = (
        "## 项目定位\n\nOpenIDEA 用 Rust 编写，兼容 IntelliJ IDEA 的快捷键与工具窗口观察方式。\n\n"
        "## 技术分析\n\n从项目方 Benchmark 公布的数据看，打开项目为 0.9 秒，但口径仍需独立核验。"
    )
    for article_type in ("deep_analysis", "project_recommendation"):
        report = verify_actionability(content, _store(), article_type=article_type)
        assert report.items == []
        assert report.issues == []
        assert report.passed is True
        assert "策略" in report.summary


def test_tutorial_strategy_requires_commands_prerequisites_and_expected_result():
    report = verify_actionability(
        "## 开始\n\n运行 `brew install --cask l0ng-ai/tap/openidea`。",
        _store(),
        article_type="technical_tutorial",
    )
    codes = {item.code for item in report.issues}
    assert "actionability_missing_prerequisites" in codes
    assert "actionability_missing_expected_result" in codes
    assert any(item.code == "actionability_missing_prerequisites" for item in report.issues)
    detail = verify_actionability(
        "## 安装\n\n这里只说明支持 Homebrew，没有给出命令。",
        _store(),
        article_type="technical_tutorial",
    )
    assert "actionability_tutorial_missing_commands" in {item.code for item in detail.issues}


def test_quality_gate_reports_actionability_issues_and_manual_outcome():
    content = _content() + (
        "\n\n## 上手补充\n\n运行 `brew install --cask not/real`，十分钟就能上手。"
    )
    store = _store()
    profile = platform_profile_for("markdown_blog", None)
    revision = RevisionReport(
        content=content,
        title="OpenIDEA 值不值得试？",
        word_count=count_words(content),
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材",
                target_words=300,
                platform="markdown_blog",
            ),
            "author_profile": AuthorProfile(),
            "platform_profile": profile,
            "editorial_brief": EditorialBrief(
                target_reader="希望尝试新 IDE 的开发者",
                reader_problem="启动慢、内存占用高",
                reader_payoff="判断 OpenIDEA 是否值得试",
                core_message="保留 IDEA 工作流并降低启动与内存成本",
                article_angle="从项目方 Benchmark 与插件边界给判断",
                hook="OpenIDEA 值不值得试？",
            ),
            "article_outline": ArticleOutline(title="OpenIDEA 值不值得试？", sections=[]),
            "evidence_store": store,
            "factual_validation": check_factual_rules(content, store),
            "structural_validation": analyze_structure_quality(
                content,
                target_words=300,
                platform_profile=profile,
            ),
            "revision_report": revision,
        }
    )

    class Runtime:
        async def complete_json(self, prompt_key: str, variables: dict[str, Any]):
            if prompt_key in {"gen_editorial_quality", "gen_platform_quality"}:
                return {"summary": "无额外问题", "issues": []}, None
            return {"content": variables.get("article_content", ""), "fixed_issue_ids": [], "changes": []}, None

    report = asyncio.run(FinalQualityGateStage().run(inputs, Runtime()))
    assert report.actionability is not None
    assert report.actionability.issues
    assert any(
        item.verification_status == "unsupported"
        and item.action_type == "install_command"
        for item in report.actionability.items
    )
    assert any(item.verification_status == "unverified" for item in report.actionability.items)
    codes = {item.code for item in report.issues}
    assert "actionability_unsupported_command" in codes
    assert "actionability_unverified_time_promise" in codes
    action_issues = [
        item for item in report.issues if item.code.startswith("actionability_")
    ]
    assert all(item.dimension == "practical_completeness" for item in action_issues)
    assert all(item.gate_level == "WARNING" for item in action_issues)
    assert all(item.revision_status == "manual_required" for item in action_issues)
    assert all(item.attempts <= 2 for item in action_issues)
    assert report.manual_required_issue_ids
