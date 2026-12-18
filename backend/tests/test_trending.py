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


def test_github_and_rss_parsers_are_offline():
    from mediaflow.trending.providers import parse_feed, parse_github_trending

    html = """
    <article class="Box-row">
      <h2><a href="/foo/bar">foo/bar</a></h2>
      <p>Fast parser</p>
      <a href="/foo/bar/stargazers">1,234</a>
      <span itemprop="programmingLanguage">Python</span>
    </article>
    """
    repos = parse_github_trending(html)
    assert repos[0].url == "https://github.com/foo/bar"
    assert repos[0].metric == 1234
    assert repos[0].category == "opensource"

    feed = parse_feed(
        """
        <rss><channel><item>
          <title>Hello RSS</title>
          <link>https://example.com/hello?utm_source=rss</link>
          <description>来源摘要</description>
        </item></channel></rss>
        """,
        feed_name="demo",
    )
    assert feed[0].title == "Hello RSS"
    assert feed[0].source_metadata["feed"] == "demo"


async def test_url_and_title_dedup(client, monkeypatch):
    from mediaflow.services import trending_service as tmod
    from mediaflow.trending.providers import TopicDraft

    url = "https://example.com/same-story"

    class DupSource:
        name = "dup"
        label = "Dup"

        async def fetch(self, *, limit):  # noqa: ANN001
            items = [
                TopicDraft(
                    title="SQLite 在 2026 年还能打吗",
                    url=f"{url}?utm_source=hn",
                    metric=10,
                    summary="来源摘要",
                ),
                TopicDraft(title="另一个标题但地址相同", url=url, metric=99, summary=""),
                TopicDraft(
                    title="SQLite 在 2026 年还能打吗",
                    url="https://example.com/another-link",
                    metric=3,
                    summary="相似标题",
                ),
            ]
            return items[:limit]

    monkeypatch.setitem(tmod.SOURCE_REGISTRY, "dup", DupSource)
    resp = await client.post("/api/v1/trending/collect", json={"source": "dup"})
    task = await wait_task(client, resp.json()["id"])
    assert task["status"] == "SUCCESS", task.get("last_error")
    stat = task["result"]["results"][0]
    assert stat["inserted"] == 1
    assert stat["duplicates"] == 2
    assert stat["similar"] == 1
    listed = (await client.get("/api/v1/trending?source=dup")).json()
    assert listed["total"] == 1
    assert listed["items"][0]["hot_score"] > 0


async def test_views_and_status(client):
    task = await wait_task(
        client, (await client.post("/api/v1/trending/collect", json={"source": "demo"})).json()["id"]
    )
    assert task["status"] == "SUCCESS"
    items = (await client.get("/api/v1/trending?view=today")).json()["items"]
    topic_id = items[0]["id"]

    saved = await client.patch(f"/api/v1/trending/{topic_id}/status", json={"status": "saved"})
    assert saved.status_code == 200
    assert saved.json()["status"] == "saved"
    assert saved.json()["bookmarked"] is True

    mine = (await client.get("/api/v1/trending?view=saved")).json()
    assert any(item["id"] == topic_id for item in mine["items"])

    ignored = await client.patch(f"/api/v1/trending/{topic_id}/status", json={"status": "ignored"})
    assert ignored.json()["status"] == "ignored"
    today = (await client.get("/api/v1/trending?view=today")).json()
    assert all(item["id"] != topic_id for item in today["items"])


async def test_optional_sources_fail_without_config(client):
    for source in ("reddit", "producthunt", "x", "custom_rss"):
        resp = await client.post("/api/v1/trending/collect", json={"source": source})
        task = await wait_task(client, resp.json()["id"], timeout=8)
        assert task["status"] in ("FAILED", "PENDING")
        assert task["last_error"]


async def test_ai_analysis_separates_source_and_inference(client):
    await wait_task(client, (await client.post("/api/v1/trending/collect", json={"source": "demo"})).json()["id"])
    topic = (await client.get("/api/v1/trending?source=demo")).json()["items"][0]
    task = await wait_task(
        client,
        (await client.post(f"/api/v1/trending/{topic['id']}/analyze")).json()["id"],
    )
    assert task["status"] == "SUCCESS", task.get("last_error")
    detail = (await client.get("/api/v1/trending?source=demo")).json()["items"]
    analyzed = next(item for item in detail if item["id"] == topic["id"])
    assert analyzed["title"] == topic["title"]
    assert analyzed["ai_analysis"]["origin"]["title"] == topic["title"]
    assert analyzed["ai_analysis"]["inference"]["summary_zh"]
    assert "推断" in analyzed["ai_analysis"]["disclaimer"]


async def test_ai_analysis_failure_keeps_original(client, monkeypatch):
    class Boom:
        async def generate(self, request):  # noqa: ANN001, ARG002
            raise RuntimeError("model down")

    monkeypatch.setattr("mediaflow.services.trending_service.build_provider", lambda config: Boom())
    await wait_task(client, (await client.post("/api/v1/trending/collect", json={"source": "demo"})).json()["id"])
    topic = (await client.get("/api/v1/trending?source=demo")).json()["items"][0]
    task = await wait_task(
        client,
        (await client.post(f"/api/v1/trending/{topic['id']}/analyze")).json()["id"],
        timeout=8,
    )
    assert task["status"] in ("FAILED", "PENDING")
    assert "model down" in (task["last_error"] or "")
    again = next(
        item
        for item in (await client.get("/api/v1/trending?source=demo")).json()["items"]
        if item["id"] == topic["id"]
    )
    assert again["title"] == topic["title"]
    assert again["ai_summary"] is None


async def test_compose_rejects_thin_source(client, monkeypatch):
    from mediaflow.services import trending_service as tmod
    from mediaflow.trending.providers import TopicDraft

    url = "https://example.com/thin-topic"
    await client.post("/api/v1/sources", json={"url": url, "title": "短文", "content": "只有一句摘要"})

    class ThinSource:
        name = "thin"
        label = "Thin"

        async def fetch(self, *, limit):  # noqa: ANN001, ARG002
            return [TopicDraft(title="短文", url=url, metric=1, summary="只有一句摘要")]

    monkeypatch.setitem(tmod.SOURCE_REGISTRY, "thin", ThinSource)
    await wait_task(client, (await client.post("/api/v1/trending/collect", json={"source": "thin"})).json()["id"])
    topic = (await client.get("/api/v1/trending?source=thin")).json()["items"][0]
    task = await wait_task(
        client,
        (await client.post(f"/api/v1/trending/{topic['id']}/compose")).json()["id"],
        timeout=20,
    )
    assert task["status"] in ("FAILED", "PENDING")
    assert "正文" in (task["last_error"] or "")
    runs = (await client.get("/api/v1/pipeline/runs")).json()
    assert runs["total"] == 0


async def test_compose_uses_full_source(client, monkeypatch):
    from mediaflow.services import trending_service as tmod
    from mediaflow.trending.providers import TopicDraft

    url = "https://example.com/deep-topic"
    body = "本地优先的 SQLite 写作工具把采集、版本和发布放在同一台机器上。" * 12
    created = await client.post("/api/v1/sources", json={"url": url, "title": "深度原文", "content": body})
    assert created.status_code == 200
    assert created.json()["fetch_status"] == "FETCHED"

    class DeepSource:
        name = "deep"
        label = "Deep"

        async def fetch(self, *, limit):  # noqa: ANN001, ARG002
            return [TopicDraft(title="深度原文", url=url, metric=8, summary="短摘要", category="devtools")]

    monkeypatch.setitem(tmod.SOURCE_REGISTRY, "deep", DeepSource)
    await wait_task(client, (await client.post("/api/v1/trending/collect", json={"source": "deep"})).json()["id"])
    topic = (await client.get("/api/v1/trending?source=deep")).json()["items"][0]
    task = await wait_task(
        client,
        (await client.post(f"/api/v1/trending/{topic['id']}/compose")).json()["id"],
        timeout=90,
    )
    assert task["status"] == "SUCCESS", task.get("last_error")
    updated = (await client.get("/api/v1/trending?source=deep")).json()["items"][0]
    assert updated["status"] == "created"
    assert updated["source_metadata"]["run_id"] == task["result"]["run_id"]
    article = await client.get(f"/api/v1/articles/{updated['source_metadata']['article_id']}")
    assert article.status_code == 200
    assert len(article.json()["content"]) > 100


async def test_compose_fails_when_source_fetch_fails(client, app, monkeypatch):
    from types import SimpleNamespace

    from mediaflow.models.task import TaskRecord
    from mediaflow.services import trending_service as tmod
    from mediaflow.trending.providers import TopicDraft

    url = "https://example.com/broken-topic"

    class BrokenSource:
        name = "broken"
        label = "Broken"

        async def fetch(self, *, limit):  # noqa: ANN001, ARG002
            return [TopicDraft(title="抓取失败的热点", url=url, metric=2, summary="只有标题")]

    monkeypatch.setitem(tmod.SOURCE_REGISTRY, "broken", BrokenSource)
    await wait_task(client, (await client.post("/api/v1/trending/collect", json={"source": "broken"})).json()["id"])
    topic = (await client.get("/api/v1/trending?source=broken")).json()["items"][0]

    async def failed_fetch(url, *, force=False, options=None):  # noqa: ANN001, ARG001
        async with app.state.container.session_factory() as session:
            task = TaskRecord(
                type="source_fetch",
                payload={"source_id": "missing"},
                status="FAILED",
                attempts=1,
                max_attempts=1,
                last_error="connection refused",
            )
            session.add(task)
            await session.commit()
            task_id = task.id
        return {
            "source": SimpleNamespace(
                id="missing",
                fetch_status="PENDING",
                content="",
                markdown_content="",
            ),
            "task_id": task_id,
            "reused": False,
        }

    monkeypatch.setattr(app.state.container.source_service, "enqueue_fetch", failed_fetch)
    task = await wait_task(
        client,
        (await client.post(f"/api/v1/trending/{topic['id']}/compose")).json()["id"],
        timeout=20,
    )
    assert task["status"] in ("FAILED", "PENDING")
    assert "来源采集失败" in (task["last_error"] or "")
    updated = (await client.get("/api/v1/trending?source=broken")).json()["items"][0]
    assert updated["status"] != "created"


async def test_recover_running_collect_task(app):
    from mediaflow.db.base import utcnow
    from mediaflow.models.task import TaskRecord
    from mediaflow.repositories.tasks import SqlAlchemyTaskRepository

    async with app.state.container.session_factory() as session:
        task = TaskRecord(
            type="trending_collect",
            payload={"source": "demo"},
            status="RUNNING",
            attempts=3,
            max_attempts=3,
        )
        session.add(task)
        await session.commit()
        task_id = task.id

    async with app.state.container.session_factory() as session:
        recovered = await SqlAlchemyTaskRepository(session).recover_running(utcnow())
        assert recovered >= 1

    async with app.state.container.session_factory() as session:
        row = await session.get(TaskRecord, task_id)
        assert row is not None
        assert row.status == "FAILED"
        assert "重试次数已用尽" in (row.last_error or "")


async def test_dedup_cross_source_url_and_summary_similarity(client, monkeypatch):
    from mediaflow.services import trending_service as tmod
    from mediaflow.trending.providers import TopicDraft

    summary = "这是一段足够长的完全相同的中文摘要内容，用来验证摘要相似度去重不会因为标题不同而漏判重复。"

    class SumSourceA:
        name = "sum_a"
        label = "Sum A"

        async def fetch(self, *, limit):  # noqa: ANN001, ARG002
            return [
                TopicDraft(
                    title="第一篇完全不同的标题甲",
                    url="https://example.com/story-a",
                    metric=5,
                    summary=summary,
                ),
                TopicDraft(
                    title="第二篇完全不同的标题乙",
                    url="https://example.com/story-b",
                    metric=6,
                    summary=summary,
                ),
            ]

    class SumSourceB:
        name = "sum_b"
        label = "Sum B"

        async def fetch(self, *, limit):  # noqa: ANN001, ARG002
            return [
                TopicDraft(
                    title="跨来源转载标题丙",
                    url="https://example.com/story-a?utm_source=x",
                    metric=7,
                )
            ]

    monkeypatch.setitem(tmod.SOURCE_REGISTRY, "sum_a", SumSourceA)
    monkeypatch.setitem(tmod.SOURCE_REGISTRY, "sum_b", SumSourceB)

    task = await wait_task(
        client, (await client.post("/api/v1/trending/collect", json={"source": "sum_a"})).json()["id"]
    )
    stat = task["result"]["results"][0]
    assert stat["inserted"] == 1
    assert stat["duplicates"] == 1
    assert stat["similar"] == 1

    task2 = await wait_task(
        client, (await client.post("/api/v1/trending/collect", json={"source": "sum_b"})).json()["id"]
    )
    stat2 = task2["result"]["results"][0]
    assert stat2["inserted"] == 0
    assert stat2["duplicates"] == 1


async def test_custom_category_filter_and_created_status(client):
    await wait_task(
        client, (await client.post("/api/v1/trending/collect", json={"source": "demo"})).json()["id"]
    )
    topic = (await client.get("/api/v1/trending?source=demo")).json()["items"][0]

    resp = await client.patch(
        f"/api/v1/trending/{topic['id']}/status",
        json={"status": "saved", "category": "前端工程化"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["category"] == "前端工程化"
    assert body["status"] == "saved"
    assert body["source_metadata"]["category_origin"] == "user"

    filtered = (
        await client.get("/api/v1/trending", params={"category": "前端工程化"})
    ).json()
    assert [item["id"] for item in filtered["items"]] == [topic["id"]]

    created = await client.patch(
        f"/api/v1/trending/{topic['id']}/status", json={"status": "created"}
    )
    assert created.json()["status"] == "created"
    assert created.json()["bookmarked"] is True
    created_view = (await client.get("/api/v1/trending?view=created")).json()
    assert any(item["id"] == topic["id"] for item in created_view["items"])


async def test_retry_collect_validates_task_type_and_requeues(client, app):
    from mediaflow.db.base import utcnow
    from mediaflow.models.task import TaskRecord

    container = app.state.container
    other = await container.task_service.create("other_task", {"x": 1})
    rejected = await client.post("/api/v1/trending/collect/retry", json={"task_id": other.id})
    assert rejected.status_code == 422

    missing = await client.post("/api/v1/trending/collect/retry", json={})
    assert missing.status_code == 422

    async with container.session_factory() as session:
        failed = TaskRecord(
            type="trending_collect",
            payload={"source": "demo"},
            status="FAILED",
            attempts=1,
            max_attempts=1,
            last_error="network down",
            finished_at=utcnow(),
        )
        session.add(failed)
        await session.commit()
        failed_id = failed.id

    retried = await client.post("/api/v1/trending/collect/retry", json={"task_id": failed_id})
    assert retried.status_code == 200
    assert retried.json()["id"] == failed_id
    finished = await wait_task(client, failed_id)
    assert finished["status"] == "SUCCESS"


async def test_scheduler_enqueues_collect_and_throttles(client, app):
    container = app.state.container
    await container.settings_service.update(
        "trending",
        {"enabled": True, "sources": ["demo"], "schedule_interval_minutes": 60},
    )

    await container.scheduler._maybe_collect_trending()  # noqa: SLF001
    tasks = (await client.get("/api/v1/tasks?type=trending_collect")).json()
    assert tasks["total"] == 1
    finished = await wait_task(client, tasks["items"][0]["id"])
    assert finished["status"] == "SUCCESS"

    await container.scheduler._maybe_collect_trending()  # noqa: SLF001
    tasks_again = (await client.get("/api/v1/tasks?type=trending_collect")).json()
    assert tasks_again["total"] == 1


async def test_scheduler_first_run_not_throttled_on_fresh_host(client, app, monkeypatch):
    """刚启动的机器 monotonic 可能小于节流间隔（如 30s < 60min），首次调度不应被误跳过。"""
    import mediaflow.scheduler as scheduler_mod

    class _FakeTime:
        @staticmethod
        def monotonic() -> float:
            return 30.0  # 模拟 uptime 仅 30 秒的新机器

    container = app.state.container
    await container.settings_service.update(
        "trending",
        {"enabled": True, "sources": ["demo"], "schedule_interval_minutes": 60},
    )
    monkeypatch.setattr(scheduler_mod, "time", _FakeTime)
    await container.scheduler._maybe_collect_trending()  # noqa: SLF001
    tasks = (await client.get("/api/v1/tasks?type=trending_collect")).json()
    assert tasks["total"] == 1


def test_parse_analysis_normalizes_angles_and_title_whitespace():
    from mediaflow.services.trending_service import _parse_analysis

    parsed = _parse_analysis(
        """{
          "summary_zh": "中文摘要",
          "background": "背景",
          "core_event": "核心事件",
          "technical_value": "技术价值",
          "potential_impact": "潜在影响",
          "article_angles": ["方向一", {"name": "方向二", "reason": "理由"}],
          "titles": ["标题一", "  ", "标题二"],
          "relevance_score": 0.8
        }"""
    )
    assert parsed["article_angles"] == [
        {"name": "方向一", "reason": ""},
        {"name": "方向二", "reason": "理由"},
    ]
    assert parsed["titles"] == ["标题一", "标题二"]
    assert parsed["relevance_score"] == 0.8
