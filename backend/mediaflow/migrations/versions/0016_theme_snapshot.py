"""自定义排版主题：发布/导出记录保存主题快照（历史记录不随主题编辑/删除变化）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0016_theme_snapshot"
down_revision: str | None = "0015_brand_learning"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "export_records",
        sa.Column("theme_snapshot", sa.Text(), nullable=False, server_default="{}"),
    )


def downgrade() -> None:
    op.drop_column("export_records", "theme_snapshot")
