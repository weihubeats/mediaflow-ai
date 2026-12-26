"""热点 API：来源目录 / 话题列表 / 采集 / 分析 / 转文章。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.api.schemas import TaskItem, TopicItem, TrendingCollectRequest, iso_z
from mediaflow.api.v1.tasks import task_to_item
from mediaflow.core.errors import ValidationError

router = APIRouter(prefix="/trending", tags=["trending"])


def _json_dict(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _topic_to_item(topic) -> TopicItem:  # noqa: ANN001
    return TopicItem(
        id=topic.id,
        source=topic.source,
        title=topic.title,
        url=topic.url,
        metric=topic.metric,
        summary=topic.summary,
        summary_zh=topic.summary_zh,
        bookmarked=bool(topic.bookmarked),
        category=topic.category or "other",
        language=topic.language or "",
        hot_score=float(topic.hot_score or 0),
        published_at=iso_z(topic.published_at),
        status=topic.status or "new",
        ai_summary=topic.ai_summary,
        ai_analysis=_json_dict(topic.ai_analysis) or None,
        relevance_score=topic.relevance_score,
        source_metadata=_json_dict(topic.source_metadata),
        collected_at=iso_z(topic.collected_at),
    )


@router.get("")
async def list_topics(
    request: Request,
    source: str | None = Query(default=None),
    bookmarked: bool | None = Query(default=None),
    view: str | None = Query(default=None),
    category: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    items, total = await container.trending_service.list_topics(
        source=source,
        bookmarked=bookmarked,
        view=view,
        category=category,
        status=status,
        limit=limit,
        offset=offset,
    )
    return {
        "items": [_topic_to_item(item) for item in items],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/sources")
async def list_sources(request: Request) -> list[dict]:
    container = get_container(request)
    return await container.trending_service.sources_status()


@router.post("/collect")
async def collect(request: Request, body: TrendingCollectRequest | None = None) -> TaskItem:
    """触发热点采集任务。body.source 为空时采集全部启用来源。"""
    container = get_container(request)
    source = (body or TrendingCollectRequest()).source
    task = await container.trending_service.enqueue_collect(source)
    return task_to_item(task)  # type: ignore[arg-type]


@router.post("/collect/retry")
async def retry_collect(request: Request, body: dict) -> TaskItem:
    """重试一次失败的采集任务，沿用任务系统的重试语义。"""
    task_id = str((body or {}).get("task_id") or "")
    if not task_id:
        raise ValidationError("缺少 task_id")
    container = get_container(request)
    return task_to_item(await container.trending_service.retry_collect(task_id))


@router.patch("/{topic_id}/bookmark")
async def toggle_bookmark(topic_id: str, request: Request, body: dict | None = None) -> TopicItem:
    container = get_container(request)
    desired = (body or {}).get("bookmarked") if isinstance(body, dict) else None
    if desired is not None:
        desired = bool(desired)
    topic = await container.trending_service.set_bookmark(topic_id, bookmarked=desired)
    return _topic_to_item(topic)


@router.patch("/{topic_id}/status")
async def update_status(topic_id: str, request: Request, body: dict) -> TopicItem:
    container = get_container(request)
    topic = await container.trending_service.set_status(
        topic_id,
        str((body or {}).get("status") or ""),
        category=(body or {}).get("category"),
    )
    return _topic_to_item(topic)


@router.post("/summarize")
async def summarize_topics(request: Request, body: dict | None = None) -> TaskItem:
    """为采集摘要生成中文简介/翻译；可指定 topic_ids，或补全全部缺失项。"""
    container = get_container(request)
    payload = body or {}
    topic_ids = payload.get("topic_ids") or []
    if not isinstance(topic_ids, list):
        raise ValidationError("topic_ids 必须是数组")
    task = await container.trending_service.enqueue_summarize(
        [str(item) for item in topic_ids],
        force=bool(payload.get("force")),
        limit=int(payload.get("limit") or 40),
    )
    return task_to_item(task)  # type: ignore[arg-type]


@router.post("/{topic_id}/analyze")
async def analyze_topic(topic_id: str, request: Request) -> TaskItem:
    container = get_container(request)
    task = await container.trending_service.enqueue_analyze(topic_id)
    return task_to_item(task)  # type: ignore[arg-type]


@router.post("/{topic_id}/explore")
async def explore_topic(topic_id: str, request: Request) -> TaskItem:
    """单独采集这条热点的原文并保存为素材（不生成文章）。"""
    container = get_container(request)
    task = await container.trending_service.enqueue_explore(topic_id)
    return task_to_item(task)  # type: ignore[arg-type]


@router.post("/{topic_id}/compose")
async def compose_topic(topic_id: str, request: Request) -> TaskItem:
    """采集原文并进入创作管线。正文不足时任务失败，不会只拿标题生成文章。"""
    container = get_container(request)
    task = await container.trending_service.enqueue_compose(topic_id)
    return task_to_item(task)  # type: ignore[arg-type]
