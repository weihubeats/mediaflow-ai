"""热点来源 Provider 离线测试：多来源解析、可配置来源失败语义、注册表扩展。"""

from __future__ import annotations

import httpx
import pytest
import respx

from mediaflow.core.errors import ValidationError
from mediaflow.trending import providers as p

RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Demo Feed</title>
  <item>
    <title>RSS 文章一</title>
    <link>https://example.com/rss-1?utm_source=feed</link>
    <description>RSS 摘要内容</description>
    <pubDate>Tue, 15 Dec 2026 08:00:00 GMT</pubDate>
  </item>
</channel></rss>"""

ATOM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>My Blog</title>
  <entry>
    <title>Atom 文章一</title>
    <link rel="alternate" href="https://blog.example.com/atom-1"/>
    <summary>Atom 摘要</summary>
    <updated>2026-12-15T09:00:00Z</updated>
  </entry>
</feed>"""


async def test_hackernews_fetch_parses_topstories():
    source = p.HackerNewsSource()
    with respx.mock:
        respx.get("https://hacker-news.firebaseio.com/v0/topstories.json").mock(
            return_value=httpx.Response(200, json=[101, 102])
        )
        respx.get("https://hacker-news.firebaseio.com/v0/item/101.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "title": "SQLite WAL deep dive",
                    "url": "https://example.com/sqlite",
                    "score": 320,
                    "time": 1730000000,
                    "descendants": 42,
                },
            )
        )
        respx.get("https://hacker-news.firebaseio.com/v0/item/102.json").mock(
            return_value=httpx.Response(
                200, json={"title": "Ask HN: tools?", "score": 12, "time": 1730000600}
            )
        )
        items = await source.fetch(limit=2)

    assert [item.title for item in items] == ["SQLite WAL deep dive", "Ask HN: tools?"]
    assert items[0].url == "https://example.com/sqlite"
    assert items[0].metric == 320
    assert items[0].source_metadata["hn_id"] == 101
    assert items[0].published_at is not None
    assert items[1].url == "https://news.ycombinator.com/item?id=102"


async def test_v2ex_fetch_parses_hot_topics_with_url_fallback():
    source = p.V2EXSource()
    with respx.mock:
        respx.get("https://www.v2ex.com/api/topics/hot.json").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "id": 1001,
                        "title": "SQLite 并发实践",
                        "url": "https://www.v2ex.com/t/1001",
                        "replies": 33,
                        "content": "帖子内容摘要",
                        "created": 1730000000,
                        "node": {"title": "SQLite"},
                    },
                    {"id": 1002, "title": "缺少 url 字段的帖子", "replies": 2},
                    {"title": "没有标题 id 的脏数据"},
                ],
            )
        )
        items = await source.fetch(limit=5)
    assert len(items) == 2
    assert items[0].metric == 33
    assert items[0].language == "zh"
    assert items[0].source_metadata["node"] == "SQLite"
    assert items[1].url == "https://www.v2ex.com/t/1002"


async def test_rss_and_custom_rss_read_own_feed_config():
    rss = p.build_source("rss")
    rss.bind({"rss_feeds": ["https://feed.example.com/rss"]})
    with respx.mock:
        respx.get("https://feed.example.com/rss").mock(return_value=httpx.Response(200, text=RSS_XML))
        items = await rss.fetch(limit=5)
    assert len(items) == 1
    assert items[0].title == "RSS 文章一"
    assert items[0].published_at is not None
    assert items[0].source_metadata["feed"] == "rss"

    custom = p.build_source("custom_rss")
    custom.bind({"custom_rss_feeds": [{"name": "我的博客", "url": "https://blog.example.com/feed"}]})
    with respx.mock:
        respx.get("https://blog.example.com/feed").mock(
            return_value=httpx.Response(200, text=ATOM_XML)
        )
        items2 = await custom.fetch(limit=5)
    assert items2[0].title == "Atom 文章一"
    assert items2[0].url == "https://blog.example.com/atom-1"
    assert items2[0].source_metadata["feed"] == "我的博客"

    empty = p.build_source("rss")
    empty.bind({"rss_feeds": []})
    with pytest.raises(ValidationError):
        await empty.fetch(limit=5)


async def test_reddit_requires_config_then_fetches():
    disabled = p.build_source("reddit")
    disabled.bind({})
    with pytest.raises(ValidationError, match="Reddit 未启用"):
        await disabled.fetch(limit=5)

    enabled = p.build_source("reddit")
    enabled.bind({"reddit": {"enabled": True, "subreddits": ["programming"]}})
    with respx.mock:
        respx.get(
            "https://www.reddit.com/r/programming/hot.json", params={"limit": "5"}
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "children": [
                            {
                                "data": {
                                    "title": "SQLite in production",
                                    "url": "https://example.com/sqlite-prod",
                                    "score": 88,
                                    "selftext": "",
                                    "created_utc": 1730000000,
                                    "permalink": "/r/programming/comments/abc/sqlite",
                                }
                            }
                        ]
                    }
                },
            )
        )
        items = await enabled.fetch(limit=5)
    assert len(items) == 1
    assert items[0].metric == 88
    assert items[0].source_metadata["subreddit"] == "programming"


async def test_producthunt_requires_token_then_fetches_graphql():
    missing = p.build_source("producthunt")
    missing.bind({"producthunt": {"enabled": True, "token": ""}})
    with pytest.raises(ValidationError, match="Product Hunt"):
        await missing.fetch(limit=5)

    ready = p.build_source("producthunt")
    ready.bind({"producthunt": {"enabled": True, "token": "ph-secret"}})
    with respx.mock:
        respx.post("https://api.producthunt.com/v2/api/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "posts": {
                            "edges": [
                                {
                                    "node": {
                                        "name": "FlowPost",
                                        "tagline": "本地优先写作工具",
                                        "url": "https://www.producthunt.com/posts/flowpost",
                                        "votesCount": 420,
                                        "createdAt": "2026-12-15T01:00:00Z",
                                    }
                                }
                            ]
                        }
                    }
                },
            )
        )
        items = await ready.fetch(limit=5)
    assert len(items) == 1
    assert items[0].title == "FlowPost"
    assert items[0].metric == 420
    assert items[0].source_metadata["origin"] == "producthunt"


async def test_x_requires_authorization_then_fetches_recent_search():
    missing = p.build_source("x")
    missing.bind({"x_enabled": True}, twitter={"bearer_token": ""})
    with pytest.raises(ValidationError, match="X/Twitter"):
        await missing.fetch(limit=5)

    ready = p.build_source("x")
    ready.bind({"x_enabled": True, "x_query": "AI"}, twitter={"bearer_token": "tw-secret"})
    with respx.mock:
        respx.route(method="GET", host="api.twitter.com", path="/2/tweets/search/recent").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "1900000000000000001",
                            "text": "New local-first AI tooling release",
                            "lang": "en",
                            "public_metrics": {"like_count": 210},
                        }
                    ]
                },
            )
        )
        items = await ready.fetch(limit=10)
    assert len(items) == 1
    assert items[0].url == "https://x.com/i/web/status/1900000000000000001"
    assert items[0].metric == 210
    assert items[0].source_metadata["origin"] == "x_api"


async def test_register_source_extends_registry_and_catalog():
    class MySource(p.TrendingSource):
        name = "my_custom_source"
        label = "My Custom"

        async def fetch(self, *, limit: int):
            return [p.TopicDraft(title="自定义来源条目", url="https://example.com/custom")]

    try:
        assert p.register_source(MySource) is MySource
        assert p.SOURCE_REGISTRY["my_custom_source"] is MySource
        assert isinstance(p.build_source("my_custom_source"), MySource)
        catalog = {item["name"]: item for item in p.source_catalog()}
        assert catalog["my_custom_source"]["label"] == "My Custom"

        class ConflictSource(p.TrendingSource):
            name = "my_custom_source"

            async def fetch(self, *, limit: int):
                return []

        with pytest.raises(ValidationError, match="已注册"):
            p.register_source(ConflictSource)
    finally:
        p.SOURCE_REGISTRY.pop("my_custom_source", None)

    assert "my_custom_source" not in {item["name"] for item in p.source_catalog()}
