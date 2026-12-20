"""参考来源生成、BLOCKER/WARNING 校验、URL 转义修复与发布门禁回归测试。"""

from __future__ import annotations

import httpx
import pytest

from mediaflow.pipeline.fact_evidence import (
    build_fact_references,
    format_reference_line,
    link_claims_to_references,
    validate_reference_quality,
)
from mediaflow.publishers.markdown_normalizer import normalize_markdown
from mediaflow.publishers.markdown_validation import (
    analyze_markdown,
    validate_markdown_references,
)


def _github_source(*, commit_sha: str = "abc1234", branch: str = "main", **extra) -> dict:
    files = extra.pop(
        "files",
        [
            {"path": "src/a.py", "content": "line1\nline2\nline3\n", "line_start": 1, "line_end": 3},
            {"path": "src/b.py", "content": "b1\nb2\n", "line_start": 1, "line_end": 2},
        ],
    )
    source = {
        "id": "s1",
        "url": "https://github.com/o/r",
        "title": "o/r",
        "source_type": "github",
        "metadata": {
            "branch": branch,
            "commit_sha": commit_sha,
            "repo_url": "https://github.com/o/r",
            "readme_path": "README.md",
            "readme_line_count": 20,
        },
        "analysis": {
            "repo_url": "https://github.com/o/r",
            "branch": branch,
            "commit_sha": commit_sha,
            "sampling": {"files": files},
            "evidence_index": [],
        },
    }
    source.update(extra)
    return source


def _fact(fact_id: str, **overrides) -> dict:
    data = {
        "fact_id": fact_id,
        "verification_status": "VERIFIED",
        "source_id": "s1",
        "source_title": "o/r",
        "source_url": "https://github.com/o/r",
        "commit_sha": "abc1234",
        "evidence_type": "README",
        "source_file_path": "README.md",
        "source_line_start": 3,
        "source_line_end": 3,
    }
    data.update(overrides)
    return data


def test_github_readme_reference_uses_real_readme_blob_with_commit_sha():
    source = _github_source()
    facts = [_fact("f1", source_file_path=None, source_line_start=3, source_line_end=3)]
    refs = build_fact_references(facts, [source])
    readme = next(ref for ref in refs if ref["file_path"] == "README.md")
    assert readme["url"] == "https://github.com/o/r/blob/abc1234/README.md"
    line = format_reference_line(readme)
    assert "https://github.com/o/r/blob/abc1234/README.md#L3" in line
    assert "README.md:3" in line
    assert "https://github.com/o/r#L" not in line


def test_github_source_reference_uses_real_blob_and_keeps_different_files_positions():
    source = _github_source()
    facts = [
        _fact(
            "f1",
            evidence_type="SOURCE_CODE",
            source_file_path="src/a.py",
            source_line_start=1,
            source_line_end=1,
        ),
        _fact(
            "f2",
            evidence_type="SOURCE_CODE",
            source_file_path="src/a.py",
            source_line_start=3,
            source_line_end=3,
        ),
        _fact(
            "f3",
            evidence_type="SOURCE_CODE",
            source_file_path="src/b.py",
            source_line_start=2,
            source_line_end=2,
        ),
    ]
    refs = build_fact_references(facts, [source])
    file_refs = {ref["file_path"]: ref for ref in refs if ref.get("file_path")}
    assert set(file_refs) == {"src/a.py", "src/b.py"}
    assert file_refs["src/a.py"]["url"] == "https://github.com/o/r/blob/abc1234/src/a.py"
    assert file_refs["src/b.py"]["url"] == "https://github.com/o/r/blob/abc1234/src/b.py"
    # 同文件不同证据位置保留在 line_positions，并在引用行中展示
    positions = file_refs["src/a.py"]["line_positions"]
    assert [(p["line_start"], p["line_end"]) for p in positions] == [(1, 1), (3, 3)]
    assert file_refs["src/a.py"]["fact_ids"] == ["f1", "f2"]
    line = format_reference_line(file_refs["src/a.py"])
    assert "src/a.py:1, 3" in line
    assert "#L1" in line
    report = validate_reference_quality("", [file_refs["src/a.py"], file_refs["src/b.py"]], facts=facts, sources=[source])
    assert report["blockers"] == 0
    assert all(issue["level"] != "BLOCKER" for issue in report["issues"])


def test_ordinary_web_reference_keeps_real_url_without_fake_line_anchor():
    ref = {
        "title": "博客文章",
        "url": "https://blog.example.com/post-1",
        "file_path": "index.html",
        "line_start": 12,
        "line_end": 14,
    }
    line = format_reference_line(ref)
    assert "https://blog.example.com/post-1" in line
    assert "#L12" not in line
    report = validate_reference_quality("", [ref], facts=[{"source_url": "https://blog.example.com/post-1"}], sources=[])
    assert report["blockers"] == 0
    assert "line_anchor_mismatch" not in {issue["code"] for issue in report["issues"]}


def test_missing_commit_sha_uses_branch_blob_and_reports_warning():
    source = _github_source(commit_sha="")
    facts = [_fact("f1", commit_sha="")]
    refs = build_fact_references(facts, [source])
    readme = next(ref for ref in refs if ref["file_path"] == "README.md")
    assert readme["url"] == "https://github.com/o/r/blob/main/README.md"
    assert readme["commit_sha"] == ""
    report = validate_reference_quality("", [readme], facts=facts, sources=[source])
    assert report["ok"] is True
    assert report["blockers"] == 0
    codes = {issue["code"]: issue for issue in report["issues"]}
    assert "missing_commit_sha" in codes
    assert codes["missing_commit_sha"]["level"] == "WARNING"
    assert codes["missing_commit_sha"]["severity"] == "warning"
    assert report["publishable"] is False
    assert report["requires_confirmation"] is True


def test_invalid_line_numbers_are_blockers():
    source = _github_source()
    valid = _fact(
        "f1",
        evidence_type="SOURCE_CODE",
        source_file_path="src/a.py",
        source_line_start=2,
        source_line_end=2,
        commit_sha="abc1234",
    )
    refs = build_fact_references([valid], [source])
    ref = next(ref for ref in refs if ref["file_path"] == "src/a.py")

    for bad_ref, expected_code in (
        ({**ref, "line_start": 0, "line_positions": []}, "invalid_line_number"),
        ({**ref, "line_start": 99, "line_end": 99, "line_positions": [{"line_start": 99, "line_end": 99}]}, "line_out_of_range"),
        ({**ref, "line_start": 3, "line_end": 1, "line_positions": []}, "invalid_line_range"),
        ({**ref, "url": "https://github.com/o/r/blob/abc1234/src/a.py#L0"}, "invalid_line_number"),
    ):
        report = validate_reference_quality("", [bad_ref], facts=[valid], sources=[source])
        codes = {issue["code"]: issue for issue in report["issues"]}
        assert expected_code in codes
        assert codes[expected_code]["level"] == "BLOCKER"
        assert report["ok"] is False
        assert report["blocked"] is True


def test_ai_summary_and_analysis_report_cannot_be_original_sources():
    source = _github_source()
    facts = [
        _fact(
            "f1",
            source_title="AI 生成摘要",
            source_location="AI 摘要 · 项目概览",
            source_url="https://example.com/ai-summary",
        ),
        _fact(
            "f2",
            source_title="o/r",
            source_location="分析报告 · 项目概览",
            source_is_report=True,
        ),
    ]
    refs = build_fact_references(facts, [source])
    assert all("AI 摘要" not in ref["title"] for ref in refs)
    assert all("分析报告" not in ref["title"] for ref in refs)

    bad_refs = [
        {"title": "AI 生成摘要", "url": "https://example.com/ai-summary", "source_type": "ai_summary"},
        {"title": "o/r", "url": "https://github.com/o/r", "location": "分析报告 · 项目概览"},
    ]
    report = validate_reference_quality("", bad_refs, facts=facts, sources=[source])
    pseudo = [issue for issue in report["issues"] if issue["code"] == "pseudo_source"]
    assert pseudo and all(issue["level"] == "BLOCKER" for issue in pseudo)

    md_report = validate_markdown_references(
        "## 参考来源\n\n- [AI 生成摘要](https://example.com/ai-summary)\n"
    )
    assert md_report["blockers"] == 1
    assert md_report["issues"][0]["code"] == "pseudo_source"
    assert md_report["issues"][0]["level"] == "BLOCKER"


def test_markdown_reference_levels_and_publish_gate():
    clean = (
        "## 参考来源\n\n"
        "- [o/r（README.md:3）](https://github.com/o/r/blob/abc1234/README.md#L3)\n"
    )
    clean_report = validate_markdown_references(clean)
    assert clean_report["ok"] is True
    assert clean_report["blockers"] == 0
    assert clean_report["warnings"] == 0
    assert clean_report["publishable"] is True
    assert analyze_markdown(clean)["errors"] == []

    homepage = validate_markdown_references(
        "## 参考来源\n\n- [o/r](https://github.com/o/r)\n"
    )
    assert homepage["ok"] is True
    assert homepage["blockers"] == 0
    assert homepage["warnings"] >= 1
    assert any(issue["code"] == "repo_homepage_reference" and issue["level"] == "WARNING" for issue in homepage["issues"])
    assert homepage["requires_confirmation"] is True
    assert homepage["publishable"] is False

    missing_sha = validate_markdown_references(
        "## 参考来源\n\n- [o/r（README.md:3）](https://github.com/o/r/blob/main/README.md#L3)\n"
    )
    assert missing_sha["blockers"] == 0
    assert any(issue["code"] == "missing_commit_sha" and issue["level"] == "WARNING" for issue in missing_sha["issues"])

    invalid_url = validate_markdown_references(
        "## 参考来源\n\n- [坏来源](ftp://example.com/a)\n"
    )
    assert invalid_url["blockers"] == 1
    assert invalid_url["issues"][0]["level"] == "BLOCKER"
    assert invalid_url["publishable"] is False

    mismatch = validate_markdown_references(
        "## 参考来源\n\n"
        "- [o/r（README.md:3）](https://github.com/o/r/blob/abc1234/src/a.py#L3)\n"
    )
    assert mismatch["blockers"] == 1
    assert mismatch["issues"][0]["code"] == "file_path_url_mismatch"

    invalid_line = validate_markdown_references(
        "## 参考来源\n\n- [o/r（README.md:3）](https://github.com/o/r/blob/abc1234/README.md#L0)\n"
    )
    assert invalid_line["blockers"] >= 1
    assert any(issue["code"] == "invalid_line_number" and issue["level"] == "BLOCKER" for issue in invalid_line["issues"])


def test_https_escaped_url_is_repaired_idempotently_and_code_math_preserved():
    sample = (
        "参考 [文档](https\\://example.com/a) 与 https\\://example.com/b。\n\n"
        "行内代码 `https\\://code.example.com` 与公式 $https\\://math.example.com$ 保留。\n\n"
        "公式 \\( https\\://latex.example.com \\) 保留。\n\n"
        "```\nhttps\\://codeblock.example.com\n```\n"
    )
    result = normalize_markdown(sample)
    text = result.normalized
    assert "[文档](https://example.com/a)" in text
    assert "https://example.com/b" in text
    assert any(change.kind == "url_escape" for change in result.changes)
    assert "`https\\://code.example.com`" in text
    assert "$https\\://math.example.com$" in text
    assert "\\( https\\://latex.example.com \\)" in text
    assert "```\nhttps\\://codeblock.example.com\n```" in text
    second = normalize_markdown(text)
    assert second.normalized == text
    assert second.changed is False


def test_claims_are_linked_to_matching_references():
    source = _github_source()
    facts = [
        _fact(
            "f1",
            evidence_type="SOURCE_CODE",
            source_file_path="src/a.py",
            source_line_start=2,
            source_line_end=2,
        )
    ]
    refs = build_fact_references(facts, [source])
    claims = [
        {
            "claim_id": "claim-1",
            "claim_text": "src/a.py 第 2 行实现了核心逻辑",
            "evidence_ids": ["f1"],
            "source_paths": ["src/a.py"],
        },
        {
            "claim_id": "claim-2",
            "claim_text": "无来源推测",
            "evidence_ids": ["missing"],
            "source_paths": [],
        },
    ]
    links = link_claims_to_references(claims, refs)
    assert links["total_claims"] == 2
    assert links["linked_claims"] == 1
    assert links["links"][0]["linked"] is True
    assert links["links"][0]["matched_by"] == ["fact_id"]
    assert links["links"][1]["linked"] is False
    assert [item["claim_id"] for item in links["unlinked_claims"]] == ["claim-2"]
    assert "claim-1" in refs[0].get("claim_ids", [])
    report = validate_reference_quality("", refs, facts=facts, sources=[source], claims=claims)
    assert report["claim_links"][0]["linked"] is True


@pytest.mark.asyncio
async def test_publish_preview_validates_database_raw_markdown_reference_gate(
    client: httpx.AsyncClient,
):
    blocker_content = (
        "正文内容。\n\n"
        "## 参考来源\n\n"
        "- [坏来源](ftp://example.com/a)\n"
        "- [AI 生成摘要](https://example.com/ai-summary)\n"
    )
    created = await client.post(
        "/api/v1/articles",
        json={"title": "发布门禁 BLOCKER", "content": blocker_content},
    )
    assert created.status_code == 200, created.text
    article_id = created.json()["id"]
    preview_resp = await client.post(
        "/api/v1/publish/preview",
        json={"article_id": article_id, "platform": "wechat"},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()
    assert preview["reference_status"] == "blocked"
    assert preview["reference_blockers"] >= 2
    assert preview["publishable"] is False
    assert any("参考来源" in message for message in preview["errors"])

    warning_content = (
        "正文内容。\n\n"
        "## 参考来源\n\n"
        "- [o/r](https://github.com/o/r)\n"
    )
    created = await client.post(
        "/api/v1/articles",
        json={"title": "发布门禁 WARNING", "content": warning_content},
    )
    assert created.status_code == 200, created.text
    warning_id = created.json()["id"]
    warning_resp = await client.post(
        "/api/v1/publish/preview",
        json={"article_id": warning_id, "platform": "wechat"},
    )
    assert warning_resp.status_code == 200, warning_resp.text
    warning = warning_resp.json()
    assert warning["reference_status"] == "needs_confirmation"
    assert warning["reference_warnings"] >= 1
    assert warning["requires_confirmation"] is True
    assert warning["publishable"] is False
    assert any("参考来源" in message for message in warning["warnings"])

    escaped_content = (
        "参考 [文档](https\\://example.com/a)。\n\n"
        "## 参考来源\n\n"
        "- [文档](https\\://example.com/a)\n"
    )
    created = await client.post(
        "/api/v1/articles",
        json={"title": "URL 转义门禁", "content": escaped_content},
    )
    assert created.status_code == 200, created.text
    escaped_id = created.json()["id"]
    escaped_resp = await client.post(
        "/api/v1/publish/preview",
        json={"article_id": escaped_id, "platform": "wechat"},
    )
    assert escaped_resp.status_code == 200, escaped_resp.text
    escaped = escaped_resp.json()
    assert "https:\\://" not in escaped["markdown"]
    assert "[文档](https://example.com/a)" in escaped["markdown"]
    assert escaped["reference_report"]["blockers"] == 0
    assert escaped["normalization"]["changed"] is True
    assert "https\\://" in escaped["normalization"]["original"]
    # 预览规范化不回写数据库原始正文
    raw = (await client.get(f"/api/v1/articles/{escaped_id}")).json()
    assert raw["content"] == escaped_content


@pytest.mark.asyncio
async def test_publish_api_requires_warning_confirmation(client: httpx.AsyncClient):
    """存在 WARNING 时实际发布必须先确认（未确认被拒绝，不进入平台发布请求）。"""
    content = "正文内容。\n\n## 参考来源\n\n- [o/r](https://github.com/o/r)\n"
    created = await client.post(
        "/api/v1/articles", json={"title": "警告确认", "content": content}
    )
    assert created.status_code == 200, created.text
    article_id = created.json()["id"]
    await client.put(
        "/api/v1/settings/publish",
        json={
            "wechat": {
                "app_id": "wx-app-warning",
                "app_secret": "wx-secret-warning",
                "thumb_media_id": "thumb-1",
            }
        },
    )
    unconfirmed = await client.post(
        "/api/v1/publish/platform/wechat", json={"article_id": article_id}
    )
    assert unconfirmed.status_code == 422
    message = unconfirmed.json()["message"]
    assert "参考来源存在 WARNING" in message
    assert "confirm_warnings" in message
