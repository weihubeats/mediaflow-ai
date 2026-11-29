"""任务系统核心语义：CAS 认领、exactly-once、进度/日志、取消、超时、重试、去重。"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from mediaflow.tasks.registry import register_handler
from mediaflow.tasks.worker import TaskWorker


def _unique_type(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


@pytest.fixture()
def task_service(app):
    return app.state.container.task_service


@pytest.fixture()
def fast_worker(app):
    """低退避、快轮询的独立 Worker（不随容器启动）。"""
    container = app.state.container
    return TaskWorker(
        container.session_factory,
        container.hub,
        concurrency=2,
        poll_interval=0.05,
        run_recovery=False,
        retry_backoff_base_seconds=0.2,
    )


async def test_exactly_once_with_two_workers(app, task_service, fast_worker):
    """两个 Worker 同时跑，一个任务只执行一次（CAS 认领）。"""
    exec_counter = {"count": 0}
    task_type = _unique_type("exclusive")

    async def handler(ctx):
        exec_counter["count"] += 1
        await asyncio.sleep(0.15)
        return {"n": exec_counter["count"]}

    register_handler(task_type, handler)
    task = await task_service.create(task_type, {"x": 1})

    await fast_worker.start()
    try:
        for _ in range(60):
            await asyncio.sleep(0.05)
            current = await task_service.get(task.id)
            if current.status == "SUCCESS":
                break
        assert current.status == "SUCCESS"
        # 给另一个 worker 足够时间犯错（若存在重复执行会体现在 attempts/counter）
        await asyncio.sleep(0.3)
    finally:
        await fast_worker.stop()

    assert exec_counter["count"] == 1
    assert current.attempts == 1


async def test_progress_and_logs(app, task_service, fast_worker):
    task_type = _unique_type("progress")

    async def handler(ctx):
        await ctx.set_progress(20.0, "第一步")
        await ctx.log("第一步完成")
        await ctx.set_progress(60.0, "第二步")
        await ctx.log("第二步完成", level="DEBUG")
        return {"done": True}

    register_handler(task_type, handler)
    task = await task_service.create(task_type, {})
    await fast_worker.start()
    try:
        for _ in range(60):
            await asyncio.sleep(0.05)
            current = await task_service.get(task.id)
            if current.status == "SUCCESS":
                break
    finally:
        await fast_worker.stop()

    assert current.status == "SUCCESS"
    assert current.progress == 100.0
    logs = await task_service.get_logs(task.id)
    messages = [log.message for log in logs]
    assert any("第一步完成" in m for m in messages)
    assert any("开始执行" in m for m in messages)


async def test_cancel_pending_task(app, task_service, fast_worker):
    """PENDING 任务取消：直接 CANCELLED，handler 从未执行。"""
    # 停掉容器自带的 Worker，避免与 fast_worker 抢队列造成干扰
    await app.state.container.worker.stop()

    ran = {"count": 0}
    task_type = _unique_type("cancel_pending")

    async def handler(ctx):
        ran["count"] += 1
        return {}

    register_handler(task_type, handler)
    # 先占满并发槽位，让目标任务排队
    blocker_type = _unique_type("blocker")

    async def blocker(ctx):
        await asyncio.sleep(1.5)
        return {}

    register_handler(blocker_type, blocker)
    await fast_worker.start()
    try:
        b1 = await task_service.create(blocker_type, {})
        b2 = await task_service.create(blocker_type, {})  # 并发=2，两个都占住
        target = await task_service.create(task_type, {})
        await asyncio.sleep(0.3)
        assert (await task_service.get(b1.id)).status == "RUNNING"
        assert (await task_service.get(b2.id)).status == "RUNNING"

        cancelled = await task_service.cancel(target.id)
        assert cancelled.status == "CANCELLED"
        await asyncio.sleep(0.2)
        assert ran["count"] == 0
    finally:
        await fast_worker.stop()


async def test_cancel_running_task_cooperative(app, task_service, fast_worker):
    """RUNNING 任务取消：协作式检查点 + 硬中断。"""
    task_type = _unique_type("cancel_running")
    started = asyncio.Event()

    async def handler(ctx):
        started.set()
        for _ in range(100):
            await asyncio.sleep(0.05)
            ctx.check_cancel()
        return {"never": True}

    register_handler(task_type, handler)
    task = await task_service.create(task_type, {})
    await fast_worker.start()
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        await task_service.cancel(task.id)
        for _ in range(30):
            await asyncio.sleep(0.05)
            current = await task_service.get(task.id)
            if current.status == "CANCELLED":
                break
        assert current.status == "CANCELLED", current.status
    finally:
        await fast_worker.stop()


async def test_timeout_and_retry_then_success(app, task_service, fast_worker):
    """先失败一次（低退避），第二次成功 -> SUCCESS，attempts=2。"""
    task_type = _unique_type("flaky")
    attempts_seen = {"n": 0}

    async def handler(ctx):
        attempts_seen["n"] += 1
        if attempts_seen["n"] == 1:
            raise RuntimeError("boom")
        return {"ok": True}

    register_handler(task_type, handler)
    task = await task_service.create(task_type, {}, max_attempts=3)
    await fast_worker.start()
    try:
        for _ in range(100):
            await asyncio.sleep(0.05)
            current = await task_service.get(task.id)
            if current.status == "SUCCESS":
                break
    finally:
        await fast_worker.stop()

    assert current.status == "SUCCESS"
    assert attempts_seen["n"] == 2
    assert current.attempts == 2


async def test_max_attempts_exhausted(app, task_service, fast_worker):
    task_type = _unique_type("always_fail")

    async def handler(ctx):
        raise ValueError("永远失败")

    register_handler(task_type, handler)
    task = await task_service.create(task_type, {}, max_attempts=2)
    await fast_worker.start()
    try:
        for _ in range(100):
            await asyncio.sleep(0.05)
            current = await task_service.get(task.id)
            if current.status == "FAILED":
                break
    finally:
        await fast_worker.stop()

    assert current.status == "FAILED"
    assert current.attempts == 2
    assert "永远失败" in current.last_error


async def test_handler_timeout(app, task_service, fast_worker):
    """超时任务按重试策略回队（attempts 记录，next_run_at 设置）。"""
    task_type = _unique_type("slow")

    async def handler(ctx):
        await asyncio.sleep(2.0)
        return {}

    register_handler(task_type, handler)
    task = await task_service.create(task_type, {}, timeout_seconds=1, max_attempts=1)
    await fast_worker.start()
    try:
        for _ in range(60):
            await asyncio.sleep(0.05)
            current = await task_service.get(task.id)
            if current.status == "FAILED":
                break
    finally:
        await fast_worker.stop()

    assert current.status == "FAILED"
    assert "超时" in current.last_error


async def test_dedup_prevents_duplicate_queue(app, task_service):
    task_type = _unique_type("dedup")
    t1 = await task_service.create(task_type, {"url": "http://x/a.png"}, dedup=True)
    t2 = await task_service.create(task_type, {"url": "http://x/a.png"}, dedup=True)
    assert t1.id == t2.id
    t3 = await task_service.create(task_type, {"url": "http://x/b.png"}, dedup=True)
    assert t3.id != t1.id


async def test_manual_retry_after_failure(app, task_service, fast_worker):
    task_type = _unique_type("manual_retry")

    async def handler(ctx):
        raise RuntimeError("第一次挂")

    register_handler(task_type, handler)
    task = await task_service.create(task_type, {}, max_attempts=1)
    await fast_worker.start()
    try:
        for _ in range(60):
            await asyncio.sleep(0.05)
            current = await task_service.get(task.id)
            if current.status == "FAILED":
                break
        assert current.status == "FAILED"

        retried = await task_service.retry(task.id)
        # retry 重置为 PENDING 后，Worker 可能立即认领（RUNNING）——只验证重置语义
        assert retried.status in ("PENDING", "RUNNING")

        # 等待重跑完成：handler 仍失败，但已完成完整重试轮次（attempts 回到 1）
        for _ in range(60):
            await asyncio.sleep(0.05)
            current = await task_service.get(task.id)
            if current.status == "FAILED" and current.attempts == 1:
                break
        assert current.status == "FAILED"
        assert current.attempts == 1
    finally:
        await fast_worker.stop()


async def test_unknown_task_type_fails(app, task_service, fast_worker):
    task = await task_service.create("no_such_type_xyz", {})
    await fast_worker.start()
    try:
        for _ in range(60):
            await asyncio.sleep(0.05)
            current = await task_service.get(task.id)
            if current.status in ("FAILED", "PENDING"):
                if current.last_error:
                    break
    finally:
        await fast_worker.stop()
    assert current.status == "FAILED"
