"""排版主题：编辑器预览、发布预览与平台发布 HTML 共用同一套主题 token。

设计约束：
- 主题只改变样式（字体/颜色/间距/装饰），**绝不改变正文文本结构**；
- `default` 主题必须与历史输出完全一致（不覆盖任何样式），保证老文章与老测试零变化；
- 主题是「样式声明合并」，不是模板引擎，不执行任何表达式；
- 平台不支持的样式由 Renderer 明确标注降级，不假装支持。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    key: str
    label: str
    description: str
    font_family: str
    heading_font: str
    text_color: str
    heading_color: str
    accent: str
    link_color: str
    quote_bg: str
    quote_color: str
    code_bg: str
    code_color: str
    line_height: str
    letter_spacing: str
    align: str
    radius: str
    shadow: str
    page_bg: str
    canvas_bg: str
    max_width: str
    heading_style: str  # bar | underline | plain


_SYSTEM_FONT = (
    "-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif"
)
_SERIF_FONT = "Georgia,'Songti SC','Noto Serif SC','Source Han Serif SC',serif"

THEMES: dict[str, Theme] = {
    "default": Theme(
        key="default",
        label="默认",
        description="微信公众号默认排版：绿色标题条、舒展行距、正文两端对齐",
        font_family=_SYSTEM_FONT,
        heading_font=_SYSTEM_FONT,
        text_color="#3f3f3f",
        heading_color="#1f2937",
        accent="#07c160",
        link_color="#576b95",
        quote_bg="#f7f7f7",
        quote_color="#666666",
        code_bg="#f2f3f5",
        code_color="#d6336c",
        line_height="1.9",
        letter_spacing="0.5px",
        align="justify",
        radius="8px",
        shadow="0 2px 12px rgba(0,0,0,.08)",
        page_bg="#f2f3f5",
        canvas_bg="#ffffff",
        max_width="720px",
        heading_style="bar",
    ),
    "clean": Theme(
        key="clean",
        label="清爽",
        description="中性灰蓝、无阴影、标题下划线，适合技术长文",
        font_family=_SYSTEM_FONT,
        heading_font=_SYSTEM_FONT,
        text_color="#1f2937",
        heading_color="#0f172a",
        accent="#334155",
        link_color="#2563eb",
        quote_bg="#f8fafc",
        quote_color="#475569",
        code_bg="#f1f5f9",
        code_color="#0f172a",
        line_height="1.85",
        letter_spacing="0px",
        align="left",
        radius="0px",
        shadow="none",
        page_bg="#f8fafc",
        canvas_bg="#ffffff",
        max_width="760px",
        heading_style="underline",
    ),
    "serif": Theme(
        key="serif",
        label="衬线",
        description="宋体衬线正文、暖色纸面，适合随笔与深度解读",
        font_family=_SERIF_FONT,
        heading_font=_SERIF_FONT,
        text_color="#2b2b2b",
        heading_color="#1a1a1a",
        accent="#8b5a2b",
        link_color="#8b5a2b",
        quote_bg="#faf7f2",
        quote_color="#5b5347",
        code_bg="#f5f2ec",
        code_color="#a33a2c",
        line_height="2.0",
        letter_spacing="0.3px",
        align="left",
        radius="4px",
        shadow="none",
        page_bg="#f7f4ee",
        canvas_bg="#fffdf9",
        max_width="700px",
        heading_style="plain",
    ),
    "magazine": Theme(
        key="magazine",
        label="杂志",
        description="红色强调、衬线标题、字距更松，适合观点与故事",
        font_family=_SYSTEM_FONT,
        heading_font=_SERIF_FONT,
        text_color="#333333",
        heading_color="#111111",
        accent="#d92b2b",
        link_color="#d92b2b",
        quote_bg="#faf3f3",
        quote_color="#5c4a4a",
        code_bg="#f6f6f6",
        code_color="#c2185b",
        line_height="1.9",
        letter_spacing="1px",
        align="justify",
        radius="0px",
        shadow="none",
        page_bg="#f4f4f4",
        canvas_bg="#ffffff",
        max_width="740px",
        heading_style="bar",
    ),
    "minimal": Theme(
        key="minimal",
        label="极简",
        description="黑白灰、无装饰、窄版心，适合短篇与工具文",
        font_family=_SYSTEM_FONT,
        heading_font=_SYSTEM_FONT,
        text_color="#111111",
        heading_color="#000000",
        accent="#111111",
        link_color="#111111",
        quote_bg="transparent",
        quote_color="#555555",
        code_bg="#f5f5f5",
        code_color="#111111",
        line_height="1.8",
        letter_spacing="0.2px",
        align="left",
        radius="0px",
        shadow="none",
        page_bg="#ffffff",
        canvas_bg="#ffffff",
        max_width="680px",
        heading_style="plain",
    ),
}

DEFAULT_THEME = "default"
THEME_KEYS: tuple[str, ...] = tuple(THEMES)


def resolve_theme(key: str | None) -> Theme:
    """未知主题回退到 default（预览永不因主题名失败），调用方负责校验严格模式。"""
    return THEMES.get((key or "").strip() or DEFAULT_THEME, THEMES[DEFAULT_THEME])


def is_theme(key: str | None) -> bool:
    return (key or "").strip() in THEMES


def theme_catalog() -> list[dict[str, str]]:
    return [
        {"key": t.key, "label": t.label, "description": t.description}
        for t in THEMES.values()
    ]


def _merge_style(style: str, declarations: dict[str, str]) -> str:
    """把声明合并进 `a:b;c:d;` 字符串：同名属性覆盖，其余保持原顺序。"""
    order: list[str] = []
    values: dict[str, str] = {}
    for chunk in (style or "").split(";"):
        if ":" not in chunk:
            continue
        prop, value = chunk.split(":", 1)
        prop = prop.strip()
        if not prop:
            continue
        if prop not in values:
            order.append(prop)
        values[prop] = value.strip()
    for prop, value in declarations.items():
        if prop not in values:
            order.append(prop)
        values[prop] = value
    return "".join(f"{prop}:{values[prop]};" for prop in order if values[prop] != "")


def themed_styles(base: dict[str, str], platform: str, theme_key: str | None) -> dict[str, str]:
    """按主题覆盖平台内联样式；default 主题原样返回（历史输出零变化）。"""
    theme = resolve_theme(theme_key)
    if theme.key == DEFAULT_THEME:
        return base

    styles = dict(base)
    section = {
        "font-family": theme.font_family,
        "line-height": theme.line_height,
        "color": theme.text_color,
        "letter-spacing": theme.letter_spacing,
    }
    text = {
        "color": theme.text_color,
        "line-height": theme.line_height,
        "letter-spacing": theme.letter_spacing,
    }
    for tag in ("p", "li"):
        styles[tag] = _merge_style(base.get(tag, ""), {**text, "text-align": theme.align})
    styles["td"] = _merge_style(base.get("td", ""), {"color": theme.text_color})
    styles["section"] = _merge_style(base.get("section", ""), section)
    for tag in ("h1", "h2", "h3", "h4"):
        styles[tag] = _merge_style(
            base.get(tag, ""),
            {"color": theme.heading_color, "font-family": theme.heading_font},
        )

    h2_extra: dict[str, str]
    if theme.heading_style == "underline":
        h2_extra = {
            "border-left": "none",
            "border-bottom": f"1px solid {theme.accent}",
            "padding": "0 0 6px 0",
        }
    elif theme.heading_style == "plain":
        h2_extra = {"border-left": "none", "padding": "0"}
    else:
        h2_extra = {"border-left": f"4px solid {theme.accent}", "padding": "2px 0 2px 12px"}
    styles["h2"] = _merge_style(styles["h2"], h2_extra)

    styles["blockquote"] = _merge_style(
        base.get("blockquote", ""),
        {
            "border-left-color": theme.accent,
            "background": theme.quote_bg,
            "color": theme.quote_color,
        },
    )
    styles["a"] = _merge_style(base.get("a", ""), {"color": theme.link_color})
    styles["code"] = _merge_style(
        base.get("code", ""), {"background": theme.code_bg, "color": theme.code_color}
    )
    styles["pre"] = _merge_style(base.get("pre", ""), {"background": theme.code_bg})
    styles["hr"] = _merge_style(base.get("hr", ""), {"border-top-color": theme.accent})
    styles["img"] = _merge_style(
        base.get("img", ""), {"border-radius": theme.radius, "box-shadow": theme.shadow}
    )
    styles["th"] = _merge_style(
        base.get("th", ""), {"background": theme.quote_bg, "color": theme.heading_color}
    )
    return styles


def theme_doc_css(theme_key: str | None) -> str:
    """通用文档/预览页的主题 CSS（追加在基础 CSS 之后，后者覆盖前者）。"""
    theme = resolve_theme(theme_key)
    if theme.key == DEFAULT_THEME:
        return ""
    h2_decoration = {
        "bar": f"border-left:4px solid {theme.accent};padding:2px 0 2px 12px;",
        "underline": f"border-left:0;border-bottom:1px solid {theme.accent};padding:0 0 .3em 0;",
        "plain": "border:0;padding:0;",
    }[theme.heading_style]
    return f"""
body{{background:{theme.page_bg};}}
article{{max-width:{theme.max_width};background:{theme.canvas_bg};border-radius:{theme.radius};
box-shadow:{theme.shadow};font-family:{theme.font_family};line-height:{theme.line_height};
letter-spacing:{theme.letter_spacing};color:{theme.text_color};}}
h1,h2,h3,h4{{color:{theme.heading_color};font-family:{theme.heading_font};}}
h2{{{h2_decoration}}}
p,li{{color:{theme.text_color};line-height:{theme.line_height};letter-spacing:{theme.letter_spacing};
text-align:{theme.align};}}
blockquote{{border-left-color:{theme.accent};background:{theme.quote_bg};color:{theme.quote_color};}}
a{{color:{theme.link_color};}}
code{{background:{theme.code_bg};color:{theme.code_color};}}
pre{{background:{theme.code_bg};color:{theme.text_color};}}
pre code{{background:transparent;color:inherit;}}
hr{{border-top-color:{theme.accent};}}
th{{background:{theme.quote_bg};color:{theme.heading_color};}}
img{{border-radius:{theme.radius};box-shadow:{theme.shadow};}}
""".strip()
