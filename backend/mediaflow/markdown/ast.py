"""Markdown AST 解析与校验（markdown-it-py 统一解析器）。

所有渲染、发布、导出与质量校验都通过同一棵 AST 理解正文：
Heading / Paragraph / List / Table / CodeBlock / Blockquote / Link / Image / ExtensionBlock。
扩展块 ``:::`` 使用同一套扫描器解析嵌套与闭合状态，内部正文递归交给 Markdown Parser。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.token import Token

from mediaflow.markdown.normalizer import (
    is_fence_close,
    parse_fence_open,
)

EXTENSION_BLOCK_NAMES: tuple[str, ...] = (
    "callout",
    "important",
    "opinion",
    "info",
    "warning",
    "takeaway",
)
EXTENSION_BLOCK_VARIANTS: tuple[str, ...] = (
    "important",
    "opinion",
    "info",
    "warning",
    "takeaway",
)
_DIRECTIVE_OPEN_RE = re.compile(r"^ {0,3}:::\s*([A-Za-z][\w-]*)?\s*(.*?)\s*$")
_DIRECTIVE_CLOSE_RE = re.compile(r"^ {0,3}:::\s*$")
_DIRECTIVE_TYPE_RE = re.compile(
    r"""type\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"']+))""", re.IGNORECASE
)
_INTERNAL_ID_RE = re.compile(
    r"(?<![\w-])(?:fact|evidence)(?:_id)?[-_][A-Za-z0-9_-]+|(?<![\w-])ev[-_][A-Za-z0-9_-]+",
    re.IGNORECASE,
)
_HEADING_MISSING_SPACE_RE = re.compile(r"^[ \t]{0,3}(#{1,6})[^#\s]")
_MALFORMED_IMAGE_PATTERNS = (
    re.compile(r"!\[[^\]\n]*$"),
    re.compile(r"!\[[^\]\n]*\]\([^)\n]*$"),
    re.compile(r"!\[[^\]\n]*\]\(\s*\)"),
)
_MALFORMED_LINK_PATTERNS = (
    re.compile(r"(?<![!\\])\[[^\]\n]+\]\([^)\n]*$"),
    re.compile(r"(?<![!\\])\[[^\]\n]+\]\(\s*\)"),
)


@dataclass
class MarkdownNode:
    """统一 AST 节点；``type`` 取值与前端/发布块模型一致。"""

    type: str
    start_line: int
    end_line: int
    level: int = 0
    text: str = ""
    attrs: dict[str, Any] = field(default_factory=dict)
    children: list[MarkdownNode] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "level": self.level,
            "text": self.text,
            "attrs": self.attrs,
            "children": [child.to_dict() for child in self.children],
        }

    def walk(self) -> Iterable[MarkdownNode]:
        yield self
        for child in self.children:
            yield from child.walk()


@dataclass
class MarkdownAstIssue:
    code: str
    severity: str
    message: str
    line: int = 0
    category: str = "structure"
    node_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "line": self.line,
            "category": self.category,
            "node_type": self.node_type,
        }


@dataclass
class MarkdownAst:
    markdown: str
    nodes: list[MarkdownNode] = field(default_factory=list)
    issues: list[MarkdownAstIssue] = field(default_factory=list)
    parse_error: str | None = None

    def walk(self) -> Iterable[MarkdownNode]:
        for node in self.nodes:
            yield from node.walk()

    def nodes_of_type(self, node_type: str) -> list[MarkdownNode]:
        return [node for node in self.walk() if node.type == node_type]

    @property
    def headings(self) -> list[MarkdownNode]:
        return self.nodes_of_type("heading")

    @property
    def h2_headings(self) -> list[MarkdownNode]:
        return [node for node in self.headings if node.level == 2]

    @property
    def tables(self) -> list[MarkdownNode]:
        return self.nodes_of_type("table")

    @property
    def extension_blocks(self) -> list[MarkdownNode]:
        return self.nodes_of_type("extension_block")

    def counts(self) -> dict[str, int]:
        return {
            "headings": len(self.headings),
            "h2": len(self.h2_headings),
            "paragraphs": len(self.nodes_of_type("paragraph")),
            "lists": len(self.nodes_of_type("list")),
            "tables": len(self.tables),
            "code_blocks": len(self.nodes_of_type("code_block")),
            "blockquotes": len(self.nodes_of_type("blockquote")),
            "links": len(self.nodes_of_type("link")),
            "images": len(self.nodes_of_type("image")),
            "extension_blocks": len(self.extension_blocks),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [node.to_dict() for node in self.nodes],
            "issues": [issue.to_dict() for issue in self.issues],
            "counts": self.counts(),
            "headings": [
                {"level": node.level, "text": node.text, "line": node.start_line}
                for node in self.headings
            ],
            "parse_error": self.parse_error,
        }


def _markdown_parser() -> MarkdownIt:
    return (
        MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False})
        .enable("table")
        .enable("strikethrough")
    )


def _resolve_extension_variant(name: str, rest: str) -> str | None:
    lower = name.lower()
    attrs: dict[str, str] = {}
    for match in _DIRECTIVE_TYPE_RE.finditer(rest or ""):
        attrs["type"] = next((g for g in match.groups() if g is not None), "").strip().lower()
    if lower == "callout":
        variant = attrs.get("type") or ""
        return variant if variant in EXTENSION_BLOCK_VARIANTS else None
    return lower if lower in EXTENSION_BLOCK_VARIANTS else None


def _find_extension_end(lines: list[str], open_index: int) -> int | None:
    """寻找配对 ``:::`` 关闭行，跳过代码围栏并支持嵌套块计数。"""
    depth = 1
    index = open_index + 1
    fence: tuple[str, int] | None = None
    while index < len(lines):
        line = lines[index]
        if fence is not None:
            if is_fence_close(line, fence[0], fence[1]):
                fence = None
            index += 1
            continue
        opened = parse_fence_open(line)
        if opened is not None:
            fence = (opened[0], opened[1])
            index += 1
            continue
        if _DIRECTIVE_CLOSE_RE.match(line):
            depth -= 1
            if depth == 0:
                return index
            index += 1
            continue
        match = _DIRECTIVE_OPEN_RE.match(line)
        if match and match.group(1):
            depth += 1
        index += 1
    return None


def scan_extension_blocks(markdown: str) -> list[dict[str, Any]]:
    """扫描顶层扩展块范围（0 基行号），返回 start/end/closed/name/rest 等信息。"""
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    spans: list[dict[str, Any]] = []
    index = 0
    fence: tuple[str, int] | None = None
    while index < len(lines):
        line = lines[index]
        if fence is not None:
            if is_fence_close(line, fence[0], fence[1]):
                fence = None
            index += 1
            continue
        opened = parse_fence_open(line)
        if opened is not None:
            fence = (opened[0], opened[1])
            index += 1
            continue
        if _DIRECTIVE_CLOSE_RE.match(line):
            spans.append(
                {
                    "kind": "stray_close",
                    "start": index,
                    "end": index,
                    "closed": False,
                    "name": "",
                    "rest": "",
                }
            )
            index += 1
            continue
        match = _DIRECTIVE_OPEN_RE.match(line)
        if match and match.group(1):
            name = match.group(1).strip().lower()
            rest = match.group(2) or ""
            close_index = _find_extension_end(lines, index)
            end = close_index if close_index is not None else len(lines) - 1
            spans.append(
                {
                    "kind": "extension",
                    "start": index,
                    "end": end,
                    "closed": close_index is not None,
                    "name": name,
                    "rest": rest,
                    "inner_start": index + 1,
                    "inner_end": end - 1,
                }
            )
            index = end + 1
            continue
        index += 1
    return spans


def _inline_plain_text(token: Token) -> str:
    children = token.children or []
    parts: list[str] = []
    for child in children:
        if child.type in ("text", "code_inline"):
            parts.append(child.content or "")
        elif child.type == "softbreak":
            parts.append("\n")
        elif child.type == "hardbreak":
            parts.append("\n")
        elif child.type == "image":
            parts.append(child.content or "")
        elif child.type == "html_inline":
            parts.append(child.content or "")
    return "".join(parts)


def _collect_inline_nodes(
    token: Token, *, parent_line: int, parent_end_line: int
) -> tuple[list[MarkdownNode], dict[str, int]]:
    """从 inline token 收集 Link / Image 节点与强调语法统计。"""
    nodes: list[MarkdownNode] = []
    counts = {"strong": 0, "emphasis": 0, "code_inline": 0}
    link_stack: list[dict[str, Any]] = []

    def line_for() -> tuple[int, int]:
        line_map = token.map or None
        if line_map and len(line_map) >= 1:
            start = int(line_map[0]) + 1
            end = int(line_map[-1]) if len(line_map) > 1 else start
            return start, max(start, end)
        return parent_line, parent_end_line

    for child in token.children or []:
        if child.type == "strong_open":
            counts["strong"] += 1
        elif child.type == "em_open":
            counts["emphasis"] += 1
        elif child.type == "code_inline":
            counts["code_inline"] += 1
        elif child.type == "link_open":
            start, end = line_for()
            link_stack.append(
                {
                    "href": str((child.attrs or {}).get("href") or ""),
                    "title": str((child.attrs or {}).get("title") or ""),
                    "start": start,
                    "end": end,
                    "label_parts": [],
                }
            )
        elif child.type == "text" and link_stack:
            link_stack[-1]["label_parts"].append(child.content or "")
        elif child.type == "link_close" and link_stack:
            data = link_stack.pop()
            start, end = line_for()
            nodes.append(
                MarkdownNode(
                    type="link",
                    start_line=int(data.get("start") or start),
                    end_line=int(data.get("end") or end),
                    text="".join(data.get("label_parts") or []),
                    attrs={
                        "href": data.get("href") or "",
                        "url": data.get("href") or "",
                        "title": data.get("title") or "",
                    },
                )
            )
        elif child.type == "image":
            start, end = line_for()
            attrs = child.attrs or {}
            nodes.append(
                MarkdownNode(
                    type="image",
                    start_line=start,
                    end_line=end,
                    text=child.content or str(attrs.get("alt") or ""),
                    attrs={
                        "src": str(attrs.get("src") or ""),
                        "url": str(attrs.get("src") or ""),
                        "alt": str(attrs.get("alt") or child.content or ""),
                        "title": str(attrs.get("title") or ""),
                    },
                )
            )
    return nodes, counts


def _find_matching(tokens: list[Token], start: int, open_types: set[str], close_types: set[str]) -> int:
    depth = 0
    for index in range(start, len(tokens)):
        token_type = tokens[index].type
        if token_type in open_types:
            depth += 1
        elif token_type in close_types:
            depth -= 1
            if depth <= 0:
                return index
    return len(tokens) - 1


def _line_from_map(token: Token, fallback: int) -> tuple[int, int]:
    line_map = token.map
    if not line_map:
        return fallback, fallback
    start = int(line_map[0]) + 1
    end = int(line_map[-1]) if len(line_map) > 1 else start
    return start, max(start, end)


def _inline_tokens_in_range(tokens: list[Token], start: int, end: int) -> list[Token]:
    return [tokens[i] for i in range(start, min(end + 1, len(tokens))) if tokens[i].type == "inline"]


def _parse_table_node(tokens: list[Token], start: int, close: int) -> MarkdownNode:
    rows: list[list[str]] = []
    children: list[MarkdownNode] = []
    header_rows = 0
    in_thead = False
    current_row: list[str] | None = None
    index = start + 1
    while index < close:
        token = tokens[index]
        if token.type == "thead_open":
            in_thead = True
        elif token.type == "thead_close":
            in_thead = False
        elif token.type == "tr_open":
            current_row = []
        elif token.type == "tr_close":
            if current_row is not None:
                rows.append(current_row)
                if in_thead:
                    header_rows += 1
            current_row = None
        elif token.type == "inline":
            cell = token.content or ""
            if current_row is not None:
                current_row.append(cell)
            children.extend(
                _collect_inline_nodes(
                    token,
                    parent_line=_line_from_map(token, 1)[0],
                    parent_end_line=_line_from_map(token, 1)[1],
                )[0]
            )
        index += 1
    line_start, line_end = _line_from_map(tokens[start], 1)
    return MarkdownNode(
        type="table",
        start_line=line_start,
        end_line=line_end,
        attrs={
            "rows": rows,
            "header_rows": header_rows or (1 if rows else 0),
            "row_count": len(rows),
            "column_count": len(rows[0]) if rows else 0,
        },
        children=children,
    )


def _parse_list_node(tokens: list[Token], start: int, close: int, ordered: bool) -> MarkdownNode:
    items: list[str] = []
    children: list[MarkdownNode] = []
    index = start + 1
    depth = 0
    while index < close:
        token = tokens[index]
        if token.type == "list_item_open":
            depth += 1
            if depth == 1:
                item_parts: list[str] = []
                cursor = index + 1
                inner_depth = 1
                while cursor < close and inner_depth > 0:
                    inner = tokens[cursor]
                    if inner.type == "list_item_open":
                        inner_depth += 1
                    elif inner.type == "list_item_close":
                        inner_depth -= 1
                    elif inner.type == "inline":
                        item_parts.append(inner.content or "")
                        collected, _ = _collect_inline_nodes(
                            inner,
                            parent_line=_line_from_map(inner, 1)[0],
                            parent_end_line=_line_from_map(inner, 1)[1],
                        )
                        children.extend(collected)
                    cursor += 1
                items.append("\n".join(part for part in item_parts if part != ""))
                depth -= 1
                index = cursor
                continue
        index += 1
    line_start, line_end = _line_from_map(tokens[start], 1)
    return MarkdownNode(
        type="list",
        start_line=line_start,
        end_line=line_end,
        attrs={
            "ordered": ordered,
            "items": items,
            "item_count": len(items),
        },
        children=children,
    )


def _parse_tokens_range(tokens: list[Token], start: int, end: int) -> list[MarkdownNode]:
    nodes: list[MarkdownNode] = []
    index = start
    while index < end:
        token = tokens[index]
        token_type = token.type
        if token_type == "heading_open":
            level = int(token.tag[1:]) if token.tag.startswith("h") and token.tag[1:].isdigit() else 0
            inline = None
            cursor = index + 1
            while cursor < end and not tokens[cursor].type.startswith("heading_close"):
                if tokens[cursor].type == "inline":
                    inline = tokens[cursor]
                    break
                cursor += 1
            line_start, line_end = _line_from_map(token, 1)
            text = _inline_plain_text(inline) if inline is not None else ""
            children, counts = (
                _collect_inline_nodes(
                    inline,
                    parent_line=line_start,
                    parent_end_line=line_end,
                )
                if inline is not None
                else ([], {"strong": 0, "emphasis": 0, "code_inline": 0})
            )
            nodes.append(
                MarkdownNode(
                    type="heading",
                    start_line=line_start,
                    end_line=line_end,
                    level=level,
                    text=text,
                    attrs={
                        "raw": inline.content if inline is not None else "",
                        **counts,
                    },
                    children=children,
                )
            )
            index = cursor + 1 if cursor < end else end
            continue
        if token_type == "paragraph_open":
            inline = None
            cursor = index + 1
            while cursor < end and tokens[cursor].type != "paragraph_close":
                if tokens[cursor].type == "inline":
                    inline = tokens[cursor]
                cursor += 1
            line_start, line_end = _line_from_map(token, 1)
            children, counts = (
                _collect_inline_nodes(
                    inline,
                    parent_line=line_start,
                    parent_end_line=line_end,
                )
                if inline is not None
                else ([], {"strong": 0, "emphasis": 0, "code_inline": 0})
            )
            nodes.append(
                MarkdownNode(
                    type="paragraph",
                    start_line=line_start,
                    end_line=line_end,
                    text=inline.content if inline is not None else "",
                    attrs={
                        "plain_text": _inline_plain_text(inline) if inline is not None else "",
                        **counts,
                    },
                    children=children,
                )
            )
            index = cursor + 1
            continue
        if token_type in ("fence", "code_block"):
            line_start, line_end = _line_from_map(token, 1)
            info = getattr(token, "info", "") or ""
            lang = info.strip().split()[0] if info.strip() else ""
            if lang and not re.fullmatch(r"[\w+-]+", lang):
                lang = ""
            nodes.append(
                MarkdownNode(
                    type="code_block",
                    start_line=line_start,
                    end_line=line_end,
                    text=token.content or "",
                    attrs={
                        "lang": lang,
                        "info": info.strip(),
                        "fenced": token_type == "fence",
                    },
                )
            )
            index += 1
            continue
        if token_type == "table_open":
            close = _find_matching(tokens, index, {"table_open"}, {"table_close"})
            if close >= end:
                close = end - 1
            nodes.append(_parse_table_node(tokens, index, close))
            index = close + 1
            continue
        if token_type in ("ordered_list_open", "bullet_list_open"):
            opens = {"ordered_list_open", "bullet_list_open"}
            closes = {"ordered_list_close", "bullet_list_close"}
            close = _find_matching(tokens, index, opens, closes)
            if close >= end:
                close = end - 1
            nodes.append(_parse_list_node(tokens, index, close, token_type == "ordered_list_open"))
            index = close + 1
            continue
        if token_type == "blockquote_open":
            close = _find_matching(tokens, index, {"blockquote_open"}, {"blockquote_close"})
            if close >= end:
                close = end - 1
            inner_nodes = _parse_tokens_range(tokens, index + 1, close)
            line_start, line_end = _line_from_map(token, 1)
            nodes.append(
                MarkdownNode(
                    type="blockquote",
                    start_line=line_start,
                    end_line=line_end,
                    text="\n".join(node.text for node in inner_nodes if node.text),
                    attrs={},
                    children=inner_nodes,
                )
            )
            index = close + 1
            continue
        if token_type == "hr":
            line_start, line_end = _line_from_map(token, 1)
            nodes.append(
                MarkdownNode(type="hr", start_line=line_start, end_line=line_end)
            )
            index += 1
            continue
        if token_type == "html_block":
            line_start, line_end = _line_from_map(token, 1)
            nodes.append(
                MarkdownNode(
                    type="paragraph",
                    start_line=line_start,
                    end_line=line_end,
                    text=token.content or "",
                    attrs={"plain_text": token.content or "", "html": True},
                )
            )
            index += 1
            continue
        index += 1
    return nodes


def _parse_masked(
    markdown: str,
    *,
    base_line: int = 1,
) -> tuple[list[MarkdownNode], list[MarkdownAstIssue], str | None]:
    parser = _markdown_parser()
    try:
        tokens = parser.parse(markdown)
    except Exception as exc:  # noqa: BLE001 - 解析器异常必须转为结构化问题
        return [], [
            MarkdownAstIssue(
                code="markdown_parse_error",
                severity="error",
                message=f"Markdown 解析失败：{exc}",
                line=base_line,
                category="structure",
            )
        ], str(exc)
    nodes = _parse_tokens_range(tokens, 0, len(tokens))
    if base_line != 1:
        for node in nodes:
            for item in node.walk():
                item.start_line = item.start_line + base_line - 1
                item.end_line = item.end_line + base_line - 1
    return nodes, [], None


def _parse_document_nodes(
    markdown: str, *, base_line: int = 1
) -> tuple[list[MarkdownNode], list[MarkdownAstIssue], str | None]:
    """递归解析顶层普通块与扩展块；扩展块内部重新走同一解析流程。"""
    text = (markdown or "").replace("\r\n", "\n").replace("\r", "\n")
    spans = scan_extension_blocks(text)
    lines = text.split("\n")
    masked_lines = list(lines)
    extension_nodes: list[MarkdownNode] = []
    issues: list[MarkdownAstIssue] = []

    for span in spans:
        start = int(span["start"])
        end = int(span["end"])
        if span["kind"] == "stray_close":
            issues.append(
                MarkdownAstIssue(
                    code="stray_directive_close",
                    severity="error",
                    message=f"第 {start + base_line} 行出现没有对应起始行的 ::: 关闭行",
                    line=start + base_line,
                    category="block",
                    node_type="extension_block",
                )
            )
            masked_lines[start] = ""
            continue
        name = str(span.get("name") or "")
        closed = bool(span.get("closed"))
        variant = _resolve_extension_variant(name, str(span.get("rest") or ""))
        supported = variant is not None
        if not closed:
            issues.append(
                MarkdownAstIssue(
                    code="unclosed_directive",
                    severity="error",
                    message=f"未闭合的结构化块 :::{name}（缺少结束行 :::）",
                    line=start + base_line,
                    category="block",
                    node_type="extension_block",
                )
            )
        if not supported:
            issues.append(
                MarkdownAstIssue(
                    code="unsupported_directive",
                    severity="error",
                    message=(
                        f"第 {start + base_line} 行不支持的扩展块 :::{name}"
                        "（仅支持 callout/opinion/info/warning/takeaway）"
                    ),
                    line=start + base_line,
                    category="block",
                    node_type="extension_block",
                )
            )
        inner_start = int(span.get("inner_start", start + 1))
        inner_end = int(span.get("inner_end", end - 1))
        if not closed:
            inner_end = end
        inner_text = (
            "\n".join(lines[inner_start : inner_end + 1])
            if inner_end >= inner_start
            else ""
        )
        inner_nodes: list[MarkdownNode] = []
        if inner_text:
            inner_nodes, inner_issues, _inner_error = _parse_document_nodes(
                inner_text, base_line=base_line + inner_start
            )
            issues.extend(inner_issues)
        extension_nodes.append(
            MarkdownNode(
                type="extension_block",
                start_line=start + base_line,
                end_line=end + base_line,
                text=inner_text,
                attrs={
                    "name": name,
                    "variant": variant or "",
                    "supported": supported,
                    "closed": closed,
                    "rest": span.get("rest") or "",
                    "raw_inner": inner_text,
                },
                children=inner_nodes,
            )
        )
        for mask_index in range(start, min(end + 1, len(masked_lines))):
            masked_lines[mask_index] = ""

    masked_markdown = "\n".join(masked_lines)
    parsed_nodes, parse_issues, parse_error = _parse_masked(
        masked_markdown, base_line=base_line
    )
    issues.extend(parse_issues)
    combined = sorted(
        [*parsed_nodes, *extension_nodes],
        key=lambda item: (item.start_line, item.end_line, item.type == "extension_block"),
    )
    return combined, _dedupe_issues(issues), parse_error


def _raw_table_row_counts(
    markdown: str, table: MarkdownNode
) -> list[tuple[int, int]]:
    """从源码恢复表格各行真实单元格数（Markdown Parser 会自动补齐/截断列数）。"""
    lines = markdown.split("\n")
    start = max(0, table.start_line - 1)
    end = min(len(lines), table.end_line)
    counts: list[tuple[int, int]] = []
    for offset, raw in enumerate(lines[start:end]):
        line = raw.strip()
        if not line:
            continue
        if re.fullmatch(r"\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?", line):
            continue
        stripped = line.strip("|")
        cells = re.split(r"(?<!\\)\|", stripped)
        # 去掉行首尾管道符带来的空占位
        if line.startswith("|"):
            cells = cells[0:] if stripped else []
        counts.append((start + offset + 1, len(cells)))
    return counts


def parse_markdown_ast(markdown: str, *, main_title: str = "") -> MarkdownAst:
    """使用 Markdown Parser 将 Markdown 解析为统一 AST，并做结构级校验。"""
    text = (markdown or "").replace("\r\n", "\n").replace("\r", "\n")
    ast = MarkdownAst(markdown=text)
    nodes, issues, parse_error = _parse_document_nodes(text, base_line=1)
    ast.nodes = nodes
    ast.parse_error = parse_error
    source_issues = _dedupe_issues(
        [
            *issues,
            *_scan_unclosed_code_fences(text),
            *_malformed_table_issues(ast),
        ]
    )
    ast.issues = source_issues
    ast.issues.extend(_validate_ast(ast, main_title=main_title))
    ast.issues = _dedupe_issues(ast.issues)
    return ast

def _dedupe_issues(issues: list[MarkdownAstIssue]) -> list[MarkdownAstIssue]:
    unique: list[MarkdownAstIssue] = []
    seen: set[tuple[str, int, str]] = set()
    for issue in issues:
        key = (issue.code, issue.line, issue.message)
        if key in seen:
            continue
        seen.add(key)
        unique.append(issue)
    return unique


def _normalized_heading_text(text: str) -> str:
    return re.sub(r"\s+", "", (text or "")).strip().strip("*_`").strip()


def _scan_unclosed_code_fences(markdown: str) -> list[MarkdownAstIssue]:
    """代码围栏未闭合：Markdown Parser 会把剩余内容当代码块，必须显式报错。"""
    issues: list[MarkdownAstIssue] = []
    lines = (markdown or "").split("\n")
    fence: tuple[str, int] | None = None
    start_line = 0
    for line_no, line in enumerate(lines, start=1):
        if fence is not None:
            if is_fence_close(line, fence[0], fence[1]):
                fence = None
            continue
        opened = parse_fence_open(line)
        if opened is not None:
            fence = (opened[0], opened[1])
            start_line = line_no
    if fence is not None:
        issues.append(
            MarkdownAstIssue(
                code="unclosed_code_fence",
                severity="error",
                message="代码块围栏未闭合（缺少对应的结束围栏）",
                line=start_line,
                category="structure",
                node_type="code_block",
            )
        )
    return issues


def _malformed_table_issues(ast: MarkdownAst) -> list[MarkdownAstIssue]:
    """检测缺少分隔行、被 Parser 降级为段落的伪表格。"""
    issues: list[MarkdownAstIssue] = []
    for node in ast.walk():
        if node.type != "paragraph":
            continue
        lines = [line.strip() for line in (node.text or "").split("\n") if line.strip()]
        pipe_lines = [
            line
            for line in lines
            if line.startswith("|")
            and line.endswith("|")
            and len(line) >= 3
            and line.count("|") >= 2
        ]
        if len(pipe_lines) < 2:
            continue
        has_separator = any(
            re.fullmatch(r"\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?", line)
            for line in pipe_lines
        )
        if not has_separator:
            issues.append(
                MarkdownAstIssue(
                    code="malformed_table",
                    severity="error",
                    message=f"第 {node.start_line} 行表格缺少分隔行（应为 | --- | --- |）",
                    line=node.start_line,
                    category="table",
                    node_type="table",
                )
            )
    return issues


def _validate_ast(ast: MarkdownAst, *, main_title: str) -> list[MarkdownAstIssue]:
    issues: list[MarkdownAstIssue] = []
    lines = ast.markdown.split("\n")
    heading_nodes = ast.headings
    previous_level = 0
    seen_headings: dict[str, int] = {}
    normalized_main_title = _normalized_heading_text(main_title)

    for node in heading_nodes:
        title = (node.text or "").strip()
        # 标题节点文本为空或只包含 Markdown 标记时视为空标题
        if not title:
            issues.append(
                MarkdownAstIssue(
                    code="empty_heading",
                    severity="error",
                    message=f"第 {node.start_line} 行是空标题（{'#' * (node.level or 1)}）",
                    line=node.start_line,
                    category="heading",
                    node_type="heading",
                )
            )
        else:
            if normalized_main_title and _normalized_heading_text(title) == normalized_main_title:
                issues.append(
                    MarkdownAstIssue(
                        code="duplicate_article_title",
                        severity="error",
                        message=(
                            f"第 {node.start_line} 行标题「{title}」与文章主标题重复"
                            "（主标题只保存在 Article.title，正文不得重复）"
                        ),
                        line=node.start_line,
                        category="heading",
                        node_type="heading",
                    )
                )
            if node.level == 1:
                issues.append(
                    MarkdownAstIssue(
                        code="heading_h1",
                        severity="error",
                        message=(
                            f"第 {node.start_line} 行使用了一级标题 H1"
                            "（主标题由 Article.title 保存，正文必须从 H2 开始）"
                        ),
                        line=node.start_line,
                        category="heading",
                        node_type="heading",
                    )
                )
            if previous_level == 0 and node.level not in (2, 1):
                issues.append(
                    MarkdownAstIssue(
                        code="heading_level_jump",
                        severity="error",
                        message=(
                            f"首个正文标题为 H{node.level}（第 {node.start_line} 行），"
                            "正文必须从 H2 开始"
                        ),
                        line=node.start_line,
                        category="heading",
                        node_type="heading",
                    )
                )
            elif previous_level and node.level > previous_level + 1:
                issues.append(
                    MarkdownAstIssue(
                        code="heading_level_jump",
                        severity="error",
                        message=(
                            f"第 {node.start_line} 行标题层级跳跃："
                            f"H{previous_level} → H{node.level}"
                        ),
                        line=node.start_line,
                        category="heading",
                        node_type="heading",
                    )
                )
            key = _normalized_heading_text(title)
            if key and key in seen_headings:
                issues.append(
                    MarkdownAstIssue(
                        code="duplicate_heading",
                        severity="warning",
                        message=(
                            f"标题「{title}」与第 {seen_headings[key]} 行重复"
                            f"（第 {node.start_line} 行）"
                        ),
                        line=node.start_line,
                        category="heading",
                        node_type="heading",
                    )
                )
            elif key:
                seen_headings[key] = node.start_line
        previous_level = node.level or previous_level

    if not any(node.level == 2 for node in heading_nodes):
        issues.append(
            MarkdownAstIssue(
                code="missing_h2",
                severity="warning",
                message="正文没有 H2 章节标题（建议使用 ## 组织章节）",
                line=1,
                category="heading",
                node_type="heading",
            )
        )

    # 标题后缺少空格无法进入 AST，作为辅助语法检查保留（错误原因与行号明确）
    for line_no, line in enumerate(lines, start=1):
        if _HEADING_MISSING_SPACE_RE.match(line):
            issues.append(
                MarkdownAstIssue(
                    code="heading_missing_space",
                    severity="warning",
                    message=f"第 {line_no} 行标题 # 后缺少空格，不会被解析为标题",
                    line=line_no,
                    category="heading",
                )
            )

    # 表格列数：Markdown Parser 复原行列单元格；再对照源码检查是否被自动补齐/截断
    for table in ast.tables:
        raw_counts = _raw_table_row_counts(ast.markdown, table)
        if raw_counts:
            expected = raw_counts[0][1]
            for line_no, cell_count in raw_counts[1:]:
                if cell_count != expected:
                    issues.append(
                        MarkdownAstIssue(
                            code="table_column_mismatch",
                            severity="error",
                            message=(
                                f"表格第 {line_no} 行列数（{cell_count}）"
                                f"与表头（{expected}）不一致"
                            ),
                            line=line_no,
                            category="table",
                            node_type="table",
                        )
                    )

    # 行内格式/链接/图片语法：AST 节点之外的残留错误文本需要明确报错
    for node in ast.walk():
        if node.type not in ("paragraph", "heading", "list", "table", "blockquote"):
            continue
        # 代码块内部文本不参与行内语法检查；行内代码中的语法示例同样跳过
        if node.type == "code_block":
            continue
        text = node.text or ""
        if node.type == "table":
            text = "\n".join(
                " | ".join(str(cell) for cell in row)
                for row in node.attrs.get("rows") or []
            )
        text = re.sub(r"`[^`\n]*`", "", text)
        if any(pattern.search(text) for pattern in _MALFORMED_IMAGE_PATTERNS):
            issues.append(
                MarkdownAstIssue(
                    code="malformed_image",
                    severity="error",
                    message=f"第 {node.start_line} 行图片语法不完整（应为 ![说明](地址)）",
                    line=node.start_line,
                    category="image",
                    node_type=node.type,
                )
            )
        if any(pattern.search(text) for pattern in _MALFORMED_LINK_PATTERNS):
            issues.append(
                MarkdownAstIssue(
                    code="malformed_link",
                    severity="error",
                    message=f"第 {node.start_line} 行链接语法不完整（应为 [文字](地址)）",
                    line=node.start_line,
                    category="link",
                    node_type=node.type,
                )
            )

    # 内部标识（fact_id/evidence_id/ev-xxx 等）只允许存在于生成流水线，不允许进入正文
    for line_no, line in enumerate(lines, start=1):
        # 跳过围栏代码块与行内代码，避免误伤示例代码
        if line.strip().startswith(("```", "~~~")):
            continue
        masked = re.sub(r"`[^`\n]*`", "", line)
        match = _INTERNAL_ID_RE.search(masked)
        if match:
            issues.append(
                MarkdownAstIssue(
                    code="internal_id_leak",
                    severity="error",
                    message=f"第 {line_no} 行正文泄漏内部标识「{match.group(0)}」",
                    line=line_no,
                    category="content",
                )
            )
            break

    return issues


def validate_markdown_ast(
    markdown: str, *, main_title: str = ""
) -> dict[str, Any]:
    """解析并校验 Markdown，返回 JSON 友好的 AST 与问题报告。"""
    ast = parse_markdown_ast(markdown, main_title=main_title)
    errors = [issue for issue in ast.issues if issue.severity == "error"]
    warnings = [issue for issue in ast.issues if issue.severity != "error"]
    return {
        "ok": not errors,
        "ast": ast.to_dict(),
        "issues": [issue.to_dict() for issue in ast.issues],
        "errors": [issue.to_dict() for issue in errors],
        "warnings": [issue.to_dict() for issue in warnings],
        "counts": ast.counts(),
    }


__all__ = [
    "EXTENSION_BLOCK_NAMES",
    "EXTENSION_BLOCK_VARIANTS",
    "MarkdownAst",
    "MarkdownAstIssue",
    "MarkdownNode",
    "parse_markdown_ast",
    "scan_extension_blocks",
    "validate_markdown_ast",
]
