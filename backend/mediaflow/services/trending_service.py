"""热点采集：Provider 注册表 + 任务落库。

新增来源实现 TrendingSource 并放入 SOURCE_REGISTRY，不改采集任务的
「逐源失败隔离、全部失败才失败、Worker 重试」流程。
AI 调用和来源抓取都不持有数据库事务。
"""

from __future__ import annotations

import asyncio
import json
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.base import GenerateRequest
from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.generation.prompt_store import PromptStore
from mediaflow.models.source import SOURCE_FETCHED
from mediaflow.models.task import TASK_CANCELLED, TASK_FAILED, TASK_SUCCESS
from mediaflow.models.topic import TOPIC_STATUSES, TrendingTopic
from mediaflow.repositories.topics import SqlAlchemyTopicRepository
from mediaflow.services.settings_service import SETTING_TRENDING, SETTING_TWITTER, SettingsService
from mediaflow.tasks.context import TaskCancelledError, TaskContext
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService
from mediaflow.trending.normalize import (
    hot_score_from_metric,
    summaries_similar,
    titles_similar,
    topic_url_hash,
)
from mediaflow.trending.providers import (
    SOURCE_REGISTRY,
    HackerNewsSource,
    TopicDraft,
    build_source,
    source_catalog,
)

TASK_TYPE_TRENDING_COLLECT = "trending_collect"
TASK_TYPE_TRENDING_ANALYZE = "trending_analyze"
TASK_TYPE_TRENDING_COMPOSE = "trending_compose"
TASK_TYPE_TRENDING_EXPLORE = "trending_explore"
TASK_TYPE_TRENDING_SUMMARIZE = "trending_summarize_zh"

NEWS_SOURCES = ("hackernews", "v2ex", "rss", "custom_rss", "reddit", "producthunt", "x")
MIN_ARTICLE_CHARS = 280

# 兼容旧测试与调用方
TopicItem = TopicDraft

__all__ = [
    "HackerNewsSource",
    "SOURCE_REGISTRY",
    "TopicItem",
    "TrendingService",
]


def _loads(raw: str | None, fallback: object) -> object:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return fallback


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
        self._prompts = PromptStore(session_factory)

    async def list_topics(
        self,
        *,
        source: str | None = None,
        bookmarked: bool | None = None,
        view: str | None = None,
        category: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TrendingTopic], int]:
        sources = None
        exclude_status = None
        collected_after = None
        if view == "github":
            source = "github"
        elif view == "news":
            sources = list(NEWS_SOURCES)
        elif view == "ai":
            category = category or "ai"
        elif view == "saved":
            status = "saved"
        elif view == "created":
            status = "created"
        elif view == "today":
            collected_after = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
            exclude_status = "ignored"
        elif view:
            raise ValidationError(f"未知热点视图: {view}")
        async with self._factory() as session:
            repo = SqlAlchemyTopicRepository(session)
            return await repo.list(
                source=source,
                sources=sources,
                bookmarked=bookmarked,
                status=status,
                exclude_status=exclude_status,
                category=category,
                collected_after=collected_after,
                limit=limit,
                offset=offset,
            )

    async def set_bookmark(self, topic_id: str, *, bookmarked: bool | None = None) -> TrendingTopic:
        async with self._factory() as session:
            topic = await self._get(session, topic_id)
            desired = (not topic.bookmarked) if bookmarked is None else bool(bookmarked)
            topic.bookmarked = desired
            if desired and topic.status == "new":
                topic.status = "saved"
            if not desired and topic.status == "saved":
                topic.status = "new"
            topic.updated_at = utcnow()
            await session.commit()
            await session.refresh(topic)
            return topic

    async def set_status(self, topic_id: str, status: str, *, category: str | None = None) -> TrendingTopic:
        if status not in TOPIC_STATUSES:
            raise ValidationError(f"未知选题状态: {status}")
        async with self._factory() as session:
            topic = await self._get(session, topic_id)
            topic.status = status
            topic.bookmarked = status == "saved" or (topic.bookmarked and status == "created")
            if category and category.strip():
                topic.category = category.strip()[:32]
                meta = dict(_loads(topic.source_metadata, {}) or {})
                if isinstance(meta, dict):
                    meta["category_origin"] = "user"
                    topic.source_metadata = json.dumps(meta, ensure_ascii=False)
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

    async def active_collect_task(self) -> object | None:
        """已有同类型活跃采集任务时返回它（调度器复用/跳过，避免重复入队）。"""
        return await self._tasks.find_active_by_type(TASK_TYPE_TRENDING_COLLECT)

    async def get_collect_task(self, task_id: str) -> object:
        """调度器恢复/观察采集任务终态用；非采集任务拒绝。"""
        task = await self._tasks.get(task_id)
        if task.type != TASK_TYPE_TRENDING_COLLECT:
            raise ValidationError("只能查询热点采集任务")
        return task

    async def enqueue_analyze(self, topic_id: str) -> object:
        await self._require(topic_id)
        return await self._tasks.create(
            TASK_TYPE_TRENDING_ANALYZE, {"topic_id": topic_id}, timeout_seconds=120, dedup=True
        )

    async def enqueue_compose(self, topic_id: str) -> object:
        await self._require(topic_id)
        return await self._tasks.create(
            TASK_TYPE_TRENDING_COMPOSE, {"topic_id": topic_id}, timeout_seconds=240, dedup=True
        )

    async def enqueue_explore(self, topic_id: str) -> object:
        """单独采集某条热点的原文并沉淀为素材，不触发生成管线。"""
        await self._require(topic_id)
        return await self._tasks.create(
            TASK_TYPE_TRENDING_EXPLORE, {"topic_id": topic_id}, timeout_seconds=240, dedup=True
        )

    async def enqueue_summarize(
        self,
        topic_ids: list[str] | None = None,
        *,
        force: bool = False,
        limit: int = 40,
    ) -> object:
        """为采集摘要生成中文简介/翻译；topic_ids 为空时补全全部缺失项。"""
        return await self._tasks.create(
            TASK_TYPE_TRENDING_SUMMARIZE,
            {"topic_ids": topic_ids or [], "force": force, "limit": limit},
            timeout_seconds=240,
            dedup=True,
        )

    async def retry_collect(self, task_id: str) -> object:
        """只允许重试热点采集任务，沿用任务系统的重试语义。"""
        task = await self._tasks.get(task_id)
        if task.type != TASK_TYPE_TRENDING_COLLECT:
            raise ValidationError("只能重试热点采集任务")
        return await self._tasks.retry(task_id)

    async def collect(self, source_name: str, *, limit: int = 15) -> dict:
        """采集单来源并落库。URL 规范化、标题与摘要相似度都算重复。"""
        config = await self._settings.get(SETTING_TRENDING)
        twitter = await self._settings.get(SETTING_TWITTER)
        source = build_source(source_name)
        bind = getattr(source, "bind", None)
        if callable(bind):
            bind(config, twitter=twitter)
        items = await source.fetch(limit=limit)
        inserted = duplicates = similar = 0
        new_topic_ids: list[str] = []
        now = utcnow()
        async with self._factory() as session:
            repo = SqlAlchemyTopicRepository(session)
            existing = list((await session.execute(select(TrendingTopic))).scalars().all())
            for item in items:
                if not (item.url or "").strip():
                    continue
                url_hash = topic_url_hash(item.url)
                current = next((row for row in existing if row.url_hash == url_hash), None)
                if current is not None:
                    # 跨来源同一 URL 也视为重复；仅同来源刷新热度指标，避免混用口径
                    if current.source == source.name:
                        self._refresh_metrics(current, item, now)
                    duplicates += 1
                    continue
                if any(
                    titles_similar(item.title, row.title)
                    or summaries_similar(item.summary, row.summary)
                    for row in existing
                ):
                    duplicates += 1
                    similar += 1
                    continue
                row = TrendingTopic(
                    source=source.name,
                    title=item.title[:500],
                    url=item.url,
                    url_hash=url_hash,
                    metric=item.metric,
                    summary=item.summary,
                    category=(item.category or "other")[:32],
                    language=(item.language or "")[:16],
                    source_metadata=json.dumps(item.source_metadata or {}, ensure_ascii=False),
                    hot_score=float(item.hot_score if item.hot_score is not None else hot_score_from_metric(item.metric)),
                    published_at=item.published_at,
                    status="new",
                    collected_at=now,
                )
                await repo.add(row)
                existing.append(row)
                inserted += 1
                new_topic_ids.append(row.id)
            await session.commit()
        return {
            "source": source.name,
            "fetched": len(items),
            "inserted": inserted,
            "duplicates": duplicates,
            "similar": similar,
            "new_topic_ids": new_topic_ids,
        }

    async def analyze(self, topic_id: str) -> dict:
        async with self._factory() as session:
            topic = await self._get(session, topic_id)
            snapshot = {
                "source": topic.source,
                "title": topic.title,
                "url": topic.url,
                "summary": topic.summary or "",
                "metric": topic.metric if topic.metric is not None else "",
                "published_at": topic.published_at.isoformat() if topic.published_at else "",
                "category": topic.category,
            }
        rendered = await self._prompts.render(
            "gen_trending_analyze",
            {
                "title": snapshot["title"],
                "content": "\n".join(
                    part
                    for part in (
                        snapshot.get("summary") or "",
                        f"来源：{snapshot.get('source')}",
                        f"指标：{snapshot.get('metric')}",
                        f"链接：{snapshot.get('url')}",
                    )
                    if part
                ),
            },
        )
        ai_config = await self._settings.get("ai")
        provider = build_provider(ai_config)
        result = await provider.generate(
            GenerateRequest(prompt=rendered.text, max_tokens=1800, temperature=0.3)
        )
        parsed = _parse_analysis(result.text)
        origin = {
            "title": snapshot["title"],
            "url": snapshot["url"],
            "source": snapshot["source"],
            "summary": snapshot["summary"],
            "metric": snapshot["metric"],
            "published_at": snapshot["published_at"],
            "label": "来源原文",
        }
        analysis = {
            "origin": origin,
            "inference": parsed,
            "disclaimer": "摘要、背景、影响和标题是模型推断，不等于来源已证实的事实。",
        }
        async with self._factory() as session:
            topic = await self._get(session, topic_id)
            topic.ai_summary = str(parsed["summary_zh"])[:2000]
            if not topic.summary_zh:
                topic.summary_zh = str(parsed["summary_zh"])[:600]
            topic.ai_analysis = json.dumps(analysis, ensure_ascii=False)
            topic.relevance_score = float(parsed["relevance_score"])
            topic.updated_at = utcnow()
            await session.commit()
        return analysis

    async def summarize_zh(
        self,
        topic_ids: list[str] | None = None,
        *,
        force: bool = False,
        limit: int = 40,
        on_progress=None,  # noqa: ANN001
    ) -> dict:
        """把采集到的来源摘要翻译/归纳为中文简介；AI 调用期间不持有事务。"""
        async with self._factory() as session:
            stmt = select(TrendingTopic).order_by(TrendingTopic.collected_at.desc())
            if topic_ids:
                stmt = stmt.where(TrendingTopic.id.in_(topic_ids[:100]))
            if not force:
                stmt = stmt.where(TrendingTopic.summary_zh.is_(None))
            rows = (await session.execute(stmt.limit(max(1, min(limit, 100))))).scalars().all()
            snapshots = [
                {
                    "id": row.id,
                    "title": row.title,
                    "summary": row.summary or "",
                    "source": row.source,
                    "metric": row.metric,
                }
                for row in rows
                if (row.summary or "").strip() or (row.title or "").strip()
            ]
        if not snapshots:
            return {"processed": 0, "updated": 0, "failed": 0}

        ai_config = await self._settings.get("ai")
        provider = build_provider(ai_config)
        updates: list[tuple[str, str]] = []
        failed = 0
        for index, snap in enumerate(snapshots, start=1):
            content = "\n".join(
                part
                for part in (
                    snap["summary"],
                    f"来源：{snap['source']}",
                    f"热度指标：{snap['metric']}" if snap["metric"] is not None else "",
                )
                if part
            )
            rendered = await self._prompts.render(
                "gen_trending_summary_zh", {"title": snap["title"], "content": content}
            )
            try:
                result = await provider.generate(
                    GenerateRequest(prompt=rendered.text, max_tokens=500, temperature=0.2)
                )
                summary_zh = _parse_summary_zh(result.text)
            except Exception:  # noqa: BLE001 单条翻译失败不拖垮整批
                failed += 1
            else:
                updates.append((snap["id"], summary_zh))
            if on_progress is not None:
                await on_progress(index, len(snapshots))

        if updates:
            async with self._factory() as session:
                id_map = dict(updates)
                rows = (
                    await session.execute(
                        select(TrendingTopic).where(TrendingTopic.id.in_(list(id_map)))
                    )
                ).scalars().all()
                for row in rows:
                    row.summary_zh = id_map[row.id]
                    row.updated_at = utcnow()
                await session.commit()
        return {"processed": len(snapshots), "updated": len(updates), "failed": failed}

    async def explore(self, topic_id: str) -> dict:
        """单独探索采集一条热点：抓原文入库为 Source，回写关联信息。"""
        from mediaflow.tasks.handlers.deps import get_services

        async with self._factory() as session:
            topic = await self._get(session, topic_id)
            topic_url = topic.url
            title = topic.title
            source_name = topic.source
        if not topic_url.startswith(("http://", "https://")):
            raise ValidationError("这条热点没有可采集的原文链接")

        services = get_services()
        fetched = await services.source_service.enqueue_fetch(topic_url)
        source = fetched["source"]
        if not fetched["reused"] or source.fetch_status != SOURCE_FETCHED:
            task_id = fetched.get("task_id")
            if not task_id:
                raise ValidationError("来源采集任务没有创建成功")
            finished = await self._wait_task(str(task_id), timeout=200)
            if finished.status != TASK_SUCCESS:
                raise ValidationError(f"原文采集失败：{finished.last_error or finished.status}")
            source = await services.source_service.get(source.id)

        body = (source.markdown_content or source.content or "").strip()
        if source.fetch_status != SOURCE_FETCHED:
            reason = getattr(source, "error_message", None) or "需要手动补齐原文"
            raise ValidationError(f"原文采集未完成：{reason}")

        async with self._factory() as session:
            topic = await self._get(session, topic_id)
            meta = dict(_loads(topic.source_metadata, {}) or {})
            if not isinstance(meta, dict):
                meta = {}
            meta.update(
                {
                    "explored_source_id": source.id,
                    "explored_content_chars": len(body),
                    "explored_at": utcnow().isoformat(),
                }
            )
            topic.source_metadata = json.dumps(meta, ensure_ascii=False)
            topic.updated_at = utcnow()
            await session.commit()
        return {
            "topic_id": topic_id,
            "source_id": source.id,
            "title": title,
            "source": source_name,
            "content_chars": len(body),
            "ready_for_article": len(body) >= MIN_ARTICLE_CHARS,
            "reused": bool(fetched.get("reused")),
        }

    async def compose(self, topic_id: str) -> dict:
        """先采集来源全文，正文足够才进入创作管线。标题和摘要不能单独成文。"""
        from mediaflow.tasks.handlers.deps import get_services

        async with self._factory() as session:
            topic = await self._get(session, topic_id)
            topic_url = topic.url
            title = topic.title
            summary = topic.summary or ""
            category = topic.category
            source_name = topic.source
        if not topic_url.startswith(("http://", "https://")):
            raise ValidationError("这条热点没有可采集的原文链接，不能只凭标题生成文章")

        services = get_services()
        fetched = await services.source_service.enqueue_fetch(topic_url)
        source = fetched["source"]
        if not fetched["reused"] or source.fetch_status != SOURCE_FETCHED:
            task_id = fetched.get("task_id")
            if not task_id:
                raise ValidationError("来源采集任务没有创建成功")
            finished = await self._wait_task(str(task_id), timeout=180)
            if finished.status != TASK_SUCCESS:
                raise ValidationError(f"来源采集失败：{finished.last_error or finished.status}")
            source = await services.source_service.get(source.id)

        body = (source.markdown_content or source.content or "").strip()
        if source.fetch_status != SOURCE_FETCHED or len(body) < MIN_ARTICLE_CHARS:
            raise ValidationError(
                f"来源正文只有 {len(body)} 字，不能拿热点标题和摘要生成深度文章。"
                "请先抓到完整原文，或在素材中心粘贴正文。"
            )

        related = await self._related_clues(topic_id, category)
        instruction = (
            f"选题：{title}\n"
            f"热点来源：{source_name} {topic_url}\n"
            "写作必须基于已采集的来源全文。来源摘要和相关线索都不是全文，不能扩写成未证实的细节。\n"
            f"来源摘要（仅作线索）：{summary[:300]}\n"
        )
        if related:
            instruction += "相关线索（未核实全文）：\n" + "\n".join(f"- {item}" for item in related)

        from mediaflow.generation.service import GenerationService

        generation_service = getattr(services, "generation_service", None) or GenerationService(
            self._factory, task_service=self._tasks
        )
        created = await generation_service.create_job(
            {
                "article_type": "deep_analysis",
                "source_ids": [source.id],
                "custom_instruction": instruction,
                "target_words": 1800,
                "platform": "generic",
            }
        )
        job_id = created["job"]["id"]
        pipeline_task_id = created["task_id"]
        finished = await self._wait_task(pipeline_task_id, timeout=150)
        job = await generation_service.get_job(job_id)
        if finished.status != TASK_SUCCESS or job.get("status") != "SUCCEEDED":
            raise ValidationError(
                f"文章生成失败：{job.get('error_message') or finished.last_error or finished.status}"
            )
        run_id = job_id
        article_id = job.get("article_id")

        if article_id is not None:
            # 关联内容生产链路：热点选题 + 来源素材 + 创建来源（trending）
            from mediaflow.services.article_service import ArticleService

            article_service = getattr(services, "article_service", None) or ArticleService(
                self._factory
            )
            await article_service.link_topic(str(article_id), topic_id)
            await article_service.link_source(str(article_id), source.id)
            await article_service.update(str(article_id), creation_source="trending")

        async with self._factory() as session:
            topic = await self._get(session, topic_id)
            meta = dict(_loads(topic.source_metadata, {}) or {})
            if not isinstance(meta, dict):
                meta = {}
            meta.update({"run_id": run_id, "article_id": article_id, "source_id": source.id})
            topic.source_metadata = json.dumps(meta, ensure_ascii=False)
            topic.status = "created"
            topic.updated_at = utcnow()
            await session.commit()
        return {
            "topic_id": topic_id,
            "source_id": source.id,
            "run_id": run_id,
            "job_id": job_id,
            "article_id": article_id,
            "pipeline_task_id": pipeline_task_id,
            "content_chars": len(body),
        }

    async def sources_status(self) -> list[dict]:
        config = await self._settings.get(SETTING_TRENDING)
        enabled = set(config.get("sources", []))
        return [
            {**info, "enabled": info["name"] in enabled}
            for info in source_catalog()
        ]

    async def _related_clues(self, topic_id: str, category: str) -> list[str]:
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(TrendingTopic)
                    .where(TrendingTopic.category == category, TrendingTopic.id != topic_id)
                    .limit(6)
                )
            ).scalars().all()
        clues = []
        for row in rows:
            excerpt = (row.ai_summary or row.summary or "").strip()
            if excerpt:
                clues.append(f"{row.title}（{row.source} {row.url}，摘要线索：{excerpt[:80]}）")
            if len(clues) >= 2:
                break
        return clues

    async def _wait_task(self, task_id: str, *, timeout: float):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            task = await self._tasks.get(task_id)
            if task.status in (TASK_SUCCESS, TASK_FAILED, TASK_CANCELLED):
                return task
            await asyncio.sleep(0.2)
        raise ValidationError(f"等待任务超时: {task_id}")

    async def _require(self, topic_id: str) -> None:
        async with self._factory() as session:
            await self._get(session, topic_id)

    @staticmethod
    async def _get(session: AsyncSession, topic_id: str) -> TrendingTopic:
        topic = await session.get(TrendingTopic, topic_id)
        if topic is None:
            raise NotFoundError(f"热点话题不存在: {topic_id}")
        return topic

    @staticmethod
    def _refresh_metrics(topic: TrendingTopic, item: TopicDraft, now) -> None:  # noqa: ANN001
        if item.metric is not None:
            topic.metric = item.metric
        topic.hot_score = float(item.hot_score if item.hot_score is not None else hot_score_from_metric(item.metric))
        if item.summary and not topic.summary:
            topic.summary = item.summary
        topic.collected_at = now
        topic.updated_at = now


def _parse_summary_zh(raw: str) -> str:
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValidationError("热点中文简介没有返回 JSON")
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValidationError("热点中文简介 JSON 无法解析") from exc
    if not isinstance(data, dict):
        raise ValidationError("热点中文简介格式不正确")
    summary = str(data.get("summary_zh") or "").strip()[:600]
    if not summary:
        raise ValidationError("热点中文简介缺少 summary_zh")
    return summary


def _parse_analysis(raw: str) -> dict:
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        raise ValidationError("AI 热点分析没有返回 JSON")
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValidationError("AI 热点分析 JSON 无法解析") from exc
    if not isinstance(data, dict):
        raise ValidationError("AI 热点分析格式不正确")
    summary = str(data.get("summary_zh") or "").strip()[:2000]
    raw_angles = data.get("article_angles") or []
    raw_titles = data.get("titles") or []
    angles: list[dict[str, str]] = []
    if isinstance(raw_angles, list):
        for item in raw_angles:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                reason = str(item.get("reason") or "").strip()
                if name:
                    angles.append({"name": name[:120], "reason": reason[:300]})
            elif isinstance(item, str) and item.strip():
                angles.append({"name": item.strip()[:120], "reason": ""})
    titles = (
        [str(item).strip()[:200] for item in raw_titles if str(item).strip()][:6]
        if isinstance(raw_titles, list)
        else []
    )
    if not summary or not angles or not titles:
        raise ValidationError("AI 热点分析缺少摘要、方向或标题")
    try:
        score = float(data.get("relevance_score") or 0)
    except (TypeError, ValueError) as exc:
        raise ValidationError("relevance_score 不是数字") from exc
    return {
        "summary_zh": summary,
        "background": str(data.get("background") or "").strip()[:2000],
        "core_event": str(data.get("core_event") or "").strip()[:2000],
        "technical_value": str(data.get("technical_value") or "").strip()[:2000],
        "potential_impact": str(data.get("potential_impact") or "").strip()[:2000],
        "article_angles": angles[:4],
        "titles": titles,
        "relevance_score": max(0.0, min(1.0, score)),
    }


@task_handler(TASK_TYPE_TRENDING_COLLECT)
async def trending_collect_handler(ctx: TaskContext) -> dict:
    settings_service = SettingsService(ctx.session_factory)
    config = await settings_service.get(SETTING_TRENDING)
    max_per_source = int(config.get("max_per_source", 15))

    requested = ctx.payload.get("source")
    if requested:
        sources = [str(requested)]
    else:
        sources = [str(name) for name in config.get("sources", []) if name in SOURCE_REGISTRY]
    if not sources:
        raise ValidationError("没有可用的热点来源（检查设置中的来源配置）")

    await ctx.set_progress(5.0, f"开始采集 {len(sources)} 个来源")
    results: list[dict] = []
    errors: list[str] = []
    new_topic_ids: list[str] = []
    for index, name in enumerate(sources):
        ctx.check_cancel()
        base = 5 + index * (90 / len(sources))
        await ctx.set_progress(base, f"采集 {name}…")
        try:
            stat = await _service(ctx).collect(name, limit=max_per_source)
            results.append(stat)
            new_topic_ids.extend(stat.pop("new_topic_ids", []))
            await ctx.log(
                f"{name}: 拉取 {stat['fetched']} 条，新增 {stat['inserted']}，"
                f"重复 {stat['duplicates']}（其中相似标题 {stat['similar']}）"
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

    summary_stat = {"processed": 0, "updated": 0, "failed": 0}
    if new_topic_ids:
        await ctx.set_progress(95.0, f"生成 {len(new_topic_ids)} 条中文简介…")

        async def _progress(done: int, total: int) -> None:
            await ctx.set_progress(95.0 + 4.0 * done / max(total, 1), f"中文简介 {done}/{total}")

        try:
            summary_stat = await _service(ctx).summarize_zh(
                new_topic_ids, on_progress=_progress
            )
            await ctx.log(
                f"中文简介完成：处理 {summary_stat['processed']} 条，"
                f"更新 {summary_stat['updated']} 条，失败 {summary_stat['failed']} 条"
            )
        except TaskCancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 AI 失败不回滚已采集的热点
            await ctx.log(f"中文简介生成失败（不影响采集）：{exc}", "WARN")
    return {"results": results, "errors": errors, "summary_zh": summary_stat}


@task_handler(TASK_TYPE_TRENDING_ANALYZE)
async def trending_analyze_handler(ctx: TaskContext) -> dict:
    topic_id = str(ctx.payload.get("topic_id") or "")
    await ctx.set_progress(20, "读取热点原文")
    try:
        analysis = await _service(ctx).analyze(topic_id)
    except Exception as exc:
        await ctx.log(f"AI 分析失败，原文未改写：{exc}", "ERROR")
        raise
    await ctx.log("AI 分析完成。推断内容已与来源原文分开保存。")
    return {"topic_id": topic_id, "summary": analysis["inference"]["summary_zh"]}


@task_handler(TASK_TYPE_TRENDING_SUMMARIZE)
async def trending_summarize_handler(ctx: TaskContext) -> dict:
    topic_ids = ctx.payload.get("topic_ids") or None
    force = bool(ctx.payload.get("force"))
    limit = int(ctx.payload.get("limit") or 40)
    await ctx.set_progress(5, "准备生成中文简介")

    async def _progress(done: int, total: int) -> None:
        await ctx.set_progress(5 + 90 * done / max(total, 1), f"中文简介 {done}/{total}")

    try:
        result = await _service(ctx).summarize_zh(
            topic_ids, force=force, limit=limit, on_progress=_progress
        )
    except Exception as exc:
        await ctx.log(f"中文简介生成失败：{exc}", "ERROR")
        raise
    await ctx.log(
        f"中文简介完成：处理 {result['processed']} 条，更新 {result['updated']} 条，"
        f"失败 {result['failed']} 条"
    )
    return result


@task_handler(TASK_TYPE_TRENDING_COMPOSE)
async def trending_compose_handler(ctx: TaskContext) -> dict:
    topic_id = str(ctx.payload.get("topic_id") or "")
    await ctx.set_progress(10, "采集热点原文")
    try:
        result = await _service(ctx).compose(topic_id)
    except Exception as exc:
        await ctx.log(f"热点转文章失败：{exc}", "ERROR")
        raise
    await ctx.log(f"已基于 {result['content_chars']} 字原文生成文章，run={result['run_id']}")
    return result


@task_handler(TASK_TYPE_TRENDING_EXPLORE)
async def trending_explore_handler(ctx: TaskContext) -> dict:
    topic_id = str(ctx.payload.get("topic_id") or "")
    await ctx.set_progress(10, "采集该热点的原文")
    try:
        result = await _service(ctx).explore(topic_id)
    except Exception as exc:
        await ctx.log(f"单条热点探索采集失败：{exc}", "ERROR")
        raise
    await ctx.log(
        f"已采集原文 {result['content_chars']} 字，素材 source={result['source_id']}"
        + ("（可用于生成文章）" if result["ready_for_article"] else "（正文偏短，建议补充素材）")
    )
    return result


def _service(ctx: TaskContext) -> TrendingService:
    from mediaflow.tasks.handlers.deps import get_services

    return get_services().trending_service
