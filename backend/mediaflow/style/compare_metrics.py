"""A/B/C 对比的确定性指标（Prompt 05 第三节）。

原则：
- 所有指标都来自确定性文本分析（正则/统计/序列相似度）+ 素材数值核对 + 与人工终稿的距离；
- 不使用模型自评分作为「C 更好」的依据；AI 只负责生成，结论交给确定性指标与人工反馈；
- 覆盖：标题、开头、第一人称、观点表达、文章结构、章节组织、段落节奏、视觉结构、
  结尾、作者签名、事实准确性。
"""

from __future__ import annotations

import difflib
import math
import re
from typing import Any

from mediaflow.style.ab_service import analyze_text_style, match_rules

METHOD_NOTE = (
    "对比指标全部为确定性文本分析（结构/句式/视觉统计、素材数值核对、与人工终稿的文本距离），"
    "不采用模型自评分作为「C 更好」的证明；最终判断以人工终稿与人工反馈为准。"
)

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")
_HEADING_RE = re.compile(r"^#{2,6}\s+")
_ORDERED_PREFIX_RE = re.compile(r"^(\s*)(?:\d+[.)、]\s+)")
_HEADING_NUMBER_RE = re.compile(r"^(#{2,6}\s+)\d+[.)、]\s+")
_BOLD_RE = re.compile(r"\*\*[^*\n]+\*\*")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_TABLE_ROW_RE = re.compile(r"^\s*\|.+\|\s*$")
_SELF_INTRO_RE = re.compile(r"(?:大家好|你好)[，,、\s]*我是|^我是[^，,。\n]{1,24}[，,。]")
_SIGNATURE_LIKE_RE = re.compile(r"^(?:——|—|作者[:：]|文[:：]|文/|@)")
_MECHANICAL_PHRASES = (
    "首先", "其次", "综上所述", "总而言之", "值得注意的是", "不难发现", "由此可见",
    "在当今", "不仅如此", "让我们一起", "赋能", "引领变革", "众所周知", "总的来说",
)
_HOLLOW_PHRASES = (
    "综上所述", "总而言之", "由此可见", "总的来说", "不难发现", "值得注意的是",
    "让我们一起", "未来可期", "相信在不久的将来", "值得关注的是", "毋庸置疑", "众所周知",
)
_JUDGMENT_MARKERS = ("我认为", "我的判断", "在我看来", "更准确地说", "关键是", "本质上", "实际上", "我更倾向")
_UNCERTAINTY_MARKERS = ("可能", "或许", "大概率", "不确定", "尚不清楚", "待验证", "未必", "据称", "尚未证实")
_FIRST_PERSON = ("我们", "我", "笔者")
_SECOND_PERSON = ("你们", "你")
_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_PATH_MENTION_RE = re.compile(
    r"(?<![\w/])(?:[\w.-]+/)+[\w.-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|rb|php|sh|yaml|yml|json|toml|md)"
)
_COLLOQUIAL_MARKERS = (
    "其实", "说白了", "简单说", "老实说", "说实话", "你可能会", "很多人",
    "一下子就", "也就是说", "不过", "咱们", "对吧", "是不是", "换句话说",
)
_HOOK_MARKERS = (
    "？", "?", "如果", "为什么", "别再", "终于", "没想到", "注意", "警惕", "真相",
)

FEATURE_SCALES: tuple[tuple[str, float], ...] = (
    ("avg_sentence_len", 50.0),
    ("short_sentence_ratio", 1.0),
    ("question_sentence_ratio", 1.0),
    ("mechanical_per_k", 10.0),
    ("first_person_per_k", 20.0),
    ("judgment_per_k", 10.0),
    ("uncertainty_per_k", 10.0),
    ("avg_paragraph_len", 200.0),
    ("headings_per_k", 10.0),
    ("list_items_per_k", 20.0),
    ("code_blocks_per_k", 5.0),
    ("info_density", 100.0),
    ("question_heading_ratio", 1.0),
)


def non_space_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def extract_title_and_body(text: str) -> tuple[str, str]:
    """从生成结果中拆分标题与正文：第一行 # 标题 作为标题，否则标题为空。"""
    raw = (text or "").strip()
    lines = raw.splitlines()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("# "):
            title = stripped[2:].strip().lstrip("#").strip()
            body = "\n".join(lines[index + 1 :]).strip()
            return title[:255], body
        break
    return "", raw


def _number_tokens(text: str) -> set[str]:
    """提取数值 token（忽略 Markdown 有序列表序号与标题编号前缀）。"""
    cleaned_lines: list[str] = []
    for line in (text or "").splitlines():
        line = _ORDERED_PREFIX_RE.sub(r"\1", line)
        line = _HEADING_NUMBER_RE.sub(r"\1", line)
        cleaned_lines.append(line)
    cleaned = "\n".join(cleaned_lines)
    tokens: set[str] = set()
    for match in _NUMBER_RE.findall(cleaned):
        token = match.rstrip("%").replace(",", "")
        try:
            number = float(token)
        except ValueError:
            continue
        if number.is_integer():
            tokens.add(str(int(number)))
        else:
            tokens.add(f"{round(number, 6)}".rstrip("0").rstrip("."))
    return tokens


def check_fact_accuracy(content: str, *, material_text: str, facts: list[str] | None = None) -> dict[str, Any]:
    """事实准确性（确定性）：生成正文中出现但素材/事实清单中没有的数值即视为编造嫌疑。"""
    source_text = (material_text or "") + "\n" + "\n".join(facts or [])
    source_numbers = _number_tokens(source_text)
    variant_numbers = _number_tokens(content or "")
    fabricated = sorted(variant_numbers - source_numbers)
    covered = variant_numbers & source_numbers
    coverage = round(len(covered) / len(source_numbers), 2) if source_numbers else 1.0
    return {
        "material_number_count": len(source_numbers),
        "variant_number_count": len(variant_numbers),
        "fabricated_numbers": fabricated[:20],
        "fabricated_count": len(fabricated),
        "coverage_ratio": coverage,
        "passed": len(fabricated) == 0,
        "checked_against": "素材与事实清单中的数值",
    }


def _paragraphs(body: str) -> list[str]:
    return [
        part.strip()
        for part in re.split(r"\n\s*\n", body or "")
        if part.strip() and not _HEADING_RE.match(part.strip())
    ]


def _headings(body: str) -> list[str]:
    result: list[str] = []
    for line in (body or "").splitlines():
        stripped = line.strip()
        if _HEADING_RE.match(stripped):
            result.append(re.sub(r"^#{2,6}\s+", "", stripped).strip())
    return result


def _visual_structure(body: str) -> dict[str, Any]:
    lines = (body or "").splitlines()
    code_blocks = len(re.findall(r"```", body or "")) // 2
    inline_code = len(re.findall(r"`[^`\n]+`", body or ""))
    list_items = len([line for line in lines if re.match(r"^\s*(?:[-*+]|\d+[.)、])\s+", line)])
    blockquotes = len([line for line in lines if line.strip().startswith(">")])
    images = len(_IMAGE_RE.findall(body or ""))
    bold = len(_BOLD_RE.findall(body or ""))
    tables = len([line for line in lines if _TABLE_ROW_RE.match(line)])
    return {
        "code_blocks": code_blocks,
        "inline_code": inline_code,
        "list_items": list_items,
        "blockquotes": blockquotes,
        "images": images,
        "bold": bold,
        "table_rows": tables,
        "headings": len(_headings(body)),
    }


def _trailing_line(text: str) -> str:
    for line in reversed((text or "").splitlines()):
        if line.strip():
            return line.strip()
    return ""


def analyze_variant(
    title: str,
    content: str,
    *,
    rules: list[dict] | None = None,
    brand_segments: dict[str, str] | None = None,
) -> dict[str, Any]:
    """单个版本（A/B/C）的 11 维确定性指标。"""
    body = content or ""
    segments = brand_segments or {}
    base = analyze_text_style(body, title=title or "")
    chars = max(base["chars"], 1)
    per_k = 1000.0 / chars

    paragraphs = _paragraphs(body)
    paragraph_lengths = [non_space_len(p) for p in paragraphs]
    avg_paragraph = (
        sum(paragraph_lengths) / len(paragraph_lengths) if paragraph_lengths else 0.0
    )
    variance = (
        sum((n - avg_paragraph) ** 2 for n in paragraph_lengths) / len(paragraph_lengths)
        if paragraph_lengths
        else 0.0
    )
    headings = _headings(body)
    question_headings = [h for h in headings if "？" in h or "?" in h]
    opening = paragraphs[0] if paragraphs else ""
    ending = paragraphs[-1] if paragraphs else ""
    visual = _visual_structure(body)
    mechanical_per_k = round(base["mechanical_phrases"] * per_k, 2)
    first_person_per_k = round(base["first_person"] * per_k, 2)
    judgment_per_k = round(base["judgment"] * per_k, 2)
    uncertainty_per_k = round(base["uncertainty"] * per_k, 2)
    headings_per_k = round(len(headings) * per_k, 2)
    list_per_k = round(visual["list_items"] * per_k, 2)
    code_per_k = round(visual["code_blocks"] * per_k, 2)

    expected_opening = str(segments.get("opening") or "").strip()
    expected_ending = str(segments.get("ending") or "").strip()
    expected_signature = str(segments.get("signature") or "").strip()
    signature_present = bool(expected_signature) and expected_signature in body
    trailing = _trailing_line(body)
    signature_like = trailing if _SIGNATURE_LIKE_RE.match(trailing) else ""
    if expected_signature and expected_signature in trailing:
        signature_like = trailing
    # 结尾取「最后一个非签名段落」，避免独立的签名行吞掉固定结尾
    if len(paragraphs) >= 2 and ending == trailing and (
        signature_like or (expected_signature and expected_signature in ending)
    ):
        ending = paragraphs[-2]

    title_text = (title or "").strip()
    rule_hits = match_rules(body, rules or []) if rules else []
    hit_count = len([item for item in rule_hits if item.get("hit")])
    # 风格指标（供文章类型/作者风格对照使用，确定性统计）
    emoji_count = len(_EMOJI_RE.findall(body))
    colloquial_count = sum(body.count(marker) for marker in _COLLOQUIAL_MARKERS)
    second_person_count = sum(body.count(word) for word in _SECOND_PERSON)
    source_path_mentions = len(_PATH_MENTION_RE.findall(body))
    question_heading_ratio = (
        round(len(question_headings) / len(headings), 2) if headings else 0.0
    )
    subhead_density = round(len(headings) / len(paragraphs), 2) if paragraphs else 0.0
    opening_head = opening[:80]
    hook_opening = bool(opening) and (
        any(marker in opening_head for marker in _HOOK_MARKERS)
        or bool(re.match(r"^[\s#*>\-\d]", opening))
    )
    style_metrics = {
        "emoji_count": emoji_count,
        "emoji_per_k": round(emoji_count * per_k, 2),
        "colloquial_marker_per_k": round(colloquial_count * per_k, 2),
        "question_heading_ratio": question_heading_ratio,
        "avg_paragraph_len": round(avg_paragraph, 1),
        "subhead_density": subhead_density,
        "source_path_mentions": source_path_mentions,
        "source_path_mentions_per_k": round(source_path_mentions * per_k, 2),
        "second_person_count": second_person_count,
        "second_person_per_k": round(second_person_count * per_k, 2),
        "hook_opening": hook_opening,
    }

    return {
        "chars": base["chars"],
        "title": {
            "text": title_text,
            "length": len(title_text),
            "is_question": bool("？" in title_text or "?" in title_text),
            "has_number": bool(_NUMBER_RE.search(title_text)),
            "has_colon": bool("：" in title_text or ":" in title_text),
        },
        "opening": {
            "text": opening[:140],
            "type": base["opening_type"],
            "chars": non_space_len(opening),
            "self_intro": bool(_SELF_INTRO_RE.search(opening)),
            "first_person_count": sum(opening.count(word) for word in _FIRST_PERSON),
            "contains_configured_opening": bool(expected_opening) and expected_opening in opening,
        },
        "first_person": {
            "count": base["first_person"],
            "per_k": first_person_per_k,
        },
        "opinion": {
            "judgment_count": base["judgment"],
            "judgment_per_k": judgment_per_k,
            "uncertainty_count": base["uncertainty"],
            "uncertainty_per_k": uncertainty_per_k,
        },
        "structure": {
            "heading_count": len(headings),
            "headings": headings[:20],
            "question_heading_ratio": round(
                len(question_headings) / len(headings), 2
            ) if headings else 0.0,
            "questions": len(question_headings),
        },
        "paragraph_rhythm": {
            "paragraphs": len(paragraphs),
            "avg_paragraph_len": round(avg_paragraph, 1),
            "paragraph_len_std": round(math.sqrt(variance), 1),
            "sentences": base["sentences"],
            "avg_sentence_len": base["avg_sentence_len"],
            "short_sentence_ratio": base["short_sentence_ratio"],
            "question_sentence_ratio": base["question_sentence_ratio"],
        },
        "visual_structure": visual,
        "ending": {
            "text": ending[-140:],
            "hollow": base["ending_hollow"],
            "contains_configured_ending": bool(expected_ending) and expected_ending in ending,
        },
        "signature": {
            "configured": bool(expected_signature),
            "expected": expected_signature[:120],
            "present": signature_present,
            "signature_like": signature_like[:120],
        },
        "facts": {
            "numbers": base["numbers"],
            "code_blocks": visual["code_blocks"],
        },
        "rule_hits": rule_hits,
        "rule_hit_summary": {
            "total": len(rules or []),
            "hit": hit_count,
        },
        "features": {
            "avg_sentence_len": base["avg_sentence_len"],
            "short_sentence_ratio": base["short_sentence_ratio"],
            "question_sentence_ratio": base["question_sentence_ratio"],
            "mechanical_per_k": mechanical_per_k,
            "first_person_per_k": first_person_per_k,
            "judgment_per_k": judgment_per_k,
            "uncertainty_per_k": uncertainty_per_k,
            "avg_paragraph_len": round(avg_paragraph, 1),
            "headings_per_k": headings_per_k,
            "list_items_per_k": list_per_k,
            "code_blocks_per_k": code_per_k,
            "info_density": base["info_density"],
            "question_heading_ratio": question_heading_ratio,
            "emoji_per_k": style_metrics["emoji_per_k"],
            "colloquial_per_k": style_metrics["colloquial_marker_per_k"],
            "second_person_per_k": style_metrics["second_person_per_k"],
            "source_path_mentions_per_k": style_metrics["source_path_mentions_per_k"],
            "subhead_density": subhead_density,
        },
        "style_metrics": style_metrics,
        "mechanical_phrases": base["mechanical_phrases"],
        "first_person_count": base["first_person"],
        "judgment_count": base["judgment"],
        "paragraphs": len(paragraphs),
        "headings": headings,
    }


def _bigrams(text: str) -> set[str]:
    compact = re.sub(r"\s+", "", text or "")
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[i : i + 2] for i in range(len(compact) - 1)}


def text_similarity(left: str, right: str) -> float:
    """Dice 二元组相似度（0-1，确定性）。"""
    a, b = _bigrams(left), _bigrams(right)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return round(2 * len(a & b) / (len(a) + len(b)), 3)


def _sequence_similarity(left: list[str], right: list[str]) -> float:
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    return round(
        difflib.SequenceMatcher(None, "\n".join(left), "\n".join(right)).ratio(), 3
    )


def build_feature_vector(metrics: dict[str, Any]) -> dict[str, float]:
    features = metrics.get("features") or {}
    return {key: float(features.get(key) or 0.0) for key, _scale in FEATURE_SCALES}


def feature_distance(left: dict[str, Any], right: dict[str, Any]) -> float:
    """归一化风格特征平均绝对差（越小越接近，0-1.5）。"""
    lv, rv = build_feature_vector(left), build_feature_vector(right)
    total = 0.0
    for key, scale in FEATURE_SCALES:
        total += min(1.5, abs(lv.get(key, 0.0) - rv.get(key, 0.0)) / max(scale, 1e-6))
    return round(total / len(FEATURE_SCALES), 4)


def closeness_to_reference(metrics: dict[str, Any], reference_metrics: dict[str, Any]) -> dict[str, Any]:
    """单个版本与人工终稿的确定性接近度（0-100，越高越接近）。"""
    style_distance = feature_distance(metrics, reference_metrics)
    style_similarity = max(0.0, 1.0 - style_distance)
    structure_similarity = _sequence_similarity(
        list(metrics.get("structure", {}).get("headings") or []),
        list(reference_metrics.get("structure", {}).get("headings") or []),
    )
    opening_similarity = text_similarity(
        str(metrics.get("opening", {}).get("text") or ""),
        str(reference_metrics.get("opening", {}).get("text") or ""),
    )
    ending_similarity = text_similarity(
        str(metrics.get("ending", {}).get("text") or ""),
        str(reference_metrics.get("ending", {}).get("text") or ""),
    )
    title_similarity = text_similarity(
        str(metrics.get("title", {}).get("text") or ""),
        str(reference_metrics.get("title", {}).get("text") or ""),
    )
    def _signature_presence(item: dict[str, Any]) -> bool:
        signature = item.get("signature") or {}
        return bool(signature.get("present") or signature.get("signature_like"))

    signature_consistency = 1.0 if (
        _signature_presence(metrics) == _signature_presence(reference_metrics)
    ) else 0.0
    score = 100.0 * (
        0.40 * style_similarity
        + 0.20 * structure_similarity
        + 0.15 * opening_similarity
        + 0.10 * ending_similarity
        + 0.10 * title_similarity
        + 0.05 * signature_consistency
    )
    return {
        "score": round(score, 1),
        "style_distance": style_distance,
        "style_similarity": round(style_similarity, 3),
        "structure_similarity": structure_similarity,
        "opening_similarity": opening_similarity,
        "ending_similarity": ending_similarity,
        "title_similarity": title_similarity,
        "signature_consistency": signature_consistency,
        "rule_hits": (metrics.get("rule_hit_summary") or {}).get("hit", 0),
    }


def _delta_tables(metrics_by_variant: dict[str, dict[str, Any]]) -> dict[str, Any]:
    keys = list(metrics_by_variant.keys())
    result: dict[str, dict[str, float]] = {}
    for index, left in enumerate(keys):
        for right in keys[index + 1 :]:
            pair_key = f"{left}_{right}"
            lf = metrics_by_variant[left].get("features") or {}
            rf = metrics_by_variant[right].get("features") or {}
            result[pair_key] = {
                key: round(float(rf.get(key) or 0.0) - float(lf.get(key) or 0.0), 2)
                for key, _scale in FEATURE_SCALES
            }
    return result


def _dimension_rows(metrics_by_variant: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    def pick(key: str) -> dict[str, Any]:
        return {variant: metrics.get(key) for variant, metrics in metrics_by_variant.items()}

    return [
        {"key": "title", "label": "标题", "values": pick("title")},
        {"key": "opening", "label": "开头", "values": pick("opening")},
        {"key": "first_person", "label": "第一人称表达", "values": pick("first_person")},
        {"key": "opinion", "label": "观点表达", "values": pick("opinion")},
        {"key": "structure", "label": "文章结构", "values": pick("structure")},
        {"key": "paragraph_rhythm", "label": "段落节奏", "values": pick("paragraph_rhythm")},
        {"key": "visual_structure", "label": "视觉结构", "values": pick("visual_structure")},
        {"key": "ending", "label": "结尾", "values": pick("ending")},
        {"key": "signature", "label": "作者签名", "values": pick("signature")},
        {"key": "facts", "label": "事实准确性", "values": pick("facts")},
        {"key": "rule_hits", "label": "规则命中", "values": {
            variant: metrics.get("rule_hit_summary") for variant, metrics in metrics_by_variant.items()
        }},
    ]


def build_comparison(
    variants: dict[str, dict[str, Any]],
    *,
    rules: list[dict] | None = None,
    material_text: str = "",
    facts: list[str] | None = None,
    brand_segments: dict[str, str] | None = None,
    reference_text: str = "",
    reference_title: str = "",
) -> dict[str, Any]:
    """对可用版本（A/B/C 任意子集）做确定性对比，并可选计算与人工终稿的接近度。"""
    metrics_by_variant: dict[str, dict[str, Any]] = {}
    fact_by_variant: dict[str, dict[str, Any]] = {}
    for variant, item in variants.items():
        title = str(item.get("title") or "")
        content = str(item.get("content") or "")
        metrics = analyze_variant(
            title,
            content,
            rules=rules if variant == "C" else [],
            brand_segments=brand_segments,
        )
        metrics_by_variant[variant] = metrics
        fact_by_variant[variant] = check_fact_accuracy(
            content, material_text=material_text, facts=facts
        )
        metrics["facts"] = {
            **metrics.get("facts", {}),
            **fact_by_variant[variant],
        }

    # 两两文本差异（验证 A/B/C 差异是否真实存在）
    order = [key for key in ("A", "B", "C") if key in variants]
    pairwise: dict[str, Any] = {}
    for index, left in enumerate(order):
        for right in order[index + 1 :]:
            left_text = str(variants[left].get("content") or "")
            right_text = str(variants[right].get("content") or "")
            similarity = text_similarity(left_text, right_text)
            left_facts = fact_by_variant[left]
            right_facts = fact_by_variant[right]
            metric_gaps: dict[str, float] = {}
            for key in (
                "first_person_count", "judgment_count", "mechanical_phrases",
                "paragraphs",
            ):
                metric_gaps[key] = round(
                    float(metrics_by_variant[right].get(key) or 0)
                    - float(metrics_by_variant[left].get(key) or 0), 2
                )
            metric_gaps["headings"] = round(
                float(metrics_by_variant[right]["structure"]["heading_count"])
                - float(metrics_by_variant[left]["structure"]["heading_count"]), 2
            )
            metric_gaps["fabricated_numbers"] = round(
                float(right_facts["fabricated_count"]) - float(left_facts["fabricated_count"]), 2
            )
            significant = similarity < 0.97 or any(
                abs(value) >= 1 for value in metric_gaps.values()
            )
            pairwise[f"{left}_{right}"] = {
                "text_similarity": similarity,
                "different": significant,
                "identical": re.sub(r"\s+", "", left_text) == re.sub(r"\s+", "", right_text),
                "metric_gaps": metric_gaps,
                "signature_gap": bool(
                    metrics_by_variant[right]["signature"]["present"]
                ) - bool(metrics_by_variant[left]["signature"]["present"]),
                "opening_gap": bool(
                    metrics_by_variant[right]["opening"]["contains_configured_opening"]
                ) - bool(metrics_by_variant[left]["opening"]["contains_configured_opening"]),
            }

    reference: dict[str, Any] | None = None
    if (reference_text or "").strip():
        ref_title, ref_body = extract_title_and_body(reference_text)
        ref_metrics = analyze_variant(ref_title or reference_title, ref_body)
        ref_metrics["facts"] = {
            **ref_metrics.get("facts", {}),
            **check_fact_accuracy(ref_body, material_text=material_text, facts=facts),
        }
        closeness = {
            variant: closeness_to_reference(metrics_by_variant[variant], ref_metrics)
            for variant in order
        }
        ranked = sorted(order, key=lambda v: (-closeness[v]["score"], order.index(v)))
        closer = ranked[0] if ranked else ""
        deltas: dict[str, float] = {}
        if "C" in closeness:
            for other in ("A", "B"):
                if other in closeness:
                    deltas[f"C_minus_{other}"] = round(
                        closeness["C"]["score"] - closeness[other]["score"], 1
                    )
        reference = {
            "provided": True,
            "title": ref_title or reference_title,
            "closeness": closeness,
            "ranking": ranked,
            "closer": closer,
            "deltas": deltas,
            "reference_metrics": {
                "title": ref_metrics["title"],
                "opening": ref_metrics["opening"],
                "structure": ref_metrics["structure"],
                "paragraph_rhythm": ref_metrics["paragraph_rhythm"],
                "visual_structure": ref_metrics["visual_structure"],
                "ending": ref_metrics["ending"],
                "signature": ref_metrics["signature"],
                "facts": ref_metrics["facts"],
                "first_person": ref_metrics["first_person"],
                "opinion": ref_metrics["opinion"],
            },
        }

    highlights: list[str] = []
    warnings: list[str] = []

    # 差异真实性摘要
    diff_pairs = [
        f"{pair} 文本相似度 {info['text_similarity']}"
        for pair, info in pairwise.items()
        if info["different"]
    ]
    if diff_pairs:
        highlights.append("版本差异真实存在：" + "；".join(diff_pairs))
    elif len(order) > 1:
        warnings.append("A/B/C 输出文本高度相似，请检查是否配置了作者品牌/风格规则/终稿语料")

    if "C" in metrics_by_variant and "A" in metrics_by_variant:
        cf, af = metrics_by_variant["C"]["features"], metrics_by_variant["A"]["features"]
        highlights.append(
            f"第一人称（每千字）：A {af['first_person_per_k']} → C {cf['first_person_per_k']}；"
            f"个人判断（每千字）：A {af['judgment_per_k']} → C {cf['judgment_per_k']}"
        )
        highlights.append(
            f"段落节奏：A 平均段长 {af['avg_paragraph_len']} 字 / C {cf['avg_paragraph_len']} 字；"
            f"A 平均句长 {af['avg_sentence_len']} 字 / C {cf['avg_sentence_len']} 字"
        )
        if rules:
            c_hits = metrics_by_variant["C"].get("rule_hit_summary", {})
            highlights.append(
                f"C 注入个人风格规则 {len(rules)} 条，确定性命中 {c_hits.get('hit', 0)} 条"
            )
        if brand_segments and brand_segments.get("signature"):
            highlights.append(
                "作者签名命中：" + ("A 有 / " if metrics_by_variant["A"]["signature"]["present"] else "A 无 / ")
                + ("B 有" if "B" in metrics_by_variant and metrics_by_variant["B"]["signature"]["present"] else "B 无")
                + (" / C 有" if metrics_by_variant["C"]["signature"]["present"] else " / C 无")
            )

    # 事实准确性
    for variant in order:
        facts_info = fact_by_variant[variant]
        if facts_info["fabricated_count"] > 0:
            warnings.append(
                f"版本 {variant} 出现素材中不存在的数值（{', '.join(facts_info['fabricated_numbers'][:5])}），"
                f"可能损害事实准确性"
            )
    if "C" in fact_by_variant and "A" in fact_by_variant:
        if (
            fact_by_variant["C"]["fabricated_count"] > 0
            and fact_by_variant["C"]["fabricated_count"] > fact_by_variant["A"]["fabricated_count"]
        ):
            warnings.append(
                "C 模式编造数值数量高于 A：作者表达注入可能损害技术准确性，请人工复核事实"
            )
        elif fact_by_variant["C"]["fabricated_count"] == 0:
            highlights.append("C 未引入素材之外的数值（事实数值核对通过）")

    if reference and reference.get("closer"):
        closer = reference["closer"]
        if len(reference["closeness"]) > 1:
            ranking_text = " > ".join(
                f"{variant}({reference['closeness'][variant]['score']})"
                for variant in reference["ranking"]
            )
            highlights.append(f"与人工终稿的确定性接近度：{ranking_text}，最接近 {closer}")
            if "C_minus_A" in reference["deltas"]:
                highlights.append(
                    f"C 相对 A 的接近度变化：{reference['deltas']['C_minus_A']:+.1f}；"
                    f"C 相对 B：{reference['deltas'].get('C_minus_B', 0.0):+.1f}"
                )

    highlights.append(
        "人工终稿接近度与风格指标只说明文本特征层面的相似程度，不能替代人工判断；请结合人工反馈"
    )

    return {
        "method_note": METHOD_NOTE,
        "variants": {variant: metrics_by_variant[variant] for variant in order},
        "dimensions": _dimension_rows(
            {variant: metrics_by_variant[variant] for variant in order}
        ),
        "feature_deltas": _delta_tables(
            {variant: metrics_by_variant[variant] for variant in order}
        ),
        "pairwise": pairwise,
        "reference": reference,
        "rule_hits": {
            variant: metrics_by_variant[variant].get("rule_hits") or []
            for variant in order
            if variant == "C"
        },
        "highlights": highlights,
        "warnings": warnings,
        "fact_accuracy": fact_by_variant,
    }


__all__ = [
    "METHOD_NOTE",
    "analyze_variant",
    "build_comparison",
    "check_fact_accuracy",
    "closeness_to_reference",
    "extract_title_and_body",
    "text_similarity",
]
