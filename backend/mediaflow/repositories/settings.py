"""设置仓储（key-value JSON）。"""

from __future__ import annotations

from abc import abstractmethod
from datetime import datetime

from mediaflow.db.base import utcnow
from mediaflow.models.setting import Setting
from mediaflow.repositories.base import Repository


class SettingRepository(Repository[Setting]):
    model = Setting

    @abstractmethod
    async def get_value(self, key: str) -> dict | None: ...

    @abstractmethod
    async def put_value(self, key: str, value: dict, now: datetime | None = None) -> None: ...


class SqlAlchemySettingRepository(SettingRepository):
    async def get_value(self, key: str) -> dict | None:
        row = await self.session.get(Setting, key)
        return row.value if row else None

    async def put_value(self, key: str, value: dict, now: datetime | None = None) -> None:
        now = now or utcnow()
        row = await self.session.get(Setting, key)
        if row is None:
            self.session.add(Setting(key=key, value=value, updated_at=now))
        else:
            row.value = value
            row.updated_at = now
        await self.session.flush()
