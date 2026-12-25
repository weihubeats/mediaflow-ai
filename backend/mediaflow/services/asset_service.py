"""素材（图片）服务：下载编排走任务系统，文件读写只经 StorageProvider。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.models.asset import Asset
from mediaflow.repositories.assets import SqlAlchemyAssetRepository
from mediaflow.services.svg_sanitizer import looks_like_svg, sanitize_svg
from mediaflow.storage.base import StorageProvider
from mediaflow.tasks.context import TaskCancelledError, TaskContext
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

logger = logging.getLogger(__name__)

TASK_TYPE_DOWNLOAD_IMAGE = "download_image"

DEFAULT_MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024  # 25MB（独立下载任务默认上限）
DEFAULT_DOWNLOAD_TIMEOUT_SECONDS = 60.0
# 协作式取消轮询间隔：等待网络请求时定期检查取消信号，避免长时间卡在不可中断的 await
CANCEL_POLL_INTERVAL_SECONDS = 0.05


class ImageTooLargeError(ValidationError):
    """图片超过允许的字节上限（单图预算 / 剩余总量预算）。"""

_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)

# 允许的图片格式（Pillow 识别）
_ALLOWED_FORMATS = {"PNG", "JPEG", "GIF", "WEBP", "BMP"}
_EXT_BY_FORMAT = {"PNG": "png", "JPEG": "jpg", "GIF": "gif", "WEBP": "webp", "BMP": "bmp"}

# SVG：Pillow 无法识别，但来源站点（尤其 logo/示意图）常用；由 svg_sanitizer 做
# defusedxml 安全解析 + nh3 白名单净化（元素/属性/CSS/外部引用），不合规内容直接拒绝。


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
    """用 Pillow 校验并提取图片元数据；SVG 经安全净化后保存；非图片内容抛 ValidationError。"""
    from io import BytesIO

    from PIL import Image, UnidentifiedImageError

    # SVG 先于 Pillow 处理：Pillow 不识别矢量图，但它是来源站点的常见配图格式。
    # 保存的是净化后的 SVG 字节（剥离脚本/事件/外部引用/CSS url 等），不是原始内容。
    if looks_like_svg(data):
        sanitized = sanitize_svg(data)
        return DownloadedImage(
            data=sanitized.data, mime="image/svg+xml", ext="svg",
            width=sanitized.width, height=sanitized.height, format="SVG",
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
        category: str = "manual",
    ) -> TaskRecord:  # noqa: F821
        url = validate_image_url(url)
        normalized = category if category in {"auto", "manual"} else "manual"
        return await self._tasks.create(
            TASK_TYPE_DOWNLOAD_IMAGE,
            {
                "url": url,
                "article_id": article_id,
                "source_id": source_id,
                "referer": referer,
                "category": normalized,
            },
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
        category: str | None = None, limit: int = 100, offset: int = 0,
    ) -> tuple[list[Asset], int]:
        async with self._factory() as session:
            repo = SqlAlchemyAssetRepository(session)
            return await repo.list(
                article_id=article_id, source_id=source_id, category=category,
                limit=limit, offset=offset,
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
    content_hash: str = ""
    existing_asset: Asset | None = None

    @property
    def file_url(self) -> str:
        return f"/files/{self.relative_path}"


def _safe_project_segment(source_id: str | None) -> str:
    """把 source_id 规范化为可安全用于相对路径的目录名。"""
    raw = re.sub(r"[^A-Za-z0-9._-]", "", str(source_id or ""))[:64]
    if not raw or raw in {".", ".."} or ".." in raw:
        return "unknown"
    return raw


def _storage_key(
    image: DownloadedImage, *, content_hash: str, category: str, source_id: str | None
) -> str:
    """按分类/项目分目录，并以内容哈希命名，天然避免同图重复落盘。"""
    now = utcnow()
    digest = content_hash[:16]
    if category == "auto":
        project = _safe_project_segment(source_id)
        return f"images/auto/{project}/{now:%Y/%m}/{digest}.{image.ext}"
    return f"images/manual/{now:%Y/%m}/{digest}.{image.ext}"


async def find_reusable_asset(
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageProvider,
    *,
    url: str,
    content_hash: str = "",
) -> Asset | None:
    """按 URL 或内容哈希找已本地化且文件仍存在的 Asset（短事务，不碰文件系统）。"""
    async with session_factory() as session:
        repo = SqlAlchemyAssetRepository(session)
        asset = await repo.get_by_url(url) if url else None
        if asset is None and content_hash:
            asset = await repo.get_by_content_hash(content_hash)
    if asset is None:
        return None
    if not await storage.exists(asset.relative_path):
        return None
    return asset


async def _await_with_cancel(awaitable, check_cancel):
    """等待异步操作，同时轮询协作式取消信号；取消时中止底层请求并向上传播。"""
    if check_cancel is None:
        return await awaitable
    task = asyncio.ensure_future(awaitable)
    try:
        while not task.done():
            done, _ = await asyncio.wait({task}, timeout=CANCEL_POLL_INTERVAL_SECONDS)
            if done:
                break
            check_cancel()
        return task.result()
    except BaseException:
        if not task.done():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001 - 清理阶段忽略子任务异常，保留原始取消
                pass
        raise


async def discard_stored_image(relative_path: str, storage: StorageProvider) -> None:
    """删除已写入存储但未落 Asset 的文件，避免取消/预算丢弃留下孤儿文件。"""
    try:
        await storage.delete(relative_path)
    except Exception as exc:  # noqa: BLE001 - 清理失败只告警，不覆盖原始异常
        logger.warning("清理未关联图片文件失败 %s：%s", relative_path, exc)


async def discard_saved_image(saved: SavedImage, storage: StorageProvider) -> None:
    await discard_stored_image(saved.relative_path, storage)


async def download_and_save_image(
    url: str,
    *,
    storage: StorageProvider,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    category: str = "manual",
    source_id: str | None = None,
    referer: str | None = None,
    max_bytes: int | None = None,
    timeout_seconds: float | None = None,
    check_cancel=None,
    on_progress=None,
) -> SavedImage:
    """下载单张图片到 StorageProvider（SSRF 防护 + Referer 防盗链）。

    不含数据库事务，调用方在拿到结果后自行短事务落 Asset 行。任务 handler 与
    管线"素材图片本地化"共用本函数，保证下载/校验行为单一来源。

    取消语义：
    - 请求前、请求中（流式分块 + 轮询）、响应后、解析后、写文件后、落库前均检查取消；
    - 取消（TaskCancelledError / asyncio.CancelledError）原样传播，不转成普通下载失败；
    - 文件已写入但未成功返回/未落库时清理文件，不留未关联文件。
    """
    import httpx

    from mediaflow.sources.ssrf import ResponseTooLargeError, SafeHttpClient

    url = validate_image_url(url)
    # 运行时读取，便于测试/配置调整大小上限（默认参数会固化定义时的值）
    limit = max_bytes if max_bytes is not None else DEFAULT_MAX_DOWNLOAD_BYTES
    timeout = (
        float(timeout_seconds)
        if timeout_seconds is not None and timeout_seconds > 0
        else DEFAULT_DOWNLOAD_TIMEOUT_SECONDS
    )
    if on_progress:
        await on_progress(5.0, f"开始下载：{url}")
    if check_cancel:
        check_cancel()

    headers = {"Referer": referer} if referer else None
    try:
        async with SafeHttpClient(
            timeout_seconds=timeout, max_bytes=limit, headers=headers
        ) as client:
            response = await _await_with_cancel(
                client.get(url, headers=headers, check_cancel=check_cancel),
                check_cancel,
            )
    except (TaskCancelledError, asyncio.CancelledError):
        raise
    except ResponseTooLargeError as exc:
        raise ImageTooLargeError(f"图片超过大小上限（{limit} 字节）: {url}") from exc
    except ValidationError as exc:
        if "大小上限" in str(exc):
            raise ImageTooLargeError(f"图片超过大小上限（{limit} 字节）: {url}") from exc
        raise
    except httpx.HTTPError as exc:
        raise ValidationError(f"下载失败：{exc}") from exc
    if response.status_code >= 400:
        raise ValidationError(f"下载失败：HTTP {response.status_code}")
    data = response.content
    if len(data) > limit:
        raise ImageTooLargeError(f"图片超过大小上限（{limit} 字节）: {url}")
    if not data:
        raise ValidationError("下载内容为空")
    # 下载完成后、文件写入前检查取消
    if check_cancel:
        check_cancel()

    if on_progress:
        await on_progress(70.0, "校验图片元数据")
    image = parse_image_bytes(data)
    if check_cancel:
        check_cancel()

    content_hash = hashlib.sha256(image.data).hexdigest()
    if session_factory is not None:
        # 仅复用文件仍在 storage 中的 Asset；历史行文件缺失时重新按内容寻址路径写回
        existing = await find_reusable_asset(
            session_factory, storage, url=url, content_hash=content_hash
        )
        if existing is not None:
            if check_cancel:
                check_cancel()
            return SavedImage(
                url=url,
                relative_path=existing.relative_path,
                image=image,
                content_hash=content_hash,
                existing_asset=existing,
            )
    key = _storage_key(
        image, content_hash=content_hash, category=category, source_id=source_id
    )
    if on_progress:
        await on_progress(85.0, "写入本地存储")
    # 业务层只依赖 StorageProvider，不直接碰文件系统（第四节约束）
    relative_path: str | None = None
    try:
        relative_path = await storage.save(key, image.data)
        # 文件写入后再次检查取消；若已取消则清理文件，避免留下未关联文件
        if check_cancel:
            check_cancel()
    except BaseException:
        if relative_path:
            await discard_stored_image(relative_path, storage)
        raise
    return SavedImage(
        url=url, relative_path=relative_path, image=image, content_hash=content_hash
    )


async def persist_asset(
    saved: SavedImage,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    article_id: str | None = None,
    source_id: str | None = None,
    category: str = "manual",
    check_cancel=None,
) -> Asset:
    """短事务写入 Asset 行（独立提交，避免长事务）；取消时不写入新 Asset。"""
    if check_cancel:
        check_cancel()
    if saved.existing_asset is not None:
        return saved.existing_asset
    async with session_factory() as session:
        if check_cancel:
            check_cancel()
        repo = SqlAlchemyAssetRepository(session)
        # 短事务内再查一次，防止并发下载同一图片导致重复入库
        existing = await repo.get_by_url(saved.url)
        if existing is None and saved.content_hash:
            existing = await repo.get_by_content_hash(saved.content_hash)
        if existing is not None:
            return existing
        asset = Asset(
            article_id=str(article_id) if article_id else None,
            source_id=str(source_id) if source_id else None,
            category=category if category in {"auto", "manual"} else "manual",
            content_hash=saved.content_hash or None,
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
        if check_cancel:
            check_cancel()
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
    # 显式分类优先；兼容升级前已入队、未带 category 的旧任务（带 source_id 的按采集归类）
    raw_category = ctx.payload.get("category")
    category = (
        raw_category
        if raw_category in {"auto", "manual"}
        else ("auto" if source_id else "manual")
    )
    if article_id:
        async with ctx.session_factory() as session:
            article = await SqlAlchemyArticleRepository(session).get(str(article_id))
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")

    async def _progress(value: float, message: str) -> None:
        await ctx.set_progress(value, message)

    storage = get_services().storage
    # 主动下载前先按 URL 复用已有素材，避免重复下载与重复保存
    existed = await find_reusable_asset(ctx.session_factory, storage, url=url)
    if existed is not None:
        await ctx.log(f"复用已有素材 {existed.relative_path}（按 URL 去重）")
        return {
            "asset_id": existed.id,
            "relative_path": existed.relative_path,
            "size_bytes": existed.size_bytes,
            "deduplicated": True,
        }
    saved = await download_and_save_image(
        url,
        storage=storage,
        session_factory=ctx.session_factory,
        category=category,
        source_id=source_id,
        referer=referer,
        check_cancel=ctx.check_cancel,
        on_progress=_progress,
    )
    try:
        # 取消检查贯穿到 Asset 落库前；若取消/失败未落库，清理已写入文件
        asset = await persist_asset(
            saved,
            ctx.session_factory,
            article_id=article_id,
            source_id=source_id,
            category=category,
            check_cancel=ctx.check_cancel,
        )
    except BaseException:
        await discard_saved_image(saved, storage)
        raise
    if asset.relative_path != saved.relative_path:
        # 并发下载撞到同图已有 Asset：丢弃本次多写的文件，只留一份
        await discard_saved_image(saved, storage)
    await ctx.log(
        f"已保存 {asset.relative_path}（{saved.image.format} "
        f"{saved.image.width}x{saved.image.height}，{len(saved.image.data) // 1024}KB）"
    )
    return {
        "asset_id": asset.id,
        "relative_path": asset.relative_path,
        "size_bytes": len(saved.image.data),
        "deduplicated": saved.existing_asset is not None
        or asset.relative_path != saved.relative_path,
    }
