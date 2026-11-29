"""去 AI 味引擎的数据模型（Prompt 03 第六节/第七节）。

deai_passes：一次去 AI 味处理的完整账本——检测问题、事实快照与比对、
修订结果、Diff、多维评分、接受/撤销状态。原始初稿靠文章版本系统保留，
结果保存为独立版本（source=deai）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow

# 处理强度（第五节）
INTENSITY_LIGHT = "light"        # 只处理 WORDING 类问题
INTENSITY_STANDARD = "standard"  # 词语 + 句式 + 语气 + 结尾
INTENSITY_DEEP = "deep"          # 再加结构与节奏（仍保留标题层级与章节顺序）
INTENSITIES = (INTENSITY_LIGHT, INTENSITY_STANDARD, INTENSITY_DEEP)

# 处理状态
PASS_ANALYZED = "ANALYZED"        # 仅检测未修改
PASS_REWRITTEN = "REWRITTEN"      # 修订完成待接受（未落文章）
PASS_APPLIED = "APPLIED"          # 已应用到文章（结果已存独立版本）
PASS_UNDONE = "UNDONE"            # 已撤销（文章回到原版本）
PASS_REJECTED = "REJECTED"        # 用户拒绝（不应用）
PASS_FAILED = "FAILED"            # 事实/结构保护检查失败（不自动覆盖原始文章）

PASS_STATUSES = (PASS_ANALYZED, PASS_REWRITTEN, PASS_APPLIED, PASS_UNDONE, PASS_REJECTED, PASS_FAILED)


class DeAIPass(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "deai_passes"

    article_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="CASCADE"), index=True
    )
    intensity: Mapped[str] = mapped_column(String(16), default=INTENSITY_STANDARD)
    status: Mapped[str] = mapped_column(String(16), default=PASS_ANALYZED, index=True)

    # 检测
    issues: Mapped[list | None] = mapped_column(JSON, nullable=True)       # DeAIIssue 列表
    rule_hits_before: Mapped[int] = mapped_column(Integer, default=0)
    rules_config: Mapped[dict] = mapped_column(JSON, default=dict)         # 本次使用的规则配置快照

    # 事实保护（第四节）
    fact_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    fact_check: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # {passed, failures[], warnings[]}

    # 修订结果
    result_content: Mapped[str | None] = mapped_column(Text, nullable=True)  # 修订稿（应用前暂存）
    diff: Mapped[list | None] = mapped_column(JSON, nullable=True)           # 分段 Diff
    scores: Mapped[dict | None] = mapped_column(JSON, nullable=True)         # 多维评分
    rule_hits_after: Mapped[int] = mapped_column(Integer, default=0)

    # 版本轨迹（第七节：原始初稿保留，结果独立版本）
    original_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)

    model: Mapped[str] = mapped_column(String(100), default="")
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
