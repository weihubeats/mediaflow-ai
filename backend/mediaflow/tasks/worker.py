"""TaskWorker：独立 asyncio 任务执行器（第五节）。

- SQLite 持久化队列：claim 走 CAS（UPDATE ... WHERE status='PENDING'），
  SQLite 单写者保证同一任务绝不会被两个 Worker 同时执行；
- 支持超时（wait_for）、协作式取消（ctx.check_cancel + hub.abort 硬中断）、
  失败重试（指数退避）、服务重启恢复（启动时 RUNNING -> PENDING）；
- 停止时不改 RUNNING 行——下次启动由 recover_running 恢复，避免误标。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.db.base import utcnow
from mediaflow.models.task import (
    TASK_CANCELLED,
    TASK_FAILED,
    TASK_PENDING,
    TASK_SUCCESS,
    TaskRecord,
)
from mediaflow.repositories.tasks import SqlAlchemyTaskRepository
from mediaflow.tasks.context import TaskCancelledError, TaskContext
from mediaflow.tasks.registry import get_handler
from mediaflow.tasks.service import CancelHub

logger = logging.getLogger(__name__)

# 重试退避：base * 2^(attempt-1)，封顶 600s（base 可在构造时调整，便于测试）
_RETRY_BACKOFF_MAX_SECONDS = 600


class TaskWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        hub: CancelHub,
        *,
        concurrency: int = 3,
        poll_interval: float = 0.3,
        run_recovery: bool = True,
        retry_backoff_base_seconds: float = 30.0,
    ):
        self._factory = session_factory
        self._hub = hub
        self._concurrency = max(1, concurrency)
        self._poll_interval = poll_interval
        self._run_recovery = run_recovery
        self._retry_backoff_base = retry_backoff_base_seconds
        self._running: dict[str, asyncio.Task] = {}
        self._stop_event: asyncio.Event | None = None
        self._poll_task: asyncio.Task | None = None

    # ---- 生命周期 ----

    async def start(self) -> None:
        self._stop_event = asyncio.Event()
        if self._run_recovery:
            recovered = await self._recover()
            if recovered:
                logger.info("任务恢复：%d 个 RUNNING 任务已重新排队", recovered)
        self._poll_task = asyncio.create_task(self._poll_loop(), name="mediaflow-task-worker")
        logger.info("TaskWorker 启动（并发=%d）", self._concurrency)

    async def stop(self, *, grace_seconds: float = 10.0) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._poll_task is not None:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None

        # 中断正在执行的 asyncio task；状态保持 RUNNING，由下次启动的
        # recover_running 恢复为 PENDING（不伪造终态）
        for task in list(self._running.values()):
            if not task.done():
                task.cancel()
        if self._running:
            done, pending = await asyncio.wait(list(self._running.values()), timeout=grace_seconds)
            for task in pending:
                task.cancel()
            logger.info("TaskWorker 停止：%d 个任务中断待恢复", len(pending))
        else:
            logger.info("TaskWorker 停止")
        self._running.clear()

    @property
    def running_count(self) -> int:
        return sum(1 for t in self._running.values() if not t.done())

    # ---- 恢复 ----

    async def _recover(self) -> int:
        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            return await repo.recover_running(utcnow())

    # ---- 轮询调度 ----

    async def _poll_loop(self) -> None:
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            try:
                dispatched = await self._dispatch_once()
            except Exception:  # noqa: BLE001 调度循环绝不退出
                logger.exception("任务调度循环异常")
                dispatched = False
            if dispatched:
                continue  # 还有槽位就立刻再试，不空等一个 poll_interval
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._poll_interval)
            except TimeoutError:
                pass

    async def _dispatch_once(self) -> bool:
        assert self._stop_event is not None
        self._reap_finished()
        if len(self._running) >= self._concurrency:
            return False

        now = utcnow()
        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            task_id = await repo.next_runnable_id(now)
        if task_id is None:
            return False

        run_id = uuid4().hex
        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            claimed = await repo.claim(task_id, run_id, utcnow())
        if not claimed:
            return False  # 被取消或被其他 Worker 抢走

        exec_task = asyncio.create_task(self._execute(task_id, run_id), name=f"task-{task_id[:8]}")
        self._running[task_id] = exec_task
        self._hub.bind_asyncio_task(task_id, exec_task)
        return True

    def _reap_finished(self) -> None:
        for task_id, exec_task in list(self._running.items()):
            if exec_task.done():
                self._running.pop(task_id, None)
                self._hub.unregister(task_id)

    # ---- 执行 ----

    async def _execute(self, task_id: str, run_id: str) -> None:
        cancel_event = self._hub.register(task_id)
        try:
            record = await self._load(task_id)
            if record is None:
                logger.error("任务 %s 认领后不存在，跳过", task_id)
                return
            handler = get_handler(record.type)
            ctx = TaskContext(
                task_id=task_id,
                task_type=record.type,
                payload=dict(record.payload or {}),
                session_factory=self._factory,
                cancel_event=cancel_event,
            )
            await ctx.log(f"开始执行（第 {record.attempts}/{record.max_attempts} 次）")
            await ctx.set_progress(1.0, "任务开始")
            try:
                result = await asyncio.wait_for(handler(ctx), timeout=record.timeout_seconds)
            except TaskCancelledError:
                await ctx.log("任务已取消", "WARN")
                await self._finish(task_id, run_id, TASK_CANCELLED, error="任务已取消")
                return
            except TimeoutError:
                message = f"执行超时（超过 {record.timeout_seconds}s）"
                await ctx.log(message, "ERROR")
                await self._handle_failure(task_id, run_id, record.attempts, record.max_attempts, message)
                return
            except asyncio.CancelledError:
                if cancel_event.is_set():
                    await ctx.log("任务已取消", "WARN")
                    await self._finish(task_id, run_id, TASK_CANCELLED, error="任务已取消")
                    return
                # Worker 停止导致的取消：保持 RUNNING，交给下次启动恢复
                raise
            except Exception as exc:  # noqa: BLE001
                await ctx.log(f"执行失败：{exc}", "ERROR")
                await self._handle_failure(task_id, run_id, record.attempts, record.max_attempts, str(exc))
                return

            # 与取消请求的竞态：完成瞬间才发现已请求取消
            if cancel_event.is_set():
                await self._finish(task_id, run_id, TASK_CANCELLED, error="任务已取消")
                return

            await ctx.set_progress(100.0, "任务完成")
            await self._finish(task_id, run_id, TASK_SUCCESS, result=result or {})
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("任务执行框架异常: %s", task_id)
            await self._finish(task_id, run_id, TASK_FAILED, error="任务执行框架异常（详见服务日志）")
        finally:
            self._hub.unregister(task_id)

    async def _load(self, task_id: str) -> TaskRecord | None:
        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            return await repo.get(task_id)

    async def _finish(
        self,
        task_id: str,
        run_id: str,
        status: str,
        *,
        error: str | None = None,
        result: dict | None = None,
        next_run_at=None,  # noqa: ANN001
    ) -> None:
        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            await repo.finish(
                task_id,
                run_id,
                status=status,
                now=utcnow(),
                error=error,
                result=result,
                next_run_at=next_run_at,
            )
        logger.info("任务 %s -> %s", task_id, status)

    async def _handle_failure(
        self, task_id: str, run_id: str, attempts: int, max_attempts: int, error: str
    ) -> None:
        if attempts < max_attempts:
            backoff = min(self._retry_backoff_base * (2 ** (attempts - 1)), _RETRY_BACKOFF_MAX_SECONDS)
            next_run_at = utcnow() + timedelta(seconds=backoff)
            await self._log_direct(task_id, f"第 {attempts} 次失败：{error}；{backoff}s 后重试", "WARN")
            await self._finish(task_id, run_id, TASK_PENDING, error=error, next_run_at=next_run_at)
        else:
            await self._log_direct(task_id, f"第 {attempts} 次失败（已达最大重试）：{error}", "ERROR")
            await self._finish(task_id, run_id, TASK_FAILED, error=error)

    async def _log_direct(self, task_id: str, message: str, level: str) -> None:
        async with self._factory() as session:
            repo = SqlAlchemyTaskRepository(session)
            await repo.add_log(task_id, message, level=level)
