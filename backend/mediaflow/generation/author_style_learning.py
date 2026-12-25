"""基于人工终稿的作者风格学习引擎。

原则：
- 只从「用户明确确认」的人工终稿学习，单篇样本不直接认定为长期风格；
- 区分稳定风格与文章主题特征：跨样本一致性 + 最小样本数，主题词（只出现在个别文章）不会成为永久规则；
- 分析维度覆盖开头/结尾/结论/句长/段长/观点表达/口语化/常用词/标题/章节组织/事实限定/Emoji/自称；
- 学习结果是候选规则，需要用户批准后才进入生成上下文，且不静默覆盖作者原有配置。
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from typing import Any

from mediaflow.generation.style_learning import extract_style_features

# 规则推导阈值：至少 2 篇一致才视为稳定风格
MIN_STABLE_SAMPLES = 2
STABLE_CONSISTENCY_THRESHOLD = 0.6
HIGH_CONFIDENCE_THRESHOLD = 0.6
SINGLE_SAMPLE_CONFIDENCE = 0.3

# (field, label, feature_key, author_profile_field)
STYLE_DIMENSIONS: tuple[tuple[str, str, str, str | None], ...] = (
    ("fixed_opening", "开头写法", "opening_pattern", "fixed_opening"),
    ("fixed_ending", "结尾写法", "ending_pattern", "fixed_ending"),
    ("conclusion_style", "文章结论方式", "conclusion_style", None),
    ("sentence_length", "句子长度", "sentence_length", "sentence_length"),
    ("paragraph_habit", "段落长度", "paragraph_habit", "paragraph_habit"),
    ("opinion_expression", "观点表达方式", "opinion_expression", "opinion_expression"),
    ("colloquial_level", "口语化程度", "colloquial_level", "colloquial_level"),
    ("common_vocabulary", "常用词汇", "common_vocabulary", "common_vocabulary"),
    ("title_habit", "标题习惯", "title_habit", "title_habit"),
    ("section_organization", "章节组织习惯", "section_organization", None),
    ("fact_qualification", "事实限定习惯", "fact_qualification", None),
    ("emoji_usage", "Emoji 使用习惯", "emoji_usage", "emoji_usage"),
    ("self_reference", "自称方式", "self_reference", "self_reference"),
)

DIMENSION_BY_FIELD: dict[str, tuple[str, str, str, str | None]] = {
    item[0]: item for item in STYLE_DIMENSIONS
}
PROFILE_FIELD_BY_RULE_FIELD: dict[str, str] = {
    item[0]: item[3] for item in STYLE_DIMENSIONS if item[3]
}
RULE_FIELD_BY_PROFILE_FIELD: dict[str, str] = {
    item[3]: item[0] for item in STYLE_DIMENSIONS if item[3]
}

_FACT_QUALIFIER_WORDS = (
    "项目方",
    "官方",
    "声称",
    "宣称",
    "公布",
    "声明",
    "可能",
    "也许",
    "或许",
    "尚未",
    "预计",
    "有待",
    "不确定",
    "仅供参考",
    "初步",
    "据",
)
_HEADING_RE = re.compile(r"^#{1,6}\s+.+$", re.MULTILINE)


def _paragraphs(content: str) -> list[str]:
    blocks = re.split(r"\n\s*\n", (content or "").replace("\r\n", "\n"))
    return [block.strip() for block in blocks if block.strip()]


def _section_organization(content: str) -> str:
    headings = _HEADING_RE.findall(content or "")
    count = len(headings)
    if count == 0:
        return "不使用小标题，按自然段推进"
    if count <= 2:
        return "使用 1-2 个小标题分节，结构简洁"
    if count <= 4:
        return "使用 3-4 个小标题分节，层级清晰"
    return "多小标题分节，按小节密集展开"


def _fact_qualification(content: str) -> str:
    text = content or ""
    hits = sum(text.count(word) for word in _FACT_QUALIFIER_WORDS)
    if hits >= 2:
        return "区分事实与观点：对项目方/官方说法使用限定语，并标注不确定信息"
    return "事实陈述直接，较少使用限定语"


def _conclusion_style(content: str) -> str:
    tail = (content or "").strip()[-220:]
    if any(word in tail for word in ("总之", "综上", "总结")):
        return "以总结回扣核心判断收束"
    if any(word in tail for word in ("建议", "不妨", "试试", "下一步", "行动")):
        return "以行动建议收束"
    if "？" in tail or "?" in tail:
        return "以开放问题收束"
    return "以明确判断或展望收束"


def extract_extended_style_features(content: str, title: str = "") -> dict[str, Any]:
    """在通用风格特征基础上补充章节组织/事实限定/结论方式。"""
    features = extract_style_features(content, title=title)
    features.update(
        {
            "section_organization": _section_organization(content),
            "fact_qualification": _fact_qualification(content),
            "conclusion_style": _conclusion_style(content),
        }
    )
    return features


def _final_values(features: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for field, _label, feature_key, _profile_field in STYLE_DIMENSIONS:
        value = features.get(feature_key)
        if isinstance(value, list):
            values[field] = list(value)
        elif value is None:
            values[field] = ""
        else:
            values[field] = str(value)
    return values


def diff_article_content(ai_content: str, final_content: str) -> dict[str, Any]:
    """比较 AI 原稿与人工终稿：保存结构化差异摘要，不直接塞进 Prompt。"""
    ai_text = (ai_content or "").replace("\r\n", "\n")
    final_text = (final_content or "").replace("\r\n", "\n")
    ai_paragraphs = _paragraphs(ai_text)
    final_paragraphs = _paragraphs(final_text)
    matcher = difflib.SequenceMatcher(None, ai_paragraphs, final_paragraphs)
    modified: list[dict[str, str]] = []
    added = 0
    removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            added += j2 - j1
        elif tag == "delete":
            removed += i2 - i1
        elif tag == "replace":
            removed += i2 - i1
            added += j2 - j1
            for offset in range(min(i2 - i1, j2 - j1)):
                modified.append(
                    {
                        "ai": ai_paragraphs[i1 + offset][:240],
                        "final": final_paragraphs[j1 + offset][:240],
                    }
                )
    line_diff = "\n".join(
        difflib.unified_diff(
            ai_text.splitlines(),
            final_text.splitlines(),
            fromfile="ai_draft",
            tofile="final_draft",
            lineterm="",
        )
    )
    if len(line_diff) > 4000:
        line_diff = line_diff[:4000] + "\n...（差异过长已截断）"
    changed = bool(added or removed or modified or ai_text != final_text)
    return {
        "changed": changed,
        "ai_char_count": len(ai_text),
        "final_char_count": len(final_text),
        "char_delta": len(final_text) - len(ai_text),
        "added_paragraphs": added,
        "removed_paragraphs": removed,
        "modified_paragraphs": modified[:20],
        "unified_diff": line_diff,
        "summary": (
            "人工终稿与 AI 原稿一致"
            if not changed
            else f"人工终稿相对 AI 原稿修改：新增 {added} 段、删除 {removed} 段、改写 {len(modified)} 段"
        ),
    }


def _normalize_value(value: Any) -> Any:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if value is None:
        return ""
    return str(value).strip()


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, list) or isinstance(right, list):
        return sorted(str(x) for x in (left or [])) == sorted(str(x) for x in (right or []))
    return str(left or "").strip() == str(right or "").strip()


def analyze_edit_sample(
    ai_content: str,
    final_content: str,
    *,
    ai_title: str = "",
    final_title: str = "",
) -> dict[str, Any]:
    """分析单篇「AI 原稿 → 人工终稿」的修改行为，输出可解释特征与差异。"""
    ai_features = extract_extended_style_features(ai_content, title=ai_title)
    final_features = extract_extended_style_features(final_content, title=final_title)
    ai_values = _final_values(ai_features)
    final_values = _final_values(final_features)
    edited_dimensions: list[str] = []
    for field, _label, _feature_key, _profile_field in STYLE_DIMENSIONS:
        if not _values_equal(ai_values.get(field), final_values.get(field)):
            edited_dimensions.append(field)
    diff = diff_article_content(ai_content, final_content)
    # 主题特征：只出现在终稿且不在 AI 原稿的高频词（可能来自文章主题，不直接成为长期词汇规则）
    ai_vocab = set(ai_values.get("common_vocabulary") or [])
    final_vocab = set(final_values.get("common_vocabulary") or [])
    topic_vocabulary = sorted(final_vocab - ai_vocab)
    return {
        "ai_features": ai_features,
        "final_features": final_features,
        "final_values": final_values,
        "edited_dimensions": edited_dimensions,
        "topic_vocabulary": topic_vocabulary,
        "diff": diff,
        "summary": (
            f"识别到 {len(edited_dimensions)} 个表达维度被人工修改；"
            + str(diff.get("summary") or "")
        ),
    }


def _confidence(support: int, total: int) -> float:
    consistency = support / max(1, total)
    return round(min(0.95, 0.35 + 0.15 * min(support, 3) + 0.15 * consistency), 2)


def _rule_text(label: str, value: Any) -> str:
    if isinstance(value, list):
        text = "、".join(str(item) for item in value if str(item).strip())
    else:
        text = str(value or "").strip()
    return f"{label}：{text}"


def _sample_values(sample: dict[str, Any]) -> dict[str, Any]:
    analysis = sample.get("analysis") if isinstance(sample.get("analysis"), dict) else {}
    values = analysis.get("final_values")
    if isinstance(values, dict):
        return values
    features = extract_extended_style_features(
        str(sample.get("final_content") or ""),
        title=str(sample.get("final_title") or ""),
    )
    return _final_values(features)


def _sample_analysis(sample: dict[str, Any]) -> dict[str, Any]:
    analysis = sample.get("analysis") if isinstance(sample.get("analysis"), dict) else {}
    return analysis


def derive_learned_rule_candidates(
    samples: list[dict[str, Any]],
    *,
    min_samples: int = MIN_STABLE_SAMPLES,
    consistency_threshold: float = STABLE_CONSISTENCY_THRESHOLD,
) -> list[dict[str, Any]]:
    """跨确认终稿聚合稳定作者风格规则（按文章类型作用域，区分稳定风格与主题特征）。

    - 至少 min_samples 篇样本且一致率达到阈值才生成稳定规则；
    - 单篇样本只在用户实际修改过的维度生成低置信度候选（常用词汇不生成），不直接认定为长期风格；
    - 常用词汇要求跨多篇样本出现，单篇主题词（如某篇提到 Rust）不会成为永久规则。
    """
    cleaned: list[dict[str, Any]] = []
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        sample_id = str(sample.get("id") or "").strip()
        if not sample_id:
            continue
        cleaned.append({**sample, "id": sample_id})
    if not cleaned:
        return []

    distinct_types = {str(sample.get("article_type") or "").strip() for sample in cleaned}
    scopes: list[tuple[str, list[dict[str, Any]]]] = []
    if len(distinct_types) == 1 and next(iter(distinct_types)):
        scopes.append((next(iter(distinct_types)), cleaned))
    else:
        scopes.append(("", cleaned))
        by_type: dict[str, list[dict[str, Any]]] = {}
        for sample in cleaned:
            type_key = str(sample.get("article_type") or "").strip()
            if type_key:
                by_type.setdefault(type_key, []).append(sample)
        for type_key in sorted(by_type):
            scopes.append((type_key, by_type[type_key]))

    candidates: list[dict[str, Any]] = []
    for scope_type, group in scopes:
        group_size = len(group)
        values_by_sample = [(sample, _sample_values(sample)) for sample in group]
        for field, label, _feature_key, _profile_field in STYLE_DIMENSIONS:
            if field == "common_vocabulary":
                token_support: Counter[str] = Counter()
                token_samples: dict[str, list[str]] = {}
                for sample, values in values_by_sample:
                    vocab = values.get("common_vocabulary") or []
                    if not isinstance(vocab, list):
                        continue
                    for token in {str(item).strip() for item in vocab if str(item).strip()}:
                        token_support[token] += 1
                        token_samples.setdefault(token, []).append(sample["id"])
                if group_size < min_samples:
                    # 单篇样本不生成常用词汇规则：文章主题词不应成为永久风格
                    continue
                qualified = [
                    token
                    for token, support in token_support.items()
                    if support >= min_samples
                    and support / group_size >= consistency_threshold
                ]
                if not qualified:
                    continue
                qualified.sort(key=lambda token: (-token_support[token], token))
                qualified = qualified[:12]
                source_ids: list[str] = []
                for token in qualified:
                    for sample_id in token_samples.get(token, []):
                        if sample_id not in source_ids:
                            source_ids.append(sample_id)
                support_count = len(source_ids)
                if support_count < min_samples:
                    continue
                edited_hits = sum(
                    1
                    for sample, _values in values_by_sample
                    if sample["id"] in source_ids
                    and "common_vocabulary" in (_sample_analysis(sample).get("edited_dimensions") or [])
                )
                evidence = (
                    f"基于 {group_size} 篇确认终稿，{support_count} 篇共同出现这些高频词"
                    f"（跨样本出现才保留，主题专属词已排除）；其中 {edited_hits} 篇相对 AI 原稿有修改"
                )
                candidates.append(
                    {
                        "field": field,
                        "category": field,
                        "label": label,
                        "article_type": scope_type,
                        "platform": "",
                        "learned_rule": _rule_text(label, qualified),
                        "rule_value": qualified,
                        "description": f"从 {support_count} 篇确认终稿学习：{evidence}",
                        "evidence": evidence,
                        "confidence": _confidence(support_count, group_size),
                        "sample_count": support_count,
                        "source_samples": source_ids,
                        "status": "proposed",
                    }
                )
                continue

            counter: Counter[str] = Counter()
            raw_values: dict[str, Any] = {}
            source_by_value: dict[str, list[str]] = {}
            for sample, values in values_by_sample:
                normalized = _normalize_value(values.get(field))
                if isinstance(normalized, list):
                    key = "、".join(normalized)
                else:
                    key = normalized
                if not key:
                    continue
                counter[key] += 1
                raw_values.setdefault(key, normalized)
                source_by_value.setdefault(key, []).append(sample["id"])
            if not counter:
                continue

            if group_size >= min_samples:
                winning_key, support = counter.most_common(1)[0]
                consistency = support / group_size
                if support < min_samples or consistency < consistency_threshold:
                    continue
                source_ids = source_by_value[winning_key]
                value = raw_values[winning_key]
                edited_hits = sum(
                    1
                    for sample, _values in values_by_sample
                    if sample["id"] in source_ids
                    and field in (_sample_analysis(sample).get("edited_dimensions") or [])
                )
                evidence = (
                    f"基于 {group_size} 篇确认终稿，{support} 篇一致"
                    f"（一致率 {round(consistency * 100)}%）；其中 {edited_hits} 篇相对 AI 原稿修改了该维度"
                )
                candidates.append(
                    {
                        "field": field,
                        "category": field,
                        "label": label,
                        "article_type": scope_type,
                        "platform": "",
                        "learned_rule": _rule_text(label, value),
                        "rule_value": value,
                        "description": f"从 {support} 篇确认终稿学习：{evidence}",
                        "evidence": evidence,
                        "confidence": _confidence(support, group_size),
                        "sample_count": support,
                        "source_samples": source_ids,
                        "status": "proposed",
                    }
                )
                continue

            # 单篇样本：只对用户实际修改过的维度给出低置信度候选，不直接认定为长期风格
            sample = group[0]
            analysis = _sample_analysis(sample)
            edited = analysis.get("edited_dimensions") or []
            if field not in edited:
                continue
            winning_key, _count = counter.most_common(1)[0]
            value = raw_values[winning_key]
            evidence = (
                "仅 1 篇确认终稿样本且该维度被人工修改；未达到稳定风格阈值"
                f"（至少 {min_samples} 篇一致），暂不作为长期风格注入生成"
            )
            candidates.append(
                {
                    "field": field,
                    "category": field,
                    "label": label,
                    "article_type": scope_type,
                    "platform": "",
                    "learned_rule": _rule_text(label, value),
                    "rule_value": value,
                    "description": f"单篇样本候选：{evidence}",
                    "evidence": evidence,
                    "confidence": SINGLE_SAMPLE_CONFIDENCE,
                    "sample_count": 1,
                    "source_samples": [sample["id"]],
                    "status": "proposed",
                }
            )
    return candidates
