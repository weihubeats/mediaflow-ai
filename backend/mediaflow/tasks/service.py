"""TaskService：任务的创建/查询/取消/重试（第五节）。

所有方法各自开短事务（用 session_factory），不持有跨 await 的事务——
这与「AI 长请求期间不持有数据库事务」的全局约束一致。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import InvalidStateError, NotFoundError
from mediaflow.db.base import utcnow
from mediaflow.models.task import (
    TASK_CANCELLED,
    TASK_FAILED,
    TASK_PENDING,
    TASK_RUNNING,
    TASK_SUCCESS,
    TaskRecord,
)
from mediaflow.repositories.tasks import SqlAlchemyTaskRepository
from mediaflow.tasks.context import TaskCancelledError

# 与 Worker 共享的取消中枢：API 侧 abort -> Worker 侧感知
CANCEL_EVENTS: dict[str, object] = {}


class CancelHub:
    """task_id -> asyncio.Event 的注册表；Worker 与 API 共享。"""

    def __init__(self) -> None:
        self._events: dict[str, asyncio.Event] = {}
        self._asyncio_tasks: dict[str, asyncio.Task] = {}

    def register(self, task_id: str) -> asyncio.Event:
        event = asyncio.Event()
        self._events[task_id] = event
        return event

    def unregister(self, task_id: str) -> None:
        self._events.pop(task_id, None)
        self._asyncio_tasks.pop(task_id, None)

    def bind_asyncio_task(self, task_id: str, task: asyncio.Task) -> None:
        self._asyncio_tasks[task_id] = task

    def abort(self, task_id: str) -> None:
        """设置取消事件并硬中断正在执行的 asyncio task。"""
        event = self._events.get(task_id)
        if event is not None:
            event.set()
        task = self._asyncio_tasks.get(task_id)
        if task is not None and not task.done():
            task.cancel()

    def is_active(self, task_id: str) -> bool:
        """该任务当前是否有 Worker 正在执行（已注册取消事件）。"""
        return task_id in self._events


@dataclass(frozen=True)
class TaskDefaults:
    max_attempts: int = 3
    timeout_seconds: int = 600


class TaskService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        hub: CancelHub,
        defaults: TaskDefaults | None = None,
    ):
        self._factory = session_factory
        self._hub = hub
        self._defaults = defaults or TaskDefaults()

    # ---- 创建 ----

    async def create(
        self,
        task_type: str,
        payload: dict | None = None,
        *,
        priority: int = 0,
        max_attempts: int | None = None,
        timeout_seconds: int | None = None,
        dedup: bool = False,
    ) -> TaskRecord:
        """创建任务。dedup=True 时，若存在同 type+payload 的 PENDING/RUNNING
        任务则直接返回已有任务，防止重复排队。"""
        async with self._factory() as session:
            if dedup:
                existing = await self._find_active_duplicate(session, task_type, payload or {})
                if existing is not None:
                    return existing
            task = TaskRecord(
                type=task_type,
                payload=payload or {},
                status=TASK_PENDING,
                priority=priority,
                max_attempts=max_attempts if max_attempts is not None else self._defaults.max_attempts,
                timeout_seconds=timeout_seconds if timeout_seconds is not None else self._defaults.timeout_seconds,
            )
            session.add(task)
            await session.commit()
            return task

    async def _find_active_duplicate(
        self, session: AsyncSession, task_type: str, payload: dict
    ) -> TaskRecord | None:
        from sqlalchemy import or_

        payload_key = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        stmt = (
            select(TaskRecord)
            .where(
                TaskRecord.type == task_type,
                or_(TaskRecord.status == TASK_PENDING, TaskRecord.status == TASK_RUNNING),
            )
            .order_by(TaskRecord.created_at.desc())
        )
        for row in (await session.execute(stmt)).scalars():
            row_key = hashlib.sha256(
                json.dumps(row.payload or {}, ensure_ascii=False, sort_keys=True).encode()
            ).hexdigest()
            if row_key == payload_key:
                return row
        return None

    # ---- 查询 ----

    async def get(self, task_id: str) -> TaskRecord:
        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            task = await repo.get(task_id)
            if task is None:
                raise NotFoundError(f"任务不存在: {task_id}")
            return task

    async def list(
        self,
        *,
        status: str | None = None,
        type: str | None = None,  # noqa: A002
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TaskRecord], int]:
        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            return await repo.list(status=status, type=type, limit=limit, offset=offset)

    async def find_active_by_type(self, task_type: str, *, limit: int = 20) -> TaskRecord | None:
        """找同类型仍活跃的任务；僵尸 RUNNING（无 Worker 注册）不算活跃。

        PENDING 与 RUNNING 分开走短事务查询，不持有跨 await 的会话。
        """
        for status in (TASK_PENDING, TASK_RUNNING):
            rows, _ = await self.list(status=status, type=task_type, limit=limit)
            for row in rows:
                if row.status == TASK_RUNNING and not self.is_active(row.id):
                    continue
                return row
        return None

    async def get_logs(self, task_id: str, limit: int = 500) -> list:
        await self.get(task_id)  # 校验存在
        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            return await repo.get_logs(task_id, limit=limit)

    # ---- 取消 ----

    def is_active(self, task_id: str) -> bool:
        """任务当前是否正在被 Worker 执行（区别于 DB 里遗留的 RUNNING 行）。"""
        return self._hub.is_active(task_id)

    async def cancel(self, task_id: str) -> TaskRecord:
        """取消任务：PENDING 直接 CANCELLED；RUNNING 请求协作取消并硬中断。"""
        task = await self.get(task_id)
        if task.status in (TASK_SUCCESS, TASK_FAILED, TASK_CANCELLED):
            raise InvalidStateError(f"任务已是终态 {task.status}，不能取消")

        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            await repo.request_cancel(task_id, utcnow())

        self._hub.abort(task_id)
        await self._log(task_id, "已请求取消", "WARN")
        return await self.get(task_id)

    # ---- 重试 ----

    async def retry(self, task_id: str) -> TaskRecord:
        """手动重试：FAILED/CANCELLED -> PENDING，重置 attempts 与错误信息。"""
        task = await self.get(task_id)
        if task.status not in (TASK_FAILED, TASK_CANCELLED):
            raise InvalidStateError(f"仅 FAILED/CANCELLED 任务可手动重试，当前 {task.status}")
        now = utcnow()
        async with self._factory() as session:
            stmt = (
                TaskRecord.__table__.update()
                .where(TaskRecord.id == task_id)
                .values(
                    status=TASK_PENDING,
                    attempts=0,
                    last_error=None,
                    next_run_at=now,
                    progress=0.0,
                    progress_message=None,
                    run_id=None,
                    cancel_requested=False,
                    started_at=None,
                    finished_at=None,
                    updated_at=now,
                )
            )
            await session.execute(stmt)
            await session.commit()
        await self._log(task_id, "手动重试，任务重新入队")
        return await self.get(task_id)

    # ---- 内部 ----

    async def _log(self, task_id: str, message: str, level: str = "INFO") -> None:
        try:
            async with self._factory() as session:
                repo = SqlAlchemyTaskRepository(session)
                await repo.add_log(task_id, message, level=level)
        except Exception:  # noqa: BLE001 日志失败不影响主流程
            pass

    @staticmethod
    def is_cancelled_exception(exc: BaseException) -> bool:
        return isinstance(exc, TaskCancelledError)
