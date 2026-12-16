"""作者风格生成效果对比（Prompt 05）：运行、版本、人工反馈三张表。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0017_style_compare"
down_revision: str | None = "0016_theme_snapshot"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "style_compare_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("topic", sa.String(255), nullable=False, server_default=""),
        sa.Column("platform", sa.String(20), nullable=False, server_default="generic"),
        sa.Column("article_type", sa.String(32), nullable=False, server_default=""),
        sa.Column("mode", sa.String(20), nullable=False, server_default="creative"),
        sa.Column("source_type", sa.String(20), nullable=False, server_default="manual"),
        sa.Column("source_id", sa.String(36), nullable=True),
        sa.Column("article_id", sa.String(36), nullable=True),
        sa.Column("material_title", sa.String(255), nullable=False, server_default=""),
        sa.Column("material_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("material_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("instruction", sa.Text(), nullable=False, server_default=""),
        sa.Column("target_words", sa.Integer(), nullable=False, server_default="1200"),
        sa.Column("reference_source", sa.String(20), nullable=False, server_default=""),
        sa.Column("reference_draft_id", sa.String(36), nullable=True),
        sa.Column("reference_title", sa.String(255), nullable=False, server_default=""),
        sa.Column("reference_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("provider_name", sa.String(32), nullable=False, server_default=""),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("temperature", sa.Float(), nullable=False, server_default="0.7"),
        sa.Column("max_tokens", sa.Integer(), nullable=False, server_default="2048"),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("task_id", sa.String(36), nullable=True),
        sa.Column("context_snapshot", sa.JSON(), nullable=False),
        sa.Column("comparison", sa.JSON(), nullable=False),
        sa.Column("prompt_versions", sa.JSON(), nullable=False),
        sa.Column("estimate", sa.JSON(), nullable=False),
        sa.Column("estimated_calls", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("total_input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimated_cost", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(8), nullable=False, server_default=""),
        sa.Column("priced", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("dedupe_key", sa.String(64), nullable=False, server_default=""),
        sa.Column("extra", sa.JSON(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_style_compare_runs_status", "style_compare_runs", ["status"])
    op.create_index("ix_style_compare_runs_task_id", "style_compare_runs", ["task_id"])
    op.create_index("ix_style_compare_runs_dedupe_key", "style_compare_runs", ["dedupe_key"])

    op.create_table(
        "style_compare_variants",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("style_compare_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("variant", sa.String(2), nullable=False),
        sa.Column("label", sa.String(64), nullable=False, server_default=""),
        sa.Column("injections", sa.JSON(), nullable=False),
        sa.Column("prompt_snapshot", sa.Text(), nullable=False, server_default=""),
        sa.Column("prompt_version", sa.String(32), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("title", sa.String(255), nullable=False, server_default=""),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimated_cost", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(8), nullable=False, server_default=""),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("finish_reason", sa.String(32), nullable=False, server_default=""),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("provider_name", sa.String(32), nullable=False, server_default=""),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("run_id", "variant", name="uq_compare_variant"),
    )
    op.create_index("ix_style_compare_variants_run_id", "style_compare_variants", ["run_id"])

    op.create_table(
        "style_compare_feedback",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("style_compare_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("favorite_variant", sa.String(8), nullable=False, server_default=""),
        sa.Column("most_like_me", sa.JSON(), nullable=False),
        sa.Column("disliked_sentences", sa.JSON(), nullable=False),
        sa.Column("disliked_structures", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("learning_status", sa.String(20), nullable=False, server_default="NONE"),
        sa.Column("proposal_ids", sa.JSON(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_style_compare_feedback_run_id", "style_compare_feedback", ["run_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_style_compare_feedback_run_id", table_name="style_compare_feedback")
    op.drop_table("style_compare_feedback")
    op.drop_index("ix_style_compare_variants_run_id", table_name="style_compare_variants")
    op.drop_table("style_compare_variants")
    op.drop_index("ix_style_compare_runs_dedupe_key", table_name="style_compare_runs")
    op.drop_index("ix_style_compare_runs_task_id", table_name="style_compare_runs")
    op.drop_index("ix_style_compare_runs_status", table_name="style_compare_runs")
    op.drop_table("style_compare_runs")
