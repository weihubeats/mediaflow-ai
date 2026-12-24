"""生成阶段质量合同测试。"""

from __future__ import annotations

from mediaflow.generation.contracts import (
    FailureCategory,
    FailureDisposition,
    StageFailure,
    failure_category,
)
from mediaflow.generation.schemas import STAGE_SEQUENCE
from tests.test_generation_pipeline import MANUAL_TEXT, wait_job

CREATE_BODY = {
    "article_type": "deep_analysis",
    "manual_title": "手动素材",
    "manual_text": MANUAL_TEXT,
    "target_words": 600,
    "platform": "wechat",
}


async def _create_job(client) -> str:
    resp = await client.post("/api/v1/generation/jobs", json=CREATE_BODY)
    assert resp.status_code == 200, resp.text
    return resp.json()["job"]["id"]


def _stages(job: dict) -> dict[str, dict]:
    return {stage["key"]: stage for stage in job["stages"]}


def test_failure_categories_are_distinct():
    assert failure_category("model_call_failed") is FailureCategory.MODEL_CALL
    assert failure_category("invalid_model_json") is FailureCategory.JSON_PARSE
    assert (
        failure_category("content_application_failed")
        is FailureCategory.CONTENT_APPLICATION
    )
    assert failure_category("quality_blocked") is FailureCategory.QUALITY_GATE
    assert failure_category("weird_code") is FailureCategory.INTERNAL

    model_call = StageFailure("model_call_failed", "超时")
    assert model_call.category is FailureCategory.MODEL_CALL
    assert model_call.retryable is True
    missing = StageFailure("missing_material", "没有素材")
    assert missing.category is FailureCategory.INPUT
    assert missing.retryable is False


def test_every_stage_declares_quality_contract():
    from mediaflow.generation.stages import build_stages, stage_catalog

    catalog = stage_catalog()
    assert [item["key"] for item in catalog] == list(STAGE_SEQUENCE)
    dispositions = {item.value for item in FailureDisposition}
    for item in catalog:
        contract = item["quality_contract"]
        assert contract["stage_key"] == item["key"]
        assert contract["output_schema"] == item["output_schema"]
        assert contract["quality_conditions"], item["key"]
        assert contract["failure_conditions"], item["key"]
        assert contract["failure_disposition"] in dispositions, item["key"]
        assert contract["resumable"] is True, item["key"]
    inputs = {item["key"]: item["quality_contract"]["inputs"] for item in catalog}
    assert inputs["article_drafting"].count("article_outline") == 1
    assert "draft_sections" in inputs["editorial_revision"]
    stages = {stage.key: stage for stage in build_stages()}
    assert stages["final_quality_gate"].writes == "validation_report"


def test_quality_gate_warnings_are_locatable():
    from mediaflow.generation.schemas import QualityIssue
    from mediaflow.generation.stages.validation import FinalQualityGateStage

    class _Report:
        status = "BLOCKED"
        summary = "质量状态 BLOCKED；阻断 1 项"
        issues = [
            QualityIssue(
                issue_id="q-fact-001",
                category="factual",
                code="unsupported_claim",
                severity="blocker",
                location="第 2 节：性能数据",
                message="性能数字缺少来源",
                fix_suggestion="补充官方基准数据或删除该数字",
            )
        ]

    warnings = FinalQualityGateStage().assess(_Report())
    codes = [item.code for item in warnings]
    assert "unsupported_claim" in codes
    assert "quality_blocked" in codes
    blocker = next(item for item in warnings if item.code == "unsupported_claim")
    assert blocker.severity == "blocker"
    assert blocker.location == "第 2 节：性能数据"
    assert blocker.details["fix_suggestion"].startswith("补充官方基准数据")
    gate = next(item for item in warnings if item.code == "quality_blocked")
    assert gate.severity == "blocker"
    assert gate.details["quality_status"] == "BLOCKED"


async def test_draft_failure_blocks_downstream_stages(client, scripted_provider):
    scripted_provider.fail_stages = {"gen_article_drafting"}
    job_id = await _create_job(client)
    job = await wait_job(client, job_id)

    assert job["status"] == "FAILED"
    assert job["error_code"] == "model_call_failed"
    stages = _stages(job)
    assert stages["article_drafting"]["status"] == "FAILED"
    assert stages["article_drafting"]["error_code"] == "model_call_failed"

    draft_index = list(STAGE_SEQUENCE).index("article_drafting")
    downstream = list(STAGE_SEQUENCE[draft_index + 1 :])
    for key in downstream:
        assert stages[key]["status"] == "PENDING", key
        assert stages[key]["attempt"] == 0, key

    assert "gen_editorial_revision" not in scripted_provider.calls
    executed = {run["stage_key"] for run in job["stage_runs"]}
    assert executed == set(STAGE_SEQUENCE[: draft_index + 1])

    failed_run = next(
        run for run in job["stage_runs"] if run["stage_key"] == "article_drafting"
    )
    failure = failed_run["trace"]["failure"]
    assert failure["code"] == "model_call_failed"
    assert failure["category"] == "model_call"
    assert failure["retryable"] is True
    assert failure["disposition"] == "retry_stage"

    recovery = job["recovery"]
    assert recovery["failed_stage"] == "article_drafting"
    assert recovery["resume_from"] == "article_drafting"
    assert recovery["retryable"] is True
    assert recovery["pending_stages"] == downstream
    assert recovery["completed_stages"] == list(STAGE_SEQUENCE[:draft_index])


async def test_editorial_failure_can_retry_stage(client, scripted_provider):
    scripted_provider.fail_stages = {"gen_editorial_revision"}
    job_id = await _create_job(client)
    job = await wait_job(client, job_id)

    assert job["status"] == "FAILED"
    assert job["error_code"] == "content_application_failed"
    stages = _stages(job)
    assert stages["editorial_revision"]["status"] == "FAILED"
    assert stages["article_drafting"]["status"] == "SUCCESS"
    revision_index = list(STAGE_SEQUENCE).index("editorial_revision")
    for key in STAGE_SEQUENCE[revision_index + 1 :]:
        assert stages[key]["status"] == "PENDING", key

    failed_run = next(
        run for run in job["stage_runs"] if run["stage_key"] == "editorial_revision"
    )
    assert failed_run["trace"]["failure"]["category"] == "content_application"
    assert job["recovery"]["resume_from"] == "editorial_revision"
    assert job["recovery"]["retryable"] is True

    draft_calls = scripted_provider.calls.count("gen_article_drafting")
    assert draft_calls > 0

    scripted_provider.fail_stages = set()
    retried = await client.post(
        f"/api/v1/generation/jobs/{job_id}/stages/editorial_revision/retry"
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["job"]["status"] == "PENDING"

    job = await wait_job(client, job_id)
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    assert job["retry_count"] == 1
    assert scripted_provider.calls.count("gen_article_drafting") == draft_calls

    revision_runs = [
        run for run in job["stage_runs"] if run["stage_key"] == "editorial_revision"
    ]
    by_attempt = {run["attempt"]: run["status"] for run in revision_runs}
    assert by_attempt[1] == "FAILED"
    assert by_attempt[2] == "SUCCESS"
    assert _stages(job)["publishing"]["status"] == "SUCCESS"


async def test_resume_from_last_successful_stage_keeps_artifacts(
    client, scripted_provider
):
    scripted_provider.fail_stages = {"gen_factual_validation"}
    job_id = await _create_job(client)
    job = await wait_job(client, job_id)

    assert job["status"] == "FAILED"
    stages = _stages(job)
    assert stages["factual_validation"]["status"] == "FAILED"
    factual_index = list(STAGE_SEQUENCE).index("factual_validation")
    for key in STAGE_SEQUENCE[factual_index + 1 :]:
        assert stages[key]["status"] == "PENDING", key

    drafts_before = job["artifacts"]["article_drafting"]
    revision_before = job["artifacts"]["editorial_revision"]
    draft_calls = scripted_provider.calls.count("gen_article_drafting")
    revision_calls = scripted_provider.calls.count("gen_editorial_revision")

    scripted_provider.fail_stages = set()
    retried = await client.post(
        f"/api/v1/generation/jobs/{job_id}/retry",
        json={"from_stage": "factual_validation"},
    )
    assert retried.status_code == 200, retried.text

    job = await wait_job(client, job_id)
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    assert scripted_provider.calls.count("gen_article_drafting") == draft_calls
    assert scripted_provider.calls.count("gen_editorial_revision") == revision_calls
    assert job["artifacts"]["article_drafting"] == drafts_before
    assert job["artifacts"]["editorial_revision"] == revision_before

    stages = _stages(job)
    assert stages["factual_validation"]["status"] in ("SUCCESS", "SUCCEEDED_WITH_WARNINGS")
    assert stages["structural_validation"]["status"] == "SUCCESS"
    assert stages["publishing"]["status"] == "SUCCESS"
    assert job["quality"]["status"] in ("PASSED", "WARNING")
    assert job["recovery"]["resume_from"] == ""


async def test_json_failure_is_recorded_as_json_parse(client, scripted_provider):
    scripted_provider.overrides = {"gen_outline_generation": "这不是 JSON，只有一段说明文字"}
    job_id = await _create_job(client)
    job = await wait_job(client, job_id)

    assert job["status"] == "FAILED"
    assert job["error_code"] == "invalid_model_json"
    stages = _stages(job)
    assert stages["outline_generation"]["status"] == "FAILED"
    assert stages["outline_generation"]["error_code"] == "invalid_model_json"
    outline_index = list(STAGE_SEQUENCE).index("outline_generation")
    for key in STAGE_SEQUENCE[outline_index + 1 :]:
        assert stages[key]["status"] == "PENDING", key

    failed_run = next(
        run for run in job["stage_runs"] if run["stage_key"] == "outline_generation"
    )
    failure = failed_run["trace"]["failure"]
    assert failure["category"] == "json_parse"
    assert failed_run["trace"]["calls"][0]["raw_output"].startswith("这不是 JSON")
    assert job["recovery"]["retryable"] is True


def test_recovery_summary_names_interrupted_stage():
    from types import SimpleNamespace

    from mediaflow.generation.service import GenerationService
    from mediaflow.generation.stages import stage_catalog

    catalog = stage_catalog()
    stages = [
        {
            **item,
            "status": "SUCCESS"
            if index < 8
            else ("RETRYING" if index == 8 else "PENDING"),
            "attempt": 2 if index == 8 else (1 if index < 8 else 0),
            "error_code": "",
            "error_message": None,
            "duration_ms": None,
            "model": "",
        }
        for index, item in enumerate(catalog)
    ]
    job = SimpleNamespace(status="FAILED", error_code="interrupted")
    recovery = GenerationService._recovery_summary(stages, job)
    assert recovery["failed_stage"] == "article_drafting"
    assert recovery["resume_from"] == "article_drafting"
    assert recovery["retryable"] is True
    assert recovery["pending_stages"] == list(STAGE_SEQUENCE)[9:]
    assert recovery["completed_stages"] == list(STAGE_SEQUENCE)[:8]
