"""系统 API：备份管理 / 导出发布（兼容旧接口，新发布中心见 /publish/*）。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from mediaflow.api.deps import get_container
from mediaflow.api.schemas import PublishRequest
from mediaflow.models.article import ExportRecord
from mediaflow.publishers.service import serialize_record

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
    """旧版发布接口（兼容）：始终执行本地导出；platform 字段仅作为渠道标签记录。"""
    container = get_container(request)
    return await container.publish_service.export(
        body.article_id,
        body.format or "markdown",
        platform=body.platform or "markdown",
        mark_published=body.mark_published,
    )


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
    return [serialize_record(r) for r in rows]
