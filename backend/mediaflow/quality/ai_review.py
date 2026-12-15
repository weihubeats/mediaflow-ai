"""AI 审阅（Prompt 02）：逐字摘录校验、维度反馈合并与二次评分。

原则：
- AI 只能报告问题，不能直接改稿；
- 每条 AI 问题的 excerpt 必须能在原文中逐字找到（允许首尾空白与空白折叠），
  找不到的条目直接丢弃并计数（防位置幻觉）；
- AI 给出的维度分只占 35% 权重，确定性检查占 65%，避免模型随意抬分/压分；
- AI 不可用时报告仍可仅凭确定性检查产出（ai_review.available = false）。
"""

from __future__ import annotations

import copy
import re
from typing import Any

from mediaflow.quality.report import (
    DIMENSION_KEYS,
    DIMENSION_LABELS,
    SEVERITIES,
    build_issue,
    compute_overall,
    severity_counts,
)

MAX_AI_ISSUES = 12
_AI_ISSUE_DEDUCTION = {"critical": 15, "major": 8, "minor": 3, "info": 1}


def _line_of_offset(text: str, pos: int) -> int:
    return text.count("\n", 0, max(0, pos)) + 1


def locate_verbatim_excerpt(content: str, excerpt: str) -> tuple[str, int] | None:
    """校验 excerpt 是否逐字存在于原文；返回 (逐字摘录, 行号) 或 None。"""
    content = content or ""
    raw = str(excerpt or "")
    if not raw.strip() or not content:
        return None
    if raw in content:
        return raw, _line_of_offset(content, content.find(raw))
    stripped = raw.strip()
    if stripped and stripped in content:
        return stripped, _line_of_offset(content, content.find(stripped))
    # 允许跨行片段：按空白折叠后逐行/逐片段匹配，命中时返回原文中的片段
    collapsed = re.sub(r"\s+", " ", stripped)
    if not collapsed:
        return None
    lines = content.split("\n")
    for idx, line in enumerate(lines):
        if collapsed in re.sub(r"\s+", " ", line):
            return line.strip()[:200], idx + 1
    # 跨多行：在折叠后的全文里找，再映射回原文（保留原文片段）
    normalized_lines: list[str] = []
    mapping: list[int] = []
    for idx, line in enumerate(lines):
        for ch in re.sub(r"\s+", " ", line):
            normalized_lines.append(ch)
            mapping.append(idx + 1)
    normalized = "".join(normalized_lines)
    pos = normalized.find(collapsed)
    if pos < 0:
        return None
    start_line = mapping[pos] if pos < len(mapping) else 1
    end_line = mapping[min(len(mapping) - 1, pos + len(collapsed) - 1)]
    fragment = "\n".join(lines[start_line - 1 : end_line]).strip()
    if collapsed in re.sub(r"\s+", " ", fragment):
        return fragment[:200], start_line
    return None


def validate_ai_review(content: str, raw: dict) -> dict[str, Any]:
    """校验并归一化 AI 审阅输出；丢弃维度/严重度越权与无法逐字定位的摘录。"""
    raw = raw if isinstance(raw, dict) else {}
    summary = str(raw.get("summary") or "").strip()[:500]
    dropped = 0

    feedback: dict[str, dict] = {}
    raw_feedback = raw.get("dimension_feedback")
    if isinstance(raw_feedback, dict):
        for key in DIMENSION_KEYS:
            item = raw_feedback.get(key)
            if not isinstance(item, dict):
                continue
            score = item.get("score")
            try:
                score_value = max(0.0, min(100.0, float(score)))
            except (TypeError, ValueError):
                score_value = None
            evidence = [
                str(e).strip()[:200]
                for e in (item.get("evidence") or [])
                if str(e).strip()
            ][:6]
            suggestions = [
                str(s).strip()[:200]
                for s in (item.get("suggestions") or [])
                if str(s).strip()
            ][:5]
            feedback[key] = {
                "score": round(score_value, 1) if score_value is not None else None,
                "evidence": evidence,
                "suggestions": suggestions,
            }

    issues: list[dict] = []
    raw_issues = raw.get("issues") or []
    if not isinstance(raw_issues, list):
        raw_issues = []
    for item in raw_issues:
        if not isinstance(item, dict):
            continue
        dimension = str(item.get("dimension") or "").strip()
        if dimension not in DIMENSION_LABELS:
            dropped += 1
            continue
        severity = str(item.get("severity") or "minor").strip().lower()
        if severity not in SEVERITIES:
            severity = "minor"
        message = str(item.get("message") or "").strip()
        if not message:
            dropped += 1
            continue
        located = locate_verbatim_excerpt(content, str(item.get("excerpt") or ""))
        if located is None:
            dropped += 1
            continue
        excerpt, line = located
        issues.append(
            {
                "dimension": dimension,
                "severity": severity,
                "excerpt": excerpt,
                "line": line,
                "message": message[:300],
                "why": str(item.get("why") or message)[:300],
                "suggestion": str(item.get("suggestion") or "").strip()[:300],
                "need_regenerate": bool(item.get("need_regenerate")),
            }
        )
        if len(issues) >= MAX_AI_ISSUES:
            break

    return {
        "summary": summary,
        "dimension_feedback": feedback,
        "issues": issues,
        "dropped_invalid_excerpts": dropped,
    }


def merge_ai_review(
    report: dict,
    validated: dict,
    *,
    model: str = "",
    provider_name: str = "",
    raw_issue_count: int | None = None,
) -> dict:
    """把校验后的 AI 审阅合并进确定性报告：混合评分 + 问题归集 + 重算总分。"""
    merged = copy.deepcopy(report)
    dimensions: dict[str, dict] = merged.get("dimensions") or {}
    all_issues: list[dict] = list(merged.get("issues") or [])

    ai_issues: list[dict] = []
    for index, item in enumerate(validated.get("issues") or [], start=1):
        issue = build_issue(
            f"ai-{index}",
            dimension=item["dimension"],
            severity=item["severity"],
            issue_type="ai_review",
            message=item["message"],
            excerpt=item["excerpt"],
            line=item.get("line"),
            why=item.get("why") or item["message"],
            suggestion=item.get("suggestion") or "",
            need_regenerate=item.get("need_regenerate", False),
            source="ai",
            evidence={"ai_generated": True},
        )
        ai_issues.append(issue)
        all_issues.append(issue)

    feedback = validated.get("dimension_feedback") or {}
    for key in DIMENSION_KEYS:
        dim = dimensions.get(key)
        if not isinstance(dim, dict):
            continue
        det_score = float(dim.get("score") or 0.0)
        fb = feedback.get(key) or {}
        ai_score = fb.get("score")
        if ai_score is not None:
            score = 0.65 * det_score + 0.35 * float(ai_score)
        else:
            score = det_score
        dim_ai_issues = [issue for issue in ai_issues if issue["dimension"] == key]
        for issue in dim_ai_issues:
            score -= _AI_ISSUE_DEDUCTION.get(issue["severity"], 3)
        dim["score"] = round(max(0.0, min(100.0, score)), 1)
        dim["issues"] = list(dim.get("issues") or []) + dim_ai_issues
        dim["issue_count"] = len(dim["issues"])
        evidence = list(dim.get("evidence") or [])
        for line in fb.get("evidence") or []:
            if line not in evidence:
                evidence.append(line)
        dim["evidence"] = evidence
        suggestions = list(dim.get("suggestions") or [])
        for suggestion in fb.get("suggestions") or []:
            if suggestion and suggestion not in suggestions:
                suggestions.append(suggestion)
        for issue in dim_ai_issues:
            if issue.get("suggestion") and issue["suggestion"] not in suggestions:
                suggestions.append(issue["suggestion"])
        dim["suggestions"] = suggestions[:5]

    overall, grade = compute_overall(dimensions)
    ordered = sorted(
        all_issues,
        key=lambda i: (SEVERITIES.index(i["severity"]) if i["severity"] in SEVERITIES else 9, i["dimension"]),
    )
    merged.update(
        {
            "overall_score": overall,
            "grade": grade,
            "dimensions": dimensions,
            "issues": ordered,
            "severity_counts": severity_counts(ordered),
            "ai_review": {
                "available": True,
                "model": model,
                "provider": provider_name,
                "summary": validated.get("summary") or "",
                "dropped_invalid_excerpts": validated.get("dropped_invalid_excerpts", 0),
                "raw_issue_count": raw_issue_count
                if raw_issue_count is not None
                else len(validated.get("issues") or []),
                "accepted_issue_count": len(ai_issues),
                "dimension_feedback": feedback,
            },
        }
    )
    return merged


def mark_ai_unavailable(report: dict, error: str) -> dict:
    merged = copy.deepcopy(report)
    merged["ai_review"] = {
        "available": False,
        "skipped": False,
        "error": (error or "AI 审阅不可用")[:300],
    }
    return merged
