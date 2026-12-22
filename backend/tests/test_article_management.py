"""Prompt 06 文章管理与内容资产中心集成测试（全离线）。

覆盖：旧数据迁移、服务端分页、组合筛选、分类/标签独立管理、
批量归档/删除/导出、素材与热点关联、平台发布状态隔离、删除级联。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text

from mediaflow.app import create_app
from mediaflow.config import Settings
from mediaflow.db.engine import MIGRATIONS_DIR, run_migrations
from mediaflow.generation.models import GenerationJob
from mediaflow.models.article import (
    ArticlePublication,
    ArticleRepoLink,
    ArticleSourceLink,
    ArticleTagLink,
    ArticleTopicLink,
)
from mediaflow.models.asset import Asset
from mediaflow.models.source import Source
from mediaflow.models.topic import TrendingTopic


def _iso(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else ""


def _upgrade_to(db_path: Path, revision: str) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{db_path}")
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    cfg.attributes["engine"] = engine
    try:
        command.upgrade(cfg, revision)
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_legacy_migration_preserves_articles_tags_and_publishes(tmp_path: Path):
    """旧库（0013）升级到 0014：旧文章、tags JSON、导出记录兼容迁移。"""
    data_home = tmp_path / "legacy-home"
    settings = Settings(data_home=data_home, log_level="WARNING")
    settings.ensure_dirs()
    db_path = settings.database_path
    _upgrade_to(db_path, "0013_publish_consistency")

    now = datetime.now(UTC).replace(tzinfo=None)
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO articles(id, title, content, status, tags, current_version_no, "
                "last_version_at, created_at, updated_at) VALUES (:id, :title, :content, 'draft', "
                ":tags, 0, NULL, :created_at, :updated_at)"
            ),
            {
                "id": "legacy-article-1",
                "title": "旧版文章：SQLite 本地优先",
                "content": "这是一篇旧版本保存的文章，包含中文正文。",
                "tags": '["旧标签", "技术"]',
                "created_at": now,
                "updated_at": now,
            },
        )
        conn.execute(
            text(
                "INSERT INTO articles(id, title, content, status, tags, current_version_no, "
                "last_version_at, created_at, updated_at) VALUES (:id, :title, :content, 'published', "
                "'not-json', 0, NULL, :created_at, :updated_at)"
            ),
            {
                "id": "legacy-article-2",
                "title": "旧版已发布文章",
                "content": "坏 JSON 标签也不应阻断迁移。",
                "created_at": now,
                "updated_at": now,
            },
        )
        conn.execute(
            text(
                "INSERT INTO export_records(id, article_id, version_no, title, provider, platform, "
                "format, status, location, url, target_url, error_message, images_copied, word_count, "
                "publish_request_id, created_at) VALUES (:id, :aid, 0, :title, 'local_markdown', "
                "'wechat', 'markdown', 'SUCCESS', '/tmp/a.md', 'https://example.com/a', "
                "'https://example.com/a', NULL, 0, 12, NULL, :created_at)"
            ),
            {
                "id": "legacy-export-1",
                "aid": "legacy-article-1",
                "title": "旧版文章：SQLite 本地优先",
                "created_at": now,
            },
        )
    engine.dispose()

    run_migrations(db_path)  # 升级到 head（0014）

    application = create_app(settings)
    container = application.state.container
    await container.startup()
    try:
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            detail = (await client.get("/api/v1/articles/legacy-article-1")).json()
            assert detail["title"] == "旧版文章：SQLite 本地优先"
            assert detail["status"] == "draft"
            assert set(detail["tags"]) == {"旧标签", "技术"}
            assert detail["creation_source"] == "manual"
            assert detail["last_published_at"] is not None
            pubs = detail["lineage"]["publications"]
            assert len(pubs) == 1
            assert pubs[0]["platform"] == "wechat"
            assert pubs[0]["status"] == "published"
            assert len(detail["lineage"]["publish_records"]) == 1

            bad = (await client.get("/api/v1/articles/legacy-article-2")).json()
            assert bad["tags"] == []
            assert bad["status"] == "published"

            # 旧标签已迁移到独立标签表并可检索
            tags = (await client.get("/api/v1/article-tags")).json()
            names = {t["name"]: t["article_count"] for t in tags}
            assert names["旧标签"] == 1
            assert names["技术"] == 1
            found = await client.get("/api/v1/articles", params={"q": "旧标签"})
            assert found.json()["total"] == 1
            # 旧状态筛选兼容
            published = await client.get("/api/v1/articles", params={"status": "published"})
            assert published.json()["total"] == 1
    finally:
        await container.shutdown()


@pytest.mark.asyncio
async def test_lifecycle_statuses_and_category_tag_management(client: httpx.AsyncClient):
    # 分类 CRUD 与重名校验
    cat = (await client.post("/api/v1/article-categories", json={"name": "技术深度", "color": "#4f46e5"})).json()
    assert cat["name"] == "技术深度"
    dup = await client.post("/api/v1/article-categories", json={"name": "技术深度"})
    assert dup.status_code == 422
    cat2 = (await client.post("/api/v1/article-categories", json={"name": "产品观察"})).json()

    # 标签独立管理
    tag_a = (await client.post("/api/v1/article-tags", json={"name": "SQLite"})).json()
    tag_b = (await client.post("/api/v1/article-tags", json={"name": "后端"})).json()
    dup_tag = await client.post("/api/v1/article-tags", json={"name": "SQLite"})
    assert dup_tag.status_code == 422

    created = await client.post(
        "/api/v1/articles",
        json={
            "title": "分类标签测试文章",
            "content": "文章正文 SQLite 索引实测 18ms。",
            "tag_ids": [tag_a["id"]],
            "status": "collected",
            "category_id": cat["id"],
            "article_type": "deep_review",
            "publish_platform": "wechat",
            "creation_source": "source",
        },
    )
    assert created.status_code == 200, created.text
    article = created.json()
    aid = article["id"]
    assert article["category_name"] == "技术深度"
    assert article["tags"] == ["SQLite"]
    assert article["tag_ids"] == [tag_a["id"]]
    assert article["article_type"] == "deep_analysis"
    assert article["publish_platform"] == "wechat"
    assert article["creation_source"] == "source"
    assert article["status_label"] == "素材收集"

    # 生命周期状态全链路兼容
    for next_status in (
        "to_create",
        "creating",
        "draft",
        "ready_to_publish",
        "published",
        "archived",
    ):
        resp = await client.patch(f"/api/v1/articles/{aid}", json={"status": next_status})
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == next_status
    bogus = await client.patch(f"/api/v1/articles/{aid}", json={"status": "bogus"})
    assert bogus.status_code == 422

    # 更新分类、多标签、清空分类
    updated = await client.patch(
        f"/api/v1/articles/{aid}",
        json={"category_id": cat2["id"], "tag_ids": [tag_a["id"], tag_b["id"]]},
    )
    assert updated.status_code == 200
    assert updated.json()["category_name"] == "产品观察"
    assert sorted(updated.json()["tags"]) == ["SQLite", "后端"]

    # 标签改名同步文章旧 tags 字段 + FTS
    renamed = await client.patch(
        f"/api/v1/article-tags/{tag_a['id']}", json={"name": "嵌入式数据库"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "嵌入式数据库"
    detail = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert "嵌入式数据库" in detail["tags"]
    assert "SQLite" not in detail["tags"]
    found = await client.get("/api/v1/articles", params={"q": "嵌入式数据库"})
    assert found.json()["total"] == 1

    # 多标签筛选 any / all
    only_b = await client.post(
        "/api/v1/articles", json={"title": "只有后端标签", "tag_ids": [tag_b["id"]]}
    )
    assert only_b.status_code == 200
    any_res = await client.get(
        "/api/v1/articles",
        params=[("tag_ids", tag_a["id"]), ("tag_ids", tag_b["id"])],
    )
    assert any_res.json()["total"] == 2
    all_res = await client.get(
        "/api/v1/articles",
        params=[("tag_ids", tag_a["id"]), ("tag_ids", tag_b["id"]), ("tag_match", "all")],
    )
    assert all_res.json()["total"] == 1
    assert all_res.json()["items"][0]["id"] == aid

    # 删除标签后文章标签与计数同步；删除分类后文章 category_id 置空
    deleted_tag = await client.delete(f"/api/v1/article-tags/{tag_a['id']}")
    assert deleted_tag.status_code == 200
    detail = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert detail["tags"] == ["后端"]
    cleared = await client.patch(f"/api/v1/articles/{aid}", json={"category_id": ""})
    assert cleared.json()["category_id"] is None
    assert cleared.json()["category_name"] is None
    deleted_cat = await client.delete(f"/api/v1/article-categories/{cat['id']}")
    assert deleted_cat.status_code == 200


@pytest.mark.asyncio
async def test_server_pagination_filters_sort_and_search(client: httpx.AsyncClient):
    cat_a = (await client.post("/api/v1/article-categories", json={"name": "分类A"})).json()
    cat_b = (await client.post("/api/v1/article-categories", json={"name": "分类B"})).json()
    tag_x = (await client.post("/api/v1/article-tags", json={"name": "标签X"})).json()
    tag_y = (await client.post("/api/v1/article-tags", json={"name": "标签Y"})).json()

    ids: list[str] = []
    for i in range(12):
        body = {
            "title": f"分页文章 {i:02d}",
            "content": f"正文内容 {i} 性能优化",
            "status": "draft" if i % 2 == 0 else "published",
            "category_id": cat_a["id"] if i % 2 == 0 else cat_b["id"],
            "tag_ids": [tag_x["id"]] if i % 3 == 0 else [tag_y["id"]],
            "article_type": "tutorial" if i % 2 == 0 else "opinion",
            "publish_platform": "wechat" if i % 2 == 0 else "zhihu",
        }
        resp = await client.post("/api/v1/articles", json=body)
        assert resp.status_code == 200, resp.text
        ids.append(resp.json()["id"])

    # 服务端分页：不一次性返回全部
    page1 = (await client.get("/api/v1/articles", params={"limit": 5, "offset": 0})).json()
    page2 = (await client.get("/api/v1/articles", params={"limit": 5, "offset": 5})).json()
    page3 = (await client.get("/api/v1/articles", params={"limit": 5, "offset": 10})).json()
    assert page1["total"] == 12 and len(page1["items"]) == 5
    assert page2["total"] == 12 and len(page2["items"]) == 5
    assert len(page3["items"]) == 2
    assert set(a["id"] for a in page1["items"]).isdisjoint({a["id"] for a in page2["items"]})
    assert page1["limit"] == 5 and page2["offset"] == 5

    # 分类 + 标签 + 状态 + 关键词组合筛选（分页后 total 与 items 一致）
    combo = (
        await client.get(
            "/api/v1/articles",
            params={
                "q": "性能优化",
                "category_id": cat_a["id"],
                "tag_ids": tag_x["id"],
                "status": "draft",
                "limit": 2,
                "offset": 0,
            },
        )
    ).json()
    assert combo["total"] == 2  # cat_a 偶数 ∩ tagX i%3==0 => i=0,6
    assert len(combo["items"]) == 2

    # 仅关键词分页
    kw = (await client.get("/api/v1/articles", params={"q": "性能优化", "limit": 4, "offset": 0})).json()
    assert kw["total"] == 12 and len(kw["items"]) == 4
    kw2 = (await client.get("/api/v1/articles", params={"q": "性能优化", "limit": 4, "offset": 8})).json()
    assert len(kw2["items"]) == 4

    # 排序：title 升序
    sorted_title = (
        await client.get("/api/v1/articles", params={"sort": "title", "order": "asc", "limit": 3})
    ).json()
    titles = [item["title"] for item in sorted_title["items"]]
    assert titles == sorted(titles)
    # 非法排序/状态/时间格式
    assert (await client.get("/api/v1/articles", params={"sort": "bogus"})).status_code == 422
    assert (await client.get("/api/v1/articles", params={"order": "sideways"})).status_code == 422
    assert (await client.get("/api/v1/articles", params={"status": "bogus"})).status_code == 422
    assert (
        await client.get("/api/v1/articles", params={"created_from": "not-a-date"})
    ).status_code == 422

    # 时间范围筛选（过去/未来边界）
    now = datetime.now(UTC)
    from_str = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    to_str = (now + timedelta(days=1)).strftime("%Y-%m-%d")
    in_range = await client.get(
        "/api/v1/articles",
        params={"created_from": from_str, "created_to": to_str, "limit": 50},
    )
    assert in_range.json()["total"] == 12
    future = (now + timedelta(days=5)).strftime("%Y-%m-%d")
    out_range = await client.get("/api/v1/articles", params={"created_from": future})
    assert out_range.json()["total"] == 0


@pytest.mark.asyncio
async def test_batch_archive_delete_export_and_delete_cascade(client: httpx.AsyncClient):
    tag = (await client.post("/api/v1/article-tags", json={"name": "批量标签"})).json()
    created = []
    for i in range(4):
        resp = await client.post(
            "/api/v1/articles",
            json={"title": f"批量文章 {i}", "content": f"正文 {i}", "tag_ids": [tag["id"]]},
        )
        assert resp.status_code == 200
        created.append(resp.json())
    ids = [a["id"] for a in created]

    # 批量归档
    archive_res = await client.post("/api/v1/articles/batch/archive", json={"ids": ids[:3]})
    assert archive_res.status_code == 200
    body = archive_res.json()
    assert body["updated"] == 3
    for aid in ids[:3]:
        assert (await client.get(f"/api/v1/articles/{aid}")).json()["status"] == "archived"
    assert (await client.get(f"/api/v1/articles/{ids[3]}")).json()["status"] == "draft"

    # 批量导出 markdown / json
    md_res = await client.post(
        "/api/v1/articles/batch/export", json={"ids": ids, "format": "markdown"}
    )
    assert md_res.status_code == 200
    md = md_res.json()
    assert md["count"] == 4 and md["filename"].endswith(".md")
    for i in range(4):
        assert f"# 批量文章 {i}" in md["content"]
    json_res = await client.post(
        "/api/v1/articles/batch/export", json={"ids": ids, "format": "json"}
    )
    assert json_res.json()["count"] == 4
    assert "批量文章 0" in json_res.json()["content"]
    bad_fmt = await client.post(
        "/api/v1/articles/batch/export", json={"ids": ids, "format": "exe"}
    )
    assert bad_fmt.status_code == 422

    # 批量删除必须显式确认
    no_confirm = await client.post("/api/v1/articles/batch/delete", json={"ids": ids[:2]})
    assert no_confirm.status_code == 422
    assert (await client.get(f"/api/v1/articles/{ids[0]}")).status_code == 200

    # 预置关联数据，验证删除级联清理
    container_client = client
    confirm = await container_client.post(
        "/api/v1/articles/batch/delete", json={"ids": ids, "confirm": True}
    )
    assert confirm.status_code == 200
    result = confirm.json()
    assert result["deleted_count"] == 4
    assert result["missing"] == []
    for aid in ids:
        assert (await client.get(f"/api/v1/articles/{aid}")).status_code == 404
    # FTS 中已删除文章不可被搜索
    searched = await client.get("/api/v1/articles", params={"q": "批量文章"})
    assert searched.json()["total"] == 0
    # 标签仍保留，关联计数归零
    tags = (await client.get("/api/v1/article-tags")).json()
    tag_after = next(t for t in tags if t["id"] == tag["id"])
    assert tag_after["article_count"] == 0


@pytest.mark.asyncio
async def test_lineage_associations_and_publication_isolation(app, client: httpx.AsyncClient):
    container = app.state.container

    # 手工来源 + GitHub 来源 + 热点 + 文章
    manual_source = (
        await client.post(
            "/api/v1/sources",
            json={"title": "手工素材", "content": "手工粘贴的可靠素材内容，包含真实数据 42ms。"},
        )
    ).json()
    article = (
        await client.post("/api/v1/articles", json={"title": "链路测试文章", "content": "正文"})
    ).json()
    aid = article["id"]

    # 直接写入 GitHub 来源、热点、图片资产、管线运行，避免外网依赖
    async with container.session_factory() as session:
        gh = Source(
            url="https://github.com/acme/local-kit",
            url_hash="hash-gh-lineage",
            source_type="github",
            target_kind="repo",
            fetch_status="FETCHED",
            title="acme/local-kit",
            content="README content",
            metadata_json={"full_name": "acme/local-kit", "stars": 1234},
        )
        topic = TrendingTopic(
            source="github",
            title="acme/local-kit 热度上升",
            url="https://github.com/acme/local-kit",
            url_hash="hash-topic-lineage",
            category="ai",
        )
        session.add_all([gh, topic])
        await session.flush()
        gh_id, topic_id = gh.id, topic.id
        asset = Asset(
            article_id=aid,
            source_id=manual_source["id"],
            url="https://example.com/img.png",
            relative_path="images/2026/12/test.png",
            filename="test.png",
            mime="image/png",
            size_bytes=2048,
            width=64,
            height=64,
            format="PNG",
        )
        run = GenerationJob(
            article_id=aid,
            source_ids=[manual_source["id"]],
            article_type="deep_analysis",
            custom_instruction="链路测试",
            config={"article_type": "deep_analysis", "source_ids": [manual_source["id"]]},
        )
        session.add_all([asset, run])
        await session.commit()
        asset_id = asset.id
        run_id = run.id

    # 关联来源/仓库/热点
    assert (
        await client.post(
            f"/api/v1/articles/{aid}/sources", json={"source_id": manual_source["id"]}
        )
    ).status_code == 200
    linked_gh = await client.post(
        f"/api/v1/articles/{aid}/sources", json={"source_id": gh_id, "role": "reference"}
    )
    assert linked_gh.status_code == 200
    assert (
        await client.post(f"/api/v1/articles/{aid}/topics", json={"topic_id": topic_id})
    ).status_code == 200
    linked_repo = await client.post(
        f"/api/v1/articles/{aid}/repos",
        json={"full_name": "other/manual-repo", "url": "https://github.com/other/manual-repo"},
    )
    assert linked_repo.status_code == 200

    # 多平台发布状态独立设置；文章生命周期状态不被改变
    pub_wechat = await client.put(
        f"/api/v1/articles/{aid}/publications/wechat",
        json={"status": "published", "url": "https://mp.weixin.qq.com/s/demo", "version_no": 0},
    )
    assert pub_wechat.status_code == 200
    assert pub_wechat.json()["status"] == "published"
    pub_x = await client.put(
        f"/api/v1/articles/{aid}/publications/twitter",
        json={"status": "failed", "error_message": "未授权"},
    )
    assert pub_x.status_code == 200
    assert pub_x.json()["status"] == "failed"
    bad_pub = await client.put(
        f"/api/v1/articles/{aid}/publications/wechat", json={"status": "bogus"}
    )
    assert bad_pub.status_code == 422

    detail = (await client.get(f"/api/v1/articles/{aid}")).json()
    assert detail["status"] == "draft"  # 发布状态与文章状态隔离
    assert detail["last_published_at"] is not None
    lineage = detail["lineage"]
    source_ids = {s["id"] for s in lineage["sources"]}
    assert manual_source["id"] in source_ids and gh_id in source_ids
    repo_names = {r["full_name"] for r in lineage["github_repos"]}
    assert "acme/local-kit" in repo_names  # 由 GitHub 来源自动提取
    assert "other/manual-repo" in repo_names
    assert lineage["trending_topics"][0]["id"] == topic_id
    asset_ids = {a["id"] for a in lineage["assets"]}
    assert asset_id in asset_ids
    assert lineage["pipeline_runs"][0]["id"] == run_id
    pubs = {p["platform"]: p for p in lineage["publications"]}
    assert pubs["wechat"]["status"] == "published"
    assert pubs["twitter"]["status"] == "failed"
    assert {
        "sources",
        "github_repos",
        "trending_topics",
        "assets",
        "pipeline_runs",
        "publish_records",
        "publications",
    }.issubset(lineage.keys())

    # 本地导出记录同步为平台发布状态，且不影响其他平台/文章状态
    export_res = await client.post(
        "/api/v1/publish/export",
        json={"article_id": aid, "format": "markdown", "platform": "zhihu", "mark_published": False},
    )
    assert export_res.status_code == 200, export_res.text
    detail2 = (await client.get(f"/api/v1/articles/{aid}")).json()
    pubs2 = {p["platform"]: p for p in detail2["lineage"]["publications"]}
    assert pubs2["zhihu"]["status"] == "published"
    assert pubs2["twitter"]["status"] == "failed"
    assert pubs2["wechat"]["status"] == "published"
    assert detail2["status"] == "draft"
    assert len(detail2["lineage"]["publish_records"]) >= 1

    # 解除关联
    assert (
        await client.delete(f"/api/v1/articles/{aid}/topics/{topic_id}")
    ).status_code == 200
    assert (
        await client.delete(f"/api/v1/articles/{aid}/repos/{linked_repo.json()['id']}")
    ).status_code == 200
    assert (
        await client.delete(f"/api/v1/articles/{aid}/sources/{manual_source['id']}")
    ).status_code == 200

    # 删除文章：关联表级联清理，资产 article_id 置空，发布记录保留但 article_id 置空
    assert (await client.delete(f"/api/v1/articles/{aid}")).status_code == 200
    async with container.session_factory() as session:
        for model in (ArticleSourceLink, ArticleTopicLink, ArticleRepoLink, ArticleTagLink, ArticlePublication):
            count = (
                await session.execute(
                    select(func.count()).select_from(model).where(model.article_id == aid)
                )
            ).scalar_one()
            assert count == 0
        asset_row = await session.get(Asset, asset_id)
        assert asset_row is not None and asset_row.article_id is None
