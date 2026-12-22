"""标题生成引擎与生成 Pipeline 集成验收（OpenIDEA 夹具，离线 Mock/Scripted）。"""

from __future__ import annotations

import json
from pathlib import Path

from mediaflow.generation.titles import (
    CRITICAL_RISK_FLAGS,
    TITLE_CATEGORIES,
    TITLE_SCORE_DIMENSIONS,
)
from tests.test_generation_pipeline import _insert_source, wait_job

FIXTURE = Path(__file__).parent / "fixtures" / "openidea_quality_regression.json"
DEFAULT_SCORE = {
    "attractiveness": 8.0,
    "specificity": 8.0,
    "pain_point_match": 8.0,
    "core_point_match": 8.0,
    "factual_accuracy": 8.0,
    "length_fit": 8.0,
    "differentiation": 8.0,
}


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


async def _create_openidea_job(client, app) -> str:
    data = _fixture()
    source_id = await _insert_source(
        app,
        title="OpenIDEA",
        description="OpenIDEA 开源 IDE",
        content=data["content"],
        markdown_content=data["content"],
        analysis={"sampling": {"files": []}},
    )
    resp = await client.post(
        "/api/v1/generation/jobs",
        json={
            "source_ids": [source_id],
            "article_type": "project_recommendation",
            "target_words": 300,
            "platform": "wechat",
            "target_audience": "习惯 IntelliJ IDEA 的开发者",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["job"]["id"]


async def test_openidea_pipeline_generates_title_set_with_independent_traces(
    client, app, scripted_provider
):
    job_id = await _create_openidea_job(client, app)
    job = await wait_job(client, job_id)
    assert job["status"] == "SUCCEEDED", job.get("error_message")

    title_set = job["title_set"]
    assert title_set and len(title_set["candidates"]) == 8
    assert (
        set(TITLE_CATEGORIES)
        & {item["category"] for item in title_set["candidates"]}
    )
    assert len({item["category"] for item in title_set["candidates"]}) >= 5
    assert len({item["title"] for item in title_set["candidates"]}) == 8
    assert any(item["category"] == "number_contrast" for item in title_set["candidates"])

    for candidate in title_set["candidates"]:
        assert candidate["id"].startswith("title-")
        assert candidate["explanation"]
        assert candidate["source_stage"] == "title_finalization"
        assert set(TITLE_SCORE_DIMENSIONS) <= set(candidate["score_breakdown"])
        assert all(
            0 <= float(candidate["score_breakdown"][key]) <= 10
            for key in TITLE_SCORE_DIMENSIONS
        )
        assert candidate["target_audience"]
        assert not (CRITICAL_RISK_FLAGS & set(candidate["risk_flags"]))
        # 标题里出现数字时，必须关联真实 evidence。
        if any(ch.isdigit() for ch in candidate["title"]):
            assert candidate["evidence_ids"], candidate

    assert title_set["recommended_candidate_id"]
    assert title_set["selected_candidate_id"] == title_set["recommended_candidate_id"]
    assert title_set["generation_model"]
    assert title_set["prompt_version"]

    selected = next(
        item
        for item in title_set["candidates"]
        if item["id"] == title_set["selected_candidate_id"]
    )
    assert job["final_article"]["title"] == selected["title"]
    assert job["final_article"]["title_candidate_id"] == selected["id"]
    assert job["artifacts"]["publishing"]["title"] == selected["title"]
    assert job["artifacts"]["publishing"]["title_candidate_id"] == selected["id"]
    assert job["title_plan_set"]["candidates"]
    assert job["title_plan_set"]["selected_candidate_id"] == ""

    runs = {run["stage_key"]: run for run in job["stage_runs"] if run["stage_key"] in {"title_planning", "title_finalization"}}
    assert runs["title_planning"]["status"] == "SUCCESS"
    assert runs["title_planning"]["prompt_key"] == "gen_title_planning"
    assert runs["title_planning"]["trace"]["calls"][0]["prompt_key"] == "gen_title_planning"
    assert runs["title_planning"]["trace"]["calls"][0]["raw_output"]
    assert runs["title_finalization"]["status"] == "SUCCESS"
    assert runs["title_finalization"]["prompt_key"] == "gen_title_finalization"
    assert runs["title_finalization"]["trace"]["calls"][0]["prompt_key"] == "gen_title_finalization"
    assert "最终正文" in runs["title_finalization"]["trace"]["calls"][0]["rendered_prompt"]


async def test_finalization_drops_body_mismatch_and_unsupported_number(
    client, app, scripted_provider
):
    data = _fixture()
    invalid = {
        "title": "OpenIDEA 快 100 倍，彻底颠覆 IDE",
        "category": "number_contrast",
        "formula": "夸大数字",
        "explanation": "正文没有这个数字",
        "score": 9.9,
        "score_breakdown": DEFAULT_SCORE,
        "target_audience": "开发者",
        "evidence_ids": ["ev-0002"],
        "risk_flags": [],
    }
    scripted_provider.overrides["gen_title_finalization"] = json.dumps(
        {"candidates": [invalid]}, ensure_ascii=False
    )
    source_id = await _insert_source(
        app,
        title="OpenIDEA",
        content=data["content"],
        markdown_content=data["content"],
        analysis={"sampling": {"files": []}},
    )
    resp = await client.post(
        "/api/v1/generation/jobs",
        json={
            "source_ids": [source_id],
            "article_type": "project_recommendation",
            "target_words": 300,
            "platform": "wechat",
        },
    )
    job = await wait_job(client, resp.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    titles = [item["title"] for item in job["title_set"]["candidates"]]
    assert not any("100 倍" in title for title in titles)
    assert len(titles) >= 6


async def test_regenerate_and_select_title_updates_article_version(
    client, app, scripted_provider
):
    job_id = await _create_openidea_job(client, app)
    job = await wait_job(client, job_id)
    assert job["status"] == "SUCCEEDED"

    regenerated = await client.post(
        f"/api/v1/generation/jobs/{job_id}/titles/regenerate",
        json={"instruction": "更突出启动与内存差距，控制在 30 字内"},
    )
    assert regenerated.status_code == 200, regenerated.text
    new_set = regenerated.json()["title_set"]
    assert 6 <= len(new_set["candidates"]) <= 8
    assert new_set["instruction"].startswith("更突出")

    after_regen = (await client.get(f"/api/v1/generation/jobs/{job_id}")).json()
    finalization_attempts = [
        run
        for run in after_regen["stage_runs"]
        if run["stage_key"] == "title_finalization"
    ]
    assert len(finalization_attempts) >= 2
    latest = sorted(finalization_attempts, key=lambda item: item["attempt"])[-1]
    assert latest["status"] == "SUCCESS"
    assert latest["trace"]["calls"][0]["prompt_key"] == "gen_title_finalization"
    assert latest["input_snapshot"]["custom_instruction"]

    candidates = new_set["candidates"]
    target = next(item for item in candidates if item["title"] != after_regen["final_article"]["title"])
    article_before = (await client.get(f"/api/v1/articles/{job['article_id']}")).json()
    versions_before = len(
        (await client.get(f"/api/v1/articles/{job['article_id']}/versions")).json()
    )
    selected = await client.post(
        f"/api/v1/generation/jobs/{job_id}/titles/select",
        json={"candidate_id": target["id"]},
    )
    assert selected.status_code == 200, selected.text
    selected_body = selected.json()
    assert selected_body["title_set"]["selected_candidate_id"] == target["id"]
    assert selected_body["job"]["final_article"]["title"] == target["title"]
    assert selected_body["job"]["artifacts"]["publishing"]["title"] == target["title"]

    article_after = (await client.get(f"/api/v1/articles/{job['article_id']}")).json()
    assert article_after["title"] == target["title"]
    versions = (await client.get(f"/api/v1/articles/{job['article_id']}/versions")).json()
    assert len(versions) == versions_before + 1
    assert versions[0]["title"] == target["title"]
    assert versions[0]["source"] == "title"
    assert article_after["content"] == article_before["content"]

    # 编辑标题时若包含无支撑数字，拒绝选择。
    bad = await client.post(
        f"/api/v1/generation/jobs/{job_id}/titles/select",
        json={"candidate_id": target["id"], "title": "OpenIDEA 快 999 倍"},
    )
    assert bad.status_code == 422
    assert "unsupported_number" in bad.text or "不一致" in bad.text

    # 编辑器内重新生成也返回统一 TitleSet。
    editor = await client.post(
        f"/api/v1/articles/{job['article_id']}/titles",
        json={"instruction": "换个角度"},
    )
    assert editor.status_code == 200, editor.text
    payload = editor.json()
    assert 6 <= len(payload["candidates"]) <= 8
    assert set(TITLE_SCORE_DIMENSIONS) <= set(payload["candidates"][0]["score_breakdown"])
    assert payload["generation_status"] in ("SUCCESS", "PARTIAL")
