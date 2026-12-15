"""Article / ArticleVersion 模型。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow  # noqa: F401 (TimestampMixin 供 Article 用)

# 文章状态
ARTICLE_STATUS_DRAFT = "draft"
ARTICLE_STATUS_PUBLISHED = "published"
ARTICLE_STATUS_ARCHIVED = "archived"
ARTICLE_STATUSES = (ARTICLE_STATUS_DRAFT, ARTICLE_STATUS_PUBLISHED, ARTICLE_STATUS_ARCHIVED)

# 版本来源
VERSION_SOURCE_MANUAL = "manual"
VERSION_SOURCE_AI = "ai"
VERSION_SOURCE_RESTORE = "restore"
VERSION_SOURCE_DEAI = "deai"
VERSION_SOURCE_QUALITY = "quality"


class Article(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "articles"

    title: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default=ARTICLE_STATUS_DRAFT, index=True)
    tags: Mapped[str] = mapped_column(Text, default="[]")  # JSON 数组
    current_version_no: Mapped[int] = mapped_column(Integer, default=0)
    last_version_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ArticleVersion(Base, UUIDPkMixin):
    """版本快照不可变，只有 created_at，无 updated_at。"""

    __tablename__ = "article_versions"
    __table_args__ = (UniqueConstraint("article_id", "version_no", name="uq_version_no"),)

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), index=True
    )
    version_no: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default=VERSION_SOURCE_MANUAL)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ExportRecord(Base, UUIDPkMixin):
    """发布/导出历史记录。"""

    __tablename__ = "export_records"

    article_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    version_no: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(255), default="")
    provider: Mapped[str] = mapped_column(String(32), default="local_markdown")
    platform: Mapped[str] = mapped_column(String(32), default="markdown")
    format: Mapped[str] = mapped_column(String(16), default="markdown")
    status: Mapped[str] = mapped_column(String(16), default="SUCCESS")
    location: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(Text, default="")
    target_url: Mapped[str] = mapped_column(Text, default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    images_copied: Mapped[int] = mapped_column(Integer, default=0)
    word_count: Mapped[int] = mapped_column(Integer, default=0)
    publish_request_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
