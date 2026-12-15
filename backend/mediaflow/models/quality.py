"""文章质量评估报告模型（Prompt 02）。

quality_reports：每次质量评估 / 选择性修订产出一行，按 parent_report_id 串联修订链：
- 根节点（parent_report_id 为空）为一次完整评估（确定性检查 + AI 审阅）；
- 子节点为基于某个问题子集执行修订后的重新评估（保留修订稿、Diff 与事实核查结果）；
- 修订轮次由 revision_depth 计数（上限 MAX_REVISION_ROUNDS），防止无限循环；
- 应用修订时保留「修订前原文」与「修订结果」两个独立文章版本。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin

STATUS_EVALUATED = "EVALUATED"          # 评估完成，等待用户选择问题修订或忽略
STATUS_REVISED = "REVISED"              # 修订稿已生成并重新评估，等待接受/拒绝
STATUS_REVISE_FAILED = "REVISE_FAILED"  # 修订失败（事实保护拦截 / 模型失败），保留现场不覆盖原文
STATUS_ACCEPTED = "ACCEPTED"            # 修订稿已写入文章（前后版本均已保存）
STATUS_REJECTED = "REJECTED"            # 用户拒绝修订/忽略本次评估

QUALITY_STATUSES = (
    STATUS_EVALUATED,
    STATUS_REVISED,
    STATUS_REVISE_FAILED,
    STATUS_ACCEPTED,
    STATUS_REJECTED,
)

# 单条修订链最多允许的修订次数（根评估之后）
MAX_REVISION_ROUNDS = 3


class QualityReport(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "quality_reports"

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    parent_report_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    round: Mapped[int] = mapped_column(Integer, default=1)          # 文章内评估序号（递增）
    revision_depth: Mapped[int] = mapped_column(Integer, default=0)  # 修订链深度（0=根评估）
    status: Mapped[str] = mapped_column(String(16), default=STATUS_EVALUATED, index=True)

    # 完整质量报告（ArticleQualityReport 结构，见 quality/report.py）
    report: Mapped[dict] = mapped_column(JSON, default=dict)
    overall_score: Mapped[float] = mapped_column(Float, default=0.0)
    grade: Mapped[str] = mapped_column(String(4), default="")

    # 被评估内容的指纹与版本（用于接受修订时检测文章是否被并发修改）
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    base_content_hash: Mapped[str] = mapped_column(String(64), default="")
    version_no: Mapped[int] = mapped_column(Integer, default=0)

    # 选择性修订
    selected_issue_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    revised_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    diff: Mapped[list | None] = mapped_column(JSON, nullable=True)
    fact_check: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    score_delta: Mapped[float | None] = mapped_column(Float, nullable=True)

    # 版本轨迹（仅 ACCEPTED 时写入）
    original_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)

    model: Mapped[str] = mapped_column(String(100), default="")
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
