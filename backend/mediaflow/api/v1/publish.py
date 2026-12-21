"""发布中心 API：平台能力、发布预览、本地导出、真实平台发布与发布记录。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from mediaflow.api.deps import get_container
from mediaflow.core.errors import ValidationError
from mediaflow.models.article import ExportRecord
from mediaflow.publishers.exporters import EXPORT_FORMATS, FORMAT_LABELS
from mediaflow.publishers.service import serialize_record

router = APIRouter(prefix="/publish", tags=["publish"])


@router.get("/providers")
async def list_providers(request: Request) -> dict:
    """发布平台能力目录：区分真实发布/需授权/API 不支持/仅手动导出。"""
    container = get_container(request)
    return {
        "providers": await container.publish_service.providers(),
        "export_formats": [
            {"key": key, "label": FORMAT_LABELS[key]} for key in EXPORT_FORMATS
        ],
    }


@router.post("/preview")
async def preview(request: Request, body: dict) -> dict:
    """发布前预览：按平台转换标题/正文/图片/代码块/引用/链接并给出限制检查。"""
    container = get_container(request)
    body = body or {}
    article_id = str(body.get("article_id") or "").strip()
    if not article_id:
        raise ValidationError("缺少 article_id")
    platform = str(body.get("platform") or "local_markdown")
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    if body.get("format"):
        options = {**options, "format": str(body["format"])}
    if await request.is_disconnected():
        return {}
    return await container.publish_service.preview(article_id, platform, options=options)


@router.post("/export")
async def export_article(request: Request, body: dict) -> dict:
    """本地导出：markdown / zip / html / txt / pdf / docx，保存到 exports 目录并记录历史。"""
    container = get_container(request)
    body = body or {}
    article_id = str(body.get("article_id") or "").strip()
    if not article_id:
        raise ValidationError("缺少 article_id")
    fmt = str(body.get("format") or "markdown").lower()
    platform = body.get("platform")
    return await container.publish_service.export(
        article_id,
        fmt,
        platform=str(platform) if platform else None,
        mark_published=bool(body.get("mark_published", False)),
    )


@router.post("/platform/{platform}")
async def publish_to_platform(platform: str, request: Request, body: dict | None = None) -> dict:
    """真实平台发布（未授权/不支持会明确失败，不会模拟成功）。"""
    container = get_container(request)
    body = body or {}
    article_id = str(body.get("article_id") or "").strip()
    if not article_id:
        raise ValidationError("缺少 article_id")
    options = dict(body.get("options") or {}) if isinstance(body.get("options"), dict) else {}
    if body.get("confirm_warnings"):
        options["confirm_warnings"] = True
    if body.get("confirm_quality"):
        options["confirm_quality"] = True
    return await container.publish_service.publish(
        platform,
        article_id,
        mark_published=bool(body.get("mark_published", False)),
        options=options,
        request_id=body.get("request_id"),
    )


@router.post("/thread/preview")
async def preview_thread(request: Request, body: dict) -> dict:
    """X/Twitter 推文串预览：按语义拆分，返回逐条加权长度与来源段落关联。"""
    container = get_container(request)
    body = body or {}
    article_id = str(body.get("article_id") or "").strip()
    if not article_id:
        raise ValidationError("缺少 article_id")
    options = body.get("options") if isinstance(body.get("options"), dict) else {}
    return await container.publish_service.thread_preview(article_id, options=options)


@router.post("/thread")
async def publish_thread(request: Request, body: dict) -> dict:
    """发布 X/Twitter 推文串（逐条回复链；支持用户编辑/重排后的 tweets 或服务端拆分）。"""
    container = get_container(request)
    body = body or {}
    article_id = str(body.get("article_id") or "").strip()
    if not article_id:
        raise ValidationError("缺少 article_id")
    platform = str(body.get("platform") or "twitter")
    options = dict(body.get("options") or {}) if isinstance(body.get("options"), dict) else {}
    if body.get("confirm_warnings"):
        options["confirm_warnings"] = True
    if body.get("confirm_quality"):
        options["confirm_quality"] = True
    tweets = body.get("tweets")
    if tweets is not None and not isinstance(tweets, list):
        raise ValidationError("tweets 必须是数组")
    return await container.publish_service.publish_thread(
        article_id,
        platform=platform,
        request_id=body.get("request_id"),
        tweets=tweets,
        options=options,
        mark_published=bool(body.get("mark_published", False)),
    )


@router.get("/requests")
async def list_publish_requests(
    request: Request,
    article_id: str | None = Query(default=None),
    platform: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict]:
    """发布任务记录：文章、版本、平台、推文数量、逐条状态、平台 ID/URL 与失败原因。"""
    container = get_container(request)
    return await container.publish_service.list_requests(
        article_id=article_id, platform=platform, limit=limit
    )


@router.get("/requests/{request_pk}")
async def get_publish_request(request_pk: str, request: Request) -> dict:
    container = get_container(request)
    return await container.publish_service.get_request(request_pk)


@router.post("/requests/{request_pk}/retry")
async def retry_publish_request(request_pk: str, request: Request) -> dict:
    """用户主动重试失败部分：已成功推文不会重复发布。"""
    container = get_container(request)
    return await container.publish_service.retry_request(request_pk)


@router.post("/requests/{request_pk}/tweets/{position}/confirm")
async def confirm_publish_tweet(request_pk: str, position: int, request: Request, body: dict) -> dict:
    """人工确认状态未知的推文：published（可附平台 ID/URL）或 not_published。"""
    container = get_container(request)
    body = body or {}
    return await container.publish_service.confirm_tweet(
        request_pk,
        position,
        action=str(body.get("action") or ""),
        tweet_id=body.get("tweet_id"),
        url=body.get("url"),
    )


@router.get("/records")
async def list_records(
    request: Request,
    article_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict]:
    container = get_container(request)
    async with container.session_factory() as session:
        stmt = select(ExportRecord).order_by(ExportRecord.created_at.desc()).limit(limit)
        if article_id:
            stmt = stmt.where(ExportRecord.article_id == article_id)
        rows = (await session.execute(stmt)).scalars().all()
    return [serialize_record(row) for row in rows]
