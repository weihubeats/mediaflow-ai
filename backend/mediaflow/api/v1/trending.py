"""热点 API：来源目录 / 话题列表 / 触发采集。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.api.schemas import TaskItem, TopicItem, TrendingCollectRequest, iso_z
from mediaflow.api.v1.tasks import task_to_item

router = APIRouter(prefix="/trending", tags=["trending"])


@router.get("")
async def list_topics(
    request: Request,
    source: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    items, total = await container.trending_service.list_topics(
        source=source, limit=limit, offset=offset
    )
    return {
        "items": [
            TopicItem(
                id=t.id,
                source=t.source,
                title=t.title,
                url=t.url,
                metric=t.metric,
                summary=t.summary,
                collected_at=iso_z(t.collected_at),
            )
            for t in items
        ],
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
    """触发热点采集任务（异步执行）；body 可省略，默认采集全部启用来源。"""
    container = get_container(request)
    source = (body or TrendingCollectRequest()).source
    task = await container.trending_service.enqueue_collect(source)
    return task_to_item(task)  # type: ignore[arg-type]
