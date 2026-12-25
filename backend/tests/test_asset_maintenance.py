"""历史资产整理：内容哈希回填、分类/项目归档、去重与正文引用改写。"""

from __future__ import annotations

from mediaflow.asset_maintenance import apply_dedup_plan, build_dedup_plan


async def test_asset_maintenance_archives_and_rewrites_references(app, client, image_http_server):
    """同图重复保存的历史资产合并为一份，正文里的旧路径同步改写。"""
    import io

    from PIL import Image
    from sqlalchemy import text

    from mediaflow.services.asset_service import (
        SavedImage,
        download_and_save_image,
        persist_asset,
    )

    container = app.state.container
    storage = container.storage
    factory = container.session_factory
    first = Image.new("RGB", (16, 16), color=(10, 20, 30))
    buf = io.BytesIO()
    first.save(buf, format="PNG")
    image_http_server.routes["/alpha.png"] = {"body": buf.getvalue(), "ctype": "image/png"}
    image_http_server.routes["/beta.png"] = {"body": buf.getvalue(), "ctype": "image/png"}

    url = f"{image_http_server.url}/alpha.png"
    saved = await download_and_save_image(url, storage=storage, category="auto")
    canonical = await persist_asset(saved, factory, category="auto")
    # 模拟历史遗留：同一字节另存一份无 content_hash 的 Asset 行与文件
    legacy_path = "images/2026/12/historical-dup.png"
    await storage.save(legacy_path, saved.image.data)
    legacy = SavedImage(
        url=f"{image_http_server.url}/beta.png",
        relative_path=legacy_path,
        image=saved.image,
        content_hash="",
    )
    await persist_asset(legacy, factory, category="auto")

    # 把规范资产放回旧式扁平路径，确保归档迁移分支也被测到
    flat_path = "images/2026/12/old-flat.png"
    await storage.save(flat_path, saved.image.data)
    await storage.delete(canonical.relative_path)
    async with factory() as session:
        await session.execute(
            text("UPDATE assets SET relative_path = :p, filename = :f, content_hash = NULL WHERE id = :id"),
            {"p": flat_path, "f": "old-flat.png", "id": canonical.id},
        )
        await session.commit()

    created = await client.post("/api/v1/articles", json={
        "title": "引用历史图片", "content": f"段落 ![图](/files/{legacy_path}) 结束",
    })
    aid = created.json()["id"]

    plan = await build_dedup_plan(factory, storage)
    assert len(plan.groups) == 1
    assert len(plan.actions) == 2  # 1 move + 1 remove
    result = await apply_dedup_plan(plan, factory, storage)
    assert result["moved"] == 1 and result["removed"] == 1
    assert result["rewritten_rows"] >= 1

    assets = (await client.get("/api/v1/assets")).json()
    assert assets["total"] == 1
    final_path = assets["items"][0]["relative_path"]
    assert final_path.startswith("images/auto/unknown/")
    assert assets["items"][0]["content_hash"]
    assert await storage.exists(final_path)
    assert not await storage.exists(legacy_path)
    assert not await storage.exists(flat_path)

    article = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert f"/files/{final_path}" in article["content"]
    assert f"/files/{legacy_path}" not in article["content"]
    assert f"/files/{flat_path}" not in article["content"]
