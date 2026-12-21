"""发布前质量门禁：导出记录保存质量门禁快照与手动确认记录。

迁移策略：
- 新增列全部可空或带默认值，历史导出记录不需要回填；
- quality_gate / quality_confirmation 存 JSON 快照，包含报告 id、round、version_no、
  content_hash、确认行为与确认时间，便于审计「谁在什么报告版本下确认了什么」。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0022_publish_quality_gate"
down_revision: str | None = "0021_prompt_template_sync"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("export_records") as batch_op:
        batch_op.add_column(sa.Column("quality_report_id", sa.String(36), nullable=True))
        batch_op.add_column(
            sa.Column(
                "quality_report_version", sa.Integer(), nullable=False, server_default="0"
            )
        )
        batch_op.add_column(sa.Column("quality_confirmed_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("quality_gate", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("quality_confirmation", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("export_records") as batch_op:
        batch_op.drop_column("quality_confirmation")
        batch_op.drop_column("quality_gate")
        batch_op.drop_column("quality_confirmed_at")
        batch_op.drop_column("quality_report_version")
        batch_op.drop_column("quality_report_id")
