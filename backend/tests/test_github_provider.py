"""GitHubProvider 全链路（respx 离线模拟 GitHub API）。"""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from mediaflow.sources.base import TARGET_BLOB, TARGET_ISSUE, TARGET_RELEASE, TARGET_TREE
from mediaflow.sources.github.client import GitHubClient, GitHubRateLimitError
from mediaflow.sources.github.provider import GitHubProvider

REPO_API = "https://api.github.com/repos/o/r"
RAW_BASE = "https://raw.githubusercontent.com/o/r/main"

README = """# Demo Project

一款用于演示的采样工具。

## Features

- 功能一：快速抓取
- 功能二：智能采样
- 功能三：结构化报告

## Architecture

整体架构分为采集层与解析层。

![架构图](docs/architecture.png)
![badge](https://img.shields.io/badge/build-passing)
"""

MAIN_PY = 'def main():\n    print("hello from demo")\n'
PKG = json.dumps({"name": "demo", "dependencies": {"react": "^18"}, "devDependencies": {}})


def _mock_repo_api():
    respx.get(REPO_API).mock(return_value=httpx.Response(200, json={
        "full_name": "o/r", "description": "demo repo", "stargazers_count": 120,
        "forks_count": 7, "language": "Python", "default_branch": "main",
        "topics": ["demo"], "license": {"name": "MIT"}, "homepage": "",
        "created_at": "2026-01-01T00:00:00Z", "pushed_at": "2026-11-01T00:00:00Z",
        "open_issues_count": 2,
    }))
    respx.get(f"{REPO_API}/languages").mock(return_value=httpx.Response(200, json={"Python": 9000, "Shell": 300}))
    respx.get(f"{REPO_API}/git/trees/main?recursive=1").mock(return_value=httpx.Response(200, json={
        "truncated": False,
        "tree": [
            {"type": "blob", "path": "README.md", "size": 500},
            {"type": "blob", "path": "src/main.py", "size": 200},
            {"type": "blob", "path": "src/engine.py", "size": 3000},
            {"type": "blob", "path": "package.json", "size": 100},
            {"type": "blob", "path": "docs/architecture.md", "size": 600},
            {"type": "blob", "path": "node_modules/x.js", "size": 999},
            {"type": "blob", "path": "tests/test_main.py", "size": 100},
        ],
    }))
    respx.get(f"{REPO_API}/readme").mock(return_value=httpx.Response(200, content=README.encode()))
    respx.get(f"{RAW_BASE}/src/main.py").mock(return_value=httpx.Response(200, content=MAIN_PY.encode()))
    respx.get(f"{RAW_BASE}/src/engine.py").mock(return_value=httpx.Response(200, content=MAIN_PY.encode()))
    respx.get(f"{RAW_BASE}/package.json").mock(return_value=httpx.Response(200, content=PKG.encode()))
    respx.get(f"{RAW_BASE}/docs/architecture.md").mock(return_value=httpx.Response(
        200, content="# Architecture\n\n采集层 → 解析层。\n\n![流程图](img/flow.png)".encode()
    ))
    respx.get(f"{RAW_BASE}/docs/img/flow.png").mock(return_value=httpx.Response(200, content=b"png"))
    respx.get(f"{RAW_BASE}/docs/architecture.png").mock(return_value=httpx.Response(200, content=b"png"))
    respx.get(f"{REPO_API}/releases?per_page=3").mock(return_value=httpx.Response(200, json=[
        {"tag_name": "v1.1.0", "published_at": "2026-10-01T00:00:00Z", "body": "release notes"}]))
    respx.get(f"{REPO_API}/commits?per_page=3").mock(return_value=httpx.Response(200, json=[
        {"commit": {"message": "feat: add analyzer"}}]))
    respx.get(f"{REPO_API}/issues?per_page=3&state=open&sort=comments").mock(return_value=httpx.Response(200, json=[
        {"number": 5, "title": "bug in parser", "state": "open"}]))


@respx.mock
async def test_fetch_repo_analysis():
    _mock_repo_api()
    provider = GitHubProvider()
    doc = await provider.fetch("https://github.com/o/r")

    assert doc.source_type == "github"
    assert doc.title == "o/r"
    assert doc.author == "o"
    assert doc.description == "demo repo"
    assert "Demo Project" in doc.content
    assert doc.fetch_status == "fetched"

    # 报告：章节齐全 + 事实可追溯（新素材层分析报告）
    analysis = doc.metadata["analysis"]
    keys = {s["key"] for s in analysis["sections"]}
    assert {
        "project_overview",
        "sampling_coverage",
        "repository_structure",
        "core_modules",
        "key_symbols",
        "call_relationships",
        "tests_and_config",
        "official_claims_preview",
        "limitations",
        "references",
    } <= keys
    overview = next(s for s in analysis["sections"] if s["key"] == "project_overview")
    assert "Stars 120" in overview["content"]
    assert overview["evidence"][0]["kind"] == "api"
    assert analysis["project_type"] == "node_project"

    # 采样：node_modules 被过滤；预算/保留/截断策略逐文件显式记录
    sampled = analysis["sampling"]["files"]
    paths = [f["path"] for f in sampled]
    assert "src/engine.py" in paths
    assert not any("node_modules" in p for p in paths)
    assert any(f["category"] == "dependency" for f in sampled)  # package.json
    usable = [f for f in sampled if f["status"] in ("sampled", "truncated") and f["content"]]
    assert usable and all(f["allocated_budget"] > 0 for f in usable)
    assert all("truncation_strategy" in f and "kept_chars" in f for f in sampled)
    summary = analysis["sampling"]["summary"]
    assert summary["sampled_source_files"] >= 1
    assert summary["budget"]["max_total_chars"] == 150000
    assert summary["modules"]

    # 图片：架构图保留（相对路径已转 raw），徽章被过滤
    img_urls = [i["url"] for i in analysis["extracted_images"]]
    assert "https://raw.githubusercontent.com/o/r/main/docs/architecture.png" in img_urls
    assert not any("shields.io" in u for u in img_urls)

    # 依赖清单内容进入采样素材（react 证据可追溯）
    package = next(f for f in sampled if f["path"] == "package.json")
    assert "react" in package["content"]

    # README 语义清洗：HTML/图片/徽章不产生 claim，官方声明全部 unverified
    extraction = analysis["readme_extraction"]
    assert extraction["claim_count"] >= 1
    claim_texts = [c["text"] for c in extraction["claims"]]
    assert any("演示" in text or "采样" in text for text in claim_texts)
    assert not any("shields.io" in text or "badge" in text.lower() for text in claim_texts)


@respx.mock
async def test_fetch_subtree():
    _mock_repo_api()
    provider = GitHubProvider()
    doc = await provider.fetch("https://github.com/o/r/tree/main/src")
    assert doc.metadata["target_kind"] == TARGET_TREE
    assert doc.metadata["path"] == "src"
    assert "src/engine.py" in doc.content
    assert doc.fetch_status == "fetched"


@respx.mock
async def test_fetch_blob():
    _mock_repo_api()
    provider = GitHubProvider()
    doc = await provider.fetch("https://github.com/o/r/blob/main/src/main.py")
    assert doc.metadata["target_kind"] == TARGET_BLOB
    assert 'print("hello from demo")' in doc.content
    assert doc.code_blocks and doc.code_blocks[0].language == "py"


@respx.mock
async def test_fetch_issue():
    _mock_repo_api()
    respx.get(f"{REPO_API}/issues/5").mock(return_value=httpx.Response(200, json={
        "title": "bug in parser", "body": "复现步骤：\n1. …\n\n![截图](docs/shot.png)",
        "user": {"login": "alice"}, "state": "open", "labels": [{"name": "bug"}], "comments": 3,
    }))
    provider = GitHubProvider()
    doc = await provider.fetch("https://github.com/o/r/issues/5")
    assert doc.metadata["target_kind"] == TARGET_ISSUE
    assert doc.title == "bug in parser"
    assert doc.author == "alice"
    assert "复现步骤" in doc.content
    # Issue 正文里的相对图片也转 raw
    assert any(i.url.endswith("/main/docs/shot.png") for i in doc.images)


@respx.mock
async def test_fetch_release():
    _mock_repo_api()
    respx.get(f"{REPO_API}/releases/tags/v1.1.0").mock(return_value=httpx.Response(200, json={
        "tag_name": "v1.1.0", "name": "v1.1.0 稳定版", "body": "- 新增采样",
        "published_at": "2026-10-01T00:00:00Z", "assets": [{"name": "demo.zip"}],
    }))
    provider = GitHubProvider()
    doc = await provider.fetch("https://github.com/o/r/releases/tag/v1.1.0")
    assert doc.metadata["target_kind"] == TARGET_RELEASE
    assert doc.title == "v1.1.0 稳定版"
    assert "新增采样" in doc.content


@respx.mock
async def test_fetch_pull():
    _mock_repo_api()
    respx.get(f"{REPO_API}/pulls/9").mock(return_value=httpx.Response(200, json={
        "title": "Add analyzer", "body": "实现智能采样", "state": "open",
        "user": {"login": "bob"}, "changed_files": 3, "additions": 120, "deletions": 4,
        "head": {"ref": "feature/analyzer"}, "base": {"ref": "main"},
    }))
    provider = GitHubProvider()
    doc = await provider.fetch("https://github.com/o/r/pull/9")
    assert doc.metadata["target_kind"] == "pull"
    assert "Add analyzer" in doc.title
    assert "+120/-4" in doc.content


@respx.mock
async def test_rate_limit_surfaces_clear_error():
    respx.get(REPO_API).mock(return_value=httpx.Response(403, headers={
        "x-ratelimit-remaining": "0", "x-ratelimit-reset": "1764000000",
    }, json={"message": "API rate limit exceeded"}))
    client = GitHubClient()
    with pytest.raises(GitHubRateLimitError) as exc_info:
        await client.get_repo("o", "r")
    assert "限流" in str(exc_info.value)
    assert "Token" in str(exc_info.value)


@respx.mock
async def test_404_raises_not_found():
    respx.get(REPO_API).mock(return_value=httpx.Response(404, json={"message": "Not Found"}))
    client = GitHubClient()
    from mediaflow.core.errors import NotFoundError

    with pytest.raises(NotFoundError):
        await client.get_repo("o", "r")


@respx.mock
async def test_token_used_when_configured():
    seen_headers: dict = {}

    def capture(request: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(request.headers))
        return httpx.Response(200, json={"full_name": "o/r", "default_branch": "main"})

    respx.get(REPO_API).mock(side_effect=capture)
    from mediaflow.sources.github.client import GitHubConfig

    client = GitHubClient(config=GitHubConfig(token="gh-token-123"))
    await client.get_repo("o", "r")
    assert seen_headers.get("authorization") == "Bearer gh-token-123"
