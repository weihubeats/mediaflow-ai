"""Source 仓储。"""

from __future__ import annotations

from abc import abstractmethod

from sqlalchemy import func, select

from mediaflow.models.source import SOURCE_FETCHED, SOURCE_MANUAL_REQUIRED, Source
from mediaflow.repositories.base import Repository


class SourceRepository(Repository[Source]):
    model = Source

    @abstractmethod
    async def get(self, source_id: str) -> Source | None: ...

    @abstractmethod
    async def get_by_hash(self, url_hash: str) -> Source | None: ...

    @abstractmethod
    async def add(self, source: Source) -> Source: ...

    @abstractmethod
    async def list(self, *, status: str | None = None, source_type: str | None = None,
                   limit: int, offset: int) -> tuple[list[Source], int]: ...

    @abstractmethod
    async def delete(self, source_id: str) -> bool: ...

    @abstractmethod
    async def count(self) -> int: ...


class SqlAlchemySourceRepository(SourceRepository):
    async def get(self, source_id: str) -> Source | None:
        return await self._get(source_id)

    async def get_by_hash(self, url_hash: str) -> Source | None:
        stmt = select(Source).where(Source.url_hash == url_hash)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def add(self, source: Source) -> Source:
        self.session.add(source)
        await self.session.flush()
        return source

    async def list(self, *, status: str | None = None, source_type: str | None = None,
                   limit: int = 50, offset: int = 0) -> tuple[list[Source], int]:
        stmt = select(Source)
        count_stmt = select(func.count()).select_from(Source)
        if status:
            stmt = stmt.where(Source.fetch_status == status)
            count_stmt = count_stmt.where(Source.fetch_status == status)
        if source_type:
            stmt = stmt.where(Source.source_type == source_type)
            count_stmt = count_stmt.where(Source.source_type == source_type)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = stmt.order_by(Source.updated_at.desc()).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars().all()), total

    async def delete(self, source_id: str) -> bool:
        return await self._delete(source_id)

    async def count(self) -> int:
        return await self._count()

    async def reusable_source(self, url_hash: str) -> Source | None:
        """可复用的来源：抓取成功或等待手动粘贴的记录。"""
        source = await self.get_by_hash(url_hash)
        if source and source.fetch_status in (SOURCE_FETCHED, SOURCE_MANUAL_REQUIRED):
            return source
        return None
