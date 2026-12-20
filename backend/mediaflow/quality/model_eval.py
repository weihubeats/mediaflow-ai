"""跨模型文章质量评测（确定性，不用模型自评分）。

设计目标：在「同一素材 / 同一文章类型 / 同一作者风格 / 同一审查规则」下，对不同模型
生成的文章给出**可复现、可比较**的质量画像。所有分数来自确定性组件与已落库的阶段产物，
不调用模型、不采信模型返回的 score（除非作为旁路参考并显式标注）。

维度对齐用户要求的 10 项：
  1. 文章类型匹配      article_type_content_checks
  2. 文章结构合理性    run_deterministic_checks → structure_quality + metrics 结构指标
  3. 读者价值          build_section_increment_report（信息增量）+ 钩子/判断（style checks）
  4. 事实准确性        run_deterministic_checks → factual_accuracy + claim_report 覆盖率
  5. 推断是否超出证据  claims.certainty_violations + technical_review(UNSUPPORTED)
  6. 全文重复          detect_article_repetition + duplicate_ratio
  7. 作者风格一致性    style_compliance_checks（9 字段） + style_consistency 维度
  8. Markdown 正确性   publishers.markdown_validation.analyze_markdown
  9. 参考来源正确性    check_fact_coverage + 参考来源重复/失配
 10. 阅读流畅度        run_deterministic_checks → readability + 长句/长段指标

典型用法：
    report = evaluate_article(content, article_type="project_recommendation", ...)
    profile = build_model_profile(run_row, stage_rows)
    comparison = compare_runs([{"profile": profile, "evaluation": report}, ...])
"""

from __future__ import annotations

from typing import Any

from mediaflow.branding.style_profile import style_compliance_checks
from mediaflow.pipeline.article_types import article_type_content_checks
from mediaflow.pipeline.claims import build_claim_report
from mediaflow.pipeline.editorial import (
    build_section_increment_report,
    detect_article_repetition,
)
from mediaflow.pipeline.fact_evidence import check_fact_coverage
from mediaflow.publishers.markdown_validation import analyze_markdown
from mediaflow.quality.deterministic import run_deterministic_checks

# 统一评测维度：(key, 中文名, 权重, 数据来源说明)
UNIFIED_DIMENSIONS: list[dict[str, Any]] = [
    {"key": "article_type_fit", "label": "文章类型匹配", "weight": 0.10,
     "source": "article_type_content_checks"},
    {"key": "structure", "label": "文章结构合理性", "weight": 0.10,
     "source": "deterministic.structure_quality"},
    {"key": "reader_value", "label": "读者价值", "weight": 0.10,
     "source": "section_increment + 钩子/判断"},
    {"key": "factual_accuracy", "label": "事实准确性", "weight": 0.12,
     "source": "deterministic.factual_accuracy + claim 覆盖率"},
    {"key": "evidence_discipline", "label": "推断是否超出证据", "weight": 0.12,
     "source": "claims.certainty_violations + technical_review"},
    {"key": "repetition", "label": "全文重复", "weight": 0.10,
     "source": "detect_article_repetition + duplicate_ratio"},
    {"key": "author_style", "label": "作者风格一致性", "weight": 0.08,
     "source": "style_compliance_checks + deterministic.style_consistency"},
    {"key": "markdown_correctness", "label": "Markdown 正确性", "weight": 0.10,
     "source": "analyze_markdown"},
    {"key": "reference_correctness", "label": "参考来源正确性", "weight": 0.10,
     "source": "check_fact_coverage + 参考来源去重"},
    {"key": "reading_fluency", "label": "阅读流畅度", "weight": 0.08,
     "source": "deterministic.readability + 长句/长段"},
]

DIMENSION_KEYS = [d["key"] for d in UNIFIED_DIMENSIONS]
DIMENSION_LABELS = {d["key"]: d["label"] for d in UNIFIED_DIMENSIONS}

METHOD_NOTE = (
    "本评测只用确定性规则与已落库阶段产物计算，不采用模型自身返回的 score 作为质量依据；"
    "模型自评分（quality_report.ai_review）如有仅作旁路参考，不参与统一维度打分。"
)


def _clamp(value: float) -> float:
    return round(max(0.0, min(100.0, float(value))), 1)


def _score_from_violations(base: float, count: float, step: float, cap: float) -> float:
    return _clamp(base - min(cap, count * step))


def evaluate_article(
    content: str,
    *,
    title: str = "",
    article_type: str = "",
    target_words: int = 0,
    facts: list[dict] | None = None,
    sources: list[dict] | None = None,
    material_text: str = "",
    effective_style: dict | None = None,
    quality_report: dict | None = None,
    technical_review: dict | None = None,
) -> dict[str, Any]:
    """对一篇文章产出统一 10 维度评测。纯确定性，不调用模型。

    quality_report / technical_review 为可选：传入 final_validation 已落库的报告可复用其
    确定性结果（如 claim 复核、技术审查 UNSUPPORTED），不传则本函数自行计算等价指标。
    """
    content = content or ""
    facts = [f for f in (facts or []) if isinstance(f, dict)]
    sources = [s for s in (sources or []) if isinstance(s, dict)]

    det = run_deterministic_checks(
        content,
        title=title,
        target_words=target_words,
        facts=facts,
        sources=sources,
        material_text=material_text,
        article_type=article_type,
    )
    det_dims = det.get("dimensions") or {}
    metrics = det.get("metrics") or {}

    # 类型匹配
    type_checks = article_type_content_checks(content, article_type) if article_type else {
        "warnings": [], "fit_gaps": [], "mismatch": False, "metrics": {}
    }
    type_gaps = type_checks.get("fit_gaps") or []
    type_mismatch = bool(type_checks.get("mismatch"))
    type_score = _score_from_violations(
        100.0,
        sum(1 for g in type_gaps if g.get("severity") == "major")
        + (3 if type_mismatch else 0),
        22.0,
        70.0,
    )

    # 事实/Claim（复用 deterministic 已算的 claim_report 指标，避免重复核课）
    claim_total = int(metrics.get("claims_total") or 0)
    claim_coverage = float(metrics.get("claim_evidence_coverage") or 0.0)
    claim_unverified = int(metrics.get("claim_unverified_count") or 0)
    claim_conflicts = int(metrics.get("claim_conflicts_count") or 0)
    if quality_report and isinstance(quality_report.get("claim_coverage"), dict):
        # 仅当报告确实带 claim_coverage 时才覆盖；避免只含 ai_review 的报告把指标清零。
        claim_cov = quality_report["claim_coverage"]
        claim_total = int(claim_cov.get("claims_total") or claim_total)
        claim_coverage = float(claim_cov.get("evidence_coverage_ratio") or claim_coverage)
        claim_unverified = int(claim_cov.get("unverified_claims_count") or claim_unverified)
        claim_conflicts = int(claim_cov.get("conflicts_count") or claim_conflicts)

    # 推断是否超出证据：确定性措辞违规 + 技术审查 UNSUPPORTED
    def _as_count(value: Any) -> int:
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, (list, tuple, dict)):
            return len(value)
        return 0

    # 措辞违规始终由确定性组件计算，绝不取模型自评值
    claim_probe = build_claim_report(content, [], facts, sources, derived=True)
    certainty_violations = _as_count(claim_probe.get("certainty_violations"))
    technical_unsupported = 0
    if technical_review:
        verdicts = technical_review.get("verdicts")
        if isinstance(verdicts, dict):
            verdicts = verdicts.get("verdicts") or verdicts.get("items") or []
        for item in (verdicts or []):
            if isinstance(item, dict) and str(item.get("verdict") or "").upper() == "UNSUPPORTED":
                technical_unsupported += 1
        technical_unsupported += len(technical_review.get("required_actions") or [])
    inference_score = _score_from_violations(
        100.0,
        certainty_violations * 1.0 + claim_unverified * 1.5 + claim_conflicts * 2.0
        + technical_unsupported * 3.0,
        10.0,
        75.0,
    )

    # 重复
    repetition = detect_article_repetition(content)
    rep_issues = int(metrics.get("repetition_issues_count") or len(repetition.get("issues") or []))
    dup_ratio = float(metrics.get("duplicate_ratio") or 0.0)
    repetition_score = _score_from_violations(100.0, rep_issues + dup_ratio * 30, 8.0, 70.0)

    # 风格一致性
    style_checks = style_compliance_checks(content, effective_style or {}, article_type=article_type)
    style_issue_count = len(style_checks.get("issues") or [])
    style_dim_score = float((det_dims.get("style_consistency") or {}).get("score") or 90.0)
    author_style_score = _score_from_violations(
        (style_dim_score + 100.0) / 2.0, style_issue_count, 9.0, 60.0
    )

    # Markdown 正确性
    md_analysis = analyze_markdown(content)
    md_errors = len(md_analysis.get("errors") or [])
    md_warnings = len(md_analysis.get("warnings") or [])
    md_score = _score_from_violations(100.0, md_errors * 2.0 + md_warnings, 8.0, 85.0)

    # 参考来源正确性
    coverage = check_fact_coverage(content, facts, sources, material_text=material_text)
    unsupported = len(coverage.get("unsupported_claims") or [])
    ref_dim_score = float((det_dims.get("source_coverage") or {}).get("score") or 70.0)
    reference_score = _score_from_violations(
        ref_dim_score, unsupported * 1.5, 10.0, 60.0
    )

    # 读者价值（信息增量 + 钩子/判断）
    increment = build_section_increment_report(content, sections=None, brief=None, facts=facts)
    inc_metrics = increment.get("metrics") or {}
    repeated_conclusions = int(inc_metrics.get("repeated_conclusions") or 0)
    logic_jumps = int(inc_metrics.get("logic_jumps") or 0)
    new_facts = int(inc_metrics.get("total_new_facts") or 0)
    new_analysis = int(inc_metrics.get("total_new_analysis") or 0)
    style_metrics = style_checks.get("metrics") or {}
    hook_opening = bool(style_metrics.get("hook_opening"))
    verdict_ending = bool(style_metrics.get("verdict_ending"))
    reader_value_score = _score_from_violations(
        72.0 + min(18.0, (new_facts + new_analysis) * 2.0) + (5 if hook_opening else 0)
        + (5 if verdict_ending else 0),
        repeated_conclusions + logic_jumps,
        8.0,
        70.0,
    )

    # 结构 / 流畅度
    structure_score = float((det_dims.get("structure_quality") or {}).get("score") or 80.0)
    fluency_score = float((det_dims.get("readability") or {}).get("score") or 80.0)
    factual_score = float((det_dims.get("factual_accuracy") or {}).get("score") or 80.0)
    factual_score = _score_from_violations(
        factual_score, claim_conflicts * 1.0, 4.0, 30.0
    )

    scores = {
        "article_type_fit": type_score,
        "structure": structure_score,
        "reader_value": reader_value_score,
        "factual_accuracy": factual_score,
        "evidence_discipline": inference_score,
        "repetition": repetition_score,
        "author_style": author_style_score,
        "markdown_correctness": md_score,
        "reference_correctness": reference_score,
        "reading_fluency": fluency_score,
    }

    evidence_by_key: dict[str, list[str]] = {
        "article_type_fit": list(type_checks.get("warnings") or [])[:5],
        "structure": (det_dims.get("structure_quality") or {}).get("evidence") or [],
        "reader_value": [
            f"新增事实 {new_facts}，新增分析 {new_analysis}",
            f"钩子开头 {'有' if hook_opening else '无'}，判断收尾 {'有' if verdict_ending else '无'}",
        ],
        "factual_accuracy": (det_dims.get("factual_accuracy") or {}).get("evidence") or [],
        "evidence_discipline": [
            f"结论 {claim_total} 条，证据覆盖 {claim_coverage}，未验证 {claim_unverified}，冲突 {claim_conflicts}",
            f"措辞违规 {certainty_violations}，技术审查 UNSUPPORTED {technical_unsupported}",
        ],
        "repetition": [
            f"重复问题 {rep_issues}，重复段落占比 {dup_ratio}",
            *(
                (repetition.get("summary") or [])[:2]
                if isinstance(repetition.get("summary"), list)
                else []
            ),
        ],
        "author_style": list(style_checks.get("issues") or [])[:5],
        "markdown_correctness": (md_analysis.get("errors") or [])[:5] + (md_analysis.get("warnings") or [])[:3],
        "reference_correctness": [
            f"无来源数字断言 {unsupported}",
            f"来源覆盖分 {ref_dim_score}",
        ],
        "reading_fluency": (det_dims.get("readability") or {}).get("evidence") or [],
    }

    dimensions: dict[str, dict[str, Any]] = {}
    overall = 0.0
    for dim in UNIFIED_DIMENSIONS:
        key = dim["key"]
        score = scores[key]
        overall += score * dim["weight"]
        dimensions[key] = {
            "key": key,
            "label": dim["label"],
            "weight": dim["weight"],
            "score": score,
            "source": dim["source"],
            "evidence": [str(e) for e in (evidence_by_key.get(key) or [])][:6],
        }

    return {
        "dimensions": dimensions,
        "overall_score": _clamp(overall),
        "model_self_score_used": False,
        "method_note": METHOD_NOTE,
        "model_self_score_side_channel": (
            {
                "available": (quality_report or {}).get("ai_review", {}).get("available", False),
                "note": "仅旁路参考，不参与统一维度打分",
            }
            if quality_report
            else {"available": False}
        ),
        "metrics": {
            "word_count": metrics.get("word_count"),
            "section_count": metrics.get("section_count"),
            "claim_total": claim_total,
            "claim_evidence_coverage": claim_coverage,
            "certainty_violations": certainty_violations,
            "technical_unsupported": technical_unsupported,
            "repetition_issues": rep_issues,
            "duplicate_ratio": dup_ratio,
            "markdown_errors": md_errors,
            "markdown_warnings": md_warnings,
            "style_issues": style_issue_count,
            "unsupported_claims": unsupported,
        },
        "raw": {
            "deterministic": det,
            "type_checks": type_checks,
            "repetition": repetition,
            "increment": increment,
            "style_checks": style_checks,
            "markdown": {k: md_analysis.get(k) for k in ("errors", "warnings", "structure")},
            "coverage": {k: coverage.get(k) for k in ("facts_total", "coverage_ratio", "unsupported_claims")},
        },
    }


def build_model_profile(run_row: Any, stage_rows: list[Any]) -> dict[str, Any]:
    """从一次 run 的落库数据提取模型画像（名称/版本/参数/Token/耗时/Prompt 快照/中间结果）。

    run_row 需具备：id/model/provider_name/config_snapshot/total_*_tokens/total_duration_ms/
    retry_count/prompt_versions。stage_rows 为 StageRun 列表（含 input_snapshot/output/
    template_key/template_version/duration_ms/tokens/request_params）。
    """
    snap = dict(getattr(run_row, "config_snapshot", None) or {})
    stage_meta: list[dict[str, Any]] = []
    request_params: dict[str, dict[str, Any]] = {}
    for row in stage_rows or []:
        output = dict(getattr(row, "output", None) or {})
        params = output.get("request_params")
        if isinstance(params, dict):
            request_params[str(getattr(row, "stage_key", ""))] = params
        stage_meta.append(
            {
                "stage_key": getattr(row, "stage_key", ""),
                "attempt": getattr(row, "attempt", 1),
                "call_index": getattr(row, "call_index", 1),
                "status": getattr(row, "status", ""),
                "template_key": getattr(row, "template_key", ""),
                "template_version": getattr(row, "template_version", ""),
                "model": getattr(row, "model", ""),
                "provider_name": getattr(row, "provider_name", ""),
                "input_tokens": getattr(row, "input_tokens", None),
                "output_tokens": getattr(row, "output_tokens", None),
                "duration_ms": getattr(row, "duration_ms", None),
                "has_prompt_snapshot": bool(getattr(row, "input_snapshot", None)),
            }
        )
    return {
        "run_id": getattr(run_row, "id", ""),
        "model": getattr(run_row, "model", "") or snap.get("model", ""),
        "provider_name": getattr(run_row, "provider_name", "") or snap.get("provider_name", ""),
        "provider_label": snap.get("provider_label", ""),
        "config_snapshot": {
            "article_type": snap.get("article_type", ""),
            "article_type_source": snap.get("article_type_source", ""),
            "narrative_type": snap.get("narrative_type", ""),
            "mode": snap.get("mode", ""),
            "target_words": snap.get("target_words"),
            "platform": snap.get("platform", ""),
            "effective_style": snap.get("effective_style", {}),
            "author_brand_snapshot": snap.get("author_brand_snapshot", {}),
            "use_style": snap.get("use_style"),
            "source_ids": snap.get("source_ids", []),
        },
        "request_params": request_params,
        "tokens": {
            "input": getattr(run_row, "total_input_tokens", 0),
            "output": getattr(run_row, "total_output_tokens", 0),
        },
        "duration_ms": getattr(run_row, "total_duration_ms", 0),
        "retry_count": getattr(run_row, "retry_count", 0),
        "prompt_versions": dict(getattr(run_row, "prompt_versions", None) or {}),
        "stages": stage_meta,
    }


def compare_runs(items: list[dict[str, Any]]) -> dict[str, Any]:
    """并排比较多个 run 的统一评测结果。

    items: [{"profile": build_model_profile(...), "evaluation": evaluate_article(...)}]
    返回每个维度的跨 run 分值表 + 相对差异（相对组内均值），以及元数据对照。
    """
    rows: list[dict[str, Any]] = []
    for item in items or []:
        profile = dict(item.get("profile") or {})
        evaluation = dict(item.get("evaluation") or {})
        rows.append(
            {
                "run_id": profile.get("run_id", ""),
                "model": profile.get("model", ""),
                "provider_name": profile.get("provider_name", ""),
                "overall_score": evaluation.get("overall_score"),
                "dimensions": {
                    k: (v or {}).get("score")
                    for k, v in (evaluation.get("dimensions") or {}).items()
                },
                "tokens": profile.get("tokens", {}),
                "duration_ms": profile.get("duration_ms"),
                "retry_count": profile.get("retry_count"),
                "model_self_score_used": evaluation.get("model_self_score_used", False),
            }
        )

    dimension_table: list[dict[str, Any]] = []
    for dim in UNIFIED_DIMENSIONS:
        key = dim["key"]
        values = [r["dimensions"].get(key) for r in rows]
        numeric = [float(v) for v in values if isinstance(v, (int, float))]
        mean = round(sum(numeric) / len(numeric), 1) if numeric else None
        dimension_table.append(
            {
                "key": key,
                "label": dim["label"],
                "source": dim["source"],
                "scores": {r["run_id"]: r["dimensions"].get(key) for r in rows},
                "group_mean": mean,
                "spread": round(max(numeric) - min(numeric), 1) if len(numeric) >= 2 else 0.0,
            }
        )

    # 一致性检查：不同 run 是否真的在同一任务标准下（类型/风格/素材一致）
    sameness = {"same_article_type": True, "same_effective_style": True, "same_sources": True}
    configs = [
        (r.get("profile") or {}).get("config_snapshot", {}) for r in (items or [])
    ]
    if len(configs) >= 2:
        sameness["same_article_type"] = len({str(c.get("article_type", "")) for c in configs}) <= 1
        sameness["same_effective_style"] = len(
            {str(c.get("effective_style", {})) for c in configs}
        ) <= 1
        sameness["same_sources"] = len({str(c.get("source_ids", [])) for c in configs}) <= 1

    return {
        "runs": rows,
        "dimensions": dimension_table,
        "sameness_check": sameness,
        "method_note": METHOD_NOTE,
        "model_self_score_used": False,
    }
