"""最终校验确定性审计 + 分项质量报告。

覆盖用户要求的最终检查项（全部不依赖模型、可重复、带原文位置）：
- 内部 fact ID 泄漏（如 ``fact-7`` / ``fact_7``）；
- Markdown 标题层级一致性（跳级、H1、重复标题、空标题、缺空格）；
- 多余反斜杠与错误转义（``\\###`` / ``\\[...\\](...)`` / ``\\*\\*`` 等）；
- 表格格式（分隔行非法、列数不一致、缺分隔行）；
- 自定义 admonition 转换检查（未闭合 / 不支持类型 / 未转换语法）；
- 无效参考来源检测（复用参考来源质量与 Markdown 参考来源校验）；
- 引用行号范围校验（参考来源、行内 ``file.py:12-20``、GitHub ``#L`` 锚点、
  事实证据行号均不得超过来源文件实际行数）；
- 固定开头/结尾位置校验（固定开头必须在所有章节标题之前，结尾与签名在全文最后）。

同时提供 8 个分项质量报告（事实准确性 / 证据完整性 / 技术分析深度 / 作者风格 /
公众号阅读体验 / 文章结构 / Markdown 格式 / 图片使用情况），每项列出具体问题、
原文位置与处理状态（open/fixed/resolved/not_applicable）。

设计约束：代码块、行内代码、链接 URL、数学公式与 HTML 标签在检查前统一屏蔽，
避免把代码里的反斜杠、`fact-7`、`|` 等误判为正文问题；正常转义字符
（如 ``\\*``、``\\[``、``\\\\``）不报错。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from mediaflow.publishers.markdown_normalizer import (
    KNOWN_BLOCK_VARIANTS,
    heading_info,
    is_fence_close,
    is_reference_heading,
    parse_fence_open,
)

# ---------------------------------------------------------------------------
# 行扫描与屏蔽
# ---------------------------------------------------------------------------

_FACT_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_])(fact[-_]\d+|fact\s*#\s*\d+)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_INLINE_CODE_RE = re.compile(r"(`+)([^`\n]*?)\1")
_LINK_DEST_RE = re.compile(r"(!?\[[^\]\n]*\]\()([^)\n]*)(\))")
_URL_RE = re.compile(r"https?://[^\s)>\]]+")
_INLINE_MATH_RE = re.compile(r"(?<!\$)\$(?!\$)[^$\n]+\$(?!\$)")
_HTML_TAG_RE = re.compile(r"<[^>\n]+>")
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*$")
_HEADING_MISSING_SPACE_RE = re.compile(r"^ {0,3}(#{1,6})[^#\s]")
_DIRECTIVE_OPEN_RE = re.compile(r"^ {0,3}:::\s*([A-Za-z][\w-]*)?\s*(.*?)\s*$")
_DIRECTIVE_CLOSE_RE = re.compile(r"^ {0,3}:::\s*$")
_DIRECTIVE_TYPE_RE = re.compile(
    r"""type\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"']+))""",
    re.IGNORECASE,
)
_GITHUB_CALLOUT_RE = re.compile(
    r"^\s*>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*", re.IGNORECASE
)
_UNCONVERTED_ADMONITION_RE = re.compile(
    r"^\s*(?:\{\{[<%]\s*(?:hint|note|warning|tip|admonition)\b|!!!\s+[A-Za-z]+)"
)
_REFERENCE_URL_RE = re.compile(r"https?://[^\s)>\]]+", re.IGNORECASE)
_PLACEHOLDER_URL_RE = re.compile(
    r"https?://(?:example\.(?:com|org|net)|localhost|127\.0\.0\.1|placeholder[^/\s]*)",
    re.IGNORECASE,
)
_SOURCE_EXT = r"(?:py|ts|tsx|js|jsx|go|rs|java|kt|md|rst|json|toml|yaml|yml|sh|rb|php|c|cpp|h|cs|swift|vue|svelte)"
_INLINE_CITATION_RE = re.compile(
    rf"([A-Za-z0-9_./-]+\.{_SOURCE_EXT}):(\d+)(?:\s*-\s*(\d+))?",
    re.IGNORECASE,
)
_GITHUB_ANCHOR_RE = re.compile(
    r"https?://github\.com/[^/\s]+/[^/\s]+/blob/[^/\s]+/([^#\s)]+)#L(\d+)(?:-L(\d+))?",
    re.IGNORECASE,
)
_SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?$")
_SEPARATOR_LIKE_RE = re.compile(r"^[\s|:\-]+$")
_DRIVE_PATH_RE = re.compile(r"[A-Za-z]:\\")

_CATEGORY_DIMENSION = {
    "internal_fact_id": "markdown_format",
    "escape": "markdown_format",
    "table": "markdown_format",
    "admonition": "markdown_format",
    "markdown_syntax": "markdown_format",
    "heading": "article_structure",
    "reference": "evidence_completeness",
    "line_range": "evidence_completeness",
    "brand": "author_style",
}


def _blank(match: re.Match[str]) -> str:
    return " " * len(match.group(0))


def _mask_inline(line: str) -> str:
    """屏蔽行内代码、链接目标、URL、数学公式与 HTML 标签（保持字符长度不变）。"""
    text = line or ""
    text = _INLINE_CODE_RE.sub(_blank, text)
    text = _LINK_DEST_RE.sub(
        lambda m: m.group(1) + " " * len(m.group(2)) + m.group(3), text
    )
    text = _URL_RE.sub(_blank, text)
    text = _INLINE_MATH_RE.sub(_blank, text)
    text = _HTML_TAG_RE.sub(_blank, text)
    return text


def scan_content_lines(content: str) -> list[dict[str, Any]]:
    """按行扫描正文，标记代码块/公式块并生成屏蔽后的行文本。"""
    text = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = text.split("\n")
    rows: list[dict[str, Any]] = []
    fence: tuple[str, int] | None = None
    math_block = False
    for line_no, raw in enumerate(raw_lines, start=1):
        if fence is not None:
            rows.append({"line": line_no, "raw": raw, "kind": "code", "masked": ""})
            if is_fence_close(raw, fence[0], fence[1]):
                fence = None
            continue
        if math_block:
            rows.append({"line": line_no, "raw": raw, "kind": "math", "masked": ""})
            if "$$" in raw:
                math_block = False
            continue
        opened = parse_fence_open(raw)
        if opened is not None:
            fence = (opened[0], opened[1])
            rows.append({"line": line_no, "raw": raw, "kind": "code", "masked": ""})
            continue
        stripped = raw.strip()
        if stripped.startswith("$$") and stripped.count("$$") % 2 == 1:
            math_block = True
            rows.append({"line": line_no, "raw": raw, "kind": "math", "masked": ""})
            continue
        rows.append({
            "line": line_no,
            "raw": raw,
            "kind": "normal",
            "masked": _mask_inline(raw),
        })
    return rows


def _audit_issue(
    code: str,
    message: str,
    *,
    category: str,
    line: int | None = None,
    excerpt: str = "",
    severity: str = "major",
    dimension: str = "",
    suggestion: str = "",
    evidence: dict[str, Any] | None = None,
    status: str = "open",
) -> dict[str, Any]:
    return {
        "code": code,
        "issue_type": code,
        "category": category,
        "severity": severity,
        "dimension": dimension or _CATEGORY_DIMENSION.get(category, "markdown_format"),
        "message": message,
        "location": f"第 {line} 行" if line else "全文",
        "line": line,
        "excerpt": (excerpt or "")[:200],
        "suggestion": suggestion,
        "status": status,
        "evidence": evidence or {},
    }


def _line_excerpt(raw: str, limit: int = 200) -> str:
    return (raw or "").strip()[:limit]


# ---------------------------------------------------------------------------
# 1. 内部 fact ID 检测
# ---------------------------------------------------------------------------


def detect_internal_fact_ids(content: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for row in scan_content_lines(content):
        if row["kind"] != "normal":
            continue
        for match in _FACT_ID_RE.finditer(row["masked"]):
            token = match.group(1).strip()
            key = (row["line"], token.lower())
            if key in seen:
                continue
            seen.add(key)
            issues.append(
                _audit_issue(
                    "internal_fact_id",
                    f"正文出现内部事实 ID「{token}」，会向读者泄漏内部数据标识",
                    category="internal_fact_id",
                    severity="critical",
                    line=row["line"],
                    excerpt=_line_excerpt(row["raw"]),
                    suggestion="删除内部 fact ID，改为自然语言引用事实内容或参考来源",
                    evidence={"token": token},
                )
            )
    return issues


# ---------------------------------------------------------------------------
# 2. Markdown 标题层级一致性
# ---------------------------------------------------------------------------


def check_heading_hierarchy(content: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    headings: list[dict[str, Any]] = []
    seen_titles: dict[str, int] = {}
    for row in scan_content_lines(content):
        if row["kind"] != "normal":
            continue
        line = row["raw"]
        stripped = line.strip()
        info = heading_info(line)
        if info is not None:
            level, title = info
            headings.append({
                "level": level,
                "title": title,
                "line": row["line"],
                "raw": stripped,
            })
            if not title.strip():
                issues.append(
                    _audit_issue(
                        "empty_heading",
                        f"第 {row['line']} 行是空标题（{'#' * level}）",
                        category="heading",
                        severity="major",
                        line=row["line"],
                        excerpt=_line_excerpt(line),
                        suggestion="补全标题文字或删除该标题",
                    )
                )
            else:
                key = re.sub(r"\s+", "", title)
                if key in seen_titles:
                    issues.append(
                        _audit_issue(
                            "duplicate_heading",
                            f"标题「{title}」与第 {seen_titles[key]} 行重复（第 {row['line']} 行）",
                            category="heading",
                            severity="minor",
                            line=row["line"],
                            excerpt=_line_excerpt(line),
                            suggestion="合并重复章节或改写其中一个标题",
                            evidence={"first_line": seen_titles[key]},
                        )
                    )
                else:
                    seen_titles[key] = row["line"]
            continue
        missing = _HEADING_MISSING_SPACE_RE.match(line)
        if missing:
            issues.append(
                _audit_issue(
                    "heading_missing_space",
                    f"第 {row['line']} 行标题 # 后缺少空格，不会被解析为标题",
                    category="heading",
                    severity="major",
                    line=row["line"],
                    excerpt=_line_excerpt(line),
                    suggestion="在 # 与标题文字之间补一个空格",
                )
            )

    previous_level = 0
    for index, heading in enumerate(headings):
        level = int(heading["level"])
        line = int(heading["line"])
        if index == 0:
            if level >= 3:
                issues.append(
                    _audit_issue(
                        "heading_first_level_deep",
                        f"首个标题为 H{level}（第 {line} 行），建议从 H2 开始",
                        category="heading",
                        severity="minor",
                        line=line,
                        excerpt=_line_excerpt(heading["raw"]),
                        suggestion="将首个章节标题调整为 H2",
                    )
                )
        elif level > previous_level + 1:
            issues.append(
                _audit_issue(
                    "heading_level_jump",
                    f"标题层级跳跃：H{previous_level} → H{level}（第 {line} 行）",
                    category="heading",
                    severity="minor",
                    line=line,
                    excerpt=_line_excerpt(heading["raw"]),
                    suggestion="补齐中间层级或调整为连续层级",
                )
            )
        if level == 1:
            issues.append(
                _audit_issue(
                    "heading_h1",
                    f"第 {line} 行使用了一级标题 H1（与文章标题重复，建议正文从 H2 开始）",
                    category="heading",
                    severity="minor",
                    line=line,
                    excerpt=_line_excerpt(heading["raw"]),
                    suggestion="将正文一级标题改为二级标题 H2",
                )
            )
        previous_level = level
    return issues


# ---------------------------------------------------------------------------
# 3. 多余反斜杠与错误转义
# ---------------------------------------------------------------------------

_ESCAPE_PATTERNS: list[tuple[str, str, str, re.Pattern[str], str]] = [
    (
        "escaped_heading",
        "major",
        "标题标记被错误转义（如 \\###），标题无法渲染",
        re.compile(r"^ {0,3}\\#{1,6}\s+"),
        "去掉标题标记前的反斜杠，让 Markdown 正常识别为标题",
    ),
    (
        "escaped_link",
        "major",
        "链接括号被错误转义（如 \\[文字\\](地址)），链接无法渲染",
        re.compile(r"\\\[[^\]\n]{0,160}\\?\]\("),
        "去掉链接方括号与圆括号前的反斜杠",
    ),
    (
        "escaped_image",
        "major",
        "图片语法被错误转义（如 \\!\\[说明\\](地址)），图片无法渲染",
        re.compile(r"\\!\\\[|!\\\["),
        "去掉图片标记前的反斜杠",
    ),
    (
        "escaped_bold",
        "major",
        "加粗标记被错误转义（如 \\*\\*加粗\\*\\*），加粗无法渲染",
        re.compile(r"(?:\\\*){2}[^*\n]+(?:\\\*){2}"),
        "去掉加粗星号前的反斜杠",
    ),
    (
        "escaped_underscore_bold",
        "minor",
        "下划线加粗标记被错误转义（如 \\_\\_文字\\_\\_）",
        re.compile(r"(?:\\_){2}[^_\n]+(?:\\_){2}"),
        "去掉下划线标记前的反斜杠",
    ),
    (
        "repeated_backslash",
        "minor",
        "存在多余反斜杠（连续反斜杠或反斜杠重复转义 Markdown 标记）",
        re.compile(r"\\{3,}|\\{2,}(?=[#*_\[\]()`>|~!\-])"),
        "保留单个必要转义或删除多余反斜杠",
    ),
]
_INVALID_ESCAPE_RE = re.compile(r"\\(?=[A-Za-z\u4e00-\u9fff])")


def detect_bad_escapes(content: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for row in scan_content_lines(content):
        if row["kind"] != "normal":
            continue
        masked = row["masked"]
        for code, severity, message, pattern, suggestion in _ESCAPE_PATTERNS:
            match = pattern.search(masked)
            if not match:
                continue
            if (code, row["line"]) in seen:
                continue
            seen.add((code, row["line"]))
            issues.append(
                _audit_issue(
                    code,
                    f"{message}：{match.group(0)[:60]}",
                    category="escape",
                    severity=severity,
                    line=row["line"],
                    excerpt=_line_excerpt(row["raw"]),
                    suggestion=suggestion,
                    evidence={"match": match.group(0)[:80]},
                )
            )
        # 非法转义：反斜杠后跟字母/中文（正常转义只对 ASCII 标点生效）；
        # 跳过 Windows 路径（C:\Users）与已被 \\ 转义的情况。
        if _DRIVE_PATH_RE.search(masked):
            continue
        for match in _INVALID_ESCAPE_RE.finditer(masked):
            start = match.start()
            if start > 0 and masked[start - 1] == "\\":
                continue
            char = masked[start + 1] if start + 1 < len(masked) else ""
            if not char:
                continue
            if ("invalid_escape", row["line"]) in seen:
                continue
            seen.add(("invalid_escape", row["line"]))
            issues.append(
                _audit_issue(
                    "invalid_escape",
                    f"无效转义「\\{char}」：反斜杠后跟字母/中文不会按预期转义，会原样显示",
                    category="escape",
                    severity="minor",
                    line=row["line"],
                    excerpt=_line_excerpt(row["raw"]),
                    suggestion="删除多余反斜杠；若需展示代码/路径请放入行内代码",
                    evidence={"char": char},
                )
            )
            break
    return issues


# ---------------------------------------------------------------------------
# 4. 表格格式校验
# ---------------------------------------------------------------------------


def _split_row(line: str) -> list[str]:
    raw = line.strip()
    if raw.startswith("|"):
        raw = raw[1:]
    if raw.endswith("|") and not raw.endswith("\\|"):
        raw = raw[:-1]
    cells = re.split(r"(?<!\\)\|", raw)
    return [cell.strip() for cell in cells]


def _is_separator_like(line: str) -> bool:
    stripped = (line or "").strip()
    if "|" not in stripped or "-" not in stripped:
        return False
    if not _SEPARATOR_LIKE_RE.match(stripped):
        return False
    cells = _split_row(stripped)
    return bool(cells) and all(bool(cell) for cell in cells)


def check_table_format(content: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    rows = [row for row in scan_content_lines(content) if row["kind"] == "normal"]
    index = 0
    reported_missing: set[int] = set()
    while index < len(rows):
        row = rows[index]
        masked = row["masked"]
        if "|" not in masked:
            index += 1
            continue
        next_row = rows[index + 1] if index + 1 < len(rows) else None
        if next_row is None or not _is_separator_like(next_row["masked"]):
            # 连续以 | 包裹的多行但缺少分隔行 → 表格无法解析
            if (
                row["line"] not in reported_missing
                and masked.strip().startswith("|")
                and masked.strip().endswith("|")
                and next_row is not None
                and next_row["masked"].strip().startswith("|")
                and next_row["masked"].strip().endswith("|")
                and next_row["line"] == row["line"] + 1
            ):
                reported_missing.add(row["line"])
                issues.append(
                    _audit_issue(
                        "table_missing_separator",
                        "表格缺少表头分隔行（| --- | --- |），无法渲染为表格",
                        category="table",
                        severity="major",
                        line=row["line"],
                        excerpt=_line_excerpt(row["raw"]),
                        suggestion="在表头下方补充分隔行，例如 | --- | --- |",
                    )
                )
            index += 1
            continue
        # 找到表格块：表头 + 分隔行 + 后续连续含 | 的行
        header_cells = _split_row(row["masked"])
        sep_cells = _split_row(next_row["masked"])
        invalid_cells = [
            cell for cell in sep_cells if not _SEPARATOR_CELL_RE.match(cell or "")
        ]
        if invalid_cells:
            issues.append(
                _audit_issue(
                    "table_separator_invalid",
                    f"表格分隔行格式非法（第 {next_row['line']} 行：{', '.join(invalid_cells)[:80]}），"
                    "每个单元格至少需要 3 个短横线",
                    category="table",
                    severity="major",
                    line=next_row["line"],
                    excerpt=_line_excerpt(next_row["raw"]),
                    suggestion="将分隔行改为 | --- | --- | 形式（可加 : 控制对齐）",
                )
            )
        if len(header_cells) != len(sep_cells):
            issues.append(
                _audit_issue(
                    "table_column_mismatch",
                    f"第 {row['line']} 行表格分隔行列数（{len(sep_cells)}）"
                    f"与表头（{len(header_cells)}）不一致",
                    category="table",
                    severity="minor",
                    line=row["line"],
                    excerpt=_line_excerpt(row["raw"]),
                    suggestion="统一表头与分隔行的列数",
                )
            )
        width = len(header_cells)
        cursor = index + 2
        while cursor < len(rows):
            body = rows[cursor]
            if body["line"] != rows[cursor - 1]["line"] + 1:
                break
            if "|" not in body["masked"] or not body["masked"].strip():
                break
            if _is_separator_like(body["masked"]):
                cursor += 1
                continue
            cells = _split_row(body["masked"])
            if len(cells) != width:
                issues.append(
                    _audit_issue(
                        "table_column_mismatch",
                        f"第 {body['line']} 行表格列数（{len(cells)}）与表头（{width}）不一致",
                        category="table",
                        severity="minor",
                        line=body["line"],
                        excerpt=_line_excerpt(body["raw"]),
                        suggestion="补齐或删除多余的单元格分隔符",
                    )
                )
            cursor += 1
        index = max(cursor, index + 1)
    return issues


# ---------------------------------------------------------------------------
# 5. 自定义 admonition 转换检查
# ---------------------------------------------------------------------------


def _directive_variant(name: str, rest: str) -> str | None:
    lower = name.lower()
    if lower == "callout":
        match = _DIRECTIVE_TYPE_RE.search(rest or "")
        value = next((g for g in (match.groups() if match else ()) if g is not None), "")
        value = value.strip().lower()
        return value if value in KNOWN_BLOCK_VARIANTS else None
    return lower if lower in KNOWN_BLOCK_VARIANTS else None


def check_admonitions(content: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    stack: list[tuple[str, int]] = []
    for row in scan_content_lines(content):
        if row["kind"] != "normal":
            continue
        line = row["raw"]
        if _DIRECTIVE_CLOSE_RE.match(line):
            if stack:
                stack.pop()
            else:
                issues.append(
                    _audit_issue(
                        "stray_directive_close",
                        "出现没有对应起始行的 ::: 关闭行",
                        category="admonition",
                        severity="major",
                        line=row["line"],
                        excerpt=_line_excerpt(line),
                        suggestion="删除多余的 ::: 行或补齐对应的起始行",
                    )
                )
            continue
        match = _DIRECTIVE_OPEN_RE.match(line)
        if match and line.lstrip(" ").startswith(":::") and not line.lstrip(" ").startswith("::::"):
            name = (match.group(1) or "").strip().lower()
            rest = match.group(2) or ""
            if name:
                if _directive_variant(name, rest) is None:
                    issues.append(
                        _audit_issue(
                            "unsupported_admonition",
                            f"不支持的扩展块 :::{name}（仅支持 callout/opinion/info/warning/takeaway），"
                            "渲染时会降级为普通文本",
                            category="admonition",
                            severity="major",
                            line=row["line"],
                            excerpt=_line_excerpt(line),
                            suggestion="改用 :::info / :::warning / :::callout type=\"important\" 等受支持写法",
                        )
                    )
                stack.append((name, row["line"]))
            continue
        if _GITHUB_CALLOUT_RE.match(line):
            issues.append(
                _audit_issue(
                    "unconverted_admonition",
                    "检测到 GitHub 风格提示块 [!NOTE]/[!WARNING]，未转换为本项目支持的 ::: 扩展块，"
                    "发布时会按普通引用显示",
                    category="admonition",
                    severity="minor",
                    line=row["line"],
                    excerpt=_line_excerpt(line),
                    suggestion="改为 :::info / :::warning 等受支持的扩展块",
                )
            )
        elif _UNCONVERTED_ADMONITION_RE.match(line):
            issues.append(
                _audit_issue(
                    "unconverted_admonition",
                    "检测到未转换的自定义 admonition 语法，渲染时不会生效",
                    category="admonition",
                    severity="major",
                    line=row["line"],
                    excerpt=_line_excerpt(line),
                    suggestion="改为 :::info / :::warning / :::callout 等受支持的扩展块",
                )
            )
    for name, line_no in stack:
        issues.append(
            _audit_issue(
                "unclosed_admonition",
                f"未闭合的结构化块 :::{name}（缺少结束行 :::），后续内容会被错误包含",
                category="admonition",
                severity="critical",
                line=line_no,
                excerpt=_line_excerpt(content.split("\n")[line_no - 1] if line_no <= len(content.split("\n")) else ""),
                suggestion="在块内容结束处补上 ::: 关闭行",
            )
        )
    return issues


# ---------------------------------------------------------------------------
# 6. Markdown 可渲染性（未闭合代码围栏 / 损坏图片链接语法等）
# ---------------------------------------------------------------------------


def check_markdown_renderability(content: str) -> list[dict[str, Any]]:
    """复用结构校验的错误级问题：无法正常渲染的 Markdown 必须被捕获。"""
    try:
        from mediaflow.publishers.markdown_validation import validate_markdown_structure
    except Exception:  # pragma: no cover
        return []
    report = validate_markdown_structure(content or "")
    issues: list[dict[str, Any]] = []
    handled_categories = {"heading", "table", "reference", "block"}
    for item in report.get("issues") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "markdown_issue")
        severity = str(item.get("severity") or "warning").lower()
        category = str(item.get("category") or "structure")
        if category in handled_categories:
            continue
        if severity != "error" and code != "unclosed_math_block":
            continue
        issues.append(
            _audit_issue(
                code,
                f"Markdown 无法正常渲染：{item.get('message') or code}",
                category="markdown_syntax",
                severity="critical" if severity == "error" else "major",
                line=int(item.get("line") or 0) or None,
                excerpt="",
                suggestion="修复 Markdown 语法后重新校验",
                evidence={"source": "validate_markdown_structure", "code": code},
            )
        )
    return issues


# ---------------------------------------------------------------------------
# 7. 无效参考来源检测
# ---------------------------------------------------------------------------


def _reference_issues_from_quality(reference_quality: dict | None) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for item in (reference_quality or {}).get("issues") or []:
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity") or "").lower()
        level = str(item.get("level") or "").upper()
        is_blocker = level == "BLOCKER" or severity == "error" or bool(item.get("blocker"))
        code = str(item.get("code") or "reference_issue")
        title = str(item.get("title") or item.get("url") or item.get("file_path") or "")
        issues.append(
            _audit_issue(
                code,
                f"参考来源：{item.get('message') or code}",
                category="reference",
                severity="critical" if is_blocker else "major",
                line=None,
                excerpt=title[:200],
                suggestion="修正或删除无效参考来源，确保 URL、文件路径、行号与证据一致",
                evidence={
                    "code": code,
                    "url": item.get("url") or "",
                    "file_path": item.get("file_path") or "",
                    "level": "BLOCKER" if is_blocker else "WARNING",
                },
            )
        )
    return issues


def _reference_issues_from_markdown(content: str) -> list[dict[str, Any]]:
    try:
        from mediaflow.publishers.markdown_validation import validate_markdown_references
    except Exception:  # pragma: no cover - 极端导入失败时降级
        return []
    report = validate_markdown_references(content or "")
    issues: list[dict[str, Any]] = []
    for item in report.get("issues") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "reference_issue")
        is_error = str(item.get("severity") or "").lower() == "error"
        issues.append(
            _audit_issue(
                code,
                f"参考来源：{item.get('message') or code}",
                category="reference",
                severity="critical" if is_error else "major",
                line=int(item.get("line") or 0) or None,
                excerpt=str(item.get("url") or item.get("title") or "")[:200],
                suggestion="修正参考来源格式与链接，避免无效或重复条目",
                evidence={
                    "code": code,
                    "url": item.get("url") or "",
                    "level": "BLOCKER" if is_error else "WARNING",
                },
            )
        )
    return issues


def check_invalid_references(
    content: str,
    *,
    reference_quality: dict | None = None,
) -> list[dict[str, Any]]:
    issues = _reference_issues_from_quality(reference_quality)
    issues.extend(_reference_issues_from_markdown(content))
    # 参考来源章节中的占位/本地地址
    in_refs = False
    ref_heading_level = 0
    for row in scan_content_lines(content):
        if row["kind"] != "normal":
            continue
        line = row["raw"]
        if is_reference_heading(line):
            in_refs = True
            info = heading_info(line)
            ref_heading_level = int(info[0]) if info else 2
            continue
        if in_refs:
            info = heading_info(line)
            if info is not None and int(info[0]) <= ref_heading_level:
                in_refs = False
                continue
            if _PLACEHOLDER_URL_RE.search(line):
                issues.append(
                    _audit_issue(
                        "placeholder_reference_url",
                        "参考来源包含占位/本地地址，无法作为真实来源",
                        category="reference",
                        severity="critical",
                        line=row["line"],
                        excerpt=_line_excerpt(line),
                        suggestion="替换为真实可访问的来源 URL 或删除该条目",
                    )
                )
    # 去重（同一 code + 同一 message）
    unique: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in issues:
        key = (str(item.get("code")), str(item.get("message")))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


# ---------------------------------------------------------------------------
# 7. 引用行号范围校验
# ---------------------------------------------------------------------------


def _source_line_counts(sources: list[dict] | None) -> dict[str, int]:
    if not sources:
        return {}
    try:
        from mediaflow.pipeline.fact_evidence import _source_file_metadata
    except Exception:  # pragma: no cover
        return {}
    _known, line_counts, _index = _source_file_metadata(sources)
    return {str(k).lstrip("/"): int(v) for k, v in (line_counts or {}).items() if v}


def _safe_int(value: Any) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def check_line_number_ranges(
    content: str,
    *,
    facts: list[dict] | None = None,
    sources: list[dict] | None = None,
    references: list[dict] | None = None,
) -> list[dict[str, Any]]:
    line_counts = _source_line_counts(sources)
    issues: list[dict[str, Any]] = []
    if not line_counts:
        return issues

    def add_out_of_range(
        code: str,
        *,
        path: str,
        start: int,
        end: int | None,
        max_lines: int,
        line: int | None,
        excerpt: str,
    ) -> None:
        issues.append(
            _audit_issue(
                code,
                f"引用行号超出文件实际范围：{path}:{start}-{end or start}（共 {max_lines} 行）",
                category="line_range",
                severity="critical",
                line=line,
                excerpt=excerpt,
                suggestion="核对来源文件行号，改为实际存在的行号范围",
                evidence={"file_path": path, "line_start": start, "line_end": end, "max_lines": max_lines},
            )
        )

    for ref in references or []:
        if not isinstance(ref, dict):
            continue
        path = str(ref.get("file_path") or "").strip().lstrip("/")
        if not path or path not in line_counts:
            continue
        max_lines = line_counts[path]
        start = _safe_int(ref.get("line_start"))
        end = _safe_int(ref.get("line_end"))
        if start is None:
            continue
        if end is not None and end < start:
            issues.append(
                _audit_issue(
                    "invalid_line_range",
                    f"参考来源行号范围无效：{path}:{start}-{end}",
                    category="line_range",
                    severity="critical",
                    line=None,
                    excerpt=str(ref.get("title") or path)[:200],
                    suggestion="确保结束行号不小于起始行号",
                )
            )
            continue
        if start > max_lines or (end is not None and end > max_lines):
            add_out_of_range(
                "line_out_of_range",
                path=path,
                start=start,
                end=end,
                max_lines=max_lines,
                line=None,
                excerpt=str(ref.get("title") or ref.get("url") or path)[:200],
            )

    for fact in facts or []:
        if not isinstance(fact, dict):
            continue
        path = str(fact.get("source_file_path") or "").strip().lstrip("/")
        if not path or path not in line_counts:
            continue
        max_lines = line_counts[path]
        start = _safe_int(fact.get("source_line_start"))
        end = _safe_int(fact.get("source_line_end"))
        if start is None:
            continue
        if end is not None and end < start:
            issues.append(
                _audit_issue(
                    "invalid_line_range",
                    f"事实证据行号范围无效：{path}:{start}-{end}",
                    category="line_range",
                    severity="major",
                    line=None,
                    excerpt=str(fact.get("fact_text") or fact.get("fact_id") or path)[:200],
                    suggestion="确保事实证据行号范围有效",
                )
            )
            continue
        if start > max_lines or (end is not None and end > max_lines):
            add_out_of_range(
                "fact_line_out_of_range",
                path=path,
                start=start,
                end=end,
                max_lines=max_lines,
                line=None,
                excerpt=str(fact.get("fact_text") or fact.get("fact_id") or path)[:200],
            )

    for row in scan_content_lines(content):
        if row["kind"] != "normal":
            continue
        raw = row["raw"]
        masked = row["masked"]
        for match in _INLINE_CITATION_RE.finditer(masked):
            path = match.group(1).strip().lstrip("/")
            if path not in line_counts:
                continue
            start = _safe_int(match.group(2))
            end = _safe_int(match.group(3))
            if start is None:
                continue
            max_lines = line_counts[path]
            if end is not None and end < start:
                issues.append(
                    _audit_issue(
                        "invalid_line_range",
                        f"正文引用行号范围无效：{path}:{start}-{end}",
                        category="line_range",
                        severity="major",
                        line=row["line"],
                        excerpt=_line_excerpt(raw),
                        suggestion="确保结束行号不小于起始行号",
                    )
                )
                continue
            if start > max_lines or (end is not None and end > max_lines):
                add_out_of_range(
                    "citation_line_out_of_range",
                    path=path,
                    start=start,
                    end=end,
                    max_lines=max_lines,
                    line=row["line"],
                    excerpt=_line_excerpt(raw),
                )
        for match in _GITHUB_ANCHOR_RE.finditer(raw):
            path = match.group(1).strip().lstrip("/")
            if path not in line_counts:
                continue
            start = _safe_int(match.group(2))
            end = _safe_int(match.group(3))
            if start is None:
                continue
            max_lines = line_counts[path]
            if start > max_lines or (end is not None and end > max_lines):
                add_out_of_range(
                    "citation_line_out_of_range",
                    path=path,
                    start=start,
                    end=end,
                    max_lines=max_lines,
                    line=row["line"],
                    excerpt=_line_excerpt(raw),
                )

    unique: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int | None]] = set()
    for item in issues:
        key = (str(item.get("code")), str(item.get("message")), item.get("line"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


# ---------------------------------------------------------------------------
# 8. 固定开头/结尾位置校验
# ---------------------------------------------------------------------------


def _line_of_text(content: str, text: str, *, last: bool = False) -> int | None:
    needle = (text or "").strip()
    if not needle:
        return None
    normalized = content or ""
    index = normalized.rfind(needle) if last else normalized.find(needle)
    if index < 0:
        # 模板可能含变量，退化为首行匹配
        first_line = needle.split("\n")[0].strip()
        if not first_line:
            return None
        index = normalized.rfind(first_line) if last else normalized.find(first_line)
        if index < 0:
            return None
    return normalized.count("\n", 0, index) + 1


def check_brand_positions(
    content: str,
    *,
    brand_config: dict | None = None,
    brand_validation: dict | None = None,
) -> list[dict[str, Any]]:
    validation = brand_validation
    if validation is None:
        if not brand_config:
            return []
        try:
            from mediaflow.branding.service import validate_brand_application
        except Exception:  # pragma: no cover
            return []
        validation = validate_brand_application(content or "", brand_config or {})
    if not isinstance(validation, dict) or validation.get("skipped"):
        return []
    checks = validation.get("checks") or {}
    issues: list[dict[str, Any]] = []
    lines = (content or "").split("\n")
    last_line = len(lines) if lines else 1
    for line_no in range(len(lines), 0, -1):
        if lines[line_no - 1].strip():
            last_line = line_no
            break

    opening = checks.get("opening") or {}
    if opening.get("enabled"):
        expected = str(opening.get("expected") or "")
        if not opening.get("passed") or opening.get("at_top") is False:
            issues.append(
                _audit_issue(
                    "fixed_opening_position",
                    "固定开头未位于正文最前（必须位于所有章节标题之前）",
                    category="brand",
                    severity="major",
                    line=1,
                    excerpt=expected[:200],
                    suggestion="将固定开头移动到所有章节标题之前",
                )
            )
        if int(opening.get("found_count") or 0) > 1:
            issues.append(
                _audit_issue(
                    "fixed_opening_duplicate",
                    f"固定开头在正文中出现 {int(opening.get('found_count') or 0)} 次（应只出现一次）",
                    category="brand",
                    severity="major",
                    line=_line_of_text(content, expected),
                    excerpt=expected[:200],
                    suggestion="删除重复的固定开头，只保留正文最前一处",
                )
            )
    ending = checks.get("ending") or {}
    if ending.get("enabled"):
        expected = str(ending.get("expected") or "")
        if not ending.get("passed"):
            issues.append(
                _audit_issue(
                    "fixed_ending_position",
                    "固定结尾未位于正文预期结尾位置（应在全文最后，签名之前）",
                    category="brand",
                    severity="major",
                    line=last_line,
                    excerpt=expected[:200],
                    suggestion="将固定结尾移动到正文结尾（签名之前）",
                )
            )
        if int(ending.get("found_count") or 0) > 1:
            issues.append(
                _audit_issue(
                    "fixed_ending_duplicate",
                    f"固定结尾在正文中出现 {int(ending.get('found_count') or 0)} 次（应只出现一次）",
                    category="brand",
                    severity="major",
                    line=_line_of_text(content, expected, last=True),
                    excerpt=expected[:200],
                    suggestion="删除重复的固定结尾",
                )
            )
    signature = checks.get("signature") or {}
    if signature.get("enabled"):
        expected = str(signature.get("expected") or "")
        found_count = int(signature.get("found_count") or 0)
        if not signature.get("passed"):
            if found_count == 0:
                code = "fixed_signature_missing"
                message = "作者签名未生效：正文未包含预期签名"
            elif found_count > 1:
                code = "fixed_signature_duplicate"
                message = f"作者签名出现 {found_count} 次（应恰好 1 次）"
            else:
                code = "fixed_signature_position"
                message = "作者签名未位于全文最后"
            issues.append(
                _audit_issue(
                    code,
                    message,
                    category="brand",
                    severity="major",
                    line=last_line if code != "fixed_signature_missing" else None,
                    excerpt=expected[:200],
                    suggestion="确保作者签名恰好出现一次并位于全文最后",
                )
            )
    # 品牌校验中的模板错误等未覆盖问题
    covered = {item["code"] for item in issues}
    for message in validation.get("issues") or []:
        if not isinstance(message, str):
            continue
        if any(
            marker in message
            for marker in ("固定开头", "固定结尾", "作者签名", "重复自我介绍")
        ):
            continue
        if "brand_validation_issue" in covered:
            continue
        covered.add("brand_validation_issue")
        issues.append(
            _audit_issue(
                "brand_validation_issue",
                f"作者品牌校验：{message}",
                category="brand",
                severity="major",
                line=None,
                excerpt="",
                suggestion="检查作者品牌模板与配置",
            )
        )
    return issues


# ---------------------------------------------------------------------------
# 汇总审计
# ---------------------------------------------------------------------------

_AUDIT_CHECK_KEYS = (
    "internal_fact_id",
    "heading_hierarchy",
    "escapes",
    "table_format",
    "admonitions",
    "markdown_syntax",
    "references",
    "line_ranges",
    "brand_positions",
)


def run_final_audit(
    content: str,
    *,
    facts: list[dict] | None = None,
    sources: list[dict] | None = None,
    references: list[dict] | None = None,
    brand_config: dict | None = None,
    brand_validation: dict | None = None,
    platform: str = "",
    article_type: str = "",
    reference_quality: dict | None = None,
    include_references: bool = True,
    include_brand: bool = True,
    include_line_ranges: bool = True,
) -> dict[str, Any]:
    """执行最终确定性审计，返回逐项结果与统一问题列表。"""
    checks: dict[str, dict[str, Any]] = {}

    def record(key: str, issues: list[dict[str, Any]]) -> None:
        checks[key] = {
            "ok": not any(item.get("severity") in ("critical", "major") for item in issues),
            "issue_count": len(issues),
            "issues": issues,
        }

    record("internal_fact_id", detect_internal_fact_ids(content))
    record("heading_hierarchy", check_heading_hierarchy(content))
    record("escapes", detect_bad_escapes(content))
    record("table_format", check_table_format(content))
    record("admonitions", check_admonitions(content))
    record("markdown_syntax", check_markdown_renderability(content))
    record(
        "references",
        check_invalid_references(content, reference_quality=reference_quality)
        if include_references
        else [],
    )
    record(
        "line_ranges",
        check_line_number_ranges(content, facts=facts, sources=sources, references=references)
        if include_line_ranges
        else [],
    )
    record(
        "brand_positions",
        check_brand_positions(
            content, brand_config=brand_config, brand_validation=brand_validation
        )
        if include_brand
        else [],
    )

    all_issues: list[dict[str, Any]] = []
    for key in _AUDIT_CHECK_KEYS:
        for issue in checks.get(key, {}).get("issues") or []:
            item = dict(issue)
            item["check"] = key
            all_issues.append(item)
    counts = {"critical": 0, "major": 0, "minor": 0, "info": 0}
    for issue in all_issues:
        severity = str(issue.get("severity") or "minor")
        counts[severity] = counts.get(severity, 0) + 1
    counts["total"] = len(all_issues)
    counts["errors"] = counts.get("critical", 0) + counts.get("major", 0)
    return {
        "ok": counts["errors"] == 0,
        "checks": checks,
        "issues": all_issues,
        "counts": counts,
        "platform": platform or "",
        "article_type": article_type or "",
        "summary": (
            f"确定性检查 {len(all_issues)} 项问题"
            f"（严重 {counts.get('critical', 0)}，重要 {counts.get('major', 0)}，"
            f"轻微 {counts.get('minor', 0)}）"
        ),
        "content_hash": hashlib.sha256((content or "").encode("utf-8")).hexdigest(),
    }


# ---------------------------------------------------------------------------
# 8 个分项质量报告
# ---------------------------------------------------------------------------

QUALITY_SECTION_KEYS: list[tuple[str, str]] = [
    ("factual_accuracy", "事实准确性"),
    ("evidence_completeness", "证据完整性"),
    ("technical_depth", "技术分析深度"),
    ("author_style", "作者风格"),
    ("wechat_reading_experience", "公众号阅读体验"),
    ("article_structure", "文章结构"),
    ("markdown_format", "Markdown 格式"),
    ("image_usage", "图片使用情况"),
]

_SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2, "info": 3}


def _section_issue(
    *,
    code: str,
    message: str,
    severity: str = "major",
    line: int | None = None,
    section: str = "",
    excerpt: str = "",
    status: str = "open",
    suggestion: str = "",
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    severity = severity if severity in _SEVERITY_ORDER else "minor"
    location = {
        "line": line,
        "section": section or "",
        "excerpt": (excerpt or "")[:200],
    }
    return {
        "code": code,
        "issue_type": code,
        "severity": severity,
        "message": message,
        "line": line,
        "section": section or "",
        "excerpt": (excerpt or "")[:200],
        "location": location,
        "location_label": (
            f"第 {line} 行" + (f"（{section}）" if section else "")
            if line
            else (section or "全文")
        ),
        "status": status,
        "suggestion": suggestion,
        "evidence": evidence or {},
    }


def _normalize_issue_list(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        items,
        key=lambda item: (
            _SEVERITY_ORDER.get(str(item.get("severity") or "minor"), 9),
            item.get("line") or 0,
            str(item.get("code") or ""),
        ),
    )


def _section(
    key: str,
    label: str,
    *,
    issues: list[dict[str, Any]],
    metrics: dict[str, Any] | None = None,
    summary: str = "",
    applicable: bool = True,
) -> dict[str, Any]:
    normalized = _normalize_issue_list(issues)
    has_blocking = any(item.get("severity") in ("critical", "major") for item in normalized)
    return {
        "key": key,
        "label": label,
        "applicable": applicable,
        "ok": not has_blocking,
        "issue_count": len(normalized),
        "severity_counts": {
            severity: sum(1 for item in normalized if item.get("severity") == severity)
            for severity in ("critical", "major", "minor", "info")
        },
        "issues": normalized,
        "metrics": metrics or {},
        "summary": summary
        or (f"发现 {len(normalized)} 个问题" if normalized else "未发现问题"),
    }


def _audit_issues(audit: dict | None, *, categories: set[str] | None = None, dimension: str = "") -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for issue in (audit or {}).get("issues") or []:
        if not isinstance(issue, dict):
            continue
        if categories is not None and str(issue.get("category") or "") not in categories:
            continue
        if dimension and str(issue.get("dimension") or "") != dimension:
            continue
        items.append(
            _section_issue(
                code=str(issue.get("code") or "audit_issue"),
                message=str(issue.get("message") or ""),
                severity=str(issue.get("severity") or "major"),
                line=issue.get("line"),
                section=str(issue.get("category") or ""),
                excerpt=str(issue.get("excerpt") or ""),
                status=str(issue.get("status") or "open"),
                suggestion=str(issue.get("suggestion") or ""),
                evidence=issue.get("evidence") or {},
            )
        )
    return items


def _string_issues(
    messages: list[Any], *, code: str, severity: str = "minor", status: str = "open"
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for message in messages or []:
        if isinstance(message, dict):
            text = str(message.get("message") or message.get("issue_type") or "")
            if not text:
                continue
            items.append(
                _section_issue(
                    code=str(message.get("issue_type") or code),
                    message=text,
                    severity=str(message.get("severity") or severity),
                    line=message.get("line_start") or message.get("line"),
                    section=str(message.get("section") or ""),
                    excerpt=str(message.get("excerpt") or ""),
                    status=str(message.get("status") or status),
                    suggestion=str(message.get("suggestion") or ""),
                    evidence=message.get("evidence") or {},
                )
            )
        elif isinstance(message, str) and message.strip():
            items.append(
                _section_issue(code=code, message=message.strip(), severity=severity, status=status)
            )
    return items


def build_quality_report_sections(
    content: str,
    *,
    audit: dict[str, Any] | None = None,
    claims: dict[str, Any] | None = None,
    fact_coverage: dict[str, Any] | None = None,
    editorial_quality: dict[str, Any] | None = None,
    style_checks: dict[str, Any] | None = None,
    markdown_analysis: dict[str, Any] | None = None,
    reference_quality: dict[str, Any] | None = None,
    image_report: dict[str, Any] | None = None,
    article_type: str = "",
    platform: str = "",
) -> list[dict[str, Any]]:
    """把各阶段确定性结果整理为 8 个分项质量报告。

    每项包含：ok、问题列表（message / location / line / excerpt / status / suggestion）、
    指标与摘要。所有数据来自确定性检查，不采用模型自评分。
    """
    claims = claims or {}
    fact_coverage = fact_coverage or {}
    editorial_quality = editorial_quality or {}
    style_checks = style_checks or {}
    markdown_analysis = markdown_analysis or {}
    reference_quality = reference_quality or {}
    structure = markdown_analysis.get("structure") or {}
    counts = structure.get("counts") or {}
    sections_out: list[dict[str, Any]] = []

    # 1. 事实准确性
    factual_issues: list[dict[str, Any]] = []
    for conflict in claims.get("conflicts") or []:
        if isinstance(conflict, dict):
            text = str(
                conflict.get("claim_text") or conflict.get("text") or conflict.get("message") or ""
            )
            factual_issues.append(
                _section_issue(
                    code="claim_conflict",
                    message=f"事实冲突：{text[:160] or '正文结论与证据冲突'}",
                    severity="critical",
                    section="事实核查",
                    excerpt=text[:200],
                    suggestion="以来源证据为准修正结论，或降级为不确定性表述",
                    evidence=conflict,
                )
            )
        elif isinstance(conflict, str):
            factual_issues.append(
                _section_issue(
                    code="claim_conflict",
                    message=f"事实冲突：{conflict[:160]}",
                    severity="critical",
                    section="事实核查",
                )
            )
    for item in fact_coverage.get("unsupported_claims") or []:
        if isinstance(item, dict):
            text = str(item.get("sentence") or item.get("text") or item.get("claim") or "")
            numbers = item.get("numbers") or []
            message = f"缺少来源的数字断言：{text[:140]}"
            if numbers:
                message += f"（数字：{', '.join(str(n) for n in numbers[:5])}）"
            factual_issues.append(
                _section_issue(
                    code="unsupported_numeric_claim",
                    message=message,
                    severity="major",
                    section="数字断言",
                    excerpt=text[:200],
                    suggestion="补充来源或改写为不确定性措辞",
                    evidence=item,
                )
            )
    for item in claims.get("unverified_claims") or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("claim_text") or item.get("text") or "")
        if not text:
            continue
        risky = bool(item.get("conclusion_domain"))
        factual_issues.append(
            _section_issue(
                code="claim_unverified",
                message=f"重要结论未获证据确认：{text[:140]}",
                severity="major" if risky else "minor",
                section="结论核验",
                excerpt=text[:200],
                status="open",
                suggestion="补充可定位证据或明确标注为推断",
                evidence={
                    "claim_type": item.get("claim_type"),
                    "verification_status": item.get("verification_status"),
                },
            )
        )
    sections_out.append(
        _section(
            "factual_accuracy",
            "事实准确性",
            issues=factual_issues,
            metrics={
                "facts_total": int(fact_coverage.get("facts_total") or 0),
                "facts_referenced": int(fact_coverage.get("facts_referenced") or 0),
                "coverage_ratio": fact_coverage.get("coverage_ratio"),
                "unsupported_claims_count": int(fact_coverage.get("unsupported_claims_count") or 0),
                "conflicts_count": int(claims.get("conflicts_count") or len(claims.get("conflicts") or [])),
                "unverified_claims_count": int(
                    claims.get("unverified_claims_count") or len(claims.get("unverified_claims") or [])
                ),
            },
            summary=(
                f"事实 {int(fact_coverage.get('facts_total') or 0)} 条，"
                f"引用 {int(fact_coverage.get('facts_referenced') or 0)} 条，"
                f"无来源数字断言 {int(fact_coverage.get('unsupported_claims_count') or 0)} 处"
            ),
        )
    )

    # 2. 证据完整性
    evidence_issues = _audit_issues(
        audit, categories={"reference", "line_range"}
    )
    evidence_metrics = {
        "references_checked": int(reference_quality.get("checked") or 0),
        "reference_blockers": int(reference_quality.get("blockers") or 0),
        "reference_warnings": int(reference_quality.get("warnings") or 0),
        "facts_total": int(fact_coverage.get("facts_total") or 0),
        "facts_referenced": int(fact_coverage.get("facts_referenced") or 0),
        "coverage_ratio": fact_coverage.get("coverage_ratio"),
    }
    sections_out.append(
        _section(
            "evidence_completeness",
            "证据完整性",
            issues=evidence_issues,
            metrics=evidence_metrics,
            summary=(
                f"参考来源 {evidence_metrics['references_checked']} 条，"
                f"阻断 {evidence_metrics['reference_blockers']} 个，"
                f"警告 {evidence_metrics['reference_warnings']} 个，"
                f"事实引用覆盖 {round(float(fact_coverage.get('coverage_ratio') or 0) * 100)}%"
            ),
        )
    )

    # 3. 技术分析深度
    deep_editorial = editorial_quality.get("deep_analysis_editorial") or {}
    technical_issues: list[dict[str, Any]] = []
    if deep_editorial.get("applicable"):
        technical_issues.extend(
            _string_issues(
                deep_editorial.get("issues") or [],
                code="deep_analysis_editorial",
                severity="minor",
            )
        )
    type_issues = editorial_quality.get("article_type") or {}
    technical_metrics = {
        "article_type": article_type or editorial_quality.get("article_type") or "",
        "code_blocks": int(counts.get("code_blocks") or 0),
        "tables": int(counts.get("tables") or 0),
        "source_path_mentions": int((style_checks.get("metrics") or {}).get("source_path_mentions") or 0),
        "information_increment_score": editorial_quality.get("information_increment_score"),
        "argumentation_score": editorial_quality.get("argumentation_score"),
        "deep_analysis_score": deep_editorial.get("score") if deep_editorial.get("applicable") else None,
        "type_fit_ok": type_issues.get("ok") if isinstance(type_issues, dict) else None,
    }
    sections_out.append(
        _section(
            "technical_depth",
            "技术分析深度",
            issues=technical_issues,
            metrics=technical_metrics,
            summary=(
                f"代码块 {technical_metrics['code_blocks']} 个，表格 {technical_metrics['tables']} 个，"
                f"源码路径 {technical_metrics['source_path_mentions']} 处，"
                f"信息增量 {technical_metrics['information_increment_score']}"
            ),
        )
    )

    # 4. 作者风格
    style_issues: list[dict[str, Any]] = []
    style_issues.extend(
        _string_issues(
            style_checks.get("issues") or [],
            code="style_compliance",
            severity="minor",
        )
    )
    style_issues.extend(_audit_issues(audit, categories={"brand"}))
    template_block = editorial_quality.get("ai_template_expressions") or {}
    if isinstance(template_block, dict) and template_block.get("issues"):
        style_issues.extend(
            _string_issues(
                template_block.get("issues") or [],
                code="ai_template_expression",
                severity="minor",
            )
        )
    style_metrics = dict(style_checks.get("metrics") or {})
    style_metrics.update({
        "author_style_configured": bool((editorial_quality.get("article_type") or {}).get("article_type")),
        "brand_ok": style_checks.get("brand_ok"),
        "brand_issues_count": len(_audit_issues(audit, categories={"brand"})),
    })
    sections_out.append(
        _section(
            "author_style",
            "作者风格",
            issues=style_issues,
            metrics=style_metrics,
            summary=(
                f"段落 {style_metrics.get('paragraph_count', 0)} 个，"
                f"平均 {style_metrics.get('avg_paragraph_len', 0)} 字，"
                f"Emoji {style_metrics.get('emoji_count', 0)} 个，"
                f"风格问题 {len(style_issues)} 个"
            ),
        )
    )

    # 5. 公众号阅读体验
    platform_review = editorial_quality.get("platform_reading_experience") or {}
    if platform_review and platform_review.get("applicable") is False:
        sections_out.append(
            _section(
                "wechat_reading_experience",
                "公众号阅读体验",
                issues=[],
                metrics={"platform": platform_review.get("platform") or platform or "generic"},
                summary="当前发布平台不是微信公众号，跳过公众号阅读体验检查",
                applicable=False,
            )
        )
    else:
        platform_issues = _string_issues(
            platform_review.get("issues") or [],
            code="wechat_reading_experience",
            severity="major",
        )
        sections_out.append(
            _section(
                "wechat_reading_experience",
                "公众号阅读体验",
                issues=platform_issues,
                metrics=dict(platform_review.get("metrics") or {}),
                summary=(
                    f"公众号阅读体验 {platform_review.get('score', 100)} 分，"
                    f"问题 {len(platform_issues)} 个"
                    if platform_review
                    else "未执行公众号阅读体验检查"
                ),
                applicable=bool(platform_review),
            )
        )

    # 6. 文章结构
    structure_issues: list[dict[str, Any]] = []
    structure_issues.extend(_audit_issues(audit, categories={"heading"}))
    structure_issues.extend(
        _string_issues(
            editorial_quality.get("must_fix_paragraphs") or [],
            code="editorial_must_fix",
            severity="major",
        )
    )
    structure_metrics = {
        "section_count": int(editorial_quality.get("metrics", {}).get("section_count") or counts.get("headings") or 0),
        "heading_count": int(counts.get("headings") or 0),
        "chapter_repetition_degree": editorial_quality.get("chapter_repetition_degree"),
        "information_increment_score": editorial_quality.get("information_increment_score"),
        "completeness_ok": editorial_quality.get("completeness_ok"),
        "issues_total": len(structure_issues),
    }
    sections_out.append(
        _section(
            "article_structure",
            "文章结构",
            issues=structure_issues,
            metrics=structure_metrics,
            summary=(
                f"标题 {structure_metrics['heading_count']} 个，"
                f"章节重复度 {structure_metrics['chapter_repetition_degree']}，"
                f"结构问题 {len(structure_issues)} 个"
            ),
        )
    )

    # 7. Markdown 格式
    markdown_issues: list[dict[str, Any]] = []
    markdown_issues.extend(
        _audit_issues(
            audit,
            categories={
                "internal_fact_id",
                "escape",
                "table",
                "admonition",
                "markdown_syntax",
            },
        )
    )
    normalization = markdown_analysis.get("normalization") or {}
    for change in normalization.get("changes") or []:
        if not isinstance(change, dict):
            continue
        markdown_issues.append(
            _section_issue(
                code=f"normalization_{change.get('kind') or 'fixed'}",
                message=f"已自动修复：{change.get('message') or change.get('kind') or '格式问题'}",
                severity="info",
                line=change.get("line"),
                section="自动修复",
                excerpt=str(change.get("before") or "")[:200],
                status="fixed",
                suggestion="已由 Markdown 规范化处理，无需人工修改",
            )
        )
    for issue in structure.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        code = str(issue.get("code") or "markdown_issue")
        if code.startswith("heading") or code in ("empty_heading", "duplicate_heading"):
            continue
        markdown_issues.append(
            _section_issue(
                code=code,
                message=str(issue.get("message") or code),
                severity="critical" if issue.get("severity") == "error" else "major",
                line=issue.get("line"),
                section=str(issue.get("category") or ""),
                suggestion="修复 Markdown 语法，确保发布后正常渲染",
            )
        )
    for message in markdown_analysis.get("errors") or []:
        if any(item.get("message") == message for item in markdown_issues):
            continue
        markdown_issues.append(
            _section_issue(
                code="markdown_error",
                message=str(message),
                severity="critical",
                section="Markdown",
                suggestion="修复后重新生成或重新校验",
            )
        )
    markdown_metrics = {
        "headings": int(counts.get("headings") or 0),
        "tables": int(counts.get("tables") or 0),
        "code_blocks": int(counts.get("code_blocks") or 0),
        "images": int(counts.get("images") or 0),
        "links": int(counts.get("links") or 0),
        "errors": len(markdown_analysis.get("errors") or []),
        "warnings": len(markdown_analysis.get("warnings") or []),
        "auto_fixed": len(normalization.get("changes") or []),
    }
    sections_out.append(
        _section(
            "markdown_format",
            "Markdown 格式",
            issues=markdown_issues,
            metrics=markdown_metrics,
            summary=(
                f"表格 {markdown_metrics['tables']} 个，代码块 {markdown_metrics['code_blocks']} 个，"
                f"错误 {markdown_metrics['errors']} 个，自动修复 {markdown_metrics['auto_fixed']} 处"
            ),
        )
    )

    # 8. 图片使用情况
    image_data = image_report or markdown_analysis.get("image_report") or {}
    image_issues: list[dict[str, Any]] = []
    for finding in image_data.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        severity = "critical" if finding.get("severity") == "error" else "minor"
        image_issues.append(
            _section_issue(
                code=str(finding.get("code") or "image_issue"),
                message=str(finding.get("message") or "图片问题"),
                severity=severity,
                line=finding.get("line"),
                section="图片",
                excerpt=str(finding.get("alt") or finding.get("url") or "")[:200],
                suggestion="替换或删除无效图片，确保图片可访问且有说明文字",
                evidence={
                    "url": finding.get("url"),
                    "alt": finding.get("alt"),
                    "blocked": bool(finding.get("blocked")),
                },
            )
        )
    image_metrics = {
        "image_count": int(counts.get("images") or image_data.get("count") or len(image_data.get("images") or [])),
        "invalid_images": int(image_data.get("invalid_count") or 0),
        "missing_images": int(image_data.get("missing_count") or 0),
        "blocked_images": int(image_data.get("blocked_count") or 0),
        "findings": len(image_issues),
    }
    sections_out.append(
        _section(
            "image_usage",
            "图片使用情况",
            issues=image_issues,
            metrics=image_metrics,
            summary=(
                f"图片 {image_metrics['image_count']} 张，问题 {len(image_issues)} 个"
                if image_metrics["image_count"]
                else "正文未使用图片"
            ),
        )
    )
    return sections_out


def summarize_quality_sections(sections: list[dict[str, Any]]) -> dict[str, Any]:
    """分项质量报告摘要：ok 数量、问题总数、未修复问题与已修复问题。"""
    items = [item for item in (sections or []) if isinstance(item, dict)]
    open_issues = [
        issue
        for item in items
        for issue in (item.get("issues") or [])
        if str(issue.get("status") or "open") == "open"
    ]
    fixed_issues = [
        issue
        for item in items
        for issue in (item.get("issues") or [])
        if str(issue.get("status") or "") == "fixed"
    ]
    return {
        "total": len(items),
        "ok_count": sum(1 for item in items if item.get("ok")),
        "failed_keys": [item.get("key") for item in items if not item.get("ok")],
        "open_issue_count": len(open_issues),
        "fixed_issue_count": len(fixed_issues),
        "open_issues": open_issues[:30],
        "fixed_issues": fixed_issues[:20],
    }
