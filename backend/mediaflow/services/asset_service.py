"""素材（图片）服务：下载编排走任务系统，文件读写只经 StorageProvider。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.models.asset import Asset
from mediaflow.repositories.assets import SqlAlchemyAssetRepository
from mediaflow.storage.base import StorageProvider
from mediaflow.tasks.context import TaskCancelledError, TaskContext
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

TASK_TYPE_DOWNLOAD_IMAGE = "download_image"

DEFAULT_MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024  # 25MB

_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)

# 允许的图片格式（Pillow 识别）
_ALLOWED_FORMATS = {"PNG", "JPEG", "GIF", "WEBP", "BMP"}
_EXT_BY_FORMAT = {"PNG": "png", "JPEG": "jpg", "GIF": "gif", "WEBP": "webp", "BMP": "bmp"}


def validate_image_url(url: str) -> str:
    url = (url or "").strip()
    if not _URL_RE.match(url):
        raise ValidationError(f"非法图片 URL: {url!r}")
    return url


@dataclass(frozen=True)
class DownloadedImage:
    data: bytes
    mime: str
    ext: str
    width: int | None
    height: int | None
    format: str | None


def parse_image_bytes(data: bytes) -> DownloadedImage:
    """用 Pillow 校验并提取图片元数据；非图片内容抛 ValidationError。"""
    from io import BytesIO

    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(BytesIO(data)) as img:
            img.verify()
    except UnidentifiedImageError as exc:
        raise ValidationError("响应内容不是可识别的图片") from exc
    except Exception as exc:  # noqa: BLE001
        raise ValidationError(f"图片校验失败: {exc}") from exc

    # verify 后需重新 open 读取尺寸
    with Image.open(BytesIO(data)) as img:
        fmt = (img.format or "").upper()
        width, height = img.size
        if fmt == "GIF":
            width, height = img.size

    if fmt not in _ALLOWED_FORMATS:
        raise ValidationError(f"不支持的图片格式: {fmt}")
    mime = {
        "PNG": "image/png",
        "JPEG": "image/jpeg",
        "GIF": "image/gif",
        "WEBP": "image/webp",
        "BMP": "image/bmp",
    }[fmt]
    return DownloadedImage(
        data=data, mime=mime, ext=_EXT_BY_FORMAT[fmt], width=width, height=height, format=fmt
    )


class AssetService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        storage: StorageProvider,
        task_service: TaskService,
    ):
        self._factory = session_factory
        self._storage = storage
        self._tasks = task_service

    async def enqueue_download(
        self, url: str, *, article_id: str | None = None
    ) -> TaskRecord:  # noqa: F821
        url = validate_image_url(url)
        return await self._tasks.create(
            TASK_TYPE_DOWNLOAD_IMAGE,
            {"url": url, "article_id": article_id},
            timeout_seconds=120,
            dedup=True,
        )

    async def get(self, asset_id: str) -> Asset:
        async with self._factory() as session:
            repo = SqlAlchemyAssetRepository(session)
            asset = await repo.get(asset_id)
            if asset is None:
                raise NotFoundError(f"素材不存在: {asset_id}")
            return asset

    async def list(
        self, *, article_id: str | None = None, limit: int = 100, offset: int = 0
    ) -> tuple[list[Asset], int]:
        async with self._factory() as session:
            repo = SqlAlchemyAssetRepository(session)
            return await repo.list(article_id=article_id, limit=limit, offset=offset)

    async def delete(self, asset_id: str) -> None:
        asset = await self.get(asset_id)
        await self._storage.delete(asset.relative_path)
        async with self._factory() as session:
            repo = SqlAlchemyAssetRepository(session)
            await repo.delete(asset_id)
            await session.commit()

    async def read_file(self, asset: Asset) -> bytes:
        return await self._storage.read(asset.relative_path)

    def file_url(self, asset: Asset) -> str:
        return self._storage.get_url(asset.relative_path)

    async def count(self) -> int:
        async with self._factory() as session:
            return await SqlAlchemyAssetRepository(session).count()


@task_handler(TASK_TYPE_DOWNLOAD_IMAGE)
async def download_image_handler(ctx: TaskContext) -> dict:
    from uuid import uuid4

    import httpx

    from mediaflow.db.base import utcnow
    from mediaflow.repositories.articles import SqlAlchemyArticleRepository
    from mediaflow.tasks.handlers.deps import get_services

    url = validate_image_url(str(ctx.payload.get("url", "")))
    article_id = ctx.payload.get("article_id")
    if article_id:
        async with ctx.session_factory() as session:
            article = await SqlAlchemyArticleRepository(session).get(str(article_id))
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")

    await ctx.set_progress(5.0, f"开始下载：{url}")
    ctx.check_cancel()

    max_bytes = DEFAULT_MAX_DOWNLOAD_BYTES
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
            async with client.stream("GET", url) as resp:
                if resp.status_code >= 400:
                    raise ValidationError(f"下载失败：HTTP {resp.status_code}")
                chunks: list[bytes] = []
                received = 0
                async for chunk in resp.aiter_bytes(64 * 1024):
                    received += len(chunk)
                    if received > max_bytes:
                        raise ValidationError(f"图片超过大小上限（{max_bytes // (1024 * 1024)}MB）")
                    chunks.append(chunk)
    except TaskCancelledError:
        raise
    except httpx.HTTPError as exc:
        raise ValidationError(f"下载失败：{exc}") from exc

    data = b"".join(chunks)
    if not data:
        raise ValidationError("下载内容为空")
    ctx.check_cancel()

    await ctx.set_progress(70.0, "校验图片元数据")
    image = parse_image_bytes(data)

    now = utcnow()
    key = f"images/{now:%Y/%m}/{uuid4().hex}.{image.ext}"
    await ctx.set_progress(85.0, "写入本地存储")
    # 业务层只依赖 StorageProvider，不直接碰文件系统（第四节约束）
    relative_path = await get_services().storage.save(key, image.data)

    async with ctx.session_factory() as session:
        repo = SqlAlchemyAssetRepository(session)
        asset = Asset(
            article_id=str(article_id) if article_id else None,
            url=url,
            relative_path=relative_path,
            filename=key.rsplit("/", 1)[-1],
            mime=image.mime,
            size_bytes=len(image.data),
            width=image.width,
            height=image.height,
            format=image.format,
        )
        await repo.add(asset)
        await session.commit()

    await ctx.log(
        f"已保存 {relative_path}（{image.format} {image.width}x{image.height}，"
        f"{len(image.data) // 1024}KB）"
    )
    return {
        "asset_id": asset.id,
        "relative_path": relative_path,
        "size_bytes": len(image.data),
    }
