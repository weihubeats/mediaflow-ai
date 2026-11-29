"""健康检查与系统信息。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from mediaflow import __version__
from mediaflow.api.deps import get_container

router = APIRouter(tags=["meta"])


@router.get("/health")
async def health() -> dict:
    """轻量探活：脚本 start.sh/status.sh 用它做就绪判断。"""
    return {"status": "ok", "version": __version__}


@router.get("/system/info")
async def system_info(request: Request) -> dict:
    """系统概览：目录、版本、任务/文章/素材统计。"""
    import sqlite3

    container = get_container(request)
    s = container.settings

    db_size = s.database_path.stat().st_size if s.database_path.exists() else 0
    storage_files = 0
    storage_bytes = 0
    if s.storage_dir.is_dir():
        for p in s.storage_dir.rglob("*"):
            if p.is_file():
                storage_files += 1
                storage_bytes += p.stat().st_size

    articles = assets = topics = 0
    tasks_by_status: dict[str, int] = {}
    if container.session_factory is not None:
        from sqlalchemy import func, select

        from mediaflow.models.article import Article
        from mediaflow.models.asset import Asset
        from mediaflow.models.task import TaskRecord
        from mediaflow.models.topic import TrendingTopic

        async with container.session_factory() as session:
            articles = int((await session.execute(select(func.count()).select_from(Article))).scalar_one())
            assets = int((await session.execute(select(func.count()).select_from(Asset))).scalar_one())
            topics = int((await session.execute(select(func.count()).select_from(TrendingTopic))).scalar_one())
            rows = await session.execute(
                select(TaskRecord.status, func.count()).group_by(TaskRecord.status)
            )
            tasks_by_status = {row[0]: int(row[1]) for row in rows.fetchall()}

    sqlite_version = sqlite3.sqlite_version
    worker = container.worker
    return {
        "version": __version__,
        "python_db": {"engine": "sqlite", "version": sqlite_version},
        "data_home": str(s.data_home),
        "dirs": {
            "database": str(s.database_dir),
            "storage": str(s.storage_dir),
            "logs": str(s.logs_dir),
            "backups": str(s.backups_dir),
            "config": str(s.config_dir),
        },
        "database_size_bytes": db_size,
        "storage": {"files": storage_files, "bytes": storage_bytes},
        "counts": {"articles": articles, "assets": assets, "topics": topics},
        "tasks_by_status": tasks_by_status,
        "worker": {
            "running": worker.running_count if worker else 0,
            "concurrency": s.worker_concurrency,
        },
        "host": s.host,
        "port": s.port,
    }
