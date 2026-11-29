"""GitHub 图片解析（第二节）：提取 → 相对路径转 raw → 装饰图过滤。

装饰图识别名单来自 InkFlow images.py 的实证（shields.io 徽章、头像、logo 等）。
有效图片交由 AssetService（现有 StorageProvider 链路）下载，不重复实现存储。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import unquote, urlparse

from mediaflow.sources.base import SourceImage
from mediaflow.sources.github.urls import raw_github_url

_MARKDOWN_IMG_RE = re.compile(r"!\[\s*([^\]]*)\s*\]\(\s*([^)\s]+)\s*(?:\"[^\"]*\")?\s*\)")
_HTML_IMG_RE = re.compile(
    r"<img[^>]+(?:src|data-src)\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE | re.DOTALL
)
_GITHUB_BLOB_RE = re.compile(r"^https?://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$")
_RAW_RE = re.compile(r"^https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)$")

# 有内容价值图片的常见出处目录（docs 架构图等）
_DOC_IMAGE_DIR_HINTS = ("docs/", "doc/", ".github/assets", "assets/", "images/", "screenshots/", "architecture")

# GitHub README 里常见但无内容价值的装饰性图片域名/路径
_JUNK_HOSTS = {
    "img.shields.io", "shields.io", "badgen.net", "flat.badgen.net",
    "avatars.githubusercontent.com", "opengraph.githubassets.com",
    "github.githubassets.com", "contrib.rocks", "api.star-history.com",
    "ghchart.rshah.org", "api.dicebear.com", "placehold.co", "picsum.photos",
    "camo.githubusercontent.com",  # GitHub 代理图（多为徽章）
}
_JUNK_PATH_TOKENS = (
    "/logo", "/icon", "/badge", "/avatar", "/favicon", "/icons/", "/octicon",
    "logo.", "icon.", "badge.", "avatar", "favicon", "octicon", "emoji",
    "workflows/status", "actions/workflows", "badge.svg", "shields", "visitor",
    "hits.svg", "contributors", "star-history",
)
_JUNK_ALT_WORDS = (
    "logo", "icon", "badge", "avatar", "徽章", "图标",
    "build", "test", "coverage", "license badge", "discord", "twitter follow",
)


@dataclass(frozen=True)
class GitHubImageCandidate:
    url: str
    source_path: str
    alt: str


def is_junk_github_image(url: str) -> bool:
    """装饰性图片判断：徽章 / 头像 / logo / 图标 / 统计卡等。"""
    if not url:
        return True
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        path = unquote(parsed.path).lower()
    except Exception:  # noqa: BLE001
        return True
    for junk_host in _JUNK_HOSTS:
        if host == junk_host or host.endswith("." + junk_host):
            return True
    return any(tok in path for tok in _JUNK_PATH_TOKENS)


def is_junk_github_image_by_alt(alt: str) -> bool:
    alt = (alt or "").strip().lower()
    return any(word in alt for word in _JUNK_ALT_WORDS)


def resolve_github_image_url(
    src: str, *, owner: str, repo: str, branch: str, source_file: str = ""
) -> str | None:
    """图片 src → 可下载绝对 URL。

    - github.com blob 直链 → raw.githubusercontent.com
    - 相对路径 → 以 source_file 所在目录为基准转 raw（README 相对路径是相对 README 所在目录）
    - 绝对 http(s) 原样返回；data:/blob:/锚点返回 None
    """
    raw = (src or "").strip().split("#")[0].split("?")[0]
    if not raw or raw.lower().startswith(("data:", "blob:")):
        return None

    blob_m = _GITHUB_BLOB_RE.match(raw)
    if blob_m:
        return f"https://raw.githubusercontent.com/{blob_m.group(1)}/{blob_m.group(2)}/{blob_m.group(3)}/{blob_m.group(4)}"

    if raw.lower().startswith(("http://", "https://")):
        return raw

    if raw.startswith("/"):
        return raw_github_url(owner, repo, branch, raw)

    if owner and repo:
        # 相对于 source_file 所在目录解析（Markdown 规范行为）
        if source_file and "/" in source_file:
            base_dir = source_file.rsplit("/", 1)[0]
            raw = f"{base_dir}/{raw}"
        return raw_github_url(owner, repo, branch, raw)
    return None


def extract_github_images(
    text: str,
    *,
    owner: str,
    repo: str,
    branch: str,
    source_path: str = "README.md",
) -> list[SourceImage]:
    """从 Markdown/HTML 文本提取有效图片（已转 raw、已过滤装饰图、已去重）。"""
    result: list[SourceImage] = []
    seen: set[str] = set()

    def _accept(url: str, alt: str) -> bool:
        return not is_junk_github_image(url) and not is_junk_github_image_by_alt(alt)

    def _kind(url: str) -> str:
        path = unquote(urlparse(url).path).lower()
        if any(hint in path for hint in _DOC_IMAGE_DIR_HINTS):
            return "diagram"
        return "image"

    for match in _MARKDOWN_IMG_RE.finditer(text or ""):
        alt, src = match.group(1), match.group(2)
        url = resolve_github_image_url(src, owner=owner, repo=repo, branch=branch, source_file=source_path)
        if not url or url in seen or not _accept(url, alt):
            continue
        seen.add(url)
        result.append(SourceImage(url=url, source_path=source_path, alt=alt.strip(), kind=_kind(url)))

    for src in _HTML_IMG_RE.findall(text or ""):
        url = resolve_github_image_url(src, owner=owner, repo=repo, branch=branch, source_file=source_path)
        if not url or url in seen or not _accept(url, ""):
            continue
        seen.add(url)
        result.append(SourceImage(url=url, source_path=source_path, kind=_kind(url)))

    return result
