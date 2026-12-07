"""文章与版本服务：CRUD、FTS 同步、版本快照与恢复。

所有方法独立短事务（session_factory），不跨 await 持有事务。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.db.fts import remove_article_fts, sync_article_fts
from mediaflow.models.article import (
    VERSION_SOURCE_MANUAL,
    Article,
    ArticleVersion,
)
from mediaflow.repositories.articles import (
    ArticleRepository,
    ArticleVersionRepository,
    SqlAlchemyArticleRepository,
    SqlAlchemyArticleVersionRepository,
)

MAX_TITLE_LEN = 255


def _monotonic_now(prev: datetime | None) -> datetime:
    """保证文章 updated_at 在秒级 ISO 乐观锁比较下单调递增（防同秒并发覆盖）。"""
    now = utcnow()
    if prev is not None and now.replace(microsecond=0) <= prev.replace(microsecond=0):
        return prev.replace(microsecond=0) + timedelta(seconds=1)
    return now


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
    cleaned = [str(t).strip() for t in decoded if str(t).strip()]
    return cleaned[:20]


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

    # ---- CRUD ----

    async def create(
        self,
        *,
        title: str,
        content: str = "",
        tags: list[str] | None = None,
        status: str = "draft",
    ) -> Article:
        title = (title or "").strip()
        if not title:
            raise ValidationError("文章标题不能为空")
        if len(title) > MAX_TITLE_LEN:
            raise ValidationError(f"标题过长（>{MAX_TITLE_LEN}）")
        async with self._factory() as session:
            repo, _ = self._repos(session)
            article = Article(
                title=title,
                content=content or "",
                tags=dump_tags(parse_tags(tags)),
                status=status,
            )
            await repo.create(article)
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

    async def list(
        self,
        *,
        status: str | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Article], int]:
        """q 走 FTS5 全文检索（标题+正文+标签），按相关性排序。"""
        async with self._factory() as session:
            repo, _ = self._repos(session)
            if q and q.strip():
                from mediaflow.db.fts import search_article_ids

                hits = await search_article_ids(session, q.strip(), limit=200)
                ids = [article_id for article_id, _rank in hits]
                articles = await repo.get_many(ids)
                if status:
                    articles = [a for a in articles if a.status == status]
                return articles, len(articles)
            return await repo.list(status=status, limit=limit, offset=offset)

    async def update(
        self,
        article_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        tags: list[str] | None = None,
        status: str | None = None,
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
            if tags is not None:
                article.tags = dump_tags(parse_tags(tags))
            if status is not None:
                article.status = status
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
            await session.commit()
            return version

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
