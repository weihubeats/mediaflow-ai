"""小奏技术品牌视觉规范：Token 驱动的公众号结构化品牌块与预览一致性。"""

from __future__ import annotations

import html as html_lib
import re

import pytest

from mediaflow.publishers.formatting import (
    decorate_brand_blocks,
    parse_markdown,
    render_preview_document,
    render_standalone_html,
    render_wechat_html,
)
from mediaflow.publishers.themes import (
    DEFAULT_THEME_TOKENS,
    THEME_TOKEN_SPEC_MAP,
    THEMES,
    ThemeTokenError,
    builtin_theme_tokens,
    clean_theme_tokens,
    custom_theme_from_tokens,
    theme_from_snapshot,
    theme_snapshot,
)

BRAND_MD = """\
> 大家好，这里是**小奏技术**，觉得文章不错可以点个赞和关注

## 截图之后还要切三个工具：一个很长的标题用来验证手机端自然折行与排版稳定性

你刚截完一张报错图，想画个红框。

### 一句话定位

项目方声称这是约 3 MB 的原生工具。

## 它是不是你的候选

如果你每天在截图和标注之间切换，值得试试。

## 参考来源

- [项目仓库](https://github.com/example/repo)
"""

RICH_MD = """\
## 安装与使用

```bash
pip install example-tool
```

| 参数 | 说明 |
| --- | --- |
| --fast | 快速模式 |

![示例图](https://example.com/shot.png)
"""


def _brand(**overrides: str) -> object:
    base = builtin_theme_tokens("brand")
    base.update(overrides)
    return custom_theme_from_tokens("brand-custom", base, base_theme="brand", label="品牌副本")


def test_brand_theme_visual_spec_is_editorial_and_warm():
    t = THEMES["brand"]
    tokens = builtin_theme_tokens("brand")
    assert t.brand_layout is True
    assert t.brand_label == "小奏技术"
    assert all(not item.brand_layout for key, item in THEMES.items() if key != "brand")
    # 暖橙强调 + 深灰正文 + 近黑标题 + 白色内容区 + 浅中性引用
    assert tokens["accent_color"] == "#d95f2b"
    assert tokens["text_color"] == "#333333"
    assert tokens["heading_color"] == "#14161a"
    assert tokens["content_background"] == "#ffffff"
    assert tokens["quote_background"] == "#f8f7f4"
    assert tokens["muted_color"] == "#6b7280"
    # 默认关闭大卡片、头像栏、编号与菱形分隔
    assert tokens["heading_decoration"] == "plain"
    assert tokens["brand_heading_style"] == "plain"
    assert tokens["brand_author_style"] == "off"
    assert tokens["brand_divider_style"] == "space"
    assert tokens["brand_ending_style"] == "none"
    assert tokens["brand_callout_style"] == "quiet"
    assert tokens["brand_code_style"] == "subtle"


def test_default_theme_and_non_brand_themes_have_no_brand_decorations():
    for key in ("default", "clean", "serif", "magazine", "minimal"):
        html = render_wechat_html(BRAND_MD, theme=key)
        assert "data-mf-brand" not in html
        assert "◆ ◆ ◆" not in html


def test_author_intro_is_config_driven_and_never_matches_body_text():
    # 正文含类似作者开场文字，但 brand 主题默认不开作者开场 -> 不识别为品牌栏
    html = render_wechat_html(BRAND_MD, theme="brand")
    assert 'data-mf-brand="author"' not in html
    assert "大家好，这里是" in html  # 作为普通引用原文保留

    enabled = _brand(brand_author_style="plain", brand_author_text="这里是小奏技术，欢迎交流")
    html = render_wechat_html(BRAND_MD, theme=enabled)
    assert html.count('data-mf-brand="author"') == 1
    assert html.find('data-mf-brand="author"') < html.find('data-mf-brand="section"')
    assert "#eff6ff" not in html
    assert "flex" not in html

    emphasis = _brand(brand_author_style="emphasis", brand_author_text="小奏技术 · 技术分享")
    html = render_wechat_html(BRAND_MD, theme=emphasis)
    assert "border-left:2px solid #d95f2b" in html
    assert "#ffffff" not in html.split('data-mf-brand="author"')[1].split("</section>")[0]

    # 正文已有完全相同文字 -> 不重复插入、不覆盖
    same = _brand(brand_author_style="plain", brand_author_text="你刚截完一张报错图，想画个红框。")
    html = render_wechat_html(BRAND_MD, theme=same)
    assert html.count('data-mf-brand="author"') == 0


def test_section_headings_follow_token_style_without_decoration_overload():
    plain = render_wechat_html(BRAND_MD, theme="brand")
    assert plain.count('data-mf-brand="section"') == 2
    assert plain.count('data-mf-brand="references"') == 1
    assert ">01</span>" not in plain
    assert "#dbeafe" not in plain
    assert "border-bottom:none" in plain

    hairline = render_wechat_html(BRAND_MD, theme=_brand(brand_heading_style="hairline"))
    assert "border-bottom:1px solid #e7e5e1" in hairline
    assert ">01</span>" not in hairline

    accent = render_wechat_html(BRAND_MD, theme=_brand(brand_heading_style="accent_rule"))
    assert "border-bottom:2px solid #d95f2b" in accent

    numbered = render_wechat_html(BRAND_MD, theme=_brand(brand_heading_style="numbered"))
    assert ">01</span>" in numbered and ">02</span>" in numbered
    assert "border-bottom:none" in numbered


def test_dividers_are_restrained_and_diamonds_removed():
    assert "◆" not in render_wechat_html(BRAND_MD, theme="brand")
    assert 'data-mf-brand="divider"' not in render_wechat_html(BRAND_MD, theme="brand")

    hairline = render_wechat_html(
        BRAND_MD, theme=_brand(brand_divider_style="hairline")
    )
    assert hairline.count('data-mf-brand="divider"') == 1
    assert "border-top:1px solid #e7e5e1" in hairline

    mark = render_wechat_html(BRAND_MD, theme=_brand(brand_divider_style="mark"))
    assert mark.count('data-mf-brand="divider"') == 1
    assert "width:24px;height:2px;background:#d95f2b" in mark
    assert "◆" not in mark


@pytest.mark.parametrize("style", ["signature", "follow", "card"])
def test_ending_area_is_opt_in_and_references_stay_last(style: str):
    theme = _brand(brand_ending_style=style)
    html = render_wechat_html(BRAND_MD, theme=theme)
    assert 'data-mf-brand="ending"' in html
    assert 'data-mf-brand="references"' in html
    assert html.find('data-mf-brand="ending"') < html.find('data-mf-brand="references"')
    assert html.rfind("github.com/example/repo") > html.find('data-mf-brand="ending"')
    assert "值得试试" in html  # 原文结尾未被覆盖
    assert "#eff6ff" not in html
    assert "#1d4ed8" not in html

    custom = _brand(brand_ending_style=style, brand_ending_text="个人结尾：欢迎讨论")
    html_custom = render_wechat_html(BRAND_MD, theme=custom)
    assert "个人结尾：欢迎讨论" in html_custom
    assert "觉得文章有用，欢迎点赞、在看与关注" not in html_custom


def test_wechat_inlined_css_is_compatible_and_preview_matches_final():
    theme = _brand(
        brand_author_style="emphasis",
        brand_author_text="小奏技术，专注开发者技术分享",
        brand_divider_style="hairline",
        brand_ending_style="card",
        brand_ending_text="感谢阅读",
    )
    wechat = render_wechat_html(RICH_MD, theme=theme)
    assert '<style' not in wechat
    assert 'class="' not in wechat
    assert "display:flex" not in wechat
    assert "overflow-x:auto" in wechat
    assert "max-width:100%" in wechat
    assert "style=" in wechat
    # 所有品牌样式来自 Token，无旧蓝色残留
    assert "#1d4ed8" not in wechat and "#eff6ff" not in wechat and "#dbeafe" not in wechat

    doc = render_preview_document("标题", "wechat", wechat, theme=theme)
    assert ".mf-title::after" not in doc
    assert f"border-bottom:1px solid {theme.border_color}" in doc
    standalone = render_standalone_html("标题", RICH_MD, theme=theme)
    for marker in ('data-mf-brand="author"', 'data-mf-brand="divider"', 'data-mf-brand="ending"'):
        assert marker in wechat
        assert marker in doc
        assert marker in standalone
    # 预览文档与最终公众号 HTML 包含完全相同的品牌片段
    for marker in ('data-mf-brand="author"', 'data-mf-brand="ending"'):
        snippet = wechat[wechat.find(marker) :].split("</section>", 1)[0] + "</section>"
        assert snippet in doc


def test_structured_brand_blocks_do_not_change_source_text():
    parsed = parse_markdown(BRAND_MD)
    decorated = decorate_brand_blocks(parsed.blocks, theme=THEMES["brand"])
    original_body_texts = [b.text for b in parsed.blocks if b.kind != "heading"]
    kept_texts = [b.text for b in decorated if not b.brand_role]
    assert kept_texts == original_body_texts


def test_legacy_tokens_and_snapshots_migrate_with_defaults():
    legacy = {
        key: value
        for key, value in DEFAULT_THEME_TOKENS.items()
        if key in {spec["key"] for spec in THEME_TOKEN_SPEC_MAP.values()}
    }
    # 模拟旧版本 26 token 配置（缺少新增品牌/排版 token）
    legacy = {k: v for k, v in legacy.items() if not k.startswith("brand_")}
    legacy.pop("border_color", None)
    legacy.pop("article_title_size", None)
    migrated = clean_theme_tokens(legacy)
    assert migrated["brand_heading_style"] == "plain"
    assert migrated["brand_ending_style"] == "none"
    assert migrated["border_color"] == "#e5e7eb"
    assert migrated["article_title_size"] == "22px"

    old_snapshot = {"key": "brand", "label": "小奏技术 · 公众号", "tokens": legacy}
    restored = theme_from_snapshot(old_snapshot)
    assert restored is not None
    assert restored.brand_layout is True
    assert "data-mf-brand" in render_wechat_html(BRAND_MD, theme=restored)

    snapshot = theme_snapshot(THEMES["brand"])
    assert snapshot["tokens"]["accent_color"] == "#d95f2b"
    assert theme_from_snapshot(snapshot) is not None


def test_new_brand_tokens_validate_types_and_ranges():
    with pytest.raises(ThemeTokenError):
        clean_theme_tokens({"brand_heading_style": "unsupported"})
    with pytest.raises(ThemeTokenError):
        clean_theme_tokens({"brand_author_text": "<script>alert(1)</script>"})
    with pytest.raises(ThemeTokenError):
        clean_theme_tokens({"brand_author_text": "字" * 121})
    with pytest.raises(ThemeTokenError):
        clean_theme_tokens({"article_title_size": "999px"})
    assert clean_theme_tokens({"brand_author_text": "普通文本"})["brand_author_text"] == "普通文本"
    # 文案中的特殊字符在最终 HTML 中一律转义
    html = render_wechat_html(BRAND_MD, theme=_brand(brand_author_style="plain", brand_author_text="A & B"))
    assert html_lib.unescape("A &amp; B") not in html
    assert "A &amp; B" in html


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
    assert data["theme_snapshot"]["tokens"]["accent_color"] == "#d95f2b"
    assert data["theme_snapshot"]["brand_layout"] is True
    assert 'data-mf-brand="section"' in data["platform_html"]
    assert "◆" not in data["preview_html"]
    assert re.search(r"data-mf-brand=\"section\"", data["preview_html"])
