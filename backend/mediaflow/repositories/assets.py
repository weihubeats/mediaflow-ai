"""素材（图片）仓储。"""

from __future__ import annotations

from abc import abstractmethod

from sqlalchemy import func, select

from mediaflow.models.asset import Asset
from mediaflow.repositories.base import Repository


class AssetRepository(Repository[Asset]):
    model = Asset

    @abstractmethod
    async def add(self, asset: Asset) -> Asset: ...

    @abstractmethod
    async def get(self, asset_id: str) -> Asset | None: ...

    @abstractmethod
    async def get_by_path(self, relative_path: str) -> Asset | None: ...

    @abstractmethod
    async def get_by_url(self, url: str) -> Asset | None: ...

    @abstractmethod
    async def get_by_content_hash(self, content_hash: str) -> Asset | None: ...

    @abstractmethod
    async def list(self, *, article_id: str | None = None, source_id: str | None = None,
                   category: str | None = None, limit: int, offset: int) -> tuple[list[Asset], int]: ...

    @abstractmethod
    async def delete(self, asset_id: str) -> bool: ...

    @abstractmethod
    async def count(self) -> int: ...


class SqlAlchemyAssetRepository(AssetRepository):
    async def add(self, asset: Asset) -> Asset:
        self.session.add(asset)
        await self.session.flush()
        return asset

    async def get(self, asset_id: str) -> Asset | None:
        return await self._get(asset_id)

    async def get_by_path(self, relative_path: str) -> Asset | None:
        stmt = select(Asset).where(Asset.relative_path == relative_path)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_url(self, url: str) -> Asset | None:
        """按原始图片 URL 找最近一次成功本地化的 Asset（供重试/缓存复用）。"""
        stmt = (
            select(Asset)
            .where(Asset.url == url)
            .order_by(Asset.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_content_hash(self, content_hash: str) -> Asset | None:
        """按内容哈希找同一张图片（跨 URL 去重）。"""
        stmt = (
            select(Asset)
            .where(Asset.content_hash == content_hash)
            .order_by(Asset.created_at.asc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list(self, *, article_id: str | None = None, source_id: str | None = None,
                   category: str | None = None, limit: int = 50, offset: int = 0) -> tuple[list[Asset], int]:
        stmt = select(Asset)
        count_stmt = select(func.count()).select_from(Asset)
        if article_id:
            stmt = stmt.where(Asset.article_id == article_id)
            count_stmt = count_stmt.where(Asset.article_id == article_id)
        if source_id:
            stmt = stmt.where(Asset.source_id == source_id)
            count_stmt = count_stmt.where(Asset.source_id == source_id)
        if category:
            stmt = stmt.where(Asset.category == category)
            count_stmt = count_stmt.where(Asset.category == category)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = stmt.order_by(Asset.created_at.desc()).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars().all()), total

    async def delete(self, asset_id: str) -> bool:
        return await self._delete(asset_id)

    async def count(self) -> int:
        return await self._count()
