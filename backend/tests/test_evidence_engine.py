"""独立 Evidence Engine 测试：证据类型语义、README 语义清洗、采样预算、研究状态与文章类型差异。"""

# ruff: noqa: E501 — 内嵌 README/MDX 真实夹具需保持原始行内容
from __future__ import annotations

from mediaflow.evidence import (
    EvidenceCoverage,
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    ResearchStatus,
    VerificationStatus,
    assess_research_status,
    extract_evidence,
    extract_readme,
)
from mediaflow.generation.context import StageInputView
from mediaflow.generation.schemas import ArticleType, EditorialBrief, ResearchReport, TaskConfig
from mediaflow.generation.stages.planning import (
    ARTICLE_TYPE_RESEARCH_AREAS,
    ResearchAnalysisStage,
    assess_research_areas,
)
from mediaflow.materials import (
    ManualMaterial,
    MaterialBundle,
    MaterialCollection,
    MaterialFile,
)
from mediaflow.sources.github.analyzer import DEFAULT_LIMITS, PlanItem
from mediaflow.sources.github.sampler import (
    cross_file_call_relationships,
    sample_plan_files,
)

OPENIDEA_README = """# l0ng-ai/openidea

> The IDE you know, rebuilt in Rust. IntelliJ IDEA–style keymap, tool windows and search-everywhere in a fast native app: editor, code insight, debugger, Git, terminal, database and HTTP clients for 60+ languages.


**Topics:** code-editor, cross-platform, dap, database-client, debugger, desktop-app, developer-tools, git, http-client, ide, intellij, lsp, rust, tauri, terminal


<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="src-tauri/icons/source/openidea-wordmark-dark.svg">
    <img src="src-tauri/icons/source/openidea-wordmark.svg" alt="OpenIDEA" height="56">
  </picture>
</p>

<p align="center">
  The IDE you know, rebuilt in Rust.
</p>

<p align="center">
  English · <a href="README.zh-CN.md">简体中文</a> · <a href="README.tr.md">Türkçe</a> · <a href="README.ru.md">Русский</a> · <a href="README.ja.md">日本語</a>
</p>

<p align="center">
  <a href="https://github.com/l0ng-ai/openidea/releases/latest"><b>Download</b></a>
  &nbsp;·&nbsp;
  <a href="https://openidea.sh">Website</a>
  &nbsp;·&nbsp;
  <a href="https://openidea.sh/en/introduction">Docs</a>
  &nbsp;·&nbsp;
  <a href="#benchmark">Benchmark</a>
  &nbsp;·&nbsp;
  <a href="#plugins">Plugins</a>
  &nbsp;·&nbsp;
  <a href="#community">Community</a>
</p>

https://github.com/user-attachments/assets/234dd54c-1255-4b3a-b35c-533d78d737c0

OpenIDEA brings the IntelliJ IDEA way of working — its keymap, its tool windows,
its search-everything habits — to a native app with a Rust core.

Editor, code insight, debugger, Git, terminal, database and HTTP clients,
for 60+ languages. Builds for macOS, Windows and Linux.

On macOS you can also install it with Homebrew:

```bash
brew install --cask l0ng-ai/tap/openidea
```

## Sponsors

<table>
  <tr>
    <td width="180" align="center"><a href="https://openidea.hualong-ai.com/"><img src=".github/assets/hualong.png" alt="HuaLongAI" width="150"></a></td>
    <td>Thanks to <strong>HuaLongAI</strong> for sponsoring this project!<br>HuaLongAI is a stable, efficient API relay service for Codex, DeepSeek and Claude models, with 100% direct access to official sources, undiluted models and an average SLA above 99.2%. <a href="https://openidea.hualong-ai.com/">Sign up through OpenIDEA to get $2 in free credit.</a></td>
  </tr>
</table>

## Benchmark

Opening [freqtrade](https://github.com/freqtrade/freqtrade) (Python, ~770 files)
with warm caches, median of 5 runs:

|                             | OpenIDEA          | IntelliJ IDEA 2026.2.3 |
| --------------------------- | ----------------- | ---------------------- |
| Window with the project     | **0.9 s**         | 3.1 s                  |
| Ready (CPU settled)         | **1.1 s**         | 13.2 s                 |
| Memory (USS, all processes) | **169 MB**        | 2011 MB                |
| CPU time until ready        | **2.4 s**         | 47.9 s                 |
| Idle CPU                    | **4 %** of a core | 7 % of a core          |
| Quit                        | **0.3 s**         | 5.9 s                  |

A release build of OpenIDEA from `main` and IDEA with default settings and plugins, on
Windows 11, 32-core AMD, 62 GB RAM.
IDEA analyses Python more deeply, so "ready" doesn't mean the same work on
both sides. Both are measured from the outside, the same way: see
[`perf/compare`](perf/compare) to run it on your machine and projects.

## Plugins

Plugins add actions, completion, quick fixes, tool windows, custom editors,
themes, file icons and languages. They run as sandboxed WebAssembly components;
themes, icon themes and languages need no code at all.

Install them from Settings › Plugins, or start your own with
`openidea-plugin new` — see [Writing OpenIDEA plugins](https://openidea.sh/en/plugins).
The plugin API is still a preview.

## Community

- [Discord](https://discord.gg/AsZqMgxZm) — questions, feedback and release news.
- QQ group (ID `959996167`) — scan to join:

  <img src=".github/assets/qq-group-qr.png" alt="OpenIDEA QQ group QR code" width="200">

- WeChat group — scan to join:

  <img src=".github/assets/wechat-group-8.png" alt="WeChat group QR code" width="200">

- Contributing: see [CONTRIBUTING.md](CONTRIBUTING.md) and the [contributor docs](https://openidea.sh/en/contribute/setup).

## License

[Apache 2.0](LICENSE). Bundled third-party assets are listed in [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).

<sub>Not affiliated with JetBrains. IntelliJ IDEA is a trademark of JetBrains s.r.o.</sub>
"""

MDX_DOC = """---
title: "OpenIDEA"
"og:title": "OpenIDEA — Open-Source IDE Built in Rust for 60+ Languages"
sidebarTitle: "Home"
description: "Download OpenIDEA for macOS, Windows and Linux."
---

import { pluginCatalog } from "/snippets/plugin-catalog.jsx";
import { FeaturedPlugins } from "/snippets/marketplace.jsx";

export const Kbd = ({ children }) => <span className="oi-kbd">{children}</span>;

<div className="oi-home">
  <section className="oi-hero">
    <span itemProp="applicationCategory" hidden>DeveloperApplication</span>
    <h1>The IDE you know, <span>rebuilt in Rust.</span></h1>
    <p className="oi-lead">
      <span itemProp="name">OpenIDEA</span> brings familiar IntelliJ IDEA shortcuts, tool windows and
      Search Everywhere to a native desktop app for 60+ languages.
    </p>
    <a href="https://github.com/l0ng-ai/openidea/releases/latest">Free download</a>
    <a href="/en/introduction">Read the docs</a>
    <p><span itemProp="price" hidden>0</span><span hidden>USD</span></p>
  </section>
  <section id="sponsors">
    <h2>Sponsors</h2>
    <p>HuaLongAI is a stable, efficient API relay service for Codex and Claude models.</p>
  </section>
  <section>
    <h2>Features</h2>
    <p>Debugger, test runner, coverage and profiler, each in its own tool window.</p>
    <p>Runs sandboxed WebAssembly plugins from {pluginCatalog.publishers}{" "} publishers.</p>
  </section>
</div>
"""


class FakeRuntime:
    def __init__(self, payload: dict | None = None):
        self.payload = payload or {}
        self.calls: list[tuple[str, dict]] = []

    async def complete_json(self, prompt_key: str, variables: dict):
        self.calls.append((prompt_key, variables))
        return self.payload, None


def _file(path: str, **kwargs) -> MaterialFile:
    content = kwargs.pop("content", "def run():\n    return 1\n")
    return MaterialFile(
        path=path,
        category=kwargs.pop("category", "source"),
        role=kwargs.pop("role", "core_module"),
        module=kwargs.pop("module", path.rsplit("/", 1)[0] if "/" in path else "."),
        language=kwargs.pop("language", "Python"),
        status=kwargs.pop("status", "sampled"),
        content=content,
        original_size=kwargs.pop("original_size", len(content.encode())),
        original_chars=kwargs.pop("original_chars", len(content)),
        allocated_budget=kwargs.pop("allocated_budget", 1200),
        fetched_chars=kwargs.pop("fetched_chars", len(content)),
        kept_chars=kwargs.pop("kept_chars", len(content)),
        truncation_strategy=kwargs.pop("truncation_strategy", "none"),
        failure_reason=kwargs.pop("failure_reason", ""),
        line_count=kwargs.pop("line_count", content.count("\n") + 1 if content else 0),
        symbols=kwargs.pop("symbols", []),
        metadata=kwargs.pop("metadata", {}),
    )


def _openidea_bundle() -> MaterialBundle:
    readme = OPENIDEA_README
    files = [
        MaterialFile(
            path="README.md",
            category="readme",
            role="doc",
            module=".",
            language="markdown",
            status="sampled",
            content=readme,
            original_size=len(readme.encode()),
            original_chars=len(readme),
            allocated_budget=30000,
            fetched_chars=len(readme),
            kept_chars=len(readme),
            truncation_strategy="none",
            line_count=readme.count("\n") + 1,
        ),
        _file(
            "crates/ide-core/src/lib.rs",
            module="crates/ide-core",
            language="Rust",
            content="pub fn index_project() -> usize {\n    42\n}\n",
            symbols=[
                {
                    "name": "index_project",
                    "kind": "function",
                    "line_start": 1,
                    "line_end": 3,
                    "text": "pub fn index_project() -> usize {\n    42\n}\n",
                    "calls": ["build_index", "run"],
                    "importance": 3.0,
                }
            ],
        ),
        _file(
            "crates/ide-core/src/indexer.rs",
            module="crates/ide-core",
            language="Rust",
            content="pub fn build_index() -> usize {\n    7\n}\n",
            status="truncated",
            original_chars=4000,
            fetched_chars=4000,
            kept_chars=30,
            allocated_budget=600,
            truncation_strategy="symbol_selection",
            symbols=[
                {
                    "name": "build_index",
                    "kind": "function",
                    "line_start": 1,
                    "line_end": 3,
                    "text": "pub fn build_index() -> usize {\n    7\n}\n",
                    "calls": [],
                    "importance": 2.0,
                }
            ],
        ),
        _file(
            "src-tauri/src/lib.rs",
            module="src-tauri",
            language="Rust",
            content="pub fn start_app() {}\n",
        ),
        _file(
            "src-tauri/tests/startup.rs",
            category="test",
            role="test",
            module="src-tauri",
            language="Rust",
            content="#[test]\nfn startup_is_fast() {\n    assert!(true);\n}\n",
        ),
        _file(
            "perf/compare/bench.py",
            category="source",
            role="core_module",
            module="perf/compare",
            language="Python",
            content="def bench_startup():\n    return 0.9\n",
        ),
        _file(
            "package.json",
            category="dependency",
            role="dependency",
            module=".",
            language="",
            content='{"name": "openidea", "dependencies": {"react": "^18"}}',
        ),
        # 预算为 0 / 抓取失败 / 过大：绝不能进入有效证据集合
        _file(
            "crates/ide-skip/src/lib.rs",
            module="crates/ide-skip",
            content="pub fn skipped() {}\n",
            status="skipped",
            allocated_budget=0,
            kept_chars=0,
            failure_reason="budget_zero",
            truncation_strategy="skipped",
        ),
        _file(
            "crates/ide-failed/src/lib.rs",
            module="crates/ide-failed",
            content="",
            status="skipped",
            allocated_budget=0,
            kept_chars=0,
            fetched_chars=0,
            failure_reason="fetch_failed",
            truncation_strategy="skipped",
        ),
    ]
    summary = {
        "planned_files": 6,
        "attempted_files": 5,
        "sampled_files": 5,
        "sampled_source_files": 4,
        "sampled_test_files": 1,
        "truncated_files": 1,
        "failed_files": 1,
        "skipped_files": 2,
        "budget_zero_files": 1,
        "total_source_files": 20,
        "tests_discovered": 3,
        "entry_files": 2,
        "tree_truncated": False,
        "modules": [
            {"name": "crates/ide-core", "source_files": 2, "sampled_source_files": 2},
            {"name": "src-tauri", "source_files": 1, "sampled_source_files": 1},
            {"name": "perf/compare", "source_files": 1, "sampled_source_files": 1},
        ],
    }
    return MaterialBundle(
        source_id="src-openidea",
        title="l0ng-ai/openidea",
        url="https://github.com/l0ng-ai/openidea",
        source_type="github",
        author="l0ng-ai",
        description="The IDE you know, rebuilt in Rust.",
        commit_sha="64dc5d50d0b096250ccef0954887fa7c87092813",
        branch="main",
        collected_at="2026-12-22T03:00:00Z",
        content=readme,
        markdown_content=readme,
        files=files,
        repository={
            "project_type": "tauri_hybrid",
            "stacks": ["rust", "node", "tauri"],
            "sampling": {"summary": summary, "budget": {"max_total_chars": 150000}},
            "modules": summary["modules"],
            "structure": {"counts": {"source_files": 20, "test_files": 3, "modules": 3, "entry_files": 2}},
        },
    )


def _store_with_source_and_claims() -> EvidenceStore:
    return EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-0001",
                source_id="s1",
                source_type="github",
                source_url="https://github.com/demo/repo",
                file_path="src/indexer.py",
                commit_sha="abc123",
                content="def build_index():\n    return hnsw_index()",
                claim="源码实现：function build_index（src/indexer.py:1-2）",
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                confidence=0.88,
                verification_status=VerificationStatus.VERIFIED,
                line_range=(1, 2),
                collected_at="2026-12-22T00:00:00Z",
                metadata={"module": "src", "calls": ["hnsw_index"]},
            ),
            EvidenceItem(
                evidence_id="ev-0002",
                source_id="s1",
                source_type="github",
                source_url="https://github.com/demo/repo",
                file_path="tests/test_indexer.py",
                commit_sha="abc123",
                content="def test_build_index():\n    assert build_index() == 7",
                claim="测试代码：function test_build_index（tests/test_indexer.py:1-2）",
                evidence_type=EvidenceType.TEST_EVIDENCE,
                confidence=0.88,
                verification_status=VerificationStatus.VERIFIED,
                line_range=(1, 2),
                collected_at="2026-12-22T00:00:00Z",
                metadata={"module": "tests"},
            ),
            EvidenceItem(
                evidence_id="ev-0003",
                source_id="s1",
                source_type="github",
                source_url="https://github.com/demo/repo",
                file_path="README.md",
                commit_sha="abc123",
                content="项目声称打开项目需要 0.9 秒。",
                claim="项目方声称：项目声称打开项目需要 0.9 秒。",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                confidence=0.6,
                verification_status=VerificationStatus.UNVERIFIED,
                line_range=(3, 3),
                collected_at="2026-12-22T00:00:00Z",
                metadata={"has_metrics": True, "claim_kind": "natural_language"},
            ),
        ],
        coverage=EvidenceCoverage(
            source_count=1,
            evidence_count=3,
            by_type={
                "source_implementation": 1,
                "test_evidence": 1,
                "official_claim": 1,
            },
            by_verification={"verified": 2, "unverified": 1},
            code_file_count=2,
            sampled_source_file_count=1,
            module_count=1,
            test_file_count=1,
            official_claim_count=1,
            verified_count=2,
            unverified_count=1,
            has_source_code=True,
            has_tests=True,
            sampling={
                "total_source_files": 5,
                "sampled_source_files": 1,
                "entry_files": 1,
                "tests_discovered": 1,
                "sampled_files": 2,
                "truncated_files": 0,
                "failed_files": 0,
                "budget_zero_files": 0,
            },
        ),
    )


# ---- README / 文档语义清洗 ----


def test_openidea_readme_claims_are_natural_language_only():
    extraction = extract_readme(OPENIDEA_README, limit=80)
    texts = [claim.text for claim in extraction.claims]
    joined = "\n".join(texts)
    assert any("rebuilt in Rust" in text for text in texts)
    assert any("debugger" in text.lower() for text in texts)
    assert any("Homebrew" in text for text in texts)
    # HTML 标签、图片、徽章、导航、链接、Topics 元数据、赞助/社区/许可全部不进入 claim
    for garbage in (
        "<p",
        "<img",
        "<a href",
        "href=",
        "shields.io",
        "wordmark",
        "Download",
        "Website",
        "English ·",
        "简体中文",
        "Topics:",
        "HuaLongAI",
        "sponsoring",
        "Discord",
        "QQ group",
        "WeChat group",
        "Apache 2.0",
        "brew install",
    ):
        assert garbage not in joined, garbage
    assert "Sponsors" in extraction.excluded_sections
    assert "Community" in extraction.excluded_sections
    assert "License" in extraction.excluded_sections
    assert extraction.skipped_code_lines >= 1
    # 每条 claim 都必须有真实行号与章节
    assert all(claim.line_range[0] >= 1 and claim.line_range[1] >= claim.line_range[0] for claim in extraction.claims)
    assert any(claim.section == "Benchmark" for claim in extraction.claims)


def test_readme_benchmark_table_preserved_as_official_claim_unverified():
    extraction = extract_readme(OPENIDEA_README, limit=80)
    metrics = [claim for claim in extraction.claims if claim.kind == "metric"]
    assert len(metrics) >= 6
    window = next(claim for claim in metrics if "Window with the project" in claim.text)
    assert "0.9 s" in window.text
    assert "3.1 s" in window.text
    memory = next(claim for claim in metrics if "Memory (USS" in claim.text)
    assert "169 MB" in memory.text and "2011 MB" in memory.text
    assert all(claim.has_metrics for claim in metrics)

    store = extract_evidence(MaterialCollection(bundles=[_openidea_bundle()]))
    official = store.of_type(EvidenceType.OFFICIAL_CLAIM)
    perf = [
        item
        for item in official
        if "Window with the project" in item.content and "0.9 s" in item.content
    ]
    assert perf
    item = perf[0]
    assert item.evidence_type == EvidenceType.OFFICIAL_CLAIM
    assert item.verification_status == VerificationStatus.UNVERIFIED
    assert item.claim.startswith("项目方声称")
    assert item.metadata["claim_kind"] == "metric"
    assert item.file_path == "README.md"
    assert item.line_range is not None
    # 官方性能声明绝不能被归类为独立 benchmark / 源码实现证据
    assert item.evidence_type not in (
        EvidenceType.BENCHMARK_EVIDENCE,
        EvidenceType.SOURCE_IMPLEMENTATION,
    )
    assert not any(
        i.evidence_type == EvidenceType.BENCHMARK_EVIDENCE
        and i.file_path == "README.md"
        for i in store.items
    )


def test_mdx_docs_frontmatter_imports_hidden_and_sponsor_are_cleaned():
    extraction = extract_readme(MDX_DOC, limit=40)
    texts = [claim.text for claim in extraction.claims]
    joined = "\n".join(texts)
    assert any("IntelliJ IDEA shortcuts" in text for text in texts)
    assert any("Debugger, test runner" in text for text in texts)
    assert any("publishers" in text for text in texts)
    for garbage in (
        "og:title",
        "sidebarTitle",
        "pluginCatalog",
        "FeaturedPlugins",
        "export const",
        "DeveloperApplication",
        "Free download",
        "Read the docs",
        "0 USD",
        "Sponsors",
        "HuaLongAI",
        "USD",
    ):
        assert garbage not in joined, garbage
    # MDX 内文本定位到具体行而不是整个文件范围
    assert all((claim.line_range[1] - claim.line_range[0]) < 20 for claim in extraction.claims)


# ---- 采样预算与证据集合 ----


def test_budget_zero_and_skipped_files_never_enter_evidence():
    store = extract_evidence(MaterialCollection(bundles=[_openidea_bundle()]))
    paths = {item.file_path for item in store.items}
    assert "crates/ide-skip/src/lib.rs" not in paths
    assert "crates/ide-failed/src/lib.rs" not in paths
    assert "crates/ide-core/src/lib.rs" in paths
    assert "src-tauri/src/lib.rs" in paths
    assert store.coverage.sampling["budget_zero_files"] == 1
    assert store.coverage.sampling["failed_files"] == 1


def test_evidence_types_and_provenance_are_traceable():
    store = extract_evidence(MaterialCollection(bundles=[_openidea_bundle()]))
    types = {item.evidence_type for item in store.items}
    assert {
        EvidenceType.SOURCE_IMPLEMENTATION,
        EvidenceType.TEST_EVIDENCE,
        EvidenceType.BENCHMARK_EVIDENCE,
        EvidenceType.OFFICIAL_CLAIM,
    } <= types
    assert EvidenceType.SOURCE_IMPLEMENTATION in types
    assert store.of_type(EvidenceType.BENCHMARK_EVIDENCE)
    assert store.of_type(EvidenceType.TEST_EVIDENCE)
    for item in store.items:
        assert item.evidence_id.startswith("ev-")
        assert item.source_id == "src-openidea"
        assert item.source_url == "https://github.com/l0ng-ai/openidea"
        assert item.commit_sha == "64dc5d50d0b096250ccef0954887fa7c87092813"
        assert item.collected_at == "2026-12-22T03:00:00Z"
        assert item.content and item.claim
        if item.evidence_type in (
            EvidenceType.SOURCE_IMPLEMENTATION,
            EvidenceType.TEST_EVIDENCE,
            EvidenceType.BENCHMARK_EVIDENCE,
        ):
            assert item.file_path and item.line_range
    partial = [i for i in store.items if i.file_path == "crates/ide-core/src/indexer.rs"]
    assert partial and all(i.verification_status == VerificationStatus.PARTIAL for i in partial)
    full = [i for i in store.items if i.file_path == "crates/ide-core/src/lib.rs"]
    assert full and any(i.verification_status == VerificationStatus.VERIFIED for i in full)


def test_coverage_counts_only_real_sampled_source_files():
    store = extract_evidence(MaterialCollection(bundles=[_openidea_bundle()]))
    cov = store.coverage
    # 4 个真实 source 文件（ide-core/lib.rs, ide-core/indexer.rs, src-tauri/lib.rs, perf/compare/bench.py）
    assert cov.sampled_source_file_count == 4
    assert cov.code_file_count == 5  # + 1 个测试文件
    assert cov.test_file_count == 1
    assert cov.has_source_code is True
    assert cov.has_tests is True
    assert cov.has_benchmark is True
    assert cov.sampling["sampled_source_files"] == 4
    assert cov.module_count >= 3
    # 官方声明全部 unverified
    official = store.of_type(EvidenceType.OFFICIAL_CLAIM)
    assert official and all(
        item.verification_status == VerificationStatus.UNVERIFIED for item in official
    )
    assert cov.official_claim_count == len(official)


class _FakeClient:
    def __init__(self, responses: dict[str, str | Exception]):
        self.responses = responses

    async def get_blob_content(self, owner, repo, branch, path, max_chars=12000):
        value = self.responses[path]
        if isinstance(value, Exception):
            raise value
        return value[:max_chars]


async def test_sampler_records_explicit_budget_truncation_and_failures():
    limits = {
        **DEFAULT_LIMITS,
        "source_fetch_max_chars": 1000,
        "max_file_size_bytes": 1000,
        "source_file_max_chars": 200,
        "min_file_budget_chars": 50,
    }
    long_source = "def alpha():\n    return 1\n\n" * 60
    plan = [
        PlanItem(path="src/long.py", category="source", role="core_module", module="src", size=900, language="Python", importance=3.0, allocated_budget=200),
        PlanItem(path="src/zero.py", category="source", role="core_module", module="src", size=300, language="Python", importance=2.0, allocated_budget=0),
        PlanItem(path="src/huge.py", category="source", role="core_module", module="src", size=5000, language="Python", importance=2.0, allocated_budget=200),
        PlanItem(path="src/fail.py", category="source", role="core_module", module="src", size=300, language="Python", importance=2.0, allocated_budget=200),
        PlanItem(path="src/empty.py", category="source", role="core_module", module="src", size=10, language="Python", importance=1.0, allocated_budget=200),
        PlanItem(path="docs/guide.md", category="doc", role="doc", module="docs", size=800, language="Markdown", importance=1.0, allocated_budget=100),
    ]
    client = _FakeClient(
        {
            "src/long.py": long_source,
            "src/empty.py": "   \n",
            "docs/guide.md": "Guide " * 60,
        }
    )
    warnings: list[str] = []
    records = await sample_plan_files(
        client,
        owner="o",
        repo="r",
        branch="main",
        plan=plan,
        limits=limits,
        warnings=warnings,
    )
    by_path = {record.path: record for record in records}
    assert set(by_path) == {item.path for item in plan}

    zero = by_path["src/zero.py"]
    assert zero.allocated_budget == 0
    assert zero.status == "skipped"
    assert zero.failure_reason == "budget_zero"
    assert zero.usable is False
    assert zero.content == ""

    huge = by_path["src/huge.py"]
    assert huge.failure_reason == "file_too_large"
    assert huge.usable is False

    failed = by_path["src/fail.py"]
    assert failed.failure_reason == "fetch_failed"
    assert failed.usable is False

    empty = by_path["src/empty.py"]
    assert empty.failure_reason == "empty_content"
    assert empty.usable is False

    long_record = by_path["src/long.py"]
    assert long_record.original_size == 900
    assert long_record.allocated_budget == 200
    assert long_record.fetched_chars == len(long_source[: min(1000, max(3000, 200 * 4))])
    assert long_record.kept_chars == len(long_record.content)
    assert long_record.kept_chars <= 200
    assert long_record.truncation_strategy in ("symbol_selection", "head_truncate", "none")
    assert long_record.status in ("sampled", "truncated")
    assert long_record.usable is True

    doc = by_path["docs/guide.md"]
    assert doc.allocated_budget == 100
    assert doc.kept_chars == 100
    assert doc.truncation_strategy == "head_truncate"
    assert doc.status == "truncated"
    assert doc.usable is True


def test_cross_file_call_relationships_filter_generic_and_prefer_same_module():
    records = [
        _file(
            "src/a.py",
            content="def caller():\n    run()\n    helper()\n",
            symbols=[
                {"name": "caller", "kind": "function", "line_start": 1, "line_end": 3, "calls": ["run", "helper"], "text": "def caller(): pass"}
            ],
        ),
        _file(
            "src/b.py",
            content="def helper():\n    return 1\n",
            symbols=[{"name": "helper", "kind": "function", "line_start": 1, "line_end": 2, "text": "def helper(): pass"}],
        ),
        _file(
            "other/c.py",
            content="def helper():\n    return 2\n",
            symbols=[{"name": "helper", "kind": "function", "line_start": 5, "line_end": 6, "text": "def helper(): pass"}],
        ),
    ]
    edges = cross_file_call_relationships(records)
    assert edges
    assert all(edge["callee"] != "run" for edge in edges)
    helper_edges = [edge for edge in edges if edge["callee"] == "helper"]
    assert helper_edges and helper_edges[0]["callee_file"] == "src/b.py"
    assert all(edge["caller_file"] == "src/a.py" for edge in helper_edges)


# ---- 研究状态 ----


def _coverage(**kwargs) -> EvidenceCoverage:
    base = {
        "evidence_count": 3,
        "code_file_count": 2,
        "module_count": 1,
        "test_file_count": 1,
        "official_claim_count": 0,
        "sampling": {
            "total_source_files": 2,
            "sampled_source_files": 2,
            "entry_files": 1,
            "tests_discovered": 1,
            "sampled_files": 3,
            "truncated_files": 0,
            "failed_files": 0,
            "budget_zero_files": 0,
            "tree_truncated": False,
        },
    }
    base.update(kwargs)
    return EvidenceCoverage(**base)


def test_research_status_complete_partial_degraded_failed():
    status, reasons = assess_research_status(_coverage())
    assert status == ResearchStatus.COMPLETE
    assert reasons

    status, reasons = assess_research_status(
        _coverage(sampling={**_coverage().sampling, "truncated_files": 2, "tree_truncated": True})
    )
    assert status == ResearchStatus.PARTIAL
    assert any("截断" in reason for reason in reasons)
    assert any("目录树" in reason for reason in reasons)

    status, reasons = assess_research_status(
        _coverage(code_file_count=0, module_count=0, official_claim_count=4, sampling={})
    )
    assert status == ResearchStatus.DEGRADED
    assert any("不代表项目没有实现" in reason for reason in reasons)
    assert any("官方声明" in reason for reason in reasons)

    status, reasons = assess_research_status(
        _coverage(evidence_count=0, code_file_count=0, module_count=0, sampling={})
    )
    assert status == ResearchStatus.FAILED
    assert reasons


# ---- 按文章类型输出研究结果 ----


async def test_research_areas_depend_on_article_type():
    project_keys = [
        key for key, _label, _q in ARTICLE_TYPE_RESEARCH_AREAS["project_recommendation"]
    ]
    deep_keys = [key for key, _label, _q in ARTICLE_TYPE_RESEARCH_AREAS["deep_analysis"]]
    assert project_keys == [
        "positioning",
        "pain_points",
        "core_highlights",
        "comparison_data",
        "getting_started",
        "limitations",
    ]
    assert deep_keys == [
        "architecture",
        "implementation",
        "call_chains",
        "tests",
        "performance",
        "limitations",
    ]
    assert set(project_keys) != set(deep_keys)

    store = _store_with_source_and_claims()
    runtime = FakeRuntime(
        {
            "findings": [
                {
                    "area": "positioning",
                    "claim": "README 声称打开项目需要 0.9 秒",
                    "evidence_ids": ["ev-0003"],
                    "kind": "official_claim",
                }
            ],
            "unknowns": [],
        }
    )
    project_inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材", article_type=ArticleType.PROJECT_RECOMMENDATION, target_words=800
            ),
            "evidence_store": store,
        }
    )
    project_report = await ResearchAnalysisStage().run(project_inputs, runtime)
    assert project_report.article_type == "project_recommendation"
    assert project_report.required_areas == project_keys
    assert {area.key for area in project_report.areas} == set(project_keys)
    assert any(f.kind == "official_claim" for f in project_report.findings)

    deep_runtime = FakeRuntime(
        {
            "findings": [
                {
                    "area": "implementation",
                    "claim": "源码中存在 build_index 实现",
                    "evidence_ids": ["ev-0001"],
                    "kind": "source_finding",
                }
            ],
            "unknowns": [],
        }
    )
    deep_inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材", article_type=ArticleType.DEEP_ANALYSIS, target_words=800
            ),
            "evidence_store": store,
        }
    )
    deep_report = await ResearchAnalysisStage().run(deep_inputs, deep_runtime)
    assert deep_report.article_type == "deep_analysis"
    assert deep_report.required_areas == deep_keys
    assert {area.key for area in deep_report.areas} == set(deep_keys)
    assert any(f.kind == "source_finding" for f in deep_report.findings)


async def test_research_analysis_degrades_without_source_and_never_fabricates():
    # 只有官方声明的证据仓库：没有任何源码文件/模块
    official_only = EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-0001",
                source_id="s1",
                source_type="github",
                source_url="https://github.com/demo/repo",
                file_path="README.md",
                content="The IDE you know, rebuilt in Rust.",
                claim="项目方声称：The IDE you know, rebuilt in Rust.",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                verification_status=VerificationStatus.UNVERIFIED,
                line_range=(3, 3),
                collected_at="2026-12-22T00:00:00Z",
            )
        ],
        coverage=EvidenceCoverage(
            source_count=1,
            evidence_count=1,
            by_type={"official_claim": 1},
            by_verification={"unverified": 1},
            official_claim_count=1,
            unverified_count=1,
        ),
    )
    runtime = FakeRuntime({"findings": [{"area": "positioning", "claim": "伪造实现", "evidence_ids": ["ev-0001"], "kind": "source_finding"}]})
    inputs = StageInputView(
        {
            "task_config": TaskConfig(manual_text="素材", target_words=800),
            "evidence_store": official_only,
        }
    )
    report = await ResearchAnalysisStage().run(inputs, runtime)
    assert runtime.calls == []
    assert report.status == ResearchStatus.DEGRADED
    assert report.findings == []
    assert any("降级" in item or "不代表项目没有实现" in item for item in report.unknowns)
    assert report.readme_claims
    assert all(claim.status == "official_only" for claim in report.readme_claims)
    area_status = {area.key: area.status for area in report.areas}
    assert "supported" not in area_status.values()
    assert area_status["positioning"] == "official_only"
    assert area_status["core_highlights"] == "unknown"

    # 完全没有证据：研究失败
    empty_runtime = FakeRuntime()
    empty_inputs = StageInputView(
        {
            "task_config": TaskConfig(manual_text="素材"),
            "evidence_store": EvidenceStore(items=[], coverage=EvidenceCoverage()),
        }
    )
    failed = await ResearchAnalysisStage().run(empty_inputs, empty_runtime)
    assert failed.status == ResearchStatus.FAILED
    assert empty_runtime.calls == []
    assert failed.findings == []

    # 只有用户手动素材：降级，只能作为用户观察引用
    manual_store = extract_evidence(
        MaterialCollection(manual=ManualMaterial(title="体验", text="我实际部署后发现索引构建耗时明显偏高，需要优化。"))
    )
    manual_runtime = FakeRuntime()
    manual_report = await ResearchAnalysisStage().run(
        StageInputView(
            {
                "task_config": TaskConfig(manual_text="体验", target_words=600),
                "evidence_store": manual_store,
            }
        ),
        manual_runtime,
    )
    assert manual_runtime.calls == []
    assert manual_report.status == ResearchStatus.DEGRADED
    assert manual_report.findings == []


async def test_findings_cannot_promote_official_claim_or_invent_evidence():
    store = _store_with_source_and_claims()
    runtime = FakeRuntime(
        {
            "findings": [
                {
                    "area": "implementation",
                    "claim": "README 说 0.9 秒，所以系统实测打开项目 0.9 秒",
                    "evidence_ids": ["ev-0003"],
                    "kind": "source_finding",
                },
                {
                    "area": "implementation",
                    "claim": "引用不存在的证据",
                    "evidence_ids": ["ev-9999"],
                    "kind": "source_finding",
                },
                {
                    "area": "tests",
                    "claim": "测试覆盖了 build_index",
                    "evidence_ids": ["ev-0002"],
                    "kind": "source_finding",
                },
                {
                    "area": "implementation",
                    "claim": "推断项目可能支持分布式索引",
                    "evidence_ids": ["ev-0001"],
                    "kind": "inference",
                    "confidence": 0.95,
                },
            ]
        }
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材", article_type=ArticleType.DEEP_ANALYSIS, target_words=800
            ),
            "evidence_store": store,
        }
    )
    report = await ResearchAnalysisStage().run(inputs, runtime)
    by_claim = {finding.claim: finding for finding in report.findings}
    assert "引用不存在的证据" not in by_claim
    # README 声明被强行标成 source_finding → 降级为 official_claim
    official_finding = by_claim["README 说 0.9 秒，所以系统实测打开项目 0.9 秒"]
    assert official_finding.kind == "official_claim"
    assert official_finding.evidence_ids == ["ev-0003"]
    assert official_finding.confidence <= 0.6
    # 引用测试证据却声明 source_finding → 纠正为 test_finding
    assert by_claim["测试覆盖了 build_index"].kind == "test_finding"
    # inference 置信度上限 0.45
    inference = by_claim["推断项目可能支持分布式索引"]
    assert inference.kind == "inference"
    assert inference.confidence <= 0.45
    # 官方声明评估保留原始 unverified 证据引用
    assert any(
        claim.official_evidence_id == "ev-0003" for claim in report.readme_claims
    )
    # 所有 finding 引用的 evidence_id 都必须真实存在
    known = {item.evidence_id for item in store.items}
    assert all(
        evidence_id in known
        for finding in report.findings
        for evidence_id in finding.evidence_ids
    )


def test_assess_research_areas_marks_official_only_and_unknown():
    store = _store_with_source_and_claims()
    areas = assess_research_areas(store, ArticleType.PROJECT_RECOMMENDATION, [])
    by_key = {area.key: area for area in areas}
    # 安装和使用只有官方声明/无源码命中 → 只能是 official_only 或 unknown
    assert by_key["getting_started"].status in ("official_only", "unknown")
    # 对比/性能数据：官方 0.9 秒声明保留但标注为 official_only（unverified）
    assert by_key["comparison_data"].status == "official_only"
    assert "ev-0003" in by_key["comparison_data"].evidence_ids
    assert by_key["comparison_data"].note
    # 没有源码证据的维度不允许伪造 supported
    assert by_key["pain_points"].status in ("official_only", "unknown")


async def test_outline_stage_rejects_fabricated_evidence_ids():
    store = _store_with_source_and_claims()
    runtime = FakeRuntime(
        {
            "title": "OpenIDEA 深度解析",
            "sections": [
                {
                    "section_title": "总体架构",
                    "section_role": "architecture_overview",
                    "reader_question": "系统由哪些模块组成？",
                    "key_message": "模块划分与协作关系",
                    "evidence_ids": ["ev-0001", "ev-fake"],
                    "writing_direction": "引用真实模块",
                    "estimated_words": 150,
                },
                {
                    "section_title": "核心机制与实现",
                    "section_role": "implementation_mechanism",
                    "reader_question": "核心机制如何实现？",
                    "key_message": "build_index 的关键实现",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "引用源码位置",
                    "estimated_words": 150,
                },
                {
                    "section_title": "设计取舍与局限",
                    "section_role": "tradeoffs_limitations",
                    "reader_question": "设计代价是什么？",
                    "key_message": "取舍与边界",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "有依据地讨论局限",
                    "estimated_words": 150,
                },
                {
                    "section_title": "结论与适用边界",
                    "section_role": "conclusion",
                    "reader_question": "最终结论是什么？",
                    "key_message": "结论强度与证据匹配",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "明确适用范围",
                    "estimated_words": 150,
                },
            ],
        }
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材", article_type=ArticleType.DEEP_ANALYSIS, target_words=600
            ),
            "evidence_store": store,
            "research_report": ResearchReport(status=ResearchStatus.COMPLETE, findings=[]),
            "editorial_brief": EditorialBrief(
                target_reader="r",
                reader_problem="p",
                reader_payoff="v",
                core_message="m",
                article_angle="a",
                hook="h",
            ),
        }
    )
    from mediaflow.generation.stages.planning import OutlineGenerationStage

    outline = await OutlineGenerationStage().run(inputs, runtime)
    assert outline.sections[0].evidence_ids == ["ev-0001"]


def test_performance_area_requires_benchmark_not_keyword_in_source():
    store = _store_with_source_and_claims()
    items = [
        *store.items,
        EvidenceItem(
            evidence_id="ev-0004",
            source_id="s1",
            source_type="github",
            source_url="https://github.com/demo/repo",
            file_path="src/memory.rs",
            commit_sha="abc123",
            content="pub mod memory;\npub fn alloc_cpu() {}\n",
            claim="源码文件 src/memory.rs",
            evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
            confidence=0.88,
            verification_status=VerificationStatus.VERIFIED,
            line_range=(1, 2),
            collected_at="2026-12-22T00:00:00Z",
            metadata={"module": "src"},
        ),
    ]
    enriched = store.model_copy(update={"items": items})
    areas = assess_research_areas(enriched, ArticleType.PROJECT_RECOMMENDATION, [])
    by_key = {area.key: area for area in areas}
    # 源码里出现 memory/cpu 标识符不构成性能证据，仍只能是 official_only
    assert by_key["comparison_data"].status == "official_only"
    assert "ev-0004" not in by_key["comparison_data"].evidence_ids
    assert "ev-0003" in by_key["comparison_data"].evidence_ids
    assert by_key["comparison_data"].note
