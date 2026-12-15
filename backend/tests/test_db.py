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


def test_migration_0011_pipeline_reliability_roundtrip(tmp_path):
    """Prompt 03 迁移：upgrade 新增列，downgrade 可逆，再 upgrade 回到 head。"""
    import sqlite3

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from mediaflow.db.engine import MIGRATIONS_DIR

    db = tmp_path / "reliability.db"
    run_migrations(db)

    def _columns(table: str) -> set[str]:
        con = sqlite3.connect(db)
        cols = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
        con.close()
        return cols

    stage_cols = _columns("pipeline_stage_runs")
    for name in (
        "provider_name",
        "call_index",
        "item_key",
        "duration_ms",
        "estimated_cost",
        "currency",
        "error_code",
    ):
        assert name in stage_cols, f"缺列: {name}"
    run_cols = _columns("generation_runs")
    for name in ("estimated_cost", "currency", "total_duration_ms", "retry_count"):
        assert name in run_cols, f"缺列: {name}"

    def _config() -> Config:
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db}")
        cfg.attributes["engine"] = create_engine(f"sqlite:///{db}")
        return cfg

    command.downgrade(_config(), "0010_quality_evaluation")
    assert "error_code" not in _columns("pipeline_stage_runs")
    assert "estimated_cost" not in _columns("generation_runs")
    assert "retry_count" not in _columns("generation_runs")

    command.upgrade(_config(), "head")
    assert "error_code" in _columns("pipeline_stage_runs")
    assert "estimated_cost" in _columns("generation_runs")
    assert "retry_count" in _columns("generation_runs")


def test_migration_0012_style_quality_roundtrip(tmp_path):
    """Prompt 04 迁移：规则证据字段 + A/B 试写表，downgrade 可逆。"""
    import sqlite3

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from mediaflow.db.engine import MIGRATIONS_DIR

    db = tmp_path / "style_quality.db"
    run_migrations(db)

    def _columns(table: str) -> set[str]:
        con = sqlite3.connect(db)
        cols = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
        con.close()
        return cols

    def _tables() -> set[str]:
        con = sqlite3.connect(db)
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()
        return names

    rule_cols = _columns("style_rules")
    for name in ("last_confirmed_at", "supporting_examples", "contradicting_examples"):
        assert name in rule_cols, f"缺列: {name}"
    assert "style_ab_tests" in _tables()
    ab_cols = _columns("style_ab_tests")
    for name in ("topic", "plain_text", "styled_text", "comparison", "chosen"):
        assert name in ab_cols, f"缺列: {name}"

    def _config() -> Config:
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db}")
        cfg.attributes["engine"] = create_engine(f"sqlite:///{db}")
        return cfg

    command.downgrade(_config(), "0011_pipeline_reliability")
    assert "supporting_examples" not in _columns("style_rules")
    assert "style_ab_tests" not in _tables()

    command.upgrade(_config(), "head")
    assert "supporting_examples" in _columns("style_rules")
    assert "style_ab_tests" in _tables()
