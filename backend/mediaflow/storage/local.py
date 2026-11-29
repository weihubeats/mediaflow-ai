"""本地文件系统 StorageProvider 实现。"""

from __future__ import annotations

import mimetypes
import os
import tempfile
from datetime import datetime
from pathlib import Path

from mediaflow.core.errors import NotFoundError, StorageError, ValidationError
from mediaflow.storage.base import StorageMetadata, StorageProvider


def validate_key(key: str) -> str:
    """规范化并校验相对存储路径：禁止绝对路径、禁止 ..、压平冗余分隔符。"""
    if not key or not key.strip():
        raise ValidationError("存储 key 不能为空")
    key = key.strip()
    if key.startswith("/") or "\\" in key:
        raise ValidationError(f"非法存储 key: {key!r}（禁止绝对路径）")
    parts = []
    for part in Path(key).parts:
        if part in ("", ".", ".."):
            raise ValidationError(f"非法存储 key: {key!r}（禁止 .. 与空段）")
        parts.append(part)
    return "/".join(parts)


class LocalStorageProvider(StorageProvider):
    """数据目录 storage/ 下的本地实现。"""

    def __init__(self, root: Path):
        self._root = root
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    def _path(self, key: str) -> Path:
        normalized = validate_key(key)
        path = (self._root / normalized).resolve()
        # 双保险：resolve 后仍必须落在 root 内
        try:
            path.relative_to(self._root.resolve())
        except ValueError as exc:
            raise ValidationError(f"非法存储 key: {key!r}") from exc
        return path

    async def save(self, key: str, data: bytes) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            # 先写临时文件再原子替换，避免半截文件
            fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.name)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                os.replace(tmp_path, path)
            finally:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
        except OSError as exc:
            raise StorageError(f"写入存储失败: {key}: {exc}") from exc
        return validate_key(key)

    async def read(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return path.read_bytes()
        except FileNotFoundError as exc:
            raise NotFoundError(f"存储对象不存在: {key}") from exc
        except OSError as exc:
            raise StorageError(f"读取存储失败: {key}: {exc}") from exc

    async def delete(self, key: str) -> None:
        path = self._path(key)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            raise StorageError(f"删除存储失败: {key}: {exc}") from exc

    async def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def get_url(self, key: str) -> str:
        normalized = validate_key(key)
        return f"/files/{normalized}"

    async def get_metadata(self, key: str) -> StorageMetadata:
        path = self._path(key)
        try:
            stat = path.stat()
        except FileNotFoundError as exc:
            raise NotFoundError(f"存储对象不存在: {key}") from exc
        mime = mimetypes.guess_type(path.name)[0]
        return StorageMetadata(
            key=validate_key(key),
            size_bytes=stat.st_size,
            modified_at=datetime.fromtimestamp(stat.st_mtime),
            mime=mime,
        )

    def resolve(self, key: str) -> Path:
        return self._path(key)
