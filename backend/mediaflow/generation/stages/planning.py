"""阶段 4-7：素材研究 → 选题角度 → 编辑 Brief → 文章大纲。

素材研究严格基于独立 Evidence Engine 的证据（EvidenceStore）：
- 研究状态（complete / partial / degraded / failed）由实际证据覆盖决定；
- 按文章类型（Goal）选择研究维度，项目推荐允许引用官方声明但必须标注，深度分析要求源码证据；
- 任何发现都必须引用真实存在的 evidence_id，官方声明永不升级为已验证实现结论。
"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.evidence import (
    EvidenceStore,
    EvidenceType,
    ResearchStatus,
    VerificationStatus,
    assess_research_status,
)
from mediaflow.generation.article_types import (
    definition_for,
    recommended_structure_text,
    render_article_type_guidance,
    required_sections_text,
    role_label,
)
from mediaflow.generation.context import StageInputView
from mediaflow.generation.contracts import Stage, StageFailure
from mediaflow.generation.planning_engine import (
    enrich_editorial_brief,
    plan_outline_progressively,
    render_author_analysis_contract,
    render_planning_strategy,
)
from mediaflow.generation.profiles import (
    render_author_profile_text,
    render_platform_profile_text,
)
from mediaflow.generation.schemas import (
    AnglePlan,
    ArticleOutline,
    ArticleType,
    BriefKeyPoint,
    EditorialBrief,
    EvidenceMapping,
    FactualQualityReport,
    OutlineSection,
    QualityReport,
    ReadmeClaimAssessment,
    ResearchArea,
    ResearchFinding,
    ResearchModule,
    ResearchReport,
    RevisionReport,
    StructuralQualityReport,
    TaskConfig,
    TitleSet,
)
from mediaflow.generation.text import (
    render_evidence_digest,
    render_evidence_list,
    render_research_findings,
)
from mediaflow.generation.titles import (
    TITLE_CATEGORIES,
    TITLE_CATEGORY_LABELS,
    TitleSetError,
    build_title_set,
)
from mediaflow.generation.word_policy import resolve_word_policy
from mediaflow.research import (
    ARTICLE_TYPE_RESEARCH_AREAS,
    build_research_citations,
    build_research_gaps,
    build_research_plan,
    render_research_context,
    render_research_gaps,
    render_research_tasks,
    strategy_for_article_type,
    undeclared_source_paths,
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_EN_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{2,}")
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "are",
    "can", "not", "all", "use", "using", "into", "more", "than", "一个", "可以",
    "支持", "提供", "使用", "通过", "以及", "我们", "这个", "项目",
}

_SOURCE_TYPES = (
    EvidenceType.SOURCE_IMPLEMENTATION,
    EvidenceType.TEST_EVIDENCE,
    EvidenceType.BENCHMARK_EVIDENCE,
)
_FINDING_KINDS = (
    "source_finding",
    "test_finding",
    "benchmark_finding",
    "official_claim",
    "limitation",
    "inference",
)

# 研究维度命中的确定性关键词（用于给出维度覆盖状态与候选证据）
AREA_SIGNALS: dict[str, tuple[str, ...]] = {
    "positioning": (
        "定位", "面向", "purpose", "designed for", "built for", "aims to", "goal",
        "rebuilt", "native app", "替代", "目标用户", "项目定位", "the ide",
    ),
    "core_features": (
        "feature", "features", "支持", "提供", "plugin", "plugins", "插件", "功能",
        "editor", "debugger", "terminal", "language", "search", "tool window",
        "capability", "能力",
    ),
    "pain_points": (
        "痛点", "problem", "slow", "卡顿", "繁琐", "解决", "solve", "bottleneck",
        "replace", "替代", "faster", "太慢", "耗时", "复杂",
    ),
    "performance_highlights": (
        "performance", "benchmark", "fast", "latency", "throughput", "startup",
        "启动", "内存", "memory", "cpu", " ms", "秒",
    ),
    "install_usage": (
        "install", "安装", "homebrew", "brew", "getting started", "quick start",
        "快速开始", "usage", "使用", "启动", "run ", "build", "构建", "command",
        "配置", "setup", "使用流程",
    ),
    "architecture": (
        "architecture", "架构", "module", "模块", "crate", "workspace", "component",
        "分层", "目录", "结构", "layer", "service", "rust core",
    ),
    "implementation": (
        "implementation", "实现", "function", "struct", "impl", "engine", "class",
        "核心", "algorithm", "机制", "source",
    ),
    "call_chains": (
        "调用", "invoke", "dispatch", "handler", "route", "ipc", "rpc", "入口",
    ),
    "tests": ("test", "tests", "测试", "spec", "e2e", "断言", "coverage"),
    "performance": (
        "performance", "benchmark", "latency", "throughput", "内存", "cpu", "性能",
        " ms", "秒",
    ),
    "limitations": (
        "limitation", "限制", "局限", "preview", "实验", "experimental", "not yet",
        "尚未", "known issue", "todo", "wip", "caveat", "仅支持", "不支持", "依赖",
    ),
    "workflow": ("workflow", "flow", "流程", "步骤", "usage", "使用"),
    "examples": ("example", "示例", "demo", "样例"),
    "pitfalls": ("pitfall", "注意", "warning", "限制", "issue"),
    "context": ("background", "背景", "release", "发布", "event", "事件"),
    "evidence": ("benchmark", "对比", "性能", "数据", "compare", "测试"),
    "tradeoffs": ("tradeoff", "权衡", "代价", "缺点", "优点", "限制"),
    "facts": ("release", "发布", "版本", "更新", "event", "事件"),
    "timeline": ("时间线", "timeline", "此前", "随后", "release date", "发布于"),
    "background": ("背景", "history", "此前", "previous"),
    "impact": ("影响", "impact", "意义", "生态"),
    "reactions": ("回应", "评论", "reaction", "response", "community", "社区"),
    "follow_up": ("后续", "接下来", "next", "roadmap", "计划", "即将"),
    "core_highlights": (
        "亮点", "highlight", "feature", "核心", "优势", "capability", "支持", "提供",
        "plugin", "插件", "editor", "编辑器", "terminal", "search", "性能", "fast",
    ),
    "comparison_data": (
        "benchmark", "对比", "compare", "performance", "fast", "latency", "throughput",
        "startup", "启动", "内存", "memory", "cpu", " ms", "秒",
    ),
    "getting_started": (
        "install", "安装", "homebrew", "brew", "getting started", "quick start",
        "快速开始", "usage", "使用", "启动", "run ", "build", "构建", "command",
        "配置", "setup", "体验", "download",
    ),
    "overview": ("overview", "概览", "简介", "是什么", "introduction", "about"),
    "core_capabilities": ("capability", "功能", "feature", "支持", "能力", "提供"),
    "usage": ("usage", "使用", "example", "示例", "workflow", "流程"),
    "maturity": ("maturity", "成熟", "release", "版本", "community", "社区", "贡献"),
    "prerequisites": ("prerequisite", "前置", "要求", "requirements", "环境", "需要"),
    "install_setup": ("install", "安装", "setup", "配置", "homebrew", "brew", "npm", "cargo"),
    "workflow_steps": ("step", "步骤", "workflow", "流程", "command", "命令", "usage", "使用"),
    "verification": ("verify", "验证", "结果", "expected", "预期", "test", "检查"),
    "selection_context": ("选型", "comparison", "对比", "选哪个", "choice", "versus", "vs"),
    "dimensions": ("维度", "dimension", "指标", "metric", "口径", "criteria", "标准"),
    "capabilities": ("capability", "功能", "feature", "能力", "支持"),
    "performance_cost": (
        "performance", "性能", "cost", "成本", "price", "价格", "latency", "内存", "memory",
    ),
    "ecosystem": ("ecosystem", "生态", "community", "社区", "plugin", "插件", "文档"),
    "scenario_fit": ("场景", "scenario", "适合", "fit", "use case", "用例"),
    "key_facts": ("fact", "事实", "数据", "数字", "release", "版本"),
    "key_points": ("要点", "point", "总结", "summary", "结论", "takeaway"),
    "changes": ("变化", "change", "更新", "changelog", "差异", "新增"),
    "open_questions": ("待确认", "未知", "unknown", "问题", "question", "尚未"),
    "sources": ("来源", "source", "链接", "reference", "参考"),
}

_AREA_SIGNAL_BY_KEY: dict[str, tuple[str, ...]] = {
    **AREA_SIGNALS,
    "performance_highlights": AREA_SIGNALS["performance_highlights"],
    "install_usage": tuple(dict.fromkeys(AREA_SIGNALS["install_usage"] + AREA_SIGNALS["workflow"])),
    "comparison_data": tuple(
        dict.fromkeys(AREA_SIGNALS["comparison_data"] + AREA_SIGNALS["performance"])
    ),
    "getting_started": tuple(
        dict.fromkeys(AREA_SIGNALS["getting_started"] + AREA_SIGNALS["workflow"])
    ),
}


def _claim_tokens(text: str) -> set[str]:
    value = (text or "").lower()
    tokens = {word for word in _EN_RE.findall(value) if word not in _STOPWORDS}
    cjk = _CJK_RE.findall(value)
    for i in range(len(cjk) - 1):
        tokens.add(cjk[i] + cjk[i + 1])
    return tokens


def _source_items(store: EvidenceStore) -> list:
    sampled = set(store.coverage.sampled_file_paths or [])
    return [
        item
        for item in store.items
        if item.evidence_type in _SOURCE_TYPES
        and item.file_path
        and (not sampled or item.file_path.strip().lstrip("/") in sampled)
    ]


def _official_items(store: EvidenceStore) -> list:
    return [item for item in store.items if item.evidence_type == EvidenceType.OFFICIAL_CLAIM]


def _readme_assessable(item) -> bool:
    return item.evidence_type == EvidenceType.OFFICIAL_CLAIM


def assess_readme_claims(
    store: EvidenceStore, *, limit: int = 30
) -> list[ReadmeClaimAssessment]:
    """对官方声明做独立核验评估：默认 official_only，命中源码标识也只算有相关线索。"""
    sources = _source_items(store)
    corpus_tokens = _claim_tokens(
        "\n".join(f"{item.claim}\n{item.content}" for item in sources)
    )
    out: list[ReadmeClaimAssessment] = []
    for item in store.items:
        if not _readme_assessable(item):
            continue
        text = (item.content or item.claim).strip()
        tokens = _claim_tokens(text)
        overlap = tokens & corpus_tokens
        supporting: list[str] = []
        if tokens and corpus_tokens and (
            len(overlap) >= 2 or (len(tokens) <= 3 and len(overlap) >= 1)
        ):
            status = "source_supported"
            note = (
                f"采样源码中出现相关标识：{'、'.join(sorted(overlap)[:4])}；"
                "仍属项目方官方声明（unverified），不是独立验证"
            )
            ranked = sorted(
                sources,
                key=lambda src: -len(
                    tokens & _claim_tokens(f"{src.claim}\n{src.content}")
                ),
            )
            for src in ranked[:3]:
                if tokens & _claim_tokens(f"{src.claim}\n{src.content}"):
                    supporting.append(src.evidence_id)
        elif not corpus_tokens:
            status = "official_only"
            note = "当前没有源码证据可核验，仅为项目方官方声明（unverified）"
        else:
            status = "official_only"
            note = "采样源码中未找到对应实现线索，仅为项目方官方声明（unverified）"
        out.append(
            ReadmeClaimAssessment(
                claim=text[:220] or item.claim[:220],
                status=status,
                official_evidence_id=item.evidence_id,
                supporting_evidence_ids=supporting,
                note=note,
                has_metrics=bool(item.metadata.get("has_metrics")),
            )
        )
        if len(out) >= limit:
            break
    return out


def build_modules(store: EvidenceStore) -> list[ResearchModule]:
    grouped: dict[str, list] = {}
    for item in _source_items(store):
        module = str(item.metadata.get("module") or "").strip().strip("/")
        if not module or module == ".":
            parts = item.file_path.strip("/").split("/")
            module = "/".join(parts[:2]) if len(parts) > 2 else parts[0]
        grouped.setdefault(module, []).append(item)
    modules: list[ResearchModule] = []
    for module, items in sorted(
        grouped.items(), key=lambda pair: (-len(pair[1]), pair[0])
    )[:12]:
        line_count = max(
            (item.line_range[1] for item in items if item.line_range), default=1
        )
        modules.append(
            ResearchModule(
                path=module,
                module=module,
                evidence_ids=[item.evidence_id for item in items[:20]],
                line_count=int(line_count),
            )
        )
    return modules


def _area_specs(article_type: Any) -> list[tuple[str, str, str]]:
    key = getattr(article_type, "value", str(article_type))
    return list(
        ARTICLE_TYPE_RESEARCH_AREAS.get(
            key, ARTICLE_TYPE_RESEARCH_AREAS["project_recommendation"]
        )
    )


def _known_evidence_ids(store: EvidenceStore) -> set[str]:
    """有效证据 ID：源码/测试/基准证据必须指向实际采样文件。"""
    sampled = set(store.coverage.sampled_file_paths or [])
    known: set[str] = set()
    for item in store.items:
        if (
            item.evidence_type in _SOURCE_TYPES
            and sampled
            and item.file_path.strip().lstrip("/") not in sampled
        ):
            continue
        known.add(item.evidence_id)
    return known


def _hits(item, keywords: tuple[str, ...]) -> bool:
    text = f"{item.claim}\n{item.content[:4000]}".lower()
    for keyword in keywords:
        kw = keyword.lower().strip()
        if not kw:
            continue
        if re.fullmatch(r"[a-z0-9_ ]+", kw):
            # 英文关键词按词边界匹配，避免 "build" 命中 "build_index" 造成维度误判 supported
            if re.search(rf"(?<![a-z0-9_]){re.escape(kw)}(?![a-z0-9_])", text):
                return True
        elif kw in text:
            return True
    return False


def _call_chain_ids(store: EvidenceStore) -> list[str]:
    ids: list[str] = []
    for item in _source_items(store):
        calls = item.metadata.get("calls")
        if isinstance(calls, list) and calls:
            ids.append(item.evidence_id)
    return ids


def _area_matches(
    key: str,
    store: EvidenceStore,
    sources: list,
    officials: list,
) -> tuple[list[str], list[str], str]:
    """返回 (源码证据 IDs, 官方声明 IDs, 覆盖说明)。确定性规则，不调用模型。"""
    keywords = _AREA_SIGNAL_BY_KEY.get(key, ())
    source_hits = [item for item in sources if keywords and _hits(item, keywords)]
    official_hits = [item for item in officials if keywords and _hits(item, keywords)]
    note = ""

    if key == "tests":
        source_hits = [i for i in sources if i.evidence_type == EvidenceType.TEST_EVIDENCE]
        official_hits = []
        if not source_hits and store.coverage.sampling.get("tests_discovered", 0):
            note = "发现测试文件但未成功采样测试证据"
    elif key in ("implementation", "architecture"):
        impl = [i for i in sources if i.evidence_type == EvidenceType.SOURCE_IMPLEMENTATION]
        if key == "implementation":
            source_hits = list(impl)
        else:
            structured = [
                i for i in impl if str(i.metadata.get("module") or "").strip() not in ("", ".")
            ]
            seen = {i.evidence_id for i in source_hits}
            for item in structured:
                if item.evidence_id not in seen:
                    source_hits.append(item)
                    seen.add(item.evidence_id)
            if store.coverage.module_count:
                note = f"采样覆盖 {store.coverage.module_count} 个源码模块"
    elif key == "call_chains":
        chain_ids = _call_chain_ids(store)
        source_hits = [i for i in sources if i.evidence_id in set(chain_ids)]
        if not source_hits and sources:
            source_keys = {i.evidence_id for i in sources}
            source_hits = [i for i in sources if i.evidence_id in source_keys and _hits(i, keywords)]
            if not source_hits:
                note = "采样范围内未发现可追溯的跨符号调用关系"
        official_hits = list(official_hits)
    elif key in ("performance", "performance_highlights", "comparison_data", "performance_cost"):
        # 性能维度只能由基准/性能源码证据支撑；普通源码里出现 memory/cpu 等标识符不算性能证据
        bench = [i for i in sources if i.evidence_type == EvidenceType.BENCHMARK_EVIDENCE]
        source_hits = list(bench)
        metric_claims = [i for i in officials if i.metadata.get("has_metrics")]
        seen_off = {i.evidence_id for i in official_hits}
        for item in metric_claims:
            if item.evidence_id not in seen_off:
                official_hits.append(item)
                seen_off.add(item.evidence_id)
        if not bench and metric_claims:
            note = "仅发现项目方公布的性能数字（official_claim/unverified），没有基准/测试源码证据"
    elif key == "limitations":
        # 局限只从显式限制/预览声明或限制类发现得出，不做负面臆测
        official_hits = list(official_hits)

    source_ids: list[str] = []
    for item in source_hits:
        if item.evidence_id not in source_ids:
            source_ids.append(item.evidence_id)
    official_ids: list[str] = []
    for item in official_hits:
        if item.evidence_id not in official_ids:
            official_ids.append(item.evidence_id)
    return source_ids, official_ids, note


def assess_research_areas(
    store: EvidenceStore,
    goal: Any,
    findings: list[ResearchFinding],
) -> list[ResearchArea]:
    """按文章类型确定各研究维度的覆盖状态，不用模型输出掩盖证据缺口。"""
    sources = _source_items(store)
    officials = _official_items(store)
    by_area: dict[str, list[ResearchFinding]] = {}
    for finding in findings:
        by_area.setdefault(finding.area, []).append(finding)

    areas: list[ResearchArea] = []
    for key, label, _question in _area_specs(goal):
        source_ids, official_ids, note = _area_matches(key, store, sources, officials)
        area_findings = by_area.get(key, [])
        source_finding_ids = [
            eid
            for finding in area_findings
            if finding.kind in ("source_finding", "test_finding", "benchmark_finding")
            for eid in finding.evidence_ids
        ]
        official_finding_ids = [
            eid
            for finding in area_findings
            if finding.kind == "official_claim"
            for eid in finding.evidence_ids
        ]
        limitation_ids = [
            eid
            for finding in area_findings
            if finding.kind == "limitation"
            for eid in finding.evidence_ids
        ]
        evidence_ids: list[str] = []
        if source_ids or source_finding_ids:
            status = "supported"
            candidates = source_finding_ids + source_ids
        elif limitation_ids and key == "limitations":
            status = "supported"
            candidates = limitation_ids
        elif official_ids or official_finding_ids:
            status = "official_only"
            candidates = official_finding_ids + official_ids
            if not note:
                note = "仅有项目方官方声明（unverified），只能写成项目方说法"
        else:
            status = "unknown"
            candidates = []
            if not note:
                note = "当前采样证据未覆盖该维度，不代表项目没有相关能力"
        for eid in candidates:
            if eid not in evidence_ids:
                evidence_ids.append(eid)
        summary = area_findings[0].claim if area_findings else ""
        areas.append(
            ResearchArea(
                key=key,
                label=label,
                status=status,
                summary=summary[:300],
                evidence_ids=evidence_ids[:8],
                note=note,
            )
        )
    return areas


def _required_areas_text(goal: Any) -> str:
    return "\n".join(
        f"- {key}（{label}）：{question}"
        for key, label, question in _area_specs(goal)
    )


def _normalize_finding(
    raw: Any,
    *,
    by_id: dict,
    allowed_area_keys: set[str],
    store: EvidenceStore | None = None,
) -> ResearchFinding | None:
    """严格校验模型发现：过滤伪造证据 ID/未采样路径，按证据类型强制纠正 kind。"""
    if not isinstance(raw, dict):
        return None
    if store is not None and undeclared_source_paths(raw, store):
        # 模型显式声明了不存在的源码路径，不能把它当成已验证事实
        return None
    claim = str(raw.get("claim") or "").strip()
    if not claim:
        return None
    ids: list[str] = []
    for value in raw.get("evidence_ids") or []:
        item_id = str(value).strip()
        if item_id in by_id and item_id not in ids:
            ids.append(item_id)
    if not ids:
        return None
    referenced = [by_id[item_id] for item_id in ids]

    def _valid_source_ref(item: Any) -> bool:
        if item.evidence_type not in _SOURCE_TYPES or not item.file_path:
            return False
        if store is not None and store.coverage.sampled_file_paths:
            return store.has_sampled_path(item.file_path)
        return True

    if store is not None:
        referenced = [
            item
            for item in referenced
            if item.evidence_type not in _SOURCE_TYPES or _valid_source_ref(item)
        ]
        ids = [item.evidence_id for item in referenced]
        if not ids:
            return None
    source_refs = [i for i in referenced if _valid_source_ref(i)]
    official_refs = [i for i in referenced if i.evidence_type == EvidenceType.OFFICIAL_CLAIM]
    claimed_kind = str(raw.get("kind") or "").strip().lower()
    if claimed_kind not in _FINDING_KINDS:
        claimed_kind = ""

    kind = ""
    selected_ids: list[str] = []
    if claimed_kind in ("source_finding", "test_finding", "benchmark_finding"):
        if not source_refs:
            # README/外部材料不能支撑源码发现：有官方声明则降级，否则丢弃
            if official_refs:
                kind = "official_claim"
                selected_ids = [i.evidence_id for i in official_refs]
            else:
                return None
        else:
            types = {i.evidence_type for i in source_refs}
            if claimed_kind == "benchmark_finding" and EvidenceType.BENCHMARK_EVIDENCE in types:
                kind = "benchmark_finding"
            elif claimed_kind == "test_finding" and EvidenceType.TEST_EVIDENCE in types:
                kind = "test_finding"
            elif EvidenceType.SOURCE_IMPLEMENTATION in types:
                kind = "source_finding"
            elif EvidenceType.TEST_EVIDENCE in types:
                kind = "test_finding"
            else:
                kind = "benchmark_finding"
            selected_ids = [i.evidence_id for i in source_refs]
    elif claimed_kind == "official_claim":
        if not official_refs:
            return None
        kind = "official_claim"
        selected_ids = [i.evidence_id for i in official_refs]
    elif claimed_kind == "limitation":
        if not referenced:
            return None
        kind = "limitation"
        selected_ids = ids
    elif claimed_kind == "inference":
        kind = "inference"
        selected_ids = ids
    else:
        # 未声明 kind：只按引用证据类型推断，不默认当成源码发现
        if source_refs:
            types = {i.evidence_type for i in source_refs}
            if EvidenceType.SOURCE_IMPLEMENTATION in types:
                kind = "source_finding"
            elif EvidenceType.TEST_EVIDENCE in types:
                kind = "test_finding"
            else:
                kind = "benchmark_finding"
            selected_ids = [i.evidence_id for i in source_refs]
        elif official_refs:
            kind = "official_claim"
            selected_ids = [i.evidence_id for i in official_refs]
        else:
            return None

    area = str(raw.get("area") or "").strip()
    if area not in allowed_area_keys:
        matched = next(
            (key for key in allowed_area_keys if key and key in area.lower()),
            "",
        )
        area = matched or (sorted(allowed_area_keys)[0] if allowed_area_keys else "general")
    try:
        confidence = float(raw.get("confidence", 0.6))
    except (TypeError, ValueError):
        confidence = 0.6
    confidence = max(0.0, min(1.0, confidence))
    if kind == "inference":
        confidence = min(confidence, 0.45)
    elif kind == "official_claim":
        confidence = min(confidence, 0.6)
    elif kind in ("source_finding", "test_finding", "benchmark_finding") and source_refs:
        if all(i.verification_status == VerificationStatus.PARTIAL for i in source_refs):
            confidence = min(confidence, 0.75)
    return ResearchFinding(
        id="",
        area=area[:40],
        claim=claim[:300],
        evidence_ids=selected_ids[:6],
        confidence=round(confidence, 2),
        kind=kind,
    )


def _merge_task_coverage(gaps: list[Any], plan_gaps: list[Any], *, limit: int = 32) -> list[Any]:
    """把任务覆盖审计缺口并入研究缺口，保留既有缺口 ID 不冲突。"""
    merged = list(gaps)
    seen = {gap.gap_id for gap in merged}
    for gap in plan_gaps:
        if gap.gap_id not in seen:
            merged.append(gap)
            seen.add(gap.gap_id)
    return merged[:limit]


class ResearchAnalysisStage(Stage):
    key = "research_analysis"
    label = "素材研究"
    reads = ("task_config", "evidence_store")
    # 旧持久化产物可能没有 source_collection：存在时用于增强研究上下文，缺失时自动降级
    optional_reads = ("source_collection",)
    writes = "research_report"
    output_model = ResearchReport
    quality_conditions = (
        "研究结论只引用确定性事实并标注 heuristic",
        "无源码证据时明确降级而不是伪造分析",
    )
    accepted_warnings = ("研究状态 degraded", "部分研究维度缺少证据")
    failure_conditions = ("研究输出不符合 ResearchReport Schema",)
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> ResearchReport:
        config: TaskConfig = inputs.task_config
        store: EvidenceStore = inputs.evidence_store
        status, status_reasons = assess_research_status(store.coverage)
        definition = definition_for(config.article_type)
        specs = _area_specs(config.article_type)
        required_areas = [key for key, _label, _question in specs]
        allowed_areas = set(required_areas)
        modules = build_modules(store)
        claims = assess_readme_claims(store)

        strategy = strategy_for_article_type(config.article_type.value)
        # 研究上下文 + 具体问题 + 模块评分 + 覆盖审计：均由现有素材确定性派生
        plan = build_research_plan(
            store,
            strategy,
            collection=inputs.get("source_collection"),
            config=config,
        )
        selected_modules = plan.selected_modules
        tasks = plan.tasks
        context_text = render_research_context(plan.context)
        task_coverage_notes = [
            f"研究任务 [{task.task_id}] {task.area} 覆盖状态={task.coverage_status or 'unknown'}："
            + "；".join(task.unresolved_questions)
            for task in tasks
            if task.coverage_status in ("partial", "missing")
        ]
        citations = build_research_citations(store)
        strategy_fields: dict[str, Any] = {
            "strategy_mode": strategy.mode,
            "research_depth": strategy.depth,
            "module_budget": strategy.module_budget,
            "selected_modules": selected_modules,
            "tasks": tasks,
            "citations": citations,
        }

        if status == ResearchStatus.FAILED:
            areas = assess_research_areas(store, config.article_type, [])
            gaps, not_to_publish = build_research_gaps(
                article_type=config.article_type.value,
                store=store,
                areas=areas,
                findings=[],
                readme_claims=claims,
                status=status,
                status_reasons=status_reasons,
            )
            gaps = _merge_task_coverage(gaps, plan.gaps)
            unknowns = list(status_reasons) + [gap.question for gap in gaps[:6]]
            return ResearchReport(
                status=status,
                status_reasons=status_reasons,
                article_type=config.article_type.value,
                required_areas=required_areas,
                areas=areas,
                findings=[],
                readme_claims=claims,
                modules=modules,
                unknowns=list(dict.fromkeys(unknowns))[:12],
                gaps=gaps,
                not_to_publish=not_to_publish,
                **strategy_fields,
            )

        if status == ResearchStatus.DEGRADED:
            # 无源码/无模块：明确报告降级，不调用模型编造实现结论
            unknowns = [
                "研究降级：未采样到源码或未识别到源码模块，无法验证实现细节；这不代表项目没有实现"
            ]
            unknowns.extend(status_reasons)
            if claims:
                unknowns.append("当前仅有官方声明（unverified），写作引用时必须标注为项目方说法")
            areas = assess_research_areas(store, config.article_type, [])
            for area in areas:
                if area.status == "unknown":
                    unknowns.append(
                        f"研究维度「{area.label}」缺少可追溯证据：{area.note}"
                    )
            gaps, not_to_publish = build_research_gaps(
                article_type=config.article_type.value,
                store=store,
                areas=areas,
                findings=[],
                readme_claims=claims,
                status=status,
                status_reasons=status_reasons,
            )
            gaps = _merge_task_coverage(gaps, plan.gaps)
            for gap in gaps[:6]:
                unknowns.append(f"研究缺口：{gap.question}")
            return ResearchReport(
                status=status,
                status_reasons=status_reasons,
                article_type=config.article_type.value,
                required_areas=required_areas,
                areas=areas,
                findings=[],
                readme_claims=claims,
                modules=modules,
                unknowns=list(dict.fromkeys(unknowns))[:12],
                gaps=gaps,
                not_to_publish=not_to_publish,
                **strategy_fields,
            )

        # 模型调用前先给出基于证据覆盖的确定性缺口，避免模型把无证据内容写成发现
        provisional_areas = assess_research_areas(store, config.article_type, [])
        provisional_gaps, provisional_not_publish = build_research_gaps(
            article_type=config.article_type.value,
            store=store,
            areas=provisional_areas,
            findings=[],
            readme_claims=claims,
            status=status,
            status_reasons=status_reasons,
        )
        provisional_gaps = _merge_task_coverage(provisional_gaps, plan.gaps)
        provisional_report = ResearchReport(
            gaps=provisional_gaps,
            not_to_publish=provisional_not_publish,
        )
        payload, _ = await runtime.complete_json(
            "gen_research_analysis",
            {
                "article_type_text": render_article_type_guidance(
                    config.article_type, word_policy=resolve_word_policy(config)
                ),
                "article_type_key": config.article_type.value,
                "target_audience": config.target_audience or definition.target_reader,
                "content_goal": config.content_goal or "（未指定）",
                "custom_instruction": config.custom_instruction or "（无额外要求）",
                "research_status": status.value,
                "status_reasons_text": "；".join(status_reasons) or "无",
                "required_areas_text": _required_areas_text(config.article_type),
                "research_strategy_text": (
                    f"研究模式：{strategy.mode}；研究深度：{strategy.depth}；"
                    f"源码模块预算上限：{strategy.module_budget} 个模块（只是上限，"
                    "不要求每种文章类型采集相同数量，也不要求采满）"
                ),
                "research_tasks_text": (
                    (f"仓库研究上下文：\n{context_text}\n\n" if context_text else "")
                    + "本次具体研究任务（由项目内容与创作目标驱动）：\n"
                    + render_research_tasks(tasks)
                    + (
                        "\n任务覆盖审计：\n" + "\n".join(f"- {note}" for note in task_coverage_notes)
                        if task_coverage_notes
                        else ""
                    )
                ),
                "research_gaps_text": render_research_gaps(provisional_report),
                "coverage_text": (
                    f"来源 {store.coverage.source_count} 个；证据 {store.coverage.evidence_count} 条；"
                    f"源码文件 {store.coverage.code_file_count} 个；模块 {store.coverage.module_count} 个；"
                    f"测试证据 {store.coverage.test_file_count} 个；基准证据 {store.coverage.benchmark_evidence_count} 条；"
                    f"官方声明 {store.coverage.official_claim_count} 条（全部 unverified）；"
                    f"已验证 {store.coverage.verified_count} 条；部分证据 {store.coverage.partial_count} 条"
                ),
                "evidence_list": render_evidence_list(store, limit=70),
                "modules_text": (
                    "\n".join(
                        f"- {m.module or m.path}（证据：{', '.join(m.evidence_ids[:5])}）"
                        for m in modules
                    )
                    or "（未识别出源码模块）"
                ),
                "claims_text": (
                    "\n".join(
                        f"- [{claim.status}] {claim.claim}" for claim in claims[:20]
                    )
                    or "（无官方声明）"
                ),
            },
        )

        by_id = store.by_id()
        raw_findings = payload.get("findings")
        if not isinstance(raw_findings, list):
            raw_findings = []
        findings: list[ResearchFinding] = []
        seen: set[str] = set()
        for raw in raw_findings:
            normalized = _normalize_finding(
                raw,
                by_id=by_id,
                allowed_area_keys=allowed_areas,
                store=store,
            )
            if normalized is None:
                continue
            dedupe_key = re.sub(r"\s+", " ", normalized.claim).lower()
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            findings.append(
                normalized.model_copy(update={"id": f"rf-{len(findings) + 1}"})
            )
            if len(findings) >= 16:
                break

        areas = assess_research_areas(store, config.article_type, findings)
        gaps, not_to_publish = build_research_gaps(
            article_type=config.article_type.value,
            store=store,
            areas=areas,
            findings=findings,
            readme_claims=claims,
            status=status,
            status_reasons=status_reasons,
        )
        gaps = _merge_task_coverage(gaps, plan.gaps)
        unknowns_raw = payload.get("unknowns")
        unknowns: list[str] = []
        if isinstance(unknowns_raw, list):
            unknowns = [
                str(item).strip() for item in unknowns_raw if str(item).strip()
            ][:8]
        unknowns.extend(status_reasons[:4])
        for area in areas:
            if area.status == "unknown":
                unknowns.append(
                    f"研究维度「{area.label}」当前证据未覆盖（不代表项目没有该能力）"
                )
        if status != ResearchStatus.COMPLETE:
            unknowns.insert(
                0,
                f"研究状态为 {status.value}：采样覆盖不完整，结论需按证据范围限定",
            )
        if claims and any(c.status == "official_only" for c in claims):
            unknowns.append("部分官方声明未在采样源码中找到对应实现线索，只能标注为项目方说法")
        for gap in gaps[:6]:
            unknowns.append(f"研究缺口：{gap.question}")
        for note in task_coverage_notes[:4]:
            unknowns.append(f"研究任务覆盖检查：{note}")
        return ResearchReport(
            status=status,
            status_reasons=status_reasons,
            article_type=config.article_type.value,
            required_areas=required_areas,
            areas=areas,
            findings=findings,
            readme_claims=claims,
            modules=modules,
            unknowns=list(dict.fromkeys(unknowns))[:16],
            gaps=gaps,
            not_to_publish=not_to_publish,
            **strategy_fields,
        )


def _finding_ids(report: ResearchReport) -> list[str]:
    ids: list[str] = []
    for finding in report.findings:
        for evidence_id in finding.evidence_ids:
            if evidence_id not in ids:
                ids.append(evidence_id)
    return ids


def _clean_text_list(value: Any, *, limit: int = 8, max_len: int = 240) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in result:
            result.append(text[:max_len])
        if len(result) >= limit:
            break
    return result


def _valid_ids(raw: Any, known: set[str], *, limit: int = 6) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for value in raw:
        item = str(value or "").strip()
        if item in known and item not in out:
            out.append(item)
        if len(out) >= limit:
            break
    return out


def _default_reader_action(article_type: ArticleType) -> str:
    if article_type == ArticleType.PROJECT_RECOMMENDATION:
        return "判断是否值得尝试，并按上手步骤完成第一次体验"
    if article_type == ArticleType.TECHNICAL_TUTORIAL:
        return "按步骤完成一次可复现的实践"
    if article_type == ArticleType.DEEP_ANALYSIS:
        return "判断该技术的设计取舍是否适用于自己的系统，并定位进一步阅读的源码或证据"
    if article_type == ArticleType.COMPARISON:
        return "根据自身场景确定首选方案并列出需要自行验证的指标"
    if article_type == ArticleType.NEWS_COMMENTARY:
        return "快速理解事件影响，并知道接下来该关注什么"
    if article_type == ArticleType.SUMMARY:
        return "用最短时间掌握核心要点与待确认问题"
    return "建立对项目的整体认识，并决定是否进一步了解"


class AnglePlanningStage(Stage):
    key = "angle_planning"
    label = "选题角度"
    reads = ("task_config", "evidence_store", "research_report")
    writes = "angle_plan"
    output_model = AnglePlan
    quality_conditions = (
        "角度与文章类型/读者目标一致",
        "关键证据引用来自 evidence_store",
    )
    accepted_warnings = ("素材不足时保留保守角度",)
    failure_conditions = ("角度输出不符合 AnglePlan Schema", "缺少可引用的核心证据")
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> AnglePlan:
        config: TaskConfig = inputs.task_config
        store: EvidenceStore = inputs.evidence_store
        report: ResearchReport = inputs.research_report
        definition = definition_for(config.article_type)
        payload, _ = await runtime.complete_json(
            "gen_angle_planning",
            {
                "article_type_text": render_article_type_guidance(
                    config.article_type, word_policy=resolve_word_policy(config)
                ),
                "article_type_key": config.article_type.value,
                "target_audience": config.target_audience or definition.target_reader,
                "content_goal": config.content_goal or "（未指定）",
                "tone": config.tone or "（未指定，遵循作者档案）",
                "custom_instruction": config.custom_instruction or "（无额外要求）",
                "target_words": config.target_words,
                "word_guidance": resolve_word_policy(config).guidance(),
                "platform": config.platform,
                "research_findings": render_research_findings(report),
                "evidence_digest": render_evidence_digest(
                    store, limit=24, min_source_verified=4
                ),
            },
        )
        angle = str(payload.get("angle") or "").strip()
        thesis = str(payload.get("thesis") or "").strip()
        target_reader = str(
            payload.get("target_reader") or config.target_audience or definition.target_reader
        ).strip()
        if not angle or not thesis or not target_reader:
            raise StageFailure(
                "invalid_angle_plan", "选题角度输出缺少 angle/thesis/target_reader"
            )
        known_ids = _known_evidence_ids(store)
        evidence_ids = _valid_ids(payload.get("key_evidence_ids"), known_ids, limit=6)
        if not evidence_ids:
            candidates = _finding_ids(report) or [item.evidence_id for item in store.items[:4]]
            evidence_ids = [item for item in candidates if item in known_ids][:4]

        highlights = _clean_text_list(payload.get("evidence_highlights"), limit=6)
        if not highlights:
            highlights = [
                finding.claim[:220]
                for finding in report.findings[:4]
                if finding.kind in ("source_finding", "test_finding", "benchmark_finding")
            ]
        caveats = _clean_text_list(payload.get("caveats"), limit=6)
        if not caveats:
            caveats = _clean_text_list(report.unknowns, limit=3)

        publishing_purpose = str(
            payload.get("publishing_purpose") or config.content_goal or ""
        ).strip() or "帮助目标读者理解价值并采取下一步行动"
        reader_payoff = str(
            payload.get("reader_payoff") or payload.get("value_promise") or ""
        ).strip()
        desired_action = str(payload.get("desired_reader_action") or "").strip()
        if not desired_action:
            desired_action = _default_reader_action(config.article_type)

        excluded = payload.get("excluded_angles")
        return AnglePlan(
            angle=angle[:240],
            thesis=thesis[:600],
            target_reader=target_reader[:200],
            reader_pain=str(payload.get("reader_pain") or "")[:300],
            core_value=str(
                payload.get("core_value") or payload.get("value_promise") or ""
            )[:400],
            evidence_highlights=highlights[:6],
            publishing_purpose=publishing_purpose[:300],
            reader_payoff=reader_payoff[:300],
            desired_reader_action=desired_action[:300],
            caveats=caveats[:6],
            hook=str(payload.get("hook") or "")[:240],
            excluded_angles=_clean_text_list(excluded, limit=6, max_len=200),
            key_evidence_ids=evidence_ids[:6],
        )


class EditorialBriefStage(Stage):
    key = "editorial_brief"
    label = "编辑 Brief"
    reads = ("task_config", "evidence_store", "research_report", "angle_plan")
    writes = "editorial_brief"
    output_model = EditorialBrief
    quality_conditions = (
        "Brief 含核心信息、角度、读者价值与必须标注的声称",
        "项目方声称不得升级为已验证事实",
    )
    accepted_warnings = ("项目方声称待验证", "部分章节缺少成本/限制条件")
    failure_conditions = ("Brief 不满足 EditorialBrief Schema", "Brief 缺少核心信息且无法修订")
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> EditorialBrief:
        config: TaskConfig = inputs.task_config
        store: EvidenceStore = inputs.evidence_store
        report: ResearchReport = inputs.research_report
        angle: AnglePlan = inputs.angle_plan
        definition = definition_for(config.article_type)
        payload, _ = await runtime.complete_json(
            "gen_editorial_brief",
            {
                "article_type_text": render_article_type_guidance(
                    config.article_type, word_policy=resolve_word_policy(config)
                ),
                "target_audience": config.target_audience or angle.target_reader,
                "content_goal": config.content_goal or angle.publishing_purpose,
                "tone": config.tone or "（未指定，遵循作者档案）",
                "custom_instruction": config.custom_instruction or "（无额外要求）",
                "target_words": config.target_words,
                "word_guidance": resolve_word_policy(config).guidance(),
                "platform": config.platform,
                "angle_plan": angle.model_dump(mode="json"),
                "planning_strategy_text": render_planning_strategy(config.article_type),
                "author_analysis_contract_text": render_author_analysis_contract(
                    config.article_type
                ),
                "research_findings": render_research_findings(report),
                "evidence_digest": render_evidence_digest(store, limit=28, chars=200),
            },
        )
        known_ids = _known_evidence_ids(store)
        raw_mapping = payload.get("evidence_mapping")
        mapping_ids: dict[str, list[str]] = {}
        if isinstance(raw_mapping, dict):
            for key, value in raw_mapping.items():
                ids = _valid_ids(
                    value.get("evidence_ids") if isinstance(value, dict) else value,
                    known_ids,
                    limit=5,
                )
                if ids:
                    mapping_ids[str(key)] = ids
        elif isinstance(raw_mapping, list):
            for item in raw_mapping:
                if not isinstance(item, dict):
                    continue
                ids = _valid_ids(item.get("evidence_ids"), known_ids, limit=5)
                if not ids:
                    continue
                for key in (item.get("point_id"), item.get("point"), item.get("claim")):
                    text = str(key or "").strip()
                    if text:
                        mapping_ids.setdefault(text, ids)

        raw_points = payload.get("key_points")
        if not isinstance(raw_points, list):
            raw_points = []
        key_points: list[BriefKeyPoint] = []
        for raw in raw_points[:8]:
            if not isinstance(raw, dict):
                continue
            text = str(raw.get("point") or raw.get("text") or "").strip()
            if not text:
                continue
            evidence_ids = _valid_ids(raw.get("evidence_ids"), known_ids, limit=5)
            if not evidence_ids:
                point_id = str(raw.get("id") or "").strip()
                evidence_ids = list(mapping_ids.get(point_id, []) or mapping_ids.get(text, []))
            # 每个关键观点必须绑定 Evidence ID：无有效证据的条目直接丢弃
            if not evidence_ids:
                continue
            key_points.append(
                BriefKeyPoint(
                    id=str(raw.get("id") or f"kp-{len(key_points) + 1}").strip()[:24],
                    point=text[:320],
                    evidence_ids=evidence_ids[:5],
                )
            )
        if not key_points:
            fallback_ids = [eid for eid in angle.key_evidence_ids if eid in known_ids]
            if not fallback_ids and store.items:
                fallback_ids = [item.evidence_id for item in store.items[:2]]
            if fallback_ids:
                key_points = [
                    BriefKeyPoint(
                        id="kp-1",
                        point=(angle.core_value or angle.thesis)[:320],
                        evidence_ids=fallback_ids[:5],
                    )
                ]
        if not key_points:
            raise StageFailure(
                "invalid_brief",
                "编辑 Brief 的关键观点必须绑定有效 Evidence ID，当前没有可用的证据绑定",
            )

        evidence_mapping = [
            EvidenceMapping(
                point_id=point.id,
                point=point.point,
                evidence_ids=list(point.evidence_ids),
            )
            for point in key_points
        ]
        working_title = str(
            payload.get("working_title") or angle.angle or payload.get("core_message") or ""
        ).strip()[:120]
        core_message = str(payload.get("core_message") or angle.thesis).strip()
        if not working_title:
            working_title = core_message[:80] or "未命名文章"
        claims = _clean_text_list(payload.get("claims_to_label"), limit=6, max_len=220)
        if report.readme_claims:
            labels = [
                claim.claim
                for claim in report.readme_claims
                if claim.status != "source_supported"
            ]
            claims = labels[:6] or claims
        caveats = _clean_text_list(payload.get("caveats"), limit=6, max_len=220) or list(
            angle.caveats[:6]
        )
        must_avoid = _clean_text_list(payload.get("must_avoid"), limit=8, max_len=200)
        if not must_avoid:
            must_avoid = list(definition.forbidden_content)

        brief = EditorialBrief(
            target_reader=str(
                payload.get("target_reader") or config.target_audience or angle.target_reader
            ).strip()[:200],
            reader_problem=str(
                payload.get("reader_problem") or angle.reader_pain
            ).strip()[:320],
            reader_payoff=str(
                payload.get("reader_payoff") or angle.reader_payoff
            ).strip()[:320],
            core_message=core_message[:500],
            article_angle=str(payload.get("article_angle") or angle.angle).strip()[:240],
            hook=str(payload.get("hook") or angle.hook).strip()[:240],
            key_points=key_points,
            evidence_mapping=evidence_mapping,
            caveats=caveats[:6],
            desired_reader_action=str(
                payload.get("desired_reader_action") or angle.desired_reader_action
            ).strip()[:300],
            claims_to_label=claims[:6],
            must_avoid=must_avoid[:8],
            working_title=working_title,
        )
        return enrich_editorial_brief(
            brief,
            article_type=config.article_type,
            angle=angle,
            report=report,
            payload=payload,
        )


def _normalize_targets(values: list[Any], total: int) -> list[int]:
    n = len(values)
    if n == 0:
        return []
    per = max(80, total // n)
    result = [per] * n
    for idx, value in enumerate(values):
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = 0
        if parsed >= 80:
            result[idx] = parsed
    diff = total - sum(result)
    result[-1] = max(80, result[-1] + diff)
    return result


_ROLE_INFER_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("痛点", "开场", "场景", "为什么值得读", "pain"), "pain_point"),
    (("项目定位", "定位", "是什么", "positioning"), "positioning"),
    (("核心亮点", "亮点", "核心能力", "highlight", "亮点"), "core_highlight"),
    (("数据对比", "性能对比", "对比", "数据", "benchmark", "comparison"), "data_comparison"),
    (("上手", "安装", "快速体验", "getting started", "install"), "getting_started"),
    (("技术解释", "技术原理", "原理解释", "机制", "技术", "explainer"), "technical_explainer"),
    (("推荐结论", "值不值得", "推荐", "结论", "recommend"), "recommendation"),
    (("项目概览", "概览", "overview"), "overview"),
    (("背景", "background", "timeline", "脉络"), "background"),
    (("核心能力", "能力边界", "关键功能", "capability"), "core_capability"),
    (("使用示例", "使用场景", "示例", "usage", "example"), "usage_example"),
    (("成熟度", "当前状态", "状态与生态", "maturity"), "maturity"),
    (("总结", "小结", "summary"), "summary"),
    (("前置", "前提", "prerequisite"), "prerequisites"),
    (("安装", "环境准备", "setup", "install_setup"), "install_setup"),
    (("操作步骤", "步骤", "工作流", "workflow"), "workflow_steps"),
    (("排错", "常见问题", "troubleshooting", "pitfall"), "troubleshooting"),
    (("下一步", "后续步骤", "next step"), "next_steps"),
    (("问题与范围", "问题范围", "范围", "problem scope"), "problem_scope"),
    (("总体架构", "架构总览", "architecture overview", "架构", "architecture"), "architecture_overview"),
    (("架构", "architecture"), "architecture"),
    (("实现", "机制", "implementation", "mechanism"), "implementation_mechanism"),
    (("验证", "调用链", "测试", "verification", "evidence"), "evidence_verification"),
    (("局限", "取舍", "代价", "limitation", "tradeoff"), "tradeoffs_limitations"),
    (("结论", "适用边界", "conclusion"), "conclusion"),
    (("事件", "事实", "event fact"), "event_facts"),
    (("时间线", "脉络", "timeline"), "timeline"),
    (("核对", "事实核查", "fact check"), "fact_check"),
    (("影响", "impact"), "impact"),
    (("观点", "判断", "opinion"), "opinion"),
    (("后续", "follow", "关注"), "follow_up"),
    (("选型问题", "选型困惑", "selection problem"), "selection_problem"),
    (("对比维度", "维度", "comparison dimension"), "comparison_dimensions"),
    (("能力对比", "功能对比", "capability comparison"), "capability_comparison"),
    (("变化", "更新点", "changes"), "changes"),
    (("开放问题", "待解问题", "open question"), "open_questions"),
    (("事件", "要点", "event"), "event_facts"),
    (("影响", "impact"), "impact"),
    (("观点", "判断", "opinion"), "opinion"),
    (("后续", "follow", "关注"), "follow_up"),
    (("选型", "建议", "selection"), "selection_advice"),
    (("维度", "口径", "dimension"), "comparison_dimensions"),
    (("场景", "适用", "scenario"), "scenario_fit"),
    (("总览", "一句话", "overview"), "one_line_overview"),
    (("要点", "key point", "核心要点"), "key_points"),
    (("事实", "数据", "key fact"), "key_facts"),
    (("来源", "source"), "sources"),
)


def _normalize_section_role(raw_role: Any, article_type: ArticleType) -> str:
    definition = definition_for(article_type)
    allowed = [item.role for item in definition.recommended_structure]
    role = str(raw_role or "").strip().lower().replace("-", "_").replace(" ", "_")
    if role in allowed:
        return role
    for keywords, candidate in _ROLE_INFER_KEYWORDS:
        if candidate in allowed and any(k in role for k in keywords):
            return candidate
    return role[:40] or "custom"


def _normalize_importance(raw: Any) -> str:
    """章节分量归一化：core / supporting / optional，其余默认 supporting。"""
    value = str(raw or "").strip().lower()
    aliases = {
        "核心": "core",
        "主要": "core",
        "重点": "core",
        "main": "core",
        "primary": "core",
        "支撑": "supporting",
        "辅助": "supporting",
        "次要": "optional",
        "可选": "optional",
        "optional": "optional",
        "nice_to_have": "optional",
    }
    value = aliases.get(value, value)
    return value if value in {"core", "supporting", "optional"} else "supporting"


def _infer_role_from_title(title: str, article_type: ArticleType) -> str:
    definition = definition_for(article_type)
    allowed = {item.role for item in definition.recommended_structure}
    lowered = (title or "").lower()
    for keywords, candidate in _ROLE_INFER_KEYWORDS:
        if candidate in allowed and any(k in lowered for k in keywords):
            return candidate
    return ""


def validate_outline_structure(outline: ArticleOutline, article_type: ArticleType) -> None:
    """校验文章大纲覆盖本类型的必要章节，防止所有文章被套成同一种结构。"""
    definition = definition_for(article_type)
    roles = {section.section_role for section in outline.sections}
    missing = [role for role in definition.required_sections if role not in roles]
    if missing:
        labels = "、".join(f"{role}（{role_label(article_type, role)}）" for role in missing)
        raise StageFailure(
            "invalid_outline",
            f"{definition.label}大纲缺少必要章节：{labels}",
        )


class OutlineGenerationStage(Stage):
    key = "outline_generation"
    label = "文章大纲"
    reads = ("task_config", "evidence_store", "research_report", "editorial_brief")
    writes = "article_outline"
    output_model = ArticleOutline
    quality_conditions = (
        "大纲至少包含 2 个有效章节",
        "章节带 section_role 且覆盖文章类型必需角色",
    )
    accepted_warnings = ("章节顺序调整后提示渐进性问题", "建议补充可选的案例章节")
    failure_conditions = ("大纲缺少 sections 数组", "有效章节不足", "缺少文章类型必需章节")
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> ArticleOutline:
        config: TaskConfig = inputs.task_config
        store: EvidenceStore = inputs.evidence_store
        report: ResearchReport = inputs.research_report
        brief: EditorialBrief = inputs.editorial_brief
        payload, _ = await runtime.complete_json(
            "gen_outline_generation",
            {
                "article_type_text": render_article_type_guidance(
                    config.article_type, word_policy=resolve_word_policy(config)
                ),
                "article_type_key": config.article_type.value,
                "recommended_structure_text": recommended_structure_text(config.article_type),
                "required_sections_text": required_sections_text(config.article_type),
                "target_audience": config.target_audience or brief.target_reader,
                "content_goal": config.content_goal or brief.desired_reader_action,
                "custom_instruction": config.custom_instruction or "（无额外要求）",
                "target_words": config.target_words,
                "word_guidance": resolve_word_policy(config).guidance(),
                "platform": config.platform,
                "editorial_brief": brief.model_dump(mode="json"),
                "planning_strategy_text": render_planning_strategy(config.article_type),
                "author_analysis_contract_text": render_author_analysis_contract(
                    config.article_type
                ),
                "research_findings": render_research_findings(report),
                "research_gaps_text": render_research_gaps(report),
                "evidence_digest": render_evidence_digest(store, limit=32, chars=180),
            },
        )
        raw_sections = payload.get("sections")
        if not isinstance(raw_sections, list):
            raise StageFailure("invalid_outline", "大纲输出缺少 sections 数组")
        cleaned: list[dict[str, Any]] = []
        known_ids = _known_evidence_ids(store)
        for raw in raw_sections[:9]:
            if not isinstance(raw, dict):
                continue
            section_title = str(
                raw.get("section_title") or raw.get("title") or ""
            ).strip()
            if not section_title:
                continue
            section_role = _normalize_section_role(raw.get("section_role"), config.article_type)
            if section_role in ("", "custom"):
                inferred = _infer_role_from_title(section_title, config.article_type)
                if inferred:
                    section_role = inferred
            reader_question = str(raw.get("reader_question") or "").strip()
            key_message = str(
                raw.get("key_message") or raw.get("purpose") or ""
            ).strip()
            writing_direction = str(
                raw.get("writing_direction") or raw.get("purpose") or key_message
            ).strip()
            if not key_message:
                key_message = writing_direction or section_title
            if not writing_direction:
                writing_direction = key_message
            if not reader_question:
                reader_question = f"关于「{section_title}」，读者最想知道什么？"
            evidence_ids = _valid_ids(raw.get("evidence_ids"), known_ids, limit=6)
            must_include = _clean_text_list(raw.get("must_include"), limit=6, max_len=200)
            must_avoid = _clean_text_list(raw.get("must_avoid"), limit=8, max_len=200)
            cleaned.append(
                {
                    "section_title": section_title[:80],
                    "section_role": section_role,
                    "importance": _normalize_importance(raw.get("importance")),
                    "reader_question": reader_question[:200],
                    "key_message": key_message[:300],
                    "core_message": key_message[:300],
                    "section_goal": str(raw.get("section_goal") or writing_direction)[:300],
                    "reader_value": str(raw.get("reader_value") or "")[:300],
                    "evidence_ids": evidence_ids,
                    "author_analysis": str(raw.get("author_analysis") or "")[:500],
                    "must_include": must_include,
                    "must_avoid": must_avoid,
                    "previous_section_dependency": str(
                        raw.get("previous_section_dependency") or ""
                    )[:300],
                    "writing_direction": writing_direction[:300],
                    "estimated_words": raw.get("estimated_words", raw.get("target_words")),
                    "expected_word_budget": raw.get(
                        "expected_word_budget",
                        raw.get("estimated_words", raw.get("target_words")),
                    ),
                }
            )
        if len(cleaned) < 2:
            raise StageFailure("invalid_outline", "大纲至少需要 2 个有效章节")
        policy = resolve_word_policy(config)
        raw_targets = [item["estimated_words"] for item in cleaned]
        if policy.enforced:
            targets = _normalize_targets(raw_targets, policy.target or config.target_words)
        else:
            # 未指定字数时不预设每节预算：字数由内容需要决定，避免「每节均摊」导致轻重不分
            targets = [0] * len(cleaned)
        sections = [
            OutlineSection(
                id=f"sec-{idx}",
                section_id=f"sec-{idx}",
                index=idx,
                section_title=item["section_title"],
                section_role=item["section_role"],
                importance=item["importance"],
                reader_question=item["reader_question"],
                key_message=item["key_message"],
                core_message=item["core_message"],
                section_goal=item["section_goal"],
                reader_value=item["reader_value"],
                evidence_ids=item["evidence_ids"],
                author_analysis=item["author_analysis"],
                must_include=item["must_include"],
                must_avoid=item["must_avoid"],
                previous_section_dependency=item["previous_section_dependency"],
                writing_direction=item["writing_direction"],
                estimated_words=targets[idx - 1],
                expected_word_budget=targets[idx - 1],
            )
            for idx, item in enumerate(cleaned, start=1)
        ]
        title = (
            str(payload.get("working_title") or payload.get("title") or brief.working_title).strip()
            or brief.working_title
        )
        outline = ArticleOutline(
            working_title=title[:120],
            title=title[:120],
            sections=sections,
            total_target_words=sum(section.estimated_words for section in sections),
        )
        outline = plan_outline_progressively(
            outline,
            brief,
            config.article_type,
            known_evidence_ids=known_ids,
            normalize_budget=policy.enforced,
        )
        from mediaflow.generation.section_evidence_gate import (
            annotate_outline_evidence_requirements,
        )

        outline, gate = annotate_outline_evidence_requirements(outline, store, report)
        outline = outline.model_copy(update={"evidence_gate_report": gate.to_dict()})
        validate_outline_structure(outline, config.article_type)
        return outline


# ---- 标题规划 / 标题定稿（独立 Stage，独立 Stage Trace） ----


def _title_categories_text() -> str:
    return "、".join(
        f"{key}（{TITLE_CATEGORY_LABELS[key]}）" for key in TITLE_CATEGORIES
    )


def _outline_working_title(outline: ArticleOutline | None, fallback: str = "") -> str:
    if outline is None:
        return fallback
    return (outline.working_title or outline.title or fallback).strip()


class TitlePlanningStage(Stage):
    """创作规划阶段：基于 Angle/Brief/Outline/Evidence 生成 6-8 个不同方向标题。"""

    key = "title_planning"
    label = "标题规划（多方向候选）"
    reads = (
        "task_config",
        "angle_plan",
        "editorial_brief",
        "article_outline",
        "evidence_store",
        "author_profile",
        "platform_profile",
    )
    writes = "title_plan_set"
    output_model = TitleSet
    quality_conditions = (
        "标题候选数量满足最小要求且方向互不重复",
        "候选标题不与正文事实冲突",
    )
    accepted_warnings = ("部分候选标题相似度偏高已被合并",)
    failure_conditions = ("标题候选不符合 TitleSet Schema", "候选数量不足且无法补齐")
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> TitleSet:
        config: TaskConfig = inputs.task_config
        angle: AnglePlan = inputs.angle_plan
        brief: EditorialBrief = inputs.editorial_brief
        outline: ArticleOutline = inputs.article_outline
        store: EvidenceStore = inputs.evidence_store
        working_title = _outline_working_title(outline, brief.working_title)
        payload, record = await runtime.complete_json(
            "gen_title_planning",
            {
                "article_type_text": render_article_type_guidance(
                    config.article_type, word_policy=resolve_word_policy(config)
                ),
                "article_type_key": config.article_type.value,
                "target_audience": config.target_audience or brief.target_reader,
                "content_goal": config.content_goal or brief.desired_reader_action,
                "platform": config.platform,
                "custom_instruction": config.custom_instruction or "（无额外要求）",
                "working_title": working_title,
                "angle_plan": angle.model_dump(mode="json"),
                "editorial_brief": brief.model_dump(mode="json"),
                "article_outline": outline.model_dump(mode="json"),
                "evidence_digest": render_evidence_digest(store, limit=32, chars=220),
                "author_profile_text": render_author_profile_text(inputs.author_profile),
                "platform_profile_text": render_platform_profile_text(inputs.platform_profile),
                "title_count": 8,
                "title_categories_text": _title_categories_text(),
            },
        )
        try:
            title_set = build_title_set(
                payload,
                source_stage="title_planning",
                target_audience=config.target_audience or brief.target_reader,
                evidence_store=store,
                fallback_titles=[working_title],
                model=record.model,
                prompt_version=record.prompt_version,
                min_candidates=6,
                max_candidates=8,
            )
        except TitleSetError as exc:
            raise StageFailure("invalid_title_set", f"标题规划输出不合法：{exc}") from exc
        # 规划阶段只产出候选，不替用户预选最终标题。
        title_set = title_set.model_copy(update={"selected_candidate_id": ""})
        return title_set


class TitleFinalizationStage(Stage):
    """正文完成后：对照终稿删改候选、补充候选并重新计算推荐顺序。"""

    key = "title_finalization"
    label = "标题定稿（对照终稿校验）"
    reads = (
        "task_config",
        "author_profile",
        "platform_profile",
        "editorial_brief",
        "article_outline",
        "angle_plan",
        "evidence_store",
        "title_plan_set",
        "revision_report",
        "factual_validation",
        "structural_validation",
        "validation_report",
    )
    writes = "title_set"
    output_model = TitleSet
    quality_conditions = (
        "定稿标题与最终正文一致且可回退",
        "保留至少 6 个候选并给出推荐顺序",
    )
    accepted_warnings = ("部分候选因与正文冲突被删除", "用户已手动选择标题")
    failure_conditions = ("标题定稿输出不符合 TitleSet Schema", "候选无法对应最终正文")
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> TitleSet:
        config: TaskConfig = inputs.task_config
        brief: EditorialBrief = inputs.editorial_brief
        outline: ArticleOutline = inputs.article_outline
        store: EvidenceStore = inputs.evidence_store
        planning: TitleSet = inputs.title_plan_set
        revision: RevisionReport = inputs.revision_report
        factual: FactualQualityReport = inputs.factual_validation
        structural: StructuralQualityReport = inputs.structural_validation
        report: QualityReport = inputs.validation_report
        content = (report.revised_content or revision.content or "").strip()
        working_title = _outline_working_title(outline, brief.working_title)
        planned_payload = planning.model_dump(mode="json")
        payload, record = await runtime.complete_json(
            "gen_title_finalization",
            {
                "article_type_text": render_article_type_guidance(
                    config.article_type, word_policy=resolve_word_policy(config)
                ),
                "article_type_key": config.article_type.value,
                "target_audience": config.target_audience or brief.target_reader,
                "content_goal": config.content_goal or brief.desired_reader_action,
                "platform": config.platform,
                "custom_instruction": config.custom_instruction or "（无额外要求）",
                "working_title": working_title,
                "article_content": content,
                "planned_title_set": planned_payload,
                "evidence_list": render_evidence_list(store, limit=60, excerpt_chars=320),
                "factual_validation": factual.model_dump(mode="json"),
                "structural_validation": structural.model_dump(mode="json"),
                "editorial_brief": brief.model_dump(mode="json"),
                "angle_plan": inputs.angle_plan.model_dump(mode="json"),
                "article_outline": outline.model_dump(mode="json"),
                "author_profile_text": render_author_profile_text(inputs.author_profile),
                "platform_profile_text": render_platform_profile_text(inputs.platform_profile),
                "title_count": 8,
                "title_categories_text": _title_categories_text(),
            },
        )
        # 先把模型新候选与规划候选放在同一批中，由领域引擎统一校验。
        raw_new = list((payload or {}).get("candidates") or (payload or {}).get("titles") or [])
        raw_plan = [
            item.model_dump(mode="json")
            for item in planning.candidates
        ]
        merged_payload = dict(payload or {})
        merged_payload["candidates"] = raw_new + raw_plan
        try:
            title_set = build_title_set(
                merged_payload,
                source_stage="title_finalization",
                target_audience=config.target_audience or brief.target_reader,
                evidence_store=store,
                final_content=content,
                strict_body=True,
                fallback_titles=[working_title, brief.working_title],
                model=record.model,
                prompt_version=record.prompt_version,
                min_candidates=6,
                max_candidates=8,
            )
        except TitleSetError as exc:
            raise StageFailure("invalid_title_set", f"标题定稿输出不合法：{exc}") from exc
        # 保留规划阶段已选主标题为默认选择；若新标题更高分则由推荐项兜底。
        if not title_set.selected_candidate_id:
            title_set.selected_candidate_id = title_set.recommended_candidate_id
        return title_set
