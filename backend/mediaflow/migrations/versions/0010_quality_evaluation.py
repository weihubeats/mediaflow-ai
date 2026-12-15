"""文章质量评估报告表：评估结果、选择性修订与版本轨迹。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0010_quality_evaluation"
down_revision: str | None = "0009_fact_evidence"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "quality_reports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "article_id",
            sa.String(36),
            sa.ForeignKey("articles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_id", sa.String(36), nullable=True),
        sa.Column("parent_report_id", sa.String(36), nullable=True),
        sa.Column("round", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("revision_depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="EVALUATED"),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.Column("overall_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("grade", sa.String(4), nullable=False, server_default=""),
        sa.Column("content_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("base_content_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("version_no", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("selected_issue_ids", sa.JSON(), nullable=True),
        sa.Column("revised_content", sa.Text(), nullable=True),
        sa.Column("diff", sa.JSON(), nullable=True),
        sa.Column("fact_check", sa.JSON(), nullable=True),
        sa.Column("score_delta", sa.Float(), nullable=True),
        sa.Column("original_version_no", sa.Integer(), nullable=True),
        sa.Column("result_version_no", sa.Integer(), nullable=True),
        sa.Column("model", sa.String(100), nullable=False, server_default=""),
        sa.Column("provider_name", sa.String(32), nullable=False, server_default=""),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_quality_reports_article_id", "quality_reports", ["article_id"])
    op.create_index("ix_quality_reports_run_id", "quality_reports", ["run_id"])
    op.create_index("ix_quality_reports_parent_report_id", "quality_reports", ["parent_report_id"])
    op.create_index("ix_quality_reports_status", "quality_reports", ["status"])


def downgrade() -> None:
    op.drop_index("ix_quality_reports_status", table_name="quality_reports")
    op.drop_index("ix_quality_reports_parent_report_id", table_name="quality_reports")
    op.drop_index("ix_quality_reports_run_id", table_name="quality_reports")
    op.drop_index("ix_quality_reports_article_id", table_name="quality_reports")
    op.drop_table("quality_reports")
