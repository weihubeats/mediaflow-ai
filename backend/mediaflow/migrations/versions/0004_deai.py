"""deai_passes 表（去 AI 味处理账本）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0004_deai"
down_revision: str | None = "0003_pipeline"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "deai_passes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "article_id",
            sa.String(36),
            sa.ForeignKey("articles.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("intensity", sa.String(16), nullable=False, server_default="standard"),
        sa.Column("status", sa.String(16), nullable=False, server_default="ANALYZED", index=True),
        sa.Column("issues", sa.JSON(), nullable=True),
        sa.Column("rule_hits_before", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rules_config", sa.JSON(), nullable=False),
        sa.Column("fact_snapshot", sa.JSON(), nullable=True),
        sa.Column("fact_check", sa.JSON(), nullable=True),
        sa.Column("result_content", sa.Text(), nullable=True),
        sa.Column("diff", sa.JSON(), nullable=True),
        sa.Column("scores", sa.JSON(), nullable=True),
        sa.Column("rule_hits_after", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("original_version_no", sa.Integer(), nullable=True),
        sa.Column("result_version_no", sa.Integer(), nullable=True),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("provider_name", sa.String(32), nullable=False, server_default=""),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("applied_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("deai_passes")
