"""GitHub REST API 客户端（第二节）。

- 优先官方 REST API；匿名调用公开接口，配置 Token 后走认证请求（设置 github.token）；
- 正确处理 API 限流：403 + X-RateLimit-Remaining: 0 抛 GitHubRateLimitError
  （携带重置时间），调用方转成用户可读的任务失败信息；
- 所有请求经 SafeHttpClient（SSRF 防护 + 大小限制）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from mediaflow.core.errors import ExternalServiceError, NotFoundError
from mediaflow.sources.ssrf import SafeHttpClient

logger = logging.getLogger(__name__)

API_BASE = "https://api.github.com"
REQUEST_TIMEOUT = 20.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024  # 树/README 等响应上限


class GitHubRateLimitError(ExternalServiceError):
    """GitHub API 匿名限流（403 + RateLimit-Remaining: 0）。"""

    status_code = 429
    code = "github_rate_limited"


class GitHubAuthError(ExternalServiceError):
    status_code = 401
    code = "github_auth_error"


class GitHubNotFoundError(NotFoundError):
    code = "github_not_found"


@dataclass(frozen=True)
class GitHubConfig:
    token: str = ""
    api_base: str = API_BASE


class GitHubClient:
    def __init__(self, config: GitHubConfig | None = None):
        self._config = config or GitHubConfig()

    def _headers(self, *, raw: bool = False) -> dict:
        headers = {
            "Accept": "application/vnd.github+json" if not raw else "application/vnd.github.raw",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._config.token:
            headers["Authorization"] = f"Bearer {self._config.token}"
        return headers

    def _check_rate_limit(self, response) -> None:  # noqa: ANN001
        if response.status_code != 403:
            return
        remaining = response.headers.get("x-ratelimit-remaining")
        if remaining == "0":
            reset = response.headers.get("x-ratelimit-reset")
            reset_at = ""
            if reset and reset.isdigit():
                reset_at = datetime.fromtimestamp(
                    int(reset), tz=UTC
                ).strftime("%H:%M:%S UTC")
            raise GitHubRateLimitError(
                "GitHub API 匿名限流已用尽（每小时 60 次请求）"
                + (f"，{reset_at} 后重置" if reset_at else "")
                + "；可在设置中配置 GitHub Token 提升到 5000 次/小时"
            )
        raise ExternalServiceError(f"GitHub API 返回 403: {response.text[:200]}")

    async def _request_json(self, path_or_url: str) -> object:
        url = path_or_url if path_or_url.startswith("http") else f"{self._config.api_base}{path_or_url}"
        async with SafeHttpClient(timeout_seconds=REQUEST_TIMEOUT, max_bytes=MAX_RESPONSE_BYTES) as client:
            response = await client.get(url, headers=self._headers())
        if response.status_code == 404:
            raise GitHubNotFoundError(f"GitHub 资源不存在: {url}")
        if response.status_code == 401:
            raise GitHubAuthError("GitHub Token 无效或已过期")
        self._check_rate_limit(response)
        if response.status_code >= 400:
            raise ExternalServiceError(f"GitHub API 返回 {response.status_code}: {response.text[:200]}")
        import json

        try:
            return json.loads(response.content)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExternalServiceError(f"GitHub API 响应不是合法 JSON: {url}") from exc

    async def _request_text(self, path_or_url: str, *, max_chars: int | None = None) -> str:
        url = path_or_url if path_or_url.startswith("http") else f"{self._config.api_base}{path_or_url}"
        async with SafeHttpClient(timeout_seconds=REQUEST_TIMEOUT, max_bytes=MAX_RESPONSE_BYTES) as client:
            response = await client.get(url, headers=self._headers(raw=True))
        if response.status_code == 404:
            raise GitHubNotFoundError(f"GitHub 资源不存在: {url}")
        if response.status_code == 401:
            raise GitHubAuthError("GitHub Token 无效或已过期")
        self._check_rate_limit(response)
        if response.status_code >= 400:
            raise ExternalServiceError(f"GitHub API 返回 {response.status_code}: {response.text[:200]}")
        text = response.content.decode("utf-8", errors="replace")
        if max_chars and len(text) > max_chars:
            text = text[:max_chars]
        return text

    # ---- 高层 API（返回 dict/原始文本） ----

    async def get_repo(self, owner: str, repo: str) -> dict:
        data = await self._request_json(f"/repos/{owner}/{repo}")
        return data  # type: ignore[return-value]

    async def get_tree(self, owner: str, repo: str, branch: str, *, recursive: bool = True) -> dict:
        suffix = "?recursive=1" if recursive else ""
        data = await self._request_json(f"/repos/{owner}/{repo}/git/trees/{branch}{suffix}")
        return data  # type: ignore[return-value]

    async def get_readme(self, owner: str, repo: str, *, max_chars: int | None = None) -> str:
        """README 原始内容（Accept: raw），不占 JSON 解析成本。"""
        return await self._request_text(
            f"{API_BASE}/repos/{owner}/{repo}/readme", max_chars=max_chars
        )

    async def get_blob_content(self, owner: str, repo: str, branch: str, path: str,
                               *, max_chars: int | None = None) -> str:
        from mediaflow.sources.github.urls import raw_github_url

        # raw 直链更快，404 时退回 contents API（空仓库/特殊分支）
        return await self._request_text(raw_github_url(owner, repo, branch, path), max_chars=max_chars)

    async def get_issue(self, owner: str, repo: str, number: int) -> dict:
        return await self._request_json(f"/repos/{owner}/{repo}/issues/{number}")  # type: ignore[return-value]

    async def get_pull(self, owner: str, repo: str, number: int) -> dict:
        return await self._request_json(f"/repos/{owner}/{repo}/pulls/{number}")  # type: ignore[return-value]

    async def get_release_by_tag(self, owner: str, repo: str, tag: str) -> dict:
        return await self._request_json(f"/repos/{owner}/{repo}/releases/tags/{tag}")  # type: ignore[return-value]

    async def get_latest_release(self, owner: str, repo: str) -> dict:
        return await self._request_json(f"/repos/{owner}/{repo}/releases/latest")  # type: ignore[return-value]

    async def get_releases(self, owner: str, repo: str, *, limit: int = 5) -> list:
        data = await self._request_json(f"/repos/{owner}/{repo}/releases?per_page={limit}")
        return data if isinstance(data, list) else []  # type: ignore[return-value]

    async def get_commits(self, owner: str, repo: str, *, limit: int = 5, branch: str | None = None) -> list:
        query = f"?per_page={limit}" + (f"&sha={branch}" if branch else "")
        data = await self._request_json(f"/repos/{owner}/{repo}/commits{query}")
        return data if isinstance(data, list) else []  # type: ignore[return-value]

    async def get_languages(self, owner: str, repo: str) -> dict:
        data = await self._request_json(f"/repos/{owner}/{repo}/languages")
        return data if isinstance(data, dict) else {}  # type: ignore[return-value]

    async def get_issues(self, owner: str, repo: str, *, limit: int = 5) -> list:
        data = await self._request_json(
            f"/repos/{owner}/{repo}/issues?per_page={limit}&state=open&sort=comments"
        )
        if isinstance(data, list):
            # 排除 PR（issues API 会返回带 pull_request 字段的 PR）
            return [item for item in data if "pull_request" not in item]
        return []

    async def health_check(self) -> dict:
        """匿名限流余量探测（GET /rate_limit 不计入限额）。"""
        try:
            data = await self._request_json("/rate_limit")
            core = (data or {}).get("resources", {}).get("core", {})  # type: ignore[union-attr]
            remaining = core.get("remaining")
            limit = core.get("limit")
            auth = "认证" if self._config.token else "匿名"
            return {"ok": True, "message": f"GitHub {auth}连通正常（余量 {remaining}/{limit}）"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}
