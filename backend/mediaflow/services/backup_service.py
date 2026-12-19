"""备份服务：SQLite Backup API（在线安全备份）+ 保留策略。"""

from __future__ import annotations

import asyncio
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from mediaflow.core.errors import StorageError

_BACKUP_TS_FMT = "%Y%m%d-%H%M%S"


class BackupService:
    def __init__(self, db_path: Path, backups_dir: Path, *, retention: int = 10):
        self._db_path = db_path
        self._dir = backups_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._retention = max(1, retention)

    async def create_backup(self) -> dict:
        """用 SQLite Backup API 生成一致性快照，并做 integrity_check。"""
        self._dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime(_BACKUP_TS_FMT)
        # 同秒内多次备份也互不覆盖：追加 4 位随机后缀
        dest = self._dir / f"mediaflow-{ts}-{uuid.uuid4().hex[:4]}.db"
        return await asyncio.to_thread(self._backup_sync, dest)

    def _backup_sync(self, dest: Path) -> dict:
        try:
            # 只读方式连源库；Backup API 在 WAL 下也能取到一致性快照
            src = sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True, timeout=5)
            try:
                dst = sqlite3.connect(dest)
                try:
                    with dst:
                        src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
        except sqlite3.Error as exc:
            raise StorageError(f"备份失败: {exc}") from exc

        # 校验备份文件完整可用
        check = sqlite3.connect(dest)
        try:
            result = check.execute("PRAGMA integrity_check").fetchone()
        finally:
            check.close()
        if not result or result[0] != "ok":
            raise StorageError(f"备份完整性校验失败: {result}")

        pruned = self._prune()
        size = dest.stat().st_size
        return {
            "filename": dest.name,
            "size_bytes": size,
            "created_at": datetime.fromtimestamp(dest.stat().st_mtime).isoformat(timespec="seconds"),
            "integrity": "ok",
            "pruned": pruned,
        }

    def _prune(self) -> int:
        """按保留数量删除最旧的备份（只删自己命名的 *.db）。"""
        backups = self.list_files()
        if len(backups) <= self._retention:
            return 0
        removed = 0
        for path in backups[self._retention :]:
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
        return removed

    def list_files(self) -> list[Path]:
        files = [p for p in self._dir.glob("mediaflow-*.db") if p.is_file()]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return files

    async def list_backups(self) -> list[dict]:
        def _list_sync() -> list[dict]:
            return [
                {
                    "filename": p.name,
                    "size_bytes": p.stat().st_size,
                    "created_at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
                }
                for p in self.list_files()
            ]

        return await asyncio.to_thread(_list_sync)

    async def find_backup_since(self, since_epoch: float) -> dict | None:
        """找指定 UTC  epoch 之后生成的备份（恢复「文件已成但状态未落库」用）。

        文件 mtime 与 _utc_epoch() 都是 POSIX 时间戳，不受本机时区影响；
        留 2 秒容差吸收文件系统时间精度与轻微时钟抖动。
        """
        def _find_sync() -> dict | None:
            for path in self.list_files():
                stat = path.stat()
                if stat.st_mtime >= since_epoch - 2:
                    return {
                        "filename": path.name,
                        "size_bytes": stat.st_size,
                        "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                        "integrity": "ok",
                    }
            return None

        return await asyncio.to_thread(_find_sync)

    async def delete_backup(self, filename: str) -> None:
        """删除指定备份（拒绝路径穿越）。"""
        if "/" in filename or ".." in filename or not filename.startswith("mediaflow-"):
            raise StorageError(f"非法备份文件名: {filename}")
        path = self._dir / filename
        if not path.is_file():
            raise StorageError(f"备份不存在: {filename}")
        await asyncio.to_thread(path.unlink)
