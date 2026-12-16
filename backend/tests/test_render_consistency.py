"""统一渲染链路（Prompt 04：编辑器预览与平台最终排版一致性）。

覆盖统一 Markdown 样本（标题/引用/代码/表格/图片/列表/特殊块）：
- 编辑器预览（/render/preview）与发布中心预览（/publish/preview）来自同一 ArticleRenderer；
- 主题切换只改样式不改正文（纯文本 / Markdown 原文稳定，去标签后的正文文本一致）；
- 平台不支持的样式明确降级（degradations + capabilities），不伪装支持；
- 作者品牌默认主题与图片资源映射正确生效。
"""

from __future__ import annotations

import html as html_lib
import re

UNIFIED_MARKDOWN = """## 二级标题

正文包含**加粗重点**、*斜体*、~~删除线~~、`inline code` 与[参考链接](https://example.com/docs)。

> 引用段落里的**重点**内容
> 引用第二行

```python
def hello(name: str) -> str:
    return f"hi {name}"
```

| 模块 | 结果 |
| --- | --- |
| 渲染器 | 统一 |
| 主题 | 可切换 |

- 无序项一
- 无序项二

1. 有序项一
2. 有序项二

![配图](/files/images/2026/11/demo.png)

---

收尾段落，用于检查特殊块与段落间距。
"""

IMAGE_MAP = {"/files/images/2026/11/demo.png": "https://cdn.example.com/demo.png"}


def strip_tags(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", value or "")
    return re.sub(r"\s+", "", html_lib.unescape(text))


async def _render(client, **payload) -> dict:
    resp = await client.post("/api/v1/render/preview", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_render_catalog_lists_themes_and_platform_capabilities(client):
    resp = await client.get("/api/v1/render/catalog")
    assert resp.status_code == 200
    body = resp.json()
    assert body["default_theme"] == "default"
    theme_keys = [item["key"] for item in body["themes"]]
    assert theme_keys == ["default", "clean", "serif", "magazine", "minimal"]

    platforms = {item["platform"]: item for item in body["platforms"]}
    assert {"generic", "wechat", "zhihu", "wordpress", "x"} <= set(platforms)
    assert platforms["generic"]["html_mode"] == "document"
    assert platforms["wechat"]["html_mode"] == "inline_html"
    assert platforms["zhihu"]["html_mode"] == "inline_html"
    assert platforms["wordpress"]["html_mode"] == "semantic_html"
    assert platforms["x"]["html_mode"] == "plain_text"
    # 平台不支持的能力必须显式声明为 False 并给出降级说明
    assert platforms["x"]["supports"]["headings"] is False
    assert platforms["x"]["supports"]["inline_styles"] is False
    assert platforms["wechat"]["degradations"]
    assert "公众号" in platforms["wechat"]["degradations"][0]


async def test_unified_markdown_sample_outputs_wechat_html_preview_and_plain_text(client):
    data = await _render(
        client,
        markdown=UNIFIED_MARKDOWN,
        title="统一排版样本",
        platform="wechat",
        theme="default",
        image_map=IMAGE_MAP,
    )
    # 输出契约：预览 HTML / 平台 HTML / 纯文本 / Markdown
    for key in ("preview_html", "platform_html", "text", "markdown"):
        assert key in data
    assert data["platform"] == "wechat"
    assert data["theme"] == "default"
    assert data["markdown"] == UNIFIED_MARKDOWN

    platform_html = data["platform_html"]
    assert platform_html.startswith('<section id="mediaflow-wechat-content"')
    assert "<h2 style=" in platform_html and "二级标题" in platform_html
    assert "<strong>加粗重点</strong>" in platform_html
    assert "<del>删除线</del>" in platform_html
    assert "<code" in platform_html and "inline code" in platform_html
    assert '<a href="https://example.com/docs"' in platform_html
    assert "<blockquote style=" in platform_html
    assert "<pre style=" in platform_html
    assert "def hello(name: str) -&gt; str:" in platform_html
    assert "<table style=" in platform_html and "<th style=" in platform_html
    assert "<ul style=" in platform_html and "<ol style=" in platform_html
    assert "<hr style=" in platform_html
    # 图片资源映射生效
    assert 'src="https://cdn.example.com/demo.png"' in platform_html
    assert data["images"][0]["src"] == "https://cdn.example.com/demo.png"

    # 预览 HTML 文档直接内嵌同一份平台 HTML（不二次解释 Markdown）
    assert data["preview_html"].startswith("<!DOCTYPE html>")
    assert platform_html in data["preview_html"]
    assert "mf-theme-default" in data["preview_html"]

    # 纯文本降级：保留结构文字，去掉 Markdown 标记
    text = data["text"]
    assert "统一排版样本" in text
    assert "二级标题" in text
    assert "加粗重点" in text
    assert "**" not in text and "##" not in text and "```" not in text
    assert "[图片：配图]" in text
    assert "模块 | 结果" in text
    assert "1. 有序项一" in text


async def test_theme_switch_only_changes_styles_not_content(client):
    results = []
    for theme in ("default", "clean", "serif", "magazine", "minimal"):
        data = await _render(
            client,
            markdown=UNIFIED_MARKDOWN,
            title="主题一致性",
            platform="wechat",
            theme=theme,
            image_map=IMAGE_MAP,
        )
        assert data["theme"] == theme
        results.append(data)

    texts = {item["text"] for item in results}
    markdowns = {item["markdown"] for item in results}
    assert len(texts) == 1, "切换主题不得改变纯文本正文"
    assert markdowns == {UNIFIED_MARKDOWN}, "切换主题不得改写 Markdown 原文"

    normalized_bodies = {
        strip_tags(item["platform_html"]) for item in results
    }
    assert len(normalized_bodies) == 1, "切换主题后平台 HTML 的可见正文必须完全一致"

    # 样式确实按主题变化（不是假装切换）
    htmls = {item["platform_html"] for item in results}
    assert len(htmls) == len(results)
    assert "Songti SC" in results[2]["platform_html"]  # serif
    assert "border-bottom:1px solid #334155" in results[1]["platform_html"]  # clean
    # 每个主题的预览文档都内嵌自己的平台 HTML
    for item in results:
        assert item["platform_html"] in item["preview_html"]


async def test_platform_degradations_do_not_pretend_support(client):
    # X / Twitter：纯文本降级，不输出富文本 HTML
    x = await _render(client, markdown=UNIFIED_MARKDOWN, title="X 降级", platform="twitter")
    assert x["platform"] == "x"
    assert x["capabilities"]["html_mode"] == "plain_text"
    assert x["platform_html"] == ""
    assert x["markdown"] == UNIFIED_MARKDOWN
    assert "##" not in x["text"] and "**" not in x["text"]
    assert "X 降级" in x["text"]
    assert any("降级" in item for item in x["degradations"])

    # 小红书：纯文本
    xhs = await _render(client, markdown=UNIFIED_MARKDOWN, title="小红书", platform="xiaohongshu")
    assert xhs["capabilities"]["html_mode"] == "plain_text"
    assert xhs["platform_html"] == ""
    assert "##" not in xhs["text"]

    # 知乎：内联样式 HTML
    zhihu = await _render(client, markdown=UNIFIED_MARKDOWN, title="知乎", platform="zhihu")
    assert zhihu["platform_html"].startswith('<section id="mediaflow-zhihu-content"')
    assert "<h2 style=" in zhihu["platform_html"]
    assert any("字体" in item for item in zhihu["degradations"])

    # WordPress：语义化 class，不伪装成内联样式
    wp = await _render(
        client, markdown=UNIFIED_MARKDOWN, title="WordPress", platform="wordpress", theme="clean"
    )
    assert wp["platform_html"].startswith('<div class="mf-wp mf-theme-clean">')
    assert '<h2 class="h2">' in wp["platform_html"]
    assert "<figure" not in wp["platform_html"] or 'class="wp-block-image"' in wp["platform_html"]
    assert any("语义化" in item for item in wp["degradations"])

    # 通用：完整独立文档
    generic = await _render(client, markdown=UNIFIED_MARKDOWN, title="通用", platform="generic")
    assert generic["platform_html"].startswith("<!DOCTYPE html>")
    assert generic["preview_html"] == generic["platform_html"]
    assert generic["capabilities"]["html_mode"] == "document"


async def test_author_brand_default_theme_and_invalid_inputs(client):
    # 显式主题优先级最高；未传主题时回退到设置里的作者品牌默认主题
    updated = await client.put("/api/v1/branding", json={"default_theme": "serif"})
    assert updated.status_code == 200, updated.text

    from_settings = await _render(client, markdown=UNIFIED_MARKDOWN, title="品牌默认", platform="wechat")
    assert from_settings["theme"] == "serif"
    assert from_settings["theme_source"] == "settings"
    assert from_settings["author_brand"]["default_theme"] == "serif"

    from_request = await _render(
        client,
        markdown=UNIFIED_MARKDOWN,
        title="请求覆盖",
        platform="wechat",
        author_brand={"default_theme": "clean", "author_name": "阿伟"},
    )
    assert from_request["theme"] == "clean"
    assert from_request["theme_source"] == "author_brand"
    assert from_request["author_brand"]["author_name"] == "阿伟"

    explicit = await _render(
        client,
        markdown=UNIFIED_MARKDOWN,
        title="显式优先",
        platform="wechat",
        theme="minimal",
        author_brand={"default_theme": "clean"},
    )
    assert explicit["theme"] == "minimal"
    assert explicit["theme_source"] == "explicit"

    bad_theme = await client.post(
        "/api/v1/render/preview",
        json={"markdown": "x", "platform": "wechat", "theme": "neon"},
    )
    assert bad_theme.status_code == 422
    bad_platform = await client.post(
        "/api/v1/render/preview", json={"markdown": "x", "platform": "tiktok"}
    )
    assert bad_platform.status_code == 422
    bad_brand = await client.post(
        "/api/v1/render/preview",
        json={"markdown": "x", "platform": "wechat", "author_brand": "oops"},
    )
    assert bad_brand.status_code == 422


async def test_editor_preview_and_publish_center_use_same_renderer(client):
    created = await client.post(
        "/api/v1/articles",
        json={"title": "统一渲染验收文章", "content": UNIFIED_MARKDOWN},
    )
    assert created.status_code == 200, created.text
    article_id = created.json()["id"]
    await client.put("/api/v1/branding", json={"default_theme": "magazine"})

    # 编辑器预览：/render/preview；发布中心预览：/publish/preview（同一正文、同一主题、无图片映射）
    for platform, theme in (
        ("wechat", "clean"),
        ("wechat", None),
        ("zhihu", "serif"),
        ("wordpress", "clean"),
        ("wechat", "default"),
    ):
        render_body = {
            "markdown": UNIFIED_MARKDOWN,
            "title": "统一渲染验收文章",
            "platform": platform,
        }
        if theme is not None:
            render_body["theme"] = theme
        publish_body = {
            "article_id": article_id,
            "platform": platform,
            "options": {"theme": theme} if theme else {},
        }
        render_resp = await client.post("/api/v1/render/preview", json=render_body)
        assert render_resp.status_code == 200, render_resp.text
        rendered = render_resp.json()
        published_resp = await client.post("/api/v1/publish/preview", json=publish_body)
        assert published_resp.status_code == 200, published_resp.text
        published = published_resp.json()

        assert published["theme"] == rendered["theme"]
        assert published["html"] == rendered["platform_html"]
        assert published["preview_html"] == rendered["preview_html"]
        assert published["text"] == rendered["text"]
        assert published["degradations"] == rendered["degradations"]
        assert published["capabilities"] == rendered["capabilities"]
        if theme is None:
            # 未指定主题时两边都解析到作者品牌默认主题 magazine
            assert published["theme"] == "magazine"

    # 发布预览携带文章版本/更新时间，供前端在复制 HTML 前确认预览对应当前正文
    latest = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert published["article_id"] == article_id
    assert published["article_version_no"] == latest["current_version_no"]
    assert published["article_updated_at"] == latest["updated_at"]

    # 编辑器实时预览支持未保存正文与图片资源映射（不改写 Markdown 原文）
    mapped = await _render(
        client,
        markdown=UNIFIED_MARKDOWN,
        title="统一渲染验收文章",
        platform="wechat",
        image_map=IMAGE_MAP,
    )
    assert mapped["markdown"] == UNIFIED_MARKDOWN
    assert 'src="https://cdn.example.com/demo.png"' in mapped["platform_html"]
    assert "https://cdn.example.com/demo.png" in mapped["preview_html"]
