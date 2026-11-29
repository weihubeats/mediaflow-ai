"""sources 表 + assets.source_id 关联（多来源素材采集）。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0002_sources"
down_revision: str | None = "0001_initial"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "sources",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("url", sa.Text(), nullable=False, server_default=""),
        sa.Column("url_hash", sa.String(64), nullable=False, index=True),
        sa.Column("source_type", sa.String(20), nullable=False, index=True),
        sa.Column("target_kind", sa.String(20), nullable=False, server_default=""),
        sa.Column("fetch_status", sa.String(20), nullable=False, server_default="PENDING", index=True),
        sa.Column("title", sa.String(500), nullable=False, server_default=""),
        sa.Column("author", sa.String(200), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("raw_content", sa.Text(), nullable=False, server_default=""),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("markdown_content", sa.Text(), nullable=False, server_default=""),
        sa.Column("document", sa.JSON(), nullable=True),
        sa.Column("analysis", sa.JSON(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("warnings", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("fetched_at", sa.DateTime(), nullable=True),
        sa.Column("task_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("url_hash", name="uq_source_url_hash"),
    )

    # 素材图片可追溯到采集来源（SQLite 加外键必须走 batch 模式重建表）
    with op.batch_alter_table("assets") as batch_op:
        batch_op.add_column(sa.Column("source_id", sa.String(36), nullable=True))
        batch_op.create_index("ix_assets_source_id", ["source_id"])
        batch_op.create_foreign_key(
            "fk_assets_source_id", "sources", ["source_id"], ["id"], ondelete="SET NULL"
        )


def downgrade() -> None:
    op.drop_constraint("fk_assets_source_id", "assets", type_="foreignkey")
    op.drop_index("ix_assets_source_id", table_name="assets")
    op.drop_column("assets", "source_id")
    op.drop_table("sources")
