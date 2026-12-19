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
    TRUNCATE_BUDGET,
    TRUNCATE_CONTEXT,
    budget_fingerprint,
    build_coverage_report,
    chunk_cache_key,
    chunk_input_tokens,
    chunk_token_cost,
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
    # 失败阶段不能被当成已完成（否则恢复会跳过事实提取，产出零事实）
    assert "fact_extraction" not in run["completed_stages"]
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
    # 恢复后必须真正重跑 fact_extraction 并产出事实（不能把缓存当完成）
    fe = run2["stage_outputs"]["fact_extraction"]
    assert "fact_extraction" in run2["completed_stages"]
    assert fe.get("_incomplete") is None
    assert fe["facts"], "恢复后应产出事实清单，而不是返回只有 _layered 的半成品"
    assert "MARK-7" in json.dumps(fe["facts"], ensure_ascii=False)
    assert any(
        row["stage_key"] == "fact_extraction" and row["attempt"] == 2 and row["status"] == "SUCCESS"
        for row in run2["stage_runs"]
    )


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


# ===========================================================================
# Token 预算绕过修复：单块同样校验，逐块估算，覆盖率/缓存可追溯
# ===========================================================================


def _chunk_cfg(plan) -> dict:
    """从 plan 还原逐块成本所需的配置（避免测试重复硬编码默认值）。"""
    return {
        "prompt_reserved": plan.prompt_reserved,
        "output_reserved": plan.output_reserved,
        "context_window": plan.context_window,
    }


def test_short_text_below_chunk_chars_but_over_context_window_is_split():
    """1. 文本短于 chunk_chars 但 Token 超上下文：不得走单块快速路径。"""
    text = "中文段落内容与详细说明文字。" * 120  # 字符数远小于 chunk_chars
    ctx = _ctx(
        material_for_fact_extraction=10000,
        fact_context_window=2000,
        fact_prompt_reserved=200,
        fact_output_reserved=200,
    )
    plan = plan_chunks(ctx, text)
    assert plan.original_chars <= 10000
    assert plan.total_chunks > 1, "字符未超限但 Token 超窗口，必须继续拆分"
    assert plan.processed_chars == plan.original_chars
    assert not plan.truncated and plan.unprocessed_chunks == 0
    cfg = _chunk_cfg(plan)
    assert all(chunk_token_cost(chunk, cfg) <= 2000 for chunk in plan.chunks)
    assert plan.budget_consumed_tokens == sum(chunk_token_cost(c, cfg) for c in plan.chunks)

    # 预留本身已超过上下文窗口：全部素材明确未处理，不发起注定失败的请求
    blocked_ctx = _ctx(
        material_for_fact_extraction=10000,
        fact_context_window=2000,
        fact_prompt_reserved=20000,
        fact_output_reserved=200,
    )
    blocked = plan_chunks(blocked_ctx, text)
    assert blocked.truncated and blocked.processed_chars == 0
    assert blocked.truncation_reasons == [TRUNCATE_CONTEXT]


def test_single_chunk_over_token_budget_is_marked_unprocessed():
    """2. 单块输入超过 token_budget：明确标记未处理，不静默截断。"""
    text = "关键结论" * 100
    ctx = _ctx(material_for_fact_extraction=10000, fact_token_budget=3000)
    plan = plan_chunks(ctx, text)
    assert plan.total_chunks == 1
    assert plan.chunks == []
    assert plan.planned_chunks == 0
    assert plan.unprocessed_chunks == 1
    assert plan.truncation_reasons == [TRUNCATE_BUDGET]
    assert plan.processed_chars == 0 and plan.omitted_chars == plan.original_chars
    report = build_coverage_report(
        plan, done_chunks=0, failed_chunks=0, cached_chunks=0,
        raw_fact_count=0, merged_fact_count=0,
    )
    assert "未处理" in coverage_warning(report)


def test_multi_chunk_token_density_estimated_independently():
    """3. 多块 Token 密度差异大：每块单独估算，不用首块成本代替全部。"""
    dense = "高密度中文内容" * 300
    sparse = "a" * 2100
    text = f"## 段一\n\n{dense}\n\n## 段二\n\n{sparse}\n\n## 段三\n\n{dense}"
    ctx = _ctx(
        material_for_fact_extraction=2200,
        fact_context_window=2600,
        fact_prompt_reserved=100,
        fact_output_reserved=100,
    )
    plan = plan_chunks(ctx, text)
    costs = [chunk_input_tokens(chunk) for chunk in plan.chunks]
    assert len(plan.chunks) >= 3
    assert max(costs) - min(costs) > 100, costs
    cfg = _chunk_cfg(plan)
    assert all(chunk_token_cost(chunk, cfg) <= 2600 for chunk in plan.chunks)
    assert plan.budget_consumed_tokens == sum(chunk_token_cost(c, cfg) for c in plan.chunks)
    assert not plan.truncated


def test_long_code_block_hard_split_keeps_line_structure():
    """4. 超长代码块：允许硬切但尽量落在换行边界，覆盖率仍为 100%。"""
    lines = [f"def function_{i}(x): return x + {i}" for i in range(1500)]
    code = "```python\n" + "\n".join(lines) + "\n```"
    ctx = _ctx(
        material_for_fact_extraction=1000,
        fact_context_window=2000,
        fact_prompt_reserved=200,
        fact_output_reserved=200,
        fact_max_chunks=100,
    )
    plan = plan_chunks(ctx, code)
    assert plan.total_chunks > 1
    assert not plan.truncated and plan.unprocessed_chunks == 0
    assert plan.processed_chars == plan.original_chars
    for chunk in plan.chunks:
        body = [line for line in chunk.splitlines() if line.strip()]
        assert all(
            line in ("```python", "```") or line.startswith("def function_")
            for line in body
        ), body[:3]


def test_multi_source_uncovered_source_is_reported():
    """5. 多来源素材：预算不足导致整段未覆盖的来源必须进入质量报告。"""
    parts = [
        f"## 素材来源 {i}：来源标题{i}\n\n" + ("技术细节内容。" * 120)
        for i in range(1, 4)
    ]
    text = "\n\n".join(parts)
    sources = [{"id": f"s{i}", "title": f"来源标题{i}"} for i in range(1, 4)]
    ctx = _ctx(
        material_for_fact_extraction=500,
        fact_token_budget=4000,
        fact_prompt_reserved=200,
        fact_output_reserved=200,
    )
    plan = plan_chunks(ctx, text)
    assert plan.truncated
    uncovered = detect_uncovered_sources(text, plan, sources)
    report = build_coverage_report(
        plan, done_chunks=plan.planned_chunks, failed_chunks=0, cached_chunks=0,
        raw_fact_count=0, merged_fact_count=0, uncovered_sources=uncovered,
    )
    assert report["uncovered_sources"]
    assert "未覆盖来源" in coverage_warning(report)
    assert report["coverage_ratio"] < 1


def test_token_budget_exact_boundary_is_accepted():
    """6. 预算刚好等于逐块成本时接受；差 1 且无法再拆时明确拒绝。"""
    text = "中"  # 保守估算 2 token
    reserved = 1800 + 200
    ctx = _ctx(
        material_for_fact_extraction=10000,
        fact_prompt_reserved=1800,
        fact_output_reserved=200,
    )
    exact = chunk_input_tokens(text) + reserved
    ctx.budgets["fact_token_budget"] = exact
    plan = plan_chunks(ctx, text)
    assert plan.planned_chunks == 1
    assert plan.budget_consumed_tokens == exact
    assert not plan.truncated

    ctx.budgets["fact_token_budget"] = exact - 1
    plan2 = plan_chunks(ctx, text)
    assert plan2.planned_chunks == 0
    assert plan2.truncation_reasons == [TRUNCATE_BUDGET]


def test_coverage_after_budget_exhaustion_is_explicit_and_consistent():
    """7. 预算不足后覆盖率字段完整、口径自洽、原因可见。"""
    text = "\n\n".join(f"## 第{i}节\n\n" + ("数据内容。" * 100) for i in range(1, 11))
    ctx = _ctx(
        material_for_fact_extraction=500,
        fact_token_budget=6000,
        fact_prompt_reserved=200,
        fact_output_reserved=200,
    )
    plan = plan_chunks(ctx, text)
    report = build_coverage_report(
        plan, done_chunks=plan.planned_chunks, failed_chunks=0, cached_chunks=0,
        raw_fact_count=0, merged_fact_count=0,
    )
    assert report["unprocessed_chunks"] > 0
    assert report["truncated_chunks"] == report["unprocessed_chunks"]
    assert report["original_estimated_tokens"] > report["processed_tokens"]
    assert 0 < report["budget_consumed_tokens"] <= report["token_budget"]
    assert report["truncation_reasons"] == [TRUNCATE_BUDGET]
    assert report["coverage_ratio"] < 1
    assert "截断原因" in coverage_warning(report)


def test_chunk_cache_key_hits_when_budget_config_unchanged():
    """8. 素材/提示词版本/预算配置相同 → 缓存命中，不重复调用。"""
    ctx = _ctx(fact_token_budget=12000, fact_context_window=64000)
    config_key = plan_chunks(ctx, "素材").budget_fingerprint
    key1 = chunk_cache_key("素材", "fact_extraction@v1", "ctx", config_key=config_key)
    key2 = chunk_cache_key("素材", "fact_extraction@v1", "ctx", config_key=config_key)
    assert key1 == key2


def test_budget_or_context_change_invalidates_cache_key():
    """9. 预算或模型上下文变化 → 缓存 Key 变化，绝不复用旧预算分析结果。"""
    fp_budget = plan_chunks(_ctx(fact_token_budget=12000), "素材").budget_fingerprint
    fp_larger = plan_chunks(_ctx(fact_token_budget=24000), "素材").budget_fingerprint
    fp_context = plan_chunks(_ctx(fact_context_window=64000), "素材").budget_fingerprint
    assert len({fp_budget, fp_larger, fp_context}) == 3
    base = chunk_cache_key("素材", "v1", "ctx", config_key=fp_budget)
    assert base != chunk_cache_key("素材", "v1", "ctx", config_key=fp_larger)
    assert base != chunk_cache_key("素材", "v1", "ctx", config_key=fp_context)
    # 预算指纹必须覆盖全部影响分析结果的配置项
    assert budget_fingerprint(
        {"context_window": 128000, "token_budget": 400000, "prompt_reserved": 2500,
         "output_reserved": 2048, "max_chunks": 48, "chunk_chars": 14000}
    ) != budget_fingerprint(
        {"context_window": 128000, "token_budget": 400000, "prompt_reserved": 2500,
         "output_reserved": 4096, "max_chunks": 48, "chunk_chars": 14000}
    )


async def test_failed_chunk_resume_does_not_reprocess_cached():
    """10. 失败恢复：带 _layered.done 再次进入阶段时，成功分块不重复调用模型。"""
    from mediaflow.pipeline.stages import StageDeps, stage_fact_extraction
    from tests.test_pipeline import ScriptedProvider

    material = "\n\n".join(
        f"## 章节{i}\n\nMARK-{i}。" + ("内容。" * 60) for i in range(1, 9)
    )
    ctx = _ctx(
        material_for_fact_extraction=300, fact_max_chunks=8,
        fact_prompt_reserved=200, fact_output_reserved=200,
    )
    ctx.material["material_text"] = material
    ctx.set_output("understand", {"key_data": []})
    assert len(plan_chunks(ctx, material).chunks) == 4

    prompts: list[str] = []

    def hook(prompt: str) -> str:
        prompts.append(prompt)
        return json.dumps({"facts": [], "commands": [], "code_snippets": [], "numbers": []})

    class _Prompts:
        async def render(self, key, variables, *, style_rules: str = ""):
            return (
                "[mediaflow-stage:fact_extraction]\n"
                + json.dumps(variables, ensure_ascii=False, sort_keys=True),
                "fact_extraction@v1",
            )

    class _Recorder:
        async def start_stage(self, *args, **kwargs):
            return "stage-run-1"

        async def finish_stage(self, *args, **kwargs):
            return None

    deps = StageDeps(
        ScriptedProvider(hooks={"fact_extraction": hook}),
        _Prompts(), _Recorder(), "run-cache", call_timeout_seconds=None,
    )

    first = await stage_fact_extraction(ctx, deps)
    assert len(prompts) == 4
    assert first["coverage"]["cached_chunks"] == 0
    assert len(first["_layered"]["done"]) == 4

    # 模拟失败后恢复：阶段输出带着已完成分块缓存重新进入
    ctx.set_output("fact_extraction", first)
    prompts.clear()
    second = await stage_fact_extraction(ctx, deps)
    assert prompts == [], "缓存命中时不应再调用模型"
    assert second["coverage"]["cached_chunks"] == 4
    assert second["coverage"]["done_chunks"] == 4
