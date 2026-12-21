"""发布前质量门禁：读取最新有效质量报告，统一预览与正式发布的质量校验。

设计要点：
- 只认「内容指纹匹配当前文章」且状态有效的质量报告（EVALUATED / REVISED / ACCEPTED）；
  文章重新编辑后旧报告 content_hash 不再匹配，只能作为 stale 记录，绝不当作最新有效报告；
- 问题分三级：
  * blocker（阻断，不可通过确认绕过）：严重事实问题、必须修复的 critical/需重生成问题、
    参考来源 BLOCKER；
  * warning（需手动确认并记录）：非事实类 major 问题、参考来源 WARNING、低分报告、
    AI/采集来源缺少报告、报告已过期/被拒绝；
  * suggestion（仅提示，不阻断）：minor/info 问题、风格一致性/个人风格偏好；
- 普通风格偏好（style_consistency 维度）永远只作为 suggestion，不阻断发布；
- 没有质量报告时按文章来源决定策略：manual/import 允许发布并提示建议评估；
  ai/pipeline/trending/source 必须手动确认（confirm_quality），不假设全部通过。
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.models.article import (
    CREATION_SOURCE_IMPORT,
    CREATION_SOURCE_MANUAL,
)
from mediaflow.models.quality import (
    STATUS_ACCEPTED,
    STATUS_EVALUATED,
    STATUS_REJECTED,
    STATUS_REVISED,
    QualityReport,
)

GATE_PASSED = "passed"
GATE_NEEDS_CONFIRMATION = "needs_confirmation"
GATE_BLOCKED = "blocked"

REPORT_STATE_VALID = "valid"
REPORT_STATE_MISSING = "missing"
REPORT_STATE_STALE = "stale"
REPORT_STATE_REJECTED = "rejected"

VALID_REPORT_STATUSES = (STATUS_EVALUATED, STATUS_REVISED, STATUS_ACCEPTED)
ALLOW_WITHOUT_REPORT_SOURCES = (CREATION_SOURCE_MANUAL, CREATION_SOURCE_IMPORT)

STYLE_DIMENSION = "style_consistency"
FACT_DIMENSION = "factual_accuracy"
PLATFORM_DIMENSION = "platform_reading_experience"

# 明确阻断发布的问题类型（与严重度无关）：
# 内部 fact ID 泄漏、Markdown 无法正常渲染、无效/伪造关键引用。
INTERNAL_ID_TYPES = frozenset({
    "internal_fact_id",
    "internal_fact_id_leak",
    "fact_id_leak",
})
MARKDOWN_RENDER_TYPES = frozenset({
    "markdown_unrenderable",
    "markdown_error",
    "unclosed_code_fence",
    "unclosed_directive",
    "malformed_link",
    "malformed_image",
    "escaped_heading",
    "escaped_link",
    "escaped_image",
    "table_separator_invalid",
    "table_missing_separator",
    "unclosed_admonition",
    "stray_directive_close",
    "empty_article",
    "heading_missing_space",
})
REFERENCE_BLOCKER_TYPES = frozenset({
    "invalid_reference",
    "reference_blocker",
    "reference_error",
    "placeholder_reference_url",
    "orphan_reference",
    "missing_url",
    "invalid_url",
    "pseudo_source",
    "file_path_not_found",
    "file_path_url_mismatch",
    "title_target_mismatch",
    "line_out_of_range",
    "citation_line_out_of_range",
    "fact_line_out_of_range",
    "invalid_line_range",
    "invalid_line_number",
    "line_anchor_mismatch",
    "duplicate_reference_section",
    "duplicate_reference",
})

TIER_BLOCKER = "blocker"
TIER_WARNING = "warning"
TIER_SUGGESTION = "suggestion"

LOW_SCORE_THRESHOLD = 60.0


def hash_content(content: str) -> str:
    """与 QualityService 评估时使用的正文指纹保持一致（sha256）。"""
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _report_meta(row: QualityReport) -> dict:
    return {
        "id": row.id,
        "round": row.round,
        "revision_depth": row.revision_depth,
        "status": row.status,
        "overall_score": row.overall_score,
        "grade": row.grade,
        "version_no": row.version_no,
        "content_hash": row.content_hash,
        "base_content_hash": row.base_content_hash,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "accepted_at": _iso(row.accepted_at),
    }


async def load_latest_valid_quality_report(
    session_factory: async_sessionmaker[AsyncSession],
    article_id: str,
    content_hash: str,
) -> dict[str, Any]:
    """查找当前文章内容对应的最新有效质量报告。

    返回：
    - state: valid / stale / rejected / missing
    - report: 有效报告元信息（仅 valid 时有）
    - report_body: 有效报告正文（仅 valid 时内部使用）
    - latest_report: 最新一条报告元信息（含过期/被拒绝报告，用于追溯）
    - stale_count: 与当前内容指纹不一致的报告数量
    """
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(QualityReport)
                .where(QualityReport.article_id == article_id)
                .order_by(QualityReport.round.desc(), QualityReport.created_at.desc())
            )
        ).scalars().all()
        if not rows:
            return {
                "state": REPORT_STATE_MISSING,
                "report": None,
                "report_body": None,
                "latest_report": None,
                "stale_count": 0,
            }
        latest_meta = _report_meta(rows[0])
        matched = [row for row in rows if (row.content_hash or "") == content_hash]
        stale_count = len(rows) - len(matched)
        if not matched:
            return {
                "state": REPORT_STATE_STALE,
                "report": None,
                "report_body": None,
                "latest_report": latest_meta,
                "stale_count": stale_count,
            }
        latest_match = matched[0]
        if latest_match.status == STATUS_REJECTED:
            return {
                "state": REPORT_STATE_REJECTED,
                "report": None,
                "report_body": None,
                "latest_report": _report_meta(latest_match),
                "stale_count": stale_count,
            }
        for row in matched:
            if row.status in VALID_REPORT_STATUSES and (row.report or {}):
                return {
                    "state": REPORT_STATE_VALID,
                    "report": _report_meta(row),
                    "report_body": dict(row.report or {}),
                    "fact_check": row.fact_check,
                    "latest_report": latest_meta,
                    "stale_count": stale_count,
                }
        # 只有修订失败等无效记录：视作没有可用报告
        return {
            "state": REPORT_STATE_MISSING,
            "report": None,
            "report_body": None,
            "latest_report": latest_meta,
            "stale_count": stale_count,
        }


def classify_quality_issue(issue: dict) -> str:
    """将质量报告问题分为 blocker / warning / suggestion。

    阻断（不可通过确认绕过）：
    - 内部 fact ID 泄漏（internal_fact_id*）；
    - Markdown 无法正常渲染（未闭合围栏/扩展块、错误转义标题或链接、表格分隔行非法等）；
    - 无效/伪造关键引用（参考来源 BLOCKER、行号越界、孤立来源、占位 URL 等）；
    - critical 任意维度；factual_accuracy 的 major/critical、claim_conflict_*；
    - 其他 major 且 need_regenerate（占位符/空章节/字数严重不足等）。
    需确认（warning）：普通 major 质量问题、公众号阅读体验 major 问题。
    仅建议（suggestion）：风格一致性、公众号阅读体验 minor/info、其他 minor/info；
    不因少量 Emoji、没有问句等普通风格建议直接阻止发布。
    """
    severity = str(issue.get("severity") or "minor").lower()
    dimension = str(issue.get("dimension") or "")
    issue_type = str(issue.get("issue_type") or "")
    if dimension == STYLE_DIMENSION:
        return TIER_SUGGESTION
    if issue_type in INTERNAL_ID_TYPES or "internal_fact_id" in issue_type:
        return TIER_BLOCKER
    if issue_type in REFERENCE_BLOCKER_TYPES:
        return TIER_BLOCKER
    if issue_type in MARKDOWN_RENDER_TYPES and severity in ("major", "critical"):
        return TIER_BLOCKER
    if severity == "critical":
        return TIER_BLOCKER
    if dimension == FACT_DIMENSION and severity in ("major", "critical"):
        return TIER_BLOCKER
    if issue_type.startswith("claim_conflict"):
        return TIER_BLOCKER
    if dimension == PLATFORM_DIMENSION:
        if severity == "major":
            return TIER_WARNING
        return TIER_SUGGESTION
    if severity == "major":
        if issue.get("need_regenerate"):
            return TIER_BLOCKER
        return TIER_WARNING
    return TIER_SUGGESTION


def _quality_issue_item(issue: dict, *, tier: str) -> dict:
    severity = str(issue.get("severity") or "minor")
    dimension = str(issue.get("dimension") or "")
    issue_type = str(issue.get("issue_type") or "")
    message = str(issue.get("message") or issue_type or "质量问题")
    if tier == TIER_BLOCKER:
        if issue_type in INTERNAL_ID_TYPES or "internal_fact_id" in issue_type:
            code = "internal_fact_id_leak"
        elif issue_type in REFERENCE_BLOCKER_TYPES or dimension == "evidence_completeness":
            code = "invalid_reference"
        elif issue_type in MARKDOWN_RENDER_TYPES or dimension == "markdown_format":
            code = "markdown_unrenderable"
        elif dimension == FACT_DIMENSION or issue_type.startswith("claim_conflict"):
            code = "severe_fact_issue"
        elif severity == "critical":
            code = "critical_quality_issue"
        else:
            code = "must_fix_quality_issue"
    elif tier == TIER_WARNING:
        code = "major_quality_issue"
    else:
        code = "quality_suggestion"
    return {
        "code": code,
        "source": "quality_report",
        "severity": severity,
        "message": message,
        "issue_id": issue.get("issue_id"),
        "dimension": dimension,
        "issue_type": issue_type,
        "excerpt": str(issue.get("excerpt") or "")[:200],
        "suggestion": str(issue.get("suggestion") or ""),
        "need_regenerate": bool(issue.get("need_regenerate")),
        "fixable": bool(issue.get("fixable", True)),
        "must_fix": tier == TIER_BLOCKER,
    }


def _reference_items(reference_report: dict | None) -> tuple[list[dict], list[dict]]:
    blockers: list[dict] = []
    warnings: list[dict] = []
    ref = reference_report or {}
    issues = [item for item in (ref.get("issues") or []) if isinstance(item, dict)]
    for issue in issues:
        level = str(
            issue.get("level")
            or ("BLOCKER" if issue.get("severity") == "error" else "WARNING")
        ).upper()
        is_blocker = level == "BLOCKER"
        item = {
            "code": "reference_blocker" if is_blocker else "reference_warning",
            "source": "reference",
            "severity": "critical" if is_blocker else "major",
            "message": f"参考来源：{issue.get('message') or ''}",
            "issue_id": issue.get("code"),
            "issue_type": issue.get("code"),
            "url": issue.get("url"),
            "line": issue.get("line"),
            "must_fix": is_blocker,
        }
        (blockers if is_blocker else warnings).append(item)
    if not issues:
        if int(ref.get("blockers") or 0) > 0:
            blockers.append({
                "code": "reference_blocker",
                "source": "reference",
                "severity": "critical",
                "message": f"参考来源存在 {int(ref.get('blockers') or 0)} 个阻断问题（引用缺失或失效）",
                "issue_id": None,
                "issue_type": "reference_blocker",
                "must_fix": True,
            })
        if int(ref.get("warnings") or 0) > 0:
            warnings.append({
                "code": "reference_warning",
                "source": "reference",
                "severity": "major",
                "message": f"参考来源存在 {int(ref.get('warnings') or 0)} 个警告，需要确认",
                "issue_id": None,
                "issue_type": "reference_warning",
                "must_fix": False,
            })
    return blockers, warnings


def _audit_issue_items(audit: dict | None) -> list[tuple[dict, str]]:
    """把最终确定性审计问题转为门禁条目（按严重度/类型分级）。"""
    items: list[tuple[dict, str]] = []
    for issue in (audit or {}).get("issues") or []:
        if not isinstance(issue, dict):
            continue
        normalized = {
            "issue_id": f"audit-{issue.get('code')}-{issue.get('line') or 0}",
            "dimension": str(issue.get("dimension") or "markdown_format"),
            "severity": str(issue.get("severity") or "major"),
            "issue_type": str(issue.get("code") or issue.get("issue_type") or "audit_issue"),
            "message": str(issue.get("message") or issue.get("code") or "最终校验问题"),
            "excerpt": str(issue.get("excerpt") or ""),
            "line": issue.get("line"),
            "why": str(issue.get("message") or ""),
            "suggestion": str(issue.get("suggestion") or ""),
            "need_regenerate": False,
            "source": "final_audit",
            "fixable": False,
            "status": str(issue.get("status") or "open"),
            "evidence": issue.get("evidence") or {},
        }
        tier = classify_quality_issue(normalized)
        items.append((normalized, tier))
    return items


def evaluate_publish_quality_gate(
    *,
    creation_source: str,
    report_state: dict,
    reference_report: dict | None = None,
    content: str | None = None,
    final_audit: dict | None = None,
) -> dict[str, Any]:
    """纯函数：根据报告状态、文章来源与参考来源报告计算发布前质量门禁。

    传入 ``content``（或直接传 ``final_audit``）时追加最终确定性审计：
    内部 fact ID 泄漏、Markdown 无法正常渲染、错误转义/表格/admonition 等直接阻断；
    固定开头/结尾位置等作者风格问题作为需确认项，不因普通风格建议阻止发布。
    """
    source = (creation_source or CREATION_SOURCE_MANUAL).strip() or CREATION_SOURCE_MANUAL
    state = str(report_state.get("state") or REPORT_STATE_MISSING)
    report_meta = report_state.get("report")
    report_body = report_state.get("report_body") or {}

    blockers: list[dict] = []
    warnings: list[dict] = []
    suggestions: list[dict] = []

    if state == REPORT_STATE_VALID and report_body:
        for issue in report_body.get("issues") or []:
            if not isinstance(issue, dict):
                continue
            tier = classify_quality_issue(issue)
            item = _quality_issue_item(issue, tier=tier)
            if tier == TIER_BLOCKER:
                blockers.append(item)
            elif tier == TIER_WARNING:
                warnings.append(item)
            else:
                suggestions.append(item)
        score = float(
            (report_meta or {}).get("overall_score")
            or report_body.get("overall_score")
            or 0.0
        )
        grade = str((report_meta or {}).get("grade") or report_body.get("grade") or "")
        if score and score < LOW_SCORE_THRESHOLD:
            warnings.append({
                "code": "low_quality_score",
                "source": "quality_report",
                "severity": "major",
                "message": f"质量评分偏低（{score} 分 / {grade or '-'} 级），建议先修订再发布",
                "must_fix": False,
            })

    if state == REPORT_STATE_MISSING:
        if source in ALLOW_WITHOUT_REPORT_SOURCES:
            suggestions.append({
                "code": "quality_report_missing",
                "source": "policy",
                "severity": "info",
                "message": f"文章尚未进行质量评估（来源：{source}），按当前产品策略允许发布；建议发布前评估",
                "must_fix": False,
            })
        else:
            warnings.append({
                "code": "quality_report_missing",
                "source": "policy",
                "severity": "major",
                "message": (
                    f"AI/采集来源文章（{source}）尚无有效质量报告，需手动确认后才能发布"
                    "（options.confirm_quality=true）"
                ),
                "must_fix": False,
            })
    elif state == REPORT_STATE_STALE:
        latest = report_state.get("latest_report") or {}
        warnings.append({
            "code": "quality_report_stale",
            "source": "policy",
            "severity": "major",
            "message": (
                "文章在最近一次质量评估后已被修改，旧质量报告已失效；"
                "请重新评估或手动确认发布（options.confirm_quality=true）"
            ),
            "must_fix": False,
            "report_id": latest.get("id"),
            "report_version": latest.get("version_no"),
        })
    elif state == REPORT_STATE_REJECTED:
        latest = report_state.get("latest_report") or {}
        warnings.append({
            "code": "quality_report_rejected",
            "source": "policy",
            "severity": "major",
            "message": (
                "最近一次质量评估已被拒绝/忽略，结果未被采纳；"
                "请重新评估或手动确认发布（options.confirm_quality=true）"
            ),
            "must_fix": False,
            "report_id": latest.get("id"),
            "report_version": latest.get("version_no"),
        })

    reference_blockers, reference_warnings = _reference_items(reference_report)
    blockers.extend(reference_blockers)
    warnings.extend(reference_warnings)

    audit = final_audit
    if audit is None and content is not None:
        from mediaflow.quality.final_audit import run_final_audit

        audit = run_final_audit(
            content,
            include_references=not bool(reference_report),
            include_brand=False,
            include_line_ranges=False,
        )
    for issue, tier in _audit_issue_items(audit):
        item = _quality_issue_item(issue, tier=tier)
        item["source"] = "final_audit"
        item["line"] = issue.get("line")
        item["status"] = issue.get("status") or "open"
        if tier == TIER_BLOCKER:
            blockers.append(item)
        elif tier == TIER_WARNING:
            warnings.append(item)
        else:
            suggestions.append(item)

    blocked = bool(blockers)
    requires_confirmation = bool(warnings) and not blocked
    if blocked:
        status = GATE_BLOCKED
    elif requires_confirmation:
        status = GATE_NEEDS_CONFIRMATION
    else:
        status = GATE_PASSED

    must_fix = [item for item in blockers if item.get("must_fix", True)]
    summary = (
        f"阻断项 {len(blockers)} 个，需确认项 {len(warnings)} 个，建议 {len(suggestions)} 个"
    )
    return {
        "status": status,
        "blocked": blocked,
        "can_publish": not blocked,
        "requires_confirmation": requires_confirmation,
        "publishable": not blocked and not requires_confirmation,
        "report_state": state,
        "report": report_meta,
        "latest_report": report_state.get("latest_report"),
        "stale_report_count": int(report_state.get("stale_count") or 0),
        "creation_source": source,
        "policy": {
            "no_report": "allow" if source in ALLOW_WITHOUT_REPORT_SOURCES else "confirm",
        },
        "blockers": blockers,
        "warnings": warnings,
        "suggestions": suggestions,
        "must_fix": must_fix,
        "counts": {
            "blockers": len(blockers),
            "warnings": len(warnings),
            "suggestions": len(suggestions),
            "must_fix": len(must_fix),
        },
        "summary": summary,
    }


def quality_audit_meta(gate: dict) -> dict:
    """门禁对应的报告标识：有效报告优先，其次为过期/被拒绝的最新报告。"""
    report = gate.get("report") or gate.get("latest_report") or {}
    return {
        "quality_report_id": report.get("id"),
        "quality_report_version": int(report.get("version_no") or 0),
    }


def build_quality_confirmation(
    gate: dict,
    *,
    confirmed: bool,
    method: str = "confirm_quality",
    confirmed_at: str | None = None,
) -> dict:
    """生成手动确认记录：确认行为、时间与对应报告版本。"""
    if not confirmed:
        return {}
    report = gate.get("report") or gate.get("latest_report") or {}
    return {
        "confirmed": True,
        "action": "confirm_publish",
        "method": method,
        "confirmed_at": confirmed_at,
        "report_state": gate.get("report_state"),
        "report_id": report.get("id"),
        "report_version": report.get("version_no"),
        "report_round": report.get("round"),
        "report_status": report.get("status"),
        "report_content_hash": report.get("content_hash"),
        "confirmed_codes": [item.get("code") for item in (gate.get("warnings") or [])],
        "confirmed_messages": [
            str(item.get("message") or "") for item in (gate.get("warnings") or [])
        ][:10],
    }


def quality_warning_items(gate: dict) -> list[dict]:
    """需要用户通过 confirm_quality 确认的警告（排除仅参考来源 WARNING，它沿用 confirm_warnings）。"""
    return [
        item
        for item in (gate.get("warnings") or [])
        if item.get("source") != "reference"
    ]
