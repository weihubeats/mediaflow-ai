"""生成系统核心 Schema：阶段输入/输出、上下文产物与最终交付。

设计原则：
- 每个阶段只消费显式声明的前置产物，只产出一个强类型产物；
- 所有产物通过 Pydantic 校验，禁止跨阶段靠自由文本拼接传递状态；
- 文章类型、作者档案、平台规则、证据、质量报告分别建模，互不越权。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mediaflow.evidence.models import EvidenceStore, ResearchStatus
from mediaflow.materials.models import (
    MaterialBundle,
    MaterialCollection,
    MaterialSummary,
)
from mediaflow.research.models import ResearchCitation, ResearchGap, ResearchTask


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
    IMAGE_PLANNING = "image_planning"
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
    "image_planning": "配图规划",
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
    opening_enabled: bool = True
    ending_enabled: bool = True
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
    # 字数策略：空 = 自由写作（默认）；target/range/platform_limit 需显式启用
    word_mode: str = ""
    word_min: int = 0
    word_max: int = 0
    tone: str = ""
    # 文章形态档：空 = 按文章类型与目标字数自动推断（quick_take / deep_review）
    writing_profile: str = ""
    # 参考资料策略：auto = GitHub 仓库折叠成一条链接；detailed = 证据级条目
    reference_policy: str = "auto"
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

    @field_validator("word_mode")
    @classmethod
    def _check_word_mode(cls, value: str) -> str:
        mode = (value or "").strip().lower()
        if mode not in ("", "free", "target", "range", "platform_limit"):
            raise ValueError("word_mode 必须是 free/target/range/platform_limit 或留空")
        return mode

    @field_validator("word_min", "word_max")
    @classmethod
    def _check_word_bounds(cls, value: int) -> int:
        if value < 0 or value > 20000:
            raise ValueError("word_min/word_max 必须在 0-20000 之间")
        return value

    @field_validator("platform")
    @classmethod
    def _check_platform(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("platform 不能为空")
        return cleaned

    @field_validator("writing_profile")
    @classmethod
    def _check_writing_profile(cls, value: str) -> str:
        cleaned = (value or "").strip().lower()
        if cleaned not in ("", "quick_take", "deep_review"):
            raise ValueError("writing_profile 必须是 quick_take / deep_review 或留空")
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
    learned_rule_details: list[dict[str, Any]] = Field(default_factory=list)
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
    has_metrics: bool = False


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
    # Research Engine 升级：深度策略、研究任务、结构化缺口与可公开引用来源
    strategy_mode: str = ""
    research_depth: str = ""
    module_budget: int = 0
    selected_modules: list[str] = Field(default_factory=list)
    tasks: list[ResearchTask] = Field(default_factory=list)
    gaps: list[ResearchGap] = Field(default_factory=list)
    citations: list[ResearchCitation] = Field(default_factory=list)
    not_to_publish: list[str] = Field(default_factory=list)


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
    # Editorial Planning 升级：显式区分已知事实 / 项目方观点 / 作者分析 / 作者结论
    known_facts: list[str] = Field(default_factory=list)
    project_claims: list[str] = Field(default_factory=list)
    author_analysis: list[str] = Field(default_factory=list)
    author_conclusion: str = ""
    section_strategy: str = ""


# ---- 阶段 7：文章大纲 ----


class OutlineProgressionIssue(Artifact):
    """整篇文章章节递进检查发现的问题。"""

    issue_id: str = ""
    # opening_missing_real_question / weak_section_progression / duplicate_section_task /
    # duplicate_feature_intro / premature_conclusion / ending_repeats_opening /
    # missing_author_analysis / missing_reader_value / missing_section_goal / invalid_evidence
    code: str
    severity: str = "warning"  # blocker / warning / suggestion
    section_ids: list[str] = Field(default_factory=list)
    message: str
    suggestion: str = ""
    action: str = ""


class OutlineProgressionReport(Artifact):
    """规划阶段的整篇章节递进报告：结构化 checks 供后续阶段与测试读取。"""

    passed: bool = True
    checks: dict[str, bool] = Field(default_factory=dict)
    issues: list[OutlineProgressionIssue] = Field(default_factory=list)
    merged_section_ids: list[str] = Field(default_factory=list)
    replanned_section_ids: list[str] = Field(default_factory=list)
    summary: str = ""


class SectionRevisionTask(Artifact):
    """章节写作后的局部修改任务：只重写目标章节，不要求整篇返工。"""

    task_id: str
    section_id: str
    section_title: str = ""
    task_type: str = "local_section_revision"
    issue: str = ""
    instruction: str = ""
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    author_analysis: str = ""
    priority: str = "high"


class SectionIncrementCheck(Artifact):
    """单个章节相对于前文章节的内容增量检查结果。"""

    section_id: str
    section_title: str = ""
    status: str = "sufficient"  # sufficient / low_increment / duplicate
    has_increment: bool = True
    new_facts: list[str] = Field(default_factory=list)
    new_evidence_ids: list[str] = Field(default_factory=list)
    new_viewpoints: list[str] = Field(default_factory=list)
    new_explanations: list[str] = Field(default_factory=list)
    new_reader_actions: list[str] = Field(default_factory=list)
    repeated_of: list[str] = Field(default_factory=list)
    semantic_similarity: float = 0.0
    goal_alignment: float = 0.0
    has_author_analysis: bool = False
    reason: str = ""
    local_revision_task: SectionRevisionTask | None = None


class SectionIncrementReport(Artifact):
    sections: list[SectionIncrementCheck] = Field(default_factory=list)
    local_revision_tasks: list[SectionRevisionTask] = Field(default_factory=list)
    has_low_increment_sections: bool = False
    summary: str = ""


class OutlineSection(Artifact):
    id: str = ""
    section_id: str = ""
    index: int
    section_title: str
    section_role: str
    # 章节在全文中的分量：core / supporting / optional；决定篇幅与取舍，不改变结构校验
    importance: str = "supporting"
    reader_question: str
    key_message: str = ""
    core_message: str = ""
    section_goal: str = ""
    reader_value: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    author_analysis: str = ""
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    previous_section_dependency: str = ""
    writing_direction: str = ""
    estimated_words: int = 300
    expected_word_budget: int = 0
    # 章节研究需求与证据完整度门禁（全部带默认值，兼容旧大纲产物）
    research_question: str = ""
    required_evidence_types: list[str] = Field(default_factory=list)
    required_source_paths: list[str] = Field(default_factory=list)
    evidence_coverage: str = ""
    research_depth: str = ""
    conclusion_policy: str = ""
    unresolved_questions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sync_section_editorial_plan(self) -> OutlineSection:
        if not self.id and self.section_id:
            object.__setattr__(self, "id", self.section_id)
        if not self.section_id and self.id:
            object.__setattr__(self, "section_id", self.id)
        if not self.research_question and self.reader_question:
            object.__setattr__(self, "research_question", self.reader_question)
        if not self.reader_question and self.research_question:
            object.__setattr__(self, "reader_question", self.research_question)
        if not self.key_message and self.core_message:
            object.__setattr__(self, "key_message", self.core_message)
        if not self.core_message and self.key_message:
            object.__setattr__(self, "core_message", self.key_message)
        if not self.writing_direction and self.section_goal:
            object.__setattr__(self, "writing_direction", self.section_goal)
        if not self.section_goal and self.writing_direction:
            object.__setattr__(self, "section_goal", self.writing_direction)
        if not self.estimated_words and self.expected_word_budget:
            object.__setattr__(self, "estimated_words", self.expected_word_budget)
        if not self.expected_word_budget and self.estimated_words:
            object.__setattr__(self, "expected_word_budget", self.estimated_words)
        return self


class ArticleOutline(Artifact):
    """文章大纲：working_title 是规划阶段工作标题，不直接作为最终发布标题。"""

    working_title: str = ""
    # 保留 title 字段供旧产物/局部调用读取；新阶段统一写 working_title 并同步该字段。
    title: str = ""
    sections: list[OutlineSection] = Field(default_factory=list)
    total_target_words: int = 1500
    progression_report: OutlineProgressionReport | None = None
    evidence_gate_report: dict[str, object] | None = None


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
    citation_urls: list[str] = Field(default_factory=list)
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
    core_message: str = ""
    section_goal: str = ""
    reader_value: str = ""
    author_analysis: str = ""
    previous_section_dependency: str = ""
    word_budget: int = 0
    expected_word_budget: int = 0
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
    increment_report: SectionIncrementReport | None = None
    # 全文信息分配与逐章增量检查（可选，兼容旧产物）
    information_allocation: dict[str, object] | None = None
    information_increment_findings: list[dict[str, object]] = Field(default_factory=list)

    @property
    def local_revision_tasks(self) -> list[SectionRevisionTask]:
        return list(self.increment_report.local_revision_tasks) if self.increment_report else []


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
    increment_report: SectionIncrementReport | None = None

    @property
    def local_revision_tasks(self) -> list[SectionRevisionTask]:
        return list(self.increment_report.local_revision_tasks) if self.increment_report else []


# ---- 阶段 10-12：Article Quality Engine / Publishing Gate ----


class EditorialQualityDimension(Artifact):
    """统一编辑质量维度：分数只辅助判断，severity 与 gate 不由分数掩盖。"""

    key: str
    label: str = ""
    score: float = 0.0
    severity: str = "info"  # blocker / warning / info
    finding: str = ""
    location: str = ""
    evidence: list[str] = Field(default_factory=list)
    suggested_action: str = ""
    revision_required: bool = False


class QualityRevisionAttempt(Artifact):
    """一次质量问题自动/模型修订尝试的可追溯记录。"""

    attempt_id: str = ""
    issue_id: str = ""
    task_id: str = ""
    action: str = ""
    dimension: str = ""
    attempt: int = 1
    max_attempts: int = 2
    status: str = "failed"  # applied / failed / reverted / no_change / manual_required
    changed: bool = False
    before: str = ""
    after: str = ""
    diff: str = ""
    verification_note: str = ""
    result: str = ""
    error: str = ""


class QualityIssueOutcome(Artifact):
    """最终质量报告中的问题处理结果：已修复 / 未修复 / 需人工处理。"""

    issue_id: str
    code: str
    category: str = "editorial"
    severity: str = "warning"
    gate_level: str = "WARNING"
    dimension: str = ""
    location: str = ""
    message: str = ""
    status: str = "unresolved"  # fixed / unresolved / manual_required
    attempts: int = 0
    revision_task_id: str = ""
    note: str = ""


class QualityIssue(Artifact):
    """统一质量问题：必须可定位、有严重程度、修复建议与修订状态。"""

    issue_id: str = ""
    category: str = "factual"  # factual / editorial / structural / platform
    code: str
    severity: str = "warning"  # blocker / warning / suggestion
    gate_level: str = "WARNING"  # BLOCKER / WARNING / INFO
    dimension: str = ""
    location: str = ""
    message: str
    fix_suggestion: str = ""
    revision_status: str = "open"  # open / task_created / fixed / manual_required / unresolved
    revision_task_id: str = ""
    excerpt: str = ""
    revision_required: bool = True
    attempts: int = 0
    max_attempts: int = 2
    revision_attempts: list[QualityRevisionAttempt] = Field(default_factory=list)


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
    dimensions: list[EditorialQualityDimension] = Field(default_factory=list)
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


class ActionItem(Artifact):
    """正文中的一条操作内容：命令、链接、UI 路径、API 示例、结果或时间承诺。"""

    action_id: str = ""
    action_type: str = ""  # install_command / start_command / config_command / download_link /
    # ui_path / api_example / expected_result / time_promise
    description: str = ""
    command: str = ""
    url: str = ""
    source_evidence_ids: list[str] = Field(default_factory=list)
    prerequisite: str = ""
    expected_result: str = ""
    verification_status: str = "unverified"  # verified / unsupported / invalid / unverified / missing
    verification_note: str = ""
    location: str = ""


class ActionabilityReport(Artifact):
    items: list[ActionItem] = Field(default_factory=list)
    issues: list[QualityIssue] = Field(default_factory=list)
    passed: bool = True
    checked_count: int = 0
    verified_count: int = 0
    unsupported_count: int = 0
    article_type: str = ""
    strategy: str = ""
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
    attempts: int = 0
    max_attempts: int = 2
    target_locations: list[str] = Field(default_factory=list)
    target_excerpts: list[str] = Field(default_factory=list)
    before_content: str = ""
    after_content: str = ""
    diff: str = ""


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
    dimensions: list[EditorialQualityDimension] = Field(default_factory=list)
    revision_attempts: list[QualityRevisionAttempt] = Field(default_factory=list)
    outcomes: list[QualityIssueOutcome] = Field(default_factory=list)
    fixed_issue_ids: list[str] = Field(default_factory=list)
    unresolved_issue_ids: list[str] = Field(default_factory=list)
    manual_required_issue_ids: list[str] = Field(default_factory=list)
    revision_rounds: int = 0
    termination_reason: str = ""
    actionability: ActionabilityReport | None = None
    claim_attributions: list[ClaimAttributionRecord] = Field(default_factory=list)
    claim_attribution_report: ClaimAttributionReport | None = None
    duplicate_report: DuplicateViewpointReport | None = None
    duplicate_viewpoints: DuplicateViewpointReport | None = None
    expression_evaluation: ExpressionStyleEvaluation | None = None
    # 全文重组审查与证据引用完整性报告（可选，兼容旧质量报告）
    whole_article_review: dict[str, object] | None = None
    citation_validation: dict[str, object] | None = None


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


class PlannedImage(Artifact):
    """一张候选配图：来源、角色、匹配章节与是否启用。"""

    image_id: str
    url: str
    local_url: str = ""
    alt: str = ""
    role: str = "UNKNOWN"
    confidence: float = 0.0
    source_path: str = ""
    source_id: str = ""
    target_section_id: str = ""
    target_section_title: str = ""
    target_section_index: int = 0
    score: float = 0.0
    included: bool = True
    exclusion_reason: str = ""


class ImagePlanReport(Artifact):
    """配图规划结果：确定性筛选与章节匹配，不调用模型。"""

    items: list[PlannedImage] = Field(default_factory=list)
    included_count: int = 0
    excluded_count: int = 0
    notes: list[str] = Field(default_factory=list)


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
    "image_planning": ImagePlanReport,
    "factual_validation": FactualQualityReport,
    "structural_validation": StructuralQualityReport,
    "final_quality_gate": QualityReport,
    "title_finalization": TitleSet,
    "publishing": PublicationPackage,
}
