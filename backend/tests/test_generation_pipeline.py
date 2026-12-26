"""新生成 Pipeline 端到端集成测试（HTTP + Worker + SQLite 真实栈，离线 Mock/Scripted）。"""

from __future__ import annotations

import asyncio
import hashlib
import uuid

from mediaflow.generation.schemas import STAGE_SEQUENCE
from mediaflow.models.source import SOURCE_FAILED, SOURCE_FETCHED, SOURCE_PENDING, Source

MANUAL_TEXT = (
    "这是一个手动提供的素材段落，用于验证生成链路。项目提供 2 倍加速的向量检索能力，"
    "并且可以完全在本地部署，适合对数据隐私有要求的团队。"
)
TERMINAL_JOB_STATUSES = ("SUCCEEDED", "FAILED", "CANCELLED")


async def wait_job(client, job_id: str, timeout: float = 30.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    job: dict = {}
    while asyncio.get_event_loop().time() < deadline:
        resp = await client.get(f"/api/v1/generation/jobs/{job_id}")
        assert resp.status_code == 200, resp.text
        job = resp.json()
        if job.get("status") in TERMINAL_JOB_STATUSES:
            return job
        await asyncio.sleep(0.05)
    return job


async def _insert_source(app, **overrides) -> str:
    url = overrides.pop("url", f"https://github.com/demo/{uuid.uuid4().hex[:8]}")
    defaults = {
        "url": url,
        "url_hash": hashlib.sha256(url.encode("utf-8")).hexdigest(),
        "source_type": "github",
        "fetch_status": SOURCE_FETCHED,
        "title": "demo/repo",
        "author": "demo",
        "description": "demo repo",
        "content": "# Demo\n\nThis project provides a fast vector search engine for developers.",
        "markdown_content": (
            "# Demo\n\n"
            "This project provides a fast vector search engine for developers.\n\n"
            "The engine uses HNSW vector index for approximate search.\n"
        ),
        "document": {},
        "analysis": {
            "sampling": {
                "files": [
                    {
                        "path": "src/engine.py",
                        "content": "def build_hnsw_index():\n    return 'hnsw vector index'\n",
                        "line_start": 1,
                        "line_end": 2,
                    }
                ]
            }
        },
        "metadata_json": {},
    }
    defaults.update(overrides)
    container = app.state.container
    async with container.session_factory() as session:
        row = Source(**defaults)
        session.add(row)
        await session.commit()
        return row.id


# ---- 任务创建与校验 ----


async def test_generation_job_request_validation(client):
    resp = await client.post("/api/v1/generation/jobs", json={})
    assert resp.status_code == 422
    assert resp.json()["code"] == "validation_error"

    resp = await client.post(
        "/api/v1/generation/jobs",
        json={"manual_text": "素材", "target_words": 100},
    )
    assert resp.status_code == 422

    stages = (await client.get("/api/v1/generation/stages")).json()
    assert [item["key"] for item in stages["stages"]] == list(STAGE_SEQUENCE)
    assert len(stages["article_types"]) == 7
    assert stages["default_article_type"] == "project_recommendation"

    types = (await client.get("/api/v1/article-types")).json()
    assert [item["key"] for item in types["types"]] == [
        item["key"] for item in stages["article_types"]
    ]
    for item in types["types"]:
        assert item["writing_goal"]
        assert item["target_reader"]
        assert item["core_content"]
        assert item["recommended_structure"]
        assert item["required_sections"]
        assert item["forbidden_content"]
        assert item["recommended_words"] > 0
        assert item["quality_criteria"]


async def test_missing_job_returns_404(client):
    resp = await client.get("/api/v1/generation/jobs/does-not-exist")
    assert resp.status_code == 404


# ---- 端到端：13 阶段 + 落库 + 链路 + 发布门禁 ----


async def test_generation_pipeline_end_to_end(client, scripted_provider):
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "article_type": "deep_analysis",
            "manual_title": "手动素材",
            "manual_text": MANUAL_TEXT,
            "target_words": 600,
            "platform": "wechat",
            "custom_instruction": "重点解释实现机制",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    job_id = body["job"]["id"]
    assert body["task_id"]
    assert body["job"]["status"] == "PENDING"

    job = await wait_job(client, job_id)
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    assert job["current_stage"] == "publishing"
    assert job["retry_count"] == 0
    assert len(job["stages"]) == 16
    assert [stage["key"] for stage in job["stages"]] == list(STAGE_SEQUENCE)
    assert all(stage["status"] == "SUCCESS" for stage in job["stages"])
    assert job["article_id"]

    # 阶段执行记录：模型/Prompt 版本/耗时/trace/输入快照
    runs = {run["stage_key"]: run for run in job["stage_runs"]}
    assert set(runs) == set(STAGE_SEQUENCE)
    for key, run in runs.items():
        assert run["status"] == "SUCCESS", key
        assert run["output"], key
        assert run["duration_ms"] is not None
        assert run["started_at"] and run["finished_at"]
    model_run = runs["article_drafting"]
    assert model_run["model"] == "scripted-1"
    assert model_run["provider_name"] == "scripted"
    assert model_run["prompt_key"] == "gen_article_drafting"
    assert model_run["prompt_version"].startswith("file:")
    assert len(model_run["prompt_hash"]) == 64
    assert model_run["input_snapshot"]["task_config"]["article_type"] == "deep_analysis"
    calls = model_run["trace"]["calls"]
    assert calls and calls[0]["prompt_key"] == "gen_article_drafting"
    assert calls[0]["prompt_content"].startswith("[mediaflow-stage:gen_article_drafting]")
    assert calls[0]["raw_output"]
    # 确定性阶段不调用模型
    assert runs["evidence_extraction"]["trace"] == {"calls": []}
    assert (
        runs["task_config"]["model"] == ""
    )  # 无模型调用时记录为空，不伪造
    # 阶段按固定顺序执行；手动素材没有源码证据 → 研究降级，不调用研究模型
    # 写作按 Outline 分章节调用，修订按 7 个独立编辑任务调用。
    outline_sections = model_run["input_snapshot"]["article_outline"]["sections"]
    assert len(calls) == len(outline_sections)
    order = [call for call in scripted_provider.calls]
    assert order == (
        [
            "gen_angle_planning",
            "gen_editorial_brief",
            "gen_outline_generation",
            "gen_title_planning",
        ]
        + ["gen_article_drafting"] * len(outline_sections)
        + ["gen_editorial_revision"] * 7
        + [
            "gen_factual_validation",
            "gen_editorial_quality",
            "gen_platform_quality",
            "gen_title_finalization",
        ]
    )
    assert runs["research_analysis"]["trace"] == {"calls": []}
    # 结构质量纯确定性，不调用模型；编辑/平台质量由独立模型审查
    assert runs["structural_validation"]["trace"] == {"calls": []}
    assert [call["prompt_key"] for call in runs["final_quality_gate"]["trace"]["calls"]] == [
        "gen_editorial_quality",
        "gen_platform_quality",
    ]

    # 上下文产物（强类型 Schema 持久化）
    artifacts = job["artifacts"]
    assert artifacts["task_config"]["article_type"] == "deep_analysis"
    assert artifacts["source_collection"]["manual"]["text"] == MANUAL_TEXT
    assert artifacts["evidence_extraction"]["coverage"]["has_source_code"] is False
    research = artifacts["research_analysis"]
    assert research["status"] == "degraded"
    assert research["findings"] == []
    assert any("降级" in reason or "源码" in reason for reason in research["status_reasons"])
    assert artifacts["editorial_brief"]["working_title"]
    assert artifacts["outline_generation"]["sections"]
    assert artifacts["editorial_revision"]["content"]
    report = artifacts["final_quality_gate"]
    assert report["status"] in ("PASSED", "WARNING")
    assert report["publishable"] is True
    assert report["content_hash"]
    assert job["validation"]["status"] == report["status"]
    title_set = artifacts["title_set"]
    assert len(title_set["candidates"]) >= 6
    selected_title = next(
        item["title"]
        for item in title_set["candidates"]
        if item["id"] == title_set["selected_candidate_id"]
    )
    assert job["final_article"]["title"] == selected_title
    assert job["final_article"]["title_candidate_id"] == title_set["selected_candidate_id"]
    from mediaflow.generation.profiles import profile_from_settings
    from mediaflow.generation.text import apply_fixed_brand
    from mediaflow.markdown.normalizer import normalize_markdown

    expected_content = normalize_markdown(
        apply_fixed_brand(
            artifacts["editorial_revision"]["content"], profile_from_settings(None)
        )
    ).normalized
    assert job["final_article"]["content"] == expected_content
    assert artifacts["brand"]["opening_applied"] is True
    assert job["final_article"]["gate_status"] == report["status"]
    assert job["final_article"]["word_count"] > 0
    assert artifacts["publishing"]["article_id"] == job["article_id"]
    assert artifacts["author_profile"]["enabled"] is True
    assert artifacts["platform_profile"]["key"] == "wechat"

    # 文章落库 + 版本 + 关联生成任务
    article_id = job["article_id"]
    article = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert article["article_type"] == "deep_analysis"
    assert article["publish_platform"] == "wechat"
    assert article["content"] == job["final_article"]["content"]
    versions = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    assert any(v["source"] == "ai" for v in versions)
    assert article["lineage"]["pipeline_runs"][0]["id"] == job_id

    # 发布预览读取新 QualityReport 作为独立门禁
    preview = (
        await client.post(
            "/api/v1/publish/preview",
            json={"article_id": article_id, "platform": "wechat"},
        )
    ).json()
    assert preview["quality_gate"]["report_state"] == "valid"
    assert preview["quality_gate"]["report"]["job_id"] == job_id
    assert preview["quality_gate"]["blocked"] is False
    assert preview["quality_gate"]["publishable"] is True
    assert preview["quality_status"] == "PASSED"
    assert preview["quality_gate"]["quality_state"] == "PASSED"


# ---- 来源素材 + 证据抽取 ----


async def test_generation_from_github_source_extracts_evidence_and_links(client, app, scripted_provider):
    source_id = await _insert_source(app)
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "article_type": "project_recommendation",
            "source_ids": [source_id],
            "target_words": 600,
            "platform": "generic",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    artifacts = job["artifacts"]
    evidence = artifacts["evidence_extraction"]
    assert evidence["coverage"]["has_source_code"] is True
    assert evidence["coverage"]["code_file_count"] == 1
    types = {item["evidence_type"] for item in evidence["items"]}
    assert {"source_implementation", "official_claim"} <= types
    assert any(item["file_path"] == "src/engine.py" for item in evidence["items"])
    official = [item for item in evidence["items"] if item["evidence_type"] == "official_claim"]
    assert official and all(item["verification_status"] == "unverified" for item in official)
    assert artifacts["source_collection"]["manifest"][0]["source_id"] == source_id
    assert artifacts["source_collection"]["bundles"][0]["files"][0]["path"] == "src/engine.py"
    # 有源码证据 → 研究调用模型并产出 findings
    assert "gen_research_analysis" in scripted_provider.calls
    assert artifacts["research_analysis"]["status"] in ("complete", "partial")
    assert artifacts["research_analysis"]["findings"]

    article = (await client.get(f"/api/v1/articles/{job['article_id']}")).json()
    source_ids = [item["id"] for item in article["lineage"]["sources"]]
    assert source_id in source_ids


async def test_source_collection_failures_are_localized(client, app, scripted_provider):
    resp = await client.post(
        "/api/v1/generation/jobs",
        json={"source_ids": ["missing-source"], "target_words": 600},
    )
    assert resp.status_code == 200
    job = await wait_job(client, resp.json()["job"]["id"])
    assert job["status"] == "FAILED"
    assert job["error_code"] == "source_not_found"
    assert job["current_stage"] == "source_collection"
    stage_map = {stage["key"]: stage for stage in job["stages"]}
    assert stage_map["task_config"]["status"] == "SUCCESS"
    assert stage_map["source_collection"]["status"] == "FAILED"
    assert stage_map["source_collection"]["error_code"] == "source_not_found"
    assert stage_map["evidence_extraction"]["status"] == "PENDING"
    assert job["article_id"] is None
    assert scripted_provider.calls == []  # 素材失败不调用模型

    not_ready_id = await _insert_source(app, fetch_status=SOURCE_PENDING)
    resp = await client.post(
        "/api/v1/generation/jobs",
        json={"source_ids": [not_ready_id], "target_words": 600},
    )
    job2 = await wait_job(client, resp.json()["job"]["id"])
    assert job2["status"] == "FAILED"
    assert job2["error_code"] == "source_not_ready"

    failed_id = await _insert_source(app, fetch_status=SOURCE_FAILED, content="", analysis={})
    resp = await client.post(
        "/api/v1/generation/jobs",
        json={"source_ids": [failed_id], "target_words": 600},
    )
    job3 = await wait_job(client, resp.json()["job"]["id"])
    assert job3["status"] == "FAILED"
    assert job3["error_code"] == "source_not_ready"


# ---- 失败定位 + 独立重试 ----


async def test_stage_failure_keeps_artifacts_and_retry_from_stage(client, scripted_provider):
    scripted_provider.fail_stages = {"gen_factual_validation"}
    created = await client.post(
        "/api/v1/generation/jobs",
        json={"manual_text": MANUAL_TEXT, "target_words": 600, "article_type": "project_recommendation"},
    )
    job_id = created.json()["job"]["id"]
    job = await wait_job(client, job_id)
    assert job["status"] == "FAILED"
    assert job["error_code"] == "model_call_failed"
    assert job["current_stage"] == "factual_validation"
    assert "factual_validation" in (job["error_message"] or "")
    assert job["article_id"] is None

    stage_map = {stage["key"]: stage for stage in job["stages"]}
    assert stage_map["editorial_revision"]["status"] == "SUCCESS"
    assert stage_map["factual_validation"]["status"] == "FAILED"
    assert stage_map["factual_validation"]["error_code"] == "model_call_failed"
    assert stage_map["structural_validation"]["status"] == "PENDING"
    assert "missing" not in (job["error_message"] or "")

    artifacts = job["artifacts"]
    assert artifacts["editorial_revision"]["content"]
    assert "factual_validation" not in artifacts
    assert "final_quality_gate" not in artifacts
    assert "final_article" not in artifacts
    failed_run = next(r for r in job["stage_runs"] if r["stage_key"] == "factual_validation")
    assert failed_run["status"] == "FAILED"
    assert failed_run["attempt"] == 1
    assert failed_run["error_code"] == "model_call_failed"
    assert failed_run["prompt_key"] == "gen_factual_validation"
    call = failed_run["trace"]["calls"][0]
    assert call["prompt_key"] == "gen_factual_validation"
    assert call["raw_output"] == ""  # 失败调用仍记录
    assert call["error"] == "model_call_failed"
    assert call["prompt_content"].startswith("[mediaflow-stage:gen_factual_validation]")

    # 独立重试：从失败阶段继续，不重跑已成功阶段
    scripted_provider.fail_stages = set()
    scripted_provider.calls.clear()
    retried = await client.post(
        f"/api/v1/generation/jobs/{job_id}/retry",
        json={"from_stage": "factual_validation"},
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["job"]["status"] == "PENDING"
    job_done = await wait_job(client, job_id)
    assert job_done["status"] == "SUCCEEDED", job_done.get("error_message")
    assert job_done["retry_count"] == 1
    assert job_done["article_id"]
    assert scripted_provider.calls == [
        "gen_factual_validation",
        "gen_editorial_quality",
        "gen_platform_quality",
        "gen_title_finalization",
    ]  # 仅重跑失败阶段及其后续检查阶段
    assert job_done["artifacts"]["final_quality_gate"]["status"] in ("PASSED", "WARNING")
    factual_runs = [
        run
        for run in job_done["stage_runs"]
        if run["stage_key"] == "factual_validation"
    ]
    assert sorted(run["attempt"] for run in factual_runs) == [1, 2]
    assert sorted(run["status"] for run in factual_runs) == ["FAILED", "SUCCESS"]

    # 终态任务不可再次 retry；未知 from_stage 被拒绝
    again = await client.post(f"/api/v1/generation/jobs/{job_id}/retry", json={})
    assert again.status_code == 409
    unknown = await client.post(
        f"/api/v1/generation/jobs/{job_id}/retry", json={"from_stage": "nope"}
    )
    assert unknown.status_code in (409, 422)


async def test_retry_unknown_from_stage_rejected(client, scripted_provider):
    scripted_provider.fail_stages = {"gen_angle_planning"}
    created = await client.post(
        "/api/v1/generation/jobs",
        json={"manual_text": MANUAL_TEXT, "target_words": 600},
    )
    job_id = created.json()["job"]["id"]
    job = await wait_job(client, job_id)
    assert job["status"] == "FAILED"
    resp = await client.post(
        f"/api/v1/generation/jobs/{job_id}/retry", json={"from_stage": "not_a_stage"}
    )
    assert resp.status_code == 422


# ---- 取消 ----


async def test_cancel_running_job_and_retry_cancelled(client, scripted_provider):
    created = await client.post(
        "/api/v1/generation/jobs",
        json={"manual_text": MANUAL_TEXT, "target_words": 600},
    )
    job_id = created.json()["job"]["id"]
    # 等待任务进入 RUNNING 后取消
    deadline = asyncio.get_event_loop().time() + 5.0
    while asyncio.get_event_loop().time() < deadline:
        job = (await client.get(f"/api/v1/generation/jobs/{job_id}")).json()
        if job["status"] == "RUNNING":
            break
        await asyncio.sleep(0.01)
    scripted_provider._delay = 0.2
    resp = await client.post(f"/api/v1/generation/jobs/{job_id}/cancel")
    assert resp.status_code == 200, resp.text
    assert resp.json()["job"]["status"] == "CANCELLED"
    await asyncio.sleep(0.3)
    job = (await client.get(f"/api/v1/generation/jobs/{job_id}")).json()
    assert job["status"] == "CANCELLED"
    assert job["error_code"] == "cancelled"

    # 取消的任务可重试（从取消所在阶段继续）
    scripted_provider._delay = 0.0
    retried = await client.post(f"/api/v1/generation/jobs/{job_id}/retry", json={})
    assert retried.status_code == 200, retried.text
    done = await wait_job(client, job_id)
    assert done["status"] == "SUCCEEDED", done.get("error_message")


# ---- 重新生产 ----


async def test_regenerate_creates_new_job_and_new_article_version(client, app, scripted_provider):
    created_article = await client.post(
        "/api/v1/articles",
        json={
            "title": "原始文章",
            "content": "原始正文内容",
            "article_type": "project_recommendation",
            "publish_platform": "wechat",
        },
    )
    assert created_article.status_code == 200, created_article.text
    article_id = created_article.json()["id"]

    first = await client.post(
        "/api/v1/generation/jobs",
        json={
            "article_id": article_id,
            "manual_text": MANUAL_TEXT,
            "article_type": "project_recommendation",
            "target_words": 600,
            "platform": "wechat",
        },
    )
    assert first.status_code == 200, first.text
    job_id = first.json()["job"]["id"]
    job = await wait_job(client, job_id)
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    assert job["article_id"] == article_id
    versions_after_first = (
        await client.get(f"/api/v1/articles/{article_id}/versions")
    ).json()
    assert len(versions_after_first) >= 1
    assert versions_after_first[0]["source"] == "ai"

    # 同文章生成中禁止再创建任务
    scripted_provider._delay = 0.15
    second = await client.post(
        "/api/v1/generation/jobs",
        json={"article_id": article_id, "manual_text": MANUAL_TEXT, "target_words": 600},
    )
    assert second.status_code == 200
    second_id = second.json()["job"]["id"]
    conflict = await client.post(
        "/api/v1/generation/jobs",
        json={"article_id": article_id, "manual_text": MANUAL_TEXT, "target_words": 600},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "generation_in_progress"
    await client.post(f"/api/v1/generation/jobs/{second_id}/cancel")
    await asyncio.sleep(0.2)

    # 重新生产：新任务新配置，写回同一篇文章的新版本
    scripted_provider._delay = 0.0
    regen = await client.post(
        f"/api/v1/generation/jobs/{job_id}/regenerate",
        json={
            "custom_instruction": "换成更短的实操角度重新写",
            "target_words": 700,
            "article_type": "news_commentary",
        },
    )
    assert regen.status_code == 200, regen.text
    new_job_id = regen.json()["job"]["id"]
    assert new_job_id != job_id
    assert regen.json()["job"]["config"]["custom_instruction"] == "换成更短的实操角度重新写"
    new_job = await wait_job(client, new_job_id)
    assert new_job["status"] == "SUCCEEDED", new_job.get("error_message")
    assert new_job["article_id"] == article_id
    assert new_job["target_words"] == 700
    assert new_job["article_type"] == "news_commentary"
    old = (await client.get(f"/api/v1/generation/jobs/{job_id}")).json()
    assert new_job_id in (old["config"].get("derived_jobs") or [])

    versions_after = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    assert len(versions_after) > len(versions_after_first)
    assert versions_after[0]["source"] == "ai"
    article = (await client.get(f"/api/v1/articles/{article_id}")).json()
    assert article["content"] == new_job["final_article"]["content"]


# ---- 取消后的状态查询 / 列表 ----


async def test_list_jobs_filters_and_prompt_api(client, scripted_provider):
    created = await client.post(
        "/api/v1/generation/jobs",
        json={"manual_text": MANUAL_TEXT, "target_words": 600},
    )
    job_id = created.json()["job"]["id"]
    await wait_job(client, job_id)

    listed = (await client.get("/api/v1/generation/jobs", params={"status": "SUCCEEDED"})).json()
    assert listed["total"] >= 1
    assert any(item["id"] == job_id for item in listed["items"])
    assert all(item["status"] == "SUCCEEDED" for item in listed["items"])

    # Prompt 管理 API：只允许 gen_*，保存后版本提升
    prompt_list = (await client.get("/api/v1/prompts")).json()
    keys = {item["key"] for item in prompt_list["items"]}
    assert len(keys) == 17 and all(key.startswith("gen_") for key in keys)
    detail = (await client.get("/api/v1/prompts/gen_titles")).json()
    assert detail["key"] == "gen_titles" and detail["content"]
    saved = await client.put(
        "/api/v1/prompts/gen_titles",
        json={"content": detail["content"] + "\n<!-- 测试覆盖 -->", "note": "集成测试"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"].startswith("db:v")
    fetched = (await client.get("/api/v1/prompts/gen_titles")).json()
    assert fetched["version"] == saved.json()["version"]
    assert "测试覆盖" in fetched["content"]
    assert (await client.get("/api/v1/prompts/not_allowed")).status_code == 404
    assert (
        await client.put("/api/v1/prompts/not_allowed", json={"content": "x"})
    ).status_code == 404
    assert (
        await client.put("/api/v1/prompts/gen_titles", json={"content": "  "})
    ).status_code == 422
