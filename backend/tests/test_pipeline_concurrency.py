"""Pipeline 整篇重新生成并发安全与文章版本一致性测试。

覆盖 7 类并发/恢复场景，且都验证最终数据库中的文章内容与版本顺序，而非只看 API 状态：
1. 同时点击两次重新生成 —— 只创建一个新 run；
2. 旧 run 中断后新 run 立即开始 —— 租约转移、token 递增；
3. 旧 run 延迟完成 —— fencing token 失配，不能覆盖新内容；
4. 两个不同 run 争抢同一文章 —— 只有一个拿到提交权，不同文章可并行；
5. 用户在生成期间手工编辑文章 —— updated_at 乐观锁检出冲突，不覆盖人工编辑；
6. 数据库提交成功但 worker 未标记任务成功 —— 重跑幂等，不重复版本；
7. 应用重启后恢复 —— 僵尸 run 收尾释放租约，重新生成不重复建文章/版本。
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from mediaflow.core.errors import InvalidStateError
from mediaflow.db.base import utcnow
from mediaflow.models.article import Article, ArticleGenerationLease, ArticleVersion
from mediaflow.models.pipeline import (
    RUN_CANCELLED,
    RUN_RUNNING,
    RUN_SUCCESS,
    GenerationRun,
)
from mediaflow.pipeline.runner import PipelineRunner
from mediaflow.services.article_service import ArticleService
from mediaflow.services.generation_lease import ArticleGenerationLeaseService
from mediaflow.services.pipeline_service import PipelineService
from tests.test_pipeline import _wait_run_status


def _factory(app):
    return app.state.container.session_factory


async def _seed_success_run(client, marker: str = "v1") -> tuple[str, str]:
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": f"素材 {marker}：顺序写速度提升 42%，默认开启 WAL 模式，向量检索命中率提升 30%。",
        "manual_title": f"性能工具 {marker}",
        "instruction": "突出性能数据",
        "target_words": 1200,
    })
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == RUN_SUCCESS, run.get("error_message")
    return run_id, str(run["article_id"])


async def _lease(app, article_id: str) -> tuple[str | None, int]:
    async with _factory(app)() as session:
        row = (
            await session.execute(
                select(ArticleGenerationLease).where(
                    ArticleGenerationLease.article_id == article_id
                )
            )
        ).scalars().first()
        return (row.run_id, int(row.token)) if row else (None, 0)


async def _article_state(app, article_id: str) -> dict:
    """从数据库读取文章正文、版本号、版本顺序（验证最终状态而非 API 返回）。"""
    async with _factory(app)() as session:
        article = await session.get(Article, article_id)
        assert article is not None
        versions = (
            await session.execute(
                select(ArticleVersion)
                .where(ArticleVersion.article_id == article_id)
                .order_by(ArticleVersion.version_no)
            )
        ).scalars().all()
        return {
            "content": article.content,
            "title": article.title,
            "version_no": int(article.current_version_no),
            "updated_at": article.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "versions": [
                (int(v.version_no), v.source, v.content)
                for v in versions
            ],
        }


async def _insert_active_run(app, article_id: str, status: str = RUN_RUNNING) -> str:
    async with _factory(app)() as session:
        run = GenerationRun(
            article_id=article_id,
            mode="creative",
            status=status,
            target_words=1200,
            config_snapshot={},
            extra={},
        )
        session.add(run)
        await session.commit()
        return run.id


async def _create_article(app, title: str, content: str) -> str:
    async with _factory(app)() as session:
        article = Article(title=title, content=content, tags="[]")
        session.add(article)
        await session.commit()
        return article.id


async def _ensure_lease(app, article_id: str, run_id: str, token: int) -> None:
    """为测试构造租约行（首次生成的新文章不建租约，只有复用文章生成才建）。"""
    async with _factory(app)() as session:
        lease = await session.get(ArticleGenerationLease, article_id)
        if lease is None:
            session.add(
                ArticleGenerationLease(
                    article_id=article_id,
                    run_id=run_id,
                    token=token,
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
            )
        else:
            lease.run_id = run_id
            lease.token = token
        await session.commit()


# ---------------------------------------------------------------------------
# 场景 1：同时点击两次重新生成
# ---------------------------------------------------------------------------


async def test_double_click_regenerate_creates_only_one_run(client, app, scripted_provider):
    original_id, article_id = await _seed_success_run(client)
    before = await _article_state(app, article_id)

    r1, r2 = await asyncio.gather(
        client.post(f"/api/v1/pipeline/runs/{original_id}/regenerate", json={}),
        client.post(f"/api/v1/pipeline/runs/{original_id}/regenerate", json={}),
    )
    assert sorted((r1.status_code, r2.status_code)) == [200, 409], (r1.text, r2.text)
    rejected = r1 if r1.status_code == 409 else r2
    assert rejected.json()["code"] == "generation_in_progress"
    accepted = r1 if r1.status_code == 200 else r2
    new_run = await _wait_run_status(client, accepted.json()["run"]["id"])
    assert new_run["status"] == RUN_SUCCESS, new_run.get("error_message")

    # 数据库核对：针对该文章只多出一个 run（被拒绝的请求已清理占位 run）
    async with _factory(app)() as session:
        run_ids = (
            await session.execute(
                select(GenerationRun.id).where(GenerationRun.article_id == article_id)
            )
        ).scalars().all()
    assert len(run_ids) == 2, run_ids

    after = await _article_state(app, article_id)
    assert after["version_no"] == before["version_no"] + 1
    assert [v[0] for v in after["versions"]] == sorted(v[0] for v in after["versions"])


# ---------------------------------------------------------------------------
# 场景 2：旧 run 中断后新 run 立即开始
# ---------------------------------------------------------------------------


async def test_cancel_then_new_run_takes_over_immediately(client, app, scripted_provider):
    run_id, article_id = await _seed_success_run(client)
    old_run_id = await _insert_active_run(app, article_id, RUN_RUNNING)
    await _ensure_lease(app, article_id, old_run_id, 5)

    resp = await client.post(f"/api/v1/pipeline/runs/{old_run_id}/cancel")
    assert resp.status_code == 200, resp.text
    holder, token = await _lease(app, article_id)
    assert holder is None, "取消后租约必须立即失效"
    assert token == 5, "取消不应重置 token"

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/regenerate", json={})
    assert resp.status_code == 200, resp.text
    new_run_id = resp.json()["run"]["id"]
    holder, token = await _lease(app, article_id)
    assert holder == new_run_id
    assert token == 6

    new_run = await _wait_run_status(client, new_run_id)
    assert new_run["status"] == RUN_SUCCESS, new_run.get("error_message")
    assert new_run["article_id"] == article_id


# ---------------------------------------------------------------------------
# 场景 3：旧 run 延迟完成
# ---------------------------------------------------------------------------


async def test_late_stale_run_cannot_overwrite_new_content(client, app, scripted_provider):
    _, article_id = await _seed_success_run(client)
    before = await _article_state(app, article_id)
    stale_run_id = await _insert_active_run(app, article_id, RUN_RUNNING)
    new_run_id = await _insert_active_run(app, article_id, RUN_RUNNING)
    await _ensure_lease(app, article_id, new_run_id, 2)

    service = ArticleService(_factory(app))
    # 新 run（token=2）先提交 v2
    await service.persist_ai_result(
        article_id=article_id,
        title="新版本标题",
        content="新 run 的内容 v2",
        note="管线生成",
        bind_run_id=new_run_id,
        expected_lease_token=2,
        expected_version_no=before["version_no"],
        expected_updated_at=before["updated_at"],
    )
    after_new = await _article_state(app, article_id)
    assert "新 run 的内容 v2" in after_new["content"]

    # 旧 run（token=1，已被抢占）迟到提交：即使 run 状态仍是 RUNNING 也无资格
    with pytest.raises(InvalidStateError) as exc:
        await service.persist_ai_result(
            article_id=article_id,
            title="旧版本标题",
            content="旧 run 迟到覆盖 v1",
            note="管线生成",
            bind_run_id=stale_run_id,
            expected_lease_token=1,
            expected_version_no=before["version_no"],
            expected_updated_at=before["updated_at"],
        )
    assert exc.value.code == "lease_lost"

    final = await _article_state(app, article_id)
    assert final["content"] == after_new["content"]
    assert final["version_no"] == after_new["version_no"]
    assert final["versions"] == after_new["versions"]


# ---------------------------------------------------------------------------
# 场景 4：两个不同 run 争抢同一文章 / 不同文章并行
# ---------------------------------------------------------------------------


async def test_lease_single_winner_per_article_and_parallel_across_articles(app):
    async with _factory(app)() as session:
        a1 = Article(title="A1", content="正文 A1", tags="[]")
        a2 = Article(title="A2", content="正文 A2", tags="[]")
        session.add_all([a1, a2])
        await session.commit()
        article_a1, article_a2 = a1.id, a2.id

    r1 = await _insert_active_run(app, article_a1)
    r2 = await _insert_active_run(app, article_a1)
    r3 = await _insert_active_run(app, article_a2)

    leases = ArticleGenerationLeaseService(_factory(app))
    token1 = await leases.acquire(article_a1, r1)
    assert token1 is not None
    assert await leases.acquire(article_a1, r2) is None  # 同一文章已被 r1 持有

    # 不同文章可并行获取租约
    token3 = await leases.acquire(article_a2, r3)
    assert token3 is not None
    assert await leases.is_current(article_a1, r1, token1)
    assert not await leases.is_current(article_a1, r2, 2)

    # r1 终态后 r2 才能抢到，token 严格递增
    async with _factory(app)() as session:
        row = await session.get(GenerationRun, r1)
        row.status = RUN_CANCELLED
        await session.commit()
    token2 = await leases.acquire(article_a1, r2)
    assert token2 is not None and token2 > token1


# ---------------------------------------------------------------------------
# 场景 5：用户在生成期间手工编辑
# ---------------------------------------------------------------------------


async def test_manual_edit_during_generation_blocks_persist(client, app):
    _, article_id = await _seed_success_run(client)
    before = await _article_state(app, article_id)
    run_id = await _insert_active_run(app, article_id, RUN_RUNNING)
    await _ensure_lease(app, article_id, run_id, 3)

    # 用户手工编辑（update 不改版本号，只改正文与 updated_at）
    await ArticleService(_factory(app)).update(article_id, content="用户手工编辑的内容")

    with pytest.raises(InvalidStateError) as exc:
        await ArticleService(_factory(app)).persist_ai_result(
            article_id=article_id,
            title="AI 覆盖标题",
            content="AI 试图覆盖的内容",
            note="管线生成",
            bind_run_id=run_id,
            expected_lease_token=3,
            expected_version_no=before["version_no"],
            expected_updated_at=before["updated_at"],
        )
    assert exc.value.code == "manual_edit_conflict"

    final = await _article_state(app, article_id)
    assert final["content"] == "用户手工编辑的内容"
    assert final["version_no"] == before["version_no"]  # 未产生新版本、未覆盖人工编辑


# ---------------------------------------------------------------------------
# 场景 6：DB 提交成功但 worker 未标记任务成功 -> 重跑幂等
# ---------------------------------------------------------------------------


async def test_worker_retry_after_persist_is_idempotent(client, app, scripted_provider):
    run_id, article_id = await _seed_success_run(client)
    before = await _article_state(app, article_id)

    # 模拟 commit 成功但 worker 崩溃在标记成功前：run 仍是 RUNNING，文章版本已写入
    async with _factory(app)() as session:
        row = await session.get(GenerationRun, run_id)
        row.status = RUN_RUNNING
        await session.commit()

    status = await PipelineRunner(_factory(app)).execute(run_id)
    assert status == RUN_SUCCESS

    after = await _article_state(app, article_id)
    assert after["content"] == before["content"]
    assert after["version_no"] == before["version_no"]
    assert after["versions"] == before["versions"]


# ---------------------------------------------------------------------------
# 场景 7：应用重启后恢复
# ---------------------------------------------------------------------------


async def test_restart_recovery_releases_lease_and_regenerates(client, app, scripted_provider):
    run_id, article_id = await _seed_success_run(client)
    before = await _article_state(app, article_id)
    zombie_id = await _insert_active_run(app, article_id, RUN_RUNNING)
    await _ensure_lease(app, article_id, zombie_id, 8)

    container = app.state.container
    service = PipelineService(_factory(app), task_service=container.task_service)
    assert await service.reconcile_orphan_runs() >= 1
    holder, token = await _lease(app, article_id)
    assert holder is None, "僵尸 run 收尾后租约应失效"
    assert token == 8

    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/regenerate", json={})
    assert resp.status_code == 200, resp.text
    new_run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert new_run["status"] == RUN_SUCCESS, new_run.get("error_message")
    assert new_run["article_id"] == article_id

    after = await _article_state(app, article_id)
    assert after["version_no"] == before["version_no"] + 1
    assert [v[0] for v in after["versions"]] == sorted(v[0] for v in after["versions"])
    async with _factory(app)() as session:
        article_ids = (
            await session.execute(
                select(GenerationRun.article_id).where(GenerationRun.article_id == article_id)
            )
        ).scalars().all()
    assert len(article_ids) == 3  # 原 run + 僵尸 run + 新 run，都指向同一篇文章
