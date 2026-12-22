"""Article Quality Engine 四层质量、Issue 修订任务与独立 Publishing Gate 验收。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from mediaflow.core.errors import ValidationError
from mediaflow.evidence.models import EvidenceItem, EvidenceStore
from mediaflow.generation.context import StageInputView
from mediaflow.generation.profiles import platform_profile_for
from mediaflow.generation.schemas import (
    ArticleOutline,
    AuthorProfile,
    EditorialBrief,
    FactualQualityReport,
    QualityReport,
    RevisionReport,
    StructuralQualityReport,
    TaskConfig,
)
from mediaflow.generation.stages.validation import (
    FinalQualityGateStage,
    StructuralValidationStage,
)
from mediaflow.generation.text import content_hash, count_words
from mediaflow.publishers.service import PublishService
from mediaflow.quality.deterministic import (
    analyze_structure_quality,
    check_factual_rules,
)
from tests.test_generation_core import _code_item, _long_article, _store
from tests.test_generation_pipeline import MANUAL_TEXT, wait_job

FIXTURE = Path(__file__).parent / "fixtures" / "openidea_quality_regression.json"


def _load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _fixture_store(data: dict) -> EvidenceStore:
    return EvidenceStore(items=[EvidenceItem(**item) for item in data["evidence"]])


def _brief() -> EditorialBrief:
    return EditorialBrief(
        target_reader="希望尝试新 IDE 的开发者",
        reader_problem="启动慢、内存占用高",
        reader_payoff="判断 OpenIDEA 是否值得试",
        core_message="保留 IDEA 工作流并降低启动与内存成本",
        article_angle="从项目方 Benchmark 与插件边界给判断",
        hook="OpenIDEA 值不值得试？",
    )


class QualityRuntime:
    def __init__(
        self,
        *,
        editorial_issues: list[dict] | None = None,
        platform_issues: list[dict] | None = None,
        fix_content: str | None = None,
        fixed_issue_ids: list[str] | None = None,
    ):
        self.editorial_issues = editorial_issues or []
        self.platform_issues = platform_issues or []
        self.fix_content = fix_content
        self.fixed_issue_ids = fixed_issue_ids or []
        self.calls: list[str] = []

    async def complete_json(self, prompt_key: str, variables: dict):
        self.calls.append(prompt_key)
        if prompt_key == "gen_editorial_quality":
            return {"summary": "编辑审查完成", "issues": self.editorial_issues}, None
        if prompt_key == "gen_platform_quality":
            return {"summary": "平台审查完成", "issues": self.platform_issues}, None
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


def _quality_inputs(
    content: str,
    store: EvidenceStore,
    *,
    target_words: int = 300,
    platform: str = "markdown_blog",
    factual: FactualQualityReport | None = None,
    structural: StructuralQualityReport | None = None,
) -> StageInputView:
    profile = platform_profile_for(platform, None)
    revision = RevisionReport(
        content=content,
        title="OpenIDEA 值不值得试？",
        word_count=count_words(content),
    )
    return StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材",
                target_words=target_words,
                platform=platform,
            ),
            "author_profile": AuthorProfile(),
            "platform_profile": profile,
            "editorial_brief": _brief(),
            "article_outline": ArticleOutline(title="OpenIDEA 值不值得试？", sections=[]),
            "evidence_store": store,
            "factual_validation": factual or check_factual_rules(content, store),
            "structural_validation": structural
            or analyze_structure_quality(
                content,
                target_words=target_words,
                platform_profile=profile,
            ),
            "revision_report": revision,
        }
    )


def test_openidea_fixed_regression_article_has_no_quality_issues():
    data = _load_fixture()
    store = _fixture_store(data)
    content = data["content"]
    assert not re.search(r"\b(?:fact|ev)[-_]\d+\b", content, re.IGNORECASE)
    assert "审稿意见" not in content and "修改建议" not in content

    factual = check_factual_rules(content, store)
    structural = analyze_structure_quality(
        content,
        target_words=data["target_words"],
        platform_profile=platform_profile_for(data["platform"], None),
    )
    assert factual.passed is True
    assert factual.issues == []
    assert factual.numbers_checked >= 4
    assert structural.passed is True
    assert structural.issues == []
    assert all(structural.checks.values())
    assert structural.table_count == 1

    # 固定回归文章通过完整质量门禁，四层全部 PASSED
    import asyncio

    report = asyncio.run(
        FinalQualityGateStage().run(
            _quality_inputs(content, store, target_words=data["target_words"]),
            QualityRuntime(),
        )
    )
    assert isinstance(report, QualityReport)
    assert report.status == "PASSED"
    assert report.blocked is False
    assert report.publishable is True
    assert report.requires_confirmation is False
    assert report.layers == {
        "factual": "PASSED",
        "editorial": "PASSED",
        "structural": "PASSED",
        "platform": "PASSED",
    }
    assert report.issues == []
    assert report.fix_tasks == []
    assert report.content_hash == content_hash(content)


def test_factual_rules_distinguish_official_claims_from_independent_measured_claims():
    data = _load_fixture()
    store = _fixture_store(data)
    measured = "## 数据\n\n经实测，打开项目 0.9 秒，内存占用 169 MB。"
    result = check_factual_rules(measured, store)
    codes = {issue.code for issue in result.issues}
    assert "official_claim_as_measured" in codes
    assert any(
        issue.code == "official_claim_as_measured" and issue.severity == "blocker"
        for issue in result.issues
    )
    # 明确写明项目方来源、且说明尚未独立实测时，不误报
    attributed = (
        "## 数据\n\n根据项目方 Benchmark 公布，打开项目 0.9 秒，内存占用 169 MB。"
        "这些数字尚未经过独立实测。"
    )
    clean = check_factual_rules(attributed, store)
    assert "official_claim_as_measured" not in {issue.code for issue in clean.issues}
    assert clean.passed is True


def test_factual_rules_detect_internal_ids_wrong_numbers_and_unit_mismatch():
    store = _fixture_store(_load_fixture())
    content = (
        "## 数据\n\n"
        "fact-001 与 [ev-0002] 显示打开项目 0.9 MB，另一个数字是 99%。"
    )
    result = check_factual_rules(content, store)
    codes = [issue.code for issue in result.issues]
    assert "internal_id_leak" in codes
    assert "unverified_number" in codes
    assert "number_unit_mismatch" in codes
    assert result.passed is False
    blockers = [issue for issue in result.issues if issue.severity == "blocker"]
    assert {"internal_id_leak", "unverified_number", "number_unit_mismatch"} <= {
        issue.code for issue in blockers
    }
    assert all(issue.location and issue.fix_suggestion for issue in result.issues)


def test_structural_quality_detects_broken_tables_unclosed_blocks_and_citations():
    store = _store([_code_item()])
    content = _long_article() + (
        "\n## 问题章节\n\n"
        "| a | b |\n| --- |\n| 1 | 2 |\n\n"
        ":::callout\n未闭合扩展块\n"
    )
    report = analyze_structure_quality(
        content,
        target_words=count_words(content),
        platform_profile=platform_profile_for("markdown_blog", None),
    )
    codes = {issue.code for issue in report.issues}
    assert "broken_table" in codes
    assert "unclosed_extension_block" in codes
    assert report.passed is False
    assert each_issue_has_required_fields(report.issues)
    # 确定性结构检查不调用模型
    import asyncio

    stage_inputs = _quality_inputs(
        content, store, platform="markdown_blog", factual=check_factual_rules(content, store)
    )

    class NoCall:
        async def complete_json(self, *args, **kwargs):
            raise AssertionError("结构质量检查不应调用模型")

    structural = asyncio.run(
        StructuralValidationStage().run(stage_inputs, NoCall())
    )
    assert structural.passed is False
    assert "broken_table" in {issue.code for issue in structural.issues}


def each_issue_has_required_fields(issues) -> bool:
    return all(
        issue.issue_id is not None
        and issue.location
        and issue.severity in {"blocker", "warning", "suggestion"}
        and issue.fix_suggestion
        and issue.revision_status in {
            "open",
            "task_created",
            "fixed",
            "manual_required",
            "unresolved",
        }
        for issue in issues
    )


def test_quality_engine_creates_fix_tasks_and_removes_internal_ids_deterministically():
    data = _load_fixture()
    store = _fixture_store(data)
    content = data["content"] + (
        "\n\n审稿意见：这句话需要修改。\n\n"
        "内部引用 fact-001 与 [ev-0002] 不应出现在正文，性能提升 99%。\n\n"
        "| a | b |\n| --- |\n| 1 | 2 |\n"
    )
    runtime = QualityRuntime(
        editorial_issues=[
            {
                "code": "review_tone",
                "severity": "warning",
                "location": "文末",
                "message": "出现审稿报告口吻",
                "fix_suggestion": "删除审稿意见式表达",
                "excerpt": "审稿意见：这句话需要修改。",
            }
        ]
    )
    import asyncio

    report = asyncio.run(
        FinalQualityGateStage().run(
            _quality_inputs(
                content,
                store,
                target_words=data["target_words"],
                platform=data["platform"],
                factual=check_factual_rules(content, store),
                structural=analyze_structure_quality(
                    content,
                    target_words=data["target_words"],
                    platform_profile=platform_profile_for(data["platform"], None),
                ),
            ),
            runtime,
        )
    )
    # 内部 ID 已被确定性修复，但错误数字/结构破坏仍必须阻止发布
    assert "fact-001" not in report.revised_content
    assert "ev-0002" not in report.revised_content
    assert report.status == "BLOCKED"
    assert report.blocked is True
    assert report.publishable is False
    assert any(issue.code == "internal_id_leak" for issue in report.issues)
    assert any(
        issue.code == "internal_id_leak" and issue.revision_status == "fixed"
        for issue in report.issues
    )
    assert any(issue.code == "unverified_number" for issue in report.blockers)
    assert all(issue.fix_suggestion for issue in report.issues)
    assert all(issue.location for issue in report.issues)
    assert all(issue.revision_status for issue in report.issues)
    assert report.fix_tasks
    for task in report.fix_tasks:
        assert task.category in {"factual", "editorial", "structural", "platform"}
        assert task.instruction
        assert task.issue_ids
        assert task.status in {
            "pending",
            "applied",
            "failed",
            "manual_required",
            "skipped",
        }
    assert any(task.action == "remove_internal_ids" for task in report.fix_tasks)
    assert any(task.action == "revise_editorial" for task in report.fix_tasks)
    assert any(task.category == "structural" for task in report.fix_tasks)
    assert "gen_quality_fix" in runtime.calls


def test_quality_fix_task_updates_content_and_marks_issue_fixed():
    data = _load_fixture()
    store = _fixture_store(data)
    content = data["content"] + "\n\n审稿意见：请补充说明。\n"
    fixed_content = data["content"]
    runtime = QualityRuntime(
        editorial_issues=[
            {
                "code": "review_tone",
                "severity": "warning",
                "location": "文末",
                "message": "出现审稿报告口吻",
                "fix_suggestion": "删除审稿意见式表达",
                "excerpt": "审稿意见：请补充说明。",
            }
        ],
        fix_content=fixed_content,
        fixed_issue_ids=["q-001"],
    )
    import asyncio

    report = asyncio.run(
        FinalQualityGateStage().run(
            _quality_inputs(
                content,
                store,
                target_words=data["target_words"],
                platform=data["platform"],
                factual=check_factual_rules(content, store),
                structural=analyze_structure_quality(
                    content,
                    target_words=data["target_words"],
                    platform_profile=platform_profile_for(data["platform"], None),
                ),
            ),
            runtime,
        )
    )
    assert report.status == "PASSED"
    assert report.blocked is False
    assert report.requires_confirmation is False
    assert report.revised_content.strip() == fixed_content.strip()
    assert report.content_hash == content_hash(report.revised_content)
    assert "审稿意见" not in report.revised_content
    editorial = next(task for task in report.fix_tasks if task.category == "editorial")
    assert editorial.action == "revise_editorial"
    assert editorial.status == "applied"
    assert editorial.changed is True
    assert any(
        issue.issue_id == "q-001" and issue.revision_status == "fixed"
        for issue in report.issues
    )


async def test_publication_gate_blocks_while_pipeline_run_is_succeeded(client, scripted_provider):
    scripted_provider.overrides["gen_factual_validation"] = json.dumps(
        {
            "claims": [
                {
                    "text": "文章中的性能承诺缺少证据",
                    "status": "unsupported",
                    "evidence_ids": [],
                    "note": "模拟事实错误",
                }
            ]
        },
        ensure_ascii=False,
    )
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 600,
            "platform": "wechat",
            "article_type": "project_recommendation",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    # Run 本身成功完成，质量门禁独立为 BLOCKED，两者不能混为一谈
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    report = job["artifacts"]["final_quality_gate"]
    assert report["status"] == "BLOCKED"
    assert report["blocked"] is True
    assert report["publishable"] is False
    assert job["final_article"]["gate_status"] == "BLOCKED"
    assert job["article_id"]
    assert job["artifacts"]["publishing"]["gate_status"] == "BLOCKED"
    assert job["artifacts"]["publishing"]["ready_to_publish"] is False
    assert any(
        issue["category"] == "factual" and issue["severity"] == "blocker"
        for issue in report["blockers"]
    )

    preview = (
        await client.post(
            "/api/v1/publish/preview",
            json={"article_id": job["article_id"], "platform": "wechat"},
        )
    ).json()
    assert preview["quality_report"]["status"] == "BLOCKED"
    assert preview["quality_status"] == "BLOCKED"
    assert preview["quality_gate"]["blocked"] is True
    assert preview["quality_gate"]["publishable"] is False
    assert preview["quality_gate"]["report_state"] == "valid"
    assert preview["quality_requires_confirmation"] is False
    # 事实/结构阻断即使确认也不能绕过
    with pytest.raises(ValidationError):
        PublishService._enforce_quality_gate(
            preview["quality_gate"], {"confirm_quality": True}
        )


async def test_editorial_warning_allows_manual_confirmation(client, scripted_provider):
    scripted_provider.overrides["gen_editorial_quality"] = json.dumps(
        {
            "summary": "编辑质量有问题",
            "issues": [
                {
                    "code": "repetition",
                    "severity": "warning",
                    "location": "全文",
                    "message": "存在重复解释",
                    "fix_suggestion": "删除重复段落",
                }
            ],
        },
        ensure_ascii=False,
    )
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "target_words": 600,
            "platform": "wechat",
            "article_type": "project_recommendation",
        },
    )
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    report = job["artifacts"]["final_quality_gate"]
    assert report["status"] == "WARNING"
    assert report["blocked"] is False
    assert report["requires_confirmation"] is True
    preview = (
        await client.post(
            "/api/v1/publish/preview",
            json={"article_id": job["article_id"], "platform": "wechat"},
        )
    ).json()
    assert preview["quality_status"] == "WARNING"
    assert preview["quality_gate"]["blocked"] is False
    assert preview["quality_gate"]["requires_confirmation"] is True
    assert preview["quality_requires_confirmation"] is True
    assert preview["quality_gate"]["report_state"] == "valid"
    # 一般风格问题需确认；确认后允许继续发布流程
    with pytest.raises(ValidationError):
        PublishService._enforce_quality_gate(preview["quality_gate"], {})
    confirmation = PublishService._enforce_quality_gate(
        preview["quality_gate"], {"confirm_quality": True}
    )
    assert confirmation["confirmed"] is True
    assert confirmation["report_status"] == "WARNING"
