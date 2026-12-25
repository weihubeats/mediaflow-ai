"""Research Engine 升级验收：可追溯来源、采样绑定、结构化缺口与文章类型化研究任务。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from mediaflow.evidence import (
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
    extract_evidence,
)
from mediaflow.generation.context import StageInputView
from mediaflow.generation.schemas import ArticleType, TaskConfig
from mediaflow.generation.stages.planning import ResearchAnalysisStage
from mediaflow.materials.models import MaterialBundle, MaterialCollection, MaterialFile
from mediaflow.research import (
    attach_reference_section,
    build_research_citations,
    build_research_gaps,
    build_research_tasks,
    strategy_for_article_type,
)
from mediaflow.research.engine import (
    render_research_gaps,
    undeclared_source_paths,
)

README = """# demo/cache

## Features

- 支持 LRU 缓存加速读取
- 支持分布式缓存节点

## Performance

- 缓存读取性能提升 50%
"""


def _file(path: str, content: str, *, category: str = "source", role: str = "core_module") -> MaterialFile:
    return MaterialFile(
        path=path,
        category=category,
        role=role,
        module=path.rsplit("/", 1)[0] if "/" in path else ".",
        language="Python",
        status="sampled",
        content=content,
        original_size=len(content.encode()),
        original_chars=len(content),
        allocated_budget=1200,
        fetched_chars=len(content),
        kept_chars=len(content),
        truncation_strategy="none",
        line_count=len(content.splitlines()),
    )


def _bundle(*, files: list[MaterialFile] | None = None, readme: str = README) -> MaterialBundle:
    sampled_files = list(files or [])
    summary = {
        "planned_files": len(sampled_files) or 1,
        "attempted_files": len(sampled_files) or 1,
        "sampled_files": len(sampled_files) or 1,
        "sampled_source_files": len(sampled_files) or 1,
        "sampled_test_files": sum(1 for f in sampled_files if f.category == "test"),
        "truncated_files": 0,
        "failed_files": 0,
        "skipped_files": 0,
        "budget_zero_files": 0,
        "total_source_files": max(3, len(sampled_files) or 1),
        "tests_discovered": sum(1 for f in sampled_files if f.category == "test"),
        "entry_files": 1,
        "tree_truncated": False,
        "modules": [{"name": "src", "source_files": 2, "sampled_source_files": 2}],
    }
    return MaterialBundle(
        source_id="src-cache",
        title="demo/cache",
        url="https://github.com/demo/cache",
        source_type="github",
        author="demo",
        description="LRU cache demo",
        commit_sha="abc123def456",
        branch="main",
        collected_at="2026-12-22T03:00:00Z",
        content=readme,
        markdown_content=readme,
        files=sampled_files,
        repository={
            "project_type": "library",
            "stacks": ["python"],
            "sampling": {"summary": summary},
            "modules": summary["modules"],
            "structure": {"counts": {"source_files": 3, "test_files": 1, "modules": 1, "entry_files": 1}},
        },
    )


def _source_store(*, with_ghost: bool = False) -> EvidenceStore:
    files = [
        _file(
            "src/cache.py",
            "class LRUCache:\n    def get(self, key):\n        return self._store.get(key)\n",
        ),
        _file(
            "tests/test_cache.py",
            "def test_lru_cache():\n    assert LRUCache().get('a') is None\n",
            category="test",
            role="test",
        ),
    ]
    store = extract_evidence(MaterialCollection(bundles=[_bundle(files=files)]))
    if with_ghost:
        ghost = EvidenceItem(
            evidence_id="ev-ghost",
            source_id="src-cache",
            source_type="github",
            source_url="https://github.com/demo/cache",
            file_path="src/does_not_exist.py",
            content="def ghost():\n    return '分布式高并发锁'\n",
            claim="源码实现：function ghost（src/does_not_exist.py:1-2）",
            evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
            confidence=0.9,
            verification_status=VerificationStatus.VERIFIED,
            line_range=(1, 2),
            collected_at="2026-12-22T03:00:00Z",
        )
        return store.model_copy(update={"items": [*store.items, ghost]})
    return store


def _readme_store() -> EvidenceStore:
    return extract_evidence(MaterialCollection(bundles=[_bundle(files=[], readme=README)]))


class RecordingRuntime:
    def __init__(self, payload: dict | None = None):
        self.payload = payload or {"findings": [], "unknowns": []}
        self.calls: list[tuple[str, dict]] = []

    async def complete_json(self, prompt_key: str, variables: dict):
        self.calls.append((prompt_key, dict(variables)))
        return self.payload, None


def _inputs(store: EvidenceStore, article_type: ArticleType) -> StageInputView:
    return StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材",
                article_type=article_type,
                target_words=800,
            ),
            "evidence_store": store,
        }
    )


def _item(store: EvidenceStore, evidence_type: EvidenceType, file_path: str) -> EvidenceItem:
    matches = [
        item
        for item in store.items
        if item.evidence_type == evidence_type and item.file_path == file_path
    ]
    # 项目定位条目是合成的首屏摘要（没有真实行号），这里优先取带行号锚点的真实声明条目
    return next((item for item in matches if item.line_range), matches[0])


async def test_readme_claims_never_upgrade_to_source_verification():
    store = _source_store()
    official = _item(store, EvidenceType.OFFICIAL_CLAIM, "README.md")
    source = _item(store, EvidenceType.SOURCE_IMPLEMENTATION, "src/cache.py")

    assert official.verification_status == VerificationStatus.UNVERIFIED
    assert official.source_type == "github"
    assert official.citation_url.startswith(
        "https://github.com/demo/cache/blob/abc123def456/README.md#L"
    )
    assert official.coverage_scope
    assert official.public_citation_allowed is True
    assert source.citation_url.startswith(
        "https://github.com/demo/cache/blob/abc123def456/src/cache.py#L1-L3"
    )
    assert source.source_url == "https://github.com/demo/cache"

    runtime = RecordingRuntime(
        {
            "findings": [
                {
                    "area": "core_highlights",
                    "claim": "项目支持 LRU 缓存加速读取",
                    "evidence_ids": [official.evidence_id],
                    "kind": "source_finding",
                    "confidence": 0.95,
                },
                {
                    "area": "core_highlights",
                    "claim": "源码中存在 LRUCache.get 实现",
                    "evidence_ids": [source.evidence_id],
                    "kind": "source_finding",
                    "confidence": 0.9,
                },
            ],
            "unknowns": [],
        }
    )
    report = await ResearchAnalysisStage().run(
        _inputs(store, ArticleType.PROJECT_RECOMMENDATION), runtime
    )
    official_findings = [f for f in report.findings if official.evidence_id in f.evidence_ids]
    assert official_findings
    assert all(f.kind == "official_claim" for f in official_findings)
    assert all(f.confidence <= 0.6 for f in official_findings)
    assert any(f.kind == "source_finding" for f in report.findings)
    # 官方声明在报告与证据存储中始终保持 unverified，没有被模型输出升级
    assert _item(store, EvidenceType.OFFICIAL_CLAIM, "README.md").verification_status == (
        VerificationStatus.UNVERIFIED
    )
    # 引用列表保留原始 URL 与 GitHub 行号定位链接
    by_id = {c.evidence_id: c for c in report.citations}
    assert by_id[official.evidence_id].source_url == "https://github.com/demo/cache"
    assert by_id[official.evidence_id].url == official.citation_url
    assert by_id[source.evidence_id].file_path == "src/cache.py"


def test_source_evidence_binds_actual_sampled_file():
    store = _source_store()
    source = _item(store, EvidenceType.SOURCE_IMPLEMENTATION, "src/cache.py")
    assert source.file_path in store.coverage.sampled_file_paths
    assert store.has_sampled_path("src/cache.py")
    assert source.line_range == (1, 3)
    assert source.coverage_scope
    assert source.updated_at

    with pytest.raises(ValidationError):
        EvidenceItem(
            evidence_id="ev-invalid",
            source_id="s1",
            source_url="https://github.com/demo/cache",
            content="def x(): pass",
            claim="源码实现",
            evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
            verification_status=VerificationStatus.VERIFIED,
        )


async def test_insufficient_sampling_returns_explicit_gaps_and_not_to_publish():
    store = _readme_store()
    runtime = RecordingRuntime()
    report = await ResearchAnalysisStage().run(
        _inputs(store, ArticleType.DEEP_ANALYSIS), runtime
    )
    assert report.status.value == "degraded"
    assert runtime.calls == []  # 降级时不调用模型编造实现结论
    assert report.gaps
    kinds = {gap.kind for gap in report.gaps}
    assert "missing_evidence" in kinds or "official_only" in kinds
    assert report.not_to_publish
    assert report.citations
    assert all(c.public_citation_allowed for c in report.citations)
    rendered = render_research_gaps(report)
    assert "研究缺口" in rendered
    assert "不应写成确定性结论" in rendered
    # 缺口包含具体问题和可执行 action，能反馈给 Editorial Planning
    assert all(gap.question and gap.action for gap in report.gaps)
    assert report.required_areas
    assert report.tasks
    assert report.strategy_mode
    assert report.research_depth


def test_different_article_types_produce_different_research_tasks():
    store = _source_store()
    strategies = {
        article_type: strategy_for_article_type(article_type)
        for article_type in (
            "project_recommendation",
            "technical_tutorial",
            "deep_analysis",
            "comparison",
        )
    }
    questions = {
        key: tuple(task.question for task in strategy.tasks)
        for key, strategy in strategies.items()
    }
    assert len(set(questions.values())) == 4
    tutorial_areas = {task.area for task in strategies["technical_tutorial"].tasks}
    assert "implementation" in tutorial_areas
    assert "call_chains" in tutorial_areas
    assert any("核心实现" in q or "源码" in q for q in questions["technical_tutorial"])
    assert any("设计取舍" in q or "竞争方案" in q or "未来风险" in q for q in questions["deep_analysis"])
    assert any("替代方案" in q or "门槛" in q for q in questions["project_recommendation"])
    assert any("口径" in q or "不可直接比较" in q for q in questions["comparison"])
    assert {s.mode for s in strategies.values()} >= {"decision_mixed", "practical_mixed", "source_deep", "comparison_mixed"}

    # 预算不同：项目推荐允许更少源码模块，深度分析相对更多
    assert strategies["project_recommendation"].module_budget == 2
    assert strategies["deep_analysis"].module_budget == 6
    tasks = build_research_tasks(store, strategies["deep_analysis"], topic_text="LRU cache")
    assert any(task.candidate_modules for task in tasks)
    assert any(task.candidate_evidence_ids for task in tasks)
    assert all(task.why_it_matters for task in tasks)


async def test_source_url_is_traceable_from_evidence_store_to_final_article(
    client, app, scripted_provider
):
    from tests.test_generation_pipeline import _insert_source, wait_job

    source_id = await _insert_source(app)
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "article_type": "project_recommendation",
            "source_ids": [source_id],
            "target_words": 600,
            "platform": "generic",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")

    evidence = job["artifacts"]["evidence_extraction"]
    report = job["artifacts"]["research_analysis"]
    source_ev = next(
        item
        for item in evidence["items"]
        if item["evidence_type"] == "source_implementation"
        and item["file_path"] == "src/engine.py"
    )
    readme_ev = next(
        item for item in evidence["items"] if item["evidence_type"] == "official_claim"
    )
    assert source_ev["citation_url"].startswith("https://github.com/demo/")
    assert "/src/engine.py#L1-L" in source_ev["citation_url"]
    assert source_ev["source_url"] == evidence["items"][0]["source_url"]
    assert readme_ev["verification_status"] == "unverified"
    assert any(c["evidence_id"] == source_ev["evidence_id"] for c in report["citations"])

    article = (await client.get(f"/api/v1/articles/{job['article_id']}")).json()
    content = job["final_article"]["content"]
    assert article["content"] == content
    assert "## 参考来源" in content
    # 默认 auto 策略：GitHub 仓库折叠成一条仓库主页链接，不再逐条列 blob 行号
    assert "https://github.com/demo/" in content
    assert "/src/engine.py#L1-L" not in content
    assert content.count("](https://github.com/") == 1
    # 引用来源使用真实证据 URL，没有编造相对路径/空链接
    refs = content.split("## 参考来源", 1)[1]
    assert "](http" in refs
    assert "]()" not in refs


async def test_nonexistent_source_path_cannot_become_verified_fact():
    store = _source_store(with_ghost=True)
    ghost = _item(store, EvidenceType.SOURCE_IMPLEMENTATION, "src/does_not_exist.py")
    assert ghost.evidence_id not in store.by_id() or not store.has_sampled_path(ghost.file_path)
    assert undeclared_source_paths({"source_path": "src/does_not_exist.py"}, store)
    assert store.source_evidence()
    assert all(item.file_path != "src/does_not_exist.py" for item in store.source_evidence())

    runtime = RecordingRuntime(
        {
            "findings": [
                {
                    "area": "core_highlights",
                    "claim": "项目实现了不存在的 ghost 函数",
                    "evidence_ids": [ghost.evidence_id],
                    "kind": "source_finding",
                },
                {
                    "area": "core_highlights",
                    "claim": "项目实现了不存在的 ghost 函数",
                    "evidence_ids": [
                        _item(store, EvidenceType.SOURCE_IMPLEMENTATION, "src/cache.py").evidence_id
                    ],
                    "source_path": "src/does_not_exist.py",
                    "kind": "source_finding",
                },
            ],
            "unknowns": [],
        }
    )
    report = await ResearchAnalysisStage().run(
        _inputs(store, ArticleType.DEEP_ANALYSIS), runtime
    )
    assert not any(
        "ghost" in finding.claim and finding.kind in ("source_finding", "test_finding")
        for finding in report.findings
    )
    assert all(gap.should_not_publish or gap.kind for gap in report.gaps)


def test_reference_section_preserves_official_and_third_party_urls():
    store = EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-doc",
                source_id="s-doc",
                source_type="official_docs",
                source_url="https://docs.example.com/cache/guide",
                content="官方文档说明 LRU 缓存的行为与配置方式。",
                claim="项目方声称：官方文档说明 LRU 缓存行为",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                verification_status=VerificationStatus.UNVERIFIED,
                collected_at="2026-12-22T00:00:00Z",
            ),
            EvidenceItem(
                evidence_id="ev-third",
                source_id="s-third",
                source_type="third_party",
                source_url="https://blog.thirdparty.dev/reviews/cache",
                content="第三方评测认为该缓存实现结构清晰。",
                claim="第三方来源：缓存实现结构清晰",
                evidence_type=EvidenceType.EXTERNAL_EVIDENCE,
                verification_status=VerificationStatus.PARTIAL,
                collected_at="2026-12-22T00:00:00Z",
            ),
            EvidenceItem(
                evidence_id="ev-src",
                source_id="s-src",
                source_type="github",
                source_url="https://github.com/demo/cache",
                file_path="src/cache.py",
                commit_sha="main",
                content="class LRUCache:\n    pass\n",
                claim="源码实现：class LRUCache（src/cache.py:1-2）",
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                verification_status=VerificationStatus.VERIFIED,
                line_range=(1, 2),
                collected_at="2026-12-22T00:00:00Z",
            ),
        ]
    )
    citations = {c.evidence_id: c for c in build_research_citations(store)}
    assert citations["ev-doc"].url == "https://docs.example.com/cache/guide"
    assert citations["ev-third"].url == "https://blog.thirdparty.dev/reviews/cache"
    assert citations["ev-src"].url == (
        "https://github.com/demo/cache/blob/main/src/cache.py#L1-L2"
    )
    assert citations["ev-src"].source_url == "https://github.com/demo/cache"
    assert all(c.public_citation_allowed for c in citations.values())

    body = "正文引用缓存实现。\n\n## 参考来源\n\n- [官方文档](https://docs.example.com/cache/guide)\n"
    merged = attach_reference_section(
        body, store, evidence_ids=["ev-doc", "ev-third", "ev-src"]
    )
    assert merged.count("## 参考来源") == 1
    assert "https://docs.example.com/cache/guide" in merged
    assert "https://blog.thirdparty.dev/reviews/cache" in merged
    # auto 策略：GitHub 只保留一条仓库主页链接，不展开 blob 行号
    assert "https://github.com/demo/cache" in merged
    assert "blob" not in merged
    # 已存在的同一 URL 不重复追加
    assert merged.count("https://docs.example.com/cache/guide") == 1

    detailed = attach_reference_section(
        body, store, evidence_ids=["ev-doc", "ev-third", "ev-src"], policy="detailed"
    )
    assert "https://github.com/demo/cache/blob/main/src/cache.py#L1-L2" in detailed


async def test_unsupported_technical_principle_not_written_as_certain_conclusion():
    store = _source_store()
    source = _item(store, EvidenceType.SOURCE_IMPLEMENTATION, "src/cache.py")
    runtime = RecordingRuntime(
        {
            "findings": [
                {
                    "area": "implementation",
                    "claim": "项目底层采用一致性哈希实现分布式缓存",
                    "evidence_ids": [],
                    "kind": "source_finding",
                    "confidence": 0.99,
                },
                {
                    "area": "implementation",
                    "claim": "源码只展示单进程 LRU 读取，未见分布式实现",
                    "evidence_ids": [source.evidence_id],
                    "kind": "inference",
                    "confidence": 0.95,
                },
                {
                    "area": "architecture",
                    "claim": "README 声称支持分布式缓存节点",
                    "evidence_ids": [
                        _item(store, EvidenceType.OFFICIAL_CLAIM, "README.md").evidence_id
                    ],
                    "kind": "official_claim",
                },
            ],
            "unknowns": ["无法确认分布式缓存的具体实现方式"],
        }
    )
    report = await ResearchAnalysisStage().run(
        _inputs(store, ArticleType.DEEP_ANALYSIS), runtime
    )
    assert not any("一致性哈希" in finding.claim for finding in report.findings)
    inference = [f for f in report.findings if f.kind == "inference"]
    assert inference and all(f.confidence <= 0.45 for f in inference)
    official = [f for f in report.findings if f.kind == "official_claim"]
    assert official and all(f.confidence <= 0.6 for f in official)
    gaps = build_research_gaps(
        article_type="deep_analysis",
        store=store,
        areas=report.areas,
        findings=report.findings,
        readme_claims=report.readme_claims,
        status=report.status,
        status_reasons=report.status_reasons,
    )[0]
    assert report.gaps or gaps
    rendered = render_research_gaps(report)
    assert "研究缺口" in rendered
    assert "unverified" in rendered or "未验证" in rendered or "官方" in rendered
