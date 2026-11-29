"""文章与版本仓储。"""

from __future__ import annotations

from abc import abstractmethod

from sqlalchemy import func, select

from mediaflow.core.errors import NotFoundError
from mediaflow.models.article import Article, ArticleVersion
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
    async def list(self, *, status: str | None = None, limit: int, offset: int) -> tuple[list[Article], int]:
        """按更新时间倒序分页；返回 (items, total)。"""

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

    async def list(self, *, status: str | None = None, limit: int = 20, offset: int = 0) -> tuple[list[Article], int]:
        stmt = select(Article)
        count_stmt = select(func.count()).select_from(Article)
        if status:
            stmt = stmt.where(Article.status == status)
            count_stmt = count_stmt.where(Article.status == status)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = stmt.order_by(Article.updated_at.desc()).limit(limit).offset(offset)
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
