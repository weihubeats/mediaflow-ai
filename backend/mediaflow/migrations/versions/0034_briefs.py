"""指令直达出稿记录表。

承载自由文本指令的解析结果、素材/风格锚绑定、生成任务关联与最终交付物，
使一条指令的生成过程可查询、可追溯、可恢复。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0034_briefs"
down_revision: str | None = "0033_trending_summary_zh"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "briefs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("raw_instruction", sa.Text(), nullable=False),
        sa.Column("parsed_json", sa.JSON(), nullable=False),
        sa.Column("source_ids_json", sa.JSON(), nullable=False),
        sa.Column("style_reference_id", sa.String(36), nullable=True),
        sa.Column("style_features_json", sa.JSON(), nullable=False),
        sa.Column("warnings_json", sa.JSON(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("task_id", sa.String(36), nullable=True),
        sa.Column("job_id", sa.String(36), nullable=True),
        sa.Column("article_id", sa.String(36), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_briefs_status", "briefs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_briefs_status", table_name="briefs")
    op.drop_table("briefs")
