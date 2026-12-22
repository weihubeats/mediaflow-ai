"""Markdown 输出规范化（生成落库、预览、发布与导出共用）。

职责：
- 识别 Markdown 语法上下文（围栏代码块、行内代码、数学公式、结构化块）；
- 只修复**明确属于错误转义**的 Markdown 标记（``\\### 标题``、``\\*\\*加粗\\*\\*``、
  ``\\| 表格 \\|``、``!\\[alt\\]\\(url\\)`` 等）；
- 代码块、行内代码、数学公式、链接地址与单字符字面量转义原样保留；
- 规范换行与多余空行（不触碰代码块/公式块内部）；
- 检查 ``:::`` 结构化块是否闭合、是否受支持；
- 合并重复的「参考来源」章节并去重条目（记录变更，不静默删除独有内容）；
- 不改变普通文本内容，**绝不**使用全局 ``replace("\\\\", "")``。

所有修复都会记录在 ``NormalizationResult.changes`` 中，供前端展示规范化前后 Diff。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

# 与 publishers.themes.BLOCK_VARIANTS 保持一致（避免循环依赖）
KNOWN_BLOCK_VARIANTS: tuple[str, ...] = ("important", "opinion", "info", "warning", "takeaway")
REFERENCE_HEADINGS: tuple[str, ...] = ("参考来源", "参考资料", "参考链接")

_FENCE_OPEN_RE = re.compile(r"^[ \t]*(?P<fence>`{3,}|~{3,})[ \t]*(?P<info>[^\n]*)$")
_ESCAPED_FENCE_RE = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>(?:\\+`){3,}|(?:\\+~){3,})(?P<info>[^\n]*)$")
_HEADING_ANY_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)\s*#*\s*$")
_HEADING_EMPTY_RE = re.compile(r"^(#{1,6})[ \t]*$")
_DIRECTIVE_OPEN_RE = re.compile(r"^ {0,3}:::\s*([A-Za-z][\w-]*)?\s*(.*?)\s*$")
_DIRECTIVE_CLOSE_RE = re.compile(r"^ {0,3}:::\s*$")
_DIRECTIVE_TYPE_RE = re.compile(
    r"""type\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"']+))""", re.IGNORECASE
)

# 行首被反斜杠转义的标题标记：\### 标题 / \## 参考来源 / \#\#\# 标题
_ESCAPED_HEADING_RE = re.compile(
    r"^(?P<prefix>[ \t]*(?:>[ \t]*)*)(?P<marks>(?:\\+#|#)+)(?P<space>[ \t]*)(?P<text>.*)$"
)
# 行首被反斜杠转义的列表标记：\- 项 / \* 项 / \+ 项 / 1\. 项 / \1. 项
_ESCAPED_LIST_RE = re.compile(
    r"^(?P<prefix>[ \t]*(?:>[ \t]*)*)"
    r"(?P<marker>\\+(?:[-*+]|\d+[.)])|\d+\\+[.)])"
    r"(?P<space>[ \t]+)(?P<text>\S.*)$"
)
# 图片/链接：分隔符可能被错误转义（\!、\[、\]、\(、\)）
# URL 中排除反斜杠，确保结尾的 \) 被识别为转义的右括号而不是 URL 的一部分
_ESCAPED_IMAGE_RE = re.compile(
    r"(?P<bang>\\*!)"
    r"(?P<ob>\\*)\[(?P<alt>[^\[\]\n]*?)(?P<cb>\\*)\]"
    r"(?P<op>\\*)\((?P<url>(?:[^()\\\s]|\([^()\s]*\))+)(?:\s+(?P<title>\"[^\"\n]*\"|'[^'\n]*'))?(?P<cp>\\*)\)"
)
_ESCAPED_LINK_RE = re.compile(
    r"(?P<ob>\\*)\[(?P<label>[^\[\]\n]+?)(?P<cb>\\*)\]"
    r"(?P<op>\\*)\((?P<url>(?:[^()\\\s]|\([^()\s]*\))+)(?:\s+(?P<title>\"[^\"\n]*\"|'[^'\n]*'))?(?P<cp>\\*)\)"
)
_ESCAPED_CODE_SPAN_RE = re.compile(r"((?:\\+`)+)([^`\n]+?)((?:\\+`)+)")
_ESCAPED_UNDERSCORE_BOLD_RE = re.compile(r"(?:\\+_){2}([^_\n]+?)(?:\\+_){2}")
_ESCAPED_UNDERSCORE_ITALIC_RE = re.compile(
    r"(?<![A-Za-z0-9_\\])\\+_([^_\n]+?)\\+_(?![A-Za-z0-9_])"
)
# 行首被反斜杠转义的引用标记：\> 引用
_ESCAPED_BLOCKQUOTE_RE = re.compile(
    r"^(?P<indent>[ \t]*)\\+(?P<mark>>)(?P<space>[ \t]+)(?P<text>\S.*)$"
)
_GENERIC_IMAGE_RE = re.compile(r"!\[[^\]\n]*\]\([^)\n]*\)")
_GENERIC_LINK_RE = re.compile(r"(?<!!)\[[^\]\n]*\]\([^)\n]*\)")
_INLINE_CODE_RE = re.compile(r"(`+)([^`\n]+?)\1")
# 行内公式：单 $...$ 与同一行内的 $$...$$；显式 LaTeX 分隔符也保护
_INLINE_DISPLAY_MATH_RE = re.compile(
    r"(?<!\\)\$\$(?!\$)(?:\\.|[^\n])+?(?<!\\)\$\$(?!\$)"
)
_INLINE_MATH_RE = re.compile(
    r"(?<!\\)(?<!\$)\$(?!\$)(?=\S)(?:\\.|[^$\n\\])+?(?<=\S)(?<!\\)\$(?![\d$])"
)
_LATEX_MATH_RE = re.compile(
    r"(?<!\\)\\\((?:[^\\\n]|\\.)+?\\\)|(?<!\\)\\\[(?:[^\\\n]|\\.)+?\\\]"
)
# 两个星号的加粗分隔符，每一侧允许被 0..N 个反斜杠转义
_ESCAPED_BOLD_DELIM_RE = re.compile(r"(?<!\*)(\\*\*\\*\*)(?!\*)")
# URL 协议分隔符被错误转义：https\://、https://、https:\/\/ 等
_ESCAPED_URL_SCHEME_RE = re.compile(r"(?i)\b(https?)(\\*):(\\*)/(\\*)/(\\*)")
_TOKEN_PREFIX = "\x00MFNORM"


@dataclass
class NormalizationChange:
    kind: str
    line: int
    before: str
    after: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "line": self.line,
            "before": self.before,
            "after": self.after,
            "message": self.message,
        }


@dataclass
class NormalizationResult:
    original: str
    normalized: str
    changed: bool
    changes: list[NormalizationChange] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    diff: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "original": self.original,
            "normalized": self.normalized,
            "changed": self.changed,
            "changes": [item.to_dict() for item in self.changes],
            "issues": [dict(item) for item in self.issues],
            "diff": [dict(item) for item in self.diff],
        }


def parse_fence_open(line: str) -> tuple[str, int, str] | None:
    """识别围栏代码块起始行，返回 (围栏字符, 围栏长度, 语言)。"""
    match = _FENCE_OPEN_RE.match(line or "")
    if not match:
        return None
    fence = match.group("fence")
    info = match.group("info").strip()
    if fence[0] == "`" and "`" in info:
        return None
    lang = ""
    if info:
        token = info.split()[0]
        if re.fullmatch(r"[\w+-]+", token):
            lang = token
    return fence[0], len(fence), lang


def is_fence_close(line: str, char: str, min_length: int = 3) -> bool:
    """判断一行是否为与起始围栏匹配的结束围栏（同字符且长度不小于起始）。"""
    stripped = (line or "").strip()
    if len(stripped) < max(3, min_length):
        return False
    return set(stripped) == {char}


def heading_info(line: str) -> tuple[int, str] | None:
    """返回 (标题层级, 标题文本)；空标题文本返回空字符串。"""
    stripped = (line or "").strip()
    match = _HEADING_ANY_RE.match(stripped)
    if match:
        return len(match.group(1)), match.group(2).strip()
    empty = _HEADING_EMPTY_RE.match(stripped)
    if empty:
        return len(empty.group(1)), ""
    return None


def is_reference_heading(line: str) -> bool:
    info = heading_info(line)
    if not info or info[0] not in (2, 3, 4):
        return False
    title = info[1].strip().rstrip("：:").strip()
    return title in REFERENCE_HEADINGS


_is_reference_heading = is_reference_heading


def _repair_escaped_blockquote(line: str) -> tuple[str, str | None]:
    """修复行首被整体转义的引用标记（\\> 引用）。"""
    match = _ESCAPED_BLOCKQUOTE_RE.match(line)
    if not match:
        return line, None
    repaired = f"{match.group('indent')}>{match.group('space')}{match.group('text')}"
    if repaired == line:
        return line, None
    return repaired, repaired


def strip_reference_sections(markdown: str) -> tuple[str, int]:
    """移除正文中的参考来源章节（H2-H4，代码块/公式内不识别），返回 (正文, 移除数量)。"""
    text = (markdown or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    protected: list[bool] = []
    fence: tuple[str, int] | None = None
    math_block = False
    for line in lines:
        if fence is not None:
            protected.append(True)
            if is_fence_close(line, fence[0], fence[1]):
                fence = None
            continue
        if math_block:
            protected.append(True)
            if "$$" in line:
                math_block = False
            continue
        opened = parse_fence_open(line)
        if opened is not None:
            fence = (opened[0], opened[1])
            protected.append(True)
            continue
        stripped = line.strip()
        if stripped.startswith("$$") and stripped.count("$$") % 2 == 1:
            math_block = True
            protected.append(True)
            continue
        protected.append(False)
    keep = [True] * len(lines)
    removed = 0
    index = 0
    while index < len(lines):
        if not protected[index] and is_reference_heading(lines[index]):
            removed += 1
            level = (heading_info(lines[index]) or (2, ""))[0]
            end = len(lines)
            for cursor in range(index + 1, len(lines)):
                if protected[cursor]:
                    continue
                info = heading_info(lines[cursor])
                if info is not None and info[0] <= level:
                    end = cursor
                    break
            start = index
            while start > 0 and not lines[start - 1].strip() and not protected[start - 1]:
                start -= 1
            for cursor in range(start, end):
                keep[cursor] = False
            index = end
            continue
        index += 1
    if not removed:
        return text, 0
    kept = "\n".join(line for line, flag in zip(lines, keep, strict=False) if flag)
    return kept.strip(), removed


def _line_diff(before: str, after: str) -> list[dict[str, Any]]:
    before_lines = (before or "").split("\n")
    after_lines = (after or "").split("\n")
    matcher = difflib.SequenceMatcher(a=before_lines, b=after_lines, autojunk=False)
    segments: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        segments.append(
            {
                "op": tag,
                "before": before_lines[i1:i2],
                "after": after_lines[j1:j2],
            }
        )
    return segments


def _restore_tokens(text: str, tokens: list[str]) -> str:
    # 反向还原：后加入的 token 可能包裹先前 token 的占位符
    for index in range(len(tokens) - 1, -1, -1):
        text = text.replace(f"{_TOKEN_PREFIX}{index}\x00", tokens[index])
    return text


def _mask_inline_protected(line: str, put: Any) -> str:
    """用占位符保护行内代码与数学公式，避免后续转义修复改动其中内容。"""
    masked = _INLINE_CODE_RE.sub(lambda match: put(match.group(0)), line)
    masked = _INLINE_DISPLAY_MATH_RE.sub(lambda match: put(match.group(0)), masked)
    return _INLINE_MATH_RE.sub(lambda match: put(match.group(0)), masked)


def _repair_escaped_heading(line: str) -> tuple[str, str | None]:
    match = _ESCAPED_HEADING_RE.match(line)
    if not match:
        return line, None
    marks = match.group("marks")
    if "\\" not in marks:
        return line, None
    level = marks.count("#")
    text = match.group("text").strip()
    # 单 # 可能是作者刻意转义的字面量；没有标题文本时不擅自生成空标题
    if level < 2 or level > 6 or not text:
        return line, None
    prefix = match.group("prefix")
    repaired = f"{prefix}{'#' * level} {text}"
    if repaired == line:
        return line, None
    return repaired, repaired


def _repair_escaped_list_marker(line: str) -> tuple[str, str | None]:
    """修复行首被整体转义的列表标记（\\- 项 / 1\\. 项），不动行内字面量。"""
    match = _ESCAPED_LIST_RE.match(line)
    if not match:
        return line, None
    marker = match.group("marker") or ""
    cleaned = marker.replace("\\", "")
    if cleaned == marker:
        return line, None
    repaired = (
        f"{match.group('prefix')}{cleaned}{match.group('space')}{match.group('text')}"
    )
    if repaired == line:
        return line, None
    return repaired, repaired


def _repair_escaped_bold(
    masked: str,
    line_no: int,
    tokens: list[str],
) -> tuple[str, list[NormalizationChange]]:
    """成对修复被反斜杠转义的双星加粗分隔符，正文中的单星字面量保持不变。"""
    matches = list(_ESCAPED_BOLD_DELIM_RE.finditer(masked))
    if len(matches) < 2:
        return masked, []
    changes: list[NormalizationChange] = []
    parts: list[str] = []
    cursor = 0
    index = 0
    while index + 1 < len(matches):
        opening, closing = matches[index], matches[index + 1]
        body = masked[opening.end() : closing.start()]
        delimiters = opening.group(1) + closing.group(1)
        index += 2
        if not body.strip() or "\\" not in delimiters:
            continue
        raw_before = _restore_tokens(
            masked[opening.start() : closing.end()], tokens
        )
        repaired_snippet = f"**{body}**"
        parts.append(masked[cursor : opening.start()])
        parts.append(repaired_snippet)
        cursor = closing.end()
        changes.append(
            NormalizationChange(
                kind="bold_escape",
                line=line_no,
                before=raw_before,
                after=_restore_tokens(repaired_snippet, tokens),
                message="修复被错误转义的加粗 Markdown 标记",
            )
        )
    if not changes:
        return masked, []
    parts.append(masked[cursor:])
    return "".join(parts), changes


def _repair_escaped_inline_styles(
    line: str, line_no: int
) -> tuple[str, list[NormalizationChange]]:
    """修复成对转义的行内代码/下划线加粗，保留单字符字面量转义。"""
    changes: list[NormalizationChange] = []

    def code_repl(match: re.Match[str]) -> str:
        opening = match.group(1)
        body = match.group(2)
        closing = match.group(3)
        open_count = opening.count("`")
        close_count = closing.count("`")
        if open_count != close_count:
            return match.group(0)
        fences = "`" * open_count
        repaired = f"{fences}{body}{fences}"
        changes.append(
            NormalizationChange(
                kind="code_escape",
                line=line_no,
                before=match.group(0),
                after=repaired,
                message="修复被错误转义的行内代码标记",
            )
        )
        return repaired

    line = _ESCAPED_CODE_SPAN_RE.sub(code_repl, line)

    def underscore_repl(match: re.Match[str]) -> str:
        body = match.group(1)
        repaired = f"__{body}__"
        changes.append(
            NormalizationChange(
                kind="bold_escape",
                line=line_no,
                before=match.group(0),
                after=repaired,
                message="修复被错误转义的下划线加粗标记",
            )
        )
        return repaired

    line = _ESCAPED_UNDERSCORE_BOLD_RE.sub(underscore_repl, line)

    def italic_repl(match: re.Match[str]) -> str:
        body = match.group(1)
        repaired = f"_{body}_"
        changes.append(
            NormalizationChange(
                kind="emphasis_escape",
                line=line_no,
                before=match.group(0),
                after=repaired,
                message="修复被错误转义的下划线斜体标记",
            )
        )
        return repaired

    line = _ESCAPED_UNDERSCORE_ITALIC_RE.sub(italic_repl, line)
    return line, changes


def _repair_inline_escapes(
    line: str, line_no: int
) -> tuple[str, list[NormalizationChange]]:
    """修复一行普通 Markdown 中的链接/图片与加粗转义，保护代码、公式和 URL。"""
    if "\\" not in line:
        return line, []
    line, style_changes = _repair_escaped_inline_styles(line, line_no)
    tokens: list[str] = []

    def put(value: str) -> str:
        tokens.append(value)
        return f"{_TOKEN_PREFIX}{len(tokens) - 1}\x00"

    masked = _mask_inline_protected(line, put)
    # 显式 LaTeX 公式行内分隔符先保护（跳过与转义 Markdown 链接/图片相邻的伪公式片段），
    # 避免 URL 协议修复触碰公式内容；真正的链接转义仍交给下面的链接/图片修复。
    latex_parts: list[str] = []
    latex_cursor = 0
    for match in _LATEX_MATH_RE.finditer(masked):
        start, end = match.span()
        if (start > 0 and masked[start - 1] == "]") or (
            end < len(masked) and masked[end] == "\\"
        ):
            continue
        latex_parts.append(masked[latex_cursor:start])
        latex_parts.append(put(match.group(0)))
        latex_cursor = end
    if latex_parts:
        latex_parts.append(masked[latex_cursor:])
        masked = "".join(latex_parts)
    changes: list[NormalizationChange] = list(style_changes)

    # 修复 URL 协议中的错误反斜杠转义（https\:// -> https://），仅处理普通文本区域
    url_changes: list[NormalizationChange] = []
    url_parts: list[str] = []
    url_cursor = 0
    for match in _ESCAPED_URL_SCHEME_RE.finditer(masked):
        if "\\" not in match.group(0):
            continue
        scheme = match.group(1)
        repaired_url = f"{scheme}://"
        url_parts.append(masked[url_cursor : match.start()])
        url_parts.append(repaired_url)
        url_cursor = match.end()
        url_changes.append(
            NormalizationChange(
                kind="url_escape",
                line=line_no,
                before=_restore_tokens(match.group(0), tokens),
                after=repaired_url,
                message="修复 URL 协议中被错误转义的反斜杠（https\\:// -> https://）",
            )
        )
    if url_changes:
        url_parts.append(masked[url_cursor:])
        masked = "".join(url_parts)
        changes.extend(url_changes)

    def image_repl(match: re.Match[str]) -> str:
        bang = match.group("bang") or ""
        ob = match.group("ob") or ""
        cb = match.group("cb") or ""
        op = match.group("op") or ""
        cp = match.group("cp") or ""
        raw = match.group(0)
        if "\\" not in (bang + ob + cb + op + cp):
            return put(raw)
        alt = match.group("alt") or ""
        url = match.group("url") or ""
        title = match.group("title") or ""
        repaired = f"![{alt}]({url}{(' ' + title) if title else ''})"
        changes.append(
            NormalizationChange(
                kind="image_escape",
                line=line_no,
                before=_restore_tokens(raw, tokens),
                after=_restore_tokens(repaired, tokens),
                message="修复被错误转义的图片 Markdown 标记",
            )
        )
        return put(repaired)

    masked = _ESCAPED_IMAGE_RE.sub(image_repl, masked)

    def link_repl(match: re.Match[str]) -> str:
        ob = match.group("ob") or ""
        cb = match.group("cb") or ""
        op = match.group("op") or ""
        cp = match.group("cp") or ""
        raw = match.group(0)
        if "\\" not in (ob + cb + op + cp):
            return put(raw)
        label = match.group("label") or ""
        url = match.group("url") or ""
        title = match.group("title") or ""
        repaired = f"[{label}]({url}{(' ' + title) if title else ''})"
        changes.append(
            NormalizationChange(
                kind="link_escape",
                line=line_no,
                before=_restore_tokens(raw, tokens),
                after=_restore_tokens(repaired, tokens),
                message="修复被错误转义的链接 Markdown 标记",
            )
        )
        return put(repaired)

    masked = _ESCAPED_LINK_RE.sub(link_repl, masked)
    # 兜底保护 URL 中带反斜杠等未被上面模式匹配的链接，避免被加粗修复改动地址
    masked = _GENERIC_IMAGE_RE.sub(lambda match: put(match.group(0)), masked)
    masked = _GENERIC_LINK_RE.sub(lambda match: put(match.group(0)), masked)
    # 显式 LaTeX 公式行内分隔符同样保护，排在链接处理之后避免误吞转义链接
    masked = _LATEX_MATH_RE.sub(lambda match: put(match.group(0)), masked)
    masked, bold_changes = _repair_escaped_bold(masked, line_no, tokens)
    changes.extend(bold_changes)
    return _restore_tokens(masked, tokens), changes


def _mask_table_protected(line: str, put: Any) -> str:
    masked = _mask_inline_protected(line, put)
    masked = _ESCAPED_IMAGE_RE.sub(lambda match: put(match.group(0)), masked)
    masked = _ESCAPED_LINK_RE.sub(lambda match: put(match.group(0)), masked)
    masked = _GENERIC_IMAGE_RE.sub(lambda match: put(match.group(0)), masked)
    return _GENERIC_LINK_RE.sub(lambda match: put(match.group(0)), masked)


def _unescape_escaped_table_row(line: str) -> str | None:
    """当一行表格的管道符全部被转义时恢复为表格分隔符；已有未转义管道符则不动。"""
    if "\\|" not in line:
        return None
    tokens: list[str] = []

    def put(value: str) -> str:
        tokens.append(value)
        return f"{_TOKEN_PREFIX}{len(tokens) - 1}\x00"

    masked = _mask_table_protected(line, put)
    if "\\|" not in masked or re.search(r"(?<!\\)\|", masked):
        return None
    repaired = re.sub(r"\\+\|", "|", masked)
    if repaired == masked:
        return None
    return _restore_tokens(repaired, tokens)


def _is_table_separator_line(line: str) -> bool:
    cells = [cell.strip() for cell in (line or "").strip().strip("|").split("|")]
    return bool(cells) and all(
        re.fullmatch(r":?-{3,}:?", cell or "") for cell in cells
    )


def _repair_escaped_tables(
    lines: list[str],
    protected: list[bool],
    changes: list[NormalizationChange],
) -> None:
    """按表头 + 分隔行上下文修复整张被转义管道符破坏的 Markdown 表格。"""
    index = 0
    total = len(lines)
    while index + 1 < total:
        if protected[index] or protected[index + 1]:
            index += 1
            continue
        separator = lines[index + 1]
        repaired_separator = _unescape_escaped_table_row(separator)
        if repaired_separator is not None:
            if not _is_table_separator_line(repaired_separator):
                index += 1
                continue
        elif not _is_table_separator_line(separator):
            index += 1
            continue
        header = lines[index]
        if "|" not in header and "\\|" not in header:
            index += 1
            continue
        repaired_header = _unescape_escaped_table_row(header)
        if repaired_header is not None and repaired_header != header:
            changes.append(
                NormalizationChange(
                    kind="table_escape",
                    line=index + 1,
                    before=header,
                    after=repaired_header,
                    message="修复被错误转义的表格管道符",
                )
            )
            lines[index] = repaired_header
        if repaired_separator is not None and repaired_separator != separator:
            changes.append(
                NormalizationChange(
                    kind="table_escape",
                    line=index + 2,
                    before=separator,
                    after=repaired_separator,
                    message="修复被错误转义的表格管道符",
                )
            )
            lines[index + 1] = repaired_separator
        cursor = index + 2
        while cursor < total:
            if protected[cursor] or not lines[cursor].strip():
                break
            if "|" not in lines[cursor] and "\\|" not in lines[cursor]:
                break
            row = lines[cursor]
            repaired_row = _unescape_escaped_table_row(row)
            if repaired_row is not None and repaired_row != row:
                changes.append(
                    NormalizationChange(
                        kind="table_escape",
                        line=cursor + 1,
                        before=row,
                        after=repaired_row,
                        message="修复被错误转义的表格管道符",
                    )
                )
                lines[cursor] = repaired_row
            cursor += 1
        index = cursor


def _directive_variant(name: str, rest: str) -> str | None:
    lower = name.lower()
    if lower == "callout":
        match = _DIRECTIVE_TYPE_RE.search(rest or "")
        value = next((g for g in (match.groups() if match else ()) if g is not None), "").strip().lower()
        return value if value in KNOWN_BLOCK_VARIANTS else None
    return lower if lower in KNOWN_BLOCK_VARIANTS else None


def _section_end(lines: list[str], protected: list[bool], start: int) -> int:
    for index in range(start + 1, len(lines)):
        if protected[index]:
            continue
        if heading_info(lines[index]) is not None:
            return index
    return len(lines)


def _reference_key(line: str) -> str:
    return re.sub(r"\s+", " ", (line or "").strip())


def _merge_duplicate_references(
    lines: list[str],
    protected: list[bool],
    changes: list[NormalizationChange],
) -> tuple[list[str], list[bool]]:
    ref_indices = [
        index
        for index, line in enumerate(lines)
        if not protected[index] and _is_reference_heading(line)
    ]
    if len(ref_indices) > 1:
        keep = ref_indices[0]
        first_end = _section_end(lines, protected, keep)
        seen = {
            _reference_key(lines[index])
            for index in range(keep, first_end)
            if lines[index].strip()
        }
        extras: list[str] = []
        remove: set[int] = set()
        removed_snippets: list[str] = []
        for index in ref_indices[1:]:
            end = _section_end(lines, protected, index)
            for cursor in range(index + 1, end):
                line = lines[cursor]
                if not line.strip():
                    continue
                key = _reference_key(line)
                if key not in seen:
                    seen.add(key)
                    extras.append(line)
            removed_snippets.append(lines[index])
            start = index
            if start > 0 and not lines[start - 1].strip() and not protected[start - 1]:
                start -= 1
            remove.update(range(start, end))
        insert_at = first_end
        while insert_at > keep and not lines[insert_at - 1].strip():
            insert_at -= 1
        new_lines: list[str] = []
        new_protected: list[bool] = []
        inserted = False
        for index, line in enumerate(lines):
            if not inserted and index == insert_at:
                new_lines.extend(extras)
                new_protected.extend([False] * len(extras))
                inserted = True
            if index in remove:
                continue
            new_lines.append(line)
            new_protected.append(protected[index])
        if not inserted:
            new_lines.extend(extras)
            new_protected.extend([False] * len(extras))
        changes.append(
            NormalizationChange(
                kind="duplicate_reference",
                line=ref_indices[1] + 1,
                before="\n".join(removed_snippets),
                after="\n".join(extras),
                message="合并重复的「参考来源」章节并去重条目（保留全部独有内容）",
            )
        )
        lines, protected = new_lines, new_protected

    # 单个参考来源章节内也可能有完全重复的条目
    single = [
        index
        for index, line in enumerate(lines)
        if not protected[index] and _is_reference_heading(line)
    ]
    if len(single) == 1:
        start = single[0]
        end = _section_end(lines, protected, start)
        seen_entries: set[str] = set()
        kept: list[str] = []
        kept_protected: list[bool] = []
        removed_any: list[str] = []
        for index, line in enumerate(lines):
            if index <= start or index >= end:
                kept.append(line)
                kept_protected.append(protected[index])
                continue
            if protected[index]:
                kept.append(line)
                kept_protected.append(True)
                continue
            if not line.strip():
                kept.append(line)
                kept_protected.append(False)
                continue
            key = _reference_key(line)
            if key in seen_entries:
                removed_any.append(line)
                continue
            seen_entries.add(key)
            kept.append(line)
            kept_protected.append(False)
        if removed_any:
            changes.append(
                NormalizationChange(
                    kind="duplicate_reference_entry",
                    line=start + 1,
                    before="\n".join(removed_any),
                    after="",
                    message="移除参考来源章节内完全重复的条目",
                )
            )
            lines, protected = kept, kept_protected
    return lines, protected


def _repair_escaped_fence_line(line: str) -> tuple[str, str | None]:
    r"""修复整行被反斜杠转义的代码围栏（\`\`\`python / \~\~\~）。"""
    match = _ESCAPED_FENCE_RE.match(line or "")
    if not match:
        return line, None
    fence = match.group("fence").replace("\\", "")
    if len(fence) < 3:
        return line, None
    repaired = f"{match.group('indent')}{fence}{match.group('info')}"
    if repaired == line:
        return line, None
    return repaired, repaired


class MarkdownNormalizer:
    """确定性 Markdown 规范化器：只修复可明确识别的错误转义与格式问题。"""

    def normalize(self, markdown: str) -> NormalizationResult:
        original = markdown or ""
        text = original.replace("\r\n", "\n").replace("\r", "\n")
        ends_with_newline = text.endswith("\n")
        raw_lines = text.split("\n")
        if ends_with_newline:
            raw_lines = raw_lines[:-1]
        changes: list[NormalizationChange] = []
        issues: list[dict[str, Any]] = []
        if text != original:
            changes.append(
                NormalizationChange(
                    kind="line_endings",
                    line=1,
                    before="",
                    after="",
                    message="统一换行符为 LF",
                )
            )

        out_lines: list[str] = []
        protected: list[bool] = []
        fence: tuple[str, int] | None = None
        fence_start = 0
        math_block = False
        math_start = 0
        directive_stack: list[tuple[str, int]] = []

        for line_no, line in enumerate(raw_lines, start=1):
            if fence is not None:
                if is_fence_close(line, fence[0], fence[1]):
                    out_lines.append(line)
                    protected.append(True)
                    fence = None
                    continue
                raw_fence_line = line
                repaired_fence, fence_after = _repair_escaped_fence_line(line)
                if fence_after is not None and is_fence_close(
                    repaired_fence, fence[0], fence[1]
                ):
                    line = repaired_fence
                    changes.append(
                        NormalizationChange(
                            kind="code_fence_escape",
                            line=line_no,
                            before=raw_fence_line,
                            after=repaired_fence,
                            message="修复被错误转义的代码围栏标记",
                        )
                    )
                    fence = None
                out_lines.append(line)
                protected.append(True)
                continue
            if math_block:
                out_lines.append(line)
                protected.append(True)
                if "$$" in line:
                    math_block = False
                continue
            raw_fence_line = line
            repaired_fence, fence_after = _repair_escaped_fence_line(line)
            if fence_after is not None:
                line = repaired_fence
                changes.append(
                    NormalizationChange(
                        kind="code_fence_escape",
                        line=line_no,
                        before=raw_fence_line,
                        after=repaired_fence,
                        message="修复被错误转义的代码围栏标记",
                    )
                )
            opened = parse_fence_open(line)
            if opened is not None:
                fence = (opened[0], opened[1])
                fence_start = line_no
                out_lines.append(line)
                protected.append(True)
                continue
            stripped = line.strip()
            if stripped.startswith("$$") and stripped.count("$$") % 2 == 1:
                math_block = True
                math_start = line_no
                out_lines.append(line)
                protected.append(True)
                continue
            # 结构化块围栏：只做检查，不改写内容
            if _DIRECTIVE_CLOSE_RE.match(line):
                if directive_stack:
                    directive_stack.pop()
                else:
                    issues.append(
                        {
                            "code": "stray_directive_close",
                            "severity": "error",
                            "line": line_no,
                            "message": "出现没有对应起始行的 ::: 关闭行",
                            "category": "block",
                        }
                    )
                out_lines.append(line)
                protected.append(False)
                continue
            directive = _DIRECTIVE_OPEN_RE.match(line)
            if directive and line.lstrip(" ").startswith(":::") and not line.lstrip(" ").startswith("::::"):
                name = (directive.group(1) or "").strip().lower()
                rest = directive.group(2) or ""
                if name:
                    variant = _directive_variant(name, rest)
                    if variant is None:
                        issues.append(
                            {
                                "code": "unsupported_directive",
                                "severity": "error",
                                "line": line_no,
                                "message": f"不支持的扩展块 :::{name}（仅支持 callout/opinion/info/warning/takeaway）",
                                "category": "block",
                            }
                        )
                    directive_stack.append((name, line_no))

            repaired = line
            repaired, heading_after = _repair_escaped_heading(repaired)
            if heading_after is not None:
                changes.append(
                    NormalizationChange(
                        kind="heading_escape",
                        line=line_no,
                        before=line,
                        after=repaired,
                        message="修复被错误转义的标题标记",
                    )
                )
            repaired, list_after = _repair_escaped_list_marker(repaired)
            if list_after is not None:
                changes.append(
                    NormalizationChange(
                        kind="list_escape",
                        line=line_no,
                        before=line,
                        after=repaired,
                        message="修复被错误转义的列表标记",
                    )
                )
            repaired, quote_after = _repair_escaped_blockquote(repaired)
            if quote_after is not None:
                changes.append(
                    NormalizationChange(
                        kind="quote_escape",
                        line=line_no,
                        before=line,
                        after=repaired,
                        message="修复被错误转义的引用标记",
                    )
                )
            repaired, inline_changes = _repair_inline_escapes(repaired, line_no)
            changes.extend(inline_changes)
            out_lines.append(repaired)
            protected.append(False)

        if fence is not None:
            issues.append(
                {
                    "code": "unclosed_code_fence",
                    "severity": "error",
                    "line": fence_start,
                    "message": "代码块围栏未闭合（缺少对应的结束围栏）",
                    "category": "structure",
                }
            )
        if math_block:
            issues.append(
                {
                    "code": "unclosed_math_block",
                    "severity": "warning",
                    "line": math_start,
                    "message": "数学公式块（$$）未闭合",
                    "category": "structure",
                }
            )
        for name, line_no in directive_stack:
            issues.append(
                {
                    "code": "unclosed_directive",
                    "severity": "error",
                    "line": line_no,
                    "message": f"未闭合的结构化块 :::{name}（缺少结束行 :::）",
                    "category": "block",
                }
            )

        _repair_escaped_tables(out_lines, protected, changes)
        out_lines, protected = _merge_duplicate_references(out_lines, protected, changes)

        # 规范化多余空行/首尾空行（仅普通文本区域；代码块与公式块内部原样保留）
        blank_changed_line = 0
        normalized_lines: list[str] = []
        normalized_protected: list[bool] = []
        for line_no, (line, is_protected) in enumerate(
            zip(out_lines, protected, strict=False), start=1
        ):
            if is_protected:
                normalized_lines.append(line)
                normalized_protected.append(True)
                continue
            if line.strip() == "":
                if not normalized_lines or (
                    normalized_lines[-1] == "" and not normalized_protected[-1]
                ):
                    blank_changed_line = blank_changed_line or line_no
                    continue
                normalized_lines.append("")
                normalized_protected.append(False)
                if line != "":
                    blank_changed_line = blank_changed_line or line_no
                continue
            normalized_lines.append(line)
            normalized_protected.append(False)
        while (
            normalized_lines
            and normalized_lines[-1] == ""
            and not normalized_protected[-1]
        ):
            normalized_lines.pop()
            normalized_protected.pop()
            blank_changed_line = blank_changed_line or len(out_lines)
        if blank_changed_line:
            changes.append(
                NormalizationChange(
                    kind="blank_lines",
                    line=blank_changed_line,
                    before="",
                    after="",
                    message="规范化多余空行与首尾空行",
                )
            )

        normalized = "\n".join(normalized_lines)
        if ends_with_newline and (normalized_lines or text == "\n"):
            normalized += "\n"
        changed = normalized != original
        diff = _line_diff(original, normalized) if changed else []
        return NormalizationResult(
            original=original,
            normalized=normalized,
            changed=changed,
            changes=changes,
            issues=issues,
            diff=diff,
        )


def normalize_markdown(markdown: str) -> NormalizationResult:
    """便捷函数：规范化 Markdown 并返回完整报告（含变更、问题与行级 Diff）。"""
    return MarkdownNormalizer().normalize(markdown)
