"""测试公共设施：每个测试独立的数据目录（tmp_path），零网络依赖。

- app fixture：真实容器 startup/shutdown（含迁移、Worker、调度器）；
- client fixture：httpx ASGITransport 直连应用；
- 测试专用 handler 用唯一类型名注册，避免污染注册表。
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from mediaflow.app import create_app
from mediaflow.config import Settings

pytest_plugins = ("pytest_asyncio",)


@pytest.fixture()
def data_home(tmp_path: Path) -> Path:
    return tmp_path / "mediaflow-home"


@pytest.fixture()
def settings(data_home: Path) -> Settings:
    return Settings(
        data_home=data_home,
        worker_concurrency=2,
        log_level="WARNING",
    )


@pytest.fixture()
async def app(settings: Settings):
    application = create_app(settings)
    container = application.state.container
    await container.startup()
    try:
        yield application
    finally:
        await container.shutdown()


@pytest.fixture()
async def client(app) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def wait_task(client: httpx.AsyncClient, task_id: str, timeout: float = 10.0) -> dict:
    """轮询任务直到终态（SUCCESS/FAILED/CANCELLED）。"""
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        resp = await client.get(f"/api/v1/tasks/{task_id}")
        task = resp.json()
        if task["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return task
        await asyncio.sleep(0.05)
    return task  # 超时返回最后状态，断言会失败


@pytest.fixture()
def png_bytes() -> bytes:
    """用 Pillow 现场生成一张小 PNG。"""
    from io import BytesIO

    from PIL import Image

    img = Image.new("RGB", (64, 48), color=(30, 120, 200))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def image_server(png_bytes: bytes):
    """本地 HTTP 服务：/img.png 返回测试图，/text.txt 返回纯文本。"""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path == "/img.png":
                body, ctype = png_bytes, "image/png"
            elif self.path == "/text.txt":
                body, ctype = b"hello, not an image", "text/plain"
            else:
                body, ctype = b"{}", "application/json"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # noqa: ANN002
            pass  # 静默访问日志

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()

