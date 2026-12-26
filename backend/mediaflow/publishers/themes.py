"""排版主题：编辑器预览、发布预览与平台发布 HTML 共用同一套主题 token。

设计约束：
- 主题只改变样式（字体/颜色/间距/装饰），**绝不改变正文文本结构**；
- `default` 主题必须与历史输出完全一致（不覆盖任何样式），保证老文章与老测试零变化；
- 主题是「样式声明合并」，不是模板引擎，不执行任何表达式；
- 平台不支持的样式由 Renderer 明确标注降级，不假装支持。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace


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
    # 自定义主题 token 对应字段（内置主题保持历史默认值，输出不变）
    body_font_size: str = "16px"
    paragraph_spacing: str = "16px"
    muted_color: str = "#8a8f98"
    h1_size: str = "22px"
    h2_size: str = "19px"
    h3_size: str = "17px"
    heading_weight: str = "700"
    quote_border_color: str = ""
    code_border_radius: str = "8px"
    callout_background: str = "#f7f7f7"
    callout_border_color: str = "#07c160"
    callout_title_color: str = "#1f2937"
    is_custom: bool = False
    base_theme: str = ""
    # 公众号品牌版式：由结构化品牌块 + 主题 Token 控制（兼容旧快照字段）
    brand_layout: bool = False
    brand_label: str = "小奏技术"
    brand_mark: str = "奏"
    # 基础视觉 Token（内置主题保持历史默认值，输出不变）
    border_color: str = "#e5e7eb"
    article_title_size: str = "22px"
    heading_spacing: str = "32px"
    quote_font_size: str = "15px"
    code_font_size: str = "13px"
    # 品牌元素 Token：默认全部关闭/中性，仅 brand 主题显式启用
    brand_heading_style: str = "plain"  # plain | hairline | accent_rule | numbered
    brand_author_style: str = "off"  # off | plain | emphasis
    brand_divider_style: str = "none"  # none | space | hairline | mark
    brand_ending_style: str = "none"  # none | signature | follow | card
    brand_callout_style: str = "quiet"  # quiet | accent | tinted
    brand_code_style: str = "subtle"  # subtle | framed
    brand_author_text: str = ""
    brand_ending_text: str = ""
    brand_follow_text: str = ""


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
    "brand": Theme(
        key="brand",
        label="小奏技术 · 公众号",
        description="技术杂志风 + 极简编辑排版：暖橙强调、充足留白、克制品牌装饰",
        font_family=_SYSTEM_FONT,
        heading_font=_SYSTEM_FONT,
        text_color="#333333",
        heading_color="#14161a",
        accent="#d95f2b",
        link_color="#b8501f",
        quote_bg="#f8f7f4",
        quote_color="#5c5f66",
        code_bg="#f6f5f2",
        code_color="#2f343b",
        line_height="1.85",
        letter_spacing="0.3px",
        align="left",
        radius="2px",
        shadow="none",
        page_bg="#faf9f7",
        canvas_bg="#ffffff",
        max_width="680px",
        heading_style="plain",
        muted_color="#6b7280",
        h1_size="24px",
        h2_size="19px",
        h3_size="17px",
        heading_weight="700",
        quote_border_color="#d95f2b",
        code_border_radius="2px",
        callout_background="#faf8f4",
        callout_border_color="#d95f2b",
        callout_title_color="#14161a",
        border_color="#e7e5e1",
        article_title_size="23px",
        heading_spacing="34px",
        quote_font_size="15px",
        code_font_size="13px",
        brand_layout=True,
        brand_label="小奏技术",
        brand_mark="奏",
        brand_heading_style="plain",
        brand_author_style="off",
        brand_divider_style="space",
        brand_ending_style="none",
        brand_callout_style="quiet",
        brand_code_style="subtle",
    ),
}

DEFAULT_THEME = "default"
THEME_KEYS: tuple[str, ...] = tuple(THEMES)


# ---------------------------------------------------------------------------
# 自定义主题 Token 模型（安全 JSON，不接受任意 CSS / JavaScript）
# ---------------------------------------------------------------------------

class ThemeTokenError(ValueError):
    """主题 Token 校验失败：非法类型、越界、颜色/字体不安全。"""


THEME_TOKEN_GROUPS: tuple[dict[str, str], ...] = (
    {"key": "base", "label": "基础排版"},
    {"key": "colors", "label": "品牌颜色"},
    {"key": "headings", "label": "标题与章节"},
    {"key": "quote", "label": "引用"},
    {"key": "code", "label": "代码"},
    {"key": "callout", "label": "提示块"},
    {"key": "brand", "label": "品牌元素"},
    {"key": "brand_text", "label": "作者与结尾"},
)

# 安全字体栈预设：只允许白名单预设或经过逐项校验的字体栈（必须以通用字体结尾）。
FONT_PRESETS: dict[str, str] = {
    "system": _SYSTEM_FONT,
    "serif": _SERIF_FONT,
    "mono": "'SF Mono',Menlo,Consolas,'Liberation Mono',monospace",
    "rounded": "'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif",
    "songti": "'Songti SC',SimSun,'Noto Serif SC',serif",
    "heiti": "'Heiti SC',SimHei,'Microsoft YaHei',sans-serif",
    "kaiti": "'Kaiti SC',KaiTi,'STKaiti',serif",
}
FONT_PRESET_LABELS: dict[str, str] = {
    "system": "系统默认",
    "serif": "衬线（Georgia / 宋体）",
    "mono": "等宽",
    "rounded": "圆润无衬线（苹方 / 雅黑）",
    "songti": "宋体",
    "heiti": "黑体",
    "kaiti": "楷体",
}
_FONT_PRESET_ITEMS = [
    {"key": key, "label": FONT_PRESET_LABELS.get(key, key), "value": value}
    for key, value in FONT_PRESETS.items()
]
_FONT_FORBIDDEN_RE = re.compile(
    r"(url\s*\(|expression\s*\(|javascript\s*:|@import|var\s*\(|env\s*\(|calc\s*\(|"
    r"[;{}<>\\]|/\*|\*/|[\x00-\x1f\x7f])",
    re.IGNORECASE,
)
_FONT_FAMILY_RE = re.compile(r"^-?[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff _-]*$")
_FONT_BLOCKED_KEYWORDS = {
    "inherit",
    "initial",
    "unset",
    "revert",
    "revert-layer",
    "default",
    "var",
    "env",
    "calc",
    "url",
    "expression",
}
_FONT_GENERIC_FAMILIES = {
    "serif",
    "sans-serif",
    "monospace",
    "cursive",
    "fantasy",
    "system-ui",
    "ui-serif",
    "ui-sans-serif",
    "ui-monospace",
    "ui-rounded",
}
_SYSTEM_FONT_KEYWORDS = {"-apple-system", "blinkmacsystemfont"}
_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_SIZE_RE = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,2})?)\s*(px)?\s*$")
_NUMBER_RE = re.compile(r"^\s*(\d+(?:\.\d{1,2})?)\s*$")
_FONT_STACK_MAX_LEN = 200
_FONT_STACK_MAX_FAMILIES = 8

THEME_TOKEN_SPECS: tuple[dict[str, object], ...] = (
    {
        "key": "font_family",
        "label": "正文字体",
        "group": "base",
        "type": "font",
        "default": "system",
        "presets": _FONT_PRESET_ITEMS,
    },
    {
        "key": "body_font_size",
        "label": "正文字号",
        "group": "base",
        "type": "size",
        "unit": "px",
        "min": 12,
        "max": 24,
        "step": 1,
        "default": "16px",
    },
    {
        "key": "body_line_height",
        "label": "正文行高",
        "group": "base",
        "type": "number",
        "min": 1.2,
        "max": 2.4,
        "step": 0.05,
        "default": "1.9",
    },
    {
        "key": "paragraph_spacing",
        "label": "段落间距",
        "group": "base",
        "type": "size",
        "unit": "px",
        "min": 0,
        "max": 40,
        "step": 1,
        "default": "16px",
    },
    {
        "key": "content_width",
        "label": "内容宽度",
        "group": "base",
        "type": "size",
        "unit": "px",
        "min": 480,
        "max": 1000,
        "step": 10,
        "default": "720px",
    },
    {
        "key": "page_background",
        "label": "页面背景",
        "group": "colors",
        "type": "color",
        "allow_transparent": True,
        "default": "#f2f3f5",
    },
    {
        "key": "content_background",
        "label": "内容区背景",
        "group": "colors",
        "type": "color",
        "allow_transparent": False,
        "default": "#ffffff",
    },
    {
        "key": "text_color",
        "label": "正文颜色",
        "group": "colors",
        "type": "color",
        "allow_transparent": False,
        "default": "#3f3f3f",
    },
    {
        "key": "muted_color",
        "label": "次要文字颜色",
        "group": "colors",
        "type": "color",
        "allow_transparent": False,
        "default": "#8a8f98",
    },
    {
        "key": "heading_color",
        "label": "标题颜色",
        "group": "colors",
        "type": "color",
        "allow_transparent": False,
        "default": "#1f2937",
    },
    {
        "key": "accent_color",
        "label": "强调色",
        "group": "colors",
        "type": "color",
        "allow_transparent": False,
        "default": "#07c160",
    },
    {
        "key": "link_color",
        "label": "链接颜色",
        "group": "colors",
        "type": "color",
        "allow_transparent": False,
        "default": "#576b95",
    },
    {
        "key": "h1_size",
        "label": "H1 字号",
        "group": "headings",
        "type": "size",
        "unit": "px",
        "min": 20,
        "max": 44,
        "step": 1,
        "default": "22px",
    },
    {
        "key": "h2_size",
        "label": "H2 字号",
        "group": "headings",
        "type": "size",
        "unit": "px",
        "min": 16,
        "max": 36,
        "step": 1,
        "default": "19px",
    },
    {
        "key": "h3_size",
        "label": "H3 字号",
        "group": "headings",
        "type": "size",
        "unit": "px",
        "min": 14,
        "max": 30,
        "step": 1,
        "default": "17px",
    },
    {
        "key": "heading_weight",
        "label": "标题字重",
        "group": "headings",
        "type": "weight",
        "min": 400,
        "max": 900,
        "step": 100,
        "default": "700",
    },
    {
        "key": "heading_decoration",
        "label": "标题装饰",
        "group": "headings",
        "type": "enum",
        "options": [
            {"value": "bar", "label": "左侧色条"},
            {"value": "underline", "label": "底部下划线"},
            {"value": "plain", "label": "无装饰"},
        ],
        "default": "bar",
    },
    {
        "key": "quote_background",
        "label": "引用背景",
        "group": "quote",
        "type": "color",
        "allow_transparent": True,
        "default": "#f7f7f7",
    },
    {
        "key": "quote_text_color",
        "label": "引用文字颜色",
        "group": "quote",
        "type": "color",
        "allow_transparent": False,
        "default": "#666666",
    },
    {
        "key": "quote_border_color",
        "label": "引用边框颜色",
        "group": "quote",
        "type": "color",
        "allow_transparent": False,
        "default": "#07c160",
    },
    {
        "key": "code_background",
        "label": "代码背景",
        "group": "code",
        "type": "color",
        "allow_transparent": True,
        "default": "#f2f3f5",
    },
    {
        "key": "code_text_color",
        "label": "代码文字颜色",
        "group": "code",
        "type": "color",
        "allow_transparent": False,
        "default": "#d6336c",
    },
    {
        "key": "code_border_radius",
        "label": "代码圆角",
        "group": "code",
        "type": "size",
        "unit": "px",
        "min": 0,
        "max": 24,
        "step": 1,
        "default": "8px",
    },
    {
        "key": "callout_background",
        "label": "提示块背景",
        "group": "callout",
        "type": "color",
        "allow_transparent": True,
        "default": "#f7f7f7",
    },
    {
        "key": "callout_border_color",
        "label": "提示块边框颜色",
        "group": "callout",
        "type": "color",
        "allow_transparent": False,
        "default": "#07c160",
    },
    {
        "key": "callout_title_color",
        "label": "提示块标题颜色",
        "group": "callout",
        "type": "color",
        "allow_transparent": False,
        "default": "#1f2937",
    },
    {
        "key": "border_color",
        "label": "细线边框",
        "group": "colors",
        "type": "color",
        "allow_transparent": False,
        "default": "#e5e7eb",
    },
    {
        "key": "article_title_size",
        "label": "文章标题字号",
        "group": "headings",
        "type": "size",
        "unit": "px",
        "min": 18,
        "max": 36,
        "step": 1,
        "default": "22px",
    },
    {
        "key": "heading_spacing",
        "label": "章节上方留白",
        "group": "headings",
        "type": "size",
        "unit": "px",
        "min": 12,
        "max": 64,
        "step": 2,
        "default": "32px",
    },
    {
        "key": "quote_font_size",
        "label": "引用字号",
        "group": "quote",
        "type": "size",
        "unit": "px",
        "min": 12,
        "max": 20,
        "step": 1,
        "default": "15px",
    },
    {
        "key": "code_font_size",
        "label": "代码字号",
        "group": "code",
        "type": "size",
        "unit": "px",
        "min": 11,
        "max": 18,
        "step": 1,
        "default": "13px",
    },
    {
        "key": "brand_heading_style",
        "label": "章节标题风格",
        "group": "brand",
        "type": "enum",
        "options": [
            {"value": "plain", "label": "纯标题（默认）"},
            {"value": "hairline", "label": "细底线"},
            {"value": "accent_rule", "label": "短强调线"},
            {"value": "numbered", "label": "轻量编号"},
        ],
        "default": "plain",
    },
    {
        "key": "brand_author_style",
        "label": "作者开场",
        "group": "brand",
        "type": "enum",
        "options": [
            {"value": "off", "label": "关闭"},
            {"value": "plain", "label": "纯文字"},
            {"value": "emphasis", "label": "轻量强调"},
        ],
        "default": "off",
    },
    {
        "key": "brand_divider_style",
        "label": "分隔符",
        "group": "brand",
        "type": "enum",
        "options": [
            {"value": "none", "label": "留白（默认）"},
            {"value": "space", "label": "加宽留白"},
            {"value": "hairline", "label": "细线"},
            {"value": "mark", "label": "极简品牌标记"},
        ],
        "default": "none",
    },
    {
        "key": "brand_ending_style",
        "label": "文末区域",
        "group": "brand",
        "type": "enum",
        "options": [
            {"value": "none", "label": "不自动插入"},
            {"value": "signature", "label": "作者署名"},
            {"value": "follow", "label": "关注引导"},
            {"value": "card", "label": "轻量关注卡"},
        ],
        "default": "none",
    },
    {
        "key": "brand_callout_style",
        "label": "重点块风格",
        "group": "brand",
        "type": "enum",
        "options": [
            {"value": "quiet", "label": "浅底细线"},
            {"value": "accent", "label": "强调色左线"},
            {"value": "tinted", "label": "品牌浅底"},
        ],
        "default": "quiet",
        "advanced": True,
    },
    {
        "key": "brand_code_style",
        "label": "代码块风格",
        "group": "brand",
        "type": "enum",
        "options": [
            {"value": "subtle", "label": "轻底色"},
            {"value": "framed", "label": "细边框"},
        ],
        "default": "subtle",
        "advanced": True,
    },
    {
        "key": "brand_author_text",
        "label": "作者开场文字",
        "group": "brand_text",
        "type": "text",
        "max_len": 120,
        "default": "",
    },
    {
        "key": "brand_ending_text",
        "label": "文末自定义文字",
        "group": "brand_text",
        "type": "text",
        "max_len": 120,
        "default": "",
    },
    {
        "key": "brand_follow_text",
        "label": "关注引导文字",
        "group": "brand_text",
        "type": "text",
        "max_len": 120,
        "default": "",
        "advanced": True,
    },
)
THEME_TOKEN_ORDER: tuple[str, ...] = tuple(str(spec["key"]) for spec in THEME_TOKEN_SPECS)
THEME_TOKEN_SPEC_MAP: dict[str, dict[str, object]] = {
    str(spec["key"]): spec for spec in THEME_TOKEN_SPECS
}
DEFAULT_THEME_TOKENS: dict[str, str] = {
    str(spec["key"]): str(spec["default"]) for spec in THEME_TOKEN_SPECS
}


def theme_design_spec() -> dict[str, object]:
    """供前端渲染主题编辑器：字段元数据（类型/范围/默认值/选项）。"""
    return {
        "groups": [dict(item) for item in THEME_TOKEN_GROUPS],
        "tokens": [dict(spec) for spec in THEME_TOKEN_SPECS],
    }


def _trim_number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".") or "0"


def _normalize_color(key: str, raw: object, allow_transparent: bool) -> str:
    if not isinstance(raw, str):
        raise ThemeTokenError(f"{key} 必须是颜色字符串（如 #1f2937）")
    value = raw.strip().lower()
    if allow_transparent and value == "transparent":
        return value
    if not _COLOR_RE.match(value):
        raise ThemeTokenError(f"{key} 必须是合法十六进制颜色（如 #1f2937），收到非法值")
    return value


def _normalize_size(key: str, raw: object, min_value: float, max_value: float) -> str:
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise ThemeTokenError(f"{key} 必须是像素数值（如 16px）")
    match = _SIZE_RE.match(str(raw))
    if not match:
        raise ThemeTokenError(f"{key} 只接受 px 数值（如 16px），禁止其他 CSS 单位")
    number = float(match.group(1))
    if number < min_value or number > max_value:
        raise ThemeTokenError(f"{key} 超出允许范围（{_trim_number(min_value)}–{_trim_number(max_value)}px）")
    return f"{_trim_number(number)}px"


def _normalize_number(
    key: str, raw: object, min_value: float, max_value: float
) -> str:
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise ThemeTokenError(f"{key} 必须是数值")
    match = _NUMBER_RE.match(str(raw))
    if not match:
        raise ThemeTokenError(f"{key} 只接受无单位数值（如 1.9）")
    number = float(match.group(1))
    if number < min_value or number > max_value:
        raise ThemeTokenError(
            f"{key} 超出允许范围（{_trim_number(min_value)}–{_trim_number(max_value)}）"
        )
    return _trim_number(number)


def _normalize_weight(key: str, raw: object, min_value: int, max_value: int) -> str:
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise ThemeTokenError(f"{key} 必须是 100 的整数倍（400–900）")
    try:
        number = int(str(raw).strip())
    except ValueError as exc:
        raise ThemeTokenError(f"{key} 必须是整数（400–900）") from exc
    if str(number) != str(raw).strip() and not isinstance(raw, (int, float)):
        raise ThemeTokenError(f"{key} 必须是整数（400–900）")
    if number < min_value or number > max_value or number % 100 != 0:
        raise ThemeTokenError(f"{key} 必须是 {min_value}–{max_value} 之间 100 的整数倍")
    return str(number)


def _normalize_enum(key: str, raw: object, options: list[dict[str, str]]) -> str:
    if not isinstance(raw, str):
        raise ThemeTokenError(f"{key} 必须是文本选项")
    value = raw.strip().lower()
    allowed = {str(item["value"]) for item in options}
    if value not in allowed:
        raise ThemeTokenError(f"{key} 必须是 {'/'.join(sorted(allowed))} 之一")
    return value


def _normalize_text(key: str, raw: object, max_len: int) -> str:
    """品牌文案 Token：纯文本、有长度上限，拒绝 HTML/CSS 片段与控制字符。"""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ThemeTokenError(f"{key} 必须是纯文本")
    value = raw.strip()
    if len(value) > max_len:
        raise ThemeTokenError(f"{key} 最多 {max_len} 个字符")
    if re.search(r"[<>{}\x00-\x1f\x7f]", value):
        raise ThemeTokenError(f"{key} 不能包含 < > {{ }} 或控制字符")
    return value


def _normalize_font(raw: object) -> str:
    if not isinstance(raw, str):
        raise ThemeTokenError("font_family 必须是字体预设或安全字体栈字符串")
    value = raw.strip()
    if not value:
        raise ThemeTokenError("font_family 不能为空")
    if value in FONT_PRESETS:
        return FONT_PRESETS[value]
    if len(value) > _FONT_STACK_MAX_LEN:
        raise ThemeTokenError(f"font_family 过长（最多 {_FONT_STACK_MAX_LEN} 字符）")
    if _FONT_FORBIDDEN_RE.search(value):
        raise ThemeTokenError("font_family 包含被禁止的 CSS 片段（url/expression/分号/花括号等）")
    parts = [part.strip() for part in value.split(",")]
    if not parts or len(parts) > _FONT_STACK_MAX_FAMILIES:
        raise ThemeTokenError(f"font_family 最多包含 {_FONT_STACK_MAX_FAMILIES} 个字体")
    cleaned: list[tuple[str, bool]] = []
    for part in parts:
        if not part:
            raise ThemeTokenError("font_family 存在空的字体项")
        name = part
        if len(name) >= 2 and name[0] == name[-1] and name[0] in "'\"":
            name = name[1:-1].strip()
        if not name or not _FONT_FAMILY_RE.match(name):
            raise ThemeTokenError(f"font_family 包含非法字体名: {name[:30]}")
        lowered = name.lower()
        if lowered in _FONT_BLOCKED_KEYWORDS:
            raise ThemeTokenError(f"font_family 不允许 CSS 关键字: {name}")
        generic = lowered in _FONT_GENERIC_FAMILIES or lowered in _SYSTEM_FONT_KEYWORDS
        cleaned.append((name, generic))
    if not cleaned[-1][1]:
        raise ThemeTokenError("font_family 必须以通用字体结尾（如 sans-serif/serif/monospace）")
    rendered: list[str] = []
    for name, generic in cleaned:
        if generic or re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
            rendered.append(name)
        else:
            rendered.append(f"'{name}'")
    return ",".join(rendered)


def normal_theme_name(raw: object) -> str:
    """主题名称：去空白、长度限制、拒绝控制字符与 HTML 标签片段。"""
    if not isinstance(raw, str):
        raise ThemeTokenError("主题名称必须是文本")
    name = raw.strip()
    if not name:
        raise ThemeTokenError("主题名称不能为空")
    if len(name) > 40:
        raise ThemeTokenError("主题名称最多 40 个字符")
    if re.search(r"[<>{}\x00-\x1f\x7f]", name):
        raise ThemeTokenError("主题名称不能包含 < > { } 或控制字符")
    return name


def normal_theme_description(raw: object) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ThemeTokenError("主题说明必须是文本")
    text = raw.strip()
    if len(text) > 200:
        raise ThemeTokenError("主题说明最多 200 个字符")
    if re.search(r"[<>{}\x00-\x1f\x7f]", text):
        raise ThemeTokenError("主题说明不能包含 < > { } 或控制字符")
    return text


def _clean_one_token(key: str, raw: object, spec: dict[str, object]) -> str:
    token_type = str(spec["type"])
    if token_type == "color":
        return _normalize_color(key, raw, bool(spec.get("allow_transparent")))
    if token_type == "size":
        return _normalize_size(
            key, raw, float(spec.get("min", 0)), float(spec.get("max", 999))
        )
    if token_type == "number":
        return _normalize_number(
            key, raw, float(spec.get("min", 0)), float(spec.get("max", 99))
        )
    if token_type == "weight":
        return _normalize_weight(
            key, raw, int(spec.get("min", 400)), int(spec.get("max", 900))
        )
    if token_type == "enum":
        options = spec.get("options")
        return _normalize_enum(key, raw, options if isinstance(options, list) else [])
    if token_type == "text":
        return _normalize_text(key, raw, int(spec.get("max_len", 120)))
    if token_type == "font":
        return _normalize_font(raw)
    raise ThemeTokenError(f"未知 Token 类型: {token_type}")


def clean_theme_tokens(raw: object, *, base: dict[str, str] | None = None) -> dict[str, str]:
    """严格校验并规范化自定义主题 Token。

    - 只接受白名单 token，未知字段直接拒绝；
    - `base` 为已有主题 Token（缺省字段从 base 补齐；更新时可传当前 Token 做局部补丁）；
    - 颜色只允许十六进制（背景可 transparent）、尺寸只允许 px 且限制范围、字体白名单/安全栈。
    """
    if not isinstance(raw, dict):
        raise ThemeTokenError("主题 tokens 必须是 JSON 对象")
    base_tokens = dict(DEFAULT_THEME_TOKENS)
    if base:
        base_tokens = {**base_tokens, **base}
    unknown = sorted(key for key in raw if key not in THEME_TOKEN_SPEC_MAP)
    if unknown:
        raise ThemeTokenError(f"不支持的样式字段: {', '.join(str(item) for item in unknown)}")
    errors: list[str] = []
    tokens = dict(base_tokens)
    for key in THEME_TOKEN_ORDER:
        if key not in raw:
            continue
        spec = THEME_TOKEN_SPEC_MAP[key]
        try:
            tokens[key] = _clean_one_token(key, raw[key], spec)
        except ThemeTokenError as exc:
            errors.append(str(exc))
    if errors:
        raise ThemeTokenError("；".join(errors))
    # 再次校验合并后的全部字段（防止历史/外部 base 带非法值）
    for key in THEME_TOKEN_ORDER:
        spec = THEME_TOKEN_SPEC_MAP[key]
        tokens[key] = _clean_one_token(key, tokens[key], spec)
    # 标题层级必须 h1 > h2 > h3（只比较数值）
    sizes = [float(tokens[key].removesuffix("px")) for key in ("h1_size", "h2_size", "h3_size")]
    if not (sizes[0] > sizes[1] > sizes[2]):
        raise ThemeTokenError("标题字号需满足 H1 > H2 > H3")
    return tokens


def theme_to_tokens(theme: Theme) -> dict[str, str]:
    """把 Theme 映射回标准 Token 模型（内置主题用于「复制/恢复」的基线）。"""
    font_key = next(
        (key for key, value in FONT_PRESETS.items() if value == theme.font_family),
        theme.font_family,
    )
    raw = {
        "font_family": font_key,
        "body_font_size": theme.body_font_size,
        "body_line_height": theme.line_height,
        "paragraph_spacing": theme.paragraph_spacing,
        "content_width": theme.max_width,
        "page_background": theme.page_bg,
        "content_background": theme.canvas_bg,
        "text_color": theme.text_color,
        "muted_color": theme.muted_color,
        "heading_color": theme.heading_color,
        "accent_color": theme.accent,
        "link_color": theme.link_color,
        "h1_size": theme.h1_size,
        "h2_size": theme.h2_size,
        "h3_size": theme.h3_size,
        "heading_weight": theme.heading_weight,
        "heading_decoration": theme.heading_style,
        "quote_background": theme.quote_bg,
        "quote_text_color": theme.quote_color,
        "quote_border_color": theme.quote_border_color or theme.accent,
        "code_background": theme.code_bg,
        "code_text_color": theme.code_color,
        "code_border_radius": theme.code_border_radius,
        "callout_background": theme.callout_background,
        "callout_border_color": theme.callout_border_color,
        "callout_title_color": theme.callout_title_color,
        "border_color": theme.border_color,
        "article_title_size": theme.article_title_size,
        "heading_spacing": theme.heading_spacing,
        "quote_font_size": theme.quote_font_size,
        "code_font_size": theme.code_font_size,
        "brand_heading_style": theme.brand_heading_style,
        "brand_author_style": theme.brand_author_style,
        "brand_divider_style": theme.brand_divider_style,
        "brand_ending_style": theme.brand_ending_style,
        "brand_callout_style": theme.brand_callout_style,
        "brand_code_style": theme.brand_code_style,
        "brand_author_text": theme.brand_author_text,
        "brand_ending_text": theme.brand_ending_text,
        "brand_follow_text": theme.brand_follow_text,
    }
    # 内置主题个别字段历史上可能超出当前范围（例如 transparent/自定义尺寸），逐项容错
    out: dict[str, str] = {}
    for key in THEME_TOKEN_ORDER:
        spec = THEME_TOKEN_SPEC_MAP[key]
        value = raw[key]
        try:
            out[key] = _clean_one_token(key, value, spec)
        except ThemeTokenError:
            out[key] = str(spec["default"])
    # 若内置主题原始 heading_style 与字号默认满足层级，保持原样；否则回退默认
    return out


def builtin_theme_tokens(key: str) -> dict[str, str]:
    theme = THEMES.get((key or "").strip())
    if theme is None:
        raise ThemeTokenError(f"未知内置主题: {key}")
    return theme_to_tokens(theme)


def custom_theme_from_tokens(
    key: str,
    tokens: dict[str, str],
    *,
    base_theme: str = DEFAULT_THEME,
    label: str = "自定义主题",
    description: str = "",
) -> Theme:
    """由已验证 Token 构造 Theme（渲染层只消费这一对象，不接触原始 CSS）。"""
    base = THEMES.get((base_theme or "").strip(), THEMES[DEFAULT_THEME])
    clean = clean_theme_tokens(tokens, base=theme_to_tokens(base))
    return Theme(
        key=key,
        label=label,
        description=description,
        font_family=clean["font_family"],
        heading_font=clean["font_family"],
        text_color=clean["text_color"],
        heading_color=clean["heading_color"],
        accent=clean["accent_color"],
        link_color=clean["link_color"],
        quote_bg=clean["quote_background"],
        quote_color=clean["quote_text_color"],
        code_bg=clean["code_background"],
        code_color=clean["code_text_color"],
        line_height=clean["body_line_height"],
        letter_spacing=base.letter_spacing,
        align=base.align,
        radius=base.radius,
        shadow=base.shadow,
        page_bg=clean["page_background"],
        canvas_bg=clean["content_background"],
        max_width=clean["content_width"],
        heading_style=clean["heading_decoration"],
        body_font_size=clean["body_font_size"],
        paragraph_spacing=clean["paragraph_spacing"],
        muted_color=clean["muted_color"],
        h1_size=clean["h1_size"],
        h2_size=clean["h2_size"],
        h3_size=clean["h3_size"],
        heading_weight=clean["heading_weight"],
        quote_border_color=clean["quote_border_color"],
        code_border_radius=clean["code_border_radius"],
        callout_background=clean["callout_background"],
        callout_border_color=clean["callout_border_color"],
        callout_title_color=clean["callout_title_color"],
        border_color=clean["border_color"],
        article_title_size=clean["article_title_size"],
        heading_spacing=clean["heading_spacing"],
        quote_font_size=clean["quote_font_size"],
        code_font_size=clean["code_font_size"],
        brand_heading_style=clean["brand_heading_style"],
        brand_author_style=clean["brand_author_style"],
        brand_divider_style=clean["brand_divider_style"],
        brand_ending_style=clean["brand_ending_style"],
        brand_callout_style=clean["brand_callout_style"],
        brand_code_style=clean["brand_code_style"],
        brand_author_text=clean["brand_author_text"],
        brand_ending_text=clean["brand_ending_text"],
        brand_follow_text=clean["brand_follow_text"],
        is_custom=True,
        base_theme=base.key,
        brand_layout=base.brand_layout,
        brand_label=base.brand_label,
        brand_mark=base.brand_mark,
    )


def theme_snapshot(theme: Theme) -> dict[str, object]:
    """主题快照：随预览/发布记录留档，后续编辑/删除自定义主题不反写历史记录。"""
    return {
        "key": theme.key,
        "label": theme.label,
        "builtin": not theme.is_custom,
        "base_theme": theme.base_theme or ("" if theme.is_custom else theme.key),
        "tokens": theme_to_tokens(theme),
        "brand_layout": theme.brand_layout,
        "brand_label": theme.brand_label,
        "brand_mark": theme.brand_mark,
    }


def theme_from_snapshot(snapshot: object) -> Theme | None:
    """从历史主题快照还原 Theme（主题被修改/删除后仍可稳定复现历史渲染）。"""
    if not isinstance(snapshot, dict):
        return None
    key = str(snapshot.get("key") or "").strip()
    tokens = snapshot.get("tokens")
    if key in THEMES and not isinstance(tokens, dict):
        return THEMES[key]
    if isinstance(tokens, dict):
        base_theme = str(snapshot.get("base_theme") or DEFAULT_THEME)
        try:
            clean = clean_theme_tokens(tokens)
            theme = custom_theme_from_tokens(
                key or "custom_snapshot",
                clean,
                base_theme=base_theme if base_theme in THEMES else DEFAULT_THEME,
                label=str(snapshot.get("label") or "自定义主题"),
            )
        except ThemeTokenError:
            return None
        builtin = THEMES.get(key)
        return replace(
            theme,
            brand_layout=bool(
                snapshot.get(
                    "brand_layout",
                    builtin.brand_layout if builtin else theme.brand_layout,
                )
            ),
            brand_label=str(snapshot.get("brand_label") or theme.brand_label),
            brand_mark=str(snapshot.get("brand_mark") or theme.brand_mark),
        )
    if key in THEMES:
        return THEMES[key]
    return None


def is_builtin_theme(key: str | None) -> bool:
    return (key or "").strip() in THEMES


def resolve_theme(key: Theme | str | None) -> Theme:
    """接受 Theme 对象或主题 key；未知 key 回退到 default（严格校验由调用方负责）。"""
    if isinstance(key, Theme):
        return key
    return THEMES.get((key or "").strip() or DEFAULT_THEME, THEMES[DEFAULT_THEME])


def is_theme(key: str | None) -> bool:
    return (key or "").strip() in THEMES


def theme_catalog(extra: list[dict] | None = None) -> list[dict[str, str | bool]]:
    items: list[dict[str, str | bool]] = [
        {
            "key": t.key,
            "label": t.label,
            "description": t.description,
            "builtin": True,
            "base_theme": t.key,
        }
        for t in THEMES.values()
    ]
    for entry in extra or []:
        if not isinstance(entry, dict) or not entry.get("key"):
            continue
        items.append(
            {
                "key": str(entry["key"]),
                "label": str(entry.get("label") or entry.get("name") or entry["key"]),
                "description": str(entry.get("description") or ""),
                "builtin": False,
                "base_theme": str(entry.get("base_theme") or DEFAULT_THEME),
            }
        )
    return items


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


def _custom_inline_styles(
    theme: Theme, base: dict[str, str], platform: str
) -> dict[str, str]:
    """自定义主题与 brand 主题的平台内联样式：只由已验证 Token 生成声明，不拼接任意 CSS。"""
    styles = dict(base)
    section = {
        "font-family": theme.font_family,
        "font-size": theme.body_font_size,
        "line-height": theme.line_height,
        "color": theme.text_color,
        "letter-spacing": theme.letter_spacing,
    }
    text = {
        "color": theme.text_color,
        "font-size": theme.body_font_size,
        "line-height": theme.line_height,
        "letter-spacing": theme.letter_spacing,
    }
    for tag in ("p", "li"):
        extra = {**text, "text-align": theme.align}
        if tag == "p":
            extra["margin"] = f"{theme.paragraph_spacing} 0"
        styles[tag] = _merge_style(base.get(tag, ""), extra)
    for tag in ("ul", "ol"):
        styles[tag] = _merge_style(base.get(tag, ""), {"color": theme.text_color})
    styles["td"] = _merge_style(
        base.get("td", ""), {"color": theme.text_color, "border-color": theme.border_color}
    )
    styles["section"] = _merge_style(base.get("section", ""), section)
    for tag in ("h1", "h2", "h3", "h4"):
        heading_extra = {
            "color": theme.heading_color,
            "font-family": theme.heading_font,
            "font-weight": theme.heading_weight,
        }
        if tag == "h1":
            heading_extra["font-size"] = theme.h1_size
        elif tag == "h2":
            heading_extra["font-size"] = theme.h2_size
            heading_extra["margin"] = f"{theme.heading_spacing} 0 14px"
        elif tag == "h3":
            heading_extra["font-size"] = theme.h3_size
        else:
            heading_extra["font-size"] = theme.h3_size
        styles[tag] = _merge_style(base.get(tag, ""), heading_extra)

    # 品牌主题优先使用 brand_heading_style（纯标题/细底线/短强调线/轻量编号），
    # 其余自定义主题沿用通用 heading_decoration。
    decoration = theme.brand_heading_style if theme.brand_layout else theme.heading_style
    h2_extra: dict[str, str]
    if decoration == "underline":
        h2_extra = {
            "border-left": "none",
            "border-bottom": f"1px solid {theme.accent}",
            "padding": "0 0 6px 0",
        }
    elif decoration == "hairline":
        h2_extra = {
            "border-left": "none",
            "border-bottom": f"1px solid {theme.border_color}",
            "padding": "0 0 8px 0",
        }
    elif decoration == "accent_rule":
        h2_extra = {
            "border-left": "none",
            "border-bottom": f"2px solid {theme.accent}",
            "padding": "0 0 8px 0",
        }
    elif decoration == "plain":
        h2_extra = {"border-left": "none", "border-bottom": "none", "padding": "0"}
    else:  # bar / numbered
        h2_extra = {"border-left": "none", "border-bottom": "none", "padding": "0"}
    styles["h2"] = _merge_style(styles["h2"], h2_extra)

    styles["blockquote"] = _merge_style(
        base.get("blockquote", ""),
        {
            "border-left": f"2px solid {theme.quote_border_color or theme.accent}",
            "background": theme.quote_bg,
            "color": theme.quote_color,
            "font-size": theme.quote_font_size,
            "border-radius": "0",
        },
    )
    styles["a"] = _merge_style(base.get("a", ""), {"color": theme.link_color})
    styles["code"] = _merge_style(
        base.get("code", ""),
        {
            "background": theme.code_bg,
            "color": theme.code_color,
            "border-radius": theme.code_border_radius,
            "font-size": theme.code_font_size,
        },
    )
    pre_extra: dict[str, str] = {
        "background": theme.code_bg,
        "color": theme.text_color,
        "border-radius": theme.code_border_radius,
        "border": (
            f"1px solid {theme.border_color}"
            if theme.brand_code_style == "framed"
            else "none"
        ),
        "font-size": theme.code_font_size,
        "overflow-x": "auto",
        "white-space": "pre",
    }
    styles["pre"] = _merge_style(base.get("pre", ""), pre_extra)
    styles["hr"] = _merge_style(
        base.get("hr", ""), {"border-top": f"1px solid {theme.border_color}"}
    )
    styles["img"] = _merge_style(
        base.get("img", ""),
        {
            "max-width": "100%",
            "height": "auto",
            "border-radius": theme.radius,
            "box-shadow": theme.shadow,
        },
    )
    styles["th"] = _merge_style(
        base.get("th", ""),
        {
            "background": theme.quote_bg,
            "color": theme.heading_color,
            "border-color": theme.border_color,
        },
    )
    styles["table"] = _merge_style(
        base.get("table", ""), {"border-color": theme.border_color}
    )
    styles["figcaption"] = _merge_style(
        base.get("figcaption", ""), {"color": theme.muted_color}
    )
    return styles


merge_inline_style = _merge_style


def theme_inline_styles(
    theme: Theme | str | None, base: dict[str, str] | None = None, platform: str = "wechat"
) -> dict[str, str]:
    """品牌/自定义主题的内联样式声明（供品牌块渲染与平台样式共用同一来源）。"""
    return _custom_inline_styles(resolve_theme(theme), base or {}, platform)


def themed_styles(base: dict[str, str], platform: str, theme_key: str | Theme | None) -> dict[str, str]:
    """按主题覆盖平台内联样式；default 主题原样返回（历史输出零变化）。"""
    theme = resolve_theme(theme_key)
    if theme.is_custom or theme.brand_layout:
        return _custom_inline_styles(theme, base, platform)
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


def theme_doc_css(theme_key: str | Theme | None) -> str:
    """通用文档/预览页的主题 CSS（追加在基础 CSS 之后，后者覆盖前者）。"""
    theme = resolve_theme(theme_key)
    if theme.is_custom or theme.brand_layout:
        decoration = theme.brand_heading_style if theme.brand_layout else theme.heading_style
        h2_decoration = {
            "bar": f"border-left:4px solid {theme.accent};padding:2px 0 2px 12px;",
            "underline": f"border-left:0;border-bottom:1px solid {theme.accent};padding:0 0 .3em 0;",
            "hairline": f"border:0;border-bottom:1px solid {theme.border_color};padding:0 0 .4em 0;",
            "accent_rule": f"border:0;border-bottom:2px solid {theme.accent};padding:0 0 .4em 0;",
            "numbered": "border:0;padding:0;",
            "plain": "border:0;padding:0;",
        }.get(decoration, "border:0;padding:0;")
        return f"""
body{{background:{theme.page_bg};}}
article{{max-width:{theme.max_width};background:{theme.canvas_bg};border-radius:{theme.radius};
box-shadow:{theme.shadow};font-family:{theme.font_family};font-size:{theme.body_font_size};
line-height:{theme.line_height};letter-spacing:{theme.letter_spacing};color:{theme.text_color};}}
h1{{font-size:{theme.article_title_size};}}
h1,h2,h3,h4{{color:{theme.heading_color};font-family:{theme.heading_font};
font-weight:{theme.heading_weight};}}
h2{{font-size:{theme.h2_size};margin:{theme.heading_spacing} 0 14px;{h2_decoration}}}
h3{{font-size:{theme.h3_size};}}
p,li{{color:{theme.text_color};font-size:{theme.body_font_size};line-height:{theme.line_height};
letter-spacing:{theme.letter_spacing};text-align:{theme.align};}}
p{{margin:{theme.paragraph_spacing} 0;}}
blockquote{{border-left:2px solid {theme.quote_border_color or theme.accent};
background:{theme.quote_bg};color:{theme.quote_color};font-size:{theme.quote_font_size};}}
a{{color:{theme.link_color};}}
code{{background:{theme.code_bg};color:{theme.code_color};border-radius:{theme.code_border_radius};
font-size:{theme.code_font_size};}}
pre{{background:{theme.code_bg};color:{theme.text_color};border-radius:{theme.code_border_radius};
border:{'1px solid ' + theme.border_color if theme.brand_code_style == 'framed' else 'none'};
font-size:{theme.code_font_size};}}
pre code{{background:transparent;color:inherit;}}
hr{{border-top:1px solid {theme.border_color};}}
th{{background:{theme.quote_bg};color:{theme.heading_color};border-color:{theme.border_color};}}
td{{border-color:{theme.border_color};}}
img{{border-radius:{theme.radius};box-shadow:{theme.shadow};max-width:100%;height:auto;}}
figcaption,.mf-muted{{color:{theme.muted_color};}}
""".strip()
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


# ---------------------------------------------------------------------------
# 结构化文章排版块（:::callout / :::opinion / :::info / :::warning / :::takeaway）
# ---------------------------------------------------------------------------

BLOCK_VARIANTS: tuple[str, ...] = ("important", "opinion", "info", "warning", "takeaway")
BLOCK_LABELS: dict[str, str] = {
    "important": "重点提示",
    "opinion": "作者观点",
    "info": "信息卡片",
    "warning": "风险提示",
    "takeaway": "数据结论",
}
BLOCK_SYNTAX: dict[str, str] = {
    "important": ':::callout type="important"\n内容\n:::',
    "opinion": ":::opinion\n内容\n:::",
    "info": ":::info\n内容\n:::",
    "warning": ":::warning\n内容\n:::",
    "takeaway": ":::takeaway\n内容\n:::",
}

# 每个变体的语义色（边框/标题强调色与浅底色）
_VARIANT_COLORS: dict[str, dict[str, str]] = {
    "important": {"accent": "#b45309", "bg": "#fffbeb", "border": "#f59e0b"},
    "opinion": {"accent": "#6d28d9", "bg": "#f5f3ff", "border": "#8b5cf6"},
    "info": {"accent": "#0369a1", "bg": "#f0f9ff", "border": "#38bdf8"},
    "warning": {"accent": "#b91c1c", "bg": "#fef2f2", "border": "#f87171"},
    "takeaway": {"accent": "#047857", "bg": "#ecfdf5", "border": "#34d399"},
}

# 五种主题的块视觉档案：边框宽度/圆角/内边距/标题与正文字号/背景模式/字重/字距
_THEME_BLOCK_PROFILES: dict[str, dict[str, str]] = {
    "default": {
        "border_width": "4px",
        "border_style": "solid",
        "radius": "8px",
        "padding": "12px 16px",
        "title_size": "15px",
        "title_weight": "700",
        "title_spacing": "0.5px",
        "body_size": "15px",
        "line_height": "1.8",
        "bg_mode": "tint",
        "extra_border": "",
    },
    "clean": {
        "border_width": "3px",
        "border_style": "solid",
        "radius": "0px",
        "padding": "10px 14px",
        "title_size": "14px",
        "title_weight": "600",
        "title_spacing": "0px",
        "body_size": "14px",
        "line_height": "1.75",
        "bg_mode": "canvas",
        "extra_border": "border-top:1px solid #e2e8f0;border-right:1px solid #e2e8f0;border-bottom:1px solid #e2e8f0;",
    },
    "serif": {
        "border_width": "2px",
        "border_style": "solid",
        "radius": "4px",
        "padding": "14px 18px",
        "title_size": "16px",
        "title_weight": "700",
        "title_spacing": "0.3px",
        "body_size": "15px",
        "line_height": "1.95",
        "bg_mode": "quote",
        "extra_border": "",
    },
    "magazine": {
        "border_width": "6px",
        "border_style": "solid",
        "radius": "0px",
        "padding": "14px 18px",
        "title_size": "16px",
        "title_weight": "800",
        "title_spacing": "1px",
        "body_size": "15px",
        "line_height": "1.9",
        "bg_mode": "tint",
        "extra_border": "",
    },
    "minimal": {
        "border_width": "2px",
        "border_style": "solid",
        "radius": "0px",
        "padding": "8px 12px",
        "title_size": "14px",
        "title_weight": "600",
        "title_spacing": "0px",
        "body_size": "14px",
        "line_height": "1.7",
        "bg_mode": "transparent",
        "extra_border": "border-top:1px solid #e5e7eb;border-right:1px solid #e5e7eb;border-bottom:1px solid #e5e7eb;",
    },
}


def block_style(
    theme_key: str | Theme | None, variant: str, *, article_type: str = ""
) -> dict[str, dict[str, str]]:
    """返回主题+变体对应的结构化块样式声明（container / title / body）。"""
    theme = resolve_theme(theme_key)
    variant_key = variant if variant in _VARIANT_COLORS else "info"
    colors = _VARIANT_COLORS[variant_key]
    if theme.is_custom or theme.brand_layout:
        return _custom_block_style(theme, article_type=article_type)
    profile = _THEME_BLOCK_PROFILES.get(theme.key, _THEME_BLOCK_PROFILES["default"])
    bg_mode = profile["bg_mode"]
    if bg_mode == "canvas":
        background = theme.canvas_bg
    elif bg_mode == "quote":
        background = theme.quote_bg
    elif bg_mode == "transparent":
        background = "transparent"
    else:
        background = colors["bg"]

    container: dict[str, str] = {
        "margin": "18px 0",
        "padding": profile["padding"],
        "background": background,
        "border-left": f"{profile['border_width']} {profile['border_style']} {colors['border']}",
        "border-radius": profile["radius"],
        "color": theme.text_color,
        "font-family": theme.font_family,
        "font-size": profile["body_size"],
        "line-height": profile["line_height"],
        "letter-spacing": theme.letter_spacing,
        "box-sizing": "border-box",
    }
    extra_border = profile["extra_border"]
    if extra_border:
        for chunk in extra_border.split(";"):
            if ":" in chunk:
                prop, value = chunk.split(":", 1)
                container[prop.strip()] = value.strip()
    title: dict[str, str] = {
        "margin": "0 0 8px",
        "color": colors["accent"],
        "font-family": theme.heading_font,
        "font-size": profile["title_size"],
        "font-weight": profile["title_weight"],
        "line-height": "1.4",
        "letter-spacing": profile["title_spacing"],
    }
    body: dict[str, str] = {
        "color": theme.text_color,
        "font-size": profile["body_size"],
        "line-height": profile["line_height"],
    }
    return {"container": container, "title": title, "body": body}


def _custom_block_style(
    theme: Theme, *, article_type: str = ""
) -> dict[str, dict[str, str]]:
    """自定义主题与 brand 主题的结构化块样式：由 block/callout/brand_callout_style Token 控制。"""
    from mediaflow.publishers.layouts import resolve_layout

    layout = resolve_layout(article_type)
    style_name = (
        layout.callout_style
        if layout.callout_style != "theme"
        else (theme.brand_callout_style if theme.brand_layout else "accent")
    )
    if style_name == "quiet":
        background = theme.callout_background
        border = f"2px solid {theme.border_color}"
        title_color = theme.heading_color
    elif style_name == "tinted":
        background = theme.quote_bg
        border = f"3px solid {theme.callout_border_color}"
        title_color = theme.callout_title_color
    else:
        background = theme.callout_background
        border = f"3px solid {theme.callout_border_color}"
        title_color = theme.callout_title_color
    container: dict[str, str] = {
        "margin": "18px 0",
        "padding": "12px 16px",
        "background": background,
        "border-left": border,
        "border-radius": theme.code_border_radius,
        "color": theme.text_color,
        "font-family": theme.font_family,
        "font-size": theme.body_font_size,
        "line-height": theme.line_height,
        "letter-spacing": theme.letter_spacing,
        "box-sizing": "border-box",
    }
    title: dict[str, str] = {
        "margin": "0 0 8px",
        "color": title_color,
        "font-family": theme.heading_font,
        "font-size": theme.h3_size,
        "font-weight": theme.heading_weight,
        "line-height": "1.4",
        "letter-spacing": theme.letter_spacing,
    }
    body: dict[str, str] = {
        "color": theme.text_color,
        "font-size": theme.body_font_size,
        "line-height": theme.line_height,
    }
    return {"container": container, "title": title, "body": body}


def block_doc_css(theme_key: str | Theme | None, *, article_type: str = "") -> str:
    """通用 HTML 文档的结构化块独立 CSS（按主题、变体与文章类型生成）。"""
    rules = [
        "aside.mf-block{margin:18px 0;box-sizing:border-box;overflow:hidden;}",
        "aside.mf-block .mf-block-title{font-weight:700;}",
        "aside.mf-block .mf-block-body>:first-child{margin-top:0;}",
        "aside.mf-block .mf-block-body>:last-child{margin-bottom:0;}",
        "aside.mf-block .mf-block-body p{color:inherit;}",
    ]
    for variant in BLOCK_VARIANTS:
        style = block_style(theme_key, variant, article_type=article_type)
        container = "".join(f"{k}:{v};" for k, v in style["container"].items())
        title = "".join(f"{k}:{v};" for k, v in style["title"].items())
        body = "".join(f"{k}:{v};" for k, v in style["body"].items())
        rules.append(f"aside.mf-block-{variant}{{{container}}}")
        rules.append(f"aside.mf-block-{variant}>.mf-block-title{{{title}}}")
        rules.append(f"aside.mf-block-{variant}>.mf-block-body{{{body}}}")
    return "\n".join(rules)


def wp_block_css(theme_key: str | Theme | None) -> str:
    """WordPress 语义结构块在预览文档中的样式（仅用于预览，不随发布发送）。"""
    rules = [
        ".mf-wp .mf-block{margin:1.2em 0;box-sizing:border-box;}",
        ".mf-wp .mf-block-title{font-weight:700;margin:0 0 .5em;}",
        ".mf-wp .mf-block-body>:first-child{margin-top:0;}",
        ".mf-wp .mf-block-body>:last-child{margin-bottom:0;}",
    ]
    for variant in BLOCK_VARIANTS:
        style = block_style(theme_key, variant)
        container = "".join(f"{k}:{v};" for k, v in style["container"].items())
        title = "".join(f"{k}:{v};" for k, v in style["title"].items())
        rules.append(f".mf-wp .mf-block-{variant}{{{container}}}")
        rules.append(f".mf-wp .mf-block-{variant}>.mf-block-title{{{title}}}")
    return "\n".join(rules)
