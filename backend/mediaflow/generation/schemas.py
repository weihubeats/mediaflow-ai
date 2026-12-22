"""生成系统核心 Schema：阶段输入/输出、上下文产物与最终交付。

设计原则：
- 每个阶段只消费显式声明的前置产物，只产出一个强类型产物；
- 所有产物通过 Pydantic 校验，禁止跨阶段靠自由文本拼接传递状态；
- 文章类型、作者档案、平台规则、证据、质量报告分别建模，互不越权。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mediaflow.evidence.models import EvidenceStore, ResearchStatus
from mediaflow.materials.models import (
    MaterialBundle,
    MaterialCollection,
    MaterialSummary,
)


class Artifact(BaseModel):
    """领域产物基类：拒绝未声明字段，冻结以保证阶段间只读隔离。"""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ArticleType(StrEnum):
    """第一阶段支持的 7 种文章类型（只决定写作内容与结构，不决定表达风格）。"""

    PROJECT_RECOMMENDATION = "project_recommendation"
    PROJECT_INTRODUCTION = "project_introduction"
    TECHNICAL_TUTORIAL = "technical_tutorial"
    DEEP_ANALYSIS = "deep_analysis"
    NEWS_COMMENTARY = "news_commentary"
    COMPARISON = "comparison"
    SUMMARY = "summary"


class PipelineStage(StrEnum):
    TASK_CONFIG = "task_config"
    SOURCE_COLLECTION = "source_collection"
    EVIDENCE_EXTRACTION = "evidence_extraction"
    RESEARCH_ANALYSIS = "research_analysis"
    ANGLE_PLANNING = "angle_planning"
    EDITORIAL_BRIEF = "editorial_brief"
    OUTLINE_GENERATION = "outline_generation"
    TITLE_PLANNING = "title_planning"
    ARTICLE_DRAFTING = "article_drafting"
    EDITORIAL_REVISION = "editorial_revision"
    FACTUAL_VALIDATION = "factual_validation"
    STRUCTURAL_VALIDATION = "structural_validation"
    FINAL_QUALITY_GATE = "final_quality_gate"
    TITLE_FINALIZATION = "title_finalization"
    PUBLISHING = "publishing"


STAGE_SEQUENCE: tuple[str, ...] = tuple(stage.value for stage in PipelineStage)

STAGE_LABELS: dict[str, str] = {
    "task_config": "创作任务配置",
    "source_collection": "素材采集",
    "evidence_extraction": "证据提取",
    "research_analysis": "素材研究",
    "angle_planning": "选题角度",
    "editorial_brief": "编辑 Brief",
    "outline_generation": "文章大纲",
    "title_planning": "标题规划（多方向候选）",
    "article_drafting": "文章写作",
    "editorial_revision": "编辑修订",
    "factual_validation": "事实质量检查",
    "structural_validation": "结构质量检查",
    "final_quality_gate": "编辑/平台质量审查与发布门禁",
    "title_finalization": "标题定稿（对照终稿校验）",
    "publishing": "发布打包",
}


# ---- 阶段 1：任务配置 ----


class AuthorProfile(Artifact):
    """作者个人表达档案：只决定怎么表达，不决定写什么或文章结构。"""

    name: str = ""
    enabled: bool = True
    tone: str = ""
    self_reference: str = ""
    fixed_opening: str = ""
    fixed_ending: str = ""
    common_vocabulary: list[str] = Field(default_factory=list)
    sentence_length: str = ""
    paragraph_habit: str = ""
    opinion_expression: str = ""
    colloquial_level: str = ""
    emoji_usage: str = ""
    title_habit: str = ""
    taboos: list[str] = Field(default_factory=list)


class TaskConfig(Artifact):
    """文章创作配置：创作决策的 8 个字段彼此独立建模。

    - article_type 只决定写作目标、核心内容、结构与质量标准；
    - tone / author_profile 决定表达风格；
    - platform 决定排版与平台约束；
    - target_audience / content_goal / custom_instruction 表达读者与发布意图；
    - author_profile 是单篇作者档案覆盖；空字段在服务层合并时沿用设置页作者档案。
    """

    # 素材来源
    source_ids: list[str] = Field(default_factory=list)
    article_id: str | None = None
    manual_title: str = ""
    manual_text: str = ""

    # 创作配置
    platform: str = "wechat"
    article_type: ArticleType = ArticleType.PROJECT_RECOMMENDATION
    target_audience: str = ""
    content_goal: str = ""
    target_words: int = 1500
    tone: str = ""
    author_profile: AuthorProfile = Field(default_factory=AuthorProfile)
    custom_instruction: str = ""

    # 可观测/A-B 实验：固定模型、模型参数与 Prompt 覆盖（不改变阶段输入语义）
    model: str = ""
    model_parameters: dict[str, Any] = Field(default_factory=dict)
    prompt_overrides: dict[str, Any] = Field(default_factory=dict)
    experiment_id: str = ""
    experiment_variable: str = ""
    experiment_arm: str = ""
    experiment_value: Any = None

    @field_validator("model")
    @classmethod
    def _strip_model(cls, value: str) -> str:
        return (value or "").strip()[:100]

    @field_validator("target_words")
    @classmethod
    def _check_words(cls, value: int) -> int:
        if value < 300 or value > 20000:
            raise ValueError("target_words 必须在 300-20000 之间")
        return value

    @field_validator("platform")
    @classmethod
    def _check_platform(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("platform 不能为空")
        return cleaned

    @field_validator("target_audience", "content_goal", "tone", "custom_instruction")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return (value or "").strip()


class PlatformProfile(Artifact):
    key: str
    label: str
    description: str = ""
    content_format: str = "markdown"
    title_rule: str = ""
    heading_rule: str = ""
    paragraph_rule: str = ""
    emoji_rule: str = ""
    markdown_rules: list[str] = Field(default_factory=list)
    length_rule: str = ""
    forbidden: list[str] = Field(default_factory=list)
    mobile_friendly: bool = True
    short_paragraphs: bool = True
    paragraph_max_chars: int = 180
    subheading_frequency: str = ""


class StyleConflict(Artifact):
    """层级冲突诊断：不同风格层级要求不一致时，必须显式记录胜出方与原因。"""

    field: str
    higher_layer: str
    lower_layer: str
    higher_value: str
    lower_value: str
    winner: str
    resolution: str
    message: str


class StyleResolution(Artifact):
    """风格优先级解析结果：事实 > 显式指令 > 作者风格 > 平台规范 > 文章类型默认建议。"""

    priority: list[str] = Field(
        default_factory=lambda: [
            "fact_constraints",
            "custom_instruction",
            "author_profile",
            "platform_profile",
            "article_type",
        ]
    )
    conflicts: list[StyleConflict] = Field(default_factory=list)
    effective: dict[str, str] = Field(default_factory=dict)
    learned_rules: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    article_type_key: str = ""
    article_type_label: str = ""
    summary: str = ""


# ---- 阶段 2：素材采集（原始素材层，与证据层分离） ----

SourceManifestItem = MaterialSummary
SourceBundle = MaterialBundle
SourceCollection = MaterialCollection


# ---- 阶段 3：证据提取（独立 Evidence Engine 产物） ----

# EvidenceStore 来自 mediaflow.evidence.models（items/coverage），此处仅作阶段产物导出。


# ---- 阶段 4：素材研究（按文章类型输出，状态由实际证据覆盖决定） ----


class ResearchFinding(Artifact):
    id: str
    area: str
    claim: str
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.6
    # source_finding / test_finding / benchmark_finding / official_claim / limitation / inference
    kind: str = "source_finding"
    note: str = ""


class ReadmeClaimAssessment(Artifact):
    """对官方声明（official_claim）的独立核验评估：永远不把 README 自述变成已验证事实。"""

    claim: str
    status: str = "official_only"  # source_supported / official_only
    official_evidence_id: str = ""
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    note: str = ""


class ResearchModule(Artifact):
    path: str
    module: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    line_count: int = 0


class ResearchArea(Artifact):
    key: str
    label: str
    status: str = "unknown"  # supported / official_only / unknown
    summary: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    note: str = ""


class ResearchReport(Artifact):
    status: ResearchStatus = ResearchStatus.FAILED
    status_reasons: list[str] = Field(default_factory=list)
    article_type: str = ""
    required_areas: list[str] = Field(default_factory=list)
    areas: list[ResearchArea] = Field(default_factory=list)
    findings: list[ResearchFinding] = Field(default_factory=list)
    readme_claims: list[ReadmeClaimAssessment] = Field(default_factory=list)
    modules: list[ResearchModule] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)


# ---- 阶段 5：选题角度 ----


class AnglePlan(Artifact):
    """选题角度：同时回答读者痛点、核心价值、证据亮点、发布目的、读者行动与局限。"""

    angle: str
    thesis: str
    target_reader: str
    reader_pain: str = ""
    core_value: str = ""
    evidence_highlights: list[str] = Field(default_factory=list)
    publishing_purpose: str = ""
    reader_payoff: str = ""
    desired_reader_action: str = ""
    caveats: list[str] = Field(default_factory=list)
    hook: str = ""
    excluded_angles: list[str] = Field(default_factory=list)
    key_evidence_ids: list[str] = Field(default_factory=list)


# ---- 阶段 6：编辑 Brief ----


class BriefKeyPoint(Artifact):
    """编辑 Brief 中的关键观点：每个观点必须绑定至少一个真实 Evidence ID。"""

    id: str
    point: str
    evidence_ids: list[str] = Field(min_length=1)


class EvidenceMapping(Artifact):
    """核心观点与证据 ID 的明确对应关系。"""

    point_id: str
    point: str
    evidence_ids: list[str] = Field(min_length=1)


class EditorialBrief(Artifact):
    target_reader: str
    reader_problem: str
    reader_payoff: str
    core_message: str
    article_angle: str
    hook: str
    key_points: list[BriefKeyPoint] = Field(default_factory=list)
    evidence_mapping: list[EvidenceMapping] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)
    desired_reader_action: str = ""
    claims_to_label: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    working_title: str = ""


# ---- 阶段 7：文章大纲 ----


class OutlineSection(Artifact):
    id: str
    index: int
    section_title: str
    section_role: str
    reader_question: str
    key_message: str
    evidence_ids: list[str] = Field(default_factory=list)
    writing_direction: str = ""
    estimated_words: int = 300


class ArticleOutline(Artifact):
    """文章大纲：working_title 是规划阶段工作标题，不直接作为最终发布标题。"""

    working_title: str = ""
    # 保留 title 字段供旧产物/局部调用读取；新阶段统一写 working_title 并同步该字段。
    title: str = ""
    sections: list[OutlineSection] = Field(default_factory=list)
    total_target_words: int = 1500


# ---- 标题领域模型（title_planning / title_finalization 共用） ----


class TitleCandidate(Artifact):
    """一个标题候选：评分是模型辅助判断，不是真实点击率预测。"""

    id: str = ""
    title: str
    category: str = "project_value"
    formula: str = ""
    explanation: str = ""
    score: float = 0.0
    score_breakdown: dict[str, float] = Field(default_factory=dict)
    target_audience: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    source_stage: str = ""


class TitleSet(Artifact):
    candidates: list[TitleCandidate] = Field(default_factory=list)
    recommended_candidate_id: str = ""
    selected_candidate_id: str = ""
    generation_model: str = ""
    prompt_version: str = ""
    generation_status: str = "SUCCESS"  # SUCCESS / PARTIAL / FAILED
    instruction: str = ""


# ---- 阶段 8：文章写作 ----


class FactLedgerEntry(Artifact):
    """结构化关键事实台账：编辑修订只保护事实信号，不要求整篇文字不变。"""

    fact_id: str
    original_claim: str
    evidence_ids: list[str] = Field(default_factory=list)
    criticality: str = "important"  # critical / important / normal
    allowed_rewrites: list[str] = Field(default_factory=list)
    section_id: str = ""
    paragraph_index: int = 0
    numbers: list[str] = Field(default_factory=list)
    units: list[str] = Field(default_factory=list)
    comparison_objects: list[str] = Field(default_factory=list)
    source_qualifiers: list[str] = Field(default_factory=list)
    negation_terms: list[str] = Field(default_factory=list)
    conclusion_terms: list[str] = Field(default_factory=list)
    hedges: list[str] = Field(default_factory=list)


class ClaimAttributionRecord(Artifact):
    """Claim Attribution Engine 的结构化记录：证据归属与正文表达分离。"""

    claim_id: str
    claim_text: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    # official_statement / source_verified / third_party_verified / user_experience / inference / unknown
    attribution_type: str = "unknown"
    verification_status: str = "unverified"
    required_qualifier: str = ""
    # 归属作用域：official_document / single_file / module / third_party_source / user_experience / inference
    attribution_scope: str = ""
    source_ids: list[str] = Field(default_factory=list)
    source_urls: list[str] = Field(default_factory=list)
    source_names: list[str] = Field(default_factory=list)
    evidence_types: list[str] = Field(default_factory=list)
    recommended_expression: str = ""
    scope_limit: str = ""
    location: str = ""


ClaimAttribution = ClaimAttributionRecord
ClaimRecord = ClaimAttributionRecord


class ClaimAttributionReport(Artifact):
    claims: list[ClaimAttributionRecord] = Field(default_factory=list)
    by_type: dict[str, int] = Field(default_factory=dict)
    table_attributions: list[dict[str, str]] = Field(default_factory=list)
    unqualified_claims: list[str] = Field(default_factory=list)
    summary: str = ""


class DraftSection(Artifact):
    id: str
    index: int
    title: str
    content: str
    evidence_ids: list[str] = Field(default_factory=list)
    word_count: int = 0
    section_role: str = ""
    writing_goal: str = ""
    target_reader: str = ""
    key_message: str = ""
    word_budget: int = 0
    context: str = ""
    previous_section: str = ""
    next_section: str = ""
    fact_ids: list[str] = Field(default_factory=list)


class DraftSections(Artifact):
    sections: list[DraftSection] = Field(default_factory=list)
    content: str = ""
    word_count: int = 0
    fact_ledger: list[FactLedgerEntry] = Field(default_factory=list)
    claim_attributions: list[ClaimAttributionRecord] = Field(default_factory=list)
    claim_attribution_report: ClaimAttributionReport | None = None


# ---- 阶段 9：编辑修订 ----


class RevisionChange(Artifact):
    task: str = ""
    location: str = ""
    range: str = ""
    description: str
    reason: str = ""
    accepted: bool = True
    paragraph_index: int = 0
    before: str = ""
    after: str = ""
    diff: str = ""


class RevisionDiff(Artifact):
    """一次段落/标题修改前后的 Diff 记录。"""

    diff_id: str = ""
    task: str = ""
    location: str = ""
    paragraph_index: int = 0
    # rewrite / merge / split / delete / insert / reorder / rewrite_heading / rewrite_intro / rewrite_ending
    action: str = "replace"
    before: str = ""
    after: str = ""
    changed: bool = True
    accepted: bool = True
    reason: str = ""
    unified_diff: str = ""


class RevisionFactViolation(Artifact):
    task: str = ""
    fact_id: str = ""
    paragraph_index: int = 0
    kind: str = ""
    original_claim: str = ""
    revised_excerpt: str = ""
    reason: str = ""
    reverted: bool = True


class EditTaskResult(Artifact):
    task: str
    label: str = ""
    status: str = "success"  # success / partial / no_change / failed
    changes: list[RevisionChange] = Field(default_factory=list)
    failed_changes: list[RevisionChange] = Field(default_factory=list)
    violations: list[RevisionFactViolation] = Field(default_factory=list)
    diffs: list[RevisionDiff] = Field(default_factory=list)
    failed_diffs: list[RevisionDiff] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    # 可观测：每个修订任务前后的内容指纹与引入的 Markdown 结构问题
    before_hash: str = ""
    after_hash: str = ""
    introduced_structural_issues: list[dict[str, str]] = Field(default_factory=list)


class DuplicateViewpointFinding(Artifact):
    finding_id: str = ""
    # same_viewpoint / repeated_conclusion / repeated_caveat / opening_ending_repeat / paraphrased_paragraph
    kind: str = "same_viewpoint"
    similarity: float = 0.0
    first_location: str = ""
    first_excerpt: str = ""
    second_location: str = ""
    second_excerpt: str = ""
    message: str = ""
    suggestion: str = ""
    recommended_action: str = ""


class DuplicateViewpointReport(Artifact):
    findings: list[DuplicateViewpointFinding] = Field(default_factory=list)
    has_duplicates: bool = False
    counts_by_kind: dict[str, int] = Field(default_factory=dict)
    summary: str = ""


class ExpressionStyleDimension(Artifact):
    key: str
    label: str
    score: float = 0.0
    status: str = "adequate"  # strong / adequate / weak
    evidence: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)


class ExpressionStyleEvaluation(Artifact):
    article_type: str = ""
    platform: str = ""
    target_profile: str = ""
    overall_score: float = 0.0
    dimensions: list[ExpressionStyleDimension] = Field(default_factory=list)
    scores: dict[str, float] = Field(default_factory=dict)
    strengths: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    over_conservative_count: int = 0
    over_conservative_phrases: list[str] = Field(default_factory=list)
    research_report_term_count: int = 0
    research_report_terms: list[str] = Field(default_factory=list)
    personal_voice_markers: list[str] = Field(default_factory=list)
    emoji_count: int = 0
    colloquial_marker_count: int = 0
    based_on_emoji_or_colloquial: bool = False
    method_note: str = ""
    summary: str = ""


ExpressionStyleReport = ExpressionStyleEvaluation
ExpressionDimension = ExpressionStyleDimension
ExpressionEvaluation = ExpressionStyleEvaluation


DuplicateFinding = DuplicateViewpointFinding
DuplicateReport = DuplicateViewpointReport


class RevisionReport(Artifact):
    content: str
    title: str = ""
    changes: list[RevisionChange] = Field(default_factory=list)
    word_count: int = 0
    notes: list[str] = Field(default_factory=list)
    fact_ledger: list[FactLedgerEntry] = Field(default_factory=list)
    task_results: list[EditTaskResult] = Field(default_factory=list)
    failed_changes: list[RevisionFactViolation] = Field(default_factory=list)
    revision_diffs: list[RevisionDiff] = Field(default_factory=list)
    diffs: list[RevisionDiff] = Field(default_factory=list)
    claim_attributions: list[ClaimAttributionRecord] = Field(default_factory=list)
    claim_attribution_report: ClaimAttributionReport | None = None
    duplicate_report: DuplicateViewpointReport | None = None
    duplicate_viewpoints: DuplicateViewpointReport | None = None
    expression_evaluation: ExpressionStyleEvaluation | None = None


# ---- 阶段 10-12：Article Quality Engine / Publishing Gate ----


class QualityIssue(Artifact):
    """统一质量问题：必须可定位、有严重程度、修复建议与修订状态。"""

    issue_id: str = ""
    category: str = "factual"  # factual / editorial / structural / platform
    code: str
    severity: str = "warning"  # blocker / warning / suggestion
    location: str = ""
    message: str
    fix_suggestion: str = ""
    revision_status: str = "open"  # open / task_created / fixed / manual_required / unresolved
    revision_task_id: str = ""
    excerpt: str = ""


class QualityClaim(Artifact):
    text: str
    status: str  # supported / unsupported / overclaimed
    evidence_ids: list[str] = Field(default_factory=list)
    note: str = ""


class FactualQualityReport(Artifact):
    claims: list[QualityClaim] = Field(default_factory=list)
    issues: list[QualityIssue] = Field(default_factory=list)
    passed: bool = True
    numbers_checked: int = 0
    deterministic_checks: int = 0


class StructuralQualityReport(Artifact):
    issues: list[QualityIssue] = Field(default_factory=list)
    passed: bool = True
    word_count: int = 0
    heading_count: int = 0
    table_count: int = 0
    image_count: int = 0
    checks: dict[str, bool] = Field(default_factory=dict)


class EditorialQualityReport(Artifact):
    issues: list[QualityIssue] = Field(default_factory=list)
    passed: bool = True
    summary: str = ""
    content_hash: str = ""
    claim_attributions: list[ClaimAttributionRecord] = Field(default_factory=list)
    claim_attribution_report: ClaimAttributionReport | None = None
    duplicate_report: DuplicateViewpointReport | None = None
    duplicate_viewpoints: DuplicateViewpointReport | None = None
    expression_evaluation: ExpressionStyleEvaluation | None = None


class PlatformQualityReport(Artifact):
    issues: list[QualityIssue] = Field(default_factory=list)
    passed: bool = True
    platform: str = ""
    summary: str = ""


class QualityFixTask(Artifact):
    task_id: str
    category: str
    action: str
    issue_ids: list[str] = Field(default_factory=list)
    instruction: str = ""
    status: str = "pending"  # pending / applied / failed / manual_required / skipped
    changed: bool = False
    result: str = ""
    error: str = ""


class QualityReport(Artifact):
    """四层质量报告与独立发布门禁。

    status: PASSED / WARNING / BLOCKED。
    - 事实错误、结构破坏、内部 ID 泄漏 → BLOCKED，不可通过确认绕过；
    - 一般编辑/平台风格问题 → WARNING，可由用户人工确认；
    - 无未解决问题 → PASSED。
    """

    status: str = "PASSED"  # PASSED / WARNING / BLOCKED
    publishable: bool = True
    requires_confirmation: bool = False
    blocked: bool = False
    factual: FactualQualityReport = Field(default_factory=FactualQualityReport)
    editorial: EditorialQualityReport = Field(default_factory=EditorialQualityReport)
    structural: StructuralQualityReport = Field(default_factory=StructuralQualityReport)
    platform: PlatformQualityReport = Field(default_factory=PlatformQualityReport)
    issues: list[QualityIssue] = Field(default_factory=list)
    blockers: list[QualityIssue] = Field(default_factory=list)
    warnings: list[QualityIssue] = Field(default_factory=list)
    suggestions: list[QualityIssue] = Field(default_factory=list)
    fix_tasks: list[QualityFixTask] = Field(default_factory=list)
    revised_content: str = ""
    summary: str = ""
    content_hash: str = ""
    layers: dict[str, str] = Field(default_factory=dict)
    claim_attributions: list[ClaimAttributionRecord] = Field(default_factory=list)
    claim_attribution_report: ClaimAttributionReport | None = None
    duplicate_report: DuplicateViewpointReport | None = None
    duplicate_viewpoints: DuplicateViewpointReport | None = None
    expression_evaluation: ExpressionStyleEvaluation | None = None


class FinalArticle(Artifact):
    title: str
    content: str
    word_count: int
    gate_status: str
    evidence_used: list[str] = Field(default_factory=list)
    content_hash: str = ""
    title_candidate_id: str = ""


# ---- 阶段 13：发布打包 ----


class PublicationPackage(Artifact):
    article_id: str
    title: str
    platform: str
    content: str
    word_count: int
    gate_status: str
    ready_to_publish: bool
    requires_confirmation: bool = False
    summary: str = ""
    title_candidate_id: str = ""


class StageOutputMap:
    """stage key -> 输出 Schema。"""


STAGE_OUTPUT_MODELS: dict[str, type[Artifact]] = {
    "task_config": TaskConfig,
    "source_collection": MaterialCollection,
    "evidence_extraction": EvidenceStore,
    "research_analysis": ResearchReport,
    "angle_planning": AnglePlan,
    "editorial_brief": EditorialBrief,
    "outline_generation": ArticleOutline,
    "title_planning": TitleSet,
    "article_drafting": DraftSections,
    "editorial_revision": RevisionReport,
    "factual_validation": FactualQualityReport,
    "structural_validation": StructuralQualityReport,
    "final_quality_gate": QualityReport,
    "title_finalization": TitleSet,
    "publishing": PublicationPackage,
}
