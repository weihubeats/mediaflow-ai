"""任务执行上下文：handler 与任务系统的交互面。

- set_progress / log：短事务直写 DB，不依赖 handler 自己的 session；
- check_cancel：协作式取消检查点，handler 在耗时步骤之间调用。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError
from mediaflow.models.task import TaskRecord
from mediaflow.repositories.tasks import SqlAlchemyTaskRepository


class TaskCancelledError(Exception):
    """任务被用户取消（协作式取消信号）。"""


@dataclass
class TaskContext:
    task_id: str
    task_type: str
    payload: dict[str, Any]
    session_factory: async_sessionmaker[AsyncSession]
    cancel_event: Any = field(default=None)  # asyncio.Event，由 Worker 注入
    logger: logging.Logger = field(default_factory=lambda: logging.getLogger("mediaflow.task"))

    # ---- 进度 ----

    async def set_progress(self, progress: float, message: str | None = None) -> None:
        progress = max(0.0, min(100.0, float(progress)))
        async with self.session_factory() as session:
            row = await session.get(TaskRecord, self.task_id)
            if row is None:
                raise NotFoundError(f"任务不存在: {self.task_id}")
            row.progress = progress
            if message:
                row.progress_message = message[:255]
            await session.commit()

    async def set_progress_message(self, message: str) -> None:
        """只更新当前步骤文字，不写虚假百分比/ETA（用于无法准确估算耗时的长任务）。"""
        async with self.session_factory() as session:
            row = await session.get(TaskRecord, self.task_id)
            if row is None:
                raise NotFoundError(f"任务不存在: {self.task_id}")
            row.progress_message = message[:255]
            await session.commit()

    # ---- 日志 ----

    async def log(self, message: str, level: str = "INFO") -> None:
        self.logger.info("[%s] %s", self.task_type, message)
        async with self.session_factory() as session:
            await SqlAlchemyTaskRepository(session).add_log(self.task_id, message, level=level)

    # ---- 取消 ----

    def is_cancelled(self) -> bool:
        """当前任务是否已收到取消请求。"""
        return self.cancel_event is not None and self.cancel_event.is_set()

    def check_cancel(self) -> None:
        """协作式取消检查点：已请求取消则抛 TaskCancelledError。"""
        if self.is_cancelled():
            raise TaskCancelledError("任务已被用户取消")
