"""任务 6：证据引用自动整理、发布前完整性校验、版本对齐与公众号 HTML 回归。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from mediaflow.evidence import (
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
)
from mediaflow.generation.context import StageInputView
from mediaflow.generation.evidence_references import (
    build_evidence_version_index,
    build_reference_section,
    detect_stale_evidence,
    trace_body_evidence,
    validate_citations,
)
from mediaflow.generation.schemas import (
    ArticleOutline,
    AuthorProfile,
    OutlineSection,
    QualityReport,
    RevisionReport,
    TaskConfig,
)
from mediaflow.generation.stages.validation import FinalQualityGateStage
from mediaflow.publishers.formatting import (
    format_for_platform,
    render_preview_document,
    render_wechat_html,
)
from mediaflow.publishers.themes import THEMES
from mediaflow.quality.deterministic import analyze_structure_quality, check_factual_rules
from tests.test_quality_engine_publishing import QualityRuntime, _brief, _fixture_store, _load_fixture

_GITHUB_URL = "https://github.com/demo/alpha"


def _store(*, commit: str = "abc123", file_sha: str = "sha111") -> EvidenceStore:
    return EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-readme",
                source_id="src-1",
                source_type="github",
                source_url=_GITHUB_URL,
                file_path="README.md",
                commit_sha=commit,
                file_sha=file_sha,
                content="AlphaCore 是一个轻量路由引擎，支持 0.9 秒冷启动与 169 MB 内存。",
                claim="项目方声称：AlphaCore 支持 0.9 秒冷启动与 169 MB 内存",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                verification_status=VerificationStatus.UNVERIFIED,
                collected_at="2026-01-01T00:00:00Z",
            ),
            EvidenceItem(
                evidence_id="ev-source",
                source_id="src-1",
                source_type="github",
                source_url=_GITHUB_URL,
                file_path="src/router.py",
                commit_sha=commit,
                file_sha=file_sha,
                content="def dispatch(route):\n    return route.match()",
                claim="源码实现：dispatch 在 src/router.py 中完成路由匹配",
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                verification_status=VerificationStatus.VERIFIED,
                line_range=(1, 2),
                symbol="dispatch",
                collected_at="2026-01-01T00:00:00Z",
            ),
            EvidenceItem(
                evidence_id="ev-doc",
                source_id="src-2",
                source_type="doc",
                source_url="https://docs.example.com/guide",
                content="官方文档说明路由匹配规则与超时配置。",
                claim="官方文档：路由匹配规则与超时配置",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                verification_status=VerificationStatus.UNVERIFIED,
                collected_at="2026-01-01T00:00:00Z",
            ),
        ],
        coverage={"sampled_file_paths": ["README.md", "src/router.py"]},  # type: ignore[arg-type]
    )


_BODY = (
    "## 它是什么\n\n"
    "项目方声称 AlphaCore 支持 0.9 秒冷启动与 169 MB 内存。\n\n"
    "## 实现路径\n\n"
    "源码 `src/router.py` 中的 `dispatch` 完成路由匹配。\n\n"
    "## 配置边界\n\n"
    "官方文档说明路由匹配规则与超时配置。\n"
)


def test_body_trace_links_fact_to_evidence_and_version_metadata() -> None:
    store = _store()
    report = trace_body_evidence(_BODY, store)
    assert {trace.evidence_id for trace in report.traces} == {
        "ev-readme",
        "ev-source",
        "ev-doc",
    }
    source = next(trace for trace in report.traces if trace.evidence_id == "ev-source")
    assert source.file_path == "src/router.py"
    assert source.commit_sha == "abc123"
    assert source.file_sha == "sha111"
    assert source.collected_at == "2026-01-01T00:00:00Z"
    assert source.evidence_version.startswith("ev1-")
    assert source.matched_snippets and source.sections
    assert report.to_dict()["used_evidence_ids"]


def test_reference_section_uses_only_body_evidence_and_dedupes() -> None:
    store = EvidenceStore(
        items=[
            *_store().items,
            EvidenceItem(
                evidence_id="ev-unused",
                source_id="src-3",
                source_type="doc",
                source_url="https://docs.example.com/unused",
                content="未被正文使用的内容",
                claim="未使用的证据",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                verification_status=VerificationStatus.UNVERIFIED,
                collected_at="2026-01-01T00:00:00Z",
            ),
        ]
    )
    result = build_reference_section(
        _BODY,
        store,
        policy="detailed",
        declared_evidence_ids=["ev-readme", "ev-source", "ev-doc", "ev-unused"],
        limit=10,
    )
    refs = result.split("## 参考来源", 1)[1]
    assert "https://docs.example.com/unused" not in refs
    assert "src/router.py" in refs
    assert "docs.example.com/guide" in refs
    urls = [line for line in refs.splitlines() if line.startswith("- [")]
    assert len(urls) == len(set(urls))
    # auto 策略折叠 GitHub 仓库链接，仍与官方文档区分
    auto = build_reference_section(
        _BODY, store, policy="auto", declared_evidence_ids=["ev-readme", "ev-source", "ev-doc"]
    )
    assert auto.count("](https://github.com/demo/alpha)") == 1
    assert "https://docs.example.com/guide" in auto


def test_manual_references_are_never_overwritten() -> None:
    manual = (
        _BODY
        + "\n## 参考来源\n\n"
        + "- [我手工整理的资料](https://manual.example.com/custom)\n"
    )
    result = build_reference_section(
        manual,
        _store(),
        policy="detailed",
        declared_evidence_ids=["ev-readme", "ev-source"],
    )
    assert result == manual
    assert "https://manual.example.com/custom" in result


def test_citation_validation_detects_all_integrity_problems() -> None:
    broken = (
        _BODY
        + "\n## 参考来源\n\n"
        + "- [空链接]()\n"
        + "- [官方文档](https://docs.example.com/guide)\n"
        + "- [官方文档](https://docs.example.com/guide)\n"
        + "- [未使用来源](https://unused.example.com)\n"
    )
    report = validate_citations(
        broken, _store(), declared_evidence_ids=["ev-readme", "ev-source", "ev-doc"]
    )
    assert report.passed is False
    assert report.checks["no_empty_url"] is False
    assert report.checks["no_duplicate_url"] is False
    assert report.checks["used_evidence_cited"] is False
    assert report.checks["no_unused_references"] is False
    codes = {item["code"] for item in report.issues}
    assert {"empty_reference_url", "duplicate_reference_url", "missing_reference", "unused_reference"} <= codes
    assert "证据引用完整性检查" in report.render()


def test_citation_validation_flags_invalid_path_and_stale_version() -> None:
    content = (
        "## 实现说明\n\n"
        "源码 `src/router.py` 中的 `dispatch` 完成路由匹配，详见 `src/ghost.py`。\n\n"
        "## 参考来源\n\n"
        "- [AlphaCore · src/router.py](https://github.com/demo/alpha/blob/abc123/src/router.py#L1-L2)\n"
    )
    store = _store(commit="newcommit999")
    report = validate_citations(
        content,
        store,
        current_repository_version={"commit_sha": "newcommit999"},
    )
    assert report.checks["source_paths_valid"] is False
    assert report.checks["evidence_version_aligned"] is False
    codes = {item["code"] for item in report.issues}
    assert "invalid_source_path" in codes
    assert "stale_evidence" in codes


def test_evidence_version_index_detects_stale_evidence_and_is_backward_compatible() -> None:
    old = _store()
    index = build_evidence_version_index(old)
    assert index["ev-source"].commit_sha == "abc123"
    assert index["ev-source"].file_sha == "sha111"
    assert detect_stale_evidence(index, old) == []
    changed = _store(commit="def456", file_sha="sha222")
    stale = detect_stale_evidence(index, changed)
    assert any(item["reason"] == "commit_sha_changed" for item in stale)
    # 旧证据缺少 file_sha / evidence_version 时自动补齐，不要求重建
    legacy = EvidenceItem(
        evidence_id="ev-legacy",
        source_id="src-1",
        source_url=_GITHUB_URL,
        file_path="src/router.py",
        commit_sha="abc123",
        content="def dispatch(): pass",
        claim="源码实现：dispatch",
        evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
        verification_status=VerificationStatus.VERIFIED,
        collected_at="2026-01-01T00:00:00Z",
    )
    assert legacy.file_sha
    assert legacy.evidence_version.startswith("ev1-")


def test_evidence_engine_records_full_file_sha() -> None:
    from mediaflow.evidence.engine import EvidenceEngine
    from mediaflow.materials.models import MaterialBundle, MaterialCollection, MaterialFile

    file = MaterialFile(
        path="src/engine.py",
        category="source",
        status="sampled",
        content="def run():\n    return 1\n",
        allocated_budget=100,
        fetched_chars=22,
        kept_chars=22,
        line_count=2,
    )
    bundle = MaterialBundle(
        source_id="src-1",
        source_type="github",
        url=_GITHUB_URL,
        title="demo/alpha",
        branch="main",
        commit_sha="abc123",
        files=[file],
    )
    store = EvidenceEngine().build(MaterialCollection(bundles=[bundle]))
    assert store.items
    assert all(item.file_sha and item.evidence_version and item.commit_sha == "abc123" for item in store.items)


REGRESSION_SAMPLES = [
    ("TypeChat", "自然语言到结构化输出的约束", "src/validator.py", "validator"),
    ("OpenIDEA", "启动速度与插件边界", "src/launcher.rs", "launch"),
    ("apksim", "安装包批量处理", "scripts/sim.py", "simulate"),
    ("Kafka", "分区与消费位点", "core/partition.py", "assign"),
    ("普通 Python 项目", "轻量任务调度", "scheduler/loop.py", "schedule"),
    ("AI 行业热点解读", "模型发布与成本迁移", "docs/release.md", "release"),
]


def test_fixed_article_samples_have_traceable_citations() -> None:
    for name, topic, path, symbol in REGRESSION_SAMPLES:
        store = _store()
        source = store.items[1].model_copy(
            update={"file_path": path, "symbol": symbol, "claim": f"源码实现：{symbol} 位于 {path}"}
        )
        scoped = EvidenceStore(
            items=[*store.items[:1], source, *store.items[2:]],
            coverage={**store.coverage.model_dump(), "sampled_file_paths": ["README.md", path]},  # type: ignore[arg-type]
        )
        body = (
            f"## {name} 的定位\n\n"
            f"项目方声称 AlphaCore 支持 0.9 秒冷启动与 169 MB 内存，围绕{topic}展开。\n\n"
            f"## 实现细节\n\n"
            f"源码 `{path}` 中的 `{symbol}` 是当前实现入口。\n"
        )
        refs = build_reference_section(
            body, scoped, policy="detailed", declared_evidence_ids=[item.evidence_id for item in scoped.items]
        )
        report = validate_citations(refs, scoped)
        assert report.checks["body_facts_traceable"] is True, name
        assert report.checks["used_evidence_cited"] is True, name
        assert report.checks["no_empty_url"] is True, name
        assert report.checks["no_duplicate_url"] is True, name
        assert report.checks["source_paths_valid"] is True, name


def test_final_quality_gate_exposes_citation_validation() -> None:
    data = _load_fixture()
    store = _fixture_store(data)
    content = data["content"]
    outline = ArticleOutline(
        working_title="OpenIDEA",
        sections=[
            OutlineSection(
                id="sec-1",
                section_id="sec-1",
                index=1,
                section_title="先给结论",
                section_role="opening",
                reader_question="结论是什么",
                evidence_ids=["ev-0001"],
            )
        ],
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(manual_text="素材", target_words=data["target_words"]),
            "author_profile": AuthorProfile(),
            "platform_profile": None,
            "editorial_brief": _brief(),
            "article_outline": outline,
            "title_plan_set": None,
            "evidence_store": store,
            "factual_validation": check_factual_rules(content, store),
            "structural_validation": analyze_structure_quality(content),
            "revision_report": RevisionReport(
                content=content, title="OpenIDEA", word_count=len(content)
            ),
        }
    )
    report = asyncio.run(FinalQualityGateStage().run(inputs, QualityRuntime()))
    assert isinstance(report, QualityReport)
    assert report.citation_validation is not None
    assert "trace_report" in report.citation_validation
    assert "version_index" in report.citation_validation


_WECHAT_SAMPLE = """# 一个非常长的标题用来验证微信公众号与手机端窄屏下的自然折行与排版稳定性

大家好，这里是小奏技术，觉得文章不错可以点个赞和关注

## 项目背景与适用边界

这是一段普通正文，包含 `dispatch` 标识符和数字 169 MB，用于验证行内代码与正文间距。

> 这是一段引用内容，用来验证浅中性色引用背景与窄屏宽度限制。

```python
def dispatch(route):
    return route.match()
```

| 指标 | 方案 A | 方案 B |
| --- | --- | --- |
| 冷启动 | 0.9 秒 | 3.1 秒 |
| 内存 | 169 MB | 2011 MB |

![示意图](https://example.com/diagram.png)

*图 1：示意图说明*

1. 第一步：安装依赖
2. 第二步：运行校验

- 要点一：路径清晰
- 要点二：结论有据

### 小节标题

这是最后一节的自然结尾，给出作者自己的判断与取舍边界。

## 参考来源

- [项目文档](https://docs.example.com/guide)
"""


def test_wechat_final_html_regression_covers_all_blocks_and_mobile_rules() -> None:
    theme = THEMES["brand"]
    result = format_for_platform(
        "wechat",
        "一个非常长的标题用来验证微信公众号与手机端窄屏下的自然折行与排版稳定性",
        _WECHAT_SAMPLE,
        theme=theme,
        article_type="technical_explainer",
    )
    html = str(result["content"])
    assert "mediaflow-wechat-content" in html
    assert "<h2" in html and "<h3" in html
    assert "<blockquote" in html and "<pre" in html and "<table" in html
    assert "<img" in html and "<ol" in html and "<ul" in html
    assert "参考来源" in html and "项目文档" in html
    assert "style=" in html
    assert "<style" not in html
    assert "display:flex" not in html
    assert "#d95f2b" in html
    # 预览文档直接消费平台 HTML，确保预览与最终输出同源
    preview = render_preview_document(
        "一个非常长的标题用来验证微信公众号与手机端窄屏下的自然折行与排版稳定性",
        "wechat",
        html,
        theme=theme,
        article_type="technical_explainer",
    )
    assert html in preview
    assert "@media (max-width: 420px)" in preview
    assert "overflow-x:auto" in preview
    # 直接渲染函数与 format_for_platform 同源
    assert render_wechat_html(_WECHAT_SAMPLE, theme=theme, article_type="technical_explainer") == html


def test_wechat_html_regression_fixture_file_exists() -> None:
    fixture = Path(__file__).resolve().parent / "fixtures" / "openidea_quality_regression.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    html = format_for_platform(
        "wechat", data["title"], data["content"], theme="brand", article_type=data["article_type"]
    )["content"]
    assert "mediaflow-wechat-content" in html
    assert "OpenIDEA" in html
