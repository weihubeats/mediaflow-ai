"""README 语义清洗与官方声明提取（结构化解析，非字符串黑名单）。

处理范围：
- 代码块（围栏/缩进）、HTML 注释、行内代码：不产生 claim；
- HTML 块（<p>/<div>/<table>/<picture>/...）：用 BeautifulSoup 解析为纯文本，
  图片/徽章/HTML 标签本身绝不进入 claim；纯链接/导航块（如语言切换、下载导航）丢弃；
- Markdown 图片、徽章（shields.io 等图片）、链接：链接文本只在真实句子中保留，
  纯链接行/链接列表不作为功能声明；
- Markdown 指标表格（含性能/基准等数值）：转成结构化官方声明（kind=metric），
  保留准确数字与行号，但类型永远是 official_claim / unverified；
- 只输出自然语言句子；保留行号范围与所属章节，便于证据追溯。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any

from bs4 import BeautifulSoup

_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_LIST_RE = re.compile(r"^ {0,3}(?:[-*+]|\d+[.)])\s+(.*)$")
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_IMAGE_ALT_RE = re.compile(r"!\[([^\]]{8,300})\]\(([^)\s]+)")
_HTML_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_HTML_ALT_ATTR_RE = re.compile(r"\balt\s*=\s*[\"']([^\"']{8,300})[\"']", re.IGNORECASE)
_HTML_SRC_ATTR_RE = re.compile(r"\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
_MD_WRAPPED_IMAGE_LINK_RE = re.compile(r"\[\s*!\[[^\]]*\]\([^)]*\)\s*\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HTML_IMG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_URL_RE = re.compile(r"https?://[^\s)>\]\"']+")
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_METRIC_UNIT_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|s\b|ms\b|sec|secs|seconds?|mb\b|gb\b|kb\b|倍|x\b|秒|毫秒|分钟|个|行)",
    re.IGNORECASE,
)
_SEPARATOR_DENSITY_RE = re.compile(r"(?:[·•|/]\s*){2,}")
_JSX_EXPR_RE = re.compile(r"\{[^{}\n]*\}")
_META_LINE_RE = re.compile(r"^(?:topics|tags|keywords|badges?|download|website|docs?)\s*[:：]", re.IGNORECASE)
_COMMAND_RE = re.compile(
    r"^\s*(?:\$\s*)?(?:pip3?|npm|pnpm|yarn|bun|cargo|go|brew|apt|apt-get|docker|git|"
    r"make|cmake|python3?|node|npx|deno|uv|poetry|conda|curl|wget)\s+"
    r"(?:install|add|run|clone|build|pull|push|get|exec|create|new|init|test|up|compose)\b",
    re.IGNORECASE,
)
_SENTENCE_END_RE = re.compile(r"[.!?。！？]")
_CN_SENTENCE_RE = re.compile(r"[^。！？!?]+[。！？!?]?")
_EN_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[“\"])")

_SKIPPED_SECTION_RE = re.compile(
    r"(sponsor|sponsors|sponsored|赞助|打赏|捐赠|promotion|advertis|商业推广|推广|"
    r"license|licence|许可|contributing|code of conduct|行为准则|"
    r"community|discord|telegram|wechat group|qq group|交流群|社群|"
    r"table of contents|contents|目录)",
    re.IGNORECASE,
)
_NAV_SECTION_RE = re.compile(r"^(table of contents|contents|目录)$", re.IGNORECASE)
_HTML_SKIP_TAGS = ("script", "style", "noscript", "template", "svg", "canvas")
_HTML_BLOCK_TAGS = (
    "p", "div", "table", "picture", "details", "summary", "ul", "ol", "li",
    "section", "header", "footer", "figure", "figcaption", "blockquote",
    "h1", "h2", "h3", "h4", "h5", "h6", "pre", "center",
)
_HTML_SELF_CLOSING = (
    "img", "br", "hr", "source", "input", "meta", "link", "area",
    "base", "col", "embed", "param", "track", "wbr",
)


@dataclass(frozen=True)
class ReadmeClaim:
    text: str
    line_range: tuple[int, int]
    section: str = ""
    kind: str = "natural_language"  # natural_language | metric
    has_metrics: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "line_range": [self.line_range[0], self.line_range[1]],
            "section": self.section,
            "kind": self.kind,
            "has_metrics": self.has_metrics,
            "metadata": self.metadata,
        }


@dataclass
class ReadmeExtraction:
    claims: list[ReadmeClaim] = field(default_factory=list)
    skipped_code_lines: int = 0
    skipped_html_blocks: int = 0
    skipped_links_or_nav: int = 0
    skipped_tables: int = 0
    excluded_sections: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "claims": [claim.to_dict() for claim in self.claims],
            "skipped_code_lines": self.skipped_code_lines,
            "skipped_html_blocks": self.skipped_html_blocks,
            "skipped_links_or_nav": self.skipped_links_or_nav,
            "skipped_tables": self.skipped_tables,
            "excluded_sections": self.excluded_sections,
        }


def _strip_comments_preserve_lines(markdown: str) -> list[str]:
    """跨行 HTML 注释替换为空格，保持行号不变。"""
    raw = markdown or ""
    cleaned = _HTML_COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), raw)
    return cleaned.splitlines()


def _is_command(text: str) -> bool:
    stripped = text.strip()
    if _COMMAND_RE.match(stripped):
        return True
    # 纯命令/代码 fragment：没有句末标点，且大量符号/等号/花括号
    symbols = sum(1 for ch in stripped if ch in "{}[]();=<>$\\")
    if symbols >= 4 and not _SENTENCE_END_RE.search(stripped):
        return True
    if stripped.startswith(("$ ", "> ")) and len(stripped) < 120:
        return True
    return False


def _looks_like_nav(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if _SEPARATOR_DENSITY_RE.search(stripped) and len(stripped) < 160:
        return True
    # 语言切换/站点导航：多个短词用 · / | 分隔且没有句末标点
    if len(re.findall(r"\s[·•]\s", stripped)) >= 2 and not _SENTENCE_END_RE.search(stripped):
        return True
    if _META_LINE_RE.match(stripped):
        return True
    words = _WORD_RE.findall(stripped)
    # 单行站点导航：全部单词首字母大写且没有句子标点
    if len(words) >= 3 and not _SENTENCE_END_RE.search(stripped):
        capitalized = sum(1 for w in words if w[:1].isupper())
        lowercase_func = {"a", "an", "the", "of", "to", "in", "on", "for", "and", "or", "is", "you"}
        if capitalized >= max(3, int(len(words) * 0.8)) and not any(w.lower() in lowercase_func for w in words):
            return True
    # 语言切换：多个短词被点/斜杠分隔
    if len(_CJK_RE.findall(stripped)) <= 4 and stripped.count("/") >= 2:
        return True
    return False


def _is_natural_language(text: str) -> bool:
    stripped = re.sub(r"\s+", " ", text or "").strip()
    if len(stripped) < 8:
        return False
    if _looks_like_nav(stripped) or _is_command(stripped):
        return False
    cjk = len(_CJK_RE.findall(stripped))
    words = _WORD_RE.findall(stripped)
    has_unit = bool(_NUMBER_RE.search(stripped))
    if cjk >= 8:
        return True
    if cjk >= 4 and has_unit and len(words) >= 2:
        return True
    if cjk >= 4 and len(words) >= 3:
        return True
    # 英文：至少 5 个单词，含小写实词（避免徽章/标签堆叠）
    if len(words) >= 5 and any(w.islower() and len(w) >= 3 for w in words):
        return True
    return False


def _clean_inline_text(raw: str) -> tuple[str, bool]:
    """清洗行内 Markdown/HTML；返回 (纯文本, 是否只有链接/图片)。"""
    text = raw or ""
    text = _MD_WRAPPED_IMAGE_LINK_RE.sub(" ", text)
    text = _MD_IMAGE_RE.sub(" ", text)
    text = _HTML_IMG_RE.sub(" ", text)
    # 统计链接文本占比：若几乎全是链接，判定为导航/链接行
    link_chars = sum(len(m.group(1)) for m in _MD_LINK_RE.finditer(text))
    total_chars = max(1, len(text))
    text = _MD_LINK_RE.sub(r"\1", text)
    text = re.sub(r"<https?://[^>]+>", " ", text)
    text = _URL_RE.sub(" ", text)
    text = _HTML_TAG_RE.sub(" ", text)
    # 行内代码保留可读文本，但整段只有代码时后续自然语言判定会拒绝
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = html.unescape(text)
    text = text.replace("\u00a0", " ").replace("\u200b", "")
    text = re.sub(r"(\*\*|__|~~|`)", "", text)
    text = re.sub(r"(?<!\w)\*(?!\s)([^*]+)\*", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([.,;:!?，。；：！？])", r"\1", text)
    only_links = bool(text) and link_chars >= total_chars * 0.7
    return text, only_links


def _split_sentences(text: str) -> list[str]:
    if not text:
        return []
    pieces: list[str] = []
    if _CJK_RE.search(text):
        for match in _CN_SENTENCE_RE.finditer(text):
            part = match.group(0).strip()
            if part:
                pieces.append(part)
    else:
        pieces = [p.strip() for p in _EN_SENTENCE_SPLIT_RE.split(text) if p.strip()]
        if not pieces:
            pieces = [text.strip()]
    return pieces


def _html_block_text(html_text: str) -> tuple[list[tuple[str, str]], bool]:
    """解析 HTML/MDX 块：返回按文档顺序排列的 (kind, text) 块，kind=heading|text。

    - script/style/svg/图片/表格/导航/footer/隐藏元素全部移除；
    - 赞助/推广区块（id/class/aria-labelledby 含 sponsor/promo 等）整块移除；
    - 只收集段落/列表项/标题/引用等块级文本，不把按钮、导航、徽章拼成句子；
    - 纯链接块（链接文本占比 >= 70%）丢弃。
    """
    try:
        soup = BeautifulSoup(html_text, "html.parser")
    except Exception:  # noqa: BLE001 解析失败按无文本处理
        return [], True
    for tag in soup.find_all(_HTML_SKIP_TAGS):
        tag.decompose()
    for tag in list(soup.find_all(True)):
        if tag.parent is None:
            continue
        attrs = getattr(tag, "attrs", None) or {}
        if "hidden" in attrs or str(attrs.get("aria-hidden") or "").lower() == "true":
            tag.decompose()
    for tag in list(soup.find_all(["img", "picture", "source", "svg", "video", "audio", "table", "nav", "footer"])):
        tag.decompose()
    for tag in list(soup.find_all(True)):
        if tag.parent is None:
            continue
        ident = " ".join(
            str(tag.get(key) or "") for key in ("id", "class", "aria-labelledby")
        ).lower()
        if any(word in ident for word in ("sponsor", "promo", "advert", "navbar", "site-footer", "oi-sponsors")):
            tag.decompose()

    block_tags = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "figcaption", "center"]
    blocks: list[tuple[str, str]] = []
    for el in soup.find_all(block_tags):
        if el.parent is None:
            continue
        if el.find_parent(block_tags) is not None:
            continue
        text = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
        text = re.sub(r"\s+", " ", _JSX_EXPR_RE.sub(" ", text)).strip()
        text = re.sub(r"\s+([.,;:!?，。；：！？])", r"\1", text)
        if not text:
            continue
        anchor_chars = sum(len(a.get_text(" ", strip=True)) for a in el.find_all("a"))
        if len(re.sub(r"\s+", "", text)) and anchor_chars >= max(1, int(len(re.sub(r"\s+", "", text)) * 0.7)):
            continue
        kind = "heading" if el.name.startswith("h") else "text"
        blocks.append((kind, text))
    if not blocks:
        plain = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).strip()
        if plain:
            blocks.append(("text", plain))
    return blocks, not blocks


def _locate_in_lines(block: list[tuple[int, str]], text: str) -> tuple[int, int]:
    """在原始 HTML/MDX 行块中粗略定位文本所在行（用于证据可追溯）。"""
    if not block:
        return (1, 1)
    tokens = [t for t in re.findall(r"[A-Za-z0-9\u4e00-\u9fff]{4,}", text or "")]
    if not tokens:
        return (block[0][0], block[-1][0])
    first_token, last_token = tokens[0], tokens[-1]
    first_line = next((no for no, raw in block if first_token in raw), block[0][0])
    last_line = next((no for no, raw in reversed(block) if last_token in raw), block[-1][0])
    if last_line < first_line:
        first_line, last_line = last_line, first_line
    return (first_line, last_line)


def _is_html_line(stripped: str) -> bool:
    return bool(re.match(r"^</?[a-zA-Z][^>]*>", stripped))


def _html_block_complete(buffer: list[str]) -> bool:
    joined = "\n".join(buffer)
    first = re.match(r"^<([a-zA-Z][\w-]*)\b", joined)
    if first:
        tag = first.group(1).lower()
        if tag not in _HTML_SELF_CLOSING:
            if re.match(rf"^<{tag}\b[^>]*/>", joined, re.IGNORECASE):
                return True
            opens = len(re.findall(rf"<{tag}\b[^>]*>", joined, re.IGNORECASE))
            self_closing = len(re.findall(rf"<{tag}\b[^>]*/>", joined, re.IGNORECASE))
            closes = len(re.findall(rf"</{tag}\s*>", joined, re.IGNORECASE))
            if opens - self_closing > closes:
                return False
    for tag in _HTML_BLOCK_TAGS:
        opens = len(re.findall(rf"<{tag}\b[^>]*>", joined, re.IGNORECASE))
        closes = len(re.findall(rf"</{tag}\s*>", joined, re.IGNORECASE))
        self_closing = len(re.findall(rf"<{tag}\b[^>]*/>", joined, re.IGNORECASE))
        if opens - self_closing > closes:
            return False
    return True


def _parse_table_rows(lines: list[tuple[int, str]]) -> tuple[list[str], list[tuple[int, list[str]]]]:
    def split_row(line: str) -> list[str]:
        value = line.strip()
        if value.startswith("|"):
            value = value[1:]
        if value.endswith("|"):
            value = value[:-1]
        return [_clean_inline_text(cell)[0] for cell in value.split("|")]

    header: list[str] = []
    rows: list[tuple[int, list[str]]] = []
    for idx, (line_no, line) in enumerate(lines):
        cells = split_row(line)
        if idx == 0:
            header = cells
            continue
        if all(re.fullmatch(r":?-{2,}:?", c.strip()) for c in cells if c.strip()) and any("-" in c for c in cells):
            continue
        rows.append((line_no, cells))
    return header, rows


def _extract_image_alt_metrics(lines: list[str], add_claim: Any) -> None:
    """把带数字的图片 alt 作为指标声明收进证据（覆盖率、成本、翻译进度等）。"""
    current_section = ""
    for index, raw_line in enumerate(lines, start=1):
        heading = _HEADING_RE.match(raw_line)
        if heading:
            current_section = _clean_inline_text(heading.group(2))[0]
            continue
        if not raw_line.strip() or _FENCE_RE.match(raw_line):
            continue
        alts: list[tuple[str, str]] = []
        for alt, url in _MD_IMAGE_ALT_RE.findall(raw_line):
            alts.append((alt, url))
        for tag in _HTML_IMG_TAG_RE.findall(raw_line):
            alt_match = _HTML_ALT_ATTR_RE.search(tag)
            src_match = _HTML_SRC_ATTR_RE.search(tag)
            if alt_match:
                alts.append((alt_match.group(1), src_match.group(1) if src_match else ""))
        for alt, url in alts:
            cleaned = re.sub(r"\s+", " ", html.unescape(alt or "")).strip()
            if len(cleaned) < 10 or not re.search(r"\d", cleaned):
                continue
            add_claim(
                cleaned,
                (index, index),
                kind="metric",
                metadata={"image_alt": True, "image_url": url, "section": current_section},
            )


def extract_readme(markdown: str, *, limit: int = 80) -> ReadmeExtraction:
    """解析 README 并提取结构化官方声明（自然语言句子 + 指标表格行）。"""
    raw = markdown or ""
    result = ReadmeExtraction()
    lines = _strip_comments_preserve_lines(raw)
    if not lines:
        return result
    # YAML front matter（--- ... ---）是元数据，不是自然语言声明
    front_matter_end = 0
    first_non_empty = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first_non_empty is not None and lines[first_non_empty].strip() == "---":
        for j in range(first_non_empty + 1, len(lines)):
            if lines[j].strip() in ("---", "..."):
                front_matter_end = j + 1
                break

    section = ""
    excluded_section = False
    in_fence = False
    fence_marker = ""

    paragraph: list[tuple[int, str]] = []
    table: list[tuple[int, str]] = []
    html_buffer: list[tuple[int, str]] = []
    pending_sentences: list[tuple[str, tuple[int, int], str, str, bool, dict[str, Any]]] = []

    def add_claim(
        text: str,
        line_range: tuple[int, int],
        kind: str = "natural_language",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        cleaned = re.sub(r"\s+", " ", (text or "")).strip()
        if kind == "metric":
            pass
        elif not _is_natural_language(cleaned):
            return
        if len(cleaned) > 500:
            cleaned = cleaned[:499].rstrip() + "…"
        has_metrics = kind == "metric" or bool(_METRIC_UNIT_RE.search(cleaned))
        pending_sentences.append(
            (cleaned, line_range, section, kind, has_metrics, metadata or {})
        )

    def flush_paragraph() -> None:
        nonlocal paragraph
        if not paragraph:
            return
        start_line = paragraph[0][0]
        end_line = paragraph[-1][0]
        joined = " ".join(line for _, line in paragraph)
        paragraph = []
        if excluded_section:
            return
        cleaned, only_links = _clean_inline_text(joined)
        if not cleaned:
            return
        if only_links or _looks_like_nav(cleaned):
            result.skipped_links_or_nav += 1
            return
        # 完整段落也需是自然语言（防止代码/命令/徽章堆）
        if not _is_natural_language(cleaned):
            return
        for sentence in _split_sentences(cleaned):
            if _is_natural_language(sentence):
                add_claim(sentence, (start_line, end_line))

    def flush_table() -> None:
        nonlocal table
        if not table:
            return
        rows = table
        table = []
        if excluded_section:
            return
        header, data_rows = _parse_table_rows(rows)
        metric_rows: list[tuple[int, list[str]]] = []
        for line_no, cells in data_rows:
            if any(_METRIC_UNIT_RE.search(cell) or _NUMBER_RE.search(cell) for cell in cells):
                metric_rows.append((line_no, cells))
        if not metric_rows or len(header) < 2:
            result.skipped_tables += 1
            return
        for line_no, cells in metric_rows:
            parts: list[str] = []
            label = cells[0] if cells else "指标"
            for idx, cell in enumerate(cells[1:], start=1):
                col = header[idx] if idx < len(header) and header[idx] else f"列{idx}"
                if cell:
                    parts.append(f"{col} {cell}")
            if parts:
                claim_text = f"{section + '：' if section else ''}{label} — {'；'.join(parts)}"
                add_claim(
                    claim_text,
                    (line_no, line_no),
                    kind="metric",
                    metadata={"table_header": header[:8], "row": cells[:8]},
                )

    def flush_html() -> None:
        nonlocal html_buffer, excluded_section, section
        if not html_buffer:
            return
        block = html_buffer
        html_buffer = []
        html_text = "\n".join(text for _, text in block)
        blocks, empty = _html_block_text(html_text)
        if empty:
            result.skipped_html_blocks += 1
            result.skipped_links_or_nav += 1
            return
        for kind, plain in blocks:
            if kind == "heading":
                section = plain
                excluded_section = bool(
                    _SKIPPED_SECTION_RE.search(plain) or _NAV_SECTION_RE.search(plain)
                )
                if excluded_section and plain not in result.excluded_sections:
                    result.excluded_sections.append(plain)
                continue
            if excluded_section:
                continue
            if _looks_like_nav(plain):
                result.skipped_links_or_nav += 1
                continue
            for sentence in _split_sentences(plain):
                if _is_natural_language(sentence):
                    add_claim(sentence, _locate_in_lines(block, sentence))

    def flush_all() -> None:
        flush_paragraph()
        flush_table()
        flush_html()

    for index, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if index <= front_matter_end:
            continue

        # MDX 的 import/export 语句是代码，不是自然语言声明
        if re.match(r"^\s*(import|export)\s+", raw_line):
            flush_all()
            continue

        # 围栏代码块：原样保留行号但不产生 claim
        fence_match = _FENCE_RE.match(raw_line)
        if in_fence:
            result.skipped_code_lines += 1
            bare = stripped.rstrip()
            if bare.startswith(fence_marker[0]) and len(bare) >= len(fence_marker) and set(bare) == {fence_marker[0]}:
                in_fence = False
                fence_marker = ""
            continue
        if fence_match:
            flush_all()
            in_fence = True
            fence_marker = fence_match.group(1)
            result.skipped_code_lines += 1
            continue

        # 缩进代码块：空行后 4 空格/Tab 起始且非列表
        if re.match(r"^( {4,}|\t+)\S", raw_line) and not _is_html_line(stripped):
            leading_blank_before = index == 1 or not lines[index - 2].strip()
            if leading_blank_before and not _LIST_RE.match(raw_line):
                flush_all()
                result.skipped_code_lines += 1
                continue

        # HTML 块聚合
        if html_buffer:
            html_buffer.append((index, raw_line))
            if _html_block_complete([text for _, text in html_buffer]):
                flush_html()
            continue
        if _is_html_line(stripped) and not stripped.startswith("<!--"):
            flush_all()
            html_buffer.append((index, raw_line))
            if _html_block_complete([stripped]):
                flush_html()
            continue

        # 标题：更新章节语义并跳过（标题本身不是 claim）
        heading_match = _HEADING_RE.match(raw_line)
        if heading_match:
            flush_all()
            heading_text = _clean_inline_text(heading_match.group(2))[0]
            section = heading_text
            excluded_section = bool(
                _SKIPPED_SECTION_RE.search(section) or _NAV_SECTION_RE.search(section)
            )
            if excluded_section and section and section not in result.excluded_sections:
                result.excluded_sections.append(section)
            continue

        # 表格
        if stripped.startswith("|") and stripped.count("|") >= 2:
            flush_paragraph()
            flush_html()
            table.append((index, raw_line))
            continue
        if table:
            flush_table()

        # 空行
        if not stripped:
            flush_paragraph()
            continue

        # 列表项 / 引用：作为独立段落处理（列表行内图片/徽章仍会清洗）
        if _LIST_RE.match(raw_line) or stripped.startswith(">"):
            flush_paragraph()
            content = _LIST_RE.match(raw_line).group(1) if _LIST_RE.match(raw_line) else stripped.lstrip(">").strip()
            paragraph.append((index, content))
            flush_paragraph()
            continue

        paragraph.append((index, raw_line))

    if in_fence:
        result.skipped_code_lines += 1
    flush_all()

    # 图片 alt 里的指标（覆盖率、成本、翻译进度等）常是 README 最有信息量的数字，
    # 段落清洗会把图片整体去掉，这里单独把带数字的 alt 作为指标声明收进证据。
    _extract_image_alt_metrics(lines, add_claim)

    seen: set[str] = set()
    claims: list[ReadmeClaim] = []
    for text, line_range, sec, kind, has_metrics, metadata in pending_sentences:
        key = re.sub(r"\s+", " ", text).strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        claim_section = str(metadata.get("section") or sec or "")
        claims.append(
            ReadmeClaim(
                text=text,
                line_range=line_range,
                section=claim_section,
                kind=kind,
                has_metrics=has_metrics,
                metadata=metadata,
            )
        )
        if len(claims) >= limit:
            break
    result.claims = claims
    return result


def extract_readme_claims(markdown: str, *, limit: int = 80) -> list[ReadmeClaim]:
    return extract_readme(markdown, limit=limit).claims


def extract_text_claims(text: str, *, limit: int = 40) -> list[ReadmeClaim]:
    """对外部/手动正文做段落级清洗与句子提取（HTML 标签剥离，保留行号）。"""
    claims: list[ReadmeClaim] = []
    if not (text or "").strip():
        return claims
    lines = _strip_comments_preserve_lines(text)
    blocks: list[tuple[int, int, str]] = []
    buffer: list[tuple[int, str]] = []

    def flush() -> None:
        nonlocal buffer
        if buffer:
            blocks.append((buffer[0][0], buffer[-1][0], " ".join(line for _, line in buffer)))
            buffer = []

    for idx, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            flush()
            continue
        buffer.append((idx, raw_line))
    flush()
    for start, end, block in blocks:
        plain = BeautifulSoup(block, "html.parser").get_text(" ", strip=True) if "<" in block else block
        cleaned, only_links = _clean_inline_text(plain)
        if not cleaned or only_links or not _is_natural_language(cleaned):
            continue
        for sentence in _split_sentences(cleaned):
            if not _is_natural_language(sentence):
                continue
            claims.append(
                ReadmeClaim(
                    text=sentence[:500],
                    line_range=(start, end),
                    kind="natural_language",
                    has_metrics=bool(_METRIC_UNIT_RE.search(sentence)),
                )
            )
            if len(claims) >= limit:
                return claims
    return claims
