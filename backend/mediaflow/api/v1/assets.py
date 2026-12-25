"""素材（图片）API：下载走任务系统，文件经 StorageProvider。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response

from mediaflow.api.deps import get_container
from mediaflow.api.file_security import (
    SVG_MEDIA_TYPE,
    apply_file_security_headers,
    is_svg_media_type,
    normalize_media_type,
)
from mediaflow.api.schemas import AssetDownloadRequest, AssetItem, TaskItem, iso_z
from mediaflow.api.v1.tasks import task_to_item

router = APIRouter(prefix="/assets", tags=["assets"])


def asset_to_item(asset, file_url: str) -> AssetItem:  # noqa: ANN001
    return AssetItem(
        id=asset.id,
        article_id=asset.article_id,
        source_id=asset.source_id,
        category=asset.category,
        content_hash=asset.content_hash,
        url=asset.url,
        relative_path=asset.relative_path,
        filename=asset.filename,
        mime=asset.mime,
        size_bytes=asset.size_bytes,
        width=asset.width,
        height=asset.height,
        format=asset.format,
        file_url=file_url,
        created_at=iso_z(asset.created_at),
    )


@router.post("/download")
async def download_image(body: AssetDownloadRequest, request: Request) -> TaskItem:
    """创建图片下载任务（异步执行）。"""
    container = get_container(request)
    task = await container.asset_service.enqueue_download(
        body.url,
        article_id=body.article_id,
        source_id=body.source_id,
        referer=body.referer,
        category="manual",
    )
    return task_to_item(task)


@router.get("")
async def list_assets(
    request: Request,
    article_id: str | None = Query(default=None),
    source_id: str | None = Query(default=None),
    category: str | None = Query(default=None, pattern="^(auto|manual)$"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    items, total = await container.asset_service.list(
        article_id=article_id, source_id=source_id, category=category, limit=limit, offset=offset
    )
    return {
        "items": [asset_to_item(a, container.asset_service.file_url(a)) for a in items],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{asset_id}")
async def get_asset(asset_id: str, request: Request) -> AssetItem:
    container = get_container(request)
    asset = await container.asset_service.get(asset_id)
    return asset_to_item(asset, container.asset_service.file_url(asset))


@router.get("/{asset_id}/file")
async def get_asset_file(asset_id: str, request: Request) -> Response:
    """经 StorageProvider 读取文件内容（不暴露文件系统路径），并按类型加固响应头。"""
    container = get_container(request)
    asset = await container.asset_service.get(asset_id)
    data = await container.asset_service.read_file(asset)
    media_type = normalize_media_type(asset.mime)
    is_svg = (
        is_svg_media_type(media_type)
        or asset.relative_path.lower().endswith(".svg")
        or (asset.format or "").upper() == "SVG"
    )
    if is_svg:
        media_type = SVG_MEDIA_TYPE
    elif not media_type:
        media_type = "application/octet-stream"
    filename = asset.filename or asset.relative_path.rsplit("/", 1)[-1]
    response = Response(content=data, media_type=media_type)
    apply_file_security_headers(response, media_type=media_type, filename=filename)
    return response


@router.delete("/{asset_id}")
async def delete_asset(asset_id: str, request: Request) -> dict:
    container = get_container(request)
    await container.asset_service.delete(asset_id)
    return {"deleted": asset_id}
