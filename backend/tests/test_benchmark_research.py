# ruff: noqa: E501
"""Benchmark 与架构证据研究回归测试（OpenIDEA 固定样例）。

固定版本：l0ng-ai/openidea @ 035c49b32905316ccde82b4c33d57bb8d2df4060
素材：README.md 与 perf/compare/README.md（关键指标表格逐字固化）。

验证：
- Benchmark 指标定义从 perf/compare/README.md 表格确定性解析，不靠 README 数字；
- 6 个指标 window_s/ready_s/total_cpu_s/uss_mb/idle_cpu_pct/exit_s 口径互不混淆；
- 技术证据结构 13 字段，重复字段由 FactEvidence 映射，不重复数据体系；
- 架构证据边界：README 自述 / Cargo manifest / crate 名 / Topics 不能当实现证据；
- 写作五层表述与指标口径规则进入所有文章类型与写作/审查 Prompt；
- 指标混用/架构过度推断进入事实提取与质量回归链路；
- 保证经过 verify_facts 后 benchmark 扩展字段不丢失。
"""

from __future__ import annotations

import pytest

from mediaflow.pipeline.benchmark_research import (
    ARCHITECTURE_EVIDENCE_TIERS,
    BENCHMARK_EVIDENCE_FIELDS,
    BENCHMARK_METRIC_SPECS,
    EVIDENCE_TIERS,
    OPENIDEA_BENCHMARK_README_PATH,
    OPENIDEA_COMMIT_SHA,
    benchmark_evidence_view,
    build_benchmark_facts,
    build_benchmark_facts_from_analysis,
    collect_benchmark_documents,
    detect_architecture_overreach,
    detect_benchmark_metrics,
    detect_metric_confusion,
    parse_benchmark_table,
    render_benchmark_evidence_rules,
)
from mediaflow.pipeline.context import GenerationContext
from mediaflow.pipeline.fact_evidence import verify_facts
from mediaflow.pipeline.quality_regression import detect_quality_issues
from mediaflow.pipeline.stages import _type_style_vars

# ---------------------------------------------------------------------------
# OpenIDEA 固定素材（commit 035c49b 的 perf/compare/README.md 关键片段，逐字）
# ---------------------------------------------------------------------------

OPENIDEA_PERF_README = """# IDE comparison

`pnpm perf` measures OpenIDEA from inside its webview. This measures any IDE from the outside,
the same way for each, so OpenIDEA can be compared with IntelliJ IDEA.

```sh
python perf/compare/bench.py ~/src/spring-petclinic --runs 10
python perf/compare/bench.py ~/src/spring-petclinic --runs 5 --wipe-caches # cold index
```

Each run launches the app on the project, waits until it is ready, idles, closes it, and records:

| Metric | How |
| ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `window_s` | first visible window whose title matches `window_title` (the project name) |
| `ready_s` | the process tree's CPU stays under `--quiet-cores` for `--quiet-secs`, after the window and any `ready_after` markers |
| markers | first/last time a log line matches, e.g. OpenIDEA `indexed`, IDEA `exit dumb mode` |
| `peak_rss_mb`, `rss_mb`, `uss_mb`, `pss_mb` | summed over every process the app started (WebView2/WebKit, jdtls, language servers, the JVM) |
| `total_cpu_s`, `idle_cpu_pct` | CPU time until ready; CPU while idle for `--idle-secs` |
| `exit_s` | until every process has exited |
| `cache_mb`, install size | `cache_dirs`, `install_dir` |

Apps run interleaved, rotating the order, after `--warmup` unaggregated runs.
The table shows median (min–max) and **valid/attempted** measured-trial counts for every fixed metric.

## Fair runs

- Release builds only; a running instance of the same executable would take over the launch, so the script refuses.
- IDEA: open the project once by hand and trust it; turn off Reopen projects on startup.
- Same machine, power plan and plugged in; exclude the project and caches from antivirus scanning, or neither.
- `--drop-os-cache` runs a command before each launch for a cold OS cache: `sync; echo 3 | sudo tee /proc/sys/vm/drop_caches` (Linux).

## Platform notes

- Windows: windows via `user32`, closed with `WM_CLOSE`.
- macOS: windows via Quartz; titles need Screen Recording permission.
- Linux: windows via `wmctrl` (X11). Without it `window_s` is skipped and readiness counts from launch.
"""

OPENIDEA_ROOT_README = """# OpenIDEA

OpenIDEA 是一个开源的多模态知识库项目。

## 架构设计

系统由采集层、索引层与服务层组成。

## 性能指标

在 100 个节点的测试集上，查询延迟低于 80ms。
"""

# 6 个核心指标 × 典型错误结论（口径混用）
METRIC_CONFUSION_CLAIMS = (
    "CPU Ready 代表索引、分析、插件初始化全部完成。",
    "CPU 时间直到 Ready 代表双方完成同样的工作。",
    "window_s 表示项目已经就绪并完成索引。",
    "idle_cpu_pct 是启动阶段 CPU 使用情况的统计。",
    "exit_s 就是窗口首次可见的时间。",
    "uss_mb 只统计单个主进程的内存占用。",
    "total_cpu_s 等于从启动到结束的墙钟时间。",
)

ARCH_OVERREACH_CLAIMS = (
    "根据 Cargo.toml 的依赖声明，说明项目实现了分布式架构。",
    "从 ide-analysis 这个 crate 的名称可以看出它实现了增量索引。",
    "README 声称系统由采集层、索引层与服务层组成，这已经被实际验证。",
)

BOUNDED_ANALYSIS = (
    "不能把 CPU Ready 当成索引完成，两者不是同一口径。",
    "从现有实现来看，窗口可见时间可能早于就绪时间，仍待验证。",
    "README 写明系统由采集层、索引层与服务层组成，尚未独立验证。",
)

ALL_ARTICLE_TYPES = (
    "project_recommendation",
    "deep_analysis",
    "github_deep_dive",
    "technical",
    "tutorial",
)


def _analysis() -> dict:
    return {
        "commit_sha": OPENIDEA_COMMIT_SHA,
        "repo_url": "https://github.com/l0ng-ai/openidea",
        "branch": "main",
        "project": "l0ng-ai/openidea",
        "sampling": {
            "files": [
                {
                    "path": "README.md",
                    "category": "readme",
                    "content": OPENIDEA_ROOT_README,
                },
                {
                    "path": OPENIDEA_BENCHMARK_README_PATH,
                    "category": "doc",
                    "content": OPENIDEA_PERF_README,
                },
                {
                    "path": "crates/ide-core/Cargo.toml",
                    "category": "dependency",
                    "content": "[package]\nname = \"ide-core\"\n",
                },
            ]
        },
    }


# ---------------------------------------------------------------------------
# 一、6 个指标口径定义完整且互不混淆
# ---------------------------------------------------------------------------


def test_six_core_metrics_have_full_definitions():
    for name in ("window_s", "ready_s", "total_cpu_s", "uss_mb", "idle_cpu_pct", "exit_s"):
        spec = BENCHMARK_METRIC_SPECS[name]
        for key in (
            "metric_definition", "measurement_start", "measurement_end",
            "measurement_method", "measurement_scope", "test_environment",
            "test_conditions", "limitations", "confusable_with",
        ):
            assert spec[key], f"{name} 缺少 {key}"


def test_metric_definitions_are_not_simplified():
    """ready_s 不能被简化成所有工作完成；total_cpu_s 不能是墙钟时间。"""
    ready = BENCHMARK_METRIC_SPECS["ready_s"]
    assert "CPU" in ready["metric_definition"]
    assert "标记" in ready["metric_definition"]
    assert "不等于" in ready["limitations"]
    assert "相同工作" in ready["limitations"]

    cpu = BENCHMARK_METRIC_SPECS["total_cpu_s"]
    assert "CPU 时间" in cpu["metric_definition"]
    assert "墙钟" in cpu["limitations"]
    assert "相同工作" in cpu["limitations"]

    assert "之和" in BENCHMARK_METRIC_SPECS["uss_mb"]["metric_definition"]
    assert "空闲" in BENCHMARK_METRIC_SPECS["idle_cpu_pct"]["metric_definition"]
    assert "全部" in BENCHMARK_METRIC_SPECS["exit_s"]["metric_definition"]


def test_parse_benchmark_table_from_perf_readme():
    rows = parse_benchmark_table(OPENIDEA_PERF_README)
    names = {row["metric_name"] for row in rows}
    for name in ("window_s", "ready_s", "total_cpu_s", "uss_mb", "idle_cpu_pct", "exit_s"):
        assert name in names

    window = next(row for row in rows if row["metric_name"] == "window_s")
    assert "first visible window" in window["definition"]
    assert window["line_start"] > 0
    assert window["excerpt"].startswith("|")


def test_detect_benchmark_metrics():
    found = detect_benchmark_metrics(OPENIDEA_PERF_README)
    assert {"window_s", "ready_s", "total_cpu_s", "uss_mb", "idle_cpu_pct", "exit_s"} <= set(found)


# ---------------------------------------------------------------------------
# 二、从 perf README 构造带技术证据结构的事实
# ---------------------------------------------------------------------------


def test_build_benchmark_facts_include_all_evidence_fields():
    facts = build_benchmark_facts(
        OPENIDEA_PERF_README,
        source_url="https://github.com/l0ng-ai/openidea/blob/035c49b/perf/compare/README.md",
        file_path=OPENIDEA_BENCHMARK_README_PATH,
        commit_sha=OPENIDEA_COMMIT_SHA,
    )
    assert len(facts) >= 6
    by_name = {f["benchmark"]["metric_name"]: f for f in facts}
    ready = by_name["ready_s"]
    assert ready["evidence_type"] == "DOCUMENTATION"
    assert ready["verification_status"] == "PARTIALLY_VERIFIED"

    view = benchmark_evidence_view(ready)
    for field in BENCHMARK_EVIDENCE_FIELDS:
        assert field in view, f"缺少证据字段 {field}"
    assert view["metric_name"] == "ready_s"
    assert view["evidence_commit_sha"] == OPENIDEA_COMMIT_SHA
    assert view["evidence_file_path"] == OPENIDEA_BENCHMARK_README_PATH
    assert view["verified_status"] == "PARTIALLY_VERIFIED"
    # 重复字段来自 FactEvidence，不在 benchmark 字典里重复存储
    assert "evidence_url" not in ready["benchmark"]
    assert "verified_status" not in ready["benchmark"]


def test_benchmark_facts_survive_verify_facts():
    """benchmark 扩展字段经过 verify_facts 后不丢失。"""
    facts = build_benchmark_facts(
        OPENIDEA_PERF_README,
        file_path=OPENIDEA_BENCHMARK_README_PATH,
        commit_sha=OPENIDEA_COMMIT_SHA,
    )
    sources = [{
        "id": "src-openidea",
        "source_type": "github",
        "url": "https://github.com/l0ng-ai/openidea",
        "title": "OpenIDEA",
        "content": OPENIDEA_PERF_README,
        "markdown_content": OPENIDEA_PERF_README,
        "analysis": {"commit_sha": OPENIDEA_COMMIT_SHA, "repo_url": "https://github.com/l0ng-ai/openidea"},
    }]
    verified = verify_facts(facts, sources)
    with_metric = [f for f in verified if f.get("benchmark", {}).get("metric_name")]
    assert with_metric, "verify_facts 后 benchmark 字段丢失"
    assert any(
        f["benchmark"]["metric_name"] == "ready_s" and f["benchmark"]["metric_definition"]
        for f in with_metric
    )


def test_collect_benchmark_documents_from_analysis():
    docs = collect_benchmark_documents(_analysis())
    paths = {doc["path"] for doc in docs}
    assert OPENIDEA_BENCHMARK_README_PATH in paths
    assert "README.md" not in paths  # 根 README 无指标表格，不误判
    assert "crates/ide-core/Cargo.toml" not in paths

    facts = build_benchmark_facts_from_analysis(_analysis(), source_id="src-openidea")
    assert any(f["benchmark"]["metric_name"] == "window_s" for f in facts)
    assert all(f["commit_sha"] == OPENIDEA_COMMIT_SHA for f in facts)


# ---------------------------------------------------------------------------
# 三、指标混用检测：不得混用 6 个指标
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("claim", METRIC_CONFUSION_CLAIMS)
def test_metric_confusion_is_detected(claim):
    issues = detect_metric_confusion(claim)
    assert issues, f"未检测到指标混用：{claim}"
    assert all(issue["metric_name"] in BENCHMARK_METRIC_SPECS for issue in issues)


def test_all_metric_confusions_detected_together():
    article = "\n".join(METRIC_CONFUSION_CLAIMS)
    rules = {issue["rule"] for issue in detect_metric_confusion(article)}
    assert len(rules) >= len(METRIC_CONFUSION_CLAIMS) - 1  # total_cpu 两类规则可能重叠


@pytest.mark.parametrize("analysis", BOUNDED_ANALYSIS)
def test_bounded_analysis_not_flagged(analysis):
    assert detect_metric_confusion(analysis) == []
    assert detect_architecture_overreach(analysis) == []


# ---------------------------------------------------------------------------
# 四、架构证据边界
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("claim", ARCH_OVERREACH_CLAIMS)
def test_architecture_overreach_is_detected(claim):
    assert detect_architecture_overreach(claim), f"未检测到架构过度推断：{claim}"


def test_evidence_tiers_are_single_source():
    assert len(EVIDENCE_TIERS) == 5
    labels = [label for label, _ in EVIDENCE_TIERS]
    assert "官方声明/项目自述" in labels
    assert "源码已经确认" in labels
    assert "Benchmark 已测得" in labels
    assert "技术推断" in labels
    assert "作者判断" in labels
    assert ARCHITECTURE_EVIDENCE_TIERS == (
        "readme_claim", "manifest_declaration", "source_implementation"
    )


def test_render_rules_include_metric_and_architecture_boundaries():
    rules = render_benchmark_evidence_rules()
    for name in ("window_s", "ready_s", "total_cpu_s", "uss_mb", "idle_cpu_pct", "exit_s"):
        assert name in rules
    assert "所有工作完成" in rules
    assert "墙钟" in rules
    assert "Cargo.toml" in rules
    assert "Topics" in rules
    assert "Rust" in rules
    assert "WebAssembly" in rules
    assert "目前无法确认" in rules


# ---------------------------------------------------------------------------
# 五、进入写作/审查链路（所有文章类型共用，不复制 Prompt）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("article_type", ALL_ARTICLE_TYPES)
def test_benchmark_rules_available_for_every_article_type(article_type):
    """共享变量对所有文章类型一致可用（审查阶段使用）；写作阶段靠事实清单携带口径。"""
    ctx = GenerationContext(
        run_id="test-benchmark-rules",
        mode="creative",
        article_type=article_type,
        target_words=1500,
        instruction="",
        material={"title": "OpenIDEA", "sources": []},
    )
    vars_ = _type_style_vars(ctx)
    rules = vars_["benchmark_evidence_rules"]
    assert "Benchmark 与证据分层" in rules
    assert "ready_s" in rules
    assert "Cargo.toml" in rules


def test_facts_carry_benchmark_metric_into_writing():
    """写作阶段的事实清单携带 benchmark_metric 口径（不靠重复注入长 Prompt）。"""
    from mediaflow.pipeline.fact_evidence import compact_facts_for_prompt

    facts = build_benchmark_facts(
        OPENIDEA_PERF_README, file_path=OPENIDEA_BENCHMARK_README_PATH, commit_sha=OPENIDEA_COMMIT_SHA
    )
    compact = compact_facts_for_prompt(facts)
    ready = next(f for f in compact if f.get("benchmark_metric", {}).get("metric_name") == "ready_s")
    assert "CPU" in ready["benchmark_metric"]["metric_definition"]
    assert ready["benchmark_metric"]["limitations"]


def test_benchmark_detection_enters_quality_regression():
    article = "\n".join([METRIC_CONFUSION_CLAIMS[0], ARCH_OVERREACH_CLAIMS[0]])
    issues = detect_quality_issues(article, facts=[], sources=[])
    codes = {issue["code"] for issue in issues}
    assert "ready_s_equals_all_work" in codes
    assert "cargo_manifest_as_implementation" in codes


def test_review_prompts_contain_benchmark_rules():
    from pathlib import Path

    prompts_dir = Path(__file__).resolve().parents[1] / "mediaflow" / "prompts"
    # 审查/修订阶段注入完整 benchmark 规则把关；写作阶段靠事实清单口径 +
    # 已有五层表述规则 + common_technical_rules，避免重复撑大写作 Prompt。
    for name in ("quality_review.j2", "quality_revise.j2"):
        content = (prompts_dir / name).read_text(encoding="utf-8")
        assert "benchmark_evidence_rules" in content, f"{name} 未注入 benchmark 规则"


def test_benchmark_fact_count_reported_in_pipeline_artifacts():
    """事实提取阶段会统计 benchmark_fact_count（接入点冒烟）。"""
    from pathlib import Path

    stages = (Path(__file__).resolve().parents[1] / "mediaflow" / "pipeline" / "stages.py").read_text(
        encoding="utf-8"
    )
    assert "benchmark_fact_count" in stages
    assert "build_benchmark_facts_from_analysis" in stages
