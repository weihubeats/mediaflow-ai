"""热点 URL 规范化与标题相似度。

保留有意义的 query（如 Hacker News 的 id），只去掉跟踪参数。
标题相似度用于跨来源去重，避免同一事件因链接不同重复入库。
"""

from __future__ import annotations

import hashlib
import re
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_TRACKING_KEYS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "ref",
    "ref_src",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "spm",
}

_SIMILARITY_THRESHOLD = 0.9


def normalize_topic_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = "https://" + raw
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    port = f":{parsed.port}" if parsed.port and parsed.port not in (80, 443) else ""
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=False)
        if key.lower() not in _TRACKING_KEYS and not key.lower().startswith("utm_")
    ]
    query.sort()
    path = parsed.path.rstrip("/")
    return urlunparse((parsed.scheme.lower() or "https", f"{host}{port}", path, "", urlencode(query), ""))


def topic_url_hash(url: str) -> str:
    return hashlib.sha256(normalize_topic_url(url).encode("utf-8")).hexdigest()


def compact_title(title: str) -> str:
    text = (title or "").lower()
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[^\w\u4e00-\u9fff]+", "", text)
    return text


def titles_similar(left: str, right: str, *, threshold: float = _SIMILARITY_THRESHOLD) -> bool:
    a = compact_title(left)
    b = compact_title(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) >= 12 and (a in b or b in a):
        return True
    return SequenceMatcher(None, a, b).ratio() >= threshold


def summaries_similar(
    left: str | None, right: str | None, *, threshold: float = 0.92
) -> bool:
    """摘要内容相似度：标题不同但摘要几乎逐字相同（转载/跨源同一事件）也判重。

    要求两侧 compact 后至少 24 字，避免「来源摘要」这类短文本误伤。
    """
    a = compact_title(left or "")
    b = compact_title(right or "")
    if len(a) < 24 or len(b) < 24:
        return False
    if a == b:
        return True
    return SequenceMatcher(None, a, b).ratio() >= threshold


def hot_score_from_metric(metric: int | None) -> float:
    if metric is None or metric <= 0:
        return 0.0
    import math

    return round(min(100.0, math.log10(metric + 1) * 25), 2)


def guess_language(text: str) -> str:
    sample = text or ""
    cjk = len(re.findall(r"[\u4e00-\u9fff]", sample))
    return "zh" if cjk >= 2 or (sample and cjk / max(len(sample), 1) > 0.15) else "en"


_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ai", ("llm", "gpt", "openai", "机器学习", "大模型", "人工智能", "ai ")),
    ("database", ("sqlite", "postgres", "mysql", "数据库", "redis", "fts5")),
    ("cloudnative", ("kubernetes", "k8s", "云原生", "docker", "istio")),
    ("language", ("python", "rust", "golang", "typescript", "编程语言")),
    ("devtools", ("cli", "editor", "devtools", "开发工具", "sdk", "framework")),
    ("opensource", ("开源", "open source", "github")),
    ("tech_macro", ("融资", "裁员", "芯片", "监管", "收购")),
)


def guess_category(title: str, summary: str = "") -> str:
    blob = f"{title} {summary}".lower()
    for category, words in _CATEGORY_RULES:
        if any(word in blob for word in words):
            return category
    return "other"
