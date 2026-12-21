"""作者风格一致性：确定性 issue 生成 + 修订后复核（Prompt 任务四）。

职责边界（与已有模块的关系）：
- 复用 `branding.style_profile.style_compliance_checks()` 的指标与偏离判定，不另建阈值口径；
- 复用 `effective_style_from_ctx()` 的 `effective_style` / `sources`，不新建平行配置；
- 只把「表达层」的风格偏离升级为结构化 issue；涉及事实严谨的字段
  （technical_simplification / opinion_strength）永远只记录，不进修订闭环；
- 全部为确定性规则，不调用模型、不写库，可离线单测。

三级分流（对应任务四实施要求第 3 点）：
- must_fix（必须修复）：作者**显式**设置的风格被明显违反（严重偏离，且只改表达不动事实）；
- suggest（建议优化）：作者显式设置的风格被轻度违反（局部语气/节奏不自然）；
- record_only（仅记录）：类型默认兜底的偏离，或个人风格与事实严谨性之间的合理取舍。

防循环：每个 issue 带稳定指纹（style_field + value + severity）；一轮修订后按同一口径
重新评估，生成「关闭/遗留」记录；上层用 `MAX_STYLE_REVISION_ROUNDS` 限制轮次。
"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.branding.style_profile import style_compliance_checks

STYLE_ISSUE_SOURCE = "author_style"

SEVERITY_MUST_FIX = "must_fix"
SEVERITY_SUGGEST = "suggest"
SEVERITY_RECORD_ONLY = "record_only"

MAX_STYLE_REVISION_ROUNDS = 1

# 这些字段的风格偏离会牵动事实/结论边界，只能记录，禁止自动修订。
_FACT_BOUND_FIELDS = frozenset({"technical_simplification", "opinion_strength"})

# 显式来源才可能被升级为可修复 issue；类型默认兜底只记录。
_EXPLICIT_SOURCES = frozenset({"author_explicit", "article_override"})

# 从 style_compliance_checks 的中文 issue 文案反推字段（保持阈值单一来源）。
_FIELD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("emoji_level", re.compile(r"emoji_level=")),
    ("paragraph_length_preference", re.compile(r"段落偏长|段落过碎")),
    ("heading_style", re.compile(r"小标题偏好")),
    ("colloquial_level", re.compile(r"口语化程度设定为")),
    ("technical_simplification", re.compile(r"技术解释通俗度设定为")),
)

# 严重度启发式：显式配置 + 明显违反 → must_fix；小幅违反 → suggest。
_SEVERE_RULES = {
    "emoji_level": lambda m: (m.get("emoji_count") or 0) >= 3
    or (m.get("emoji_per_k") or 0) >= 6,
    "paragraph_length_preference": lambda m: (m.get("long_paragraph_ratio") or 0) > 0.35
    or (m.get("avg_paragraph_len") or 0) > 150,
    "heading_style": lambda m: (m.get("heading_count") or 0) >= 3
    and (m.get("question_heading_ratio") or 0) == 0,
    "colloquial_level": lambda m: (m.get("colloquial_marker_per_k") or 0) < 1.5,
}

_URL_RE = re.compile(r"https?://[^\s)\]，。]+")
_PATH_RE = re.compile(
    r"(?<![\w/])[\w.-]+(?:/[\w.-]+)+\.(?:py|js|ts|tsx|jsx|go|rs|java|kt|c|cc|cpp|h|hpp|rb|php|cs|swift|md|json|ya?ml|toml|sql|sh)\b"
)
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")


def _issue_fingerprint(field: str, value: str, severity: str) -> str:
    return f"{field}|{value}|{severity}"


def _field_from_message(message: str) -> str:
    for field, pattern in _FIELD_PATTERNS:
        if pattern.search(message):
            return field
    # 钩子开头 / 判断收尾属于短文类型惯例，不是作者结构化风格字段。
    if "钩子" in message or "判断或适合人群" in message:
        return "article_type_convention"
    return "unknown"


def _extract_values(effective: dict | None) -> dict[str, str]:
    if not isinstance(effective, dict):
        return {}
    source = effective.get("effective_style")
    if not isinstance(source, dict):
        source = effective.get("values") if isinstance(effective.get("values"), dict) else effective
    return {str(k): str(v) for k, v in source.items() if v not in (None, "")}


def _extract_sources(effective: dict | None) -> dict[str, str]:
    if isinstance(effective, dict) and isinstance(effective.get("sources"), dict):
        return {str(k): str(v) for k, v in effective["sources"].items()}
    return {}


def build_author_style_issues(
    content: str,
    effective: dict | None,
    *,
    article_type: str = "",
    style_rules: str = "",
) -> dict[str, Any]:
    """把作者风格偏离转成三级结构化 issue（确定性）。

    `effective` 为 `effective_style_from_ctx()` 的结果（含 effective_style / sources）。
    返回 dict 含 must_fix / suggest / record_only / issues / metrics / summary。
    """
    compliance = style_compliance_checks(content, effective, article_type=article_type)
    values = _extract_values(effective)
    sources = _extract_sources(effective)
    metrics = compliance.get("metrics") or {}

    must_fix: list[dict[str, Any]] = []
    suggest: list[dict[str, Any]] = []
    record_only: list[dict[str, Any]] = []

    for index, message in enumerate(compliance.get("issues") or [], start=1):
        field = _field_from_message(str(message))
        value = values.get(field, "")
        source = sources.get(field, "")
        conflict = field in _FACT_BOUND_FIELDS

        if conflict:
            severity = SEVERITY_RECORD_ONLY
            action = "record_only"
            fixable = False
            suggestion = (
                "该风格偏好与技术严谨/事实边界存在取舍；保留事实与证据边界优先，"
                "仅在表达层轻量靠近，禁止删除源码路径、数字或结论限定"
            )
        elif source in _EXPLICIT_SOURCES:
            severe = bool(_SEVERE_RULES.get(field, lambda _m: True)(metrics))
            severity = SEVERITY_MUST_FIX if severe else SEVERITY_SUGGEST
            action = "local_style_repair"
            fixable = True
            suggestion = (
                f"只调整与 {field}={value} 相关的表达（拆分/合并段落、增删 Emoji、"
                "语气词或句式），不得改动事实、数字、代码、引用来源与技术结论；"
                "不把整篇改写成统一口语腔"
            )
        elif source == "type_default":
            severity = SEVERITY_RECORD_ONLY
            action = "record_only"
            fixable = False
            suggestion = "该偏离来自文章类型默认兜底，非作者显式设置，仅记录不强制修订"
        else:
            severity = SEVERITY_RECORD_ONLY
            action = "record_only"
            fixable = False
            suggestion = "风格信号来源未知，仅记录"

        record = {
            "issue_id": f"style-{index}",
            "issue_type": "author_style_mismatch",
            "source": STYLE_ISSUE_SOURCE,
            "dimension": "author_style",
            "severity": severity,
            "fixable": fixable,
            "style_field": field,
            "value": value,
            "value_source": source,
            "conflict_with_facts": conflict,
            "message": f"[作者风格:{severity}] {message}",
            "excerpt": "",
            "action": action,
            "suggestion": suggestion,
            "fingerprint": _issue_fingerprint(field, value, severity),
        }
        if severity == SEVERITY_MUST_FIX:
            must_fix.append(record)
        elif severity == SEVERITY_SUGGEST:
            suggest.append(record)
        else:
            record_only.append(record)

    actionable = [*must_fix, *suggest]
    return {
        "enabled": bool(values) or bool(style_rules.strip()),
        "checked": True,
        "ok": not actionable,
        "issues": [*actionable, *record_only],
        "must_fix": must_fix,
        "suggest": suggest,
        "record_only": record_only,
        "actionable": actionable,
        "metrics": {
            key: metrics.get(key)
            for key in (
                "emoji_count",
                "emoji_per_k",
                "avg_paragraph_len",
                "long_paragraph_ratio",
                "colloquial_marker_per_k",
                "heading_count",
                "question_heading_ratio",
            )
        },
        "summary": {
            "must_fix": len(must_fix),
            "suggest": len(suggest),
            "record_only": len(record_only),
            "actionable": len(actionable),
        },
    }


def check_reference_preservation(original: str, revised: str) -> dict[str, Any]:
    """检查局部风格修订是否丢失引用 / 来源 / 源码路径。"""
    original = original or ""
    revised = revised or ""

    def inventory(text: str) -> list[str]:
        items = set(_URL_RE.findall(text))
        items.update(_PATH_RE.findall(text))
        items.update(_MARKDOWN_LINK_RE.findall(text))
        return sorted(items)

    before = inventory(original)
    after = inventory(revised)
    lost = [item for item in before if item not in after]
    return {
        "ok": not lost,
        "before_count": len(before),
        "after_count": len(after),
        "lost": lost[:20],
    }


def compare_style_revision(
    before_content: str,
    after_content: str,
    effective: dict | None,
    *,
    article_type: str = "",
    forwarded: list[dict[str, Any]] | None = None,
    round_no: int = 0,
) -> dict[str, Any]:
    """修订前后对比 + 问题关闭记录（只评表达层，不动事实判定）。"""
    before = build_author_style_issues(before_content, effective, article_type=article_type)
    after = build_author_style_issues(after_content, effective, article_type=article_type)
    before_fps = {item["fingerprint"] for item in before["actionable"]}
    after_fps = {item["fingerprint"] for item in after["actionable"]}
    forwarded_fps = {
        str(item.get("fingerprint") or "")
        for item in (forwarded or [])
        if isinstance(item, dict)
    }
    closed = sorted((forwarded_fps or before_fps) - after_fps)
    remaining = sorted(before_fps & after_fps)
    reference = check_reference_preservation(before_content, after_content)
    return {
        "round": round_no,
        "before": before["summary"],
        "after": after["summary"],
        "before_metrics": before["metrics"],
        "after_metrics": after["metrics"],
        "closed_issue_ids": closed,
        "remaining_issue_ids": remaining,
        "improved": len(after["actionable"]) < len(before["actionable"]),
        "no_regression": len(after["actionable"]) <= len(before["actionable"]),
        "reference_preservation": reference,
        "facts_and_conclusions_preserved": reference["ok"],
    }


__all__ = [
    "STYLE_ISSUE_SOURCE",
    "SEVERITY_MUST_FIX",
    "SEVERITY_SUGGEST",
    "SEVERITY_RECORD_ONLY",
    "MAX_STYLE_REVISION_ROUNDS",
    "build_author_style_issues",
    "check_reference_preservation",
    "compare_style_revision",
]
