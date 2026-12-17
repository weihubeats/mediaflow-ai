"""中断/僵尸运行收尾与「中断并重新生成」测试。

覆盖：任务已失败但 run 停在 RUNNING 的僵尸运行可取消/可直接重新生成、
启动时 reconcile_orphan_runs 收尾、PENDING 任务取消同步收尾 run、
活跃运行可带 interrupt=true 先中断再重新生成（无需手动两步）。
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from mediaflow.db.base import utcnow
from tests.test_pipeline import _wait_run_status


async def _seed_stale_run(app, *, task_status: str = "FAILED") -> tuple[str, str]:
    """构造僵尸运行：run 仍 RUNNING 且阶段 RUNNING，但关联任务已终态。"""
    from mediaflow.models.pipeline import RUN_RUNNING, STAGE_RUNNING, GenerationRun, StageRun
    from mediaflow.models.task import TaskRecord

    async with app.state.container.session_factory() as session:
        run = GenerationRun(
            mode="creative",
            status=RUN_RUNNING,
            current_stage="deai",
            stage_progress="对照清单分 3 段去 AI 味",
            target_words=800,
            extra={"manual_text": "素材：顺序写速度提升 42%，默认 WAL 模式。"},
        )
        session.add(run)
        await session.flush()
        session.add(
            StageRun(
                run_id=run.id,
                stage_key="deai",
                status=STAGE_RUNNING,
                template_key="deai",
            )
        )
        task = TaskRecord(
            type="pipeline_generate",
            payload={"run_id": run.id},
            status=task_status,
            attempts=3,
            max_attempts=3,
            last_error="服务重启时任务中断（重试次数已用尽）",
        )
        session.add(task)
        await session.flush()
        run.task_id = task.id
        await session.commit()
        return run.id, task.id


async def test_cancel_stale_run_with_failed_task(client, app, scripted_provider):
    """任务已 FAILED 但 run 遗留 RUNNING：取消不再报「终态不能取消」，而是收尾 run 与阶段。"""
    from mediaflow.models.pipeline import GenerationRun, StageRun

    run_id, _task_id = await _seed_stale_run(app, task_status="FAILED")

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/cancel")
    assert resp.status_code == 200, resp.text
    run = resp.json()
    assert run["status"] == "FAILED"
    assert "重试次数已用尽" in (run.get("error_message") or "")

    async with app.state.container.session_factory() as session:
        stages = (
            await session.execute(
                StageRun.__table__.select().where(StageRun.run_id == run_id)
            )
        ).all()
        assert stages and all(s.status == "FAILED" for s in stages)
        assert stages[0].error_code == "interrupted"
        row = await session.get(GenerationRun, run_id)
        assert row.status == "FAILED"

    # 再次取消幂等：直接返回当前状态，不报错
    again = await client.post(f"/api/v1/pipeline/runs/{run_id}/cancel")
    assert again.status_code == 200
    assert again.json()["status"] == "FAILED"


async def test_cancel_pending_task_run_is_finalized(client, app, scripted_provider):
    """任务仍 PENDING（Worker 未认领）时取消：任务 CANCELLED 且 run 同步收尾为 CANCELLED。"""
    from mediaflow.models.pipeline import RUN_PENDING, GenerationRun, StageRun
    from mediaflow.models.task import TASK_PENDING, TaskRecord

    async with app.state.container.session_factory() as session:
        run = GenerationRun(
            mode="creative",
            status=RUN_PENDING,
            current_stage="understand",
            target_words=800,
            extra={"manual_text": "素材：42%。"},
        )
        session.add(run)
        await session.flush()
        session.add(StageRun(run_id=run.id, stage_key="understand", status="PENDING"))
        task = TaskRecord(
            type="pipeline_generate",
            payload={"run_id": run.id},
            status=TASK_PENDING,
            next_run_at=utcnow() + timedelta(hours=1),  # 不让 Worker 认领
            attempts=0,
            max_attempts=3,
        )
        session.add(task)
        await session.flush()
        run.task_id = task.id
        await session.commit()
        run_id, task_id = run.id, task.id

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/cancel")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "CANCELLED"
    async with app.state.container.session_factory() as session:
        assert (await session.get(TaskRecord, task_id)).status == "CANCELLED"


async def test_regenerate_auto_finalizes_stale_run(client, app, scripted_provider):
    """僵尸运行（任务已失败/不存在）无需手动取消，直接重新生成会先自动收尾原 run。"""
    run_id, _task_id = await _seed_stale_run(app, task_status="FAILED")

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/regenerate", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["from_run_id"] == run_id
    new_run_id = body["run"]["id"]
    assert new_run_id != run_id

    old = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    assert old["status"] == "FAILED"
    assert new_run_id in old["extra"].get("regenerations", [])

    new_run = await _wait_run_status(client, new_run_id)
    assert new_run["status"] == "SUCCESS", new_run.get("error_message")


async def test_regenerate_interrupts_active_run(client, scripted_provider):
    """活跃运行带 interrupt=true：先中断旧任务，再创建新 run 全链路重跑。"""
    started = asyncio.Event()
    writing_calls = {"count": 0}

    async def writing_hook(prompt: str):
        writing_calls["count"] += 1
        if writing_calls["count"] == 1:
            started.set()
            await asyncio.sleep(30)  # 模拟长时间 AI 调用，等待被中断
        return scripted_provider._canned("writing", prompt)

    scripted_provider.hooks["writing"] = writing_hook
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "素材：顺序写速度提升 42%，默认 WAL 模式。",
            "target_words": 1200,
        },
    )
    assert resp.status_code == 200
    old_run_id = resp.json()["run"]["id"]
    await asyncio.wait_for(started.wait(), timeout=10.0)

    # 不带 interrupt 仍应拒绝（避免与旧任务并发写同一篇文章）
    rejected = await client.post(f"/api/v1/pipeline/runs/{old_run_id}/regenerate", json={})
    assert rejected.status_code == 409

    resp = await client.post(
        f"/api/v1/pipeline/runs/{old_run_id}/regenerate", json={"interrupt": True}
    )
    assert resp.status_code == 200, resp.text
    new_run_id = resp.json()["run"]["id"]
    assert new_run_id != old_run_id

    new_run = await _wait_run_status(client, new_run_id)
    assert new_run["status"] == "SUCCESS", new_run.get("error_message")
    old_run = (await client.get(f"/api/v1/pipeline/runs/{old_run_id}")).json()
    assert old_run["status"] == "CANCELLED"
    assert "中断" in (old_run.get("error_message") or "")
    assert writing_calls["count"] >= 2


async def test_reconcile_orphan_runs_on_startup(app):
    """启动收尾：run 仍 RUNNING 但任务已终态 → 标记为终态并保留错误信息。"""
    from mediaflow.models.pipeline import GenerationRun

    run_id, _task_id = await _seed_stale_run(app, task_status="FAILED")
    reconciled = await app.state.container.pipeline_service.reconcile_orphan_runs()
    assert reconciled >= 1
    async with app.state.container.session_factory() as session:
        row = await session.get(GenerationRun, run_id)
        assert row.status == "FAILED"
        assert "重试次数已用尽" in (row.error_message or "")
