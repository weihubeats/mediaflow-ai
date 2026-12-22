"""文章生成 Pipeline 架构重构：新生成账本/阶段表，移除旧管线/质量/风格/品牌/去AI味表。

- 新建 generation_jobs / generation_stage_runs（13 阶段强类型产物 + 每阶段独立尝试记录）；
- 保留 prompt_templates / prompt_template_versions（新 PromptStore 以 gen_* key 接管）；
- 删除旧架构表（不再与新架构并存）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0025_generation_architecture"
down_revision: str | None = "0024_stage_traceability"
branch_labels: str | None = None
depends_on: str | None = None

OLD_TABLES = (
    "deai_passes",
    "quality_reports",
    "fact_evidences",
    "pipeline_stage_runs",
    "generation_runs",
    "style_compare_feedback",
    "style_compare_variants",
    "style_compare_runs",
    "style_ab_tests",
    "style_evolutions",
    "style_proposals",
    "style_rules",
    "final_drafts",
    "imported_articles",
    "author_brand_field_meta",
    "author_brand_proposals",
    "author_brand_revisions",
    "brand_learning_runs",
    "article_generation_leases",
)


def upgrade() -> None:
    op.create_table(
        "generation_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "article_id",
            sa.String(36),
            sa.ForeignKey("articles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("task_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("current_stage", sa.String(32), nullable=False, server_default=""),
        sa.Column("goal", sa.String(32), nullable=False, server_default="project_recommendation"),
        sa.Column("platform", sa.String(32), nullable=False, server_default="wechat"),
        sa.Column("target_words", sa.Integer(), nullable=False, server_default="1500"),
        sa.Column("source_ids", sa.JSON(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("artifacts", sa.JSON(), nullable=False),
        sa.Column("instruction", sa.Text(), nullable=False, server_default=""),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("provider_name", sa.String(32), nullable=False, server_default=""),
        sa.Column("total_input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(64), nullable=False, server_default=""),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_generation_jobs_article_id", "generation_jobs", ["article_id"])
    op.create_index("ix_generation_jobs_task_id", "generation_jobs", ["task_id"])
    op.create_index("ix_generation_jobs_status", "generation_jobs", ["status"])

    op.create_table(
        "generation_stage_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "job_id",
            sa.String(36),
            sa.ForeignKey("generation_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stage_key", sa.String(32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("provider_name", sa.String(32), nullable=False, server_default=""),
        sa.Column("prompt_key", sa.String(64), nullable=False, server_default=""),
        sa.Column("prompt_version", sa.String(64), nullable=False, server_default=""),
        sa.Column("prompt_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("input_snapshot", sa.JSON(), nullable=True),
        sa.Column("output", sa.JSON(), nullable=True),
        sa.Column("trace", sa.JSON(), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=False, server_default=""),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_generation_stage_runs_job_id", "generation_stage_runs", ["job_id"])
    op.create_index("ix_generation_stage_runs_stage_key", "generation_stage_runs", ["stage_key"])
    op.create_index("ix_generation_stage_runs_status", "generation_stage_runs", ["status"])

    from sqlalchemy import inspect

    existing = set(inspect(op.get_bind()).get_table_names())
    for table in OLD_TABLES:
        if table in existing:
            op.drop_table(table)

    # 旧架构 prompt 行不再使用：保留表结构由新 PromptStore 接管 gen_* 模板
    op.execute(
        sa.text(
            "DELETE FROM prompt_templates WHERE key NOT LIKE 'gen\\_%' ESCAPE '\\'"
        )
    )
    op.execute(
        sa.text(
            "DELETE FROM prompt_template_versions WHERE key NOT LIKE 'gen\\_%' ESCAPE '\\'"
        )
    )


def downgrade() -> None:
    op.drop_index("ix_generation_stage_runs_status", table_name="generation_stage_runs")
    op.drop_index("ix_generation_stage_runs_stage_key", table_name="generation_stage_runs")
    op.drop_index("ix_generation_stage_runs_job_id", table_name="generation_stage_runs")
    op.drop_table("generation_stage_runs")
    op.drop_index("ix_generation_jobs_status", table_name="generation_jobs")
    op.drop_index("ix_generation_jobs_task_id", table_name="generation_jobs")
    op.drop_index("ix_generation_jobs_article_id", table_name="generation_jobs")
    op.drop_table("generation_jobs")
