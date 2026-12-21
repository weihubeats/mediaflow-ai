"""Prompt 模板版本记录补充修改来源与备注。

迁移策略：
- prompt_template_versions 新增 source / note 列，带默认值，历史版本记录无需回填；
- 历史版本无法判定来源，统一标记 legacy（管理页展示为「历史版本」）；
- 新写入版本由 PromptManager 记录 system（系统同步/自动升级）、user（在线编辑）、
  rollback（历史回滚）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0023_prompt_version_source"
down_revision: str | None = "0022_publish_quality_gate"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("prompt_template_versions") as batch_op:
        batch_op.add_column(
            sa.Column("source", sa.String(16), nullable=False, server_default="legacy")
        )
        batch_op.add_column(
            sa.Column("note", sa.String(255), nullable=False, server_default="")
        )


def downgrade() -> None:
    with op.batch_alter_table("prompt_template_versions") as batch_op:
        batch_op.drop_column("note")
        batch_op.drop_column("source")
