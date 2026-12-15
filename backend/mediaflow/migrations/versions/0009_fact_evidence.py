"""事实证据链表：事实核验状态、证据定位（文件/行号/commit）、冲突与人工标记。"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0009_fact_evidence"
down_revision: str | None = "0008_publish_center"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "fact_evidences",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "run_id",
            sa.String(36),
            sa.ForeignKey("generation_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("fact_id", sa.String(64), nullable=False),
        sa.Column("fact_text", sa.Text(), nullable=False),
        sa.Column("fact_type", sa.String(32), nullable=False, server_default="claim"),
        sa.Column("source_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("source_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_title", sa.String(255), nullable=False, server_default=""),
        sa.Column("source_location", sa.String(255), nullable=False, server_default=""),
        sa.Column("source_excerpt", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_file_path", sa.String(255), nullable=False, server_default=""),
        sa.Column("source_line_start", sa.Integer(), nullable=True),
        sa.Column("source_line_end", sa.Integer(), nullable=True),
        sa.Column("evidence_type", sa.String(32), nullable=False, server_default="MANUAL_INPUT"),
        sa.Column("commit_sha", sa.String(64), nullable=False, server_default=""),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "verification_status",
            sa.String(32),
            nullable=False,
            server_default="UNVERIFIED",
        ),
        sa.Column("verification_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("supporting_sources", sa.JSON(), nullable=False),
        sa.Column("conflicts", sa.JSON(), nullable=False),
        sa.Column("manual_override", sa.String(16), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("run_id", "fact_id", name="uq_fact_evidences_run_fact"),
    )
    op.create_index("ix_fact_evidences_run_id", "fact_evidences", ["run_id"])
    op.create_index("ix_fact_evidences_fact_id", "fact_evidences", ["fact_id"])
    op.create_index("ix_fact_evidences_verification_status", "fact_evidences", ["verification_status"])


def downgrade() -> None:
    op.drop_index("ix_fact_evidences_verification_status", table_name="fact_evidences")
    op.drop_index("ix_fact_evidences_fact_id", table_name="fact_evidences")
    op.drop_index("ix_fact_evidences_run_id", table_name="fact_evidences")
    op.drop_table("fact_evidences")
