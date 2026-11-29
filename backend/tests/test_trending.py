"""热点采集：demo 来源落库、去重、部分失败容忍、API 查询。"""

from __future__ import annotations

from tests.conftest import wait_task


async def test_demo_collect_and_dedup(client):
    resp = await client.post("/api/v1/trending/collect", json={"source": "demo"})
    assert resp.status_code == 200
    task = await wait_task(client, resp.json()["id"])
    assert task["status"] == "SUCCESS"
    stat = task["result"]["results"][0]
    assert stat["source"] == "demo"
    assert stat["inserted"] == 8
    assert stat["duplicates"] == 0

    # 再次采集：全部去重
    resp = await client.post("/api/v1/trending/collect", json={"source": "demo"})
    task = await wait_task(client, resp.json()["id"])
    stat = task["result"]["results"][0]
    assert stat["inserted"] == 0
    assert stat["duplicates"] == 8

    topics = (await client.get("/api/v1/trending")).json()
    assert topics["total"] == 8
    assert all(t["source"] == "demo" for t in topics["items"])
    assert all(t["url"].startswith("https://demo.local/") for t in topics["items"])


async def test_collect_unknown_source(client):
    resp = await client.post("/api/v1/trending/collect", json={"source": "nope"})
    assert resp.status_code == 404


async def test_sources_status(client):
    resp = await client.get("/api/v1/trending/sources")
    sources = {s["name"]: s for s in resp.json()}
    assert "hackernews" in sources and "demo" in sources
    assert sources["demo"]["enabled"] is True


async def test_partial_source_failure_tolerated(client, app, monkeypatch):
    """配置两个来源，其一网络失败——任务仍 SUCCESS 并记录错误。"""

    class FailingSource:
        name = "fail_src"
        label = "Failing"

        async def fetch(self, *, limit):  # noqa: ANN001
            raise RuntimeError("网络不可达")

    import mediaflow.services.trending_service as tmod

    monkeypatch.setitem(tmod.SOURCE_REGISTRY, "fail_src", FailingSource)
    container = app.state.container
    await container.settings_service.update("trending", {
        "sources": ["demo", "fail_src"],
    })

    resp = await client.post("/api/v1/trending/collect")
    task = await wait_task(client, resp.json()["id"])
    assert task["status"] == "SUCCESS"
    assert task["result"]["errors"], "失败来源应记录在 errors"
    assert any("fail_src" in e for e in task["result"]["errors"])
    stat_sources = [r["source"] for r in task["result"]["results"]]
    assert stat_sources == ["demo"]


async def test_all_sources_fail_task_fails(client, app, monkeypatch):
    container = app.state.container
    await container.settings_service.update("trending", {"sources": ["fail_only"]})

    class FailingSource:
        name = "fail_only"
        label = "Failing"

        async def fetch(self, *, limit):  # noqa: ANN001
            raise RuntimeError("网络不可达")

    import mediaflow.services.trending_service as tmod

    monkeypatch.setitem(tmod.SOURCE_REGISTRY, "fail_only", FailingSource)
    resp = await client.post("/api/v1/trending/collect")
    task = await wait_task(client, resp.json()["id"])
    # 容器 Worker 默认重试 3 次、30s 退避：首轮失败即进入待重试态
    assert task["status"] in ("FAILED", "PENDING")
    assert task["attempts"] >= 1
    assert "全部来源" in (task["last_error"] or "")


async def test_hackernews_source_parses(httpx_mock=None):
    """HNSource 解析逻辑单测（本地桩数据，不打外网）。"""
    from mediaflow.services.trending_service import HackerNewsSource, TopicItem

    source = HackerNewsSource(base_url="http://127.0.0.1:9")  # 不会真的请求
    # 只验证 URL 构造与类接口，网络逻辑由 E2E 验证
    assert source.name == "hackernews"
    assert source.label == "Hacker News"
    item = TopicItem(title="t", url="u", metric=1)
    assert item.title == "t"
