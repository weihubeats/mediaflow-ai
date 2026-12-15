"""热点话题仓储。"""

from __future__ import annotations

from abc import abstractmethod
from datetime import datetime

from sqlalchemy import func, select

from mediaflow.models.topic import TrendingTopic
from mediaflow.repositories.base import Repository


class TopicRepository(Repository[TrendingTopic]):
    model = TrendingTopic

    @abstractmethod
    async def add(self, topic: TrendingTopic) -> TrendingTopic: ...

    @abstractmethod
    async def exists(self, source: str, url_hash: str) -> bool: ...

    @abstractmethod
    async def list(
        self,
        *,
        source: str | None = None,
        sources: list[str] | None = None,
        bookmarked: bool | None = None,
        status: str | None = None,
        exclude_status: str | None = None,
        category: str | None = None,
        collected_after: datetime | None = None,
        limit: int,
        offset: int,
    ) -> tuple[list[TrendingTopic], int]: ...

    @abstractmethod
    async def count(self) -> int: ...

    @abstractmethod
    async def delete(self, topic_id: str) -> bool: ...


class SqlAlchemyTopicRepository(TopicRepository):
    async def add(self, topic: TrendingTopic) -> TrendingTopic:
        self.session.add(topic)
        await self.session.flush()
        return topic

    async def exists(self, source: str, url_hash: str) -> bool:
        stmt = select(TrendingTopic.id).where(
            TrendingTopic.source == source, TrendingTopic.url_hash == url_hash
        )
        return (await self.session.execute(stmt)).scalar_one_or_none() is not None

    async def list(
        self,
        *,
        source: str | None = None,
        sources: list[str] | None = None,
        bookmarked: bool | None = None,
        status: str | None = None,
        exclude_status: str | None = None,
        category: str | None = None,
        collected_after: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TrendingTopic], int]:
        stmt = select(TrendingTopic)
        count_stmt = select(func.count()).select_from(TrendingTopic)
        filters = []
        if source:
            filters.append(TrendingTopic.source == source)
        if sources:
            filters.append(TrendingTopic.source.in_(sources))
        if bookmarked is not None:
            filters.append(TrendingTopic.bookmarked == bookmarked)
        if status:
            filters.append(TrendingTopic.status == status)
        if exclude_status:
            filters.append(TrendingTopic.status != exclude_status)
        if category:
            filters.append(TrendingTopic.category == category)
        if collected_after is not None:
            filters.append(TrendingTopic.collected_at >= collected_after)
        if filters:
            stmt = stmt.where(*filters)
            count_stmt = count_stmt.where(*filters)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            stmt.order_by(TrendingTopic.hot_score.desc(), TrendingTopic.collected_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list((await self.session.execute(stmt)).scalars().all()), total

    async def count(self) -> int:
        return await self._count()

    async def delete(self, topic_id: str) -> bool:
        return await self._delete(topic_id)
