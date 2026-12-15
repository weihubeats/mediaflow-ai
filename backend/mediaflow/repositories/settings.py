"""设置仓储（key-value JSON）。"""

from __future__ import annotations

from abc import abstractmethod
from datetime import datetime

from sqlalchemy.dialects.sqlite import insert as sqlite_insert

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
        # 原子 upsert：并发写入同一 key 时不会因「先查后插」撞 UNIQUE 约束。
        # 注意 SQLite 单写者下仍建议上层串行化读改写（SettingsService.update 有锁）。
        now = now or utcnow()
        stmt = sqlite_insert(Setting).values(key=key, value=value, updated_at=now)
        stmt = stmt.on_conflict_do_update(
            index_elements=[Setting.key],
            set_={"value": value, "updated_at": now},
        )
        await self.session.execute(stmt)
        await self.session.flush()
