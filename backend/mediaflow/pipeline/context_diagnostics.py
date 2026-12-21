"""AI 上下文诊断与证据追溯（确定性，不依赖模型自述）。

职责：
- 把每个 AI 阶段调用实际送入 Prompt 的上下文（预算、Token 估算、来源/文件/证据/事实
  数量、截断与省略项、告警）整理成结构化审计记录；
- 把写作阶段每个章节实际入选/省略的文件路径、证据 ID、事实 ID 记录成章节审计；
- 从 StageRun / stage_outputs 聚合 run 级 context_diagnostics：采集 → 写作入选 →
  Prompt 实际包含 → 模型引用 的 GitHub 文件漏斗、预算使用、截断明细、证据缺失与
  README-only 告警；
- 不读取/不返回 API Key，Prompt 正文不进入诊断摘要（仅保留计数与省略项 ID）。

本模块只做确定性统计与匹配，不调用模型、不访问数据库、不修改阶段行为。
"""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any

from mediaflow.pipeline.layered_analysis import estimate_tokens

README_ONLY_NOTICE = "当前章节基于 README 资料生成，未读取相关源码"
PROMPT_OVERHEAD_CHARS = 6000  # 模板/指令固定开销预留（避免正常 Prompt 被误报超预算）

STAGE_ORDER: tuple[str, ...] = (
    "understand",
    "source_research",
    "fact_extraction",
    "angle_selection",
    "editorial_brief",
    "outline",
    "outline_review",
    "writing",
    "title_generation",
    "quality_review",
    "quality_revise",
    "deai",
)

_SOURCE_CODE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java",
    ".kt", ".kts", ".scala", ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".cs",
    ".rb", ".php", ".swift", ".m", ".mm", ".sh", ".bash", ".zsh", ".sql",
    ".vue", ".svelte", ".dart", ".lua", ".r", ".jl", ".ex", ".exs", ".clj",
    ".zig", ".nim", ".sol", ".groovy", ".gradle", ".ps1", ".proto",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def estimate_input_tokens(text: str) -> int:
    return estimate_tokens(text or "")


def stage_input_budget(ctx: Any, *budget_names: str, overhead: int = PROMPT_OVERHEAD_CHARS) -> int:
    """阶段输入预算（字符）：相关上下文预算之和 + Prompt 模板固定开销预留。"""
    total = int(overhead or 0)
    for name in budget_names:
        try:
            total += int(ctx.budget(name))
        except Exception:  # noqa: BLE001 兼容旧上下文对象/直接测试构造
            budgets = getattr(ctx, "budgets", {}) or {}
            try:
                total += int(budgets.get(name) or 0)
            except (TypeError, ValueError):
                pass
    return max(0, total)


def _keywords(texts: list[Any]) -> set[str]:
    tokens: set[str] = set()
    for text in texts:
        value = str(text or "")
        for match in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]{1,}", value):
            tokens.add(match.lower())
        for run in re.findall(r"[\u4e00-\u9fff]{2,}", value):
            if len(run) <= 4:
                tokens.add(run)
            for idx in range(len(run) - 1):
                tokens.add(run[idx : idx + 2])
    return {token for token in tokens if len(token) >= 2}


def _ctx_source_count(ctx: Any) -> int:
    material = getattr(ctx, "material", None) or {}
    sources = material.get("sources")
    if isinstance(sources, list) and sources:
        return len([s for s in sources if isinstance(s, dict)])
    if isinstance(material.get("source_row"), dict) and material.get("source_row"):
        return 1
    return 1 if material.get("manual_text") else 0


def _dedupe_strings(values: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _is_source_code_file(path: str, evidence_type: str = "", category: str = "") -> bool:
    etype = str(evidence_type or "").upper()
    if etype in ("SOURCE_CODE", "API"):
        return True
    if etype in ("README", "DOCUMENTATION"):
        return False
    if str(category or "").lower() in ("source", "code", "api"):
        return True
    name = PurePosixPath(str(path or "")).name.lower()
    if name.startswith("readme") or name.startswith("changelog") or name.startswith("contributing"):
        return False
    return PurePosixPath(str(path or "")).suffix.lower() in _SOURCE_CODE_EXTENSIONS


def _is_important_evidence(item: dict[str, Any]) -> bool:
    """判定重要证据（源码/README 或高相关度），用于「未被使用的重要证据」诊断。"""
    etype = str(item.get("evidence_type") or "").upper()
    if etype in ("SOURCE_CODE", "README"):
        return True
    relevance = item.get("relevance")
    try:
        return relevance is not None and float(relevance) >= 0.7
    except (TypeError, ValueError):
        return False


def _unused_important_evidence(
    important_evidence: list[dict[str, Any]], *, used_paths: set[str]
) -> list[dict[str, Any]]:
    """未被写作阶段使用（既未进入 Prompt 摘录也未被正文引用）的重要证据。"""
    unused: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in important_evidence or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if not path or path in used_paths or path in seen:
            continue
        seen.add(path)
        unused.append({
            "path": path,
            "evidence_type": str(item.get("evidence_type") or ""),
            "relevance": item.get("relevance"),
        })
    return unused


# ---------------------------------------------------------------------------
# GitHub 采集概览
# ---------------------------------------------------------------------------


def summarize_github_collection(analysis: Any) -> dict[str, Any] | None:
    """汇总原始 GitHub 分析报告里采集到的文件/证据清单（确定性，不丢原始清单）。"""
    if not isinstance(analysis, dict) or not analysis:
        return None
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    raw_files = sampling.get("files") if isinstance(sampling.get("files"), list) else []
    files: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    truncated_files: list[dict[str, Any]] = []
    empty_files: list[dict[str, Any]] = []
    skipped_files: list[dict[str, Any]] = []
    for raw in raw_files:
        if not isinstance(raw, dict):
            continue
        path = str(raw.get("path") or "").strip()
        if not path:
            continue
        status = str(raw.get("status") or "sampled")
        skip_reason = str(raw.get("skip_reason") or "")
        original_chars = raw.get("original_chars")
        chars = raw.get("chars")
        # 跳过/空内容文件不得计入成功采集与 collected_files
        if status == "skipped":
            if skip_reason == "empty_content":
                empty_files.append({"path": path, "reason": skip_reason})
            else:
                skipped_files.append({
                    "path": path, "reason": skip_reason,
                    "original_chars": original_chars or 0,
                })
            continue
        if not str(raw.get("content") or raw.get("excerpt") or "").strip() and not chars:
            empty_files.append({"path": path, "reason": skip_reason or "empty_content"})
            continue
        entry = {
            "path": path,
            "category": str(raw.get("category") or ""),
            "evidence_type": str(raw.get("evidence_type") or ""),
        }
        if path not in seen_paths:
            seen_paths.add(path)
            files.append(entry)
        if raw.get("truncated"):
            truncated_files.append({
                "path": path,
                "original_chars": original_chars if original_chars is not None else chars or 0,
                "kept_chars": chars or 0,
                "omitted_chars": raw.get("omitted_chars") or 0,
            })
    evidence_entries: list[dict[str, Any]] = []
    raw_evidence = analysis.get("evidence_index")
    if isinstance(raw_evidence, list) and raw_evidence:
        for raw in raw_evidence:
            if not isinstance(raw, dict):
                continue
            path = str(raw.get("path") or raw.get("file_path") or "").strip()
            eid = str(raw.get("evidence_id") or raw.get("id") or "").strip()
            if not eid:
                eid = f"ev-{len(evidence_entries) + 1}"
            evidence_entries.append(
                {
                    "evidence_id": eid,
                    "path": path,
                    "evidence_type": str(raw.get("evidence_type") or ""),
                    "category": str(raw.get("category") or ""),
                    "claim_summary": str(
                        raw.get("claim_summary") or raw.get("summary") or raw.get("excerpt") or ""
                    ),
                    "relevance": raw.get("relevance"),
                }
            )
    elif files:
        # 旧格式没有 evidence_index：sampling.files 即证据来源
        for index, item in enumerate(files, start=1):
            evidence_entries.append(
                {
                    "evidence_id": f"file-{index}",
                    "path": item["path"],
                    "evidence_type": item.get("evidence_type") or "",
                    "category": item.get("category") or "",
                    "claim_summary": "",
                }
            )
    # 文件若未出现在 sampling.files，则从证据索引补齐路径
    for item in evidence_entries:
        path = item.get("path") or ""
        if path and path not in seen_paths:
            seen_paths.add(path)
            files.append(
                {
                    "path": path,
                    "category": item.get("category") or "",
                    "evidence_type": item.get("evidence_type") or "",
                }
            )
    has_source_code = any(
        _is_source_code_file(item["path"], item.get("evidence_type"), item.get("category"))
        for item in files
    ) or any(
        _is_source_code_file(item.get("path") or "", item.get("evidence_type"), item.get("category"))
        for item in evidence_entries
    )
    has_readme = any(
        str(item.get("evidence_type") or "").upper() == "README"
        or PurePosixPath(item["path"]).name.lower().startswith("readme")
        for item in files
    ) or any(
        str(item.get("evidence_type") or "").upper() == "README"
        or PurePosixPath(item.get("path") or "").name.lower().startswith("readme")
        for item in evidence_entries
    )
    readme_only = (not has_source_code) and (has_readme or bool(files))
    raw_sections = analysis.get("sections") if isinstance(analysis.get("sections"), list) else []
    sampling_diag = sampling.get("diagnostics") if isinstance(sampling.get("diagnostics"), dict) else {}
    attempted = int(sampling_diag.get("attempted_files") or sampling_diag.get("planned_files") or 0)
    if not attempted:
        attempted = len(files) + len(truncated_files) + len(empty_files) + len(skipped_files)
    success_rate = sampling_diag.get("success_rate")
    if success_rate is None:
        success_rate = round(len(files) / attempted, 4) if attempted else 0.0
    budget = sampling_diag.get("budget") if isinstance(sampling_diag.get("budget"), dict) else {}
    return {
        "collected_files": [item["path"] for item in files],
        "collected_files_count": len(files),
        "collected_evidence_ids": [item["evidence_id"] for item in evidence_entries],
        "collected_evidence_count": len(evidence_entries),
        "collected_evidence_paths": _dedupe_strings(
            item.get("path") for item in evidence_entries
        ),
        "collected_sections": [
            {
                "key": str(sec.get("key") or sec.get("section_key") or ""),
                "title": str(sec.get("title") or ""),
            }
            for sec in raw_sections
            if isinstance(sec, dict)
        ],
        "has_source_code": bool(has_source_code),
        "has_readme": bool(has_readme),
        "readme_only": bool(readme_only),
        # ---- Task 4 采集质量诊断 ----
        "attempted_files": attempted,
        "success_rate": success_rate,
        "budget_allocation": budget,
        "truncated_files": truncated_files,
        "empty_files": empty_files,
        "skipped_files": skipped_files,
        "skipped_files_count": len(skipped_files),
        "important_evidence": [
            {
                "path": str(item.get("path") or ""),
                "evidence_type": str(item.get("evidence_type") or ""),
                "relevance": item.get("relevance"),
            }
            for item in evidence_entries
            if _is_important_evidence(item)
        ],
    }


# ---------------------------------------------------------------------------
# 上下文截断/省略项提取
# ---------------------------------------------------------------------------


def omitted_items_from_entries(
    entries: list[dict[str, Any]],
    *,
    included_file_paths: list[str] | None = None,
    included_evidence_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """把 ctx.context_report 条目转换为可展开的 omitted_items 明细。

    compression 报告里的 dropped_file_paths / dropped_evidence_ids 是相对原始报告统计的；
    若某文件/证据虽不在文件摘要索引里、但仍通过 evidence_index 真正进入了 Prompt，
    这里按 included_* 过滤掉，避免把已进入 Prompt 的条目误报为被省略。
    """
    included_files = set(_dedupe_strings(included_file_paths or []))
    included_evidence = set(_dedupe_strings(included_evidence_ids or []))
    items: list[dict[str, Any]] = []

    def _add(item: dict[str, Any]) -> None:
        items.append(item)

    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        stage = str(entry.get("stage") or "")
        label = str(entry.get("label") or "")
        kind = str(entry.get("kind") or "")
        base = {"stage": stage, "label": label}
        if kind == "compression":
            for path in entry.get("dropped_file_paths") or []:
                text = str(path)
                if text in included_files:
                    continue
                _add({**base, "kind": "file", "path": text, "reason": "budget"})
            for eid in entry.get("dropped_evidence_ids") or []:
                text = str(eid)
                if text in included_evidence:
                    continue
                _add({**base, "kind": "evidence", "id": text, "reason": "budget"})
            for key in entry.get("dropped_sections") or []:
                _add({**base, "kind": "section", "id": str(key), "reason": "budget"})
            for key in entry.get("truncated_sections") or []:
                _add({**base, "kind": "section_content", "id": str(key), "reason": "content_truncated"})
            if entry.get("budget_exceeded"):
                _add(
                    {
                        **base,
                        "kind": "budget_exceeded",
                        "reason": str(entry.get("truncation_reason") or "budget_exceeded"),
                        "budget": entry.get("budget_chars"),
                        "minimal_index_chars": entry.get("minimal_index_chars"),
                    }
                )
            continue
        if kind == "selection":
            if int(entry.get("blocks_omitted") or 0) > 0:
                _add(
                    {
                        **base,
                        "kind": "material_blocks",
                        "section_id": entry.get("section_id"),
                        "section_index": entry.get("section_index"),
                        "reason": "budget",
                        "blocks_total": entry.get("blocks_total"),
                        "blocks_selected": entry.get("blocks_selected"),
                        "blocks_omitted": entry.get("blocks_omitted"),
                        "omitted_relevant_blocks": entry.get("omitted_relevant_blocks"),
                        "budget": entry.get("budget"),
                    }
                )
            continue
        if kind == "source_evidence":
            for item in entry.get("source_evidence_omitted") or []:
                if not isinstance(item, dict):
                    continue
                _add(
                    {
                        **base,
                        "kind": "source_evidence",
                        "id": str(item.get("evidence_id") or ""),
                        "path": str(item.get("path") or ""),
                        "reason": str(item.get("reason") or "budget"),
                        "budget": entry.get("budget"),
                    }
                )
            continue
        if kind == "chunking":
            if entry.get("truncated") or int(entry.get("omitted_chars") or 0) > 0:
                _add(
                    {
                        **base,
                        "kind": "material_chunks",
                        "reason": ", ".join(entry.get("truncation_reasons") or []) or "budget",
                        "chunks": entry.get("chunks"),
                        "planned_chunks": entry.get("planned_chunks"),
                        "omitted_chars": entry.get("omitted_chars"),
                        "budget": entry.get("budget"),
                        "token_budget": entry.get("token_budget"),
                    }
                )
            continue
        if entry.get("facts_omitted"):
            _add(
                {
                    **base,
                    "kind": "fact",
                    "reason": "budget",
                    "count": int(entry.get("facts_omitted") or 0),
                    "ids": list(entry.get("omitted_fact_ids") or []),
                    "facts_total": entry.get("facts_total"),
                    "facts_kept": entry.get("facts_kept"),
                    "budget": entry.get("budget"),
                }
            )
        if entry.get("truncated") and not entry.get("facts_omitted"):
            _add(
                {
                    **base,
                    "kind": "chars",
                    "reason": "budget",
                    "omitted_chars": int(entry.get("omitted_chars") or 0),
                    "original_chars": entry.get("original_chars"),
                    "kept_chars": entry.get("kept_chars"),
                    "skipped_code_blocks": entry.get("skipped_code_blocks"),
                    "skipped_quotes": entry.get("skipped_quotes"),
                    "protected_truncated": entry.get("protected_truncated"),
                }
            )
    return items


# ---------------------------------------------------------------------------
# 阶段审计
# ---------------------------------------------------------------------------


def build_stage_audit(
    ctx: Any,
    stage_key: str,
    *,
    model: str,
    input_budget: int,
    prompt: str,
    context_report_start: int | None = None,
    context_entries: list[dict[str, Any]] | None = None,
    warning_start: int | None = None,
    extra_warnings: list[str] | None = None,
    item_key: str = "",
    source_count: int | None = None,
    file_count: int = 0,
    evidence_count: int = 0,
    fact_count: int = 0,
    included_file_paths: list[str] | None = None,
    excerpt_file_paths: list[str] | None = None,
    dropped_file_paths: list[str] | None = None,
    included_evidence_ids: list[str] | None = None,
    dropped_evidence_ids: list[str] | None = None,
    extra_omitted_items: list[dict[str, Any]] | None = None,
    github_collection: dict[str, Any] | None = None,
    compression_reports: list[dict[str, Any]] | None = None,
    truncated: bool | None = None,
    section_id: str | None = None,
) -> dict[str, Any]:
    """构造单次 AI 调用的确定性上下文审计记录。"""
    report = list(getattr(ctx, "context_report", []) or [])
    if context_entries is not None:
        entries = [e for e in context_entries if isinstance(e, dict)]
    else:
        start = 0 if context_report_start is None else max(0, int(context_report_start))
        entries = [
            e
            for e in report[start:]
            if isinstance(e, dict) and str(e.get("stage") or "") == stage_key
        ]
    warnings_all = list(getattr(ctx, "warnings", []) or [])
    if warning_start is None:
        new_warnings: list[str] = []
    else:
        new_warnings = [str(w) for w in warnings_all[max(0, int(warning_start)) :]]
    warnings = _dedupe_strings([*new_warnings, *(extra_warnings or [])])

    included_files = _dedupe_strings(included_file_paths or [])
    included_evidence = _dedupe_strings(included_evidence_ids or [])
    omitted = omitted_items_from_entries(
        entries,
        included_file_paths=included_files,
        included_evidence_ids=included_evidence,
    )
    for path in _dedupe_strings(dropped_file_paths or []):
        if path in included_files:
            continue
        omitted.append(
            {
                "stage": stage_key,
                "label": "",
                "kind": "file",
                "path": path,
                "reason": "budget",
            }
        )
    for eid in _dedupe_strings(dropped_evidence_ids or []):
        if eid in included_evidence:
            continue
        omitted.append(
            {
                "stage": stage_key,
                "label": "",
                "kind": "evidence",
                "id": eid,
                "reason": "budget",
            }
        )
    for item in extra_omitted_items or []:
        if isinstance(item, dict):
            omitted.append({**item, "stage": item.get("stage") or stage_key})
    seen_omitted: set[tuple[Any, ...]] = set()
    deduped_omitted: list[dict[str, Any]] = []
    for item in omitted:
        key = (
            item.get("kind"),
            item.get("id") or item.get("path") or item.get("section_id") or item.get("label"),
            item.get("count"),
        )
        if key in seen_omitted:
            continue
        seen_omitted.add(key)
        deduped_omitted.append(item)

    included_file_set = set(included_files)
    included_evidence_set = set(included_evidence)
    dropped_files_entry = [
        path
        for path in _dedupe_strings(
            [
                str(path)
                for entry in entries
                for path in (entry.get("dropped_file_paths") or [])
            ]
            + [str(path) for path in (dropped_file_paths or [])]
        )
        if path not in included_file_set
    ]
    dropped_evidence_entry = [
        eid
        for eid in _dedupe_strings(
            [
                str(eid)
                for entry in entries
                for eid in (entry.get("dropped_evidence_ids") or [])
            ]
            + [str(eid) for eid in (dropped_evidence_ids or [])]
        )
        if eid not in included_evidence_set
    ]

    actual_chars = len(prompt or "")
    actual_tokens = estimate_input_tokens(prompt or "")
    budget = max(0, int(input_budget or 0))
    context_usage = round(actual_chars / budget, 4) if budget > 0 else 0.0
    entries_truncated = any(
        bool(entry.get("truncated"))
        or bool(entry.get("budget_exceeded"))
        or bool(entry.get("facts_omitted"))
        or bool(entry.get("blocks_omitted"))
        or bool(entry.get("protected_truncated"))
        for entry in entries
    )
    prompt_over_budget = bool(budget > 0 and actual_chars > budget)
    over_budget = bool(prompt_over_budget or entries_truncated)
    truncated_flag = bool(
        truncated
        if truncated is not None
        else (entries_truncated or prompt_over_budget or bool(deduped_omitted))
    )
    if over_budget:
        truncated_flag = True

    audit: dict[str, Any] = {
        "stage_key": stage_key,
        "item_key": item_key,
        "model": model or "",
        "input_budget": budget,
        "input_budget_unit": "chars",
        "actual_input_chars": actual_chars,
        "actual_input_tokens": actual_tokens,
        "context_usage": context_usage,
        "over_budget": over_budget,
        "prompt_over_budget": prompt_over_budget,
        "source_count": int(source_count if source_count is not None else _ctx_source_count(ctx)),
        "file_count": int(file_count or 0),
        "evidence_count": int(evidence_count or 0),
        "fact_count": int(fact_count or 0),
        "truncated": truncated_flag,
        "omitted_items": deduped_omitted,
        "warnings": warnings,
        "included_file_paths": included_files,
        "excerpt_file_paths": _dedupe_strings(excerpt_file_paths or []),
        "included_evidence_ids": included_evidence,
        "dropped_file_paths": dropped_files_entry,
        "dropped_evidence_ids": dropped_evidence_entry,
    }
    if github_collection is not None:
        audit["github_collection"] = github_collection
    if compression_reports:
        audit["compression_reports"] = compression_reports
    if section_id is not None:
        audit["section_id"] = section_id
    if entries:
        audit["context_report_entries"] = entries
    return audit


# ---------------------------------------------------------------------------
# 写作阶段：章节级 GitHub 证据/文件选择审计
# ---------------------------------------------------------------------------


def compact_payload_paths(compact_analysis: Any) -> tuple[list[str], list[str], dict[str, dict[str, Any]]]:
    """返回 (注入文件路径, 含来源摘录的文件路径, 证据条目表)。"""
    if not isinstance(compact_analysis, dict) or not compact_analysis:
        return [], [], {}
    sampling = compact_analysis.get("sampling") if isinstance(compact_analysis.get("sampling"), dict) else {}
    files: list[str] = []
    seen: set[str] = set()
    for item in sampling.get("files") or []:
        if isinstance(item, dict):
            path = str(item.get("path") or "").strip()
            if path and path not in seen:
                seen.add(path)
                files.append(path)
    evidence_items: dict[str, dict[str, Any]] = {}
    excerpt_paths: list[str] = []
    raw_evidence = compact_analysis.get("evidence_index")
    if isinstance(raw_evidence, list):
        for idx, raw in enumerate(raw_evidence, start=1):
            if not isinstance(raw, dict):
                continue
            eid = str(raw.get("evidence_id") or raw.get("id") or f"e{idx}")
            path = str(raw.get("path") or raw.get("file_path") or "").strip()
            summary = str(raw.get("claim_summary") or raw.get("summary") or "").strip()
            evidence_items[eid] = {
                "evidence_id": eid,
                "path": path,
                "evidence_type": str(raw.get("evidence_type") or ""),
                "claim_summary": summary,
            }
            if path and path not in seen:
                seen.add(path)
                files.append(path)
            if path and summary and path not in excerpt_paths:
                excerpt_paths.append(path)
    return files, excerpt_paths, evidence_items


def _section_keywords(section: dict[str, Any]) -> set[str]:
    return _keywords(
        [
            section.get("title"),
            section.get("purpose"),
            section.get("section_purpose"),
            section.get("main_question"),
            section.get("research_question"),
            section.get("key_claims"),
            section.get("must_study"),
            section.get("required_evidence"),
            section.get("allowed_evidence"),
            section.get("key_points"),
            section.get("source_references"),
            section.get("new_information"),
            section.get("information_gain_target"),
        ]
    )


def _match_score(keywords: set[str], blob: str) -> int:
    if not keywords or not blob:
        return 0
    lowered = blob.lower()
    return sum(1 for kw in keywords if kw in lowered)


def _original_evidence_items(analysis: Any) -> list[dict[str, Any]]:
    if not isinstance(analysis, dict):
        return []
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    items: list[dict[str, Any]] = []
    raw_evidence = analysis.get("evidence_index")
    if isinstance(raw_evidence, list) and raw_evidence:
        for idx, raw in enumerate(raw_evidence, start=1):
            if not isinstance(raw, dict):
                continue
            path = str(raw.get("path") or raw.get("file_path") or "").strip()
            eid = str(raw.get("evidence_id") or raw.get("id") or f"e{idx}")
            items.append(
                {
                    "evidence_id": eid,
                    "path": path,
                    "evidence_type": str(raw.get("evidence_type") or ""),
                    "claim_summary": str(
                        raw.get("claim_summary") or raw.get("summary") or raw.get("excerpt") or ""
                    ),
                }
            )
        return items
    for idx, raw in enumerate(sampling.get("files") or [], start=1):
        if not isinstance(raw, dict):
            continue
        path = str(raw.get("path") or "").strip()
        if not path:
            continue
        items.append(
            {
                "evidence_id": str(raw.get("evidence_id") or f"file-{idx}"),
                "path": path,
                "evidence_type": str(raw.get("evidence_type") or ""),
                "claim_summary": str(raw.get("excerpt") or raw.get("claim_summary") or ""),
            }
        )
    return items


def analyze_github_sections(
    sections: list[dict[str, Any]],
    original_analysis: Any,
    compact_analysis: Any,
    compaction_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把写作阶段实际注入的 compact github_analysis 与原始分析关联到各章节。"""
    selected_files, excerpt_paths, compact_evidence = compact_payload_paths(compact_analysis)
    selected_file_set = set(selected_files)
    selected_evidence_set = set(compact_evidence.keys())
    report = compaction_report or {}
    dropped_file_paths = [
        path
        for path in _dedupe_strings(report.get("dropped_file_paths") or [])
        if path not in selected_file_set
    ]
    dropped_evidence_ids = [
        eid
        for eid in _dedupe_strings(report.get("dropped_evidence_ids") or [])
        if eid not in selected_evidence_set
    ]
    dropped_sections = _dedupe_strings(report.get("dropped_sections") or [])
    truncated_sections = _dedupe_strings(report.get("truncated_sections") or [])
    important_evidence_dropped = bool(
        dropped_evidence_ids
        or dropped_file_paths
        or dropped_sections
        or report.get("budget_exceeded")
    )
    original_items = _original_evidence_items(original_analysis)
    original_by_id = {item["evidence_id"]: item for item in original_items}
    original_by_path: dict[str, list[dict[str, Any]]] = {}
    for item in original_items:
        original_by_path.setdefault(item["path"], []).append(item)

    dropped_items: list[dict[str, Any]] = []
    seen_dropped_ids: set[str] = set()
    for eid in dropped_evidence_ids:
        item = original_by_id.get(eid)
        if item is None:
            # 兼容自动编号证据：按 dropped_file_paths 无法对应时保留 ID 本身
            item = {"evidence_id": eid, "path": "", "claim_summary": "", "evidence_type": ""}
        if eid not in seen_dropped_ids:
            seen_dropped_ids.add(eid)
            dropped_items.append(item)
    for path in dropped_file_paths:
        matched = original_by_path.get(path) or []
        if matched:
            for item in matched:
                if item["evidence_id"] not in seen_dropped_ids:
                    seen_dropped_ids.add(item["evidence_id"])
                    dropped_items.append(item)
        else:
            eid = f"file:{path}"
            if eid not in seen_dropped_ids:
                seen_dropped_ids.add(eid)
                dropped_items.append(
                    {
                        "evidence_id": "",
                        "path": path,
                        "claim_summary": "",
                        "evidence_type": "",
                    }
                )

    section_meta: list[dict[str, Any]] = []
    for section in sections or []:
        if not isinstance(section, dict):
            continue
        sid = str(section.get("section_id") or "")
        keywords = _section_keywords(section)
        selected_evidence: list[tuple[int, int, str]] = []
        for order, (eid, item) in enumerate(compact_evidence.items()):
            blob = " ".join(
                [
                    item.get("path") or "",
                    item.get("claim_summary") or "",
                    item.get("evidence_type") or "",
                ]
            )
            score = _match_score(keywords, blob)
            if score > 0:
                selected_evidence.append((score, order, eid))
        selected_evidence.sort(key=lambda x: (-x[0], x[1]))
        selected_ids = [eid for _, _, eid in selected_evidence[:12]]
        # 若没有任何关键词命中：保留空列表（缺失证据校验据此判断），但注入文件仍是全局 payload
        dropped_for_section_ids: list[str] = []
        dropped_for_section_paths: list[str] = []
        for item in dropped_items:
            blob = " ".join(
                [
                    item.get("path") or "",
                    item.get("claim_summary") or "",
                    item.get("evidence_type") or "",
                ]
            )
            if _match_score(keywords, blob) > 0:
                if item.get("evidence_id") and item["evidence_id"] not in dropped_for_section_ids:
                    dropped_for_section_ids.append(item["evidence_id"])
                if item.get("path") and item["path"] not in dropped_for_section_paths:
                    dropped_for_section_paths.append(item["path"])
        section_meta.append(
            {
                "section_id": sid,
                "section": section,
                "keywords": keywords,
                "selected_evidence_ids": selected_ids,
                "omitted_evidence_ids": dropped_for_section_ids,
                "omitted_file_paths": dropped_for_section_paths,
                "_matched_dropped": bool(dropped_for_section_ids or dropped_for_section_paths),
            }
        )

    # 关键词无法定位 dropped 证据时：影响所有章节（宁可保守告警，不假装完整）
    if important_evidence_dropped:
        any_match = any(item["_matched_dropped"] for item in section_meta)
        if not any_match:
            for item in section_meta:
                item["omitted_evidence_ids"] = list(dropped_evidence_ids)
                item["omitted_file_paths"] = list(dropped_file_paths)
                item["_matched_dropped"] = bool(dropped_evidence_ids or dropped_file_paths)
        elif dropped_evidence_ids or dropped_file_paths:
            # 未被任何章节关键词命中的 dropped 条目：若整体有匹配则仅标记命中章节；
            # 但若某些 dropped 证据完全没命中任何章节，说明可能影响全局，补充告警到所有章节。
            unmatched_ids = [
                eid
                for eid in dropped_evidence_ids
                if not any(eid in item["omitted_evidence_ids"] for item in section_meta)
            ]
            if unmatched_ids:
                for item in section_meta:
                    for eid in unmatched_ids:
                        if eid not in item["omitted_evidence_ids"]:
                            item["omitted_evidence_ids"].append(eid)
                    item["_matched_dropped"] = True

    by_section: dict[str, dict[str, Any]] = {}
    for item in section_meta:
        by_section[item["section_id"]] = {
            "selected_file_paths": list(selected_files),
            "excerpt_file_paths": list(excerpt_paths),
            "selected_evidence_ids": list(item["selected_evidence_ids"]),
            "omitted_file_paths": list(item["omitted_file_paths"]),
            "omitted_evidence_ids": list(item["omitted_evidence_ids"]),
            "affected_by_dropped_evidence": bool(
                important_evidence_dropped and item["_matched_dropped"]
            ),
            "effects_all_sections": bool(
                important_evidence_dropped
                and not any(meta["_matched_dropped"] for meta in section_meta)
            ),
        }

    return {
        "selected_file_paths": selected_files,
        "excerpt_file_paths": excerpt_paths,
        "compact_evidence_ids": list(compact_evidence.keys()),
        "dropped_file_paths": dropped_file_paths,
        "dropped_evidence_ids": dropped_evidence_ids,
        "dropped_sections": dropped_sections,
        "truncated_sections": truncated_sections,
        "important_evidence_dropped": important_evidence_dropped,
        "affected_sections": [
            item["section_id"] for item in section_meta if item.get("_matched_dropped")
        ],
        "by_section": by_section,
        "compact_evidence": compact_evidence,
        "compaction_report": report,
    }


def _required_evidence_matches(
    required_items: list[Any],
    facts: list[dict[str, Any]],
    evidence_items: list[dict[str, Any]],
    material_excerpt: str = "",
) -> list[str]:
    corpus_parts: list[str] = [str(material_excerpt or "")]
    for fact in facts or []:
        corpus_parts.append(str(fact.get("fact_text") or fact.get("fact") or ""))
        corpus_parts.append(str(fact.get("source_excerpt") or ""))
    for item in evidence_items or []:
        corpus_parts.append(str(item.get("claim_summary") or ""))
    corpus = re.sub(r"\s+", "", " ".join(corpus_parts)).lower()
    missing: list[str] = []
    for raw in required_items or []:
        item = str(raw or "").strip()
        if not item:
            continue
        compact = re.sub(r"\s+", "", item).lower()
        if compact and compact in corpus:
            continue
        # 允许较宽松的中文 2-gram 命中（避免表述差异造成误报）
        kws = _keywords([item])
        if kws and any(kw in corpus for kw in kws if len(kw) >= 4):
            continue
        missing.append(item)
    return missing


def build_section_audit(
    ctx: Any,
    *,
    section: dict[str, Any],
    index: int,
    total: int,
    prompt: str,
    stage_audit: dict[str, Any],
    github_sections: dict[str, Any] | None,
    selected_fact_ids: list[str],
    omitted_fact_ids: list[str] | None = None,
    selected_facts: list[dict[str, Any]] | None = None,
    selected_evidence_items: list[dict[str, Any]] | None = None,
    material_excerpt: str = "",
    github_collection: dict[str, Any] | None = None,
    mode: str = "",
    source_evidence: list[dict[str, Any]] | None = None,
    source_evidence_omitted_ids: list[str] | None = None,
    source_evidence_omitted_paths: list[str] | None = None,
    source_evidence_unavailable_ids: list[str] | None = None,
    source_evidence_unavailable_paths: list[str] | None = None,
    source_evidence_budget: int | None = None,
    source_evidence_chars: int | None = None,
) -> dict[str, Any]:
    """构造写作阶段单章审计（实际注入/省略的文件、证据、事实与完整性判定）。"""
    section_id = str(section.get("section_id") or f"section-{index}")
    section_title = str(section.get("title") or section_id)
    gh_info = (github_sections or {}).get("by_section", {}).get(section_id, {})
    selected_file_paths = list(gh_info.get("selected_file_paths") or [])
    excerpt_file_paths = list(gh_info.get("excerpt_file_paths") or [])
    selected_evidence_ids = list(gh_info.get("selected_evidence_ids") or [])
    omitted_file_paths = list(gh_info.get("omitted_file_paths") or [])
    omitted_evidence_ids = list(gh_info.get("omitted_evidence_ids") or [])
    omitted_fact_ids = [str(fid) for fid in (omitted_fact_ids or []) if str(fid)]
    selected_fact_ids = [str(fid) for fid in (selected_fact_ids or []) if str(fid)]

    # 章节实际注入的源码摘录（与文件索引 selected_file_paths/selected_evidence_ids 分开记录：
    # 文件索引保留 ≠ 源码已注入）。injected 是真正进入 Prompt 的摘录，
    # omitted/unavailable 是未注入的候选，绝不当作模型已阅读。
    injected_source = [dict(item) for item in (source_evidence or []) if isinstance(item, dict)]
    source_evidence_ids = _dedupe_strings(item.get("evidence_id") for item in injected_source)
    source_evidence_paths = _dedupe_strings(item.get("path") for item in injected_source)
    source_omitted_ids = [str(eid) for eid in (source_evidence_omitted_ids or []) if str(eid)]
    source_omitted_paths = _dedupe_strings(source_evidence_omitted_paths or [])
    source_unavailable_ids = [str(eid) for eid in (source_evidence_unavailable_ids or []) if str(eid)]
    source_unavailable_paths = _dedupe_strings(source_evidence_unavailable_paths or [])
    source_budget = int(source_evidence_budget or 0)
    source_chars = int(source_evidence_chars or 0)

    # 章节匹配到的证据详情（用于 required_evidence 校验）
    compact_evidence = (github_sections or {}).get("compact_evidence") or {}
    matched_evidence_items = [
        compact_evidence[eid] for eid in selected_evidence_ids if eid in compact_evidence
    ]
    if selected_evidence_items:
        matched_evidence_items = list(selected_evidence_items)

    readme_only = bool((github_collection or {}).get("readme_only"))
    has_source_code = bool((github_collection or {}).get("has_source_code"))
    collection_present = bool(github_collection)
    if not collection_present:
        readme_only = False

    missing_required = _required_evidence_matches(
        list(section.get("required_evidence") or []),
        list(selected_facts or []),
        matched_evidence_items,
        material_excerpt,
    )
    missing_evidence = bool(
        (not selected_fact_ids and not selected_evidence_ids)
        or (missing_required and not selected_fact_ids and not matched_evidence_items)
    )
    # 明确要求了证据但章节中完全找不到对应内容，且没有任何事实可得 → 缺失证据
    if missing_required and not selected_fact_ids and not selected_evidence_ids:
        missing_evidence = True

    affected_by_dropped = bool(gh_info.get("affected_by_dropped_evidence"))
    if gh_info.get("effects_all_sections") and github_sections:
        affected_by_dropped = bool(github_sections.get("important_evidence_dropped"))

    incomplete_reasons: list[str] = []
    warnings: list[str] = []
    if readme_only:
        incomplete_reasons.append("readme_only")
        warnings.append(README_ONLY_NOTICE)
    if missing_evidence:
        incomplete_reasons.append("missing_evidence")
        warnings.append(
            f"章节「{section_title}」缺少可用事实/证据支撑（未标记为证据完整）"
        )
    if omitted_fact_ids:
        incomplete_reasons.append("facts_omitted_by_budget")
        warnings.append(
            f"章节「{section_title}」事实清单因上下文预算省略 {len(omitted_fact_ids)} 条，"
            "该章节未标记为证据完整"
        )
    if affected_by_dropped:
        incomplete_reasons.append("important_evidence_dropped")
        warnings.append(
            f"章节「{section_title}」有重要证据因上下文预算被省略"
            f"（省略文件 {len(omitted_file_paths)} 个、证据 {len(omitted_evidence_ids)} 条），"
            "该章节未标记为证据完整"
        )
    if source_omitted_ids or source_omitted_paths:
        incomplete_reasons.append("source_evidence_omitted_by_budget")
        warnings.append(
            f"章节「{section_title}」有 {len(source_omitted_ids) or len(source_omitted_paths)} 条"
            "相关源码证据因源码摘录预算未注入（未标记为证据完整）"
        )
    if source_unavailable_ids or source_unavailable_paths:
        incomplete_reasons.append("source_evidence_unavailable")
        warnings.append(
            f"章节「{section_title}」有 {len(source_unavailable_ids) or len(source_unavailable_paths)} 条"
            "相关源码证据缺少正文，未注入 Prompt（未标记为证据完整）"
        )
    # 保留 stage 级截断告警（选择/压缩）供章节展开查看
    stage_warnings = [str(w) for w in (stage_audit.get("warnings") or [])]
    if (
        stage_audit.get("truncated")
        and not omitted_fact_ids
        and not affected_by_dropped
        and not source_omitted_ids
        and not source_unavailable_ids
    ):
        # 只有其它截断（如素材段落），同样标记不完整，避免静默漏证据
        material_truncation_kinds = ("material_blocks", "chars", "material_chunks")
        if any(
            item.get("kind") in material_truncation_kinds
            for item in stage_audit.get("omitted_items") or []
        ):
            incomplete_reasons.append("material_truncated")
            warnings.append(
                f"章节「{section_title}」素材因上下文预算被截断（未标记为证据完整）"
            )

    evidence_complete = not incomplete_reasons
    section_audit: dict[str, Any] = {
        "section_id": section_id,
        "section_title": section_title,
        "section_index": index,
        "section_total": total,
        "selected_file_paths": selected_file_paths,
        "selected_evidence_ids": selected_evidence_ids,
        "selected_fact_ids": selected_fact_ids,
        "omitted_file_paths": omitted_file_paths,
        "omitted_evidence_ids": omitted_evidence_ids,
        "omitted_fact_ids": omitted_fact_ids,
        "selected_file_count": len(selected_file_paths),
        "selected_evidence_count": len(selected_evidence_ids),
        "selected_fact_count": len(selected_fact_ids),
        "prompt_file_count": len(excerpt_file_paths),
        "omitted_file_count": len(omitted_file_paths),
        "omitted_evidence_count": len(omitted_evidence_ids),
        "omitted_fact_count": len(omitted_fact_ids),
        "source_evidence_ids": source_evidence_ids,
        "source_evidence_paths": source_evidence_paths,
        "source_evidence_excerpts": injected_source,
        "source_evidence_omitted_ids": source_omitted_ids,
        "source_evidence_omitted_paths": source_omitted_paths,
        "source_evidence_unavailable_ids": source_unavailable_ids,
        "source_evidence_unavailable_paths": source_unavailable_paths,
        "source_evidence_budget": source_budget,
        "source_evidence_chars": source_chars,
        "source_excerpt_count": len(injected_source),
        "evidence_complete": evidence_complete,
        "incomplete_reasons": incomplete_reasons,
        "readme_only": readme_only,
        "has_source_code": has_source_code,
        "missing_evidence": missing_evidence,
        "missing_required_evidence": missing_required,
        "affected_by_dropped_evidence": affected_by_dropped,
        "warnings": _dedupe_strings([*warnings, *stage_warnings]),
        "stage_warnings": stage_warnings,
        "prompt_chars": len(prompt or ""),
        "input_budget": stage_audit.get("input_budget"),
        "actual_input_tokens": stage_audit.get("actual_input_tokens"),
        "context_usage": stage_audit.get("context_usage"),
        "truncated": bool(
            stage_audit.get("truncated")
            or omitted_fact_ids
            or affected_by_dropped
            or source_omitted_ids
            or source_unavailable_ids
        ),
        "over_budget": bool(stage_audit.get("over_budget")),
        "mode": mode or getattr(ctx, "mode", ""),
        "call_status": "SUCCESS",
    }
    if readme_only:
        section_audit["readme_notice"] = README_ONLY_NOTICE
    return section_audit


# ---------------------------------------------------------------------------
# Run 级聚合
# ---------------------------------------------------------------------------


def _audit_from_row(row: dict[str, Any]) -> dict[str, Any] | None:
    output = row.get("output")
    if not isinstance(output, dict):
        return None
    audit = output.get("context_audit")
    if not isinstance(audit, dict):
        return None
    result = dict(audit)
    result["attempt"] = row.get("attempt")
    result["call_index"] = row.get("call_index")
    result["call_status"] = row.get("status")
    result["error_code"] = row.get("error_code") or ""
    result["item_key"] = str(audit.get("item_key") or row.get("item_key") or "")
    return result


def _section_audit_from_row(row: dict[str, Any]) -> dict[str, Any] | None:
    output = row.get("output")
    if not isinstance(output, dict):
        return None
    audit = output.get("section_audit")
    if not isinstance(audit, dict):
        return None
    result = dict(audit)
    status = str(row.get("status") or "")
    result["call_status"] = status or result.get("call_status") or "SUCCESS"
    result["attempt"] = row.get("attempt")
    result["error_code"] = row.get("error_code") or ""
    if result["call_status"] != "SUCCESS":
        result["evidence_complete"] = False
        reasons = list(result.get("incomplete_reasons") or [])
        if "section_call_failed" not in reasons:
            reasons.append("section_call_failed")
        result["incomplete_reasons"] = reasons
        failed_msg = f"章节「{result.get('section_title') or result.get('section_id')}」写作调用失败（未标记为证据完整）"
        result["warnings"] = _dedupe_strings([*(result.get("warnings") or []), failed_msg])
    return result


def _detect_cited_files(content: str, collected_files: list[str]) -> list[str]:
    if not content:
        return []
    text = str(content)
    basenames: dict[str, list[str]] = {}
    for path in collected_files:
        base = PurePosixPath(path).name
        basenames.setdefault(base, []).append(path)
    cited: list[str] = []
    for path in collected_files:
        if path in text:
            cited.append(path)
            continue
        base = PurePosixPath(path).name
        if base and base in text and len(basenames.get(base) or []) == 1:
            cited.append(path)
    return _dedupe_strings(cited)


def _stage_github_stats(
    audits: list[dict[str, Any]],
    collected_files: list[str],
) -> dict[str, Any]:
    selected: list[str] = []
    excerpts: list[str] = []
    dropped: list[str] = []
    for audit in audits:
        selected.extend(audit.get("included_file_paths") or [])
        excerpts.extend(audit.get("excerpt_file_paths") or [])
        dropped.extend(audit.get("dropped_file_paths") or [])
        for item in audit.get("omitted_items") or []:
            if item.get("kind") == "file" and item.get("path"):
                dropped.append(str(item["path"]))
    selected = _dedupe_strings(selected)
    excerpts = _dedupe_strings(excerpts)
    collected_set = set(collected_files)
    selected_in_collection = [p for p in selected if not collected_set or p in collected_set]
    prompt_in_collection = [p for p in excerpts if not collected_set or p in collected_set]
    excluded = [p for p in collected_files if p not in set(selected_in_collection)]
    return {
        "selected_files": selected_in_collection,
        "selected_count": len(selected_in_collection),
        "prompt_files": prompt_in_collection,
        "prompt_count": len(prompt_in_collection),
        "excluded_files": excluded,
        "excluded_count": len(excluded),
        "excluded_by_budget_files": _dedupe_strings(dropped),
        "excluded_by_budget_count": len(_dedupe_strings(dropped)),
    }


def build_run_context_diagnostics(
    run_item: dict[str, Any],
    stage_rows: list[dict[str, Any]],
    sources: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """从 run 详情数据与 StageRun 输出聚合上下文诊断（兼容旧 run：无审计时返回空结构）。"""
    stage_outputs = run_item.get("stage_outputs") or {}
    outputs = stage_outputs if isinstance(stage_outputs, dict) else {}
    rows = [row for row in (stage_rows or []) if isinstance(row, dict)]

    # 最新一次调用（按 (stage_key, item_key) 去重，取最后出现的行）作为阶段审计
    latest_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    ordered_keys: list[tuple[str, str]] = []
    section_audits_by_id: dict[str, dict[str, Any]] = {}
    section_order: list[str] = []
    for row in rows:
        audit = _audit_from_row(row)
        if audit is not None:
            key = (str(audit.get("stage_key") or ""), str(audit.get("item_key") or ""))
            if key not in latest_by_key:
                ordered_keys.append(key)
            latest_by_key[key] = audit
        section_audit = _section_audit_from_row(row)
        if section_audit is not None:
            sid = str(section_audit.get("section_id") or "")
            if sid:
                if sid not in section_audits_by_id:
                    section_order.append(sid)
                section_audits_by_id[sid] = section_audit

    stage_audits = [latest_by_key[key] for key in ordered_keys]
    # 兜底：若 stage_rows 无审计（旧 run / 直接调用），尝试从 writing 输出读取快照
    if not stage_audits:
        writing_output = outputs.get("writing") if isinstance(outputs.get("writing"), dict) else {}
        for audit in writing_output.get("context_audits") or []:
            if isinstance(audit, dict):
                stage_audits.append({**audit, "call_status": "SUCCESS"})
        for audit in writing_output.get("section_audits") or []:
            if isinstance(audit, dict) and audit.get("section_id"):
                section_audits_by_id[str(audit["section_id"])] = dict(audit)
                section_order.append(str(audit["section_id"]))

    # GitHub 采集概览：优先 source_analysis 输出，其次任意审计携带的 collection
    collection: dict[str, Any] | None = None
    source_analysis = outputs.get("source_analysis") if isinstance(outputs.get("source_analysis"), dict) else {}
    if isinstance(source_analysis.get("github_collection"), dict):
        collection = source_analysis["github_collection"]
    if collection is None:
        for audit in stage_audits:
            if isinstance(audit.get("github_collection"), dict):
                collection = audit["github_collection"]
                break
    if collection is None:
        # 旧 run：从 sources metadata/analysis 兜底（get_run 只暴露 has_analysis；仍然诚实置空）
        collection = None
    github_collection = collection or {
        "collected_files": [],
        "collected_files_count": 0,
        "collected_evidence_ids": [],
        "collected_evidence_count": 0,
        "collected_evidence_paths": [],
        "collected_sections": [],
        "has_source_code": False,
        "has_readme": False,
        "readme_only": False,
        "attempted_files": 0,
        "success_rate": 0.0,
        "budget_allocation": {},
        "truncated_files": [],
        "empty_files": [],
        "skipped_files": [],
        "skipped_files_count": 0,
        "important_evidence": [],
    }
    collected_files = list(github_collection.get("collected_files") or [])

    writing_audits = [a for a in stage_audits if a.get("stage_key") == "writing"]
    understand_audits = [a for a in stage_audits if a.get("stage_key") == "understand"]
    all_audits = stage_audits
    writing_stats = _stage_github_stats(writing_audits, collected_files)
    understand_stats = _stage_github_stats(understand_audits, collected_files)
    all_stats = _stage_github_stats(all_audits, collected_files)
    # 写作阶段未运行（如早期失败）：采集概览仍展示已注入情况，但写作入选为空
    writing_selected = writing_stats["selected_files"]
    if not writing_audits and section_audits_by_id:
        writing_selected = _dedupe_strings(
            path
            for audit in section_audits_by_id.values()
            for path in (audit.get("selected_file_paths") or [])
            if not collected_files or path in set(collected_files)
        )

    final_content = ""
    for key in ("final_validation", "deai", "article_assembly"):
        value = outputs.get(key)
        if isinstance(value, dict) and value.get("content"):
            final_content = str(value.get("content"))
            break
    if not final_content and isinstance(outputs.get("writing"), dict):
        written = outputs["writing"].get("sections") or []
        final_content = "\n\n".join(
            str(section.get("content") or "") for section in written if isinstance(section, dict)
        )
    cited_files = _detect_cited_files(final_content, collected_files)
    writing_excerpt = writing_stats["prompt_files"]
    if not writing_audits and section_audits_by_id:
        writing_excerpt = _dedupe_strings(
            path
            for audit in section_audits_by_id.values()
            for path in (audit.get("selected_file_paths") or [])
            if not collected_files or path in set(collected_files)
        )
    excluded_files = (
        [p for p in collected_files if p not in set(writing_selected)]
        if writing_selected
        else list(writing_stats["excluded_files"])
    )
    excluded_evidence = _dedupe_strings(
        eid for audit in writing_audits for eid in (audit.get("dropped_evidence_ids") or [])
    )
    dropped_file_candidates = set(writing_stats["excluded_by_budget_files"])
    excluded_by_budget_files = [
        path for path in excluded_files if path in dropped_file_candidates
    ]
    if not excluded_by_budget_files and not writing_audits and dropped_file_candidates:
        excluded_by_budget_files = [
            path for path in collected_files if path in dropped_file_candidates
        ]

    github_overview = {
        "collected_files": collected_files,
        "collected_files_count": len(collected_files or []) or int(github_collection.get("collected_files_count") or 0),
        "collected_evidence_count": int(github_collection.get("collected_evidence_count") or 0),
        "has_source_code": bool(github_collection.get("has_source_code")),
        "has_readme": bool(github_collection.get("has_readme")),
        "readme_only": bool(github_collection.get("readme_only")),
        "selected_files": writing_selected,
        "selected_files_count": len(writing_selected),
        "writing_files": writing_selected,
        "writing_files_count": len(writing_selected),
        "prompt_files": writing_excerpt,
        "prompt_files_count": len(writing_excerpt),
        "excluded_files": excluded_files,
        "excluded_files_count": len(excluded_files),
        "excluded_by_budget_files": excluded_by_budget_files,
        "excluded_by_budget_count": len(excluded_by_budget_files),
        "excluded_evidence_ids": excluded_evidence,
        "excluded_evidence_count": len(excluded_evidence),
        "cited_files": cited_files,
        "cited_files_count": len(cited_files),
        "understand": understand_stats,
        "writing": {
            "selected_files": writing_selected,
            "selected_count": len(writing_selected),
            "prompt_files": writing_excerpt,
            "prompt_count": len(writing_excerpt),
            "excluded_files": excluded_files,
            "excluded_count": len(excluded_files),
        },
        "all_prompt_files": all_stats["prompt_files"],
        "all_prompt_files_count": all_stats["prompt_count"],
        # ---- Task 4 采集质量诊断 ----
        "attempted_files": int(github_collection.get("attempted_files") or 0),
        "collection_success_rate": github_collection.get("success_rate", 0.0),
        "budget_allocation": github_collection.get("budget_allocation") or {},
        "truncated_files": list(github_collection.get("truncated_files") or []),
        "empty_files": list(github_collection.get("empty_files") or []),
        "skipped_files": list(github_collection.get("skipped_files") or []),
        "skipped_files_count": int(github_collection.get("skipped_files_count") or 0),
        "writing_used_source_files": [
            path for path in writing_excerpt
            if _is_source_code_file(path)
        ],
        "unused_important_evidence": _unused_important_evidence(
            github_collection.get("important_evidence") or [],
            used_paths=set(writing_excerpt) | set(cited_files),
        ),
        "funnel": [
            {
                "key": "collected",
                "label": "采集文件",
                "count": len(collected_files)
                or int(github_collection.get("collected_files_count") or 0),
            },
            {"key": "selected", "label": "写作入选", "count": len(writing_selected)},
            {"key": "prompt", "label": "Prompt 包含源码摘录", "count": len(writing_excerpt)},
            {"key": "cited", "label": "模型引用", "count": len(cited_files)},
        ],
    }

    # ---- 章节审计：按大纲补齐未开始章节，保证不会把未完成章节标为证据完整 ----
    outline = outputs.get("outline") if isinstance(outputs.get("outline"), dict) else {}
    outline_sections = outline.get("sections") if isinstance(outline.get("sections"), list) else []
    section_audits: list[dict[str, Any]] = []
    for idx, section in enumerate(outline_sections, start=1):
        if not isinstance(section, dict):
            continue
        sid = str(section.get("section_id") or f"section-{idx}")
        title = str(section.get("title") or sid)
        existing = section_audits_by_id.get(sid)
        if existing is not None:
            audit = dict(existing)
            audit["section_title"] = audit.get("section_title") or title
            audit["selected_file_paths"] = list(audit.get("selected_file_paths") or [])
            audit["selected_evidence_ids"] = list(audit.get("selected_evidence_ids") or [])
            audit["selected_fact_ids"] = list(audit.get("selected_fact_ids") or [])
            audit["omitted_file_paths"] = list(audit.get("omitted_file_paths") or [])
            audit["omitted_evidence_ids"] = list(audit.get("omitted_evidence_ids") or [])
            audit["source_evidence_ids"] = list(audit.get("source_evidence_ids") or [])
            audit["source_evidence_paths"] = list(audit.get("source_evidence_paths") or [])
            audit["source_evidence_excerpts"] = list(audit.get("source_evidence_excerpts") or [])
            audit["source_evidence_omitted_ids"] = list(audit.get("source_evidence_omitted_ids") or [])
            audit["source_evidence_omitted_paths"] = list(audit.get("source_evidence_omitted_paths") or [])
            audit["source_evidence_unavailable_ids"] = list(audit.get("source_evidence_unavailable_ids") or [])
            audit["source_evidence_unavailable_paths"] = list(audit.get("source_evidence_unavailable_paths") or [])
            audit.setdefault("selected_file_count", len(audit["selected_file_paths"]))
            audit.setdefault("selected_evidence_count", len(audit["selected_evidence_ids"]))
            audit.setdefault("selected_fact_count", len(audit["selected_fact_ids"]))
            audit.setdefault("source_excerpt_count", len(audit["source_evidence_ids"]))
            audit.setdefault("source_evidence_budget", int(audit.get("source_evidence_budget") or 0))
            audit.setdefault("source_evidence_chars", int(audit.get("source_evidence_chars") or 0))
            audit.setdefault("call_status", "SUCCESS")
            audit["warnings"] = list(audit.get("warnings") or [])
            audit["incomplete_reasons"] = list(audit.get("incomplete_reasons") or [])
            section_audits.append(audit)
        elif sid in {str(k) for k in section_audits_by_id}:
            continue
        else:
            pending_warning = f"章节「{title}」尚未完成写作（未标记为证据完整）"
            stub = {
                "section_id": sid,
                "section_title": title,
                "section_index": idx,
                "section_total": len(outline_sections),
                "selected_file_paths": [],
                "selected_evidence_ids": [],
                "selected_fact_ids": [],
                "omitted_file_paths": [],
                "omitted_evidence_ids": [],
                "omitted_fact_ids": [],
                "selected_file_count": 0,
                "selected_evidence_count": 0,
                "selected_fact_count": 0,
                "prompt_file_count": 0,
                "omitted_file_count": 0,
                "omitted_evidence_count": 0,
                "omitted_fact_count": 0,
                "source_evidence_ids": [],
                "source_evidence_paths": [],
                "source_evidence_excerpts": [],
                "source_evidence_omitted_ids": [],
                "source_evidence_omitted_paths": [],
                "source_evidence_unavailable_ids": [],
                "source_evidence_unavailable_paths": [],
                "source_evidence_budget": 0,
                "source_evidence_chars": 0,
                "source_excerpt_count": 0,
                "evidence_complete": False,
                "incomplete_reasons": ["not_started"],
                "readme_only": False,
                "has_source_code": bool(github_collection.get("has_source_code")),
                "missing_evidence": True,
                "missing_required_evidence": [],
                "affected_by_dropped_evidence": False,
                "warnings": [pending_warning],
                "stage_warnings": [],
                "call_status": "NOT_STARTED",
            }
            section_audits.append(stub)
    # 若没有大纲（早期失败）：保留已有章节审计
    if not outline_sections:
        for sid in section_order:
            audit = section_audits_by_id.get(sid)
            if audit is not None:
                section_audits.append(dict(audit))

    # 若某些已执行的章节不在大纲顺序里（大纲修改前旧审计），追加在后
    seen_section_ids = {str(item.get("section_id")) for item in section_audits}
    for sid, audit in section_audits_by_id.items():
        if sid not in seen_section_ids:
            section_audits.append(dict(audit))

    readme_only_sections = [s for s in section_audits if s.get("readme_only") and s.get("call_status") == "SUCCESS"]
    readme_only_overview = bool(github_collection.get("readme_only"))

    # ---- 章节级源码证据概览：实际进入 Prompt 的摘录（与文件索引分别记录） ----
    injected_ids: list[str] = []
    injected_paths: list[str] = []
    omitted_ids: list[str] = []
    omitted_paths: list[str] = []
    unavailable_ids: list[str] = []
    unavailable_paths: list[str] = []
    excerpt_chars = 0
    per_section: list[dict[str, Any]] = []
    for audit in section_audits:
        sec_ids = [str(i) for i in (audit.get("source_evidence_ids") or []) if str(i)]
        sec_paths = [str(p) for p in (audit.get("source_evidence_paths") or []) if str(p)]
        sec_omitted_ids = [str(i) for i in (audit.get("source_evidence_omitted_ids") or []) if str(i)]
        sec_omitted_paths = [str(p) for p in (audit.get("source_evidence_omitted_paths") or []) if str(p)]
        sec_unavail_ids = [str(i) for i in (audit.get("source_evidence_unavailable_ids") or []) if str(i)]
        sec_unavail_paths = [str(p) for p in (audit.get("source_evidence_unavailable_paths") or []) if str(p)]
        injected_ids.extend(sec_ids)
        injected_paths.extend(sec_paths)
        omitted_ids.extend(sec_omitted_ids)
        omitted_paths.extend(sec_omitted_paths)
        unavailable_ids.extend(sec_unavail_ids)
        unavailable_paths.extend(sec_unavail_paths)
        excerpt_chars += int(audit.get("source_evidence_chars") or 0)
        candidate_total = len(sec_ids) + len(sec_omitted_ids) + len(sec_unavail_ids)
        per_section.append(
            {
                "section_id": audit.get("section_id"),
                "section_title": audit.get("section_title"),
                "injected_evidence_ids": sec_ids,
                "injected_file_paths": sec_paths,
                "omitted_evidence_ids": sec_omitted_ids,
                "omitted_file_paths": sec_omitted_paths,
                "unavailable_evidence_ids": sec_unavail_ids,
                "unavailable_file_paths": sec_unavail_paths,
                "source_evidence_budget": int(audit.get("source_evidence_budget") or 0),
                "source_evidence_chars": int(audit.get("source_evidence_chars") or 0),
                # 每章证据覆盖率：已注入 / (已注入 + 预算省略 + 无正文)
                "evidence_coverage": round(len(sec_ids) / candidate_total, 4) if candidate_total else 0.0,
                "evidence_complete": bool(audit.get("evidence_complete")),
                "readme_only": bool(audit.get("readme_only")),
            }
        )
    source_evidence_overview = {
        "injected_evidence_ids": _dedupe_strings(injected_ids),
        "injected_file_paths": _dedupe_strings(injected_paths),
        "injected_file_count": len(_dedupe_strings(injected_paths)),
        "injected_excerpt_count": len(_dedupe_strings(injected_ids)),
        "omitted_evidence_ids": _dedupe_strings(omitted_ids),
        "omitted_file_paths": _dedupe_strings(omitted_paths),
        "omitted_excerpt_count": len(_dedupe_strings(omitted_ids)),
        "unavailable_evidence_ids": _dedupe_strings(unavailable_ids),
        "unavailable_file_paths": _dedupe_strings(unavailable_paths),
        "total_excerpt_chars": excerpt_chars,
        "sections": per_section,
    }

    # ---- 阶段汇总 / 预算使用 ----
    grouped: dict[str, list[dict[str, Any]]] = {}
    for audit in stage_audits:
        grouped.setdefault(str(audit.get("stage_key") or ""), []).append(audit)
    stage_keys = [key for key in STAGE_ORDER if key in grouped] + [
        key for key in grouped if key not in STAGE_ORDER
    ]
    stage_summaries: list[dict[str, Any]] = []
    for stage_key in stage_keys:
        audits = grouped[stage_key]
        input_budget = sum(int(a.get("input_budget") or 0) for a in audits)
        actual_chars = sum(int(a.get("actual_input_chars") or 0) for a in audits)
        actual_tokens = sum(int(a.get("actual_input_tokens") or 0) for a in audits)
        omitted_counts = [
            len([item for item in (a.get("omitted_items") or []) if item.get("kind") not in ("budget_exceeded",)])
            for a in audits
        ]
        truncated_calls = sum(1 for a in audits if a.get("truncated"))
        over_budget = any(a.get("over_budget") for a in audits)
        truncation_count = sum(omitted_counts) + sum(
            1 for a in audits if a.get("over_budget") and not a.get("omitted_items")
        )
        models = _dedupe_strings(a.get("model") for a in audits)
        summary = {
            "stage_key": stage_key,
            "calls": len(audits),
            "models": models,
            "model": models[-1] if models else "",
            "input_budget": input_budget,
            "actual_input_chars": actual_chars,
            "actual_input_tokens": actual_tokens,
            "context_usage": round(actual_chars / input_budget, 4) if input_budget > 0 else 0.0,
            "source_count": max((int(a.get("source_count") or 0) for a in audits), default=0),
            "file_count": max((int(a.get("file_count") or 0) for a in audits), default=0),
            "evidence_count": max((int(a.get("evidence_count") or 0) for a in audits), default=0),
            "fact_count": sum(int(a.get("fact_count") or 0) for a in audits),
            "truncated": bool(truncated_calls),
            "truncated_calls": truncated_calls,
            "over_budget": over_budget,
            "truncation_count": truncation_count,
            "omitted_item_count": sum(len(a.get("omitted_items") or []) for a in audits),
            "warnings": _dedupe_strings(w for a in audits for w in (a.get("warnings") or [])),
        }
        stage_summaries.append(summary)

    total_budget = sum(item["input_budget"] for item in stage_summaries)
    total_chars = sum(item["actual_input_chars"] for item in stage_summaries)
    total_tokens = sum(item["actual_input_tokens"] for item in stage_summaries)
    total_truncations = sum(item["truncation_count"] for item in stage_summaries)
    budget_usage = {
        "stages": stage_summaries,
        "totals": {
            "calls": len(stage_audits),
            "input_budget": total_budget,
            "actual_input_chars": total_chars,
            "actual_input_tokens": total_tokens,
            "context_usage": round(total_chars / total_budget, 4) if total_budget > 0 else 0.0,
            "truncation_count": total_truncations,
            "truncated_calls": sum(item["truncated_calls"] for item in stage_summaries),
            "over_budget": any(item["over_budget"] for item in stage_summaries),
            "truncated": any(item["truncated"] for item in stage_summaries),
        },
    }

    # ---- 截断明细（跨调用去重，保留阶段/章节定位） ----
    truncations: list[dict[str, Any]] = []
    seen_trunc: set[tuple[Any, ...]] = set()
    for audit in stage_audits:
        for item in audit.get("omitted_items") or []:
            if not isinstance(item, dict):
                continue
            key = (
                audit.get("stage_key"),
                item.get("kind"),
                item.get("id") or item.get("path") or item.get("section_id") or item.get("label"),
                item.get("count"),
            )
            if key in seen_trunc:
                continue
            seen_trunc.add(key)
            truncations.append(
                {
                    **item,
                    "stage_key": audit.get("stage_key"),
                    "item_key": audit.get("item_key") or "",
                    "model": audit.get("model") or "",
                }
            )

    # ---- 告警 / 异常（明确影响章节，不假装证据完整） ----
    diagnostics_warnings: list[dict[str, Any]] = []
    dropped_sections = [
        s
        for s in section_audits
        if s.get("affected_by_dropped_evidence")
        or "important_evidence_dropped" in (s.get("incomplete_reasons") or [])
        or s.get("omitted_file_paths")
        or s.get("omitted_evidence_ids")
    ]
    if dropped_sections or excluded_evidence:
        titles = [
            str(s.get("section_title") or s.get("section_id"))
            for s in dropped_sections
        ] or [str(s.get("section_title") or s.get("section_id")) for s in section_audits]
        diagnostics_warnings.append(
            {
                "kind": "evidence_dropped",
                "severity": "warning",
                "message": (
                    "重要证据因上下文预算被省略，影响章节："
                    f"{'、'.join(titles[:8]) or '全文'}；相关章节未标记为证据完整"
                ),
                "affected_sections": [
                    str(s.get("section_id")) for s in section_audits
                ] if not dropped_sections else [str(s.get("section_id")) for s in dropped_sections],
                "affected_section_titles": titles,
            }
        )
    missing_sections = [
        s for s in section_audits if s.get("missing_evidence") and s.get("call_status") == "SUCCESS"
    ]
    if missing_sections:
        titles = [str(s.get("section_title") or s.get("section_id")) for s in missing_sections]
        diagnostics_warnings.append(
            {
                "kind": "missing_evidence",
                "severity": "warning",
                "message": f"以下章节缺少可用事实/证据支撑：{'、'.join(titles)}；未标记为证据完整",
                "affected_sections": [str(s.get("section_id")) for s in missing_sections],
                "affected_section_titles": titles,
            }
        )
    if readme_only_overview or readme_only_sections:
        titles = [str(s.get("section_title") or s.get("section_id")) for s in readme_only_sections]
        diagnostics_warnings.append(
            {
                "kind": "readme_only",
                "severity": "info",
                "message": README_ONLY_NOTICE,
                "affected_sections": [str(s.get("section_id")) for s in readme_only_sections],
                "affected_section_titles": titles,
            }
        )
    incomplete_sections = [
        s
        for s in section_audits
        if s.get("call_status") != "SUCCESS" and s.get("call_status") != "NOT_STARTED"
    ]
    pending_sections = [s for s in section_audits if s.get("call_status") == "NOT_STARTED"]
    if incomplete_sections or pending_sections:
        titles = [
            str(s.get("section_title") or s.get("section_id"))
            for s in [*incomplete_sections, *pending_sections]
        ]
        diagnostics_warnings.append(
            {
                "kind": "section_incomplete",
                "severity": "warning",
                "message": f"以下章节写作未完成或调用失败：{'、'.join(titles)}；未标记为证据完整",
                "affected_sections": [
                    str(s.get("section_id")) for s in [*incomplete_sections, *pending_sections]
                ],
                "affected_section_titles": titles,
            }
        )
    over_stages = [item for item in stage_summaries if item.get("over_budget") or item.get("truncated")]
    if over_stages:
        names = [item["stage_key"] for item in over_stages]
        diagnostics_warnings.append(
            {
                "kind": "over_budget",
                "severity": "warning",
                "message": (
                    f"以下 AI 阶段触发上下文预算/截断：{'、'.join(names)}"
                    f"（共 {total_truncations} 项省略/截断）"
                ),
                "affected_sections": [],
                "affected_section_titles": [],
                "stages": names,
            }
        )
    run_warnings = [str(w) for w in (outputs.get("_warnings") or []) if str(w).strip()]
    # 诊断告警也合并进 run warnings（持久化由 stage 写入；此处用于旧 run/展示兜底）
    evidence_warnings = _dedupe_strings(
        [w["message"] for w in diagnostics_warnings]
        + [w for s in section_audits for w in (s.get("warnings") or [])]
    )

    return {
        "available": bool(stage_audits or section_audits or run_warnings),
        "generated_from": "stage_runs.context_audit",
        "github_overview": github_overview,
        "github_collection": github_collection,
        "source_evidence_overview": source_evidence_overview,
        "stage_audits": stage_audits,
        "stage_summaries": stage_summaries,
        "section_audits": section_audits,
        "budget_usage": budget_usage,
        "truncations": truncations,
        "truncation_count": len(truncations),
        "over_budget": bool(budget_usage["totals"]["over_budget"]),
        "truncated": bool(budget_usage["totals"]["truncated"]),
        "readme_only": readme_only_overview or bool(readme_only_sections),
        "readme_only_notice": README_ONLY_NOTICE,
        "warnings": diagnostics_warnings,
        "evidence_warnings": _dedupe_strings(evidence_warnings),
        "run_warnings": run_warnings,
        "sections_complete": bool(section_audits)
        and all(s.get("evidence_complete") for s in section_audits),
    }


def diagnostics_to_json(diagnostics: dict[str, Any]) -> str:
    return json.dumps(diagnostics, ensure_ascii=False, default=str)
