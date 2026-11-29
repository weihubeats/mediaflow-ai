"""服务重启恢复：RUNNING 残留行在下次启动被恢复重跑。"""

from __future__ import annotations

import asyncio
import uuid

from mediaflow.models.task import TaskRecord
from mediaflow.tasks.registry import register_handler
from mediaflow.tasks.worker import TaskWorker


async def test_running_leftover_recovered_and_rerun(app):
    container = app.state.container
    factory = container.session_factory

    task_type = f"recover_{uuid.uuid4().hex[:8]}"
    exec_counter = {"n": 0}

    async def handler(ctx):
        exec_counter["n"] += 1
        return {"executions": exec_counter["n"]}

    register_handler(task_type, handler)

    # 模拟上个进程遗留的 RUNNING 行（带 run_id 与 attempts）
    async with factory() as session:
        session.add(TaskRecord(
            type=task_type,
            payload={},
            status="RUNNING",
            run_id="dead-run-id",
            attempts=1,
            max_attempts=3,
        ))
        await session.commit()

    # 启动一个带恢复的新 Worker（模拟服务重启）
    worker = TaskWorker(factory, container.hub, concurrency=2, poll_interval=0.05,
                        run_recovery=True, retry_backoff_base_seconds=0.2)
    await worker.start()
    try:
        for _ in range(60):
            await asyncio.sleep(0.05)
            async with factory() as session:
                records = (await session.execute(
                    TaskRecord.__table__.select().where(TaskRecord.type == task_type)
                )).fetchall()
                if records and records[0].status == "SUCCESS":
                    break
        assert records[0].status == "SUCCESS"
        assert exec_counter["n"] == 1  # 被恢复并执行
    finally:
        await worker.stop()

    async with factory() as session:
        from mediaflow.models.task import TaskLog

        log_rows = (await session.execute(
            TaskLog.__table__.select().where(TaskLog.task_id == records[0].id)
        )).fetchall()
        messages = [row.message for row in log_rows]
        assert any("恢复" in m or "重新排队" in m for m in messages)


async def test_running_leftover_over_max_attempts_fails(app):
    container = app.state.container
    factory = container.session_factory

    async with factory() as session:
        session.add(TaskRecord(
            type=f"recover_fail_{uuid.uuid4().hex[:8]}",
            payload={},
            status="RUNNING",
            run_id="dead-run-id",
            attempts=3,
            max_attempts=3,
        ))
        await session.commit()

    worker = TaskWorker(factory, container.hub, run_recovery=True)
    await worker.start()
    try:
        await asyncio.sleep(0.4)
        async with factory() as session:
            from sqlalchemy import select

            rows = (await session.execute(
                select(TaskRecord).where(TaskRecord.run_id == "dead-run-id")
            )).scalars().all()
        assert all(r.status == "FAILED" for r in rows)
        assert any("重启" in (r.last_error or "") for r in rows)
    finally:
        await worker.stop()
