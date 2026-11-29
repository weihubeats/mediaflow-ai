"""多阶段生成引擎的数据模型（第八节）。

generation_runs：一次生成任务的总账（当前阶段/阶段输出/模型/Token/Prompt 版本/配置快照）；
stage_runs：每个阶段的独立记录（输入快照/输出/耗时/Token），失败保留已成功阶段；
prompt_templates / prompt_template_versions：模板在线编辑与版本历史。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow

# 运行状态
RUN_PENDING = "PENDING"
RUN_RUNNING = "RUNNING"
RUN_SUCCESS = "SUCCESS"
RUN_FAILED = "FAILED"
RUN_CANCELLED = "CANCELLED"

# 阶段状态
STAGE_PENDING = "PENDING"
STAGE_RUNNING = "RUNNING"
STAGE_SUCCESS = "SUCCESS"
STAGE_FAILED = "FAILED"
STAGE_SKIPPED = "SKIPPED"

# 生成模式
MODE_CREATIVE = "creative"
MODE_FAITHFUL = "faithful"
MODE_TECHNICAL = "technical"
MODE_SUMMARY = "summary"
MODES = (MODE_CREATIVE, MODE_FAITHFUL, MODE_TECHNICAL, MODE_SUMMARY)


class GenerationRun(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "generation_runs"

    article_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    mode: Mapped[str] = mapped_column(String(16), default=MODE_CREATIVE)
    status: Mapped[str] = mapped_column(String(16), default=RUN_PENDING, index=True)
    current_stage: Mapped[str] = mapped_column(String(32), default="")
    stage_progress: Mapped[str] = mapped_column(String(255), default="")

    # 阶段输出：{stage_key: output dict}——已成功阶段的产物，支持断点续跑
    stage_outputs: Mapped[dict] = mapped_column(JSON, default=dict)
    completed_stages: Mapped[str] = mapped_column(Text, default="[]")  # JSON 数组

    config_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)   # 生成配置快照
    prompt_versions: Mapped[dict] = mapped_column(JSON, default=dict)   # {stage_key: {template, version}}
    model: Mapped[str] = mapped_column(String(100), default="")
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    total_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_output_tokens: Mapped[int] = mapped_column(Integer, default=0)

    instruction: Mapped[str] = mapped_column(Text, default="")
    target_words: Mapped[int] = mapped_column(Integer, default=3000)
    selected_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    extra: Mapped[dict] = mapped_column(JSON, default=dict)  # regen_section 等扩展载荷

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)


class StageRun(Base, UUIDPkMixin):
    __tablename__ = "pipeline_stage_runs"

    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("generation_runs.id", ondelete="CASCADE"), index=True
    )
    stage_key: Mapped[str] = mapped_column(String(32), index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default=STAGE_PENDING, index=True)

    template_key: Mapped[str] = mapped_column(String(64), default="")
    template_version: Mapped[str] = mapped_column(String(64), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    input_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 渲染后的 prompt（截断存储）
    output: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PromptTemplate(Base, TimestampMixin):
    __tablename__ = "prompt_templates"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)  # 文件名去 .j2
    content: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)        # 每次编辑 +1
    content_hash: Mapped[str] = mapped_column(String(64), default="")


class PromptTemplateVersion(Base, UUIDPkMixin):
    __tablename__ = "prompt_template_versions"

    key: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
