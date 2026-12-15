"""阶段产物校验（第五/六/十节）：JSON 加载、反编造过滤、大纲校验、一致性检查。"""

from __future__ import annotations

import json
import re
from typing import Any


def load_json_from_llm(text: str) -> dict[str, Any]:
    """从模型输出加载 JSON：剥代码围栏、截取首个平衡的 {} 块。"""
    text = (text or "").strip()
    # 剥 ```json ... ``` 围栏
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fenced:
        text = fenced.group(1).strip()
    # 找首个平衡的 { ... }
    start = text.find("{")
    if start == -1:
        raise ValueError("模型输出中没有 JSON 对象")
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                candidate = text[start : index + 1]
                return json.loads(candidate)  # type: ignore[no-any-return]
    raise ValueError("JSON 对象未闭合")


def _distinctive_tokens(value: str) -> list[str]:
    """提取数值/版本号/单位等高辨识度 token（编造检测只看这些）。"""
    return re.findall(r"\d+(?:\.\d+)?(?:%|万|亿|k|K|M|GB|MB|ms|s|x|倍|倍以上)?", value or "")


def filter_fabricated_data(
    key_data: list[dict], material_text: str
) -> tuple[list[dict], list[dict]]:
    """反编造过滤（InkFlow 实证逻辑）：key_data 的数值 token 必须出现在素材原文中。

    返回 (保留列表, 剔除列表)。全部数值缺失原文的条目剔除并告警。
    """
    material = material_text or ""
    kept, dropped = [], []
    for item in key_data or []:
        # 兼容两种条目形态：key_data 用 value/context，facts 用 fact/source_ref
        value = str(item.get("value") or item.get("fact") or "")
        context = str(item.get("context") or item.get("source_ref") or "")
        tokens = _distinctive_tokens(value)
        if not tokens:
            # 非数值型关键事实：按 16 字子串匹配检查
            probe = context[:16] if context else value[:16]
            (kept if probe and probe in material else dropped).append(item)
            continue
        if all(token in material for token in tokens):
            kept.append(item)
        else:
            dropped.append(item)
    return kept, dropped


def validate_understanding(data: dict) -> dict:
    """理解阶段产物归一化：缺字段给默认，保证下游阶段可用。"""
    if not isinstance(data, dict):
        raise ValueError("理解阶段输出不是 JSON 对象")
    summary = str(data.get("summary") or "").strip()
    if not summary:
        raise ValueError("理解阶段缺少 summary")
    return {
        "summary": summary,
        "key_points": [str(k) for k in (data.get("key_points") or []) if str(k).strip()][:12],
        "key_data": [k for k in (data.get("key_data") or []) if isinstance(k, dict)][:30],
        "key_entities": [str(k) for k in (data.get("key_entities") or []) if str(k).strip()][:20],
        "technical_details": [str(k) for k in (data.get("technical_details") or [])][:12],
        "architecture": str(data.get("architecture") or ""),
        "advantages": [str(k) for k in (data.get("advantages") or [])][:10],
        "limitations": [str(k) for k in (data.get("limitations") or [])][:10],
        "recommended_angles": [
            a if isinstance(a, dict) else {"name": str(a), "reason": ""}
            for a in (data.get("recommended_angles") or [])
        ][:8],
        "target_audience": str(data.get("target_audience") or ""),
        "category": str(data.get("category") or ""),
    }


def validate_facts(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("事实提取阶段输出不是 JSON 对象")
    return {
        "facts": [f for f in (data.get("facts") or []) if isinstance(f, dict)][:40],
        "commands": [str(c) for c in (data.get("commands") or [])][:20],
        "code_snippets": [str(c) for c in (data.get("code_snippets") or [])][:10],
        "numbers": [str(n) for n in (data.get("numbers") or [])][:30],
    }


def validate_outline(data: dict, target_words: int, *, min_sections: int = 3) -> dict:
    """大纲校验与归一化：唯一 section_id、必备字段、估算字数与目标对齐。"""
    if not isinstance(data, dict):
        raise ValueError("大纲输出不是 JSON 对象")
    sections = data.get("sections")
    if not isinstance(sections, list) or len(sections) < min_sections:
        raise ValueError(f"大纲至少需要 {min_sections} 个章节（收到 {len(sections) if isinstance(sections, list) else 0}）")

    normalized: list[dict] = []
    seen_ids: set[str] = set()
    total = 0
    for index, raw in enumerate(sections, start=1):
        if not isinstance(raw, dict):
            continue
        section_id = str(raw.get("section_id") or raw.get("id") or f"section-{index}")
        if section_id in seen_ids:
            section_id = f"{section_id}-{index}"
        seen_ids.add(section_id)
        title = str(raw.get("title") or "").strip()
        if not title:
            raise ValueError(f"第 {index} 个章节缺少标题")
        estimated = int(raw.get("estimated_length") or 0)
        if estimated <= 0:
            estimated = max(200, target_words // len(sections))
        total += estimated
        fact_ids = [
            str(fid).strip()
            for fid in (raw.get("fact_ids") or raw.get("required_fact_ids") or [])
            if str(fid).strip()
        ]
        normalized.append({
            "section_id": section_id,
            "title": title,
            "purpose": str(raw.get("purpose") or ""),
            "key_points": [str(k) for k in (raw.get("key_points") or []) if str(k).strip()],
            "fact_ids": fact_ids,
            "source_references": [str(s) for s in (raw.get("source_references") or [])],
            "estimated_length": estimated,
        })

    # 与目标字数的偏差提示（不阻断，写完由 final_validation 报告）
    drift = ""
    if target_words > 0 and total > 0:
        ratio = total / target_words
        if ratio < 0.5 or ratio > 2.0:
            drift = f"大纲估算总字数 {total} 与目标 {target_words} 偏差较大"
    return {"sections": normalized, "estimated_total": total, "drift_warning": drift}


def section_overlap_warning(new_content: str, previous_contents: list[str], threshold: float = 0.6) -> str | None:
    """章节重复检测：新章节与前文的最长公共片段比例过高时告警（不阻断）。"""
    new_norm = re.sub(r"\s+", "", new_content)
    if len(new_norm) < 100:
        return None
    for prev in previous_contents:
        prev_norm = re.sub(r"\s+", "", prev)
        # 滑窗粗查：取新章节的多个 80 字采样串，看是否出现在前文
        hits = 0
        probes = max(1, len(new_norm) // 400)
        step = max(1, (len(new_norm) - 80) // probes)
        samples = 0
        for offset in range(0, max(1, len(new_norm) - 80), step):
            samples += 1
            if new_norm[offset : offset + 80] in prev_norm:
                hits += 1
        if samples and hits / samples >= threshold:
            return "检测到与前文大段重复，已保留后写版本并记录告警"
    return None


def final_checks(
    content: str,
    facts: list[dict],
    *,
    target_words: int,
) -> dict:
    """最终校验（确定性，无 AI）：字数对齐 + 数值事实抽查。返回报告。"""
    word_count = len(re.sub(r"\s+", "", content))
    issues: list[str] = []
    if target_words > 0:
        ratio = word_count / target_words
        if ratio < 0.5:
            issues.append(f"正文字数（{word_count}）低于目标的 50%")
        elif ratio > 2.0:
            issues.append(f"正文字数（{word_count}）超过目标的 200%")
    # 数值事实抽查：报告中出现的关键数值是否在正文里被引用（允许部分不引用，仅统计）
    facts_referenced = 0
    for fact in facts:
        value = str(fact.get("fact_text") or fact.get("fact") or fact.get("value") or "")
        tokens = _distinctive_tokens(value)
        if tokens and all(token in content for token in tokens):
            facts_referenced += 1
    return {
        "word_count": word_count,
        "target_words": target_words,
        "issues": issues,
        "facts_total": len(facts),
        "facts_referenced": facts_referenced,
    }
