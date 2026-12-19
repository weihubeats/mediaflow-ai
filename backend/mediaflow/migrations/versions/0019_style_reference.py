"""范文引用样本（Prompt：公众号文章范文导入）：作者、来源类型与内容指纹字段。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0019_style_reference"
down_revision: str | None = "0018_article_generation_lease"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "imported_articles",
        sa.Column("author", sa.String(255), nullable=False, server_default=""),
    )
    op.add_column(
        "imported_articles",
        sa.Column("source_kind", sa.String(20), nullable=False, server_default=""),
    )
    op.add_column(
        "imported_articles",
        sa.Column("content_hash", sa.String(64), nullable=False, server_default=""),
    )
    op.create_index(
        "ix_imported_articles_content_hash", "imported_articles", ["content_hash"]
    )


def downgrade() -> None:
    op.drop_index("ix_imported_articles_content_hash", table_name="imported_articles")
    op.drop_column("imported_articles", "content_hash")
    op.drop_column("imported_articles", "source_kind")
    op.drop_column("imported_articles", "author")
