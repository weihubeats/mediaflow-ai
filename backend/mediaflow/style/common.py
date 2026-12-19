"""风格系统公共工具：指纹、类别/平台归一化、证据聚合、注入阈值。"""

from __future__ import annotations

import hashlib
import re

from mediaflow.style.models import CATEGORIES

# 低置信度规则不自动注入（Prompt 04 第三节）
MIN_INJECT_CONFIDENCE = 0.6

# 明确平台（除 generic 之外）
_SPECIFIC_PLATFORMS = ("wechat", "x", "blog")


def rule_fingerprint(rule: str, *, platform: str = "", article_type: str = "") -> str:
    """规则指纹：归一化文本哈希（合并检测与证据聚合的 key）。

    带平台/文章类型作用域时把作用域并入指纹，避免同一写法在不同平台/文章类型间
    错误合并（不同文章类型隔离、不同平台可有不同规则）。
    """
    normalized = re.sub(r"[\s。，、；：！？（）\"'）(.]+", "", (rule or "").lower())
    base = hashlib.sha256(normalized.encode()).hexdigest()[:16]
    scope_platform = rule_platform(platform)
    scope_type = normalize_article_type(article_type)
    if not scope_platform and not scope_type:
        return base
    scoped = f"{base}|{scope_platform}|{scope_type}"
    return hashlib.sha256(scoped.encode()).hexdigest()[:16]


# 文章类型（范文分类 / 规则作用域）：技术文章 / 项目介绍 / 观点文章
ARTICLE_TYPE_TECHNICAL = "technical"
ARTICLE_TYPE_PROJECT_INTRO = "project_intro"
ARTICLE_TYPE_OPINION = "opinion"
ARTICLE_TYPES = ("", ARTICLE_TYPE_TECHNICAL, ARTICLE_TYPE_PROJECT_INTRO, ARTICLE_TYPE_OPINION)

_ARTICLE_TYPE_ALIASES = {
    "technical": ARTICLE_TYPE_TECHNICAL,
    "tech": ARTICLE_TYPE_TECHNICAL,
    "技术文章": ARTICLE_TYPE_TECHNICAL,
    "技术": ARTICLE_TYPE_TECHNICAL,
    "project_intro": ARTICLE_TYPE_PROJECT_INTRO,
    "project": ARTICLE_TYPE_PROJECT_INTRO,
    "项目介绍": ARTICLE_TYPE_PROJECT_INTRO,
    "项目": ARTICLE_TYPE_PROJECT_INTRO,
    "opinion": ARTICLE_TYPE_OPINION,
    "观点文章": ARTICLE_TYPE_OPINION,
    "观点": ARTICLE_TYPE_OPINION,
    "commentary": ARTICLE_TYPE_OPINION,
}


def normalize_article_type(raw: str) -> str:
    """文章类型归一化：未知值保留原文（最长 32 字符），空值返回空串（全类型）。"""
    value = (raw or "").strip()
    if not value:
        return ""
    lowered = value.lower()
    if lowered in ("", "generic", "all", "通用", "全部"):
        return ""
    return _ARTICLE_TYPE_ALIASES.get(lowered, _ARTICLE_TYPE_ALIASES.get(value, value[:32]))


def reference_confidence(occurrences: int) -> float:
    """范文规则置信度：单篇 0.45（低于注入阈值 0.60），多篇重复出现逐次提高，封顶 0.90。"""
    return round(min(0.90, 0.45 + 0.15 * max(0, occurrences - 1)), 2)


def normalize_category(raw: str) -> str:
    raw = (raw or "").strip().upper()
    return raw if raw in CATEGORIES else ""


def normalize_platform(raw: str) -> str:
    """终稿/范文的平台归一化（默认 generic）。"""
    raw = (raw or "").strip().lower()
    return raw if raw in ("wechat", "x", "blog", "generic") else "generic"


def rule_platform(raw: str) -> str:
    """规则平台归一化：空/generic 表示全平台（存空字符串），具体平台保留。"""
    raw = (raw or "").strip().lower()
    if raw in _SPECIFIC_PLATFORMS:
        return raw
    return ""


def platform_filter_values(platform: str) -> tuple[str, ...]:
    """按目标平台筛选规则时应包含的规则平台值。

    - 规则 platform="" 或历史遗留 "generic" 表示全平台；
    - 目标平台为 generic 时只取全平台规则；
    - 目标平台为具体平台时取全平台 + 该平台规则（不取其他平台，避免跨平台污染）。
    """
    target = (platform or "").strip().lower()
    if target in ("", "generic"):
        return ("", "generic")
    return ("", "generic", target)


def base_confidence(occurrences: int) -> float:
    """按证据次数计算置信度：首证 0.55，每多一次 +0.12，封顶 0.92（第四节 0-1）。

    单次修改不足以固化为强制规则（第三节要求）。
    """
    return min(0.92, 0.55 + 0.12 * max(0, occurrences - 1))


def merge_confidence(existing: float, incoming: float) -> float:
    """合并已有规则与新风味的置信度：取高者并小幅提升。"""
    return min(0.95, max(existing, incoming) + 0.05)


def weight_for(evidence_count: int) -> float:
    """权重随证据数量增长，封顶 3.0。"""
    return min(3.0, 1.0 + 0.2 * max(0, evidence_count - 1))


def is_injectable(*, enabled: bool, confidence: float) -> bool:
    """规则是否可自动注入：启用且置信度达到阈值。"""
    return bool(enabled) and confidence >= MIN_INJECT_CONFIDENCE
