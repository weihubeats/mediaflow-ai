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


def test_migration_0025_generation_architecture_roundtrip(tmp_path):
    """新架构迁移：建 generation_jobs/generation_stage_runs，删旧表；0024<->0025 可逆。"""
    import sqlite3

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from mediaflow.db.engine import MIGRATIONS_DIR, run_migrations

    db = tmp_path / "generation.db"
    run_migrations(db)

    def _tables() -> set[str]:
        con = sqlite3.connect(db)
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()
        return names

    def _columns(table: str) -> set[str]:
        con = sqlite3.connect(db)
        cols = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
        con.close()
        return cols

    tables = _tables()
    assert {"generation_jobs", "generation_stage_runs", "prompt_templates"} <= tables
    for legacy in ("generation_runs", "pipeline_stage_runs", "quality_reports", "deai_passes", "style_rules"):
        assert legacy not in tables, f"旧表未清理: {legacy}"
    assert {
        "article_type",
        "custom_instruction",
        "config",
        "artifacts",
        "error_code",
        "retry_count",
    } <= _columns("generation_jobs")
    assert {
        "job_id", "stage_key", "attempt", "input_snapshot", "output", "trace",
        "prompt_key", "prompt_version", "prompt_hash", "error_code",
    } <= _columns("generation_stage_runs")

    def _config() -> Config:
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db}")
        cfg.attributes["engine"] = create_engine(f"sqlite:///{db}")
        return cfg

    command.downgrade(_config(), "0024_stage_traceability")
    assert "generation_jobs" not in _tables()
    command.upgrade(_config(), "head")
    assert {"generation_jobs", "generation_stage_runs"} <= _tables()


def test_migration_0026_editorial_refactor_maps_goals_and_clears_gen_prompts(tmp_path):
    """0026：goal->article_type 映射、instruction->custom_instruction、旧 gen_* 覆盖清理。"""
    import sqlite3
    from datetime import UTC, datetime

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from mediaflow.db.engine import MIGRATIONS_DIR, run_migrations

    db = tmp_path / "editorial_refactor.db"
    run_migrations(db)

    def _config() -> Config:
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db}")
        cfg.attributes["engine"] = create_engine(f"sqlite:///{db}")
        return cfg

    command.downgrade(_config(), "0025_generation_architecture")
    now = datetime.now(UTC).replace(tzinfo=None).isoformat(sep=" ")
    con = sqlite3.connect(db)
    for job_id, goal in (
        ("job-1", "technical_deep_dive"),
        ("job-2", "tutorial"),
        ("job-3", "opinion"),
        ("job-4", "project_recommendation"),
    ):
        con.execute(
            "INSERT INTO generation_jobs (id, goal, platform, target_words, source_ids, "
            "config, artifacts, instruction, created_at, updated_at) "
            "VALUES (?, ?, 'wechat', 1500, '[]', '{}', '{}', ?, ?, ?)",
            (job_id, goal, f"要求-{job_id}", now, now),
        )
    con.execute(
        "INSERT INTO prompt_templates (key, content, created_at, updated_at) "
        "VALUES ('gen_angle_planning', '旧模板', ?, ?)",
        (now, now),
    )
    con.execute(
        "INSERT INTO prompt_templates (key, content, created_at, updated_at) "
        "VALUES ('legacy_gen_other', '保留', ?, ?)",
        (now, now),
    )
    con.commit()
    con.close()

    command.upgrade(_config(), "head")
    con = sqlite3.connect(db)
    cols = {row[1] for row in con.execute("PRAGMA table_info(generation_jobs)")}
    assert "article_type" in cols and "custom_instruction" in cols
    assert "goal" not in cols and "instruction" not in cols
    rows = dict(con.execute("SELECT id, article_type FROM generation_jobs"))
    assert rows == {
        "job-1": "deep_analysis",
        "job-2": "technical_tutorial",
        "job-3": "news_commentary",
        "job-4": "project_recommendation",
    }
    instructions = dict(con.execute("SELECT id, custom_instruction FROM generation_jobs"))
    assert instructions["job-1"] == "要求-job-1"
    prompts = {row[0] for row in con.execute("SELECT key FROM prompt_templates")}
    assert "gen_angle_planning" not in prompts
    assert "legacy_gen_other" in prompts
    con.close()
