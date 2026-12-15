"""发布中心（Prompt 07）：导出格式、平台能力、预览、真实平台发布与脱敏。"""

from __future__ import annotations

import base64
import io
import json
import zipfile
from datetime import date

import httpx
import pytest_asyncio
import respx

IMAGE_KEY = "images/2026/11/test.png"

RICH_MARKDOWN = """## 小标题

这是**加粗**和*斜体*以及 `inline code`，还有[链接](https://example.com/docs)。

![配图](/files/images/2026/11/test.png)

> 引用内容
> 第二行引用

- 列表项一
- 列表项二

1. 有序一
2. 有序二

```python
print("hi")
```

| 名称 | 数值 |
| --- | --- |
| A | 1 |

---

结尾段落。
"""


@pytest_asyncio.fixture()
async def rich_article(app, client: httpx.AsyncClient, png_bytes: bytes):
    """文章：正文含标题/加粗/行内码/链接/本地图片/引用/列表/代码块/表格。"""
    storage = app.state.container.storage
    await storage.save(IMAGE_KEY, png_bytes)
    created = await client.post(
        "/api/v1/articles",
        json={"title": "发布中心测试：完整格式", "content": RICH_MARKDOWN},
    )
    assert created.status_code == 200
    article = created.json()
    return article["id"], f"/files/{IMAGE_KEY}"


async def test_export_all_six_formats_and_records(app, client: httpx.AsyncClient, rich_article, settings):
    aid, _image_url = rich_article
    storage = app.state.container.storage
    expected_names = {
        "markdown": "article.md",
        "zip": "article.zip",
        "html": "article.html",
        "txt": "article.txt",
        "pdf": "article.pdf",
        "docx": "article.docx",
    }
    results: dict[str, dict] = {}
    for fmt, filename in expected_names.items():
        resp = await client.post("/api/v1/publish/export", json={"article_id": aid, "format": fmt})
        assert resp.status_code == 200, f"{fmt}: {resp.text}"
        body = resp.json()
        assert body["status"] == "SUCCESS"
        assert body["format"] == fmt
        assert body["provider"] == "local_markdown"
        assert body["platform"] == fmt
        assert body["location"].startswith(f"exports/{date.today():%Y-%m-%d}/")
        assert body["location"].endswith(filename)
        assert body["url"] == f"/files/{body['location']}"
        assert body["word_count"] > 0
        if fmt == "txt":
            # TXT 为纯文本占位，不复制图片文件
            assert body["images_copied"] == 0
        else:
            assert body["images_copied"] == 1
        assert body["size_bytes"] > 0
        assert body["error_message"] is None
        results[fmt] = body

    base = results["markdown"]["location"].rsplit("/", 1)[0]
    blob = await storage.read(results["markdown"]["location"])
    markdown_text = blob.decode()
    assert "/files/" not in markdown_text
    assert "images/img-000.png" in markdown_text
    assert "## 小标题" in markdown_text
    assert await storage.exists(f"{base}/images/img-000.png")

    # ZIP：Markdown + 图片
    zip_blob = await storage.read(results["zip"]["location"])
    with zipfile.ZipFile(io.BytesIO(zip_blob)) as zf:
        names = set(zf.namelist())
        assert {"article.md", "images/img-000.png"} <= names
        assert "/files/" not in zf.read("article.md").decode()

    # HTML：独立文档，内嵌样式，图片相对路径，代码块/引用/表格/链接保留
    html_text = (await storage.read(results["html"]["location"])).decode()
    assert html_text.startswith("<!DOCTYPE html>")
    assert '<img src="images/img-000.png"' in html_text
    assert "<blockquote" in html_text
    assert "<pre" in html_text and "language-python" in html_text
    assert "<table>" in html_text
    assert '<a href="https://example.com/docs"' in html_text
    assert await storage.exists(f"{base}/images/img-000.png")

    # TXT：保留结构、去掉 Markdown 标记
    txt_text = (await storage.read(results["txt"]["location"])).decode()
    assert "发布中心测试：完整格式" in txt_text
    assert "[图片：配图]" in txt_text
    assert "[代码块 python]" in txt_text
    assert "> 引用内容" in txt_text
    assert "## 小标题" not in txt_text
    assert "/files/" not in txt_text

    # PDF：合法 PDF 头尾，多页光栅化字体无异常
    pdf_blob = await storage.read(results["pdf"]["location"])
    assert pdf_blob.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_blob[-64:]
    assert len(pdf_blob) > 2000

    # DOCX：最小合规 OOXML 包，XML 可解析，关系 ID 唯一，含图片与超链接
    import xml.etree.ElementTree as ET

    docx_blob = await storage.read(results["docx"]["location"])
    with zipfile.ZipFile(io.BytesIO(docx_blob)) as zf:
        names = set(zf.namelist())
        assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml",
                "word/styles.xml", "word/_rels/document.xml.rels"} <= names
        assert any(name.startswith("word/media/") for name in names)
        for xml_name in ("[Content_Types].xml", "_rels/.rels", "word/document.xml",
                         "word/styles.xml", "word/_rels/document.xml.rels"):
            ET.fromstring(zf.read(xml_name))
        document_xml = zf.read("word/document.xml").decode()
        assert "发布中心测试：完整格式" in document_xml
        assert "<w:drawing>" in document_xml
        assert "<w:hyperlink" in document_xml
        rels_xml = zf.read("word/_rels/document.xml.rels").decode()
        root = ET.fromstring(rels_xml)
        rids = [el.attrib["Id"] for el in root]
        assert len(rids) == len(set(rids)), f"关系 ID 重复: {rids}"
        assert 'Target="https://example.com/docs"' in rels_xml
        assert any('Type' in el.attrib and el.attrib["Type"].endswith("/image") for el in root)

    # 导出历史记录 API
    records_resp = await client.get("/api/v1/publish/records", params={"article_id": aid})
    assert records_resp.status_code == 200
    records = records_resp.json()
    assert len(records) == 6
    assert {r["format"] for r in records} == set(expected_names)
    assert all(r["status"] == "SUCCESS" and r["provider"] == "local_markdown" for r in records)
    assert all(r["location"].startswith("exports/") for r in records)

    # 不支持的格式 → 422，不产生记录
    bad = await client.post("/api/v1/publish/export", json={"article_id": aid, "format": "exe"})
    assert bad.status_code == 422
    assert "不支持的导出格式" in bad.json()["message"]
    ghost = await client.post("/api/v1/publish/export", json={"article_id": "ghost", "format": "markdown"})
    assert ghost.status_code == 404


async def test_export_mark_published_and_legacy_compat(client: httpx.AsyncClient, rich_article):
    aid, _ = rich_article
    resp = await client.post(
        "/api/v1/publish/export",
        json={"article_id": aid, "format": "html", "mark_published": True},
    )
    assert resp.status_code == 200
    article = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert article["status"] == "published"

    # 旧 /system/publish 仍是本地 Markdown 导出
    legacy = await client.post(
        "/api/v1/system/publish", json={"article_id": aid, "platform": "wechat"}
    )
    assert legacy.status_code == 200
    body = legacy.json()
    assert body["location"].endswith("article.md")
    assert body["platform"] == "wechat"
    exports = (await client.get("/api/v1/system/exports")).json()
    assert exports[0]["format"] == "markdown"
    assert exports[0]["status"] == "SUCCESS"


async def test_providers_capability_catalog(client: httpx.AsyncClient):
    resp = await client.get("/api/v1/publish/providers")
    assert resp.status_code == 200
    body = resp.json()
    assert [f["key"] for f in body["export_formats"]] == [
        "markdown", "zip", "html", "txt", "pdf", "docx"
    ]
    providers = {p["platform"]: p for p in body["providers"]}
    assert set(providers) == {
        "local_markdown", "wechat", "twitter", "wordpress", "zhihu", "xiaohongshu"
    }
    local = providers["local_markdown"]
    assert local["mode"] == "manual_export_only"
    assert local["can_publish"] is False
    assert local["implementation"] == "manual_export"
    assert local["manual_export_formats"] == ["markdown", "zip", "html", "txt", "pdf", "docx"]
    for name in ("wechat", "twitter", "wordpress"):
        cap = providers[name]
        assert cap["implementation"] == "real_publish"
        assert cap["mode"] == "requires_authorization"
        assert cap["status_label"] == "需要用户授权"
        assert cap["can_publish"] is False
        assert cap["missing"], f"{name} 未配置时应列出缺失凭证"
        assert cap["supports_manual_export"] is True
    assert providers["zhihu"]["mode"] == "unsupported"
    assert providers["zhihu"]["status_label"] == "当前平台 API 不支持"
    assert providers["xiaohongshu"]["mode"] == "unsupported"
    assert all(p["supports_manual_export"] for p in providers.values())


async def test_preview_per_platform_formatting(client: httpx.AsyncClient, rich_article):
    aid, _ = rich_article
    # 微信公众号：内联样式 HTML，非原始 Markdown
    wx = (await client.post("/api/v1/publish/preview", json={
        "article_id": aid, "platform": "wechat",
    })).json()
    assert wx["platform"] == "wechat"
    assert wx["publishable"] is False
    assert wx["capability"]["mode"] == "requires_authorization"
    assert wx["content"].startswith('<section id="mediaflow-wechat-content"')
    assert "## 小标题" not in wx["content"]
    assert "<h2 style=" in wx["content"]
    assert "<strong>加粗</strong>" in wx["content"]
    assert "<pre style=" in wx["content"]
    assert any("本地图片" in w for w in wx["warnings"])
    assert any("外部链接" in w for w in wx["warnings"])

    # WordPress：语义化 HTML class
    wp = (await client.post("/api/v1/publish/preview", json={
        "article_id": aid, "platform": "wordpress",
    })).json()
    assert wp["format"] == "wordpress_html"
    assert '<figure class="wp-block-image">' in wp["content"]
    assert "<blockquote" in wp["content"]
    assert any("媒体库" in w for w in wp["warnings"])

    # Twitter：纯文本 + 加权长度限制（长文超限给 error）
    long_article = await client.post("/api/v1/articles", json={
        "title": "超长推文测试", "content": "这是一段很长的中文内容用来触发加权长度限制。" * 12,
    })
    long_id = long_article.json()["id"]
    tw = (await client.post("/api/v1/publish/preview", json={
        "article_id": long_id, "platform": "twitter",
    })).json()
    assert tw["length_unit"] == "weighted"
    assert "## " not in tw["content"]
    assert "**" not in tw["content"]
    assert tw["char_count"] > 280
    assert tw["errors"], "长文应提示超过 X 280 加权长度限制"
    assert tw["publishable"] is False

    short = await client.post("/api/v1/articles", json={
        "title": "短推", "content": "你好，世界！",
    })
    short_id = short.json()["id"]
    short_tw = (await client.post("/api/v1/publish/preview", json={
        "article_id": short_id, "platform": "twitter",
    })).json()
    assert short_tw["errors"] == []
    assert short_tw["char_count"] <= 280
    assert "短推" in short_tw["content"]

    # 知乎：手动导出文本
    zhihu = (await client.post("/api/v1/publish/preview", json={
        "article_id": aid, "platform": "zhihu",
    })).json()
    assert zhihu["format"] == "manual_text"
    assert zhihu["capability"]["mode"] == "unsupported"
    assert any("仅支持导出后手动发布" in w for w in zhihu["warnings"])

    # 本地导出预览：html / txt / pdf
    local_html = (await client.post("/api/v1/publish/preview", json={
        "article_id": aid, "platform": "local_markdown", "format": "html",
    })).json()
    assert local_html["html"].startswith("<!DOCTYPE html>")
    assert local_html["export_format_label"] == "html"
    local_pdf = (await client.post("/api/v1/publish/preview", json={
        "article_id": aid, "platform": "local_markdown", "format": "pdf",
    })).json()
    assert local_pdf["text"]
    assert any("嵌入文档" in w for w in local_pdf["warnings"])
    local_txt = (await client.post("/api/v1/publish/preview", json={
        "article_id": aid, "format": "txt",
    })).json()
    assert "发布中心测试：完整格式" in local_txt["content"]

    # 异常输入
    assert (await client.post("/api/v1/publish/preview", json={"platform": "wechat"})).status_code == 422
    assert (await client.post("/api/v1/publish/preview", json={
        "article_id": aid, "platform": "tiktok",
    })).status_code == 422
    assert (await client.post("/api/v1/publish/preview", json={
        "article_id": "ghost", "platform": "wechat",
    })).status_code == 404
    assert (await client.post("/api/v1/publish/preview", json={
        "article_id": aid, "format": "exe",
    })).status_code == 422


async def test_requires_auth_and_unsupported_publish_rejected(client: httpx.AsyncClient, rich_article):
    aid, _ = rich_article
    resp = await client.post("/api/v1/publish/platform/wechat", json={"article_id": aid})
    assert resp.status_code == 422
    message = resp.json()["message"]
    assert "需要用户授权配置" in message and "app_id" in message and "app_secret" in message

    zhihu = await client.post("/api/v1/publish/platform/zhihu", json={"article_id": aid})
    assert zhihu.status_code == 422
    assert "当前平台 API 不支持" in zhihu.json()["message"]

    unknown = await client.post("/api/v1/publish/platform/tiktok", json={"article_id": aid})
    assert unknown.status_code == 422
    assert "未知发布平台" in unknown.json()["message"]

    # 失败的授权检查不应写入虚假成功记录
    records = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert records == []


async def test_publish_credentials_masked_in_settings(client: httpx.AsyncClient):
    resp = await client.put("/api/v1/settings/publish", json={
        "wechat": {
            "app_id": "wx-app-123456",
            "app_secret": "wx-secret-SHOULD-NOT-LEAK",
            "author": "测试作者",
        },
        "twitter": {
            "consumer_key": "ck-123456",
            "consumer_secret": "cs-SECRET-VALUE",
            "access_token": "at-SECRET-TOKEN",
            "access_token_secret": "ats-SECRET-TOKEN",
        },
        "wordpress": {
            "base_url": "https://blog.example.com",
            "username": "admin",
            "application_password": "wp-app-password-SECRET",
        },
    })
    assert resp.status_code == 200
    settings_resp = await client.get("/api/v1/settings")
    raw = settings_resp.text
    for secret in (
        "wx-secret-SHOULD-NOT-LEAK", "cs-SECRET-VALUE", "at-SECRET-TOKEN",
        "ats-SECRET-TOKEN", "wp-app-password-SECRET",
    ):
        assert secret not in raw, f"设置接口泄露密钥: {secret}"
    publish_settings = settings_resp.json()["publish"]
    assert "****" in publish_settings["wechat"]["app_secret"]
    assert "****" in publish_settings["twitter"]["consumer_secret"]
    assert "****" in publish_settings["wordpress"]["application_password"]

    # 掩码回写不覆盖真实密钥（保存其他字段时密钥仍可用）
    await client.put("/api/v1/settings/publish", json={
        "wechat": {"app_secret": publish_settings["wechat"]["app_secret"], "author": "新作者"},
    })
    stored = await client.get("/api/v1/settings/publish")
    assert "****" in stored.json()["wechat"]["app_secret"]
    assert stored.json()["wechat"]["author"] == "新作者"


@respx.mock
async def test_wechat_real_publish_mocked_api(app, client: httpx.AsyncClient, rich_article):
    aid, _ = rich_article
    await client.put("/api/v1/settings/publish", json={
        "wechat": {
            "app_id": "wx-app-123456",
            "app_secret": "wx-secret-SECRET-abcdef",
            "author": "测试作者",
            "publish_mode": "publish",
        },
    })
    caps = (await client.get("/api/v1/publish/providers")).json()["providers"]
    wx_cap = next(p for p in caps if p["platform"] == "wechat")
    assert wx_cap["mode"] == "real_publish" and wx_cap["can_publish"] is True

    calls: list[tuple[str, str]] = []

    def token_route(request: httpx.Request) -> httpx.Response:
        calls.append(("token", str(request.url)))
        assert request.url.params["appid"] == "wx-app-123456"
        assert request.url.params["secret"] == "wx-secret-SECRET-abcdef"
        return httpx.Response(200, json={"access_token": "tok-123", "expires_in": 7200})

    def uploadimg_route(request: httpx.Request) -> httpx.Response:
        calls.append(("uploadimg", str(request.url)))
        assert request.url.params["access_token"] == "tok-123"
        assert b"test.png" in request.content
        return httpx.Response(200, json={"url": "https://mmbiz.qpic.cn/uploaded.png"})

    def material_route(request: httpx.Request) -> httpx.Response:
        calls.append(("material", str(request.url)))
        assert request.url.params["type"] == "image"
        return httpx.Response(200, json={"media_id": "thumb-media-1"})

    draft_payloads: list[dict] = []

    def draft_route(request: httpx.Request) -> httpx.Response:
        calls.append(("draft", str(request.url)))
        payload = json.loads(request.content)
        draft_payloads.append(payload)
        return httpx.Response(200, json={"media_id": "draft-media-9"})

    def submit_route(request: httpx.Request) -> httpx.Response:
        calls.append(("submit", str(request.url)))
        assert json.loads(request.content) == {"media_id": "draft-media-9"}
        return httpx.Response(200, json={"errcode": 0, "publish_id": "publish-42"})

    respx.get(host="api.weixin.qq.com", path="/cgi-bin/token").mock(side_effect=token_route)
    respx.post(host="api.weixin.qq.com", path="/cgi-bin/media/uploadimg").mock(side_effect=uploadimg_route)
    respx.post(host="api.weixin.qq.com", path="/cgi-bin/material/add_material").mock(
        side_effect=material_route
    )
    respx.post(host="api.weixin.qq.com", path="/cgi-bin/draft/add").mock(side_effect=draft_route)
    respx.post(host="api.weixin.qq.com", path="/cgi-bin/freepublish/submit").mock(side_effect=submit_route)

    resp = await client.post(
        "/api/v1/publish/platform/wechat",
        json={"article_id": aid, "mark_published": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["provider"] == "wechat"
    assert body["platform"] == "wechat"
    assert body["format"] == "wechat_html"
    assert body["target_url"] == "https://mp.weixin.qq.com/"
    assert body["meta"]["draft_media_id"] == "draft-media-9"
    assert body["meta"]["publish_id"] == "publish-42"
    assert body["meta"]["images_uploaded"] == 1
    assert [name for name, _ in calls] == ["token", "uploadimg", "material", "draft", "submit"]

    article_payload = draft_payloads[0]["articles"][0]
    assert article_payload["title"] == "发布中心测试：完整格式"
    assert article_payload["thumb_media_id"] == "thumb-media-1"
    assert article_payload["author"] == "测试作者"
    assert article_payload["content"].startswith('<section id="mediaflow-wechat-content"')
    assert "https://mmbiz.qpic.cn/uploaded.png" in article_payload["content"]
    assert "/files/" not in article_payload["content"]
    assert "## 小标题" not in article_payload["content"]

    article = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert article["status"] == "published"
    records = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert records[0]["status"] == "SUCCESS"
    assert records[0]["platform"] == "wechat"
    assert records[0]["target_url"] == "https://mp.weixin.qq.com/"
    assert records[0]["error_message"] is None


@respx.mock
async def test_wechat_failure_redacts_secret(app, client: httpx.AsyncClient, rich_article):
    aid, _ = rich_article
    secret = "wx-secret-LEAK-CHECK-987654"
    await client.put("/api/v1/settings/publish", json={
        "wechat": {"app_id": "wx-app-1", "app_secret": secret, "thumb_media_id": "thumb-1"},
    })
    respx.get(host="api.weixin.qq.com", path="/cgi-bin/token").mock(
        return_value=httpx.Response(200, json={
            "errcode": 40125, "errmsg": f"invalid appsecret {secret}",
        })
    )
    resp = await client.post("/api/v1/publish/platform/wechat", json={"article_id": aid})
    assert resp.status_code == 502
    assert secret not in resp.text
    assert "***" in resp.json()["message"]
    records = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert records[0]["status"] == "FAILED"
    assert records[0]["error_message"] and secret not in records[0]["error_message"]


@respx.mock
async def test_twitter_real_publish_and_error_redaction(app, client: httpx.AsyncClient):
    short = await client.post("/api/v1/articles", json={
        "title": "X 发布测试", "content": "这是一条**测试**推文，含 `code` 与 [链接](https://example.com/a)。",
    })
    aid = short.json()["id"]
    token_secret = "ats-secret-DO-NOT-ECHO"
    await client.put("/api/v1/settings/publish", json={
        "twitter": {
            "consumer_key": "ck-123456",
            "consumer_secret": "cs-secret-123456",
            "access_token": "at-123456",
            "access_token_secret": token_secret,
        },
    })

    captured: dict = {}

    def tweets_route(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("authorization", "")
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={"data": {"id": "1799999999", "text": "ok"}})

    respx.post("https://api.twitter.com/2/tweets").mock(side_effect=tweets_route)
    resp = await client.post("/api/v1/publish/platform/twitter", json={"article_id": aid})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["provider"] == "twitter"
    assert body["format"] == "plain_text"
    assert body["target_url"] == "https://x.com/i/web/status/1799999999"
    assert body["meta"]["tweet_id"] == "1799999999"
    assert body["meta"]["weighted_length"] <= 280
    assert captured["auth"].startswith("OAuth ")
    for key in ("oauth_consumer_key", "oauth_signature", "oauth_nonce", "oauth_timestamp"):
        assert key in captured["auth"]
    text = captured["body"]["text"]
    assert "**" not in text and "`" not in text and "##" not in text
    assert "X 发布测试" in text and "链接（https://example.com/a）" in text

    # 平台错误响应里若回显密钥，必须被脱敏
    async def fail_route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"Unauthorized token={token_secret}")

    respx.post("https://api.twitter.com/2/tweets").mock(side_effect=fail_route)
    failed = await client.post("/api/v1/publish/platform/twitter", json={"article_id": aid})
    assert failed.status_code == 502
    assert token_secret not in failed.text
    records = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert records[0]["status"] == "FAILED"
    assert token_secret not in (records[0]["error_message"] or "")


@respx.mock
async def test_wordpress_real_publish_mocked_api(app, client: httpx.AsyncClient, rich_article):
    aid, _ = rich_article
    await client.put("/api/v1/settings/publish", json={
        "wordpress": {
            "base_url": "https://blog.example.com",
            "username": "editor",
            "application_password": "wp-app-pass-SECRET-1",
            "default_status": "draft",
        },
    })
    expected_auth = "Basic " + base64.b64encode(b"editor:wp-app-pass-SECRET-1").decode()
    captured: dict = {}

    def media_route(request: httpx.Request) -> httpx.Response:
        captured["media_auth"] = request.headers.get("authorization")
        captured["media_type"] = request.headers.get("content-type", "")
        assert b"filename=\"test.png\"" in request.content
        return httpx.Response(201, json={"id": 77, "source_url": "https://blog.example.com/wp-content/uploads/test.png"})

    def post_route(request: httpx.Request) -> httpx.Response:
        captured["post_auth"] = request.headers.get("authorization")
        captured["post"] = json.loads(request.content)
        return httpx.Response(201, json={
            "id": 123, "link": "https://blog.example.com/2026/12/post-123/",
        })

    respx.post("https://blog.example.com/wp-json/wp/v2/media").mock(side_effect=media_route)
    respx.post("https://blog.example.com/wp-json/wp/v2/posts").mock(side_effect=post_route)

    resp = await client.post("/api/v1/publish/platform/wordpress", json={"article_id": aid})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["provider"] == "wordpress"
    assert body["format"] == "wordpress_html"
    assert body["target_url"] == "https://blog.example.com/2026/12/post-123/"
    assert body["meta"]["post_id"] == "123"
    assert body["meta"]["status"] == "draft"
    assert body["meta"]["images_uploaded"] == 1
    assert captured["media_auth"] == expected_auth
    assert captured["post_auth"] == expected_auth
    sent = captured["post"]
    assert sent["title"] == "发布中心测试：完整格式"
    assert sent["status"] == "draft"
    assert "https://blog.example.com/wp-content/uploads/test.png" in sent["content"]
    assert "/files/" not in sent["content"]
    assert '<figure class="wp-block-image">' in sent["content"]

    # 平台 500 且回显密码 → 消息脱敏
    respx.post("https://blog.example.com/wp-json/wp/v2/posts").mock(
        return_value=httpx.Response(500, text="Server error wp-app-pass-SECRET-1")
    )
    failed = await client.post("/api/v1/publish/platform/wordpress", json={"article_id": aid})
    assert failed.status_code == 502
    assert "wp-app-pass-SECRET-1" not in failed.text
    records = (await client.get("/api/v1/publish/records", params={"article_id": aid})).json()
    assert records[0]["status"] == "FAILED"
    assert "wp-app-pass-SECRET-1" not in (records[0]["error_message"] or "")


def test_migration_0008_adds_publish_columns(tmp_path):
    import sqlite3

    from mediaflow.db.engine import run_migrations

    db = tmp_path / "publish.db"
    run_migrations(db)
    con = sqlite3.connect(db)
    columns = {row[1] for row in con.execute("PRAGMA table_info(export_records)")}
    indexes = {row[1] for row in con.execute("PRAGMA index_list(export_records)")}
    con.close()
    assert {"format", "status", "target_url", "error_message"} <= columns
    assert "ix_export_records_status" in indexes


async def test_export_records_columns_persisted(app):
    from sqlalchemy import select

    from mediaflow.models.article import ExportRecord

    async with app.state.container.session_factory() as session:
        row = ExportRecord(
            article_id=None, version_no=2, title="持久化检查", provider="wechat",
            platform="wechat", format="wechat_html", status="FAILED", location="",
            url="", target_url="", error_message="授权失败",
            images_copied=0, word_count=10,
        )
        session.add(row)
        await session.commit()
        loaded = (await session.execute(
            select(ExportRecord).where(ExportRecord.id == row.id)
        )).scalar_one()
        assert loaded.format == "wechat_html"
        assert loaded.status == "FAILED"
        assert loaded.error_message == "授权失败"
        assert loaded.target_url == ""
