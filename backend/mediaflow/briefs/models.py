"""指令直达出稿的持久化记录。"""

from __future__ import annotations

from sqlalchemy import JSON, Text
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin

BRIEF_DRAFT = "draft"
BRIEF_QUEUED = "queued"
BRIEF_RUNNING = "running"
BRIEF_SUCCEEDED = "succeeded"
BRIEF_FAILED = "failed"
BRIEF_STATUSES = (
    BRIEF_DRAFT,
    BRIEF_QUEUED,
    BRIEF_RUNNING,
    BRIEF_SUCCEEDED,
    BRIEF_FAILED,
)


class BriefRecord(Base, UUIDPkMixin, TimestampMixin):
    """一次「指令 → 公众号文章 + 标题组 + 可复制 HTML」的出稿记录。"""

    __tablename__ = "briefs"

    status: Mapped[str] = mapped_column(default=BRIEF_DRAFT)
    raw_instruction: Mapped[str] = mapped_column(Text, default="")
    parsed_json: Mapped[dict] = mapped_column(JSON, default=dict)
    source_ids_json: Mapped[list] = mapped_column(JSON, default=list)
    style_reference_id: Mapped[str | None] = mapped_column(nullable=True)
    style_features_json: Mapped[dict] = mapped_column(JSON, default=dict)
    warnings_json: Mapped[list] = mapped_column(JSON, default=list)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    task_id: Mapped[str | None] = mapped_column(nullable=True)
    job_id: Mapped[str | None] = mapped_column(nullable=True)
    article_id: Mapped[str | None] = mapped_column(nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
