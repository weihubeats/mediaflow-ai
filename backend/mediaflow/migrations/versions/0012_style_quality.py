"""风格质量升级（Prompt 04）：规则证据字段、风格 A/B 试写表、规则平台归一化。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0012_style_quality"
down_revision: str | None = "0011_pipeline_reliability"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("style_rules") as batch_op:
        batch_op.add_column(sa.Column("last_confirmed_at", sa.DateTime(), nullable=True))
        batch_op.add_column(
            sa.Column("supporting_examples", sa.JSON(), nullable=False, server_default="[]")
        )
        batch_op.add_column(
            sa.Column("contradicting_examples", sa.JSON(), nullable=False, server_default="[]")
        )

    # 历史规则：platform='generic' 视为全平台（与空字符串语义统一）
    op.execute("UPDATE style_rules SET platform = '' WHERE platform = 'generic'")

    op.create_table(
        "style_ab_tests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("topic", sa.String(255), nullable=False, server_default=""),
        sa.Column("platform", sa.String(20), nullable=False, server_default="generic"),
        sa.Column("article_type", sa.String(32), nullable=False, server_default=""),
        sa.Column("plain_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("styled_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("comparison", sa.JSON(), nullable=False),
        sa.Column("style_context", sa.JSON(), nullable=False),
        sa.Column("rule_snapshots", sa.JSON(), nullable=False),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("provider_name", sa.String(32), nullable=False, server_default=""),
        sa.Column("chosen", sa.String(4), nullable=False, server_default=""),
        sa.Column("chosen_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("style_ab_tests")

    with op.batch_alter_table("style_rules") as batch_op:
        batch_op.drop_column("contradicting_examples")
        batch_op.drop_column("supporting_examples")
        batch_op.drop_column("last_confirmed_at")
