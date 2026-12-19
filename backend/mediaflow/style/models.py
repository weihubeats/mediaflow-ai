"""个人写作风格系统数据模型（第四节/第八节/第十一节）。

- StyleRule：已确认生效的风格规则（fingerprint 支持合并与冲突识别）；
- StyleProposal：待审核规则提案（终稿分析/进化/范文导入产生）；
- FinalDraft：用户确认的不可变终稿（语料库，FTS5 全文检索）；
- StyleEvolution：进化历史（可撤销，不可删历史终稿）；
- ImportedArticle：范文（明确标记来源与用途，不是用户原创语料）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow

# 风格维度（第二节）
CAT_LANGUAGE = "LANGUAGE"
CAT_STRUCTURE = "STRUCTURE"
CAT_CONTENT = "CONTENT"
CAT_TITLE = "TITLE"
CAT_FORMATTING = "FORMATTING"
CAT_PLATFORM = "PLATFORM"
CATEGORIES = (CAT_LANGUAGE, CAT_STRUCTURE, CAT_CONTENT, CAT_TITLE, CAT_FORMATTING, CAT_PLATFORM)

# 规则来源（第四节）
SOURCE_MANUAL = "manual"
SOURCE_FINAL_DRAFT = "final_draft"
SOURCE_EVOLUTION = "evolution"
SOURCE_IMPORTED = "imported_article"
SOURCE_COMPARE_FEEDBACK = "compare_feedback"
SOURCES = (SOURCE_MANUAL, SOURCE_FINAL_DRAFT, SOURCE_EVOLUTION, SOURCE_IMPORTED, SOURCE_COMPARE_FEEDBACK)

# 提案状态
PROPOSAL_PENDING = "PENDING"
PROPOSAL_APPROVED = "APPROVED"
PROPOSAL_REJECTED = "REJECTED"

# 平台（PLATFORM 维度）
PLATFORMS = ("wechat", "x", "blog", "generic")


class StyleRule(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "style_rules"
    __table_args__ = (UniqueConstraint("fingerprint", name="uq_style_fingerprint"),)

    category: Mapped[str] = mapped_column(String(20), index=True)
    rule: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(20), default=SOURCE_FINAL_DRAFT)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    evidence_count: Mapped[int] = mapped_column(Integer, default=1)
    evidence: Mapped[list] = mapped_column(JSON, default=list)  # [{article_id, before, after, note}]
    supporting_examples: Mapped[list] = mapped_column(JSON, default=list)  # 支持该规则的真实终稿证据
    contradicting_examples: Mapped[list] = mapped_column(JSON, default=list)  # 与该规则相悖的反例
    last_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    platform: Mapped[str] = mapped_column(String(20), default="")  # 空 = 全平台
    article_type: Mapped[str] = mapped_column(String(32), default="")  # 空 = 全类型
    conflict_with: Mapped[str | None] = mapped_column(String(36), nullable=True)


class StyleProposal(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "style_proposals"

    category: Mapped[str] = mapped_column(String(20), index=True)
    rule: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default=PROPOSAL_PENDING, index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    suggested_action: Mapped[str] = mapped_column(String(255), default="")
    source: Mapped[str] = mapped_column(String(20), default=SOURCE_FINAL_DRAFT)
    platform: Mapped[str] = mapped_column(String(20), default="")
    article_type: Mapped[str] = mapped_column(String(32), default="")
    evolution_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    article_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class FinalDraft(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "final_drafts"

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), index=True
    )
    version_no: Mapped[int] = mapped_column(Integer)  # 不可变终稿版本号
    ai_draft_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deai_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text)  # 语料快照（不可变）
    platform: Mapped[str] = mapped_column(String(20), default="generic", index=True)
    article_type: Mapped[str] = mapped_column(String(32), default="", index=True)
    note: Mapped[str] = mapped_column(String(255), default="")
    diff_analysis: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StyleEvolution(Base, UUIDPkMixin):
    __tablename__ = "style_evolutions"

    trigger: Mapped[str] = mapped_column(String(10), default="manual")  # manual | auto
    articles_analyzed: Mapped[int] = mapped_column(Integer, default=0)
    proposals_created: Mapped[int] = mapped_column(Integer, default=0)
    rules_boosted: Mapped[int] = mapped_column(Integer, default=0)
    rules_ignored: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    changes: Mapped[list] = mapped_column(JSON, default=list)  # undo 用：[{type, ...before}]
    undone: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ImportedArticle(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "imported_articles"

    url: Mapped[str] = mapped_column(Text, default="")
    title: Mapped[str] = mapped_column(String(255), default="")
    author: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text)  # 范文内容（标记来源与用途，非用户原创）
    platform: Mapped[str] = mapped_column(String(20), default="generic")
    article_type: Mapped[str] = mapped_column(String(32), default="")
    source_kind: Mapped[str] = mapped_column(String(20), default="")  # wechat_url|url|markdown|txt|paste
    content_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)  # 风格画像/证据/代表样本
    usage: Mapped[str] = mapped_column(String(64), default="style_reference")  # 用途标记


class StyleABTest(Base, UUIDPkMixin, TimestampMixin):
    """风格 A/B 试写记录（Prompt 04 第五节）：A=不注入风格，B=注入个人风格。"""

    __tablename__ = "style_ab_tests"

    topic: Mapped[str] = mapped_column(String(255), default="")
    platform: Mapped[str] = mapped_column(String(20), default="generic")
    article_type: Mapped[str] = mapped_column(String(32), default="")
    plain_text: Mapped[str] = mapped_column(Text, default="")  # A：不注入个人风格
    styled_text: Mapped[str] = mapped_column(Text, default="")  # B：注入个人风格
    comparison: Mapped[dict] = mapped_column(JSON, default=dict)  # 结构/句式/语言/信息密度/标题/规则命中
    style_context: Mapped[dict] = mapped_column(JSON, default=dict)
    rule_snapshots: Mapped[list] = mapped_column(JSON, default=list)  # 本次注入的规则快照
    model: Mapped[str] = mapped_column(String(100), default="")
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    chosen: Mapped[str] = mapped_column(String(4), default="")  # "" | "A" | "B"
    chosen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


# ---- Prompt 05：A/B/C 作者风格生成效果对比 ----

COMPARE_PENDING = "PENDING"
COMPARE_RUNNING = "RUNNING"
COMPARE_PARTIAL = "PARTIAL"
COMPARE_SUCCESS = "SUCCESS"
COMPARE_FAILED = "FAILED"
COMPARE_CANCELLED = "CANCELLED"
COMPARE_STATUSES = (
    COMPARE_PENDING,
    COMPARE_RUNNING,
    COMPARE_PARTIAL,
    COMPARE_SUCCESS,
    COMPARE_FAILED,
    COMPARE_CANCELLED,
)

VARIANT_A = "A"
VARIANT_B = "B"
VARIANT_C = "C"
COMPARE_VARIANTS = (VARIANT_A, VARIANT_B, VARIANT_C)

VARIANT_PENDING = "PENDING"
VARIANT_RUNNING = "RUNNING"
VARIANT_SUCCESS = "SUCCESS"
VARIANT_FAILED = "FAILED"
VARIANT_CANCELLED = "CANCELLED"
VARIANT_STATUSES = (
    VARIANT_PENDING,
    VARIANT_RUNNING,
    VARIANT_SUCCESS,
    VARIANT_FAILED,
    VARIANT_CANCELLED,
)


class StyleCompareRun(Base, UUIDPkMixin, TimestampMixin):
    """A/B/C 风格对比运行：同一素材、同一模型、同一参数，A/B/C 仅注入内容不同。"""

    __tablename__ = "style_compare_runs"

    topic: Mapped[str] = mapped_column(String(255), default="")
    platform: Mapped[str] = mapped_column(String(20), default="generic")
    article_type: Mapped[str] = mapped_column(String(32), default="")
    mode: Mapped[str] = mapped_column(String(20), default="creative")
    source_type: Mapped[str] = mapped_column(String(20), default="manual")  # manual|source|article
    source_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    article_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    material_title: Mapped[str] = mapped_column(String(255), default="")
    material_text: Mapped[str] = mapped_column(Text, default="")  # 素材快照，保证可复现
    material_hash: Mapped[str] = mapped_column(String(64), default="")
    instruction: Mapped[str] = mapped_column(Text, default="")
    target_words: Mapped[int] = mapped_column(Integer, default=1200)
    reference_source: Mapped[str] = mapped_column(String(20), default="")  # final_draft|manual
    reference_draft_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reference_title: Mapped[str] = mapped_column(String(255), default="")
    reference_text: Mapped[str] = mapped_column(Text, default="")  # 人工终稿参照快照
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    temperature: Mapped[float] = mapped_column(Float, default=0.7)
    max_tokens: Mapped[int] = mapped_column(Integer, default=2048)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default=COMPARE_PENDING, index=True)
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    context_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    comparison: Mapped[dict] = mapped_column(JSON, default=dict)
    prompt_versions: Mapped[dict] = mapped_column(JSON, default=dict)
    estimate: Mapped[dict] = mapped_column(JSON, default=dict)
    estimated_calls: Mapped[int] = mapped_column(Integer, default=3)
    total_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_calls: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="")
    priced: Mapped[bool] = mapped_column(Boolean, default=False)
    error_message: Mapped[str] = mapped_column(Text, default="")
    dedupe_key: Mapped[str] = mapped_column(String(64), default="", index=True)
    extra: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class StyleCompareVariant(Base, UUIDPkMixin, TimestampMixin):
    """单个版本（A/B/C）的生成记录：逐版本持久化，恢复时跳过已成功调用。"""

    __tablename__ = "style_compare_variants"
    __table_args__ = (UniqueConstraint("run_id", "variant", name="uq_compare_variant"),)

    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("style_compare_runs.id", ondelete="CASCADE"), index=True
    )
    variant: Mapped[str] = mapped_column(String(2))
    label: Mapped[str] = mapped_column(String(64), default="")
    injections: Mapped[dict] = mapped_column(JSON, default=dict)
    prompt_snapshot: Mapped[str] = mapped_column(Text, default="")
    prompt_version: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(16), default=VARIANT_PENDING)
    title: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    finish_reason: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class StyleCompareFeedback(Base, UUIDPkMixin, TimestampMixin):
    """人工反馈：只作为学习证据；转学习建议只能生成 PENDING 提案，不直接覆盖规则。"""

    __tablename__ = "style_compare_feedback"

    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("style_compare_runs.id", ondelete="CASCADE"), unique=True, index=True
    )
    favorite_variant: Mapped[str] = mapped_column(String(8), default="")  # ""|A|B|C|equal
    most_like_me: Mapped[list] = mapped_column(JSON, default=list)
    disliked_sentences: Mapped[list] = mapped_column(JSON, default=list)
    disliked_structures: Mapped[list] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    learning_status: Mapped[str] = mapped_column(String(20), default="NONE")
    proposal_ids: Mapped[list] = mapped_column(JSON, default=list)
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
