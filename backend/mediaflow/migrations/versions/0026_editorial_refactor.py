"""Editorial Planning 与 Article Type 重构：任务账本字段与旧 Prompt 清理。

- generation_jobs.goal -> article_type（7 种新文章类型）；
- generation_jobs.instruction -> custom_instruction（对齐创作配置字段）；
- 旧 gen_* Prompt 覆盖与新 Schema 不兼容：删除旧覆盖，让新版 Editorial Prompt 文件基线生效。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0026_editorial_refactor"
down_revision: str | None = "0025_generation_architecture"
branch_labels: str | None = None
depends_on: str | None = None

_OLD_GOAL_TO_TYPE = {
    "technical_deep_dive": "deep_analysis",
    "tutorial": "technical_tutorial",
    "opinion": "news_commentary",
    "news_brief": "news_commentary",
}


def upgrade() -> None:
    op.alter_column(
        "generation_jobs",
        "goal",
        new_column_name="article_type",
        existing_type=sa.String(32),
        existing_nullable=False,
        existing_server_default="project_recommendation",
    )
    op.alter_column(
        "generation_jobs",
        "instruction",
        new_column_name="custom_instruction",
        existing_type=sa.Text(),
        existing_nullable=False,
        existing_server_default="",
    )
    for old, new in _OLD_GOAL_TO_TYPE.items():
        op.execute(
            sa.text(
                "UPDATE generation_jobs SET article_type = :new WHERE article_type = :old"
            ).bindparams(new=new, old=old)
        )
    op.execute(
        sa.text("DELETE FROM prompt_templates WHERE key LIKE 'gen\\_%' ESCAPE '\\'")
    )


def downgrade() -> None:
    op.alter_column(
        "generation_jobs",
        "article_type",
        new_column_name="goal",
        existing_type=sa.String(32),
        existing_nullable=False,
        existing_server_default="project_recommendation",
    )
    op.alter_column(
        "generation_jobs",
        "custom_instruction",
        new_column_name="instruction",
        existing_type=sa.Text(),
        existing_nullable=False,
        existing_server_default="",
    )
