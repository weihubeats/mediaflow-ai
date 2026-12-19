"""事实核查与来源证据链测试（Prompt 01）。

覆盖：数值语义错误、引用文件错误、同一事实多来源、来源冲突、
来源文件缺行号/内容已变化、无证据性能数据、章节与事实映射、断点续跑保留证据链、
人工确认/标记推测/重新核查 API。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from sqlalchemy import select

from mediaflow.pipeline.fact_evidence import (
    build_fact_references,
    check_fact_coverage,
    format_reference_line,
    verify_facts,
)
from mediaflow.sources.github.analysis import RepositoryAnalysisBuilder
from tests.test_pipeline import _wait_run_status

MATERIAL = "这是一款性能优化工具。顺序写速度提升 42%，默认开启 WAL 模式，支持 100 个节点。"


def _manual_facts() -> list[dict]:
    return [
        {
            "fact_id": "fact-1",
            "fact_text": "顺序写速度提升 42%",
            "fact_type": "performance",
            "evidence": {
                "evidence_type": "MANUAL_INPUT",
                "source_excerpt": "顺序写速度提升 42%",
                "source_location": "第 1-1 行（段落 1）",
            },
        },
        {
            "fact_id": "fact-2",
            "fact_text": "支持 100 个节点",
            "fact_type": "numeric",
            "evidence": {
                "evidence_type": "MANUAL_INPUT",
                "source_excerpt": "支持 100 个节点",
                "source_location": "第 1-1 行（段落 1）",
            },
        },
    ]


def _outline_with_fact_ids() -> str:
    return json.dumps(
        {
            "sections": [
                {
                    "section_id": "section-1", "title": "性能提升", "purpose": "讲性能",
                    "key_points": ["顺序写速度提升 42%"], "fact_ids": ["fact-1"],
                    "source_references": [], "estimated_length": 400,
                },
                {
                    "section_id": "section-2", "title": "节点规模", "purpose": "讲规模",
                    "key_points": ["支持 100 个节点"], "fact_ids": ["fact-2"],
                    "source_references": [], "estimated_length": 400,
                },
                {
                    "section_id": "section-3", "title": "适用场景", "purpose": "讲场景",
                    "key_points": [], "fact_ids": [],
                    "source_references": [], "estimated_length": 400,
                },
                {
                    "section_id": "section-4", "title": "总结", "purpose": "收束",
                    "key_points": [], "fact_ids": [],
                    "source_references": [], "estimated_length": 400,
                },
            ]
        },
        ensure_ascii=False,
    )


def _clean_deai(prompt: str) -> str:
    tail = prompt.split("文章全文：", 1)[-1]
    return tail.split("\n\n规则：", 1)[0].strip()


def _install_hooks(scripted_provider, *, writing_text: str | None = None) -> None:
    scripted_provider.hooks["fact_extraction"] = lambda prompt: json.dumps(
        {
            "facts": _manual_facts(),
            "commands": [],
            "code_snippets": [],
            "numbers": ["42%", "100"],
        },
        ensure_ascii=False,
    )
    scripted_provider.hooks["outline"] = lambda prompt: _outline_with_fact_ids()
    scripted_provider.hooks["writing"] = (
        lambda prompt: writing_text or "### 章节\n\n顺序写速度提升 42%，支持 100 个节点。"
    )
    scripted_provider.hooks["deai"] = _clean_deai


# ---------------------------------------------------------------------------
# 单元测试：确定性证据核验
# ---------------------------------------------------------------------------


def test_number_present_but_wrong_semantics_not_verified():
    """数字出现在来源中但语义单位/对象不同（100 个节点 vs 100 个用户）不得判为已验证。"""
    sources = [
        {
            "id": "s1", "url": "https://example.com/post", "title": "测试文章",
            "source_type": "blog", "content": "该工具支持 100 个用户并发使用。", "metadata": {},
        }
    ]
    facts = verify_facts(
        [
            {
                "fact_id": "f1",
                "fact_text": "该工具支持 100 个节点",
                "evidence": {
                    "evidence_type": "BLOG",
                    "source_excerpt": "该工具支持 100 个节点",
                    "source_location": "第 1 段",
                },
            }
        ],
        sources,
    )
    assert len(facts) == 1
    assert facts[0]["verification_status"] != "VERIFIED"
    assert facts[0]["confidence"] < 0.75
    assert facts[0]["verification_status"] in ("UNVERIFIED", "PARTIALLY_VERIFIED")


def test_wrong_file_cited_is_corrected_and_flagged():
    """引用了不存在的文件：标为部分验证并修正为实际命中的文件（保留 commit/行号）。"""
    analysis = {
        "project": "o/r",
        "repo_url": "https://github.com/o/r",
        "branch": "main",
        "commit_sha": "abc1234",
        "sampling": {
            "files": [
                {
                    "path": "src/engine.py", "category": "source", "chars": 80,
                    "truncated": False, "evidence_type": "SOURCE_CODE",
                    "excerpt": "ENGINE_CONCURRENCY = 64  # 支持 64 个并发任务",
                    "line_start": 1, "line_end": 1,
                }
            ]
        },
        "sections": [],
        "extracted_images": [],
    }
    source = {
        "id": "s1", "url": "https://github.com/o/r", "title": "o/r",
        "source_type": "github", "content": "", "metadata": {"target_kind": "repo"},
        "analysis": analysis,
    }
    facts = verify_facts(
        [
            {
                "fact_id": "f1",
                "fact_text": "支持 64 个并发任务",
                "evidence": {
                    "evidence_type": "SOURCE_CODE",
                    "source_file_path": "src/not_exist.py",
                    "source_excerpt": "ENGINE_CONCURRENCY = 64  # 支持 64 个并发任务",
                },
            }
        ],
        [source],
    )
    fact = facts[0]
    assert fact["verification_status"] == "PARTIALLY_VERIFIED"
    assert fact["source_file_path"] == "src/engine.py"
    assert "src/not_exist.py" in fact["verification_note"]
    assert fact["commit_sha"] == "abc1234"
    assert fact["source_line_start"] == 1 and fact["source_line_end"] == 1
    assert "blob/abc1234/src/engine.py" in fact["source_url"]


def test_same_fact_multiple_sources_keeps_supporting_sources():
    """同一事实被多个来源支持：主来源之外保留 supporting_sources。"""
    sources = [
        {
            "id": "b1", "url": "https://blog.example.com/p", "title": "博客 A",
            "source_type": "blog", "content": "实测顺序写速度提升 42%，比旧版本更快。", "metadata": {},
        },
        {
            "id": "g1", "url": "https://github.com/o/r", "title": "o/r",
            "source_type": "github", "content": "README 说明：顺序写速度提升 42%。",
            "metadata": {"target_kind": "repo"}, "analysis": None,
        },
    ]
    facts = verify_facts(
        [
            {
                "fact_id": "f1",
                "fact_text": "顺序写速度提升 42%",
                "evidence": {
                    "evidence_type": "BLOG", "source_id": "b1",
                    "source_excerpt": "顺序写速度提升 42%",
                },
            }
        ],
        sources,
    )
    fact = facts[0]
    assert fact["verification_status"] == "VERIFIED"
    assert fact["source_id"] == "b1"
    supporting_titles = {item["source_title"] for item in fact["supporting_sources"]}
    assert "o/r" in supporting_titles
    assert fact["supporting_sources"][0]["source_excerpt"]


def test_conflicting_sources_marked_conflicted():
    """不同来源对同一句式给出不同数值：标记 CONFLICTED 并保留冲突明细。"""
    sources = [
        {
            "id": "a", "url": "https://a.example.com", "title": "来源 A",
            "source_type": "blog", "content": "该方案支持 100 个节点并发。", "metadata": {},
        },
        {
            "id": "b", "url": "https://b.example.com", "title": "来源 B",
            "source_type": "blog", "content": "该方案支持 200 个节点并发。", "metadata": {},
        },
    ]
    facts = verify_facts(
        [
            {
                "fact_id": "f1",
                "fact_text": "该方案支持 100 个节点",
                "evidence": {
                    "evidence_type": "BLOG", "source_id": "a",
                    "source_excerpt": "该方案支持 100 个节点并发。",
                },
            }
        ],
        sources,
    )
    fact = facts[0]
    assert fact["verification_status"] == "CONFLICTED"
    assert fact["confidence"] == 0.55
    assert fact["conflicts"], "应记录冲突来源"
    assert fact["conflicts"][0]["source_title"] == "来源 B"
    assert "200" in fact["conflicts"][0]["value"]


def test_changed_source_file_not_verified_and_line_numbers_kept():
    """来源文件内容已变化：声明摘录无法命中判为未验证；命中时自动补全行号。"""
    analysis = {
        "project": "o/r",
        "repo_url": "https://github.com/o/r",
        "branch": "main",
        "commit_sha": "deadbee",
        "sampling": {
            "files": [
                {
                    "path": "src/main.py", "category": "source", "chars": 40,
                    "truncated": False, "evidence_type": "SOURCE_CODE",
                    "excerpt": "def run():\n    return 42\n",
                    "line_start": 1, "line_end": 2,
                }
            ]
        },
        "sections": [],
        "extracted_images": [],
    }
    source = {
        "id": "s1", "url": "https://github.com/o/r", "title": "o/r",
        "source_type": "github", "content": "", "metadata": {"target_kind": "repo"},
        "analysis": analysis,
    }
    facts = verify_facts(
        [
            {
                "fact_id": "ok",
                "fact_text": "run 返回 42",
                "evidence": {
                    "evidence_type": "SOURCE_CODE", "source_file_path": "src/main.py",
                    "source_excerpt": "return 42",
                },
            },
            {
                "fact_id": "stale",
                "fact_text": "run 返回 99",
                "evidence": {
                    "evidence_type": "SOURCE_CODE", "source_file_path": "src/main.py",
                    "source_excerpt": "return 99",
                },
            },
        ],
        [source],
    )
    by_id = {f["fact_id"]: f for f in facts}
    ok = by_id["ok"]
    assert ok["verification_status"] == "VERIFIED"
    # 模型未给出 line_start/line_end 时由来源文档自动补全
    assert ok["source_line_start"] == 1 and ok["source_line_end"] == 2
    assert ok["commit_sha"] == "deadbee"
    stale = by_id["stale"]
    assert stale["verification_status"] in ("UNVERIFIED", "PARTIALLY_VERIFIED")
    assert stale["confidence"] < 0.75


def test_unsupported_performance_claims_and_uncertainty_wording():
    """AI 输出的无证据性能数据被识别；带不确定性措辞的归入 uncertain_claims。"""
    content = (
        "## 标题\n\n"
        "该工具性能提升 300%，支持 999 并发。\n"
        "据称吞吐量达到 5000 QPS。\n"
    )
    coverage = check_fact_coverage(
        content, [], [], material_text="该工具支持 100 个节点，速度提升 42%。"
    )
    assert len(coverage["unsupported_claims"]) == 1
    assert coverage["unsupported_claims"][0]["line"] == 3
    assert any("300" in num for num in coverage["unsupported_claims"][0]["numbers"])
    assert len(coverage["uncertain_claims"]) == 1
    assert "据称" in coverage["uncertain_claims"][0]["sentence"]


def test_reference_line_includes_file_line_and_blob_url():
    refs = build_fact_references(
        [
            {
                "fact_id": "f1", "fact_text": "支持 64 个并发任务",
                "verification_status": "VERIFIED",
                "source_title": "o/r", "source_url": "https://github.com/o/r/blob/abc1234/src/engine.py",
                "source_file_path": "src/engine.py", "source_line_start": 1, "source_line_end": 2,
                "evidence_type": "SOURCE_CODE", "source_id": "s1",
            }
        ]
    )
    line = format_reference_line(refs[0])
    assert "src/engine.py:1-2" in line
    assert "https://github.com/o/r/blob/abc1234/src/engine.py#L1-L2" in line


def test_github_analysis_contains_commit_path_lines_and_excerpt():
    sampled = [
        SimpleNamespace(
            path="src/engine.py", category="source",
            content="import os\n\nMAX_NODES = 100\n", chars=30, truncated=False,
        )
    ]
    analysis = RepositoryAnalysisBuilder(
        repo_info={
            "full_name": "o/r", "default_branch": "main", "stargazers_count": 1,
            "forks_count": 0, "language": "Python",
        },
        readme_text="# Demo\n\n支持 100 个节点。\n",
        sampled_files=sampled,
        languages={"Python": 100},
        releases=[], commits=[{"sha": "abc1234"}], issues=[],
        doc_files=[], images=[], tree_stats={},
        commit_sha="abc1234",
    ).build()
    assert analysis["commit_sha"] == "abc1234"
    assert analysis["repo_url"] == "https://github.com/o/r"
    assert analysis["branch"] == "main"
    file_entry = next(f for f in analysis["sampling"]["files"] if f["path"] == "src/engine.py")
    assert file_entry["excerpt"].startswith("import os")
    assert file_entry["line_start"] == 1
    assert file_entry["line_end"] >= 1
    assert any(e["path"] == "src/engine.py" for e in analysis["evidence_index"])

    source = {
        "id": "s1", "url": "https://github.com/o/r", "title": "o/r",
        "source_type": "github", "content": "支持 100 个节点。",
        "metadata": {"target_kind": "repo"}, "analysis": analysis,
    }
    facts = verify_facts(
        [
            {
                "fact_id": "f1",
                "fact_text": "MAX_NODES 为 100",
                "evidence": {
                    "evidence_type": "SOURCE_CODE", "source_file_path": "src/engine.py",
                    "source_excerpt": "MAX_NODES = 100",
                },
            }
        ],
        [source],
    )
    fact = facts[0]
    assert fact["verification_status"] == "VERIFIED"
    assert fact["source_file_path"] == "src/engine.py"
    assert fact["source_line_start"] == 1
    assert fact["commit_sha"] == "abc1234"
    assert "blob/abc1234/src/engine.py" in fact["source_url"]


# ---------------------------------------------------------------------------
# 管线集成测试
# ---------------------------------------------------------------------------


async def test_pipeline_fact_evidence_section_mapping_and_manual_review(
    client, scripted_provider
):
    _install_hooks(scripted_provider)
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": MATERIAL,
            "manual_title": "性能优化工具",
            "target_words": 1600,
        },
    )
    assert resp.status_code == 200
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    # 事实证据链：手动素材可定位到行号与原文摘录
    extraction = run["stage_outputs"]["fact_extraction"]
    facts = extraction["facts"]
    assert [f["fact_id"] for f in facts] == ["fact-1", "fact-2"]
    assert all(f["verification_status"] == "VERIFIED" for f in facts)
    assert extraction["verification_summary"]["verified"] == 2
    assert all(f["source_excerpt"] for f in facts)
    assert all(f["source_line_start"] for f in facts)

    # 章节 ↔ 事实映射：写作阶段只注入本章绑定的事实
    writing = run["stage_outputs"]["writing"]["sections"]
    assert writing[0]["fact_ids"] == ["fact-1"]
    assert writing[1]["fact_ids"] == ["fact-2"]
    prompts = scripted_provider.prompts["writing"]
    assert '"fact_text": "顺序写速度提升 42%"' in prompts[0]
    assert '"fact_text": "支持 100 个节点"' not in prompts[0]
    assert '"fact_text": "支持 100 个节点"' in prompts[1]
    assert '"fact_text": "顺序写速度提升 42%"' not in prompts[1]

    # 最终校验：覆盖率 + 自动参考来源（含证据定位）
    final = run["stage_outputs"]["final_validation"]
    assert final["fact_coverage"]["facts_total"] == 2
    assert final["fact_coverage"]["facts_referenced"] == 2
    assert final["fact_coverage"]["coverage_ratio"] == 1.0
    assert final["fact_coverage"]["unsupported_claims"] == []
    assert final["fact_references"]
    article = (await client.get(f"/api/v1/articles/{run['article_id']}")).json()
    assert "## 参考来源" in article["content"]
    assert "性能优化工具" in article["content"]

    # 事实列表 API
    listing = (await client.get(f"/api/v1/pipeline/runs/{run_id}/facts")).json()
    assert len(listing["facts"]) == 2
    assert listing["summary"]["verified"] == 2
    assert listing["coverage"]["coverage_ratio"] == 1.0

    # 人工标记为推测 → 重新核查后仍保留人工标记
    resp = await client.patch(
        f"/api/v1/pipeline/runs/{run_id}/facts/fact-1",
        json={"manual_override": "speculation"},
    )
    assert resp.status_code == 200
    updated = resp.json()["stage_outputs"]["fact_extraction"]["facts"][0]
    assert updated["manual_override"] == "speculation"
    assert updated["verification_status"] == "UNVERIFIED"
    assert updated["confidence"] <= 0.3

    rechecked = (await client.post(f"/api/v1/pipeline/runs/{run_id}/facts/recheck")).json()
    rechecked_fact = rechecked["stage_outputs"]["fact_extraction"]["facts"][0]
    assert rechecked_fact["manual_override"] == "speculation"
    assert rechecked_fact["verification_status"] == "UNVERIFIED"

    # 人工确认属实 → VERIFIED 且置信度提升
    resp = await client.patch(
        f"/api/v1/pipeline/runs/{run_id}/facts/fact-1",
        json={"manual_override": "confirmed"},
    )
    assert resp.status_code == 200
    confirmed = resp.json()["stage_outputs"]["fact_extraction"]["facts"][0]
    assert confirmed["manual_override"] == "confirmed"
    assert confirmed["verification_status"] == "VERIFIED"
    assert confirmed["confidence"] >= 0.8

    # 撤销人工标记 → 恢复确定性核验结果
    resp = await client.patch(
        f"/api/v1/pipeline/runs/{run_id}/facts/fact-1",
        json={"manual_override": ""},
    )
    assert resp.status_code == 200
    reverted = resp.json()["stage_outputs"]["fact_extraction"]["facts"][0]
    assert reverted["manual_override"] == ""
    assert reverted["verification_status"] == "VERIFIED"

    # 不存在的事实 → 404
    missing = await client.patch(
        f"/api/v1/pipeline/runs/{run_id}/facts/fact-999",
        json={"manual_override": "confirmed"},
    )
    assert missing.status_code == 404


async def test_pipeline_resume_keeps_evidence_chain_intact(client, scripted_provider):
    """写作阶段失败后续跑：不重新提取事实，证据链与 fact_evidences 表保持不变。"""
    from mediaflow.models.pipeline import FactEvidence

    _install_hooks(scripted_provider)
    scripted_provider.fail_stages = {"writing"}
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": MATERIAL,
            "manual_title": "性能优化工具",
            "target_words": 1600,
        },
    )
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "FAILED"
    facts_before = run["stage_outputs"]["fact_extraction"]["facts"]
    assert len(facts_before) == 2
    assert all(f["verification_status"] == "VERIFIED" for f in facts_before)

    container = client._transport.app.state.container
    async with container.session_factory() as session:
        rows = (
            await session.execute(select(FactEvidence).where(FactEvidence.run_id == run_id))
        ).scalars().all()
    assert len(rows) == 2
    assert {row.fact_id for row in rows} == {"fact-1", "fact-2"}
    understand_calls = len(scripted_provider.prompts.get("understand", []))

    scripted_provider.fail_stages = set()
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resp.status_code == 200
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    # 断点续跑：understand / fact_extraction 未被重新调用
    assert len(scripted_provider.prompts.get("understand", [])) == understand_calls
    assert len(scripted_provider.prompts.get("fact_extraction", [])) == 1
    # 证据链原样保留
    assert run["stage_outputs"]["fact_extraction"]["facts"] == facts_before
    async with container.session_factory() as session:
        rows = (
            await session.execute(select(FactEvidence).where(FactEvidence.run_id == run_id))
        ).scalars().all()
    assert len(rows) == 2


async def test_pipeline_flags_unsupported_performance_claim(client, scripted_provider):
    """正文写入无来源性能数据：最终校验标记 unsupported_claims 并记录告警（不阻断）。"""
    _install_hooks(
        scripted_provider,
        writing_text="### 章节\n\n顺序写速度提升 42%，性能提升 300%。",
    )
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": MATERIAL,
            "manual_title": "性能优化工具",
            "target_words": 1600,
        },
    )
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    final = run["stage_outputs"]["final_validation"]
    unsupported = final["fact_coverage"]["unsupported_claims"]
    assert unsupported, "应检测到缺少来源的数字断言"
    assert any("300" in num for num in unsupported[0]["numbers"])
    assert any("缺少来源的数字断言" in w for w in final["warnings"])


async def test_uncovered_material_warned_in_final_quality_report(client, scripted_provider):
    """Token 预算导致素材未覆盖时，最终质量报告必须明确提示，绝不静默截断。"""
    material = "\n\n".join(
        f"## 素材来源 {i}：关键来源{i}\n\n" + ("关键技术细节内容。" * 80)
        for i in range(1, 6)
    )
    scripted_provider.hooks["fact_extraction"] = lambda prompt: json.dumps(
        {"facts": [], "commands": [], "code_snippets": [], "numbers": []},
        ensure_ascii=False,
    )
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": material, "target_words": 1000,
        "budgets": {
            "material_for_fact_extraction": 300,
            "fact_token_budget": 3000,
            "fact_prompt_reserved": 200,
            "fact_output_reserved": 200,
        },
    })
    assert resp.status_code == 200, resp.text
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=40.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    coverage = run["stage_outputs"]["fact_extraction"]["coverage"]
    assert coverage["budget_exhausted"] is True
    assert coverage["coverage_ratio"] < 1.0
    assert coverage["unprocessed_chunks"] > 0
    assert coverage["truncation_reasons"], coverage
    assert coverage["budget_consumed_tokens"] <= coverage["token_budget"]

    final = run["stage_outputs"]["final_validation"]
    assert any("覆盖不完整" in warning for warning in final["warnings"]), final["warnings"]
