"""章节级研究证据完整度门禁（确定性，不新建证据存储）。

复用 `EvidenceStore` / `ResearchReport` / `OutlineSection`，在正式写作前检查：
- 每个章节是否明确研究问题；
- 章节核心结论是否有与之匹配类型的证据（不是只看证据数量）；
- 性能/核心实现/选型判断分别采用不同证据标准；
- 缺口能否在有限预算内定向补充研究；
- 无法补证时降低结论强度，允许输出「目前无法确认」，绝不逼模型编造。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mediaflow.evidence.models import EvidenceStore
from mediaflow.generation.schemas import (
    ArticleOutline,
    OutlineSection,
    ResearchReport,
)
from mediaflow.research.models import ResearchGap, ResearchTask

SOURCE_TYPES = frozenset({"source_implementation", "test_evidence", "benchmark_evidence"})
PERFORMANCE_TYPES = frozenset({"benchmark_evidence"})
DOC_TYPES = frozenset({"official_claim", "external_evidence", "source_implementation"})
_HARD_TOKEN_RE = re.compile(
    r"(?<!\w)(?:[A-Za-z_][A-Za-z0-9_.-]{2,}|\d+(?:\.\d+)?\s*(?:%|MB|GB|KB|ms|s\b)"
    r"|[\w./-]+\.(?:py|ts|tsx|js|go|rs|md|toml|json|yaml|yml|java|cpp|h))"
)
_PERF_RE = re.compile(r"性能|基准|benchmark|吞吐|延迟|耗时|QPS|TPS|内存占用|cpu|fps", re.I)
_IMPL_RE = re.compile(r"核心实现|源码|内部|调用链|调用关系|架构|原理|流程|机制|数据结构|implementation|architecture", re.I)
_JUDGE_RE = re.compile(r"选型|值得|局限|边界|适用|结论|建议|对比|风险|trade-?off|limitation", re.I)


@dataclass(frozen=True)
class ResearchBudget:
    """有限补充研究预算：防止研究循环无限执行。"""

    max_rounds: int = 2
    max_files: int = 8
    max_chars: int = 30000
    max_seconds: float = 30.0


@dataclass(frozen=True)
class SectionEvidenceRequirement:
    section_id: str
    section_title: str
    research_question: str
    required_evidence_types: tuple[str, ...]
    required_source_paths: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    matched_evidence_ids: tuple[str, ...]
    evidence_coverage: str  # sufficient | partial | missing
    research_depth: str  # documentation | implementation | benchmark | judgment
    conclusion_policy: str  # assert_fact | attribute_claim | hedge | cannot_confirm
    unresolved_questions: tuple[str, ...]
    missing_requirements: tuple[str, ...]
    notes: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        return self.evidence_coverage == "sufficient"


@dataclass(frozen=True)
class SectionEvidenceGateReport:
    passed: bool
    sections: tuple[SectionEvidenceRequirement, ...] = ()
    supplemental_rounds: int = 0
    budget_used: dict[str, int | float] = field(default_factory=dict)
    degraded_sections: tuple[str, ...] = ()
    summary: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "sections": [
                {
                    "section_id": item.section_id,
                    "section_title": item.section_title,
                    "research_question": item.research_question,
                    "required_evidence_types": list(item.required_evidence_types),
                    "required_source_paths": list(item.required_source_paths),
                    "evidence_ids": list(item.evidence_ids),
                    "matched_evidence_ids": list(item.matched_evidence_ids),
                    "evidence_coverage": item.evidence_coverage,
                    "research_depth": item.research_depth,
                    "conclusion_policy": item.conclusion_policy,
                    "unresolved_questions": list(item.unresolved_questions),
                    "missing_requirements": list(item.missing_requirements),
                    "notes": list(item.notes),
                }
                for item in self.sections
            ],
            "supplemental_rounds": self.supplemental_rounds,
            "budget_used": dict(self.budget_used),
            "degraded_sections": list(self.degraded_sections),
            "summary": self.summary,
        }


@dataclass(frozen=True)
class SupplementalResearchPlan:
    tasks: tuple[ResearchTask, ...]
    gaps: tuple[ResearchGap, ...]
    rounds: int
    chars_budget: int
    files_budget: int
    exhausted: bool


def infer_research_standard(section: OutlineSection) -> tuple[str, tuple[str, ...], str]:
    """按章节角色与标题推断研究深度、必需证据类型与结论策略。"""
    text = f"{section.section_title} {section.reader_question} {section.section_role}"
    role = section.section_role or ""
    if _PERF_RE.search(text) or role == "evaluation" and _PERF_RE.search(text):
        return "benchmark", ("benchmark_evidence",), "cannot_confirm"
    if _IMPL_RE.search(text) or role in ("implementation", "principle"):
        return "implementation", ("source_implementation",), "cannot_confirm"
    if _JUDGE_RE.search(text) or role in ("evaluation", "conclusion", "comparison"):
        return "judgment", ("official_claim", "source_implementation"), "hedge"
    return "documentation", ("official_claim",), "attribute_claim"


def _hard_tokens(text: str) -> set[str]:
    return {
        token.lower()
        for token in _HARD_TOKEN_RE.findall(text or "")
        if len(token) >= 3
    }


def _candidate_paths(section: OutlineSection, report: ResearchReport | None) -> tuple[str, ...]:
    explicit = [p.strip() for p in section.required_source_paths if p and p.strip()]
    if explicit:
        return tuple(dict.fromkeys(explicit))
    if report is None:
        return ()
    keywords = set(_hard_tokens(f"{section.section_title} {section.reader_question}"))
    ranked: list[tuple[int, str]] = []
    for task in report.tasks:
        for path in task.candidate_files:
            low = path.lower()
            score = sum(1 for kw in keywords if kw in low)
            if score > 0:
                ranked.append((score, path))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return tuple(dict.fromkeys(path for _, path in ranked[:3]))


def evaluate_section_evidence(
    section: OutlineSection,
    store: EvidenceStore,
    report: ResearchReport | None = None,
    *,
    known_ids: set[str] | None = None,
) -> SectionEvidenceRequirement:
    """校验章节核心结论与证据类型的匹配度，而非单纯统计证据条数。"""
    by_id = store.by_id()
    valid_ids = known_ids if known_ids is not None else set(by_id)
    evidence_ids = tuple(eid for eid in section.evidence_ids if eid in valid_ids and eid in by_id)
    matched = [by_id[eid] for eid in evidence_ids]
    depth, inferred_types, missing_policy = infer_research_standard(section)
    required_types = tuple(dict.fromkeys([*section.required_evidence_types, *inferred_types]))
    required_paths = _candidate_paths(section, report)

    types_present = {item.evidence_type.value for item in matched}
    missing_types = tuple(name for name in required_types if name not in types_present)
    path_present = {
        item.file_path.strip().lstrip("/")
        for item in matched
        if item.file_path
    }
    missing_paths = tuple(
        path for path in required_paths
        if path.strip().lstrip("/") not in path_present
    )

    claim_text = " ".join(
        [section.core_message or section.key_message, *section.must_include]
    )
    evidence_text = "\n".join(f"{item.claim}\n{item.content[:4000]}" for item in matched).lower()
    hard_tokens = _hard_tokens(claim_text)
    missing_tokens = sorted(
        token for token in hard_tokens
        if token not in evidence_text and token not in (section.section_title or "").lower()
    )

    missing: list[str] = []
    unresolved: list[str] = []
    notes: list[str] = []
    if not section.reader_question.strip():
        missing.append("缺少明确的研究问题")
        unresolved.append(f"{section.section_title}：本章要回答什么问题？")
    if not evidence_ids:
        missing.append("未关联任何有效证据")
        unresolved.append(f"{section.reader_question or section.section_title}：当前无可用证据")
    if missing_types:
        missing.append(f"缺少必需证据类型：{', '.join(missing_types)}")
        unresolved.append(
            f"{section.reader_question or section.section_title}：需要 {'/'.join(missing_types)} 支撑"
        )
    if missing_paths:
        missing.append(f"未覆盖优先源码路径：{', '.join(missing_paths)}")
        unresolved.append(f"需要读取源码文件：{', '.join(missing_paths)}")
    if missing_tokens:
        missing.append(f"核心表述缺少证据硬 token：{', '.join(missing_tokens[:6])}")
        unresolved.append(f"需核实以下标识符/数值：{', '.join(missing_tokens[:6])}")

    # 证据充分度与结论强度分别判定：性能与核心实现宁可降低结论强度，也不允许编造
    if not evidence_ids or (depth == "benchmark" and "benchmark_evidence" in missing_types):
        coverage = "missing"
        conclusion_policy = "cannot_confirm"
        notes.append("证据不足，禁止写出确定性内部实现/性能结论；可写「目前无法确认」")
    elif missing_types or missing_paths or missing_tokens:
        coverage = "partial"
        conclusion_policy = (
            "attribute_claim"
            if depth == "implementation" and "source_implementation" in missing_types
            else "cannot_confirm"
            if depth == "implementation" and not any(t in SOURCE_TYPES for t in types_present)
            else "hedge"
            if depth in ("judgment", "benchmark")
            else "assert_fact"
        )
        notes.append("仅对已匹配证据范围内的内容下结论，超出部分须标注为项目方说法或推断")
    else:
        coverage = "sufficient"
        conclusion_policy = (
            "assert_fact" if depth in ("implementation", "benchmark")
            else "attribute_claim" if depth == "documentation" and types_present <= {"official_claim"}
            else "hedge" if depth == "judgment"
            else "assert_fact"
        )

    return SectionEvidenceRequirement(
        section_id=section.section_id or section.id,
        section_title=section.section_title,
        research_question=section.reader_question,
        required_evidence_types=required_types,
        required_source_paths=required_paths,
        evidence_ids=evidence_ids,
        matched_evidence_ids=evidence_ids,
        evidence_coverage=coverage,
        research_depth=depth,
        conclusion_policy=conclusion_policy,
        unresolved_questions=tuple(dict.fromkeys(unresolved))[:6],
        missing_requirements=tuple(dict.fromkeys(missing))[:8],
        notes=tuple(notes),
    )


def build_supplemental_research_plan(
    gate: SectionEvidenceGateReport,
    store: EvidenceStore,
    report: ResearchReport | None,
    budget: ResearchBudget | None = None,
    *,
    elapsed_seconds: float = 0.0,
) -> SupplementalResearchPlan:
    """按预算生成定向补充研究任务（只读候选文件，不触发无限循环）。"""
    cfg = budget or ResearchBudget()
    exhausted = elapsed_seconds >= cfg.max_seconds
    requirements = [r for r in gate.sections if not r.passed]
    # 优先补核心实现与性能门禁，其次补文档/判断缺口
    priority = {"benchmark": 0, "implementation": 1, "judgment": 2, "documentation": 3}
    requirements.sort(key=lambda r: (priority.get(r.research_depth, 4), r.section_id))

    sampled = {path.strip().lstrip("/") for path in (store.coverage.sampled_file_paths or [])}
    used_chars = 0
    tasks: list[ResearchTask] = []
    gaps: list[ResearchGap] = []
    used_files: set[str] = set()
    for round_no in range(1, max(0, cfg.max_rounds) + 1):
        if exhausted or len(tasks) >= cfg.max_files:
            exhausted = True
            break
        made_progress = False
        for req in requirements:
            if len(tasks) >= cfg.max_files or used_chars >= cfg.max_chars:
                exhausted = True
                break
            candidates = [
                path for path in req.required_source_paths
                if path.strip().lstrip("/") in sampled
                and path.strip().lstrip("/") not in used_files
            ]
            if not candidates and report is not None:
                for task in report.tasks:
                    for path in task.candidate_files:
                        clean = path.strip().lstrip("/")
                        if clean in sampled and clean not in used_files:
                            candidates.append(clean)
                            break
                    if candidates:
                        break
            if not candidates and not req.unresolved_questions:
                continue
            question = req.unresolved_questions[0] if req.unresolved_questions else req.research_question
            chosen = candidates[: max(1, cfg.max_files - len(tasks))]
            file_chars = sum(min(12000, len(path) * 10 + 2000) for path in chosen)
            if used_chars + file_chars > cfg.max_chars:
                chosen = chosen[:1]
                file_chars = min(12000, len(chosen[0]) * 10 + 2000) if chosen else 0
                if used_chars + file_chars > cfg.max_chars:
                    exhausted = True
                    break
            used_files.update(path.strip().lstrip("/") for path in chosen)
            used_chars += file_chars
            tasks.append(
                ResearchTask(
                    task_id=f"supp-{req.section_id}-r{round_no}",
                    area=req.research_depth,
                    question=question,
                    evidence_policy="source" if req.research_depth in ("implementation", "benchmark") else "mixed",
                    required_evidence="/".join(req.required_evidence_types),
                    candidate_files=chosen,
                    candidate_evidence_ids=list(req.matched_evidence_ids),
                    research_question=question,
                    required_evidence_types=list(req.required_evidence_types),
                    unresolved_questions=list(req.unresolved_questions),
                    status="pending",
                )
            )
            gaps.append(
                ResearchGap(
                    gap_id=f"gap-{req.section_id}-r{round_no}",
                    kind="missing_evidence",
                    area=req.research_depth,
                    question=question,
                    reason="；".join(req.missing_requirements[:3]),
                    evidence_ids=list(req.matched_evidence_ids),
                    severity="blocker" if req.conclusion_policy == "cannot_confirm" else "warning",
                    action=f"定向读取 {', '.join(chosen) if chosen else '相关源码/测试'} 后重新评估章节证据",
                )
            )
            made_progress = True
        if not made_progress:
            break
    return SupplementalResearchPlan(
        tasks=tuple(tasks),
        gaps=tuple(gaps),
        rounds=len(tasks),
        chars_budget=used_chars,
        files_budget=len(used_files),
        exhausted=exhausted or used_chars >= cfg.max_chars or len(tasks) >= cfg.max_files,
    )


def build_section_evidence_gate_report(
    requirements: list[SectionEvidenceRequirement],
    *,
    supplemental_rounds: int = 0,
    budget_used: dict[str, int | float] | None = None,
    degraded_sections: tuple[str, ...] = (),
) -> SectionEvidenceGateReport:
    passed = all(item.passed for item in requirements)
    insufficient = [item.section_id for item in requirements if not item.passed]
    summary = (
        "全部章节核心结论均匹配到所需证据类型"
        if passed
        else f"{len(insufficient)}/{len(requirements)} 个章节证据不足，需补充研究或降低结论强度"
    )
    return SectionEvidenceGateReport(
        passed=passed,
        sections=tuple(requirements),
        supplemental_rounds=supplemental_rounds,
        budget_used=budget_used or {},
        degraded_sections=degraded_sections,
        summary=summary,
    )


def annotate_outline_evidence_requirements(
    outline: ArticleOutline,
    store: EvidenceStore,
    report: ResearchReport | None = None,
    budget: ResearchBudget | None = None,
    *,
    elapsed_seconds: float = 0.0,
) -> tuple[ArticleOutline, SectionEvidenceGateReport]:
    """把章节研究需求与证据完整度结果写回大纲，供写作阶段直接消费。"""
    known_ids = set(store.by_id())
    requirements: list[SectionEvidenceRequirement] = []
    annotated: list[OutlineSection] = []
    for section in outline.sections:
        req = evaluate_section_evidence(section, store, report, known_ids=known_ids)
        requirements.append(req)
        annotated.append(
            section.model_copy(
                update={
                    "research_question": section.research_question or section.reader_question,
                    "required_evidence_types": list(req.required_evidence_types),
                    "required_source_paths": list(req.required_source_paths),
                    "evidence_coverage": req.evidence_coverage,
                    "research_depth": req.research_depth,
                    "conclusion_policy": req.conclusion_policy,
                    "unresolved_questions": list(req.unresolved_questions),
                }
            )
        )
    gate = build_section_evidence_gate_report(requirements)
    plan = build_supplemental_research_plan(
        gate, store, report, budget, elapsed_seconds=elapsed_seconds
    ) if not gate.passed else None
    degraded: list[str] = []
    if plan is not None and plan.tasks:
        # 预算内可补充的章节记入定向研究任务；预算耗尽或无法补证则降级结论强度
        covered = {task.task_id.split("-r")[0].removeprefix("supp-") for task in plan.tasks}
        for req in requirements:
            if req.section_id in covered and not plan.exhausted:
                continue
            if not req.passed:
                degraded.append(req.section_id)
        gate = build_section_evidence_gate_report(
            requirements,
            supplemental_rounds=plan.rounds,
            budget_used={
                "rounds": plan.rounds,
                "chars": plan.chars_budget,
                "files": plan.files_budget,
            },
            degraded_sections=tuple(degraded),
        )
    return outline.model_copy(update={"sections": annotated}), gate


def render_section_evidence_gate(report: SectionEvidenceGateReport) -> str:
    """生成写作阶段可注入的章节证据约束文本。"""
    if not report.sections:
        return ""
    lines = ["【章节研究证据完整度门禁】"]
    for item in report.sections:
        lines.append(
            f"- {item.section_id} {item.section_title}：研究问题={item.research_question or '未定义'}；"
            f"研究深度={item.research_depth}；覆盖={item.evidence_coverage}；"
            f"结论策略={item.conclusion_policy}；已匹配证据={','.join(item.matched_evidence_ids) or '无'}"
        )
        if item.missing_requirements:
            lines.append(f"  证据缺口：{'；'.join(item.missing_requirements)}")
        if item.conclusion_policy == "cannot_confirm":
            lines.append("  强约束：禁止写出未经证据支持的内部实现、调用流程或性能结论；可明确写「目前无法确认」")
        elif item.conclusion_policy == "attribute_claim":
            lines.append("  强约束：只能表述为「项目方/README 声称」，不得扩写成已验证实现")
        elif item.conclusion_policy == "hedge":
            lines.append("  强约束：判断须显式标注为作者推断，并只基于已匹配证据")
    return "\n".join(lines)
