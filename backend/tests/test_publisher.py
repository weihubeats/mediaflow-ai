"""本地 Markdown 导出（PublisherProvider 抽象的 V1 实现）。"""

from __future__ import annotations

import pytest_asyncio


@pytest_asyncio.fixture()
async def article_with_image(client, image_server):
    """文章 + 已入库配图，正文含 /files/ 引用。"""
    created = await client.post("/api/v1/articles", json={"title": "导出测试: 文章/标题"})
    aid = created.json()["id"]
    resp = await client.post("/api/v1/assets/download", json={
        "url": f"{image_server}/img.png", "article_id": aid,
    })
    from tests.conftest import wait_task

    task = await wait_task(client, resp.json()["id"])
    assert task["status"] == "SUCCESS"
    assets = (await client.get("/api/v1/assets", params={"article_id": aid})).json()
    assert assets["total"] == 1, "配图应挂在文章下"
    file_url = assets["items"][0]["file_url"]
    content = f"# 导出测试\n\n![配图]({file_url})\n\n正文。"
    await client.patch(f"/api/v1/articles/{aid}", json={"content": content})
    return aid, file_url


async def test_publish_rewrites_image_links(client, article_with_image, settings):
    aid, file_url = article_with_image
    resp = await client.post("/api/v1/system/publish", json={"article_id": aid})
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "local_markdown"
    assert body["location"].startswith("exports/")
    assert body["location"].endswith("article.md")
    assert body["images_copied"] == 1
    assert body["url"] == f"/files/{body['location']}"

    from mediaflow.storage.local import LocalStorageProvider

    storage = LocalStorageProvider(settings.storage_dir)
    markdown = (await storage.read(body["location"])).decode()
    assert "/files/" not in markdown  # 已改写为相对路径
    assert "images/img-000.png" in markdown

    # bundle 内图片真实存在
    assert await storage.exists(f"exports/{body['location'].split('/')[1]}/"
                                f"{body['location'].split('/')[2]}/images/img-000.png")


async def test_publish_missing_article(client):
    resp = await client.post("/api/v1/system/publish", json={"article_id": "ghost"})
    assert resp.status_code == 404
