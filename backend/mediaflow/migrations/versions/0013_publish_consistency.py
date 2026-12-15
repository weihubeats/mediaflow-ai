"""X/Twitter 发布一致性（Prompt 05）：发布请求、逐条推文状态与版本快照。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0013_publish_consistency"
down_revision: str | None = "0012_style_quality"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "publish_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column(
            "article_id",
            sa.String(36),
            sa.ForeignKey("articles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("article_title", sa.String(255), nullable=False, server_default=""),
        sa.Column("article_version_no", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("article_snapshot", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("platform", sa.String(32), nullable=False, server_default="twitter"),
        sa.Column("mode", sa.String(16), nullable=False, server_default="single"),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("total_tweets", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("root_tweet_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("root_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("options", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_publish_requests_request_id", "publish_requests", ["request_id"], unique=True)
    op.create_index("ix_publish_requests_article_id", "publish_requests", ["article_id"])
    op.create_index("ix_publish_requests_platform", "publish_requests", ["platform"])
    op.create_index("ix_publish_requests_status", "publish_requests", ["status"])

    op.create_table(
        "publish_tweets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "request_pk",
            sa.String(36),
            sa.ForeignKey("publish_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("weighted_length", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_length", sa.Integer(), nullable=False, server_default="280"),
        sa.Column("source", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("platform_tweet_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("platform_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("in_reply_to_tweet_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("request_pk", "position", name="uq_publish_tweet_position"),
    )
    op.create_index("ix_publish_tweets_request_pk", "publish_tweets", ["request_pk"])
    op.create_index("ix_publish_tweets_status", "publish_tweets", ["status"])

    with op.batch_alter_table("export_records") as batch_op:
        batch_op.add_column(sa.Column("publish_request_id", sa.String(36), nullable=True))
        batch_op.create_index("ix_export_records_publish_request_id", ["publish_request_id"])


def downgrade() -> None:
    with op.batch_alter_table("export_records") as batch_op:
        batch_op.drop_index("ix_export_records_publish_request_id")
        batch_op.drop_column("publish_request_id")
    op.drop_index("ix_publish_tweets_status", table_name="publish_tweets")
    op.drop_index("ix_publish_tweets_request_pk", table_name="publish_tweets")
    op.drop_table("publish_tweets")
    op.drop_index("ix_publish_requests_status", table_name="publish_requests")
    op.drop_index("ix_publish_requests_platform", table_name="publish_requests")
    op.drop_index("ix_publish_requests_article_id", table_name="publish_requests")
    op.drop_index("ix_publish_requests_request_id", table_name="publish_requests")
    op.drop_table("publish_requests")
