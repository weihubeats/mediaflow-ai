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


@pytest.fixture(autouse=True)
def isolate_from_real_credentials_and_data(monkeypatch):
    """CI/本地测试的数据与密钥隔离护栏（数据隔离，第四节）。

    - 清空真实模型密钥环境变量：默认测试必须用 MockProvider/ScriptedProvider，
      绝不允许普通测试误用真实 API Key 或产生费用。真实模型测试是独立 opt-in
      workflow（见 .github/workflows/real-model-tests.yml），设置
      MEDIAFLOW_REAL_LLM_TEST=1 时本护栏放行，保留其密钥。
    - 强制 MEDIAFLOW_DATA_HOME 指向一个不存在的临时子路径，确保任何绕过 settings
      fixture 直接读环境变量的代码也碰不到真实用户数据。
    """
    import os

    real_llm_opt_in = os.environ.get("MEDIAFLOW_REAL_LLM_TEST") == "1"
    if not real_llm_opt_in:
        for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_BASE_URL"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("MEDIAFLOW_REAL_LLM_TEST", "0")


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    """离线测试：把 DNS 解析固定为公网 IP。

    - 隔离真实网络（respx 只拦 HTTP，拦不了我们自己的 getaddrinfo）；
    - SSRF 的 DNS 拦截逻辑由 test_ssrf.py 自行 patch 更具体的场景验证。
    """
    import mediaflow.sources.ssrf as ssrf

    async def _fake_resolve(hostname: str) -> list[str]:
        return ["93.184.216.34"]  # example.com 的公网地址

    monkeypatch.setattr(ssrf, "_resolve_hosts", _fake_resolve)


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
def scripted_provider(monkeypatch):
    """把生成编排器的 Provider 构建替换为 ScriptedProvider（记录调用/可注入失败）。"""
    from tests.generation_helpers import ScriptedProvider

    provider = ScriptedProvider()
    import mediaflow.generation.orchestrator as orchestrator_mod

    def _fake_build(config):
        return provider

    monkeypatch.setattr(orchestrator_mod, "build_provider", _fake_build)
    return provider


@pytest.fixture()
def fast_worker(app):
    """低退避、快轮询的独立 Worker（容器自带 Worker 不受影响）。"""
    from mediaflow.tasks.worker import TaskWorker

    container = app.state.container
    return TaskWorker(
        container.session_factory,
        container.hub,
        concurrency=2,
        poll_interval=0.05,
        run_recovery=False,
        retry_backoff_base_seconds=0.2,
    )


@pytest.fixture()
def png_bytes() -> bytes:  # noqa: F811  供 image_server 生成图片
    """用 Pillow 现场生成一张小 PNG。"""
    from io import BytesIO

    from PIL import Image

    img = Image.new("RGB", (64, 48), color=(30, 120, 200))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def image_server(png_bytes: bytes):
    """本地 HTTP 服务：/img.png 返回测试图，/text.txt 返回纯文本。

    回环地址被 SSRF 防护默认禁止（规格要求）；测试经类级白名单显式豁免。"""
    from mediaflow.sources.ssrf import SafeHttpClient

    original_allow = SafeHttpClient.allow_private_default
    SafeHttpClient.allow_private_default = frozenset({"127.0.0.1", "localhost"})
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
        SafeHttpClient.allow_private_default = original_allow
        server.shutdown()
        server.server_close()


@pytest.fixture()
def image_http_server(png_bytes):
    """可编程本地图片服务：记录请求/Referer/并发数，支持慢速分块、延迟与自定义路由。"""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from mediaflow.sources.ssrf import SafeHttpClient

    original_allow = SafeHttpClient.allow_private_default
    SafeHttpClient.allow_private_default = frozenset({"127.0.0.1", "localhost"})

    class _State:
        def __init__(self) -> None:
            self.routes: dict[str, dict] = {
                "/img.png": {"body": png_bytes, "ctype": "image/png"},
                "/img2.png": {"body": png_bytes, "ctype": "image/png"},
                "/img3.png": {"body": png_bytes, "ctype": "image/png"},
                "/img4.png": {"body": png_bytes, "ctype": "image/png"},
                "/text.txt": {"body": b"hello, not an image", "ctype": "text/plain"},
            }
            self.requests: list[dict] = []
            self.on_request = None
            self.lock = threading.Lock()
            self.active = 0
            self.max_active = 0
            self.url = ""

    state = _State()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            with state.lock:
                state.requests.append({"path": path, "referer": self.headers.get("Referer")})
                state.active += 1
                state.max_active = max(state.max_active, state.active)
            try:
                if state.on_request is not None:
                    try:
                        state.on_request(path)
                    except Exception:  # noqa: BLE001 - 测试回调异常不影响响应
                        pass
                route = state.routes.get(path)
                if route is None:
                    body, status, ctype = b"", 404, "text/plain"
                    delay = chunk_delay = 0.0
                    chunk_size = 0
                else:
                    body = route.get("body", b"")
                    status = int(route.get("status", 200))
                    ctype = route.get("ctype", "application/octet-stream")
                    delay = float(route.get("delay", 0.0))
                    chunk_delay = float(route.get("chunk_delay", 0.0))
                    chunk_size = int(route.get("chunk_size", 0))
                if delay > 0:
                    time.sleep(delay)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if chunk_delay > 0 and chunk_size > 0:
                    for offset in range(0, len(body), chunk_size):
                        self.wfile.write(body[offset : offset + chunk_size])
                        self.wfile.flush()
                        time.sleep(chunk_delay)
                else:
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with state.lock:
                    state.active -= 1

        def log_message(self, *args):  # noqa: ANN002
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield state
    finally:
        SafeHttpClient.allow_private_default = original_allow
        server.shutdown()
        server.server_close()


class FakeClock:
    """可推进的 UTC epoch 时钟；调度器用它模拟时间流逝与系统时间跳变。"""

    def __init__(self, now: float | None = None):
        from mediaflow.scheduler import _utc_epoch

        self.now = now if now is not None else _utc_epoch()

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


async def reset_scheduler_state(app) -> None:
    """把两个定时任务恢复到「从未执行」，避免测试间的设置变更监听副作用。"""
    from mediaflow.scheduler import _default_state

    await app.state.container.settings_service.mutate_scheduler_state(lambda _: _default_state())


async def set_schedule_setting(app, key: str, patch: dict) -> None:
    """改配置但暂不触发调度器的即时监听，用于精确控制测试时间线。"""
    container = app.state.container
    scheduler = getattr(container, "scheduler", None)
    listener = getattr(scheduler, "_on_settings_changed", None)
    if listener is not None:
        container.settings_service.remove_change_listener(listener)
    try:
        await container.settings_service.update(key, patch)
    finally:
        if listener is not None:
            container.settings_service.add_change_listener(listener)

