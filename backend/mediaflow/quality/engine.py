"""Article Quality Engine：四层问题汇总、Issue 规范化、按问题类型生成修订任务。"""

from __future__ import annotations

import re

from mediaflow.generation.schemas import QualityFixTask, QualityIssue

CATEGORY_ORDER = ("factual", "editorial", "structural", "platform")
CATEGORY_LABELS = {
    "factual": "事实质量",
    "editorial": "编辑质量",
    "structural": "结构质量",
    "platform": "平台质量",
}

_INTERNAL_ID_BRACKET_RE = re.compile(
    r"[（(\[]\s*(?:fact|evidence|ev|src)[-_]\d+\s*[)）\]]",
    re.IGNORECASE,
)
_INTERNAL_ID_BARE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:fact|evidence|ev|src)[-_]\d+(?![A-Za-z0-9])",
    re.IGNORECASE,
)

_MODEL_FIXABLE_FACTUAL = {
    "unsupported_claim",
    "overclaimed_claim",
    "unsupported_inference",
    "official_claim_as_measured",
    "official_claim_unattributed",
}
_MANUAL_FACTUAL = {
    "no_evidence",
    "unverified_number",
    "number_unit_mismatch",
}
# 会驱动模型改写正文的动作：suggestion 级问题只提示，不交给模型改稿，
# 否则模型会为了「修复读者价值」在正文里塞进「读完你能判断……」这类大纲腔。
_MODEL_FIX_ACTIONS = {"fix_factual_claims", "revise_editorial", "revise_platform"}


def normalize_model_issues(
    raw_issues: object,
    category: str,
    *,
    default_code: str,
    allowed_severities: tuple[str, ...] = ("warning", "suggestion"),
) -> list[QualityIssue]:
    """把模型返回的宽松 issues 规范成 QualityIssue，禁止模型用风格问题阻断发布。"""
    if not isinstance(raw_issues, list):
        return []
    result: list[QualityIssue] = []
    for raw in raw_issues[:20]:
        if not isinstance(raw, dict):
            continue
        message = str(raw.get("message") or raw.get("description") or raw.get("problem") or "").strip()
        if not message:
            continue
        code = str(raw.get("code") or raw.get("type") or default_code).strip()
        code = re.sub(r"[^a-zA-Z0-9_\-]", "_", code)[:64] or default_code
        severity = str(raw.get("severity") or "warning").strip().lower()
        if category in {"editorial", "platform"} and severity == "blocker":
            severity = "warning"
        if severity not in allowed_severities + ("blocker",):
            severity = "warning"
        location = str(raw.get("location") or raw.get("section") or raw.get("paragraph") or "全文").strip()
        suggestion = str(
            raw.get("fix_suggestion")
            or raw.get("suggestion")
            or raw.get("fix")
            or raw.get("advice")
            or ""
        ).strip()
        if not suggestion:
            suggestion = (
                "删除或改写该处重复表达，保留信息增量" if "repeat" in code.lower()
                else "按质量审查意见修改该段落，保持事实不变"
            )
        result.append(
            QualityIssue(
                category=category,
                code=code,
                severity=severity,
                location=location[:120],
                message=message[:400],
                fix_suggestion=suggestion[:400],
                excerpt=str(raw.get("excerpt") or "")[:240],
                revision_status="open",
            )
        )
    return dedupe_issues(result)


def dedupe_issues(issues: list[QualityIssue]) -> list[QualityIssue]:
    result: list[QualityIssue] = []
    seen: set[tuple[str, str, str]] = set()
    for item in issues:
        key = (
            item.category,
            item.code,
            f"{item.location}|{item.message}|{item.excerpt}",
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def order_issues(issues: list[QualityIssue]) -> list[QualityIssue]:
    order = {key: index for index, key in enumerate(CATEGORY_ORDER)}
    severity_order = {"blocker": 0, "warning": 1, "suggestion": 2}
    return sorted(
        issues,
        key=lambda item: (
            order.get(item.category, 9),
            severity_order.get(item.severity, 9),
            item.code,
            item.location,
            item.message,
        ),
    )


def assign_issue_ids(issues: list[QualityIssue]) -> list[QualityIssue]:
    ordered = order_issues(issues)
    result: list[QualityIssue] = []
    for index, item in enumerate(ordered, start=1):
        result.append(item.model_copy(update={"issue_id": f"q-{index:03d}"}))
    return result


def _task_action(issue: QualityIssue) -> str:
    if issue.code == "internal_id_leak":
        # 内部 ID 泄漏无论来自事实层还是结构层，都走确定性删除
        return "remove_internal_ids"
    if issue.category == "factual":
        if issue.code in _MODEL_FIXABLE_FACTUAL:
            return "fix_factual_claims"
        return "verify_factual_numbers"
    if issue.category == "editorial":
        return "revise_editorial"
    if issue.category == "platform":
        return "revise_platform"
    return "repair_structure"


_ACTION_INSTRUCTIONS = {
    "remove_internal_ids": "删除正文中的 fact-xxx / ev-xxx 等内部 ID，保留面向读者的来源说明，不改事实与数字",
    "fix_factual_claims": "按事实质量 Issue 修正无依据推断、夸大表述或官方声明口径；不得新增证据外事实与数字",
    "verify_factual_numbers": "核对数字与证据，无法确认的数字不得保留；需要补充证据或人工核验",
    "revise_editorial": "按编辑质量 Issue 改善目标、角度、读者价值、观点清晰度、重复与审稿口吻，保持事实与作者风格",
    "revise_platform": "按平台质量 Issue 改善标题、开头、章节结构、移动端段落与结尾行动建议，保持事实不变",
    "repair_structure": "按结构质量 Issue 修复标题层级、表格、扩展块、Markdown 渲染、段落与图片位置",
}


def build_fix_tasks(issues: list[QualityIssue]) -> tuple[list[QualityIssue], list[QualityFixTask]]:
    """按问题类别/动作生成编辑任务，并给每条 Issue 写入修订状态与任务引用。"""
    buckets: dict[tuple[str, str], list[QualityIssue]] = {}
    for issue in issues:
        action = _task_action(issue)
        # suggestion 只作提示：不创建模型改稿任务，保持 revision_status=ignored 不进入待确认
        if issue.severity == "suggestion" and action in _MODEL_FIX_ACTIONS:
            continue
        buckets.setdefault((issue.category, action), []).append(issue)

    tasks: list[QualityFixTask] = []
    task_by_issue: dict[str, QualityFixTask] = {}
    for index, ((category, action), group) in enumerate(buckets.items(), start=1):
        task_id = f"fix-{index:03d}"
        manual = action in {"verify_factual_numbers", "repair_structure"}
        task = QualityFixTask(
            task_id=task_id,
            category=category,
            action=action,
            issue_ids=[item.issue_id for item in group],
            instruction=_ACTION_INSTRUCTIONS.get(action, "按质量问题修复"),
            status="manual_required" if manual else "pending",
        )
        tasks.append(task)
        for item in group:
            task_by_issue[item.issue_id] = task

    updated_issues = []
    for issue in issues:
        if (
            issue.severity == "suggestion"
            and _task_action(issue) in _MODEL_FIX_ACTIONS
        ):
            updated_issues.append(issue.model_copy(update={"revision_status": "ignored"}))
            continue
        task = task_by_issue.get(issue.issue_id)
        if task is None:
            updated_issues.append(issue)
            continue
        updated_issues.append(
            issue.model_copy(
                update={
                    "revision_task_id": task.task_id,
                    "revision_status": (
                        "manual_required" if task.status == "manual_required" else "task_created"
                    ),
                }
            )
        )
    return updated_issues, tasks


def remove_internal_ids(content: str) -> str:
    text = content or ""
    text = _INTERNAL_ID_BRACKET_RE.sub("", text)
    text = _INTERNAL_ID_BARE_RE.sub("", text)
    text = re.sub(r"[ \t]+([，。；：、])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text


def mark_task_result(
    issues: list[QualityIssue],
    tasks: list[QualityFixTask],
    *,
    task_id: str,
    status: str,
    fixed_issue_ids: list[str] | None = None,
    changed: bool = False,
    result: str = "",
    error: str = "",
) -> tuple[list[QualityIssue], list[QualityFixTask]]:
    fixed = set(fixed_issue_ids or [])
    new_issues: list[QualityIssue] = []
    for issue in issues:
        if issue.revision_task_id != task_id:
            new_issues.append(issue)
            continue
        if status == "applied":
            revision_status = "fixed" if (not fixed or issue.issue_id in fixed) else "unresolved"
        elif status == "manual_required":
            revision_status = "manual_required"
        elif status == "failed":
            revision_status = "unresolved"
        else:
            revision_status = issue.revision_status
        new_issues.append(issue.model_copy(update={"revision_status": revision_status}))
    new_tasks = [
        task.model_copy(
            update={
                "status": status if task.task_id == task_id else task.status,
                "changed": changed if task.task_id == task_id else task.changed,
                "result": result if task.task_id == task_id else task.result,
                "error": error if task.task_id == task_id else task.error,
            }
        )
        for task in tasks
    ]
    return new_issues, new_tasks


def unresolved(issues: list[QualityIssue]) -> list[QualityIssue]:
    return [
        issue
        for issue in issues
        if issue.revision_status not in {"fixed", "ignored", "confirmed"}
    ]


def summarize_status(issues: list[QualityIssue]) -> tuple[str, list[QualityIssue], list[QualityIssue], list[QualityIssue]]:
    open_issues = unresolved(issues)
    blockers = [item for item in open_issues if item.severity == "blocker"]
    warnings = [item for item in open_issues if item.severity == "warning"]
    suggestions = [item for item in open_issues if item.severity == "suggestion"]
    if blockers:
        status = "BLOCKED"
    elif warnings:
        status = "WARNING"
    else:
        status = "PASSED"
    return status, blockers, warnings, suggestions
