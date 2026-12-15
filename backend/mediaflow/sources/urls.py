"""URL 工具：规范化、来源类型识别、URL Hash（参考 InkFlow urls.py 的实证逻辑）。"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlparse, urlunparse

from mediaflow.sources.base import (
    SOURCE_BLOG,
    SOURCE_GITHUB,
    SOURCE_TWITTER,
    SOURCE_WEB,
)


def normalize_url(url: str) -> str:
    """规范化：补协议、去 fragment/query、去尾斜杠。query 含页面状态时不适合全删，
    但素材场景（文章/仓库地址）query 通常是跟踪参数，与 InkFlow 保持一致去掉。"""
    url = (url or "").strip()
    if not re.match(r"^[a-zA-Z]+://", url):
        url = "https://" + url
    parsed = urlparse(url)
    cleaned = parsed._replace(fragment="", query="")
    result = urlunparse(cleaned)
    return result.rstrip("/")


_KNOWN_BLOG_HOSTS = (
    "medium.com", "juejin.cn", "zhihu.com", "jianshu.com", "csdn.net", "cnblogs.com",
    "sspai.com", "segmentfault.com", "oschina.net", "v2ex.com", "substack.com",
    "hashnode.dev", "dev.to",
)
_BLOG_PATH_PATTERNS = (
    re.compile(r"^/(?:blog|posts?|articles?|p|news|tech|notes?)(?:/|$)", re.IGNORECASE),
    re.compile(r"^/\d{4}/\d{1,2}(?:/|$)"),
    re.compile(r"^/\d{4}/\d{1,2}/\d{1,2}/"),
)


def _is_likely_blog_url(host: str, path: str) -> bool:
    if host in _KNOWN_BLOG_HOSTS or any(host.endswith("." + d) for d in _KNOWN_BLOG_HOSTS):
        return True
    if host.startswith("blog.") or ".blog." in host:
        return True
    if "/blog/" in path.lower():
        return True
    return any(pattern.search(path) for pattern in _BLOG_PATH_PATTERNS)


def detect_source_type(url: str) -> str:
    """纯 URL 识别来源类型（不做网络请求）：GitHub / X / 博客 / 普通网页。"""
    parsed = urlparse(normalize_url(url))
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    if host in ("twitter.com", "x.com", "mobile.twitter.com", "m.twitter.com") or host.endswith(
        ".twitter.com"
    ):
        return SOURCE_TWITTER
    if host == "github.com" or host.endswith(".github.com"):
        return SOURCE_GITHUB
    if _is_likely_blog_url(host, path):
        return SOURCE_BLOG
    return SOURCE_WEB


def url_hash(raw_url: str) -> str:
    normalized = normalize_url(raw_url)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def is_probably_article_url(url: str) -> bool:
    """启发式：URL 路径像一篇文章（带 slug/数字 id），而非站点首页。"""
    path = urlparse(normalize_url(url)).path.strip("/")
    if not path or path in ("", "index.html"):
        return False
    # 首页类路径
    if re.fullmatch(r"[a-z]{2}(-[a-z]{2})?/?", path, re.IGNORECASE):
        return False
    return True
