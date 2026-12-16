"""作者品牌与写作习惯学习（Prompt 05）：建议提案、版本快照、字段来源、学习记录。

Revision ID: 0015_brand_learning
Revises: 0014_article_management
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0015_brand_learning"
down_revision: str | None = "0014_article_management"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "author_brand_proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("field", sa.String(64), nullable=False),
        sa.Column("value", sa.Text(), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("excerpt", sa.Text(), nullable=False, server_default=""),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("occurrences", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("platform", sa.String(20), nullable=False, server_default=""),
        sa.Column("article_type", sa.String(32), nullable=False, server_default=""),
        sa.Column("temporary", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("edited", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("suggested_action", sa.String(255), nullable=False, server_default=""),
        sa.Column("source", sa.String(20), nullable=False, server_default="final_draft"),
        sa.Column("article_id", sa.String(36), nullable=True),
        sa.Column("run_id", sa.String(36), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_author_brand_proposals_kind", "author_brand_proposals", ["kind"])
    op.create_index("ix_author_brand_proposals_field", "author_brand_proposals", ["field"])
    op.create_index("ix_author_brand_proposals_fingerprint", "author_brand_proposals", ["fingerprint"])
    op.create_index("ix_author_brand_proposals_status", "author_brand_proposals", ["status"])
    op.create_index("ix_author_brand_proposals_run_id", "author_brand_proposals", ["run_id"])

    op.create_table(
        "author_brand_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("action", sa.String(32), nullable=False, server_default="manual_update"),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("restore_of", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "author_brand_field_meta",
        sa.Column("meta_key", sa.String(160), primary_key=True),
        sa.Column("field", sa.String(64), nullable=False),
        sa.Column("scope", sa.String(96), nullable=False, server_default=""),
        sa.Column("source", sa.String(16), nullable=False, server_default="manual"),
        sa.Column("proposal_id", sa.String(36), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_author_brand_field_meta_field", "author_brand_field_meta", ["field"])

    op.create_table(
        "brand_learning_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("trigger", sa.String(20), nullable=False, server_default="manual"),
        sa.Column("platform", sa.String(20), nullable=False, server_default=""),
        sa.Column("article_type", sa.String(32), nullable=False, server_default=""),
        sa.Column("articles_analyzed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("proposals_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("proposals_updated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("proposals_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("article_ids", sa.JSON(), nullable=False),
        sa.Column("highlights", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("brand_learning_runs")
    op.drop_index("ix_author_brand_field_meta_field", table_name="author_brand_field_meta")
    op.drop_table("author_brand_field_meta")
    op.drop_table("author_brand_revisions")
    op.drop_index("ix_author_brand_proposals_run_id", table_name="author_brand_proposals")
    op.drop_index("ix_author_brand_proposals_status", table_name="author_brand_proposals")
    op.drop_index("ix_author_brand_proposals_fingerprint", table_name="author_brand_proposals")
    op.drop_index("ix_author_brand_proposals_field", table_name="author_brand_proposals")
    op.drop_index("ix_author_brand_proposals_kind", table_name="author_brand_proposals")
    op.drop_table("author_brand_proposals")
