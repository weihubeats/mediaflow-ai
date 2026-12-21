"""多阶段生成引擎的数据模型（第八节）。

generation_runs：一次生成任务的总账（当前阶段/阶段输出/模型/Token/Prompt 版本/配置快照）；
stage_runs：每个阶段的独立记录（输入快照/输出/耗时/Token），失败保留已成功阶段；
prompt_templates / prompt_template_versions：模板在线编辑与版本历史。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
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
STAGE_CANCELLED = "CANCELLED"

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
    # 估算费用（仅当该 run 的全部 AI 调用都有配置价格时非空；未配置价格保持 NULL）
    estimated_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="")
    total_duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)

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
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    # 同一次阶段执行内的第几次 AI 调用（writing 按章节递增），attempt 表示阶段第几次尝试
    call_index: Mapped[int] = mapped_column(Integer, default=1)
    item_key: Mapped[str] = mapped_column(String(64), default="")
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="")
    error_code: Mapped[str] = mapped_column(String(32), default="")

    # 实际使用的 Prompt 快照与版本溯源：完整内容 + 哈希 + 文件/DB 生效版本 + 模型参数。
    # 历史 StageRun 这些列可为空，读取端必须按旧字段（input_snapshot/template_version）降级。
    prompt_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_hash: Mapped[str] = mapped_column(String(64), default="")
    prompt_meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    model_params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 模型原始返回文本（未解析）与阶段级可追溯指纹（迁移 0024）。
    # raw_output 为 None 表示未记录（旧数据或本地确定性阶段），空字符串表示模型确实返回空内容。
    raw_output: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    output_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    input_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_chars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_usage: Mapped[dict | None] = mapped_column(JSON, nullable=True)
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
    # 系统模板版本管理（迁移 0021）：
    # source=system 表示内容来自 .j2 基线（可被自动更新）；user 表示用户在线编辑过。
    # baseline_hash 记录最后一次与 .j2 对齐时的文件 hash（空=历史行/未对齐基线）。
    # is_user_modified 一旦为真，自动更新永不覆盖；只能通过显式 sync-from-file 交还系统管理。
    source: Mapped[str] = mapped_column(String(16), default="system", server_default="system")
    baseline_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    is_user_modified: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0"
    )
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PromptTemplateVersion(Base, UUIDPkMixin):
    __tablename__ = "prompt_template_versions"

    key: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    # 版本修改来源：system（系统同步/自动升级）/ user（在线编辑）/ rollback（历史回滚）/
    # legacy（迁移前的历史版本，来源不可判定）。迁移 0023 新增。
    source: Mapped[str] = mapped_column(String(16), default="legacy", server_default="legacy")
    note: Mapped[str] = mapped_column(String(255), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class FactEvidence(Base, UUIDPkMixin, TimestampMixin):
    """事实证据链（每条事实一行）：核验状态、来源定位、冲突与人工标记。"""

    __tablename__ = "fact_evidences"
    __table_args__ = (
        UniqueConstraint("run_id", "fact_id", name="uq_fact_evidences_run_fact"),
    )

    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("generation_runs.id", ondelete="CASCADE"), index=True
    )
    fact_id: Mapped[str] = mapped_column(String(64), index=True)
    fact_text: Mapped[str] = mapped_column(Text, default="")
    fact_type: Mapped[str] = mapped_column(String(32), default="claim")

    source_id: Mapped[str] = mapped_column(String(64), default="")
    source_url: Mapped[str] = mapped_column(Text, default="")
    source_title: Mapped[str] = mapped_column(String(255), default="")
    source_location: Mapped[str] = mapped_column(String(255), default="")
    source_excerpt: Mapped[str] = mapped_column(Text, default="")
    source_file_path: Mapped[str] = mapped_column(String(255), default="")
    source_line_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_line_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_type: Mapped[str] = mapped_column(String(32), default="MANUAL_INPUT")
    commit_sha: Mapped[str] = mapped_column(String(64), default="")

    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    verification_status: Mapped[str] = mapped_column(String(32), default="UNVERIFIED", index=True)
    verification_note: Mapped[str] = mapped_column(Text, default="")
    supporting_sources: Mapped[list] = mapped_column(JSON, default=list)
    conflicts: Mapped[list] = mapped_column(JSON, default=list)
    manual_override: Mapped[str] = mapped_column(String(16), default="")
