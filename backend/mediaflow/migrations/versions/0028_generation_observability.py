"""生成可观测性与 A/B 实验：新增 generation_experiments 表。

- 只追加新表，不修改历史迁移；
- 实验固定 base_config 并记录两个 arm 的 Run ID，具体阶段追踪与对比全部读取 generation_jobs/stage_runs。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0028_generation_observability"
down_revision: str | None = "0027_style_engine_prompt_studio"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "generation_experiments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False, server_default=""),
        sa.Column("variable", sa.String(64), nullable=False, server_default=""),
        sa.Column("base_config", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("arms", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_generation_experiments_status", "generation_experiments", ["status"]
    )
    op.create_index(
        "ix_generation_experiments_created_at", "generation_experiments", ["created_at"]
    )


def downgrade() -> None:
    op.drop_table("generation_experiments")
