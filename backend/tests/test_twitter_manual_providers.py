"""TwitterProvider 能力阶梯 / ManualTextProvider。"""

from __future__ import annotations

import httpx
import respx

from mediaflow.sources.manual import ManualTextProvider
from mediaflow.sources.twitter.provider import TwitterConfig, TwitterProvider, parse_tweet_id


def test_parse_tweet_id():
    assert parse_tweet_id("https://x.com/user/status/123456") == "123456"
    assert parse_tweet_id("https://twitter.com/user/status/999") == "999"
    assert parse_tweet_id("https://x.com/user") is None


async def test_official_api_used_when_token_configured():
    provider = TwitterProvider(config=TwitterConfig(bearer_token="tok-123"))
    with respx.mock:
        respx.get("https://api.twitter.com/2/tweets/123456").mock(return_value=httpx.Response(200, json={
            "data": {"id": "123456", "text": "Hello from X!", "author_id": "u1",
                     "created_at": "2026-11-20T10:00:00Z",
                     "public_metrics": {"like_count": 42}},
            "includes": {"users": [{"id": "u1", "username": "alice", "name": "Alice"}]},
        }))
        doc = await provider.fetch("https://x.com/alice/status/123456")

    assert doc.fetch_status == "fetched"
    assert doc.metadata["method"] == "official_api"
    assert doc.author == "Alice"
    assert "Hello from X!" in doc.content


async def test_extract_service_fallback():
    provider = TwitterProvider(config=TwitterConfig(extract_base_url="https://fx.example.com"))
    with respx.mock:
        respx.get("https://fx.example.com/status/777").mock(return_value=httpx.Response(200, json={
            "tweet": {
                "text": "推文正文内容",
                "created_at": "2026-11-20",
                "author": {"screen_name": "bob", "name": "Bob"},
                "media": {"photos": [{"url": "https://pbs.example.com/photo.jpg"}]},
                "quote": {"author": {"screen_name": "carol"}, "text": "被引用的推文"},
            }
        }))
        doc = await provider.fetch("https://x.com/bob/status/777")

    assert doc.fetch_status == "fetched"
    assert doc.metadata["method"] == "extract_service"
    assert "推文正文" in doc.content
    assert "被引用的推文" in doc.content
    assert any("photo.jpg" in i.url for i in doc.images)


async def test_no_capability_lands_on_manual_required():
    """无 Token、显式关闭提取服务、公开页拿不到 → MANUAL_REQUIRED（诚实降级）。"""
    provider = TwitterProvider(config=TwitterConfig(extract_base_url=""))
    with respx.mock:
        respx.get("https://x.com/alice/status/1").mock(return_value=httpx.Response(404))
        doc = await provider.fetch("https://x.com/alice/status/1")

    assert doc.fetch_status == "manual_required"
    assert doc.metadata["attempts"], "公开页尝试应记录失败原因"


async def test_manual_paste_for_thread():
    provider = TwitterProvider()
    thread_text = """@alice：第一条推文内容
@alice：第二条（线程续）
@alice：第三条（线程结尾）"""
    doc = await provider.fetch("https://x.com/alice/status/5", manual_text=thread_text)
    assert doc.fetch_status == "fetched"
    assert "第二条" in doc.content
    assert doc.metadata["method"] == "manual"


async def test_inspect_capabilities():
    provider = TwitterProvider(config=TwitterConfig(bearer_token="t"))
    info = await provider.inspect("https://x.com/a/status/9")
    assert info["tweet_id"] == "9"
    assert info["capabilities"]["official_api"] is True
    # 未显式关闭时默认启用公共提取服务（fxtwitter）
    assert info["capabilities"]["extract_service"] is True

    disabled = TwitterProvider(
        config=TwitterConfig(bearer_token="t", extract_base_url="")
    )
    info_disabled = await disabled.inspect("https://x.com/a/status/9")
    assert info_disabled["capabilities"]["extract_service"] is False


async def test_manual_provider():
    provider = ManualTextProvider()
    doc = await provider.fetch("", options={"title": "笔记"}, manual_text="# 笔记\n\n正文内容\n\n![图](https://img.example.com/a.png)")
    assert doc.source_type == "manual"
    assert doc.title == "笔记"
    assert any("a.png" in i.url for i in doc.images)
