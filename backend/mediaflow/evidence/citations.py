"""证据引用链接构建：保留原始 URL，同时为 GitHub 文件/行号生成可公开访问的定位链接。

原则：
- ``source_url`` 永远保留采集时的原始 URL，不在这里改写；
- 只有原始 URL 本身是合法 http(s) 链接时才生成 ``citation_url``；
- 仅对 GitHub 仓库内的文件拼接 ``blob/{ref}/{path}#Lx-Ly``，不猜测不存在的文档行锚点；
- 非 GitHub 的官方文档或第三方文章保持原始 URL，不凭空生成路径。
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

_HTTP_RE = re.compile(r"^https?://", re.IGNORECASE)
_GITHUB_HOST = "github.com"
_GITHUB_PATH_RE = re.compile(r"^/([^/]+)/([^/]+)(?:/(.*))?$")


def is_http_url(value: str | None) -> bool:
    return bool(_HTTP_RE.match((value or "").strip()))


def _line_suffix(line_range: Any) -> str:
    if not line_range:
        return ""
    start = end = None
    if isinstance(line_range, dict):
        start = line_range.get("start", line_range.get("start_line"))
        end = line_range.get("end", line_range.get("end_line"))
    elif isinstance(line_range, (list, tuple)) and len(line_range) == 2:
        start, end = line_range
    if start is None:
        return ""
    try:
        start_int = int(start)
        end_int = int(end) if end is not None else start_int
    except (TypeError, ValueError):
        return ""
    if start_int < 1:
        return ""
    if end_int < start_int:
        end_int = start_int
    if end_int == start_int:
        return f"#L{start_int}"
    return f"#L{start_int}-L{end_int}"


def github_repo_parts(url: str) -> tuple[str, str, str, str]:
    """解析 GitHub URL，返回 (owner, repo, inferred_ref, existing_path)。"""
    raw = (url or "").strip()
    if not is_http_url(raw):
        return "", "", "", ""
    parsed = urlsplit(raw)
    if (parsed.hostname or "").lower() not in (_GITHUB_HOST, f"www.{_GITHUB_HOST}"):
        return "", "", "", ""
    match = _GITHUB_PATH_RE.match(parsed.path or "")
    if not match:
        return "", "", "", ""
    owner, repo, rest = match.group(1), match.group(2), match.group(3) or ""
    repo = re.sub(r"\.git$", "", repo)
    ref = ""
    existing_path = ""
    parts = [part for part in rest.split("/") if part]
    if len(parts) >= 2 and parts[0] == "blob":
        ref = parts[1]
        existing_path = "/".join(parts[2:])
    elif len(parts) >= 2 and parts[0] == "tree":
        ref = parts[1]
        existing_path = "/".join(parts[2:])
    return owner, repo, ref, existing_path


def github_file_url(
    *,
    source_url: str,
    file_path: str,
    line_range: Any = None,
    commit_sha: str = "",
    branch: str = "",
) -> str:
    owner, repo, inferred_ref, _existing_path = github_repo_parts(source_url)
    if not (owner and repo and file_path):
        return ""
    ref = (commit_sha or branch or inferred_ref or "main").strip()
    path = str(file_path).strip().lstrip("/")
    if not path or not ref:
        return ""
    return f"https://github.com/{owner}/{repo}/blob/{ref}/{path}{_line_suffix(line_range)}"


def build_citation_url(
    *,
    source_url: str,
    source_type: str = "",
    file_path: str = "",
    line_range: Any = None,
    commit_sha: str = "",
    branch: str = "",
    metadata: dict[str, Any] | None = None,
) -> str:
    """在保留原始 URL 的前提下生成可公开引用的定位 URL。

    - GitHub + file_path：生成 ``blob/{commit|branch}/{path}#Lx-Ly``；
    - GitHub 无 file_path：保留仓库/文档 URL，已有 blob 路径时补充行号锚点；
    - 非 GitHub URL：原样返回，不猜测第三方页面锚点。
    """
    raw = (source_url or "").strip()
    if not is_http_url(raw):
        return ""
    meta = metadata or {}
    resolved_branch = branch or str(meta.get("branch") or meta.get("ref") or "")
    owner, repo, _inferred_ref, existing_path = github_repo_parts(raw)
    if not (owner and repo):
        return raw
    if file_path:
        return github_file_url(
            source_url=raw,
            file_path=file_path,
            line_range=line_range,
            commit_sha=commit_sha,
            branch=resolved_branch,
        )
    if existing_path and line_range:
        parsed = urlsplit(raw)
        return urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")
        ) + _line_suffix(line_range)
    return raw


def source_title_from_url(url: str) -> str:
    """从 URL 提取可读来源名；不联网、不补造标题。"""
    raw = (url or "").strip()
    if not is_http_url(raw):
        return ""
    parsed = urlsplit(raw)
    owner, repo, _ref, _path = github_repo_parts(raw)
    if owner and repo:
        return f"{owner}/{repo}"
    host = (parsed.hostname or "").removeprefix("www.")
    path = (parsed.path or "").rstrip("/")
    if path:
        return f"{host}{path}"
    return host or raw
