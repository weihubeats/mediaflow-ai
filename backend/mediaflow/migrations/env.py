"""Alembic 环境：由 mediaflow.db.engine.run_migrations 程序化调用。

engine 通过 ``config.attributes["engine"]`` 注入（同步引擎）；
未注入时回退到 sqlalchemy.url。
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import engine_from_config, pool

from mediaflow import models  # noqa: F401  确保所有模型注册进 metadata
from mediaflow.db.base import Base

target_metadata = Base.metadata


def run_migrations_online() -> None:
    engine = context.config.attributes.get("engine")
    if engine is None:
        section = context.config.get_section(context.config.config_ini_section, {})
        engine = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)

    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # SQLite 改表走 batch 模式
        )
        with context.begin_transaction():
            context.run_migrations()

    engine.dispose()


def run_migrations_offline() -> None:
    context.configure(url=context.config.get_main_option("sqlalchemy.url"), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
