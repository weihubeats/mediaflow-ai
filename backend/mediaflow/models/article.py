"""Article / ArticleVersion 及内容资产管理相关模型。

Prompt 06：在保持旧 draft/published/archived 兼容的前提下扩展内容生命周期，
并将分类、标签、素材关联、平台发布状态拆成独立表（不塞进文章 JSON 字段）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow  # noqa: F401 (TimestampMixin 供 Article 用)

# ---- 文章生命周期状态 ----
# 兼容旧状态：draft / published / archived 永不改名；新增前置阶段：
# 素材收集 → 待创作 → 创作中 → 草稿 → 待发布 → 已发布 → 归档
ARTICLE_STATUS_COLLECTED = "collected"
ARTICLE_STATUS_TO_CREATE = "to_create"
ARTICLE_STATUS_CREATING = "creating"
ARTICLE_STATUS_DRAFT = "draft"
ARTICLE_STATUS_READY_TO_PUBLISH = "ready_to_publish"
ARTICLE_STATUS_PUBLISHED = "published"
ARTICLE_STATUS_ARCHIVED = "archived"

ARTICLE_STATUSES = (
    ARTICLE_STATUS_COLLECTED,
    ARTICLE_STATUS_TO_CREATE,
    ARTICLE_STATUS_CREATING,
    ARTICLE_STATUS_DRAFT,
    ARTICLE_STATUS_READY_TO_PUBLISH,
    ARTICLE_STATUS_PUBLISHED,
    ARTICLE_STATUS_ARCHIVED,
)
ARTICLE_LEGACY_STATUSES = (
    ARTICLE_STATUS_DRAFT,
    ARTICLE_STATUS_PUBLISHED,
    ARTICLE_STATUS_ARCHIVED,
)
ARTICLE_STATUS_FLOW = (
    ARTICLE_STATUS_COLLECTED,
    ARTICLE_STATUS_TO_CREATE,
    ARTICLE_STATUS_CREATING,
    ARTICLE_STATUS_DRAFT,
    ARTICLE_STATUS_READY_TO_PUBLISH,
    ARTICLE_STATUS_PUBLISHED,
    ARTICLE_STATUS_ARCHIVED,
)
ARTICLE_STATUS_LABELS = {
    ARTICLE_STATUS_COLLECTED: "素材收集",
    ARTICLE_STATUS_TO_CREATE: "待创作",
    ARTICLE_STATUS_CREATING: "创作中",
    ARTICLE_STATUS_DRAFT: "草稿",
    ARTICLE_STATUS_READY_TO_PUBLISH: "待发布",
    ARTICLE_STATUS_PUBLISHED: "已发布",
    ARTICLE_STATUS_ARCHIVED: "归档",
}

# ---- 创作来源 ----
CREATION_SOURCE_MANUAL = "manual"
CREATION_SOURCE_AI = "ai"
CREATION_SOURCE_PIPELINE = "pipeline"
CREATION_SOURCE_TRENDING = "trending"
CREATION_SOURCE_SOURCE = "source"
CREATION_SOURCE_IMPORT = "import"
CREATION_SOURCES = (
    CREATION_SOURCE_MANUAL,
    CREATION_SOURCE_AI,
    CREATION_SOURCE_PIPELINE,
    CREATION_SOURCE_TRENDING,
    CREATION_SOURCE_SOURCE,
    CREATION_SOURCE_IMPORT,
)

# ---- 平台发布状态（独立于文章生命周期与导出记录状态） ----
PUBLICATION_PENDING = "pending"
PUBLICATION_PUBLISHED = "published"
PUBLICATION_PARTIAL = "partial"
PUBLICATION_FAILED = "failed"
PUBLICATION_UNKNOWN = "unknown"

PUBLICATION_STATUSES = (
    PUBLICATION_PENDING,
    PUBLICATION_PUBLISHED,
    PUBLICATION_PARTIAL,
    PUBLICATION_FAILED,
    PUBLICATION_UNKNOWN,
)
PUBLICATION_STATUS_LABELS = {
    PUBLICATION_PENDING: "待发布",
    PUBLICATION_PUBLISHED: "已发布",
    PUBLICATION_PARTIAL: "部分成功",
    PUBLICATION_FAILED: "发布失败",
    PUBLICATION_UNKNOWN: "状态未知",
}

# 版本来源
VERSION_SOURCE_MANUAL = "manual"
VERSION_SOURCE_AI = "ai"
VERSION_SOURCE_RESTORE = "restore"
VERSION_SOURCE_DEAI = "deai"
VERSION_SOURCE_QUALITY = "quality"


class ArticleCategory(Base, UUIDPkMixin, TimestampMixin):
    """文章分类（独立管理，删除时文章 category_id 置空）。"""

    __tablename__ = "article_categories"
    __table_args__ = (UniqueConstraint("name", name="uq_article_categories_name"),)

    name: Mapped[str] = mapped_column(String(64), index=True)
    color: Mapped[str] = mapped_column(String(16), default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class ArticleTag(Base, UUIDPkMixin, TimestampMixin):
    """文章标签（独立管理；文章与标签通过 article_tag_links 多对多关联）。"""

    __tablename__ = "article_tags"
    __table_args__ = (UniqueConstraint("name", name="uq_article_tags_name"),)

    name: Mapped[str] = mapped_column(String(64), index=True)
    color: Mapped[str] = mapped_column(String(16), default="")


class ArticleTagLink(Base):
    __tablename__ = "article_tag_links"

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("article_tags.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ArticleSourceLink(Base):
    """文章与来源素材的多对多关联。"""

    __tablename__ = "article_sources"

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16), default="primary")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ArticleTopicLink(Base):
    """文章与热点选题的多对多关联。"""

    __tablename__ = "article_trending_topics"

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True
    )
    topic_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("trending_topics.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ArticleRepoLink(Base, UUIDPkMixin):
    """文章关联的 GitHub 仓库（由 GitHub 来源自动提取或显式添加）。"""

    __tablename__ = "article_github_repos"
    __table_args__ = (UniqueConstraint("article_id", "full_name", name="uq_article_repo"),)

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), index=True
    )
    source_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("sources.id", ondelete="SET NULL"), nullable=True
    )
    full_name: Mapped[str] = mapped_column(String(255), default="")
    url: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ArticlePublication(Base, UUIDPkMixin, TimestampMixin):
    """文章在各平台的独立发布状态（同一文章可发布到多个平台）。"""

    __tablename__ = "article_publications"
    __table_args__ = (
        UniqueConstraint("article_id", "platform", name="uq_article_publication_platform"),
    )

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), index=True
    )
    platform: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), default=PUBLICATION_PENDING, index=True)
    url: Mapped[str] = mapped_column(Text, default="")
    version_no: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_export_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class Article(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "articles"

    title: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default=ARTICLE_STATUS_DRAFT, index=True)
    tags: Mapped[str] = mapped_column(Text, default="[]")  # 旧字段兼容（与 article_tag_links 同步）
    current_version_no: Mapped[int] = mapped_column(Integer, default=0)
    last_version_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Prompt 06：内容组织与生命周期字段（分类/标签走独立表）
    category_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("article_categories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    article_type: Mapped[str] = mapped_column(String(32), default="")
    publish_platform: Mapped[str] = mapped_column(String(32), default="")
    creation_source: Mapped[str] = mapped_column(String(24), default=CREATION_SOURCE_MANUAL, index=True)
    last_published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class ArticleGenerationLease(Base, TimestampMixin):
    """文章级生成提交租约：每篇文章至多一行，token 单调递增作为 fencing token。

    - run_id 指向当前持有提交权的 run；NULL 表示租约已失效（如 run 被取消）；
    - 获取租约走 SQLite 条件 upsert（原子 CAS），只有旧持有 run 已终态或租约失效
      才能被新 run 抢占，保证同一 article_id 同时只有一个有权提交最终版本的 run。
    """

    __tablename__ = "article_generation_leases"

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True
    )
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    token: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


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
    # 发布/导出时的主题快照 JSON：后续编辑/删除自定义主题不反写历史记录
    theme_snapshot: Mapped[str] = mapped_column(Text, default="{}")
    # 发布前质量门禁快照与手动确认记录（对应质量报告版本、确认行为与时间）
    quality_report_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    quality_report_version: Mapped[int] = mapped_column(Integer, default=0)
    quality_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    quality_gate: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    quality_confirmation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
