"""范文学习与风格规则模型：范文与人工批准的风格规则。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin

STYLE_RULE_PROPOSED = "proposed"
STYLE_RULE_APPROVED = "approved"
STYLE_RULE_DISABLED = "disabled"
STYLE_RULE_STATUSES = (STYLE_RULE_PROPOSED, STYLE_RULE_APPROVED, STYLE_RULE_DISABLED)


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
