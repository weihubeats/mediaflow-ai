"""extraction_service（第三节/第五节）：从终稿 Diff 中提取写作偏好提案。"""

from __future__ import annotations

import logging
from typing import Any

from mediaflow.ai.base import GenerateRequest
from mediaflow.pipeline.validators import load_json_from_llm
from mediaflow.style.common import base_confidence, normalize_category, rule_fingerprint
from mediaflow.style.diff_service import analyze_paragraph_diff, extract_excerpts

logger = logging.getLogger(__name__)

# 低置信度过滤阈值（第十二节：低置信度过滤）
MIN_CONFIDENCE = 0.4

# 类别白名单
_VALID_CATEGORIES = {"LANGUAGE", "STRUCTURE", "CONTENT", "TITLE", "FORMATTING", "PLATFORM"}

# 偏好 JSON 结构 key
_PREFERENCE_KEYS = (
    "language_preferences",
    "structure_preferences",
    "content_preferences",
    "title_preferences",
    "formatting_preferences",
)


async def extract_preferences(
    provider,
    prompts,
    *,
    ai_draft: str,
    deai_version: str,
    final_draft: str,
    title: str,
    platform: str,
    article_type: str,
) -> dict:
    """分析终稿相对 AI 初稿/去 AI 味稿的修改，产出结构化偏好提案。

    返回 {preferences: [...], rejected_patterns: [...], diff: {...}}；
    preferences 每条 {rule, category, evidence, confidence, suggested_action}。
    """
    diff = analyze_paragraph_diff(ai_draft or "", final_draft or "")
    deai_diff = analyze_paragraph_diff(deai_version or "", final_draft or "") if deai_version else None
    excerpts = extract_excerpts(diff)[:8]

    prompt, _version = await prompts.render(
        "style_extract",
        {
            "title": title,
            "platform": platform,
            "article_type": article_type or "通用",
            "diff_stats": json_safe(diff.get("stats", {})),
            "similarity": diff.get("similarity_ratio", 1.0),
            "excerpts": excerpts,
            "ai_draft_sample": (ai_draft or "")[:3000],
            "final_sample": (final_draft or "")[:4000],
            "deai_diff_summary": json_safe(deai_diff.get("stats", {})) if deai_diff else None,
        },
    )
    result = await provider.generate(GenerateRequest(prompt=prompt, max_tokens=3000, temperature=0.4))
    try:
        data = load_json_from_llm(result.text)
    except Exception as exc:
        logger.warning("风格提取 AI 输出解析失败：%s", exc)
        data = {}

    # 归一化 + 低置信度过滤 + 类别白名单
    preferences: list[dict[str, Any]] = []
    rejected_patterns: list[str] = []
    seen: set[str] = set()

    raw_items: list[Any] = []
    for key in _PREFERENCE_KEYS:
        raw_items.extend(data.get(key) or [])
    raw_items.extend(data.get("rejected_patterns") or [])

    for item in raw_items:
        if isinstance(item, str):
            item = {"rule": item, "category": "LANGUAGE"}
        if not isinstance(item, dict):
            continue
        rule_text = str(item.get("rule") or "").strip()
        if not rule_text or rule_text in seen:
            continue
        seen.add(rule_text)

        try:
            confidence = float(item.get("confidence") or 0.5)
        except (TypeError, ValueError):
            confidence = 0.5
        if confidence < MIN_CONFIDENCE:
            continue  # 低置信度过滤（第三节：不能仅凭一次修改就固化）

        category = normalize_category(item.get("category") or "LANGUAGE")
        preferences.append({
            "rule": rule_text[:200],
            "category": category or "LANGUAGE",
            "evidence": {
                "article_title": title,
                "platform": platform,
                "article_type": article_type,
                "excerpt": str(item.get("evidence") or "")[:200],
                "ops_summary": json_safe(diff.get("stats", {})),
            },
            "confidence": base_confidence(1) * 0 + min(0.9, confidence),  # 单篇不超过 0.9
            "suggested_action": str(item.get("suggested_action") or "")[:120],
            "fingerprint": rule_fingerprint(rule_text),
        })

    for item in data.get("avoid_patterns") or []:
        if isinstance(item, str) and item.strip():
            rejected_patterns.append(item.strip()[:120])

    return {
        "preferences": preferences[:15],
        "rejected_patterns": rejected_patterns[:10],
        "diff": diff,
    }


def json_safe(value: Any) -> Any:
    return value if isinstance(value, (dict, list, str, int, float, bool, type(None))) else str(value)
