"""BlogProvider 降级链 / GenericWebProvider / 手动降级。"""

from __future__ import annotations

import httpx
import respx

from mediaflow.sources.blog.provider import BlogProvider, GenericWebProvider, ReaderConfig, WaybackConfig

ARTICLE_HTML = """
<html><head><title>测试文章标题</title>
<meta property="og:title" content="测试文章标题">
<meta property="og:description" content="这是描述">
<meta name="author" content="张三">
<meta property="article:published_time" content="2026-11-01T08:00:00Z">
</head><body>
<nav>导航</nav>
<article>
<h1>测试文章标题</h1>
<p>这是正文第一段，包含足够长的内容用于提取器识别。</p>
<p>第二段讨论性能优化的实践经验与踩坑记录，内容足够丰富以通过正文判定阈值。</p>
<pre><code>print("hello")</code></pre>
<img src="/images/chart.png">
<img src="https://cdn.example.com/hero.png">
</article>
<footer>版权所有</footer>
</body></html>
"""


def _reader_cfg(enabled=False, base_url="https://reader.example.com"):
    return ReaderConfig(enabled=enabled, base_url=base_url)


def _wayback_cfg(enabled=False):
    return WaybackConfig(enabled=enabled)


async def test_direct_fetch_with_trafilatura():
    with respx.mock:
        respx.get("https://blog.example.com/post-1").mock(
            return_value=httpx.Response(200, content=ARTICLE_HTML.encode())
        )
        provider = BlogProvider(reader=_reader_cfg(), wayback=_wayback_cfg())
        doc = await provider.fetch("https://blog.example.com/post-1")

    assert doc.fetch_status == "fetched"
    assert doc.metadata["method"] == "direct"
    assert doc.title == "测试文章标题"
    assert doc.author == "张三"
    assert doc.metadata["published_at"] == "2026-11-01T08:00:00Z"
    assert "性能优化" in doc.content
    assert any("chart.png" in i.url for i in doc.images)
    assert any("hero.png" in i.url for i in doc.images)


async def test_bs4_fallback_when_trafilatura_fails():
    # trafilatura 不认得的页面结构 → bs4 兜底仍能拿到正文
    weird_html = "<html><body><main><p>极简正文内容，用于兜底提取路径验证，长度足够通过阈值判定。</p></main></body></html>"
    with respx.mock:
        respx.get("https://weird.example.com/x").mock(
            return_value=httpx.Response(200, content=weird_html.encode())
        )
        provider = BlogProvider(reader=_reader_cfg(), wayback=_wayback_cfg())
        doc = await provider.fetch("https://weird.example.com/x")
    assert doc.fetch_status == "fetched"
    assert "极简正文内容" in doc.content
    assert doc.metadata["method"] in ("direct", "direct_bs4")


async def test_reader_fallback():
    with respx.mock:
        respx.get("https://blocked.example.com/post").mock(
            return_value=httpx.Response(403, content=b"forbidden")
        )
        respx.get("https://reader.example.com/https://blocked.example.com/post").mock(
            return_value=httpx.Response(200, content="# 抓取到的标题\n\n这是 Reader 返回的 markdown 正文。".encode())
        )
        provider = BlogProvider(reader=ReaderConfig(enabled=True, base_url="https://reader.example.com"), wayback=_wayback_cfg())
        doc = await provider.fetch("https://blocked.example.com/post")

    assert doc.fetch_status == "fetched"
    assert doc.metadata["method"] == "reader"
    assert "Reader 返回的 markdown" in doc.content


async def test_wayback_fallback():
    snapshot_html = "<html><body><article><p>存档中的正文内容，长度足够通过提取阈值判定要求。</p></article></body></html>"
    with respx.mock:
        respx.get("https://gone.example.com/post").mock(
            return_value=httpx.Response(404, content=b"gone")
        )
        respx.get("https://reader.example.com/https://gone.example.com/post").mock(
            return_value=httpx.Response(500)
        )
        respx.get("https://archive.org/wayback/available?url=https%3A%2F%2Fgone.example.com%2Fpost").mock(
            return_value=httpx.Response(200, json={
                "archived_snapshots": {"closest": {"available": True, "url": "https://web.archive.org/web/2026/x"}}
            })
        )
        respx.get("https://web.archive.org/web/2026/x").mock(
            return_value=httpx.Response(200, content=snapshot_html.encode())
        )
        provider = BlogProvider(
            reader=ReaderConfig(enabled=True, base_url="https://reader.example.com"),
            wayback=WaybackConfig(enabled=True),
        )
        doc = await provider.fetch("https://gone.example.com/post")

    assert doc.fetch_status == "fetched"
    assert doc.metadata["method"] == "wayback"
    assert "存档中的正文" in doc.content


async def test_all_fail_lands_on_manual_required():
    with respx.mock:
        respx.get("https://fail.example.com/a").mock(return_value=httpx.Response(500))
        respx.get("https://reader.example.com/https://fail.example.com/a").mock(return_value=httpx.Response(500))
        respx.get("https://archive.org/wayback/available?url=https%3A%2F%2Ffail.example.com%2Fa").mock(
            return_value=httpx.Response(200, json={"archived_snapshots": {}})
        )
        provider = BlogProvider(
            reader=ReaderConfig(enabled=True, base_url="https://reader.example.com"),
            wayback=WaybackConfig(enabled=True),
        )
        doc = await provider.fetch("https://fail.example.com/a")

    assert doc.fetch_status == "manual_required"
    assert doc.metadata["attempts"], "失败原因应记录"


async def test_manual_text_override():
    provider = BlogProvider()
    doc = await provider.fetch(
        "https://blog.example.com/manual", manual_text="# 手动粘贴\n\n这是用户粘贴的正文。"
    )
    assert doc.fetch_status == "fetched"
    assert doc.title == "手动粘贴"
    assert "用户粘贴的正文" in doc.content


async def test_generic_web_provider_type():
    with respx.mock:
        respx.get("https://any.example.com/page").mock(
            return_value=httpx.Response(200, content=ARTICLE_HTML.encode())
        )
        provider = GenericWebProvider()
        doc = await provider.fetch("https://any.example.com/page")
    assert doc.source_type == "web"
    assert doc.metadata["target_kind"] == "webpage"


async def test_inspect_returns_meta():
    with respx.mock:
        respx.get("https://blog.example.com/post-1").mock(
            return_value=httpx.Response(200, content=ARTICLE_HTML.encode())
        )
        provider = BlogProvider()
        info = await provider.inspect("https://blog.example.com/post-1")
    assert info["source_type"] == "blog"
    assert info["title"] == "测试文章标题"
    assert info["http_status"] == 200
