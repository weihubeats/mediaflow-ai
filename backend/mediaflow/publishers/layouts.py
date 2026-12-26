"""文章类型排版策略：只调整内容块组织节奏，不改变品牌主题识别。

品牌主题（Theme Token）决定颜色、字体、标题风格与品牌装饰；
文章类型（ArticleType / 创作配置里的类型字符串）决定段落与留白节奏、
代码块/提示块/步骤列表的呈现强度，两者正交叠加。
"""

from __future__ import annotations

from dataclasses import dataclass

from mediaflow.publishers.themes import Theme


@dataclass(frozen=True)
class LayoutProfile:
    key: str
    label: str
    paragraph_delta: int = 0
    heading_delta: int = 0
    code_border: str = "theme"  # theme | framed | none
    callout_style: str = "theme"  # theme | quiet | accent | tinted
    list_indent_delta: int = 0
    quote_padding_delta: int = 0
    emphasis: str = "balanced"  # scenario | steps | source | data | opinion | comparison


LAYOUT_PROFILES: dict[str, LayoutProfile] = {
    "project_recommendation": LayoutProfile(
        key="project_recommendation",
        label="项目介绍节奏",
        paragraph_delta=2,
        heading_delta=2,
        callout_style="quiet",
        emphasis="scenario",
    ),
    "project_introduction": LayoutProfile(
        key="project_introduction",
        label="项目介绍节奏",
        paragraph_delta=2,
        heading_delta=2,
        callout_style="quiet",
        emphasis="scenario",
    ),
    "technical_tutorial": LayoutProfile(
        key="technical_tutorial",
        label="教程步骤节奏",
        paragraph_delta=-2,
        heading_delta=0,
        code_border="framed",
        callout_style="accent",
        list_indent_delta=6,
        emphasis="steps",
    ),
    "deep_analysis": LayoutProfile(
        key="deep_analysis",
        label="深度分析节奏",
        paragraph_delta=2,
        heading_delta=4,
        code_border="framed",
        callout_style="quiet",
        quote_padding_delta=4,
        emphasis="source",
    ),
    "news_commentary": LayoutProfile(
        key="news_commentary",
        label="热点解读节奏",
        paragraph_delta=2,
        heading_delta=2,
        callout_style="accent",
        emphasis="data",
    ),
    "opinion_commentary": LayoutProfile(
        key="opinion_commentary",
        label="观点评论节奏",
        paragraph_delta=4,
        heading_delta=4,
        callout_style="quiet",
        quote_padding_delta=4,
        emphasis="opinion",
    ),
    "comparison": LayoutProfile(
        key="comparison",
        label="对比评测节奏",
        paragraph_delta=0,
        heading_delta=2,
        callout_style="tinted",
        emphasis="comparison",
    ),
    "summary": LayoutProfile(
        key="summary",
        label="速览精读节奏",
        paragraph_delta=4,
        heading_delta=2,
        callout_style="quiet",
        emphasis="opinion",
    ),
    "product_experience": LayoutProfile(
        key="product_experience",
        label="体验分享节奏",
        paragraph_delta=2,
        heading_delta=0,
        callout_style="quiet",
        emphasis="scenario",
    ),
    "technical_explainer": LayoutProfile(
        key="technical_explainer",
        label="原理讲解节奏",
        paragraph_delta=2,
        heading_delta=2,
        code_border="framed",
        callout_style="quiet",
        emphasis="source",
    ),
}

# 兼容创作中心/主题作用域里历史使用的类型别名
_LAYOUT_ALIASES: dict[str, str] = {
    "tutorial": "technical_tutorial",
    "project_intro": "project_recommendation",
    "hot_take": "news_commentary",
    "technical": "deep_analysis",
    "howto": "technical_tutorial",
    "deep_review": "deep_analysis",
    "product_comparison": "comparison",
    "opinion": "opinion_commentary",
    "quick_take": "project_recommendation",
    "light_recommendation": "project_recommendation",
}


def _px(value: str, delta: int) -> str:
    try:
        number = float(value.removesuffix("px"))
    except ValueError:
        number = 16.0
    return f"{max(0.0, number + delta):.0f}px"


NEUTRAL_LAYOUT = LayoutProfile(
    key="",
    label="默认节奏",
    code_border="theme",
    callout_style="theme",
    emphasis="balanced",
)


def resolve_layout(article_type: str | None) -> LayoutProfile:
    """把文章类型归一化到排版策略；空值/未知类型回退零改动的默认节奏。"""
    key = (article_type or "").strip().lower()
    key = _LAYOUT_ALIASES.get(key, key)
    return LAYOUT_PROFILES.get(key, NEUTRAL_LAYOUT)


def layout_declarations(theme: Theme, article_type: str | None) -> dict[str, dict[str, str]]:
    """生成与主题 Token 叠加的排版节奏声明（只改节奏，不改品牌色与字体）。"""
    profile = resolve_layout(article_type)
    if not profile.key:
        return {}
    overrides: dict[str, dict[str, str]] = {
        "p": {"margin": f"{_px(theme.paragraph_spacing, profile.paragraph_delta)} 0"},
        "h2": {"margin": f"{_px(theme.heading_spacing, profile.heading_delta)} 0 14px"},
        "ul": {"padding-left": f"{24 + profile.list_indent_delta}px"},
        "ol": {"padding-left": f"{24 + profile.list_indent_delta}px"},
    }
    if profile.code_border == "framed":
        overrides["pre"] = {"border": f"1px solid {theme.border_color}"}
    elif profile.code_border == "none":
        overrides["pre"] = {"border": "none"}
    if profile.quote_padding_delta:
        overrides["blockquote"] = {
            "padding": f"12px {16 + profile.quote_padding_delta}px"
        }
    return overrides


def layout_doc_css(theme: Theme, article_type: str | None) -> str:
    """通用预览文档的文章类型节奏 CSS（追加在主题 CSS 之后）。"""
    profile = resolve_layout(article_type)
    if not profile.key:
        return ""
    declarations = layout_declarations(theme, article_type)
    lines: list[str] = []
    for tag, props in declarations.items():
        lines.append(f"article {tag}{{{''.join(f'{k}:{v};' for k, v in props.items())}}}")
    lines.append(
        f"article{{--mf-layout-emphasis:{profile.emphasis};}}"
    )
    return "\n".join(lines)


def layout_catalog() -> list[dict[str, str]]:
    """供前端/文档查看文章类型与排版节奏的对应关系。"""
    return [
        {"key": item.key, "label": item.label, "emphasis": item.emphasis}
        for item in LAYOUT_PROFILES.values()
    ]
