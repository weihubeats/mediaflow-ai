"""BlogProvider / GenericWebProvider（第三节）：博客与技术文章抓取。

降级链：HTTP 直连（trafilatura 提取，失败 BeautifulSoup 兜底）→ Reader API（可配置）
→ Wayback Machine（可配置）→ MANUAL_REQUIRED 提示手动粘贴。
保留标题、作者、发布时间、正文、代码块、表格、图片与原始链接。
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from urllib.parse import urlparse

from mediaflow.sources.base import CodeBlock, SourceDocument, SourceImage, SourceProvider
from mediaflow.sources.ssrf import SafeHttpClient
from mediaflow.sources.urls import is_probably_article_url, normalize_url

logger = logging.getLogger(__name__)

_FALLBACK_TIMEOUT = 10.0
_MAX_RAW_HTML = 800_000  # 原始 HTML 落库截断（raw_content 列防膨胀）

_MARKDOWN_IMG_RE = re.compile(r"!\[\s*([^\]]*)\s*\]\(\s*([^)\s]+)\s*\)")
_CODE_BLOCK_RE = re.compile(r"```(\w*)\n([\s\S]*?)```")


@dataclass(frozen=True)
class ReaderConfig:
    enabled: bool = True
    base_url: str = "https://r.jina.ai"
    api_key: str = ""


@dataclass(frozen=True)
class WaybackConfig:
    enabled: bool = True
    api_base: str = "https://archive.org/wayback/available"


def extract_html_images(html: str, base_url: str) -> list[SourceImage]:
    """从 HTML 提取 <img>（含 data-src 懒加载），urljoin 成绝对地址，去重。"""
    from urllib.parse import urljoin

    result: list[SourceImage] = []
    seen: set[str] = set()
    for src in re.findall(
        r"<img[^>]+(?:src|data-src)\s*=\s*[\"']([^\"']+)[\"']", html or "", re.IGNORECASE
    ):
        raw = (src or "").strip()
        if not raw or raw.startswith(("data:", "blob:")):
            continue
        full = urljoin(base_url, raw)
        if full.lower().startswith(("http://", "https://")) and full not in seen:
            seen.add(full)
            result.append(SourceImage(url=full, source_path=base_url))
    return result


def extract_md_images(markdown: str, base_url: str) -> list[SourceImage]:
    from urllib.parse import urljoin

    result: list[SourceImage] = []
    seen: set[str] = set()
    for match in _MARKDOWN_IMG_RE.finditer(markdown or ""):
        alt, src = match.group(1), match.group(2)
        raw = (src or "").strip()
        if not raw or raw.startswith(("data:", "blob:")):
            continue
        full = urljoin(base_url, raw)
        if full.lower().startswith(("http://", "https://")) and full not in seen:
            seen.add(full)
            result.append(SourceImage(url=full, source_path=base_url, alt=alt.strip()))
    return result


def extract_code_blocks(text: str) -> list[CodeBlock]:
    return [
        CodeBlock(language=m.group(1), code=m.group(2).strip()[:4000])
        for m in _CODE_BLOCK_RE.finditer(text or "")
        if m.group(2).strip()
    ][:20]


def html_meta(soup) -> dict:  # noqa: ANN001
    """标题 / 作者 / 发布时间 / 描述（OpenGraph 与常见 meta 约定）。"""
    meta: dict = {}

    def _content(*names: str) -> str:
        for name in names:
            tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
            if tag and tag.get("content"):
                return tag["content"].strip()
        return ""

    meta["description"] = _content("og:description", "description")
    meta["author"] = _content("article:author", "author") or ""
    meta["published_at"] = _content(
        "article:published_time", "datePublished", "pubdate", "date"
    )
    title = _content("og:title", "twitter:title")
    if not title and soup.title:
        title = soup.title.get_text(strip=True)
    if not title:
        h1 = soup.find("h1")
        title = h1.get_text(strip=True) if h1 else ""
    meta["title"] = title
    return meta


def trafilatura_extract(html: str, *, output_format: str = "markdown") -> str:
    """CPU 密集，放线程池执行。"""
    import trafilatura

    def _run() -> str | None:
        try:
            return trafilatura.extract(
                html,
                include_comments=False,
                include_tables=True,
                include_links=True,
                include_images=True,
                output_format=output_format,
                favor_precision=True,
            )
        except Exception:  # noqa: BLE001
            return None

    result = asyncio.get_event_loop().run_in_executor(None, _run)
    return (result or "") if result else ""  # type: ignore[return-value]


def bs4_fallback_text(html: str) -> str:
    """BeautifulSoup 兜底：剥掉脚本与导航，取 article/main/body 文本。"""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "aside", "header"]):
        tag.decompose()
    article = soup.find("article") or soup.find("main") or soup.body
    text = (article or soup).get_text(separator="\n", strip=True)
    return "\n".join(line for line in text.split("\n") if line.strip())


class BlogProvider(SourceProvider):
    source_type = "blog"

    @property
    def _target_kind(self) -> str:
        return "webpage" if self.source_type == "web" else "article"

    def __init__(self, reader: ReaderConfig | None = None, wayback: WaybackConfig | None = None):
        self.reader = reader or ReaderConfig()
        self.wayback = wayback or WaybackConfig()

    async def inspect(self, url: str) -> dict:
        normalized = normalize_url(url)
        result: dict = {
            "source_type": self.source_type,
            "target_kind": self._target_kind,
            "normalized_url": normalized,
            "host": (urlparse(normalized).hostname or ""),
            "looks_like_article": is_probably_article_url(normalized),
        }
        # 轻探测：GET 首屏确认可达 + 抓 title/og 元信息（失败不算错误）
        try:
            async with SafeHttpClient(timeout_seconds=_FALLBACK_TIMEOUT, max_bytes=3 * 1024 * 1024) as client:
                response = await client.get(normalized)
            result["http_status"] = response.status_code
            if response.status_code < 400:
                from bs4 import BeautifulSoup

                soup = BeautifulSoup(response.content[:200_000], "lxml")
                meta = html_meta(soup)
                result["title"] = meta.get("title", "")
                result["description"] = meta.get("description", "")
        except Exception as exc:  # noqa: BLE001
            result["preview_error"] = str(exc)
        return result

    async def fetch(self, url: str, *, options: dict | None = None,
                    manual_text: str | None = None) -> SourceDocument:
        options = options or {}
        normalized = normalize_url(url)
        errors: list[str] = []

        if manual_text:
            return self._manual_document(url, normalized, manual_text)

        # Layer 1: 直连 + trafilatura（失败 bs4 兜底提取）
        await self._progress("直连抓取页面")
        html = await self._fetch_direct(normalized, errors)
        if html:
            meta, content_md, content_text = await self._extract_from_html(html, normalized)
            if content_md or content_text:
                images = extract_html_images(html, normalized)
                return SourceDocument(
                    source_type=self.source_type,
                    original_url=url,
                    normalized_url=normalized,
                    title=meta.get("title") or normalized,
                    author=meta.get("author", ""),
                    description=meta.get("description", ""),
                    content=(content_md or content_text)[:200_000],
                    markdown_content=(content_md or content_text)[:200_000],
                    images=images[:15],
                    code_blocks=extract_code_blocks(content_md),
                    metadata={
                        "target_kind": self._target_kind,
                        "method": "direct" if content_md else "direct_bs4",
                        "published_at": meta.get("published_at", ""),
                        "raw_html": (html[:_MAX_RAW_HTML] if html else ""),
                    },
                    fetch_status="fetched",
                )
            errors.append("direct: 页面提取不到正文")

        # Layer 2: Reader API（可配置）
        if self.reader.enabled:
            await self._progress("尝试 Reader API")
            text = await self._fetch_reader(normalized, errors)
            if text:
                meta = self._meta_from_text(text)
                return SourceDocument(
                    source_type=self.source_type,
                    original_url=url,
                    normalized_url=normalized,
                    title=meta.get("title") or normalized,
                    author=meta.get("author", ""),
                    description="",
                    content=text[:200_000],
                    markdown_content=text[:200_000],
                    images=extract_md_images(text, normalized)[:15],
                    code_blocks=extract_code_blocks(text),
                    metadata={"target_kind": self._target_kind, "method": "reader"},
                    fetch_status="fetched",
                )

        # Layer 3: Wayback Machine（可配置）
        if self.wayback.enabled:
            await self._progress("尝试 Wayback 存档")
            text = await self._fetch_wayback(normalized, errors)
            if text:
                meta = self._meta_from_text(text)
                return SourceDocument(
                    source_type=self.source_type,
                    original_url=url,
                    normalized_url=normalized,
                    title=meta.get("title") or normalized,
                    content=text[:200_000],
                    markdown_content=text[:200_000],
                    images=extract_md_images(text, normalized)[:15],
                    code_blocks=extract_code_blocks(text),
                    metadata={"target_kind": self._target_kind, "method": "wayback"},
                    fetch_status="fetched",
                )

        # Layer 4: MANUAL_REQUIRED（前端提供手动粘贴入口）
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title="",
            content="",
            metadata={"target_kind": self._target_kind, "attempts": errors},
            fetch_status="manual_required",
        )

    # ---- 各层实现 ----

    async def _fetch_direct(self, url: str, errors: list[str]) -> str:
        try:
            async with SafeHttpClient(timeout_seconds=20, max_bytes=8 * 1024 * 1024) as client:
                response = await client.get(url)
            if response.status_code >= 400:
                errors.append(f"direct: HTTP {response.status_code}")
                return ""
            return response.content.decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"direct: {exc}")
            return ""

    async def _extract_from_html(self, html: str, url: str) -> tuple[dict, str, str]:
        """返回 (meta, markdown, text)。trafilatura 优先，bs4 兜底。

        阈值 24 字：CJK 信息密度高，短正文也应被接受。"""
        from bs4 import BeautifulSoup

        meta = html_meta(BeautifulSoup(html[:300_000], "lxml"))
        content_md = await trafilatura_extract(html)
        if content_md and len(content_md.strip()) >= 24:
            return meta, content_md.strip(), ""

        text = await asyncio.get_event_loop().run_in_executor(None, bs4_fallback_text, html)
        if text and len(text) >= 24:
            return meta, "", text
        return meta, "", ""

    async def _fetch_reader(self, url: str, errors: list[str]) -> str:
        try:
            reader_url = f"{self.reader.base_url.rstrip('/')}/{url}"
            headers = {"Accept": "text/plain"}
            if self.reader.api_key:
                headers["Authorization"] = f"Bearer {self.reader.api_key}"
            async with SafeHttpClient(timeout_seconds=_FALLBACK_TIMEOUT, max_bytes=2 * 1024 * 1024) as client:
                response = await client.get(reader_url, headers=headers)
            if response.status_code >= 400:
                errors.append(f"reader: HTTP {response.status_code}")
                return ""
            return response.content.decode("utf-8", errors="replace").strip()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"reader: {exc}")
            return ""

    async def _fetch_wayback(self, url: str, errors: list[str]) -> str:
        try:
            from urllib.parse import urlencode

            query = urlencode({"url": url})
            async with SafeHttpClient(timeout_seconds=_FALLBACK_TIMEOUT, max_bytes=2 * 1024 * 1024) as client:
                response = await client.get(f"{self.wayback.api_base}?{query}")
            if response.status_code >= 400:
                errors.append(f"wayback: 查询 HTTP {response.status_code}")
                return ""
            import json

            data = json.loads(response.content)
            snapshot = (data.get("archived_snapshots") or {}).get("closest") or {}
            if not snapshot.get("available") or not snapshot.get("url"):
                errors.append("wayback: 无可用存档")
                return ""
            snap_html = await self._fetch_direct(snapshot["url"], errors)
            if not snap_html:
                return ""
            meta, content_md, content_text = await self._extract_from_html(snap_html, url)
            return content_md or content_text
        except Exception as exc:  # noqa: BLE001
            errors.append(f"wayback: {exc}")
            return ""

    # ---- 辅助 ----

    @staticmethod
    def _meta_from_text(text: str) -> dict:
        title = ""
        for line in text.split("\n"):
            stripped = line.strip()
            if stripped.startswith("# "):
                title = stripped[2:].strip()
                break
        return {"title": title}

    def _manual_document(self, url: str, normalized: str, manual_text: str) -> SourceDocument:
        meta = self._meta_from_text(manual_text)
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=meta.get("title") or "手动粘贴内容",
            content=manual_text,
            markdown_content=manual_text,
            images=extract_md_images(manual_text, normalized)[:15],
            code_blocks=extract_code_blocks(manual_text),
            metadata={"target_kind": self._target_kind, "fetcher": "manual"},
            fetch_status="fetched",
        )

    async def _progress(self, message: str) -> None:
        hook = getattr(self, "_progress_hook", None)
        if hook is not None:
            await hook(message)


class GenericWebProvider(BlogProvider):
    """通用网页：与 Blog 同链路，仅 source_type/web 元数据不同。"""

    source_type = "web"

    async def inspect(self, url: str) -> dict:
        result = await super().inspect(url)
        result["target_kind"] = "webpage"
        return result
