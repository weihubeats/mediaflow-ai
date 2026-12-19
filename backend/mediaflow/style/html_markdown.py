"""HTML → Markdown 转换（范文导入专用）。

目标不是「提取纯文本」，而是尽可能保留范文的真实写作结构与排版：
- 标题 / 小标题（h1-h6）；
- 段落与换行；
- 图片位置（懒加载 data-src 同样识别，转绝对 URL）；
- 引用块（blockquote → `> `）；
- 代码块与行内代码；
- 列表、加粗/斜体；
- 特殊排版块（callout / takeaway / info / warning → `:::` 围栏，与文章排版块语法一致）；
- 作者名称与来源 URL（由调用方保存）。

微信文章正文容器优先取 `#js_content`，避免导航/推荐位噪声；普通网页取
`article` / `main` / `body`。所有解析都是确定性的，不调用模型。
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

_SPECIAL_BLOCK_HINTS: tuple[tuple[str, str], ...] = (
    ("takeaway", "takeaway"),
    ("keypoint", "takeaway"),
    ("highlight", "takeaway"),
    ("warning", "warning"),
    ("warn", "warning"),
    ("callout", "callout"),
    ("note", "info"),
    ("info", "info"),
    ("tip", "callout"),
    ("quote-box", "callout"),
)

_ALLOWED_LINK_SCHEMES = ("http://", "https://", "mailto:", "#")
_MARKDOWN_HINT_RE = re.compile(
    r"^(?:#{1,6}\s+|>\s?|:::|```|!\[[^\]]*\]\([^)]+\)|\s*(?:[-*+]|\d+[.)、])\s+)",
    re.MULTILINE,
)


def looks_like_markdown(text: str) -> bool:
    return bool(_MARKDOWN_HINT_RE.search(text or ""))


def _meta_content(soup, *names: str) -> str:  # noqa: ANN001
    for name in names:
        tag = soup.find("meta", attrs={"property": name}) or soup.find(
            "meta", attrs={"name": name}
        )
        if tag and tag.get("content"):
            return str(tag["content"]).strip()
    return ""


def _clean_title(title: str) -> str:
    title = re.sub(r"\s+", " ", title or "").strip()
    for suffix in (" - 微信公众平台", "_微信公众平台", " - 微信公众号", " | 微信公众平台"):
        if title.endswith(suffix):
            title = title[: -len(suffix)].strip()
    return title


def _extract_title(soup) -> str:  # noqa: ANN001
    node = soup.find(id="activity-name")
    if node:
        text = node.get_text(" ", strip=True)
        if text:
            return _clean_title(text)
    meta_title = _meta_content(soup, "og:title", "twitter:title")
    if meta_title:
        return _clean_title(meta_title)
    if soup.title and soup.title.get_text(strip=True):
        return _clean_title(soup.title.get_text(strip=True))
    h1 = soup.find("h1")
    if h1:
        return _clean_title(h1.get_text(" ", strip=True))
    return ""


def _extract_author(soup, html: str) -> str:  # noqa: ANN001
    node = soup.find(id="js_name")
    if node:
        text = node.get_text(" ", strip=True)
        if text:
            return text[:255]
    meta_author = _meta_content(soup, "author", "article:author")
    if meta_author:
        cleaned = re.sub(r"^作者[：:]\s*", "", meta_author).strip()
        if cleaned and not cleaned.lower().startswith("http"):
            return cleaned[:255]
    for pattern in (
        r"var\s+nickname\s*=\s*(?:htmlDecode\()?[\"']([^\"']{1,80})[\"']",
        r"nickname\s*[:=]\s*[\"']([^\"']{1,80})[\"']",
        r"profile_nickname\s*[:=]\s*[\"']([^\"']{1,80})[\"']",
    ):
        match = re.search(pattern, html or "")
        if match:
            return match.group(1).strip()[:255]
    return ""


def _special_block_variant(tag) -> str:  # noqa: ANN001
    """识别特殊排版块：显式 data-mf-block/class 优先；带边框+底色的短 section 兜底。"""
    data_block = str(tag.get("data-mf-block") or "").strip().lower()
    if data_block in ("callout", "opinion", "info", "warning", "takeaway"):
        return data_block
    tokens = " ".join(tag.get("class") or []).lower() + " " + str(tag.get("id") or "").lower()
    for hint, variant in _SPECIAL_BLOCK_HINTS:
        if hint in tokens:
            return variant
    style = str(tag.get("style") or "").lower()
    if "border" in style and "background" in style:
        text = tag.get_text(" ", strip=True)
        if 0 < len(text) <= 300 and not tag.find(["img", "h1", "h2", "h3", "h4", "pre"]):
            return "callout"
    return ""


def _image_markdown(tag, base_url: str) -> str:  # noqa: ANN001
    src = ""
    for attr in ("data-src", "data-original", "src"):
        value = str(tag.get(attr) or "").strip()
        if value and not value.startswith(("data:", "blob:")):
            src = value
            break
    if not src:
        return ""
    full = urljoin(base_url, src) if base_url else src
    if full.lower().startswith(("javascript:", "file:")):
        return ""
    alt = re.sub(r"\s+", " ", str(tag.get("alt") or tag.get("title") or "")).strip()
    alt = alt.replace("]", "）")
    return f"![{alt}]({full})"


def _inline_render(children, base_url: str) -> str:  # noqa: ANN001
    return "".join(_render_node(child, base_url) for child in children)


def _render_node(node, base_url: str) -> str:  # noqa: ANN001
    from bs4 import NavigableString, Tag

    if isinstance(node, NavigableString):
        text = re.sub(r"\s+", " ", str(node))
        return text if text.strip() else ""
    if not isinstance(node, Tag):
        return ""

    name = node.name.lower()
    if name == "img":
        return _image_markdown(node, base_url)
    if name == "br":
        return "\n"
    if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
        level = int(name[1])
        text = re.sub(r"\s+", " ", _inline_render(node.children, base_url)).strip()
        return f"\n\n{'#' * level} {text}\n\n" if text else ""
    if name == "p":
        inner = _inline_render(node.children, base_url).strip()
        return f"\n\n{inner}\n\n" if inner else ""
    if name == "blockquote":
        inner = _inline_render(node.children, base_url).strip()
        if not inner:
            return ""
        lines = [line.strip() for line in inner.split("\n") if line.strip()]
        quoted = "\n".join(f"> {line}" for line in lines)
        return f"\n\n{quoted}\n\n"
    if name == "pre":
        code_tag = node.find("code")
        language = ""
        for candidate in (code_tag, node):
            if candidate is None:
                continue
            classes = " ".join(candidate.get("class") or [])
            match = re.search(r"language-([\w+-]+)", classes)
            if match:
                language = match.group(1)
                break
        code = (code_tag or node).get_text("\n").strip("\n")
        if not code.strip():
            return ""
        return f"\n\n```{language}\n{code.strip()}\n```\n\n"
    if name == "code":
        text = node.get_text()
        return f"`{text}`" if text.strip() else ""
    if name in ("strong", "b"):
        inner = _inline_render(node.children, base_url).strip()
        return f"**{inner}**" if inner else ""
    if name in ("em", "i"):
        inner = _inline_render(node.children, base_url).strip()
        return f"*{inner}*" if inner else ""
    if name == "a":
        href = str(node.get("href") or "").strip()
        inner = _inline_render(node.children, base_url).strip()
        if not inner:
            return ""
        if href.lower().startswith(_ALLOWED_LINK_SCHEMES):
            return f"[{inner}]({href})"
        return inner
    if name in ("ul", "ol"):
        items = node.find_all("li", recursive=False) or node.find_all("li")
        lines: list[str] = []
        for index, item in enumerate(items, start=1):
            text = re.sub(
                r"\s+", " ", _inline_render(item.children, base_url)
            ).strip()
            if not text:
                continue
            prefix = "- " if name == "ul" else f"{index}. "
            lines.append(f"{prefix}{text}")
        return "\n\n" + "\n".join(lines) + "\n\n" if lines else ""
    if name == "hr":
        return "\n\n---\n\n"
    if name == "table":
        return _table_markdown(node, base_url)

    variant = _special_block_variant(node)
    if variant:
        inner = _inline_render(node.children, base_url).strip()
        if inner:
            return f"\n\n:::{variant}\n{inner}\n:::\n\n"
        return ""

    return _inline_render(node.children, base_url)


def _table_markdown(node, base_url: str) -> str:  # noqa: ANN001
    rows: list[list[str]] = []
    for tr in node.find_all("tr"):
        cells = []
        for cell in tr.find_all(["th", "td"], recursive=False):
            text = re.sub(r"\s+", " ", _inline_render(cell.children, base_url)).strip()
            cells.append(text.replace("|", "\\|"))
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    normalized = [row + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(normalized[0]) + " |"]
    lines.append("| " + " | ".join(["---"] * width) + " |")
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n\n" + "\n".join(lines) + "\n\n"


def _clean_markdown(text: str) -> str:
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def convert_html_to_markdown(html: str, base_url: str = "") -> dict:
    """HTML → Markdown + 标题/作者提取。返回 {markdown, title, author}。"""
    from bs4 import BeautifulSoup

    raw = html or ""
    soup = BeautifulSoup(raw, "lxml")
    title = _extract_title(soup)
    author = _extract_author(soup, raw)
    root = (
        soup.find(id="js_content")
        or soup.find("article")
        or soup.find("main")
        or soup.body
        or soup
    )
    for tag in root.find_all(
        ["script", "style", "noscript", "nav", "footer", "aside", "header", "iframe", "svg"]
    ):
        tag.decompose()
    markdown = _clean_markdown(_render_node(root, base_url))
    return {"markdown": markdown, "title": title, "author": author}


def html_to_markdown(html: str, base_url: str = "") -> str:
    return convert_html_to_markdown(html, base_url)["markdown"]


def normalize_text_to_markdown(text: str) -> str:
    """纯文本（TXT / 粘贴全文）→ Markdown：空行分段，逐行短段落保留换行习惯。"""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return ""
    if looks_like_markdown(raw):
        return raw
    paragraphs: list[str] = []
    buffer = ""
    for line in raw.split("\n"):
        stripped = line.strip()
        if not stripped:
            if buffer:
                paragraphs.append(buffer)
                buffer = ""
            continue
        if (
            buffer
            and not re.search(r"[。！？!?：:；;」』\"”)]$", buffer)
            and len(stripped) > 20
            and re.match(r"^[A-Za-z0-9]", stripped)
        ):
            buffer = f"{buffer} {stripped}"
        else:
            if buffer:
                paragraphs.append(buffer)
            buffer = stripped
    if buffer:
        paragraphs.append(buffer)
    return "\n\n".join(paragraphs)


def extract_text_meta(text: str, *, title: str = "", author: str = "") -> dict:
    """纯文本元信息兜底：标题取首行（短且无句末标点），作者识别「作者：xxx」。"""
    raw = (text or "").strip()
    lines = [line.strip() for line in raw.split("\n") if line.strip()]
    resolved_title = (title or "").strip()
    if not resolved_title and lines:
        first = re.sub(r"^#{1,6}\s+", "", lines[0]).strip()
        if 0 < len(first) <= 60 and not re.search(r"[。！？!?]$", first):
            resolved_title = first
    resolved_author = (author or "").strip()
    if not resolved_author:
        for line in lines[:5]:
            match = re.match(r"^(?:作者|文|撰文|By)\s*[：:]\s*(.{1,40})$", line, re.IGNORECASE)
            if match:
                resolved_author = match.group(1).strip()
                break
    return {"title": resolved_title, "author": resolved_author}
