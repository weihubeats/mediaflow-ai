"""任务仓储：含 SQLite 队列的核心 CAS 语义。

claim() 是「防止重复执行」的关键：UPDATE ... WHERE status='PENDING' AND
(next_run_at IS NULL OR next_run_at <= now)，SQLite 单写者保证同一时刻
只有一个连接能把行改成 RUNNING，rowcount==1 的那个才拿到执行权。
"""

from __future__ import annotations

from abc import abstractmethod
from datetime import datetime

from sqlalchemy import func, or_, select, update

from mediaflow.models.task import (
    TASK_CANCELLED,
    TASK_FAILED,
    TASK_PENDING,
    TASK_RUNNING,
    TASK_SUCCESS,
    TaskLog,
    TaskRecord,
)
from mediaflow.repositories.base import Repository


class TaskRepository(Repository[TaskRecord]):
    model = TaskRecord

    # ---- 查询 ----

    @abstractmethod
    async def get(self, task_id: str) -> TaskRecord | None: ...

    @abstractmethod
    async def list(
        self,
        *,
        status: str | None = None,
        type: str | None = None,  # noqa: A002
        limit: int,
        offset: int,
    ) -> tuple[list[TaskRecord], int]: ...

    @abstractmethod
    async def running_count(self) -> int: ...

    # ---- 队列操作（CAS） ----

    @abstractmethod
    async def next_runnable_id(self, now: datetime) -> str | None:
        """按 priority desc, created_at asc 找下一个可执行任务的 id。"""

    @abstractmethod
    async def claim(self, task_id: str, run_id: str, now: datetime) -> bool:
        """原子认领：PENDING -> RUNNING，attempts+1。返回是否成功。"""

    @abstractmethod
    async def finish(self, task_id: str, run_id: str, *, status: str, now: datetime,
                     error: str | None = None, result: dict | None = None,
                     next_run_at: datetime | None = None,
                     progress: float | None = None, progress_message: str | None = None) -> None:
        """终态或重试回队（仅当 status=RUNNING 且 run_id 匹配时生效）。"""

    @abstractmethod
    async def recover_running(self, now: datetime, max_attempts_default: int = 3) -> int:
        """启动恢复：所有 RUNNING 行回 PENDING（供重启后重跑）。返回条数。"""

    @abstractmethod
    async def request_cancel(self, task_id: str, now: datetime) -> bool:
        """请求取消：PENDING 直接 CANCELLED；RUNNING 置 cancel_requested。"""

    # ---- 日志 ----

    @abstractmethod
    async def add_log(self, task_id: str, message: str, level: str = "INFO") -> None: ...

    @abstractmethod
    async def get_logs(self, task_id: str, limit: int = 500) -> list[TaskLog]: ...


class SqlAlchemyTaskRepository(TaskRepository):
    async def get(self, task_id: str) -> TaskRecord | None:
        return await self._get(task_id)

    async def list(self, *, status: str | None = None, type: str | None = None,  # noqa: A002
                   limit: int = 50, offset: int = 0) -> tuple[list[TaskRecord], int]:
        stmt = select(TaskRecord)
        count_stmt = select(func.count()).select_from(TaskRecord)
        if status:
            stmt = stmt.where(TaskRecord.status == status)
            count_stmt = count_stmt.where(TaskRecord.status == status)
        if type:
            stmt = stmt.where(TaskRecord.type == type)
            count_stmt = count_stmt.where(TaskRecord.type == type)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = stmt.order_by(TaskRecord.created_at.desc()).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars().all()), total

    async def running_count(self) -> int:
        return await self._count(TaskRecord.status == TASK_RUNNING)

    async def next_runnable_id(self, now: datetime) -> str | None:
        stmt = (
            select(TaskRecord.id)
            .where(
                TaskRecord.status == TASK_PENDING,
                or_(TaskRecord.next_run_at.is_(None), TaskRecord.next_run_at <= now),
            )
            .order_by(TaskRecord.priority.desc(), TaskRecord.created_at.asc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def claim(self, task_id: str, run_id: str, now: datetime) -> bool:
        stmt = (
            update(TaskRecord)
            .where(
                TaskRecord.id == task_id,
                TaskRecord.status == TASK_PENDING,
                or_(TaskRecord.next_run_at.is_(None), TaskRecord.next_run_at <= now),
            )
            .values(
                status=TASK_RUNNING,
                run_id=run_id,
                attempts=TaskRecord.attempts + 1,
                started_at=now,
                updated_at=now,
            )
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return bool(result.rowcount == 1)

    async def finish(self, task_id: str, run_id: str, *, status: str, now: datetime,
                     error: str | None = None, result: dict | None = None,
                     next_run_at: datetime | None = None,
                     progress: float | None = None,
                     progress_message: str | None = None) -> None:
        values: dict = {
            "status": status,
            "run_id": run_id,
            "updated_at": now,
            "last_error": error,
            "result": result,
            "next_run_at": next_run_at,
            "cancel_requested": False,  # 新一轮执行清掉上次的取消请求
        }
        if status in (TASK_SUCCESS, TASK_FAILED, TASK_CANCELLED):
            values["finished_at"] = now
        if progress is not None:
            values["progress"] = progress
        if progress_message is not None:
            values["progress_message"] = progress_message[:255]
        stmt = (
            update(TaskRecord)
            .where(TaskRecord.id == task_id, TaskRecord.run_id == run_id, TaskRecord.status == TASK_RUNNING)
            .values(**values)
        )
        await self.session.execute(stmt)
        await self.session.commit()

    async def recover_running(self, now: datetime, max_attempts_default: int = 3) -> int:
        """把上个进程遗留的 RUNNING 行回队；超 max_attempts 的直接 FAILED。"""
        stmt = select(TaskRecord).where(TaskRecord.status == TASK_RUNNING)
        rows = list((await self.session.execute(stmt)).scalars().all())
        recovered = 0
        for row in rows:
            if row.attempts >= max(row.max_attempts, 1):
                await self.session.execute(
                    update(TaskRecord)
                    .where(TaskRecord.id == row.id)
                    .values(
                        status=TASK_FAILED,
                        finished_at=now,
                        updated_at=now,
                        last_error="服务重启时任务中断（重试次数已用尽）",
                    )
                )
                # 任务重试已用尽：同步收尾关联的管线 run / 阶段行，避免页面永久停在 RUNNING
                if row.type == "pipeline_generate":
                    run_id = str((row.payload or {}).get("run_id") or "")
                    if run_id:
                        from mediaflow.models.pipeline import (
                            RUN_FAILED,
                            RUN_RUNNING,
                            STAGE_FAILED,
                            STAGE_RUNNING,
                            GenerationRun,
                            StageRun,
                        )

                        error_text = "服务重启时任务中断（重试次数已用尽）"
                        await self.session.execute(
                            update(GenerationRun)
                            .where(
                                GenerationRun.id == run_id,
                                GenerationRun.status == RUN_RUNNING,
                            )
                            .values(
                                status=RUN_FAILED,
                                error_message=error_text,
                                updated_at=now,
                            )
                        )
                        await self.session.execute(
                            update(StageRun)
                            .where(
                                StageRun.run_id == run_id,
                                StageRun.status == STAGE_RUNNING,
                            )
                            .values(
                                status=STAGE_FAILED,
                                error_code="interrupted",
                                error_message=error_text,
                                finished_at=now,
                            )
                        )
            else:
                await self.session.execute(
                    update(TaskRecord)
                    .where(TaskRecord.id == row.id)
                    .values(
                        status=TASK_PENDING,
                        run_id=None,
                        next_run_at=now,
                        updated_at=now,
                        progress_message="服务重启，任务已重新排队",
                    )
                )
                await self.session.execute(
                    TaskLog.__table__.insert().values(
                        task_id=row.id,
                        level="WARN",
                        message="服务重启，任务从 RUNNING 恢复为 PENDING 重新排队",
                        created_at=now,
                    )
                )
            recovered += 1
        if recovered:
            await self.session.commit()
        return recovered

    async def request_cancel(self, task_id: str, now: datetime) -> bool:
        # PENDING：直接终态
        stmt_pending = (
            update(TaskRecord)
            .where(TaskRecord.id == task_id, TaskRecord.status == TASK_PENDING)
            .values(status=TASK_CANCELLED, finished_at=now, updated_at=now,
                    progress_message="任务已取消（排队中）")
        )
        result = await self.session.execute(stmt_pending)
        if result.rowcount == 1:
            await self.session.commit()
            return True
        # RUNNING：标记请求，由 Worker 协作式停止
        stmt_running = (
            update(TaskRecord)
            .where(TaskRecord.id == task_id, TaskRecord.status == TASK_RUNNING)
            .values(cancel_requested=True, updated_at=now)
        )
        result = await self.session.execute(stmt_running)
        if result.rowcount == 1:
            await self.session.commit()
            return True
        # SUCCESS/FAILED/CANCELLED：不可取消
        return False

    async def add_log(self, task_id: str, message: str, level: str = "INFO") -> None:
        self.session.add(TaskLog(task_id=task_id, level=level, message=message[:2000]))
        await self.session.commit()

    async def get_logs(self, task_id: str, limit: int = 500) -> list[TaskLog]:
        stmt = (
            select(TaskLog)
            .where(TaskLog.task_id == task_id)
            .order_by(TaskLog.created_at.asc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())
