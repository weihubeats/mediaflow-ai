"""热点中文简介：采集后由 AI 翻译/归纳生成，保留来源原文摘要。

summary_zh 与 ai_summary 分开：前者是采集阶段的轻量中文简介/翻译，
后者是用户手动触发完整 AI 分析后的推断性摘要。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0033_trending_summary_zh"
down_revision: str | None = "0032_asset_category_backfill"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("trending_topics", sa.Column("summary_zh", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("trending_topics", "summary_zh")
