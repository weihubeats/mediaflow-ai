"""extraction_service（第三节/第五节 / Prompt 04）：从终稿 Diff 中提取写作偏好提案。

- 只把「风格相关」的修改片段交给模型：事实修正（fact_correction）不进入片段，
  并在 prompt 中明确声明不学事实；技术细节补充仅作内容深度参考；
- 覆盖开头/观点/结构/技术解释/案例数据/判断/不确定性/结尾/标题/平台习惯等维度；
- 单篇证据置信度封顶 0.9，低置信度过滤。
"""

from __future__ import annotations

import logging
from typing import Any

from mediaflow.ai.base import GenerateRequest
from mediaflow.pipeline.validators import load_json_from_llm
from mediaflow.style.common import normalize_category, rule_fingerprint
from mediaflow.style.diff_service import analyze_paragraph_diff, extract_excerpts

logger = logging.getLogger(__name__)

# 低置信度过滤阈值（第十二节：低置信度过滤）
MIN_CONFIDENCE = 0.4

# 偏好 JSON 结构 key → 默认类别（Prompt 04 第一节：需要学习的维度）
_PREFERENCE_KEYS: tuple[tuple[str, str], ...] = (
    ("language_preferences", "LANGUAGE"),
    ("structure_preferences", "STRUCTURE"),
    ("content_preferences", "CONTENT"),
    ("title_preferences", "TITLE"),
    ("formatting_preferences", "FORMATTING"),
    ("opening_patterns", "STRUCTURE"),
    ("ending_patterns", "STRUCTURE"),
    ("technical_depth_patterns", "CONTENT"),
    ("judgment_patterns", "CONTENT"),
    ("uncertainty_patterns", "LANGUAGE"),
    ("title_patterns", "TITLE"),
    ("platform_habits", "PLATFORM"),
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
    article_id: str = "",
) -> dict:
    """分析终稿相对 AI 初稿/去 AI 味稿的修改，产出结构化偏好提案。

    返回 {preferences: [...], rejected_patterns: [...], diff: {...}, excluded_fact_edits: int}；
    preferences 每条 {rule, category, evidence, confidence, suggested_action, fingerprint}。
    """
    diff = analyze_paragraph_diff(ai_draft or "", final_draft or "")
    deai_diff = analyze_paragraph_diff(deai_version or "", final_draft or "") if deai_version else None
    # 事实修正（fact_correction）默认不进入风格学习片段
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
            "moved_blocks": diff.get("paragraph_moves", [])[:4],
            "heading_changes": diff.get("heading_changes", [])[:4],
            "technical_additions": diff.get("technical_additions", [])[:4],
            "hollow_removals": diff.get("hollow_removals", [])[:4],
            "fact_corrections_count": len(diff.get("fact_corrections", [])),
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

    # 归一化 + 低置信度过滤 + 类别白名单 + 事实修正隔离
    preferences: list[dict[str, Any]] = []
    rejected_patterns: list[str] = []
    seen: set[str] = set()

    raw_items: list[tuple[Any, str]] = []
    for key, default_category in _PREFERENCE_KEYS:
        for item in data.get(key) or []:
            raw_items.append((item, default_category))
    for item in data.get("rejected_patterns") or []:
        raw_items.append((item, "LANGUAGE"))

    for item, default_category in raw_items:
        if isinstance(item, str):
            item = {"rule": item, "category": default_category}
        if not isinstance(item, dict):
            continue
        # 明确标记为事实修正/非风格的条目不进入风格学习
        if item.get("kind") in ("fact_correction", "fact") or item.get("is_style") is False:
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

        category = normalize_category(item.get("category") or "") or default_category
        excerpt_text = str(
            item.get("evidence") or item.get("excerpt") or item.get("example") or ""
        ).strip()
        preferences.append({
            "rule": rule_text[:200],
            "category": category or "LANGUAGE",
            "evidence": {
                "article_id": article_id,
                "article_title": title,
                "platform": platform,
                "article_type": article_type,
                "excerpt": excerpt_text[:200],
                "ops_summary": json_safe(diff.get("stats", {})),
            },
            "confidence": round(min(0.9, max(0.0, confidence)), 2),  # 单篇不超过 0.9
            "suggested_action": str(item.get("suggested_action") or "")[:120],
            "fingerprint": rule_fingerprint(rule_text, platform=platform, article_type=article_type),
        })

    for item in data.get("avoid_patterns") or []:
        if isinstance(item, str) and item.strip():
            rejected_patterns.append(item.strip()[:120])

    return {
        "preferences": preferences[:15],
        "rejected_patterns": rejected_patterns[:10],
        "diff": diff,
        "excluded_fact_edits": len(diff.get("fact_corrections", [])),
    }


def json_safe(value: Any) -> Any:
    return value if isinstance(value, (dict, list, str, int, float, bool, type(None))) else str(value)
