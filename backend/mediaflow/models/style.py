"""范文学习与作者风格学习模型。

- StyleReference / StyleRule：导入范文与人工批准的范文规则（旧能力，继续兼容）；
- StyleLearningSample：人工终稿样本（AI 原稿 vs 人工终稿，显式确认后才作为高权重学习样本）；
- LearnedStyleRule / LearnedStyleRuleVersion：从人工终稿学习到的作者风格规则与版本历史。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow

STYLE_RULE_PROPOSED = "proposed"
STYLE_RULE_APPROVED = "approved"
STYLE_RULE_DISABLED = "disabled"
STYLE_RULE_STATUSES = (STYLE_RULE_PROPOSED, STYLE_RULE_APPROVED, STYLE_RULE_DISABLED)

LEARNED_RULE_CREATED = "created"
LEARNED_RULE_UPDATED = "updated"
LEARNED_RULE_APPROVED = "approved"
LEARNED_RULE_DISABLED = "disabled"
LEARNED_RULE_ENABLED = "enabled"


class StyleReference(Base, UUIDPkMixin, TimestampMixin):
    """导入的范文（公众号文章/参考文章）：保存原文供管理，不直接注入 Prompt。"""

    __tablename__ = "style_references"

    title: Mapped[str] = mapped_column(String(255), default="")
    source: Mapped[str] = mapped_column(String(64), default="manual")
    platform: Mapped[str] = mapped_column(String(32), default="wechat")
    content: Mapped[str] = mapped_column(Text, default="")
    content_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    char_count: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(default=True)
    features: Mapped[dict] = mapped_column(JSON, default=dict)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)


class StyleRule(Base, UUIDPkMixin, TimestampMixin):
    """结构化风格规则：proposed（提案）→ approved（人工批准生效）→ disabled（停用）。"""

    __tablename__ = "style_engine_rules"

    reference_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("style_references.id", ondelete="SET NULL"), nullable=True, index=True
    )
    field: Mapped[str] = mapped_column(String(64), default="")
    category: Mapped[str] = mapped_column(String(64), default="", index=True)
    label: Mapped[str] = mapped_column(String(100), default="")
    rule: Mapped[str] = mapped_column(Text, default="")
    rule_value: Mapped[object | None] = mapped_column(JSON, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    evidence: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default=STYLE_RULE_PROPOSED, index=True)
    manually_edited: Mapped[bool] = mapped_column(default=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class StyleLearningSample(Base, UUIDPkMixin, TimestampMixin):
    """作者风格学习样本：一次「AI 原稿 → 人工终稿」的修改记录。

    只有用户显式确认（confirmed=True）的终稿才会作为高权重风格学习样本参与规则推导；
    未确认样本保留用于查看差异，但不影响规则与生成。
    """

    __tablename__ = "style_learning_samples"

    article_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    article_type: Mapped[str] = mapped_column(String(32), default="", index=True)
    platform: Mapped[str] = mapped_column(String(32), default="", index=True)
    ai_title: Mapped[str] = mapped_column(String(255), default="")
    final_title: Mapped[str] = mapped_column(String(255), default="")
    ai_content: Mapped[str] = mapped_column(Text, default="")
    final_content: Mapped[str] = mapped_column(Text, default="")
    diff_json: Mapped[dict] = mapped_column(JSON, default=dict)
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)
    confirmed: Mapped[bool] = mapped_column(default=False, index=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    modified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LearnedStyleRule(Base, UUIDPkMixin, TimestampMixin):
    """从人工终稿学习到的作者风格规则（按文章类型作用域，可编辑/停用/删除/追溯）。"""

    __tablename__ = "learned_style_rules"

    field: Mapped[str] = mapped_column(String(64), default="", index=True)
    category: Mapped[str] = mapped_column(String(64), default="", index=True)
    label: Mapped[str] = mapped_column(String(100), default="")
    article_type: Mapped[str] = mapped_column(String(32), default="", index=True)
    platform: Mapped[str] = mapped_column(String(32), default="", index=True)
    learned_rule: Mapped[str] = mapped_column(Text, default="")
    rule_value: Mapped[object | None] = mapped_column(JSON, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    source_samples: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default=STYLE_RULE_PROPOSED, index=True)
    manually_edited: Mapped[bool] = mapped_column(default=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LearnedStyleRuleVersion(Base, UUIDPkMixin):
    """风格规则版本快照：记录创建、编辑、批准、停用等每次变化。"""

    __tablename__ = "learned_style_rule_versions"

    rule_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("learned_style_rules.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    action: Mapped[str] = mapped_column(String(32), default=LEARNED_RULE_CREATED)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(String(255), default="")
    created_by: Mapped[str] = mapped_column(String(32), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
