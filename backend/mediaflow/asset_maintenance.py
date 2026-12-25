"""历史图片资产一次性整理：回填 content_hash、按分类/项目迁移路径、合并重复文件。

默认 dry-run 只输出计划，不改动任何数据；`--apply` 前会自动备份 storage 与数据库。
所有文件访问经 StorageProvider，数据库操作按短事务提交。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from mediaflow.config import Settings
from mediaflow.db.engine import create_db_engine
from mediaflow.db.fts import sync_article_fts
from mediaflow.services.article_service import load_tags
from mediaflow.services.asset_service import _safe_project_segment
from mediaflow.storage.base import StorageProvider
from mediaflow.storage.local import LocalStorageProvider

_REFERENCE_TABLES = (
    ("articles", "content", "id"),
    ("article_versions", "content", "article_id"),
    ("generation_stage_runs", "output", None),
)


@dataclass(frozen=True)
class DedupAction:
    kind: str  # move / remove
    asset_id: str
    old_path: str
    new_path: str
    content_hash: str
    reason: str


@dataclass(frozen=True)
class DedupPlan:
    actions: list[DedupAction]
    replacements: dict[str, str]  # 旧相对路径 -> 规范相对路径
    groups: dict[str, list[str]]  # content_hash -> asset_id 列表
    missing: list[tuple[str, str]]  # 文件缺失的 (asset_id, relative_path)


def _as_datetime(value: datetime | str | None) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            pass
    return datetime.utcnow()


def _target_path(
    *,
    ext: str,
    content_hash: str,
    category: str,
    source_id: str | None,
    created_at: datetime | str | None,
) -> str:
    stamp = _as_datetime(created_at)
    digest = content_hash[:16]
    if category == "auto":
        project = _safe_project_segment(source_id)
        return f"images/auto/{project}/{stamp:%Y/%m}/{digest}.{ext}"
    return f"images/manual/{stamp:%Y/%m}/{digest}.{ext}"


async def build_dedup_plan(
    session_factory: async_sessionmaker,
    storage: StorageProvider,
) -> DedupPlan:
    """扫描全部 Asset，计算内容哈希并生成按分类/项目归档与去重计划。"""
    async with session_factory() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT id, category, source_id, relative_path, created_at "
                    "FROM assets ORDER BY created_at ASC, id ASC"
                )
            )
        ).all()

    groups: dict[str, list[tuple[str, str, str, str | None, datetime | None, str]]] = {}
    missing: list[tuple[str, str]] = []
    for asset_id, category, source_id, relative_path, created_at in rows:
        if not await storage.exists(relative_path):
            missing.append((asset_id, relative_path))
            continue
        data = await storage.read(relative_path)
        digest = hashlib.sha256(data).hexdigest()
        ext = relative_path.rsplit(".", 1)[-1].lower() if "." in relative_path else "bin"
        groups.setdefault(digest, []).append(
            (asset_id, category or "manual", source_id, relative_path, created_at, ext)
        )

    actions: list[DedupAction] = []
    replacements: dict[str, str] = {}
    grouped_ids: dict[str, list[str]] = {}
    for digest, members in groups.items():
        grouped_ids[digest] = [m[0] for m in members]
        # 规范资产优先选已经落在目标路径上的，否则选最早的一条；分类优先 auto（与 source 关联）
        def target_of(member, *, _digest: str = digest) -> str:  # noqa: ANN001
            return _target_path(
                ext=member[5],
                content_hash=_digest,
                category=member[1],
                source_id=member[2],
                created_at=member[4],
            )
        canonical = next((m for m in members if m[3] == target_of(m)), None)
        if canonical is None:
            canonical = next((m for m in members if m[1] == "auto"), members[0])
        canonical_path = target_of(canonical)
        for member in members:
            asset_id, _category, _source_id, old_path, _created_at, _ext = member
            replacements[old_path] = canonical_path
            if asset_id == canonical[0]:
                if old_path != canonical_path:
                    actions.append(
                        DedupAction(
                            "move", asset_id, old_path, canonical_path, digest,
                            "按分类/项目与内容哈希归档",
                        )
                    )
            else:
                actions.append(
                    DedupAction("remove", asset_id, old_path, canonical_path, digest, "内容重复")
                )
    return DedupPlan(actions, replacements, grouped_ids, missing)


async def apply_dedup_plan(
    plan: DedupPlan,
    session_factory: async_sessionmaker,
    storage: StorageProvider,
) -> dict[str, int]:
    """执行整理计划：先写新文件、再短事务改库与引用、最后删旧文件。"""
    moved = 0
    removed = 0
    obsolete_paths: list[str] = []

    for action in plan.actions:
        if action.kind == "move":
            data = await storage.read(action.old_path)
            await storage.save(action.new_path, data)
            async with session_factory() as session:
                await session.execute(
                    text(
                        "UPDATE assets SET content_hash = :digest, relative_path = :path, "
                        "filename = :filename WHERE id = :id"
                    ),
                    {
                        "digest": action.content_hash,
                        "path": action.new_path,
                        "filename": action.new_path.rsplit("/", 1)[-1],
                        "id": action.asset_id,
                    },
                )
                await session.commit()
            obsolete_paths.append(action.old_path)
            moved += 1
        else:
            async with session_factory() as session:
                await session.execute(
                    text("DELETE FROM assets WHERE id = :id"), {"id": action.asset_id}
                )
                await session.commit()
            obsolete_paths.append(action.old_path)
            removed += 1

    # 回填未移动规范资产的内容哈希
    for digest, asset_ids in plan.groups.items():
        canonical_id = next(
            (a.asset_id for a in plan.actions if a.kind == "move" and a.content_hash == digest),
            None,
        )
        if canonical_id is None:
            canonical_id = asset_ids[0]
        async with session_factory() as session:
            await session.execute(
                text("UPDATE assets SET content_hash = :digest WHERE id = :id AND content_hash IS NULL"),
                {"digest": digest, "id": canonical_id},
            )
            await session.commit()

    # 重写正文/版本/阶段产物里的旧本地图片路径，避免删文件后文章裂图
    touched_articles: set[str] = set()
    rewritten = 0
    if plan.replacements:
        for table, column, article_col in _REFERENCE_TABLES:
            async with session_factory() as session:
                rows = (
                    await session.execute(text(f"SELECT rowid, {column}, {article_col or 'NULL'} FROM {table}"))
                    if article_col
                    else await session.execute(text(f"SELECT rowid, {column} FROM {table}"))
                ).all()
                for row in rows:
                    rowid, value = row[0], row[1] or ""
                    updated = value
                    for old_path, new_path in plan.replacements.items():
                        updated = updated.replace(f"/files/{old_path}", f"/files/{new_path}")
                    if updated == value:
                        continue
                    await session.execute(
                        text(f"UPDATE {table} SET {column} = :value WHERE rowid = :rowid"),
                        {"value": updated, "rowid": rowid},
                    )
                    rewritten += 1
                    if table == "articles":
                        touched_articles.add(row[0])
                    elif article_col:
                        touched_articles.add(row[2])
                await session.commit()
        for article_id in touched_articles:
            async with session_factory() as session:
                row = (
                    await session.execute(
                        text("SELECT title, content, tags FROM articles WHERE id = :aid"),
                        {"aid": article_id},
                    )
                ).first()
                if row is None:
                    continue
                await sync_article_fts(
                    session,
                    article_id=article_id,
                    title=row[0] or "",
                    content=row[1] or "",
                    tags=load_tags(row[2]),
                )
                await session.commit()

    for old_path in obsolete_paths:
        if old_path not in plan.replacements.values():
            await storage.delete(old_path)

    return {"moved": moved, "removed": removed, "rewritten_rows": rewritten, "missing": len(plan.missing)}


async def _run(*, apply: bool) -> None:
    settings = Settings()
    settings.ensure_dirs()
    if apply:
        backup = settings.backups_dir / f"asset-dedup-{datetime.utcnow():%Y%m%d-%H%M%S}"
        backup.mkdir(parents=True, exist_ok=True)
        # 用 SQLite 在线备份 API 获取一致快照，避免 WAL 未 checkpoint 导致备份不完整
        src = sqlite3.connect(f"file:{settings.database_path}?mode=ro", uri=True)
        dst = sqlite3.connect(backup / "mediaflow.db")
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        if settings.storage_dir.exists():
            shutil.copytree(settings.storage_dir, backup / "storage")
        print(f"已备份数据库与存储目录到 {backup}")

    engine = create_db_engine(settings.database_path)
    storage = LocalStorageProvider(settings.storage_dir)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        plan = await build_dedup_plan(factory, storage)
        print(f"重复组 {len(plan.groups)} · 归档移动 {sum(a.kind == 'move' for a in plan.actions)}"
              f" · 去重删除 {sum(a.kind == 'remove' for a in plan.actions)} · 缺失文件 {len(plan.missing)}")
        for action in plan.actions:
            print(f"  [{action.kind}] {action.old_path} -> {action.new_path} ({action.reason})")
        if apply:
            result = await apply_dedup_plan(plan, factory, storage)
            print("执行完成:", result)
        else:
            print("dry-run：未改动任何数据。确认后加 --apply 执行。")
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="历史图片资产分类归档与去重")
    parser.add_argument("--apply", action="store_true", help="执行整理（默认只做 dry-run）")
    args = parser.parse_args()
    asyncio.run(_run(apply=args.apply))


if __name__ == "__main__":
    main()
