"""文章类型排版策略与手机端阅读优化：与品牌主题正交叠加。"""

from __future__ import annotations

import pytest

from mediaflow.publishers.formatting import (
    render_preview_document,
    render_standalone_html,
    render_wechat_html,
)
from mediaflow.publishers.layouts import (
    layout_catalog,
    layout_declarations,
    resolve_layout,
)
from mediaflow.publishers.themes import builtin_theme_tokens, custom_theme_from_tokens

SAMPLES: dict[str, str] = {
    "project_recommendation": (
        "## 为什么需要这个工具\n\n"
        "每天在多个窗口之间切换很费时间。\n\n"
        ':::info\n项目定位：把截图与标注收拢到一条链路。\n:::\n\n'
        "## 核心能力\n\n适合轻量协作场景。"
    ),
    "technical_tutorial": (
        "## 安装步骤\n\n"
        "1. 安装依赖\n2. 运行命令\n\n"
        "```bash\npip install example-tool\n```\n\n"
        ':::warning\n注意：需要 Python 3.10 以上。\n:::\n\n'
        "## 验证结果\n\n看到版本号即成功。"
    ),
    "deep_analysis": (
        "## 核心实现\n\n"
        "入口在 `src/router.py`，请求先经过校验层。\n\n"
        "```python\ndef dispatch(req):\n    return validate(req)\n```\n\n"
        "> 源码中该分支只对显式配置生效。\n\n"
        "## 调用关系\n\n见上文路径。"
    ),
    "news_commentary": (
        "## 事件经过\n\n"
        "周一发布公告，周二社区出现讨论。\n\n"
        ':::opinion\n判断：短期影响集中在生态适配。\n:::\n\n'
        "## 影响范围\n\n事实与推测需要区分。"
    ),
    "opinion_commentary": (
        "## 我的看法\n\n"
        "工具的价值不在于功能数量，而在于是否真的减少重复动作。\n\n"
        "> 有些取舍只能由使用者自己判断。\n\n"
        "## 写在最后\n\n更看重长期维护节奏。"
    ),
}


def _alt_brand() -> object:
    tokens = builtin_theme_tokens("brand")
    tokens["accent_color"] = "#b45309"
    tokens["callout_border_color"] = "#b45309"
    tokens["text_color"] = "#222222"
    return custom_theme_from_tokens("brand-alt", tokens, base_theme="brand", label="品牌变体")


def test_layout_catalog_covers_five_content_rhythms():
    keys = {item["key"] for item in layout_catalog()}
    assert {
        "project_recommendation",
        "technical_tutorial",
        "deep_analysis",
        "news_commentary",
        "opinion_commentary",
    } <= keys
    assert resolve_layout("").key == ""
    assert resolve_layout("tutorial").key == "technical_tutorial"
    assert resolve_layout("hot_take").key == "news_commentary"
    assert resolve_layout("unknown_type").key == ""


def test_same_brand_theme_different_article_types_have_distinct_rhythm():
    from mediaflow.publishers.themes import THEMES

    results = {
        key: render_wechat_html(SAMPLES[key], theme="brand", article_type=key)
        for key in SAMPLES
    }
    assert len(set(results.values())) == len(SAMPLES)
    # 教程：步骤缩进 + 代码块细边框；深度分析：章节留白更大 + 代码细边框
    assert "padding-left:30px" in results["technical_tutorial"]
    assert "border:1px solid #e7e5e1" in results["technical_tutorial"]
    assert "margin:38px 0 14px" in results["deep_analysis"]
    # 观点评论：段落间距更舒展、不强制卡片
    assert "margin:20px 0" in results["opinion_commentary"]
    # 所有类型保持同一品牌的文字/标题色与标题风格，不出现旧蓝色
    for html in results.values():
        assert "#14161a" in html and "#333333" in html
        assert "#1d4ed8" not in html
        assert 'data-mf-brand="section"' in html
        assert THEMES["brand"].brand_heading_style == "plain"
    assert "#d95f2b" in results["technical_tutorial"]
    assert "#d95f2b" in results["news_commentary"]


def test_different_brand_themes_same_article_type_keep_rhythm_but_change_identity():
    a = render_wechat_html(SAMPLES["technical_tutorial"], theme="brand", article_type="technical_tutorial")
    b = render_wechat_html(SAMPLES["technical_tutorial"], theme=_alt_brand(), article_type="technical_tutorial")
    assert "padding-left:30px" in a and "padding-left:30px" in b
    assert "border:1px solid #e7e5e1" in a and "border:1px solid #e7e5e1" in b
    assert "#d95f2b" in a and "#b45309" in b
    assert "#222222" in b


def test_empty_article_type_does_not_change_existing_output():
    from mediaflow.publishers.themes import THEMES

    plain = render_wechat_html(SAMPLES["deep_analysis"], theme="brand")
    neutral = render_wechat_html(SAMPLES["deep_analysis"], theme="brand", article_type="unknown")
    assert plain == neutral
    assert layout_declarations(THEMES["brand"], "") == {}


@pytest.mark.parametrize("width", [375, 390])
def test_mobile_reading_layout_and_wechat_compatibility(width: int):
    md = (
        "## 一个非常长的章节标题用来验证手机端自然折行不会撑破容器\n\n"
        "正常正文段落。\n\n"
        "```python\n" + "x = " + "'a' * 120\n" + "```\n\n"
        "| 列一 | 列二 |\n| --- | --- |\n| 数据 | 说明 |\n\n"
        "![图示](https://example.com/img.png)\n\n"
        "## 参考来源\n\n- [文档](https://example.com/docs)\n"
    )
    html = render_wechat_html(md, theme="brand", article_type="deep_analysis")
    assert '<style' not in html
    assert 'class="' not in html
    assert "overflow-x:auto" in html
    assert "max-width:100%" in html
    assert "word-break" in html
    assert "#14161a" in html and "#e7e5e1" in html

    doc = render_preview_document("手机预览", "wechat", html, theme="brand", article_type="deep_analysis")
    assert "@media (max-width: 420px)" in doc
    assert "article pre{overflow-x:auto" in doc
    assert "article img{max-width:100%;height:auto;}" in doc
    assert "article table{display:block;overflow-x:auto;}" in doc
    assert f"width={width}" not in doc  # 宽度由容器控制，不硬编码到 HTML
    assert "--mf-layout-emphasis:source" in doc

    standalone = render_standalone_html("手机预览", md, theme="brand", article_type="deep_analysis")
    assert "@media (max-width: 420px)" in standalone
    assert "article h2{margin:38px 0 14px" in standalone


def test_preview_and_platform_html_share_layout_declarations():
    html = render_wechat_html(
        SAMPLES["technical_tutorial"], theme="brand", article_type="technical_tutorial"
    )
    doc = render_preview_document(
        "预览", "wechat", html, theme="brand", article_type="technical_tutorial"
    )
    assert "padding-left:30px" in html
    assert "article ol{padding-left:30px;}" in doc
    assert "background:#f6f5f2;border:1px solid #e7e5e1" in html
    for block in ("data-mf-brand", "font-size:13px"):
        assert block in html
