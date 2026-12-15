"""URL 工具与 GitHub URL 解析。"""

from __future__ import annotations

import pytest

from mediaflow.sources.base import TARGET_BLOB, TARGET_ISSUE, TARGET_PULL, TARGET_RELEASE, TARGET_REPO, TARGET_TREE
from mediaflow.sources.github.images import is_junk_github_image, is_junk_github_image_by_alt, resolve_github_image_url
from mediaflow.sources.github.urls import GitHubUrlError, parse_github_url, raw_github_url
from mediaflow.sources.urls import detect_source_type, normalize_url, url_hash


def test_normalize_url():
    assert normalize_url("github.com/psf/requests/") == "https://github.com/psf/requests"
    assert normalize_url("https://blog.example.com/post?a=1&utm=x#top") == "https://blog.example.com/post"
    assert normalize_url("  https://x.com/a  ") == "https://x.com/a"


def test_detect_source_type():
    assert detect_source_type("https://github.com/o/r") == "github"
    assert detect_source_type("https://x.com/user/status/123") == "twitter"
    assert detect_source_type("https://twitter.com/user/status/123") == "twitter"
    assert detect_source_type("https://blog.example.com/post") == "blog"
    assert detect_source_type("https://example.com/about") == "web"
    assert detect_source_type("https://example.com/blog/hello-world") == "blog"
    assert detect_source_type("https://example.com/2026/12/hello") == "blog"
    assert detect_source_type("https://medium.com/@user/post-abc") == "blog"


def test_url_hash_stable():
    assert url_hash("https://github.com/o/r") == url_hash("github.com/o/r#readme")
    assert len(url_hash("https://a.com")) == 64


# ---- GitHub URL 解析 ----


def test_parse_repo():
    t = parse_github_url("https://github.com/psf/requests")
    assert (t.owner, t.repo, t.kind) == ("psf", "requests", TARGET_REPO)


def test_parse_tree_without_path():
    t = parse_github_url("https://github.com/psf/requests/tree/main")
    assert t.kind == TARGET_TREE
    assert t.branch == "main"
    assert t.path is None


def test_parse_tree():
    t = parse_github_url("https://github.com/o/r/tree/develop/src/core")
    assert (t.kind, t.branch, t.path) == (TARGET_TREE, "develop", "src/core")


def test_parse_blob():
    t = parse_github_url("https://github.com/o/r/blob/main/README.md")
    assert (t.kind, t.branch, t.path) == (TARGET_BLOB, "main", "README.md")


def test_parse_issue():
    t = parse_github_url("https://github.com/o/r/issues/123")
    assert (t.kind, t.number) == (TARGET_ISSUE, 123)


def test_parse_release():
    t = parse_github_url("https://github.com/o/r/releases/tag/v1.2.3")
    assert (t.kind, t.tag) == (TARGET_RELEASE, "v1.2.3")


def test_parse_pull():
    t = parse_github_url("https://github.com/o/r/pull/45/files")
    assert (t.kind, t.number) == (TARGET_PULL, 45)


def test_parse_rejects_non_github():
    with pytest.raises(GitHubUrlError):
        parse_github_url("https://gitlab.com/o/r")


def test_parse_rejects_incomplete():
    with pytest.raises(GitHubUrlError):
        parse_github_url("https://github.com/owner-only")


def test_parse_repo_dot_git():
    t = parse_github_url("https://github.com/o/r.git")
    assert t.repo == "r"


def test_raw_url():
    assert raw_github_url("o", "r", "main", "docs/img.png") == "https://raw.githubusercontent.com/o/r/main/docs/img.png"


# ---- GitHub 图片过滤与解析 ----


def test_resolve_relative_to_raw():
    url = resolve_github_image_url(
        "docs/architecture.png", owner="o", repo="r", branch="main", source_file="README.md"
    )
    assert url == "https://raw.githubusercontent.com/o/r/main/docs/architecture.png"


def test_resolve_relative_to_source_dir():
    url = resolve_github_image_url(
        "img/flow.png", owner="o", repo="r", branch="main", source_file="docs/guide.md"
    )
    assert url == "https://raw.githubusercontent.com/o/r/main/docs/img/flow.png"


def test_resolve_blob_to_raw():
    url = resolve_github_image_url(
        "https://github.com/o/r/blob/main/a.png", owner="o", repo="r", branch="main"
    )
    assert url == "https://raw.githubusercontent.com/o/r/main/a.png"


def test_resolve_rejects_data_uri():
    assert resolve_github_image_url("data:image/png;base64,xxx", owner="o", repo="r", branch="main") is None


def test_junk_filters():
    assert is_junk_github_image("https://img.shields.io/badge/x-y")
    assert is_junk_github_image("https://avatars.githubusercontent.com/u/1")
    assert is_junk_github_image("https://raw.githubusercontent.com/o/r/main/logo.png")
    assert not is_junk_github_image("https://raw.githubusercontent.com/o/r/main/docs/architecture.png")
    assert is_junk_github_image_by_alt("build badge")
    assert not is_junk_github_image_by_alt("system architecture")
