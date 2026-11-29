"""素材下载：任务化下载、Pillow 校验、相对路径入库、删除。"""

from __future__ import annotations

from tests.conftest import wait_task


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
