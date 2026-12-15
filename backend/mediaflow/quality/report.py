"""质量报告数据结构：十个维度、问题条目、评分等级与免责声明。"""

from __future__ import annotations

from typing import Any

# 十个评估维度（key, 中文名, 总体加权）
DIMENSIONS: list[dict[str, Any]] = [
    {"key": "factual_accuracy", "label": "事实准确性", "weight": 0.16},
    {"key": "source_coverage", "label": "来源覆盖", "weight": 0.12},
    {"key": "technical_depth", "label": "技术深度", "weight": 0.10},
    {"key": "information_density", "label": "信息密度", "weight": 0.10},
    {"key": "readability", "label": "可读性", "weight": 0.10},
    {"key": "logical_coherence", "label": "逻辑连贯", "weight": 0.10},
    {"key": "originality", "label": "原创性", "weight": 0.08},
    {"key": "style_consistency", "label": "风格一致性", "weight": 0.08},
    {"key": "structure_quality", "label": "结构质量", "weight": 0.08},
    {"key": "completeness", "label": "完整性", "weight": 0.08},
]

DIMENSION_KEYS = [item["key"] for item in DIMENSIONS]
DIMENSION_LABELS = {item["key"]: item["label"] for item in DIMENSIONS}

SEVERITIES = ("critical", "major", "minor", "info")
SEVERITY_DEDUCTION = {"critical": 18, "major": 10, "minor": 4, "info": 1}

DISCLAIMER = (
    "评分由确定性规则检查与模型辅助判断共同得出，仅用于辅助作者发现可改进之处，"
    "不代表任何 AI 检测工具的结果，也不构成对内容真实性或原创性的法律认定。"
)


def grade_for_score(score: float) -> str:
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


def build_issue(
    issue_id: str,
    *,
    dimension: str,
    severity: str,
    issue_type: str,
    message: str,
    excerpt: str = "",
    line: int | None = None,
    why: str = "",
    suggestion: str = "",
    need_regenerate: bool = False,
    source: str = "deterministic",
    evidence: dict | None = None,
    fixable: bool = True,
) -> dict:
    """构造统一问题条目（excerpt 一律截断到 200 字，避免报告过大）。"""
    if dimension not in DIMENSION_LABELS:
        dimension = "readability"
    if severity not in SEVERITIES:
        severity = "minor"
    return {
        "issue_id": issue_id,
        "dimension": dimension,
        "dimension_label": DIMENSION_LABELS[dimension],
        "severity": severity,
        "issue_type": issue_type,
        "excerpt": (excerpt or "")[:200],
        "line": line,
        "message": message,
        "why": why or message,
        "suggestion": suggestion,
        "need_regenerate": bool(need_regenerate),
        "source": source,
        "fixable": bool(fixable),
        "evidence": evidence or {},
    }


def compute_overall(dimensions: dict[str, dict]) -> tuple[float, str]:
    total = 0.0
    for item in DIMENSIONS:
        dim = dimensions.get(item["key"]) or {}
        total += float(dim.get("score") or 0) * item["weight"]
    overall = round(max(0.0, min(100.0, total)), 1)
    return overall, grade_for_score(overall)


def severity_counts(issues: list[dict]) -> dict[str, int]:
    counts = {severity: 0 for severity in SEVERITIES}
    for issue in issues or []:
        severity = str(issue.get("severity") or "minor")
        counts[severity] = counts.get(severity, 0) + 1
    return counts
