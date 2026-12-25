"""回填来源采集图片的误分类：带 source_id 的采集下载曾按默认 manual 入库。

0031 只回填了当时已有的历史行；此后 source_fetch 入队的 download_image 任务
未透传 category，导致新采集的图片落成 manual。此迁移仅补正这批历史数据，
不移动存储文件（projectOf 已按 source_id 分组）。
"""

from __future__ import annotations

from alembic import op

revision: str = "0032_asset_category_backfill"
down_revision: str | None = "0031_asset_category_and_dedup"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE assets SET category = 'auto' "
        "WHERE category = 'manual' AND source_id IS NOT NULL"
    )


def downgrade() -> None:
    # 无法区分原本就是 auto 的行与本次回填的行，故不做反向改标。
    pass
