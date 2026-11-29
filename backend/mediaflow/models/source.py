"""Source 模型（第六节数据模型）。

同一个 URL 重复提交：按 url_hash（规范化 URL 的 SHA-256）去重复用，
显式重新抓取走 /refetch（force 重置行）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin

# 来源类型
SOURCE_GITHUB = "github"
SOURCE_BLOG = "blog"
SOURCE_TWITTER = "twitter"
SOURCE_WEB = "web"
SOURCE_MANUAL = "manual"
SOURCE_TYPES = (SOURCE_GITHUB, SOURCE_BLOG, SOURCE_TWITTER, SOURCE_WEB, SOURCE_MANUAL)

# 抓取状态
SOURCE_PENDING = "PENDING"            # 已入队，等待任务执行
SOURCE_FETCHED = "FETCHED"            # 抓取并解析成功
SOURCE_FAILED = "FAILED"              # 抓取失败（error_message 有原因）
SOURCE_MANUAL_REQUIRED = "MANUAL_REQUIRED"  # 自动抓取不可行，等待手动粘贴正文
SOURCE_STATUSES = (SOURCE_PENDING, SOURCE_FETCHED, SOURCE_FAILED, SOURCE_MANUAL_REQUIRED)


class Source(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("url_hash", name="uq_source_url_hash"),)

    url: Mapped[str] = mapped_column(Text, default="")
    url_hash: Mapped[str] = mapped_column(String(64), index=True)
    source_type: Mapped[str] = mapped_column(String(20), index=True)
    target_kind: Mapped[str] = mapped_column(String(20), default="")  # github: repo/tree/blob/issue/release/pull
    fetch_status: Mapped[str] = mapped_column(String(20), default=SOURCE_PENDING, index=True)

    title: Mapped[str] = mapped_column(String(500), default="")
    author: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")

    raw_content: Mapped[str] = mapped_column(Text, default="")   # 原始内容（HTML/JSON/README 等，截断存储）
    content: Mapped[str] = mapped_column(Text, default="")        # 解析后的纯文本/正文
    markdown_content: Mapped[str] = mapped_column(Text, default="")

    document: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # SourceDocument 完整转储
    analysis: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # RepositoryAnalysis（仅 github repo）
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)      # 抓取方法/统计等

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    warnings: Mapped[str] = mapped_column(Text, default="[]")            # JSON 数组
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # 抓取任务 id（进度/日志查询入口）；手动粘贴来源为空
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
