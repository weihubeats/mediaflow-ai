"""文章与版本服务：CRUD、FTS 同步、版本快照、资产关联、分类标签与批量操作。

所有方法独立短事务（session_factory），不跨 await 持有事务。

Prompt 06：
- 分类/标签独立建表管理；旧 articles.tags JSON 列保持同步以兼容旧客户端；
- 文章生命周期状态校验；发布状态独立存 article_publications，不混淆文章 status；
- 服务端筛选/分页/排序、批量归档/删除/导出、内容链路关联查询。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from urllib.parse import urlparse

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.db.fts import remove_article_fts, search_article_ids, sync_article_fts
from mediaflow.models.article import (
    ARTICLE_STATUS_ARCHIVED,
    ARTICLE_STATUS_DRAFT,
    ARTICLE_STATUS_LABELS,
    ARTICLE_STATUSES,
    CREATION_SOURCE_AI,
    CREATION_SOURCE_MANUAL,
    CREATION_SOURCES,
    PUBLICATION_FAILED,
    PUBLICATION_PARTIAL,
    PUBLICATION_PENDING,
    PUBLICATION_PUBLISHED,
    PUBLICATION_STATUS_LABELS,
    PUBLICATION_STATUSES,
    PUBLICATION_UNKNOWN,
    VERSION_SOURCE_AI,
    VERSION_SOURCE_MANUAL,
    Article,
    ArticleCategory,
    ArticleGenerationLease,
    ArticlePublication,
    ArticleRepoLink,
    ArticleSourceLink,
    ArticleTag,
    ArticleTagLink,
    ArticleTopicLink,
    ArticleVersion,
)
from mediaflow.models.pipeline import RUN_PENDING, RUN_RUNNING, GenerationRun
from mediaflow.pipeline.article_types import normalize_article_type
from mediaflow.repositories.articles import (
    ArticleRepository,
    ArticleVersionRepository,
    SqlAlchemyArticleRepository,
    SqlAlchemyArticleVersionRepository,
)

MAX_TITLE_LEN = 255
MAX_TAGS = 20
MAX_TAG_LEN = 64
MAX_CATEGORY_LEN = 64
MAX_BATCH_IDS = 500
SORT_FIELDS = ("updated_at", "created_at", "title", "status", "last_published_at", "relevance")


def _monotonic_now(prev: datetime | None) -> datetime:
    """保证文章 updated_at 在秒级 ISO 乐观锁比较下单调递增（防同秒并发覆盖）。"""
    now = utcnow()
    if prev is not None and now.replace(microsecond=0) <= prev.replace(microsecond=0):
        return prev.replace(microsecond=0) + timedelta(seconds=1)
    return now


def _iso(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def parse_tags(tags: str | list[str] | None) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        try:
            decoded = json.loads(tags)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"tags 不是合法 JSON: {exc}") from exc
    else:
        decoded = tags
    if not isinstance(decoded, list):
        raise ValidationError("tags 必须是字符串数组")
    cleaned: list[str] = []
    for t in decoded:
        name = str(t).strip()[:MAX_TAG_LEN]
        if name and name not in cleaned:
            cleaned.append(name)
    return cleaned[:MAX_TAGS]


def dump_tags(tags: list[str]) -> str:
    return json.dumps(tags, ensure_ascii=False)


def load_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        decoded = json.loads(raw)
        return decoded if isinstance(decoded, list) else []
    except json.JSONDecodeError:
        return []


def _extract_github_repo(source) -> tuple[str, str] | None:  # noqa: ANN001
    """从 GitHub 来源提取 (full_name, url)，非 GitHub 或无有效仓库返回 None。"""
    try:
        source_type = getattr(source, "source_type", "")
        if source_type != "github":
            return None
        meta = getattr(source, "metadata_json", None) or {}
        if isinstance(meta, dict):
            for key in ("full_name", "repo_full_name", "repository", "repo"):
                value = meta.get(key)
                if isinstance(value, str) and "/" in value:
                    full = value.strip().strip("/")
                    parts = full.split("/")
                    if len(parts) >= 2 and parts[0] and parts[1]:
                        full_name = f"{parts[0]}/{parts[1].removesuffix('.git')}"
                        return full_name[:255], f"https://github.com/{full_name}"
            owner = meta.get("owner")
            repo = meta.get("name") or meta.get("repo_name")
            if isinstance(owner, str) and isinstance(repo, str) and owner and repo:
                full_name = f"{owner}/{repo}"
                return full_name[:255], f"https://github.com/{full_name}"
        url = str(getattr(source, "url", "") or "")
        parsed = urlparse(url)
        if parsed.netloc.lower() in ("github.com", "www.github.com"):
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2:
                full_name = f"{parts[0]}/{parts[1].removesuffix('.git')}"
                return full_name[:255], f"https://github.com/{full_name}"
    except Exception:  # noqa: BLE001 提取失败不影响主流程
        return None
    return None


class ArticleService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    # ---- 内部 ----

    def _repos(self, session: AsyncSession) -> tuple[ArticleRepository, ArticleVersionRepository]:
        return SqlAlchemyArticleRepository(session), SqlAlchemyArticleVersionRepository(session)

    async def _sync_fts(self, session: AsyncSession, article: Article) -> None:
        await sync_article_fts(
            session,
            article_id=article.id,
            title=article.title,
            content=article.content,
            tags=load_tags(article.tags),
        )

    async def _resolve_tag_ids(
        self, session: AsyncSession, tag_ids: list[str], *, create_missing: bool = False
    ) -> list[ArticleTag]:
        cleaned = [str(t).strip() for t in tag_ids if str(t).strip()]
        if not cleaned:
            return []
        rows = (
            await session.execute(select(ArticleTag).where(ArticleTag.id.in_(cleaned)))
        ).scalars().all()
        by_id = {row.id: row for row in rows}
        missing = [tid for tid in cleaned if tid not in by_id]
        if missing and not create_missing:
            raise ValidationError(f"标签不存在: {', '.join(missing)}")
        ordered = [by_id[tid] for tid in cleaned if tid in by_id]
        # 去重
        seen: set[str] = set()
        result: list[ArticleTag] = []
        for tag in ordered:
            if tag.id not in seen:
                seen.add(tag.id)
                result.append(tag)
        return result

    async def _resolve_tag_names(
        self, session: AsyncSession, names: list[str], *, create_missing: bool = True
    ) -> list[ArticleTag]:
        result: list[ArticleTag] = []
        for name in names:
            tag = (
                await session.execute(select(ArticleTag).where(ArticleTag.name == name))
            ).scalar_one_or_none()
            if tag is None:
                if not create_missing:
                    continue
                tag = ArticleTag(name=name)
                session.add(tag)
                await session.flush()
            result.append(tag)
        return result

    async def _apply_tags(
        self,
        session: AsyncSession,
        article: Article,
        *,
        names: list[str] | None = None,
        tag_ids: list[str] | None = None,
    ) -> None:
        """把标签写入关联表并同步旧 tags JSON 字段（兼容旧客户端与 FTS）。"""
        tags: list[ArticleTag] = []
        seen_ids: set[str] = set()
        if tag_ids is not None:
            for tag in await self._resolve_tag_ids(session, tag_ids):
                if tag.id not in seen_ids:
                    seen_ids.add(tag.id)
                    tags.append(tag)
        if names is not None:
            for tag in await self._resolve_tag_names(session, parse_tags(names)):
                if tag.id not in seen_ids:
                    seen_ids.add(tag.id)
                    tags.append(tag)
        tags = tags[:MAX_TAGS]
        await session.execute(delete(ArticleTagLink).where(ArticleTagLink.article_id == article.id))
        for tag in tags:
            session.add(ArticleTagLink(article_id=article.id, tag_id=tag.id))
        article.tags = dump_tags([tag.name for tag in tags])
        await session.flush()

    async def _ensure_category(self, session: AsyncSession, category_id: str) -> ArticleCategory:
        category = await session.get(ArticleCategory, category_id)
        if category is None:
            raise NotFoundError(f"文章分类不存在: {category_id}")
        return category

    async def _refresh_legacy_tags(self, session: AsyncSession, article_ids: list[str]) -> None:
        """标签改名/删除后，同步受影响文章的旧 tags JSON 与 FTS。"""
        if not article_ids:
            return
        articles = (
            await session.execute(select(Article).where(Article.id.in_(article_ids)))
        ).scalars().all()
        for article in articles:
            names = (
                await session.execute(
                    select(ArticleTag.name)
                    .join(ArticleTagLink, ArticleTagLink.tag_id == ArticleTag.id)
                    .where(ArticleTagLink.article_id == article.id)
                    .order_by(ArticleTag.name)
                )
            ).scalars().all()
            article.tags = dump_tags(list(names))
            await self._sync_fts(session, article)

    async def _ensure_repo_link(
        self,
        session: AsyncSession,
        article_id: str,
        full_name: str,
        url: str,
        source_id: str | None = None,
    ) -> ArticleRepoLink:
        existing = (
            await session.execute(
                select(ArticleRepoLink).where(
                    ArticleRepoLink.article_id == article_id,
                    ArticleRepoLink.full_name == full_name,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            if source_id and not existing.source_id:
                existing.source_id = source_id
            if url and not existing.url:
                existing.url = url
            return existing
        row = ArticleRepoLink(
            article_id=article_id,
            source_id=source_id,
            full_name=full_name[:255],
            url=url or f"https://github.com/{full_name}",
        )
        session.add(row)
        await session.flush()
        return row

    # ---- CRUD ----

    async def create(
        self,
        *,
        title: str,
        content: str = "",
        tags: list[str] | None = None,
        tag_ids: list[str] | None = None,
        status: str = ARTICLE_STATUS_DRAFT,
        category_id: str | None = None,
        article_type: str = "",
        publish_platform: str = "",
        creation_source: str = CREATION_SOURCE_MANUAL,
    ) -> Article:
        title = (title or "").strip()
        if not title:
            raise ValidationError("文章标题不能为空")
        if len(title) > MAX_TITLE_LEN:
            raise ValidationError(f"标题过长（>{MAX_TITLE_LEN}）")
        if status not in ARTICLE_STATUSES:
            raise ValidationError(f"未知文章状态: {status}")
        source = (creation_source or CREATION_SOURCE_MANUAL).strip() or CREATION_SOURCE_MANUAL
        if source not in CREATION_SOURCES:
            raise ValidationError(f"未知创作来源: {source}")
        async with self._factory() as session:
            repo, _ = self._repos(session)
            if category_id:
                await self._ensure_category(session, category_id)
            article = Article(
                title=title,
                content=content or "",
                tags="[]",
                status=status,
                category_id=category_id or None,
                article_type=normalize_article_type(article_type),
                publish_platform=(publish_platform or "").strip()[:32],
                creation_source=source,
            )
            await repo.create(article)
            await self._apply_tags(
                session,
                article,
                names=tags if tags is not None else [],
                tag_ids=tag_ids,
            )
            await self._sync_fts(session, article)
            await session.commit()
            return article

    async def get(self, article_id: str) -> Article:
        async with self._factory() as session:
            repo, _ = self._repos(session)
            article = await repo.get(article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")
            return article

    async def fetch_meta(self, article_ids: list[str]) -> dict:
        """批量取分类名称与关联标签（列表页避免 N+1）。"""
        if not article_ids:
            return {"categories": {}, "tags": {}, "tag_ids": {}}
        async with self._factory() as session:
            category_rows = (await session.execute(select(ArticleCategory))).scalars().all()
            categories = {
                row.id: {"id": row.id, "name": row.name, "color": row.color}
                for row in category_rows
            }
            link_rows = (
                await session.execute(
                    select(ArticleTagLink.article_id, ArticleTag)
                    .join(ArticleTag, ArticleTag.id == ArticleTagLink.tag_id)
                    .where(ArticleTagLink.article_id.in_(article_ids))
                    .order_by(ArticleTag.name)
                )
            ).all()
            tag_names: dict[str, list[str]] = {}
            tag_ids: dict[str, list[str]] = {}
            for article_id, tag in link_rows:
                tag_names.setdefault(article_id, []).append(tag.name)
                tag_ids.setdefault(article_id, []).append(tag.id)
            # 迁移前旧数据兜底：无关联时从旧 JSON 字段读取
            articles = (
                await session.execute(select(Article).where(Article.id.in_(article_ids)))
            ).scalars().all()
            for article in articles:
                if article.id not in tag_names and article.tags:
                    legacy = load_tags(article.tags)
                    if legacy:
                        tag_names[article.id] = legacy
            return {"categories": categories, "tags": tag_names, "tag_ids": tag_ids}

    async def list(
        self,
        *,
        status: str | None = None,
        q: str | None = None,
        category_id: str | None = None,
        tag_ids: list[str] | None = None,
        tag_match: str = "any",
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        updated_from: datetime | None = None,
        updated_to: datetime | None = None,
        sort: str | None = None,
        order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Article], int]:
        """服务端分页 + 多条件筛选；q 走 FTS5 全文检索（支持与其他筛选组合）。"""
        if status is not None and status not in ARTICLE_STATUSES:
            raise ValidationError(f"未知文章状态: {status}")
        if tag_match not in ("any", "all"):
            raise ValidationError("tag_match 仅支持 any 或 all")
        if order.lower() not in ("asc", "desc"):
            raise ValidationError("order 仅支持 asc 或 desc")
        if limit < 1 or limit > 200:
            raise ValidationError("limit 必须在 1-200 之间")
        if offset < 0:
            raise ValidationError("offset 不能为负数")
        keyword = (q or "").strip()
        sort_field = (sort or "").strip().lower()
        if not sort_field:
            sort_field = "relevance" if keyword else "updated_at"
        if sort_field not in SORT_FIELDS:
            raise ValidationError(f"不支持的排序字段: {sort_field}")
        if sort_field == "relevance" and not keyword:
            raise ValidationError("无关键词时不能按相关性排序")

        async with self._factory() as session:
            repo, _ = self._repos(session)
            allowed_ids: list[str] | None = None
            relevance_order: list[str] | None = None
            if keyword:
                hits = await search_article_ids(session, keyword, limit=800)
                relevance_order = [article_id for article_id, _rank in hits]
                allowed_ids = relevance_order
                if not allowed_ids:
                    return [], 0
            return await repo.list(
                status=status,
                category_id=category_id or None,
                tag_ids=tag_ids,
                tag_match=tag_match,
                allowed_ids=allowed_ids,
                relevance_order=relevance_order,
                created_from=created_from,
                created_to=created_to,
                updated_from=updated_from,
                updated_to=updated_to,
                sort=sort_field,
                order=order.lower(),
                limit=limit,
                offset=offset,
            )

    async def update(
        self,
        article_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        tags: list[str] | None = None,
        tag_ids: list[str] | None = None,
        status: str | None = None,
        category_id: str | None = None,
        article_type: str | None = None,
        publish_platform: str | None = None,
        creation_source: str | None = None,
        expected_updated_at: str | None = None,
        expected_version_no: int | None = None,
    ) -> Article:
        async with self._factory() as session:
            repo, _ = self._repos(session)
            article = await repo.get(article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")
            if expected_updated_at is not None and article.updated_at is not None:
                current_iso = article.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ")
                if current_iso != expected_updated_at:
                    raise InvalidStateError(
                        "文章已被外部任务或其他窗口更新，请先处理并发冲突后再保存",
                        code="conflict",
                    )
            if expected_version_no is not None and article.current_version_no != expected_version_no:
                raise InvalidStateError(
                    f"文章版本号已变更（服务端 v{article.current_version_no} != 预期 v{expected_version_no}），请先同步最新内容",
                    code="conflict",
                )
            if title is not None:
                title = title.strip()
                if not title:
                    raise ValidationError("文章标题不能为空")
                article.title = title[:MAX_TITLE_LEN]
            if content is not None:
                article.content = content
            if status is not None:
                if status not in ARTICLE_STATUSES:
                    raise ValidationError(f"未知文章状态: {status}")
                article.status = status
            if category_id is not None:
                if category_id == "":
                    article.category_id = None
                else:
                    await self._ensure_category(session, category_id)
                    article.category_id = category_id
            if article_type is not None:
                article.article_type = normalize_article_type(article_type)
            if publish_platform is not None:
                article.publish_platform = publish_platform.strip()[:32]
            if creation_source is not None:
                source = creation_source.strip()
                if source not in CREATION_SOURCES:
                    raise ValidationError(f"未知创作来源: {source}")
                article.creation_source = source
            if tags is not None or tag_ids is not None:
                await self._apply_tags(session, article, names=tags, tag_ids=tag_ids)
            article.updated_at = _monotonic_now(article.updated_at)
            await self._sync_fts(session, article)
            await session.commit()
            return article

    async def delete(self, article_id: str) -> None:
        async with self._factory() as session:
            repo, _ = self._repos(session)
            article = await repo.get(article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")
            await remove_article_fts(session, article_id)
            await repo.delete(article_id)
            await session.commit()

    # ---- 批量操作 ----

    @staticmethod
    def _clean_batch_ids(ids: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in ids or []:
            value = str(raw or "").strip()
            if value and value not in cleaned:
                cleaned.append(value)
        if not cleaned:
            raise ValidationError("ids 不能为空")
        if len(cleaned) > MAX_BATCH_IDS:
            raise ValidationError(f"单次批量操作最多 {MAX_BATCH_IDS} 篇")
        return cleaned

    async def archive_many(self, ids: list[str]) -> dict:
        """批量归档：只改作业状态，不删除版本与关联。"""
        cleaned = self._clean_batch_ids(ids)
        async with self._factory() as session:
            rows = (
                await session.execute(select(Article).where(Article.id.in_(cleaned)))
            ).scalars().all()
            by_id = {row.id: row for row in rows}
            archived_ids: list[str] = []
            for article_id in cleaned:
                article = by_id.get(article_id)
                if article is None:
                    continue
                if article.status != ARTICLE_STATUS_ARCHIVED:
                    article.status = ARTICLE_STATUS_ARCHIVED
                    article.updated_at = _monotonic_now(article.updated_at)
                archived_ids.append(article.id)
            await session.commit()
            return {
                "updated": len(archived_ids),
                "ids": archived_ids,
                "missing": [aid for aid in cleaned if aid not in by_id],
                "status": ARTICLE_STATUS_ARCHIVED,
            }

    async def delete_many(self, ids: list[str], *, confirm: bool = False) -> dict:
        """批量删除：必须显式 confirm=true（前后端双层保护）。"""
        if not confirm:
            raise ValidationError("批量删除必须显式确认（confirm=true）")
        cleaned = self._clean_batch_ids(ids)
        async with self._factory() as session:
            rows = (
                await session.execute(select(Article).where(Article.id.in_(cleaned)))
            ).scalars().all()
            by_id = {row.id: row for row in rows}
            deleted_ids: list[str] = []
            for article_id in cleaned:
                article = by_id.get(article_id)
                if article is None:
                    continue
                await remove_article_fts(session, article_id)
                await session.delete(article)
                deleted_ids.append(article_id)
            await session.commit()
            return {
                "deleted": deleted_ids,
                "deleted_count": len(deleted_ids),
                "missing": [aid for aid in cleaned if aid not in by_id],
            }

    async def export_many(self, ids: list[str], *, fmt: str = "markdown") -> dict:
        """批量导出为合并文本（markdown / json / txt），不落盘，由前端下载。"""
        cleaned = self._clean_batch_ids(ids)
        fmt = (fmt or "markdown").lower()
        if fmt not in ("markdown", "json", "txt"):
            raise ValidationError("批量导出格式仅支持 markdown / json / txt")
        async with self._factory() as session:
            repo, _ = self._repos(session)
            articles = await repo.get_many(cleaned)
            if not articles:
                ext = {"markdown": "md", "json": "json", "txt": "txt"}[fmt]
                return {
                    "format": fmt,
                    "filename": f"articles-export.{ext}",
                    "content": "",
                    "count": 0,
                }
            timestamp = utcnow().strftime("%Y%m%d-%H%M%S")
            if fmt == "json":
                payload = [
                    {
                        "id": a.id,
                        "title": a.title,
                        "status": a.status,
                        "tags": load_tags(a.tags),
                        "category_id": a.category_id,
                        "article_type": a.article_type,
                        "publish_platform": a.publish_platform,
                        "creation_source": a.creation_source,
                        "created_at": _iso(a.created_at),
                        "updated_at": _iso(a.updated_at),
                        "last_published_at": _iso(a.last_published_at),
                        "content": a.content,
                    }
                    for a in articles
                ]
                content = json.dumps(payload, ensure_ascii=False, indent=2)
                ext = "json"
            elif fmt == "txt":
                parts = [f"{a.title}\n\n{a.content}" for a in articles]
                content = "\n\n" + ("\n" + "=" * 60 + "\n\n").join(parts)
                ext = "txt"
            else:
                parts = []
                for a in articles:
                    meta = f"> 状态：{ARTICLE_STATUS_LABELS.get(a.status, a.status)}"
                    tags = load_tags(a.tags)
                    if tags:
                        meta += f" ｜ 标签：{', '.join(tags)}"
                    parts.append(f"# {a.title}\n\n{meta}\n\n{a.content}")
                content = "\n\n---\n\n".join(parts)
                ext = "md"
            return {
                "format": fmt,
                "filename": f"articles-export-{timestamp}.{ext}",
                "content": content,
                "count": len(articles),
            }

    # ---- 分类与标签（独立管理） ----

    async def list_categories(self) -> list[dict]:
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(ArticleCategory).order_by(
                        ArticleCategory.sort_order.asc(), ArticleCategory.created_at.asc()
                    )
                )
            ).scalars().all()
            counts = dict(
                (
                    await session.execute(
                        select(Article.category_id, func.count())
                        .where(Article.category_id.is_not(None))
                        .group_by(Article.category_id)
                    )
                ).all()
            )
            return [
                {
                    "id": row.id,
                    "name": row.name,
                    "color": row.color,
                    "sort_order": row.sort_order,
                    "article_count": int(counts.get(row.id, 0)),
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in rows
            ]

    async def create_category(self, *, name: str, color: str = "", sort_order: int = 0) -> dict:
        clean = (name or "").strip()
        if not clean:
            raise ValidationError("分类名称不能为空")
        if len(clean) > MAX_CATEGORY_LEN:
            raise ValidationError(f"分类名称过长（>{MAX_CATEGORY_LEN}）")
        async with self._factory() as session:
            existing = (
                await session.execute(select(ArticleCategory).where(ArticleCategory.name == clean))
            ).scalar_one_or_none()
            if existing is not None:
                raise ValidationError(f"分类已存在: {clean}")
            row = ArticleCategory(name=clean, color=(color or "").strip()[:16], sort_order=int(sort_order or 0))
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return {
                "id": row.id,
                "name": row.name,
                "color": row.color,
                "sort_order": row.sort_order,
                "article_count": 0,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }

    async def update_category(
        self, category_id: str, *, name: str | None = None, color: str | None = None, sort_order: int | None = None
    ) -> dict:
        async with self._factory() as session:
            row = await session.get(ArticleCategory, category_id)
            if row is None:
                raise NotFoundError(f"文章分类不存在: {category_id}")
            if name is not None:
                clean = name.strip()
                if not clean:
                    raise ValidationError("分类名称不能为空")
                if len(clean) > MAX_CATEGORY_LEN:
                    raise ValidationError(f"分类名称过长（>{MAX_CATEGORY_LEN}）")
                duplicate = (
                    await session.execute(
                        select(ArticleCategory).where(
                            ArticleCategory.name == clean, ArticleCategory.id != category_id
                        )
                    )
                ).scalar_one_or_none()
                if duplicate is not None:
                    raise ValidationError(f"分类已存在: {clean}")
                row.name = clean
            if color is not None:
                row.color = color.strip()[:16]
            if sort_order is not None:
                row.sort_order = int(sort_order)
            row.updated_at = utcnow()
            await session.commit()
            await session.refresh(row)
            count = int(
                (
                    await session.execute(
                        select(func.count()).select_from(Article).where(Article.category_id == row.id)
                    )
                ).scalar_one()
            )
            return {
                "id": row.id,
                "name": row.name,
                "color": row.color,
                "sort_order": row.sort_order,
                "article_count": count,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }

    async def delete_category(self, category_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(ArticleCategory, category_id)
            if row is None:
                raise NotFoundError(f"文章分类不存在: {category_id}")
            await session.execute(
                Article.__table__.update()
                .where(Article.category_id == category_id)
                .values(category_id=None)
            )
            await session.delete(row)
            await session.commit()
            return {"deleted": category_id}

    async def list_tags(self) -> list[dict]:
        async with self._factory() as session:
            rows = (
                await session.execute(select(ArticleTag).order_by(ArticleTag.name.asc()))
            ).scalars().all()
            counts = dict(
                (
                    await session.execute(
                        select(ArticleTagLink.tag_id, func.count()).group_by(ArticleTagLink.tag_id)
                    )
                ).all()
            )
            return [
                {
                    "id": row.id,
                    "name": row.name,
                    "color": row.color,
                    "article_count": int(counts.get(row.id, 0)),
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in rows
            ]

    async def create_tag(self, *, name: str, color: str = "") -> dict:
        clean = (name or "").strip()
        if not clean:
            raise ValidationError("标签名称不能为空")
        if len(clean) > MAX_TAG_LEN:
            raise ValidationError(f"标签名称过长（>{MAX_TAG_LEN}）")
        async with self._factory() as session:
            existing = (
                await session.execute(select(ArticleTag).where(ArticleTag.name == clean))
            ).scalar_one_or_none()
            if existing is not None:
                raise ValidationError(f"标签已存在: {clean}")
            row = ArticleTag(name=clean, color=(color or "").strip()[:16])
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return {
                "id": row.id,
                "name": row.name,
                "color": row.color,
                "article_count": 0,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }

    async def update_tag(
        self, tag_id: str, *, name: str | None = None, color: str | None = None
    ) -> dict:
        async with self._factory() as session:
            row = await session.get(ArticleTag, tag_id)
            if row is None:
                raise NotFoundError(f"标签不存在: {tag_id}")
            if name is not None:
                clean = name.strip()
                if not clean:
                    raise ValidationError("标签名称不能为空")
                if len(clean) > MAX_TAG_LEN:
                    raise ValidationError(f"标签名称过长（>{MAX_TAG_LEN}）")
                duplicate = (
                    await session.execute(
                        select(ArticleTag).where(ArticleTag.name == clean, ArticleTag.id != tag_id)
                    )
                ).scalar_one_or_none()
                if duplicate is not None:
                    raise ValidationError(f"标签已存在: {clean}")
                row.name = clean
            if color is not None:
                row.color = color.strip()[:16]
            row.updated_at = utcnow()
            await session.flush()
            linked_ids = list(
                (
                    await session.execute(
                        select(ArticleTagLink.article_id).where(ArticleTagLink.tag_id == tag_id)
                    )
                ).scalars().all()
            )
            await self._refresh_legacy_tags(session, linked_ids)
            await session.commit()
            await session.refresh(row)
            return {
                "id": row.id,
                "name": row.name,
                "color": row.color,
                "article_count": len(linked_ids),
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }

    async def delete_tag(self, tag_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(ArticleTag, tag_id)
            if row is None:
                raise NotFoundError(f"标签不存在: {tag_id}")
            linked_ids = list(
                (
                    await session.execute(
                        select(ArticleTagLink.article_id).where(ArticleTagLink.tag_id == tag_id)
                    )
                ).scalars().all()
            )
            await session.delete(row)
            await session.flush()
            await self._refresh_legacy_tags(session, linked_ids)
            await session.commit()
            return {"deleted": tag_id}

    # ---- 关联与内容生产链路 ----

    async def link_source(self, article_id: str, source_id: str, *, role: str = "primary") -> dict:
        from mediaflow.models.source import Source

        async with self._factory() as session:
            article = await session.get(Article, article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")
            source = await session.get(Source, source_id)
            if source is None:
                raise NotFoundError(f"来源不存在: {source_id}")
            existing = await session.get(ArticleSourceLink, (article_id, source_id))
            if existing is None:
                session.add(
                    ArticleSourceLink(
                        article_id=article_id,
                        source_id=source_id,
                        role=(role or "primary")[:16],
                    )
                )
            else:
                existing.role = (role or existing.role)[:16]
            repo = _extract_github_repo(source)
            if repo is not None:
                await self._ensure_repo_link(session, article_id, repo[0], repo[1], source_id=source_id)
            await session.commit()
            return {"article_id": article_id, "source_id": source_id, "linked": True}

    async def unlink_source(self, article_id: str, source_id: str) -> dict:
        async with self._factory() as session:
            link = await session.get(ArticleSourceLink, (article_id, source_id))
            if link is not None:
                await session.delete(link)
                await session.commit()
            return {"unlinked": source_id}

    async def link_topic(self, article_id: str, topic_id: str) -> dict:
        from mediaflow.models.topic import TrendingTopic

        async with self._factory() as session:
            article = await session.get(Article, article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")
            topic = await session.get(TrendingTopic, topic_id)
            if topic is None:
                raise NotFoundError(f"热点选题不存在: {topic_id}")
            existing = await session.get(ArticleTopicLink, (article_id, topic_id))
            if existing is None:
                session.add(ArticleTopicLink(article_id=article_id, topic_id=topic_id))
            await session.commit()
            return {"article_id": article_id, "topic_id": topic_id, "linked": True}

    async def unlink_topic(self, article_id: str, topic_id: str) -> dict:
        async with self._factory() as session:
            link = await session.get(ArticleTopicLink, (article_id, topic_id))
            if link is not None:
                await session.delete(link)
                await session.commit()
            return {"unlinked": topic_id}

    async def link_repo(
        self, article_id: str, *, full_name: str, url: str = "", source_id: str | None = None
    ) -> dict:
        clean = (full_name or "").strip().strip("/")
        if not clean:
            raise ValidationError("仓库名不能为空（owner/repo）")
        async with self._factory() as session:
            article = await session.get(Article, article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")
            row = await self._ensure_repo_link(
                session,
                article_id,
                clean[:255],
                (url or f"https://github.com/{clean}")[:2000],
                source_id=source_id,
            )
            await session.commit()
            await session.refresh(row)
            return {
                "id": row.id,
                "article_id": row.article_id,
                "source_id": row.source_id,
                "full_name": row.full_name,
                "url": row.url,
                "created_at": _iso(row.created_at),
            }

    async def unlink_repo(self, article_id: str, repo_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(ArticleRepoLink, repo_id)
            if row is None or row.article_id != article_id:
                raise NotFoundError(f"仓库关联不存在: {repo_id}")
            await session.delete(row)
            await session.commit()
            return {"unlinked": repo_id}

    async def update_publication(
        self,
        article_id: str,
        platform: str,
        *,
        status: str,
        url: str | None = None,
        version_no: int | None = None,
        error_message: str | None = None,
        export_id: str | None = None,
    ) -> dict:
        """设置某平台独立发布状态；不自动修改文章生命周期状态。"""
        clean_platform = (platform or "").strip()[:32]
        if not clean_platform:
            raise ValidationError("发布平台不能为空")
        if status not in PUBLICATION_STATUSES:
            raise ValidationError(f"未知发布状态: {status}（可选 {'/'.join(PUBLICATION_STATUSES)}）")
        async with self._factory() as session:
            article = await session.get(Article, article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")
            row = (
                await session.execute(
                    select(ArticlePublication).where(
                        ArticlePublication.article_id == article_id,
                        ArticlePublication.platform == clean_platform,
                    )
                )
            ).scalar_one_or_none()
            now = utcnow()
            if row is None:
                row = ArticlePublication(
                    article_id=article_id,
                    platform=clean_platform,
                    status=status,
                )
                session.add(row)
            row.status = status
            if url is not None:
                row.url = url or ""
            if version_no is not None:
                row.version_no = int(version_no)
            elif not row.version_no:
                row.version_no = int(article.current_version_no or 0)
            if error_message is not None:
                row.error_message = error_message or None
            if export_id is not None:
                row.last_export_id = export_id
            if status == PUBLICATION_PUBLISHED:
                row.error_message = None
                row.published_at = row.published_at or now
                if article.last_published_at is None or row.published_at > article.last_published_at:
                    article.last_published_at = row.published_at
            elif status == PUBLICATION_FAILED:
                row.published_at = None
            row.updated_at = now
            await session.commit()
            await session.refresh(row)
            return {
                "id": row.id,
                "article_id": row.article_id,
                "platform": row.platform,
                "status": row.status,
                "status_label": PUBLICATION_STATUS_LABELS.get(row.status, row.status),
                "url": row.url,
                "version_no": row.version_no,
                "error_message": row.error_message,
                "published_at": _iso(row.published_at),
                "last_export_id": row.last_export_id,
                "created_at": _iso(row.created_at),
                "updated_at": _iso(row.updated_at),
            }

    async def record_export_publication(
        self,
        article_id: str | None,
        *,
        platform: str,
        export_status: str,
        url: str = "",
        version_no: int = 0,
        error_message: str | None = None,
        export_id: str | None = None,
    ) -> None:
        """由发布/导出服务调用：把导出结果同步为文章平台发布状态。"""
        if not article_id:
            return
        mapping = {
            "SUCCESS": PUBLICATION_PUBLISHED,
            "PARTIAL_SUCCESS": PUBLICATION_PARTIAL,
            "FAILED": PUBLICATION_FAILED,
            "UNKNOWN": PUBLICATION_UNKNOWN,
            "PENDING": PUBLICATION_PENDING,
            "PUBLISHING": PUBLICATION_PENDING,
        }
        status = mapping.get(str(export_status or "").upper(), PUBLICATION_PENDING)
        try:
            await self.update_publication(
                article_id,
                platform or "local_markdown",
                status=status,
                url=url,
                version_no=version_no,
                error_message=error_message,
                export_id=export_id,
            )
        except NotFoundError:
            # 文章可能在导出后被删除：发布记录仍保留
            return

    async def get_associations(self, article_id: str) -> dict:
        """文章详情内容生产链路：素材/仓库/热点/图片/管线运行/发布记录/平台状态。"""
        from mediaflow.models.article import ExportRecord
        from mediaflow.models.asset import Asset
        from mediaflow.models.source import Source
        from mediaflow.models.topic import TrendingTopic

        async with self._factory() as session:
            article = await session.get(Article, article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")

            run_rows = (
                await session.execute(
                    select(GenerationRun)
                    .where(GenerationRun.article_id == article_id)
                    .order_by(GenerationRun.created_at.desc())
                )
            ).scalars().all()

            source_links = (
                await session.execute(
                    select(Source, ArticleSourceLink)
                    .join(ArticleSourceLink, ArticleSourceLink.source_id == Source.id)
                    .where(ArticleSourceLink.article_id == article_id)
                    .order_by(ArticleSourceLink.created_at.asc())
                )
            ).all()
            sources_out: list[dict] = []
            seen_source_ids: set[str] = set()
            for source, link in source_links:
                seen_source_ids.add(source.id)
                sources_out.append(
                    {
                        "id": source.id,
                        "title": source.title,
                        "url": source.url,
                        "source_type": source.source_type,
                        "target_kind": source.target_kind,
                        "fetch_status": source.fetch_status,
                        "role": link.role,
                        "created_at": _iso(link.created_at),
                    }
                )
            # 兼容旧管线数据：运行记录里引用但尚未显式关联的来源也纳入链路
            for run in run_rows:
                candidate_ids: list[str] = []
                if run.source_id:
                    candidate_ids.append(run.source_id)
                for sid in (run.extra or {}).get("source_ids") or []:
                    if str(sid) not in candidate_ids:
                        candidate_ids.append(str(sid))
                for sid in candidate_ids:
                    if sid in seen_source_ids:
                        continue
                    source = await session.get(Source, sid)
                    if source is None:
                        continue
                    seen_source_ids.add(sid)
                    sources_out.append(
                        {
                            "id": source.id,
                            "title": source.title,
                            "url": source.url,
                            "source_type": source.source_type,
                            "target_kind": source.target_kind,
                            "fetch_status": source.fetch_status,
                            "role": "derived",
                            "created_at": None,
                        }
                    )
            # 补充 GitHub 仓库（显式表 + 由已关联 GitHub 来源推导）
            repo_rows = (
                await session.execute(
                    select(ArticleRepoLink)
                    .where(ArticleRepoLink.article_id == article_id)
                    .order_by(ArticleRepoLink.created_at.asc())
                )
            ).scalars().all()
            repos_out = [
                {
                    "id": row.id,
                    "article_id": row.article_id,
                    "source_id": row.source_id,
                    "full_name": row.full_name,
                    "url": row.url,
                    "derived": False,
                    "created_at": _iso(row.created_at),
                }
                for row in repo_rows
            ]
            known_repos = {row["full_name"] for row in repos_out}
            for source_dict in sources_out:
                if source_dict["source_type"] != "github":
                    continue
                source = await session.get(Source, source_dict["id"])
                repo = _extract_github_repo(source) if source is not None else None
                if repo is not None and repo[0] not in known_repos:
                    known_repos.add(repo[0])
                    repos_out.append(
                        {
                            "id": None,
                            "article_id": article_id,
                            "source_id": source_dict["id"],
                            "full_name": repo[0],
                            "url": repo[1],
                            "derived": True,
                            "created_at": source_dict.get("created_at"),
                        }
                    )

            topic_rows = (
                await session.execute(
                    select(TrendingTopic, ArticleTopicLink)
                    .join(ArticleTopicLink, ArticleTopicLink.topic_id == TrendingTopic.id)
                    .where(ArticleTopicLink.article_id == article_id)
                    .order_by(ArticleTopicLink.created_at.asc())
                )
            ).all()
            topics_out = [
                {
                    "id": topic.id,
                    "title": topic.title,
                    "url": topic.url,
                    "source": topic.source,
                    "category": topic.category,
                    "status": topic.status,
                    "metric": topic.metric,
                    "hot_score": topic.hot_score,
                    "linked_at": _iso(link.created_at),
                }
                for topic, link in topic_rows
            ]

            asset_rows = (
                await session.execute(
                    select(Asset)
                    .where(Asset.article_id == article_id)
                    .order_by(Asset.created_at.desc())
                )
            ).scalars().all()
            assets_out = [
                {
                    "id": row.id,
                    "filename": row.filename,
                    "url": row.url,
                    "relative_path": row.relative_path,
                    "mime": row.mime,
                    "size_bytes": row.size_bytes,
                    "width": row.width,
                    "height": row.height,
                    "format": row.format,
                    "source_id": row.source_id,
                    "created_at": _iso(row.created_at),
                }
                for row in asset_rows
            ]

            runs_out = [
                {
                    "id": run.id,
                    "mode": run.mode,
                    "status": run.status,
                    "current_stage": run.current_stage,
                    "selected_title": run.selected_title,
                    "source_id": run.source_id,
                    "task_id": run.task_id,
                    "total_input_tokens": run.total_input_tokens,
                    "total_output_tokens": run.total_output_tokens,
                    "created_at": _iso(run.created_at),
                    "updated_at": _iso(run.updated_at),
                }
                for run in run_rows
            ]

            record_rows = (
                await session.execute(
                    select(ExportRecord)
                    .where(ExportRecord.article_id == article_id)
                    .order_by(ExportRecord.created_at.desc())
                    .limit(50)
                )
            ).scalars().all()
            records_out = [
                {
                    "id": row.id,
                    "platform": row.platform,
                    "provider": row.provider,
                    "format": row.format,
                    "status": row.status,
                    "version_no": row.version_no,
                    "url": row.url or row.target_url,
                    "location": row.location,
                    "error_message": row.error_message,
                    "publish_request_id": row.publish_request_id,
                    "created_at": _iso(row.created_at),
                }
                for row in record_rows
            ]

            pub_rows = (
                await session.execute(
                    select(ArticlePublication)
                    .where(ArticlePublication.article_id == article_id)
                    .order_by(ArticlePublication.platform.asc())
                )
            ).scalars().all()
            publications_out = [
                {
                    "id": row.id,
                    "article_id": row.article_id,
                    "platform": row.platform,
                    "status": row.status,
                    "status_label": PUBLICATION_STATUS_LABELS.get(row.status, row.status),
                    "url": row.url,
                    "version_no": row.version_no,
                    "error_message": row.error_message,
                    "published_at": _iso(row.published_at),
                    "last_export_id": row.last_export_id,
                    "created_at": _iso(row.created_at),
                    "updated_at": _iso(row.updated_at),
                }
                for row in pub_rows
            ]
            return {
                "sources": sources_out,
                "github_repos": repos_out,
                "trending_topics": topics_out,
                "assets": assets_out,
                "pipeline_runs": runs_out,
                "publish_records": records_out,
                "publications": publications_out,
            }

    # ---- 版本 ----

    async def save_version(
        self, article_id: str, *, note: str | None = None, source: str = VERSION_SOURCE_MANUAL
    ) -> ArticleVersion:
        """把当前标题+正文存成一个版本快照。"""
        async with self._factory() as session:
            article_repo, version_repo = self._repos(session)
            article = await article_repo.get(article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")
            version = await self._add_version(
                session, version_repo, article, note=note, source=source
            )
            await session.commit()
            return version

    async def _add_version(
        self,
        session: AsyncSession,
        version_repo: ArticleVersionRepository,
        article: Article,
        *,
        note: str | None,
        source: str,
    ) -> ArticleVersion:
        version = ArticleVersion(
            article_id=article.id,
            version_no=await version_repo.next_version_no(article.id),
            title=article.title,
            content=article.content,
            source=source,
            note=(note or None),
        )
        await version_repo.add(version)
        next_ts = _monotonic_now(article.updated_at)
        article.current_version_no = version.version_no
        article.last_version_at = next_ts
        article.updated_at = next_ts
        return version

    async def persist_ai_result(
        self,
        *,
        article_id: str | None,
        title: str,
        content: str,
        note: str,
        bind_run_id: str | None = None,
        source_ids: list[str] | None = None,
        topic_id: str | None = None,
        article_type: str | None = None,
        publish_platform: str | None = None,
        creation_source: str | None = None,
        expected_lease_token: int | None = None,
        expected_version_no: int | None = None,
        expected_updated_at: str | None = None,
    ) -> dict:
        """原子落库 AI 生成结果：创建/更新文章 + 备份人工修改 + AI 版本 + 绑定 run.article_id。

        全部在同一个短事务内完成：崩溃前未提交则整体回滚；崩溃后重试时若最新 AI 版本
        已与当前内容一致则跳过重复存版本，绝不重复创建文章或版本。
        Prompt 06：新文章同时写入创作来源/类型/平台并关联来源素材、会话选题与 GitHub 仓库；
        这些关联写入失败不阻断文章落库（来源可能已被删除）。

        并发提交保护（传入 expected_lease_token 时生效）：在同一事务内校验 run 仍活跃、
        租约 run_id + fencing token 仍匹配当前 run、文章版本仍等于预期值。任一不符即
        抛 InvalidStateError，绝不静默覆盖新 run 的内容或用户在生成期间的人工编辑。
        """
        from mediaflow.models.source import Source
        from mediaflow.models.topic import TrendingTopic

        clean_title = (title or "").strip()[:MAX_TITLE_LEN]
        body = content or ""
        async with self._factory() as session:
            repo, version_repo = self._repos(session)
            backup_created = False
            if article_id:
                article = await repo.get(article_id)
                if article is None:
                    raise NotFoundError(f"文章不存在: {article_id}")

                # 提交前一致性校验：run 仍活跃 + 租约/fencing token 匹配 + 版本符合预期。
                # 与后续写文章/存版本在同一短事务内，SQLite 串行化写入保证校验与提交原子。
                if bind_run_id and expected_lease_token is not None:
                    run_row = await session.get(GenerationRun, bind_run_id)
                    if run_row is None or run_row.status not in (RUN_PENDING, RUN_RUNNING):
                        raise InvalidStateError(
                            "生成运行已结束或取消，无权限提交文章版本", code="stale_run"
                        )
                    lease = await session.get(ArticleGenerationLease, article_id)
                    if (
                        lease is None
                        or lease.run_id != bind_run_id
                        or int(lease.token or 0) != int(expected_lease_token)
                    ):
                        raise InvalidStateError(
                            "文章生成提交权已被其它运行接管，当前运行不能覆盖",
                            code="lease_lost",
                        )
                if (
                    expected_version_no is not None
                    and article.current_version_no != expected_version_no
                ):
                    raise InvalidStateError(
                        f"文章已被其它运行提交新版本"
                        f"（当前 v{article.current_version_no} != 预期 v{expected_version_no}），拒绝覆盖",
                        code="version_conflict",
                    )
                # 人工编辑只改正文/updated_at、不增加版本号：用 updated_at 乐观锁检出此类冲突
                if expected_updated_at is not None and article.updated_at is not None:
                    current_iso = article.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ")
                    if current_iso != expected_updated_at:
                        raise InvalidStateError(
                            "文章在生成期间被人工编辑修改，拒绝覆盖用户输入",
                            code="manual_edit_conflict",
                        )

                versions = await version_repo.list_for_article(article_id)
                latest_content = versions[0].content if versions else None
                if (article.content or "").strip() and latest_content != article.content:
                    await self._add_version(
                        session,
                        version_repo,
                        article,
                        note="AI 更新前自动备份编辑内容",
                        source=VERSION_SOURCE_MANUAL,
                    )
                    backup_created = True
                if clean_title:
                    article.title = clean_title
                article.content = body
                if article_type and not article.article_type:
                    article.article_type = normalize_article_type(article_type)
                if publish_platform and not article.publish_platform:
                    article.publish_platform = publish_platform.strip()[:32]
                article.updated_at = _monotonic_now(article.updated_at)
                await self._sync_fts(session, article)
            else:
                source_value = creation_source or (
                    "trending" if topic_id else CREATION_SOURCE_AI
                )
                if source_value not in CREATION_SOURCES:
                    source_value = CREATION_SOURCE_AI
                article = Article(
                    title=clean_title or "未命名生成",
                    content=body,
                    tags="[]",
                    status=ARTICLE_STATUS_DRAFT,
                    article_type=normalize_article_type(article_type),
                    publish_platform=(publish_platform or "").strip()[:32],
                    creation_source=source_value,
                )
                await repo.create(article)
                await self._apply_tags(session, article, names=["AI 生成"])
                await self._sync_fts(session, article)

            # 关联来源素材 / 热点选题 / GitHub 仓库（仅追加，不覆盖已有关系）
            linked_source_ids: list[str] = []
            for sid in source_ids or []:
                sid = str(sid or "").strip()
                if not sid or sid in linked_source_ids:
                    continue
                source = await session.get(Source, sid)
                if source is None:
                    continue
                linked_source_ids.append(sid)
                if await session.get(ArticleSourceLink, (article.id, sid)) is None:
                    session.add(
                        ArticleSourceLink(
                            article_id=article.id,
                            source_id=sid,
                            role="primary" if not linked_source_ids[:-1] else "reference",
                        )
                    )
                repo_info = _extract_github_repo(source)
                if repo_info is not None:
                    await self._ensure_repo_link(
                        session, article.id, repo_info[0], repo_info[1], source_id=sid
                    )
            if topic_id:
                topic = await session.get(TrendingTopic, str(topic_id))
                if topic is not None:
                    if await session.get(ArticleTopicLink, (article.id, str(topic_id))) is None:
                        session.add(
                            ArticleTopicLink(article_id=article.id, topic_id=str(topic_id))
                        )

            versions = await version_repo.list_for_article(article.id)
            latest = versions[0] if versions else None
            version_created = False
            if not (
                latest is not None
                and latest.source == VERSION_SOURCE_AI
                and latest.title == article.title
                and latest.content == article.content
            ):
                await self._add_version(
                    session, version_repo, article, note=note, source=VERSION_SOURCE_AI
                )
                version_created = True

            if bind_run_id:
                run_row = await session.get(GenerationRun, bind_run_id)
                if run_row is not None:
                    run_row.article_id = article.id
            await session.commit()
            return {
                "article_id": article.id,
                "title": article.title,
                "version_created": version_created,
                "backup_created": backup_created,
            }

    async def list_versions(self, article_id: str) -> list[ArticleVersion]:
        await self.get(article_id)  # 校验存在
        async with self._factory() as session:
            _, version_repo = self._repos(session)
            return await version_repo.list_for_article(article_id)

    async def get_version(self, article_id: str, version_no: int) -> ArticleVersion:
        await self.get(article_id)
        async with self._factory() as session:
            _, version_repo = self._repos(session)
            version = await version_repo.get(article_id, version_no)
            if version is None:
                raise NotFoundError(f"版本不存在: article={article_id} v{version_no}")
            return version

    async def restore_version(self, article_id: str, version_no: int) -> Article:
        """恢复历史版本：把版本内容写回文章（不新建版本行，可再手动存版）。"""
        version = await self.get_version(article_id, version_no)
        async with self._factory() as session:
            article_repo, version_repo = self._repos(session)
            article = await article_repo.get(article_id)
            if article is None:
                raise NotFoundError(f"文章不存在: {article_id}")
            article.title = version.title
            article.content = version.content
            article.updated_at = utcnow()
            await self._sync_fts(session, article)
            await session.commit()
        return await self.get(article_id)
