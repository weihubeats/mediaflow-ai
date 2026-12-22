"""Run 重新生产双模式、配置差异/预检、创作模板与配置快照。"""

from __future__ import annotations

import asyncio

MANUAL_TEXT = (
    "手动素材：MediaFlow 项目提供 2 倍加速的向量检索能力，支持本地部署与数据隐私保护，"
    "适合评估自托管检索方案的研发团队。当前版本包含 HNSW 索引、混合检索与批量导入，"
    "并提供离线评测脚本。已知限制是超大规模数据集需要额外分片配置。"
)


async def wait_job(client, job_id: str, timeout: float = 30.0) -> dict:
    terminal = ("SUCCEEDED", "FAILED", "CANCELLED")
    deadline = asyncio.get_event_loop().time() + timeout
    job: dict = {}
    while asyncio.get_event_loop().time() < deadline:
        resp = await client.get(f"/api/v1/generation/jobs/{job_id}")
        assert resp.status_code == 200, resp.text
        job = resp.json()
        if job.get("status") in terminal:
            return job
        await asyncio.sleep(0.05)
    return job


async def _create_old_job(client) -> dict:
    resp = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": MANUAL_TEXT,
            "manual_title": "MediaFlow 自托管检索项目",
            "article_type": "deep_analysis",
            "platform": "wechat",
            "target_words": 3000,
            "target_audience": "架构师",
            "content_goal": "分析实现机制",
            "tone": "专业",
        },
    )
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job"]["id"]
    job = await wait_job(client, job_id)
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    return job


async def test_reconfigure_preview_diff_and_new_run_uses_new_config(
    client, scripted_provider
):
    old = await _create_old_job(client)
    assert old["config_snapshot"]["mode"] == "create"
    assert old["config_snapshot"]["effective"]["article_type"] == "deep_analysis"

    payload = {
        "mode": "reconfigure",
        "article_type": "project_recommendation",
        "platform": "wechat",
        "target_words": 1500,
        "target_audience": "想快速判断项目价值的开发者",
        "content_goal": "给出明确推荐结论",
        "tone": "自然口语",
        "custom_instruction": "用场景化开头，给出明确推荐结论",
        "author_profile": {
            "enabled": True,
            "colloquial_level": "高",
            "paragraph_habit": "短段落",
            "title_habit": "场景型标题",
            "opinion_expression": "明确推荐结论",
        },
        "model_parameters": {"max_tokens": 6000, "temperature": 0.3, "disable_thinking": True},
    }
    preview = await client.post(
        f"/api/v1/generation/jobs/{old['id']}/regenerate/preview", json=payload
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["mode"] == "reconfigure"
    assert data["old_config"]["article_type"] == "deep_analysis"
    assert data["new_config"]["article_type"] == "project_recommendation"
    assert data["new_config"]["target_words"] == 1500
    assert data["diff"]["structure_changed"] is True
    assert "不是简单润色" in data["diff"]["message"]
    assert {"article_type", "target_words"}.issubset(set(data["diff"]["changed_keys"]))
    assert data["diff"]["changed_fields"]
    preflight = data["preflight"]
    check_keys = {item["key"] for item in preflight["checks"]}
    assert {
        "platform_type_fit",
        "target_words",
        "material",
        "evidence_coverage",
        "author_style",
        "model",
        "prompts",
        "instruction_conflicts",
    }.issubset(check_keys)
    assert preflight["model"]["parameters"]["temperature"] == 0.3
    assert "warnings" in preflight and "suggestions" in preflight

    regen = await client.post(
        f"/api/v1/generation/jobs/{old['id']}/regenerate", json=payload
    )
    assert regen.status_code == 200, regen.text
    result = regen.json()
    assert result["mode"] == "reconfigure"
    assert result["diff"]["structure_changed"] is True
    new_job_id = result["job"]["id"]
    assert new_job_id != old["id"]
    new_job = await wait_job(client, new_job_id)
    assert new_job["status"] == "SUCCEEDED", new_job.get("error_message")
    assert new_job["article_type"] == "project_recommendation"
    assert new_job["target_words"] == 1500
    assert new_job["platform"] == "wechat"
    assert new_job["config"]["custom_instruction"] == "用场景化开头，给出明确推荐结论"
    assert new_job["config"]["model_parameters"] == {
        "max_tokens": 6000,
        "temperature": 0.3,
        "disable_thinking": True,
    }
    snapshot = new_job["config_snapshot"]
    assert snapshot["mode"] == "reconfigure"
    assert snapshot["source_job_id"] == old["id"]
    assert snapshot["effective"]["article_type"] == "project_recommendation"
    assert snapshot["effective"]["target_words"] == 1500
    assert snapshot["submitted"]["target_words"] == 1500
    assert snapshot["user_overrides"]["article_type"] == "project_recommendation"
    assert snapshot["defaults"]["article_type"] == "project_recommendation"
    assert isinstance(snapshot["conflict_diagnostics"], list)
    assert snapshot["model"]["parameters"]["max_tokens"] == 6000
    assert snapshot["model"]["model"]

    old_after = (await client.get(f"/api/v1/generation/jobs/{old['id']}")).json()
    assert new_job_id in (old_after["config"].get("derived_jobs") or [])


async def test_inherit_mode_copies_config_and_only_changes_instruction(
    client, scripted_provider
):
    old = await _create_old_job(client)
    rejected = await client.post(
        f"/api/v1/generation/jobs/{old['id']}/regenerate",
        json={"mode": "inherit", "article_type": "project_recommendation"},
    )
    assert rejected.status_code == 422, rejected.text

    regen = await client.post(
        f"/api/v1/generation/jobs/{old['id']}/regenerate",
        json={"mode": "inherit", "custom_instruction": "只换一个开头重新写"},
    )
    assert regen.status_code == 200, regen.text
    result = regen.json()
    assert result["diff"]["changed_keys"] == ["custom_instruction"]
    new_job = await wait_job(client, result["job"]["id"])
    assert new_job["status"] == "SUCCEEDED", new_job.get("error_message")
    assert new_job["article_type"] == "deep_analysis"
    assert new_job["target_words"] == 3000
    assert new_job["platform"] == "wechat"
    assert new_job["config"]["custom_instruction"] == "只换一个开头重新写"
    assert new_job["config"]["target_audience"] == "架构师"
    assert new_job["config_snapshot"]["mode"] == "inherit"
    assert new_job["config_snapshot"]["effective"]["article_type"] == "deep_analysis"
    assert new_job["config_snapshot"]["diff"]["is_simple_polish"] is True


async def test_creation_templates_builtin_custom_and_apply(client, scripted_provider):
    listed = await client.get("/api/v1/generation/templates")
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    builtin = {item["id"]: item for item in items if item["builtin"]}
    assert "builtin-wechat-project-recommendation" in builtin
    assert "builtin-wechat-deep-analysis" in builtin
    rec = builtin["builtin-wechat-project-recommendation"]
    assert rec["name"] == "微信公众号项目推荐"
    assert rec["config"]["article_type"] == "project_recommendation"
    assert rec["config"]["platform"] == "wechat"
    assert rec["config"]["target_words"] == 1500
    deep = builtin["builtin-wechat-deep-analysis"]
    assert deep["name"] == "微信公众号技术深度分析"
    assert deep["config"]["article_type"] == "deep_analysis"
    assert deep["config"]["target_words"] == 3000

    created = await client.post(
        "/api/v1/generation/templates",
        json={
            "name": "我的短评模板",
            "description": "内部短评",
            "config": {
                "article_type": "news_commentary",
                "platform": "zhihu",
                "target_words": 900,
                "tone": "直接",
                "author_profile": {"enabled": True, "colloquial_level": "中等"},
            },
        },
    )
    assert created.status_code == 200, created.text
    custom = created.json()["template"]
    assert custom["builtin"] is False
    assert custom["config"]["article_type"] == "news_commentary"
    assert custom["config"]["target_words"] == 900
    again = await client.get("/api/v1/generation/templates")
    assert custom["id"] in {item["id"] for item in again.json()["items"]}

    old = await _create_old_job(client)
    regen = await client.post(
        f"/api/v1/generation/jobs/{old['id']}/regenerate",
        json={"mode": "reconfigure", "template_id": "builtin-wechat-project-recommendation"},
    )
    assert regen.status_code == 200, regen.text
    result = regen.json()
    snapshot = result["config_snapshot"]
    assert snapshot["template"]["id"] == "builtin-wechat-project-recommendation"
    assert snapshot["template_source"]["name"] == "微信公众号项目推荐"
    assert snapshot["template_values"]["target_words"] == 1500
    job = await wait_job(client, result["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    assert job["article_type"] == "project_recommendation"
    assert job["target_words"] == 1500
    assert job["config"]["author_profile"]["colloquial_level"].startswith("高")

    delete_builtin = await client.delete(
        "/api/v1/generation/templates/builtin-wechat-project-recommendation"
    )
    assert delete_builtin.status_code == 422
    deleted = await client.delete(f"/api/v1/generation/templates/{custom['id']}")
    assert deleted.status_code == 200
    missing = await client.get(f"/api/v1/generation/templates/{custom['id']}")
    assert missing.status_code == 404


async def test_preflight_reports_warnings_without_mutating_config(client, scripted_provider):
    old = await _create_old_job(client)
    payload = {
        "mode": "reconfigure",
        "article_type": "deep_analysis",
        "platform": "x",
        "target_words": 3000,
        "custom_instruction": "目标写 800 字，不要小标题",
        "author_profile": {"enabled": False},
    }
    preview = await client.post(
        f"/api/v1/generation/jobs/{old['id']}/regenerate/preview", json=payload
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()
    preflight = data["preflight"]
    warning_keys = {item["key"] for item in preflight["warnings"]}
    assert "platform_type_fit" in warning_keys
    assert "instruction_conflict:target_words" in warning_keys or "target_words" in warning_keys
    assert "author_style" in warning_keys
    assert preflight["suggestions"]
    # 预检只给建议，不静默改变用户配置
    assert data["new_config"]["platform"] == "x"
    assert data["new_config"]["article_type"] == "deep_analysis"
    assert data["new_config"]["target_words"] == 3000
    assert data["new_config"]["author_profile"]["enabled"] is False
