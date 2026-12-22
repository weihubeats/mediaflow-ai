"""Style Engine 与 Prompt Studio：范文学习表、风格规则表与干净的 Prompt 版本基线。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0027_style_engine_prompt_studio"
down_revision: str | None = "0026_editorial_refactor"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "style_references",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(255), nullable=False, server_default=""),
        sa.Column("source", sa.String(64), nullable=False, server_default="manual"),
        sa.Column("platform", sa.String(32), nullable=False, server_default="wechat"),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("content_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("features", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_style_references_content_hash", "style_references", ["content_hash"])
    op.create_index("ix_style_references_enabled", "style_references", ["enabled"])

    op.create_table(
        "style_engine_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "reference_id",
            sa.String(36),
            sa.ForeignKey("style_references.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("field", sa.String(64), nullable=False, server_default=""),
        sa.Column("category", sa.String(64), nullable=False, server_default=""),
        sa.Column("label", sa.String(100), nullable=False, server_default=""),
        sa.Column("rule", sa.Text(), nullable=False, server_default=""),
        sa.Column("rule_value", sa.JSON(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("evidence", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="proposed"),
        sa.Column("manually_edited", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("disabled_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_style_rules_reference_id", "style_engine_rules", ["reference_id"])
    op.create_index("ix_style_rules_status", "style_engine_rules", ["status"])
    op.create_index("ix_style_rules_category", "style_engine_rules", ["category"])

    op.create_table(
        "prompt_test_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("prompt_key", sa.String(64), nullable=False, server_default=""),
        sa.Column("prompt_version", sa.String(64), nullable=False, server_default=""),
        sa.Column("prompt_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("template_content", sa.Text(), nullable=False, server_default=""),
        sa.Column("rendered_prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("variables_snapshot", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("missing_variables", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("provider", sa.String(32), nullable=False, server_default=""),
        sa.Column("model_parameters", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("raw_output", sa.Text(), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("redacted", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_prompt_test_runs_prompt_key", "prompt_test_runs", ["prompt_key"])
    op.create_index("ix_prompt_test_runs_created_at", "prompt_test_runs", ["created_at"])

    # 旧 Prompt 版本与新 Prompt Studio 的变量/版本模型不兼容：清理 gen_* 历史版本，保留当前 DB 覆盖。
    op.execute(sa.text("DELETE FROM prompt_template_versions WHERE key LIKE 'gen\\_%' ESCAPE '\\'"))


def downgrade() -> None:
    op.drop_table("prompt_test_runs")
    op.drop_table("style_engine_rules")
    op.drop_table("style_references")
