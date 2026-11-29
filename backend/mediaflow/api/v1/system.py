"""系统 API：备份管理 / 导出发布。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from mediaflow.api.deps import get_container
from mediaflow.api.schemas import PublishRequest
from mediaflow.publishers.local_markdown import PublishPayload

router = APIRouter(prefix="/system", tags=["system"])


@router.post("/backup")
async def create_backup(request: Request) -> dict:
    """立即备份（SQLite Backup API，在线一致性快照）。"""
    container = get_container(request)
    return await container.backup_service.create_backup()


@router.get("/backups")
async def list_backups(request: Request) -> list[dict]:
    container = get_container(request)
    return await container.backup_service.list_backups()


@router.delete("/backups/{filename}")
async def delete_backup(filename: str, request: Request) -> dict:
    container = get_container(request)
    await container.backup_service.delete_backup(filename)
    return {"deleted": filename}


@router.post("/publish")
async def publish_article(body: PublishRequest, request: Request) -> dict:
    """导出文章为本地 Markdown bundle（PublisherProvider 抽象的 V1 实现）。"""
    container = get_container(request)
    article = await container.article_service.get(body.article_id)
    result = await container.publisher.publish(
        PublishPayload(article_id=article.id, title=article.title, content_markdown=article.content)
    )
    return {
        "provider": result.provider,
        "location": result.location,
        "url": result.url,
        "images_copied": result.images_copied,
    }
