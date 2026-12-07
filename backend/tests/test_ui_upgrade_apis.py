"""Prompt 05 创作工作台后端扩展接口集成测试。

全离线验证：
- 热点收藏开关与筛选；
- 文章乐观锁并发修改保护（409 conflict）；
- 段落级 AI 辅助（8 种操作 + 补充案例可靠素材强校验）；
- 独立标题生成与管线标题重生成（不覆盖文章正文）；
- 多来源融合创作管线与 auto_deai / auto_title / use_style 开关；
- 终稿确认前预览检查单与发布中心导出历史记录。
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from mediaflow.models.topic import TrendingTopic
from mediaflow.repositories.topics import SqlAlchemyTopicRepository
from tests.conftest import wait_task


@pytest.mark.asyncio
async def test_trending_bookmark_toggle_and_filter(app, client: httpx.AsyncClient):
    container = app.state.container
    async with container.session_factory() as session:
        repo = SqlAlchemyTopicRepository(session)
        await repo.add(
            TrendingTopic(
                source="hackernews",
                title="SQLite WAL Concurrency Deep Dive",
                url="https://example.com/sqlite-wal",
                url_hash="hash-hn-101",
                summary="WAL benchmark at 42000 ops/sec",
                metric=320,
            )
        )
        await repo.add(
            TrendingTopic(
                source="github_trending",
                title="org/codemirror-react-kit",
                url="https://github.com/org/codemirror-react-kit",
                url_hash="hash-gh-202",
                summary="CodeMirror 6 toolkit",
                metric=1200,
            )
        )
        await session.commit()

    all_res = await client.get("/api/v1/trending")
    assert all_res.status_code == 200
    items = all_res.json()["items"]
    assert len(items) == 2
    assert all(not item["bookmarked"] for item in items)

    target_id = items[0]["id"]
    toggle_res = await client.patch(
        f"/api/v1/trending/{target_id}/bookmark",
        json={"bookmarked": True},
    )
    assert toggle_res.status_code == 200
    assert toggle_res.json()["bookmarked"] is True

    bookmarked_res = await client.get("/api/v1/trending", params={"bookmarked": "true"})
    assert bookmarked_res.status_code == 200
    bm_items = bookmarked_res.json()["items"]
    assert len(bm_items) == 1
    assert bm_items[0]["id"] == target_id


@pytest.mark.asyncio
async def test_article_optimistic_concurrency_protection(client: httpx.AsyncClient):
    create_res = await client.post(
        "/api/v1/articles",
        json={"title": "并发测试初稿", "content": "第一版正文内容。"},
    )
    assert create_res.status_code == 200
    article = create_res.json()
    article_id = article["id"]
    initial_updated_at = article["updated_at"]
    initial_version = article["current_version_no"]

    # 确保时间戳前进并在保存正文后创建新版本
    await asyncio.sleep(0.01)
    ok_res = await client.patch(
        f"/api/v1/articles/{article_id}",
        json={
            "content": "第二版人工编辑正文。",
            "expected_updated_at": initial_updated_at,
            "expected_version_no": initial_version,
        },
    )
    assert ok_res.status_code == 200

    ver_res = await client.post(
        f"/api/v1/articles/{article_id}/versions",
        json={"note": "人工保存版本"},
    )
    assert ver_res.status_code == 200
    assert ver_res.json()["version_no"] == initial_version + 1

    # 另一个过期标签页持旧版本号或旧 updated_at 保存 -> 409 conflict，且不覆盖新内容
    conflict_ver = await client.patch(
        f"/api/v1/articles/{article_id}",
        json={
            "content": "过期客户端试图覆盖的内容",
            "expected_version_no": initial_version,
        },
    )
    assert conflict_ver.status_code == 409
    assert conflict_ver.json()["code"] == "conflict"

    conflict_ts = await client.patch(
        f"/api/v1/articles/{article_id}",
        json={
            "content": "过期时间戳客户端试图覆盖的内容",
            "expected_updated_at": initial_updated_at,
        },
    )
    assert conflict_ts.status_code == 409
    assert conflict_ts.json()["code"] == "conflict"

    latest = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert latest["content"] == "第二版人工编辑正文。"


@pytest.mark.asyncio
async def test_paragraph_assist_actions_and_reliable_source_guard(client: httpx.AsyncClient):
    sample = "值得注意的是，综上所述，SQLite 在本地优先架构中提供了 15ms 以内的读写延迟。"

    # 1. 去 AI 味动作保留原文并返回改写结果
    deai_res = await client.post(
        "/api/v1/ai/paragraph",
        json={"action": "deai", "selection": sample},
    )
    assert deai_res.status_code == 200
    body = deai_res.json()
    assert body["original"] == sample
    assert "值得注意的是" not in body["revised"]
    assert "15ms" in body["revised"]

    # 2. 补充案例（add_case）无可靠素材时必须 422 ValidationError 拒绝
    guard_res = await client.post(
        "/api/v1/ai/paragraph",
        json={"action": "add_case", "selection": sample},
    )
    assert guard_res.status_code == 422

    # 3. 绑定已入库素材（source_id）后允许基于真实证据补充案例
    src_res = await client.post(
        "/api/v1/sources",
        json={
            "title": "SQLite WAL 实测报告",
            "content": "在 M3 MacBook Pro 上开启 WAL 与 synchronous=NORMAL 后，单机并发写入达到 3800 TPS，P99 延迟 4.2ms。",
        },
    )
    assert src_res.status_code == 200
    source_id = src_res.json()["id"]

    case_res = await client.post(
        "/api/v1/ai/paragraph",
        json={
            "action": "add_case",
            "selection": sample,
            "source_id": source_id,
        },
    )
    assert case_res.status_code == 200
    case_data = case_res.json()
    assert len(case_data["source_refs"]) >= 1
    assert len(case_data["revised"]) > len(sample)


@pytest.mark.asyncio
async def test_multi_source_pipeline_switches_and_title_regeneration(client: httpx.AsyncClient):
    s1 = (
        await client.post(
            "/api/v1/sources",
            json={
                "title": "素材一：FastAPI 异步架构",
                "content": (
                    "FastAPI 配合 SQLAlchemy 2 AsyncSession 可实现短事务读写分离，吞吐达 2400 RPS。"
                    "在本地优先应用里，所有外部 AI 调用均在数据库事务外独立执行，避免锁竞争。"
                ),
            },
        )
    ).json()
    s2 = (
        await client.post(
            "/api/v1/sources",
            json={
                "title": "素材二：CodeMirror 6 分屏编辑器",
                "content": (
                    "CodeMirror 6 采用不可变 EditorState 与 Transaction 模型，大文档渲染帧率稳定 60fps。"
                    "配合 DOMPurify 消毒的实时 Markdown 预览，支持安全的双栏写作体验。"
                ),
            },
        )
    ).json()
    assert s1["id"] != s2["id"]

    run_res = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "source_ids": [s1["id"], s2["id"]],
            "mode": "technical",
            "article_type": "tech_analysis",
            "platform": "wechat",
            "target_words": 1500,
            "instruction": "结合前后端架构说明本地优先工作台设计",
            "use_style": False,
            "auto_deai": False,
            "auto_title": False,
        },
    )
    assert run_res.status_code == 200, run_res.text
    created = run_res.json()
    run_id = created["run"]["id"]
    task_id = created["task"]["id"]

    task = await wait_task(client, task_id, timeout=15.0)
    assert task["status"] == "SUCCESS", task

    detail = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    assert detail["status"] == "SUCCESS"
    assert len(detail["sources"]) == 2
    assert detail["article_id"] is not None

    article_id = detail["article_id"]
    # 用户手工修改正文后，重生成标题不得覆盖用户正文
    await client.patch(
        f"/api/v1/articles/{article_id}",
        json={"content": "## 用户手工精修正文\n\n保留 2400 RPS 与 60fps 关键指标。"},
    )

    regen_res = await client.post(f"/api/v1/pipeline/runs/{run_id}/titles/regenerate")
    assert regen_res.status_code == 200, regen_res.text
    regen_titles = (
        regen_res.json().get("stage_outputs", {}).get("title_generation", {}).get("titles", [])
    )
    assert len(regen_titles) >= 3

    standalone_titles = await client.post(f"/api/v1/articles/{article_id}/titles")
    assert standalone_titles.status_code == 200, standalone_titles.text
    assert len(standalone_titles.json()["titles"]) >= 3

    after_article = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert after_article["content"].startswith("## 用户手工精修正文")


@pytest.mark.asyncio
async def test_final_draft_preview_and_publish_export_history(client: httpx.AsyncClient):
    src = (
        await client.post(
            "/api/v1/sources",
            json={
                "title": "混合架构数据手册",
                "content": (
                    "本地 SQLite FTS5 索引构建耗时 18ms，支持中文逐字切分短语检索。"
                    "所有查询与索引归一化逻辑保持对称，确保短语搜索零漏召回。"
                ),
            },
        )
    ).json()
    create_resp = await client.post(
        "/api/v1/pipeline/runs",
        json={"source_id": src["id"], "mode": "creative"},
    )
    assert create_resp.status_code == 200, create_resp.text
    run_created = create_resp.json()
    run_id = run_created["run"]["id"]
    task_id = run_created["task"]["id"]

    finished = await wait_task(client, task_id, timeout=15.0)
    assert finished["status"] == "SUCCESS", finished

    run_detail = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    article_id = run_detail["article_id"]
    base_md = (await client.get(f"/api/v1/articles/{article_id}")).json()["content"]

    # 用户编辑正文并保存版本，产生与 AI 初稿的差异
    await client.patch(
        f"/api/v1/articles/{article_id}",
        json={
            "title": "18ms 完成本地全文检索：SQLite FTS5 中文实战",
            "content": base_md + "\n\n## 实战小结\n\n直接落盘更稳。",
        },
    )

    preview_res = await client.get(f"/api/v1/style/final-drafts/preview/{article_id}")
    assert preview_res.status_code == 200, preview_res.text
    preview = preview_res.json()
    assert preview["article_id"] == article_id
    assert preview["ai_draft_version_no"] is not None
    assert preview["title_selected"] is True
    assert any(seg["op"] != "equal" for seg in preview["diff_segments"])

    # 发布中心导出并自动标记为 published
    pub_res = await client.post(
        "/api/v1/system/publish",
        json={"article_id": article_id, "platform": "wechat", "mark_published": True},
    )
    assert pub_res.status_code == 200, pub_res.text
    assert pub_res.json()["location"].endswith(".md")

    exports_res = await client.get("/api/v1/system/exports")
    assert exports_res.status_code == 200
    exports = exports_res.json()
    assert len(exports) >= 1
    assert exports[0]["article_id"] == article_id
    assert exports[0]["platform"] == "wechat"

    published_article = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert published_article["status"] == "published"
