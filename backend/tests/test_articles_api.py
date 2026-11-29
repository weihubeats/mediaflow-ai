"""文章与版本 API。"""

from __future__ import annotations


async def test_create_get_update_delete(client):
    resp = await client.post("/api/v1/articles", json={
        "title": "第一篇文章", "content": "正文内容", "tags": ["测试"],
    })
    assert resp.status_code == 200
    article = resp.json()
    assert article["title"] == "第一篇文章"
    assert article["tags"] == ["测试"]
    assert article["status"] == "draft"
    assert article["id"]

    got = await client.get(f"/api/v1/articles/{article['id']}")
    assert got.json()["content"] == "正文内容"

    patched = await client.patch(f"/api/v1/articles/{article['id']}", json={
        "title": "改后的标题", "status": "published",
    })
    assert patched.json()["title"] == "改后的标题"
    assert patched.json()["status"] == "published"

    deleted = await client.delete(f"/api/v1/articles/{article['id']}")
    assert deleted.json()["deleted"] == article["id"]
    missing = await client.get(f"/api/v1/articles/{article['id']}")
    assert missing.status_code == 404


async def test_create_validation(client):
    resp = await client.post("/api/v1/articles", json={"title": "   "})
    assert resp.status_code == 422  # pydantic min_length
    resp = await client.post("/api/v1/articles", json={"title": "x" * 300})
    assert resp.status_code == 422


async def test_list_pagination_and_status_filter(client):
    for i in range(5):
        await client.post("/api/v1/articles", json={"title": f"文章{i}"})
    await client.post("/api/v1/articles", json={"title": "已发布", "status": "published"})

    resp = await client.get("/api/v1/articles", params={"limit": 3})
    body = resp.json()
    assert body["total"] == 6
    assert len(body["items"]) == 3

    resp = await client.get("/api/v1/articles", params={"status": "published"})
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "已发布"

    resp = await client.get("/api/v1/articles", params={"status": "bogus"})
    assert resp.status_code == 422


async def test_save_and_list_versions(client):
    created = await client.post("/api/v1/articles", json={"title": "版本测试", "content": "v0"})
    aid = created.json()["id"]

    v1 = await client.post(f"/api/v1/articles/{aid}/versions", params={"note": "初稿"})
    assert v1.json()["version_no"] == 1
    assert v1.json()["source"] == "manual"
    assert v1.json()["note"] == "初稿"

    await client.patch(f"/api/v1/articles/{aid}", json={"content": "v1 内容"})
    v2 = await client.post(f"/api/v1/articles/{aid}/versions")
    assert v2.json()["version_no"] == 2

    versions = await client.get(f"/api/v1/articles/{aid}/versions")
    nos = [v["version_no"] for v in versions.json()]
    assert nos == [2, 1]  # 倒序

    detail = await client.get(f"/api/v1/articles/{aid}/versions/1")
    assert detail.json()["content"] == "v0"


async def test_restore_version(client):
    created = await client.post("/api/v1/articles", json={"title": "恢复测试", "content": "最初内容"})
    aid = created.json()["id"]
    await client.post(f"/api/v1/articles/{aid}/versions")
    await client.patch(f"/api/v1/articles/{aid}", json={"content": "被改坏的内容"})

    restored = await client.post(f"/api/v1/articles/{aid}/versions/1/restore")
    assert restored.json()["content"] == "最初内容"

    # 恢复后 FTS 同步：能搜回旧内容
    resp = await client.get("/api/v1/articles", params={"q": "最初内容"})
    assert resp.json()["total"] == 1


async def test_restore_missing_version(client):
    created = await client.post("/api/v1/articles", json={"title": "x"})
    aid = created.json()["id"]
    resp = await client.post(f"/api/v1/articles/{aid}/versions/99/restore")
    assert resp.status_code == 404


async def test_version_on_deleted_article(client):
    resp = await client.post("/api/v1/articles/ghost/versions")
    assert resp.status_code == 404
