"""源码研究（source_research）的校验、证据核验与下游注入。

与 `sources/github/research.py` 的分工：
- github/research.py：纯确定性源码解析，产出 7 维研究领域、模块/调用图/README 声称核验、
  基础研究发现和待回答的研究任务；
- 本模块：校验模型对研究任务的回答，逐条核对源码路径/行号/摘录，拒绝无证据或
  伪造证据的“实现结论”，合并为研究报告并生成可注入 Prompt 的简明发现及事实条目。

所有核验都是确定性的；模型只能回答任务，不能修改任务或伪造源码证据。
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any

from mediaflow.sources.github.research import (
    AREA_LABELS,
    build_repository_research,
    build_research_tasks,
    select_research_modules,
)

_SOURCE_EXTS = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs",
    ".java", ".kt", ".kts", ".scala", ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp",
    ".cs", ".rb", ".php", ".swift", ".m", ".mm", ".sh", ".bash", ".zsh", ".sql",
    ".vue", ".svelte", ".dart", ".lua", ".r", ".jl", ".zig",
}
_TEST_MARKERS = re.compile(
    r"\b(test|assert|expect|benchmark|bench|criterion|pytest|unittest|go test|"
    r"describe\(|it\(|assert_eq!)\b|性能测试|基准测试|压测",
    re.I,
)
_BENCH_PATH_MARKERS = ("test", "spec", "bench", "perf")
_CATEGORIES = {"source_implementation", "test_result", "author_inference", "unknown", "readme_claim"}
_CLAIM_STATUSES = {"source_verified", "test_verified", "partial_source_evidence", "readme_only"}
_NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])\d+(?:\.\d+)?(?:%|ms|s|µs|us|ns|MB|GB|KB|x|倍)?")


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _compact(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _is_source_path(path: str) -> bool:
    suffix = PurePosixPath(str(path or "")).suffix.lower()
    return suffix in _SOURCE_EXTS


def _is_test_path(path: str) -> bool:
    lowered = str(path or "").lower()
    parts = PurePosixPath(lowered).parts
    name = parts[-1] if parts else lowered
    return (
        any(part in ("tests", "test", "__tests__", "spec", "e2e") for part in parts[:-1])
        or name.startswith("test_")
        or name.endswith(("_test.py", "_test.go", "_test.rs", ".test.js", ".test.ts", ".spec.ts"))
        or any(marker in name for marker in _BENCH_PATH_MARKERS)
    )


def _line_count(text: str) -> int:
    return max(1, len((text or "").splitlines()))


def _find_excerpt_lines(
    content: str,
    excerpt: str,
    *,
    declared_start: int | None = None,
    declared_end: int | None = None,
) -> tuple[int | None, int | None, bool]:
    """在真实源码中核对摘录；返回 (start, end, found)。行号优先按实际命中修正。"""
    excerpt = str(excerpt or "")
    if not excerpt.strip() or not content:
        return None, None, False
    lines = content.splitlines()
    compact_excerpt = _compact(excerpt)
    if len(compact_excerpt) < 6:
        return None, None, False
    # 先尝试按声明行号范围核对
    if declared_start and 1 <= int(declared_start) <= len(lines):
        start = int(declared_start)
        end = int(declared_end or start)
        end = min(max(end, start), len(lines))
        snippet = "\n".join(lines[start - 1 : end])
        if compact_excerpt in _compact(snippet):
            return start, end, True
    # 再在全文按行查找（兼容模型略微偏移的行号）
    full_compact = _compact(content)
    if compact_excerpt not in full_compact:
        return None, None, False
    # 精确行匹配：找到第一个包含摘录首行的行号
    first_line = next((line.strip() for line in excerpt.splitlines() if line.strip()), "")
    found_start: int | None = None
    if first_line:
        compact_first = _compact(first_line)
        for index, line in enumerate(lines, start=1):
            if compact_first and compact_first in _compact(line):
                found_start = index
                break
    if found_start is None:
        # 退化为按字符位置估算行号
        pos = full_compact.find(compact_excerpt)
        prefix = full_compact[: max(0, pos)]
        found_start = max(1, len(re.findall(r"\S", prefix)) and 1)
    excerpt_lines = max(1, len(excerpt.splitlines()))
    return found_start, min(len(lines), found_start + excerpt_lines - 1), True


def _validate_evidence(
    raw_items: Any,
    files_by_path: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    if not isinstance(raw_items, list):
        return valid, rejected
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        path = str(raw.get("path") or raw.get("file_path") or "").strip()
        excerpt = str(raw.get("excerpt") or raw.get("code") or "").strip()
        if not path or path not in files_by_path:
            rejected.append({"path": path, "reason": "path_not_sampled", "excerpt": excerpt[:120]})
            continue
        content = files_by_path.get(path, "")
        start, end, found = _find_excerpt_lines(
            content,
            excerpt,
            declared_start=_to_int(raw.get("line_start")),
            declared_end=_to_int(raw.get("line_end")),
        )
        if not found or start is None:
            rejected.append({"path": path, "reason": "excerpt_not_in_source", "excerpt": excerpt[:120]})
            continue
        # 摘录必须真的来自源码文件；README/文档不能伪装成源码实现证据
        if not _is_source_path(path) and not _is_test_path(path):
            rejected.append({"path": path, "reason": "not_source_path", "excerpt": excerpt[:120]})
            continue
        symbol = str(raw.get("symbol") or "").strip()
        if symbol:
            lines = content.splitlines()
            nearby = "\n".join(
                lines[max(0, start - 6) : min(len(lines), (end or start) + 6)]
            )
            if symbol not in nearby:
                symbol = ""
        valid.append({
            "path": path,
            "line_start": start,
            "line_end": end or start,
            "symbol": symbol,
            "excerpt": excerpt[:500],
            "evidence_type": "SOURCE_CODE",
            "is_test": _is_test_path(path),
        })
    return valid, rejected


def _to_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _numbers_supported(text: str, evidence_text: str) -> bool:
    """模型回答中的数字/单位必须能在其引用的源码证据中找到，防止顺手编造数据。"""
    numbers = _NUMBER_TOKEN_RE.findall(str(text or ""))
    if not numbers:
        return True
    evidence_compact = str(evidence_text or "")
    return all(number in evidence_compact for number in numbers)


def _text_overlap(a: str, b: str) -> float:
    """轻量 bigram Jaccard，用于拒绝把 README 原句包装成独立发现。"""
    def _grams(text: str) -> set[str]:
        clean = re.sub(r"\s+", "", str(text or "").lower())
        if len(clean) < 2:
            return {clean} if clean else set()
        return {clean[i : i + 2] for i in range(len(clean) - 1)}
    grams_a, grams_b = _grams(a), _grams(b)
    if not grams_a or not grams_b:
        return 0.0
    return len(grams_a & grams_b) / len(grams_a | grams_b)


def _normalize_base_report(analysis: Any, *, topic_text: str = "", readme_text: str = "") -> dict[str, Any]:
    if not isinstance(analysis, dict):
        return {}
    existing = analysis.get("research")
    if isinstance(existing, dict) and existing.get("modules"):
        report = dict(existing)
        modules = [module for module in report.get("modules") or [] if isinstance(module, dict)]
        claims = [claim for claim in report.get("readme_claims") or [] if isinstance(claim, dict)]
        selected = select_research_modules(modules, topic_text, limit=5)
        if selected:
            report["selected_modules"] = [str(module.get("path")) for module in selected]
            report["selected_module_details"] = [
                {
                    "path": module.get("path"),
                    "selection_score": module.get("selection_score"),
                    "selection_reason": module.get("selection_reason"),
                }
                for module in selected
            ]
            report["tasks"] = build_research_tasks(modules, claims, selected, topic_text=topic_text)
        report["topic"] = topic_text or str(report.get("topic") or "")
        return report
    # 旧分析/测试分析没有 research 字段：从 sampling.files 的 sampled 内容兜底构建
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    files = sampling.get("files") if isinstance(sampling.get("files"), list) else []
    sampled = [
        {
            "path": item.get("path"),
            "category": item.get("category") or "source",
            "content": item.get("content") or "",
        }
        for item in files
        if isinstance(item, dict)
    ]
    if not any(str(item.get("content") or "").strip() for item in sampled):
        return {}
    report = build_repository_research(
        repo={
            "full_name": analysis.get("project") or "",
            "language": "",
            "created_at": analysis.get("created_at") or "",
            "pushed_at": analysis.get("pushed_at") or "",
            "open_issues_count": analysis.get("open_issues_count"),
        },
        readme=readme_text or "",
        sampled=sampled,
        topic_text=topic_text,
    )
    return report


def enrich_analysis_with_research(
    analysis: dict[str, Any],
    *,
    topic_text: str = "",
    readme_text: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """返回 (enriched_analysis, deterministic_research_report)，并补齐可核验证据索引。"""
    report = _normalize_base_report(analysis, topic_text=topic_text, readme_text=readme_text)
    if not report:
        return analysis, {}
    enriched = dict(analysis)
    enriched["research"] = report
    existing_index = [
        item for item in (enriched.get("evidence_index") or []) if isinstance(item, dict)
    ]
    seen_keys = {
        (
            str(item.get("path") or ""),
            _to_int(item.get("line_start")),
            _to_int(item.get("line_end")),
            _compact(item.get("excerpt") or ""),
        )
        for item in existing_index
    }
    seen_ids = {str(item.get("evidence_id") or "") for item in existing_index}
    added = 0
    for entry in report.get("evidence_entries") or []:
        if not isinstance(entry, dict):
            continue
        key = (
            str(entry.get("path") or ""),
            _to_int(entry.get("line_start")),
            _to_int(entry.get("line_end")),
            _compact(entry.get("excerpt") or ""),
        )
        if key in seen_keys:
            continue
        evidence_id = str(entry.get("evidence_id") or "")
        if not evidence_id or evidence_id in seen_ids:
            evidence_id = f"src-ev-{len(existing_index) + 1}"
        seen_keys.add(key)
        seen_ids.add(evidence_id)
        existing_index.append({**entry, "evidence_id": evidence_id})
        added += 1
    enriched["evidence_index"] = existing_index
    report["evidence_entries_added"] = added
    return enriched, report


def _files_by_path(analysis: Any) -> dict[str, str]:
    files: dict[str, str] = {}
    if not isinstance(analysis, dict):
        return files
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    for item in sampling.get("files") or []:
        if isinstance(item, dict) and item.get("path"):
            files[str(item["path"])] = str(item.get("content") or item.get("excerpt") or "")
    return files


def _model_prompt_modules(report: dict[str, Any], selected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    modules_by_path = {
        str(module.get("path")): module
        for module in report.get("modules") or []
        if isinstance(module, dict)
    }
    prompt_modules: list[dict[str, Any]] = []
    for item in selected or []:
        path = str(item.get("path") or "")
        module = modules_by_path.get(path) or item
        prompt_modules.append({
            "path": path,
            "language": module.get("language") or "",
            "summary": module.get("summary") or "",
            "symbols": [
                {
                    "name": symbol.get("name"),
                    "kind": symbol.get("kind"),
                    "line_start": symbol.get("line_start"),
                    "line_end": symbol.get("line_end"),
                    "signature": symbol.get("signature"),
                    "calls": symbol.get("calls") or [],
                }
                for symbol in (module.get("symbols") or [])[:18]
            ],
            "imports": module.get("imports") or [],
            "calls": module.get("calls") or [],
            "routes": module.get("routes") or [],
            "hooks": module.get("hooks") or [],
            "tests": module.get("tests") or [],
            "benchmarks": module.get("benchmarks") or [],
            "design_signals": module.get("design_signals") or [],
            "selection_reason": item.get("selection_reason") or "",
            # 给模型的实际源码摘录（带行号）；不是整文件，不靠 README 摘要
            "excerpt": module.get("excerpt") or "",
        })
    return prompt_modules


def build_research_prompt_payload(
    report: dict[str, Any],
    *,
    topic_text: str = "",
    module_char_limit: int = 1600,
) -> dict[str, Any]:
    """构造发给模型的研究任务与动态选择的源码模块（控制在独立预算内）。"""
    modules = [module for module in report.get("modules") or [] if isinstance(module, dict)]
    selected = select_research_modules(modules, topic_text, limit=5)
    if not selected:
        selected = [module for module in modules[:4]]
    prompt_modules = _model_prompt_modules(report, selected)
    for module in prompt_modules:
        excerpt = str(module.get("excerpt") or "")
        if len(excerpt) > module_char_limit:
            module["excerpt"] = excerpt[:module_char_limit] + "\n…（摘录按预算截断）"
    tasks = report.get("tasks") or []
    claims = [
        {
            "claim_id": claim.get("claim_id"),
            "text": claim.get("text"),
            "area": claim.get("area"),
            "verification_status": claim.get("verification_status"),
            "note": claim.get("note"),
        }
        for claim in (report.get("readme_claims") or [])
        if isinstance(claim, dict)
    ]
    deterministic_findings = [
        {
            "finding_id": finding.get("finding_id"),
            "area": finding.get("area"),
            "statement": finding.get("statement"),
            "why_it_matters": finding.get("why_it_matters"),
            "evidence": finding.get("evidence") or [],
        }
        for finding in (report.get("findings") or [])
        if isinstance(finding, dict)
    ]
    return {
        "tasks": tasks,
        "modules": prompt_modules,
        "selected_modules": [module.get("path") for module in prompt_modules],
        "readme_claims": claims,
        "deterministic_findings": deterministic_findings,
        "readme_claim_count": len(claims),
        "source_module_count": len(modules),
    }


def validate_research_output(
    data: Any,
    *,
    base_report: dict[str, Any],
    analysis: Any,
) -> dict[str, Any]:
    """校验模型对研究任务的回答、源码证据与独立发现，输出最终研究报告。"""
    files_by_path = _files_by_path(analysis)
    tasks = [task for task in base_report.get("tasks") or [] if isinstance(task, dict)]
    task_by_id = {str(task.get("task_id")): task for task in tasks}
    data = data if isinstance(data, dict) else {}
    raw_answers = data.get("answers") if isinstance(data.get("answers"), list) else []
    answer_by_task: dict[str, dict] = {}
    rejected_evidence: list[dict[str, Any]] = []
    contradictions: list[dict[str, Any]] = []

    for raw in raw_answers:
        if not isinstance(raw, dict):
            continue
        task_id = str(raw.get("task_id") or raw.get("id") or "").strip()
        if not task_id or task_id not in task_by_id:
            continue
        task = task_by_id[task_id]
        category = str(raw.get("category") or raw.get("claim_category") or "unknown").strip()
        if category not in _CATEGORIES:
            category = "unknown"
        evidence, bad = _validate_evidence(raw.get("evidence"), files_by_path)
        rejected_evidence.extend(bad)
        answer_text = _clean(raw.get("answer") or raw.get("conclusion") or "")
        unknowns: list[str] = []
        if isinstance(raw.get("unknowns"), list):
            unknowns.extend(_clean(item) for item in raw.get("unknowns") if _clean(item))
        valid_source_evidence = [
            item for item in evidence
            if _is_source_path(item["path"]) and not item.get("is_test")
        ]
        test_evidence = [
            item for item in evidence
            if _is_test_path(item["path"]) or _TEST_MARKERS.search(item.get("excerpt") or "")
        ]
        note = ""
        if category in ("source_implementation", "test_result"):
            if category == "source_implementation" and not valid_source_evidence:
                category = "unknown"
                note = "缺少可核验源码证据，已将原回答降级为未知；不得写成已实现"
                unknowns.append(note)
            elif category == "test_result" and not test_evidence:
                if valid_source_evidence:
                    category = "source_implementation"
                    note = "未提供测试/基准文件或测试断言证据，已按源码实现证据处理，不能写成测试验证结果"
                else:
                    category = "unknown"
                    note = "缺少测试/基准证据，已将原回答降级为未知"
                    unknowns.append(note)
            elif not answer_text:
                category = "unknown"
                note = "回答为空，已标记为未知"
                unknowns.append(note)
            elif not _numbers_supported(
                answer_text,
                "\n".join(str(item.get("excerpt") or "") for item in evidence),
            ):
                category = "unknown"
                note = "回答中的数字/单位未能出现在引用的源码证据中，已降级为未知"
                unknowns.append(note)
        elif category == "readme_claim":
            note = "仅 README/文档声称，不作为源码实现证据"
        elif category == "author_inference":
            note = "作者推断，不是源码事实"
        else:
            if not unknowns:
                unknowns.append("证据不足或源码无法确认，保持未知")
        answer_by_task[task_id] = {
            "task_id": task_id,
            "area": task.get("area"),
            "area_label": task.get("area_label") or AREA_LABELS.get(str(task.get("area")), ""),
            "question": task.get("question") or "",
            "answer": answer_text if category != "unknown" else (answer_text or "证据不足，无法回答"),
            "category": category,
            "claim_category": category,
            "confidence": _clamp_confidence(raw.get("confidence")),
            "evidence": evidence[:8],
            "unknowns": list(dict.fromkeys(unknowns)),
            "note": note,
            "evidence_rejected": len(bad),
        }
        if category == "unknown" and answer_text:
            # 保留原回答文本仅作审计线索，明确标注不能用于文章
            answer_by_task[task_id]["rejected_answer"] = answer_text[:500]
            answer_by_task[task_id]["answer"] = "证据不足，无法确认"
        if raw.get("contradicts_readme") or raw.get("readme_claim_mismatch"):
            contradictions.append({
                "task_id": task_id,
                "area": task.get("area"),
                "contradicts_readme": True,
                "note": _clean(raw.get("contradicts_readme") or raw.get("readme_claim_mismatch")),
            })

    # 每个任务必须有一个答案；未回答的任务明确标记 unknown，不假装完成研究
    answers: list[dict[str, Any]] = []
    unknowns: list[str] = []
    for task in tasks:
        task_id = str(task.get("task_id"))
        answer = answer_by_task.get(task_id)
        if answer is None:
            answer = {
                "task_id": task_id,
                "area": task.get("area"),
                "area_label": task.get("area_label") or AREA_LABELS.get(str(task.get("area")), ""),
                "question": task.get("question") or "",
                "answer": "证据不足，无法回答",
                "category": "unknown",
                "claim_category": "unknown",
                "confidence": 0.0,
                "evidence": [],
                "unknowns": ["模型未回答该研究任务，保持未知"],
                "note": "未回答",
                "evidence_rejected": 0,
            }
        answers.append(answer)
        for item in answer.get("unknowns") or []:
            if item and item not in unknowns:
                unknowns.append(str(item))
        task["status"] = "answered" if answer.get("category") not in ("unknown",) else "unknown"
        task["answer_category"] = answer.get("category")
        task["answered_evidence_paths"] = [
            item.get("path") for item in answer.get("evidence") or []
        ]

    # 独立发现：模型发现必须带源码证据、且有独立解释（不是 README 功能复述）
    readme_claim_texts = [
        str(claim.get("text") or "")
        for claim in base_report.get("readme_claims") or []
        if isinstance(claim, dict)
    ]
    findings: list[dict[str, Any]] = []
    finding_seen: set[str] = set()
    rejected_findings: list[dict[str, Any]] = []

    def _add_finding(finding: dict[str, Any]) -> None:
        statement = _clean(finding.get("statement") or "")
        key = statement.lower()
        if not statement or key in finding_seen:
            return
        finding_seen.add(key)
        findings.append(finding)

    # 确定性发现作为基础（来自源码解析/调用链/测试与 README 不一致）
    for finding in base_report.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        _add_finding({
            **finding,
            "origin": finding.get("origin") or "deterministic_source_analysis",
        })

    raw_findings = data.get("findings") if isinstance(data.get("findings"), list) else []
    for raw in raw_findings:
        if not isinstance(raw, dict):
            continue
        statement = _clean(raw.get("statement") or raw.get("finding") or "")
        why = _clean(raw.get("why_it_matters") or raw.get("significance") or "")
        if not statement:
            continue
        evidence, bad = _validate_evidence(raw.get("evidence"), files_by_path)
        rejected_evidence.extend(bad)
        source_evidence = [
            item for item in evidence if _is_source_path(item["path"])
        ]
        if not source_evidence:
            rejected_findings.append({"statement": statement[:160], "reason": "缺少可核验源码证据"})
            continue
        if len(statement) < 12:
            rejected_findings.append({"statement": statement[:160], "reason": "发现过于空泛"})
            continue
        if not why:
            rejected_findings.append({"statement": statement[:160], "reason": "缺少独立解释/意义"})
            continue
        if any(_text_overlap(statement, claim) >= 0.78 for claim in readme_claim_texts):
            rejected_findings.append({"statement": statement[:160], "reason": "只是复述 README 声称"})
            continue
        category = str(raw.get("claim_category") or raw.get("category") or "source_finding")
        if category not in ("source_finding", "source_implementation", "author_inference", "test_result"):
            category = "source_finding"
        _add_finding({
            "finding_id": str(raw.get("finding_id") or f"model-finding-{len(findings) + 1}"),
            "area": str(raw.get("area") or "core_modules"),
            "statement": statement,
            "why_it_matters": why,
            "evidence": source_evidence[:4],
            "confidence": _clamp_confidence(raw.get("confidence") or 0.75),
            "origin": "model_research",
            "claim_category": category,
        })

    # 模型报告的 README 声称不一致需要落入合法 claim，并保守处理
    claim_by_text = {
        _clean(claim.get("text") or "").lower(): claim
        for claim in base_report.get("readme_claims") or []
        if isinstance(claim, dict)
    }
    claim_mismatches: list[dict[str, Any]] = []
    raw_mismatches = data.get("readme_claim_mismatches") if isinstance(data.get("readme_claim_mismatches"), list) else []
    for raw in raw_mismatches:
        if not isinstance(raw, dict):
            continue
        claim_text = _clean(raw.get("claim") or "")
        key = claim_text.lower()
        matched = claim_by_text.get(key)
        if not matched:
            # 允许模型用近似的 claim 文本；不凭空制造 README 声称
            matched = next(
                (
                    claim for claim in base_report.get("readme_claims") or []
                    if isinstance(claim, dict) and claim_text and _text_overlap(claim_text, str(claim.get("text") or "")) >= 0.6
                ),
                None,
            )
        if not matched:
            continue
        verdict = str(raw.get("verdict") or "unverified").strip()
        if verdict not in ("unverified", "partial", "contradicted"):
            verdict = "unverified"
        note = _clean(raw.get("reason") or "")
        if verdict in ("unverified", "contradicted"):
            matched["verification_status"] = "readme_only"
        elif verdict == "partial" and matched.get("verification_status") == "source_verified":
            matched["verification_status"] = "partial_source_evidence"
        matched["model_verdict"] = verdict
        matched["model_note"] = note
        claim_mismatches.append({
            "claim_id": matched.get("claim_id"),
            "claim": matched.get("text"),
            "verdict": verdict,
            "reason": note,
        })

    claims = [claim for claim in base_report.get("readme_claims") or [] if isinstance(claim, dict)]
    unverified_claims = [
        claim for claim in claims if claim.get("verification_status") == "readme_only"
    ]
    partially_verified_claims = [
        claim for claim in claims if claim.get("verification_status") == "partial_source_evidence"
    ]
    for claim in unverified_claims:
        text = f"README 声称「{claim.get('text')}」源码无法完整验证，不能写成已实现"
        if text not in unknowns:
            unknowns.append(text)

    # 领域未知项进入报告级 unknowns
    for area in base_report.get("areas") or []:
        if not isinstance(area, dict):
            continue
        for item in area.get("unknowns") or []:
            if item and item not in unknowns:
                unknowns.append(str(item))
    if contradictions:
        for item in contradictions:
            text = f"模型标注 README 与源码不一致：{item.get('note') or '需人工复核'}"
            if text not in unknowns:
                unknowns.append(text)

    report = {
        **base_report,
        "tasks": tasks,
        "answers": answers,
        "findings": findings,
        "unknowns": list(dict.fromkeys(unknowns)),
        "unverified_readme_claims": unverified_claims,
        "partially_verified_readme_claims": partially_verified_claims,
        "claim_mismatches": claim_mismatches,
        "contradictions": contradictions,
        "model_used": True,
        "validation": {
            "tasks_total": len(tasks),
            "tasks_answered": sum(1 for answer in answers if answer.get("category") != "unknown"),
            "tasks_unknown": sum(1 for answer in answers if answer.get("category") == "unknown"),
            "source_answers": sum(
                1 for answer in answers if answer.get("category") in ("source_implementation", "test_result")
            ),
            "evidence_rejected": len(rejected_evidence),
            "findings_total": len(findings),
            "findings_from_model": sum(1 for finding in findings if finding.get("origin") == "model_research"),
            "findings_rejected": rejected_findings,
            "readme_claims_total": len(claims),
            "readme_claims_unverified": sum(
                1 for claim in claims if claim.get("verification_status") == "readme_only"
            ),
        },
        "rejected_evidence": rejected_evidence[:50],
    }
    return report


def _clamp_confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return round(min(1.0, max(0.0, number)), 2)


def research_report_from_analysis(
    analysis: Any,
    *,
    topic_text: str = "",
    readme_text: str = "",
) -> dict[str, Any]:
    """读取或构造（未修改的）确定性研究报告。"""
    if not isinstance(analysis, dict):
        return {}
    existing = analysis.get("research")
    if isinstance(existing, dict) and existing.get("modules"):
        report = dict(existing)
        modules = [module for module in report.get("modules") or [] if isinstance(module, dict)]
        claims = [claim for claim in report.get("readme_claims") or [] if isinstance(claim, dict)]
        selected = select_research_modules(modules, topic_text, limit=5)
        if selected:
            report["selected_modules"] = [str(module.get("path")) for module in selected]
            report["selected_module_details"] = [
                {
                    "path": module.get("path"),
                    "selection_score": module.get("selection_score"),
                    "selection_reason": module.get("selection_reason"),
                }
                for module in selected
            ]
            report["tasks"] = build_research_tasks(modules, claims, selected, topic_text=topic_text)
        report["topic"] = topic_text or str(report.get("topic") or "")
        return report
    return _normalize_base_report(analysis, topic_text=topic_text, readme_text=readme_text)


def build_research_facts(report: dict[str, Any], *, source_id: str = "", commit_sha: str = "") -> list[dict[str, Any]]:
    """把已验证的源码研究回答/发现转换为可进入写作与质检的事实条目。"""
    if not isinstance(report, dict):
        return []
    facts: list[dict[str, Any]] = []
    seen: set[str] = set()
    source_paths = {
        str(module.get("path"))
        for module in report.get("modules") or []
        if isinstance(module, dict) and module.get("path")
    }

    def _add_fact(text: str, evidence: list[dict], *, fact_type: str, category: str, origin_id: str) -> None:
        text = _clean(text)[:400]
        if not text or len(text) < 8:
            return
        source_ev = [item for item in evidence or [] if str(item.get("path")) in source_paths]
        if not source_ev:
            return
        first = source_ev[0]
        key = f"{first.get('path')}:{first.get('line_start')}:{first.get('line_end')}:{text[:80]}"
        if key in seen:
            return
        seen.add(key)
        excerpt = str(first.get("excerpt") or "")
        facts.append({
            "fact_id": f"research-fact-{len(facts) + 1}",
            "fact_text": text,
            "fact_type": fact_type,
            "claim_type_hint": "MEASURED_RESULT" if category == "test_result" else "DIRECT_FACT",
            "evidence_type": "SOURCE_CODE",
            "source_id": source_id,
            "source_title": "GitHub 源码研究",
            "source_url": "",
            "source_location": f"{first.get('path')}:{first.get('line_start')}-{first.get('line_end')}",
            "source_file_path": str(first.get("path") or ""),
            "source_line_start": first.get("line_start"),
            "source_line_end": first.get("line_end"),
            "source_excerpt": excerpt,
            "commit_sha": commit_sha,
            "fact_evidence_source": "source_research",
            "research_origin": origin_id,
        })

    for answer in report.get("answers") or []:
        if not isinstance(answer, dict):
            continue
        category = str(answer.get("category") or "")
        if category not in ("source_implementation", "test_result"):
            continue
        evidence = [item for item in answer.get("evidence") or [] if isinstance(item, dict)]
        fact_type = "performance" if category == "test_result" else "architecture"
        _add_fact(
            str(answer.get("answer") or ""),
            evidence,
            fact_type=fact_type,
            category=category,
            origin_id=str(answer.get("task_id") or ""),
        )
    for finding in report.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        if finding.get("origin") != "model_research":
            continue
        if finding.get("claim_category") in ("author_inference", "readme_claim", "unknown"):
            continue
        evidence = [item for item in finding.get("evidence") or [] if isinstance(item, dict)]
        _add_fact(
            str(finding.get("statement") or ""),
            evidence,
            fact_type="architecture",
            category="source_implementation",
            origin_id=str(finding.get("finding_id") or ""),
        )
    return facts[:16]


def render_research_findings(report: dict[str, Any], *, max_chars: int = 1800) -> str:
    """生成注入 outline/writing 的简明源码研究发现（不是 README 摘要）。"""
    if not isinstance(report, dict) or not report:
        return ""
    findings = [item for item in report.get("findings") or [] if isinstance(item, dict)]
    # 优先保留带模型独立分析 + 源码证据的发现，其次确定性源码发现
    findings.sort(
        key=lambda item: (
            0 if item.get("origin") == "model_research" else 1,
            -(float(item.get("confidence") or 0)),
        )
    )
    lines: list[str] = []
    lines.append("【源码研究发现（先回答研究任务，再写作；只可引用下列源码证据）】")
    for finding in findings:
        evidence = [
            f"{item.get('path')}:{item.get('line_start')}"
            for item in finding.get("evidence") or []
            if isinstance(item, dict) and item.get("path")
        ]
        statement = _clean(finding.get("statement") or "")
        if not statement:
            continue
        suffix = f"（证据：{'、'.join(evidence[:2])}）" if evidence else ""
        lines.append(f"- [{AREA_LABELS.get(str(finding.get('area')), finding.get('area') or '发现')}] {statement}{suffix}")
        if len("\n".join(lines)) >= max_chars * 0.65:
            break

    unverified = [
        claim for claim in report.get("unverified_readme_claims") or []
        if isinstance(claim, dict)
    ]
    if not unverified:
        unverified = [
            claim for claim in report.get("readme_claims") or []
            if isinstance(claim, dict) and claim.get("verification_status") == "readme_only"
        ]
    if unverified:
        lines.append("【README 声称但源码无法验证（只能写成项目文档称/未验证，不得写成已实现）】")
        for claim in unverified[:4]:
            lines.append(f"- {_clean(claim.get('text') or '')}")
    partial_claims = [
        claim for claim in report.get("partially_verified_readme_claims") or []
        if isinstance(claim, dict)
    ]
    if not partial_claims:
        partial_claims = [
            claim for claim in report.get("readme_claims") or []
            if isinstance(claim, dict) and claim.get("verification_status") == "partial_source_evidence"
        ]
    if partial_claims:
        lines.append("【README 声称仅有部分源码证据（不得写成已完整实现）】")
        for claim in partial_claims[:3]:
            lines.append(f"- {_clean(claim.get('text') or '')}")
    unknowns = [str(item) for item in report.get("unknowns") or [] if str(item).strip()]
    if unknowns:
        lines.append("【当前未知（证据不足，禁止猜测实现细节）】")
        for item in unknowns[:4]:
            lines.append(f"- {item}")
    selected = report.get("selected_modules") or []
    if selected:
        lines.append("【本篇动态选择的源码模块】" + "、".join(str(path) for path in selected[:5]))
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max(0, max_chars - 1)] + "…"
    return text


def research_prompt_context(report: dict[str, Any], **kwargs: Any) -> str:
    return render_research_findings(report, **kwargs)
