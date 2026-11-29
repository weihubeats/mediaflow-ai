"""SQLite 异步引擎：WAL、外键、busy_timeout 统一在连接事件里设置。

同时提供程序化 Alembic 迁移入口（启动时自动 upgrade head）。
"""

from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

logger = logging.getLogger(__name__)

# 迁移脚本随包分发
MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def create_db_engine(db_path: Path, *, busy_timeout_ms: int = 5000) -> AsyncEngine:
    """创建 SQLite async 引擎，并在每个连接上设置 PRAGMA。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite+aiosqlite:///{db_path}"
    engine = create_async_engine(
        url,
        connect_args={"timeout": busy_timeout_ms / 1000.0},
        pool_pre_ping=True,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

    return engine


def run_migrations(db_path: Path, *, busy_timeout_ms: int = 5000) -> None:
    """用 Alembic（同步引擎）把数据库升到最新版本；幂等。"""
    from sqlalchemy import create_engine  # 局部导入：迁移用同步引擎

    db_path.parent.mkdir(parents=True, exist_ok=True)
    sync_engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"timeout": busy_timeout_ms / 1000.0},
    )

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    cfg.attributes["engine"] = sync_engine

    try:
        command.upgrade(cfg, "head")
        logger.info("Alembic 迁移完成: %s", db_path)
    finally:
        sync_engine.dispose()
