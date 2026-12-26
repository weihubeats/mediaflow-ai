"""指令直达出稿：解析、时效核验、风格锚定与端到端编排。"""

from __future__ import annotations

import asyncio

import pytest

from mediaflow.briefs.freshness import detect_freshness_conflicts
from mediaflow.briefs.parser import parse_brief
from mediaflow.briefs.service import _render_style_anchor

RAW_INSTRUCTION = (
    '@long-text:"我现在需要发布一篇微信公众号文章，围绕 Anthropic 封锁外部预训练科研" '
    "<long_text_quote>"
    "Anthropic 的 Sam McCandlish 在推特发布文章 We’re expanding our safeguards on the use of Claude "
    "for AI research. https://www.anthropic.com/news/expanding-safeguards-ai-research，"
    "马斯克也在下面评论了 In the past, the blast radius of these safeguards has been way too large. "
    "随后开源社区端出了 MITNC-1.0（No Claude）协议专门针对他 https://github.com/the-shop/mitnc，"
    "参考这篇 https://mp.weixin.qq.com/s/4yKFjzbp_YyMifFcsx9khw，"
    "文章写完并给我几个吸引人的标题，文章需要可以直接复制到公众号发布"
    "</long_text_quote>"
)


def test_parse_brief_splits_materials_and_style_reference():
    parsed = parse_brief(RAW_INSTRUCTION)
    assert parsed.intent.platform == "wechat"
    assert parsed.intent.title_count == 5
    assert parsed.materials[0].kind == "text"
    assert "Sam McCandlish" in parsed.materials[0].label or "马斯克" in parsed.materials[0].label
    urls = [m.url for m in parsed.materials if m.kind == "url"]
    assert "https://www.anthropic.com/news/expanding-safeguards-ai-research" in urls
    assert "https://github.com/the-shop/mitnc" in urls
    assert all("mp.weixin.qq.com" not in u for u in urls)
    assert parsed.style_reference is not None
    assert parsed.style_reference.url == "https://mp.weixin.qq.com/s/4yKFjzbp_YyMifFcsx9khw"
    assert "mitnc" in parsed.materials[-1].context_hint.lower()


def test_parse_brief_free_text_fallback_and_title_count():
    parsed = parse_brief("帮我写 6 个标题，讲讲 MITNC 1.1 与 No Capture 的争议")
    assert len(parsed.materials) == 1
    assert parsed.materials[0].kind == "text"
    assert parsed.intent.title_count == 6
    assert parsed.intent.title_count_explicit is True
    assert parsed.style_reference is None

    implicit = parse_brief("讲讲 MITNC 1.1 与 No Capture 的争议")
    assert implicit.intent.title_count == 5
    assert implicit.intent.title_count_explicit is False

    cn = parse_brief("给四个吸引人的标题，聊聊开源协议")
    assert cn.intent.title_count == 4
    assert cn.intent.title_count_explicit is True


def test_freshness_detects_version_and_naming_evolution():
    warnings = detect_freshness_conflicts(
        "https://github.com/the-shop/mitnc",
        "专门正对他的协议 MITNC-1.0，全称 No Claude",
        "MIT + No Capture License (MITNC-1.1)",
        "MITNC-1.1 replaces the name with a timeless, conduct-based rule",
    )
    assert any("时效核验" in w and "1.1" in w for w in warnings)
    assert any("No Claude" in w and "No Capture" in w for w in warnings)
    assert detect_freshness_conflicts("https://example.com", "", "t", "body") == []


def test_style_anchor_only_carries_structure_and_fact_boundary():
    text = _render_style_anchor(
        {
            "paragraph_habit": "短段落为主",
            "avg_paragraph_chars": 42,
            "sentence_length": "短句",
            "avg_sentence_chars": 22,
            "colloquial_level": "口语化",
            "opinion_expression": "加粗判断",
            "heading_count": 6,
            "emoji_count": 0,
        },
        title="参考范文",
    )
    assert "仅学习结构与节奏" in text
    assert "严禁搬运该范文的事实" in text
    assert "短段落为主" in text


@pytest.mark.asyncio
async def test_brief_parse_and_create_api(client):
    resp = await client.post("/api/v1/briefs/parse", json={"raw_instruction": RAW_INSTRUCTION})
    assert resp.status_code == 200
    assert resp.json()["style_reference"]["url"].startswith("https://mp.weixin.qq.com")

    resp = await client.post(
        "/api/v1/briefs", json={"raw_instruction": RAW_INSTRUCTION, "auto_start": False}
    )
    assert resp.status_code == 200
    brief = resp.json()
    assert brief["status"] == "draft"
    assert brief["parsed"]["intent"]["platform"] == "wechat"

    detail = await client.get(f"/api/v1/briefs/{brief['id']}")
    assert detail.status_code == 200
    assert detail.json()["id"] == brief["id"]


@pytest.mark.asyncio
async def test_brief_end_to_end_compose(client, scripted_provider, monkeypatch):
    from mediaflow.briefs.service import BriefService

    wechat_reference = (
        "# 自己蒸馏全世界，却不让别人研究 AI？\n\n"
        "最近 Anthropic 做了一件挺有争议的事情\n\n"
        "12 月 18 日，Anthropic 联合创始人宣布限制外部研究\n\n"
        "## 先说 Anthropic 到底限制了什么\n\n"
        "消息一出来，AI 圈就炸了\n\n"
        "**同样是用 AI 加速 AI 研发，Anthropic 可以，外部用户却要受到限制**\n\n"
        "## 开源社区直接反击\n\n"
        "这份协议的潜台词其实很简单\n\n"
        "## 参考\n\n"
        "1. 官方公告\n"
    )
    mitnc_readme = (
        "# MIT + No Capture License (MITNC-1.1)\n\n"
        "NC means No Capture. MITNC-1.1 replaces the name with a timeless, conduct-based rule. "
        "Version 1.1 was released on Dec 24, 2026."
    )

    from mediaflow.tasks.handlers.deps import get_services

    async def fake_fetch_source(self, url, *, check_cancel=None):
        if "mp.weixin.qq.com" in url:
            title, body = "自己蒸馏全世界，却不让别人研究 AI？", wechat_reference
        elif "github.com/the-shop/mitnc" in url:
            title, body = "MIT + No Capture License (MITNC-1.1)", mitnc_readme
        else:
            title = "Expanding our safeguards on AI research"
            body = "We’re expanding our safeguards on the use of Claude for AI research."
        return await get_services().source_service.submit_manual(url=url, title=title, content=body)

    monkeypatch.setattr(BriefService, "_fetch_source", fake_fetch_source)

    created = await client.post("/api/v1/briefs", json={"raw_instruction": RAW_INSTRUCTION})
    assert created.status_code == 200
    brief_id = created.json()["id"]

    deadline = asyncio.get_event_loop().time() + 90
    brief = created.json()
    while asyncio.get_event_loop().time() < deadline:
        brief = (await client.get(f"/api/v1/briefs/{brief_id}")).json()
        if brief["status"] in ("succeeded", "failed"):
            break
        await asyncio.sleep(0.15)

    assert brief["status"] == "succeeded", brief.get("error_message")
    result = brief["result"]
    assert result["article_id"]
    assert result["titles"]
    assert result["wechat_html"]
    assert result["copy_guard"]["article_version_no"] is not None
    assert any("时效核验" in w for w in brief["warnings"])
    assert brief["style_reference_id"]
    assert brief["style_features"].get("heading_count", 0) >= 1


@pytest.mark.asyncio
async def test_brief_defaults_api_and_style_anchor_fallback(client, monkeypatch):
    from mediaflow.briefs.service import BriefService
    from mediaflow.tasks.handlers.deps import get_services

    reference = (
        "# 小奏技术参考范文\n\n"
        "先说这件事到底限制了什么\n\n"
        "**关键判断独立成句并加粗**\n\n"
        "## 再看社区怎么回应\n\n"
        "最后留一句收束\n\n"
        "## 参考\n\n"
        "1. 官方公告\n"
    )

    async def fake_fetch_source(self, url, *, check_cancel=None):
        return await get_services().source_service.submit_manual(
            url=url, title="小奏技术参考范文", content=reference
        )

    monkeypatch.setattr(BriefService, "_fetch_source", fake_fetch_source)

    defaults = await client.get("/api/v1/briefs/defaults")
    assert defaults.status_code == 200
    assert defaults.json()["has_style_anchor"] is False
    assert defaults.json()["title_count"] == 5

    saved = await client.put(
        "/api/v1/briefs/defaults",
        json={
            "style_reference_url": "https://mp.weixin.qq.com/s/default-anchor",
            "title_count": 6,
        },
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["has_style_anchor"] is True
    assert body["title_count"] == 6
    assert body["style_reference_id"]
    assert body["style_features"].get("heading_count", 0) >= 1

    # 新指令不含范文链接时也应套用默认锚与默认标题数
    created = await client.post(
        "/api/v1/briefs",
        json={
            "raw_instruction": "围绕 MITNC 1.1 写一篇公众号文章，素材见 https://github.com/the-shop/mitnc",
            "auto_start": False,
        },
    )
    assert created.status_code == 200
    brief_id = created.json()["id"]
    service = BriefService(get_services().session_factory, get_services().task_service)
    await service.start(brief_id)
    brief = await service.get(brief_id)
    assert brief["parsed"]["intent"]["title_count"] == 6
    anchor = await service._resolve_default_anchor()
    assert anchor["features"].get("heading_count", 0) >= 1
    assert anchor["title"] == "小奏技术参考范文"

    cleared = await client.put(
        "/api/v1/briefs/defaults", json={"clear_style_anchor": True, "title_count": 5}
    )
    assert cleared.status_code == 200
    assert cleared.json()["has_style_anchor"] is False
    assert cleared.json()["style_features"] == {}
    assert cleared.json()["title_count"] == 5
