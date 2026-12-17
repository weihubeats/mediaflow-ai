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

# SVG：Pillow 无法识别，但来源站点（尤其 logo/示意图）常用；单独按文本矢量图校验。
# 拒绝脚本与事件处理器，避免把可执行内容当作图片保存后被内联渲染。
_SVG_START_RE = re.compile(
    rb"^\s*(?:<\?xml[^>]*\?>\s*)?(?:<!--[\s\S]*?-->\s*)?<svg\b", re.IGNORECASE
)
_SVG_UNSAFE_RE = re.compile(
    rb"<\s*script\b|<\s*foreignObject\b|\bon[a-z]+\s*=|javascript\s*:|data\s*:\s*text/html",
    re.IGNORECASE,
)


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


def _svg_dimension(data: bytes, name: str) -> int | None:
    """从 SVG 根标签读取 width/height（仅用于展示元数据，解析失败不影响保存）。"""
    match = re.search(
        rb"<svg\b[^>]*\b" + name.encode() + rb"\s*=\s*[\"']?\s*(\d+(?:\.\d+)?)",
        data[:4096], re.IGNORECASE,
    )
    if not match:
        return None
    try:
        return int(float(match.group(1)))
    except (ValueError, OverflowError):
        return None


def parse_image_bytes(data: bytes) -> DownloadedImage:
    """用 Pillow 校验并提取图片元数据；非图片内容抛 ValidationError。"""
    from io import BytesIO

    from PIL import Image, UnidentifiedImageError

    # SVG 先于 Pillow 处理：Pillow 不识别矢量图，但它是来源站点的常见配图格式。
    if _SVG_START_RE.match(data):
        if _SVG_UNSAFE_RE.search(data):
            raise ValidationError("SVG 含脚本或事件处理器，拒绝保存")
        width = _svg_dimension(data, "width")
        height = _svg_dimension(data, "height")
        return DownloadedImage(
            data=data, mime="image/svg+xml", ext="svg",
            width=width, height=height, format="SVG",
        )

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
        self,
        url: str,
        *,
        article_id: str | None = None,
        source_id: str | None = None,
        referer: str | None = None,
    ) -> TaskRecord:  # noqa: F821
        url = validate_image_url(url)
        return await self._tasks.create(
            TASK_TYPE_DOWNLOAD_IMAGE,
            {"url": url, "article_id": article_id, "source_id": source_id, "referer": referer},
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
        self, *, article_id: str | None = None, source_id: str | None = None,
        limit: int = 100, offset: int = 0,
    ) -> tuple[list[Asset], int]:
        async with self._factory() as session:
            repo = SqlAlchemyAssetRepository(session)
            return await repo.list(
                article_id=article_id, source_id=source_id, limit=limit, offset=offset
            )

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


@dataclass(frozen=True)
class SavedImage:
    """下载并写入本地存储后的图片结果（尚未落 Asset 行）。"""

    url: str
    relative_path: str
    image: DownloadedImage

    @property
    def file_url(self) -> str:
        return f"/files/{self.relative_path}"


async def download_and_save_image(
    url: str,
    *,
    storage: StorageProvider,
    referer: str | None = None,
    max_bytes: int | None = None,
    check_cancel=None,
    on_progress=None,
) -> SavedImage:
    """下载单张图片到 StorageProvider（SSRF 防护 + Referer 防盗链）。

    不含数据库事务，调用方在拿到结果后自行短事务落 Asset 行。任务 handler 与
    管线"素材图片本地化"共用本函数，保证下载/校验行为单一来源。
    """
    from uuid import uuid4

    import httpx

    from mediaflow.db.base import utcnow
    from mediaflow.sources.ssrf import SafeHttpClient

    url = validate_image_url(url)
    # 运行时读取，便于测试/配置调整大小上限（默认参数会固化定义时的值）
    limit = max_bytes if max_bytes is not None else DEFAULT_MAX_DOWNLOAD_BYTES
    if on_progress:
        await on_progress(5.0, f"开始下载：{url}")
    if check_cancel:
        check_cancel()

    headers = {"Referer": referer} if referer else None
    try:
        async with SafeHttpClient(
            timeout_seconds=60, max_bytes=limit, headers=headers
        ) as client:
            response = await client.get(url, headers=headers)
    except TaskCancelledError:
        raise
    except httpx.HTTPError as exc:
        raise ValidationError(f"下载失败：{exc}") from exc
    if response.status_code >= 400:
        raise ValidationError(f"下载失败：HTTP {response.status_code}")
    data = response.content
    if not data:
        raise ValidationError("下载内容为空")
    if check_cancel:
        check_cancel()

    if on_progress:
        await on_progress(70.0, "校验图片元数据")
    image = parse_image_bytes(data)

    now = utcnow()
    key = f"images/{now:%Y/%m}/{uuid4().hex}.{image.ext}"
    if on_progress:
        await on_progress(85.0, "写入本地存储")
    # 业务层只依赖 StorageProvider，不直接碰文件系统（第四节约束）
    relative_path = await storage.save(key, image.data)
    return SavedImage(url=url, relative_path=relative_path, image=image)


async def persist_asset(
    saved: SavedImage,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    article_id: str | None = None,
    source_id: str | None = None,
) -> Asset:
    """短事务写入 Asset 行（独立提交，避免长事务）。"""
    async with session_factory() as session:
        repo = SqlAlchemyAssetRepository(session)
        asset = Asset(
            article_id=str(article_id) if article_id else None,
            source_id=str(source_id) if source_id else None,
            url=saved.url,
            relative_path=saved.relative_path,
            filename=saved.relative_path.rsplit("/", 1)[-1],
            mime=saved.image.mime,
            size_bytes=len(saved.image.data),
            width=saved.image.width,
            height=saved.image.height,
            format=saved.image.format,
        )
        await repo.add(asset)
        await session.commit()
        return asset


@task_handler(TASK_TYPE_DOWNLOAD_IMAGE)
async def download_image_handler(ctx: TaskContext) -> dict:
    from mediaflow.repositories.articles import SqlAlchemyArticleRepository
    from mediaflow.tasks.handlers.deps import get_services

    url = validate_image_url(str(ctx.payload.get("url", "")))
    article_id = ctx.payload.get("article_id")
    source_id = ctx.payload.get("source_id")
    referer = ctx.payload.get("referer") or None
    if article_id:
        async with ctx.session_factory() as session:
            article = await SqlAlchemyArticleRepository(session).get(str(article_id))
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")

    async def _progress(value: float, message: str) -> None:
        await ctx.set_progress(value, message)

    saved = await download_and_save_image(
        url,
        storage=get_services().storage,
        referer=referer,
        check_cancel=ctx.check_cancel,
        on_progress=_progress,
    )
    asset = await persist_asset(
        saved, ctx.session_factory, article_id=article_id, source_id=source_id
    )
    await ctx.log(
        f"已保存 {saved.relative_path}（{saved.image.format} "
        f"{saved.image.width}x{saved.image.height}，{len(saved.image.data) // 1024}KB）"
    )
    return {
        "asset_id": asset.id,
        "relative_path": saved.relative_path,
        "size_bytes": len(saved.image.data),
    }
