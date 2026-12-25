"""SourceService（第六、七节）：来源的入库/去重/抓取编排/手动粘贴/重抓。

抓取耗时部分全部走 TaskWorker（source_fetch 任务）；Provider 依赖的
业务配置（GitHub Token / Reader / Twitter 凭证）在执行时从设置表读取。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.models.source import (
    SOURCE_FAILED,
    SOURCE_FETCHED,
    SOURCE_MANUAL_REQUIRED,
    SOURCE_PENDING,
    Source,
)
from mediaflow.repositories.sources import SqlAlchemySourceRepository
from mediaflow.sources.base import SOURCE_MANUAL, SourceDocument
from mediaflow.sources.blog.provider import ReaderConfig, WaybackConfig
from mediaflow.sources.factory import build_provider
from mediaflow.sources.github.client import GitHubConfig
from mediaflow.sources.twitter.provider import TwitterConfig
from mediaflow.sources.urls import detect_source_type, url_hash
from mediaflow.tasks.context import TaskContext
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

TASK_TYPE_SOURCE_FETCH = "source_fetch"

logger = logging.getLogger(__name__)

MAX_RAW_STORE = 200_000
MAX_CONTENT_STORE = 300_000


def parse_warnings(raw: str | None) -> list[str]:
    import json

    if not raw:
        return []
    try:
        decoded = json.loads(raw)
        return decoded if isinstance(decoded, list) else []
    except json.JSONDecodeError:
        return []


def dump_warnings(warnings: list[str]) -> str:
    import json

    return json.dumps(warnings, ensure_ascii=False)


async def load_provider_configs(settings_service) -> dict:  # noqa: ANN001
    """从设置表读取 Provider 凭证配置（GitHub Token / Reader / Twitter）。"""
    from mediaflow.services.settings_service import SETTING_GITHUB, SETTING_READER, SETTING_TWITTER

    github_cfg = await settings_service.get(SETTING_GITHUB)
    reader_cfg = await settings_service.get(SETTING_READER)
    twitter_cfg = await settings_service.get(SETTING_TWITTER)
    return {
        "github": GitHubConfig(token=github_cfg.get("token") or ""),
        "reader": ReaderConfig(
            enabled=bool(reader_cfg.get("enabled", True)),
            base_url=reader_cfg.get("base_url") or "https://r.jina.ai",
            api_key=reader_cfg.get("api_key") or "",
        ),
        "wayback": WaybackConfig(enabled=True),
        "twitter": TwitterConfig(
            bearer_token=twitter_cfg.get("bearer_token") or "",
            extract_base_url=twitter_cfg.get("extract_base_url") or "",
        ),
    }


class SourceService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], *,
                 task_service: TaskService, settings_service, storage=None):
        self._factory = session_factory
        self._tasks = task_service
        self._settings = settings_service
        self._storage = storage

    # ---- 配置装载 ----

    async def _provider_configs(self) -> dict:
        return await load_provider_configs(self._settings)

    def _repo(self, session: AsyncSession) -> SqlAlchemySourceRepository:
        return SqlAlchemySourceRepository(session)

    # ---- inspect（轻探测，同步快速返回） ----

    async def inspect(self, url: str) -> dict:
        url = validate_url_input(url)
        source_type = detect_source_type(url)
        configs = await self._provider_configs()
        provider = build_provider(source_type, **configs)
        try:
            return await provider.inspect(url)
        except Exception as exc:  # noqa: BLE001 inspect 失败返回可解释的错误
            return {
                "source_type": source_type,
                "target_kind": "",
                "normalized_url": url,
                "error": str(exc),
            }

    # ---- enqueue fetch（去重复用 / 显式重抓） ----

    async def enqueue_fetch(self, url: str, *, force: bool = False,
                            options: dict | None = None) -> dict:
        """创建抓取任务（url_hash 唯一约束下的复用语义）：

        - 同 URL 已有 FETCHED/MANUAL_REQUIRED 记录 → 复用（reused=True）；
        - 同 URL 已有 PENDING 且任务仍在排队/执行 → 复用该任务；
        - 同 URL 已有 FAILED/PENDING（任务已死）→ 重置该行重新入队；
        - force=True：无条件重置重新抓取。
        """
        url = validate_url_input(url)
        normalized_hash = url_hash(url)
        source_type = detect_source_type(url)

        from mediaflow.models.task import TASK_PENDING, TASK_RUNNING

        async with self._factory() as session:
            repo = self._repo(session)
            existing = await repo.get_by_hash(normalized_hash)
            if existing is not None and not force:
                if existing.fetch_status in (SOURCE_FETCHED, SOURCE_MANUAL_REQUIRED):
                    return {"source": existing, "task_id": existing.task_id, "reused": True}
                if existing.fetch_status == SOURCE_PENDING and existing.task_id:
                    task = await self._tasks.get(existing.task_id)
                    if task.status in (TASK_PENDING, TASK_RUNNING):
                        return {"source": existing, "task_id": existing.task_id, "reused": True}

            if existing is not None:
                # FAILED / 僵死的 PENDING / force：重置原行（保持唯一约束）
                existing.fetch_status = SOURCE_PENDING
                existing.error_message = None
                existing.task_id = None
                existing.updated_at = datetime.now(UTC).replace(tzinfo=None)
                source = existing
            else:
                source = Source(
                    url=url,
                    url_hash=normalized_hash,
                    source_type=source_type,
                    target_kind="",
                    fetch_status=SOURCE_PENDING,
                )
            await repo.add(source)
            await session.commit()

        task = await self._tasks.create(
            TASK_TYPE_SOURCE_FETCH,
            {"source_id": source.id, "options": options or {}},
            timeout_seconds=600,
        )
        await self._bind_task(source.id, task.id)
        return {"source": source, "task_id": task.id, "reused": False}

    async def submit_manual(self, *, url: str | None, title: str, content: str) -> Source:
        """手动粘贴正文：直接落库为 SUCCESS，不走任务。"""
        if not (content or "").strip():
            raise ValidationError("粘贴内容不能为空")
        url = (url or "").strip()
        if url:
            url = validate_url_input(url)
        source_type = detect_source_type(url) if url else SOURCE_MANUAL
        document = await self._build_manual_document(url, source_type, title, content)

        async with self._factory() as session:
            repo = self._repo(session)
            if url:
                h = url_hash(url)
                existing = await repo.get_by_hash(h)
                if existing is not None:
                    # 手动粘贴覆盖已有记录（可能是 MANUAL_REQUIRED 的占位）
                    self._apply_document(existing, document)
                    await session.commit()
                    return existing
            source = Source(
                url=url or f"manual://{title[:40] or 'untitled'}",
                url_hash=url_hash(url) if url else f"manual-{uuid4().hex}",
                source_type=source_type if url else SOURCE_MANUAL,
                target_kind=str((document.metadata or {}).get("target_kind", "manual_text")),
                fetch_status=SOURCE_FETCHED,
            )
            self._apply_document(source, document)
            await repo.add(source)
            await session.commit()
            return source

    async def refetch(self, source_id: str, *, options: dict | None = None) -> dict:
        """显式重新抓取：重置状态并入队新任务。"""
        source = await self.get(source_id)
        if source.source_type == SOURCE_MANUAL:
            raise InvalidStateError("手动粘贴的来源没有可重抓的 URL")
        if not source.url:
            raise InvalidStateError("该来源没有 URL")

        async with self._factory() as session:
            repo = self._repo(session)
            row = await repo.get(source_id)
            if row is None:
                raise NotFoundError(f"来源不存在: {source_id}")
            row.fetch_status = SOURCE_PENDING
            row.error_message = None
            row.task_id = None
            row.updated_at = datetime.now(UTC).replace(tzinfo=None)
            await session.commit()

        task = await self._tasks.create(
            TASK_TYPE_SOURCE_FETCH,
            {"source_id": source_id, "options": options or {}},
            timeout_seconds=600,
        )
        await self._bind_task(source_id, task.id)
        return {"source": await self.get(source_id), "task_id": task.id}

    async def refresh_inline(self, source_id: str, *, options: dict | None = None) -> Source:
        """同步重抓（不进任务队列）：生成管线发现素材格式过期时自动修复。"""
        return await refresh_source_inline(
            self._factory, source_id, options=options
        )

    # ---- 查询 ----

    async def get(self, source_id: str) -> Source:
        async with self._factory() as session:
            source = await self._repo(session).get(source_id)
            if source is None:
                raise NotFoundError(f"来源不存在: {source_id}")
            return source

    async def get_by_url(self, url: str) -> Source | None:
        async with self._factory() as session:
            return await self._repo(session).get_by_hash(url_hash(url))

    async def list(self, *, status: str | None = None, source_type: str | None = None,
                   limit: int = 50, offset: int = 0) -> tuple[list[Source], int]:
        async with self._factory() as session:
            return await self._repo(session).list(
                status=status, source_type=source_type, limit=limit, offset=offset
            )

    async def update_material_filter(self, source_id: str, payload: dict) -> dict:
        """保存素材过滤偏好（策略/手动分类/恢复开关）；只改 metadata_json，原文与 document 不变。"""
        from mediaflow.media.image_semantics import normalize_image_preferences
        from mediaflow.sources.material_view import STRATEGIES, normalize_overrides

        body = payload if isinstance(payload, dict) else {}
        async with self._factory() as session:
            source = await self._repo(session).get(source_id)
            if source is None:
                raise NotFoundError(f"来源不存在: {source_id}")
            metadata = dict(source.metadata_json or {})
            current = dict(metadata.get("material_filter") or {})
            strategy = body.get("strategy")
            if strategy is not None:
                strategy = str(strategy).strip().lower()
                if strategy not in STRATEGIES:
                    raise ValidationError(f"未知过滤策略: {strategy}（可选 {', '.join(STRATEGIES)}）")
                current["strategy"] = strategy
            if "overrides" in body:
                overrides = normalize_overrides(body.get("overrides"))
                merged: dict[str, dict] = {
                    str(item.get("section_key")): dict(item)
                    for item in (current.get("overrides") or [])
                    if isinstance(item, dict) and item.get("section_key")
                }
                for item in overrides:
                    merged[str(item["section_key"])] = item
                current["overrides"] = list(merged.values())
            if "image_preferences" in body:
                # 图片准入偏好：角色、启用/禁用、目标章节、插入位置；非法字段过滤后持久化
                current["image_preferences"] = normalize_image_preferences(body.get("image_preferences"))
            metadata["material_filter"] = current
            source.metadata_json = metadata
            await session.commit()
            return current

    async def delete(self, source_id: str) -> None:
        async with self._factory() as session:
            ok = await self._repo(session).delete(source_id)
            await session.commit()
        if not ok:
            raise NotFoundError(f"来源不存在: {source_id}")

    async def count(self) -> int:
        async with self._factory() as session:
            return await self._repo(session).count()

    # ---- 内部 ----

    async def _bind_task(self, source_id: str, task_id: str) -> None:
        async with self._factory() as session:
            source = await self._repo(session).get(source_id)
            if source is not None:
                source.task_id = task_id
                await session.commit()

    async def _build_manual_document(self, url: str | None, source_type: str,
                                     title: str, content: str) -> SourceDocument:
        provider = build_provider(source_type if url else SOURCE_MANUAL, **await self._provider_configs())
        document = await provider.fetch(url or "", options={"title": title}, manual_text=content)
        if title.strip():
            document.title = title.strip()  # 用户显式给出的标题优先
        return document

    @staticmethod
    def _apply_document(source: Source, document: SourceDocument) -> None:
        """把 SourceDocument 写入 Source 行。"""
        source.source_type = document.source_type
        source.target_kind = str((document.metadata or {}).get("target_kind", ""))
        source.fetch_status = _STATUS_BY_DOC.get(document.fetch_status, SOURCE_FETCHED)
        source.title = (document.title or "")[:500]
        source.author = (document.author or "")[:200]
        source.description = (document.description or "")[:2000]
        source.content = (document.content or "")[:MAX_CONTENT_STORE]
        source.markdown_content = (document.markdown_content or "")[:MAX_CONTENT_STORE]
        source.document = document.to_dict()
        source.metadata_json = document.metadata or {}
        source.warnings = dump_warnings(document.warnings)
        analysis = (document.metadata or {}).get("analysis")
        if analysis:
            source.analysis = analysis
        source.fetched_at = datetime.now(UTC).replace(tzinfo=None)


async def refresh_source_inline(
    session_factory: async_sessionmaker[AsyncSession],
    source_id: str,
    *,
    options: dict | None = None,
) -> Source:
    """同步重抓一个来源并落库（不经任务队列，供生成管线自动修复旧素材）。"""
    from mediaflow.services.settings_service import SettingsService

    async with session_factory() as session:
        row = await SqlAlchemySourceRepository(session).get(source_id)
        if row is None:
            raise NotFoundError(f"来源不存在: {source_id}")
        url = row.url
        source_type = row.source_type
    if not url or source_type == SOURCE_MANUAL:
        raise InvalidStateError("该来源没有可重抓的 URL")

    configs = await load_provider_configs(SettingsService(session_factory))
    provider = build_provider(detect_source_type(url), **configs)
    document = await provider.fetch(url, options=options or {})

    async with session_factory() as session:
        repo = SqlAlchemySourceRepository(session)
        row = await repo.get(source_id)
        if row is None:
            raise NotFoundError(f"来源不存在: {source_id}")
        SourceService._apply_document(row, document)
        await session.commit()

    async with session_factory() as session:
        refreshed = await SqlAlchemySourceRepository(session).get(source_id)
    if refreshed is None:
        raise NotFoundError(f"来源不存在: {source_id}")
    return refreshed


_STATUS_BY_DOC = {
    "fetched": SOURCE_FETCHED,
    "manual_required": SOURCE_MANUAL_REQUIRED,
    "failed": SOURCE_FAILED,
}


def validate_url_input(url: str) -> str:
    """入口校验：非空 + 仅 http/https（SSRF 第一层）。"""
    url = (url or "").strip()
    if not url:
        raise ValidationError("URL 不能为空")
    from mediaflow.sources.ssrf import validate_url

    return validate_url(url)


# ---- source_fetch 任务 handler ----

@task_handler(TASK_TYPE_SOURCE_FETCH)
async def source_fetch_handler(ctx: TaskContext) -> dict:
    """后台抓取任务：Provider 执行 + 落库 + 图片入 AssetService。"""
    from mediaflow.services.asset_service import AssetService
    from mediaflow.tasks.handlers.deps import get_services

    services = get_services()
    source_id = str(ctx.payload.get("source_id", ""))
    options = dict(ctx.payload.get("options") or {})

    # 短事务读来源
    async with ctx.session_factory() as session:
        source = await SqlAlchemySourceRepository(session).get(source_id)
        if source is None:
            raise NotFoundError(f"来源不存在: {source_id}")
        url = source.url
        fetch_status = source.fetch_status
    if fetch_status == SOURCE_MANUAL_REQUIRED:
        # 等待手动粘贴的占位记录：任务直接成功结束（源状态已是 MANUAL_REQUIRED）
        return {"source_id": source_id, "status": SOURCE_MANUAL_REQUIRED}

    configs = await load_provider_configs(services.settings_service)
    source_type = detect_source_type(url)
    provider = build_provider(source_type, **configs)
    provider._progress_hook = _make_progress_hook(ctx)  # noqa: SLF001 注入进度回调
    ctx.check_cancel()

    await ctx.set_progress(15.0, f"开始抓取（{source_type}）")
    try:
        document = await provider.fetch(url, options=options)
    except Exception as exc:
        # 抓取失败：来源行落 FAILED（任务系统仍按重试策略回队）
        from mediaflow.db.base import utcnow

        async with ctx.session_factory() as session:
            repo = SqlAlchemySourceRepository(session)
            row = await repo.get(source_id)
            if row is not None:
                row.fetch_status = SOURCE_FAILED
                row.error_message = str(exc)[:2000]
                row.updated_at = utcnow()
                await session.commit()
        raise
    ctx.check_cancel()

    await ctx.set_progress(70.0, "写入来源记录")
    async with ctx.session_factory() as session:
        repo = SqlAlchemySourceRepository(session)
        row = await repo.get(source_id)
        if row is None:
            raise NotFoundError(f"来源不存在: {source_id}")
        SourceService._apply_document(row, document)
        await session.commit()

    # 有效图片交给现有 AssetService（StorageProvider 链路）下载
    downloaded = 0
    if document.images:
        asset_service = AssetService(
            ctx.session_factory, storage=services.storage, task_service=services.task_service
        )
        for image in document.images[:10]:
            try:
                task = await asset_service.enqueue_download(
                    image.url, source_id=source_id, category="auto"
                )
                downloaded += 1
                await ctx.log(f"图片下载已入队: {image.url[:80]} (task={task.id[:8]})")
            except Exception as exc:  # noqa: BLE001 单图失败不阻断
                await ctx.log(f"图片入队失败 {image.url[:80]}: {exc}", "WARN")

    await ctx.set_progress(100.0, "抓取完成")
    return {
        "source_id": source_id,
        "source_type": document.source_type,
        "status": _STATUS_BY_DOC.get(document.fetch_status, "FETCHED"),
        "images_enqueued": downloaded,
        "warnings": document.warnings,
    }


def _make_progress_hook(ctx: TaskContext):
    """抓取阶段进度回调：日志 + 15%~70% 线性推进。"""
    state = {"step": 0}

    async def hook(message: str) -> None:
        state["step"] += 1
        await ctx.log(message)
        progress = min(70.0, 15.0 + state["step"] * 5.0)
        await ctx.set_progress(progress, message)

    return hook
