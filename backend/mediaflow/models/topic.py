"""TrendingTopic（热点采集结果）模型。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow


class TrendingTopic(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "trending_topics"
    __table_args__ = (UniqueConstraint("source", "url_hash", name="uq_source_url"),)

    source: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str] = mapped_column(Text, default="")
    url_hash: Mapped[str] = mapped_column(String(64), index=True)
    metric: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 热度/分数
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    bookmarked: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
