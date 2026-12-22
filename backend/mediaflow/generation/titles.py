"""标题生成引擎：领域模型规范化、事实校验、差异度检查与推荐排序。

标题评分只表示模型辅助判断与确定性约束结果，不表示真实点击率预测。
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from mediaflow.evidence import EvidenceStore
from mediaflow.generation.schemas import TitleCandidate, TitleSet

TITLE_CATEGORIES: tuple[str, ...] = (
    "number_contrast",
    "pain_point",
    "strong_opinion",
    "curiosity",
    "project_value",
    "experience",
    "comparison",
)

TITLE_CATEGORY_LABELS: dict[str, str] = {
    "number_contrast": "数字对比",
    "pain_point": "痛点场景",
    "strong_opinion": "明确观点",
    "curiosity": "问题和悬念",
    "project_value": "项目价值",
    "experience": "体验推荐",
    "comparison": "方案对比",
}

TITLE_SCORE_DIMENSIONS: tuple[str, ...] = (
    "attractiveness",
    "specificity",
    "pain_point_match",
    "core_point_match",
    "factual_accuracy",
    "length_fit",
    "differentiation",
)

TITLE_SCORE_LABELS: dict[str, str] = {
    "attractiveness": "吸引力",
    "specificity": "信息具体程度",
    "pain_point_match": "读者痛点匹配",
    "core_point_match": "核心观点匹配",
    "factual_accuracy": "事实准确性",
    "length_fit": "标题长度",
    "differentiation": "标题差异度",
}

TITLE_SCORE_ALIASES: dict[str, str] = {
    "attractiveness": "attractiveness",
    "吸引力": "attractiveness",
    "hook": "attractiveness",
    "specificity": "specificity",
    "信息具体程度": "specificity",
    "concreteness": "specificity",
    "specific": "specificity",
    "pain_point_match": "pain_point_match",
    "读者痛点匹配": "pain_point_match",
    "pain_match": "pain_point_match",
    "pain_point": "pain_point_match",
    "core_point_match": "core_point_match",
    "核心观点匹配": "core_point_match",
    "core_message_match": "core_point_match",
    "core_message": "core_point_match",
    "thesis_match": "core_point_match",
    "core_point": "core_point_match",
    "factual_accuracy": "factual_accuracy",
    "事实准确性": "factual_accuracy",
    "factual": "factual_accuracy",
    "accuracy": "factual_accuracy",
    "length_fit": "length_fit",
    "标题长度": "length_fit",
    "title_length": "length_fit",
    "length": "length_fit",
    "differentiation": "differentiation",
    "标题差异度": "differentiation",
    "差异度": "differentiation",
    "distinctiveness": "differentiation",
    "difference": "differentiation",
}

CATEGORY_ALIASES: dict[str, str] = {
    "number_contrast": "number_contrast",
    "number": "number_contrast",
    "数字对比": "number_contrast",
    "data_contrast": "number_contrast",
    "pain_point": "pain_point",
    "pain": "pain_point",
    "痛点场景": "pain_point",
    "痛点": "pain_point",
    "strong_opinion": "strong_opinion",
    "opinion": "strong_opinion",
    "明确观点": "strong_opinion",
    "观点": "strong_opinion",
    "curiosity": "curiosity",
    "question_hook": "curiosity",
    "question": "curiosity",
    "问题和悬念": "curiosity",
    "悬念": "curiosity",
    "project_value": "project_value",
    "tech_value": "project_value",
    "value": "project_value",
    "项目价值": "project_value",
    "experience": "experience",
    "hands_on": "experience",
    "体验推荐": "experience",
    "体验": "experience",
    "comparison": "comparison",
    "compare": "comparison",
    "方案对比": "comparison",
    "对比": "comparison",
}

MARKETING_TERMS: tuple[str, ...] = (
    "震惊",
    "吊打",
    "颠覆",
    "碾压",
    "秒杀",
    "炸裂",
    "王炸",
    "封神",
    "完爆",
    "遥遥领先",
    "天花板",
    "史上最强",
    "必看",
    "错过后悔",
)

OVERCLAIM_TERMS: tuple[str, ...] = (
    "最强",
    "最好",
    "第一",
    "绝对",
    "100%",
    "彻底",
    "必然",
    "永远",
    "零缺点",
    "完美",
)

CRITICAL_RISK_FLAGS: frozenset[str] = frozenset(
    {
        "empty_title",
        "internal_id",
        "unsupported_number",
        "body_mismatch",
        "unverified_claim",
        "duplicate",
    }
)

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_LATIN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.+-]{1,}")
_MARKDOWN_RE = re.compile(r"[`*_>#]+")
_TITLE_MAX_LENGTH = 48


class TitleSetError(ValueError):
    """标题集合无法通过领域校验。"""


def normalize_category(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    return CATEGORY_ALIASES.get(text, "project_value")


def extract_title_numbers(text: str) -> list[str]:
    values: list[str] = []
    for token in _NUMBER_RE.findall(text or ""):
        if token not in values:
            values.append(token)
    return values


def _normalize_number_token(token: str) -> str:
    # 1.0 与 1 等价；去掉无意义尾零，避免模型格式差异造成误判。
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token or "0"


def _number_present(token: str, text: str) -> bool:
    target = _normalize_number_token(token)
    return any(_normalize_number_token(item) == target for item in extract_title_numbers(text))


def _evidence_text(item: Any) -> str:
    return f"{getattr(item, 'claim', '')}\n{getattr(item, 'content', '')}"


def _clean_title(raw: Any) -> str:
    text = _MARKDOWN_RE.sub("", str(raw or ""))
    text = re.sub(r"\s+", " ", text).strip().strip("\"'“”‘’")
    return text[:120]


def _similarity(left: str, right: str) -> float:
    def norm(value: str) -> str:
        return re.sub(r"[\s，。！？、：:；;,.!?\"'“”‘’（）()【】\[\]—\-_/]+", "", value.lower())

    a, b = norm(left), norm(right)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _clamp_score(value: Any, default: float = 7.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(0.0, min(10.0, round(number, 1)))


def normalize_score_breakdown(raw: Any, fallback_score: float = 7.0) -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            canonical = TITLE_SCORE_ALIASES.get(str(key).strip().lower())
            if canonical is None:
                canonical = TITLE_SCORE_ALIASES.get(str(key).strip())
            if canonical is None:
                continue
            out[canonical] = _clamp_score(value, fallback_score)
    if not out:
        return {key: _clamp_score(fallback_score) for key in TITLE_SCORE_DIMENSIONS}
    # 缺失维度用已给维度均值补齐，不伪装成模型额外输出。
    average = round(sum(out.values()) / len(out), 1)
    for key in TITLE_SCORE_DIMENSIONS:
        out.setdefault(key, average)
    return {key: out[key] for key in TITLE_SCORE_DIMENSIONS}


def _length_score(title: str) -> float:
    length = len(title.strip())
    if length == 0:
        return 0.0
    if 10 <= length <= 30:
        return 10.0
    if 6 <= length < 10 or 30 < length <= 38:
        return 8.0
    if 38 < length <= _TITLE_MAX_LENGTH:
        return 6.0
    return 2.5


def _has_internal_id(title: str, evidence_ids: list[str]) -> bool:
    if re.search(r"\b(?:ev|fact|sec)-\d+\b", title, re.IGNORECASE):
        return True
    return any(evidence_id and evidence_id in title for evidence_id in evidence_ids)


def _marketing_flags(title: str) -> list[str]:
    flags: list[str] = []
    if any(term in title for term in MARKETING_TERMS):
        flags.append("marketing_hype")
    if any(term in title for term in OVERCLAIM_TERMS):
        flags.append("overclaim")
    return flags


def evaluate_candidate(
    candidate: TitleCandidate,
    *,
    evidence_store: EvidenceStore | None,
    evidence_by_id: dict[str, Any],
    final_content: str = "",
    strict_body: bool = False,
) -> TitleCandidate:
    """补齐证据绑定、风险标记与可解释分数；严重不一致由调用方过滤。"""
    title = _clean_title(candidate.title)
    flags: list[str] = list(dict.fromkeys(candidate.risk_flags or []))
    evidence_ids: list[str] = []
    for raw_id in candidate.evidence_ids or []:
        evidence_id = str(raw_id or "").strip()
        if not evidence_id:
            continue
        if evidence_id in evidence_by_id:
            if evidence_id not in evidence_ids:
                evidence_ids.append(evidence_id)
        elif "invalid_evidence" not in flags:
            flags.append("invalid_evidence")

    if not title:
        flags.append("empty_title")
    if _has_internal_id(title, list(evidence_by_id)):
        flags.append("internal_id")

    numbers = extract_title_numbers(title)
    # 标题里的每个数字都必须能在正文（定稿时）与关联证据中找到依据。
    for number in numbers:
        matching_ids = [
            evidence_id
            for evidence_id, item in evidence_by_id.items()
            if _number_present(number, _evidence_text(item))
        ]
        if final_content and not _number_present(number, final_content):
            flags.append("body_mismatch")
        if not matching_ids:
            flags.append("unsupported_number")
        elif not any(evidence_id in evidence_ids for evidence_id in matching_ids):
            # 模型漏填证据时，按真实证据内容确定性补齐，不伪造证据。
            evidence_ids.extend(matching_ids[:3])
        if final_content and matching_ids:
            # 数字既在正文又在证据中才认为事实链路完整。
            continue

    if not numbers:
        # 非数字标题可带证据；没有可关联证据时不强迫绑定。
        pass
    if strict_body and final_content:
        for token in _LATIN_TOKEN_RE.findall(title):
            normalized = token.strip("._+-").lower()
            if not normalized or normalized in {"vs", "and", "the", "for", "with"}:
                continue
            if normalized not in final_content.lower():
                flags.append("body_mismatch")
                break
        if ("实测" in title or "独立测试" in title) and any(
            phrase in final_content for phrase in ("尚未经过独立实测", "未经过独立实测", "未经独立实测", "未实测")
        ):
            flags.append("unverified_claim")
            flags.append("overclaim")
        if "项目方" in title and "项目方" not in final_content and "官方" not in final_content:
            flags.append("body_mismatch")
        # 少量高频事实谓词：正文没有出现时不允许标题替正文下结论。
        for term in (
            "开源",
            "免费",
            "兼容",
            "跨平台",
            "离线",
            "商用",
            "快捷键",
            "工作流",
            "插件",
        ):
            if term in title and term not in final_content:
                flags.append("body_mismatch")
                break

    flags.extend(_marketing_flags(title))
    # 重复项合并但保持顺序
    flags = list(dict.fromkeys(flags))

    breakdown = normalize_score_breakdown(candidate.score_breakdown, candidate.score or 7.0)
    breakdown["factual_accuracy"] = round(
        max(
            0.0,
            min(
                10.0,
                breakdown["factual_accuracy"]
                - 4.0 * ("unsupported_number" in flags)
                - 4.0 * ("body_mismatch" in flags)
                - 3.0 * ("unverified_claim" in flags)
                - 2.0 * ("overclaim" in flags),
            ),
        ),
        1,
    )
    breakdown["length_fit"] = _length_score(title)
    if "marketing_hype" in flags:
        breakdown["attractiveness"] = max(0.0, breakdown["attractiveness"] - 2.0)
    score = round(sum(breakdown.values()) / len(TITLE_SCORE_DIMENSIONS), 1)
    return candidate.model_copy(
        update={
            "title": title,
            "category": normalize_category(candidate.category),
            "score": score,
            "score_breakdown": breakdown,
            "evidence_ids": evidence_ids,
            "risk_flags": flags,
        }
    )


def _dedupe_candidates(candidates: list[TitleCandidate]) -> list[TitleCandidate]:
    kept: list[TitleCandidate] = []
    for item in candidates:
        duplicate = any(_similarity(item.title, other.title) >= 0.82 for other in kept)
        if duplicate:
            continue
        kept.append(item)
    # 重新计算差异度：与其他候选的最大相似度越低，差异度越高。
    if len(kept) > 1:
        updated: list[TitleCandidate] = []
        for index, item in enumerate(kept):
            max_sim = max(
                _similarity(item.title, other.title)
                for j, other in enumerate(kept)
                if j != index
            )
            breakdown = dict(item.score_breakdown)
            breakdown["differentiation"] = round(max(1.0, 10.0 * (1.0 - max_sim)), 1)
            score = round(sum(breakdown.values()) / len(TITLE_SCORE_DIMENSIONS), 1)
            updated.append(
                item.model_copy(
                    update={"score_breakdown": breakdown, "score": score}
                )
            )
        kept = updated
    return kept


def _fallback_candidates(
    base_title: str,
    *,
    target_audience: str,
    source_stage: str,
    evidence_ids: list[str],
    existing: list[TitleCandidate],
) -> list[TitleCandidate]:
    base = _clean_title(base_title).split("：")[0].strip() or "这篇文章"
    audience = target_audience.strip() or "目标读者"
    patterns: list[tuple[str, str, str]] = [
        ("project_value", base, "沿用规划工作标题，确保与正文主题一致"),
        ("pain_point", f"面对{base}，先看清真实痛点", "从读者场景切入"),
        ("curiosity", f"{base}到底解决什么问题", "用问题制造合理阅读预期"),
        ("strong_opinion", f"{base}：核心价值与适用边界", "给出明确判断，不夸大结论"),
        ("experience", f"上手{base}前，先了解这些取舍", "面向实际体验与选择"),
        ("comparison", f"{base}与其他方案怎么选", "提供方案对比视角"),
        ("project_value", f"给{audience}的一份{base}说明", "强调目标读者收益"),
    ]
    out: list[TitleCandidate] = []
    existing_titles = {item.title for item in existing}
    for category, title, explanation in patterns:
        if title in existing_titles or any(_similarity(title, item.title) >= 0.82 for item in existing):
            continue
        out.append(
            TitleCandidate(
                title=title[:120],
                category=category,
                formula="fallback",
                explanation=explanation,
                score=6.5,
                score_breakdown={key: 6.5 for key in TITLE_SCORE_DIMENSIONS},
                target_audience=audience,
                evidence_ids=list(evidence_ids[:1]),
                source_stage=source_stage,
            )
        )
    return out


def _raw_candidates(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    raw = payload.get("candidates")
    if raw is None:
        raw = payload.get("titles")
    if isinstance(raw, dict):
        raw = list(raw.values())
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def build_title_set(
    payload: dict[str, Any] | None,
    *,
    source_stage: str,
    target_audience: str = "",
    evidence_store: EvidenceStore | None = None,
    final_content: str = "",
    strict_body: bool = False,
    fallback_titles: list[str] | None = None,
    instruction: str = "",
    model: str = "",
    prompt_version: str = "",
    selected_candidate_id: str = "",
    min_candidates: int = 6,
    max_candidates: int = 8,
) -> TitleSet:
    """把模型输出收敛为可信 TitleSet：删除严重不一致候选并补足 6-8 个。"""
    evidence_by_id: dict[str, Any] = {}
    if evidence_store is not None:
        evidence_by_id = {item.evidence_id: item for item in evidence_store.items}

    source_items: list[TitleCandidate] = []
    for raw in _raw_candidates(payload)[: max_candidates + 4]:
        title = _clean_title(raw.get("title") or raw.get("text") or "")
        if not title:
            continue
        try:
            raw_score = float(raw.get("score", 7.0))
        except (TypeError, ValueError):
            raw_score = 7.0
        candidate = TitleCandidate(
            id=str(raw.get("id") or "").strip(),
            title=title,
            category=normalize_category(raw.get("category") or raw.get("type")),
            formula=str(raw.get("formula") or "").strip()[:120],
            explanation=str(
                raw.get("explanation") or raw.get("rationale") or raw.get("reason") or ""
            ).strip()[:400],
            score=raw_score,
            score_breakdown=normalize_score_breakdown(
                raw.get("score_breakdown"), raw_score
            ),
            target_audience=str(raw.get("target_audience") or target_audience).strip(),
            evidence_ids=[
                str(item).strip()
                for item in (raw.get("evidence_ids") or [])
                if str(item).strip()
            ]
            if isinstance(raw.get("evidence_ids"), list)
            else [],
            risk_flags=[
                str(item).strip()
                for item in (raw.get("risk_flags") or [])
                if str(item).strip()
            ]
            if isinstance(raw.get("risk_flags"), list)
            else [],
            source_stage=str(raw.get("source_stage") or source_stage).strip() or source_stage,
        )
        evaluated = evaluate_candidate(
            candidate,
            evidence_store=evidence_store,
            evidence_by_id=evidence_by_id,
            final_content=final_content,
            strict_body=strict_body,
        )
        critical = CRITICAL_RISK_FLAGS.intersection(evaluated.risk_flags)
        if critical:
            continue
        source_items.append(evaluated)

    # 规划阶段产生的有效候选可在终稿阶段作为补充；先按终稿重新核验。
    if strict_body and not source_items:
        # 模型可能只返回 1-2 个；调用方会传入 planning 候选，另行合并。
        pass

    deduped = _dedupe_candidates(source_items)
    if len(deduped) < min_candidates:
        existing_ids = {
            evidence_id
            for item in deduped
            for evidence_id in item.evidence_ids
        }
        for fallback in fallback_titles or []:
            if len(deduped) >= min_candidates:
                break
            for generated in _fallback_candidates(
                fallback,
                target_audience=target_audience,
                source_stage=source_stage,
                evidence_ids=list(existing_ids),
                existing=deduped,
            ):
                if len(deduped) >= max_candidates:
                    break
                evaluated = evaluate_candidate(
                    generated,
                    evidence_store=evidence_store,
                    evidence_by_id=evidence_by_id,
                    final_content=final_content,
                    strict_body=strict_body,
                )
                if CRITICAL_RISK_FLAGS.intersection(evaluated.risk_flags):
                    continue
                if any(_similarity(evaluated.title, item.title) >= 0.82 for item in deduped):
                    continue
                deduped.append(evaluated)
                if len(deduped) >= min_candidates:
                    break
    deduped = _dedupe_candidates(deduped[:max_candidates])
    if len(deduped) < min_candidates:
        # 没有工作标题可用时，至少保证结构化候选数量，但标记为 fallback。
        base = (fallback_titles or [""])[0] or "这篇文章"
        for generated in _fallback_candidates(
            base,
            target_audience=target_audience,
            source_stage=source_stage,
            evidence_ids=[],
            existing=deduped,
        ):
            if len(deduped) >= min_candidates:
                break
            deduped.append(generated)
    if not deduped:
        raise TitleSetError("模型未返回任何可用标题候选")
    # 稳定编号与来源阶段
    for index, item in enumerate(deduped, start=1):
        deduped[index - 1] = item.model_copy(
            update={"id": f"title-{index:03d}", "source_stage": source_stage}
        )
    # 推荐：最高分；同等分数优先有差异度、事实准确度更高的候选。
    ranked = sorted(
        deduped,
        key=lambda item: (
            item.score,
            item.score_breakdown.get("factual_accuracy", 0),
            item.score_breakdown.get("differentiation", 0),
        ),
        reverse=True,
    )
    recommended = ranked[0].id
    selected = (
        selected_candidate_id
        if selected_candidate_id and any(item.id == selected_candidate_id for item in deduped)
        else recommended
    )
    generation_status = "SUCCESS" if len(deduped) >= min_candidates else "PARTIAL"
    return TitleSet(
        candidates=deduped,
        recommended_candidate_id=recommended,
        selected_candidate_id=selected,
        generation_model=model,
        prompt_version=prompt_version,
        generation_status=generation_status,
        instruction=instruction,
    )


def validate_single_candidate(
    candidate: TitleCandidate,
    *,
    evidence_store: EvidenceStore | None,
    final_content: str,
) -> TitleCandidate:
    evidence_by_id = (
        {item.evidence_id: item for item in evidence_store.items}
        if evidence_store is not None
        else {}
    )
    return evaluate_candidate(
        candidate,
        evidence_store=evidence_store,
        evidence_by_id=evidence_by_id,
        final_content=final_content,
        strict_body=True,
    )


def resolve_title_candidate(
    title_set: TitleSet | None, fallback_title: str = ""
) -> tuple[str, str]:
    """返回 (选定标题, candidate_id)，始终以 selected > recommended > fallback 解析。"""
    if title_set is not None and title_set.candidates:
        by_id = {item.id: item for item in title_set.candidates}
        for candidate_id in (
            title_set.selected_candidate_id,
            title_set.recommended_candidate_id,
        ):
            item = by_id.get(candidate_id)
            if item is not None and item.title.strip():
                return item.title.strip(), item.id
        first = title_set.candidates[0]
        if first.title.strip():
            return first.title.strip(), first.id
    return (fallback_title or "").strip(), ""


def title_catalog() -> dict[str, Any]:
    return {
        "categories": [
            {"key": key, "label": TITLE_CATEGORY_LABELS[key]}
            for key in TITLE_CATEGORIES
        ],
        "score_dimensions": [
            {
                "key": key,
                "label": TITLE_SCORE_LABELS[key],
                "disclaimer": "模型辅助判断，不是真实点击率预测" if key == "attractiveness" else "",
            }
            for key in TITLE_SCORE_DIMENSIONS
        ],
        "max_candidates": 8,
        "min_candidates": 6,
    }
