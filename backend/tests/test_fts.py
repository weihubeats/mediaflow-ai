"""FTS5 中文检索：CJK 单字切分 + phrase 匹配 + 相关性排序。"""

from __future__ import annotations

from mediaflow.db.fts import match_query, normalize_for_storage


def test_normalize_cjk_per_char():
    assert normalize_for_storage("你好世界") == "你 好 世 界"
    assert normalize_for_storage("性能优化") == "性 能 优 化"


def test_normalize_keeps_ascii_words():
    assert normalize_for_storage("react hooks") == "react hooks"
    assert normalize_for_storage("React-Native") == "react native"


def test_normalize_mixed():
    assert normalize_for_storage("用SQLite做全文检索") == "用 sqlite 做 全 文 检 索"


def test_match_query_two_char():
    assert match_query("性能") == '"性 能"'
    assert match_query("react 性能") == '"react" AND "性 能"'


def test_match_query_empty():
    assert match_query("   !!!") is None
    assert match_query("") is None


async def test_fts_search_ranking(client):
    """两篇文章，关键词更密集者排前；中文两字词可命中。"""
    r1 = await client.post("/api/v1/articles", json={
        "title": "SQLite 性能优化指南",
        "content": "SQLite 性能优化是本文主题，性能优化有很多技巧。",
    })
    r2 = await client.post("/api/v1/articles", json={
        "title": "无关的文章",
        "content": "这篇讲的是别的主题，只是顺带提到一次性能。",
    })
    assert r1.status_code == 200 and r2.status_code == 200

    resp = await client.get("/api/v1/articles", params={"q": "性能优化"})
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) >= 1
    assert items[0]["title"] == "SQLite 性能优化指南"


async def test_fts_ascii_and_cjk_mixed_query(client):
    await client.post("/api/v1/articles", json={
        "title": "用 CodeMirror 写编辑器",
        "content": "CodeMirror 6 是模块化的编辑器框架。",
    })
    resp = await client.get("/api/v1/articles", params={"q": "codemirror 编辑器"})
    assert resp.json()["total"] == 1


async def test_fts_updates_and_deletes(client):
    created = await client.post("/api/v1/articles", json={
        "title": "初始标题", "content": "独特关键词存在",
    })
    aid = created.json()["id"]
    resp = await client.get("/api/v1/articles", params={"q": "独特关键词"})
    assert resp.json()["total"] == 1

    # 更新后旧词消失、新词出现
    await client.patch(f"/api/v1/articles/{aid}", json={"content": "换成新的内容"})
    resp = await client.get("/api/v1/articles", params={"q": "独特关键词"})
    assert resp.json()["total"] == 0
    resp = await client.get("/api/v1/articles", params={"q": "新的内容"})
    assert resp.json()["total"] == 1

    # 删除后 FTS 行移除
    await client.delete(f"/api/v1/articles/{aid}")
    resp = await client.get("/api/v1/articles", params={"q": "新的内容"})
    assert resp.json()["total"] == 0


async def test_fts_tags_searchable(client):
    await client.post("/api/v1/articles", json={
        "title": "随便", "content": "内容", "tags": ["数据库", "优化"],
    })
    resp = await client.get("/api/v1/articles", params={"q": "数据库"})
    assert resp.json()["total"] == 1
