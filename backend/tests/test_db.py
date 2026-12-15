"""数据库约定：WAL、外键、UUID 主键、迁移幂等。"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from mediaflow.db.engine import create_db_engine, run_migrations
from mediaflow.db.session import make_session_factory


def _uuid_re() -> re.Pattern:
    return re.compile(r"^[0-9a-f]{32}$")


def test_migrations_create_all_tables(tmp_path):
    db = tmp_path / "m.db"
    run_migrations(db)
    import sqlite3

    con = sqlite3.connect(db)
    rows = set(con.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')"))
    names = {r[0] for r in rows}
    con.close()
    for table in ("articles", "article_versions", "assets", "tasks", "task_logs",
                  "trending_topics", "settings", "articles_fts"):
        assert table in names, f"缺表: {table}"


def test_migrations_idempotent(tmp_path):
    db = tmp_path / "m.db"
    run_migrations(db)
    run_migrations(db)  # 二次执行不抛错


def test_journal_mode_is_wal(tmp_path):
    import asyncio

    db = tmp_path / "wal.db"
    run_migrations(db)
    engine = create_db_engine(db)

    async def _check():
        async with engine.connect() as conn:
            mode = (await conn.execute(text("PRAGMA journal_mode"))).scalar()
            fk = (await conn.execute(text("PRAGMA foreign_keys"))).scalar()
            busy = (await conn.execute(text("PRAGMA busy_timeout"))).scalar()
        assert str(mode).lower() == "wal"
        assert fk == 1
        assert busy == 5000

    asyncio.run(_check())
    asyncio.run(engine.dispose())


async def test_uuid_pk_and_fk_enforced(tmp_path):
    db = tmp_path / "fk.db"
    run_migrations(db)
    engine = create_db_engine(db)
    factory = make_session_factory(engine)

    from mediaflow.models.article import Article
    from mediaflow.models.asset import Asset

    async with factory() as session:
        article = Article(title="FK 测试")
        session.add(article)
        await session.commit()
        assert _uuid_re().match(article.id)

    # 外键：assets.article_id 引用不存在的文章应被拒绝
    async with factory() as session:
        asset = Asset(article_id="deadbeef" * 4, relative_path="images/x.png")
        session.add(asset)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

    # 级联删除：删文章连版本一起删
    from mediaflow.models.article import ArticleVersion

    async with factory() as session:
        article = Article(title="级联")
        session.add(article)
        await session.flush()
        session.add(ArticleVersion(article_id=article.id, version_no=1, title="t", content="c"))
        await session.commit()
        article_id = article.id

    async with factory() as session:
        await session.execute(text("DELETE FROM articles WHERE id = :i"), {"i": article_id})
        await session.commit()
        left = (await session.execute(
            text("SELECT COUNT(*) FROM article_versions WHERE article_id = :i"), {"i": article_id}
        )).scalar_one()
        assert left == 0

    await engine.dispose()


def test_migration_adds_trending_intel_columns(tmp_path):
    import sqlite3

    db = tmp_path / "trending.db"
    run_migrations(db)
    con = sqlite3.connect(db)
    columns = {row[1] for row in con.execute("PRAGMA table_info(trending_topics)")}
    con.close()
    for name in (
        "category",
        "language",
        "source_metadata",
        "hot_score",
        "published_at",
        "status",
        "ai_summary",
        "ai_analysis",
        "relevance_score",
    ):
        assert name in columns, f"缺列: {name}"
