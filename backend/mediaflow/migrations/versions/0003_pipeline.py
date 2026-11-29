"""生成管线表结构：generation_runs / pipeline_stage_runs / prompt 模板与版本。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0003_pipeline"
down_revision: str | None = "0002_sources"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "generation_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("article_id", sa.String(36),
                  sa.ForeignKey("articles.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("source_id", sa.String(36),
                  sa.ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("mode", sa.String(16), nullable=False, server_default="creative"),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING", index=True),
        sa.Column("current_stage", sa.String(32), nullable=False, server_default=""),
        sa.Column("stage_progress", sa.String(255), nullable=False, server_default=""),
        sa.Column("stage_outputs", sa.JSON(), nullable=False),
        sa.Column("completed_stages", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("config_snapshot", sa.JSON(), nullable=False),
        sa.Column("prompt_versions", sa.JSON(), nullable=False),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("provider_name", sa.String(32), nullable=False, server_default=""),
        sa.Column("total_input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("instruction", sa.Text(), nullable=False, server_default=""),
        sa.Column("target_words", sa.Integer(), nullable=False, server_default="3000"),
        sa.Column("selected_title", sa.String(255), nullable=True),
        sa.Column("extra", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("task_id", sa.String(36), nullable=True, index=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "pipeline_stage_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36),
                  sa.ForeignKey("generation_runs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("stage_key", sa.String(32), nullable=False, index=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING", index=True),
        sa.Column("template_key", sa.String(64), nullable=False, server_default=""),
        sa.Column("template_version", sa.String(64), nullable=False, server_default=""),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("input_snapshot", sa.JSON(), nullable=True),
        sa.Column("output", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )

    op.create_table(
        "prompt_templates",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("content_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "prompt_template_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("key", sa.String(64), nullable=False, index=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("prompt_template_versions")
    op.drop_table("prompt_templates")
    op.drop_table("pipeline_stage_runs")
    op.drop_table("generation_runs")
