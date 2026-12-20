"""阶段级 Prompt 溯源：实际内容/哈希/文件与数据库版本/模型参数。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0020_stage_prompt_provenance"
down_revision: str | None = "0019_style_reference"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("pipeline_stage_runs") as batch_op:
        batch_op.add_column(sa.Column("prompt_content", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("prompt_hash", sa.String(64), nullable=False, server_default="")
        )
        batch_op.add_column(sa.Column("prompt_meta", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("model_params", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("pipeline_stage_runs") as batch_op:
        batch_op.drop_column("model_params")
        batch_op.drop_column("prompt_hash")
        batch_op.drop_column("prompt_meta")
        batch_op.drop_column("prompt_content")
