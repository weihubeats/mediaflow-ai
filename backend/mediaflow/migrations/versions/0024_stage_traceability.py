"""阶段级 AI 调试可追溯字段：模型原始输出与输入/输出指纹。

迁移策略：
- pipeline_stage_runs 新增 raw_output（模型原始返回文本，NULL=未记录）、
  input_hash/output_hash（sha256）、input_chars/output_chars、token_usage（JSON）；
- 全部可空/带默认值，历史 StageRun 不回填、不伪造：读取端对空值明确展示「数据未记录」。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0024_stage_traceability"
down_revision: str | None = "0023_prompt_version_source"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("pipeline_stage_runs") as batch_op:
        batch_op.add_column(sa.Column("raw_output", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("input_hash", sa.String(64), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column("output_hash", sa.String(64), nullable=False, server_default="")
        )
        batch_op.add_column(sa.Column("input_chars", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("output_chars", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("token_usage", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("pipeline_stage_runs") as batch_op:
        batch_op.drop_column("token_usage")
        batch_op.drop_column("output_chars")
        batch_op.drop_column("input_chars")
        batch_op.drop_column("output_hash")
        batch_op.drop_column("input_hash")
        batch_op.drop_column("raw_output")
