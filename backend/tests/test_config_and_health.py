"""数据目录与配置：目录布局、环境变量覆盖、健康检查。"""

from __future__ import annotations

from mediaflow.config import Settings


def test_ensure_dirs_creates_layout(tmp_path):
    settings = Settings(data_home=tmp_path / "home")
    created = settings.ensure_dirs()
    names = {d.name for d in created}
    assert {"database", "storage", "logs", "backups", "config"} <= names
    assert settings.database_path == settings.data_home / "database" / "mediaflow.db"
    # 幂等
    settings.ensure_dirs()


def test_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIAFLOW_DATA_HOME", str(tmp_path / "custom"))
    monkeypatch.setenv("MEDIAFLOW_PORT", "9000")
    monkeypatch.setenv("MEDIAFLOW_HOST", "127.0.0.1")
    settings = Settings()
    assert settings.data_home == tmp_path / "custom"
    assert settings.port == 9000
    assert settings.host == "127.0.0.1"


def test_defaults_are_local_first(monkeypatch):
    # CI 会设置 MEDIAFLOW_DATA_HOME 做数据隔离；本用例验证「未设置环境变量时的默认值」
    monkeypatch.delenv("MEDIAFLOW_DATA_HOME", raising=False)
    settings = Settings()
    assert settings.host == "127.0.0.1"  # 默认仅监听回环
    assert settings.port == 8200
    assert str(settings.data_home).endswith(".mediaflow")


async def test_health_endpoint(client):
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"]


async def test_system_info(client, settings):
    await client.post("/api/v1/articles", json={"title": "统计测试"})
    resp = await client.get("/api/v1/system/info")
    assert resp.status_code == 200
    body = resp.json()
    assert body["counts"]["articles"] == 1
    assert body["data_home"] == str(settings.data_home)
    assert set(body["dirs"]) == {"database", "storage", "logs", "backups", "config"}
    assert body["worker"]["running"] == 0
    assert body["worker"]["concurrency"] == 2


async def test_spa_placeholder_when_frontend_missing(client):
    """前端未构建时根路径返回占位页而非 500。"""
    resp = await client.get("/")
    assert resp.status_code == 200
    assert b"MediaFlow" in resp.content
    # SPA 路由兜底
    resp = await client.get("/articles/some-id")
    assert resp.status_code == 200
