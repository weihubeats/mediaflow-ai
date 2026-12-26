"""新生成架构核心单元测试：Schema、上下文隔离、证据/研究/校验与 Prompt 版本。"""

from __future__ import annotations

import pytest
from pydantic import ValidationError as PydanticValidationError

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.evidence import (
    EvidenceCoverage,
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    ResearchStatus,
    VerificationStatus,
    extract_evidence,
    extract_readme_claims,
)
from mediaflow.generation.context import PipelineState, StageInputView, build_input_view
from mediaflow.generation.contracts import StageFailure
from mediaflow.generation.profiles import (
    SETTING_AUTHOR_PROFILE,
    clean_author_profile,
    normalize_article_type_label,
    platform_profile_for,
    profile_from_settings,
    resolve_article_type,
)
from mediaflow.generation.schemas import (
    STAGE_OUTPUT_MODELS,
    STAGE_SEQUENCE,
    ArticleOutline,
    ArticleType,
    AuthorProfile,
    EditorialBrief,
    EditorialQualityReport,
    FactualQualityReport,
    FinalArticle,
    PlatformProfile,
    PlatformQualityReport,
    QualityIssue,
    QualityReport,
    ResearchReport,
    RevisionReport,
    StructuralQualityReport,
    TaskConfig,
)
from mediaflow.generation.stages import build_stages, stage_catalog
from mediaflow.generation.stages.planning import (
    OutlineGenerationStage,
    ResearchAnalysisStage,
    _normalize_targets,
    assess_readme_claims,
)
from mediaflow.generation.stages.validation import (
    FactualValidationStage,
    FinalQualityGateStage,
    analyze_structure,
)
from mediaflow.generation.text import content_hash, count_words
from mediaflow.materials import (
    ManualMaterial,
    MaterialBundle,
    MaterialCollection,
    MaterialFile,
)


class FakeRuntime:
    """仅实现阶段所需的最小运行时接口。"""

    def __init__(self, payload: dict | None = None, *, fail: bool = False):
        self.payload = payload or {}
        self.fail = fail
        self.calls: list[str] = []

    async def complete_json(self, prompt_key: str, variables: dict):
        self.calls.append(prompt_key)
        if self.fail:
            raise AssertionError("本用例不应触发模型调用")
        return self.payload, None

    async def complete_text(self, prompt_key: str, variables: dict):
        self.calls.append(prompt_key)
        if self.fail:
            raise AssertionError("本用例不应触发模型调用")
        return "", None


def _code_item(item_id: str = "ev-0001", **kwargs) -> EvidenceItem:
    data = {
        "evidence_id": item_id,
        "source_id": "s1",
        "source_type": "github",
        "source_url": "https://github.com/demo/repo",
        "file_path": "src/index.py",
        "commit_sha": "abc123",
        "content": "def run_vector_index():\n    return index.search()",
        "claim": "源码实现：function run_vector_index（src/index.py:1-2）",
        "evidence_type": EvidenceType.SOURCE_IMPLEMENTATION,
        "confidence": 0.88,
        "verification_status": VerificationStatus.VERIFIED,
        "line_range": (1, 2),
        "collected_at": "2026-12-22T00:00:00Z",
        "symbol": "run_vector_index",
        "tags": ("source", "function"),
    }
    data.update(kwargs)
    return EvidenceItem(**data)


def _readme_item(item_id: str = "ev-0002", claim: str = "") -> EvidenceItem:
    text = claim or "This project implements HNSW vector index for search"
    return EvidenceItem(
        evidence_id=item_id,
        source_id="s1",
        source_type="github",
        source_url="https://github.com/demo/repo",
        file_path="README.md",
        commit_sha="abc123",
        content=text,
        claim=f"项目方声称：{text}",
        evidence_type=EvidenceType.OFFICIAL_CLAIM,
        confidence=0.5,
        verification_status=VerificationStatus.UNVERIFIED,
        line_range=(3, 3),
        collected_at="2026-12-22T00:00:00Z",
        tags=("readme", "natural_language"),
    )


def _store(items: list[EvidenceItem]) -> EvidenceStore:
    by_type: dict[str, int] = {}
    by_verification: dict[str, int] = {}
    for item in items:
        by_type[item.evidence_type.value] = by_type.get(item.evidence_type.value, 0) + 1
        by_verification[item.verification_status.value] = (
            by_verification.get(item.verification_status.value, 0) + 1
        )
    code_paths = {
        i.file_path
        for i in items
        if i.evidence_type
        in (
            EvidenceType.SOURCE_IMPLEMENTATION,
            EvidenceType.TEST_EVIDENCE,
            EvidenceType.BENCHMARK_EVIDENCE,
        )
        and i.file_path
    }
    modules = {
        str(i.metadata.get("module") or (i.file_path.rsplit("/", 1)[0] if "/" in i.file_path else "."))
        for i in items
        if i.file_path and i.evidence_type != EvidenceType.OFFICIAL_CLAIM
    }
    return EvidenceStore(
        items=items,
        coverage=EvidenceCoverage(
            source_count=1,
            evidence_count=len(items),
            by_type=by_type,
            by_verification=by_verification,
            code_file_count=len(code_paths),
            sampled_source_file_count=len(code_paths),
            module_count=len(modules),
            official_claim_count=by_type.get(EvidenceType.OFFICIAL_CLAIM.value, 0),
            verified_count=by_verification.get(VerificationStatus.VERIFIED.value, 0),
            partial_count=by_verification.get(VerificationStatus.PARTIAL.value, 0),
            unverified_count=by_verification.get(VerificationStatus.UNVERIFIED.value, 0),
            has_source_code=bool(code_paths),
            sampling={
                "total_source_files": len(code_paths),
                "sampled_source_files": len(code_paths),
                "entry_files": 1,
            },
        ),
    )


def _outline_inputs(target_words: int = 1000) -> StageInputView:
    store = _store([_code_item("ev-0001")])
    return StageInputView(
        {
            "task_config": TaskConfig(manual_text="素材", target_words=target_words),
            "evidence_store": store,
            "research_report": ResearchReport(status=ResearchStatus.COMPLETE, findings=[]),
            "editorial_brief": EditorialBrief(
                target_reader="开发者",
                reader_problem="不知道如何选型",
                reader_payoff="获得明确判断",
                core_message="讲清价值与依据",
                article_angle="读者视角的项目推荐",
                hook="从真实场景切入",
            ),
        }
    )


# ---- Schema / 配置 ----


def test_stage_sequence_catalog_and_schema_binding():
    assert len(STAGE_SEQUENCE) == 16
    assert STAGE_SEQUENCE[0] == "task_config"
    assert STAGE_SEQUENCE[-1] == "publishing"
    assert set(STAGE_SEQUENCE) == set(STAGE_OUTPUT_MODELS)
    stages = build_stages()
    assert [stage.key for stage in stages] == list(STAGE_SEQUENCE)
    for stage in stages:
        assert stage.output_model is STAGE_OUTPUT_MODELS[stage.key]
        assert isinstance(stage.reads, tuple)
    catalog = stage_catalog()
    assert [item["key"] for item in catalog] == list(STAGE_SEQUENCE)
    assert catalog[-1]["output_schema"] == "PublicationPackage"


def test_artifact_is_strict_and_frozen():
    with pytest.raises(PydanticValidationError):
        _code_item().__setattr__("evidence_id", "hacked")
    with pytest.raises(PydanticValidationError):
        EvidenceItem(
            evidence_id="ev-x",
            content="x",
            claim="x",
            evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
            unexpected="字段",
        )


def test_evidence_type_semantics_are_enforced():
    # official_claim 永远不能标记为 verified/partial/user_provided
    for status in (VerificationStatus.VERIFIED, VerificationStatus.PARTIAL, VerificationStatus.USER_PROVIDED):
        with pytest.raises(PydanticValidationError):
            EvidenceItem(
                evidence_id="ev-x",
                file_path="README.md",
                content="项目声称打开项目需要 0.9 秒",
                claim="项目方声称：打开项目需要 0.9 秒",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                verification_status=status,
            )
    # inference 不能标记为 verified
    with pytest.raises(PydanticValidationError):
        EvidenceItem(
            evidence_id="ev-x",
            content="推断内容",
            claim="系统推断",
            evidence_type=EvidenceType.INFERENCE,
            verification_status=VerificationStatus.VERIFIED,
        )
    # user_observation 必须是 user_provided
    with pytest.raises(PydanticValidationError):
        EvidenceItem(
            evidence_id="ev-x",
            content="用户说很卡",
            claim="用户观察",
            evidence_type=EvidenceType.USER_OBSERVATION,
            verification_status=VerificationStatus.VERIFIED,
        )
    # verified 的源码/测试/基准证据必须带 file_path
    with pytest.raises(PydanticValidationError):
        _code_item(file_path="")
    # line_range 校验
    with pytest.raises(PydanticValidationError):
        _code_item(line_range=(0, 3))
    with pytest.raises(PydanticValidationError):
        _code_item(line_range=(5, 2))
    assert _code_item(line_range={"start": 2, "end": 4}).line_range == (2, 4)
    assert _code_item().location == "src/index.py:1-2"


def test_task_config_validation_and_article_type_normalization():
    with pytest.raises(PydanticValidationError):
        TaskConfig(manual_text="x", target_words=299)
    with pytest.raises(PydanticValidationError):
        TaskConfig(manual_text="x", target_words=20001)
    with pytest.raises(PydanticValidationError):
        TaskConfig(manual_text="x", platform="   ")
    config = TaskConfig(manual_text="x")
    assert config.article_type == ArticleType.PROJECT_RECOMMENDATION
    assert config.target_words == 1500

    assert resolve_article_type("deep_review") == ArticleType.DEEP_ANALYSIS
    assert resolve_article_type("howto") == ArticleType.TECHNICAL_TUTORIAL
    with pytest.raises(ValueError):
        resolve_article_type("完全未知")
    assert normalize_article_type_label("deep_review") == "deep_analysis"
    assert normalize_article_type_label("自定义类型") == "自定义类型"

    raw = clean_author_profile(
        {"name": "作者", "common_vocabulary": "OpenIDEA\n向量检索", "taboos": "不编造\n不堆术语"}
    )
    assert raw["common_vocabulary"] == ["OpenIDEA", "向量检索"]
    assert raw["taboos"] == ["不编造", "不堆术语"]
    profile = profile_from_settings({"name": "作者"})
    assert isinstance(profile, AuthorProfile) and profile.enabled
    # 作者档案与文章类型完全解耦：不为任何类型补写风格/读者默认值
    assert profile.self_reference
    assert profile_from_settings(None).tone == clean_author_profile(None)["tone"]
    assert SETTING_AUTHOR_PROFILE == "author_profile"

    wechat = platform_profile_for("wechat", None)
    assert wechat.mobile_friendly and wechat.short_paragraphs
    assert platform_profile_for("twitter", None).key == "x"
    assert platform_profile_for("markdown_blog", None).key == "markdown_blog"
    assert platform_profile_for("weird-platform", None).key == "weird-platform"

    wechat = platform_profile_for("wechat", None)
    assert isinstance(wechat, PlatformProfile) and "HTML" in " ".join(wechat.forbidden)
    assert platform_profile_for("weird-platform", None).key == "weird-platform"


def test_pipeline_state_roundtrip_and_input_isolation():
    state = PipelineState()
    config = TaskConfig(manual_text="素材", source_ids=["s1"])
    state.apply("task_config", config)
    state.author_profile = profile_from_settings(None)
    state.platform_profile = platform_profile_for("wechat", None)
    state.validation_report = FinalQualityGateStage().output_model(
        status="PASS", publishable=True, content_hash=content_hash("正文")
    )
    state.final_article = FinalArticle(
        title="标题", content="正文", word_count=2, gate_status="PASS", content_hash=content_hash("正文")
    )

    stored = state.model_dump_for_storage()
    restored = PipelineState.from_artifacts(stored)
    assert restored.task_config == config
    assert restored.author_profile == state.author_profile
    assert restored.platform_profile == state.platform_profile
    assert restored.validation_report == state.validation_report
    assert restored.final_article == state.final_article

    view = build_input_view(restored, ("task_config", "validation_report"))
    picked = view.task_config
    picked.source_ids.append("mutated")
    assert restored.task_config.source_ids == ["s1"]  # 深拷贝隔离
    with pytest.raises(AttributeError):
        _ = view.evidence_store  # 未声明读取
    with pytest.raises(ValidationError, match="缺少必需输入产物：evidence_store"):
        build_input_view(restored, ("evidence_store",))

    broken = dict(stored)
    broken["task_config"] = {"source_ids": "不是数组"}
    with pytest.raises(ValidationError, match="不符合 Schema"):
        PipelineState.from_artifacts(broken)


# ---- 证据系统 ----


def test_extract_readme_claims_strips_code_badges_and_commands():
    markdown = """# Awesome Tool

[![Build Status](https://img.shields.io/badge/build-passing-green)](https://ci.example.com)

This project provides a high performance vector search engine for developers.

```python
## 代码块里的标题不应成为声称
print("This is code that should not be treated as claim")
```

<!-- 注释里的 This hidden comment should not appear -->

pip install awesome-tool

- License MIT
- 支持 Docker 一键部署，适合团队内部知识库检索场景
"""
    claims = extract_readme_claims(markdown)
    texts = [claim.text for claim in claims]
    assert any("vector search engine" in text for text in texts)
    assert any("Docker 一键部署" in text for text in texts)
    joined = "\n".join(texts)
    assert "代码块里的标题" not in joined
    assert "should not be treated" not in joined
    assert "hidden comment" not in joined
    assert "pip install" not in joined
    assert "[![Build" not in joined
    assert all(claim.line_range[0] >= 1 for claim in claims)


def test_extract_evidence_classifies_types_and_coverage():
    readme = (
        "# Demo\n\n"
        "This tool provides a fast vector search engine for developers.\n"
    )
    bundle = MaterialBundle(
        source_id="s1",
        title="demo/repo",
        url="https://github.com/demo/repo",
        source_type="github",
        commit_sha="abc123",
        collected_at="2026-12-22T00:00:00Z",
        content=readme,
        markdown_content=readme,
        files=[
            MaterialFile(
                path="src/index.py",
                category="source",
                role="core_module",
                module="src",
                language="Python",
                status="sampled",
                content="def run_search():\n    return 42\n",
                original_size=32,
                original_chars=32,
                allocated_budget=1200,
                fetched_chars=32,
                kept_chars=32,
                truncation_strategy="none",
                line_count=2,
            ),
            MaterialFile(
                path="src/partial.py",
                category="source",
                role="core_module",
                module="src",
                language="Python",
                status="truncated",
                content="class PartialIndex:\n    pass",
                original_size=200,
                original_chars=200,
                allocated_budget=100,
                fetched_chars=200,
                kept_chars=26,
                truncation_strategy="head_truncate",
                line_count=2,
            ),
            MaterialFile(
                path="tests/test_index.py",
                category="test",
                role="test",
                module="tests",
                language="Python",
                status="sampled",
                content="def test_search():\n    assert True\n",
                allocated_budget=800,
                original_chars=30,
                fetched_chars=30,
                kept_chars=30,
                truncation_strategy="none",
                line_count=2,
            ),
            # 预算为 0：绝不能进入有效证据集合
            MaterialFile(
                path="src/skipped.py",
                category="source",
                status="skipped",
                content="def skipped():\n    pass\n",
                allocated_budget=0,
                failure_reason="budget_zero",
                truncation_strategy="skipped",
            ),
        ],
    )
    manual_text = "手动补充：作者实际部署后发现索引构建耗时明显偏高，需要优化。"
    collection = MaterialCollection(
        bundles=[bundle],
        manual=ManualMaterial(title="部署记录", text=manual_text),
    )
    store = extract_evidence(collection, manual_text=manual_text, manual_title="部署记录")

    code = [
        item
        for item in store.items
        if item.evidence_type == EvidenceType.SOURCE_IMPLEMENTATION
    ]
    tests = [item for item in store.items if item.evidence_type == EvidenceType.TEST_EVIDENCE]
    claims = [item for item in store.items if item.evidence_type == EvidenceType.OFFICIAL_CLAIM]
    manual = [item for item in store.items if item.evidence_type == EvidenceType.USER_OBSERVATION]
    assert {item.file_path for item in code} == {"src/index.py", "src/partial.py"}
    assert "src/skipped.py" not in {item.file_path for item in store.items}
    verified_paths = {
        item.file_path for item in code if item.verification_status == VerificationStatus.VERIFIED
    }
    partial_paths = {
        item.file_path for item in code if item.verification_status == VerificationStatus.PARTIAL
    }
    assert verified_paths == {"src/index.py"}
    assert partial_paths == {"src/partial.py"}
    assert tests and all(item.verification_status == VerificationStatus.VERIFIED for item in tests)
    assert claims and all(
        item.verification_status == VerificationStatus.UNVERIFIED for item in claims
    )
    assert all(item.evidence_type == EvidenceType.OFFICIAL_CLAIM for item in claims)
    assert all(item.claim.startswith("项目方声称") for item in claims)
    assert manual and all(
        item.verification_status == VerificationStatus.USER_PROVIDED for item in manual
    )
    assert store.coverage.code_file_count == 3
    assert store.coverage.has_source_code is True
    assert store.coverage.has_tests is True
    assert store.coverage.official_claim_count == len(claims)
    assert store.coverage.verified_count >= 1
    assert store.coverage.partial_count == 1
    assert store.coverage.sampling["budget_zero_files"] >= 1
    assert all(item.commit_sha == "abc123" for item in code + claims)
    assert all(item.source_id == "s1" for item in code + claims)
    assert all(item.source_url == "https://github.com/demo/repo" for item in code + claims)


def test_assess_readme_claims_supported_and_unsupported():
    store = _store(
        [
            _code_item(
                "ev-0001",
                content="def run_vector_index():\n    return 'hnsw vector index'",
                claim="源码实现：function run_vector_index 实现 HNSW vector index",
            ),
            _readme_item("ev-0002", "This project implements HNSW vector index for search"),
            _readme_item("ev-0003", "支持 Kubernetes 分布式自动扩缩容与多云容灾"),
        ]
    )
    assessments = assess_readme_claims(store)
    assert len(assessments) == 2
    supported = next(a for a in assessments if "HNSW" in a.claim)
    unsupported = next(a for a in assessments if "Kubernetes" in a.claim)
    assert supported.status == "source_supported"
    assert unsupported.status == "official_only"
    assert supported.official_evidence_id == "ev-0002"
    assert "ev-0001" in supported.supporting_evidence_ids
    assert "unverified" in supported.note


# ---- 阶段：研究 / 大纲 ----


async def test_research_analysis_filters_and_downgrades_findings():
    store = _store([_code_item("ev-0001"), _readme_item("ev-0002")])
    runtime = FakeRuntime(
        {
            "findings": [
                {
                    "area": "implementation",
                    "claim": "源码中发现向量索引实现",
                    "evidence_ids": ["ev-0001"],
                    "kind": "source_finding",
                },
                {
                    "area": "positioning",
                    "claim": "README 声称支持分布式部署",
                    "evidence_ids": ["ev-0002"],
                    "kind": "source_finding",
                },
                {
                    "area": "implementation",
                    "claim": "引用了不存在的证据",
                    "evidence_ids": ["ev-does-not-exist"],
                    "kind": "source_finding",
                },
                {
                    "area": "positioning",
                    "claim": "项目方明确说明这是实验性功能",
                    "evidence_ids": ["ev-0002"],
                    "kind": "official_claim",
                },
            ],
            "unknowns": ["性能数据未知"],
        }
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材", target_words=800, article_type=ArticleType.DEEP_ANALYSIS
            ),
            "evidence_store": store,
        }
    )
    report = await ResearchAnalysisStage().run(inputs, runtime)
    assert runtime.calls == ["gen_research_analysis"]
    by_claim = {finding.claim: finding for finding in report.findings}
    assert "引用了不存在的证据" not in by_claim
    assert by_claim["源码中发现向量索引实现"].kind == "source_finding"
    # README 证据不能伪装成源码发现：降级为 official_claim，且证据 ID 保留
    assert by_claim["README 声称支持分布式部署"].kind == "official_claim"
    assert by_claim["README 声称支持分布式部署"].evidence_ids == ["ev-0002"]
    assert by_claim["项目方明确说明这是实验性功能"].kind == "official_claim"
    assert report.status == ResearchStatus.COMPLETE
    assert "性能数据未知" in report.unknowns
    area_map = {area.key: area for area in report.areas}
    assert set(area_map) == {
        "architecture",
        "implementation",
        "call_chains",
        "tests",
        "performance",
        "limitations",
    }
    assert area_map["implementation"].status == "supported"
    # 未知维度的官方声明发现被归入合法维度，状态只能是 official_only
    assert area_map["architecture"].status == "official_only"


async def test_research_analysis_skips_model_when_no_evidence():
    runtime = FakeRuntime(fail=True)
    inputs = StageInputView(
        {
            "task_config": TaskConfig(manual_text="素材"),
            "evidence_store": EvidenceStore(items=[], coverage=EvidenceCoverage()),
        }
    )
    report = await ResearchAnalysisStage().run(inputs, runtime)
    assert runtime.calls == []
    assert report.status == ResearchStatus.FAILED
    assert report.unknowns


async def test_outline_stage_normalizes_sections_and_targets():
    assert sum(_normalize_targets([200, 800], 1000)) == 1000
    assert sum(_normalize_targets([None, "bad"], 1000)) == 1000
    assert _normalize_targets([], 1000) == []

    runtime = FakeRuntime(
        {
            "title": "最终大纲标题",
            "sections": [
                {
                    "section_title": "痛点开场",
                    "section_role": "pain_point",
                    "reader_question": "为什么值得读？",
                    "key_message": "现有方案太慢",
                    "evidence_ids": ["ev-0001", "ev-fake"],
                    "writing_direction": "从真实场景切入",
                    "estimated_words": 150,
                },
                {
                    "section_title": "项目定位",
                    "section_role": "positioning",
                    "reader_question": "它是什么？",
                    "key_message": "面向开发者的检索工具",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "一句话说清定位",
                    "estimated_words": 150,
                },
                {
                    "section_title": "核心亮点",
                    "section_role": "core_highlight",
                    "reader_question": "它好在哪里？",
                    "key_message": "本地快速检索",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "讲清读者价值",
                    "estimated_words": 200,
                },
                {
                    "section_title": "上手步骤",
                    "section_role": "getting_started",
                    "reader_question": "怎么体验？",
                    "key_message": "两步完成安装",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "只写素材支持步骤",
                    "estimated_words": 250,
                },
                {
                    "section_title": "推荐结论",
                    "section_role": "recommendation",
                    "reader_question": "值不值得试？",
                    "key_message": "适合注重数据隐私的团队",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "给明确结论",
                    "estimated_words": 250,
                },
            ],
        }
    )
    outline = await OutlineGenerationStage().run(_outline_inputs(1000), runtime)
    assert isinstance(outline, ArticleOutline)
    assert outline.title == "最终大纲标题"
    assert [s.id for s in outline.sections] == [f"sec-{i}" for i in range(1, 6)]
    first = outline.sections[0]
    assert first.section_title == "痛点开场"
    assert first.section_role == "pain_point"
    assert first.reader_question == "为什么值得读？"
    assert first.key_message == "现有方案太慢"
    assert first.writing_direction == "从真实场景切入"
    assert first.evidence_ids == ["ev-0001"]  # 伪造证据被过滤
    # 默认自由写作：不预设每节字数预算（未指定字数时预算清零，避免每节均摊）
    assert sum(s.estimated_words for s in outline.sections) == 0
    assert outline.total_target_words == 0

    # 显式启用目标字数时才归一到目标（柔性约束仍然可用）
    target_inputs = _outline_inputs(1000)
    target_inputs = StageInputView(
        {
            **target_inputs.as_dict(),
            "task_config": TaskConfig(
                manual_text="素材", target_words=1000, word_mode="target"
            ),
        }
    )
    targeted = await OutlineGenerationStage().run(target_inputs, runtime)
    assert targeted.total_target_words == 1000
    assert sum(s.estimated_words for s in targeted.sections) == 1000


async def test_outline_stage_rejects_invalid_output():
    single = FakeRuntime({"sections": [{"title": "只有一节"}]})
    with pytest.raises(StageFailure) as exc:
        await OutlineGenerationStage().run(_outline_inputs(800), single)
    assert exc.value.code == "invalid_outline"

    not_list = FakeRuntime({"sections": "坏结构"})
    with pytest.raises(StageFailure) as exc2:
        await OutlineGenerationStage().run(_outline_inputs(800), not_list)
    assert exc2.value.code == "invalid_outline"


# ---- 阶段：事实 / 结构 / 门禁 ----


async def test_factual_quality_blocks_unsupported_claims_and_unverified_numbers():
    store = _store([_code_item("ev-code")])
    runtime = FakeRuntime(
        {
            "claims": [
                {"text": "源码支持索引实现", "status": "supported", "evidence_ids": ["ev-code", "bad-id"]},
                {"text": "没有证据的声明", "status": "unsupported", "evidence_ids": ["ev-code"]},
                {"text": "夸大的性能承诺", "status": "overclaimed", "evidence_ids": ["ev-code"]},
                {"text": "伪 supported 无有效证据", "status": "supported", "evidence_ids": ["bad-id"]},
            ]
        }
    )
    revision = RevisionReport(
        content="正文提到 99% 的性能提升，以及 42ms 的延迟。\n\n第二段内容。",
        word_count=40,
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(manual_text="素材", target_words=800),
            "editorial_brief": EditorialBrief(
                target_reader="r",
                reader_problem="p",
                reader_payoff="v",
                core_message="m",
                article_angle="a",
                hook="h",
            ),
            "evidence_store": store,
            "revision_report": revision,
        }
    )
    result = await FactualValidationStage().run(inputs, runtime)
    assert isinstance(result, FactualQualityReport)
    assert runtime.calls == ["gen_factual_validation"]
    assert result.passed is False
    statuses = [claim.status for claim in result.claims]
    assert statuses == ["supported", "unsupported", "overclaimed", "overclaimed"]
    assert result.claims[0].evidence_ids == ["ev-code"]
    assert result.claims[3].status == "overclaimed"
    codes = [issue.code for issue in result.issues]
    assert codes.count("unsupported_claim") == 1
    assert codes.count("overclaimed_claim") == 2
    assert codes.count("unverified_number") == 2  # 99% 与 42ms 是阻断级错误数字
    assert all(issue.category == "factual" for issue in result.issues)
    assert all(issue.location and issue.fix_suggestion and issue.severity for issue in result.issues)
    assert result.numbers_checked == 2


async def test_factual_quality_without_evidence_short_circuits():
    runtime = FakeRuntime(fail=True)
    inputs = StageInputView(
        {
            "task_config": TaskConfig(manual_text="素材"),
            "editorial_brief": EditorialBrief(
                target_reader="r",
                reader_problem="p",
                reader_payoff="v",
                core_message="m",
                article_angle="a",
                hook="h",
            ),
            "evidence_store": EvidenceStore(items=[], coverage=EvidenceCoverage()),
            "revision_report": RevisionReport(content="正文", word_count=2),
        }
    )
    result = await FactualValidationStage().run(inputs, runtime)
    assert runtime.calls == []
    assert result.passed is False
    assert [issue.code for issue in result.issues] == ["no_evidence"]
    assert result.issues[0].severity == "blocker"
    assert result.issues[0].fix_suggestion


def _long_article() -> str:
    para = "这是一个用于验证结构检查的段落内容，包含足够的中文汉字来满足篇幅统计要求。" * 6
    return (
        "## 第一节\n\n"
        + para
        + "\n\n## 第二节\n\n"
        + para
        + "\n\n| 名称 | 数值 |\n| --- | --- |\n| A | 1 |\n\n"
        + "```python\nprint('ok')\n```\n"
    )


def test_analyze_structure_passes_clean_article():
    content = _long_article()
    result = analyze_structure(
        content,
        target_words=count_words(content),
        platform_profile=platform_profile_for("wechat", None),
    )
    assert isinstance(result, StructuralQualityReport)
    assert result.passed is True
    assert result.heading_count == 2
    assert result.word_count == count_words(content)
    assert result.table_count == 1
    assert not [issue for issue in result.issues if issue.severity == "blocker"]
    assert all(issue.category == "structural" for issue in result.issues)


def test_analyze_structure_detects_blockers_and_warnings():
    platform = platform_profile_for("wechat", None)

    unclosed = "## 节\n\n正文段落。\n\n```python\nprint(1)\n"
    result = analyze_structure(unclosed, target_words=10, platform_profile=platform)
    assert result.passed is False
    assert any(i.code == "unclosed_code_block" and i.severity == "blocker" for i in result.issues)

    broken_table = "## 节\n\n| a | b |\n| --- |\n| 1 | 2 |\n"
    result = analyze_structure(broken_table, target_words=10, platform_profile=platform)
    assert any(i.code == "broken_table" and i.severity == "blocker" for i in result.issues)

    mismatch = "## 节\n\n| a | b |\n| --- | --- |\n| 1 | 2 | 3 |\n"
    result = analyze_structure(mismatch, target_words=10, platform_profile=platform)
    assert any(i.code == "broken_table" and i.severity == "blocker" for i in result.issues)

    html = "## 节\n\n正文 <div align='center'>内容</div>\n"
    result = analyze_structure(html, target_words=10, platform_profile=platform)
    codes = {i.code for i in result.issues}
    assert any(i.code == "platform_forbidden_html" and i.severity == "blocker" for i in result.issues)
    assert "broken_table" not in codes

    directive = "## 节\n\n:::callout\nabc\n"
    result = analyze_structure(directive, target_words=10)
    assert any(i.code == "unclosed_extension_block" and i.severity == "blocker" for i in result.issues)

    h1 = "# 大标题\n\n## 节\n\n正文。\n"
    result = analyze_structure(h1, target_words=10)
    assert any(i.code in {"h1_in_body", "heading_hierarchy"} for i in result.issues)

    empty = analyze_structure("", target_words=10)
    assert any(i.code == "empty_content" and i.severity == "blocker" for i in empty.issues)
    assert not empty.passed

    short = analyze_structure("## 节\n\n太短。\n", target_words=1000)
    assert any(i.code == "too_short" and i.severity == "blocker" for i in short.issues)

    long_para = "## 节\n\n" + "长" * 950 + "\n"
    result = analyze_structure(long_para, target_words=10)
    assert any(i.code == "long_paragraph" and i.severity == "warning" for i in result.issues)


class ReviewRuntime:
    def __init__(self, *, editorial: list | None = None, platform: list | None = None):
        self.editorial = editorial or []
        self.platform = platform or []
        self.calls: list[str] = []

    async def complete_json(self, prompt_key: str, variables: dict):
        self.calls.append(prompt_key)
        if prompt_key == "gen_editorial_quality":
            return {"summary": "编辑审查完成", "issues": self.editorial}, None
        if prompt_key == "gen_platform_quality":
            return {"summary": "平台审查完成", "issues": self.platform}, None
        if prompt_key == "gen_quality_fix":
            article = str(variables.get("article_content") or "")
            return {
                "content": article,
                "fixed_issue_ids": [],
                "changes": [],
                "notes": [],
            }, None
        return {}, None


async def test_final_quality_gate_status_mapping():
    content = _long_article()
    store = _store([_code_item()])

    def _inputs(
        factual: FactualQualityReport,
        structural: StructuralQualityReport,
        *,
        editorial: EditorialQualityReport | None = None,
        platform: PlatformQualityReport | None = None,
    ):
        revision = RevisionReport(content=content, title="标题", word_count=count_words(content))
        return StageInputView(
            {
                "task_config": TaskConfig(
                    manual_text="素材",
                    target_words=count_words(content),
                ),
                "author_profile": AuthorProfile(),
                "platform_profile": platform_profile_for("markdown_blog", None),
                "editorial_brief": EditorialBrief(
                    target_reader="r",
                    reader_problem="p",
                    reader_payoff="v",
                    core_message="m",
                    article_angle="a",
                    hook="h",
                ),
                "article_outline": ArticleOutline(title="标题", sections=[]),
                "evidence_store": store,
                "factual_validation": factual,
                "structural_validation": structural,
                "revision_report": revision,
            }
        )

    stage = FinalQualityGateStage()
    passed = await stage.run(
        _inputs(FactualQualityReport(passed=True), StructuralQualityReport(passed=True)),
        ReviewRuntime(),
    )
    assert isinstance(passed, QualityReport)
    assert passed.status == "PASSED"
    assert passed.publishable is True and passed.requires_confirmation is False
    assert passed.blocked is False
    assert passed.content_hash == content_hash(content)
    assert passed.layers == {
        "factual": "PASSED",
        "editorial": "PASSED",
        "structural": "PASSED",
        "platform": "PASSED",
    }
    assert passed.revised_content == content

    warning = await stage.run(
        _inputs(
            FactualQualityReport(passed=True),
            StructuralQualityReport(passed=True),
        ),
        ReviewRuntime(
            editorial=[
                {
                    "code": "repetition",
                    "severity": "warning",
                    "location": "第二节",
                    "message": "存在无意义重复",
                    "fix_suggestion": "删除重复段落",
                }
            ]
        ),
    )
    assert warning.status == "WARNING"
    assert warning.publishable is True and warning.requires_confirmation is True
    assert warning.blocked is False
    assert warning.warnings and warning.warnings[0].category == "editorial"
    assert warning.warnings[0].location == "第二节"
    assert warning.warnings[0].fix_suggestion == "删除重复段落"
    assert warning.warnings[0].revision_status in {"unresolved", "task_created", "manual_required"}
    assert warning.fix_tasks

    blocked = await stage.run(
        _inputs(
            FactualQualityReport(
                passed=False,
                issues=[
                    QualityIssue(
                        category="factual",
                        code="unverified_number",
                        severity="blocker",
                        message="错误数字",
                        location="正文",
                        fix_suggestion="补充证据或删除",
                    )
                ],
            ),
            StructuralQualityReport(
                passed=True,
                issues=[
                    QualityIssue(
                        category="structural",
                        code="long_paragraph",
                        severity="suggestion",
                        message="段落偏长",
                        location="第一节",
                        fix_suggestion="拆分段落",
                    )
                ],
            ),
        ),
        ReviewRuntime(),
    )
    assert blocked.status == "BLOCKED"
    assert blocked.blocked is True
    assert blocked.publishable is False and blocked.requires_confirmation is False
    assert len(blocked.blockers) >= 1 and blocked.blockers[0].category == "factual"
    assert any(issue.category == "structural" for issue in blocked.suggestions)
    assert all(
        issue.location and issue.fix_suggestion and issue.revision_status
        for issue in blocked.issues
    )
    assert blocked.fix_tasks and all(
        task.instruction and task.status in {"pending", "applied", "failed", "manual_required"}
        for task in blocked.fix_tasks
    )


# ---- Prompt 存储 ----


async def test_prompt_store_catalog_render_and_versioning(app):
    container = app.state.container
    store = container.prompt_store
    catalog = await store.catalog()
    keys = {item["key"] for item in catalog}
    assert keys == {
        "gen_research_analysis",
        "gen_angle_planning",
        "gen_editorial_brief",
        "gen_outline_generation",
        "gen_title_planning",
        "gen_article_drafting",
        "gen_editorial_revision",
        "gen_quick_take_rewrite",
        "gen_factual_validation",
        "gen_title_finalization",
        "gen_editorial_quality",
        "gen_platform_quality",
        "gen_quality_fix",
        "gen_paragraph_assist",
        "gen_trending_analyze",
        "gen_trending_summary_zh",
        "gen_titles",
    }
    assert all(item["key"].startswith("gen_") for item in catalog)

    angle_vars = {
        "article_type_text": "文章类型：深度分析（deep_analysis）",
        "article_type_key": "deep_analysis",
        "target_audience": "开发者",
        "content_goal": "讲清实现机制",
        "tone": "专业克制",
        "custom_instruction": "无",
        "target_words": 1500,
        "platform": "wechat",
        "research_findings": "无",
        "evidence_digest": "无",
    }
    rendered = await store.render("gen_angle_planning", angle_vars)
    assert rendered.text.splitlines()[0] == "[mediaflow-stage:gen_angle_planning]"
    assert rendered.version.startswith("file:")

    original = (await store.get("gen_angle_planning"))["content"]
    saved = await store.save("gen_angle_planning", "自定义角度模板 " + original, note="测试")
    assert saved["version"] == "db:v1"
    rerendered = await store.render("gen_angle_planning", angle_vars)
    assert rerendered.version == "db:v1"
    assert "自定义角度模板" in rerendered.text

    second = await store.save("gen_angle_planning", "第二版 " + original)
    assert second["version"] == "db:v2"

    with pytest.raises(NotFoundError):
        await store.save("other_key", "x")
    with pytest.raises(ValueError):
        await store.save("gen_angle_planning", "   ")
