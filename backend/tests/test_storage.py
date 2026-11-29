"""存储抽象：相对路径约束、原子写、URL/元数据。"""

from __future__ import annotations

import pytest

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.storage.local import LocalStorageProvider, validate_key


@pytest.fixture()
def storage(tmp_path) -> LocalStorageProvider:
    return LocalStorageProvider(tmp_path / "storage")


async def test_save_read_roundtrip(storage):
    key = await storage.save("images/2026/01/test.png", b"\x89PNG data")
    assert key == "images/2026/01/test.png"
    assert await storage.read(key) == b"\x89PNG data"
    assert await storage.exists(key)


async def test_save_normalizes_key(storage):
    key = await storage.save("images/a/b/", b"x")  # 尾部斜杠等冗余被压平
    assert key == "images/a/b"


async def test_rejects_absolute_and_traversal(storage):
    for bad in ("../escape.png", "a/../../b.png", "", "  "):
        with pytest.raises(ValidationError):
            await storage.save(bad, b"data")
        with pytest.raises(ValidationError):
            await storage.read(bad)
    with pytest.raises(ValidationError):
        await storage.read("/abs/path.png")


async def test_read_missing_raises(storage):
    with pytest.raises(NotFoundError):
        await storage.read("images/ghost.png")


async def test_delete_is_idempotent(storage):
    key = await storage.save("images/del.png", b"x")
    await storage.delete(key)
    assert not await storage.exists(key)
    await storage.delete(key)  # 再次删除静默成功


async def test_get_url_is_relative(storage):
    url = storage.get_url("images/2026/01/abc.png")
    assert url == "/files/images/2026/01/abc.png"
    assert not url.startswith("file:")
    assert "/Users/" not in url  # 不泄露机器绝对路径


async def test_get_metadata(storage):
    await storage.save("images/meta.png", b"1234567890")
    meta = await storage.get_metadata("images/meta.png")
    assert meta.size_bytes == 10
    assert meta.mime == "image/png"


async def test_resolve_stays_inside_root(storage):
    path = storage.resolve("images/ok.png")
    assert str(path).startswith(str(storage.root))
    with pytest.raises(ValidationError):
        storage.resolve("../outside.png")


def test_validate_key_rejects_backslash():
    with pytest.raises(ValidationError):
        validate_key("a\\b.png")
