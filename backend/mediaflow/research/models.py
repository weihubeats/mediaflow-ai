"""Research Engine 的结构化产物模型：研究任务、研究缺口与可公开引用来源。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ResearchTask(BaseModel):
    """按文章类型生成、必须先回答的研究任务。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str
    area: str
    area_label: str = ""
    question: str
    why_it_matters: str = ""
    evidence_policy: str = "mixed"  # source | documentation | mixed
    required_evidence: str = ""
    candidate_modules: list[str] = Field(default_factory=list)
    candidate_evidence_ids: list[str] = Field(default_factory=list)
    subquestions: list[str] = Field(default_factory=list)
    status: str = "pending"
    # 项目内容驱动的研究规划字段（全部带默认值，兼容旧持久化产物）
    research_question: str = ""
    candidate_files: list[str] = Field(default_factory=list)
    required_evidence_types: list[str] = Field(default_factory=list)
    expected_findings: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)
    coverage_status: str = ""  # covered | partial | missing


class ResearchGap(BaseModel):
    """研究缺口：记录没有答案、只有官方声明、尚未核实或不应写成结论的问题。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    gap_id: str
    kind: str
    # unanswered_question | official_only | unverified_implementation
    # | comparison_caliber | do_not_publish | missing_evidence
    area: str = ""
    question: str
    reason: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    severity: str = "warning"  # blocker | warning | info
    action: str = ""
    should_not_publish: bool = False


class ResearchCitation(BaseModel):
    """可公开引用的证据来源：同时保留原始 URL 与定位后的引用 URL。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_id: str
    label: str
    url: str
    source_url: str = ""
    source_type: str = ""
    file_path: str = ""
    line_start: int | None = None
    line_end: int | None = None
    evidence_type: str = ""
    verification_status: str = ""
    coverage_scope: str = ""
    public_citation_allowed: bool = True
