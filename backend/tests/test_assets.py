"""素材下载：任务化下载、Pillow/SVG 校验、Referer 防盗链、相对路径入库、删除。"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mediaflow.services.asset_service import parse_image_bytes
from mediaflow.sources.ssrf import SafeHttpClient
from tests.conftest import wait_task

_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40"><rect width="120" height="40" fill="red"/></svg>'
_SVG_XSS = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


class _HeaderRecordingServer:
    """本地 HTTP 服务：返回 SVG，并记录每次请求的 Referer。"""

    def __init__(self) -> None:
        self.seen_referers: list[str | None] = []
        self._orig_allow = SafeHttpClient.allow_private_default

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer.seen_referers.append(self.headers.get("Referer"))
                body = _SVG if self.path == "/logo.svg" else _SVG_XSS
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):  # noqa: ANN002
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        SafeHttpClient.allow_private_default = frozenset({"127.0.0.1", "localhost"})
        self._thread.start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        return self

    def __exit__(self, *exc):
        SafeHttpClient.allow_private_default = self._orig_allow
        self._server.shutdown()
        self._server.server_close()


def test_parse_svg_and_reject_script():
    parsed = parse_image_bytes(_SVG)
    assert parsed.format == "SVG" and parsed.ext == "svg"
    assert parsed.mime == "image/svg+xml"
    assert parsed.width == 120 and parsed.height == 40

    from mediaflow.core.errors import ValidationError

    try:
        parse_image_bytes(_SVG_XSS)
    except ValidationError:
        pass
    else:
        raise AssertionError("含脚本的 SVG 应被拒绝")


async def test_download_svg_with_referer(client):
    """防盗链场景：下载 SVG 时透传 Referer，落库为本地 Asset（.svg）。"""
    with _HeaderRecordingServer() as server:
        resp = await client.post("/api/v1/assets/download", json={
            "url": f"{server.url}/logo.svg",
            "referer": "https://blog.example.com/post-1",
        })
        assert resp.status_code == 200
        task = await wait_task(client, resp.json()["id"])
        assert task["status"] == "SUCCESS", task
        assert task["result"]["relative_path"].endswith(".svg")
        assert server.seen_referers and server.seen_referers[-1] == "https://blog.example.com/post-1"

        assets = (await client.get("/api/v1/assets")).json()["items"]
        assert assets[0]["format"] == "SVG"
        assert assets[0]["mime"] == "image/svg+xml"


async def test_download_image_end_to_end(client, image_server, settings):
    resp = await client.post("/api/v1/assets/download", json={
        "url": f"{image_server}/img.png",
    })
    assert resp.status_code == 200
    task_id = resp.json()["id"]

    task = await wait_task(client, task_id)
    assert task["status"] == "SUCCESS", task

    result = task["result"]
    assert result["relative_path"].startswith("images/")
    assert result["relative_path"].endswith(".png")

    assets = (await client.get("/api/v1/assets")).json()
    assert assets["total"] == 1
    asset = assets["items"][0]
    assert asset["relative_path"] == result["relative_path"]
    assert asset["format"] == "PNG"
    assert asset["width"] == 64 and asset["height"] == 48
    assert asset["file_url"].startswith("/files/")

    # 文件内容可经 StorageProvider 读取（不暴露绝对路径）
    file_resp = await client.get(f"/api/v1/assets/{asset['id']}/file")
    assert file_resp.status_code == 200
    assert file_resp.headers["content-type"] == "image/png"

    # /files 直链也可访问
    direct = await client.get(asset["file_url"])
    assert direct.status_code == 200

    # 删除素材：DB 行与存储文件一起删
    await client.delete(f"/api/v1/assets/{asset['id']}")
    assert (await client.get("/api/v1/assets")).json()["total"] == 0
    assert (await client.get(f"/api/v1/assets/{asset['id']}")).status_code == 404


async def test_download_rejects_non_image(client, image_server):
    resp = await client.post("/api/v1/assets/download", json={
        "url": f"{image_server}/text.txt",
    })
    task_id = resp.json()["id"]
    # 容器 Worker 默认 30s 退避：第一次失败后处于待重试态也算验证通过
    task = await wait_task(client, task_id, timeout=3)
    assert task["status"] in ("FAILED", "PENDING")
    assert "图片" in task["last_error"]


async def test_download_invalid_url_rejected(client):
    resp = await client.post("/api/v1/assets/download", json={"url": "ftp://nope"})
    assert resp.status_code == 422
    assert resp.json()["code"] == "validation_error"


async def test_download_unreachable_host_fails_and_retries(client):
    resp = await client.post("/api/v1/assets/download", json={
        "url": "http://127.0.0.1:9/unreachable.png",
    })
    task_id = resp.json()["id"]
    # 第一次尝试失败后进入退避重试（不等到 SUCCESS）
    task = await wait_task(client, task_id, timeout=3)
    assert task["status"] in ("FAILED", "PENDING")
    assert task["attempts"] >= 1


async def test_download_with_article_link(client, image_server):
    created = await client.post("/api/v1/articles", json={"title": "配图文章"})
    aid = created.json()["id"]
    resp = await client.post("/api/v1/assets/download", json={
        "url": f"{image_server}/img.png", "article_id": aid,
    })
    task = await wait_task(client, resp.json()["id"])
    assert task["status"] == "SUCCESS"
    assets = (await client.get("/api/v1/assets", params={"article_id": aid})).json()
    assert assets["total"] == 1
    assert assets["items"][0]["article_id"] == aid


# ---------------------------------------------------------------------------
# 图片下载取消与资源清理
# ---------------------------------------------------------------------------


def _stored_files(storage):
    root = storage.root
    return [path for path in root.rglob("*") if path.is_file()] if root.exists() else []


async def test_download_cancelled_before_request_leaves_no_file(app, image_http_server):
    """下载前已取消：不发请求、不落文件，TaskCancelledError 原样传播。"""
    import pytest

    from mediaflow.services.asset_service import download_and_save_image
    from mediaflow.tasks.context import TaskCancelledError

    storage = app.state.container.storage

    def cancel() -> None:
        raise TaskCancelledError("任务已被用户取消")

    with pytest.raises(TaskCancelledError):
        await download_and_save_image(
            f"{image_http_server.url}/img.png", storage=storage, check_cancel=cancel
        )
    assert image_http_server.requests == []
    assert _stored_files(storage) == []


async def test_download_cancelled_during_request_aborts_and_cleans(
    app, image_http_server, png_bytes
):
    """请求进行中取消：中止连接并快速返回，不留文件。"""
    import threading
    import time

    import pytest

    from mediaflow.services.asset_service import download_and_save_image
    from mediaflow.tasks.context import TaskCancelledError

    storage = app.state.container.storage
    image_http_server.routes["/slow.png"] = {
        "body": png_bytes * 20,
        "ctype": "image/png",
        "chunk_size": 32,
        "chunk_delay": 0.05,
    }
    started = threading.Event()
    image_http_server.on_request = lambda _path: started.set()

    def cancel() -> None:
        if started.is_set():
            raise TaskCancelledError("任务已被用户取消")

    begin = time.monotonic()
    with pytest.raises(TaskCancelledError):
        await download_and_save_image(
            f"{image_http_server.url}/slow.png",
            storage=storage,
            check_cancel=cancel,
            timeout_seconds=10,
        )
    elapsed = time.monotonic() - begin
    assert elapsed < 2.0, f"取消耗时过长：{elapsed:.2f}s"
    assert [req["path"] for req in image_http_server.requests] == ["/slow.png"]
    assert _stored_files(storage) == []


async def test_download_cancelled_after_receive_before_write(
    app, image_http_server, monkeypatch
):
    """下载完成、文件写入前取消：不写存储文件。"""
    import pytest

    import mediaflow.services.asset_service as asset_module
    from mediaflow.tasks.context import TaskCancelledError

    storage = app.state.container.storage
    parsed = {"done": False}
    original_parse = asset_module.parse_image_bytes

    def parse_then_flag(data: bytes):
        parsed["done"] = True
        return original_parse(data)

    monkeypatch.setattr(asset_module, "parse_image_bytes", parse_then_flag)

    def cancel() -> None:
        if parsed["done"]:
            raise TaskCancelledError("任务已被用户取消")

    with pytest.raises(TaskCancelledError):
        await asset_module.download_and_save_image(
            f"{image_http_server.url}/img.png", storage=storage, check_cancel=cancel
        )
    assert [req["path"] for req in image_http_server.requests] == ["/img.png"]
    assert _stored_files(storage) == []


async def test_cancel_after_storage_write_removes_orphan_file(
    app, image_http_server, monkeypatch
):
    """文件已写入后取消：清理已写入文件，不留未关联文件。"""
    import pytest

    from mediaflow.services.asset_service import download_and_save_image
    from mediaflow.tasks.context import TaskCancelledError

    storage = app.state.container.storage
    original_save = storage.save
    written = {"done": False}

    async def save_and_flag(key: str, data: bytes) -> str:
        path = await original_save(key, data)
        written["done"] = True
        return path

    monkeypatch.setattr(storage, "save", save_and_flag)

    def cancel() -> None:
        if written["done"]:
            raise TaskCancelledError("任务已被用户取消")

    with pytest.raises(TaskCancelledError):
        await download_and_save_image(
            f"{image_http_server.url}/img.png", storage=storage, check_cancel=cancel
        )
    assert _stored_files(storage) == []


async def test_persist_asset_cancelled_writes_no_asset(app, image_http_server):
    """Asset 持久化前取消：不写 Asset 行；清理后不留孤儿文件。"""
    import pytest
    from sqlalchemy import func, select

    from mediaflow.models.asset import Asset
    from mediaflow.services.asset_service import (
        discard_saved_image,
        download_and_save_image,
        persist_asset,
    )
    from mediaflow.tasks.context import TaskCancelledError

    storage = app.state.container.storage
    saved = await download_and_save_image(
        f"{image_http_server.url}/img.png", storage=storage
    )
    assert len(_stored_files(storage)) == 1

    def cancel() -> None:
        raise TaskCancelledError("任务已被用户取消")

    with pytest.raises(TaskCancelledError):
        await persist_asset(
            saved, app.state.container.session_factory, check_cancel=cancel
        )
    async with app.state.container.session_factory() as session:
        count = (
            await session.execute(select(func.count()).select_from(Asset))
        ).scalar_one()
    assert count == 0
    await discard_saved_image(saved, storage)
    assert _stored_files(storage) == []


async def test_download_task_cancel_cleans_up_file_and_asset(
    app, client, image_http_server, png_bytes
):
    """任务取消链路：下载中取消 → 任务 CANCELLED，不留 Asset 行与孤儿文件。"""
    import asyncio

    image_http_server.routes["/slow.png"] = {
        "body": png_bytes * 20,
        "ctype": "image/png",
        "chunk_size": 32,
        "chunk_delay": 0.05,
    }
    resp = await client.post(
        "/api/v1/assets/download", json={"url": f"{image_http_server.url}/slow.png"}
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["id"]

    for _ in range(100):
        if image_http_server.requests:
            break
        await asyncio.sleep(0.05)
    assert image_http_server.requests, "下载请求未开始"

    cancel_resp = await client.post(f"/api/v1/tasks/{task_id}/cancel")
    assert cancel_resp.status_code == 200, cancel_resp.text
    task = await wait_task(client, task_id)
    assert task["status"] == "CANCELLED", task

    assert (await client.get("/api/v1/assets")).json()["total"] == 0
    assert _stored_files(app.state.container.storage) == []
