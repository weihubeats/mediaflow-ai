"""通用文章生成规范回归：禁止把生成规则绑定到任何具体项目。"""

from __future__ import annotations

from pathlib import Path

from mediaflow.evidence import (
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    VerificationStatus,
)
from mediaflow.evidence.ranking import rank_store
from mediaflow.generation.stages.validation import _hard_claim_tokens
from mediaflow.generation.stages.writing import _quick_take_positioning_problems
from mediaflow.generation.text import render_evidence_digest
from mediaflow.generation.writing_profiles import QUICK_TAKE, profile_checks
from mediaflow.quality.editorial_gate import apply_source_expression_revision
from mediaflow.research.engine import select_research_modules as select_engine_modules
from mediaflow.research.strategy import strategy_for_article_type
from mediaflow.sources.github.research import select_research_modules

_PRODUCTION_ROOT = Path(__file__).resolve().parents[1] / "mediaflow"
_FORBIDDEN_PROJECT_MARKERS = (
    "RSCode",
    "MSnip",
    "CleanShot X",
    "TypeChat",
    "OpenIDEA",
    "MITNC",
    "Shottr",
    "No Claude",
    "No Capture",
    "GPUI",
    "VS Code",
    "Visual Studio Code",
    "rebuilt in Rust",
    "build.rs",
    "port/ledger",
    "open vsx",
    "暖缓存",
)


def test_generation_production_code_has_no_project_specific_markers() -> None:
    """生成链路的生产代码与 Prompt 不允许出现具体项目名/路径/示例句。"""
    files = [
        path
        for path in _PRODUCTION_ROOT.rglob("*")
        if path.is_file() and path.suffix in {".py", ".j2"}
    ]
    assert files, "未找到待扫描的生产文件"
    offenders: list[str] = []
    for path in files:
        content = path.read_text(encoding="utf-8")
        for marker in _FORBIDDEN_PROJECT_MARKERS:
            if marker.lower() in content.lower():
                offenders.append(f"{path.relative_to(_PRODUCTION_ROOT)}: {marker}")
    assert not offenders, "发现指定项目硬编码：" + "；".join(offenders[:20])


def test_quick_take_positioning_checks_are_dynamically_derived() -> None:
    """定位自检只从本次素材派生对象名与通用基准入口，不预设语言或框架。"""
    positioning_a = "项目名称：AlphaCore\n官方一句话描述：A lightweight routing engine for edge devices"
    content_a = "## 痛点\n现有网关配置繁琐。\n\n## 它是什么\nAlphaCore 提供轻量路由\n\n"
    assert _quick_take_positioning_problems(positioning_a, content_a) == []
    assert _quick_take_positioning_problems(positioning_a, content_a.replace("AlphaCore", "它")) == [
        "正文未点名文章对象「AlphaCore」，请在痛点或「它是什么」一节自然点名"
    ]

    positioning_b = "项目名称：BetaFlow\n官方一句话描述：Workflow toolkit with benchmark release notes"
    assert _quick_take_positioning_problems(
        positioning_b, "BetaFlow 没有性能对比数据，也没有基准"
    ) == [
        "官方材料提供性能/基准入口，禁止断言「没有性能对比/基准」，"
        "应指向原始发布页或按素材实际口径陈述"
    ]


def test_select_research_modules_keeps_core_source_without_project_specific_paths() -> None:
    """选题关键词只命中示例目录时，仍保留通用核心源码目录。"""
    modules = [
        {
            "path": "packages/core/src/router.py",
            "keywords": {"router"},
            "symbols": [{"name": "dispatch"}],
            "symbol_count": 20,
        },
        {
            "path": "packages/examples/demo_router.py",
            "keywords": {"router", "demo", "quickstart"},
            "symbols": [{"name": "demo_router"}],
            "symbol_count": 5,
        },
        {
            "path": "docs/quickstart.md",
            "keywords": {"router", "quickstart"},
            "symbols": [],
            "symbol_count": 1,
        },
    ]
    selected = select_research_modules(modules, "router quickstart demo", limit=2)
    paths = {item["path"] for item in selected}
    assert "packages/core/src/router.py" in paths


def test_rank_store_reserves_source_verified_evidence() -> None:
    """摘要 top-N 必须保留源码验证证据，不能全是 README 自述。"""
    items = [
        EvidenceItem(
            evidence_id=f"ev-{i:04d}",
            source_id="src-1",
            content=f"官方声明第 {i} 条",
            claim=f"官方声明第 {i} 条",
            evidence_type=EvidenceType.OFFICIAL_CLAIM,
            verification_status=VerificationStatus.UNVERIFIED,
            confidence=0.6,
            collected_at="2026-01-01T00:00:00Z",
        )
        for i in range(1, 21)
    ]
    for i in range(1, 3):
        items.append(
            EvidenceItem(
                evidence_id=f"ev-src-{i}",
                source_id="src-1",
                file_path=f"src/module_{i}.py",
                content=f"def run_{i}(): return {i}",
                claim=f"源码实现 run_{i}",
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                verification_status=VerificationStatus.VERIFIED,
                confidence=0.9,
                collected_at="2026-01-01T00:00:00Z",
            )
        )
    store = EvidenceStore(items=items)
    picked = rank_store(store, limit=8, min_source_verified=2)
    assert {"ev-src-1", "ev-src-2"} <= {item.evidence_id for item in picked}
    digest = render_evidence_digest(store, limit=8, min_source_verified=2)
    assert "ev-src-1" in digest and "ev-src-2" in digest


def test_profile_checks_do_not_penalize_free_length() -> None:
    """自由字数下长文不构成形态问题；章节数与来源限定仍按通用契约提示。"""
    long_body = "## 第一节\n\n" + ("内容" * 400) + "\n\n"
    long_body += "## 第二节\n\n项目 README 提到一次\n\n项目方声称第二次\n\n项目 README 显示第三次\n"
    checks = profile_checks(long_body, QUICK_TAKE, enforce_length=False)
    keys = {check["key"] for check in checks}
    assert "length" not in keys
    assert "source_qualifiers" in keys


def test_engine_module_selection_guarantees_core_source_over_examples() -> None:
    """实际生效的研究模块选择必须在预算内保底纳入通用核心源码目录。"""
    items = [
        EvidenceItem(
            evidence_id="ev-official",
            source_id="src-1",
            content="官方自述：一个类型驱动的示例工具包",
            claim="项目文档声称：示例工具包",
            evidence_type=EvidenceType.OFFICIAL_CLAIM,
            verification_status=VerificationStatus.UNVERIFIED,
            confidence=0.6,
            collected_at="2026-01-01T00:00:00Z",
        )
    ]
    for path, content in (
        ("examples/demo/src/router.py", "def demo_router(): return 1"),
        ("src/core/router.py", "def dispatch(): return 2"),
    ):
        items.append(
            EvidenceItem(
                evidence_id=f"ev-{path}",
                source_id="src-1",
                file_path=path,
                content=content,
                claim=f"源码实现 {path}",
                evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
                verification_status=VerificationStatus.VERIFIED,
                confidence=0.9,
                collected_at="2026-01-01T00:00:00Z",
            )
        )
    store = EvidenceStore(items=items)
    strategy = strategy_for_article_type("project_recommendation")
    selected = select_engine_modules(store, strategy, topic_text="example demo quickstart")
    assert "src/core" in selected


def test_source_expression_revision_can_forbid_new_qualifiers() -> None:
    """来源限定受限形态下，自然化只删减机械重复，不向假设场景注入来源前缀。"""
    content = (
        "> 大家好，这里是测试账号\n\n"
        "## 痛点\n\n你花了一下午调提示词，上线后边界输入直接让解析失败\n\n"
        "## 定位\n\n项目 README 介绍它用什么机制\n\n项目 README 介绍安装方式\n"
    )
    store = EvidenceStore(
        items=[
            EvidenceItem(
                evidence_id="ev-1",
                source_id="src-1",
                content="项目方声称：调提示词、边界输入与解析是核心难题",
                claim="项目方声称：调提示词、边界输入与解析是核心难题",
                evidence_type=EvidenceType.OFFICIAL_CLAIM,
                verification_status=VerificationStatus.UNVERIFIED,
                confidence=0.6,
                collected_at="2026-01-01T00:00:00Z",
            )
        ]
    )
    assert "按项目" not in apply_source_expression_revision(
        content, store, allow_inserts=False
    )[0]
    assert "按项目" in apply_source_expression_revision(
        content, store, allow_inserts=True
    )[0]


def test_hard_claim_tokens_do_not_split_pascal_case_words() -> None:
    """词边界校验避免把 TypeScript 截成 ypeScript 造成无依据标识符误报。"""
    tokens = _hard_claim_tokens("适合已有 TypeScript 类型定义的团队，路径见 src/router.ts")
    assert "ypeScript" not in tokens
    assert "src/router.ts" in tokens
