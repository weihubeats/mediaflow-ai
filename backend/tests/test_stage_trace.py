"""Run 全链路 AI 调试工作台（Task 3）后端测试。

覆盖：阶段真实 Prompt/原始输出/哈希/字符数/Token/耗时落库、缺字段诚实标记、
三视图数据、阶段前后对比链与本地确定性阶段不伪造模型数据。
"""

from __future__ import annotations

import asyncio
import hashlib

from mediaflow.pipeline.stage_trace import build_run_stage_trace


async def _wait_run(client, run_id: str, timeout: float = 20.0) -> dict:
    for _ in range(int(timeout * 10)):
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
    return run


async def test_stage_trace_records_real_prompt_raw_output_and_fingerprints(client, scripted_provider):
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "manual_title": "性能优化工具",
            "target_words": 1200,
        },
    )
    assert resp.status_code == 200
    run = await _wait_run(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    trace = run["stage_trace"]
    assert trace["available"] is True
    assert trace["generated_from"] == "pipeline_stage_runs + stage_outputs"
    stages = {stage["stage_key"]: stage for stage in trace["stages"]}
    assert {
        "writing",
        "style_polish",
        "quality_review",
        "quality_revise",
        "deai",
        "final_validation",
    } <= set(stages)

    writing = stages["writing"]
    assert writing["has_ai"] is True
    assert writing["template_key"] in ("article", "article_tutorial", "article_recommend")
    assert writing["template_version"]
    assert writing["prompt_content"] and "正在写" in writing["prompt_content"]
    assert writing["prompt_source"] in ("database", "file")
    assert writing["model"] and writing["provider_name"]
    assert writing["input_tokens"] and writing["output_tokens"] and writing["duration_ms"] is not None
    assert writing["token_usage"]["total"] == writing["input_tokens"] + writing["output_tokens"]
    assert writing["input_hash"] == hashlib.sha256(writing["prompt_content"].encode()).hexdigest()
    assert writing["input_chars"] == len(writing["prompt_content"])
    assert writing["raw_output_recorded"] is True
    assert writing["raw_output"]
    assert writing["output_hash"] == hashlib.sha256(writing["raw_output"].encode()).hexdigest()
    assert writing["output_chars"] == len(writing["raw_output"])
    assert writing["missing_fields"] == []
    assert writing["article_content"]
    assert writing["article_chars"] == len(writing["article_content"])
    assert writing["next_stage"]["stage_key"] == "article_assembly"

    # 重点阶段：去 AI 味 / 质量审查 / 质量修订都有真实原始返回，不能只留模板 key
    for key in ("deai", "quality_review", "quality_revise"):
        stage = stages[key]
        assert stage["prompt_content"] and stage["raw_output_recorded"]
        assert stage["output_hash"] and stage["output_chars"] > 0
        assert stage["missing_fields"] == [], (key, stage["missing_fields"])

    # 本地确定性阶段：没有模型 Prompt，明确标记不适用而不是伪造
    assembly = stages["article_assembly"]
    assert assembly["local"] is True
    assert assembly["has_ai"] is False
    assert assembly["prompt_content"] is None
    assert assembly["raw_output_recorded"] is False
    assert "prompt_content" in assembly["not_applicable"]
    assert assembly["missing_fields"] == []


async def test_stage_trace_supports_continuous_compare_chain(client, scripted_provider):
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "材质顺序写速度提升 42%，默认开启 WAL 模式，测试覆盖读路径。",
            "target_words": 1000,
        },
    )
    run = await _wait_run(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    trace = run["stage_trace"]
    assert trace["chain"] == [
        "writing",
        "style_polish",
        "deai",
        "quality_revise",
        "final_validation",
    ]
    stages = {stage["stage_key"]: stage for stage in trace["stages"]}
    for key in trace["chain"]:
        stage = stages[key]
        assert stage["article_content"] is not None, key
        assert stage["style_signals"]["recorded"] is True, key
        assert stage["fact_signals"]["facts_total"] > 0, key
        assert stage["fact_signals"]["facts_verified"] >= 0
    assert stages["writing"]["style_signals"]["ai_flavor_issues"] >= 0
    assert stages["deai"]["style_signals"]["ai_flavor_density"] >= 0


def test_stage_trace_missing_fields_are_explicit_and_not_fabricated():
    """旧数据/缺字段：只报告未记录，不生成假 Prompt 或假 Hash。"""
    run_item = {
        "stage_outputs": {
            "understand": {"summary": "旧阶段输出"},
        }
    }
    rows = [
        {
            "stage_key": "understand",
            "attempt": 1,
            "call_index": 1,
            "item_key": "",
            "status": "SUCCESS",
            "template_key": "understand",
            "template_version": "",
            "prompt_hash": "",
            "prompt_meta": {"legacy": True, "active_source": "unknown"},
            "prompt_content": "被截断的历史 Prompt"[:400],
            "model": "",
            "provider_name": "",
            "input_tokens": None,
            "output_tokens": None,
            "duration_ms": None,
            "token_usage": None,
            "input_hash": "",
            "input_chars": None,
            "raw_output": None,
            "output_hash": "",
            "output_chars": None,
            "output": None,
        }
    ]
    trace = build_run_stage_trace(run_item, rows)
    stage = trace["stages"][0]
    for field in (
        "raw_output",
        "output_hash",
        "output_chars",
        "input_hash",
        "model",
        "provider_name",
        "input_tokens",
        "output_tokens",
        "duration_ms",
        "token_usage",
    ):
        assert field in stage["missing_fields"]
    assert stage["raw_output"] is None
    assert stage["output_hash"] == ""
    assert stage["next_stage"] is None
    assert "understand" in trace["summary"]["legacy_stage_keys"]

    # 空字符串表示模型确实返回空内容：记录状态与「未记录」必须区分
    rows[0]["raw_output"] = ""
    trace = build_run_stage_trace(run_item, rows)
    stage = trace["stages"][0]
    assert stage["raw_output"] == ""
    assert stage["raw_output_recorded"] is True
    assert "raw_output" not in stage["missing_fields"]
