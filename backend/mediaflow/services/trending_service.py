"""热点采集：TrendingSource 抽象 + HackerNews / V2EX / Demo 实现。

Demo 来源离线可用（验收与测试不依赖外网）；网络来源失败时逐源记录日志，
任务聚合结果：全部失败才算任务失败。
"""

from __future__ import annotations

import asyncio
import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.models.topic import TrendingTopic
from mediaflow.repositories.topics import SqlAlchemyTopicRepository
from mediaflow.services.settings_service import SETTING_TRENDING, SettingsService
from mediaflow.tasks.context import TaskCancelledError, TaskContext
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

TASK_TYPE_TRENDING_COLLECT = "trending_collect"

_HTTP_TIMEOUT = 20.0


@dataclass(frozen=True)
class TopicItem:
    title: str
    url: str
    metric: int | None = None
    summary: str | None = None


class TrendingSource(ABC):
    """热点来源抽象：未来新增来源（微博热榜、Reddit…）实现本接口即可。"""

    name: str = "abstract"
    label: str = "Abstract"

    @abstractmethod
    async def fetch(self, *, limit: int) -> list[TopicItem]:
        """拉取热点列表（不落库）。"""


class HackerNewsSource(TrendingSource):
    name = "hackernews"
    label = "Hacker News"

    def __init__(self, *, base_url: str = "https://hacker-news.firebaseio.com/v0"):
        self._base = base_url.rstrip("/")

    async def fetch(self, *, limit: int = 15) -> list[TopicItem]:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            resp = await client.get(f"{self._base}/topstories.json")
            resp.raise_for_status()
            story_ids = resp.json()[:limit]

            semaphore = asyncio.Semaphore(5)

            async def fetch_one(story_id: int) -> TopicItem | None:
                async with semaphore:
                    item_resp = await client.get(f"{self._base}/item/{story_id}.json")
                    if item_resp.status_code != 200:
                        return None
                    data = item_resp.json() or {}
                    title = data.get("title") or ""
                    if not title:
                        return None
                    url = data.get("url") or f"https://news.ycombinator.com/item?id={story_id}"
                    return TopicItem(title=title, url=url, metric=data.get("score"))

            results = await asyncio.gather(*(fetch_one(sid) for sid in story_ids))
            return [item for item in results if item is not None]


class V2EXSource(TrendingSource):
    name = "v2ex"
    label = "V2EX"

    def __init__(self, *, base_url: str = "https://www.v2ex.com"):
        self._base = base_url.rstrip("/")

    async def fetch(self, *, limit: int = 15) -> list[TopicItem]:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            resp = await client.get(f"{self._base}/api/topics/hot.json")
            resp.raise_for_status()
            items = resp.json()[:limit]
        return [
            TopicItem(
                title=item.get("title", ""),
                url=item.get("url", ""),
                metric=item.get("replies"),
                summary=(item.get("content") or "")[:120] or None,
            )
            for item in items
            if item.get("title")
        ]


class DemoSource(TrendingSource):
    """离线演示来源：固定数据，用于无外网环境验收与自动化测试。"""

    name = "demo"
    label = "Demo（离线演示）"

    _FIXED = [
        ("本地优先架构为什么正在回潮", "https://demo.local/local-first", 128),
        ("SQLite 在 2026 年还能打吗：一份实测", "https://demo.local/sqlite-2026", 96),
        ("单人也做内容矩阵：工作流分享", "https://demo.local/solo-content", 73),
        ("用 FTS5 给笔记加全文搜索", "https://demo.local/fts5-notes", 64),
        ("AI 写作辅助的正确打开方式", "https://demo.local/ai-writing", 51),
        ("把长文拆成系列的最佳实践", "https://demo.local/article-series", 42),
        ("静态站点图床自托管指南", "https://demo.local/self-host-images", 35),
        ("FastAPI 后台任务的五种模式", "https://demo.local/fastapi-tasks", 29),
    ]

    async def fetch(self, *, limit: int = 15) -> list[TopicItem]:
        return [
            TopicItem(title=title, url=url, metric=metric) for title, url, metric in self._FIXED[:limit]
        ]


SOURCE_REGISTRY: dict[str, type[TrendingSource]] = {
    HackerNewsSource.name: HackerNewsSource,
    V2EXSource.name: V2EXSource,
    DemoSource.name: DemoSource,
}

SOURCE_INFO = [
    {"name": s.name, "label": s.label} for s in (HackerNewsSource, V2EXSource, DemoSource)
]


def build_source(name: str) -> TrendingSource:
    cls = SOURCE_REGISTRY.get(name)
    if cls is None:
        raise NotFoundError(f"未知热点来源: {name}")
    return cls()


class TrendingService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        task_service: TaskService,
        settings_service: SettingsService,
    ):
        self._factory = session_factory
        self._tasks = task_service
        self._settings = settings_service

    async def list_topics(
        self,
        *,
        source: str | None = None,
        bookmarked: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TrendingTopic], int]:
        async with self._factory() as session:
            repo = SqlAlchemyTopicRepository(session)
            return await repo.list(
                source=source, bookmarked=bookmarked, limit=limit, offset=offset
            )

    async def set_bookmark(self, topic_id: str, *, bookmarked: bool | None = None) -> TrendingTopic:
        async with self._factory() as session:
            topic = await session.get(TrendingTopic, topic_id)
            if topic is None:
                raise NotFoundError(f"热点话题不存在: {topic_id}")
            topic.bookmarked = (not topic.bookmarked) if bookmarked is None else bool(bookmarked)
            topic.updated_at = utcnow()
            await session.commit()
            await session.refresh(topic)
            return topic

    async def enqueue_collect(self, source: str | None = None) -> object:
        """创建采集任务；source 为空表示按设置采集全部启用来源。"""
        if source is not None and source not in SOURCE_REGISTRY:
            raise NotFoundError(f"未知热点来源: {source}")
        return await self._tasks.create(
            TASK_TYPE_TRENDING_COLLECT, {"source": source}, timeout_seconds=180, dedup=True
        )

    async def collect(self, source_name: str, *, limit: int = 15) -> dict:
        """采集单来源并落库（去重）。返回统计。"""
        source = build_source(source_name)
        items = await source.fetch(limit=limit)
        inserted = duplicates = 0
        now = utcnow()
        async with self._factory() as session:
            repo = SqlAlchemyTopicRepository(session)
            for item in items:
                url_hash = hashlib.sha256(item.url.encode()).hexdigest()
                if await repo.exists(source.name, url_hash):
                    duplicates += 1
                    continue
                await repo.add(
                    TrendingTopic(
                        source=source.name,
                        title=item.title[:500],
                        url=item.url,
                        url_hash=url_hash,
                        metric=item.metric,
                        summary=item.summary,
                        collected_at=now,
                    )
                )
                inserted += 1
            await session.commit()
        return {
            "source": source.name,
            "fetched": len(items),
            "inserted": inserted,
            "duplicates": duplicates,
        }

    async def sources_status(self) -> list[dict]:
        config = await self._settings.get(SETTING_TRENDING)
        enabled = set(config.get("sources", []))
        return [
            {
                "name": info["name"],
                "label": info["label"],
                "enabled": info["name"] in enabled,
            }
            for info in SOURCE_INFO
        ]


@task_handler(TASK_TYPE_TRENDING_COLLECT)
async def trending_collect_handler(ctx: TaskContext) -> dict:
    settings_service = SettingsService(ctx.session_factory)
    config = await settings_service.get(SETTING_TRENDING)
    max_per_source = int(config.get("max_per_source", 15))

    requested = ctx.payload.get("source")
    if requested:
        sources = [str(requested)]
    else:
        sources = [str(s) for s in config.get("sources", []) if s in SOURCE_REGISTRY]
    if not sources:
        raise ValidationError("没有可用的热点来源（检查设置中的来源配置）")

    await ctx.set_progress(5.0, f"开始采集 {len(sources)} 个来源")
    results: list[dict] = []
    errors: list[str] = []
    for index, name in enumerate(sources):
        ctx.check_cancel()
        base = 5 + index * (90 / len(sources))
        await ctx.set_progress(base, f"采集 {name}…")
        try:
            stat = await _collect_with_service(ctx, name, max_per_source)
            results.append(stat)
            await ctx.log(
                f"{name}: 拉取 {stat['fetched']} 条，新增 {stat['inserted']}，"
                f"重复 {stat['duplicates']}"
            )
        except TaskCancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 单源失败不拖垮整批
            errors.append(f"{name}: {exc}")
            await ctx.log(f"{name} 采集失败：{exc}", "ERROR")
        await ctx.set_progress(min(95.0, base + 90 / len(sources)))

    if not results:
        raise ValidationError("全部来源采集失败：" + "；".join(errors))
    if errors:
        await ctx.log("部分来源失败：" + "；".join(errors), "WARN")
    return {"results": results, "errors": errors}


async def _collect_with_service(ctx: TaskContext, name: str, limit: int) -> dict:
    """handler 复用容器里装配好的 TrendingService（含 session 工厂）。"""
    from mediaflow.tasks.handlers.deps import get_services

    services = get_services()
    return await services.trending_service.collect(name, limit=limit)
