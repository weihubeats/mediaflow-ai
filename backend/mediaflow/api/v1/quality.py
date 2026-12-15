"""文章质量评估 API（Prompt 02）：评估、报告查询、选择性修订、接受/拒绝。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.core.errors import ValidationError

router = APIRouter(prefix="/quality", tags=["quality"])


def _bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    return bool(value)


@router.post("/articles/{article_id}/evaluate")
async def evaluate(article_id: str, request: Request, body: dict | None = None) -> dict:
    """评估文章质量（确定性检查 + AI 审阅，AI 不可用时自动降级）。"""
    container = get_container(request)
    payload = body or {}
    target_words = payload.get("target_words")
    if target_words is not None:
        try:
            target_words = int(target_words)
        except (TypeError, ValueError) as exc:
            raise ValidationError("target_words 必须是整数") from exc
        if target_words < 0:
            raise ValidationError("target_words 不能为负数")
    return await container.quality_service.evaluate(
        article_id,
        run_id=payload.get("run_id") or None,
        use_ai=_bool(payload.get("use_ai"), True),
        target_words=target_words,
    )


@router.get("/articles/{article_id}/reports")
async def list_reports(
    article_id: str,
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    container = get_container(request)
    return await container.quality_service.list_reports(article_id, limit=limit)


@router.get("/reports/{report_id}")
async def get_report(report_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.quality_service.get_report(report_id)


@router.post("/reports/{report_id}/revise")
async def revise(report_id: str, request: Request, body: dict | None = None) -> dict:
    """选择性修订：传 issue_ids 只修指定问题；缺省修复所有可自动处理的问题。"""
    container = get_container(request)
    payload = body or {}
    issue_ids = payload.get("issue_ids")
    if issue_ids is not None:
        if not isinstance(issue_ids, list) or not all(isinstance(i, str) for i in issue_ids):
            raise ValidationError("issue_ids 必须是字符串数组")
    return await container.quality_service.revise(
        report_id,
        issue_ids=issue_ids,
        instructions=str(payload.get("instructions") or ""),
        use_ai=_bool(payload.get("use_ai"), True),
    )


@router.post("/reports/{report_id}/issues/{issue_id}/fix")
async def fix_issue(
    report_id: str,
    issue_id: str,
    request: Request,
    body: dict | None = None,
) -> dict:
    """一键修复单个问题（只针对该 issue 的选择性修订，返回带 Diff 的新报告）。"""
    container = get_container(request)
    payload = body or {}
    return await container.quality_service.fix_issue(
        report_id,
        issue_id,
        instructions=str(payload.get("instructions") or ""),
        use_ai=_bool(payload.get("use_ai"), True),
    )


@router.post("/reports/{report_id}/accept")
async def accept(report_id: str, request: Request, body: dict | None = None) -> dict:
    """接受修订：写入文章并保存修订前后两个独立版本。"""
    container = get_container(request)
    payload = body or {}
    return await container.quality_service.accept(
        report_id, force=_bool(payload.get("force"), False)
    )


@router.post("/reports/{report_id}/reject")
async def reject(report_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.quality_service.reject(report_id)
