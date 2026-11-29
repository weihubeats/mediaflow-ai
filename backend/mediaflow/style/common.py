"""风格系统公共工具：指纹、类别归一化、证据聚合。"""

from __future__ import annotations

import hashlib
import re

from mediaflow.style.models import CATEGORIES


def rule_fingerprint(rule: str) -> str:
    """规则指纹：归一化文本哈希（合并检测与证据聚合的 key）。"""
    normalized = re.sub(r"[\s。，、；：！？（）\"'）(.]+", "", (rule or "").lower())
    return hashlib.sha256(normalized.encode()).hexdigest()[:16]


def normalize_category(raw: str) -> str:
    raw = (raw or "").strip().upper()
    return raw if raw in CATEGORIES else ""


def normalize_platform(raw: str) -> str:
    raw = (raw or "").strip().lower()
    return raw if raw in ("wechat", "x", "blog", "generic") else "generic"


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
