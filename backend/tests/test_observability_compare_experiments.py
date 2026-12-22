"""AI Run Trace、证据反向追踪、Run 对比与 A/B 实验验收。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from mediaflow.evidence.models import EvidenceItem
from mediaflow.generation.observability import (
    build_diagnostics,
    build_evidence_trace,
    build_stage_trace,
)
from mediaflow.generation.schemas import STAGE_SEQUENCE
from mediaflow.generation.stages import stage_catalog
from tests.test_generation_pipeline import MANUAL_TEXT, wait_job


async def wait_experiment(client, experiment_id: str, timeout: float = 45.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    experiment: dict = {}
    while asyncio.get_event_loop().time() < deadline:
        resp = await client.get(f"/api/v1/generation/experiments/{experiment_id}")
        assert resp.status_code == 200, resp.text
        experiment = resp.json()
        if experiment.get("status") not in ("PENDING", "RUNNING"):
            return experiment
        await asyncio.sleep(0.05)
    return experiment


def _base_config(**overrides) -> dict:
    base = {
        "manual_title": "手动素材",
        "manual_text": MANUAL_TEXT,
        "target_words": 600,
        "platform": "wechat",
        "article_type": "project_recommendation",
        "model": "mock-fixed",
        "model_parameters": {"temperature": 0.3, "max_tokens": 4096},
        "author_profile": {"name": "Base Author"},
    }
    base.update(overrides)
    return base


# ---- Stage Trace ----


async def test_trace_endpoints_expose_stage_timeline_and_model_calls(client):
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_title": "手动素材",
            "manual_text": MANUAL_TEXT,
            "target_words": 600,
            "platform": "wechat",
            "model": "mock-trace",
            "model_parameters": {"temperature": 0.2, "max_tokens": 2048},
        },
    )
    assert created.status_code == 200, created.text
    job_id = created.json()["job"]["id"]
    job = await wait_job(client, job_id)
    assert job["status"] == "SUCCEEDED", job.get("error_message")

    trace_resp = await client.get(f"/api/v1/generation/jobs/{job_id}/trace")
    assert trace_resp.status_code == 200, trace_resp.text
    trace = trace_resp.json()
    assert [item["stage_key"] for item in trace["timeline"]] == list(STAGE_SEQUENCE)
    assert len(trace["timeline"]) == 13
    assert trace["summary"]["stage_count"] == 13
    assert trace["summary"]["call_count"] == len(trace["calls"])
    assert trace["summary"]["input_tokens"] > 0
    assert trace["summary"]["output_tokens"] > 0

    first = trace["timeline"][0]
    for key in (
        "input_snapshot",
        "output",
        "prompt_version",
        "model",
        "attempts",
        "duration_ms",
        "started_at",
        "finished_at",
        "status",
        "error_code",
        "error_message",
    ):
        assert key in first
    assert first["attempts"] and first["attempts"][0]["input_snapshot"] is not None

    drafting = next(item for item in trace["timeline"] if item["stage_key"] == "article_drafting")
    assert drafting["calls"], "模型阶段必须有调用记录"
    call = drafting["calls"][0]
    for key in (
        "model",
        "model_parameters",
        "input_tokens",
        "output_tokens",
        "duration_ms",
        "prompt_key",
        "prompt_version",
        "rendered_prompt",
        "variables_snapshot",
        "raw_output",
    ):
        assert key in call
    assert call["model"] == "mock-trace"
    assert call["model_parameters"]["temperature"] == 0.2
    assert call["model_parameters"]["max_tokens"] == 2048
    assert call["rendered_prompt"].startswith("[mediaflow-stage:")
    assert call["variables_snapshot"]["article_type_key"] == "project_recommendation"

    structural = next(
        item for item in trace["timeline"] if item["stage_key"] == "structural_validation"
    )
    assert structural["calls"] == []
    # get_job 同步内嵌 trace/evidence_trace/diagnostics，便于单页面定位
    assert job["trace"]["summary"]["stage_count"] == 13
    assert "evidence_trace" in job["trace"]
    assert isinstance(job["diagnostics"], list)


def test_stage_trace_keeps_retry_attempts_failure_reason_and_calls():
    token_call = {
        "prompt_key": "gen_angle_planning",
        "prompt_version": "file:abc",
        "rendered_prompt": "[mediaflow-stage:gen_angle_planning]...",
        "variables_snapshot": {"source_text": "x"},
        "model": "m1",
        "model_parameters": {"temperature": 0.4},
        "input_tokens": 10,
        "output_tokens": 0,
        "duration_ms": 5,
        "error": "model_call_failed",
    }
    ok_call = {**token_call, "raw_output": "{}", "output_tokens": 8, "error": ""}
    rows = [
        SimpleNamespace(
            id="a1",
            stage_key="angle_planning",
            attempt=1,
            status="FAILED",
            model="m1",
            provider_name="mock",
            prompt_key="gen_angle_planning",
            prompt_version="file:abc",
            prompt_hash="h",
            input_tokens=10,
            output_tokens=0,
            duration_ms=5,
            input_snapshot={"task_config": {}},
            output=None,
            trace={"calls": [token_call]},
            error_code="model_call_failed",
            error_message="模拟失败",
            started_at=None,
            finished_at=None,
        ),
        SimpleNamespace(
            id="a2",
            stage_key="angle_planning",
            attempt=2,
            status="SUCCESS",
            model="m1",
            provider_name="mock",
            prompt_key="gen_angle_planning",
            prompt_version="file:abc",
            prompt_hash="h",
            input_tokens=10,
            output_tokens=8,
            duration_ms=9,
            input_snapshot={"task_config": {}},
            output={"angle": "ok"},
            trace={"calls": [ok_call]},
            error_code="",
            error_message=None,
            started_at=None,
            finished_at=None,
        ),
    ]
    trace = build_stage_trace(rows, stage_catalog_items=stage_catalog())
    stage = next(item for item in trace["timeline"] if item["stage_key"] == "angle_planning")
    assert stage["status"] == "SUCCESS"
    assert stage["attempt_count"] == 2
    assert stage["retry_count"] == 1
    assert [a["attempt"] for a in stage["attempts"]] == [1, 2]
    assert stage["attempts"][0]["status"] == "FAILED"
    assert stage["attempts"][0]["error_code"] == "model_call_failed"
    assert stage["attempts"][0]["error_message"] == "模拟失败"
    assert stage["attempts"][0]["calls"][0]["rendered_prompt"]
    assert stage["attempts"][1]["output"] == {"angle": "ok"}
    assert len(trace["calls"]) == 2
    assert trace["summary"]["retry_count"] == 1


# ---- 证据追踪 ----


def test_evidence_trace_reverses_fact_and_flags_lost_source():
    items = [
        EvidenceItem(
            evidence_id="ev-official",
            source_id="src-1",
            source_type="github",
            source_url="https://github.com/demo/repo",
            content="README says 2x faster",
            claim="官方声称 2 倍加速",
            evidence_type="official_claim",
            verification_status="unverified",
            metadata={"official_claim": True},
        ),
        EvidenceItem(
            evidence_id="ev-source",
            source_id="src-1",
            source_type="github",
            source_url="https://github.com/demo/repo",
            file_path="src/engine.py",
            commit_sha="abc1234",
            line_range=(10, 20),
            content="def build_index(): ...",
            claim="源码实现向量索引",
            evidence_type="source_implementation",
            verification_status="verified",
            metadata={"human_confirmed": True},
        ),
        EvidenceItem(
            evidence_id="ev-lost",
            source_id="src-1",
            source_type="github",
            source_url="https://github.com/demo/repo",
            file_path="src/legacy.py",
            commit_sha="abc1234",
            line_range=(1, 2),
            content="legacy code",
            claim="未被最终文章引用的源码证据",
            evidence_type="source_implementation",
            verification_status="partial",
        ),
        EvidenceItem(
            evidence_id="ev-user",
            source_id="src-user",
            source_type="manual",
            content="user tested 2x",
            claim="用户实测 2 倍",
            evidence_type="user_observation",
            verification_status="user_provided",
        ),
    ]
    serialized = [item.model_dump(mode="json") for item in items]
    content = "## 结论\n\n项目提供 2 倍加速的向量检索能力。\n\n源码实现了向量索引。"
    artifacts = {
        "evidence_extraction": {"items": serialized},
        "angle_planning": {"key_evidence_ids": ["ev-official", "ev-source", "ev-user"]},
        "outline_generation": {
            "title": "OpenIDEA",
            "sections": [
                {"id": "s1", "evidence_ids": ["ev-official", "ev-source", "ev-user"]}
            ],
        },
        "article_drafting": {
            "content": content,
            "sections": [
                {"id": "s1", "evidence_ids": ["ev-official", "ev-source", "ev-user"]}
            ],
            "fact_ledger": [],
        },
        "editorial_revision": {
            "content": content,
            "fact_ledger": [
                {
                    "fact_id": "fact-1",
                    "original_claim": "项目提供 2 倍加速的向量检索能力",
                    "section_id": "s1",
                    "paragraph_index": 0,
                    "numbers": ["2"],
                    "evidence_ids": ["ev-source"],
                    "criticality": "critical",
                },
                {
                    "fact_id": "fact-2",
                    "original_claim": "引用了不存在的证据",
                    "section_id": "s1",
                    "numbers": [],
                    "evidence_ids": ["ev-missing"],
                },
            ],
        },
        "final_article": {
            "title": "OpenIDEA",
            "content": content,
            "evidence_used": ["ev-official", "ev-source", "ev-user"],
        },
    }
    trace = build_evidence_trace(artifacts)
    assert trace["summary"]["evidence_count"] == 4
    assert trace["summary"]["fact_count"] == 2

    by_id = {item["evidence_id"]: item for item in trace["evidence"]}
    source = by_id["ev-source"]
    assert source["source_file"] == "src/engine.py"
    assert source["commit_sha"] == "abc1234"
    assert source["line_range"] == [10, 20]
    assert source["line_start"] == 10 and source["line_end"] == 20
    assert source["location"] == "src/engine.py:10-20"
    assert source["source_verified"] is True
    assert source["human_confirmed"] is True
    assert source["official_claim"] is False
    assert source["used_in_article"] is True
    assert source["used_fact_ids"] == ["fact-1"]

    official = by_id["ev-official"]
    assert official["official_claim"] is True
    assert official["source_verified"] is False
    assert official["human_confirmed"] is False

    user = by_id["ev-user"]
    assert user["human_confirmed"] is True

    lost = by_id["ev-lost"]
    assert lost["used_in_article"] is False
    assert lost["source_verified"] is True
    assert trace["lost_source_evidence"], "未进入最终文章的源码证据必须可定位"
    lost_row = next(item for item in trace["lost_source_evidence"] if item["evidence_id"] == "ev-lost")
    assert lost_row["dropped_at_stage"] in {
        "research_analysis",
        "angle_planning",
        "outline_generation",
        "article_drafting",
        "editorial_revision",
    }
    assert lost_row["source_file"] == "src/legacy.py"

    fact = next(item for item in trace["facts"] if item["fact_id"] == "fact-1")
    assert fact["evidence_ids"] == ["ev-source"]
    assert fact["article_excerpt"]
    assert fact["used_in_article"] is True
    assert fact["source_verified"] is True
    assert fact["human_confirmed"] is True
    missing = next(item for item in trace["facts"] if item["fact_id"] == "fact-2")
    assert missing["missing_evidence_ids"] == ["ev-missing"]
    assert "ev-missing" in trace["missing_evidence_ids"]
    assert trace["missing_fact_evidence"] == [
        {"fact_id": "fact-2", "evidence_ids": ["ev-missing"]}
    ]


def test_diagnostics_localizes_failed_stage_revision_break_and_gate_block():
    artifacts = {
        "evidence_extraction": {"items": []},
        "editorial_revision": {
            "task_results": [
                {
                    "task": "structure_cleanup",
                    "label": "结构调整",
                    "before_hash": "before",
                    "after_hash": "after",
                    "introduced_structural_issues": [
                        {
                            "code": "broken_table",
                            "location": "line 12",
                            "message": "表格列数不一致",
                            "severity": "blocker",
                        }
                    ],
                }
            ]
        },
        "final_quality_gate": {
            "status": "BLOCKED",
            "blockers": [
                {
                    "issue_id": "q-001",
                    "category": "structural",
                    "severity": "blocker",
                    "code": "broken_table",
                }
            ],
            "issues": [
                {
                    "issue_id": "q-001",
                    "category": "structural",
                    "severity": "blocker",
                    "code": "broken_table",
                    "location": "line 12",
                    "message": "表格列数不一致",
                    "fix_suggestion": "修复表格",
                    "revision_status": "manual_required",
                }
            ],
        },
    }
    trace = {
        "timeline": [
            {
                "stage_key": "editorial_revision",
                "label": "编辑修订",
                "attempts": [
                    {
                        "attempt": 1,
                        "status": "SUCCESS",
                        "error_code": "",
                        "error_message": None,
                    }
                ],
            },
            {
                "stage_key": "structural_validation",
                "label": "结构质量检查",
                "attempts": [
                    {
                        "attempt": 1,
                        "status": "FAILED",
                        "error_code": "model_call_failed",
                        "error_message": "模拟模型调用失败",
                    }
                ],
            },
        ],
        "calls": [
            {
                "stage_key": "structural_validation",
                "attempt": 1,
                "prompt_key": "gen_structural_validation",
                "model": "m1",
                "call_index": 0,
            }
        ],
    }
    diagnostics = build_diagnostics(artifacts, trace, {})
    by_code = {item["code"]: item for item in diagnostics}
    assert "revision_introduced_structural_issue" in by_code
    revision_diag = by_code["revision_introduced_structural_issue"]
    assert revision_diag["stage_key"] == "editorial_revision"
    assert revision_diag["task"] == "structure_cleanup"
    assert revision_diag["issues"][0]["code"] == "broken_table"
    assert revision_diag["before_hash"] == "before"

    assert "stage_failed" in by_code
    assert by_code["stage_failed"]["stage_key"] == "structural_validation"
    assert by_code["stage_failed"]["error_message"] == "模拟模型调用失败"

    quality = [item for item in diagnostics if item["code"] == "quality_issue"][0]
    assert quality["stage_key"] == "structural_validation"
    assert quality["issue_code"] == "broken_table"
    assert quality["revision_status"] == "manual_required"
    assert any(call["prompt_key"] == "gen_structural_validation" for call in quality["related_calls"])

    blocked = by_code["publish_gate_blocked"]
    assert blocked["stage_key"] == "final_quality_gate"
    assert blocked["blockers"] == ["q-001"]


# ---- Run 对比 ----


async def test_compare_runs_metrics_config_diff_and_paragraph_diff(client):
    job_ids: list[str] = []
    for article_type in ("project_recommendation", "deep_analysis"):
        resp = await client.post(
            "/api/v1/generation/jobs",
            json={
                "manual_title": "手动素材",
                "manual_text": MANUAL_TEXT,
                "target_words": 600,
                "article_type": article_type,
                "platform": "wechat",
            },
        )
        assert resp.status_code == 200, resp.text
        job_id = resp.json()["job"]["id"]
        finished = await wait_job(client, job_id)
        assert finished["status"] == "SUCCEEDED", finished.get("error_message")
        job_ids.append(job_id)

    comparison_resp = await client.get(
        "/api/v1/generation/compare",
        params={"left_id": job_ids[0], "right_id": job_ids[1]},
    )
    assert comparison_resp.status_code == 200, comparison_resp.text
    comparison = comparison_resp.json()
    assert comparison["left"]["id"] == job_ids[0]
    assert comparison["right"]["id"] == job_ids[1]
    metric_keys = [item["key"] for item in comparison["metrics"]]
    assert metric_keys == [
        "title",
        "length",
        "section_structure",
        "paragraph_length",
        "reader_value",
        "factual_accuracy",
        "style_conformity",
        "repetition_rate",
        "citation_completeness",
        "image_usage",
    ]
    for metric in comparison["metrics"]:
        assert {"left", "right", "winner", "delta", "label"} <= set(metric)
    assert comparison["metrics"][1]["left"]["word_count"] > 0
    assert comparison["metrics"][1]["right"]["word_count"] > 0
    assert "article_type" in comparison["summary"]["changed_fields"]
    assert any(item["field"] == "article_type" for item in comparison["differences"])
    assert comparison["same_source"] is True
    diff = comparison["paragraph_diff"]
    assert diff["left_paragraph_count"] > 0
    assert diff["right_paragraph_count"] > 0
    assert diff["ops"]
    assert any(op["type"] in ("replace", "insert", "delete") for op in diff["ops"])

    same = await client.get(
        "/api/v1/generation/compare",
        params={"left_id": job_ids[0], "right_id": job_ids[0]},
    )
    assert same.status_code == 422


# ---- A/B 实验 ----


async def test_ab_experiment_fixes_base_and_changes_only_article_type(client):
    resp = await client.post(
        "/api/v1/generation/experiments",
        json={
            "name": "文章类型 A/B",
            "variable": "article_type",
            "values": ["project_recommendation", "deep_analysis"],
            "base": _base_config(),
        },
    )
    assert resp.status_code == 200, resp.text
    created = resp.json()
    experiment = await wait_experiment(client, created["id"])
    assert experiment["status"] == "SUCCEEDED", experiment
    assert experiment["variable"] == "article_type"
    assert experiment["fixed_fields"]["model"] == "mock-fixed"
    assert experiment["fixed_fields"]["model_parameters"]["temperature"] == 0.3
    assert experiment["fixed_fields"]["platform"] == "wechat"
    assert experiment["fixed_fields"]["source"]["manual_text"] == MANUAL_TEXT
    assert len(experiment["arms"]) == 2
    assert [arm["label"] for arm in experiment["arms"]] == ["A", "B"]
    assert all(arm["job_id"] for arm in experiment["arms"])
    assert all(arm["status"] == "SUCCEEDED" for arm in experiment["arms"])
    assert all(arm["quality_status"] == "PASSED" for arm in experiment["arms"])

    jobs = []
    for arm in experiment["arms"]:
        job = (await client.get(f"/api/v1/generation/jobs/{arm['job_id']}")).json()
        assert job["config"]["model"] == "mock-fixed"
        assert job["config"]["model_parameters"]["temperature"] == 0.3
        assert job["config"]["platform"] == "wechat"
        assert job["config"]["experiment_id"] == experiment["id"]
        assert job["config"]["experiment_variable"] == "article_type"
        assert job["config"]["experiment_arm"] == arm["label"]
        assert job["config"]["author_profile"]["name"] == "Base Author"
        jobs.append(job)
    assert jobs[0]["article_type"] == "project_recommendation"
    assert jobs[1]["article_type"] == "deep_analysis"
    # 固定项完全一致，仅 article_type 改变
    for field in ("source_ids", "platform", "model", "author_profile", "target_words"):
        assert jobs[0]["config"].get(field) == jobs[1]["config"].get(field), field
    assert jobs[0]["config"]["article_type"] != jobs[1]["config"]["article_type"]

    listed = (await client.get("/api/v1/generation/experiments")).json()
    assert listed["total"] >= 1
    assert any(item["id"] == experiment["id"] for item in listed["items"])

    comparison = (
        await client.get(
            "/api/v1/generation/compare",
            params={"left_id": jobs[0]["id"], "right_id": jobs[1]["id"]},
        )
    ).json()
    assert "article_type" in comparison["summary"]["changed_fields"]
    assert comparison["same_source"] is True


async def test_ab_experiment_model_parameters_variable_applies_to_trace(client):
    resp = await client.post(
        "/api/v1/generation/experiments",
        json={
            "name": "温度 A/B",
            "variable": "model_parameters",
            "values": [{"temperature": 0.1}, {"temperature": 0.9}],
            "base": _base_config(),
        },
    )
    assert resp.status_code == 200, resp.text
    experiment = await wait_experiment(client, resp.json()["id"])
    assert experiment["status"] == "SUCCEEDED", experiment
    temps: list[float] = []
    for arm in experiment["arms"]:
        trace = (
            await client.get(f"/api/v1/generation/jobs/{arm['job_id']}/trace")
        ).json()
        drafting = next(
            call for call in trace["calls"] if call["stage_key"] == "article_drafting"
        )
        temps.append(drafting["model_parameters"]["temperature"])
        assert drafting["model_parameters"]["max_tokens"] == 4096
        assert drafting["model"] == "mock-fixed"
    assert temps == [0.1, 0.9]


async def test_ab_experiment_model_and_author_profile_variables(client):
    model_exp_resp = await client.post(
        "/api/v1/generation/experiments",
        json={
            "name": "模型 A/B",
            "variable": "model",
            "values": ["model-a", "model-b"],
            "base": _base_config(),
        },
    )
    assert model_exp_resp.status_code == 200, model_exp_resp.text
    model_exp = await wait_experiment(client, model_exp_resp.json()["id"])
    assert model_exp["status"] == "SUCCEEDED", model_exp
    models: list[str] = []
    for arm in model_exp["arms"]:
        trace = (
            await client.get(f"/api/v1/generation/jobs/{arm['job_id']}/trace")
        ).json()
        drafting = next(
            call for call in trace["calls"] if call["stage_key"] == "article_drafting"
        )
        models.append(drafting["model"])
    assert models == ["model-a", "model-b"]
    assert model_exp["fixed_fields"]["model"] == "mock-fixed"

    profile_exp_resp = await client.post(
        "/api/v1/generation/experiments",
        json={
            "name": "作者风格 A/B",
            "variable": "author_profile",
            "values": [{"name": "作者甲"}, {"name": "作者乙"}],
            "base": _base_config(),
        },
    )
    assert profile_exp_resp.status_code == 200, profile_exp_resp.text
    profile_exp = await wait_experiment(client, profile_exp_resp.json()["id"])
    assert profile_exp["status"] == "SUCCEEDED", profile_exp
    names: list[str] = []
    for arm in profile_exp["arms"]:
        job = (await client.get(f"/api/v1/generation/jobs/{arm['job_id']}")).json()
        names.append(job["config"]["author_profile"]["name"])
    assert names == ["作者甲", "作者乙"]


async def test_ab_experiment_angle_prompt_versions_are_recorded(client):
    detail = (await client.get("/api/v1/prompts/gen_angle_planning")).json()
    variant = detail["content"].rstrip() + "\n\n【A/B 变体】更强调源码边界与限制。"
    saved = await client.put(
        "/api/v1/prompts/gen_angle_planning",
        json={"content": variant, "note": "A/B 变体"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"].startswith("db:v")

    resp = await client.post(
        "/api/v1/generation/experiments",
        json={
            "name": "Angle Prompt A/B",
            "variable": "angle_prompt",
            "values": ["file", "db:v1"],
            "base": _base_config(),
        },
    )
    assert resp.status_code == 200, resp.text
    experiment = await wait_experiment(client, resp.json()["id"])
    assert experiment["status"] == "SUCCEEDED", experiment
    versions: list[str] = []
    for arm in experiment["arms"]:
        job = (await client.get(f"/api/v1/generation/jobs/{arm['job_id']}")).json()
        assert job["status"] == "SUCCEEDED"
        angle_run = next(
            run for run in job["stage_runs"] if run["stage_key"] == "angle_planning"
        )
        versions.append(angle_run["prompt_version"])
        call = angle_run["trace"]["calls"][0]
        assert call["template_source"] == "override"
        assert call["prompt_version"] == angle_run["prompt_version"]
        if "db:v1" in angle_run["prompt_version"]:
            assert "A/B 变体" in call["template_content"]
            assert "A/B 变体" in call["rendered_prompt"]
        else:
            assert "A/B 变体" not in call["template_content"]
    assert versions[0].startswith("file:") or versions[0].startswith("db:")
    assert versions[0] != versions[1]
    assert "db:v1" in versions


async def test_ab_experiment_validation_rejects_bad_variable_and_values(client):
    base = _base_config()
    bad_variable = await client.post(
        "/api/v1/generation/experiments",
        json={"variable": "source_ids", "values": [[], []], "base": base},
    )
    assert bad_variable.status_code == 422

    wrong_count = await client.post(
        "/api/v1/generation/experiments",
        json={"variable": "article_type", "values": ["project_recommendation"], "base": base},
    )
    assert wrong_count.status_code == 422

    same_values = await client.post(
        "/api/v1/generation/experiments",
        json={
            "variable": "platform",
            "values": ["wechat", "wechat"],
            "base": base,
        },
    )
    assert same_values.status_code == 422

    missing_source = await client.post(
        "/api/v1/generation/experiments",
        json={
            "variable": "platform",
            "values": ["wechat", "zhihu"],
            "base": {"article_type": "project_recommendation"},
        },
    )
    assert missing_source.status_code == 422

    meta = (await client.get("/api/v1/generation/experiments/meta")).json()
    assert {item["key"] for item in meta["variables"]} >= {
        "article_type",
        "model",
        "model_parameters",
        "angle_prompt",
        "author_profile",
    }
    assert "source" in meta["fixed_fields"]
    assert "model" in meta["fixed_fields"]
