"""风格系统表结构：规则/提案/终稿语料（含 FTS5）/进化历史/范文。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0005_style"
down_revision: str | None = "0004_deai"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "style_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("category", sa.String(20), nullable=False, index=True),
        sa.Column("rule", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, index=True),
        sa.Column("source", sa.String(20), nullable=False, server_default="final_draft"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("weight", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("evidence_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("platform", sa.String(20), nullable=False, server_default="", index=True),
        sa.Column("article_type", sa.String(32), nullable=False, server_default="", index=True),
        sa.Column("conflict_with", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("fingerprint", name="uq_style_fingerprint"),
    )

    op.create_table(
        "style_proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("category", sa.String(20), nullable=False, index=True),
        sa.Column("rule", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, index=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING", index=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("suggested_action", sa.String(255), nullable=False, server_default=""),
        sa.Column("source", sa.String(20), nullable=False, server_default="final_draft"),
        sa.Column("platform", sa.String(20), nullable=False, server_default=""),
        sa.Column("article_type", sa.String(32), nullable=False, server_default=""),
        sa.Column("evolution_id", sa.String(36), nullable=True, index=True),
        sa.Column("article_id", sa.String(36), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "final_drafts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "article_id",
            sa.String(36),
            sa.ForeignKey("articles.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("ai_draft_version_no", sa.Integer(), nullable=True),
        sa.Column("deai_version_no", sa.Integer(), nullable=True),
        sa.Column("title", sa.String(255), nullable=False, server_default=""),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False, server_default="generic", index=True),
        sa.Column("article_type", sa.String(32), nullable=False, server_default="", index=True),
        sa.Column("note", sa.String(255), nullable=False, server_default=""),
        sa.Column("diff_analysis", sa.JSON(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )

    # 风格语料库 FTS5（第八节：SQLite FTS5，不引入向量库）
    op.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS final_drafts_fts USING fts5("
        "draft_id UNINDEXED, title, content, platform UNINDEXED, article_type UNINDEXED, "
        "tokenize='unicode61')"
    )

    op.create_table(
        "style_evolutions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("trigger", sa.String(10), nullable=False, server_default="manual"),
        sa.Column("articles_analyzed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("proposals_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rules_boosted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rules_ignored", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("provider_name", sa.String(32), nullable=False, server_default=""),
        sa.Column("changes", sa.JSON(), nullable=False),
        sa.Column("undone", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "imported_articles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("url", sa.Text(), nullable=False, server_default=""),
        sa.Column("title", sa.String(255), nullable=False, server_default=""),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False, server_default="generic"),
        sa.Column("article_type", sa.String(32), nullable=False, server_default=""),
        sa.Column("analysis", sa.JSON(), nullable=False),
        sa.Column("usage", sa.String(64), nullable=False, server_default="style_reference"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS final_drafts_fts")
    op.drop_table("imported_articles")
    op.drop_table("style_evolutions")
    op.drop_table("final_drafts")
    op.drop_table("style_proposals")
    op.drop_table("style_rules")
