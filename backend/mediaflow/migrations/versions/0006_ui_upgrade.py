"""工作台升级表结构：热点收藏标记 + 发布导出记录。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0006_ui_upgrade"
down_revision: str | None = "0005_style"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("trending_topics") as batch_op:
        batch_op.add_column(
            sa.Column("bookmarked", sa.Boolean(), nullable=False, server_default="0")
        )
        batch_op.create_index("ix_trending_topics_bookmarked", ["bookmarked"])

    op.create_table(
        "export_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "article_id",
            sa.String(36),
            sa.ForeignKey("articles.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column("version_no", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("title", sa.String(255), nullable=False, server_default=""),
        sa.Column("provider", sa.String(32), nullable=False, server_default="local_markdown"),
        sa.Column("platform", sa.String(32), nullable=False, server_default="markdown"),
        sa.Column("location", sa.Text(), nullable=False, server_default=""),
        sa.Column("url", sa.Text(), nullable=False, server_default=""),
        sa.Column("images_copied", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("word_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("export_records")
    with op.batch_alter_table("trending_topics") as batch_op:
        batch_op.drop_index("ix_trending_topics_bookmarked")
        batch_op.drop_column("bookmarked")
