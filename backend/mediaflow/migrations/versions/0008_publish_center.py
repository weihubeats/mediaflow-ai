"""发布中心：导出记录增加格式、状态、平台目标 URL 与失败原因。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0008_publish_center"
down_revision: str | None = "0007_trending_intel"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("export_records") as batch_op:
        batch_op.add_column(
            sa.Column("format", sa.String(16), nullable=False, server_default="markdown")
        )
        batch_op.add_column(
            sa.Column("status", sa.String(16), nullable=False, server_default="SUCCESS")
        )
        batch_op.add_column(
            sa.Column("target_url", sa.Text(), nullable=False, server_default="")
        )
        batch_op.add_column(sa.Column("error_message", sa.Text(), nullable=True))
        batch_op.create_index("ix_export_records_status", ["status"])


def downgrade() -> None:
    with op.batch_alter_table("export_records") as batch_op:
        batch_op.drop_index("ix_export_records_status")
        batch_op.drop_column("error_message")
        batch_op.drop_column("target_url")
        batch_op.drop_column("status")
        batch_op.drop_column("format")
