"""Markdown 输出规范化（生成落库、预览、发布与导出共用）。

职责：
- 识别 Markdown 语法上下文（围栏代码块、行内代码、数学公式、结构化块）；
- 只修复**明确属于错误转义**的 Markdown 标记（``\\### 标题``、``!\\[alt\\]\\(url\\)`` 等）；
- 代码块、行内代码、数学公式原样保留；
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
# 图片/链接：分隔符可能被错误转义（\!、\[、\]、\(、\)）
# URL 中排除反斜杠，确保结尾的 \) 被识别为转义的右括号而不是 URL 的一部分
_ESCAPED_IMAGE_RE = re.compile(
    r"(?P<bang>\\?!)"
    r"(?P<ob>\\?)\[(?P<alt>[^\[\]\n]*?)(?P<cb>\\?)\]"
    r"(?P<op>\\?)\((?P<url>[^()\\\s]+)(?:\s+(?P<title>\"[^\"\n]*\"|'[^'\n]*'))?(?P<cp>\\?)\)"
)
_ESCAPED_LINK_RE = re.compile(
    r"(?P<ob>\\?)\[(?P<label>[^\[\]\n]+?)(?P<cb>\\?)\]"
    r"(?P<op>\\?)\((?P<url>[^()\\\s]+)(?:\s+(?P<title>\"[^\"\n]*\"|'[^'\n]*'))?(?P<cp>\\?)\)"
)
_INLINE_CODE_RE = re.compile(r"(`+)([^`\n]+?)\1")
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


def _is_reference_heading(line: str) -> bool:
    info = heading_info(line)
    return bool(info and info[0] == 2 and info[1].strip() in REFERENCE_HEADINGS)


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


def _mask_inline_code(line: str, put: Any) -> str:
    return _INLINE_CODE_RE.sub(lambda match: put(match.group(0)), line)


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


def _repair_escaped_links(line: str, line_no: int) -> tuple[str, list[NormalizationChange]]:
    if "\\" not in line:
        return line, []
    tokens: list[str] = []

    def put(value: str) -> str:
        tokens.append(value)
        return f"{_TOKEN_PREFIX}{len(tokens) - 1}\x00"

    masked = _mask_inline_code(line, put)
    changes: list[NormalizationChange] = []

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
                before=raw,
                after=repaired,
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
            return raw
        label = match.group("label") or ""
        url = match.group("url") or ""
        title = match.group("title") or ""
        repaired = f"[{label}]({url}{(' ' + title) if title else ''})"
        changes.append(
            NormalizationChange(
                kind="link_escape",
                line=line_no,
                before=raw,
                after=repaired,
                message="修复被错误转义的链接 Markdown 标记",
            )
        )
        return put(repaired)

    masked = _ESCAPED_LINK_RE.sub(link_repl, masked)
    return _restore_tokens(masked, tokens), changes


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
                out_lines.append(line)
                protected.append(True)
                if is_fence_close(line, fence[0], fence[1]):
                    fence = None
                continue
            if math_block:
                out_lines.append(line)
                protected.append(True)
                if "$$" in line:
                    math_block = False
                continue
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
                            "severity": "warning",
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
                                "severity": "warning",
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
            repaired, link_changes = _repair_escaped_links(repaired, line_no)
            changes.extend(link_changes)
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
