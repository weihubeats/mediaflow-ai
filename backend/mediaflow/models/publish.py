"""发布请求与逐条推文状态模型（Prompt 05：发布一致性）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin

# 发布请求/单条推文状态
PUBLISH_PENDING = "PENDING"
PUBLISH_PUBLISHING = "PUBLISHING"
PUBLISH_SUCCESS = "SUCCESS"
PUBLISH_PARTIAL_SUCCESS = "PARTIAL_SUCCESS"
PUBLISH_FAILED = "FAILED"
PUBLISH_UNKNOWN = "UNKNOWN"

PUBLISH_STATUSES = (
    PUBLISH_PENDING,
    PUBLISH_PUBLISHING,
    PUBLISH_SUCCESS,
    PUBLISH_PARTIAL_SUCCESS,
    PUBLISH_FAILED,
    PUBLISH_UNKNOWN,
)

PUBLISH_STATUS_LABELS = {
    PUBLISH_PENDING: "等待发布",
    PUBLISH_PUBLISHING: "发布中",
    PUBLISH_SUCCESS: "发布成功",
    PUBLISH_PARTIAL_SUCCESS: "部分成功",
    PUBLISH_FAILED: "发布失败",
    PUBLISH_UNKNOWN: "状态未知",
}

TWEET_STATUS_LABELS = {
    PUBLISH_PENDING: "待发布",
    PUBLISH_PUBLISHING: "发布中",
    PUBLISH_SUCCESS: "已发布",
    PUBLISH_FAILED: "发布失败",
    PUBLISH_UNKNOWN: "状态未知",
}


class PublishRequest(Base, UUIDPkMixin, TimestampMixin):
    """一次发布请求（单条推文或推文串），request_id 为客户端唯一请求 ID。"""

    __tablename__ = "publish_requests"

    request_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    article_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    article_title: Mapped[str] = mapped_column(String(255), default="")
    article_version_no: Mapped[int] = mapped_column(Integer, default=0)
    # 发布时的文章版本快照（JSON：title/content/version_no/snapshot_at）
    article_snapshot: Mapped[str] = mapped_column(Text, default="{}")
    platform: Mapped[str] = mapped_column(String(32), default="twitter", index=True)
    mode: Mapped[str] = mapped_column(String(16), default="single")  # single / thread
    status: Mapped[str] = mapped_column(String(20), default=PUBLISH_PENDING, index=True)
    total_tweets: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    root_tweet_id: Mapped[str] = mapped_column(String(64), default="")
    root_url: Mapped[str] = mapped_column(Text, default="")
    options: Mapped[str] = mapped_column(Text, default="{}")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PublishTweet(Base, UUIDPkMixin, TimestampMixin):
    """发布请求中的单条推文：独立状态、平台返回 ID/URL 与来源段落关联。"""

    __tablename__ = "publish_tweets"
    __table_args__ = (
        UniqueConstraint("request_pk", "position", name="uq_publish_tweet_position"),
    )

    request_pk: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("publish_requests.id", ondelete="CASCADE"),
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")
    weighted_length: Mapped[int] = mapped_column(Integer, default=0)
    max_length: Mapped[int] = mapped_column(Integer, default=280)
    # 来源关联 JSON：article_id / article_version_no / paragraph_indices / origins / block_kinds
    source: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(16), default=PUBLISH_PENDING, index=True)
    platform_tweet_id: Mapped[str] = mapped_column(String(64), default="")
    platform_url: Mapped[str] = mapped_column(Text, default="")
    in_reply_to_tweet_id: Mapped[str] = mapped_column(String(64), default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
