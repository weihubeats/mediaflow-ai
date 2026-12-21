"""跨文章类型公共技术事实规则回归测试（OpenIDEA 固定样例）。

固定样例沿用 OpenIDEA 素材与事实清单，验证：
- 10 条公共规则与 9 类技术 Claim 在所有文章类型共用同一份规则模块；
- 8 条典型错误结论（Rust GC / JVM 归因 / CPU Ready / CPU 时间 / WASM 沙箱 /
  WASM 插件通信 / USS 线性外推 / GitHub Topics 架构）被确定性拦截；
- 有证据边界的技术分析与明确否定不误判；
- Claim 分类与证据要求对 benchmark / 架构 / 源码 / 文档 / 安全 / 资源外推生效；
- 类型专属结构与 Claim 策略保留（项目推荐从简，深度分析从严）；
- 规则进入 quality_review / quality_revise / technical_review 实际链路。
"""

from __future__ import annotations

import pytest

from mediaflow.pipeline.article_types import (
    normalize_article_type,
    quality_claim_policy_for,
)
from mediaflow.pipeline.claims import coerce_claim, verify_claim
from mediaflow.pipeline.quality_regression import build_quality_snapshot, detect_quality_issues
from mediaflow.pipeline.semantic_protection import detect_semantic_regressions
from mediaflow.pipeline.technical_fact_rules import (
    COMMON_TECHNICAL_FACT_RULES,
    TECHNICAL_CLAIM_TYPES,
    check_technical_evidence_requirements,
    classify_technical_claim,
    detect_technical_fact_violations,
    render_common_technical_rules,
)
from mediaflow.pipeline.technical_review import build_technical_review
from tests.test_editorial_planning import OPENIDEA_FACTS
from tests.test_pipeline import _wait_run_status

# ---------------------------------------------------------------------------
# OpenIDEA 固定样例
# ---------------------------------------------------------------------------

BAD_CLAIMS: tuple[tuple[str, str], ...] = (
    ("Rust 没有 GC，因此所有内存分配都在编译期确定。", "runtime_memory_allocation_misinterpretation"),
    ("JVM 是所有性能差距的主要原因。", "performance_causality_overreach"),
    ("CPU Ready 代表索引、分析、插件初始化全部完成。", "benchmark_metric_confusion"),
    ("CPU 时间直到 Ready 代表双方完成同样的工作。", "benchmark_metric_confusion"),
    ("WebAssembly 沙箱保证插件崩溃不会影响宿主。", "sandbox_security_guarantee_without_evidence"),
    ("WebAssembly 插件通信必然产生明显性能瓶颈。", "plugin_performance_causality_unsupported"),
    ("单个 IDE 实例的 USS 可以直接乘以多开项目数量。", "resource_linear_extrapolation"),
    ("GitHub Topics 可以证明项目使用某种具体架构。", "architecture_from_metadata"),
)

BOUNDED_ANALYSIS: tuple[str, ...] = (
    "从现有实现来看，Rust 没有 GC 可能减少运行时开销，但仍待验证。",
    "不能把 CPU Ready 当成索引完成，两者不是同一口径。",
    "README 写明系统由采集层、索引层与服务层组成，尚未独立验证。",
    "单个实例的内存占用是 200MB，但多开是否线性增长仍待验证。",
    "GitHub Topics 提到 search，但具体架构仍需看源码实现。",
)

ALL_ARTICLE_TYPES = (
    "project_recommendation",
    "deep_analysis",
    "github_deep_dive",
    "technical",
    "tutorial",
    "unknown_legacy_type",
)


def _openidea_article() -> str:
    return "\n\n".join(
        [
            "## 架构与性能边界",
            "OpenIDEA 是一个多模态知识库。下面逐条讨论技术边界。",
            *[text for text, _ in BAD_CLAIMS],
        ]
    )


def _source() -> dict:
    return {
        "id": "src-openidea",
        "url": "https://github.com/example/openidea",
        "title": "OpenIDEA",
        "source_type": "github",
        "content": "OpenIDEA 多模态知识库",
        "metadata": {},
    }


def _fact(fact_id: str, text: str, **overrides):
    fact = {
        "fact_id": fact_id,
        "fact_text": text,
        "fact_type": "claim",
        "verification_status": "VERIFIED",
        "evidence_type": "README",
        "source_excerpt": text,
        "source_file_path": "README.md",
        "source_line_start": 1,
        "source_line_end": 1,
    }
    fact.update(overrides)
    return fact


def _facts() -> list[dict]:
    return [
        _fact(f["fact_id"], f["fact_text"], fact_type=f.get("fact_type", "claim"))
        for f in OPENIDEA_FACTS
    ]


# ---------------------------------------------------------------------------
# 一、公共规则与 Claim 分类是单一来源
# ---------------------------------------------------------------------------


def test_common_rules_and_claim_types_are_single_source():
    rules = render_common_technical_rules()
    assert len(COMMON_TECHNICAL_FACT_RULES) == 10
    assert {rule["id"] for rule in COMMON_TECHNICAL_FACT_RULES} == {
        f"R{i}" for i in range(1, 11)
    }
    assert len(TECHNICAL_CLAIM_TYPES) == 9
    for ctype in (
        "BENCHMARK_METRIC", "ARCHITECTURE_FACT", "SOURCE_CODE_FACT",
        "DOCUMENTATION_CLAIM", "TECHNICAL_INFERENCE", "PERFORMANCE_CAUSALITY",
        "SECURITY_CLAIM", "RESOURCE_EXTRAPOLATION", "AUTHOR_OPINION",
    ):
        assert ctype in TECHNICAL_CLAIM_TYPES
        assert ctype in rules
    for rule in COMMON_TECHNICAL_FACT_RULES:
        assert rule["title"] in rules
    # 类型专属措辞不进入公共片段
    assert "不要求每个卖点建 Claim" not in rules
    assert "技术推理是否完整" not in rules
    assert "source_paths" not in rules


@pytest.mark.parametrize("article_type", ALL_ARTICLE_TYPES)
def test_common_rules_prompt_injected_for_every_article_type(article_type):
    """同一份公共规则进入所有文章类型的 quality_review / quality_revise Prompt。"""
    # 用真实 GenerationContext 构造，避免缺失风格字段；这里只校验模板变量注入。
    from mediaflow.pipeline.context import GenerationContext
    from mediaflow.pipeline.stages import _type_style_vars

    ctx = GenerationContext(
        run_id="test-common-rules",
        mode="creative",
        article_type=article_type,
        target_words=1500,
        instruction="",
        material={"title": "OpenIDEA", "sources": []},
    )
    vars_ = _type_style_vars(ctx)
    assert "common_technical_rules" in vars_
    assert "跨文章类型公共技术事实规则" in vars_["common_technical_rules"]
    assert "BENCHMARK_METRIC" in vars_["common_technical_rules"]
    # 文章类型专属 profile 仍在，不被公共规则覆盖
    assert "quality_review_profile" in vars_
    assert vars_["quality_review_profile"]["key"] == normalize_article_type(article_type)


# ---------------------------------------------------------------------------
# 二、8 条 OpenIDEA 错误结论全部被拦截
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text,expected_rule", BAD_CLAIMS)
def test_openidea_bad_claim_detected(text, expected_rule):
    violations = detect_technical_fact_violations(text, _facts())
    assert expected_rule in {v["rule"] for v in violations}, (text, violations)


def test_all_eight_bad_claims_detected_in_article():
    violations = detect_technical_fact_violations(_openidea_article(), _facts())
    rules = {v["rule"] for v in violations}
    expected = {rule for _, rule in BAD_CLAIMS}
    assert expected <= rules, (expected - rules, rules)


@pytest.mark.parametrize("text", BOUNDED_ANALYSIS)
def test_bounded_analysis_is_not_flagged(text):
    """有证据边界的推断与明确否定不误判为错误。"""
    assert detect_technical_fact_violations(text, _facts()) == [], text


# ---------------------------------------------------------------------------
# 三、Claim 分类与证据要求
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "claim_text,expected_type",
    [
        ("在 100 个节点测试集上查询延迟低于 80ms", "BENCHMARK_METRIC"),
        ("系统由采集层、索引层与服务层组成", "ARCHITECTURE_FACT"),
        ("IndexEngine.rebuild 调用 scan_assets 写入统一索引", "SOURCE_CODE_FACT"),
        ("README 写明支持多模态检索", "DOCUMENTATION_CLAIM"),
        ("从现有实现来看，这可能意味着索引层是瓶颈", "TECHNICAL_INFERENCE"),
        ("使用 Rust 因此性能提升 40%", "PERFORMANCE_CAUSALITY"),
        ("WebAssembly 沙箱保证插件崩溃不会影响宿主", "SECURITY_CLAIM"),
        ("单个实例 USS 乘以多开项目数量", "RESOURCE_EXTRAPOLATION"),
        ("我认为个人用户值得试", "AUTHOR_OPINION"),
    ],
)
def test_technical_claim_classification(claim_text, expected_type):
    result = classify_technical_claim({"claim_text": claim_text}, facts=_facts())
    assert result == expected_type, (claim_text, result)


def test_benchmark_metric_requires_definition_environment_conditions():
    bare = {
        "claim_text": "查询延迟低于 80ms",
        "claim_type": "MEASURED_RESULT",
        "technical_claim_type": "BENCHMARK_METRIC",
    }
    gaps = check_technical_evidence_requirements(bare, [])
    assert "benchmark_environment_missing" in gaps
    assert "benchmark_conditions_missing" in gaps

    with_context = dict(
        bare,
        claim_text="在单机 8 核、100 个节点测试集、热缓存条件下，查询延迟 P95 低于 80ms",
    )
    assert check_technical_evidence_requirements(with_context, []) == []


def test_performance_causality_requires_implementation_or_experiment():
    unsupported = {
        "claim_text": "使用 Rust 因此性能提升 40%",
        "claim_type": "DIRECT_FACT",
        "technical_claim_type": "PERFORMANCE_CAUSALITY",
    }
    gaps = check_technical_evidence_requirements(unsupported, [])
    assert "performance_causality_unsupported" in gaps

    implementation = _fact(
        "impl-1",
        "fn run() -> u32 { return 120; }",
        fact_type="performance",
        evidence_type="SOURCE_CODE",
        source_file_path="src/engine.rs",
        source_excerpt="fn run() -> u32 { return 120; }",
    )
    assert "performance_causality_unsupported" not in (
        check_technical_evidence_requirements(unsupported, [implementation])
    )


def test_security_claim_requires_permission_isolation_runtime():
    unsupported = {
        "claim_text": "WebAssembly 沙箱保证插件崩溃不会影响宿主",
        "claim_type": "DIRECT_FACT",
        "technical_claim_type": "SECURITY_CLAIM",
    }
    assert "security_claim_unsupported" in (
        check_technical_evidence_requirements(unsupported, [])
    )
    ev = _fact(
        "sec-1",
        "运行时通过权限隔离与 seccomp 实现 syscall 白名单",
        evidence_type="SOURCE_CODE",
    )
    assert "security_claim_unsupported" not in (
        check_technical_evidence_requirements(unsupported, [ev])
    )


def test_architecture_fact_requires_source_or_documentation():
    unsupported = {
        "claim_text": "项目采用微内核架构",
        "claim_type": "DIRECT_FACT",
        "technical_claim_type": "ARCHITECTURE_FACT",
    }
    assert "architecture_evidence_missing" in (
        check_technical_evidence_requirements(unsupported, [])
    )
    doc = _fact(
        "doc-1",
        "官方文档：项目采用微内核架构",
        evidence_type="DOCUMENTATION",
        source_url="https://example.com/docs",
    )
    assert "architecture_evidence_missing" not in (
        check_technical_evidence_requirements(unsupported, [doc])
    )


def test_unsupported_inference_is_allowed_when_hedged():
    hedged = {
        "claim_text": "从现有实现来看，插件通信可能带来性能开销，仍待验证",
        "claim_type": "INFERENCE",
        "technical_claim_type": "TECHNICAL_INFERENCE",
    }
    assert check_technical_evidence_requirements(hedged, []) == []
    unhedged = dict(hedged, claim_text="插件通信必然带来性能开销")
    assert "technical_inference_unhedged" in (
        check_technical_evidence_requirements(unhedged, [])
    )


def test_verify_claim_attaches_technical_type_and_gaps():
    claim = coerce_claim(
        {
            "claim_id": "c1",
            "claim_text": "WebAssembly 沙箱保证插件崩溃不会影响宿主",
            "claim_type": "DIRECT_FACT",
            "verification_status": "VERIFIED",
        },
        1,
        "",
    )
    verified = verify_claim(claim, _facts())
    assert verified["technical_claim_type"] == "SECURITY_CLAIM"
    assert any("security_claim" in gap for gap in verified["evidence_gaps"])


# ---------------------------------------------------------------------------
# 四、确定性审查 / 质量扫描 / 语义保护全链路
# ---------------------------------------------------------------------------


def test_technical_review_flags_openidea_violations():
    claims = [
        {
            "claim_id": f"c{i}",
            "claim_text": text,
            "claim_type": "DIRECT_FACT",
            "verification_status": "VERIFIED",
            "declaration": "DIRECT_FACT",
            "excerpt": text,
            "technical_claim_type": classify_technical_claim({"claim_text": text}),
        }
        for i, (text, _) in enumerate(BAD_CLAIMS, start=1)
    ]
    report = build_technical_review(_openidea_article(), _facts(), [_source()], claims=claims)
    rules = {p["rule"] for p in report["problems"]}
    for _, expected in BAD_CLAIMS:
        assert expected in rules, (expected, rules)
    assert report["ok"] is False
    assert report["metrics"]["technical_violations"] >= 8
    assert sum(report["technical_claim_type_counts"].values()) >= 8


def test_technical_review_allows_bounded_analysis():
    article = "OpenIDEA 的边界如下。\n\n" + "\n\n".join(BOUNDED_ANALYSIS)
    report = build_technical_review(article, _facts(), [_source()], claims=[])
    assert report["technical_violations"] == [], report["technical_violations"]


def test_quality_scan_issues_flow_to_revise():
    issues = detect_quality_issues(_openidea_article(), _facts(), [_source()])
    codes = {i["code"] for i in issues}
    for _, expected in BAD_CLAIMS:
        assert expected in codes, (expected, codes)
    snapshot = build_quality_snapshot(_openidea_article(), _facts(), [_source()])
    assert any(i["code"] in codes for i in snapshot["issues"])


def test_semantic_protection_catches_introduced_violation():
    original = "OpenIDEA 提供多模态检索，README 写明支持文本、图片与音频搜索。"
    revised = original + "\n\nGitHub Topics 可以证明项目使用某种具体架构。"
    report = detect_semantic_regressions(original, revised, _facts())
    assert report["blocked"] is True
    assert any(
        r["rule"] == "architecture_from_metadata" for r in report["regressions"]
    )


def test_semantic_protection_allows_hedged_rewrite():
    original = "OpenIDEA 提供多模态检索，README 写明支持文本、图片与音频搜索。"
    revised = original + "\n\n不能把 CPU Ready 当成索引完成，两者不是同一口径。"
    report = detect_semantic_regressions(original, revised, _facts())
    assert report["blocked"] is False, report["regressions"]
    # 公共规则模块本身也放行带边界的分析
    from mediaflow.pipeline.technical_fact_rules import detect_technical_fact_violations

    assert detect_technical_fact_violations(revised, _facts()) == []


# ---------------------------------------------------------------------------
# 五、文章类型专属策略保留
# ---------------------------------------------------------------------------


def test_type_specific_claim_policy_is_preserved():
    project = quality_claim_policy_for("project_recommendation")
    deep = quality_claim_policy_for("deep_analysis")
    assert project["mode"] == "brief"
    assert project["max_claims"] <= 6
    assert deep["mode"] == "strict"
    assert deep["max_claims"] >= 10
    # 公共规则不因类型从简而放宽：确定性扫描对所有类型一视同仁
    for article_type in ("project_recommendation", "deep_analysis", "github_deep_dive", "technical"):
        issue_count = len(detect_quality_issues(_openidea_article(), _facts(), [_source()]))
        assert issue_count >= 8, (article_type, issue_count)


async def test_pipeline_prompts_include_common_rules_for_all_types(client, scripted_provider):
    material = (
        "OpenIDEA 多模态知识库，采集层、索引层与服务层组成。"
        "README 写明支持文本、图片与音频检索，尚未独立验证。"
    )
    run_ids: dict[str, str] = {}
    for article_type in ("project_recommendation", "deep_analysis"):
        resp = await client.post(
            "/api/v1/pipeline/runs",
            json={
                "mode": "creative",
                "manual_text": material,
                "manual_title": "OpenIDEA",
                "article_type": article_type,
                "target_words": 1200,
            },
        )
        assert resp.status_code == 200, resp.text
        run_id = resp.json()["run"]["id"]
        run = await _wait_run_status(client, run_id, timeout=30.0)
        assert run["status"] == "SUCCESS", run.get("error_message")
        run_ids[article_type] = run_id

    review_prompts = scripted_provider.prompts.get("quality_review", [])
    revise_prompts = scripted_provider.prompts.get("quality_revise", [])
    assert review_prompts and revise_prompts
    for prompt in review_prompts:
        assert "跨文章类型公共技术事实规则" in prompt
        assert "BENCHMARK_METRIC" in prompt
        assert "RESOURCE_EXTRAPOLATION" in prompt
    for prompt in revise_prompts:
        assert "跨文章类型修订边界" in prompt

    project_run = (await client.get(f"/api/v1/pipeline/runs/{run_ids['project_recommendation']}")).json()
    deep_run = (await client.get(f"/api/v1/pipeline/runs/{run_ids['deep_analysis']}")).json()
    assert project_run["stage_outputs"]["quality_review"]["article_type_review"]["claim_policy"]["mode"] == "brief"
    assert deep_run["stage_outputs"]["quality_review"]["article_type_review"]["claim_policy"]["mode"] == "strict"
