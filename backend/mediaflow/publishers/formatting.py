"""Markdown 解析与多平台格式转换（发布中心）。

发布给不同平台前必须经过本模块转换，禁止把 Markdown 原文直接发送给所有平台：
- 标题、正文、图片、代码块、引用、超链接统一解析为块级结构；
- 各平台按自身限制输出 HTML / 纯文本 / 微信富文本，并给出长度与图片警告；
- 所有输出默认转义原始 HTML（Markdown 里的 <script> 不会透传）。
"""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass, field, replace
from typing import Any

from mediaflow.markdown.ast import parse_markdown_ast
from mediaflow.markdown.normalizer import (
    REFERENCE_HEADINGS,
    normalize_markdown,
)
from mediaflow.publishers.layouts import (
    layout_declarations,
    layout_doc_css,
)
from mediaflow.publishers.markdown_validation import (
    ImageValidationContext,
    analyze_markdown,
    is_meaningful_alt,
)
from mediaflow.publishers.themes import (
    BLOCK_LABELS,
    BLOCK_VARIANTS,
    DEFAULT_THEME,
    Theme,
    block_doc_css,
    block_style,
    merge_inline_style,
    resolve_theme,
    theme_doc_css,
    theme_inline_styles,
    theme_snapshot,
    themed_styles,
    wp_block_css,
)

_IMAGE_ONLY_RE = re.compile(r"^\s*!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)\s*$")
_IMAGE_INLINE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)")
_LINK_INLINE_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)")
_FENCE_RE = re.compile(r"^\s*```+\s*([\w+-]*)\s*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_HR_RE = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")
_UL_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_OL_RE = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
_DIRECTIVE_FENCE_RE = re.compile(r"^ {0,3}:::\s*([A-Za-z][\w-]*)?\s*(.*?)\s*$")
_DIRECTIVE_CLOSE_RE = re.compile(r"^ {0,3}:::\s*$")
_DIRECTIVE_ATTR_RE = re.compile(
    r"""([A-Za-z_][\w-]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"']+))"""
)


@dataclass
class Block:
    kind: str  # heading/paragraph/code/quote/list/image/hr/table/block
    text: str = ""
    level: int = 0
    lang: str = ""
    items: list[str] = field(default_factory=list)
    ordered: bool = False
    url: str = ""
    alt: str = ""
    rows: list[list[str]] = field(default_factory=list)
    variant: str = ""  # 结构化块类型：important/opinion/info/warning/takeaway
    children: list[Block] = field(default_factory=list)
    # 公众号品牌版式的结构化展示角色与元数据（纯渲染装饰，不改写正文文本）
    brand_role: str = ""
    brand_index: int = 0
    brand_meta: dict[str, str] = field(default_factory=dict)


@dataclass
class ParsedMarkdown:
    blocks: list[Block]
    images: list[dict[str, str]]
    links: list[dict[str, str]]
    warnings: list[str] = field(default_factory=list)


def _split_table_row(line: str) -> list[str]:
    raw = line.strip().strip("|")
    return [cell.strip() for cell in raw.split("|")]


def _is_table_separator(line: str) -> bool:
    cells = _split_table_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell or "") for cell in cells)


def _parse_directive_attrs(raw: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _DIRECTIVE_ATTR_RE.finditer(raw or ""):
        key = match.group(1).strip().lower()
        value = next((g for g in match.groups()[1:] if g is not None), "")
        attrs[key] = value.strip()
    return attrs


def _directive_opening(line: str) -> tuple[str, dict[str, str]] | None:
    """识别结构化块起始行；关闭行 `:::` 返回 None。"""
    if _DIRECTIVE_CLOSE_RE.match(line):
        return None
    match = _DIRECTIVE_FENCE_RE.match(line)
    if not match:
        return None
    name = (match.group(1) or "").strip().lower()
    if not name:
        return None
    return name, _parse_directive_attrs(match.group(2) or "")


def _resolve_block_variant(name: str, attrs: dict[str, str]) -> str | None:
    """把指令名与属性解析为白名单变体；不支持的返回 None（安全降级）。"""
    if name == "callout":
        variant = str(attrs.get("type") or "").strip().lower()
        return variant if variant in BLOCK_VARIANTS else None
    return name if name in BLOCK_VARIANTS else None


def _merge_parsed(
    target_images: list[dict[str, str]],
    target_links: list[dict[str, str]],
    seen_images: set[str],
    seen_links: set[str],
    inner: ParsedMarkdown,
) -> None:
    for img in inner.images:
        if img["url"] not in seen_images:
            seen_images.add(img["url"])
            target_images.append(img)
    for link in inner.links:
        if link["url"] not in seen_links:
            seen_links.add(link["url"])
            target_links.append(link)


def parse_markdown(markdown: str) -> ParsedMarkdown:
    """通过统一 Markdown Parser/AST 解析为块级结构，同时收集图片、链接与降级告警。

    解析前先做确定性规范化（修复错误转义/多余空行/重复参考来源；代码块、行内代码、
    数学公式与合法 Markdown 原样保留），因此所有平台渲染、导出与发布看到的是同一份
    规范化结果。扩展块与嵌套结构统一由 ``mediaflow.markdown.ast`` 解析。
    """
    normalized = normalize_markdown(markdown or "").normalized
    return _parse_markdown_normalized(normalized)


def _parse_markdown_normalized(markdown: str) -> ParsedMarkdown:
    ast = parse_markdown_ast(markdown or "")
    blocks: list[Block] = []
    images: list[dict[str, str]] = []
    links: list[dict[str, str]] = []
    warnings: list[str] = []
    seen_images: set[str] = set()
    seen_links: set[str] = set()

    for issue in ast.issues:
        code = issue.code
        if code == "unclosed_directive":
            message = "未闭合的扩展块已按普通内容降级（缺少结束行 :::）"
            if message not in warnings:
                warnings.append(message)
        elif code == "unsupported_directive":
            message = "不支持的扩展块已降级为普通内容"
            if message not in warnings:
                warnings.append(message)
        elif code == "stray_directive_close":
            message = "出现没有对应起始行的 ::: 关闭行，已忽略该标记"
            if message not in warnings:
                warnings.append(message)

    for node in ast.walk():
        if node.type == "image":
            url = str(node.attrs.get("src") or "")
            alt = str(node.attrs.get("alt") or node.text or "")
            if url and url not in seen_images:
                seen_images.add(url)
                images.append({"alt": alt, "url": url})
        elif node.type == "link":
            url = str(node.attrs.get("href") or "")
            label = node.text or ""
            if url and url not in seen_links:
                seen_links.add(url)
                links.append({"text": label, "url": url})

    def convert(nodes: list) -> list[Block]:
        result: list[Block] = []
        for node in nodes:
            if node.type == "heading":
                result.append(
                    Block(
                        kind="heading",
                        level=int(node.level or 0),
                        text=str(node.attrs.get("raw") or node.text or "").strip(),
                    )
                )
            elif node.type == "paragraph":
                raw = (node.text or "").strip()
                image_only = _IMAGE_ONLY_RE.match(raw)
                if image_only:
                    result.append(
                        Block(
                            kind="image",
                            alt=(image_only.group(1) or "").strip(),
                            url=(image_only.group(2) or "").strip(),
                            text=(image_only.group(1) or "").strip(),
                        )
                    )
                else:
                    result.append(Block(kind="paragraph", text=node.text or ""))
            elif node.type == "code_block":
                text = node.text or ""
                if text.endswith("\n"):
                    text = text[:-1]
                result.append(
                    Block(
                        kind="code",
                        lang=str(node.attrs.get("lang") or ""),
                        text=text,
                    )
                )
            elif node.type == "list":
                result.append(
                    Block(
                        kind="list",
                        items=[str(item) for item in node.attrs.get("items") or []],
                        ordered=bool(node.attrs.get("ordered")),
                    )
                )
            elif node.type == "table":
                rows = [
                    [str(cell) for cell in row]
                    for row in node.attrs.get("rows") or []
                ]
                result.append(Block(kind="table", rows=rows))
            elif node.type == "blockquote":
                inner_blocks = convert(node.children)
                inner = ParsedMarkdown(
                    blocks=inner_blocks,
                    images=[],
                    links=[],
                    warnings=[],
                )
                result.append(
                    Block(
                        kind="quote",
                        text=node.text or "",
                        items=[inner],  # type: ignore[list-item]
                    )
                )
            elif node.type == "extension_block":
                variant = str(node.attrs.get("variant") or "")
                supported = bool(node.attrs.get("supported"))
                closed = bool(node.attrs.get("closed"))
                if supported and closed:
                    inner_blocks = convert(node.children)
                    result.append(
                        Block(
                            kind="block",
                            variant=variant,
                            text=str(node.attrs.get("raw_inner") or ""),
                            children=inner_blocks,
                        )
                    )
                else:
                    # 未闭合/不支持的扩展块按普通内容降级，绝不输出原始 ::: 语法
                    result.extend(convert(node.children))
            elif node.type == "hr":
                result.append(Block(kind="hr"))
        return result

    blocks = convert(ast.nodes)
    return ParsedMarkdown(blocks=blocks, images=images, links=links, warnings=warnings)


# ---------------------------------------------------------------------------
# 行内渲染
# ---------------------------------------------------------------------------


def _token_store() -> tuple[list[str], Any]:
    tokens: list[str] = []

    def put(value: str) -> str:
        tokens.append(value)
        return f"\x00MFTOK{len(tokens) - 1}\x00"

    return tokens, put


def _restore(text: str, tokens: list[str]) -> str:
    for index, value in enumerate(tokens):
        text = text.replace(f"\x00MFTOK{index}\x00", value)
    return text


_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_SAFE_LINK_SCHEME_RE = re.compile(r"^(https?|mailto|tel):", re.IGNORECASE)
_SAFE_IMAGE_SCHEME_RE = re.compile(r"^https?:", re.IGNORECASE)


def is_safe_url(url: str, *, kind: str = "link") -> bool:
    """拒绝 javascript:/data:/file: 等危险协议，只允许 http(s)、安全相对路径与链接的 mailto/tel。"""
    value = (url or "").strip()
    if not value:
        return False
    if value.startswith("//"):
        return True
    if _SCHEME_RE.match(value):
        if kind == "image":
            return bool(_SAFE_IMAGE_SCHEME_RE.match(value))
        return bool(_SAFE_LINK_SCHEME_RE.match(value))
    return True


def _image_src(url: str, image_map: dict[str, str] | None) -> str:
    if image_map and url in image_map:
        return image_map[url]
    if image_map:
        # /files/images/... 也可能以 storage key 形式出现在映射键
        key = url[7:] if url.startswith("/files/") else url
        if key in image_map:
            return image_map[key]
    return url


def inline_html(text: str, *, image_map: dict[str, str] | None = None,
                links_new_tab: bool = True, image_style: str = "",
                link_style: str = "") -> str:
    """转义文本并渲染行内 Markdown：粗体/斜体/删除线/行内码/链接/图片。"""
    tokens, put = _token_store()

    def _img(match: re.Match) -> str:
        alt = match.group(1).strip()
        raw_url = match.group(2).strip()
        if not is_safe_url(raw_url, kind="image"):
            return put(html_lib.escape(alt or raw_url))
        url = _image_src(raw_url, image_map)
        if not is_safe_url(url, kind="image"):
            return put(html_lib.escape(alt or url))
        style = f' style="{image_style}"' if image_style else ""
        return put(f'<img src="{html_lib.escape(url, quote=True)}" alt="{html_lib.escape(alt, quote=True)}"{style}>')

    text = _IMAGE_INLINE_RE.sub(_img, text or "")

    def _link(match: re.Match) -> str:
        label, url = match.group(1), match.group(2).strip()
        rendered_label = _render_emphasis(html_lib.escape(label))
        if not is_safe_url(url):
            return put(rendered_label)
        extra = ' target="_blank" rel="noopener noreferrer"' if links_new_tab else ""
        style = f' style="{link_style}"' if link_style else ""
        return put(f'<a href="{html_lib.escape(url, quote=True)}"{extra}{style}>{rendered_label}</a>')

    text = _LINK_INLINE_RE.sub(_link, text)

    def _code(match: re.Match) -> str:
        return put(f"<code>{html_lib.escape(match.group(1))}</code>")

    text = re.sub(r"`([^`\n]+)`", _code, text)
    escaped = html_lib.escape(text)
    escaped = _render_emphasis(escaped)
    return _restore(escaped, tokens).replace("\n", "<br>\n")


def _render_emphasis(text: str) -> str:
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"__([^_\n]+)__", r"<strong>\1</strong>", text)
    text = re.sub(r"~~([^~\n]+)~~", r"<del>\1</del>", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub(r"(?<![_\w])_([^_\n]+)_(?![_\w])", r"<em>\1</em>", text)
    return text


def inline_text(text: str, *, image_placeholder: str = "[图片：{alt}]") -> str:
    """Markdown 行内语法 → 纯文本（保留链接地址，去掉强调符号）。"""
    if not text:
        return ""

    def _img(match: re.Match) -> str:
        alt = match.group(1).strip() or match.group(2).strip()
        return image_placeholder.format(alt=alt)

    text = _IMAGE_INLINE_RE.sub(_img, text)

    def _link(match: re.Match) -> str:
        label, url = match.group(1).strip(), match.group(2).strip()
        if label == url:
            return url
        return f"{label}（{url}）"

    text = _LINK_INLINE_RE.sub(_link, text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)
    text = re.sub(r"__([^_\n]+)__", r"\1", text)
    text = re.sub(r"~~([^~\n]+)~~", r"\1", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", text)
    text = re.sub(r"(?<![_\w])_([^_\n]+)_(?![_\w])", r"\1", text)
    return html_lib.unescape(text)


# ---------------------------------------------------------------------------
# HTML 渲染（默认文档 / 微信公众号内联样式 / WordPress）
# ---------------------------------------------------------------------------

_DOC_CSS = """
*{box-sizing:border-box}body{margin:0;background:#f6f8fa;color:#24292f;
font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;}
article{max-width:820px;margin:32px auto;padding:40px 48px;background:#fff;border-radius:12px;
box-shadow:0 2px 12px rgba(15,23,42,.06);line-height:1.85;font-size:16px;}
h1,h2,h3,h4{line-height:1.4;margin:1.4em 0 .7em;font-weight:700}
h1{font-size:1.8em;border-bottom:1px solid #e5e7eb;padding-bottom:.35em}
h2{font-size:1.4em;border-bottom:1px solid #eef1f4;padding-bottom:.25em}
h3{font-size:1.18em}
p{margin:.85em 0}
a{color:#2563eb;text-decoration:none;word-break:break-all}
a:hover{text-decoration:underline}
pre{background:#0f172a;color:#e2e8f0;padding:16px 18px;border-radius:8px;overflow-x:auto;font-size:13.5px;line-height:1.6}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;background:#f1f5f9;
padding:.15em .35em;border-radius:4px;font-size:.9em}
pre code{background:transparent;padding:0;color:inherit}
blockquote{margin:1em 0;padding:.4em 1em;border-left:4px solid #93c5fd;background:#f8fafc;color:#475569}
img{max-width:100%;height:auto;border-radius:6px;display:block;margin:1em auto}
figure{margin:1em 0}
figcaption{font-size:13px;line-height:1.6;color:#8c8c8c;text-align:center;margin-top:.5em}
ul,ol{padding-left:1.7em;margin:.8em 0}
li{margin:.35em 0}
hr{border:0;border-top:1px solid #e5e7eb;margin:2em 0}
table{border-collapse:collapse;width:100%;margin:1em 0;font-size:.94em}
th,td{border:1px solid #e5e7eb;padding:8px 10px;text-align:left;vertical-align:top}
th{background:#f8fafc}
""".strip()

_WECHAT_STYLES = {
    "section": (
        "font-size:16px;line-height:1.9;color:#3f3f3f;letter-spacing:.5px;word-break:break-word;"
        "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;"
    ),
    "h1": "font-size:24px;font-weight:700;line-height:1.4;color:#1f2937;text-align:center;letter-spacing:.5px;margin:0 0 28px;",
    "h2": (
        "font-size:20px;font-weight:700;line-height:1.5;color:#1f2937;"
        "margin:32px 0 16px;padding:2px 0 2px 12px;border-left:4px solid #07c160;"
    ),
    "h3": "font-size:17px;font-weight:700;line-height:1.5;color:#2c3e50;margin:24px 0 12px;padding-left:2px;",
    "h4": "font-size:16px;font-weight:700;line-height:1.5;color:#3f3f3f;margin:20px 0 10px;",
    "p": "font-size:16px;line-height:1.9;margin:16px 0;color:#3f3f3f;letter-spacing:.5px;text-align:justify;",
    "pre": (
        "background:#f6f8fa;border:1px solid #e5e7eb;border-radius:8px;"
        "padding:14px 16px;overflow-x:auto;font-size:13px;line-height:1.7;color:#24292e;"
        "font-family:Menlo,Consolas,monospace;margin:18px 0;white-space:pre;"
    ),
    "code": (
        "font-family:Menlo,Consolas,monospace;background:#f2f3f5;color:#c7254e;"
        "padding:2px 6px;border-radius:4px;font-size:14px;"
    ),
    "blockquote": (
        "margin:20px 0;padding:12px 16px;border-left:4px solid #c9cdd4;background:#f7f7f7;"
        "color:#595959;font-size:15px;line-height:1.8;border-radius:0 6px 6px 0;"
    ),
    "img": "max-width:100%;height:auto;display:block;margin:0 auto;border-radius:8px;box-shadow:0 2px 12px rgba(0,0,0,.08);",
    "figcaption": "font-size:13px;line-height:1.6;color:#8c8c8c;text-align:center;margin:8px 0 18px;letter-spacing:.2px;",
    "ul": "margin:16px 0;padding-left:24px;color:#3f3f3f;",
    "ol": "margin:16px 0;padding-left:24px;color:#3f3f3f;",
    "li": "font-size:16px;line-height:1.9;margin:8px 0;color:#3f3f3f;",
    "a": "color:#576b95;text-decoration:none;border-bottom:1px solid rgba(87,107,149,.45);word-break:break-all;",
    "hr": "border:0;border-top:1px dashed #d1d5db;margin:28px 0;",
    "table": "border-collapse:collapse;width:100%;margin:16px 0;font-size:14px;",
    "th": (
        "border:1px solid #e5e7eb;padding:8px 10px;text-align:left;vertical-align:top;"
        "background:#f7f7f7;color:#1f2937;font-weight:600;"
    ),
    "td": "border:1px solid #e5e7eb;padding:8px 10px;text-align:left;vertical-align:top;color:#3f3f3f;",
}

_WECHAT_PRE_CODE_STYLE = "font-family:Menlo,Consolas,monospace;background:transparent;padding:0;color:inherit;font-size:13px;"

_ZHIHU_STYLES = {
    "section": (
        "font-size:15px;line-height:1.8;color:#121212;word-break:break-word;"
        "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;"
    ),
    "h1": "font-size:24px;font-weight:700;line-height:1.4;color:#121212;margin:0 0 20px;",
    "h2": (
        "font-size:20px;font-weight:700;line-height:1.5;color:#121212;"
        "margin:28px 0 14px;padding-bottom:6px;border-bottom:1px solid #ebebeb;"
    ),
    "h3": "font-size:17px;font-weight:700;line-height:1.5;color:#121212;margin:22px 0 10px;",
    "h4": "font-size:16px;font-weight:700;line-height:1.5;color:#121212;margin:18px 0 8px;",
    "p": "font-size:15px;line-height:1.8;margin:14px 0;color:#121212;",
    "pre": (
        "background:#f6f8fa;border:1px solid #ebebeb;border-radius:6px;"
        "padding:12px 14px;overflow-x:auto;font-size:13px;line-height:1.6;color:#24292e;"
        "font-family:Menlo,Consolas,monospace;margin:16px 0;"
    ),
    "code": (
        "font-family:Menlo,Consolas,monospace;background:#f6f8fa;color:#d6336c;"
        "padding:2px 5px;border-radius:4px;font-size:90%;"
    ),
    "blockquote": (
        "margin:16px 0;padding:10px 14px;border-left:3px solid #0066ff;"
        "background:#f6f6f6;color:#646464;font-size:15px;"
    ),
    "img": "max-width:100%;height:auto;display:block;margin:16px auto;border-radius:4px;",
    "figcaption": "font-size:13px;line-height:1.6;color:#8c8c8c;text-align:center;margin:6px 0 14px;",
    "ul": "margin:12px 0;padding-left:22px;",
    "ol": "margin:12px 0;padding-left:22px;",
    "li": "font-size:15px;line-height:1.8;margin:6px 0;color:#121212;",
    "a": "color:#0066ff;text-decoration:none;word-break:break-all;",
    "hr": "border:0;border-top:1px solid #ebebeb;margin:24px 0;",
    "table": "border-collapse:collapse;width:100%;margin:16px 0;font-size:14px;",
    "th": (
        "border:1px solid #ebebeb;padding:8px 10px;text-align:left;vertical-align:top;"
        "background:#f6f8fa;color:#121212;font-weight:600;"
    ),
    "td": "border:1px solid #ebebeb;padding:8px 10px;text-align:left;vertical-align:top;color:#121212;",
}

_ZHIHU_PRE_CODE_STYLE = "font-family:Menlo,Consolas,monospace;background:transparent;padding:0;color:inherit;font-size:13px;"

_INLINE_STYLE_MODES: dict[str, tuple[dict[str, str], str]] = {
    "wechat": (_WECHAT_STYLES, _WECHAT_PRE_CODE_STYLE),
    "zhihu": (_ZHIHU_STYLES, _ZHIHU_PRE_CODE_STYLE),
}


def _inline_style(tag: str, extra: str = "", *, styles: dict[str, str] | None = None) -> str:
    style = (styles or _WECHAT_STYLES).get(tag, "")
    return f' style="{style}{extra}"' if style else (f' style="{extra}"' if extra else "")


def render_blocks_html(
    blocks: list[Block],
    *,
    mode: str = "document",
    image_map: dict[str, str] | None = None,
    heading_offset: int = 0,
    theme: Theme | str = DEFAULT_THEME,
    article_type: str = "",
) -> str:
    inline_mode = mode in _INLINE_STYLE_MODES
    wechat = mode == "wechat"
    wp = mode == "wordpress"
    base_styles, pre_code_style = _INLINE_STYLE_MODES.get(
        mode, (_WECHAT_STYLES, _WECHAT_PRE_CODE_STYLE)
    )
    t = resolve_theme(theme)
    styles = themed_styles(base_styles, mode, t) if inline_mode else base_styles
    if inline_mode:
        for tag, declarations in layout_declarations(t, article_type).items():
            styles[tag] = merge_inline_style(styles.get(tag, ""), declarations)
    brand_layout = t.brand_layout
    parts: list[str] = []

    def styled(tag: str, attrs_extra: str = "") -> str:
        if inline_mode:
            return _inline_style(tag, attrs_extra, styles=styles)
        return f' class="{tag}"' if wp else ""

    def render_children(children: list[Block]) -> str:
        if not children:
            return ""
        return render_blocks_html(
            children,
            mode=mode,
            image_map=image_map,
            heading_offset=heading_offset,
            theme=theme,
            article_type=article_type,
        )

    link_style = (
        f"color:{t.link_color};word-break:break-all;"
        if inline_mode and (t.key != "default" or t.is_custom)
        else ""
    )
    ref_color = t.muted_color if t.key != "default" else "#6b7280"
    ref_size = t.quote_font_size if t.key != "default" else "14px"
    reference_mode = False
    for block in blocks:
        if brand_layout and block.brand_role:
            rendered = _render_brand_block(
                block,
                mode=mode,
                styles=styles,
                theme=t,
                article_type=article_type,
            )
            if rendered:
                parts.append(rendered)
            continue
        if block.kind == "heading":
            reference_mode = (
                block.level in (2, 3, 4)
                and block.text.strip().rstrip("：:") in REFERENCE_HEADINGS
            )
            tag = f"h{max(1, min(6, block.level + heading_offset))}"
            inner = inline_html(
                block.text,
                image_map=image_map,
                image_style=styles["img"] if inline_mode else "",
                link_style=link_style,
            )
            parts.append(f"<{tag}{styled(tag)}>{inner}</{tag}>")
        elif block.kind == "paragraph":
            inner = inline_html(
                block.text,
                image_map=image_map,
                image_style=styles["img"] if inline_mode else "",
                link_style=link_style,
            )
            parts.append(f"<p{styled('p')}>{inner}</p>")
        elif block.kind == "code":
            code = html_lib.escape(block.text)
            lang_attr = f' class="language-{html_lib.escape(block.lang, quote=True)}"' if (block.lang and not inline_mode) else ""
            if inline_mode:
                code_style = f' style="{pre_code_style}"'
            else:
                code_style = ""
            parts.append(
                f'<pre{styled("pre")}><code{lang_attr}{code_style}>{code}</code></pre>'
            )
        elif block.kind == "quote":
            inner_md: ParsedMarkdown | None = block.items[0] if block.items else None
            if isinstance(inner_md, ParsedMarkdown):
                inner_html = render_blocks_html(
                    inner_md.blocks,
                    mode=mode,
                    image_map=image_map,
                    heading_offset=heading_offset,
                    theme=theme,
                    article_type=article_type,
                )
            else:
                inner_html = inline_html(block.text, image_map=image_map, link_style=link_style)
            parts.append(f"<blockquote{styled('blockquote')}>{inner_html}</blockquote>")
        elif block.kind == "list":
            tag = "ol" if block.ordered else "ul"
            ref_attr = ' data-mf-ref="1"' if reference_mode else ""
            ref_extra = (
                f"font-size:{ref_size};line-height:1.75;color:{ref_color};margin:6px 0;"
                if reference_mode
                else ""
            )
            items_html = []
            for item in block.items:
                inner = inline_html(
                    item,
                    image_map=image_map,
                    image_style=styles["img"] if inline_mode else "",
                    link_style=link_style,
                )
                items_html.append(f"<li{styled('li', ref_extra)}>{inner}</li>")
            parts.append(
                f"<{tag}{styled(tag, 'margin:12px 0;' if reference_mode else '')}{ref_attr}>"
                + "".join(items_html)
                + f"</{tag}>"
            )
        elif block.kind == "image":
            src = _image_src(block.url, image_map)
            alt = html_lib.escape(block.alt, quote=True)
            src_escaped = html_lib.escape(src, quote=True)
            caption = block.alt.strip() if is_meaningful_alt(block.alt) else ""
            caption_html = ""
            if caption:
                if inline_mode:
                    caption_html = (
                        f'<figcaption{_inline_style("figcaption", styles=styles)}>'
                        f"{html_lib.escape(caption)}</figcaption>"
                    )
                else:
                    caption_html = f"<figcaption>{html_lib.escape(caption)}</figcaption>"
            if inline_mode:
                img_style = _inline_style("img", styles=styles)
                margin = "20px 0" if wechat else "16px 0"
                parts.append(
                    f'<figure style="margin:{margin};text-align:center;">'
                    f'<img src="{src_escaped}" alt="{alt}"{img_style}/>{caption_html}</figure>'
                )
            elif wp:
                parts.append(
                    '<figure class="wp-block-image">'
                    f'<img src="{src_escaped}" alt="{alt}" class="wp-image"/>'
                    f"{caption_html}</figure>"
                )
            else:
                parts.append(
                    f'<figure class="image"><img src="{src_escaped}" alt="{alt}"/>{caption_html}</figure>'
                )
        elif block.kind == "block":
            # 结构化扩展块：预览/通用/公众号/知乎/WordPress 均支持，变体来自解析白名单
            variant = block.variant if block.variant in BLOCK_VARIANTS else "info"
            label = BLOCK_LABELS.get(variant, "提示")
            children = block.children or parse_markdown(block.text).blocks
            inner_html = render_children(children)
            if inline_mode:
                style = block_style(theme, variant, article_type=article_type)
                container_style = "".join(
                    f"{key}:{value};" for key, value in style["container"].items() if value
                )
                title_style = "".join(
                    f"{key}:{value};" for key, value in style["title"].items() if value
                )
                body_style = "".join(
                    f"{key}:{value};" for key, value in style["body"].items() if value
                )
                parts.append(
                    f'<section data-mf-block="{variant}" style="{container_style}">'
                    f'<p style="{title_style}">{html_lib.escape(label)}</p>'
                    f'<section style="{body_style}">{inner_html}</section>'
                    "</section>"
                )
            else:
                # WordPress / 通用文档：语义化结构 + class，样式由独立 CSS 提供
                parts.append(
                    f'<aside class="mf-block mf-block-{variant}" data-block="{variant}" role="note">'
                    f'<p class="mf-block-title">{html_lib.escape(label)}</p>'
                    f'<div class="mf-block-body">{inner_html}</div>'
                    "</aside>"
                )
        elif block.kind == "hr":
            parts.append(f"<hr{styled('hr')}>")
        elif block.kind == "table":
            if not block.rows:
                continue
            if inline_mode:
                head_html = "".join(
                    f"<th{_inline_style('th', styles=styles)}>{inline_html(cell, image_map=image_map)}</th>"
                    for cell in block.rows[0]
                )
                body_rows = []
                for row in block.rows[1:]:
                    cells = "".join(
                        f"<td{_inline_style('td', styles=styles)}>{inline_html(cell, image_map=image_map)}</td>"
                        for cell in row
                    )
                    body_rows.append(f"<tr>{cells}</tr>")
                table = (
                    f"<table{_inline_style('table', styles=styles)}><thead><tr>{head_html}</tr></thead>"
                    f"<tbody>{''.join(body_rows)}</tbody></table>"
                )
            else:
                head_html = "".join(
                    f"<th>{inline_html(cell, image_map=image_map)}</th>" for cell in block.rows[0]
                )
                body_rows = []
                for row in block.rows[1:]:
                    cells = "".join(f"<td>{inline_html(cell, image_map=image_map)}</td>" for cell in row)
                    body_rows.append(f"<tr>{cells}</tr>")
                table = f"<table><thead><tr>{head_html}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>"
            if inline_mode:
                table = f'<section style="overflow-x:auto;">{table}</section>'
            parts.append(table)
    return "\n".join(parts)


_REFERENCE_HEADING_TEXT = "参考来源"


def _brand_text_present(blocks: list[Block], text: str) -> bool:
    """正文已出现与品牌配置完全一致的开场文字时，不重复插入。"""
    normalized = re.sub(r"\s+", "", text or "")
    if not normalized:
        return False
    for block in blocks:
        if block.kind in ("paragraph", "quote") and normalized in re.sub(
            r"\s+", "", block.text or ""
        ):
            return True
    return False


def decorate_brand_blocks(
    blocks: list[Block], *, theme: Theme
) -> list[Block]:
    """按主题 Token 生成结构化品牌块。

    设计约束：
    - 品牌块只由结构化配置（theme.brand_*）控制，绝不依赖正文自然语言匹配；
    - 不修改、不覆盖任何正文段落、事实、图片、链接或参考来源；
    - 结尾块位于参考来源之前，保证参考来源始终是文章末尾且不被覆盖。
    """
    t = resolve_theme(theme)
    if not t.brand_layout:
        return list(blocks)
    decorated: list[Block] = []
    section_no = 0
    reference_index: int | None = None

    for index, block in enumerate(blocks):
        if block.kind == "heading" and block.level == 2:
            is_reference = block.text.strip().rstrip("：:") == _REFERENCE_HEADING_TEXT
            if is_reference and reference_index is None:
                reference_index = index
                decorated.append(replace(block, brand_role="references_heading"))
                continue
            if not is_reference:
                section_no += 1
                decorated.append(
                    replace(
                        block,
                        brand_role="section_heading",
                        brand_index=section_no,
                        brand_meta={"style": t.brand_heading_style},
                    )
                )
                continue
        elif block.kind == "heading" and block.level == 3:
            decorated.append(replace(block, brand_role="sub_heading"))
            continue
        decorated.append(block)

    # 1) 作者开场：仅由显式配置控制，且不与正文已有内容重复
    author_intro: Block | None = None
    if t.brand_author_style != "off" and t.brand_author_text:
        if not _brand_text_present(blocks, t.brand_author_text):
            author_intro = Block(
                kind="paragraph",
                brand_role="author_intro",
                text=t.brand_author_text,
                brand_meta={"style": t.brand_author_style},
            )
    if author_intro is not None:
        decorated.insert(0, author_intro)

    # 2) 分隔符：默认留白（无额外节点）；仅在显式选择细线/品牌标记时插入一次
    if t.brand_divider_style in ("hairline", "mark"):
        divider = Block(
            kind="hr",
            brand_role="brand_divider",
            brand_meta={"style": t.brand_divider_style},
        )
        insert_at = 1 if author_intro is not None else 0
        decorated.insert(insert_at, divider)

    # 3) 文末区域：未开启时不自动插入；参考来源始终保留在最后
    if t.brand_ending_style != "none":
        ending = Block(
            kind="paragraph",
            brand_role="ending",
            text=t.brand_ending_text or t.brand_follow_text,
            brand_meta={"style": t.brand_ending_style},
        )
        # 参考来源 heading 在 decorated 中的位置（作者开场/分隔符已插入，需重新定位）
        ref_pos = next(
            (i for i, b in enumerate(decorated) if b.brand_role == "references_heading"),
            None,
        )
        if ref_pos is not None:
            decorated.insert(ref_pos, ending)
        else:
            decorated.append(ending)
    return decorated


def _style_string(declarations: dict[str, str]) -> str:
    return "".join(f"{prop}:{value};" for prop, value in declarations.items())


def _render_brand_block(
    block: Block,
    *,
    mode: str,
    styles: dict[str, str],
    theme: Theme,
    article_type: str = "",
) -> str:
    """把结构化品牌块渲染为内联样式：预览文档与公众号 HTML 使用完全相同的声明。"""
    t = resolve_theme(theme)
    role = block.brand_role
    meta = block.brand_meta
    token_styles = theme_inline_styles(t, _WECHAT_STYLES, mode)
    layout_overrides = layout_declarations(t, article_type)
    for tag in ("h2", "h3", "p"):
        if tag in layout_overrides:
            token_styles[tag] = merge_inline_style(
                token_styles.get(tag, ""), layout_overrides[tag]
            )
    label = html_lib.escape(t.brand_label or "小奏技术")

    if role == "section_heading":
        inner = inline_html(block.text)
        heading_style = meta.get("style", t.brand_heading_style)
        prefix = ""
        if heading_style == "numbered":
            prefix = (
                f'<span style="color:{t.accent};font-size:{t.quote_font_size};'
                f'font-weight:{t.heading_weight};margin-right:8px;">'
                f"{block.brand_index:02d}</span>"
            )
        return (
            f'<h2 data-mf-brand="section" style="{token_styles["h2"]}">'
            f"{prefix}{inner}</h2>"
        )
    if role == "sub_heading":
        inner = inline_html(block.text)
        return (
            f'<h3 data-mf-brand="sub" style="{token_styles["h3"]}">'
            f"{inner}</h3>"
        )
    if role == "references_heading":
        inner = inline_html(block.text)
        ref_style = {
            "margin": f"{t.heading_spacing} 0 14px",
            "padding": "12px 0 0",
            "border-top": f"1px solid {t.border_color}",
            "color": t.muted_color,
            "font-size": t.h3_size,
            "font-weight": t.heading_weight,
            "line-height": "1.5",
        }
        return f'<h2 data-mf-brand="references" style="{_style_string(ref_style)}">{inner}</h2>'
    if role == "author_intro":
        safe_text = html_lib.escape(block.text)
        if meta.get("style") == "emphasis":
            inner_style = {
                "margin": f"{t.paragraph_spacing} 0",
                "padding": "10px 0 10px 12px",
                "border-left": f"2px solid {t.accent}",
                "background": t.quote_bg,
                "color": t.text_color,
                "font-size": t.quote_font_size,
                "line-height": t.line_height,
            }
            return (
                '<section data-mf-brand="author" '
                f'style="{_style_string(inner_style)}">'
                f'<p style="margin:0;color:inherit;font-size:inherit;line-height:inherit;">'
                f"{safe_text}</p></section>"
            )
        inner_style = {
            "margin": f"{t.paragraph_spacing} 0",
            "color": t.muted_color,
            "font-size": t.quote_font_size,
            "line-height": t.line_height,
            "text-align": t.align,
        }
        return (
            f'<p data-mf-brand="author" style="{_style_string(inner_style)}">'
            f"{safe_text}</p>"
        )
    if role == "brand_divider":
        if meta.get("style") == "mark":
            return (
                '<section data-mf-brand="divider" style="text-align:center;'
                f'margin:{t.heading_spacing} 0;">'
                f'<span style="display:inline-block;width:24px;height:2px;background:{t.accent};'
                'font-size:0;line-height:0;"></span></section>'
            )
        return (
            '<section data-mf-brand="divider" '
            f'style="margin:{t.heading_spacing} 0;border-top:1px solid {t.border_color};'
            'font-size:0;line-height:0;">&nbsp;</section>'
        )
    if role == "ending":
        ending_style = meta.get("style", t.brand_ending_style)
        # 用户配置的结尾文字优先，其次关注引导，最后按风格给极简默认文案
        custom_text = block.text.strip()
        if custom_text:
            body_text = html_lib.escape(custom_text)
        elif ending_style == "signature":
            body_text = label
        elif ending_style == "follow":
            body_text = "觉得文章有用，欢迎点赞、在看与关注"
        else:
            body_text = html_lib.escape(t.brand_follow_text or "觉得文章有用，欢迎点赞、在看与关注")
        if ending_style == "card":
            container = {
                "margin": f"{t.heading_spacing} 0 0",
                "padding": "14px 16px",
                "background": t.quote_bg,
                "border": f"1px solid {t.border_color}",
                "border-radius": t.code_border_radius,
            }
            title = {
                "margin": "0 0 6px",
                "color": t.heading_color,
                "font-size": t.quote_font_size,
                "font-weight": t.heading_weight,
            }
            body = {
                "margin": "0",
                "color": t.muted_color,
                "font-size": t.quote_font_size,
                "line-height": t.line_height,
            }
            return (
                f'<section data-mf-brand="ending" style="{_style_string(container)}">'
                f'<p style="{_style_string(title)}">{label}</p>'
                f'<p style="{_style_string(body)}">{body_text}</p></section>'
            )
        container = {
            "margin": f"{t.heading_spacing} 0 0",
            "padding": "12px 0 0",
            "border-top": f"1px solid {t.border_color}",
            "font-size": t.quote_font_size,
            "line-height": t.line_height,
        }
        if ending_style == "follow":
            inner = (
                f'<span style="color:{t.accent};font-weight:{t.heading_weight};">{label}</span>'
                f'<span style="color:{t.muted_color};"> · {body_text}</span>'
            )
        else:
            inner = f'<span style="color:{t.muted_color};">{label} · {body_text}</span>'
        return (
            f'<section data-mf-brand="ending" style="{_style_string(container)}">'
            f"{inner}</section>"
        )
    return ""


def render_wechat_html(
    markdown: str,
    *,
    image_map: dict[str, str] | None = None,
    theme: Theme | str = DEFAULT_THEME,
    article_type: str = "",
) -> str:
    parsed = parse_markdown(markdown)
    t = resolve_theme(theme)
    blocks = decorate_brand_blocks(parsed.blocks, theme=t)
    inner = render_blocks_html(
        blocks, mode="wechat", image_map=image_map, theme=t, article_type=article_type
    )
    styles = themed_styles(_WECHAT_STYLES, "wechat", t)
    return (
        f'<section id="mediaflow-wechat-content"'
        f"{_inline_style('section', styles=styles)}>{inner}</section>"
    )


def render_zhihu_html(
    markdown: str,
    *,
    image_map: dict[str, str] | None = None,
    theme: Theme | str = DEFAULT_THEME,
    article_type: str = "",
) -> str:
    parsed = parse_markdown(markdown)
    inner = render_blocks_html(
        parsed.blocks, mode="zhihu", image_map=image_map, theme=theme, article_type=article_type
    )
    styles = themed_styles(_ZHIHU_STYLES, "zhihu", theme)
    return (
        f'<section id="mediaflow-zhihu-content"'
        f"{_inline_style('section', styles=styles)}>{inner}</section>"
    )


def render_wordpress_html(
    markdown: str,
    *,
    image_map: dict[str, str] | None = None,
    theme: Theme | str = DEFAULT_THEME,
    article_type: str = "",
) -> str:
    parsed = parse_markdown(markdown)
    theme_key = resolve_theme(theme).key
    body = render_blocks_html(
        parsed.blocks, mode="wordpress", image_map=image_map, article_type=article_type
    )
    return f'<div class="mf-wp mf-theme-{theme_key}">{body}</div>'


def render_standalone_html(
    title: str,
    markdown: str,
    *,
    image_map: dict[str, str] | None = None,
    theme: Theme | str = DEFAULT_THEME,
    article_type: str = "",
) -> str:
    parsed = parse_markdown(markdown)
    t = resolve_theme(theme)
    theme_key = t.key
    blocks = decorate_brand_blocks(parsed.blocks, theme=t)
    body = render_blocks_html(
        blocks, mode="document", image_map=image_map, theme=t, article_type=article_type
    )
    safe_title = html_lib.escape(title or "未命名文章")
    extra_css = "\n".join(
        part for part in (theme_doc_css(t), layout_doc_css(t, article_type), _MOBILE_READING_CSS) if part
    )
    theme_css = f"<style>\n{extra_css}\n</style>\n" if extra_css else ""
    block_css = block_doc_css(t, article_type=article_type)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{safe_title}</title>\n<style>\n{_DOC_CSS}\n</style>\n{theme_css}"
        f"<style>\n{block_css}\n</style>\n</head>\n"
        '<body class="mf-theme-' + theme_key + '">\n<article>\n'
        f"<h1>{safe_title}</h1>\n{body}\n</article>\n</body>\n</html>\n"
    )


_MOBILE_READING_CSS = """
@media (max-width: 420px){
.mf-canvas{padding:18px 14px 28px;}
article h1,article h2,article h3{overflow-wrap:anywhere;word-break:break-word;}
article pre,article blockquote,article table{max-width:100%;box-sizing:border-box;}
article pre{overflow-x:auto;-webkit-overflow-scrolling:touch;}
article img{max-width:100%;height:auto;}
article table{display:block;overflow-x:auto;}
article figcaption{font-size:12px;}
}
""".strip()


def render_preview_document(
    title: str,
    platform: str,
    platform_html: str,
    *,
    theme: Theme | str = DEFAULT_THEME,
    text: str = "",
    article_type: str = "",
) -> str:
    """编辑器/发布中心共用的预览文档：iframe srcDoc 直接加载，样式不外泄。

    预览只消费平台渲染结果（platform_html / text），不重新解释 Markdown，
    因此「预览看到的」与「复制/发布出去的」是同一份渲染产物。
    """
    t = resolve_theme(theme)
    safe_title = html_lib.escape(title or "")
    plain = html_lib.escape(text or "")
    show_title = bool(safe_title) and platform not in ("twitter", "xiaohongshu")
    title_html = f'<h1 class="mf-title">{safe_title}</h1>' if show_title else ""
    body_html = platform_html if platform_html else f'<pre class="mf-plain">{plain}</pre>'
    wp_css = """
.mf-wp h1,.mf-wp h2,.mf-wp h3,.mf-wp h4{font-weight:700;line-height:1.4;margin:1.3em 0 .6em}
.mf-wp h1{font-size:1.7em;border-bottom:1px solid #e5e7eb;padding-bottom:.3em}
.mf-wp h2{font-size:1.35em}
.mf-wp h3{font-size:1.15em}
.mf-wp p{margin:.85em 0}
.mf-wp a{text-decoration:underline;word-break:break-all}
.mf-wp blockquote{margin:1.1em 0;padding:.6em 1em;border-left:4px solid #93c5fd;background:#f8fafc;color:#475569}
.mf-wp pre{background:#0f172a;color:#e2e8f0;padding:14px 16px;border-radius:8px;overflow-x:auto;font-size:13px}
.mf-wp code{font-family:Menlo,Consolas,monospace;background:#f1f5f9;padding:.15em .35em;border-radius:4px}
.mf-wp pre code{background:transparent;color:inherit;padding:0}
.mf-wp img{max-width:100%;height:auto;display:block;margin:1em auto}
.mf-wp ul,.mf-wp ol{padding-left:1.7em;margin:.8em 0}
.mf-wp table{border-collapse:collapse;width:100%;margin:1em 0;font-size:.94em}
.mf-wp th,.mf-wp td{border:1px solid #e5e7eb;padding:8px 10px;text-align:left}
.mf-wp th{background:#f8fafc}
""".strip()
    wp_css = wp_css + "\n" + wp_block_css(t)
    custom_theme_css = ""
    if t.is_custom or t.brand_layout:
        extra_doc = "\n".join(
            part for part in (theme_doc_css(t), layout_doc_css(t, article_type)) if part
        )
        extra_blocks = block_doc_css(t, article_type=article_type)
        custom_theme_css = (
            f"\n{extra_doc}\n"
            f".mf-canvas{{background:{t.canvas_bg};}}\n"
            f".mf-wp h1,.mf-wp h2,.mf-wp h3,.mf-wp h4{{color:{t.heading_color};"
            f"font-family:{t.heading_font};font-weight:{t.heading_weight};}}\n"
            f".mf-wp h1{{font-size:{t.h1_size};}}\n"
            f".mf-wp h2{{font-size:{t.h2_size};}}\n"
            f".mf-wp h3{{font-size:{t.h3_size};}}\n"
            f".mf-wp p,.mf-wp li{{color:{t.text_color};font-size:{t.body_font_size};line-height:{t.line_height};}}\n"
            f".mf-wp blockquote{{border-left-color:{t.quote_border_color or t.accent};"
            f"background:{t.quote_bg};color:{t.quote_color};}}\n"
            f".mf-wp a{{color:{t.link_color};}}\n"
            f".mf-wp code{{background:{t.code_bg};color:{t.code_color};border-radius:{t.code_border_radius};}}\n"
            f".mf-wp pre{{background:{t.code_bg};color:{t.code_color};border-radius:{t.code_border_radius};}}\n"
            f"{extra_blocks}"
        )
    brand_title_css = ""
    if t.brand_layout:
        brand_title_css = (
            f"\n.mf-title{{padding:0 0 14px;margin:0 0 {t.heading_spacing};"
            f"border-bottom:1px solid {t.border_color};"
            f"font-size:{t.article_title_size};letter-spacing:{t.letter_spacing};}}\n"
        )
    css = f"""
*{{box-sizing:border-box}}
html,body{{margin:0;padding:0;background:{t.page_bg};}}
body{{font-family:{t.font_family};-webkit-font-smoothing:antialiased;}}
.mf-canvas{{width:100%;max-width:{t.max_width};margin:0 auto;padding:26px 22px 40px;
background:{t.canvas_bg};min-height:100vh;}}
.mf-title{{font-family:{t.heading_font};font-size:22px;font-weight:700;line-height:1.4;
color:{t.heading_color};margin:0 0 20px;text-align:center;}}
.mf-plain{{white-space:pre-wrap;word-break:break-word;font-family:{t.font_family};
font-size:15px;line-height:1.9;color:{t.text_color};margin:0;}}
{brand_title_css}{wp_css}{custom_theme_css}
{_MOBILE_READING_CSS}
""".strip()
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{safe_title or '文章预览'}</title>\n<style>\n{css}\n</style>\n</head>\n"
        f'<body class="mf-theme-{t.key} mf-platform-{html_lib.escape(platform, quote=True)}">\n'
        f'<div class="mf-canvas">{title_html}{body_html}</div>\n</body>\n</html>\n'
    )


def render_plain_text(title: str, markdown: str) -> str:
    """Markdown → 纯文本：保留段落/标题/列表/引用/代码结构，去掉全部 Markdown 标记。"""
    parsed = parse_markdown(markdown)
    lines: list[str] = []
    if title.strip():
        lines.extend([title.strip(), ""])

    def _render_blocks(blocks: list[Block], indent: str = "") -> None:
        for block in blocks:
            if block.kind == "heading":
                lines.extend([inline_text(block.text), ""])
            elif block.kind == "paragraph":
                lines.extend([inline_text(block.text), ""])
            elif block.kind == "code":
                lines.append(f"[代码块{(' ' + block.lang) if block.lang else ''}]")
                lines.extend(block.text.split("\n"))
                lines.append("")
            elif block.kind == "quote":
                inner = block.items[0] if block.items else None
                if isinstance(inner, ParsedMarkdown) and inner.blocks:
                    for sub in inner.blocks:
                        if sub.kind in ("heading", "paragraph"):
                            lines.append(f"> {inline_text(sub.text)}")
                        elif sub.kind == "code":
                            lines.extend(f"> {row}" for row in sub.text.split("\n"))
                        elif sub.kind == "list":
                            for idx, item in enumerate(sub.items, start=1):
                                prefix = f"{idx}. " if sub.ordered else "- "
                                lines.append(f"> {prefix}{inline_text(item)}")
                        elif sub.kind == "image":
                            lines.append(f"> [图片：{sub.alt or sub.url}]")
                else:
                    quote_marks = [
                        f"> {inline_text(row)}" for row in block.text.split("\n") if row.strip()
                    ]
                    lines.extend(quote_marks or [f"> {inline_text(block.text)}"])
                lines.append("")
            elif block.kind == "list":
                for idx, item in enumerate(block.items, start=1):
                    prefix = f"{idx}. " if block.ordered else "- "
                    lines.append(prefix + inline_text(item))
                lines.append("")
            elif block.kind == "image":
                lines.append(f"[图片：{block.alt or block.url}]")
                lines.append("")
            elif block.kind == "table":
                for row in block.rows:
                    lines.append(" | ".join(inline_text(cell) for cell in row))
                lines.append("")
            elif block.kind == "hr":
                lines.append("----------------")
                lines.append("")
            elif block.kind == "block":
                variant = block.variant if block.variant in BLOCK_LABELS else "info"
                lines.append(f"【{BLOCK_LABELS.get(variant, '提示')}】")
                inner_blocks = block.children or parse_markdown(block.text).blocks
                _render_blocks(inner_blocks)

    _render_blocks(parsed.blocks)
    return "\n".join(lines).strip() + "\n"


# ---------------------------------------------------------------------------
# Twitter / X 文本与加权长度
# ---------------------------------------------------------------------------


_TWITTER_URL_RE = re.compile(r"https?://[^\s\u3000-\u303F\uFF00-\uFFEF]+")
_ZWJ = "\u200d"
_VS16 = "\ufe0f"
_VS15 = "\ufe0e"


def _is_emoji_codepoint(cp: int) -> bool:
    """常见 Emoji 码点（按 X 口径整簇计 2，不按码点逐个累加）。"""
    return (
        0x1F000 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x2B00 <= cp <= 0x2BFF
        or 0x2190 <= cp <= 0x21FF
        or 0x2300 <= cp <= 0x23FF
        or 0x25A0 <= cp <= 0x25FF
        or 0x2934 <= cp <= 0x2935
        or cp
        in (
            0x00A9,
            0x00AE,
            0x203C,
            0x2049,
            0x2122,
            0x2139,
            0x3030,
            0x303D,
            0x3297,
            0x3299,
        )
    )


def _is_regional_indicator(cp: int) -> bool:
    return 0x1F1E6 <= cp <= 0x1F1FF


def _is_skin_tone(cp: int) -> bool:
    return 0x1F3FB <= cp <= 0x1F3FF


def _is_tag_char(cp: int) -> bool:
    return 0xE0020 <= cp <= 0xE007F


def _is_cjk_wide(cp: int) -> bool:
    return (
        0x1100 <= cp <= 0x115F
        or 0x2E80 <= cp <= 0xA4CF
        or 0xAC00 <= cp <= 0xD7A3
        or 0xF900 <= cp <= 0xFAFF
        or 0xFE30 <= cp <= 0xFE4F
        or 0xFF00 <= cp <= 0xFF60
        or 0xFFE0 <= cp <= 0xFFE6
    )


def twitter_weighted_length(text: str) -> int:
    """X 的长度口径近似：URL 统一按 23 计；CJK/全角计 2；Emoji 簇（含肤色/ZWJ/国旗）计 2；其余计 1。"""
    value = text or ""
    urls = _TWITTER_URL_RE.findall(value)
    for url in urls:
        value = value.replace(url, "", 1)
    weight = 23 * len(urls)
    index = 0
    length = len(value)
    while index < length:
        char = value[index]
        code = ord(char)
        # 数字/星号/# 的 keycap 组合（1️⃣ 等）
        if char in "#*0123456789":
            cursor = index + 1
            if cursor < length and value[cursor] == _VS16:
                cursor += 1
            if cursor < length and value[cursor] == "\u20e3":
                weight += 2
                index = cursor + 1
                continue
        # 国旗：两个区域指示符组合为一个 Emoji
        if _is_regional_indicator(code):
            cursor = index + 1
            if cursor < length and _is_regional_indicator(ord(value[cursor])):
                cursor += 1
            weight += 2
            index = cursor
            continue
        # Emoji 簇：基础 Emoji + 变体选择符/肤色/标签/ZWJ 连续组合
        if _is_emoji_codepoint(code):
            cursor = index + 1
            while cursor < length:
                nxt = value[cursor]
                nxt_code = ord(nxt)
                if nxt in (_VS16, _VS15) or _is_skin_tone(nxt_code) or _is_tag_char(nxt_code):
                    cursor += 1
                elif (
                    nxt == _ZWJ
                    and cursor + 1 < length
                    and (
                        _is_emoji_codepoint(ord(value[cursor + 1]))
                        or _is_regional_indicator(ord(value[cursor + 1]))
                        or value[cursor + 1] in "#*0123456789"
                    )
                ):
                    cursor += 2
                else:
                    break
            weight += 2
            index = cursor
            continue
        if _is_cjk_wide(code):
            weight += 2
        else:
            weight += 1
        index += 1
    return weight


def _strip_images_for_twitter(markdown: str) -> str:
    parsed = parse_markdown(markdown)

    def _collect(blocks: list[Block]) -> list[str]:
        lines: list[str] = []
        for block in blocks:
            if block.kind in ("image", "hr"):
                continue
            if block.kind == "heading":
                lines.append(inline_text(block.text))
            elif block.kind == "paragraph":
                lines.append(inline_text(block.text))
            elif block.kind == "list":
                for idx, item in enumerate(block.items, start=1):
                    prefix = f"{idx}. " if block.ordered else "• "
                    lines.append(prefix + inline_text(item))
            elif block.kind == "quote":
                inner = parse_markdown(block.text)
                lines.append(
                    "“" + " ".join(inline_text(b.text) for b in inner.blocks if b.text) + "”"
                )
            elif block.kind == "code":
                lines.append(re.sub(r"\s+", " ", block.text).strip()[:120])
            elif block.kind == "table":
                for row in block.rows:
                    lines.append(" | ".join(inline_text(cell) for cell in row))
            elif block.kind == "block":
                variant = block.variant if block.variant in BLOCK_LABELS else "info"
                lines.append(f"【{BLOCK_LABELS.get(variant, '提示')}】")
                lines.extend(
                    _collect(block.children or parse_markdown(block.text).blocks)
                )
        return lines

    lines = _collect(parsed.blocks)
    text = "\n".join(line.strip() for line in lines if line.strip())
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def render_twitter_text(title: str, markdown: str) -> str:
    body = _strip_images_for_twitter(markdown)
    title_clean = inline_text(title).strip()
    if not title_clean:
        return body
    if not body:
        return title_clean
    if body.startswith(title_clean):
        return body
    return f"{title_clean}\n\n{body}"


# ---------------------------------------------------------------------------
# 平台格式化入口（预览与发布共用）
# ---------------------------------------------------------------------------


def _with_markdown_report(result: dict[str, Any], analysis: dict[str, Any]) -> dict[str, Any]:
    """把规范化/结构校验/图片校验报告附加到平台格式化结果（预览与发布共用）。"""
    normalization = analysis["normalization"]
    result["markdown_original"] = normalization["original"]
    result["normalized_markdown"] = analysis["normalized_markdown"]
    result["render_markdown"] = analysis["render_markdown"]
    result["normalization"] = normalization
    result["structure"] = analysis["structure"]
    result["image_report"] = analysis["image_report"]
    result["reference_report"] = analysis.get("reference_report") or {}
    return result


def format_for_platform(
    platform: str,
    title: str,
    markdown: str,
    *,
    image_map: dict[str, str] | None = None,
    options: dict | None = None,
    theme: Theme | str = DEFAULT_THEME,
    image_context: ImageValidationContext | None = None,
    analysis: dict[str, Any] | None = None,
    article_type: str = "",
) -> dict[str, Any]:
    """按平台约束转换标题与正文，返回统一预览结构。

    返回字段：
    - content: 平台要发送的正文（HTML 或纯文本）
    - title: 平台标题（可能截断？不，超限给出 error 不偷偷截断）
    - format, char_count, max_length, length_unit
    - warnings: 非阻断提示（图片、本地链接、排版校验等）
    - errors: 阻断发布的超限/缺失/非法图片/结构错误问题
    - theme / preview_html: 主题与 iframe 预览文档（与发布 HTML 同源）
    - normalization / structure / image_report: 规范化前后 Diff、结构校验与图片校验报告
    """
    options = options or {}
    theme_obj = resolve_theme(theme)
    theme_key = theme_obj.key
    warnings: list[str] = []
    errors: list[str] = []
    analysis = analysis or analyze_markdown(
        markdown or "", image_context=image_context, title=title
    )
    normalized_markdown = str(analysis["normalized_markdown"])
    render_markdown = str(analysis["render_markdown"])
    parsed = parse_markdown(render_markdown)
    for message in parsed.warnings:
        if message not in warnings:
            warnings.append(message)
    for message in analysis["warnings"]:
        if message not in warnings:
            warnings.append(message)
    for message in analysis["errors"]:
        if message not in errors:
            errors.append(message)
    html_image_map = image_map or {}

    if platform == "local_markdown":
        content = f"# {title.strip()}\n\n{normalized_markdown.strip()}\n"
        result = {
            "platform": platform,
            "format": "markdown",
            "title": title.strip(),
            "content": content,
            "theme": theme_key,
            "theme_snapshot": theme_snapshot(theme_obj),
            "char_count": len(content),
            "max_length": None,
            "length_unit": "chars",
            "warnings": warnings,
            "errors": errors,
            "images": [i["url"] for i in parsed.images],
            "links": parsed.links,
        }
        return _with_markdown_report(result, analysis)

    if platform == "wechat":
        html = render_wechat_html(
            render_markdown, image_map=html_image_map, theme=theme_obj, article_type=article_type
        )
        text = render_plain_text(title, render_markdown)
        text_len = len(text)
        title_max = 64
        content_max = 20000
        if len(title.strip()) > title_max:
            errors.append(f"标题超过微信公众号限制（{len(title)}/{title_max} 字）")
        if text_len > content_max:
            errors.append(f"正文超过微信公众号限制（{text_len}/{content_max} 字）")
        if any(url.startswith("/files/") for url in [i["url"] for i in parsed.images]):
            warnings.append("存在本地图片：发布时将依次上传到微信素材接口并替换链接")
        if parsed.links:
            warnings.append("微信公众号正文中的外部链接可能无法点击，建议在文末以文字列出参考来源")
        return _with_markdown_report({
            "platform": platform,
            "format": "wechat_html",
            "title": title.strip(),
            "content": html,
            "html": html,
            "preview_html": render_preview_document(
                title, "wechat", html, theme=theme_obj, article_type=article_type
            ),
            "theme": theme_key,
            "theme_snapshot": theme_snapshot(theme_obj),
            "text": text,
            "char_count": text_len,
            "max_length": content_max,
            "title_max_length": title_max,
            "length_unit": "chars",
            "warnings": warnings,
            "errors": errors,
            "images": [i["url"] for i in parsed.images],
            "links": parsed.links,
        }, analysis)

    if platform == "wordpress":
        html = render_wordpress_html(
            render_markdown, image_map=html_image_map, theme=theme_obj, article_type=article_type
        )
        text_len = len(normalized_markdown)
        content_max = 100000
        if len(title) > 200:
            errors.append(f"标题超过 WordPress 建议长度（{len(title)}/200）")
        if text_len > content_max:
            errors.append(f"正文超过 WordPress 限制（{text_len}/{content_max} 字符）")
        local_images = [i["url"] for i in parsed.images if i["url"].startswith("/files/")]
        if local_images:
            warnings.append(f"有 {len(local_images)} 张本地图片：发布时将上传到 WordPress 媒体库并替换为媒体 URL")
        return _with_markdown_report({
            "platform": platform,
            "format": "wordpress_html",
            "title": title.strip(),
            "content": html,
            "html": html,
            "preview_html": render_preview_document(
                title, "wordpress", html, theme=theme_obj, article_type=article_type
            ),
            "theme": theme_key,
            "theme_snapshot": theme_snapshot(theme_obj),
            "text": render_plain_text(title, render_markdown),
            "char_count": len(html),
            "max_length": content_max,
            "length_unit": "chars",
            "warnings": warnings,
            "errors": errors,
            "images": [i["url"] for i in parsed.images],
            "links": parsed.links,
        }, analysis)

    if platform == "twitter":
        text = render_twitter_text(title, render_markdown)
        weighted = twitter_weighted_length(text)
        max_len = 280
        if weighted > max_len:
            errors.append(
                f"单条推文超过 X 长度限制（加权 {weighted}/{max_len}，中文按 2 计）；"
                "请使用推文串拆分发布（X 长文发布当前 API 不支持）"
            )
            warnings.append("已超过单条推文限制：请切换到推文串拆分发布，不要把推文串伪装成 X 长文")
        if parsed.images:
            warnings.append("X 发布当前仅发送文本，图片请在客户端补充或使用媒体上传")
        if parsed.links:
            warnings.append("链接会按 X 的 t.co 规则计为 23 字符")
        return _with_markdown_report({
            "platform": platform,
            "format": "plain_text",
            "title": "",
            "content": text,
            "preview_html": render_preview_document(
                title, platform, "", theme=theme_obj, text=text
            ),
            "theme": theme_key,
            "theme_snapshot": theme_snapshot(theme_obj),
            "char_count": weighted,
            "max_length": max_len,
            "length_unit": "weighted",
            "suggested_mode": "thread" if weighted > max_len else "single",
            "long_form_supported": False,
            "warnings": warnings,
            "errors": errors,
            "images": [i["url"] for i in parsed.images],
            "links": parsed.links,
        }, analysis)

    # 不支持 API 的平台（知乎/小红书）→ 仅提供手动导出预览
    if platform in ("zhihu", "xiaohongshu"):
        text = render_plain_text(title, render_markdown)
        warnings.append("当前平台未开放直接发布 API，仅支持导出后手动发布")
        if len(parsed.images) > 9:
            warnings.append("图片超过 9 张时部分平台会折叠，请手动筛选")
        result = {
            "platform": platform,
            "format": "manual_text",
            "title": title.strip(),
            "content": text,
            "text": text,
            "theme": theme_key,
            "theme_snapshot": theme_snapshot(theme_obj),
            "char_count": len(text),
            "max_length": None,
            "length_unit": "chars",
            "warnings": warnings,
            "errors": errors,
            "images": [i["url"] for i in parsed.images],
            "links": parsed.links,
        }
        html = ""
        if platform == "zhihu":
            html = render_zhihu_html(
                render_markdown, image_map=html_image_map, theme=theme_obj, article_type=article_type
            )
            result["html"] = html
        result["preview_html"] = render_preview_document(
            title, platform, html, theme=theme_obj, text=text, article_type=article_type
        )
        return _with_markdown_report(result, analysis)

    raise ValueError(f"未知发布平台: {platform}")


def replace_local_images(markdown: str, replacements: dict[str, str]) -> str:
    """把 Markdown/HTML 中的本地图片地址替换为平台上传后的 URL。"""
    if not replacements:
        return markdown
    out = markdown
    for old, new in replacements.items():
        out = out.replace(f"]({old})", f"]({new})")
        out = out.replace(f'src="{old}"', f'src="{new}"')
        out = out.replace(f"src='{old}'", f"src='{new}'")
    return out


def local_image_urls(markdown: str) -> list[str]:
    parsed = parse_markdown(markdown or "")
    return [img["url"] for img in parsed.images if img["url"].startswith("/files/")]
