"""Prompt 07 端到端验收场景（A GitHub / B 博客 / C 个人风格进化 / D 服务重启）。"""

from __future__ import annotations

import asyncio
import json
import re

import httpx
import pytest
import respx

from mediaflow.app import create_app
from tests.conftest import wait_task

REPO_API = "https://api.github.com/repos/o/r"
RAW_BASE = "https://raw.githubusercontent.com/o/r/main"

README = """# Demo Project

一款用于演示的采样工具。

## Features

- 功能一：快速抓取
- 功能二：智能采样
- 功能三：结构化报告

## Architecture

整体架构分为采集层与解析层。

![架构图](docs/architecture.png)
![badge](https://img.shields.io/badge/build-passing)
"""

MAIN_PY = 'def main():\n    print("hello from demo")\n'
PKG = json.dumps({"name": "demo", "dependencies": {"react": "^18"}, "devDependencies": {}})

BLOG_HTML = """
<html><head><title>测试文章标题</title>
<meta property="og:title" content="测试文章标题">
<meta property="og:description" content="这是描述">
<meta name="author" content="张三">
<meta property="article:published_time" content="2026-11-01T08:00:00Z">
</head><body>
<nav>导航</nav>
<article>
<h1>测试文章标题</h1>
<p>这是正文第一段，包含足够长的内容用于提取器识别。</p>
<p>第二段讨论性能优化的实践经验与踩坑记录，内容足够丰富以通过正文判定阈值。</p>
<pre><code>print("hello")</code></pre>
<img src="/images/chart.png">
<img src="https://cdn.example.com/hero.png">
</article>
<footer>版权所有</footer>
</body></html>
"""


def _clean_deai(prompt: str) -> str:
    """ScriptedProvider 的 deai 默认会把模板尾部规则一起返回；这里只取文章正文。"""
    tail = prompt.split("文章全文：", 1)[-1]
    return tail.split("\n\n规则：", 1)[0].strip()


def _use_clean_deai(scripted_provider) -> None:  # noqa: ANN001
    scripted_provider.hooks["deai"] = _clean_deai


async def _wait_run(client: httpx.AsyncClient, run_id: str, timeout: float = 20.0) -> dict:
    run: dict = {}
    for _ in range(int(timeout * 10)):
        resp = await client.get(f"/api/v1/pipeline/runs/{run_id}")
        assert resp.status_code == 200
        run = resp.json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
        await asyncio.sleep(0.1)
    return run


async def _wait_assets(
    client: httpx.AsyncClient, source_id: str, expected: int, timeout: float = 8.0
) -> list[dict]:
    items: list[dict] = []
    for _ in range(int(timeout * 10)):
        resp = await client.get("/api/v1/assets", params={"source_id": source_id})
        payload = resp.json()
        items = payload["items"]
        if payload["total"] >= expected:
            return items
        await asyncio.sleep(0.1)
    return items


def _mock_github(png_bytes: bytes) -> None:
    respx.get(REPO_API).mock(return_value=httpx.Response(200, json={
        "full_name": "o/r", "description": "demo repo", "stargazers_count": 120,
        "forks_count": 7, "language": "Python", "default_branch": "main",
        "topics": ["demo"], "license": {"name": "MIT"}, "homepage": "",
        "created_at": "2026-01-01T00:00:00Z", "pushed_at": "2026-11-01T00:00:00Z",
        "open_issues_count": 2,
    }))
    respx.get(f"{REPO_API}/languages").mock(
        return_value=httpx.Response(200, json={"Python": 9000, "Shell": 300})
    )
    respx.get(f"{REPO_API}/git/trees/main?recursive=1").mock(
        return_value=httpx.Response(200, json={
            "truncated": False,
            "tree": [
                {"type": "blob", "path": "README.md", "size": 500},
                {"type": "blob", "path": "src/main.py", "size": 200},
                {"type": "blob", "path": "src/engine.py", "size": 3000},
                {"type": "blob", "path": "package.json", "size": 100},
                {"type": "blob", "path": "docs/architecture.md", "size": 600},
                {"type": "blob", "path": "node_modules/x.js", "size": 999},
                {"type": "blob", "path": "tests/test_main.py", "size": 100},
            ],
        })
    )
    respx.get(f"{REPO_API}/readme").mock(
        return_value=httpx.Response(200, content=README.encode())
    )
    respx.get(f"{RAW_BASE}/src/main.py").mock(
        return_value=httpx.Response(200, content=MAIN_PY.encode())
    )
    respx.get(f"{RAW_BASE}/src/engine.py").mock(
        return_value=httpx.Response(200, content=MAIN_PY.encode())
    )
    respx.get(f"{RAW_BASE}/package.json").mock(
        return_value=httpx.Response(200, content=PKG.encode())
    )
    respx.get(f"{RAW_BASE}/docs/architecture.md").mock(
        return_value=httpx.Response(
            200, content="# Architecture\n\n采集层 → 解析层。\n\n![流程图](img/flow.png)".encode()
        )
    )
    respx.get(f"{RAW_BASE}/docs/architecture.png").mock(
        return_value=httpx.Response(200, content=png_bytes)
    )
    respx.get(f"{REPO_API}/releases?per_page=3").mock(
        return_value=httpx.Response(200, json=[
            {"tag_name": "v1.1.0", "published_at": "2026-10-01T00:00:00Z", "body": "release notes"}
        ])
    )
    respx.get(f"{REPO_API}/commits?per_page=3").mock(
        return_value=httpx.Response(200, json=[
            {"commit": {"message": "feat: add analyzer"}}
        ])
    )
    respx.get(f"{REPO_API}/issues?per_page=3&state=open&sort=comments").mock(
        return_value=httpx.Response(200, json=[
            {"number": 5, "title": "bug in parser", "state": "open"}
        ])
    )


@pytest.mark.asyncio
async def test_scenario_a_github_repo_creation(
    app, client: httpx.AsyncClient, png_bytes: bytes, scripted_provider
):
    """场景 A：GitHub 仓库 → 抓取/分析/图片/管线生成/去 AI 味/终稿与来源引用。"""
    _use_clean_deai(scripted_provider)
    with respx.mock:
        _mock_github(png_bytes)

        # 1. 输入公开 GitHub 仓库 URL，触发抓取任务
        resp = await client.post("/api/v1/sources/fetch", json={"url": "https://github.com/o/r"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["reused"] is False
        task = await wait_task(client, body["task"]["id"], timeout=15)
        assert task["status"] == "SUCCESS", task
        source_id = task["result"]["source_id"]

        # 2. 仓库信息 / README / 目录树 / 核心源码采样 / 图片提取
        detail = (await client.get(f"/api/v1/sources/{source_id}")).json()
        assert detail["source_type"] == "github"
        assert detail["fetch_status"] == "FETCHED"
        assert detail["title"] == "o/r"
        assert "Demo Project" in detail["content"]
        assert detail["has_analysis"] is True

        analysis = (await client.get(f"/api/v1/sources/{source_id}/analysis")).json()
        assert analysis["project"] == "o/r"
        section_keys = {s["key"] for s in analysis["sections"]}
        assert {"project_overview", "directory_structure", "important_files",
                "key_implementation_details", "references"} <= section_keys
        for section in analysis["sections"]:
            assert section["evidence"], f"章节缺少证据: {section['key']}"
        sampled_paths = [f["path"] for f in analysis["sampling"]["files"]]
        assert "src/main.py" in sampled_paths and "src/engine.py" in sampled_paths
        assert not any("node_modules" in p for p in sampled_paths)
        assert any(
            "docs/architecture.png" in img["url"] for img in analysis["extracted_images"]
        )

        # 图片真实下载并落入 StorageProvider
        assets = await _wait_assets(client, source_id, 1)
        assert assets, "GitHub README 图片应下载入库"
        assert assets[0]["relative_path"].startswith("images/")
        storage = app.state.container.storage
        assert await storage.exists(assets[0]["relative_path"])

        # 3. 基于来源创建生成任务 → 12 阶段（含 AI 分析/大纲/生成/去 AI 味）
        resp = await client.post("/api/v1/pipeline/runs", json={
            "mode": "technical",
            "source_id": source_id,
            "target_words": 1500,
            "instruction": "面向后端开发者解读",
        })
        assert resp.status_code == 200
        run_id = resp.json()["run"]["id"]
        run = await _wait_run(client, run_id)
        assert run["status"] == "SUCCESS", run.get("error_message")
        assert len(run["stage_runs"]) >= 7
        assert "GitHub 仓库分析" in scripted_provider.prompts["understand"][0]
        assert "Stars 120" in scripted_provider.prompts["understand"][0]
        assert any("仓库分析报告" in p for p in scripted_provider.prompts.get("writing", []))

        # AI 分析 / 大纲 / 文章生成 / 去 AI 味
        outputs = run["stage_outputs"]
        assert outputs["understand"]["summary"]
        assert len(outputs["outline"]["sections"]) >= 3
        assert outputs["writing"]["sections"]
        assert outputs["deai"]["content"]
        assert outputs["deai"].get("skipped") is False

        # 4. 保存终稿 + 引用来源
        article_id = run["article_id"]
        article = (await client.get(f"/api/v1/articles/{article_id}")).json()
        assert "## 参考来源" in article["content"]
        assert "https://github.com/o/r" in article["content"]
        assert outputs["final_validation"]["source_references"][0]["url"] == "https://github.com/o/r"
        versions = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
        assert versions[0]["source"] == "ai"
        assert "## 参考来源" in (
            await client.get(f"/api/v1/articles/{article_id}/versions/{versions[0]['version_no']}")
        ).json()["content"]

        # 5. 可导出为发布包（验收工作流收尾）
        export = await client.post("/api/v1/publish/export", json={
            "article_id": article_id, "format": "markdown",
        })
        assert export.status_code == 200
        assert export.json()["status"] == "SUCCESS"


@pytest.mark.asyncio
async def test_scenario_b_blog_creation(
    app, client: httpx.AsyncClient, png_bytes: bytes, scripted_provider
):
    """场景 B：博客 URL → 正文抓取 / 图片提取 / 正文生成 / 引用来源。"""
    _use_clean_deai(scripted_provider)
    with respx.mock:
        respx.get("https://blog.csdn.net/post-1").mock(
            return_value=httpx.Response(200, content=BLOG_HTML.encode())
        )
        respx.get("https://blog.csdn.net/images/chart.png").mock(
            return_value=httpx.Response(200, content=png_bytes)
        )
        respx.get("https://cdn.example.com/hero.png").mock(
            return_value=httpx.Response(200, content=png_bytes)
        )

        resp = await client.post(
            "/api/v1/sources/fetch", json={"url": "https://blog.csdn.net/post-1"}
        )
        assert resp.status_code == 200
        task = await wait_task(client, resp.json()["task"]["id"], timeout=15)
        assert task["status"] == "SUCCESS", task
        source_id = task["result"]["source_id"]

        detail = (await client.get(f"/api/v1/sources/{source_id}")).json()
        assert detail["source_type"] == "blog"
        assert detail["fetch_status"] == "FETCHED"
        assert detail["title"] == "测试文章标题"
        assert "性能优化" in detail["content"]
        assert detail["metadata"].get("method") in ("direct", "direct_bs4")

        assets = await _wait_assets(client, source_id, 2)
        assert len(assets) >= 2, f"博客图片应提取并下载: {assets}"
        storage = app.state.container.storage
        for asset in assets:
            assert asset["relative_path"].startswith("images/")
            assert await storage.exists(asset["relative_path"])

        resp = await client.post("/api/v1/pipeline/runs", json={
            "mode": "summary",
            "source_id": source_id,
            "target_words": 1200,
            "instruction": "总结博客的实践经验",
        })
        assert resp.status_code == 200
        run_id = resp.json()["run"]["id"]
        run = await _wait_run(client, run_id)
        assert run["status"] == "SUCCESS", run.get("error_message")

        # 素材来自已抓取来源（不重新抓取）
        assert any("性能优化" in p for p in scripted_provider.prompts.get("understand", []))
        article_id = run["article_id"]
        article = (await client.get(f"/api/v1/articles/{article_id}")).json()
        assert "## 参考来源" in article["content"]
        assert "https://blog.csdn.net/post-1" in article["content"]
        refs = run["stage_outputs"]["final_validation"]["source_references"]
        assert refs and refs[0]["url"] == "https://blog.csdn.net/post-1"
        assert refs[0]["source_type"] == "blog"


@pytest.mark.asyncio
async def test_scenario_c_personal_style_evolution(
    client: httpx.AsyncClient, scripted_provider
):
    """场景 C：生成 → 人工修改 → 确认终稿 → 提取/审核规则 → 再次生成应用风格。"""
    _use_clean_deai(scripted_provider)

    def writing_hook(prompt: str) -> str:
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        index = int(match.group(1)) if match else 1
        if index == 1:
            return (
                "## 首先，认识这个工具\n\n"
                "首先，这个工具解决了批量处理的痛点。它让处理速度提升了 37%，默认使用 WAL 模式。\n\n"
                "值得注意的是，它的安装非常简单。总而言之，这是一个值得关注的工具。"
            )
        return (
            f"### {title}\n\n"
            f"本节围绕「{title}」展开：处理速度提升了 37%，默认使用 WAL 模式。"
        )

    scripted_provider.hooks["writing"] = writing_hook
    material = (
        "这是一个性能优化工具的介绍素材。它解决了批量处理的痛点，让处理速度提升了 37%，"
        "默认使用 WAL 模式，安装简单。"
    )

    # 1. 生成文章
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": material,
        "target_words": 1200,
        "platform": "blog",
        "article_type": "tech_share",
    })
    assert resp.status_code == 200
    run_id = resp.json()["run"]["id"]
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    article_id = run["article_id"]
    original = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert "首先" in original["content"]
    ai_version = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()[0]
    assert ai_version["source"] == "ai"

    # 2. 人工修改：去机械开场词、小标题改问句
    rest = original["content"].split("### ", 1)[1] if "### " in original["content"] else ""
    final_content = (
        "## 这个工具解决的是什么问题？\n\n"
        "这个工具解决了批量处理的痛点。它让处理速度提升了 37%，默认使用 WAL 模式。\n\n"
        "它的安装非常简单。这是一个值得关注的工具，建议后端开发者上手试试。"
    )
    if rest:
        final_content += "\n\n### " + rest
    patch = await client.patch(f"/api/v1/articles/{article_id}", json={"content": final_content})
    assert patch.status_code == 200

    # 3. 确认终稿 → 提取提案（单篇修改不直接固化为规则）
    confirm = await client.post("/api/v1/style/final-drafts", json={
        "article_id": article_id,
        "platform": "blog",
        "article_type": "tech_share",
        "note": "场景C终稿",
    })
    assert confirm.status_code == 200, confirm.text
    confirmed = confirm.json()
    assert confirmed["proposals_created"] >= 1
    assert not (await client.get("/api/v1/style/rules")).json(), "提案审核前不应有生效规则"

    # 4. 进化提取 + 审核通过提案
    evolution = (await client.post("/api/v1/style/evolution/run", json={"limit": 5})).json()
    assert evolution["articles_analyzed"] >= 1
    proposals = (await client.get("/api/v1/style/proposals", params={"status": "PENDING"})).json()
    assert proposals, "应有待审核风格提案"
    approved_rules: list[str] = []
    seen_fingerprints: set[str] = set()
    for proposal in proposals:
        if proposal["fingerprint"] in seen_fingerprints:
            # 手动进化会对同一终稿再次提取，同指纹重复提案审核时合并进已有规则
            merged = (await client.post(
                f"/api/v1/style/proposals/{proposal['id']}/approve"
            )).json()
            assert merged["approved"] is False
            assert merged["rule"]["rule"]
            continue
        seen_fingerprints.add(proposal["fingerprint"])
        approved = (await client.post(
            f"/api/v1/style/proposals/{proposal['id']}/approve"
        )).json()
        assert approved["approved"] is True
        approved_rules.append(approved["rule"]["rule"])
    assert any("首先" in rule for rule in approved_rules)
    rules = (await client.get("/api/v1/style/rules")).json()
    assert len(rules) >= 1
    assert any("首先" in r["rule"] for r in rules)

    # 5. 再次生成：已确认规则注入 Prompt 并产生风格画像
    before_prompts = len(scripted_provider.prompts.get("writing", []))
    resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": material,
        "target_words": 1200,
        "platform": "blog",
        "article_type": "tech_share",
    })
    assert resp.status_code == 200
    run2 = await _wait_run(client, resp.json()["run"]["id"])
    assert run2["status"] == "SUCCESS", run2.get("error_message")
    new_prompts = scripted_provider.prompts["writing"][before_prompts:]
    assert new_prompts, "第二次生成应调用写作阶段"
    assert any("首先" in p for p in new_prompts), "写作 Prompt 应注入已审核规则"
    assert "个人写作风格画像" in new_prompts[0]
    style_context = run2["config_snapshot"].get("style_context", "")
    assert "首先" in style_context
    # 第二次生成确实产生了新文章（版本一致，旧文章不被篡改）
    assert run2["article_id"] != article_id
    second = (await client.get(f"/api/v1/articles/{run2['article_id']}")).json()
    assert second["title"]
    unchanged = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert unchanged["content"] == final_content


@pytest.mark.asyncio
async def test_scenario_d_service_restart_recovery(settings, scripted_provider):
    """场景 D：任务运行中停服 → 重启 → 恢复执行、数据完整、无重复执行。"""
    gate = asyncio.Event()
    state = {"first": True}

    async def gated_writing(prompt: str) -> str:
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        if state["first"]:
            state["first"] = False
            await gate.wait()
        return f"### {title}\n\n顺序写速度提升 42%，默认开启 WAL 模式。"

    scripted_provider.hooks["writing"] = gated_writing
    scripted_provider.hooks["deai"] = _clean_deai

    app1 = create_app(settings)
    container1 = app1.state.container
    await container1.startup()
    run_id = task_id = ""
    completed_before: set[str] = set()
    understand_before = 0
    try:
        transport1 = httpx.ASGITransport(app=app1)
        async with httpx.AsyncClient(transport=transport1, base_url="http://test") as client1:
            health = (await client1.get("/api/v1/health")).json()
            assert health["status"] == "ok"
            resp = await client1.post("/api/v1/pipeline/runs", json={
                "mode": "creative",
                "manual_text": "素材：顺序写速度提升 42%，默认开启 WAL 模式。",
                "target_words": 1200,
            })
            assert resp.status_code == 200
            body = resp.json()
            run_id = body["run"]["id"]
            task_id = body["task"]["id"]

            observed: dict = {}
            for _ in range(120):
                run_now = (await client1.get(f"/api/v1/pipeline/runs/{run_id}")).json()
                task_now = (await client1.get(f"/api/v1/tasks/{task_id}")).json()
                observed = {"run": run_now, "task": task_now}
                if run_now["current_stage"] == "writing" and task_now["status"] == "RUNNING":
                    break
                await asyncio.sleep(0.05)
            assert observed["run"]["current_stage"] == "writing", observed
            assert observed["task"]["status"] == "RUNNING"
            completed_before = set(observed["run"]["completed_stages"])
            assert {"source_analysis", "understand", "fact_extraction",
                    "angle_selection", "editorial_brief", "outline", "outline_review"} <= completed_before
            understand_before = len(scripted_provider.prompts.get("understand", []))
            # 任务确实处于 RUNNING 且 AI 调用挂起
            # 2. 模拟任务运行过程中停止服务
            await container1.shutdown()
    finally:
        if container1.engine is not None:
            await container1.shutdown()

    # 3. 重启服务（同一数据目录）
    gate.set()
    app2 = create_app(settings)
    container2 = app2.state.container
    await container2.startup()
    try:
        transport2 = httpx.ASGITransport(app=app2)
        async with httpx.AsyncClient(transport=transport2, base_url="http://test") as client2:
            final_run: dict = {}
            final_task: dict = {}
            for _ in range(300):
                final_run = (await client2.get(f"/api/v1/pipeline/runs/{run_id}")).json()
                final_task = (await client2.get(f"/api/v1/tasks/{task_id}")).json()
                if final_run["status"] == "SUCCESS" and final_task["status"] == "SUCCESS":
                    break
                await asyncio.sleep(0.05)

            # 4. 检查任务恢复
            assert final_task["status"] == "SUCCESS", final_task
            assert final_task["attempts"] == 2, "重启后应重新入队执行一次"
            assert final_run["status"] == "SUCCESS", final_run.get("error_message")
            assert len(final_run["completed_stages"]) == 20

            logs = (await client2.get(f"/api/v1/tasks/{task_id}/logs")).json()
            log_text = json.dumps(logs, ensure_ascii=False)
            assert "恢复" in log_text or "重新排队" in log_text

            # 5. 检查数据完整
            article_id = final_run["article_id"]
            article = (await client2.get(f"/api/v1/articles/{article_id}")).json()
            assert "顺序写速度提升 42%" in article["content"]
            assert "顺序写速度提升 42%" in article["content"] or "WAL 模式" in article["content"]
            versions = (await client2.get(
                f"/api/v1/articles/{article_id}/versions"
            )).json()
            assert len(versions) == 1, f"崩溃恢复不应重复保存版本: {versions}"
            assert versions[0]["source"] == "ai"
            backup = (await client2.post("/api/v1/system/backup")).json()
            assert backup["integrity"] == "ok"

            # 6. 检查无重复执行
            assert len(scripted_provider.prompts.get("understand", [])) == understand_before, \
                "已完成的 understand 阶段在恢复时不应重复调用"
            articles = (await client2.get("/api/v1/articles")).json()
            assert articles["total"] == 1, "重启恢复只应产生一篇文章"
            tasks = (await client2.get("/api/v1/tasks", params={"type": "pipeline_generate"})).json()
            assert tasks["total"] == 1
            assert tasks["items"][0]["id"] == task_id
            assert tasks["items"][0]["attempts"] == 2
    finally:
        await container2.shutdown()
