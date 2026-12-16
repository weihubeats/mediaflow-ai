"""作者品牌学习相关数据模型（Prompt 05）。

- AuthorBrandProposal：从终稿中识别出的品牌/排版建议（待审核，采纳前不改配置）；
- AuthorBrandRevision：作者品牌配置历史版本快照（可恢复，不删除历史）；
- AuthorBrandFieldMeta：字段来源（手动配置优先于 AI 学习）；
- BrandLearningRun：学习分析记录（支持历史文章重新分析）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow

PROPOSAL_PENDING = "PENDING"
PROPOSAL_APPROVED = "APPROVED"
PROPOSAL_REJECTED = "REJECTED"
PROPOSAL_DISABLED = "DISABLED"
PROPOSAL_STATUSES = (PROPOSAL_PENDING, PROPOSAL_APPROVED, PROPOSAL_REJECTED, PROPOSAL_DISABLED)

# 提案种类（对应 Prompt 05 第一节学习目标）
KIND_OPENING = "opening"
KIND_SELF_INTRO = "self_intro"
KIND_SIGNATURE = "signature"
KIND_ENDING = "ending"
KIND_TITLE_STYLE = "title_style"
KIND_HEADING_STYLE = "heading_style"
KIND_VISUAL_HABIT = "visual_habit"
KIND_THEME = "theme_preference"

PROPOSAL_KINDS = (
    KIND_OPENING,
    KIND_SELF_INTRO,
    KIND_SIGNATURE,
    KIND_ENDING,
    KIND_TITLE_STYLE,
    KIND_HEADING_STYLE,
    KIND_VISUAL_HABIT,
    KIND_THEME,
)


class AuthorBrandProposal(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "author_brand_proposals"

    kind: Mapped[str] = mapped_column(String(32), index=True)
    field: Mapped[str] = mapped_column(String(64), index=True)  # 目标 author_brand 字段
    value: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    excerpt: Mapped[str] = mapped_column(Text, default="")
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default=PROPOSAL_PENDING, index=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    platform: Mapped[str] = mapped_column(String(20), default="")  # 空 = 全平台
    article_type: Mapped[str] = mapped_column(String(32), default="")  # 空 = 全类型
    temporary: Mapped[bool] = mapped_column(Boolean, default=False)  # 临时/一次性表达
    edited: Mapped[bool] = mapped_column(Boolean, default=False)  # 用户手动修改过建议内容
    evidence: Mapped[list] = mapped_column(JSON, default=list)  # 样本文章 / 原始片段
    suggested_action: Mapped[str] = mapped_column(String(255), default="")
    source: Mapped[str] = mapped_column(String(20), default="final_draft")
    article_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AuthorBrandRevision(Base, UUIDPkMixin):
    __tablename__ = "author_brand_revisions"

    action: Mapped[str] = mapped_column(String(32), default="manual_update")
    summary: Mapped[str] = mapped_column(Text, default="")
    fields: Mapped[list] = mapped_column(JSON, default=list)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)  # 修改后的完整配置
    restore_of: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuthorBrandFieldMeta(Base):
    __tablename__ = "author_brand_field_meta"

    meta_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    field: Mapped[str] = mapped_column(String(64), index=True)
    scope: Mapped[str] = mapped_column(String(96), default="")  # "" / platform:x / type:y
    source: Mapped[str] = mapped_column(String(16), default="manual")  # manual | proposal | restore
    proposal_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class BrandLearningRun(Base, UUIDPkMixin):
    __tablename__ = "brand_learning_runs"

    trigger: Mapped[str] = mapped_column(String(20), default="manual")
    platform: Mapped[str] = mapped_column(String(20), default="")
    article_type: Mapped[str] = mapped_column(String(32), default="")
    articles_analyzed: Mapped[int] = mapped_column(Integer, default=0)
    proposals_created: Mapped[int] = mapped_column(Integer, default=0)
    proposals_updated: Mapped[int] = mapped_column(Integer, default=0)
    proposals_skipped: Mapped[int] = mapped_column(Integer, default=0)
    article_ids: Mapped[list] = mapped_column(JSON, default=list)
    highlights: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
