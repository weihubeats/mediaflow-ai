"""Markdown 结构校验与图片校验（发布预览、渲染与导出共用）。

- 结构校验：标题层级/空标题/重复标题、未闭合代码块/::: 块、图片与链接语法、
  表格结构、参考来源格式、文章开头与结尾；只报告问题，不静默删除用户内容；
- 图片校验：来源图片白名单、URL 合法性、本地图片存在性、推广/排除图片、重复、
  alt 质量；非法图片不会进入渲染/预览（由 ``strip_invalid_images`` 从渲染副本中移除），
  并在 ``image_report.findings`` 中给出明确原因；
- ``analyze_markdown`` 把规范化、结构校验、图片校验与渲染副本清理组合为一次分析。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from mediaflow.markdown.ast import validate_markdown_ast
from mediaflow.markdown.normalizer import (
    NormalizationResult,
    heading_info,
    is_fence_close,
    is_reference_heading,
    normalize_markdown,
    parse_fence_open,
)

_IMAGE_MD_RE = re.compile(r"!\[([^\]\n]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)")
_LINK_MD_RE = re.compile(r"(?<!!)\[([^\]\n]+)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)")
_INLINE_CODE_RE = re.compile(r"(`+)([^`\n]+?)\1")
_HEADING_MISSING_SPACE_RE = re.compile(r"^[ \t]{0,3}(#{1,6})[^#\s]")
_HR_RE = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")
_MALFORMED_IMAGE_PATTERNS = (
    re.compile(r"!\[[^\]\n]*$"),
    re.compile(r"!\[[^\]\n]*\]\([^)\n]*$"),
    re.compile(r"!\[[^\]\n]*\]\(\s*\)"),
)
_MALFORMED_LINK_PATTERNS = (
    re.compile(r"(?<![!\\])\[[^\]\n]+\]\([^)\n]*$"),
    re.compile(r"(?<![!\\])\[[^\]\n]+\]\(\s*\)"),
)
_HTTP_RE = re.compile(r"^https?://", re.IGNORECASE)
_GENERIC_ALTS = frozenset(
    {
        "图片",
        "图",
        "插图",
        "配图",
        "image",
        "img",
        "photo",
        "pic",
        "picture",
        "alt",
        "截图",
        "screenshot",
    }
)
_FILENAME_ALT_RE = re.compile(
    r"^(?:[\w.-]+\.(?:png|jpe?g|gif|webp|bmp|svg)|[0-9a-f]{8,}|\d+|[^\w\u4e00-\u9fff]+)$",
    re.IGNORECASE,
)
_OPENING_PUNCT = ("，", ",", "、", "：", ":", "；", ";", "（", "(", "【", "[")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")


@dataclass
class ImageValidationContext:
    """图片校验上下文：由 API / 发布服务按文章与来源素材构建。"""

    allowed_urls: set[str] | None = None
    excluded_urls: set[str] | None = None
    excluded_reasons: dict[str, str] = field(default_factory=dict)
    local_exists: dict[str, bool] = field(default_factory=dict)
    image_map: dict[str, str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed_urls": sorted(self.allowed_urls) if self.allowed_urls is not None else None,
            "excluded_urls": sorted(self.excluded_urls or ()),
            "local_exists": dict(self.local_exists),
            "image_map": dict(self.image_map or {}),
        }


def normalize_image_url(url: str) -> str:
    """图片 URL 归一化（去空白与 fragment、scheme/host 小写、去默认端口），保留 query。"""
    raw = str(url or "").strip()
    if not raw:
        return ""
    if raw.startswith("/files/") or not _HTTP_RE.match(raw):
        return raw
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host:
        return raw
    host_part = f"[{host}]" if ":" in host and not host.startswith("[") else host
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = host_part
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host_part}:{port}"
    if parts.username:
        userinfo = parts.username + (f":{parts.password}" if parts.password else "")
        netloc = f"{userinfo}@{netloc}"
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def is_valid_image_url(url: str) -> bool:
    """图片地址只接受 http(s) 或应用内本地存储地址 /files/...。"""
    value = (url or "").strip()
    if not value:
        return False
    if value.startswith("/files/"):
        return True
    if value.startswith("//"):
        return True
    return bool(_HTTP_RE.match(value))


def is_meaningful_alt(alt: str) -> bool:
    """判断图片 alt 是否有实际描述意义（空/通用词/文件名/纯符号视为无意义）。"""
    value = re.sub(r"\s+", " ", (alt or "")).strip()
    if len(value) < 2:
        return False
    if value.lower() in _GENERIC_ALTS:
        return False
    if _FILENAME_ALT_RE.match(value):
        return False
    return True


def resolve_image_src(url: str, image_map: dict[str, str] | None) -> str:
    if image_map and url in image_map:
        return image_map[url]
    if image_map:
        key = url[7:] if url.startswith("/files/") else url
        if key in image_map:
            return image_map[key]
    return url


def _mask_inline_code_preserve_length(line: str) -> str:
    chars = list(line)
    for match in _INLINE_CODE_RE.finditer(line):
        for index in range(match.start(), match.end()):
            chars[index] = " "
    return "".join(chars)


def _context_lines(markdown: str) -> list[tuple[int, str, str]]:
    """逐行返回 (行号, 行文本, 上下文 normal|code|math)。"""
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    result: list[tuple[int, str, str]] = []
    fence: tuple[str, int] | None = None
    math_block = False
    for line_no, line in enumerate(lines, start=1):
        if fence is not None:
            result.append((line_no, line, "code"))
            if is_fence_close(line, fence[0], fence[1]):
                fence = None
            continue
        if math_block:
            result.append((line_no, line, "math"))
            if "$$" in line:
                math_block = False
            continue
        opened = parse_fence_open(line)
        if opened is not None:
            fence = (opened[0], opened[1])
            result.append((line_no, line, "code"))
            continue
        stripped = line.strip()
        if stripped.startswith("$$") and stripped.count("$$") % 2 == 1:
            math_block = True
            result.append((line_no, line, "math"))
            continue
        result.append((line_no, line, "normal"))
    return result


def collect_local_image_urls(markdown: str) -> list[str]:
    """收集正文中出现的本地图片地址（/files/...），供调用方异步检查存在性。"""
    urls: list[str] = []
    seen: set[str] = set()
    for _line_no, line, context in _context_lines(markdown):
        if context != "normal":
            continue
        masked = _mask_inline_code_preserve_length(line)
        for match in _IMAGE_MD_RE.finditer(masked):
            url = match.group(2).strip()
            if url.startswith("/files/") and url not in seen:
                seen.add(url)
                urls.append(url)
    return urls


def validate_markdown_images(
    markdown: str, *, context: ImageValidationContext | None = None
) -> dict[str, Any]:
    """校验正文图片：来源白名单、URL、本地存在性、推广/排除、重复与 alt。"""
    ctx = context or ImageValidationContext()
    allowed = (
        {normalize_image_url(item) for item in ctx.allowed_urls}
        if ctx.allowed_urls is not None
        else None
    )
    excluded = {normalize_image_url(item) for item in (ctx.excluded_urls or set())}
    excluded_reasons = {
        normalize_image_url(key): value for key, value in (ctx.excluded_reasons or {}).items()
    }
    local_exists = ctx.local_exists or {}
    findings: list[dict[str, Any]] = []
    seen: set[str] = set()
    total = 0

    for line_no, line, kind in _context_lines(markdown):
        if kind != "normal":
            continue
        masked = _mask_inline_code_preserve_length(line)
        for match in _IMAGE_MD_RE.finditer(masked):
            alt = (match.group(1) or "").strip()
            raw_url = (match.group(2) or "").strip()
            src = resolve_image_src(raw_url, ctx.image_map)
            start, end = match.start(), match.end()
            total += 1
            key = normalize_image_url(raw_url) or normalize_image_url(src)

            def add(
                code: str,
                severity: str,
                message: str,
                *,
                blocked: bool,
                _url: str = raw_url,
                _src: str = src,
                _alt: str = alt,
                _line: int = line_no,
                _start: int = start,
                _end: int = end,
            ) -> None:
                findings.append(
                    {
                        "url": _url,
                        "src": _src,
                        "alt": _alt,
                        "line": _line,
                        "start": _start,
                        "end": _end,
                        "severity": severity,
                        "code": code,
                        "message": message,
                        "blocked": blocked,
                    }
                )

            blocked = False
            if not raw_url:
                add("image_missing_url", "error", "图片缺少地址", blocked=True)
                blocked = True
            elif not is_valid_image_url(raw_url):
                add(
                    "invalid_image_url",
                    "error",
                    f"图片地址不合法（只允许 http(s) 或 /files/ 本地图片）：{raw_url}",
                    blocked=True,
                )
                blocked = True
            elif not is_valid_image_url(src):
                add(
                    "invalid_image_url",
                    "error",
                    f"图片映射后的地址不合法：{src}",
                    blocked=True,
                )
                blocked = True

            if not blocked:
                raw_key = normalize_image_url(raw_url)
                src_key = normalize_image_url(src)
                if raw_key in excluded or src_key in excluded:
                    reason = (
                        excluded_reasons.get(raw_key)
                        or excluded_reasons.get(src_key)
                        or "推广/徽标/头像等排除图片"
                    )
                    add(
                        "excluded_image",
                        "error",
                        f"图片不允许进入正文（{reason}）：{raw_url}",
                        blocked=True,
                    )
                    blocked = True
                elif allowed is not None and raw_key not in allowed and src_key not in allowed:
                    add(
                        "unknown_image_source",
                        "error",
                        f"图片不属于允许使用的来源图片：{raw_url}",
                        blocked=True,
                    )
                    blocked = True

            if not blocked:
                local_targets = []
                if raw_url.startswith("/files/"):
                    local_targets.append(raw_url)
                if src.startswith("/files/") and src != raw_url:
                    local_targets.append(src)
                if local_targets:
                    mapped_remote = src != raw_url and bool(_HTTP_RE.match(src))
                    if not mapped_remote and local_exists:
                        missing = any(local_exists.get(item) is False for item in local_targets)
                        if missing:
                            add(
                                "local_image_missing",
                                "error",
                                f"本地图片不存在：{raw_url}",
                                blocked=True,
                            )
                            blocked = True

            if key in seen:
                add(
                    "duplicate_image",
                    "error",
                    f"图片重复出现（同一地址只保留第一处）：{raw_url}",
                    blocked=True,
                )
                blocked = True
            seen.add(key)

            if not alt:
                add("image_alt_empty", "warning", "图片缺少 alt 描述", blocked=False)
            elif not is_meaningful_alt(alt):
                add(
                    "image_alt_weak",
                    "warning",
                    f"图片 alt「{alt}」过于简单或像文件名，建议改为具体说明",
                    blocked=False,
                )

    invalid = sum(1 for item in findings if item["blocked"])
    blocked_urls: list[str] = []
    for item in findings:
        if item["blocked"] and item["url"] and item["url"] not in blocked_urls:
            blocked_urls.append(item["url"])
    return {
        "ok": invalid == 0,
        "total": total,
        "valid": total - invalid,
        "invalid": invalid,
        "blocked_urls": blocked_urls,
        "findings": findings,
    }


def strip_invalid_images(markdown: str, report: dict[str, Any]) -> str:
    """从渲染副本中移除被判定为非法的图片（按行号与字符区间精确删除）。"""
    spans_by_line: dict[int, list[tuple[int, int]]] = {}
    for finding in report.get("findings") or []:
        if not finding.get("blocked"):
            continue
        line_no = int(finding.get("line") or 0)
        start = finding.get("start")
        end = finding.get("end")
        if line_no > 0 and isinstance(start, int) and isinstance(end, int) and end > start:
            spans_by_line.setdefault(line_no, []).append((start, end))
    if not spans_by_line:
        return markdown
    lines = (markdown or "").split("\n")
    for line_no, spans in spans_by_line.items():
        index = line_no - 1
        if index < 0 or index >= len(lines):
            continue
        line = lines[index]
        for start, end in sorted(spans, key=lambda item: item[0], reverse=True):
            if 0 <= start < end <= len(line):
                line = line[:start] + line[end:]
        if line.strip() == "" and (markdown or "").split("\n")[index].strip() != "":
            # 整行只有非法图片：直接移除该行（不留空行干扰段落）
            lines[index] = "\x00DROP\x00"
        else:
            lines[index] = line
    return "\n".join(line for line in lines if line != "\x00DROP\x00")


def _split_table_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _is_table_separator(line: str) -> bool:
    cells = _split_table_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell or "") for cell in cells)


def _issue(
    code: str,
    severity: str,
    message: str,
    *,
    line: int = 0,
    category: str = "structure",
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        "line": line,
        "category": category,
    }


_GITHUB_HOSTS = frozenset({"github.com", "www.github.com"})
_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_LABEL_PATH_RE = re.compile(
    r"[\w./-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|md|rst|json|toml|yaml|yml|sh|rb|php|c|cpp|h|cs|swift|vue|svelte)",
    re.IGNORECASE,
)
_LABEL_LINE_RE = re.compile(r":\s*(-?\d+)(?:\s*-\s*(\d+))?(?:\s*,\s*(\d+))?")
_URL_LINE_ANCHOR_RE = re.compile(r"#L(-?\d+)(?:-L(-?\d+))?")
_PSEUDO_LABEL_MARKERS = ("分析报告", "项目概览", "AI 摘要", "AI摘要", "AI 生成摘要", "AI生成摘要")


def _reference_issue(
    code: str,
    severity: str,
    message: str,
    *,
    line: int = 0,
    url: str = "",
    title: str = "",
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "level": "BLOCKER" if severity == "error" else "WARNING",
        "message": message,
        "line": line,
        "url": url,
        "title": title,
        "category": "reference",
    }


def _reference_github_parts(url: str) -> dict[str, Any] | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if host not in _GITHUB_HOSTS:
        return None
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) < 2:
        return None
    result: dict[str, Any] = {
        "repo": f"{segments[0]}/{segments[1]}",
        "kind": "",
        "ref": "",
        "file_path": "",
    }
    if len(segments) >= 3:
        kind = segments[2].lower()
        if kind in ("blob", "tree"):
            result["kind"] = kind
            rest = segments[3:]
            if rest:
                result["ref"] = rest[0]
                result["file_path"] = "/".join(rest[1:])
    return result


def validate_markdown_references(markdown: str) -> dict[str, Any]:
    """校验最终 Markdown 正文中的参考来源条目（发布门禁使用的独立确定性校验）。

    输出 BLOCKER/WARNING 两级结果：URL 无效、伪造来源、文件路径/行号明显无效、
    引用与自身链接不一致为 BLOCKER；仓库首页/目录、缺少行号、缺少 commit SHA、
    可进一步合并的引用为 WARNING。
    """
    text = (markdown or "").replace("\r\n", "\n").replace("\r", "\n")
    context_rows = _context_lines(text)
    ref_rows = [
        (line_no, line)
        for line_no, line, kind in context_rows
        if kind == "normal" and is_reference_heading(line)
    ]
    issues: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    if len(ref_rows) > 1:
        issues.append(
            _reference_issue(
                "duplicate_reference_section",
                "error",
                f"检测到 {len(ref_rows)} 个重复的参考来源章节",
                line=ref_rows[1][0],
            )
        )
    if not ref_rows:
        return {
            "ok": True,
            "blockers": 0,
            "warnings": 0,
            "errors": 0,
            "issues": [],
            "entries": [],
            "checked": 0,
            "publishable": True,
            "can_publish": True,
            "requires_confirmation": False,
            "levels": {"BLOCKER": 0, "WARNING": 0},
        }

    first_line_no = ref_rows[0][0]
    section_rows: list[tuple[int, str]] = []
    for line_no, line, kind in context_rows:
        if line_no <= first_line_no:
            continue
        if kind == "normal" and heading_info(line) is not None:
            break
        if kind == "normal" and line.strip():
            section_rows.append((line_no, line))

    seen_urls: dict[str, dict[str, Any]] = {}
    for line_no, line in section_rows:
        masked = _mask_inline_code_preserve_length(line)
        if not _LIST_ITEM_RE.match(line):
            # 结构校验已提示 reference_format；这里只对明显链接做进一步语义校验
            pass
        link_match = _LINK_MD_RE.search(masked)
        label = ""
        url = ""
        if link_match:
            label = (link_match.group(1) or "").strip()
            url = (link_match.group(2) or "").strip()
        else:
            plain_url = re.search(r"https?://[^\s)）]+", masked)
            if plain_url:
                url = plain_url.group(0).strip().rstrip("。，,；;")
                label = masked.replace(url, "", 1).strip(" -:：")
            elif re.search(r"\]\(\s*\)", masked) or any(
                pattern.search(masked) for pattern in _MALFORMED_LINK_PATTERNS
            ):
                issues.append(
                    _reference_issue(
                        "missing_reference_url",
                        "error",
                        f"第 {line_no} 行参考来源缺少有效 URL",
                        line=line_no,
                        title=label,
                    )
                )
                continue
            else:
                title_text = re.sub(r"^\s*[-*+]\s+", "", line).strip()
                if title_text:
                    issues.append(
                        _reference_issue(
                            "reference_without_url",
                            "warning",
                            f"第 {line_no} 行参考来源缺少 URL，无法核验来源（建议补充官方链接）",
                            line=line_no,
                            title=title_text,
                        )
                    )
                    entries.append(
                        {
                            "line": line_no,
                            "title": title_text,
                            "url": "",
                            "valid": False,
                        }
                    )
                continue

        if any(marker in label for marker in _PSEUDO_LABEL_MARKERS):
            issues.append(
                _reference_issue(
                    "pseudo_source",
                    "error",
                    f"第 {line_no} 行参考来源把分析报告/AI 摘要等伪来源标为原始来源：{label}",
                    line=line_no,
                    url=url,
                    title=label,
                )
            )
        if "\\" in url:
            issues.append(
                _reference_issue(
                    "invalid_url",
                    "error",
                    f"第 {line_no} 行参考来源 URL 含未修复的反斜杠转义：{url}",
                    line=line_no,
                    url=url,
                    title=label,
                )
            )
        if not _HTTP_RE.match(url):
            issues.append(
                _reference_issue(
                    "invalid_url",
                    "error",
                    f"第 {line_no} 行参考来源 URL 不是合法 http(s) 地址：{url or '(空)'}",
                    line=line_no,
                    url=url,
                    title=label,
                )
            )
            entries.append({"line": line_no, "title": label, "url": url, "valid": False})
            continue
        try:
            parsed_url = urlsplit(url)
            hostname = (parsed_url.hostname or "").lower()
        except ValueError:
            parsed_url = None
            hostname = ""
        if parsed_url is None or not hostname:
            issues.append(
                _reference_issue(
                    "invalid_url",
                    "error",
                    f"第 {line_no} 行参考来源 URL 缺少主机名：{url}",
                    line=line_no,
                    url=url,
                    title=label,
                )
            )
            entries.append({"line": line_no, "title": label, "url": url, "valid": False})
            continue

        base_url = url.split("#", 1)[0].rstrip("/")
        canonical = base_url.lower()
        if canonical in seen_urls:
            issues.append(
                _reference_issue(
                    "mergeable_reference",
                    "warning",
                    f"第 {line_no} 行参考来源与第 {seen_urls[canonical]['line']} 行指向同一来源，可进一步合并：{url}",
                    line=line_no,
                    url=url,
                    title=label,
                )
            )
        else:
            seen_urls[canonical] = {"line": line_no, "url": url}

        # 标签中的文件/行号与 URL 自身一致性
        label_path = ""
        path_match = _LABEL_PATH_RE.search(label)
        if path_match:
            label_path = path_match.group(0).strip().lstrip("/")
        label_line_match = _LABEL_LINE_RE.search(label)
        label_start = None
        label_end = None
        if label_line_match:
            try:
                label_start = int(label_line_match.group(1))
                label_end = int(label_line_match.group(2) or label_start)
            except (TypeError, ValueError):
                label_start, label_end = None, None
            if label_start is not None and (
                label_start <= 0 or label_end is None or label_end <= 0
            ):
                issues.append(
                    _reference_issue(
                        "invalid_line_number",
                        "error",
                        f"第 {line_no} 行参考来源标签行号明显无效：{label}",
                        line=line_no,
                        url=url,
                        title=label,
                    )
                )
            elif (
                label_start is not None
                and label_end is not None
                and label_end < label_start
            ):
                issues.append(
                    _reference_issue(
                        "invalid_line_range",
                        "error",
                        f"第 {line_no} 行参考来源标签行号范围无效：{label}",
                        line=line_no,
                        url=url,
                        title=label,
                    )
                )

        anchor_match = _URL_LINE_ANCHOR_RE.search(url)
        anchor_start = None
        anchor_end = None
        if anchor_match:
            try:
                anchor_start = int(anchor_match.group(1))
                anchor_end = int(anchor_match.group(2) or anchor_start)
            except (TypeError, ValueError):
                anchor_start, anchor_end = 0, 0
            if anchor_start <= 0 or anchor_end <= 0:
                issues.append(
                    _reference_issue(
                        "invalid_line_number",
                        "error",
                        f"第 {line_no} 行参考来源链接行号锚点无效：{anchor_match.group(0)}",
                        line=line_no,
                        url=url,
                        title=label,
                    )
                )
            elif anchor_end < anchor_start:
                issues.append(
                    _reference_issue(
                        "invalid_line_range",
                        "error",
                        f"第 {line_no} 行参考来源链接行号范围无效：{anchor_match.group(0)}",
                        line=line_no,
                        url=url,
                        title=label,
                    )
                )
        if (
            anchor_start is not None
            and anchor_start > 0
            and label_start is not None
            and label_start > 0
            and anchor_start != label_start
        ):
            issues.append(
                _reference_issue(
                    "line_anchor_mismatch",
                    "error",
                    f"第 {line_no} 行链接行号 #L{anchor_start} 与标签行号 {label_start} 不一致",
                    line=line_no,
                    url=url,
                    title=label,
                )
            )

        gh = _reference_github_parts(url)
        if gh is not None:
            if not gh["kind"]:
                issues.append(
                    _reference_issue(
                        "repo_homepage_reference",
                        "warning",
                        f"第 {line_no} 行参考来源指向 GitHub 仓库首页，正文引用具体内容不够明确：{url}",
                        line=line_no,
                        url=url,
                        title=label,
                    )
                )
                if label_path or "README" in label.upper():
                    issues.append(
                        _reference_issue(
                            "ambiguous_repo_reference",
                            "warning",
                            f"第 {line_no} 行标签声称具体文件 {label_path or 'README'}，但链接仍指向仓库首页",
                            line=line_no,
                            url=url,
                            title=label,
                        )
                    )
            elif gh["kind"] == "tree":
                issues.append(
                    _reference_issue(
                        "repo_directory_reference",
                        "warning",
                        f"第 {line_no} 行参考来源指向 GitHub 目录而非具体文件：{url}",
                        line=line_no,
                        url=url,
                        title=label,
                    )
                )
            else:
                if not gh["file_path"]:
                    issues.append(
                        _reference_issue(
                            "file_path_url_mismatch",
                            "error",
                            f"第 {line_no} 行 GitHub 文件链接缺少具体文件路径：{url}",
                            line=line_no,
                            url=url,
                            title=label,
                        )
                    )
                if label_path and gh["file_path"] and not (
                    gh["file_path"] == label_path
                    or gh["file_path"].endswith("/" + label_path)
                    or label_path.endswith("/" + gh["file_path"])
                ):
                    issues.append(
                        _reference_issue(
                            "file_path_url_mismatch",
                            "error",
                            f"第 {line_no} 行参考来源文件路径 {label_path} 与链接文件 {gh['file_path']} 不一致",
                            line=line_no,
                            url=url,
                            title=label,
                        )
                    )
                if not _COMMIT_SHA_RE.match(gh["ref"]):
                    issues.append(
                        _reference_issue(
                            "missing_commit_sha",
                            "warning",
                            f"第 {line_no} 行 GitHub 文件引用未固定 commit SHA（当前引用 {gh['ref']}）：{url}",
                            line=line_no,
                            url=url,
                            title=label,
                        )
                    )
                if anchor_match is None and label_start is None:
                    issues.append(
                        _reference_issue(
                            "missing_line_number",
                            "warning",
                            f"第 {line_no} 行 GitHub 文件引用缺少具体行号：{gh['file_path'] or url}",
                            line=line_no,
                            url=url,
                            title=label,
                        )
                    )
        entries.append(
            {
                "line": line_no,
                "title": label,
                "url": url,
                "valid": True,
            }
        )

    blockers = sum(1 for issue in issues if issue.get("level") == "BLOCKER")
    warnings_count = len(issues) - blockers
    return {
        "ok": blockers == 0,
        "blockers": blockers,
        "warnings": warnings_count,
        "errors": blockers,
        "issues": issues,
        "entries": entries,
        "checked": len(entries),
        "publishable": blockers == 0 and warnings_count == 0,
        "can_publish": blockers == 0,
        "requires_confirmation": blockers == 0 and warnings_count > 0,
        "levels": {"BLOCKER": blockers, "WARNING": warnings_count},
    }


def validate_markdown_structure(
    markdown: str,
    *,
    normalization: NormalizationResult | None = None,
    main_title: str = "",
) -> dict[str, Any]:
    """结构校验：基于 Markdown Parser AST，叠加围栏/链接/表格与参考来源规则。"""
    norm = normalization or normalize_markdown(markdown)
    text = norm.normalized
    issues: list[dict[str, Any]] = [dict(item) for item in norm.issues]
    headings: list[dict[str, Any]] = []
    seen_headings: dict[str, int] = {}
    table_count = 0
    code_block_count = 0
    image_count = 0
    link_count = 0
    prev_level = 0
    lines = text.split("\n")
    context_rows = _context_lines(text)
    skip_rows: set[int] = set()
    in_code = False

    for row_index, (line_no, line, kind) in enumerate(context_rows):
        if kind == "code":
            if not in_code:
                code_block_count += 1
                in_code = True
            continue
        in_code = False
        if kind != "normal":
            continue
        masked = _mask_inline_code_preserve_length(line)
        image_count += len(_IMAGE_MD_RE.findall(masked))
        link_count += len(_LINK_MD_RE.findall(masked))

        # 标题
        info = heading_info(line)
        if info is not None:
            level, title = info
            headings.append({"level": level, "text": title, "line": line_no})
            if not title.strip():
                issues.append(
                    _issue(
                        "empty_heading",
                        "error",
                        f"第 {line_no} 行是空标题（{'#' * level}）",
                        line=line_no,
                        category="heading",
                    )
                )
            else:
                if prev_level == 0 and level >= 3:
                    issues.append(
                        _issue(
                            "heading_level_jump",
                            "warning",
                            f"首个标题为 H{level}（第 {line_no} 行），建议从 H2 开始",
                            line=line_no,
                            category="heading",
                        )
                    )
                elif prev_level and level > prev_level + 1:
                    issues.append(
                        _issue(
                            "heading_level_jump",
                            "warning",
                            f"标题层级跳跃：H{prev_level} → H{level}（第 {line_no} 行）",
                            line=line_no,
                            category="heading",
                        )
                    )
                if level == 1:
                    issues.append(
                        _issue(
                            "heading_h1",
                            "warning",
                            f"第 {line_no} 行使用了一级标题 H1（与文章标题重复，建议正文从 H2 开始）",
                            line=line_no,
                            category="heading",
                        )
                    )
                key = re.sub(r"\s+", "", title)
                if key in seen_headings:
                    issues.append(
                        _issue(
                            "duplicate_heading",
                            "warning",
                            f"标题「{title}」与第 {seen_headings[key]} 行重复（第 {line_no} 行）",
                            line=line_no,
                            category="heading",
                        )
                    )
                else:
                    seen_headings[key] = line_no
            prev_level = level
        elif _HEADING_MISSING_SPACE_RE.match(line):
            issues.append(
                _issue(
                    "heading_missing_space",
                    "warning",
                    f"第 {line_no} 行标题 # 后缺少空格，不会被解析为标题",
                    line=line_no,
                    category="heading",
                )
            )

        # 图片 / 链接语法
        if any(pattern.search(masked) for pattern in _MALFORMED_IMAGE_PATTERNS):
            issues.append(
                _issue(
                    "malformed_image",
                    "error",
                    f"第 {line_no} 行图片语法不完整（应为 ![说明](地址)）",
                    line=line_no,
                    category="image",
                )
            )
        if any(pattern.search(masked) for pattern in _MALFORMED_LINK_PATTERNS):
            issues.append(
                _issue(
                    "malformed_link",
                    "error",
                    f"第 {line_no} 行链接语法不完整（应为 [文字](地址)）",
                    line=line_no,
                    category="link",
                )
            )

        # 表格：表头 + 分隔行
        if (
            row_index + 1 < len(context_rows)
            and "|" in masked
            and context_rows[row_index + 1][2] == "normal"
            and _is_table_separator(context_rows[row_index + 1][1])
            and line_no not in skip_rows
        ):
            table_count += 1
            header_cells = _split_table_row(line)
            separator_cells = _split_table_row(context_rows[row_index + 1][1])
            if len(header_cells) != len(separator_cells):
                issues.append(
                    _issue(
                        "table_column_mismatch",
                        "warning",
                        f"第 {line_no} 行表格分隔行列数（{len(separator_cells)}）与表头（{len(header_cells)}）不一致",
                        line=line_no,
                        category="table",
                    )
                )
            skip_rows.add(context_rows[row_index + 1][0])
            cursor = row_index + 2
            while cursor < len(context_rows):
                next_line_no, next_line, next_kind = context_rows[cursor]
                if next_kind != "normal" or "|" not in next_line or not next_line.strip():
                    break
                if _is_table_separator(next_line):
                    cursor += 1
                    continue
                cells = _split_table_row(next_line)
                if len(cells) != len(header_cells):
                    issues.append(
                        _issue(
                            "table_column_mismatch",
                            "warning",
                            f"第 {next_line_no} 行表格列数（{len(cells)}）与表头（{len(header_cells)}）不一致",
                            line=next_line_no,
                            category="table",
                        )
                    )
                skip_rows.add(next_line_no)
                cursor += 1

    # 参考来源章节
    ref_rows = [
        (line_no, line)
        for line_no, line, kind in context_rows
        if kind == "normal" and is_reference_heading(line)
    ]
    if len(ref_rows) > 1:
        issues.append(
            _issue(
                "duplicate_reference",
                "error",
                f"检测到 {len(ref_rows)} 个重复的参考来源章节",
                line=ref_rows[1][0],
                category="reference",
            )
        )
    elif len(ref_rows) == 1:
        ref_line_no = ref_rows[0][0]
        entries: list[tuple[int, str]] = []
        for line_no, line, kind in context_rows:
            if line_no <= ref_line_no:
                continue
            if kind == "normal" and heading_info(line) is not None:
                break
            if kind == "normal" and line.strip():
                entries.append((line_no, line))
        if not entries:
            issues.append(
                _issue(
                    "reference_empty",
                    "warning",
                    "参考来源章节为空",
                    line=ref_line_no,
                    category="reference",
                )
            )
        for line_no, line in entries:
            if not _LIST_ITEM_RE.match(line):
                issues.append(
                    _issue(
                        "reference_format",
                        "warning",
                        f"第 {line_no} 行参考来源不是列表条目（建议使用「- 标题（来源）」格式）",
                        line=line_no,
                        category="reference",
                    )
                )

    # 文章开头与结尾
    non_empty = [
        (line_no, line, kind)
        for line_no, line, kind in context_rows
        if line.strip()
    ]
    if not non_empty:
        issues.append(_issue("empty_article", "error", "文章正文为空", line=1, category="ending"))
    else:
        first_line_no, first_line, first_kind = non_empty[0]
        first_stripped = first_line.strip()
        if first_kind == "normal":
            if _IMAGE_MD_RE.fullmatch(first_stripped):
                issues.append(
                    _issue(
                        "opening_image",
                        "warning",
                        "文章以图片开头，建议先有标题或引导段落",
                        line=first_line_no,
                        category="opening",
                    )
                )
            elif _HR_RE.match(first_stripped):
                issues.append(
                    _issue(
                        "opening_hr",
                        "warning",
                        "文章以分隔线开头，建议先有标题或引导段落",
                        line=first_line_no,
                        category="opening",
                    )
                )
        last_line_no, last_line, last_kind = non_empty[-1]
        last_stripped = last_line.strip()
        if last_kind == "normal":
            if heading_info(last_line) is not None:
                issues.append(
                    _issue(
                        "ending_heading",
                        "warning",
                        f"文章以标题结尾（第 {last_line_no} 行），最后一个小节缺少正文",
                        line=last_line_no,
                        category="ending",
                    )
                )
            elif _HR_RE.match(last_stripped):
                issues.append(
                    _issue(
                        "ending_hr",
                        "warning",
                        "文章以分隔线结尾",
                        line=last_line_no,
                        category="ending",
                    )
                )
            elif last_stripped.endswith(_OPENING_PUNCT):
                issues.append(
                    _issue(
                        "ending_incomplete",
                        "warning",
                        f"文章结尾疑似不完整（以「{last_stripped[-1]}」结尾）",
                        line=last_line_no,
                        category="ending",
                    )
                )

    # 统一 Markdown Parser AST 校验：标题规则、表格真实列数、扩展块、内部标识泄漏等
    ast_report = validate_markdown_ast(text, main_title=main_title)
    existing_by_key = {
        (str(item.get("code")), int(item.get("line") or 0)): item for item in issues
    }
    for ast_issue in ast_report.get("issues") or []:
        code = str(ast_issue.get("code") or "")
        line = int(ast_issue.get("line") or 0)
        key = (code, line)
        if key in existing_by_key:
            existing = existing_by_key[key]
            if ast_issue.get("severity") == "error":
                existing["severity"] = "error"
                if existing.get("level") == "WARNING":
                    existing["level"] = "BLOCKER"
            continue
        converted = dict(ast_issue)
        converted.setdefault("category", "structure")
        issues.append(converted)
        existing_by_key[key] = converted

    # 去重（规范化问题与结构扫描可能命中同一行）
    unique: list[dict[str, Any]] = []
    seen_issue_keys: set[tuple[str, int, str]] = set()
    for item in issues:
        key = (str(item.get("code")), int(item.get("line") or 0), str(item.get("message")))
        if key in seen_issue_keys:
            continue
        seen_issue_keys.add(key)
        unique.append(item)
    has_error = any(item.get("severity") == "error" for item in unique)
    return {
        "ok": not has_error,
        "issues": unique,
        "headings": headings,
        "ast": ast_report.get("ast") or {},
        "ast_validation": {
            "ok": ast_report.get("ok"),
            "errors": ast_report.get("errors") or [],
            "warnings": ast_report.get("warnings") or [],
        },
        "counts": {
            "headings": len(headings),
            "h2": sum(
                1
                for item in ast_report.get("ast", {}).get("headings") or []
                if int(item.get("level") or 0) == 2
            ),
            "images": image_count,
            "links": link_count,
            "tables": table_count,
            "code_blocks": code_block_count,
            "lines": len(lines),
        },
    }


def analyze_markdown(
    markdown: str,
    *,
    image_context: ImageValidationContext | None = None,
    title: str = "",
) -> dict[str, Any]:
    """规范化 → AST 结构校验 → 图片校验 → 生成渲染副本，并汇总 errors/warnings。"""
    norm = normalize_markdown(markdown or "")
    structure = validate_markdown_structure(
        norm.normalized, normalization=norm, main_title=title
    )
    images = validate_markdown_images(norm.normalized, context=image_context)
    references = validate_markdown_references(norm.normalized)
    render_markdown = strip_invalid_images(norm.normalized, images)
    errors: list[str] = []
    warnings: list[str] = []
    for issue in structure["issues"]:
        prefix = "排版" if issue.get("category") != "image" else "图片"
        text = f"{prefix}：{issue['message']}"
        if issue.get("severity") == "error":
            if text not in errors:
                errors.append(text)
        elif text not in warnings:
            warnings.append(text)
    for finding in images["findings"]:
        text = f"图片：{finding['message']}"
        if finding.get("severity") == "error":
            if text not in errors:
                errors.append(text)
        elif text not in warnings:
            warnings.append(text)
    for issue in references["issues"]:
        text = f"参考来源：{issue['message']}"
        if issue.get("severity") == "error":
            if text not in errors:
                errors.append(text)
        elif text not in warnings:
            warnings.append(text)
    return {
        "normalized_markdown": norm.normalized,
        "render_markdown": render_markdown,
        "normalization": norm.to_dict(),
        "structure": structure,
        "ast": structure.get("ast") or {},
        "image_report": images,
        "reference_report": references,
        "errors": errors,
        "warnings": warnings,
    }
