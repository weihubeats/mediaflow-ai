"""Research Engine 公共出口。"""

from mediaflow.research.engine import (
    attach_reference_section,
    build_research_citations,
    build_research_gaps,
    build_research_tasks,
    citation_label,
    render_research_gaps,
    render_research_tasks,
    select_citation_items,
    select_research_modules,
    undeclared_source_paths,
)
from mediaflow.research.models import ResearchCitation, ResearchGap, ResearchTask
from mediaflow.research.strategy import (
    ARTICLE_TYPE_RESEARCH_AREAS,
    GOAL_RESEARCH_AREAS,
    REQUIRED_EVIDENCE_BY_POLICY,
    ResearchStrategy,
    ResearchTaskTemplate,
    area_specs_for,
    repository_research_inputs,
    research_strategy_for,
    strategy_for_article_type,
)

__all__ = [
    "ARTICLE_TYPE_RESEARCH_AREAS",
    "GOAL_RESEARCH_AREAS",
    "REQUIRED_EVIDENCE_BY_POLICY",
    "ResearchCitation",
    "ResearchGap",
    "ResearchStrategy",
    "ResearchTask",
    "ResearchTaskTemplate",
    "area_specs_for",
    "attach_reference_section",
    "build_research_citations",
    "build_research_gaps",
    "build_research_tasks",
    "citation_label",
    "render_research_gaps",
    "render_research_tasks",
    "repository_research_inputs",
    "research_strategy_for",
    "select_citation_items",
    "select_research_modules",
    "strategy_for_article_type",
    "undeclared_source_paths",
]
