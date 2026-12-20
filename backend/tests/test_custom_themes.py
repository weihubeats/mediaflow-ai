"""自定义排版主题（Prompt 04）：安全 Token、管理、作用域、快照与渲染。

覆盖验收红线：
- 内置主题不可修改/删除，只能基于内置创建副本；
- 自定义主题保存、重命名、复制、恢复、删除与默认主题回退；
- 平台专属、文章类型专属、单篇作用域隔离与优先级；
- 非法颜色/字号/行高/字体/CSS 片段被拒绝，不落库；
- 主题只改样式，不改 Markdown 原文/纯文本/可见正文；
- 历史发布/导出记录保存主题快照，主题修改/删除后快照保持不变。
"""

from __future__ import annotations

import html as html_lib
import re

SAMPLE_MD = """## 二级标题

正文包含**加粗**与 `inline code`，用于检查排版。

> 引用段落用于检查引用颜色

```python
print("hello")
```

:::callout type="important"
提示块内容
:::
"""


def strip_tags(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", value or "")
    return re.sub(r"\s+", "", html_lib.unescape(text))


async def _create_theme(client, **overrides) -> dict:
    payload = {
        "label": "我的个人主题",
        "description": "自定义颜色与排版",
        "base_theme": "clean",
        "tokens": {
            "font_family": "serif",
            "body_font_size": "18px",
            "body_line_height": 2.0,
            "paragraph_spacing": "20px",
            "content_width": "760px",
            "page_background": "#f5f7fa",
            "content_background": "#ffffff",
            "text_color": "#123456",
            "muted_color": "#6b7280",
            "heading_color": "#0f172a",
            "accent_color": "#2563eb",
            "link_color": "#1d4ed8",
            "h1_size": "28px",
            "h2_size": "22px",
            "h3_size": "18px",
            "heading_weight": 800,
            "heading_decoration": "underline",
            "quote_background": "#eef2ff",
            "quote_text_color": "#312e81",
            "quote_border_color": "#4f46e5",
            "code_background": "#0f172a",
            "code_text_color": "#e2e8f0",
            "code_border_radius": "10px",
            "callout_background": "#ecfeff",
            "callout_border_color": "#06b6d4",
            "callout_title_color": "#0e7490",
        },
        **overrides,
    }
    resp = await client.post("/api/v1/themes", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_builtin_themes_are_readonly_and_can_be_duplicated(client):
    listing = (await client.get("/api/v1/themes")).json()
    builtin_keys = [item["key"] for item in listing["themes"] if item["builtin"]]
    assert builtin_keys == ["default", "clean", "serif", "magazine", "minimal"]
    assert listing["themes"][0]["tokens"]["body_font_size"] == "16px"

    # 内置主题不可修改、不可删除；恢复内置主题幂等返回原始样式
    resp = await client.put("/api/v1/themes/default", json={"label": "篡改"})
    assert resp.status_code == 422
    assert "内置主题" in resp.json()["message"]
    resp = await client.delete("/api/v1/themes/clean")
    assert resp.status_code == 422
    resp = await client.put("/api/v1/themes/serif", json={"tokens": {"text_color": "#000000"}})
    assert resp.status_code == 422

    restored = await client.post("/api/v1/themes/default/restore")
    assert restored.status_code == 200
    assert restored.json()["builtin_protected"] is True
    assert restored.json()["tokens"]["text_color"] == "#3f3f3f"

    # 基于内置主题创建副本
    copied = await client.post(
        "/api/v1/themes/clean/duplicate", json={"label": "清爽副本"}
    )
    assert copied.status_code == 200, copied.text
    copy_data = copied.json()
    assert copy_data["builtin"] is False
    assert copy_data["key"].startswith("custom_")
    assert copy_data["base_theme"] == "clean"
    assert copy_data["tokens"] == next(
        item["tokens"] for item in listing["themes"] if item["key"] == "clean"
    )
    # 原始内置主题未被覆盖
    clean_after = (await client.get("/api/v1/themes/clean")).json()
    assert clean_after["tokens"]["text_color"] == "#1f2937"


async def test_custom_theme_crud_rename_duplicate_restore_delete(client):
    created = await _create_theme(client)
    key = created["key"]
    assert created["builtin"] is False
    assert created["tokens"]["text_color"] == "#123456"
    assert created["tokens"]["body_font_size"] == "18px"

    # 目录中自定义主题追加在内置之后
    catalog = (await client.get("/api/v1/render/catalog")).json()
    keys = [item["key"] for item in catalog["themes"]]
    assert keys[:5] == ["default", "clean", "serif", "magazine", "minimal"]
    assert key in keys
    option = next(item for item in catalog["themes"] if item["key"] == key)
    assert option["builtin"] is False
    assert option["label"] == "我的个人主题"

    # 更新颜色/排版 + 重命名
    updated = await client.put(
        f"/api/v1/themes/{key}",
        json={"label": "重命名后的主题", "tokens": {"accent_color": "#db2777"}},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["label"] == "重命名后的主题"
    assert body["tokens"]["accent_color"] == "#db2777"
    # 未提交的 token 保留
    assert body["tokens"]["text_color"] == "#123456"

    # 复制自定义主题
    duplicated = await client.post(
        f"/api/v1/themes/{key}/duplicate", json={"label": "第二份主题"}
    )
    assert duplicated.status_code == 200, duplicated.text
    second = duplicated.json()
    assert second["key"] != key
    assert second["label"] == "第二份主题"
    assert second["tokens"]["accent_color"] == "#db2777"

    # 恢复内置样式：重置回 base_theme=clean 的 tokens
    restored = await client.post(f"/api/v1/themes/{key}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["tokens"]["accent_color"] == "#334155"

    # 删除自定义主题
    deleted = await client.delete(f"/api/v1/themes/{key}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] == key
    missing = await client.get(f"/api/v1/themes/{key}")
    assert missing.status_code == 404
    assert key not in [item["key"] for item in (await client.get("/api/v1/themes")).json()["themes"]]


async def test_invalid_theme_tokens_and_names_are_rejected(client):
    bad_cases = [
        {"text_color": "red"},
        {"text_color": "#12"},
        {"text_color": "url(javascript:alert(1))"},
        {"page_background": "expression(alert(1))"},
        {"body_font_size": "16em"},
        {"body_font_size": "100px"},
        {"body_line_height": "5"},
        {"paragraph_spacing": "999px"},
        {"heading_weight": 750},
        {"heading_decoration": "glow"},
        {"h1_size": "18px", "h2_size": "24px", "h3_size": "20px"},
        {"font_family": "url(https://evil.example/a.css)"},
        {"font_family": "Arial; color: red"},
        {"font_family": "expression(alert(1))"},
        {"font_family": "sans-serif, Arial"},
        {"unknown_token": "#123456"},
    ]
    for tokens in bad_cases:
        resp = await client.post(
            "/api/v1/themes",
            json={"label": "非法主题", "base_theme": "default", "tokens": tokens},
        )
        assert resp.status_code == 422, f"应拒绝非法 tokens: {tokens} -> {resp.text}"

    # 名称/说明也不接受 HTML/脚本片段
    for payload in (
        {"label": "<script>alert(1)</script>", "tokens": {}},
        {"label": "  ", "tokens": {}},
        {"label": "正常主题", "description": "<img onerror=alert(1)>", "tokens": {}},
    ):
        resp = await client.post("/api/v1/themes", json=payload)
        assert resp.status_code == 422, payload

    # 非法草稿预览也必须被拒绝
    resp = await client.post(
        "/api/v1/themes/preview",
        json={"markdown": "hello", "tokens": {"text_color": "url(x)"}},
    )
    assert resp.status_code == 422

    # 写一半失败不会落库
    listing = (await client.get("/api/v1/themes")).json()
    assert listing["custom_keys"] == []


async def test_platform_and_article_type_scopes_are_isolated(client):
    theme_a = await _create_theme(client, label="公众号专属")
    theme_b = await _create_theme(
        client,
        label="技术文章专属",
        tokens={"text_color": "#7c3aed", "h1_size": "30px", "h2_size": "24px", "h3_size": "18px"},
    )
    key_a, key_b = theme_a["key"], theme_b["key"]

    # 公众号专属
    resp = await client.post(
        "/api/v1/themes/scope",
        json={"scope": "platform", "target": "wechat", "theme": key_a},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["assignments"]["platform_overrides"]["wechat"] == key_a

    # 文章类型专属（technical）
    resp = await client.post(
        "/api/v1/themes/scope",
        json={"scope": "article_type", "target": "technical", "theme": key_b},
    )
    assert resp.status_code == 200, resp.text

    # 公众号 + technical：文章类型覆盖平台
    data = (
        await client.post(
            "/api/v1/render/preview",
            json={
                "markdown": SAMPLE_MD,
                "title": "作用域",
                "platform": "wechat",
                "article_type": "technical",
            },
        )
    ).json()
    assert data["theme"] == key_b
    assert data["theme_source"] == "scoped"
    assert "#7c3aed" in data["platform_html"]

    # 公众号 + opinion：平台专属主题生效
    data = (
        await client.post(
            "/api/v1/render/preview",
            json={
                "markdown": SAMPLE_MD,
                "title": "作用域",
                "platform": "wechat",
                "article_type": "opinion",
            },
        )
    ).json()
    assert data["theme"] == key_a
    assert "#123456" in data["platform_html"]

    # 其他平台不受公众号专属主题影响
    data = (
        await client.post(
            "/api/v1/render/preview",
            json={"markdown": SAMPLE_MD, "title": "作用域", "platform": "wordpress"},
        )
    ).json()
    assert data["theme"] == "default"
    assert data["theme_source"] in ("default", "settings")

    # 单篇覆盖 > 文章类型
    resp = await client.post(
        "/api/v1/themes/scope",
        json={"scope": "article", "target": "article-123", "theme": theme_a["key"]},
    )
    assert resp.status_code == 200, resp.text
    data = (
        await client.post(
            "/api/v1/render/preview",
            json={
                "markdown": SAMPLE_MD,
                "title": "作用域",
                "platform": "wechat",
                "article_type": "technical",
                "article_id": "article-123",
            },
        )
    ).json()
    assert data["theme"] == key_a

    # 显式主题优先级最高（单篇临时主题）
    data = (
        await client.post(
            "/api/v1/render/preview",
            json={
                "markdown": SAMPLE_MD,
                "title": "作用域",
                "platform": "wechat",
                "article_id": "article-123",
                "theme": key_b,
            },
        )
    ).json()
    assert data["theme"] == key_b
    assert data["theme_source"] == "explicit"

    # 清除平台作用域后回到上层/默认
    cleared = await client.post(
        "/api/v1/themes/scope",
        json={"scope": "platform", "target": "wechat", "theme": ""},
    )
    assert "wechat" not in cleared.json()["assignments"]["platform_overrides"]


async def test_delete_theme_resets_default_and_scopes_to_builtin_fallback(client):
    created = await _create_theme(client, label="即将删除")
    key = created["key"]
    await client.post(f"/api/v1/themes/{key}/default")
    await client.post(
        "/api/v1/themes/scope", json={"scope": "platform", "target": "wechat", "theme": key}
    )
    await client.post(
        "/api/v1/themes/scope",
        json={"scope": "article_type", "target": "technical", "theme": key},
    )
    await client.post(
        "/api/v1/themes/scope",
        json={"scope": "article", "target": "art-1", "theme": key},
    )
    branding = (await client.get("/api/v1/branding")).json()
    assert branding["default_theme"] == key
    assert key in branding["_meta"]["themes"]

    preview = (
        await client.post(
            "/api/v1/render/preview",
            json={"markdown": SAMPLE_MD, "platform": "wechat"},
        )
    ).json()
    assert preview["theme"] == key

    deleted = await client.delete(f"/api/v1/themes/{key}")
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["fallback_theme"] == "default"
    assert "global" in body["reset_scopes"]
    assert body["assignments"]["default_theme"] == "default"
    assert "wechat" not in body["assignments"]["platform_overrides"]
    assert "technical" not in body["assignments"]["article_type_overrides"]
    assert "deep_analysis" not in body["assignments"]["article_type_overrides"]
    assert "art-1" not in body["assignments"]["article_overrides"]

    # 删除后默认回退到内置 default，渲染不报错
    preview = (
        await client.post(
            "/api/v1/render/preview",
            json={"markdown": SAMPLE_MD, "platform": "wechat"},
        )
    ).json()
    assert preview["theme"] == "default"
    branding_after = (await client.get("/api/v1/branding")).json()
    assert branding_after["default_theme"] == "default"


async def test_theme_changes_only_styles_not_markdown_or_plain_text(client):
    created = await _create_theme(client)
    key = created["key"]
    base = (
        await client.post(
            "/api/v1/render/preview",
            json={"markdown": SAMPLE_MD, "title": "正文不变", "platform": "wechat", "theme": "default"},
        )
    ).json()
    themed = (
        await client.post(
            "/api/v1/render/preview",
            json={"markdown": SAMPLE_MD, "title": "正文不变", "platform": "wechat", "theme": key},
        )
    ).json()

    assert themed["markdown"] == SAMPLE_MD == base["markdown"]
    assert themed["text"] == base["text"]
    assert strip_tags(themed["platform_html"]) == strip_tags(base["platform_html"])
    # 预览文档只比较可见正文（<style> 内的主题 CSS 本来就应不同）
    themed_body = themed["preview_html"].split('<div class="mf-canvas">', 1)[1]
    base_body = base["preview_html"].split('<div class="mf-canvas">', 1)[1]
    assert strip_tags(themed_body) == strip_tags(base_body)
    assert themed["theme_snapshot"]["tokens"]["text_color"] == "#123456"

    html = themed["platform_html"]
    # 自定义 token 生效于内联样式
    assert "font-size:18px" in html
    assert "#123456" in html
    assert "border-radius:10px" in html
    # 提示块使用 callout token
    assert "#ecfeff" in html and "#06b6d4" in html
    # 未被主题改写为默认绿色
    assert base["platform_html"] != html
    # 标题装饰切换为下划线
    assert "border-bottom:1px solid #2563eb" in html
    # 不出现原始 CSS/脚本注入
    assert "url(" not in html and "<script" not in html


async def test_historical_theme_snapshot_stays_unchanged_after_theme_edit_and_delete(client):
    created = await _create_theme(client, label="历史主题")
    key = created["key"]
    await client.post(f"/api/v1/themes/{key}/default")

    article = (
        await client.post(
            "/api/v1/articles",
            json={"title": "历史文章", "content": SAMPLE_MD, "article_type": "technical"},
        )
    ).json()
    article_id = article["id"]

    # 发布中心预览同样走自定义主题，并返回主题快照
    pub_preview = await client.post(
        "/api/v1/publish/preview", json={"article_id": article_id, "platform": "wechat"}
    )
    assert pub_preview.status_code == 200, pub_preview.text
    assert pub_preview.json()["theme"] == key
    assert pub_preview.json()["theme_snapshot"]["tokens"]["text_color"] == "#123456"

    exported = await client.post(
        "/api/v1/publish/export", json={"article_id": article_id, "format": "html"}
    )
    assert exported.status_code == 200, exported.text
    record = exported.json()
    original_snapshot = record["theme_snapshot"]
    assert original_snapshot["key"] == key
    assert original_snapshot["tokens"]["text_color"] == "#123456"

    # 修改主题样式并重命名
    await client.put(
        f"/api/v1/themes/{key}",
        json={"label": "改名主题", "tokens": {"text_color": "#000000", "accent_color": "#000000"}},
    )
    # 删除主题
    await client.delete(f"/api/v1/themes/{key}")

    # 历史导出记录的快照保持不变（不被修改/删除反写）
    records = (
        await client.get("/api/v1/system/exports", params={"article_id": article_id})
    ).json()
    historical = next(item for item in records if item["id"] == record["id"])
    assert historical["theme_snapshot"] == original_snapshot
    assert historical["theme_snapshot"]["tokens"]["text_color"] == "#123456"

    # 用历史快照重新渲染，仍然得到当时的样式（不因主题删除回退）
    replayed = (
        await client.post(
            "/api/v1/render/preview",
            json={
                "markdown": SAMPLE_MD,
                "title": "历史文章",
                "platform": "wechat",
                "theme_snapshot": original_snapshot,
            },
        )
    ).json()
    assert replayed["theme"] == key
    assert replayed["theme_source"] == "snapshot"
    assert "#123456" in replayed["platform_html"]
    assert "#000000" not in replayed["platform_html"]

    # 默认主题已回退，新渲染使用内置 default
    fresh = (
        await client.post(
            "/api/v1/render/preview",
            json={"markdown": SAMPLE_MD, "title": "新文章", "platform": "wechat"},
        )
    ).json()
    assert fresh["theme"] == "default"


async def test_draft_preview_renders_unsaved_tokens_without_persisting(client):
    resp = await client.post(
        "/api/v1/themes/preview",
        json={
            "markdown": SAMPLE_MD,
            "title": "草稿",
            "platform": "wechat",
            "base_theme": "default",
            "tokens": {"text_color": "#0ea5e9", "body_font_size": "17px"},
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["theme_source"] == "draft"
    assert "#0ea5e9" in data["platform_html"]
    assert "font-size:17px" in data["platform_html"]
    assert data["theme_snapshot"]["tokens"]["text_color"] == "#0ea5e9"
    assert (await client.get("/api/v1/themes")).json()["custom_keys"] == []
