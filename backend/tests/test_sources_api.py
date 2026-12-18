"""SourceService / API 集成：去重复用、重抓、手动粘贴、任务取消与重试、设置。"""

from __future__ import annotations

import json

import httpx
import respx

from tests.conftest import wait_task

REPO_API = "https://api.github.com/repos/o/r"
RAW_BASE = "https://raw.githubusercontent.com/o/r/main"


def _mock_github_repo():
    respx.get(REPO_API).mock(return_value=httpx.Response(200, json={
        "full_name": "o/r", "description": "integration repo", "stargazers_count": 10,
        "forks_count": 1, "language": "Python", "default_branch": "main",
        "topics": [], "license": {"name": "MIT"}, "homepage": "", "created_at": "",
        "pushed_at": "", "open_issues_count": 0,
    }))
    respx.get(f"{REPO_API}/languages").mock(return_value=httpx.Response(200, json={"Python": 100}))
    respx.get(f"{REPO_API}/git/trees/main?recursive=1").mock(return_value=httpx.Response(200, json={
        "truncated": False,
        "tree": [{"type": "blob", "path": "src/main.py", "size": 100},
                 {"type": "blob", "path": "README.md", "size": 100}],
    }))
    respx.get(f"{REPO_API}/readme").mock(return_value=httpx.Response(200, content=b"# Integration Repo\n\nHello."))
    respx.get(f"{RAW_BASE}/src/main.py").mock(return_value=httpx.Response(200, content=b"print('x')\n"))
    respx.get(f"{REPO_API}/releases?per_page=3").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{REPO_API}/commits?per_page=3").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{REPO_API}/issues?per_page=3&state=open&sort=comments").mock(return_value=httpx.Response(200, json=[]))


async def test_fetch_flow_end_to_end(client):
    with respx.mock:
        _mock_github_repo()
        resp = await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["reused"] is False
        task_id = body["task"]["id"]

        task = await wait_task(client, task_id)
        assert task["status"] == "SUCCESS", task
        source_id = task["result"]["source_id"]

        detail = (await client.get(f"/api/v1/sources/{source_id}")).json()
        assert detail["fetch_status"] == "FETCHED"
        assert detail["source_type"] == "github"
        assert "Integration Repo" in detail["content"]
        assert detail["has_analysis"] is True

        analysis = (await client.get(f"/api/v1/sources/{source_id}/analysis")).json()
        assert analysis["project"] == "o/r"
        assert any(s["key"] == "project_overview" for s in analysis["sections"])

        # 分析报告的每个章节都有 evidence
        for section in analysis["sections"]:
            assert section["evidence"], section["key"]


async def test_duplicate_url_reused(client):
    with respx.mock:
        _mock_github_repo()
        first = (await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r"})).json()
        task = await wait_task(client, first["task"]["id"])
        assert task["status"] == "SUCCESS"

        second = (await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r"})).json()
        assert second["reused"] is True
        assert second["source"]["id"] == first["source"]["id"]

        # force → 重新抓取
        forced = (await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r", "force": True})).json()
        assert forced["reused"] is False


async def test_refetch_endpoint(client):
    with respx.mock:
        _mock_github_repo()
        first = (await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r"})).json()
        task = await wait_task(client, first["task"]["id"])
        source_id = task["result"]["source_id"]

        resp = await client.post(f"/api/v1/sources/{source_id}/refetch")
        assert resp.status_code == 200
        assert resp.json()["task"]["id"] != first["task"]["id"]
        refetch_task = await wait_task(client, resp.json()["task"]["id"])
        assert refetch_task["status"] == "SUCCESS"


async def test_failed_source_then_manual_paste_overrides(client):
    """博客全链路失败 → MANUAL_REQUIRED → 手动粘贴覆盖同一 URL 记录。"""
    with respx.mock:
        respx.get("https://dead.example.com/post").mock(return_value=httpx.Response(500))
        respx.get("https://archive.org/wayback/available?url=https%3A%2F%2Fdead.example.com%2Fpost").mock(
            return_value=httpx.Response(200, json={"archived_snapshots": {}})
        )
        resp = await client.post("/api/v1/sources/fetch", json={"url": "https://dead.example.com/post"})
        task = await wait_task(client, resp.json()["task"]["id"])
        assert task["status"] == "SUCCESS"  # 任务本身成功，状态是 MANUAL_REQUIRED
        assert task["result"]["status"] == "MANUAL_REQUIRED"
        source_id = task["result"]["source_id"]

        detail = (await client.get(f"/api/v1/sources/{source_id}")).json()
        assert detail["fetch_status"] == "MANUAL_REQUIRED"

        # 手动粘贴（不传 URL → 新建）
        manual = (await client.post("/api/v1/sources", json={
            "url": "https://dead.example.com/post",
            "title": "手动标题",
            "content": "这是手动粘贴的正文内容。",
        })).json()
        assert manual["fetch_status"] == "FETCHED"
        assert manual["title"] == "手动标题"
        # url_hash 唯一：应覆盖原 MANUAL_REQUIRED 记录
        assert manual["id"] == source_id

        gone = await client.get(f"/api/v1/sources/{source_id}")
        assert gone.json()["fetch_status"] == "FETCHED"


async def test_rate_limit_error_recorded_on_source(client):
    with respx.mock:
        respx.get(REPO_API).mock(return_value=httpx.Response(403, headers={
            "x-ratelimit-remaining": "0", "x-ratelimit-reset": "1764000000",
        }, json={"message": "rate limited"}))
        resp = await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r"})
        task = await wait_task(client, resp.json()["task"]["id"])
        # 容器 Worker 默认重试 3 次（30s 退避）：首轮失败后处于待重试态也算通过
        assert task["status"] in ("FAILED", "PENDING")
        assert task["attempts"] >= 1
        assert "限流" in (task["last_error"] or "")

        source_id = resp.json()["source"]["id"]
        detail = (await client.get(f"/api/v1/sources/{source_id}")).json()
        assert detail["fetch_status"] == "FAILED"
        assert detail["error_message"]


async def test_inspect_endpoint(client):
    with respx.mock:
        _mock_github_repo()
        resp = await client.post("/api/v1/sources/inspect", json={"url": "https://github.com/o/r"})
        body = resp.json()
        assert body["source_type"] == "github"
        assert body["preview"]["stars"] == 10


async def test_source_fetch_task_cancel_and_retry(client, fast_worker):
    """抓取任务可取消、失败后可手动重试（重试走 FAILED → PENDING）。"""
    await client._transport.app.state.container.worker.stop()  # 停容器 worker，用 fast_worker 控节奏
    await fast_worker.start()
    try:
        with respx.mock:
            # 让 GitHub API 慢响应，制造可取消窗口
            async def slow(request: httpx.Request) -> httpx.Response:
                import asyncio

                await asyncio.sleep(2)
                return httpx.Response(200, json={"full_name": "o/r", "default_branch": "main"})

            respx.get(REPO_API).mock(side_effect=slow)
            resp = await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r"})
            task_id = resp.json()["task"]["id"]

            import asyncio

            await asyncio.sleep(0.3)  # 等任务开跑
            await client.post(f"/api/v1/tasks/{task_id}/cancel")
            # RUNNING 任务的取消异步生效（协作式 + 硬中断），轮询确认
            for _ in range(40):
                await asyncio.sleep(0.1)
                cancelled = (await client.get(f"/api/v1/tasks/{task_id}")).json()
                if cancelled["status"] == "CANCELLED":
                    break
            assert cancelled["status"] == "CANCELLED", cancelled

            # 失败 → 手动重试（mock 限流响应）
            respx.get(REPO_API).mock(return_value=httpx.Response(403, headers={
                "x-ratelimit-remaining": "0", "x-ratelimit-reset": "1764000000",
            }, json={}))
            retry = (await client.post(f"/api/v1/tasks/{task_id}/retry")).json()
            # fast_worker 轮询间隔 0.05s，重试后可能已被立即认领，PENDING/RUNNING 均属正常
            assert retry["status"] in ("PENDING", "RUNNING")
            retried = await wait_task(client, task_id)
            assert retried["status"] == "FAILED"  # 重跑后依然限流失败，但完成了完整重试轮次
    finally:
        await fast_worker.stop()


async def test_github_token_setting_masked_and_used(client):
    # 设置 Token（脱敏返回）
    put = (await client.put("/api/v1/settings/github", json={"token": "ghp_secret_token_123456"})).json()
    assert "ghp_secret_token_123456" not in json.dumps(put)
    assert "****" in put["token"]

    with respx.mock:
        # mock 全部下游端点，repo 元数据端点带 capture 验证 Authorization
        seen: dict = {}

        def capture_repo(request: httpx.Request) -> httpx.Response:
            seen["auth"] = request.headers.get("authorization")
            return httpx.Response(200, json={
                "full_name": "o/r", "description": "integration repo", "stargazers_count": 10,
                "forks_count": 1, "language": "Python", "default_branch": "main",
                "topics": [], "license": {"name": "MIT"}, "homepage": "", "created_at": "",
                "pushed_at": "", "open_issues_count": 0,
            })

        respx.get(REPO_API).mock(side_effect=capture_repo)
        respx.get(f"{REPO_API}/languages").mock(return_value=httpx.Response(200, json={"Python": 100}))
        respx.get(f"{REPO_API}/git/trees/main?recursive=1").mock(return_value=httpx.Response(200, json={
            "truncated": False,
            "tree": [{"type": "blob", "path": "src/main.py", "size": 100},
                     {"type": "blob", "path": "README.md", "size": 100}],
        }))
        respx.get(f"{REPO_API}/readme").mock(return_value=httpx.Response(200, content=b"# Token Repo\n\nHello."))
        respx.get(f"{RAW_BASE}/src/main.py").mock(return_value=httpx.Response(200, content=b"print('x')\n"))
        respx.get(f"{REPO_API}/releases?per_page=3").mock(return_value=httpx.Response(200, json=[]))
        respx.get(f"{REPO_API}/commits?per_page=3").mock(return_value=httpx.Response(200, json=[]))
        respx.get(f"{REPO_API}/issues?per_page=3&state=open&sort=comments").mock(return_value=httpx.Response(200, json=[]))

        resp = await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r"})
        task = await wait_task(client, resp.json()["task"]["id"])
        assert task["status"] == "SUCCESS", task
        assert seen["auth"] == "Bearer ghp_secret_token_123456"

    # 清除（None 语义）
    cleared = (await client.put("/api/v1/settings/github", json={"token": None})).json()
    assert cleared["token"] == ""


async def test_sources_list_and_delete(client):
    with respx.mock:
        _mock_github_repo()
        await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r"})
        items = (await client.get("/api/v1/sources")).json()
        assert items["total"] >= 1
        sid = items["items"][0]["id"]

        deleted = await client.delete(f"/api/v1/sources/{sid}")
        assert deleted.status_code == 200
        assert (await client.get("/api/v1/sources")).json()["total"] == 0
