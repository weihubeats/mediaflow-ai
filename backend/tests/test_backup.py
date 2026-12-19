"""备份：SQLite Backup API、完整性校验、保留策略。"""

from __future__ import annotations

import sqlite3


async def test_backup_creates_valid_snapshot(client, settings):
    # 造点数据
    await client.post("/api/v1/articles", json={"title": "备份前文章", "content": "x" * 500})
    resp = await client.post("/api/v1/system/backup")
    assert resp.status_code == 200
    body = resp.json()
    assert body["integrity"] == "ok"
    assert body["filename"].startswith("mediaflow-")
    assert body["size_bytes"] > 0

    # 备份文件里有文章数据
    backup_path = settings.backups_dir / body["filename"]
    con = sqlite3.connect(backup_path)
    try:
        count = con.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        assert count == 1
    finally:
        con.close()

    backups = (await client.get("/api/v1/system/backups")).json()
    assert len(backups) == 1
    assert backups[0]["filename"] == body["filename"]


async def test_backup_retention_prunes(client, app, settings):
    container = app.state.container
    # retention 默认 10，临时调小验证清理
    container.backup_service._retention = 2
    for _ in range(3):
        await container.backup_service.create_backup()
    import asyncio

    await asyncio.sleep(0.05)  # 确保文件 mtime 可区分
    backups = (await client.get("/api/v1/system/backups")).json()
    assert len(backups) == 2


async def test_backup_delete(client, app):
    container = app.state.container
    result = await container.backup_service.create_backup()
    filename = result["filename"]

    resp = await client.delete(f"/api/v1/system/backups/{filename}")
    assert resp.status_code == 200
    assert (await client.get("/api/v1/system/backups")).json() == []


# ---------------------------------------------------------------------------
# Scheduler：备份失败重试、幂等、孤儿结果恢复与任务隔离
# ---------------------------------------------------------------------------


async def test_scheduler_backup_failure_backoff_then_success(client, app, monkeypatch):
    """备份失败不记成功；退避后重试成功，同周期重复 tick 不再生成备份。"""
    import mediaflow.scheduler as scheduler_mod
    from mediaflow.scheduler import STATUS_FAILED, STATUS_SUCCESS, retry_delay_seconds
    from tests.conftest import FakeClock, reset_scheduler_state, set_schedule_setting

    clock = FakeClock()
    monkeypatch.setattr(scheduler_mod, "_utc_epoch", clock)
    container = app.state.container
    container.scheduler._rng = lambda: 0.0
    await set_schedule_setting(app, "backup", {"interval_hours": 24})
    await reset_scheduler_state(app)

    original = container.backup_service.create_backup

    async def fail_once():
        raise RuntimeError("磁盘暂时不可写")

    monkeypatch.setattr(container.backup_service, "create_backup", fail_once)
    await container.scheduler._maybe_backup()  # noqa: SLF001
    state = (await container.settings_service.get_scheduler_state())["backup"]
    assert state["status"] == STATUS_FAILED and state["last_success_at"] is None
    assert state["failure_count"] == 1
    assert state["next_retry_at"] == clock.now + retry_delay_seconds(1, 0.0)
    assert (await client.get("/api/v1/system/backups")).json() == []

    monkeypatch.setattr(container.backup_service, "create_backup", original)
    clock.advance(5000)
    await container.scheduler._maybe_backup()  # noqa: SLF001
    state = (await container.settings_service.get_scheduler_state())["backup"]
    assert state["status"] == STATUS_SUCCESS
    assert state["last_success_at"] == clock.now and state["failure_count"] == 0
    assert state["last_artifact"]
    assert len((await client.get("/api/v1/system/backups")).json()) == 1

    for _ in range(3):
        await container.scheduler._maybe_backup()  # noqa: SLF001
    assert len((await client.get("/api/v1/system/backups")).json()) == 1


async def test_scheduler_recovers_backup_file_when_state_update_lost(client, app, monkeypatch):
    """备份文件已生成但状态未落库：下一 tick 识别已有结果并记成功。"""
    from mediaflow.scheduler import STATUS_SUCCESS
    from tests.conftest import reset_scheduler_state, set_schedule_setting

    container = app.state.container
    await set_schedule_setting(app, "backup", {"interval_hours": 24})
    await reset_scheduler_state(app)
    result = await container.backup_service.create_backup()

    def mark_running(raw):
        import mediaflow.scheduler as scheduler_mod

        state = scheduler_mod._normalize_state(raw)
        state["backup"]["status"] = "running"
        state["backup"]["started_at"] = scheduler_mod._utc_epoch() - 10
        state["backup"]["last_success_at"] = None
        return state

    await container.settings_service.mutate_scheduler_state(mark_running)
    await container.scheduler._maybe_backup()  # noqa: SLF001
    state = (await container.settings_service.get_scheduler_state())["backup"]
    assert state["status"] == STATUS_SUCCESS
    assert state["last_artifact"] == result["filename"]
    assert len((await client.get("/api/v1/system/backups")).json()) == 1


async def test_scheduler_jobs_are_isolated(client, app, monkeypatch):
    """一个定时任务失败不影响另一个：采集入队失败时备份仍照常执行。"""
    import mediaflow.scheduler as scheduler_mod
    from mediaflow.scheduler import STATUS_FAILED, STATUS_SUCCESS
    from tests.conftest import reset_scheduler_state, set_schedule_setting

    monkeypatch.setattr(scheduler_mod, "_utc_epoch", lambda: 1_700_000_000.0)
    container = app.state.container
    await set_schedule_setting(
        app, "trending", {"enabled": True, "sources": ["demo"], "schedule_interval_minutes": 60}
    )
    await set_schedule_setting(app, "backup", {"interval_hours": 24})
    await reset_scheduler_state(app)

    async def fail_enqueue(source=None):  # noqa: ANN001
        raise RuntimeError("入队失败")

    monkeypatch.setattr(container.trending_service, "enqueue_collect", fail_enqueue)
    await container.scheduler.tick_now()

    state = await container.settings_service.get_scheduler_state()
    assert state["trending"]["status"] == STATUS_FAILED
    assert state["backup"]["status"] == STATUS_SUCCESS
    assert len((await client.get("/api/v1/system/backups")).json()) == 1
    assert (await client.get("/api/v1/tasks?type=trending_collect")).json()["total"] == 0


async def test_backup_delete_rejects_traversal(app):
    """路径穿越与陌生文件名在服务层被拒绝（API 层受 httpx URL 规范化影响，直测服务）。"""
    import pytest as _pytest

    from mediaflow.core.errors import StorageError

    container = app.state.container
    for bad in ("../evil.db", "evil.db", "mediaflow-../../evil.db"):
        with _pytest.raises(StorageError):
            await container.backup_service.delete_backup(bad)
    # 不存在的合法名报错但不创建文件
    with _pytest.raises(StorageError):
        await container.backup_service.delete_backup("mediaflow-20990101-000000-aaaa.db")
