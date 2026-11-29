"""Repository 抽象基类（第九节：为未来更换存储引擎保留接缝）。

V1.0 只有 SQLAlchemy + SQLite 实现；接口方法保持异步、只谈领域对象，
不泄露 SQLite 方言细节。
"""

from __future__ import annotations

from abc import ABC

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from mediaflow.db.base import Base


class Repository[T: Base](ABC):
    """聚合仓储基类：持有 session，提供少量通用能力。"""

    model: type[T]

    def __init__(self, session: AsyncSession):
        self.session = session

    async def _get(self, obj_id: str) -> T | None:
        return await self.session.get(self.model, obj_id)

    async def _delete(self, obj_id: str) -> bool:
        result = await self.session.execute(
            delete(self.model).where(self.model.id == obj_id)  # type: ignore[attr-defined]
        )
        return bool(result.rowcount)

    async def _count(self, *conditions) -> int:  # noqa: ANN002
        from sqlalchemy import func

        stmt = select(func.count()).select_from(self.model)
        if conditions:
            stmt = stmt.where(*conditions)
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def _all(self) -> list[T]:
        result = await self.session.execute(select(self.model))
        return list(result.scalars().all())
