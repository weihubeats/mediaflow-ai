"""文章与版本仓储。"""

from __future__ import annotations

from abc import abstractmethod
from datetime import datetime

from sqlalchemy import case, func, select

from mediaflow.core.errors import NotFoundError
from mediaflow.models.article import Article, ArticleTagLink, ArticleVersion
from mediaflow.repositories.base import Repository


class ArticleRepository(Repository[Article]):
    model = Article

    @abstractmethod
    async def create(self, article: Article) -> Article:
        """新增文章（不提交，事务由上层控制）。"""

    @abstractmethod
    async def get(self, article_id: str) -> Article | None: ...

    @abstractmethod
    async def get_many(self, ids: list[str]) -> list[Article]: ...

    @abstractmethod
    async def list(
        self,
        *,
        status: str | None = None,
        category_id: str | None = None,
        tag_ids: list[str] | None = None,
        tag_match: str = "any",
        allowed_ids: list[str] | None = None,
        relevance_order: list[str] | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        updated_from: datetime | None = None,
        updated_to: datetime | None = None,
        sort: str = "updated_at",
        order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Article], int]:
        """多条件筛选 + 服务端分页；返回 (items, total)。"""

    @abstractmethod
    async def delete(self, article_id: str) -> bool: ...


class SqlAlchemyArticleRepository(ArticleRepository):
    async def create(self, article: Article) -> Article:
        self.session.add(article)
        await self.session.flush()
        return article

    async def get(self, article_id: str) -> Article | None:
        return await self._get(article_id)

    async def get_or_raise(self, article_id: str) -> Article:
        article = await self.get(article_id)
        if article is None:
            raise NotFoundError(f"文章不存在: {article_id}")
        return article

    async def get_many(self, ids: list[str]) -> list[Article]:
        if not ids:
            return []
        result = await self.session.execute(select(Article).where(Article.id.in_(ids)))
        by_id = {a.id: a for a in result.scalars().all()}
        return [by_id[i] for i in ids if i in by_id]

    async def list(
        self,
        *,
        status: str | None = None,
        category_id: str | None = None,
        tag_ids: list[str] | None = None,
        tag_match: str = "any",
        allowed_ids: list[str] | None = None,
        relevance_order: list[str] | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        updated_from: datetime | None = None,
        updated_to: datetime | None = None,
        sort: str = "updated_at",
        order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Article], int]:
        conditions = []
        if allowed_ids is not None:
            if not allowed_ids:
                return [], 0
            conditions.append(Article.id.in_(allowed_ids))
        if status:
            conditions.append(Article.status == status)
        if category_id:
            conditions.append(Article.category_id == category_id)
        if tag_ids:
            normalized = [t for t in dict.fromkeys(tag_ids) if t]
            if normalized:
                subq = select(ArticleTagLink.article_id).where(
                    ArticleTagLink.tag_id.in_(normalized)
                )
                if tag_match == "all":
                    subq = subq.group_by(ArticleTagLink.article_id).having(
                        func.count(func.distinct(ArticleTagLink.tag_id)) == len(normalized)
                    )
                else:
                    subq = subq.distinct()
                conditions.append(Article.id.in_(subq))
        if created_from is not None:
            conditions.append(Article.created_at >= created_from)
        if created_to is not None:
            conditions.append(Article.created_at <= created_to)
        if updated_from is not None:
            conditions.append(Article.updated_at >= updated_from)
        if updated_to is not None:
            conditions.append(Article.updated_at <= updated_to)

        count_stmt = select(func.count()).select_from(Article).where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())

        stmt = select(Article).where(*conditions)
        descending = order.lower() != "asc"
        if sort == "relevance" and relevance_order:
            rank_case = case(
                {aid: idx for idx, aid in enumerate(relevance_order[:800])},
                else_=len(relevance_order),
            )
            stmt = stmt.order_by(rank_case.asc(), Article.updated_at.desc())
        else:
            column = {
                "updated_at": Article.updated_at,
                "created_at": Article.created_at,
                "title": Article.title,
                "status": Article.status,
                "last_published_at": Article.last_published_at,
            }.get(sort, Article.updated_at)
            if sort == "last_published_at":
                stmt = stmt.order_by(
                    Article.last_published_at.is_(None).asc(),
                    column.desc() if descending else column.asc(),
                    Article.updated_at.desc(),
                )
            else:
                stmt = stmt.order_by(
                    column.desc() if descending else column.asc(),
                    Article.id.desc(),
                )
        stmt = stmt.limit(limit).offset(offset)
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def delete(self, article_id: str) -> bool:
        return await self._delete(article_id)


class ArticleVersionRepository(Repository[ArticleVersion]):
    model = ArticleVersion

    @abstractmethod
    async def add(self, version: ArticleVersion) -> ArticleVersion: ...

    @abstractmethod
    async def next_version_no(self, article_id: str) -> int: ...

    @abstractmethod
    async def list_for_article(self, article_id: str) -> list[ArticleVersion]: ...

    @abstractmethod
    async def get(self, article_id: str, version_no: int) -> ArticleVersion | None: ...


class SqlAlchemyArticleVersionRepository(ArticleVersionRepository):
    async def add(self, version: ArticleVersion) -> ArticleVersion:
        self.session.add(version)
        await self.session.flush()
        return version

    async def next_version_no(self, article_id: str) -> int:
        result = await self.session.execute(
            select(func.max(ArticleVersion.version_no)).where(ArticleVersion.article_id == article_id)
        )
        current = result.scalar_one()
        return (current or 0) + 1

    async def list_for_article(self, article_id: str) -> list[ArticleVersion]:
        stmt = (
            select(ArticleVersion)
            .where(ArticleVersion.article_id == article_id)
            .order_by(ArticleVersion.version_no.desc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get(self, article_id: str, version_no: int) -> ArticleVersion | None:
        stmt = select(ArticleVersion).where(
            ArticleVersion.article_id == article_id,
            ArticleVersion.version_no == version_no,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_or_raise(self, article_id: str, version_no: int) -> ArticleVersion:
        version = await self.get(article_id, version_no)
        if version is None:
            raise NotFoundError(f"版本不存在: article={article_id} v{version_no}")
        return version
