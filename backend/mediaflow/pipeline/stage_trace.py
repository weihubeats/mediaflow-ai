"""Run 阶段可追溯视图模型（AI 调试工作台，Task 3）。

从 StageRun 真实记录与 run.stage_outputs 构建阶段详情、三视图（Prompt/Input/Output）
与阶段前后对比所需的确定性快照。原则：
- 只展示已落库的真实数据；缺字段返回空值并列入 missing_fields，由前端明确标记「数据未记录」；
- 不调用模型、不访问数据库、不修改阶段行为；
- 风格/事实指标为确定性统计（规则扫描 + 已记录的质量 trace），不伪造模型自报数据。
"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.deai.analyzer import flavor_density, rule_scan
from mediaflow.pipeline.stages import STAGE_LABELS, STAGE_SEQUENCE

# 用户重点关注的连续对比链：写作 → 风格润色 → 去 AI 味 → 质量修订 → 最终校验
COMPARE_CHAIN: tuple[str, ...] = (
    "writing",
    "style_polish",
    "deai",
    "quality_revise",
    "final_validation",
)

ARTICLE_STAGES: frozenset[str] = frozenset(
    {
        "writing",
        "article_assembly",
        "style_polish",
        "quality_revise",
        "deai",
        "final_validation",
    }
)

TRACE_FIELD_LABELS: dict[str, str] = {
    "prompt_content": "实际 Prompt 全文",
    "template_key": "Prompt 模板 key",
    "template_version": "Prompt 版本",
    "prompt_hash": "Prompt Hash",
    "prompt_source": "生效来源（数据库/文件）",
    "model": "模型名称",
    "provider_name": "模型供应商",
    "input_tokens": "输入 Token",
    "output_tokens": "输出 Token",
    "duration_ms": "调用耗时",
    "token_usage": "Token 用量",
    "input_hash": "输入 Hash",
    "input_chars": "输入字符数",
    "raw_output": "模型原始输出",
    "output_hash": "输出 Hash",
    "output_chars": "输出字符数",
    "parsed_output": "程序解析后的输出",
}

LOCAL_NOT_APPLICABLE: tuple[str, ...] = (
    "prompt_content",
    "template_key",
    "template_version",
    "prompt_hash",
    "prompt_source",
    "model",
    "provider_name",
    "input_tokens",
    "output_tokens",
    "duration_ms",
    "token_usage",
    "input_hash",
    "input_chars",
    "raw_output",
    "output_hash",
    "output_chars",
)


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _prompt_source(meta: dict[str, Any]) -> str:
    if meta.get("local"):
        return "local"
    source = str(meta.get("active_source") or "").strip()
    if source in ("database", "file"):
        return source
    return "unknown"


def _stage_status(rows: list[dict[str, Any]], has_output: bool) -> str:
    for row in reversed(rows):
        status = str(row.get("status") or "")
        if status:
            return status
    return "SUCCESS" if has_output else "UNRECORDED"


def _sum_optional(rows: list[dict[str, Any]], key: str) -> int | None:
    values = [int(row.get(key) or 0) for row in rows if row.get(key) is not None]
    return sum(values) if values else None


def _combined_token_usage(rows: list[dict[str, Any]]) -> dict[str, int] | None:
    inp = _sum_optional(rows, "input_tokens")
    outp = _sum_optional(rows, "output_tokens")
    if inp is None and outp is None:
        return None
    return {"input": inp or 0, "output": outp or 0, "total": (inp or 0) + (outp or 0)}


def _missing_fields(values: dict[str, Any]) -> list[str]:
    """空字符串/None 都视为未记录；raw_output 的空字符串是「模型确实返回空内容」。"""
    missing: list[str] = []
    for field, value in values.items():
        if field == "raw_output":
            if value is None:
                missing.append(field)
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            missing.append(field)
    return missing


def _serialize_call(row: dict[str, Any]) -> dict[str, Any]:
    meta = _as_dict(row.get("prompt_meta"))
    output = _as_dict(row.get("output"))
    raw_output = row.get("raw_output")
    required: dict[str, Any] = {
        "prompt_content": row.get("prompt_content"),
        "template_key": row.get("template_key"),
        "template_version": row.get("template_version"),
        "prompt_hash": row.get("prompt_hash"),
        "prompt_source": meta.get("active_source"),
        "model": row.get("model"),
        "provider_name": row.get("provider_name"),
        "input_tokens": row.get("input_tokens"),
        "output_tokens": row.get("output_tokens"),
        "duration_ms": row.get("duration_ms"),
        "token_usage": row.get("token_usage"),
        "input_hash": row.get("input_hash"),
        "input_chars": row.get("input_chars"),
        "output_hash": row.get("output_hash"),
        "output_chars": row.get("output_chars"),
        "raw_output": raw_output if raw_output is not None else None,
        "parsed_output": output or None,
    }
    local = bool(meta.get("local"))
    return {
        "attempt": row.get("attempt"),
        "call_index": row.get("call_index") or 1,
        "item_key": row.get("item_key") or "",
        "status": row.get("status") or "",
        "template_key": row.get("template_key") or "",
        "template_version": row.get("template_version") or "",
        "prompt_hash": row.get("prompt_hash") or "",
        "prompt_source": _prompt_source(meta),
        "prompt_meta": meta,
        "prompt_content": row.get("prompt_content") or None,
        "prompt_truncated": bool(meta.get("prompt_snapshot_truncated")),
        "model": row.get("model") or "",
        "provider_name": row.get("provider_name") or "",
        "model_params": _as_dict(row.get("model_params")),
        "input_tokens": row.get("input_tokens"),
        "output_tokens": row.get("output_tokens"),
        "token_usage": row.get("token_usage"),
        "duration_ms": row.get("duration_ms"),
        "input_hash": row.get("input_hash") or "",
        "input_chars": row.get("input_chars"),
        "raw_output": raw_output,
        "raw_output_recorded": raw_output is not None,
        "output_hash": row.get("output_hash") or "",
        "output_chars": row.get("output_chars"),
        "parsed_output": output or None,
        "context_audit": output.get("context_audit") or None,
        "section_audit": output.get("section_audit") or None,
        "error_code": row.get("error_code") or "",
        "error_message": row.get("error_message") or None,
        "started_at": row.get("started_at"),
        "finished_at": row.get("finished_at"),
        "local": local,
        "missing_fields": [] if local else _missing_fields(required),
        "not_applicable": list(LOCAL_NOT_APPLICABLE) if local else [],
    }


def _article_content(stage_key: str, output: dict[str, Any]) -> str | None:
    if stage_key not in ARTICLE_STAGES:
        return None
    if stage_key == "writing":
        sections = output.get("sections")
        if isinstance(sections, list):
            parts = [
                str(_as_dict(item).get("content") or "")
                for item in sections
                if isinstance(item, dict)
            ]
            return "\n\n".join(part for part in parts if part.strip())
        return None
    content = output.get("content")
    return str(content) if content is not None else None


def _style_signals(stage_key: str, output: dict[str, Any], content: str | None) -> dict[str, Any]:
    signals: dict[str, Any] = {}
    if content is not None:
        # get_run 会在生成期间被轮询；规则扫描限定在固定前缀，避免长文拖慢详情接口。
        scan_text = content[:12000]
        issues = rule_scan(scan_text)
        signals.update(
            {
                "chars": len(content),
                "style_scan_chars": len(scan_text),
                "paragraphs": len([part for part in re.split(r"\n\s*\n", content) if part.strip()]),
                "headings": sum(1 for line in content.splitlines() if line.lstrip().startswith("#")),
                "ai_flavor_issues": len(issues),
                "ai_flavor_density": round(flavor_density(issues, scan_text), 4),
            }
        )
    for key in (
        "style_fields",
        "guarded_chunks",
        "repaired_chunks",
        "failed_chunks",
        "chunks",
        "emoji_level",
        "emoji_adjusted",
        "skipped",
        "reason",
    ):
        if key in output:
            signals[key] = output[key]
    style_guard = output.get("style_guard") or output.get("style_guard_after")
    if isinstance(style_guard, dict):
        signals["style_guard_issues"] = len(style_guard.get("issues") or [])
    style_revision = output.get("style_revision")
    if isinstance(style_revision, dict):
        signals["style_revision_improved"] = bool(style_revision.get("improved"))
        signals["style_revision_no_regression"] = bool(style_revision.get("no_regression"))
        signals["style_revision_closed"] = len(style_revision.get("closed_issue_ids") or [])
        signals["style_revision_remaining"] = len(style_revision.get("remaining_issue_ids") or [])
    signals["recorded"] = bool(signals)
    return signals


def _fact_signals(
    stage_key: str,
    output: dict[str, Any],
    facts: list[dict[str, Any]],
) -> dict[str, Any]:
    verified = sum(
        1
        for fact in facts
        if str(fact.get("verification_status") or "") in ("VERIFIED", "PARTIALLY_VERIFIED")
    )
    signals: dict[str, Any] = {
        "facts_total": len(facts),
        "facts_verified": verified,
    }
    if stage_key == "writing":
        audits = output.get("section_audits")
        if isinstance(audits, list):
            signals["selected_fact_count"] = sum(
                int(_as_dict(item).get("selected_fact_count") or 0)
                for item in audits
                if isinstance(item, dict)
            )
    trace = output.get("quality_trace")
    if isinstance(trace, dict):
        after = _as_dict(trace.get("after"))
        signals["claim_counts"] = after.get("claim_counts") or None
        signals["issue_codes"] = after.get("issue_codes") or []
        signals["introduced_issues"] = len(trace.get("introduced_issues") or [])
        signals["fixed_issues"] = len(trace.get("fixed_issues") or [])
        signals["claim_changes"] = _as_dict(trace.get("claim_changes")).get("counts") or None
        signals["content_changed"] = bool(trace.get("content_changed"))
    warnings = output.get("fact_guard_warnings")
    if isinstance(warnings, list):
        signals["fact_guard_warnings"] = len(warnings)
    claim_recheck = output.get("claim_recheck")
    if isinstance(claim_recheck, dict):
        signals["claim_recheck_blocked"] = bool(claim_recheck.get("blocked"))
    semantic_guard = output.get("semantic_guard")
    if isinstance(semantic_guard, dict):
        signals["semantic_regressions"] = int(semantic_guard.get("regression_count") or 0)
        signals["semantic_guard_blocked"] = bool(semantic_guard.get("blocked"))
    style_revision = output.get("style_revision")
    if isinstance(style_revision, dict) and "facts_and_conclusions_preserved" in style_revision:
        signals["facts_preserved"] = bool(style_revision["facts_and_conclusions_preserved"])
    coverage = output.get("fact_coverage")
    if isinstance(coverage, dict):
        signals["fact_coverage"] = {
            key: coverage.get(key)
            for key in ("facts_total", "facts_referenced", "coverage_ratio", "unsupported_claims_count")
            if key in coverage
        }
    signals["recorded"] = bool(signals)
    return signals


def _next_stage(
    stage_key: str,
    ordered_keys: list[str],
    rows_by_stage: dict[str, list[dict[str, Any]]],
) -> dict[str, Any] | None:
    try:
        index = ordered_keys.index(stage_key)
    except ValueError:
        return None
    if index + 1 >= len(ordered_keys):
        return None
    next_key = ordered_keys[index + 1]
    calls = rows_by_stage.get(next_key) or []
    first = calls[0] if calls else {}
    meta = _as_dict(first.get("prompt_meta"))
    context_audit = _as_dict(_as_dict(first.get("output")).get("context_audit"))
    return {
        "stage_key": next_key,
        "label": STAGE_LABELS.get(next_key, next_key),
        "local": bool(meta.get("local")),
        "template_key": first.get("template_key") or "",
        "prompt_content": first.get("prompt_content") or None,
        "prompt_truncated": bool(meta.get("prompt_snapshot_truncated")),
        "input_hash": first.get("input_hash") or "",
        "input_chars": first.get("input_chars"),
        "context_audit": {
            key: context_audit.get(key)
            for key in (
                "input_budget",
                "actual_input_chars",
                "actual_input_tokens",
                "context_usage",
                "source_count",
                "file_count",
                "evidence_count",
                "fact_count",
                "truncated",
                "omitted_items",
            )
            if key in context_audit
        }
        or None,
        "recorded": bool(first.get("prompt_content") or first.get("input_hash")),
    }


def build_run_stage_trace(
    run_item: dict[str, Any], stage_rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """聚合 run 的阶段级调试视图（供 GET /pipeline/runs/{id} 直接返回）。"""
    outputs_raw = run_item.get("stage_outputs")
    outputs = outputs_raw if isinstance(outputs_raw, dict) else {}
    rows = [row for row in (stage_rows or []) if isinstance(row, dict)]
    rows_by_stage: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_stage.setdefault(str(row.get("stage_key") or ""), []).append(row)
    ordered_keys = [key for key in STAGE_SEQUENCE if key in rows_by_stage or key in outputs]
    ordered_keys.extend(
        sorted(key for key in rows_by_stage if key and key not in ordered_keys)
    )

    fact_output = outputs.get("fact_extraction")
    facts = [
        item
        for item in (_as_dict(fact_output).get("facts") or [])
        if isinstance(item, dict)
    ]

    stages: list[dict[str, Any]] = []
    for stage_key in ordered_keys:
        stage_calls = rows_by_stage.get(stage_key) or []
        ai_calls = [
            row
            for row in stage_calls
            if not _as_dict(row.get("prompt_meta")).get("local")
        ]
        local = bool(stage_calls) and not ai_calls
        primary = ai_calls[0] if ai_calls else (stage_calls[0] if stage_calls else {})
        meta = _as_dict(primary.get("prompt_meta"))
        stage_output = _as_dict(outputs.get(stage_key))
        parsed_output = stage_output or _as_dict(primary.get("output")) or None
        content = _article_content(stage_key, stage_output)
        calls = [_serialize_call(row) for row in stage_calls]
        raw_output = primary.get("raw_output")
        required: dict[str, Any] = {
            "prompt_content": primary.get("prompt_content"),
            "template_key": primary.get("template_key"),
            "template_version": primary.get("template_version"),
            "prompt_hash": primary.get("prompt_hash"),
            "prompt_source": meta.get("active_source"),
            "model": primary.get("model"),
            "provider_name": primary.get("provider_name"),
            "input_tokens": _sum_optional(ai_calls, "input_tokens"),
            "output_tokens": _sum_optional(ai_calls, "output_tokens"),
            "duration_ms": _sum_optional(ai_calls, "duration_ms"),
            "token_usage": _combined_token_usage(ai_calls),
            "input_hash": primary.get("input_hash"),
            "input_chars": primary.get("input_chars"),
            "output_hash": primary.get("output_hash"),
            "output_chars": primary.get("output_chars"),
            "raw_output": raw_output if raw_output is not None else None,
            "parsed_output": parsed_output,
        }
        stages.append(
            {
                "stage_key": stage_key,
                "label": STAGE_LABELS.get(stage_key, stage_key),
                "order": len(stages),
                "status": _stage_status(stage_calls, bool(stage_output)),
                "local": local,
                "has_ai": bool(ai_calls),
                "call_count": len(stage_calls),
                "template_key": primary.get("template_key") or "",
                "template_version": primary.get("template_version") or "",
                "prompt_hash": primary.get("prompt_hash") or "",
                "prompt_source": _prompt_source(meta),
                "prompt_meta": meta,
                "prompt_content": primary.get("prompt_content") or None,
                "prompt_truncated": bool(meta.get("prompt_snapshot_truncated")),
                "model": primary.get("model") or "",
                "provider_name": primary.get("provider_name") or "",
                "model_params": _as_dict(primary.get("model_params")),
                "input_tokens": required["input_tokens"],
                "output_tokens": required["output_tokens"],
                "token_usage": required["token_usage"],
                "duration_ms": required["duration_ms"],
                "input_hash": primary.get("input_hash") or "",
                "input_chars": primary.get("input_chars"),
                "raw_output": raw_output,
                "raw_output_recorded": raw_output is not None,
                "output_hash": primary.get("output_hash") or "",
                "output_chars": primary.get("output_chars"),
                "parsed_output": parsed_output,
                "stage_output": stage_output or None,
                "article_content": content,
                "article_chars": len(content) if content is not None else None,
                "style_signals": _style_signals(stage_key, stage_output, content),
                "fact_signals": _fact_signals(stage_key, stage_output, facts),
                "next_stage": _next_stage(stage_key, ordered_keys, rows_by_stage),
                "calls": calls,
                "missing_fields": [] if local else _missing_fields(required),
                "not_applicable": list(LOCAL_NOT_APPLICABLE) if local else [],
            }
        )

    complete = sum(1 for stage in stages if stage["has_ai"] and not stage["missing_fields"])
    return {
        "available": bool(stages),
        "generated_from": "pipeline_stage_runs + stage_outputs",
        "stages": stages,
        "chain": [key for key in COMPARE_CHAIN if key in ordered_keys],
        "summary": {
            "stage_count": len(stages),
            "ai_stage_count": sum(1 for stage in stages if stage["has_ai"]),
            "call_count": sum(len(stage["calls"]) for stage in stages),
            "complete_ai_stage_count": complete,
            "incomplete_stage_keys": [
                stage["stage_key"] for stage in stages if stage["has_ai"] and stage["missing_fields"]
            ],
            "legacy_stage_keys": [
                stage["stage_key"] for stage in stages if bool(_as_dict(stage["prompt_meta"]).get("legacy"))
            ],
        },
    }


__all__ = ["COMPARE_CHAIN", "TRACE_FIELD_LABELS", "build_run_stage_trace"]
