"""Prompt 07 第五节：性能与稳定性专项测试。

覆盖：SQLite 并发写、Worker 并发边界、任务只执行一次、图片下载大小上限、
大型 GitHub 仓库树分析与采样预算、AI 超时与 Token 上限、上下文截断。
"""

from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest
import respx

from mediaflow.ai.base import GenerateRequest
from mediaflow.ai.openai_provider import OpenAIProvider
from mediaflow.core.errors import ExternalServiceError
from mediaflow.pipeline.context import GenerationContext
from mediaflow.sources.github.analyzer import (
    DEFAULT_LIMITS,
    RepositoryAnalyzer,
    TreeFile,
)
from mediaflow.tasks.registry import register_handler
from mediaflow.tasks.worker import TaskWorker


def _unique_type(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


async def test_worker_concurrency_bounded_and_once(app):
    """Worker 并发受 concurrency 限制，队列中的任务每个只执行一次。"""
    container = app.state.container
    await container.worker.stop()
    worker = TaskWorker(
        container.session_factory,
        container.hub,
        concurrency=2,
        poll_interval=0.02,
        run_recovery=False,
    )
    task_type = _unique_type("bounded")
    state = {"active": 0, "max_active": 0}
    runs: dict[str, int] = {}

    async def handler(ctx):
        key = ctx.payload.get("key", "")
        runs[key] = runs.get(key, 0) + 1
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        try:
            await asyncio.sleep(0.12)
        finally:
            state["active"] -= 1
        return {"key": key}

    register_handler(task_type, handler)
    tasks = [
        await container.task_service.create(task_type, {"key": f"k{i}"})
        for i in range(6)
    ]
    await worker.start()
    try:
        current = []
        for _ in range(120):
            await asyncio.sleep(0.05)
            current = [await container.task_service.get(t.id) for t in tasks]
            if all(t.status == "SUCCESS" for t in current):
                break
    finally:
        await worker.stop()

    assert all(t.status == "SUCCESS" for t in current), [t.status for t in current]
    assert state["max_active"] == 2, "并发数应恰好填满 2 个槽位且不超过上限"
    assert runs == {f"k{i}": 1 for i in range(6)}
    assert all(t.attempts == 1 for t in current)


async def test_concurrent_sqlite_writes_without_lock_failure(client):
    """并发写入（12 个文章创建 + 并发设置更新）全部成功，不出现 database is locked。"""
    creates = [
        client.post("/api/v1/articles", json={
            "title": f"并发文章 {i}",
            "content": f"并发写入内容 {i}",
        })
        for i in range(12)
    ]
    settings_keys = ["publish", "backup", "trending", "publish", "backup", "trending"]
    settings_updates = [
        client.put(f"/api/v1/settings/{key}", json={"note": f"n{i}"})
        for i, key in enumerate(settings_keys)
    ]
    results = await asyncio.gather(*creates, *settings_updates)
    assert [r.status_code for r in results[:12]] == [200] * 12, [
        r.text for r in results[:12] if r.status_code != 200
    ]
    assert [r.status_code for r in results[12:]] == [200] * 6

    listed = (await client.get("/api/v1/articles", params={"limit": 100})).json()
    assert listed["total"] == 12


async def test_large_repo_tree_analysis_respects_limits():
    """大型仓库（5000 条树条目 + 大量噪声）分析有界、采样不超预算。"""
    entries: list[tuple[str, int]] = []
    for i in range(1500):
        entries.append((f"node_modules/pkg{i}/index.js", 4000))
    for i in range(500):
        entries.append((f"dist/assets/chunk{i}.min.js", 500000))
    for i in range(500):
        entries.append((f"assets/img{i}.png", 3000))
    for i in range(200):
        entries.append((f"tests/test_{i}.py", 800))
    for i in range(2300):
        entries.append((f"src/module_{i}/engine.py", 2000))
    entries.append(("README.md", 5000))
    tree = {
        "tree": [{"type": "blob", "path": p, "size": s} for p, s in entries],
        "truncated": True,
    }

    analyzer = RepositoryAnalyzer()
    files = analyzer.analyze_tree(tree, primary_languages=("Python",))
    paths = [f.path for f in files]
    assert not any("node_modules" in p for p in paths)
    assert not any(p.startswith("dist/") for p in paths)
    assert not any(p.endswith(".png") for p in paths)
    assert analyzer.tree_stats["excluded"] >= 2500
    assert len(files) <= DEFAULT_LIMITS["max_tree_entries"]

    plan = analyzer.plan(files)
    assert len(plan["source"]) == DEFAULT_LIMITS["max_source_files"]
    assert len(plan["doc"]) <= DEFAULT_LIMITS["max_doc_files"]
    assert len(plan["config"]) <= DEFAULT_LIMITS["max_config_files"]
    assert len(plan["dependency"]) <= 2

    # 字符预算：即使每个文件都超长，截断后总量仍守上限
    analyzer.reset_budget()
    plan = analyzer.plan(files)
    sampled = [
        f
        for key in ("source", "doc", "config", "dependency")
        for f in plan[key]
    ]
    for index, item in enumerate(sampled):
        category = item.category if item.category in ("readme", "doc", "config", "dependency") else "source"
        analyzer.truncate(f"file_{index}.py", category, "x" * 50_000)
    assert analyzer.total_chars <= DEFAULT_LIMITS["max_total_chars"] + 500

    # 树条目硬上限：max_tree_entries 可被覆盖
    capped = RepositoryAnalyzer(limits={**DEFAULT_LIMITS, "max_tree_entries": 50})
    capped_files = capped.analyze_tree(tree)
    assert len(capped_files) <= 50


async def test_oversized_image_download_rejected(client, app, image_server, monkeypatch):
    """图片下载超过大小上限时任务失败，不落入存储。"""
    await app.state.container.worker.stop()
    worker = TaskWorker(
        app.state.container.session_factory,
        app.state.container.hub,
        concurrency=1,
        poll_interval=0.02,
        run_recovery=False,
        retry_backoff_base_seconds=0.01,
    )
    import mediaflow.services.asset_service as asset_module

    monkeypatch.setattr(asset_module, "DEFAULT_MAX_DOWNLOAD_BYTES", 16)

    resp = await client.post("/api/v1/assets/download", json={"url": f"{image_server}/img.png"})
    assert resp.status_code == 200
    task_id = resp.json()["id"]
    await worker.start()
    try:
        current: dict = {}
        for _ in range(120):
            await asyncio.sleep(0.05)
            current = (await client.get(f"/api/v1/tasks/{task_id}")).json()
            if current["status"] == "FAILED":
                break
    finally:
        await worker.stop()

    assert current["status"] == "FAILED", current
    assert "超过大小上限" in (current.get("last_error") or "")
    assets = (await client.get("/api/v1/assets")).json()
    assert assets["total"] == 0


def test_truncate_with_note_budget_edges():
    short = "短素材"
    assert GenerationContext.truncate_with_note(short, 100) == short
    long_text = "a" * 500
    clipped = GenerationContext.truncate_with_note(long_text, 100, "素材")
    assert clipped.startswith("a" * 100)
    assert "因上下文预算被截断" in clipped
    assert "原始长度 500 字符" in clipped


@respx.mock
async def test_ai_timeout_surfaces_readable_error():
    """AI Provider 网络超时 → 可读 ExternalServiceError，不泄露堆栈细节。"""
    respx.post("https://api.example.com/v1/chat/completions").mock(
        side_effect=httpx.ReadTimeout("timed out")
    )
    provider = OpenAIProvider(
        api_key="sk-test", model="gpt-4o-mini", base_url="https://api.example.com/v1",
        timeout_seconds=5,
    )
    with pytest.raises(ExternalServiceError) as exc_info:
        await provider.generate(GenerateRequest(prompt="hi", max_tokens=16))
    assert "请求失败" in str(exc_info.value)


@respx.mock
async def test_ai_request_enforces_max_tokens_and_handles_truncated_finish():
    """max_tokens 原样传给模型；finish_reason=length（Token 截断）可被上层识别。"""
    captured: dict = {}

    def _responder(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={
            "model": "gpt-4o-mini",
            "choices": [{"message": {"content": "被截断"}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 12000, "completion_tokens": 8},
        })

    respx.post("https://api.example.com/v1/chat/completions").mock(side_effect=_responder)
    provider = OpenAIProvider(
        api_key="sk-test", model="gpt-4o-mini", base_url="https://api.example.com/v1",
    )
    result = await provider.generate(GenerateRequest(
        prompt="很长的输入", max_tokens=2048, temperature=0.3,
    ))
    assert captured["max_tokens"] == 2048
    assert captured["temperature"] == 0.3
    assert result.finish_reason == "length"
    assert result.output_tokens == 8
    assert result.input_tokens == 12000


def test_tree_file_dataclass_limits_sane():
    """采样默认值符合规格，避免把整仓塞进 Prompt。"""
    assert DEFAULT_LIMITS["max_source_files"] <= 20
    assert DEFAULT_LIMITS["max_total_chars"] == 150000
    assert TreeFile(path="a.py", size=1).category == "source"
