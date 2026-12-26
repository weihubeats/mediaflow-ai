"""TrendingTopic（热点采集结果）模型。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow


class TrendingTopic(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "trending_topics"
    __table_args__ = (UniqueConstraint("source", "url_hash", name="uq_source_url"),)

    source: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str] = mapped_column(Text, default="")
    url_hash: Mapped[str] = mapped_column(String(64), index=True)
    metric: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 来源原始热度
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_zh: Mapped[str | None] = mapped_column(Text, nullable=True)  # 采集后 AI 中文简介/翻译
    bookmarked: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    category: Mapped[str] = mapped_column(String(32), default="other", index=True)
    language: Mapped[str] = mapped_column(String(16), default="")
    source_metadata: Mapped[str | None] = mapped_column(Text, nullable=True)
    hot_score: Mapped[float] = mapped_column(Float, default=0.0)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_analysis: Mapped[str | None] = mapped_column(Text, nullable=True)
    relevance_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

TOPIC_STATUSES = ("new", "saved", "ignored", "created")
