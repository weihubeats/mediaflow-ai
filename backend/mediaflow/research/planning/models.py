"""研究规划中间产物：仓库研究上下文、动态研究问题、模块评分与覆盖审计。

这些结构只服务于研究规划阶段，不持久化到数据库；最终进入 ResearchReport 的
只有兼容既有 Schema 的 ResearchTask / ResearchGap。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class RepositoryResearchContext(BaseModel):
    """统一研究上下文：完全由现有 EvidenceStore / MaterialCollection 派生，不重复采集。"""

    model_config = ConfigDict(extra="forbid")

    repo_name: str = ""
    repo_description: str = ""
    source_url: str = ""
    project_type: str = ""
    tech_stack: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    directory_structure: list[str] = Field(default_factory=list)
    core_modules: list[str] = Field(default_factory=list)
    entry_files: list[str] = Field(default_factory=list)
    example_dirs: list[str] = Field(default_factory=list)
    test_dirs: list[str] = Field(default_factory=list)
    sampled_files: list[str] = Field(default_factory=list)
    readme_excerpt: str = ""
    readme_claims: list[str] = Field(default_factory=list)
    symbols_by_file: dict[str, list[str]] = Field(default_factory=dict)
    calls_by_file: dict[str, list[str]] = Field(default_factory=dict)
    imports_by_file: dict[str, list[str]] = Field(default_factory=dict)
    file_roles: dict[str, str] = Field(default_factory=dict)
    file_categories: dict[str, str] = Field(default_factory=dict)
    file_modules: dict[str, str] = Field(default_factory=dict)
    file_languages: dict[str, str] = Field(default_factory=dict)
    official_evidence_ids: list[str] = Field(default_factory=list)
    source_evidence_ids: list[str] = Field(default_factory=list)
    test_evidence_ids: list[str] = Field(default_factory=list)
    benchmark_evidence_ids: list[str] = Field(default_factory=list)
    capability_signals: list[str] = Field(default_factory=list)
    content_goal: str = ""
    target_audience: str = ""
    custom_instruction: str = ""
    article_type: str = ""
    article_type_label: str = ""
    source_count: int = 0
    evidence_count: int = 0
    has_readme: bool = False
    has_source_code: bool = False
    has_tests: bool = False
    has_benchmarks: bool = False


class ResearchQuestion(BaseModel):
    """由项目真实内容与创作目标驱动的具体研究问题。"""

    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    research_question: str
    why_it_matters: str = ""
    required_evidence_types: list[str] = Field(default_factory=list)
    expected_findings: list[str] = Field(default_factory=list)
    anchors: list[str] = Field(default_factory=list)
    candidate_modules: list[str] = Field(default_factory=list)
    candidate_files: list[str] = Field(default_factory=list)
    area: str = ""
    score: float = 0.0
    source_backed: bool = False
    official_only: bool = False


class ModuleScore(BaseModel):
    """模块针对研究问题的分解评分，便于解释为何选中该模块。"""

    model_config = ConfigDict(extra="forbid")

    module: str
    total: float = 0.0
    question_relevance: float = 0.0
    symbol_evidence: float = 0.0
    dependency_centrality: float = 0.0
    entry_relationship: float = 0.0
    test_association: float = 0.0
    readme_mention: float = 0.0
    core_prior: float = 0.0
    files: list[str] = Field(default_factory=list)
    matched_symbols: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class TaskCoverage(BaseModel):
    """研究任务的证据覆盖审计结果：明确哪些任务有源码/测试/官方资料，哪些是缺口。"""

    model_config = ConfigDict(extra="forbid")

    task_id: str = ""
    area: str = ""
    status: str = "missing"  # covered | partial | missing
    matched_evidence_ids: list[str] = Field(default_factory=list)
    matched_files: list[str] = Field(default_factory=list)
    matched_official_ids: list[str] = Field(default_factory=list)
    missing_evidence_types: list[str] = Field(default_factory=list)
    note: str = ""
    unresolved_questions: list[str] = Field(default_factory=list)
