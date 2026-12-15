"""热点探索：分类、热度、状态、来源元数据与 AI 分析字段。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0007_trending_intel"
down_revision: str | None = "0006_ui_upgrade"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("trending_topics") as batch_op:
        batch_op.add_column(sa.Column("category", sa.String(32), nullable=False, server_default="other"))
        batch_op.add_column(sa.Column("language", sa.String(16), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("source_metadata", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("hot_score", sa.Float(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("published_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("status", sa.String(16), nullable=False, server_default="new"))
        batch_op.add_column(sa.Column("ai_summary", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("ai_analysis", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("relevance_score", sa.Float(), nullable=True))
        batch_op.create_index("ix_trending_topics_status", ["status"])
        batch_op.create_index("ix_trending_topics_category", ["category"])
    op.execute("UPDATE trending_topics SET status = 'saved' WHERE bookmarked = 1")


def downgrade() -> None:
    with op.batch_alter_table("trending_topics") as batch_op:
        batch_op.drop_index("ix_trending_topics_category")
        batch_op.drop_index("ix_trending_topics_status")
        batch_op.drop_column("relevance_score")
        batch_op.drop_column("ai_analysis")
        batch_op.drop_column("ai_summary")
        batch_op.drop_column("status")
        batch_op.drop_column("published_at")
        batch_op.drop_column("hot_score")
        batch_op.drop_column("source_metadata")
        batch_op.drop_column("language")
        batch_op.drop_column("category")
