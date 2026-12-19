"""文章 Claim 证据链与事实/推断分离测试。

覆盖用户列出的 8 类场景：直接证据、无证据、协议能力推断产品能力、前后冲突、
实测数据错误解释、路线图写成已实现、观点与事实混淆、修订引入新事实。
并验证 Claim 覆盖率/未验证结论/冲突检测结果进入质量报告与管线输出。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from mediaflow.pipeline.claims import (
    build_claim_report,
    detect_risky_deai_introductions,
    recheck_revision_claims,
    verify_claim,
)
from mediaflow.sources.github.analysis import RepositoryAnalysisBuilder
from tests.test_fact_evidence import _install_hooks, _wait_run_status


def _fact(**overrides: object) -> dict:
    fact = {
        "fact_id": "fact-1",
        "fact_text": "支持 100 个节点",
        "fact_type": "numeric",
        "verification_status": "VERIFIED",
        "evidence_type": "SOURCE_CODE",
        "source_excerpt": "MAX_NODES = 100",
        "source_file_path": "src/engine.py",
        "source_line_start": 12,
        "source_line_end": 12,
        "source_id": "s1",
        "commit_sha": "abc1234",
    }
    fact.update(overrides)
    return fact


def _claim(**overrides: object) -> dict:
    claim = {
        "claim_id": "claim-1",
        "claim_text": "该项目支持 100 个节点",
        "claim_type": "DIRECT_FACT",
        "evidence_ids": ["fact-1"],
    }
    claim.update(overrides)
    return claim


# 1. 事实有直接证据
def test_direct_fact_with_locatable_evidence_is_verified():
    report = build_claim_report(
        "该项目支持 100 个节点。",
        [_claim()],
        [_fact()],
    )
    claim = report["claims"][0]
    assert claim["claim_type"] == "DIRECT_FACT"
    assert claim["verification_status"] == "VERIFIED"
    assert claim["confidence"] >= 0.8
    assert claim["source_paths"] == ["src/engine.py"]
    assert report["evidence_coverage_ratio"] == 1.0
    assert report["unverified_claims"] == []
    assert report["conflicts"] == []


def test_keyword_match_is_not_enough_for_stronger_conclusion():
    """证据只写「支持手机端连接」，不能证明「完整开发/流畅查看日志」。"""
    fact = _fact(
        fact_text="支持手机端连接",
        fact_type="feature",
        source_excerpt="支持手机端连接",
        source_file_path="README.md",
        evidence_type="README",
        source_line_start=3,
        source_line_end=3,
    )
    claim = _claim(
        claim_text="该项目已经完整支持手机端开发，能够流畅查看日志",
        evidence_ids=["fact-1"],
    )
    verified = verify_claim(claim, [fact])
    assert verified["verification_status"] != "VERIFIED"
    assert any("范围超出证据" in gap for gap in verified["evidence_gaps"])
    report = build_claim_report(
        claim["claim_text"], [claim], [_fact(**{"source_excerpt": "支持手机端连接"})]
    )
    assert report["unverified_claims"], "范围越界的结论不得算作已验证重要结论"


# 2. 事实没有证据
def test_direct_fact_without_evidence_is_unverified_and_reported():
    content = "该项目支持 100 个节点。"
    claim = _claim(evidence_ids=[], excerpt=content.strip())
    report = build_claim_report(content, [claim], [])
    verified = report["claims"][0]
    assert verified["claim_type"] == "UNKNOWN"
    assert verified["verification_status"] == "UNVERIFIED"
    assert verified["confidence"] <= 0.2
    assert report["important_claims"] == 1
    assert report["evidence_confirmed_claims"] == 0
    assert report["evidence_coverage_ratio"] == 0.0
    assert report["unverified_claims"][0]["claim_id"] == "claim-1"
    assert any("重要结论缺少明确证据" in w for w in report["warnings"])


# 3. 协议能力推断产品能力
def test_protocol_capability_not_written_as_product_capability():
    content = "协议允许流式传输，因此产品能够实时协同。"
    claim = _claim(
        claim_id="c-protocol",
        claim_text=content.strip(),
        claim_type="DIRECT_FACT",
        evidence_ids=[],
        excerpt=content,
    )
    report = build_claim_report(content, [claim], [])
    kinds = {c["kind"] for c in report["conflicts"]}
    assert "protocol_as_product" in kinds
    assert "correlation_as_causation" in kinds
    assert any("当前素材不足以确认" in c["uncertainty_note"] for c in report["claims"])


# 4. 前后结论冲突
def test_uncertainty_then_certainty_conflict_detected():
    content = (
        "手机端具体能力尚未核实，目前只能确认基础连接。\n"
        "后文：手机端能够流畅查看日志，已经完整支持开发。"
    )
    claims = [
        _claim(claim_id="c1", claim_text="手机端具体能力尚未核实", claim_type="UNKNOWN",
               evidence_ids=[], excerpt="手机端具体能力尚未核实"),
        _claim(claim_id="c2", claim_text="手机端能够流畅查看日志，已经完整支持开发",
               claim_type="DIRECT_FACT", evidence_ids=[],
               excerpt="手机端能够流畅查看日志，已经完整支持开发"),
    ]
    report = build_claim_report(content, claims, [])
    kinds = {c["kind"] for c in report["conflicts"]}
    assert "uncertainty_then_certainty" in kinds
    assert "status_conflict" in kinds
    messages = " ".join(c["message"] for c in report["conflicts"])
    assert "尚未确认" in messages or "尚未核实" in messages
    assert any("不能出现确定结论" in w or "前后矛盾" in w for w in report["warnings"])


# 5. 实测数据被错误解释
def test_measured_result_without_benchmark_is_downgraded():
    # README 自述的「实测」没有 Benchmark 原始出处：只能是作者声称
    fact = _fact(
        fact_text="实测性能提升 40%",
        fact_type="performance",
        evidence_type="README",
        source_excerpt="实测性能提升 40%",
        source_file_path="",
        source_line_start=None,
        source_line_end=None,
    )
    content = "实测性能提升 40%。使用 Rust 因此带来 40% 性能提升。"
    report = build_claim_report(
        content,
        [
            _claim(claim_id="m1", claim_text="实测性能提升 40%", claim_type="MEASURED_RESULT",
                   evidence_ids=["fact-1"], excerpt="实测性能提升 40%"),
            _claim(claim_id="m2", claim_text="使用 Rust 因此带来 40% 性能提升",
                   claim_type="MEASURED_RESULT", evidence_ids=["fact-1"],
                   excerpt="使用 Rust 因此带来 40% 性能提升"),
        ],
        [fact],
    )
    first, second = report["claims"]
    assert first["claim_type"] == "SOURCE_CLAIM", "无 Benchmark 出处的实测结果应降级为作者声称"
    assert first["verification_status"] != "VERIFIED"
    assert any("Benchmark" in gap for gap in first["evidence_gaps"])
    assert second["claim_type"] == "SOURCE_CLAIM"
    assert any(c["kind"] == "correlation_as_causation" for c in report["conflicts"])
    assert report["evidence_coverage_ratio"] == 0.0


# 6. 路线图被写成已实现
def test_roadmap_written_as_implemented_is_conflict():
    text = "项目计划未来支持插件市场，现在已经实现完整生态。"
    report = build_claim_report(
        text,
        [_claim(claim_text=text, claim_type="DIRECT_FACT", evidence_ids=[], excerpt=text)],
        [],
    )
    assert any(c["kind"] == "roadmap_as_done" for c in report["conflicts"])


# 7. 作者观点与客观事实混淆
def test_opinion_without_hedging_is_flagged():
    text = "这是最佳方案，能够彻底解决所有问题。"
    report = build_claim_report(
        text,
        [_claim(claim_text=text, claim_type="OPINION", evidence_ids=[], excerpt=text)],
        [],
    )
    claim = report["claims"][0]
    assert claim["claim_type"] == "OPINION"
    assert claim["hedging_required"] is True
    assert any("不确定性措辞" in gap for gap in claim["evidence_gaps"])
    assert report["certainty_violations"], "观点写成确定结论必须在质量报告体现"
    assert any("推断或观点未使用不确定性措辞" in w for w in report["warnings"])


# 8. 修订阶段引入新事实
def test_revision_introduces_new_fact_is_blocked():
    original = "该项目支持 100 个节点。"
    revised = "该项目支持 100 个节点，性能提升 300%。"
    recheck = recheck_revision_claims(
        original_content=original,
        revised_content=revised,
        before_claims=[],
        revised_claims_raw=[],
        facts=[_fact()],
        sources=None,
    )
    assert recheck["rerun"] is True
    assert recheck["blocked"] is True
    assert any("300" in number for number in recheck["introduced_numbers"])
    assert any("新增无来源事实" in r for r in recheck["regressions"])
    assert any("新增无来源事实" in f for f in recheck["fact_guard_failures"])


def test_revision_dropping_unsupported_conclusion_is_allowed():
    """证据不足的结论优先删除：不能因为旧快照有这个数字就拦截修订。"""
    original = "该项目支持 100 个节点，性能提升 300%。"
    revised = "该项目支持 100 个节点，性能表现仍待验证。"
    report = build_claim_report(
        original,
        [_claim(claim_text="性能提升 300%", claim_type="MEASURED_RESULT",
                evidence_ids=[], excerpt="性能提升 300%")],
        [_fact()],
    )
    recheck = recheck_revision_claims(
        original_content=original,
        revised_content=revised,
        before_claims=report["claims"],
        revised_claims_raw=[],
        facts=[_fact()],
        sources=None,
        before_report=report,
    )
    assert not any("数字丢失" in f for f in recheck["fact_guard_failures"])


# 分析报告对 Claim 分类与路线图的支撑
def test_repository_analysis_exposes_claim_catalog_and_roadmap_notes():
    analysis = RepositoryAnalysisBuilder(
        repo_info={
            "full_name": "o/r", "description": "demo", "default_branch": "main",
            "stargazers_count": 1, "forks_count": 0, "language": "Python",
        },
        readme_text="# Demo\n\n计划未来支持手机端完整开发。\n",
        sampled_files=[
            SimpleNamespace(
                path="src/engine.py", category="source", content="MAX_NODES = 100\n",
                chars=16, truncated=False,
            )
        ],
        languages={"Python": 100},
        releases=[], commits=[], issues=[], doc_files=[], images=[], tree_stats={},
        commit_sha="abc1234",
    ).build()
    hints = {entry["claim_type_hint"] for entry in analysis["assertion_catalog"]}
    assert "DIRECT_FACT" in hints
    assert "SOURCE_CLAIM" in hints
    assert "UNKNOWN" in hints
    assert analysis["roadmap_notes"], "计划/路线图必须显式标注，不能当已实现事实"


# 管线集成：Claim 覆盖率/未验证结论/冲突检测进入质量报告与事实 API
async def test_pipeline_claim_report_reaches_quality_report_and_api(client, scripted_provider):
    _install_hooks(
        scripted_provider,
        writing_text="### 章节\n\n顺序写速度提升 42%，支持 100 个节点。",
    )
    scripted_provider.hooks["quality_review"] = lambda prompt: json.dumps(
        {
            "score": 8,
            "issues": [],
            "suggestions": [],
            "claims": [
                {
                    "claim_id": "claim-1",
                    "claim_text": "顺序写速度提升 42%，支持 100 个节点",
                    "claim_type": "MEASURED_RESULT",
                    "evidence_ids": ["fact-1"],
                    "excerpt": "顺序写速度提升 42%，支持 100 个节点",
                },
                {
                    "claim_id": "claim-2",
                    "claim_text": "该项目已经完整支持移动端开发",
                    "claim_type": "DIRECT_FACT",
                    "evidence_ids": [],
                    "excerpt": "该项目已经完整支持移动端开发",
                },
            ],
        },
        ensure_ascii=False,
    )
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一款性能优化工具。顺序写速度提升 42%，支持 100 个节点。",
            "manual_title": "性能优化工具",
            "target_words": 1600,
        },
    )
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    review = run["stage_outputs"]["quality_review"]
    assert [c["claim_id"] for c in review["claims"]] == ["claim-1", "claim-2"]
    assert review["claim_report"]["important_claims"] == 2
    assert any("[claim:" in issue for issue in review["issues"]), (
        "重要结论没有证据必须出现在质量检查问题清单"
    )
    assert any("Claim 检查" in w for w in run["stage_outputs"].get("_warnings") or [])

    final = run["stage_outputs"]["final_validation"]
    coverage = final["checks"]["claim_coverage"]
    assert coverage["claims_total"] == 2
    assert coverage["important_claims"] == 2
    assert coverage["unverified_claims_count"] >= 1
    assert coverage["conflicts_count"] >= 1
    assert final["claim_report"]["conflicts"]

    listing = (await client.get(f"/api/v1/pipeline/runs/{run['id']}/facts")).json()
    assert len(listing["claims"]) == 2
    assert listing["claim_coverage"]["claims_total"] == 2
    assert listing["unverified_claims"]
    assert listing["claim_conflicts"]


def test_verify_claim_keeps_required_fields():
    verified = verify_claim(_claim(), [_fact()])
    for field in (
        "claim_id", "claim_text", "claim_type", "evidence_ids", "source_ids",
        "source_paths", "verification_status", "confidence", "reasoning",
        "uncertainty_note",
    ):
        assert field in verified


# ---------------------------------------------------------------------------
# 技术文章严格证据边界：架构事实 / 项目声称 / 性能归因 / 相关性与因果 /
# 数值推导解释 / crate 拆分 / Preview API / DeAI 改写守卫
# ---------------------------------------------------------------------------

def test_architecture_fact_with_source_evidence_is_verified():
    """有源码实现证据的架构事实：可定位到文件路径，属于已验证直接事实。"""
    fact = _fact(
        fact_id="arch-1",
        fact_text="项目架构采用分层设计，Router 负责请求分发",
        fact_type="architecture",
        evidence_type="SOURCE_CODE",
        source_excerpt="class Router:\n    def dispatch(self, path):\n        return self.table.lookup(path)",
        source_file_path="src/router.py",
        source_line_start=10,
        source_line_end=12,
    )
    verified = verify_claim(
        _claim(
            claim_id="a1",
            claim_text="项目架构采用分层设计，Router 负责请求分发",
            claim_type="DIRECT_FACT",
            evidence_ids=["arch-1"],
        ),
        [fact],
    )
    assert verified["claim_type"] == "DIRECT_FACT"
    assert verified["verification_status"] == "VERIFIED"
    assert verified["source_paths"] == ["src/router.py"]
    # 纯架构事实（无受益/因果/数值措辞）不属于需强化证据的领域
    assert verified["conclusion_domain"] == ""


def test_readme_only_claim_is_source_claim_not_verified_fact():
    """只有 README 描述的项目声称：必须标为 SOURCE_CLAIM，不能当已验证直接事实。"""
    fact = _fact(
        fact_id="readme-1",
        fact_text="支持 100 个节点",
        fact_type="numeric",
        evidence_type="README",
        source_excerpt="支持 100 个节点",
        source_file_path="README.md",
        source_line_start=3,
        source_line_end=3,
    )
    verified = verify_claim(
        _claim(
            claim_id="r1",
            claim_text="该项目支持 100 个节点",
            claim_type="DIRECT_FACT",
            evidence_ids=["readme-1"],
        ),
        [fact],
    )
    assert verified["claim_type"] == "SOURCE_CLAIM"
    assert verified["verification_status"] != "VERIFIED"


def test_performance_attribution_without_measurement_is_inference():
    """只有源码实现、没有测量数据的性能归因：降级为技术推断，不能伪装成实测。"""
    fact = _fact(
        fact_id="perf-1",
        fact_text="使用 Rust 重写引擎",
        fact_type="performance",
        evidence_type="SOURCE_CODE",
        source_excerpt="fn build_index(data: &[u8]) -> Index {\n    let mut buf = Vec::with_capacity(1024);\n}",
        source_file_path="src/engine.rs",
        source_line_start=20,
        source_line_end=22,
    )
    verified = verify_claim(
        _claim(
            claim_id="p1",
            claim_text="使用 Rust 重写后性能提升 40%",
            claim_type="MEASURED_RESULT",
            evidence_ids=["perf-1"],
        ),
        [fact],
    )
    assert verified["claim_type"] == "INFERENCE"
    assert verified["verification_status"] == "UNVERIFIED"
    assert verified["hedging_required"] is True
    assert any(
        "Benchmark" in gap or "测量" in gap or "源码实现" in gap
        for gap in verified["evidence_gaps"]
    )


def test_correlation_misread_as_causation_is_downgraded():
    """从相关性错误推导因果关系：必须标记为推断并给出 correlation_as_causation。"""
    fact = _fact(
        fact_id="c1",
        fact_text="该项目使用 Rust 实现，因此性能更好",
        fact_type="feature",
        evidence_type="SOURCE_CODE",
        source_excerpt="fn main() {\n    println!(\"ok\");\n}",
        source_file_path="src/main.rs",
        source_line_start=1,
        source_line_end=3,
    )
    report = build_claim_report(
        "该项目使用 Rust 实现，因此性能更好。",
        [
            _claim(
                claim_id="causal-1",
                claim_text="该项目使用 Rust 实现，因此性能更好",
                claim_type="DIRECT_FACT",
                evidence_ids=["c1"],
            )
        ],
        [fact],
    )
    kinds = {c["kind"] for c in report["conflicts"]}
    assert "correlation_as_causation" in kinds
    claim_out = report["claims"][0]
    assert claim_out["claim_type"] == "INFERENCE"
    assert claim_out["verification_status"] == "UNVERIFIED"


def test_numeric_derivation_without_raw_source_is_inference():
    """数值计算正确但缺少计算过程/原始数据来源：保留数值、降级为推断。"""
    fact = _fact(
        fact_id="d1",
        fact_text="单核处理耗时 8ms",
        fact_type="performance",
        evidence_type="README",
        source_excerpt="单核处理耗时 8ms",
        source_file_path="",
        source_line_start=None,
        source_line_end=None,
    )
    verified = verify_claim(
        _claim(
            claim_id="d1-claim",
            claim_text="单核 8ms，16 核并行，因此墙钟时间约为 0.5ms",
            claim_type="MEASURED_RESULT",
            evidence_ids=["d1"],
        ),
        [fact],
    )
    assert verified["claim_type"] == "INFERENCE"
    assert verified["verification_status"] == "UNVERIFIED"
    assert "derivation" in verified["conclusion_domain"].split("|")
    assert verified["derivation_record"]["recorded"] is False
    assert any(
        "计算过程" in gap and "原始数据" in gap for gap in verified["evidence_gaps"]
    )


def test_crate_split_cannot_derive_parallel_initialization():
    """仅凭 crate 拆分不能推导并行初始化/性能提升。"""
    fact = _fact(
        fact_id="crate-1",
        fact_text="项目拆分为 3 个 crate",
        fact_type="architecture",
        evidence_type="SOURCE_CODE",
        source_excerpt="crates/core\ncrates/engine\ncrates/web",
        source_file_path="src/lib.rs",
        source_line_start=1,
        source_line_end=3,
    )
    verified = verify_claim(
        _claim(
            claim_id="par-1",
            claim_text="把库拆成多个 crate 后，各模块初始化可以并行，从而提升启动性能",
            claim_type="DIRECT_FACT",
            evidence_ids=["crate-1"],
        ),
        [fact],
    )
    assert verified["claim_type"] == "INFERENCE"
    assert verified["hedging_required"] is True
    assert any("crate" in gap or "文件名" in gap or "模块注释" in gap for gap in verified["evidence_gaps"])


def test_preview_api_cannot_derive_memory_savings_ratio():
    """仅凭插件 API 处于 Preview，不能推导具体内存节省比例。"""
    fact = _fact(
        fact_id="preview-1",
        fact_text="插件 API 处于 Preview 阶段",
        fact_type="feature",
        evidence_type="DOCUMENTATION",
        source_excerpt="The plugin API is currently in Preview.",
        source_file_path="docs/plugin.md",
        source_line_start=1,
        source_line_end=1,
    )
    verified = verify_claim(
        _claim(
            claim_id="mem-1",
            claim_text="插件 API 处于 Preview，因此内存节省 30%",
            claim_type="MEASURED_RESULT",
            evidence_ids=["preview-1"],
        ),
        [fact],
    )
    assert verified["claim_type"] == "INFERENCE"
    assert any("Preview" in gap for gap in verified["evidence_gaps"])


def test_deai_guard_blocks_introduced_causal_performance_claim():
    """DeAI 改写引入新数字/因果性能结论：确定性守卫拦截并回退原文。"""
    facts = [
        _fact(
            fact_id="g1",
            fact_text="支持 100 个节点",
            fact_type="numeric",
            evidence_type="SOURCE_CODE",
            source_excerpt="MAX_NODES = 100",
            source_file_path="src/engine.py",
            source_line_start=12,
            source_line_end=12,
        )
    ]
    original = "该项目支持 100 个节点。"
    revised = "该项目支持 100 个节点，因此性能提升 300%。"
    guard = detect_risky_deai_introductions(original, revised, facts)
    assert guard["blocked"] is True
    assert any("300" in number for number in guard["introduced_numbers"])
    assert guard["introduced_risky"]

    # 未引入新数字/新结论时不应误拦
    benign = detect_risky_deai_introductions(
        original, "该项目支持 100 个节点。", facts
    )
    assert benign["blocked"] is False


def test_common_knowledge_cannot_masquerade_as_project_measurement():
    """技术常识只能作背景解释；与「本项目实测」混写且无基准出处时降级为推断。"""
    fact = _fact(
        fact_id="bg-1",
        fact_text="使用 Rust 重写引擎",
        fact_type="performance",
        evidence_type="SOURCE_CODE",
        source_excerpt="fn build_index() {\n    let mut buf = Vec::new();\n}",
        source_file_path="src/engine.rs",
        source_line_start=1,
        source_line_end=3,
    )
    verified = verify_claim(
        _claim(
            claim_id="bg-claim",
            claim_text="通常来说 Rust 比 Python 更快，本项目实测性能提升 40%",
            claim_type="MEASURED_RESULT",
            evidence_ids=["bg-1"],
        ),
        [fact],
    )
    assert verified["background_knowledge"] is True
    assert verified["claim_type"] == "INFERENCE"
    assert any("技术常识" in gap for gap in verified["evidence_gaps"])


def test_derivation_records_calculation_and_raw_source():
    """数值推导写明计算过程与原始数据来源时，记录完整推导信息。"""
    fact = _fact(
        fact_id="mem-1",
        fact_text="每个条目占 32 字节",
        fact_type="numeric",
        evidence_type="SOURCE_CODE",
        source_excerpt="ENTRY_SIZE = 32",
        source_file_path="src/model.py",
        source_line_start=12,
        source_line_end=12,
    )
    verified = verify_claim(
        _claim(
            claim_id="mem-claim",
            claim_text="每个条目 32 字节，100 万条内存占用约为 32MB",
            claim_type="DIRECT_FACT",
            evidence_ids=["mem-1"],
            reasoning="换算过程：原始数据 32 字节 × 1,000,000 条 ≈ 32MB，来源 src/model.py:12",
        ),
        [fact],
    )
    record = verified["derivation_record"]
    assert record["recorded"] is True
    assert record["raw_data_sources"] == ["src/model.py:12"]
    assert "换算" in record["calculation_process"]


def test_deai_guard_blocks_new_causal_sentence_without_numbers():
    """DeAI 改写新增无数字因果结论也必须拦截；列表编号变化不算新增数字。"""
    original = "该项目支持 100 个节点。"
    revised = "该项目支持 100 个节点。由于采用新引擎，因此性能更好。"
    guard = detect_risky_deai_introductions(original, revised, [])
    assert guard["blocked"] is True
    assert guard["introduced_causal"]
    assert any("performance" in item["domains"] for item in guard["introduced_causal"])

    # Markdown 有序列表/标题编号变化不应被误判为新增无来源数字
    numbered = detect_risky_deai_introductions(original, "1. 该项目支持 100 个节点。", [])
    assert numbered["introduced_numbers"] == []
    assert numbered["blocked"] is False


def test_validate_claims_accepts_wrapper_and_skips_empty_text():
    """validators.validate_claims 只做结构归一化，不改变类型/证据判断口径。"""
    from mediaflow.pipeline.validators import validate_claims

    claims = validate_claims(
        {
            "claims": [
                {"claim_id": "v1", "claim_text": "使用 Rust 重写，因此性能提升 40%",
                 "claim_type": "MEASURED_RESULT", "evidence_ids": ["fact-1"]},
                {"claim_id": "v2", "claim_text": "   ", "claim_type": "INFERENCE"},
            ]
        }
    )
    assert len(claims) == 1
    assert claims[0]["claim_id"] == "v1"
    assert claims[0]["declared_claim_type"] == "MEASURED_RESULT"


def test_revision_downgrading_to_marked_inference_is_allowed():
    """把无依据的性能结论改写为带不确定性措辞的推断，属于合规降级而非回归。"""
    fact = _fact(
        fact_id="fact-1",
        fact_text="使用 Rust 重写引擎",
        fact_type="feature",
        evidence_type="SOURCE_CODE",
        source_excerpt="fn main() {\n    run();\n}",
        source_file_path="src/main.rs",
        source_line_start=1,
        source_line_end=3,
    )
    original = "该项目使用 Rust 重写引擎，性能提升 40%。"
    revised = "该项目使用 Rust 重写引擎。从现有实现来看，性能可能有所提升，仍待验证。"
    before_report = build_claim_report(
        original,
        [
            _claim(
                claim_id="before-1",
                claim_text="性能提升 40%",
                claim_type="MEASURED_RESULT",
                evidence_ids=["fact-1"],
                excerpt="性能提升 40%",
            )
        ],
        [fact],
    )
    recheck = recheck_revision_claims(
        original_content=original,
        revised_content=revised,
        before_claims=before_report["claims"],
        revised_claims_raw=[
            {
                "claim_id": "after-1",
                "claim_text": "从现有实现来看，性能可能有所提升，仍待验证",
                "claim_type": "INFERENCE",
                "evidence_ids": ["fact-1"],
            }
        ],
        facts=[fact],
        sources=None,
        before_report=before_report,
    )
    assert recheck["introduced_risky_claims"] == []
    assert recheck["blocked"] is False
