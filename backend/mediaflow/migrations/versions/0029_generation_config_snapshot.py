"""生成任务创作配置快照与创作模板持久化。

- generation_jobs 增加 config_snapshot（与每个 Run 绑定，记录提交/模板/默认/覆盖/生效值/冲突/模型）；
- 新增 creation_templates 表保存用户创作模板（内置模板由代码提供）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0029_generation_config_snapshot"
down_revision: str | None = "0028_generation_observability"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "generation_jobs",
        sa.Column(
            "config_snapshot",
            sa.JSON(),
            nullable=False,
            server_default="{}",
        ),
    )
    op.create_table(
        "creation_templates",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False, server_default=""),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("config", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("creation_templates")
    op.drop_column("generation_jobs", "config_snapshot")
