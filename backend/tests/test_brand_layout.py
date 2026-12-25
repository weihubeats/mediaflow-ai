"""公众号专属品牌版式：编号标题、作者名片栏、品牌分隔线与结尾关注卡。"""

from __future__ import annotations

import pytest

from mediaflow.publishers.formatting import (
    render_preview_document,
    render_standalone_html,
    render_wechat_html,
)
from mediaflow.publishers.themes import (
    THEMES,
    custom_theme_from_tokens,
    theme_from_snapshot,
    theme_snapshot,
)

BRAND_MD = """\
> 大家好，这里是**小奏技术**，觉得文章不错可以点个赞和关注

## 截图之后还要切三个工具：MSnip 想收拢的 Mac 截图工作流

你刚截完一张报错图，想画个红框。

### 一句话定位

项目方声称这是约 3 MB 的原生工具。

## 它是不是你的候选

如果你每天在截图和标注之间切换，值得试试。
"""


def test_brand_theme_is_builtin_and_opt_in():
    assert THEMES["brand"].brand_layout is True
    assert THEMES["brand"].brand_label == "小奏技术"
    assert all(not t.brand_layout for key, t in THEMES.items() if key != "brand")


def test_wechat_brand_html_adds_signature_layout_without_altering_text():
    html = render_wechat_html(BRAND_MD, theme="brand")
    for marker in (
        'data-mf-brand="author"',
        'data-mf-brand="divider"',
        'data-mf-brand="section"',
        'data-mf-brand="ending"',
        ">01</span>",
        ">02</span>",
        ">奏</span>",
        "小奏技术",
    ):
        assert marker in html
    # 原文事实与句子完整保留
    assert "约 3 MB 的原生工具" in html
    assert "截图之后还要切三个工具" in html
    # 章节顺序与编号一致
    assert html.find(">01</span>") < html.find(">02</span>")
    # 作者栏在首章之前，结尾卡在正文之后
    assert html.find('data-mf-brand="author"') < html.find('data-mf-brand="section"')
    assert html.find('data-mf-brand="ending"') > html.find("值得试试")


def test_default_theme_output_has_no_brand_decorations():
    html = render_wechat_html(BRAND_MD, theme="default")
    assert "data-mf-brand" not in html
    assert "◆ ◆ ◆" not in html


def test_preview_documents_carry_brand_styling():
    preview_html = render_wechat_html(BRAND_MD, theme="brand")
    doc = render_preview_document("测试标题", "wechat", preview_html, theme="brand")
    assert ".mf-title::after" in doc
    assert 'data-mf-brand="section"' in doc
    standalone = render_standalone_html("测试标题", BRAND_MD, theme="brand")
    assert 'data-mf-brand="author"' in standalone
    assert 'data-mf-brand="ending"' in standalone


def test_brand_snapshot_preserves_layout_and_custom_duplicate_inherits():
    snapshot = theme_snapshot(THEMES["brand"])
    assert snapshot["brand_layout"] is True
    assert snapshot["brand_label"] == "小奏技术"
    restored = theme_from_snapshot(snapshot)
    assert restored is not None
    assert restored.brand_layout is True
    assert restored.brand_label == "小奏技术"

    duplicate = custom_theme_from_tokens(
        "brand-copy", {}, base_theme="brand", label="我的公众号"
    )
    assert duplicate.brand_layout is True
    assert duplicate.brand_label == "小奏技术"
    assert 'data-mf-brand="section"' in render_wechat_html(BRAND_MD, theme=duplicate)


@pytest.mark.asyncio
async def test_render_preview_api_exposes_brand_html_and_snapshot(client):
    resp = await client.post(
        "/api/v1/render/preview",
        json={
            "markdown": BRAND_MD,
            "title": "测试标题",
            "platform": "wechat",
            "theme": "brand",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["theme"] == "brand"
    assert data["theme_snapshot"]["brand_layout"] is True
    assert 'data-mf-brand="section"' in data["platform_html"]
    assert 'data-mf-brand="ending"' in data["preview_html"]
