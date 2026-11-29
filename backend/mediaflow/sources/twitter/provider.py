"""TwitterProvider（第四节）：按可用能力逐级尝试，不假装所有链接都可匿名抓取。

能力阶梯：
1. 官方授权 API（用户配置 bearer_token 时，/2/tweets/{id}）；
2. 可配置的合法内容提取服务（如 fxtwitter 风格 JSON，base_url 可改可关）；
3. 公开页面提取（x.com 需 JS 渲染，通常拿不到——诚实记录失败原因）；
4. MANUAL_REQUIRED：用户手动粘贴（线程可整段粘贴，按序保留）。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from urllib.parse import urlparse

from mediaflow.sources.base import (
    CodeBlock,
    SourceDocument,
    SourceImage,
    SourceProvider,
)
from mediaflow.sources.ssrf import SafeHttpClient
from mediaflow.sources.urls import normalize_url

logger = logging.getLogger(__name__)

_TWEET_ID_RE = re.compile(r"/(?:status|statuses)/(\d+)")


@dataclass(frozen=True)
class TwitterConfig:
    bearer_token: str = ""
    extract_base_url: str = ""   # 提取服务，如 https://api.fxtwitter.com；空 = 关闭


def parse_tweet_id(url: str) -> str | None:
    match = _TWEET_ID_RE.search(urlparse(normalize_url(url)).path)
    return match.group(1) if match else None


class TwitterProvider(SourceProvider):
    source_type = "twitter"

    def __init__(self, config: TwitterConfig | None = None):
        self.config = config or TwitterConfig()

    async def inspect(self, url: str) -> dict:
        tweet_id = parse_tweet_id(url)
        return {
            "source_type": self.source_type,
            "target_kind": "tweet" if tweet_id else "profile",
            "tweet_id": tweet_id,
            "normalized_url": normalize_url(url),
            "capabilities": {
                "official_api": bool(self.config.bearer_token),
                "extract_service": bool(self.config.extract_base_url),
                "public_page": False,  # x.com 必须 JS 渲染，匿名页面提取基本不可行
            },
        }

    async def fetch(self, url: str, *, options: dict | None = None,
                    manual_text: str | None = None) -> SourceDocument:
        normalized = normalize_url(url)
        tweet_id = parse_tweet_id(url)
        attempts: list[str] = []

        if manual_text:
            return self._manual_document(url, normalized, tweet_id, manual_text)

        # 1) 官方 API
        if self.config.bearer_token and tweet_id:
            await self._progress("尝试官方 API")
            doc = await self._fetch_official(url, normalized, tweet_id, attempts)
            if doc:
                return doc

        # 2) 可配置提取服务
        if self.config.extract_base_url and tweet_id:
            await self._progress("尝试内容提取服务")
            doc = await self._fetch_extract_service(url, normalized, tweet_id, attempts)
            if doc:
                return doc

        # 3) 公开页面提取（几乎必然拿不到，如实记录）
        doc = await self._fetch_public_page(url, normalized, tweet_id, attempts)
        if doc:
            return doc

        # 4) 手动粘贴
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title="",
            content="",
            metadata={
                "target_kind": "tweet",
                "tweet_id": tweet_id,
                "attempts": attempts,
                "hint": "X/Twitter 需要登录态，匿名抓取不可行；请手动粘贴推文或线程内容",
            },
            fetch_status="manual_required",
        )

    # ---- 能力阶梯实现 ----

    async def _fetch_official(self, url: str, normalized: str, tweet_id: str,
                              attempts: list[str]) -> SourceDocument | None:
        try:
            headers = {"Authorization": f"Bearer {self.config.bearer_token}"}
            api = (
                f"https://api.twitter.com/2/tweets/{tweet_id}"
                "?tweet.fields=created_at,public_metrics,author_id"
                "&expansions=author_id,attachments.media_keys"
                "&media.fields=url,type"
            )
            async with SafeHttpClient(timeout_seconds=10) as client:
                response = await client.get(api, headers=headers)
            if response.status_code >= 400:
                attempts.append(f"official_api: HTTP {response.status_code}")
                return None
            data = json.loads(response.content)
            return self._document_from_api_payload(url, normalized, tweet_id, data, "official_api")
        except Exception as exc:  # noqa: BLE001
            attempts.append(f"official_api: {exc}")
            return None

    async def _fetch_extract_service(self, url: str, normalized: str, tweet_id: str,
                                     attempts: list[str]) -> SourceDocument | None:
        try:
            service = self.config.extract_base_url.rstrip("/")
            async with SafeHttpClient(timeout_seconds=10) as client:
                response = await client.get(f"{service}/status/{tweet_id}")
            if response.status_code >= 400:
                attempts.append(f"extract_service: HTTP {response.status_code}")
                return None
            data = json.loads(response.content)
            tweet = data.get("tweet") or data
            author = (tweet.get("author") or {}).get("name") or (tweet.get("author") or {}).get("screen_name") or ""
            text = tweet.get("text") or ""
            images = [
                SourceImage(url=m.get("url"), source_path=normalized, alt=m.get("alt_text") or "")
                for m in (tweet.get("media") or {}).get("photos") or []
                if m.get("url")
            ]
            quoted = tweet.get("quote")
            if quoted:
                text += f"\n\n> 引用 @{(quoted.get('author') or {}).get('screen_name', '')}: {quoted.get('text', '')}"
            content = f"@{(tweet.get('author') or {}).get('screen_name', '')}（{tweet.get('created_at', '')}）：\n\n{text}"
            return SourceDocument(
                source_type=self.source_type,
                original_url=url,
                normalized_url=normalized,
                title=(text[:60] or f"Tweet {tweet_id}"),
                author=author,
                description=f"推文 {tweet_id}",
                content=content,
                markdown_content=content,
                images=images[:8],
                metadata={
                    "target_kind": "tweet",
                    "tweet_id": tweet_id,
                    "method": "extract_service",
                    "created_at": tweet.get("created_at", ""),
                    "screen_name": (tweet.get("author") or {}).get("screen_name", ""),
                },
                fetch_status="fetched",
            )
        except Exception as exc:  # noqa: BLE001
            attempts.append(f"extract_service: {exc}")
            return None

    async def _fetch_public_page(self, url: str, normalized: str, tweet_id: str | None,
                                 attempts: list[str]) -> SourceDocument | None:
        try:
            async with SafeHttpClient(timeout_seconds=8) as client:
                response = await client.get(normalized)
            attempts.append(f"public_page: HTTP {response.status_code}（x.com 需 JS 渲染，匿名不可行）")
        except Exception as exc:  # noqa: BLE001
            attempts.append(f"public_page: {exc}")
        return None

    # ---- 辅助 ----

    def _document_from_api_payload(self, url: str, normalized: str, tweet_id: str,
                                   data: dict, method: str) -> SourceDocument | None:
        payload = data.get("data")
        if not payload:
            return None
        # /2/tweets/{id} 返回单个对象；批量端点返回数组——两种形状都兼容
        tweets = payload if isinstance(payload, list) else [payload]
        tweet = tweets[0]
        users = {u.get("id"): u for u in (data.get("includes") or {}).get("users") or []}
        author_user = users.get(tweet.get("author_id")) or {}
        media_map = {m.get("media_key"): m for m in (data.get("includes") or {}).get("media") or []}
        images = [
            SourceImage(url=m.get("url") or "", source_path=normalized)
            for m in [media_map.get(k) for k in (tweet.get("attachments") or {}).get("media_keys") or []]
            if m and m.get("type") == "photo" and m.get("url")
        ]
        text = tweet.get("text", "")
        author = author_user.get("name") or author_user.get("username") or ""
        content = f"@{author_user.get('username', '')}（{tweet.get('created_at', '')}）：\n\n{text}"
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=text[:60] or f"Tweet {tweet_id}",
            author=author,
            description=f"推文 {tweet_id}",
            content=content,
            markdown_content=content,
            images=images[:8],
            metadata={
                "target_kind": "tweet",
                "tweet_id": tweet_id,
                "method": method,
                "created_at": tweet.get("created_at", ""),
                "screen_name": author_user.get("username", ""),
                "public_metrics": tweet.get("public_metrics"),
            },
            fetch_status="fetched",
        )

    def _manual_document(self, url: str, normalized: str, tweet_id: str | None,
                         manual_text: str) -> SourceDocument:
        first_line = next((line.strip() for line in manual_text.split("\n") if line.strip()), "")
        images = extract_public_images(manual_text, normalized)
        return SourceDocument(
            source_type=self.source_type,
            original_url=url,
            normalized_url=normalized,
            title=first_line[:60] or "手动粘贴推文",
            content=manual_text,
            markdown_content=manual_text,
            images=images[:8],
            code_blocks=[CodeBlock(code=manual_text[:4000])] if "```" in manual_text else [],
            metadata={
                "target_kind": "tweet",
                "tweet_id": tweet_id,
                "method": "manual",
                "hint": "线程请按时间顺序整段粘贴",
            },
            fetch_status="fetched",
        )

    async def _progress(self, message: str) -> None:
        hook = getattr(self, "_progress_hook", None)
        if hook is not None:
            await hook(message)


def extract_public_images(text: str, base_url: str) -> list[SourceImage]:
    """手动粘贴文本中的图片链接（markdown/裸 URL）。"""
    from urllib.parse import urljoin

    result: list[SourceImage] = []
    seen: set[str] = set()
    candidates = [m.group(2) for m in _MARKDOWN_IMG_RE.finditer(text or "")]
    candidates += re.findall(r"https?://\S+\.(?:png|jpe?g|gif|webp)(?=\s|$)", text or "", re.IGNORECASE)
    for src in candidates:
        full = urljoin(base_url, src.strip())
        if full.lower().startswith(("http://", "https://")) and full not in seen:
            seen.add(full)
            result.append(SourceImage(url=full, source_path="manual"))
    return result


_MARKDOWN_IMG_RE = re.compile(r"!\[\s*([^\]]*)\s*\]\(\s*([^)\s]+)\s*\)")
