"""热点来源 Provider。

每个来源只负责把远端条目转成 TopicDraft。启用、落库、去重和任务重试仍在 TrendingService。
需要密钥或授权的来源在未配置时直接失败，并写明原因，不假装能匿名抓取。
"""

from __future__ import annotations

import html
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from mediaflow.core.errors import ValidationError
from mediaflow.sources.ssrf import SafeHttpClient
from mediaflow.trending.normalize import guess_category, guess_language, hot_score_from_metric

_ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass(frozen=True)
class TopicDraft:
    title: str
    url: str
    metric: int | None = None
    summary: str | None = None
    published_at: datetime | None = None
    language: str = ""
    category: str = ""
    hot_score: float | None = None
    source_metadata: dict = field(default_factory=dict)


class TrendingSource(ABC):
    name: str = "abstract"
    label: str = "Abstract"
    group: str = "news"
    configurable: bool = False

    def bind(self, config: dict, *, twitter: dict | None = None) -> None:
        """注入设置快照；子类可覆盖，但不要在此发起网络请求。"""
        self._config = config or {}
        self._twitter = twitter or {}

    @abstractmethod
    async def fetch(self, *, limit: int) -> list[TopicDraft]:
        """拉取热点列表，不落库。"""


def _draft(
    *,
    title: str,
    url: str,
    metric: int | None = None,
    summary: str | None = None,
    published_at: datetime | None = None,
    language: str = "",
    category: str = "",
    metadata: dict | None = None,
) -> TopicDraft:
    text = f"{title} {summary or ''}"
    return TopicDraft(
        title=title.strip(),
        url=url.strip(),
        metric=metric,
        summary=(summary or "").strip() or None,
        published_at=published_at,
        language=language or guess_language(text),
        category=category or guess_category(title, summary or ""),
        hot_score=hot_score_from_metric(metric),
        source_metadata={"category_origin": "provider" if category else "heuristic", **(metadata or {})},
    )


def _unix(value: object) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(value), UTC).replace(tzinfo=None)
    except (TypeError, ValueError, OSError):
        return None


def _parse_http_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


class HackerNewsSource(TrendingSource):
    name = "hackernews"
    label = "Hacker News"
    group = "news"

    def __init__(self, *, base_url: str = "https://hacker-news.firebaseio.com/v0"):
        self._base = base_url.rstrip("/")

    async def fetch(self, *, limit: int = 15) -> list[TopicDraft]:
        import asyncio

        async with SafeHttpClient(timeout_seconds=20) as client:
            story_ids = await client.get_json(f"{self._base}/topstories.json")
            if not isinstance(story_ids, list):
                raise ValidationError("Hacker News 返回的不是故事列表")
            semaphore = asyncio.Semaphore(5)

            async def fetch_one(story_id: object) -> TopicDraft | None:
                async with semaphore:
                    data = await client.get_json(f"{self._base}/item/{story_id}.json")
                    if not isinstance(data, dict) or not data.get("title"):
                        return None
                    url = str(data.get("url") or f"https://news.ycombinator.com/item?id={story_id}")
                    return _draft(
                        title=str(data["title"]),
                        url=url,
                        metric=_as_int(data.get("score")),
                        published_at=_unix(data.get("time")),
                        language="en",
                        metadata={"hn_id": story_id, "comments": data.get("descendants")},
                    )

            results = await asyncio.gather(*(fetch_one(sid) for sid in story_ids[:limit]))
            return [item for item in results if item is not None]


class V2EXSource(TrendingSource):
    name = "v2ex"
    label = "V2EX"
    group = "news"

    def __init__(self, *, base_url: str = "https://www.v2ex.com"):
        self._base = base_url.rstrip("/")

    async def fetch(self, *, limit: int = 15) -> list[TopicDraft]:
        async with SafeHttpClient(timeout_seconds=20) as client:
            payload = await client.get_json(f"{self._base}/api/topics/hot.json")
        if not isinstance(payload, list):
            raise ValidationError("V2EX 返回的不是话题列表")
        drafts: list[TopicDraft] = []
        for item in payload[:limit]:
            if not isinstance(item, dict) or not item.get("title"):
                continue
            node = item.get("node") if isinstance(item.get("node"), dict) else {}
            url = str(item.get("url") or "")
            if not url and item.get("id") is not None:
                url = f"{self._base}/t/{item['id']}"
            if not url:
                continue
            drafts.append(
                _draft(
                    title=str(item["title"]),
                    url=url,
                    metric=_as_int(item.get("replies")),
                    summary=str(item.get("content") or "")[:180] or None,
                    published_at=_unix(item.get("created")),
                    language="zh",
                    metadata={"node": node.get("title") or node.get("name") or ""},
                )
            )
        return drafts


class DemoSource(TrendingSource):
    name = "demo"
    label = "Demo（离线演示）"
    group = "news"

    _FIXED = [
        ("本地优先架构为什么正在回潮", "https://demo.local/local-first", 128, "devtools"),
        ("SQLite 在 2026 年还能打吗：一份实测", "https://demo.local/sqlite-2026", 96, "database"),
        ("单人也做内容矩阵：工作流分享", "https://demo.local/solo-content", 73, "other"),
        ("用 FTS5 给笔记加全文搜索", "https://demo.local/fts5-notes", 64, "database"),
        ("AI 写作辅助的正确打开方式", "https://demo.local/ai-writing", 51, "ai"),
        ("把长文拆成系列的最佳实践", "https://demo.local/article-series", 42, "other"),
        ("静态站点图床自托管指南", "https://demo.local/self-host-images", 35, "devtools"),
        ("FastAPI 后台任务的五种模式", "https://demo.local/fastapi-tasks", 29, "devtools"),
    ]

    async def fetch(self, *, limit: int = 15) -> list[TopicDraft]:
        return [
            _draft(title=title, url=url, metric=metric, category=category, language="zh")
            for title, url, metric, category in self._FIXED[:limit]
        ]


class GitHubTrendingSource(TrendingSource):
    name = "github"
    label = "GitHub Trending"
    group = "github"

    def __init__(self, *, page_url: str = "https://github.com/trending?since=daily"):
        self._page_url = page_url

    async def fetch(self, *, limit: int = 15) -> list[TopicDraft]:
        async with SafeHttpClient(timeout_seconds=20) as client:
            response = await client.get(self._page_url)
            if response.status_code >= 400:
                raise ValidationError(f"GitHub Trending 返回 HTTP {response.status_code}")
            return parse_github_trending(response.text, limit=limit)


def _int_from_text(text: str) -> int | None:
    match = re.search(r"(\d[\d,]*)", text)
    return int(match.group(1).replace(",", "")) if match else None


def parse_github_trending(html_text: str, *, limit: int = 15) -> list[TopicDraft]:
    blocks = re.findall(r'<article[^>]*class="[^"]*Box-row[^"]*"[^>]*>.*?</article>', html_text, flags=re.S)
    drafts: list[TopicDraft] = []
    for block in blocks:
        heading = re.search(r"<h2[^>]*>(.*?)</h2>", block, flags=re.S)
        href = re.search(
            r'href="(/[^"/]+/[^"/]+)"',
            heading.group(1) if heading else block,
        )
        if href is None:
            continue
        path = href.group(1)
        title = path.strip("/")
        # GitHub 的 Star 按钮 SVG 内也有 <p>，描述段落用 col-9 精确匹配，并保留旧格式兜底
        desc_match = re.search(r'<p[^>]*class="[^"]*col-9[^"]*"[^>]*>(.*?)</p>', block, flags=re.S) or re.search(
            r"<p[^>]*>(.*?)</p>", block, flags=re.S
        )
        description = re.sub(r"<[^>]+>", "", desc_match.group(1) if desc_match else "")
        description = html.unescape(re.sub(r"\s+", " ", description)).strip()
        # GitHub 页面结构：stargazers 链接里含 SVG，数字在 </svg> 之后、</a> 之前
        stars_match = re.search(r'href="[^"]*/stargazers"[^>]*>(.*?)</a>', block, flags=re.S)
        total_stars = _int_from_text(re.sub(r"<[^>]+>", "", stars_match.group(1))) if stars_match else None
        if total_stars is None:
            legacy = re.search(r"/stargazers[^>]*>\s*([0-9][0-9,]*)", block)
            total_stars = int(legacy.group(1).replace(",", "")) if legacy else None
        today_match = re.search(r"([\d,]+)\s+stars?\s+today", block, flags=re.I)
        stars_today = int(today_match.group(1).replace(",", "")) if today_match else None
        language_match = re.search(r'itemprop="programmingLanguage"[^>]*>([^<]+)', block)
        drafts.append(
            _draft(
                title=title,
                url=f"https://github.com{path}",
                metric=stars_today if stars_today is not None else total_stars,
                summary=description or None,
                language="en",
                category="opensource",
                metadata={
                    "programming_language": html.unescape(language_match.group(1).strip()) if language_match else "",
                    "total_stars": total_stars,
                    "stars_today": stars_today,
                    "category_origin": "heuristic",
                },
            )
        )
        if len(drafts) >= limit:
            break
    if not drafts:
        raise ValidationError("GitHub Trending 页面没有解析到仓库")
    return drafts


class RssSource(TrendingSource):
    name = "rss"
    label = "RSS"
    group = "news"
    configurable = True
    config_key = "rss_feeds"

    async def fetch(self, *, limit: int = 15) -> list[TopicDraft]:
        feeds = list(getattr(self, "_config", {}).get(self.config_key) or [])
        if not feeds:
            raise ValidationError(f"{self.label} 未配置订阅源")
        return await fetch_rss_feeds(feeds, limit=limit, source_name=self.name)


class CustomRssSource(RssSource):
    name = "custom_rss"
    label = "自定义 RSS"
    config_key = "custom_rss_feeds"


async def fetch_rss_feeds(feeds: list, *, limit: int, source_name: str) -> list[TopicDraft]:
    drafts: list[TopicDraft] = []
    async with SafeHttpClient(timeout_seconds=20) as client:
        for feed in feeds:
            if len(drafts) >= limit:
                break
            if isinstance(feed, str):
                name, url = source_name, feed
            elif isinstance(feed, dict):
                url = str(feed.get("url") or "")
                name = str(feed.get("name") or url)
            else:
                continue
            if not url:
                continue
            response = await client.get(url)
            if response.status_code >= 400:
                raise ValidationError(f"RSS {name} 返回 HTTP {response.status_code}")
            drafts.extend(parse_feed(response.text, feed_name=name)[: max(0, limit - len(drafts))])
    return drafts[:limit]


def parse_feed(xml_text: str, *, feed_name: str) -> list[TopicDraft]:
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as exc:
        raise ValidationError(f"RSS 不是合法 XML：{feed_name}") from exc
    items = root.findall("./channel/item")
    atom = not items
    if atom:
        items = root.findall(f".//{_ATOM}entry")
    drafts: list[TopicDraft] = []
    for item in items:
        if atom:
            title = _text(item, f"{_ATOM}title")
            link = ""
            for node in item.findall(f"{_ATOM}link"):
                if node.attrib.get("rel", "alternate") == "alternate":
                    link = node.attrib.get("href") or ""
                    break
            summary = _text(item, f"{_ATOM}summary") or _text(item, f"{_ATOM}content")
            published = _parse_http_date(_text(item, f"{_ATOM}published") or _text(item, f"{_ATOM}updated"))
        else:
            title = _text(item, "title")
            link = _text(item, "link")
            summary = _text(item, "description")
            published = _parse_http_date(_text(item, "pubDate"))
        if not title or not link:
            continue
        drafts.append(
            _draft(
                title=re.sub(r"<[^>]+>", "", title),
                url=link,
                summary=re.sub(r"<[^>]+>", "", summary or "")[:180] or None,
                published_at=published,
                metadata={"feed": feed_name, "category_origin": "heuristic"},
            )
        )
    return drafts


class RedditSource(TrendingSource):
    name = "reddit"
    label = "Reddit"
    group = "news"
    configurable = True

    async def fetch(self, *, limit: int = 15) -> list[TopicDraft]:
        options = dict(getattr(self, "_config", {}).get("reddit") or {})
        if not options.get("enabled"):
            raise ValidationError("Reddit 未启用。在热点设置中打开 reddit.enabled 并填写 subreddits")
        subs = [str(item).strip() for item in options.get("subreddits") or [] if str(item).strip()]
        if not subs:
            raise ValidationError("Reddit 已启用但没有 subreddit")
        drafts: list[TopicDraft] = []
        async with SafeHttpClient(timeout_seconds=20) as client:
            per_sub = max(1, limit // len(subs))
            for sub in subs:
                payload = await client.get_json(f"https://www.reddit.com/r/{sub}/hot.json?limit={per_sub}")
                children = (((payload or {}) if isinstance(payload, dict) else {}).get("data") or {}).get("children") or []
                for child in children:
                    data = child.get("data") if isinstance(child, dict) else None
                    if not isinstance(data, dict) or not data.get("title"):
                        continue
                    drafts.append(
                        _draft(
                            title=str(data["title"]),
                            url=str(data.get("url") or f"https://www.reddit.com{data.get('permalink') or ''}"),
                            metric=_as_int(data.get("score")),
                            summary=str(data.get("selftext") or "")[:180] or None,
                            published_at=_unix(data.get("created_utc")),
                            metadata={"subreddit": sub, "permalink": data.get("permalink")},
                        )
                    )
        return drafts[:limit]


class ProductHuntSource(TrendingSource):
    name = "producthunt"
    label = "Product Hunt"
    group = "news"
    configurable = True

    async def fetch(self, *, limit: int = 15) -> list[TopicDraft]:
        options = dict(getattr(self, "_config", {}).get("producthunt") or {})
        token = str(options.get("token") or "")
        if not options.get("enabled") or not token:
            raise ValidationError("Product Hunt 需要启用并配置 token，未配置时不发起请求")
        query = (
            "query($n:Int!){ posts(first:$n){ edges { node { name tagline url votesCount createdAt } } } }"
        )
        async with SafeHttpClient(timeout_seconds=20) as client:
            payload = await client.post_json(
                "https://api.producthunt.com/v2/api/graphql",
                {"query": query, "variables": {"n": limit}},
                headers={"Authorization": f"Bearer {token}"},
            )
        edges = (
            (((payload.get("data") or {}).get("posts") or {}).get("edges") or [])
            if isinstance(payload, dict)
            else []
        )
        drafts: list[TopicDraft] = []
        for edge in edges[:limit]:
            node = edge.get("node") if isinstance(edge, dict) else None
            if not isinstance(node, dict) or not node.get("name"):
                continue
            drafts.append(
                _draft(
                    title=str(node["name"]),
                    url=str(node.get("url") or ""),
                    metric=_as_int(node.get("votesCount")),
                    summary=str(node.get("tagline") or "") or None,
                    category="devtools",
                    metadata={"origin": "producthunt"},
                )
            )
        return drafts


class XSource(TrendingSource):
    name = "x"
    label = "X / Twitter"
    group = "news"
    configurable = True

    async def fetch(self, *, limit: int = 15) -> list[TopicDraft]:
        enabled = bool(getattr(self, "_config", {}).get("x_enabled"))
        token = str(getattr(self, "_twitter", {}).get("bearer_token") or "")
        if not enabled or not token:
            raise ValidationError("X/Twitter 需要授权 bearer_token 并打开 x_enabled，不进行匿名抓取")
        from urllib.parse import urlencode

        query = str(getattr(self, "_config", {}).get("x_query") or "(AI OR opensource) -is:retweet")
        url = "https://api.twitter.com/2/tweets/search/recent?" + urlencode(
            {
                "query": query,
                "max_results": max(10, min(limit, 100)),
                "tweet.fields": "created_at,public_metrics,lang",
            }
        )
        async with SafeHttpClient(timeout_seconds=20) as client:
            payload = await client.get_json(url, headers={"Authorization": f"Bearer {token}"})
        if not isinstance(payload, dict):
            raise ValidationError("X API 返回无法解析")
        drafts: list[TopicDraft] = []
        for item in payload.get("data") or []:
            if not isinstance(item, dict):
                continue
            metrics = item.get("public_metrics") if isinstance(item.get("public_metrics"), dict) else {}
            tweet_id = str(item.get("id") or "")
            drafts.append(
                _draft(
                    title=str(item.get("text") or "")[:180],
                    url=f"https://x.com/i/web/status/{tweet_id}" if tweet_id else "",
                    metric=_as_int(metrics.get("like_count")),
                    summary=str(item.get("text") or "")[:180],
                    language=str(item.get("lang") or ""),
                    metadata={"origin": "x_api", "tweet_id": tweet_id},
                )
            )
        return drafts[:limit]


def _text(node: ElementTree.Element, path: str) -> str:
    found = node.find(path)
    return (found.text or "").strip() if found is not None and found.text else ""


def _as_int(value: object) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


SOURCE_CLASSES: tuple[type[TrendingSource], ...] = (
    GitHubTrendingSource,
    HackerNewsSource,
    V2EXSource,
    RssSource,
    RedditSource,
    ProductHuntSource,
    XSource,
    CustomRssSource,
    DemoSource,
)

SOURCE_REGISTRY: dict[str, type[TrendingSource]] = {cls.name: cls for cls in SOURCE_CLASSES}


def source_catalog() -> list[dict]:
    return [
        {
            "name": cls.name,
            "label": getattr(cls, "label", cls.name),
            "group": getattr(cls, "group", "news"),
            "configurable": bool(getattr(cls, "configurable", False)),
        }
        for cls in SOURCE_REGISTRY.values()
    ]


def register_source(cls: type[TrendingSource]) -> type[TrendingSource]:
    """注册热点来源 Provider（可直接作类装饰器）。

    新来源只需继承 TrendingSource、实现 fetch 并调用本函数，采集任务、
    去重、落库与失败隔离流程不需要任何修改。
    """
    name = str(getattr(cls, "name", "") or "")
    if not name or name == "abstract":
        raise ValidationError("热点来源必须定义非空的 name")
    existing = SOURCE_REGISTRY.get(name)
    if existing is not None and existing is not cls:
        raise ValidationError(f"热点来源已注册: {name}")
    SOURCE_REGISTRY[name] = cls
    return cls


def build_source(name: str) -> TrendingSource:
    from mediaflow.core.errors import NotFoundError

    cls = SOURCE_REGISTRY.get(name)
    if cls is None:
        raise NotFoundError(f"未知热点来源: {name}")
    return cls()
