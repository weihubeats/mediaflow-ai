"""文章级生成提交租约（fencing token）：同一篇文章同时只有一个有权提交的生成 Run。

- article_generation_leases 以 article_id 为主键，保证一篇文章至多一行租约；
- run_id 指向当前持有提交权的 run（可为 NULL：取消后失效）；
- token 单调递增，作为 fencing token：旧 run 迟到提交时 token 失配，无法覆盖新内容。

获取租约用 SQLite 条件 upsert（原子 CAS），不引入 Redis 等外部锁。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0018_article_generation_lease"
down_revision: str | None = "0017_style_compare"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "article_generation_leases",
        sa.Column(
            "article_id",
            sa.String(36),
            sa.ForeignKey("articles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("run_id", sa.String(36), nullable=True),
        sa.Column("token", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_article_generation_leases_run_id", "article_generation_leases", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_article_generation_leases_run_id", table_name="article_generation_leases")
    op.drop_table("article_generation_leases")
