"""文章管理与内容资产中心（Prompt 06）：分类/标签/关联/发布状态 + 旧数据迁移。

Revision ID: 0014_article_management
Revises: 0013_publish_consistency
Create Date: 2026-12-15
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0014_article_management"
down_revision: str | None = "0013_publish_consistency"
branch_labels: str | None = None
depends_on: str | None = None


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _publication_status(export_status: str | None) -> str:
    mapping = {
        "SUCCESS": "published",
        "PARTIAL_SUCCESS": "partial",
        "FAILED": "failed",
        "UNKNOWN": "unknown",
        "PENDING": "pending",
        "PUBLISHING": "pending",
    }
    return mapping.get(str(export_status or ""), "pending")


def upgrade() -> None:
    op.create_table(
        "article_categories",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("color", sa.String(16), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("name", name="uq_article_categories_name"),
    )
    op.create_index("ix_article_categories_name", "article_categories", ["name"])

    op.create_table(
        "article_tags",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("color", sa.String(16), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("name", name="uq_article_tags_name"),
    )
    op.create_index("ix_article_tags_name", "article_tags", ["name"])

    op.create_table(
        "article_tag_links",
        sa.Column("article_id", sa.String(36), sa.ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tag_id", sa.String(36), sa.ForeignKey("article_tags.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "article_sources",
        sa.Column("article_id", sa.String(36), sa.ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role", sa.String(16), nullable=False, server_default="primary"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "article_trending_topics",
        sa.Column("article_id", sa.String(36), sa.ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("topic_id", sa.String(36), sa.ForeignKey("trending_topics.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "article_github_repos",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("article_id", sa.String(36), sa.ForeignKey("articles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("full_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("url", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("article_id", "full_name", name="uq_article_repo"),
    )
    op.create_index("ix_article_github_repos_article_id", "article_github_repos", ["article_id"])

    op.create_table(
        "article_publications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("article_id", sa.String(36), sa.ForeignKey("articles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("url", sa.Text(), nullable=False, server_default=""),
        sa.Column("version_no", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("last_export_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("article_id", "platform", name="uq_article_publication_platform"),
    )
    op.create_index("ix_article_publications_article_id", "article_publications", ["article_id"])
    op.create_index("ix_article_publications_platform", "article_publications", ["platform"])
    op.create_index("ix_article_publications_status", "article_publications", ["status"])

    with op.batch_alter_table("articles") as batch_op:
        batch_op.add_column(sa.Column("category_id", sa.String(36), nullable=True))
        batch_op.add_column(sa.Column("article_type", sa.String(32), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("publish_platform", sa.String(32), nullable=False, server_default=""))
        batch_op.add_column(
            sa.Column("creation_source", sa.String(24), nullable=False, server_default="manual")
        )
        batch_op.add_column(sa.Column("last_published_at", sa.DateTime(), nullable=True))
        batch_op.create_foreign_key(
            "fk_articles_category_id",
            "article_categories",
            ["category_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_articles_category_id", ["category_id"])
        batch_op.create_index("ix_articles_creation_source", ["creation_source"])
        batch_op.create_index("ix_articles_last_published_at", ["last_published_at"])

    # ---- 旧数据迁移 ----
    bind = op.get_bind()
    now = _now()

    # 1) 旧 articles.tags JSON 数组 → article_tags + article_tag_links
    tag_ids: dict[str, str] = {}
    existing_tags = bind.execute(sa.text("SELECT id, name FROM article_tags")).fetchall()
    for tag_id, name in existing_tags:
        tag_ids[str(name)] = str(tag_id)

    rows = bind.execute(sa.text("SELECT id, tags FROM articles")).fetchall()
    for article_id, raw_tags in rows:
        names: list[str] = []
        try:
            decoded = json.loads(raw_tags or "[]")
        except (TypeError, ValueError):
            decoded = []
        if isinstance(decoded, list):
            for item in decoded[:20]:
                name = str(item or "").strip()[:64]
                if name and name not in names:
                    names.append(name)
        for name in names:
            tag_id = tag_ids.get(name)
            if tag_id is None:
                tag_id = uuid.uuid4().hex
                tag_ids[name] = tag_id
                bind.execute(
                    sa.text(
                        "INSERT INTO article_tags(id, name, color, created_at, updated_at) "
                        "VALUES (:id, :name, '', :created_at, :updated_at)"
                    ),
                    {"id": tag_id, "name": name, "created_at": now, "updated_at": now},
                )
            bind.execute(
                sa.text(
                    "INSERT OR IGNORE INTO article_tag_links(article_id, tag_id, created_at) "
                    "VALUES (:aid, :tid, :created_at)"
                ),
                {"aid": str(article_id), "tid": tag_id, "created_at": now},
            )

    # 2) 旧管线生成文章 → creation_source=pipeline（保留手工文章 manual）
    bind.execute(
        sa.text(
            "UPDATE articles SET creation_source = 'pipeline' "
            "WHERE id IN (SELECT article_id FROM generation_runs WHERE article_id IS NOT NULL)"
        )
    )

    # 3) 旧导出/发布记录 → article_publications 与 last_published_at
    records = bind.execute(
        sa.text(
            "SELECT id, article_id, platform, status, url, target_url, version_no, error_message, created_at "
            "FROM export_records WHERE article_id IS NOT NULL ORDER BY created_at ASC"
        )
    ).fetchall()
    publications: dict[tuple[str, str], str] = {}
    last_published: dict[str, datetime] = {}
    for record in records:
        rec_id, article_id, platform, status, url, target_url, version_no, err, created_at = record
        article_id = str(article_id)
        platform = (str(platform or "") or "markdown")[:32]
        pub_status = _publication_status(status)
        key = (article_id, platform)
        url_val = str(target_url or url or "")
        if key not in publications:
            pub_id = uuid.uuid4().hex
            publications[key] = pub_id
            bind.execute(
                sa.text(
                    "INSERT INTO article_publications(id, article_id, platform, status, url, version_no, "
                    "error_message, published_at, last_export_id, created_at, updated_at) "
                    "VALUES (:id, :aid, :platform, :status, :url, :version_no, :err, "
                    ":published_at, :rec_id, :created_at, :updated_at)"
                ),
                {
                    "id": pub_id,
                    "aid": article_id,
                    "platform": platform,
                    "status": pub_status,
                    "url": url_val,
                    "version_no": int(version_no or 0),
                    "err": err,
                    "published_at": created_at if pub_status == "published" else None,
                    "rec_id": str(rec_id),
                    "created_at": created_at or now,
                    "updated_at": created_at or now,
                },
            )
        else:
            bind.execute(
                sa.text(
                    "UPDATE article_publications SET status = :status, url = :url, version_no = :version_no, "
                    "error_message = :err, published_at = :published_at, last_export_id = :rec_id, updated_at = :updated_at "
                    "WHERE id = :id"
                ),
                {
                    "id": publications[key],
                    "status": pub_status,
                    "url": url_val,
                    "version_no": int(version_no or 0),
                    "err": err,
                    "published_at": created_at if pub_status == "published" else None,
                    "rec_id": str(rec_id),
                    "updated_at": created_at or now,
                },
            )
        if pub_status == "published" and created_at is not None:
            prev = last_published.get(article_id)
            if prev is None or created_at > prev:
                last_published[article_id] = created_at
    for article_id, published_at in last_published.items():
        bind.execute(
            sa.text("UPDATE articles SET last_published_at = :published_at WHERE id = :aid"),
            {"published_at": published_at, "aid": article_id},
        )

    # 4) 重建 FTS 索引：迁移后的旧文章与新标签立即可检索
    from mediaflow.db.fts import normalize_for_storage

    tag_name_by_id = {tag_id: name for name, tag_id in tag_ids.items()}
    article_tag_map: dict[str, list[str]] = {}
    for aid, tid in bind.execute(
        sa.text("SELECT article_id, tag_id FROM article_tag_links")
    ).fetchall():
        name = tag_name_by_id.get(str(tid))
        if name:
            article_tag_map.setdefault(str(aid), []).append(name)
    bind.execute(sa.text("DELETE FROM articles_fts"))
    for aid, title, content in bind.execute(
        sa.text("SELECT id, title, content FROM articles")
    ).fetchall():
        names = article_tag_map.get(str(aid), [])
        bind.execute(
            sa.text(
                "INSERT INTO articles_fts(article_id, title, content, tags) "
                "VALUES (:aid, :title, :content, :tags)"
            ),
            {
                "aid": str(aid),
                "title": normalize_for_storage(str(title or "")),
                "content": normalize_for_storage(str(content or "")),
                "tags": normalize_for_storage(" ".join(names)),
            },
        )


def downgrade() -> None:
    with op.batch_alter_table("articles") as batch_op:
        batch_op.drop_index("ix_articles_last_published_at")
        batch_op.drop_index("ix_articles_creation_source")
        batch_op.drop_index("ix_articles_category_id")
        batch_op.drop_constraint("fk_articles_category_id", type_="foreignkey")
        batch_op.drop_column("last_published_at")
        batch_op.drop_column("creation_source")
        batch_op.drop_column("publish_platform")
        batch_op.drop_column("article_type")
        batch_op.drop_column("category_id")
    op.drop_index("ix_article_publications_status", table_name="article_publications")
    op.drop_index("ix_article_publications_platform", table_name="article_publications")
    op.drop_index("ix_article_publications_article_id", table_name="article_publications")
    op.drop_table("article_publications")
    op.drop_index("ix_article_github_repos_article_id", table_name="article_github_repos")
    op.drop_table("article_github_repos")
    op.drop_table("article_trending_topics")
    op.drop_table("article_sources")
    op.drop_table("article_tag_links")
    op.drop_index("ix_article_tags_name", table_name="article_tags")
    op.drop_table("article_tags")
    op.drop_index("ix_article_categories_name", table_name="article_categories")
    op.drop_table("article_categories")
