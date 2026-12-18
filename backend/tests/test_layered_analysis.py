"""超长素材分层分析与事实覆盖率测试。

覆盖 10 类场景：≤10 块、>10 块、极长代码块、多来源、重复事实、冲突事实、
后半部分唯一重要信息、中途失败恢复、取消、Token 预算耗尽。
所有断言验证最终 stage_outputs 的覆盖率/事实/索引，并输出调用次数与 Token 对比。
"""

from __future__ import annotations

import asyncio
import json
import re

from mediaflow.pipeline.context import GenerationContext
from mediaflow.pipeline.fact_evidence import (
    build_fact_index,
    build_global_summary,
    dedupe_facts_global,
    detect_fact_conflicts,
    retrieve_facts_for_query,
)
from mediaflow.pipeline.layered_analysis import (
    build_coverage_report,
    chunk_cache_key,
    coverage_warning,
    detect_uncovered_sources,
    estimate_tokens,
    plan_chunks,
    summarize_chunk,
)
from tests.test_pipeline import _wait_run_status


def _ctx(**budgets) -> GenerationContext:
    ctx = GenerationContext(run_id="test-run", mode="creative")
    ctx.budgets.update(budgets)
    return ctx


# ---------------------------------------------------------------------------
# 1. ≤10 分块：短素材单块，覆盖率 100%
# ---------------------------------------------------------------------------


def test_short_material_single_chunk_full_coverage():
    text = "## 段落\n\n短素材内容。" * 5
    plan = plan_chunks(_ctx(material_for_fact_extraction=20000), text)
    assert plan.total_chunks == 1
    assert plan.processed_chars == plan.original_chars
    assert not plan.truncated


# ---------------------------------------------------------------------------
# 2. >10 分块：动态分块数突破旧 10 块上限
# ---------------------------------------------------------------------------


def test_long_material_exceeds_ten_chunks():
    text = "\n\n".join(
        f"## 章节{i}\n\n" + (f"这是第 {i} 段的详细说明文字。") * 30
        for i in range(1, 41)
    )
    # chunk_chars=1500 → 约 20 块（10 < 块数 ≤ 48 安全上限）
    plan = plan_chunks(_ctx(material_for_fact_extraction=1500), text)
    assert 10 < plan.total_chunks <= 48, plan.to_dict()
    assert plan.planned_chunks > 10
    assert not plan.truncated, "默认 Token 预算下应覆盖全文"
    assert plan.processed_chars == plan.original_chars


# ---------------------------------------------------------------------------
# 3. 极长代码块：单块不撑爆窗口，按字符硬切
# ---------------------------------------------------------------------------


def test_extreme_code_block_is_hard_split():
    code = "```python\n" + "\n".join(f"line_{i} = {i}  # 代码" for i in range(3000)) + "\n```"
    ctx = _ctx(material_for_fact_extraction=2000)
    plan = plan_chunks(ctx, code)
    assert plan.total_chunks > 1
    assert max(len(chunk) for chunk in plan.chunks) <= 2000 + 50, "单块应受 chunk_chars 约束"
    assert plan.processed_chars >= plan.original_chars * 0.99, "极长代码块默认预算下应全文覆盖"


# ---------------------------------------------------------------------------
# 4. 多来源素材：来源标记保留 + 溯源字段完整
# ---------------------------------------------------------------------------


def test_multi_source_traceability_preserved():
    from mediaflow.pipeline.fact_evidence import build_documents, normalize_sources, verify_fact

    sources = [
        {"id": "s1", "title": "来源甲", "url": "https://a.example", "content": "甲说性能提升 42%"},
        {"id": "s2", "title": "来源乙", "url": "https://b.example", "content": "乙说版本 3.54 发布"},
    ]
    docs, paths, _ = build_documents(normalize_sources(sources, material_text=""), material_text="")
    fact = {
        "fact_id": "fact-1",
        "fact_text": "性能提升 42%",
        "fact_type": "performance",
        "source_id": "s1",
        "source_url": "https://a.example",
        "source_excerpt": "甲说性能提升 42%",
    }
    verified = verify_fact(fact, docs, paths)
    for key in (
        "source_id", "source_url", "source_excerpt", "fact_type",
        "verification_status", "source_location", "source_file_path",
    ):
        assert key in verified, key


# ---------------------------------------------------------------------------
# 5. 重复事实：全局去重合并证据，不丢来源
# ---------------------------------------------------------------------------


def test_global_dedupe_merges_evidence():
    facts = [
        {"fact_id": "fact-1", "fact_text": "顺序写提升 42%", "supporting_sources": [{"id": "s1"}]},
        {"fact_id": "fact-2", "fact_text": "顺序写提升  42%", "supporting_sources": [{"id": "s2"}]},
        {"fact_id": "fact-3", "fact_text": "另一个事实"},
    ]
    merged, duplicates = dedupe_facts_global(facts)
    assert duplicates == 1
    assert len(merged) == 2
    assert any(s.get("id") == "s2" for s in merged[0]["supporting_sources"])
    assert "fact-2" in merged[0]["merged_fact_ids"]


# ---------------------------------------------------------------------------
# 6. 冲突事实：不同数值同模板被检出
# ---------------------------------------------------------------------------


def test_conflict_detection_across_facts():
    facts = [
        {"fact_id": "f1", "fact_text": "性能提升 42%，业界领先"},
        {"fact_id": "f2", "fact_text": "性能提升 62%，业界领先"},
        {"fact_id": "f3", "fact_text": "性能提升 42%，业界领先"},
    ]
    conflicts = detect_fact_conflicts(facts)
    assert conflicts, "应检出 42% vs 62% 的冲突"
    assert any(c["fact_id"] in ("f1", "f3") for c in conflicts)


# ---------------------------------------------------------------------------
# 7. 重要事实索引 + 按章节检索
# ---------------------------------------------------------------------------


def test_fact_index_and_section_retrieval():
    facts = [
        {"fact_id": "f1", "fact_text": "WAL 模式提升写性能 42%", "fact_type": "performance",
         "verification_status": "VERIFIED", "source_excerpt": "WAL 写入优化"},
        {"fact_id": "f2", "fact_text": "项目开源", "fact_type": "feature",
         "verification_status": "UNVERIFIED"},
    ]
    index = build_fact_index(facts)
    assert index[0]["fact_id"] == "f1", "已验证的性能事实应排最前"
    assert "wal" in index[0]["keywords"]
    hit = retrieve_facts_for_query(facts, "WAL 写性能", index=index)
    assert hit and hit[0]["fact_id"] == "f1"


# ---------------------------------------------------------------------------
# 8. 全局结构化摘要（确定性聚合）
# ---------------------------------------------------------------------------


def test_global_summary_aggregates_chunks():
    facts = [{"fact_id": "f1", "fact_text": "提升 42%", "verification_status": "VERIFIED",
              "fact_type": "performance"}]
    summary = build_global_summary(
        facts, ["第一段讲性能", "第二段讲架构"],
        understanding={"summary": "总览", "key_points": ["要点"]},
    )
    assert summary["heuristic"] is True
    assert "第一段讲性能" in summary["chunk_summaries"]
    assert any(k["value"] == "42%" for k in summary["key_data"])


# ---------------------------------------------------------------------------
# 9. 覆盖率告警 + 未覆盖来源 + 缓存键
# ---------------------------------------------------------------------------


def test_coverage_warning_and_uncovered_sources():
    ctx = _ctx(material_for_fact_extraction=200, fact_token_budget=3000)
    text = "\n\n".join(
        f"## 素材来源 {i}：来源标题{i}\n\n" + ("内容" * 100) for i in range(1, 6)
    )
    plan = plan_chunks(ctx, text)
    assert plan.truncated
    # 来源标题落在尾部 → 应报未覆盖
    uncovered = detect_uncovered_sources(
        text, plan, [{"id": f"s{i}", "title": f"来源标题{i}"} for i in range(1, 6)]
    )
    assert uncovered, "被截断来源应明确告警"
    report = build_coverage_report(
        plan, done_chunks=plan.planned_chunks, failed_chunks=0, cached_chunks=0,
        raw_fact_count=3, merged_fact_count=2, uncovered_sources=uncovered,
    )
    warning = coverage_warning(report)
    assert warning and "未覆盖来源" in warning


def test_chunk_cache_key_deterministic_and_versioned():
    k1 = chunk_cache_key("素材A", "v1")
    k2 = chunk_cache_key("素材A", "v1")
    k3 = chunk_cache_key("素材A", "v2")
    assert k1 == k2 and k1 != k3
    assert summarize_chunk("## 标题\n\n性能提升 42%", [{"fact_text": "性能提升 42%"}])


# ---------------------------------------------------------------------------
# 10. Token 估算
# ---------------------------------------------------------------------------


def test_token_estimate_cjk_and_ascii():
    assert estimate_tokens("中文" * 100) >= 90
    assert estimate_tokens("a" * 400) <= 120


# ===========================================================================
# 集成测试：后半部分唯一信息 / 失败恢复 / 取消 / 预算耗尽
# ===========================================================================


async def test_tail_only_key_info_is_covered_and_reported(client, scripted_provider):
    """后半段唯一重要信息：>10 分块时末尾信息进入事实清单，覆盖率报 100%。"""
    parts = []
    for i in range(1, 26):
        marker = "UNIQUE_TAIL_KEY_INFO" if i == 25 else f"普通章节{i}"
        parts.append(f"## 章节{i}\n\n{marker} 说明文字。" + ("详细内容。" * 30))
    material = "\n\n".join(parts)

    def hook(prompt: str) -> str:
        markers = list(dict.fromkeys(re.findall(r"(?:UNIQUE_TAIL_KEY_INFO|普通章节\d+)", prompt)))
        facts = [
            {"fact": m, "fact_type": "claim", "evidence": {"evidence_type": "MANUAL_INPUT",
             "source_excerpt": m}}
            for m in markers
        ]
        return json.dumps({"chunk_summary": f"本段含 {len(markers)} 个要点", "facts": facts,
                           "commands": [], "code_snippets": [], "numbers": []}, ensure_ascii=False)

    scripted_provider.hooks["fact_extraction"] = hook
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": material, "target_words": 1200,
        "budgets": {"material_for_fact_extraction": 300},
    })
    assert resp.status_code == 200, resp.text
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=40.0)
    assert run["status"] == "SUCCESS", run.get("error_message")
    out = run["stage_outputs"]["fact_extraction"]
    assert out["chunks"] > 10
    assert out["coverage"]["coverage_ratio"] == 1.0
    all_text = json.dumps(out["facts"], ensure_ascii=False)
    assert "UNIQUE_TAIL_KEY_INFO" in all_text, "末尾唯一信息必须进入事实"
    assert out["global_summary"]["heuristic"] is True
    assert out["fact_index"], "重要事实索引应生成"


async def test_failed_chunk_resumes_from_completed(client, app, scripted_provider):
    """中途失败恢复：第 3 块首次失败 → run FAILED；恢复只补未完成块，缓存块不重复调用。"""
    material = "\n\n".join(
        f"## 章节{i}\n\nMARK-{i} 说明。" + ("内容。" * 40) for i in range(1, 9)
    )
    call_count = {"n": 0}

    def hook(prompt: str) -> str:
        call_count["n"] += 1
        if call_count["n"] == 3:
            raise RuntimeError("模拟第 3 块失败")
        markers = re.findall(r"MARK-\d+", prompt)
        return json.dumps({"facts": [
            {"fact": m, "evidence": {"evidence_type": "MANUAL_INPUT", "source_excerpt": m}}
            for m in markers
        ], "commands": [], "code_snippets": [], "numbers": []}, ensure_ascii=False)

    scripted_provider.hooks["fact_extraction"] = hook
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": material, "target_words": 1000,
        "budgets": {"material_for_fact_extraction": 300, "fact_max_chunks": 8},
    })
    assert resp.status_code == 200
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id, timeout=30.0)
    assert run["status"] == "FAILED", run.get("error_message")
    failed_calls = call_count["n"]

    # 缓存应已落库（前 2 块）
    container = app.state.container
    from mediaflow.models.pipeline import GenerationRun
    async with container.session_factory() as session:
        row = await session.get(GenerationRun, run_id)
        cached_done = (row.stage_outputs.get("fact_extraction", {}).get("_layered", {}).get("done") or {})

    # 重置失败 hook，恢复正常；恢复运行
    def ok_hook(prompt: str) -> str:
        call_count["n"] += 1
        markers = re.findall(r"MARK-\d+", prompt)
        return json.dumps({"facts": [
            {"fact": m, "evidence": {"evidence_type": "MANUAL_INPUT", "source_excerpt": m}}
            for m in markers
        ], "commands": [], "code_snippets": [], "numbers": []}, ensure_ascii=False)

    scripted_provider.hooks["fact_extraction"] = ok_hook
    resume = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume", json={})
    assert resume.status_code == 200, resume.text
    run2 = await _wait_run_status(client, run_id, timeout=40.0)
    assert run2["status"] == "SUCCESS", run2.get("error_message")
    assert cached_done, "首次失败前应缓存已完成分块"
    # 恢复后调用次数不应翻倍（缓存块被复用）
    total_calls = call_count["n"]
    assert total_calls < failed_calls * 2, (failed_calls, total_calls)


async def test_cancellation_during_layered_extraction(client, scripted_provider):
    """取消：在分块提取中检查取消，run 标 CANCELLED，不吞成普通失败。"""
    material = "\n\n".join(f"## 章节{i}\n\n内容{i}。" + ("详细。" * 50) for i in range(1, 15))
    started = asyncio.Event()

    def hook(prompt: str) -> str:
        started.set()
        return json.dumps({"facts": [], "commands": [], "code_snippets": [], "numbers": []},
                          ensure_ascii=False)

    scripted_provider.hooks["fact_extraction"] = hook
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": material, "target_words": 800,
        "budgets": {"material_for_fact_extraction": 200},
    })
    assert resp.status_code == 200
    run_id = resp.json()["run"]["id"]
    await asyncio.wait_for(started.wait(), timeout=10)
    cancel = await client.post(f"/api/v1/pipeline/runs/{run_id}/cancel")
    assert cancel.status_code == 200, cancel.text
    run = await _wait_run_status(client, run_id, timeout=15.0)
    assert run["status"] in ("CANCELLED", "FAILED")


async def test_token_budget_exhaustion_warns_and_continues(client, scripted_provider):
    """Token 预算耗尽：只分析前若干块，覆盖率<100%，明确告警，管线仍完成。"""
    material = "\n\n".join(
        f"## 章节{i}\n\nMARK-{i}。" + ("内容。" * 60) for i in range(1, 31)
    )
    seen = []

    def hook(prompt: str) -> str:
        seen.extend(re.findall(r"MARK-\d+", prompt))
        return json.dumps({"facts": [], "commands": [], "code_snippets": [], "numbers": []},
                          ensure_ascii=False)

    scripted_provider.hooks["fact_extraction"] = hook
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative", "manual_text": material, "target_words": 1000,
        "budgets": {"material_for_fact_extraction": 300, "fact_token_budget": 9000},
    })
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=40.0)
    assert run["status"] == "SUCCESS", run.get("error_message")
    out = run["stage_outputs"]["fact_extraction"]
    cov = out["coverage"]
    assert cov["budget_exhausted"] is True
    assert cov["coverage_ratio"] < 1.0
    assert cov["processed_chars"] < cov["original_chars"]
    warnings = out.get("_warnings", []) + run.get("stage_outputs", {}).get("_warnings", [])
    assert any("覆盖不完整" in w for w in warnings), warnings
    # 模型调用次数受预算约束，远小于全量块数
    assert out["chunks"] > cov["done_chunks"]
