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
