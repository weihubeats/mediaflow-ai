"""管线可靠性与成本控制：阶段耗时/费用/重试/调用序号，run 级费用与重试汇总。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0011_pipeline_reliability"
down_revision: str | None = "0010_quality_evaluation"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("pipeline_stage_runs") as batch_op:
        batch_op.add_column(
            sa.Column("provider_name", sa.String(32), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("call_index", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.add_column(
            sa.Column("item_key", sa.String(64), nullable=False, server_default="")
        )
        batch_op.add_column(sa.Column("duration_ms", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("estimated_cost", sa.Float(), nullable=True))
        batch_op.add_column(
            sa.Column("currency", sa.String(8), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("error_code", sa.String(32), nullable=False, server_default="")
        )

    with op.batch_alter_table("generation_runs") as batch_op:
        batch_op.add_column(sa.Column("estimated_cost", sa.Float(), nullable=True))
        batch_op.add_column(
            sa.Column("currency", sa.String(8), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("total_duration_ms", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0")
        )


def downgrade() -> None:
    with op.batch_alter_table("generation_runs") as batch_op:
        batch_op.drop_column("retry_count")
        batch_op.drop_column("total_duration_ms")
        batch_op.drop_column("currency")
        batch_op.drop_column("estimated_cost")

    with op.batch_alter_table("pipeline_stage_runs") as batch_op:
        batch_op.drop_column("error_code")
        batch_op.drop_column("currency")
        batch_op.drop_column("estimated_cost")
        batch_op.drop_column("duration_ms")
        batch_op.drop_column("item_key")
        batch_op.drop_column("call_index")
        batch_op.drop_column("provider_name")
