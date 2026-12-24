"""生成系统数据模型：任务账本、阶段执行记录与 Prompt 模板版本。

与旧 pipeline 表完全独立：
- generation_jobs：一次生成任务的状态、配置快照和全部阶段产物；
- generation_stage_runs：每个阶段一次尝试的输入/输出/模型/Prompt 版本/耗时/失败原因；
- prompt_templates / prompt_template_versions：模板内容与版本溯源（新 key 前缀 gen_）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin, utcnow

JOB_PENDING = "PENDING"
JOB_RUNNING = "RUNNING"
JOB_SUCCEEDED = "SUCCEEDED"
JOB_FAILED = "FAILED"
JOB_CANCELLED = "CANCELLED"
JOB_STATUSES = (JOB_PENDING, JOB_RUNNING, JOB_SUCCEEDED, JOB_FAILED, JOB_CANCELLED)

STAGE_PENDING = "PENDING"
STAGE_RUNNING = "RUNNING"
STAGE_RETRYING = "RETRYING"
STAGE_SUCCESS = "SUCCESS"
STAGE_SUCCEEDED_WITH_WARNINGS = "SUCCEEDED_WITH_WARNINGS"
STAGE_FAILED = "FAILED"
STAGE_CANCELLED = "CANCELLED"
STAGE_SKIPPED = "SKIPPED"
STAGE_TERMINAL_STATUSES = (
    STAGE_SUCCESS,
    STAGE_SUCCEEDED_WITH_WARNINGS,
    STAGE_FAILED,
    STAGE_CANCELLED,
    STAGE_SKIPPED,
)


class GenerationJob(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "generation_jobs"

    article_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default=JOB_PENDING, index=True)
    current_stage: Mapped[str] = mapped_column(String(32), default="")
    article_type: Mapped[str] = mapped_column(String(32), default="project_recommendation")
    platform: Mapped[str] = mapped_column(String(32), default="wechat")
    target_words: Mapped[int] = mapped_column(Integer, default=1500)

    source_ids: Mapped[list] = mapped_column(JSON, default=list)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # 最终有效创作配置快照：提交值/模板来源/默认值/用户覆盖/生效值/冲突诊断/模型参数
    config_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    artifacts: Mapped[dict] = mapped_column(JSON, default=dict)
    custom_instruction: Mapped[str] = mapped_column(Text, default="")

    model: Mapped[str] = mapped_column(String(100), default="")
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    total_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)

    error_code: Mapped[str] = mapped_column(String(64), default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class GenerationStageRun(Base, UUIDPkMixin):
    __tablename__ = "generation_stage_runs"

    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("generation_jobs.id", ondelete="CASCADE"), index=True
    )
    stage_key: Mapped[str] = mapped_column(String(32), index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default=STAGE_PENDING, index=True)

    model: Mapped[str] = mapped_column(String(100), default="")
    provider_name: Mapped[str] = mapped_column(String(32), default="")
    prompt_key: Mapped[str] = mapped_column(String(64), default="")
    prompt_version: Mapped[str] = mapped_column(String(64), default="")
    prompt_hash: Mapped[str] = mapped_column(String(64), default="")
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    input_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    output: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    trace: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    error_code: Mapped[str] = mapped_column(String(64), default="")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PromptTemplate(Base, TimestampMixin):
    __tablename__ = "prompt_templates"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    source: Mapped[str] = mapped_column(String(16), default="system")
    baseline_hash: Mapped[str] = mapped_column(String(64), default="")
    is_user_modified: Mapped[bool] = mapped_column(default=False)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PromptTemplateVersion(Base, UUIDPkMixin):
    __tablename__ = "prompt_template_versions"

    key: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), default="system")
    note: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PromptTestRun(Base, UUIDPkMixin, TimestampMixin):
    """Prompt Studio 独立测试调用记录（脱敏后保存）。"""

    __tablename__ = "prompt_test_runs"

    prompt_key: Mapped[str] = mapped_column(String(64), index=True)
    prompt_version: Mapped[str] = mapped_column(String(64), default="")
    prompt_hash: Mapped[str] = mapped_column(String(64), default="")
    template_content: Mapped[str] = mapped_column(Text, default="")
    rendered_prompt: Mapped[str] = mapped_column(Text, default="")
    variables_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    missing_variables: Mapped[list] = mapped_column(JSON, default=list)
    model: Mapped[str] = mapped_column(String(100), default="")
    provider: Mapped[str] = mapped_column(String(32), default="")
    model_parameters: Mapped[dict] = mapped_column(JSON, default=dict)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_output: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    redacted: Mapped[bool] = mapped_column(default=True)


EXPERIMENT_PENDING = "PENDING"
EXPERIMENT_RUNNING = "RUNNING"
EXPERIMENT_SUCCEEDED = "SUCCEEDED"
EXPERIMENT_PARTIAL = "PARTIAL"
EXPERIMENT_FAILED = "FAILED"
EXPERIMENT_CANCELLED = "CANCELLED"


class GenerationExperiment(Base, UUIDPkMixin, TimestampMixin):
    """A/B 实验：固定一份 Base 配置，只改变一个变量生成两个可对比 Run。"""

    __tablename__ = "generation_experiments"

    name: Mapped[str] = mapped_column(String(255), default="")
    variable: Mapped[str] = mapped_column(String(64), default="")
    base_config: Mapped[dict] = mapped_column(JSON, default=dict)
    arms: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default=EXPERIMENT_PENDING, index=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class CreationTemplate(Base, UUIDPkMixin, TimestampMixin):
    """用户保存的创作配置模板（内置模板在代码中定义，不落库）。"""

    __tablename__ = "creation_templates"

    name: Mapped[str] = mapped_column(String(120), default="")
    description: Mapped[str] = mapped_column(String(500), default="")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
