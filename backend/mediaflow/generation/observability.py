"""Run 可观测性：阶段 Trace、证据反向追踪与问题定位诊断。

全部为确定性聚合，不调用模型；数据来自 generation_stage_runs / job.artifacts。
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from mediaflow.evidence.models import EvidenceType, VerificationStatus

SOURCE_EVIDENCE_TYPES = {
    EvidenceType.SOURCE_IMPLEMENTATION.value,
    EvidenceType.TEST_EVIDENCE.value,
    EvidenceType.BENCHMARK_EVIDENCE.value,
}
_OFFICIAL_TYPE = EvidenceType.OFFICIAL_CLAIM.value
_USER_PROVIDED = VerificationStatus.USER_PROVIDED.value
_SOURCE_VERIFIED_STATUSES = {VerificationStatus.VERIFIED.value, VerificationStatus.PARTIAL.value}

_FACTORIAL_STAGE = "factual_validation"
_EDITORIAL_STAGE = "final_quality_gate"
_STRUCTURAL_STAGE = "structural_validation"


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:  # noqa: BLE001
        return str(value)


def _row_attempt(row: Any) -> dict[str, Any]:
    trace = row.trace if isinstance(row.trace, dict) else {}
    calls = trace.get("calls") if isinstance(trace.get("calls"), list) else []
    return {
        "id": row.id,
        "stage_key": row.stage_key,
        "attempt": int(row.attempt or 0),
        "status": row.status,
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "duration_ms": row.duration_ms,
        "model": row.model or "",
        "provider_name": row.provider_name or "",
        "prompt_key": row.prompt_key or "",
        "prompt_version": row.prompt_version or "",
        "prompt_hash": row.prompt_hash or "",
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "error_code": row.error_code or "",
        "error_message": row.error_message,
        "input_snapshot": row.input_snapshot,
        "output": row.output,
        "calls": calls,
        "trace": trace,
    }


def build_stage_trace(rows: list[Any], *, stage_catalog_items: list[dict[str, Any]]) -> dict[str, Any]:
    """把 stage_runs 按 13 阶段顺序聚合成完整执行时间线（含每次重试）。"""
    by_stage: dict[str, list[Any]] = {}
    for row in rows:
        by_stage.setdefault(row.stage_key, []).append(row)

    timeline: list[dict[str, Any]] = []
    all_calls: list[dict[str, Any]] = []
    for item in stage_catalog_items:
        key = str(item.get("key") or "")
        stage_rows = sorted(by_stage.get(key, []), key=lambda r: int(r.attempt or 0))
        attempts = [_row_attempt(row) for row in stage_rows]
        for attempt in attempts:
            for idx, call in enumerate(attempt["calls"]):
                if isinstance(call, dict):
                    all_calls.append(
                        {
                            "stage_key": key,
                            "attempt": attempt["attempt"],
                            "call_index": idx,
                            **call,
                        }
                    )
        latest = attempts[-1] if attempts else None
        total_input = sum(int(a["input_tokens"] or 0) for a in attempts)
        total_output = sum(int(a["output_tokens"] or 0) for a in attempts)
        timeline.append(
            {
                "stage_key": key,
                "label": item.get("label") or key,
                "reads": item.get("reads") or [],
                "writes": item.get("writes") or "",
                "output_schema": item.get("output_schema") or "",
                "status": latest["status"] if latest else "PENDING",
                "attempt": latest["attempt"] if latest else 0,
                "attempt_count": len(attempts),
                "retry_count": max(0, len(attempts) - 1),
                "started_at": attempts[0]["started_at"] if attempts else None,
                "finished_at": latest["finished_at"] if latest else None,
                "duration_ms": latest["duration_ms"] if latest else None,
                "model": latest["model"] if latest else "",
                "provider_name": latest["provider_name"] if latest else "",
                "prompt_key": latest["prompt_key"] if latest else "",
                "prompt_version": latest["prompt_version"] if latest else "",
                "prompt_hash": latest["prompt_hash"] if latest else "",
                "input_tokens": total_input,
                "output_tokens": total_output,
                "error_code": latest["error_code"] if latest else "",
                "error_message": latest["error_message"] if latest else None,
                "input_snapshot": latest["input_snapshot"] if latest else None,
                "output": latest["output"] if latest else None,
                "calls": latest["calls"] if latest else [],
                "attempts": attempts,
            }
        )

    counts: dict[str, int] = {}
    for stage in timeline:
        counts[stage["status"]] = counts.get(stage["status"], 0) + 1
    retry_count = sum(stage["retry_count"] for stage in timeline)
    failed = next((s for s in timeline if s["status"] == "FAILED"), None)
    return {
        "timeline": timeline,
        "calls": all_calls,
        "summary": {
            "stage_count": len(timeline),
            "status_counts": counts,
            "retry_count": retry_count,
            "call_count": len(all_calls),
            "input_tokens": sum(int(c.get("input_tokens") or 0) for c in all_calls),
            "output_tokens": sum(int(c.get("output_tokens") or 0) for c in all_calls),
            "first_failed_stage": failed["stage_key"] if failed else "",
            "first_error_code": failed["error_code"] if failed else "",
        },
    }


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    for item in items:
        value = str(item or "").strip()
        if value and value not in out:
            out.append(value)
    return out


def _evidence_id_lists(stage: str, artifacts: dict[str, Any]) -> list[str]:
    """收集某一阶段产物中实际引用的 evidence id。"""
    if stage == "evidence_extraction":
        store = _as_dict(artifacts.get(stage))
        return _dedupe(
            [
                str(_as_dict(item).get("evidence_id") or "")
                for item in _as_list(store.get("items"))
            ]
        )
    if stage == "research_analysis":
        report = _as_dict(artifacts.get(stage))
        ids: list[str] = []
        for area in _as_list(report.get("areas")):
            ids.extend(str(x) for x in _as_list(_as_dict(area).get("evidence_ids")))
        for finding in _as_list(report.get("findings")):
            ids.extend(str(x) for x in _as_list(_as_dict(finding).get("evidence_ids")))
        for module in _as_list(report.get("modules")):
            ids.extend(str(x) for x in _as_list(_as_dict(module).get("evidence_ids")))
        for claim in _as_list(report.get("readme_claims")):
            c = _as_dict(claim)
            if c.get("official_evidence_id"):
                ids.append(str(c.get("official_evidence_id")))
            ids.extend(str(x) for x in _as_list(c.get("supporting_evidence_ids")))
        return _dedupe(ids)
    if stage == "angle_planning":
        return _dedupe(
            [str(x) for x in _as_list(_as_dict(artifacts.get(stage)).get("key_evidence_ids"))]
        )
    if stage == "editorial_brief":
        brief = _as_dict(artifacts.get(stage))
        ids = []
        for point in _as_list(brief.get("key_points")):
            ids.extend(str(x) for x in _as_list(_as_dict(point).get("evidence_ids")))
        for mapping in _as_list(brief.get("evidence_mapping")):
            ids.extend(str(x) for x in _as_list(_as_dict(mapping).get("evidence_ids")))
        return _dedupe(ids)
    if stage == "outline_generation":
        outline = _as_dict(artifacts.get(stage))
        ids = []
        for section in _as_list(outline.get("sections")):
            ids.extend(str(x) for x in _as_list(_as_dict(section).get("evidence_ids")))
        return _dedupe(ids)
    if stage == "article_drafting":
        draft = _as_dict(artifacts.get(stage))
        ids = []
        for section in _as_list(draft.get("sections")):
            ids.extend(str(x) for x in _as_list(_as_dict(section).get("evidence_ids")))
        for entry in _as_list(draft.get("fact_ledger")):
            ids.extend(str(x) for x in _as_list(_as_dict(entry).get("evidence_ids")))
        return _dedupe(ids)
    if stage == "editorial_revision":
        revision = _as_dict(artifacts.get(stage))
        ids = []
        for entry in _as_list(revision.get("fact_ledger")):
            ids.extend(str(x) for x in _as_list(_as_dict(entry).get("evidence_ids")))
        return _dedupe(ids)
    if stage == "factual_validation":
        report = _as_dict(artifacts.get(stage))
        ids = []
        for claim in _as_list(report.get("claims")):
            ids.extend(str(x) for x in _as_list(_as_dict(claim).get("evidence_ids")))
        return _dedupe(ids)
    if stage == "final_quality_gate":
        report = _as_dict(artifacts.get(stage))
        factual = _as_dict(report.get("factual"))
        ids = []
        for claim in _as_list(factual.get("claims")):
            ids.extend(str(x) for x in _as_list(_as_dict(claim).get("evidence_ids")))
        return _dedupe(ids)
    if stage == "final_article":
        article = _as_dict(artifacts.get("final_article"))
        return _dedupe(str(x) for x in _as_list(article.get("evidence_used")))
    return []


def _article_content(artifacts: dict[str, Any]) -> str:
    final_article = _as_dict(artifacts.get("final_article"))
    if final_article.get("content"):
        return str(final_article.get("content"))
    revision = _as_dict(artifacts.get("editorial_revision"))
    if revision.get("content"):
        return str(revision.get("content"))
    draft = _as_dict(artifacts.get("article_drafting"))
    return str(draft.get("content") or "")


def _paragraphs(content: str) -> list[str]:
    text = (content or "").strip()
    if not text:
        return []
    blocks = [b.strip() for b in re.split(r"\n\s*\n+", text) if b.strip()]
    return blocks


def _excerpt_for_claim(
    claim: str, numbers: list[str], content: str, paragraphs: list[str]
) -> str:
    claim = (claim or "").strip()
    if claim and claim in content:
        for block in paragraphs:
            if claim in block:
                return block[:500]
        return claim[:500]
    if not paragraphs:
        return ""
    best = ""
    best_score = 0.0
    for block in paragraphs:
        score = SequenceMatcher(None, claim, block).ratio() if claim else 0.0
        if numbers:
            hits = sum(1 for num in numbers if num and num in block)
            score += hits * 0.5
        if score > best_score:
            best_score = score
            best = block
    if best_score <= 0:
        return ""
    return best[:500]


def _human_confirmed(item: dict[str, Any]) -> bool:
    metadata = _as_dict(item.get("metadata"))
    for key in ("human_confirmed", "manually_confirmed", "confirmed_by_user", "confirmed"):
        if metadata.get(key) is True:
            return True
    return str(item.get("verification_status") or "") == _USER_PROVIDED


def _source_verified(item: dict[str, Any]) -> bool:
    metadata = _as_dict(item.get("metadata"))
    if metadata.get("source_verified") is True:
        return True
    evidence_type = str(item.get("evidence_type") or "")
    status = str(item.get("verification_status") or "")
    return evidence_type in SOURCE_EVIDENCE_TYPES and status in _SOURCE_VERIFIED_STATUSES


def _line_range(item: dict[str, Any]) -> list[int] | None:
    raw = item.get("line_range")
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        try:
            return [int(raw[0]), int(raw[1])]
        except (TypeError, ValueError):
            return None
    if isinstance(raw, dict):
        start, end = raw.get("start"), raw.get("end")
        if start is None:
            start = raw.get("start_line")
        if end is None:
            end = raw.get("end_line")
        try:
            return [int(start), int(end)]
        except (TypeError, ValueError):
            return None
    return None


def _evidence_view(
    item: dict[str, Any],
    *,
    fact_ids: list[str],
    sections: list[str],
    stages: list[str],
    used_in_article: bool,
) -> dict[str, Any]:
    metadata = _as_dict(item.get("metadata"))
    file_path = str(item.get("file_path") or "")
    source_file = str(
        file_path
        or metadata.get("source_file")
        or metadata.get("file_path")
        or metadata.get("path")
        or ""
    )
    line_range = _line_range(item)
    evidence_type = str(item.get("evidence_type") or "")
    return {
        "evidence_id": str(item.get("evidence_id") or ""),
        "claim": str(item.get("claim") or ""),
        "content": str(item.get("content") or "")[:1000],
        "source_id": str(item.get("source_id") or ""),
        "source_type": str(item.get("source_type") or ""),
        "source_url": str(item.get("source_url") or ""),
        "source_file": source_file,
        "file_path": file_path or source_file,
        "commit_sha": str(item.get("commit_sha") or metadata.get("commit_sha") or ""),
        "line_range": line_range,
        "line_start": line_range[0] if line_range else None,
        "line_end": line_range[1] if line_range else None,
        "location": (
            f"{source_file}:{line_range[0]}-{line_range[1]}"
            if source_file and line_range
            else source_file
        ),
        "evidence_type": evidence_type,
        "verification_status": str(item.get("verification_status") or ""),
        "official_claim": evidence_type == _OFFICIAL_TYPE
        or metadata.get("official_claim") is True,
        "source_verified": _source_verified(item),
        "human_confirmed": _human_confirmed(item),
        "confidence": item.get("confidence"),
        "metadata": metadata,
        "used_fact_ids": fact_ids,
        "used_in_sections": sections,
        "used_in_stages": stages,
        "used_in_article": used_in_article,
    }


def build_evidence_trace(
    artifacts: dict[str, Any], *, final_article: dict[str, Any] | None = None
) -> dict[str, Any]:
    """从最终文章 / Fact Ledger / EvidenceStore 反查每条关键事实与证据来源。"""
    evidence_items = [
        _as_dict(item)
        for item in _as_list(_as_dict(artifacts.get("evidence_extraction")).get("items"))
    ]
    evidence_by_id = {
        str(item.get("evidence_id") or ""): item for item in evidence_items if item.get("evidence_id")
    }
    draft = _as_dict(artifacts.get("article_drafting"))
    revision = _as_dict(artifacts.get("editorial_revision"))
    ledger = _as_list(revision.get("fact_ledger")) or _as_list(draft.get("fact_ledger"))
    article = (
        final_article
        if isinstance(final_article, dict) and final_article
        else _as_dict(artifacts.get("final_article"))
    )
    content = str(article.get("content") or "") or _article_content(artifacts)
    paragraphs = _paragraphs(content)
    final_evidence_ids = _dedupe(
        [str(x) for x in _as_list(article.get("evidence_used"))]
        + [
            str(x)
            for entry in ledger
            for x in _as_list(_as_dict(entry).get("evidence_ids"))
        ]
    )

    # 每个阶段实际引用到的 evidence id
    stage_order = [
        "evidence_extraction",
        "research_analysis",
        "angle_planning",
        "editorial_brief",
        "outline_generation",
        "article_drafting",
        "editorial_revision",
        "factual_validation",
        "final_quality_gate",
        "final_article",
    ]
    stage_references: dict[str, set[str]] = {}
    for stage in stage_order:
        if stage == "evidence_extraction" or artifacts.get(stage) is not None:
            stage_references[stage] = set(_evidence_id_lists(stage, artifacts))
    if article:
        stage_references["final_article"] = set(
            str(x) for x in _as_list(article.get("evidence_used"))
        )
    stage_coverage = {
        stage: {
            "count": len(ids),
            "evidence_ids": sorted(ids),
        }
        for stage, ids in stage_references.items()
    }

    section_ids_by_evidence: dict[str, list[str]] = {}
    for section in _as_list(draft.get("sections")):
        section_dict = _as_dict(section)
        sid = str(section_dict.get("id") or section_dict.get("title") or "")
        for evidence_id in _as_list(section_dict.get("evidence_ids")):
            section_ids_by_evidence.setdefault(str(evidence_id), []).append(sid)
    for entry in ledger:
        entry_dict = _as_dict(entry)
        sid = str(entry_dict.get("section_id") or "")
        for evidence_id in _as_list(entry_dict.get("evidence_ids")):
            section_ids_by_evidence.setdefault(str(evidence_id), []).append(sid)

    fact_views: list[dict[str, Any]] = []
    fact_ids_by_evidence: dict[str, list[str]] = {}
    for entry in ledger:
        entry_dict = _as_dict(entry)
        fact_id = str(entry_dict.get("fact_id") or "")
        claim = str(entry_dict.get("original_claim") or "")
        evidence_ids = _dedupe([str(x) for x in _as_list(entry_dict.get("evidence_ids"))])
        numbers = [str(x) for x in _as_list(entry_dict.get("numbers"))]
        for evidence_id in evidence_ids:
            fact_ids_by_evidence.setdefault(evidence_id, []).append(fact_id)
        linked_evidence = [
            evidence_by_id[eid] for eid in evidence_ids if eid in evidence_by_id
        ]
        excerpt = _excerpt_for_claim(claim, numbers, content, paragraphs)
        fact_views.append(
            {
                "fact_id": fact_id,
                "claim": claim,
                "criticality": str(entry_dict.get("criticality") or "important"),
                "section_id": str(entry_dict.get("section_id") or ""),
                "paragraph_index": entry_dict.get("paragraph_index", 0),
                "numbers": numbers,
                "units": [str(x) for x in _as_list(entry_dict.get("units"))],
                "evidence_ids": evidence_ids,
                "article_excerpt": excerpt,
                "used_in_article": bool(excerpt),
                "official_claim": bool(linked_evidence)
                and all(
                    str(item.get("evidence_type") or "") == _OFFICIAL_TYPE
                    for item in linked_evidence
                ),
                "source_verified": any(_source_verified(item) for item in linked_evidence),
                "human_confirmed": bool(linked_evidence)
                and all(_human_confirmed(item) for item in linked_evidence),
                "missing_evidence_ids": [
                    eid for eid in evidence_ids if eid not in evidence_by_id
                ],
            }
        )

    evidence_views: list[dict[str, Any]] = []
    lost_source_evidence: list[dict[str, Any]] = []
    source_ids = [
        str(item.get("evidence_id") or "")
        for item in evidence_items
        if str(item.get("evidence_type") or "") in SOURCE_EVIDENCE_TYPES
    ]
    for item in evidence_items:
        evidence_id = str(item.get("evidence_id") or "")
        used_stages = [
            stage for stage, ids in stage_references.items() if evidence_id in ids
        ]
        fact_ids = _dedupe(fact_ids_by_evidence.get(evidence_id, []))
        used_in_article = evidence_id in final_evidence_ids
        view = _evidence_view(
            item,
            fact_ids=fact_ids,
            sections=_dedupe(section_ids_by_evidence.get(evidence_id, [])),
            stages=used_stages,
            used_in_article=used_in_article,
        )
        evidence_views.append(view)
        if evidence_id in source_ids and not used_in_article:
            last_seen = ""
            dropped_at = ""
            seen = False
            for stage in stage_order[1:]:
                if stage not in stage_references:
                    continue
                if evidence_id in stage_references[stage]:
                    seen = True
                    last_seen = stage
                elif seen or not dropped_at:
                    dropped_at = stage
                    if seen:
                        break
            lost_source_evidence.append(
                {
                    "evidence_id": evidence_id,
                    "claim": view["claim"],
                    "source_file": view["source_file"],
                    "source_url": view["source_url"],
                    "commit_sha": view["commit_sha"],
                    "line_range": view["line_range"],
                    "last_seen_stage": last_seen or "evidence_extraction",
                    "dropped_at_stage": dropped_at or "final_article",
                }
            )

    known_ids = set(evidence_by_id)
    referenced_ids = set(final_evidence_ids)
    for fact in fact_views:
        referenced_ids.update(fact["evidence_ids"])
    for ids in stage_references.values():
        referenced_ids.update(ids)
    missing_evidence_ids = sorted(referenced_ids - known_ids)
    missing_fact_evidence = [
        {"fact_id": fact["fact_id"], "evidence_ids": fact["missing_evidence_ids"]}
        for fact in fact_views
        if fact["missing_evidence_ids"]
    ]

    return {
        "facts": fact_views,
        "evidence": evidence_views,
        "summary": {
            "fact_count": len(fact_views),
            "evidence_count": len(evidence_views),
            "source_evidence_count": len(source_ids),
            "used_evidence_count": sum(1 for item in evidence_views if item["used_in_article"]),
            "official_claim_count": sum(1 for item in evidence_views if item["official_claim"]),
            "source_verified_count": sum(1 for item in evidence_views if item["source_verified"]),
            "human_confirmed_count": sum(1 for item in evidence_views if item["human_confirmed"]),
            "lost_source_evidence_count": len(lost_source_evidence),
            "missing_evidence_id_count": len(missing_evidence_ids),
        },
        "stage_coverage": stage_coverage,
        "lost_source_evidence": lost_source_evidence,
        "missing_evidence_ids": missing_evidence_ids,
        "missing_fact_evidence": missing_fact_evidence,
    }


def _issue_stage(issue: dict[str, Any]) -> str:
    category = str(issue.get("category") or "")
    if category == "factual":
        return _FACTORIAL_STAGE
    if category == "structural":
        return _STRUCTURAL_STAGE
    return _EDITORIAL_STAGE


def build_diagnostics(
    artifacts: dict[str, Any],
    trace: dict[str, Any],
    evidence_trace: dict[str, Any],
) -> list[dict[str, Any]]:
    """汇总可操作的定位结论：失败阶段、修订破坏、门禁原因、源码丢失。"""
    out: list[dict[str, Any]] = []
    calls = trace.get("calls") if isinstance(trace.get("calls"), list) else []

    for stage in trace.get("timeline", []):
        for attempt in stage.get("attempts", []):
            if attempt.get("status") == "FAILED":
                out.append(
                    {
                        "code": "stage_failed",
                        "severity": "error",
                        "stage_key": stage["stage_key"],
                        "stage_label": stage.get("label") or stage["stage_key"],
                        "attempt": attempt.get("attempt"),
                        "title": f"阶段失败：{stage.get('label') or stage['stage_key']}",
                        "message": attempt.get("error_message")
                        or attempt.get("error_code")
                        or "阶段执行失败",
                        "error_message": attempt.get("error_message") or "",
                        "error_code": attempt.get("error_code") or "",
                    }
                )

    revision = _as_dict(artifacts.get("editorial_revision"))
    for task in _as_list(revision.get("task_results")):
        task_dict = _as_dict(task)
        introduced = _as_list(task_dict.get("introduced_structural_issues"))
        if introduced:
            out.append(
                {
                    "code": "revision_introduced_structural_issue",
                    "severity": "blocker",
                    "stage_key": "editorial_revision",
                    "stage_label": "编辑修订",
                    "task": str(task_dict.get("task") or ""),
                    "task_label": str(task_dict.get("label") or ""),
                    "title": f"修订任务破坏 Markdown：{task_dict.get('label') or task_dict.get('task')}",
                    "message": "该修订任务引入了结构问题，可通过前后内容哈希与任务记录定位",
                    "issues": introduced,
                    "before_hash": task_dict.get("before_hash", ""),
                    "after_hash": task_dict.get("after_hash", ""),
                }
            )

    report = _as_dict(artifacts.get("final_quality_gate"))
    if report:
        for issue in _as_list(report.get("issues")):
            issue_dict = _as_dict(issue)
            stage_key = _issue_stage(issue_dict)
            related_calls = [
                {
                    "stage_key": c.get("stage_key"),
                    "attempt": c.get("attempt"),
                    "prompt_key": c.get("prompt_key"),
                    "model": c.get("model"),
                    "call_index": c.get("call_index"),
                }
                for c in calls
                if c.get("stage_key") == stage_key
            ]
            out.append(
                {
                    "code": "quality_issue",
                    "severity": str(issue_dict.get("severity") or "warning"),
                    "stage_key": stage_key,
                    "stage_label": "",
                    "issue_id": str(issue_dict.get("issue_id") or ""),
                    "category": str(issue_dict.get("category") or ""),
                    "issue_code": str(issue_dict.get("code") or ""),
                    "location": str(issue_dict.get("location") or ""),
                    "revision_status": str(issue_dict.get("revision_status") or "open"),
                    "revision_task_id": str(issue_dict.get("revision_task_id") or ""),
                    "title": f"质量门禁问题：{issue_dict.get('code') or issue_dict.get('category')}",
                    "message": str(issue_dict.get("message") or ""),
                    "fix_suggestion": str(issue_dict.get("fix_suggestion") or ""),
                    "related_calls": related_calls,
                }
            )
        if str(report.get("status") or "") == "BLOCKED":
            blockers = _as_list(report.get("blockers"))
            out.append(
                {
                    "code": "publish_gate_blocked",
                    "severity": "blocker",
                    "stage_key": "final_quality_gate",
                    "stage_label": "质量门禁",
                    "title": "发布门禁未通过（BLOCKED）",
                    "message": (
                        f"存在 {len(blockers)} 个未解决阻断项，需修复后再发布"
                        if blockers
                        else "质量门禁状态为 BLOCKED"
                    ),
                    "blockers": [
                        str(_as_dict(item).get("issue_id") or "")
                        for item in blockers
                        if _as_dict(item).get("issue_id")
                    ],
                }
            )
        elif str(report.get("status") or "") == "WARNING":
            out.append(
                {
                    "code": "publish_gate_warning",
                    "severity": "warning",
                    "stage_key": "final_quality_gate",
                    "stage_label": "质量门禁",
                    "title": "发布门禁为 WARNING（需人工确认）",
                    "message": "仅存在一般编辑/平台风格问题，确认后可继续发布",
                }
            )

    for item in evidence_trace.get("lost_source_evidence", []):
        if not isinstance(item, dict):
            continue
        out.append(
            {
                "code": "source_evidence_lost",
                "severity": "warning",
                "stage_key": str(item.get("dropped_at_stage") or ""),
                "title": f"源码证据未进入最终文章：{item.get('evidence_id')}",
                "message": (
                    f"证据在「{item.get('last_seen_stage')}」阶段仍被引用，"
                    f"到「{item.get('dropped_at_stage')}」阶段丢失"
                ),
                "evidence_id": item.get("evidence_id"),
                "source_file": item.get("source_file"),
                "source_url": item.get("source_url"),
                "commit_sha": item.get("commit_sha"),
                "line_range": item.get("line_range"),
                "last_seen_stage": item.get("last_seen_stage"),
                "dropped_at_stage": item.get("dropped_at_stage"),
            }
        )

    for item in evidence_trace.get("missing_fact_evidence", []):
        out.append(
            {
                "code": "missing_fact_evidence",
                "severity": "warning",
                "stage_key": "editorial_revision",
                "title": f"事实引用了不存在的证据：{item.get('fact_id')}",
                "message": "Fact Ledger 中的 evidence_ids 无法在 EvidenceStore 找到",
                "evidence_ids": item.get("evidence_ids", []),
            }
        )

    return out
