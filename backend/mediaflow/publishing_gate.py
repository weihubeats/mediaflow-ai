"""发布前质量门禁：以生成任务的 QualityReport 作为唯一质量状态来源。

- 只认「内容指纹匹配当前文章」的最新生成任务门禁报告；
- blocker 不可通过确认绕过；warning 需手动确认并记录；suggestion 仅提示；
- 文章在生成校验后被人工修改 → 报告 stale，需重新生成或确认后发布；
- 没有生成校验记录时：manual/import 允许发布并提示，其余来源需确认。
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.generation.models import GenerationJob
from mediaflow.models.article import (
    CREATION_SOURCE_IMPORT,
    CREATION_SOURCE_MANUAL,
)

GATE_PASSED = "passed"
GATE_NEEDS_CONFIRMATION = "needs_confirmation"
GATE_BLOCKED = "blocked"

QUALITY_PASSED = "PASSED"
QUALITY_WARNING = "WARNING"
QUALITY_BLOCKED = "BLOCKED"

REPORT_STATE_VALID = "valid"
REPORT_STATE_MISSING = "missing"
REPORT_STATE_STALE = "stale"
REPORT_STATE_REJECTED = "rejected"

ALLOW_WITHOUT_REPORT_SOURCES = (CREATION_SOURCE_MANUAL, CREATION_SOURCE_IMPORT)

TIER_BLOCKER = "blocker"
TIER_WARNING = "warning"
TIER_SUGGESTION = "suggestion"


def hash_content(content: str) -> str:
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _report_meta(job: GenerationJob, report: dict[str, Any]) -> dict[str, Any]:
    state = str(report.get("status") or "").upper()
    return {
        "id": job.id,
        "job_id": job.id,
        "article_type": job.article_type,
        "status": state,
        "quality_state": state,
        "publishable": bool(report.get("publishable")),
        "requires_confirmation": bool(report.get("requires_confirmation")),
        "content_hash": str(report.get("content_hash") or ""),
        "version_no": 1,
        "model": job.model,
        "created_at": _iso(job.created_at),
        "updated_at": _iso(job.updated_at),
    }


async def load_latest_valid_validation_report(
    session_factory: async_sessionmaker[AsyncSession],
    article_id: str,
    content_hash: str,
) -> dict[str, Any]:
    """查找当前文章内容对应的最新生成校验报告。"""
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(GenerationJob)
                .where(GenerationJob.article_id == article_id)
                .order_by(GenerationJob.created_at.desc())
                .limit(30)
            )
        ).scalars().all()

    reports: list[tuple[GenerationJob, dict[str, Any]]] = []
    for job in rows:
        artifacts = job.artifacts if isinstance(job.artifacts, dict) else {}
        report = artifacts.get("final_quality_gate")
        if isinstance(report, dict):
            reports.append((job, report))
    if not reports:
        return {
            "state": REPORT_STATE_MISSING,
            "report": None,
            "report_body": None,
            "latest_report": None,
            "stale_count": 0,
        }

    latest_job, latest_body = reports[0]
    latest_meta = _report_meta(latest_job, latest_body)
    matched = [(job, body) for job, body in reports if str(body.get("content_hash") or "") == content_hash]
    stale_count = len(reports) - len(matched)
    if not matched:
        return {
            "state": REPORT_STATE_STALE,
            "report": None,
            "report_body": None,
            "latest_report": latest_meta,
            "stale_count": stale_count,
        }
    job, body = matched[0]
    return {
        "state": REPORT_STATE_VALID,
        "report": _report_meta(job, body),
        "report_body": dict(body),
        "latest_report": latest_meta,
        "stale_count": stale_count,
    }


def _issue_item(issue: dict[str, Any], *, tier: str) -> dict[str, Any]:
    code = str(issue.get("code") or "quality_issue")
    tier_code = {
        TIER_BLOCKER: code if code else "validation_blocker",
        TIER_WARNING: code or "validation_warning",
        TIER_SUGGESTION: code or "validation_suggestion",
    }[tier]
    return {
        "code": tier_code,
        "issue_id": str(issue.get("issue_id") or ""),
        "category": str(issue.get("category") or ""),
        "source": "quality_report",
        "severity": "critical" if tier == TIER_BLOCKER else ("major" if tier == TIER_WARNING else "info"),
        "message": str(issue.get("message") or code),
        "location": str(issue.get("location") or ""),
        "issue_type": code,
        "fix_suggestion": str(issue.get("fix_suggestion") or ""),
        "revision_status": str(issue.get("revision_status") or ""),
        "revision_task_id": str(issue.get("revision_task_id") or ""),
        "must_fix": tier == TIER_BLOCKER,
        "fixable": tier != TIER_BLOCKER,
    }


def _reference_items(reference_report: dict | None) -> tuple[list[dict], list[dict]]:
    blockers: list[dict] = []
    warnings: list[dict] = []
    ref = reference_report or {}
    issues = [item for item in (ref.get("issues") or []) if isinstance(item, dict)]
    for issue in issues:
        level = str(
            issue.get("level") or ("BLOCKER" if issue.get("severity") == "error" else "WARNING")
        ).upper()
        is_blocker = level == "BLOCKER"
        item = {
            "code": "reference_blocker" if is_blocker else "reference_warning",
            "source": "reference",
            "severity": "critical" if is_blocker else "major",
            "message": f"参考来源：{issue.get('message') or ''}",
            "issue_type": issue.get("code"),
            "url": issue.get("url"),
            "line": issue.get("line"),
            "must_fix": is_blocker,
        }
        (blockers if is_blocker else warnings).append(item)
    if not issues:
        if int(ref.get("blockers") or 0) > 0:
            blockers.append(
                {
                    "code": "reference_blocker",
                    "source": "reference",
                    "severity": "critical",
                    "message": f"参考来源存在 {int(ref.get('blockers') or 0)} 个阻断问题（引用缺失或失效）",
                    "issue_type": "reference_blocker",
                    "must_fix": True,
                }
            )
        if int(ref.get("warnings") or 0) > 0:
            warnings.append(
                {
                    "code": "reference_warning",
                    "source": "reference",
                    "severity": "major",
                    "message": f"参考来源存在 {int(ref.get('warnings') or 0)} 个警告，需要确认",
                    "issue_type": "reference_warning",
                    "must_fix": False,
                }
            )
    return blockers, warnings


def evaluate_publish_validation_gate(
    *,
    creation_source: str,
    report_state: dict,
    reference_report: dict | None = None,
    content: str | None = None,
    final_audit: dict | None = None,
) -> dict[str, Any]:
    """根据四层 QualityReport 计算独立发布门禁（PASSED/WARNING/BLOCKED）。"""
    _ = (content, final_audit)
    source = (creation_source or CREATION_SOURCE_MANUAL).strip() or CREATION_SOURCE_MANUAL
    state = str(report_state.get("state") or REPORT_STATE_MISSING)
    report_meta = report_state.get("report")
    report_body = report_state.get("report_body") or {}

    blockers: list[dict] = []
    warnings: list[dict] = []
    suggestions: list[dict] = []

    report_status = str(report_body.get("status") or "").upper()
    if state == REPORT_STATE_VALID and report_body:
        for issue in report_body.get("blockers") or []:
            if isinstance(issue, dict) and str(issue.get("revision_status") or "") not in {
                "fixed",
                "ignored",
                "confirmed",
            }:
                blockers.append(_issue_item(issue, tier=TIER_BLOCKER))
        for issue in report_body.get("warnings") or []:
            if isinstance(issue, dict) and str(issue.get("revision_status") or "") not in {
                "fixed",
                "ignored",
                "confirmed",
            }:
                warnings.append(_issue_item(issue, tier=TIER_WARNING))
        for issue in report_body.get("suggestions") or []:
            if isinstance(issue, dict) and str(issue.get("revision_status") or "") not in {
                "fixed",
                "ignored",
                "confirmed",
            }:
                suggestions.append(_issue_item(issue, tier=TIER_SUGGESTION))
        if (report_body.get("publishable") is False or report_status == QUALITY_BLOCKED) and not blockers:
            blockers.append(
                {
                    "code": "quality_blocked",
                    "source": "quality_report",
                    "severity": "critical",
                    "message": str(
                        report_body.get("summary") or "质量门禁为 BLOCKED"
                    ),
                    "must_fix": True,
                }
            )
        if report_status == QUALITY_WARNING and not warnings:
            warnings.append(
                {
                    "code": "quality_warning",
                    "source": "quality_report",
                    "severity": "major",
                    "message": str(
                        report_body.get("summary") or "质量门禁为 WARNING，需人工确认"
                    ),
                    "must_fix": False,
                }
            )

    if state == REPORT_STATE_MISSING:
        if source in ALLOW_WITHOUT_REPORT_SOURCES:
            suggestions.append(
                {
                    "code": "validation_report_missing",
                    "source": "policy",
                    "severity": "info",
                    "message": f"文章尚未经过生成校验（来源：{source}），按当前产品策略允许发布；建议先走生成/校验流程",
                    "must_fix": False,
                }
            )
        else:
            warnings.append(
                {
                    "code": "validation_report_missing",
                    "source": "policy",
                    "severity": "major",
                    "message": (
                        f"AI/采集来源文章（{source}）尚无有效生成校验报告，需手动确认后才能发布"
                        "（options.confirm_quality=true）"
                    ),
                    "must_fix": False,
                }
            )
    elif state == REPORT_STATE_STALE:
        latest = report_state.get("latest_report") or {}
        warnings.append(
            {
                "code": "validation_report_stale",
                "source": "policy",
                "severity": "major",
                "message": (
                    "文章在最近一次生成校验后已被修改，旧校验报告已失效；"
                    "请重新生成校验或手动确认发布（options.confirm_quality=true）"
                ),
                "must_fix": False,
                "report_id": latest.get("id"),
            }
        )

    reference_blockers, reference_warnings = _reference_items(reference_report)
    blockers.extend(reference_blockers)
    warnings.extend(reference_warnings)

    blocked = bool(blockers)
    requires_confirmation = bool(warnings) and not blocked
    if blocked:
        status = GATE_BLOCKED
        quality_state = QUALITY_BLOCKED
    elif requires_confirmation:
        status = GATE_NEEDS_CONFIRMATION
        quality_state = QUALITY_WARNING
    else:
        status = GATE_PASSED
        quality_state = QUALITY_PASSED

    must_fix = [item for item in blockers if item.get("must_fix", True)]
    summary = (
        f"质量状态 {quality_state}；阻断项 {len(blockers)} 个，"
        f"需确认项 {len(warnings)} 个，建议 {len(suggestions)} 个"
    )
    return {
        "status": status,
        "quality_state": quality_state,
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
        "fix_tasks": report_body.get("fix_tasks", []) if isinstance(report_body, dict) else [],
        "must_fix": must_fix,
        "counts": {
            "blockers": len(blockers),
            "warnings": len(warnings),
            "suggestions": len(suggestions),
            "must_fix": len(must_fix),
        },
        "summary": summary,
    }


def gate_audit_meta(gate: dict) -> dict:
    report = gate.get("report") or gate.get("latest_report") or {}
    return {
        "quality_report_id": report.get("id"),
        "quality_report_version": int(report.get("version_no") or 0),
    }


def build_gate_confirmation(
    gate: dict,
    *,
    confirmed: bool,
    method: str = "confirm_quality",
    confirmed_at: str | None = None,
) -> dict:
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
        "report_status": report.get("status"),
        "report_content_hash": report.get("content_hash"),
        "confirmed_codes": [item.get("code") for item in (gate.get("warnings") or [])],
        "confirmed_messages": [
            str(item.get("message") or "") for item in (gate.get("warnings") or [])
        ][:10],
    }


def gate_warning_items(gate: dict) -> list[dict]:
    return [item for item in (gate.get("warnings") or []) if item.get("source") != "reference"]
