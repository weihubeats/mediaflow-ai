"""GitHub URL 解析（第二节）：repo / tree / blob / issues / releases / pull 六类。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from mediaflow.sources.base import (
    TARGET_BLOB,
    TARGET_ISSUE,
    TARGET_PULL,
    TARGET_RELEASE,
    TARGET_REPO,
    TARGET_TREE,
)
from mediaflow.sources.urls import normalize_url


class GitHubUrlError(ValueError):
    """不是合法的 GitHub 仓库类链接。"""


@dataclass(frozen=True)
class GitHubTarget:
    owner: str
    repo: str
    kind: str                       # repo / tree / blob / issue / release / pull
    branch: str | None = None       # tree/blob 的分支
    path: str | None = None         # tree/blob 的路径
    number: int | None = None       # issue/pull 编号
    tag: str | None = None          # release 标签

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def repo_api_base(self) -> str:
        return f"https://api.github.com/repos/{self.owner}/{self.repo}"


def parse_github_url(url: str) -> GitHubTarget:
    """解析 GitHub 链接为结构化目标。

    支持（path 后缀 /files、/commits 等修饰段会被忽略）::

        https://github.com/{owner}/{repo}
        https://github.com/{owner}/{repo}/tree/{branch}/{path...}
        https://github.com/{owner}/{repo}/blob/{branch}/{path...}
        https://github.com/{owner}/{repo}/issues/{n}
        https://github.com/{owner}/{repo}/releases/tag/{tag}
        https://github.com/{owner}/{repo}/pull/{n}
    """
    normalized = normalize_url(url)
    parsed = urlparse(normalized)
    host = (parsed.hostname or "").lower()
    if host != "github.com":
        raise GitHubUrlError(f"不是 github.com 链接: {url}")

    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        raise GitHubUrlError(f"缺少 owner/repo: {url}")

    owner, repo = parts[0], re.sub(r"\.git$", "", parts[1])
    if not owner or not repo:
        raise GitHubUrlError(f"owner/repo 为空: {url}")

    kind = TARGET_REPO
    branch = path = None
    number: int | None = None
    tag: str | None = None

    rest = parts[2:]
    if rest:
        head = rest[0]
        if head == "tree" and len(rest) >= 2:
            kind = TARGET_TREE
            branch = rest[1]
            path = "/".join(rest[2:]) or None
        elif head == "blob" and len(rest) >= 2:
            kind = TARGET_BLOB
            branch = rest[1]
            path = "/".join(rest[2:]) or None
        elif head == "issues" and len(rest) >= 2:
            kind = TARGET_ISSUE
            number = _parse_number(rest[1], url)
        elif head == "pull" and len(rest) >= 2:
            kind = TARGET_PULL
            number = _parse_number(rest[1], url)
        elif head == "releases" and len(rest) >= 3 and rest[1] == "tag":
            kind = TARGET_RELEASE
            tag = rest[2]
        elif head == "releases":
            kind = TARGET_RELEASE  # /releases 列表页 → 取最新 release
        elif head in ("tree", "blob"):
            raise GitHubUrlError(f"{head} 链接缺少分支: {url}")
        else:
            # /issues /pulls /releases 列表页等不支持单独分析，按仓库处理并在 warnings 提示
            kind = TARGET_REPO

    return GitHubTarget(
        owner=owner, repo=repo, kind=kind, branch=branch, path=path, number=number, tag=tag
    )


def _parse_number(value: str, url: str) -> int:
    if not value.isdigit():
        raise GitHubUrlError(f"编号非法: {url}")
    return int(value)


def raw_github_url(owner: str, repo: str, branch: str, path: str) -> str:
    """仓库内相对路径 → raw.githubusercontent.com 绝对地址。"""
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path.lstrip('/')}"
