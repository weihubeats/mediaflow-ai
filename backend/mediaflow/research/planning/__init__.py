"""研究主题识别与任务规划：上下文 → 具体问题 → 模块评分 → 任务与覆盖审计。"""

from __future__ import annotations

from dataclasses import dataclass, field

from mediaflow.evidence.models import EvidenceStore
from mediaflow.materials.models import MaterialCollection
from mediaflow.research.models import ResearchGap, ResearchTask
from mediaflow.research.planning.context import (
    build_repository_context,
    render_research_context,
)
from mediaflow.research.planning.models import (
    ModuleScore,
    RepositoryResearchContext,
    ResearchQuestion,
    TaskCoverage,
)
from mediaflow.research.planning.questions import derive_research_questions
from mediaflow.research.planning.scoring import (
    ModuleIndex,
    score_modules_for_questions,
    select_modules_for_questions,
)
from mediaflow.research.planning.tasks import (
    audit_task_coverage,
    build_planned_tasks,
)
from mediaflow.research.strategy import ResearchStrategy

__all__ = [
    "ModuleIndex",
    "ModuleScore",
    "RepositoryResearchContext",
    "ResearchPlan",
    "ResearchQuestion",
    "TaskCoverage",
    "audit_task_coverage",
    "build_planned_tasks",
    "build_repository_context",
    "build_research_plan",
    "derive_research_questions",
    "render_research_context",
    "score_modules_for_questions",
    "select_modules_for_questions",
]


@dataclass
class ResearchPlan:
    context: RepositoryResearchContext
    questions: list[ResearchQuestion]
    selected_modules: list[str]
    tasks: list[ResearchTask]
    coverage: list[TaskCoverage]
    gaps: list[ResearchGap]
    scores: dict[str, dict[str, ModuleScore]] = field(default_factory=dict)
    index: ModuleIndex | None = None


def build_research_plan(
    store: EvidenceStore,
    strategy: ResearchStrategy,
    *,
    collection: MaterialCollection | None = None,
    config: object = None,
) -> ResearchPlan:
    """统一入口：由现有素材与创作目标构建问题驱动的研究计划。"""
    context = build_repository_context(store, collection=collection, config=config)
    questions = derive_research_questions(context, strategy)
    index = ModuleIndex(context, store)
    scores = score_modules_for_questions(index, questions)
    selected_modules = select_modules_for_questions(index, questions, strategy, scores=scores)
    for question in questions:
        per_module = scores.get(question.key, {})
        top = sorted(per_module.values(), key=lambda item: -item.total)[:3]
        question.candidate_modules = [item.module for item in top]
        question.candidate_files = list(
            dict.fromkeys(path for item in top for path in item.files[:3])
        )[:6]
    tasks = build_planned_tasks(
        store,
        strategy,
        context=context,
        questions=questions,
        index=index,
        scores=scores,
        selected_modules=selected_modules,
    )
    tasks, coverage, gaps = audit_task_coverage(tasks, store, context=context)
    return ResearchPlan(
        context=context,
        questions=questions,
        selected_modules=selected_modules,
        tasks=tasks,
        coverage=coverage,
        gaps=gaps,
        scores=scores,
        index=index,
    )
