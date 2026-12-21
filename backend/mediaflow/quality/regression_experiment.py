"""固定回归实验：同一 OpenIDEA 素材（同一 commit / 相同输入）的版本记录与对比。

记录字段（用户要求全部覆盖）：
- Run ID、Prompt 版本（阶段级 template_key/version/prompt_hash）、模型、平台、文章类型、
  作者风格配置、上下文预算、文章长度、质量指标（确定性分项 + 最终审计 + 编辑质量）、
  人工评价；
- 固定素材指纹：来源 repo/commit/source 内容哈希组成 fixture_signature，
  对比时若指纹不同明确标记不可直接比较（不是同一份输入素材）。

历史结果以 JSONL 追加保存在数据目录 ``regression/openidea_history.jsonl``，
支持按 fixture 查询、人工评价更新、任选两条记录对比（默认最近两条）以及回答验收问题：
文章为什么写成这样 / 哪个阶段造成问题 / 实际用了哪个 Prompt / 哪些素材没进入模型 /
哪些质量问题被发现但未修复 / 当前版本相比上一版是否真正改善。
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# 默认固定回归素材标识；repo_url / commit_sha 由运行时来源元数据解析并写入记录，
# 也可在调用时通过 fixture 覆盖（要求所有回归记录使用同一 commit）。
OPENIDEA_FIXTURE: dict[str, Any] = {
    "fixture_id": "openidea",
    "name": "OpenIDEA",
    "description": "固定回归素材：OpenIDEA 同一 commit 与相同输入素材",
    "repo_url": "",
    "commit_sha": "",
    "source_urls": [],
    "material_sha256": "",
    "requirements": {"same_commit": True, "same_sources": True},
}

def _metric(
    key: str, label: str, path: str, higher_is_better: bool | None
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "path": path,
        "higher_is_better": higher_is_better,
    }


_COMPARISON_METRICS: list[dict[str, Any]] = [
    _metric("overall_score", "统一评测总分", "quality_metrics.overall_score", True),
    _metric("factual_accuracy", "事实准确性", "quality_metrics.dimensions.factual_accuracy", True),
    _metric("structure", "文章结构合理性", "quality_metrics.dimensions.structure", True),
    _metric("reader_value", "读者价值", "quality_metrics.dimensions.reader_value", True),
    _metric("author_style", "作者风格一致性", "quality_metrics.dimensions.author_style", True),
    _metric(
        "markdown_correctness",
        "Markdown 正确性",
        "quality_metrics.dimensions.markdown_correctness",
        True,
    ),
    _metric(
        "reference_correctness",
        "参考来源正确性",
        "quality_metrics.dimensions.reference_correctness",
        True,
    ),
    _metric(
        "audit_critical", "最终审计严重问题数", "quality_metrics.final_audit.counts.critical", False
    ),
    _metric("audit_major", "最终审计重要问题数", "quality_metrics.final_audit.counts.major", False),
    _metric(
        "open_quality_issues",
        "分项报告未修复问题数",
        "quality_metrics.quality_sections.open_issue_count",
        False,
    ),
    _metric("markdown_errors", "Markdown 错误数", "quality_metrics.markdown.errors", False),
    _metric("reference_blockers", "参考来源阻断数", "quality_metrics.reference.blockers", False),
    _metric("factual_conflicts", "事实冲突数", "quality_metrics.claims.conflicts_count", False),
    _metric(
        "unsupported_claims",
        "无来源数字断言数",
        "quality_metrics.metrics.unsupported_claims",
        False,
    ),
    _metric(
        "platform_reading_score",
        "公众号阅读体验分",
        "quality_metrics.editorial.platform_reading_score",
        True,
    ),
    _metric(
        "platform_reading_issues",
        "公众号阅读体验问题数",
        "quality_metrics.editorial.platform_reading_issues",
        False,
    ),
    _metric(
        "information_increment",
        "信息增量分",
        "quality_metrics.editorial.information_increment_score",
        True,
    ),
    _metric(
        "chapter_repetition",
        "章节重复度",
        "quality_metrics.editorial.chapter_repetition_degree",
        False,
    ),
    _metric(
        "template_expressions",
        "模板化表达分",
        "quality_metrics.editorial.ai_template_expressions_score",
        True,
    ),
    _metric(
        "image_issues",
        "图片问题数",
        "quality_metrics.section_metrics.image_usage.findings",
        False,
    ),
    _metric("word_count", "正文字数", "article_length.word_count", None),
]


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dig(obj: Any, path: str) -> Any:
    current = obj
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _source_material_hash(source: dict[str, Any]) -> str:
    text = str(
        source.get("markdown_content")
        or source.get("content")
        or source.get("source_excerpt")
        or ""
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _extract_source_info(sources: list[dict[str, Any]] | None) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for source in sources or []:
        if not isinstance(source, dict):
            continue
        metadata = source.get("metadata") or source.get("metadata_json") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        analysis = (
            source.get("analysis")
            if isinstance(source.get("analysis"), dict)
            else metadata.get("analysis")
            if isinstance(metadata.get("analysis"), dict)
            else {}
        )
        repo_url = str(
            analysis.get("repo_url")
            or metadata.get("repo_url")
            or source.get("repo_url")
            or source.get("url")
            or ""
        ).strip()
        commit_sha = str(
            analysis.get("commit_sha") or metadata.get("commit_sha") or ""
        ).strip()
        items.append({
            "source_id": str(source.get("id") or ""),
            "url": str(source.get("url") or ""),
            "source_type": str(source.get("source_type") or ""),
            "repo_url": repo_url,
            "commit_sha": commit_sha,
            "material_hash": _source_material_hash(source),
        })
    items.sort(key=lambda item: (item["url"], item["source_id"]))
    signature_payload = json.dumps(
        [
            {
                "url": item["url"],
                "commit_sha": item["commit_sha"],
                "material_hash": item["material_hash"],
            }
            for item in items
        ],
        ensure_ascii=False,
        sort_keys=True,
    )
    signature = hashlib.sha256(signature_payload.encode("utf-8")).hexdigest() if items else ""
    commit_sha = next((item["commit_sha"] for item in items if item["commit_sha"]), "")
    repo_url = next((item["repo_url"] for item in items if item["repo_url"]), "")
    return {
        "sources": items,
        "source_ids": [item["source_id"] for item in items if item["source_id"]],
        "repo_url": repo_url,
        "commit_sha": commit_sha,
        "source_signature": signature,
        "material_sha256": signature,
    }


def _resolve_fixture(
    fixture: dict[str, Any] | None,
    sources: list[dict[str, Any]] | None,
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    base = dict(OPENIDEA_FIXTURE)
    if isinstance(fixture, dict):
        base.update({k: v for k, v in fixture.items() if v is not None})
    source_info = _extract_source_info(sources)
    source_ids = list(source_info["source_ids"])
    for sid in snapshot.get("source_ids") or []:
        if sid and str(sid) not in source_ids:
            source_ids.append(str(sid))
    fixture_record = {
        "fixture_id": str(base.get("fixture_id") or "openidea"),
        "name": str(base.get("name") or "OpenIDEA"),
        "description": str(base.get("description") or ""),
        "repo_url": str(base.get("repo_url") or source_info["repo_url"] or ""),
        "commit_sha": str(base.get("commit_sha") or source_info["commit_sha"] or ""),
        "source_ids": source_ids,
        "source_urls": list(base.get("source_urls") or []) or [
            item["url"] for item in source_info["sources"] if item["url"]
        ],
        "source_signature": str(
            base.get("source_signature") or source_info["source_signature"] or ""
        ),
        "material_sha256": str(
            base.get("material_sha256") or source_info["material_sha256"] or ""
        ),
        "source_commits": {
            item["url"] or item["source_id"]: item["commit_sha"]
            for item in source_info["sources"]
            if item["commit_sha"]
        },
        "requirements": dict(base.get("requirements") or {}),
    }
    if fixture_record["commit_sha"] and source_info["commit_sha"]:
        fixture_record["commit_verified"] = (
            fixture_record["commit_sha"] == source_info["commit_sha"]
        )
    return fixture_record


def fixture_signature(record: dict[str, Any]) -> str:
    fixture = record.get("fixture") or {}
    payload = {
        "fixture_id": fixture.get("fixture_id"),
        "repo_url": fixture.get("repo_url"),
        "commit_sha": fixture.get("commit_sha"),
        "source_signature": fixture.get("source_signature"),
        "material_sha256": fixture.get("material_sha256"),
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _summarize_quality_sections(sections: list[dict[str, Any]] | None) -> dict[str, Any]:
    items = [item for item in (sections or []) if isinstance(item, dict)]
    open_issues: list[dict[str, Any]] = []
    fixed_issues: list[dict[str, Any]] = []
    for section in items:
        for issue in section.get("issues") or []:
            if not isinstance(issue, dict):
                continue
            brief = {
                "section": section.get("key"),
                "code": issue.get("code"),
                "message": issue.get("message"),
                "severity": issue.get("severity"),
                "location": issue.get("location_label") or issue.get("location"),
                "line": issue.get("line"),
                "excerpt": issue.get("excerpt"),
                "status": issue.get("status") or "open",
            }
            if brief["status"] == "open":
                open_issues.append(brief)
            elif brief["status"] == "fixed":
                fixed_issues.append(brief)
    return {
        "total": len(items),
        "ok_count": sum(1 for item in items if item.get("ok")),
        "failed_keys": [item.get("key") for item in items if not item.get("ok")],
        "open_issue_count": len(open_issues),
        "fixed_issue_count": len(fixed_issues),
        "open_issues": open_issues[:80],
        "fixed_issues": fixed_issues[:40],
        "sections": [
            {
                "key": item.get("key"),
                "label": item.get("label"),
                "ok": item.get("ok"),
                "issue_count": item.get("issue_count"),
                "severity_counts": item.get("severity_counts"),
                "summary": item.get("summary"),
            }
            for item in items
        ],
    }


def _normalize_manual_evaluation(value: dict[str, Any] | None) -> dict[str, Any]:
    provided = dict(value or {})
    result = {
        "overall": provided.get("overall"),
        "dimensions": dict(provided.get("dimensions") or {}),
        "notes": str(provided.get("notes") or ""),
        "reviewer": str(provided.get("reviewer") or ""),
        "evaluated_at": provided.get("evaluated_at") or (
            _now_iso() if provided else None
        ),
    }
    for key in ("factual_accuracy", "reading_experience", "author_style", "structure"):
        if key in provided and key not in result["dimensions"]:
            result["dimensions"][key] = provided[key]
    for key, val in provided.items():
        if key not in result and key != "dimensions":
            result[key] = val
    return result


def build_regression_record(
    *,
    run_id: str,
    profile: dict[str, Any] | None = None,
    evaluation: dict[str, Any] | None = None,
    final_validation: dict[str, Any] | None = None,
    config_snapshot: dict[str, Any] | None = None,
    stage_prompts: list[dict[str, Any]] | None = None,
    sources: list[dict[str, Any]] | None = None,
    fixture: dict[str, Any] | None = None,
    manual_evaluation: dict[str, Any] | None = None,
    notes: str = "",
    recorded_at: str | None = None,
) -> dict[str, Any]:
    """构建一条完整回归记录（纯函数，便于离线测试与重复生成）。"""
    profile = dict(profile or {})
    evaluation = dict(evaluation or {})
    final_validation = dict(final_validation or {})
    snapshot = dict(config_snapshot or profile.get("config_snapshot") or {})
    fixture_record = _resolve_fixture(fixture, sources, snapshot)
    metrics = dict(evaluation.get("metrics") or {})
    dimensions = {
        key: (value or {}).get("score")
        for key, value in (evaluation.get("dimensions") or {}).items()
        if isinstance(value, dict)
    }
    final_audit = final_validation.get("final_audit") or {}
    quality_sections = _summarize_quality_sections(final_validation.get("quality_sections"))
    editorial = final_validation.get("editorial_quality") or {}
    platform_review = editorial.get("platform_reading_experience") or {}
    claim_coverage = final_validation.get("claim_coverage") or {}
    markdown_report = final_validation.get("markdown_validation") or {}
    reference_quality = final_validation.get("reference_quality") or {}
    quality_regression = final_validation.get("quality_regression") or {}

    prompt_versions: dict[str, Any] = {}
    for stage, value in (profile.get("prompt_versions") or {}).items():
        prompt_versions[str(stage)] = value
    for item in stage_prompts or []:
        if not isinstance(item, dict):
            continue
        stage = str(item.get("stage_key") or item.get("stage") or "")
        if not stage:
            continue
        entry = prompt_versions.get(stage)
        if not isinstance(entry, dict):
            entry = {}
        for key in ("template_key", "template_version", "prompt_hash", "model", "attempt"):
            if item.get(key) not in (None, ""):
                entry[key] = item.get(key)
        prompt_versions[stage] = entry
    prompt_provenance = quality_regression.get("prompt_provenance") or {}
    if prompt_provenance:
        prompt_versions["provenance"] = prompt_provenance

    context_report = [
        entry for entry in (final_validation.get("context_report") or []) if isinstance(entry, dict)
    ]
    truncations = [
        entry
        for entry in context_report
        if entry.get("truncated")
        or entry.get("budget_exceeded")
        or entry.get("dropped")
        or entry.get("skipped")
        or entry.get("reason")
    ]
    budgets = dict(snapshot.get("budgets") or {})
    context_budget = {
        "budgets": budgets,
        "context_report_count": len(context_report),
        "truncation_count": len(truncations),
        "truncations": truncations[:80],
        "context_report": context_report[:120],
        "material_source": final_validation.get("material_source") or {},
    }

    word_count = (
        metrics.get("word_count")
        or final_validation.get("word_count")
        or 0
    )
    article_length = {
        "word_count": int(word_count or 0),
        "char_count": int(metrics.get("char_count") or word_count or 0),
        "paragraph_count": int(metrics.get("paragraph_count") or 0),
        "section_count": int(metrics.get("section_count") or 0),
        "target_words": int(snapshot.get("target_words") or metrics.get("target_words") or 0),
        "title": str(final_validation.get("title") or snapshot.get("title") or ""),
    }

    section_metrics = {
        str(item.get("key")): dict(item.get("metrics") or {})
        for item in (final_validation.get("quality_sections") or [])
        if isinstance(item, dict)
    }
    quality_metrics = {
        "overall_score": evaluation.get("overall_score"),
        "grade": evaluation.get("grade"),
        "dimensions": dimensions,
        "metrics": metrics,
        "final_audit": {
            "ok": final_audit.get("ok"),
            "summary": final_audit.get("summary"),
            "counts": final_audit.get("counts") or {},
            "checks": final_audit.get("checks") or {},
            "issues": (final_audit.get("issues") or [])[:60],
        },
        "quality_sections": quality_sections,
        "section_metrics": section_metrics,
        "editorial": {
            "overall_score": editorial.get("overall_score"),
            "issue_counts": editorial.get("issue_counts") or {},
            "chapter_repetition_degree": editorial.get("chapter_repetition_degree"),
            "information_increment_score": editorial.get("information_increment_score"),
            "ai_template_expressions_score": editorial.get("ai_template_expressions_score"),
            "platform_reading_score": platform_review.get("score"),
            "platform_reading_ok": platform_review.get("ok"),
            "platform_reading_issues": len(platform_review.get("issues") or []),
        },
        "claims": {
            "claims_total": claim_coverage.get("claims_total"),
            "evidence_coverage_ratio": claim_coverage.get("evidence_coverage_ratio"),
            "unverified_claims_count": claim_coverage.get("unverified_claims_count"),
            "conflicts_count": claim_coverage.get("conflicts_count"),
        },
        "markdown": {
            "errors": len(markdown_report.get("errors") or []),
            "warnings": len(markdown_report.get("warnings") or []),
            "normalized": bool((markdown_report.get("normalization") or {}).get("changed")),
        },
        "reference": {
            "blockers": int(reference_quality.get("blockers") or 0),
            "warnings": int(reference_quality.get("warnings") or 0),
            "checked": int(reference_quality.get("checked") or 0),
        },
    }

    open_issues: list[dict[str, Any]] = []
    for issue in final_audit.get("issues") or []:
        if isinstance(issue, dict) and str(issue.get("status") or "open") == "open":
            open_issues.append({
                "source": "final_audit",
                "code": issue.get("code"),
                "severity": issue.get("severity"),
                "message": issue.get("message"),
                "location": issue.get("location"),
                "line": issue.get("line"),
                "status": "open",
            })
    for issue in quality_sections.get("open_issues") or []:
        open_issues.append({"source": "quality_section", **issue})
    for issue in quality_regression.get("open_issues") or []:
        if isinstance(issue, dict):
            open_issues.append({
                "source": "quality_regression",
                "code": issue.get("code"),
                "severity": issue.get("severity"),
                "message": issue.get("message"),
                "first_seen_stage": issue.get("first_seen_stage"),
                "reintroduced_stages": issue.get("reintroduced_stages") or [],
                "status": issue.get("status"),
            })
    for item in editorial.get("required_revisions") or []:
        if isinstance(item, dict) and item.get("message"):
            open_issues.append({
                "source": "editorial_required_revision",
                "code": item.get("issue_type") or item.get("dimension"),
                "severity": item.get("severity"),
                "message": item.get("message"),
                "location": item.get("location") or (
                    f"第 {item.get('line_start')} 行" if item.get("line_start") else "全文"
                ),
                "line": item.get("line_start"),
                "status": "open",
            })

    author_style = {
        "effective_style": dict(snapshot.get("effective_style") or {}),
        "author_brand_snapshot": dict(snapshot.get("author_brand_snapshot") or {}),
        "use_style": snapshot.get("use_style"),
        "style_rules": str(snapshot.get("style_rules") or ""),
        "style_context": str(snapshot.get("style_context") or ""),
    }

    traceability = {
        "why": {
            "article_type": snapshot.get("article_type") or "",
            "article_type_source": snapshot.get("article_type_source") or "",
            "platform": snapshot.get("platform") or "",
            "narrative_type": snapshot.get("narrative_type") or "",
            "instruction": snapshot.get("instruction") or "",
            "target_words": snapshot.get("target_words"),
            "title": article_length["title"],
            "model": profile.get("model") or snapshot.get("model") or "",
            "editorial_brief": final_validation.get("editorial_brief") or {},
            "article_type_plan": final_validation.get("article_type_plan") or {},
            "narrative_plan": final_validation.get("narrative_plan") or {},
            "style": final_validation.get("style") or {},
        },
        "quality_regression": {
            "summary": quality_regression.get("summary") or "",
            "stages": quality_regression.get("stages") or [],
            "open_issues": quality_regression.get("open_issues") or [],
            "blocked_reverted_issues": quality_regression.get("blocked_reverted_issues") or [],
            "prompt_provenance": prompt_provenance,
        },
        "semantic_protection": final_validation.get("semantic_protection") or {},
        "open_issues": open_issues,
    }

    record = {
        "record_id": uuid.uuid4().hex,
        "recorded_at": recorded_at or _now_iso(),
        "run_id": str(run_id or ""),
        "fixture": fixture_record,
        "fixture_signature": "",
        "prompt_versions": prompt_versions,
        "model": {
            "name": profile.get("model") or snapshot.get("model") or "",
            "provider_name": profile.get("provider_name") or snapshot.get("provider_name") or "",
            "provider_label": profile.get("provider_label") or snapshot.get("provider_label") or "",
            "tokens": profile.get("tokens") or {},
            "duration_ms": profile.get("duration_ms"),
            "retry_count": profile.get("retry_count"),
        },
        "platform": str(snapshot.get("platform") or ""),
        "article_type": str(snapshot.get("article_type") or ""),
        "author_style": author_style,
        "context_budget": context_budget,
        "article_length": article_length,
        "quality_metrics": quality_metrics,
        "manual_evaluation": _normalize_manual_evaluation(manual_evaluation),
        "notes": str(notes or ""),
        "traceability": traceability,
    }
    record["fixture_signature"] = fixture_signature(record)
    return record


def _finalize_record(record: dict[str, Any]) -> dict[str, Any]:
    record = dict(record)
    record["fixture_signature"] = fixture_signature(record)
    return record


def build_regression_record_final(**kwargs: Any) -> dict[str, Any]:
    """构建回归记录并写入 fixture_signature（对外推荐入口）。"""
    return _finalize_record(build_regression_record(**kwargs))


# ---------------------------------------------------------------------------
# 版本对比
# ---------------------------------------------------------------------------


def compare_regression_records(
    before: dict[str, Any], after: dict[str, Any]
) -> dict[str, Any]:
    """对比两条回归记录：确定性指标方向 + 配置/Prompt 变化 + 是否可比较。"""
    before_sig = before.get("fixture_signature") or fixture_signature(before)
    after_sig = after.get("fixture_signature") or fixture_signature(after)
    fixture_same = before_sig == after_sig
    comparable_reasons: list[str] = []
    if not fixture_same:
        comparable_reasons.append("固定素材指纹不同（commit/来源素材已变化），不是同一份输入")
    if str(before.get("platform") or "") != str(after.get("platform") or ""):
        comparable_reasons.append("发布平台不同")
    if str(before.get("article_type") or "") != str(after.get("article_type") or ""):
        comparable_reasons.append("文章类型不同")

    metrics: list[dict[str, Any]] = []
    improved = 0
    regressed = 0
    unchanged = 0
    for spec in _COMPARISON_METRICS:
        before_value = _dig(before, spec["path"])
        after_value = _dig(after, spec["path"])
        direction = "not_available"
        delta: float | None = None
        if isinstance(before_value, (int, float)) and isinstance(after_value, (int, float)):
            delta = round(float(after_value) - float(before_value), 2)
            if spec["higher_is_better"] is None:
                direction = "changed" if delta else "unchanged"
            elif delta == 0:
                direction = "unchanged"
                unchanged += 1
            elif (delta > 0) == bool(spec["higher_is_better"]):
                direction = "improved"
                improved += 1
            else:
                direction = "regressed"
                regressed += 1
        elif before_value != after_value:
            direction = "changed"
        elif before_value is not None or after_value is not None:
            direction = "unchanged"
        metrics.append({
            "key": spec["key"],
            "label": spec["label"],
            "before": before_value,
            "after": after_value,
            "delta": delta,
            "higher_is_better": spec["higher_is_better"],
            "direction": direction,
        })

    def _config_changes() -> list[dict[str, Any]]:
        fields = [
            ("model", lambda r: _dig(r, "model.name")),
            ("provider", lambda r: _dig(r, "model.provider_name")),
            ("platform", lambda r: r.get("platform")),
            ("article_type", lambda r: r.get("article_type")),
            ("prompt_versions", lambda r: r.get("prompt_versions")),
            ("author_style", lambda r: r.get("author_style")),
            ("context_budgets", lambda r: _dig(r, "context_budget.budgets")),
            ("fixture_signature", lambda r: r.get("fixture_signature") or fixture_signature(r)),
        ]
        changes: list[dict[str, Any]] = []
        for name, getter in fields:
            left = getter(before)
            right = getter(after)
            if left != right:
                changes.append({
                    "field": name,
                    "before": left,
                    "after": right,
                    "changed": True,
                })
        return changes

    config_changes = _config_changes()
    comparable = not comparable_reasons
    if regressed and not improved:
        verdict = "regressed"
    elif improved and not regressed:
        verdict = "improved"
    elif improved and regressed:
        verdict = "mixed"
    else:
        verdict = "unchanged"
    return {
        "before_record_id": before.get("record_id"),
        "after_record_id": after.get("record_id"),
        "before_run_id": before.get("run_id"),
        "after_run_id": after.get("run_id"),
        "comparable": comparable,
        "comparable_reasons": comparable_reasons,
        "fixture_same": fixture_same,
        "config_changes": config_changes,
        "metrics": metrics,
        "counts": {"improved": improved, "regressed": regressed, "unchanged": unchanged},
        "verdict": verdict if comparable else "not_comparable",
        "summary": (
            f"改善 {improved} 项，退步 {regressed} 项，持平 {unchanged} 项"
            + ("" if comparable else f"；不可直接比较：{'；'.join(comparable_reasons)}")
        ),
        "method_note": "对比基于确定性指标与配置/Prompt 差异，不采用模型主观评分。",
    }


def answer_acceptance_questions(
    record: dict[str, Any], previous: dict[str, Any] | None = None
) -> dict[str, Any]:
    """回答验收要求的 6 个问题（返回可读结论 + 原始定位数据）。"""
    trace = record.get("traceability") or {}
    why = trace.get("why") or {}
    regression = trace.get("quality_regression") or {}
    context_budget = record.get("context_budget") or {}
    open_issues = trace.get("open_issues") or []
    truncations = context_budget.get("truncations") or []
    comparison = (
        compare_regression_records(previous, record) if previous is not None else None
    )
    return {
        "why_written_this_way": {
            "answer": (
                f"文章类型={record.get('article_type') or why.get('article_type') or '未指定'}，"
                f"平台={record.get('platform') or why.get('platform') or 'generic'}，"
                f"叙事={why.get('narrative_type') or '未指定'}，模型={_dig(record, 'model.name') or '未记录'}，"
                f"作者风格字段={len((record.get('author_style') or {}).get('effective_style') or {})} 项"
            ),
            "details": {
                "article_type": record.get("article_type"),
                "platform": record.get("platform"),
                "narrative_type": why.get("narrative_type"),
                "instruction": why.get("instruction"),
                "target_words": why.get("target_words"),
                "author_style": record.get("author_style"),
                "editorial_brief": why.get("editorial_brief"),
                "article_type_plan": why.get("article_type_plan"),
                "narrative_plan": why.get("narrative_plan"),
            },
        },
        "problem_stage": {
            "answer": (
                f"阶段级质量回归：{regression.get('summary') or '无阶段级回归记录'}"
                + (
                    f"；未关闭问题首次出现于 {regression.get('open_issues')[0].get('first_seen_stage')}"
                    if regression.get("open_issues") else ""
                )
            ),
            "details": {
                "summary": regression.get("summary") or "",
                "open_issues": regression.get("open_issues") or [],
                "stages": regression.get("stages") or [],
                "semantic_protection": trace.get("semantic_protection") or {},
            },
        },
        "prompts_used": {
            "answer": f"共记录 {len(record.get('prompt_versions') or {})} 个阶段 Prompt 版本",
            "details": record.get("prompt_versions") or {},
        },
        "materials_not_entered_model": {
            "answer": (
                f"上下文记录 {context_budget.get('context_report_count', 0)} 条，"
                f"截断/跳过/未进入 {len(truncations)} 条"
            ),
            "details": {
                "truncations": truncations,
                "context_report": context_budget.get("context_report") or [],
                "material_source": context_budget.get("material_source") or {},
            },
        },
        "unfixed_quality_issues": {
            "answer": f"发现但未修复/未关闭问题 {len(open_issues)} 条",
            "details": open_issues,
        },
        "improved_vs_previous": {
            "answer": (
                comparison["summary"] if comparison
                else "无上一版回归记录，无法比较"
            ),
            "details": comparison,
        },
    }


# ---------------------------------------------------------------------------
# 历史存储
# ---------------------------------------------------------------------------


def default_history_path() -> Path:
    from mediaflow.config import Settings

    return Settings().data_home / "regression" / "openidea_history.jsonl"


class RegressionHistoryStore:
    """JSONL 追加式回归历史存储（本地优先，支持人工评价更新与版本对比）。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else default_history_path()

    def append(self, record: dict[str, Any]) -> dict[str, Any]:
        item = _finalize_record(record) if not record.get("fixture_signature") else dict(record)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
        return item

    def list_records(self, fixture_id: str | None = None) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        records: list[dict[str, Any]] = []
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict):
                    continue
                if fixture_id and str((record.get("fixture") or {}).get("fixture_id") or "") != fixture_id:
                    continue
                records.append(record)
        records.sort(key=lambda item: str(item.get("recorded_at") or ""))
        return records

    def get(self, record_id: str) -> dict[str, Any] | None:
        for record in self.list_records():
            if str(record.get("record_id") or "") == str(record_id):
                return record
        return None

    def _rewrite(self, records: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        with temp.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        os.replace(temp, self.path)

    def update_manual_evaluation(
        self, record_id: str, manual_evaluation: dict[str, Any]
    ) -> dict[str, Any]:
        records = self.list_records()
        updated: dict[str, Any] | None = None
        for index, record in enumerate(records):
            if str(record.get("record_id") or "") == str(record_id):
                record = dict(record)
                merged = dict(record.get("manual_evaluation") or {})
                merged.update(_normalize_manual_evaluation(manual_evaluation))
                record["manual_evaluation"] = merged
                records[index] = record
                updated = record
                break
        if updated is None:
            raise KeyError(f"回归记录不存在: {record_id}")
        self._rewrite(records)
        return updated

    def compare(
        self,
        *,
        before_id: str | None = None,
        after_id: str | None = None,
        fixture_id: str | None = "openidea",
    ) -> dict[str, Any]:
        if before_id and after_id:
            before = self.get(before_id)
            after = self.get(after_id)
            if before is None or after is None:
                raise KeyError("指定的回归记录不存在")
            return compare_regression_records(before, after)
        records = self.list_records(fixture_id=fixture_id)
        if len(records) < 2:
            raise ValueError("至少需要两条回归记录才能比较")
        return compare_regression_records(records[-2], records[-1])

    def latest(self, fixture_id: str | None = "openidea") -> dict[str, Any] | None:
        records = self.list_records(fixture_id=fixture_id)
        return records[-1] if records else None
