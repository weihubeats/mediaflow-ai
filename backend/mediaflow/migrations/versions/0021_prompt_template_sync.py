"""系统 Prompt 模板版本管理：来源/基线 hash/用户修改标记/同步时间。

迁移策略（数据安全优先）：
- 历史行没有基线信息，无法区分「系统种子」与「用户在线编辑」，一律写入
  baseline_hash='' 作为 legacy 哨兵：不参与自动更新，只在状态查询中提示
  legacy_baseline_missing，需显式 sync-from-file 一次后才纳入自动管理。
- 新 seed 的行由 PromptManager 写入真实 baseline_hash，后续可自动升级。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0021_prompt_template_sync"
down_revision: str | None = "0020_stage_prompt_provenance"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("prompt_templates") as batch_op:
        batch_op.add_column(
            sa.Column("source", sa.String(16), nullable=False, server_default="system")
        )
        batch_op.add_column(
            sa.Column("baseline_hash", sa.String(64), nullable=False, server_default="")
        )
        batch_op.add_column(
            sa.Column(
                "is_user_modified", sa.Boolean(), nullable=False, server_default="0"
            )
        )
        batch_op.add_column(sa.Column("synced_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("prompt_templates") as batch_op:
        batch_op.drop_column("synced_at")
        batch_op.drop_column("is_user_modified")
        batch_op.drop_column("baseline_hash")
        batch_op.drop_column("source")
