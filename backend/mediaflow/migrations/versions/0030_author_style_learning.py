"""作者风格学习：人工终稿样本、学习规则与规则版本历史。

- style_learning_samples：保存 AI 原稿/人工终稿/原始 Run/文章类型/平台/确认状态/差异分析；
- learned_style_rules：从确认终稿学习到的作者风格规则（learned_rule/category/confidence/
  sample_count/source_samples/status/created_at/updated_at 等）；
- learned_style_rule_versions：规则每次创建/编辑/批准/停用的版本快照。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0030_author_style_learning"
down_revision: str | None = "0029_generation_config_snapshot"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "style_learning_samples",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "article_id",
            sa.String(36),
            sa.ForeignKey("articles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("run_id", sa.String(36), nullable=True),
        sa.Column("article_type", sa.String(32), nullable=False, server_default=""),
        sa.Column("platform", sa.String(32), nullable=False, server_default=""),
        sa.Column("ai_title", sa.String(255), nullable=False, server_default=""),
        sa.Column("final_title", sa.String(255), nullable=False, server_default=""),
        sa.Column("ai_content", sa.Text(), nullable=False, server_default=""),
        sa.Column("final_content", sa.Text(), nullable=False, server_default=""),
        sa.Column("diff_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("analysis", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("confirmed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("modified_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_style_learning_samples_article_id", "style_learning_samples", ["article_id"]
    )
    op.create_index("ix_style_learning_samples_run_id", "style_learning_samples", ["run_id"])
    op.create_index(
        "ix_style_learning_samples_article_type", "style_learning_samples", ["article_type"]
    )
    op.create_index("ix_style_learning_samples_platform", "style_learning_samples", ["platform"])
    op.create_index("ix_style_learning_samples_confirmed", "style_learning_samples", ["confirmed"])

    op.create_table(
        "learned_style_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("field", sa.String(64), nullable=False, server_default=""),
        sa.Column("category", sa.String(64), nullable=False, server_default=""),
        sa.Column("label", sa.String(100), nullable=False, server_default=""),
        sa.Column("article_type", sa.String(32), nullable=False, server_default=""),
        sa.Column("platform", sa.String(32), nullable=False, server_default=""),
        sa.Column("learned_rule", sa.Text(), nullable=False, server_default=""),
        sa.Column("rule_value", sa.JSON(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence", sa.Text(), nullable=False, server_default=""),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_samples", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(16), nullable=False, server_default="proposed"),
        sa.Column("manually_edited", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("disabled_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_learned_style_rules_field", "learned_style_rules", ["field"])
    op.create_index("ix_learned_style_rules_category", "learned_style_rules", ["category"])
    op.create_index("ix_learned_style_rules_article_type", "learned_style_rules", ["article_type"])
    op.create_index("ix_learned_style_rules_platform", "learned_style_rules", ["platform"])
    op.create_index("ix_learned_style_rules_status", "learned_style_rules", ["status"])

    op.create_table(
        "learned_style_rule_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "rule_id",
            sa.String(36),
            sa.ForeignKey("learned_style_rules.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("action", sa.String(32), nullable=False, server_default="created"),
        sa.Column("snapshot", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("note", sa.String(255), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(32), nullable=False, server_default="system"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_learned_style_rule_versions_rule_id", "learned_style_rule_versions", ["rule_id"]
    )


def downgrade() -> None:
    op.drop_table("learned_style_rule_versions")
    op.drop_table("learned_style_rules")
    op.drop_table("style_learning_samples")
