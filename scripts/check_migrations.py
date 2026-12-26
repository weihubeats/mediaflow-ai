#!/usr/bin/env python3
"""CI 迁移门禁：确定性地验证 Alembic 迁移链与空库建表，不依赖 autogenerate 漂移检测。

为什么不用 ``alembic check``：本项目大量使用 SQLite FTS5 虚拟表，autogenerate
会把 FTS 影子表（*_fts_data/_content/...）误报为漂移，导致误红。这里改为验证
真正影响「空库能否启动」的确定性事实：

1. 迁移脚本恰好一个 head，且每条 revision 的 down_revision 都存在（链完整、无分叉）；
2. 全新空库执行 ``run_migrations`` 能升到 head；
3. 重复执行幂等（不报错、仍在同一版本）；
4. Base.metadata 中的每张业务表都真实存在于迁移后的库（FTS 影子表除外）；
5. 关键业务表存在且 alembic_version 指向 head。

用法（在 backend/ 目录或配置 PYTHONPATH 指向 backend）：
    python scripts/check_migrations.py
退出码 0 表示通过，非 0 表示失败（CI 会据此判红）。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from mediaflow import models  # noqa: F401  注册全部表到 metadata
from mediaflow.db.base import Base
from mediaflow.db.engine import MIGRATIONS_DIR, run_migrations
from sqlalchemy import create_engine, inspect, text

# FTS5 虚拟表会带 4~5 张影子表，它们由 CREATE VIRTUAL TABLE 隐式创建，不在 metadata 中逐表声明
_FTS_SUFFIXES = ("_fts", "_fts_data", "_fts_index", "_fts_content", "_fts_docsize", "_fts_config", "_fts_idx")
# 迁移链生成、但不属于业务模型的元数据表由 alembic 自建，单独允许
_EXTRA_TABLES = {"alembic_version"}

# 启动即被读写的关键表，缺一即视为迁移不完整
_CRITICAL_TABLES = {"settings", "tasks", "generation_jobs", "generation_stage_runs", "articles", "sources", "assets", "briefs"}


def fail(msg: str) -> None:
    print(f"[migrations] FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def build_config(db_path: Path) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def check_revision_chain() -> str:
    """迁移链完整且单一 head，返回 head revision。"""
    script = ScriptDirectory.from_config(build_config(Path("unused.db")))
    heads = script.get_heads()
    if len(heads) != 1:
        fail(f"期望恰好 1 个 head，实际 {len(heads)} 个：{heads}（存在分叉或未合并分支）")
    revisions = list(script.walk_revisions())
    known = {rev.revision for rev in revisions}
    for rev in revisions:
        down = rev.down_revision
        if down is None:
            continue  # base
        downs = down if isinstance(down, tuple) else (down,)
        for d in downs:
            if d not in known:
                fail(f"revision {rev.revision} 的 down_revision={d} 不存在（迁移链断裂）")
    print(f"[migrations] 迁移链完整：{len(revisions)} 个 revision，head={heads[0]}")
    return heads[0]


def check_fresh_db(head: str) -> None:
    """空库迁移 + 幂等 + 表齐全 + 版本到 head。"""
    base = Path(tempfile.mkdtemp(prefix="mf-ci-migrations-"))
    try:
        db_path = base / "fresh.db"
        run_migrations(db_path)
        run_migrations(db_path)  # 幂等：二次执行不应抛错

        engine = create_engine(f"sqlite:///{db_path}")
        try:
            actual = set(inspect(engine).get_table_names())
            with engine.connect() as conn:
                version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        finally:
            engine.dispose()

        if version != head:
            fail(f"alembic_version={version}，期望 head={head}")

        # metadata 中的业务表必须都在（FTS 影子表由虚拟表隐式创建，不逐一核对）
        expected = {
            name for name in Base.metadata.tables if not name.endswith(_FTS_SUFFIXES)
        }
        missing = sorted(expected - actual)
        if missing:
            fail(f"迁移后缺少模型表：{missing}")

        missing_critical = sorted(_CRITICAL_TABLES - actual)
        if missing_critical:
            fail(f"迁移后缺少关键业务表：{missing_critical}")

        extra = sorted(actual - expected - _EXTRA_TABLES)
        # FTS 影子表虽不在 metadata 逐表声明，但允许存在（不能因此判失败）

        print(
            f"[migrations] 空库迁移通过：{len(actual)} 张表 / {len(expected)} 张模型表齐全 / "
            f"幂等 / alembic_version={version}"
        )
        if extra:
            print(f"[migrations] 提示：库中存在 {len(extra)} 张非模型表（FTS 影子表等，属正常）")
    finally:
        # 临时目录交给系统回收；CI 生命周期结束即清理
        pass


def main() -> None:
    print(f"[migrations] 检查迁移目录：{MIGRATIONS_DIR}")
    head = check_revision_chain()
    check_fresh_db(head)
    print("[migrations] PASS")


if __name__ == "__main__":
    main()
