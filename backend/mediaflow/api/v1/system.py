"""系统 API：备份管理 / 导出发布。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from mediaflow.api.deps import get_container
from mediaflow.api.schemas import PublishRequest, iso_z
from mediaflow.models.article import ExportRecord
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
    """导出文章为本地 Markdown bundle（PublisherProvider 抽象的 V1 实现），并记录导出历史。"""
    container = get_container(request)
    article = await container.article_service.get(body.article_id)
    result = await container.publisher.publish(
        PublishPayload(article_id=article.id, title=article.title, content_markdown=article.content)
    )
    word_count = len((article.content or "").replace(" ", "").replace("\n", ""))
    async with container.session_factory() as session:
        record = ExportRecord(
            article_id=article.id,
            version_no=article.current_version_no,
            title=article.title,
            provider=result.provider,
            platform=(body.platform or "markdown")[:32],
            location=result.location,
            url=result.url,
            images_copied=result.images_copied,
            word_count=word_count,
        )
        session.add(record)
        await session.commit()
        record_id = record.id

    if body.mark_published and article.status != "published":
        await container.article_service.update(article.id, status="published")

    return {
        "id": record_id,
        "provider": result.provider,
        "platform": body.platform or "markdown",
        "location": result.location,
        "url": result.url,
        "images_copied": result.images_copied,
        "word_count": word_count,
    }


@router.get("/exports")
async def list_exports(
    request: Request,
    article_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict]:
    """查询导出与发布记录。"""
    container = get_container(request)
    async with container.session_factory() as session:
        stmt = select(ExportRecord).order_by(ExportRecord.created_at.desc()).limit(limit)
        if article_id:
            stmt = stmt.where(ExportRecord.article_id == article_id)
        rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": r.id,
            "article_id": r.article_id,
            "version_no": r.version_no,
            "title": r.title,
            "provider": r.provider,
            "platform": r.platform,
            "location": r.location,
            "url": r.url,
            "images_copied": r.images_copied,
            "word_count": r.word_count,
            "created_at": iso_z(r.created_at),
        }
        for r in rows
    ]
