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
