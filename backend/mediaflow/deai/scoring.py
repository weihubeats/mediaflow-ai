"""多维质量评估（第六节）。

评分是模型辅助判断 + 确定性指标的结合，明确不承诺 AI 检测准确率。
"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.ai.base import GenerateRequest
from mediaflow.deai.analyzer import DeAIIssue, flavor_density
from mediaflow.pipeline.validators import load_json_from_llm


def repetition_rate(text: str) -> float:
    """表达重复率：正文 80 字采样串出现在全文其他位置的比例（确定性）。"""
    normalized = re.sub(r"\s+", "", text or "")
    if len(normalized) < 400:
        return 0.0
    hits = samples = 0
    step = max(1, (len(normalized) - 80) // 12)
    for offset in range(0, max(1, len(normalized) - 80), step):
        samples += 1
        window = normalized[offset : offset + 80]
        # 出现在其他位置
        first = normalized.find(window)
        if first != -1 and normalized.find(window, first + 1) != -1:
            hits += 1
    return round(hits / max(1, samples), 2)


def deterministic_scores(
    issues_before: list[DeAIIssue],
    issues_after: list[DeAIIssue],
    content_before: str,
    content_after: str,
    *,
    fact_passed: bool,
) -> dict[str, Any]:
    """确定性指标（不依赖模型）。"""
    return {
        "ai_flavor_density_before": flavor_density(issues_before, content_before),
        "ai_flavor_density_after": flavor_density(issues_after, content_after),
        "repetition_rate_before": repetition_rate(content_before),
        "repetition_rate_after": repetition_rate(content_after),
        "fact_consistency": 10 if fact_passed else 0,
        "char_delta": len(re.sub(r"\s+", "", content_after)) - len(re.sub(r"\s+", "", content_before)),
    }


async def ai_scores(provider, prompts, content: str, style_rules: str = "") -> dict:
    """模型辅助判断：自然程度/信息密度/表达重复/结构合理/个人风格匹配（1-10）。"""
    prompt, version = await prompts.render(
        "deai_validate",
        {
            "article": content[:30000],
            "style_rules": style_rules,
        },
    )
    result = await provider.generate(GenerateRequest(prompt=prompt, max_tokens=1200, temperature=0.3))
    data = load_json_from_llm(result.text)
    keys = ("naturalness", "info_density", "repetition_control", "structure", "style_match")
    scores = {}
    for key in keys:
        try:
            scores[key] = max(1.0, min(10.0, float(data.get(key) or 0) or 5.0))
        except (TypeError, ValueError):
            scores[key] = 5.0
    scores["overall"] = round(sum(scores.values()) / len(keys), 1)
    scores["comment"] = str(data.get("comment") or "")[:200]
    scores["template_version"] = version
    scores["disclaimer"] = "评分为模型辅助判断，不代表任何 AI 检测工具的检测结果"
    return scores


def build_final_scores(
    deterministic: dict[str, Any],
    ai: dict[str, Any] | None,
) -> dict[str, Any]:
    """合并确定性指标与模型评分。"""
    final: dict[str, Any] = {**deterministic, "ai_assisted": ai or None}
    if ai:
        final["overall"] = ai.get("overall")
    else:
        # 无模型评分时用确定性指标粗略综合：AI 味密度下降越多越好
        before = deterministic.get("ai_flavor_density_before", 0)
        after = deterministic.get("ai_flavor_density_after", 0)
        improvement = max(0.0, before - after)
        final["overall"] = round(min(10.0, 5.0 + improvement * 2) * (1 if deterministic.get("fact_consistency") else 0.5), 1)
    final["disclaimer"] = "评分为模型辅助判断 + 确定性指标，不代表任何 AI 检测工具的检测结果"
    return final


def issues_to_dicts(issues: list[DeAIIssue]) -> list[dict]:
    return [issue.to_dict() for issue in issues]
