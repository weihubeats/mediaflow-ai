"""图片资产分类与内容去重：category + content_hash。

- category：auto（文章生成自动采集，按 source_id 分项目存放）/ manual（用户主动下载）；
- content_hash：净化后图片字节的 SHA-256，历史行保持 NULL（仍可按 URL 去重）；
- 历史数据按 source_id 是否为空回填 category。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0031_asset_category_and_dedup"
down_revision: str | None = "0030_author_style_learning"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "assets",
        sa.Column("category", sa.String(16), nullable=False, server_default="manual"),
    )
    op.add_column("assets", sa.Column("content_hash", sa.String(64), nullable=True))
    op.create_index("ix_assets_category", "assets", ["category"])
    op.create_index("ix_assets_content_hash", "assets", ["content_hash"])
    op.execute("UPDATE assets SET category = 'auto' WHERE source_id IS NOT NULL")
    # 历史行 content_hash 为 NULL，不影响；新行按内容全局唯一，杜绝重复入库
    op.execute(
        "CREATE UNIQUE INDEX uq_assets_content_hash ON assets(content_hash) "
        "WHERE content_hash IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX uq_assets_content_hash")
    op.drop_index("ix_assets_content_hash", table_name="assets")
    op.drop_index("ix_assets_category", table_name="assets")
    op.drop_column("assets", "content_hash")
    op.drop_column("assets", "category")
