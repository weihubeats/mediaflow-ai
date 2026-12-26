"""任务 D/E：组装具体 ResearchTask 并审计任务证据覆盖。

每个任务显式给出 research_question、why_it_matters、candidate_modules、
candidate_files、required_evidence_types、expected_findings 与 unresolved_questions；
如果某个任务在现有源码/测试/官方资料中找不到对应证据，明确记录缺口并禁止模型补写事实。
"""

from __future__ import annotations

from mediaflow.evidence.models import EvidenceStore, EvidenceType
from mediaflow.research.models import ResearchGap, ResearchTask
from mediaflow.research.planning.context import tokens
from mediaflow.research.planning.models import (
    ModuleScore,
    RepositoryResearchContext,
    ResearchQuestion,
    TaskCoverage,
)
from mediaflow.research.planning.scoring import (
    MAX_EVIDENCE_IDS_PER_TASK,
    MAX_FILES_PER_QUESTION,
    ModuleIndex,
    rank_candidate_files,
)
from mediaflow.research.strategy import (
    REQUIRED_EVIDENCE_BY_POLICY,
    ResearchStrategy,
    ResearchTaskTemplate,
)

_SOURCE_TYPES = (
    EvidenceType.SOURCE_IMPLEMENTATION,
    EvidenceType.TEST_EVIDENCE,
    EvidenceType.BENCHMARK_EVIDENCE,
)
_MISSING_FACT_NOTE = "当前采样中没有对应的源码/测试/官方资料，禁止模型自行补写事实或实现细节"


# 文章类型维度 → 通用机制关注点亲和度（跨项目，不含任何具体项目/行业模板）
_AREA_PROBE_AFFINITY: dict[str, tuple[str, ...]] = {
    "architecture": ("entry_orchestration", "state_storage", "tool_plugin_extension"),
    "implementation": ("entry_orchestration", "type_schema_contract", "state_storage"),
    "call_chains": ("entry_orchestration", "async_concurrency", "parsing_validation"),
    "tests": ("testing_verification",),
    "verification": ("testing_verification",),
    "performance": ("performance_limits",),
    "performance_highlights": ("performance_limits",),
    "comparison_data": ("performance_limits",),
    "performance_cost": ("performance_limits",),
    "limitations": ("performance_limits", "error_recovery"),
    "pitfalls": ("error_recovery", "performance_limits"),
    "getting_started": ("usage_documentation", "config_dependencies"),
    "install_setup": ("usage_documentation", "config_dependencies"),
    "prerequisites": ("config_dependencies", "usage_documentation"),
    "examples": ("usage_documentation",),
    "usage": ("usage_documentation",),
    "workflow_steps": ("entry_orchestration", "usage_documentation"),
}

# 内容核心维度优先使用按用户目标排序的最高分研究问题
_GOAL_LED_AREAS = {
    "core_highlights",
    "core_capabilities",
    "capabilities",
    "implementation",
    "architecture",
    "positioning",
}


def _match_question(
    template: ResearchTaskTemplate,
    questions: list[ResearchQuestion],
    used: set[str],
) -> ResearchQuestion | None:
    if not questions:
        return None
    affinity = _AREA_PROBE_AFFINITY.get(template.area, ())
    template_tokens = tokens(
        f"{template.area} {template.area_label} {template.question} {' '.join(template.subquestions)}"
    )
    best: ResearchQuestion | None = None
    best_score = -1.0
    for rank, question in enumerate(questions):
        q_tokens = tokens(
            f"{question.label} {question.research_question} {' '.join(question.anchors)}"
        )
        score = len(template_tokens & q_tokens) * 0.5
        if question.area == template.area:
            score += 2.0
        if question.key in affinity:
            score += 4.0
        if template.area in _GOAL_LED_AREAS:
            score += max(0.0, 3.0 - rank * 0.6)
        if template.evidence_policy == "source" and question.source_backed:
            score += 1.0
        if template.evidence_policy == "documentation" and question.official_only:
            score += 0.5
        if question.key in used:
            score -= 8.0
        if score > best_score:
            best_score = score
            best = question
    return best


def _evidence_types_for(
    template: ResearchTaskTemplate,
    question: ResearchQuestion | None,
) -> list[str]:
    base = list(question.required_evidence_types) if question else ["source_implementation", "official_claim"]
    if template.evidence_policy == "source":
        return [e for e in base if e in _SOURCE_TYPES] or ["source_implementation"]
    if template.evidence_policy == "documentation":
        return ["official_claim", *[e for e in base if e in _SOURCE_TYPES]]
    return list(dict.fromkeys(base)) or ["source_implementation", "official_claim"]


def _evidence_ids_for_files(
    store: EvidenceStore,
    files: list[str],
    sampled: set[str],
    limit: int = MAX_EVIDENCE_IDS_PER_TASK,
) -> list[str]:
    allowed = set(files)
    out: list[str] = []
    for item in store.items:
        if item.evidence_type not in _SOURCE_TYPES or not item.file_path:
            continue
        path = item.file_path.strip().lstrip("/")
        if path not in allowed or (sampled and path not in sampled):
            continue
        if item.evidence_id not in out:
            out.append(item.evidence_id)
        if len(out) >= limit:
            break
    return out


def _official_ids_for_question(
    store: EvidenceStore,
    question: ResearchQuestion | None,
    limit: int = MAX_EVIDENCE_IDS_PER_TASK,
) -> list[str]:
    q_tokens = tokens(
        f"{question.research_question} {' '.join(question.anchors)}" if question else ""
    )
    scored: list[tuple[int, str]] = []
    for item in store.items:
        if item.evidence_type != EvidenceType.OFFICIAL_CLAIM:
            continue
        score = len(q_tokens & tokens(f"{item.claim} {item.content[:400]}"))
        scored.append((score, item.evidence_id))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [eid for score, eid in scored if score > 0][:limit] or [eid for _s, eid in scored[:2]]


def build_planned_tasks(
    store: EvidenceStore,
    strategy: ResearchStrategy,
    *,
    context: RepositoryResearchContext,
    questions: list[ResearchQuestion],
    index: ModuleIndex,
    scores: dict[str, dict[str, ModuleScore]],
    selected_modules: list[str],
) -> list[ResearchTask]:
    """把文章类型策略与项目驱动的具体研究问题合并为可执行 ResearchTask。"""
    sampled = store.sampled_paths()
    used_questions: set[str] = set()
    tasks: list[ResearchTask] = []
    selected_set = set(selected_modules)
    fallback_files = sorted(
        path
        for path, record in index.files.items()
        if record.module in selected_set and record.evidence_ids
    )[:MAX_FILES_PER_QUESTION]

    for index_no, template in enumerate(strategy.tasks, start=1):
        question = _match_question(template, questions, used_questions)
        if question is not None:
            used_questions.add(question.key)
        per_module = scores.get(question.key, {}) if question else {}
        if template.evidence_policy == "documentation":
            candidate_files: list[str] = []
        elif question is not None:
            candidate_files = rank_candidate_files(
                question, index, selected_modules, per_question_scores=per_module
            )
        else:
            candidate_files = list(fallback_files)

        candidate_modules = list(
            dict.fromkeys(
                index.files[path].module for path in candidate_files if path in index.files
            )
        )
        if not candidate_modules:
            candidate_modules = list(selected_modules[:2])

        if template.evidence_policy == "documentation":
            evidence_ids = _official_ids_for_question(store, question)
        else:
            evidence_ids = _evidence_ids_for_files(store, candidate_files, sampled)
            if template.evidence_policy == "mixed" and len(evidence_ids) < 3:
                evidence_ids = list(
                    dict.fromkeys([*evidence_ids, *_official_ids_for_question(store, question, limit=2)])
                )[:MAX_EVIDENCE_IDS_PER_TASK]

        required_types = _evidence_types_for(template, question)
        expected_findings = (
            list(question.expected_findings[:4])
            if question
            else list(template.subquestions[:3]) or [template.question]
        )
        subquestions = list(
            dict.fromkeys([*template.subquestions, *expected_findings[:2]])
        )[:6]
        why = template.why_it_matters
        if question and question.why_it_matters and question.why_it_matters not in why:
            why = f"{why} {question.why_it_matters}"[:320]
        research_question = question.research_question if question else template.question
        tasks.append(
            ResearchTask(
                task_id=f"task-{index_no}",
                area=template.area,
                area_label=template.area_label,
                question=research_question,
                research_question=research_question,
                why_it_matters=why,
                evidence_policy=template.evidence_policy,
                required_evidence=REQUIRED_EVIDENCE_BY_POLICY.get(
                    template.evidence_policy, REQUIRED_EVIDENCE_BY_POLICY["mixed"]
                ),
                required_evidence_types=required_types,
                candidate_modules=candidate_modules,
                candidate_files=candidate_files,
                candidate_evidence_ids=evidence_ids,
                subquestions=subquestions,
                expected_findings=expected_findings,
                unresolved_questions=[],
                status="pending",
            )
        )
    return tasks


def _fallback_matching_evidence(
    store: EvidenceStore,
    task: ResearchTask,
    sampled: set[str],
    limit: int = 4,
) -> list[str]:
    """候选证据为空时，回退扫描全证据集合，避免漏报实际存在的证据。"""
    q_tokens = tokens(f"{task.research_question} {' '.join(task.expected_findings)}")
    if not q_tokens:
        return []
    scored: list[tuple[int, str]] = []
    for item in store.items:
        if item.evidence_type in _SOURCE_TYPES and item.file_path:
            if sampled and item.file_path.strip().lstrip("/") not in sampled:
                continue
        elif item.evidence_type != EvidenceType.OFFICIAL_CLAIM:
            continue
        score = len(q_tokens & tokens(f"{item.claim} {item.content[:400]} {item.file_path}"))
        if score > 0:
            scored.append((score, item.evidence_id))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [eid for _score, eid in scored[:limit]]


def audit_task_coverage(
    tasks: list[ResearchTask],
    store: EvidenceStore,
    *,
    context: RepositoryResearchContext | None = None,
) -> tuple[list[ResearchTask], list[TaskCoverage], list[ResearchGap]]:
    """任务 E：核对每个研究任务是否有对应的源码/测试/官方资料，输出显式缺口。"""
    by_id = store.by_id()
    sampled = store.sampled_paths()
    updated: list[ResearchTask] = []
    audits: list[TaskCoverage] = []
    gaps: list[ResearchGap] = []

    for task in tasks:
        evidence_ids = list(task.candidate_evidence_ids)
        matched = [eid for eid in evidence_ids if eid in by_id]
        if not matched:
            matched = _fallback_matching_evidence(store, task, sampled)
        matched_types = {by_id[eid].evidence_type for eid in matched if eid in by_id}
        source_ids = [eid for eid in matched if by_id[eid].evidence_type in _SOURCE_TYPES]
        official_ids = [eid for eid in matched if by_id[eid].evidence_type == EvidenceType.OFFICIAL_CLAIM]
        matched_files = list(
            dict.fromkeys(
                by_id[eid].file_path.strip().lstrip("/")
                for eid in source_ids
                if by_id[eid].file_path
            )
        )
        missing_types = [
            kind for kind in task.required_evidence_types if kind not in {t.value for t in matched_types}
        ]
        if source_ids and (not missing_types or task.evidence_policy == "mixed"):
            status = "covered"
            note = "已匹配到采样源码/测试/基准证据"
        elif source_ids or official_ids:
            status = "partial"
            note = (
                "仅有官方声明（unverified），没有可核对的源码/测试证据"
                if not source_ids
                else "部分所需证据类型未覆盖：" + "、".join(missing_types)
            )
        else:
            status = "missing"
            note = _MISSING_FACT_NOTE

        unresolved: list[str] = []
        if status != "covered":
            unresolved.append(note)
            if missing_types:
                unresolved.append("缺少证据类型：" + "、".join(missing_types))
            unresolved.append(f"待回答：{task.research_question[:140]}")

        audit = TaskCoverage(
            task_id=task.task_id,
            area=task.area,
            status=status,
            matched_evidence_ids=matched[:MAX_EVIDENCE_IDS_PER_TASK],
            matched_files=matched_files[:MAX_FILES_PER_QUESTION],
            matched_official_ids=official_ids[:MAX_EVIDENCE_IDS_PER_TASK],
            missing_evidence_types=missing_types,
            note=note,
            unresolved_questions=unresolved[:3],
        )
        audits.append(audit)
        updated.append(
            task.model_copy(
                update={
                    "candidate_evidence_ids": matched[:MAX_EVIDENCE_IDS_PER_TASK],
                    "unresolved_questions": unresolved[:3],
                    "coverage_status": status,
                }
            )
        )
        if status != "covered":
            gaps.append(
                ResearchGap(
                    gap_id=f"gap-task-{task.task_id}",
                    kind="unanswered_question" if status == "missing" else "official_only",
                    area=task.area,
                    question=task.research_question[:300],
                    reason=note,
                    evidence_ids=matched[:6],
                    severity="blocker" if status == "missing" and task.evidence_policy == "source" else "warning",
                    action=(
                        f"{_MISSING_FACT_NOTE}；在大纲与正文中保留为待确认问题"
                        if status == "missing"
                        else "只能按证据类型标注为项目方说法，不得升级为源码已验证结论"
                    ),
                    should_not_publish=bool(status == "missing" and task.evidence_policy == "source"),
                )
            )
    return updated, audits, gaps
