"""开篇对象检查、元话语拦截与 suggestion 不改稿的回归测试。"""

from __future__ import annotations

from mediaflow.evidence import (
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
)
from mediaflow.generation.schemas import QualityIssue
from mediaflow.generation.stages.validation import (
    _meta_discourse_issues,
    _meta_discourse_phrases,
    _opening_subject_issues,
    _opening_subject_names,
    _revert_introduced_meta_paragraphs,
)
from mediaflow.quality.engine import build_fix_tasks


def _store() -> EvidenceStore:
    return EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-0001",
                source_id="src-1",
                source_url="https://github.com/rokartur/rscode",
                file_path="README.md",
                content=(
                    "项目名称：rokartur/rscode\n"
                    "官方一句话描述：Visual Studio Code, rebuilt in Rust\n"
                    "README 横幅定位：RSCode — Visual Studio Code, rebuilt in Rust"
                ),
                claim="项目方声称（官方定位）：Visual Studio Code, rebuilt in Rust",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                verification_status=VerificationStatus.UNVERIFIED,
                confidence=0.75,
                tags=["positioning", "readme", "official"],
                metadata={"positioning": True},
                collected_at="2026-01-01T00:00:00Z",
            )
        ]
    )


def test_opening_subject_missing_when_first_section_never_names_the_project():
    content = (
        "> 大家好，这里是**小奏技术**\n\n"
        "## 换台机器，半天就没了\n\n"
        "你花一下午调好的 VS Code 设置，换台新机器又要从头配一遍。\n\n"
        "所以真正的问题是工作流能不能跟着你走。\n\n"
        "## 它是什么：VS Code 用 Rust 重写\n\n"
        "RSCode 就是「Visual Studio Code, rebuilt in Rust」。\n"
    )
    assert _opening_subject_names(_store()) == ["rokartur/rscode", "rscode"]
    issues = _opening_subject_issues(content, _store())
    assert len(issues) == 1
    issue = issues[0]
    assert issue.code == "opening_subject_missing"
    assert issue.severity == "warning"
    assert issue.location == "开头"
    assert "rscode" in issue.message
    assert "RSCode" not in issue.excerpt

    fixed = content.replace(
        "所以真正的问题是工作流能不能跟着你走。",
        "所以真正的问题是工作流能不能跟着你走。RSCode 想解决的正是这件事，这篇就来看它值不值得试。",
    )
    assert _opening_subject_issues(fixed, _store()) == []


def test_opening_subject_check_skips_when_store_has_no_positioning():
    content = "## 开场\n\n没有定位证据的素材不做对象检查。\n"
    assert _opening_subject_issues(content, EvidenceStore(items=[])) == []
    assert _opening_subject_issues(content, None) == []


def test_meta_discourse_detects_reader_value_template_but_ignores_normal_prose():
    content = (
        "## 开场\n\n"
        "所以真正的问题是工作流能不能跟着你走。读完你能判断它是否适合你的日常扩展与快捷键组合。\n"
    )
    phrases = _meta_discourse_phrases(content)
    assert "读完你能" in phrases
    issues = _meta_discourse_issues(content)
    assert len(issues) == 1
    assert issues[0].code == "meta_discourse"
    assert issues[0].severity == "suggestion"
    assert "读完你能" in issues[0].message
    assert issues[0].excerpt

    normal = "## 开场\n\n换台机器就要重配一遍，这是很多人都会遇到的麻烦。RSCode 想解决它。\n"
    assert _meta_discourse_issues(normal) == []


def test_introduced_meta_paragraph_is_reverted_to_original():
    before = (
        "## 换台机器，半天就没了\n\n"
        "你花一下午调好的 VS Code 设置，换台新机器又要从头配一遍\n\n"
        "所以真正的问题是工作流能不能跟着你走，而不是跟着某台机器走\n\n"
        "## 它是什么\n\n"
        "RSCode 就是 VS Code 用 Rust 重写\n"
    )
    candidate = before.replace(
        "所以真正的问题是工作流能不能跟着你走，而不是跟着某台机器走",
        "所以真正的问题是工作流能不能跟着你走，而不是跟着某台机器走。"
        "读完你能判断它是否适合你的日常扩展与快捷键组合，以及值不值得现在迁移",
    )
    cleaned, reverted = _revert_introduced_meta_paragraphs(before, candidate)
    assert reverted == 1
    assert "读完你能判断" not in cleaned
    assert "所以真正的问题是工作流能不能跟着你走，而不是跟着某台机器走" in cleaned
    assert "RSCode 就是 VS Code 用 Rust 重写" in cleaned

    # 原文本来就有的元话语不触发回退（由 suggestion 提示人工处理）
    cleaned2, reverted2 = _revert_introduced_meta_paragraphs(candidate, candidate)
    assert reverted2 == 0
    assert cleaned2 == candidate


def test_suggestion_issues_do_not_trigger_model_rewrites():
    suggestion = QualityIssue(
        category="editorial",
        code="unclear_reader_value",
        severity="suggestion",
        location="全文",
        message="读者收益隐含在痛点中",
        fix_suggestion="补一句读者能判断什么",
        excerpt="所以真正的问题是……",
        revision_status="open",
    )
    warning = QualityIssue(
        category="editorial",
        code="opening_subject_missing",
        severity="warning",
        location="开头",
        message="开篇第一节没有出现文章对象",
        fix_suggestion="在第一节点名对象",
        excerpt="你花一下午调好的 VS Code 设置",
        revision_status="open",
    )
    issues, tasks = build_fix_tasks([suggestion, warning])
    actions = [task.action for task in tasks]
    assert actions == ["revise_editorial"]
    assert tasks[0].issue_ids == [warning.issue_id]
    by_code = {issue.code: issue for issue in issues}
    assert by_code["unclear_reader_value"].revision_status == "ignored"
    assert by_code["opening_subject_missing"].revision_status == "task_created"
