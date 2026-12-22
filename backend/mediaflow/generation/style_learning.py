"""范文风格学习：确定性提取结构化特征、生成规则提案并对比文章。

原则：
- 只保存结构化风格特征与抽象规则，不把范文原文塞进每次 Prompt；
- 所有提案都需要人工批准才会进入生效风格；
- 分析结果可解释、可手工调整、可停用或删除。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

_EMOJI_RE = re.compile(
    "[" "\U0001F300-\U0001FAFF" "\u2600-\u27BF" "]",
)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
_CJK_CHUNK_RE = re.compile(r"[\u4e00-\u9fff]{2,6}")
_EN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")

_STOP_WORDS = {
    "我们",
    "你们",
    "他们",
    "这个",
    "那个",
    "一个",
    "一些",
    "什么",
    "怎么",
    "为什么",
    "可以",
    "如果",
    "但是",
    "因为",
    "所以",
    "然后",
    "其实",
    "以及",
    "或者",
    "就是",
    "不是",
    "没有",
    "已经",
    "需要",
    "进行",
    "通过",
    "对于",
    "关于",
    "自己",
    "时候",
    "问题",
    "方式",
    "方法",
    "使用",
    "可能",
    "比较",
    "非常",
    "能够",
    "这样",
    "那样",
    "这里",
    "那里",
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "your",
    "have",
    "will",
    "are",
    "not",
    "you",
}


def _paragraphs(content: str) -> list[str]:
    blocks = re.split(r"\n\s*\n", (content or "").replace("\r\n", "\n"))
    out: list[str] = []
    for block in blocks:
        text = block.strip()
        if not text or text.startswith("```"):
            continue
        if _HEADING_RE.fullmatch(text):
            continue
        out.append(text)
    return out


def _sentences(content: str) -> list[str]:
    text = re.sub(r"```[\s\S]*?```", "", content or "")
    text = re.sub(r"`[^`]*`", "", text)
    parts = re.split(r"[。！？!?；;\n]+", text)
    return [part.strip() for part in parts if part.strip() and not part.strip().startswith("#")]


def _avg(values: list[int]) -> float:
    return round(sum(values) / len(values), 1) if values else 0.0


def _common_vocabulary(content: str, limit: int = 10) -> list[str]:
    text = re.sub(r"```[\s\S]*?```", " ", content or "")
    text = re.sub(r"`[^`]*`", " ", text)
    cjk_tokens = [item for item in _CJK_CHUNK_RE.findall(text) if item not in _STOP_WORDS]
    en_tokens = [
        item for item in _EN_WORD_RE.findall(text) if item.lower() not in _STOP_WORDS
    ]
    counts = Counter(cjk_tokens + en_tokens)
    ranked = [
        token
        for token, count in counts.most_common(80)
        if count >= 2 and len(token) >= 2 and token not in _STOP_WORDS
    ]
    # 去掉被更长高频词包含的碎片
    selected: list[str] = []
    for token in sorted(ranked, key=len, reverse=True):
        if any(token in longer for longer in selected):
            continue
        selected.append(token)
        if len(selected) >= limit:
            break
    return sorted(selected, key=lambda item: (-counts[item], item))


def _self_reference(content: str) -> tuple[str, str]:
    counts = {
        "我们": content.count("我们"),
        "笔者": content.count("笔者"),
        "我": content.count("我") - content.count("我们"),
    }
    pronoun, count = max(counts.items(), key=lambda item: item[1])
    if count <= 0:
        return "作者不显式使用第一人称", "未检测到明显第一人称"
    if pronoun == "笔者":
        return "使用「笔者」自称", f"出现 {count} 次"
    if pronoun == "我们":
        return "使用「我们」与读者共同体自称", f"出现 {count} 次"
    return "使用「我」第一人称自称", f"出现 {count} 次"


def _opening_pattern(content: str) -> tuple[str, str]:
    head = (content or "").strip()[:260]
    if "？" in head or "?" in head:
        return "以问题开场，先抛出读者关心的问题", "开头 260 字内出现问句"
    if any(word in head for word in ("最近", "昨天", "前天", "上周", "我在", "当我们")):
        return "以个人经历或具体场景开场", "开头出现时间/经历线索"
    if _NUMBER_RE.search(head):
        return "用数据或结论开场", "开头出现数字"
    return "直接给出判断或主题", "开头无明显场景/问句/数字"


def _ending_pattern(content: str) -> tuple[str, str]:
    tail = (content or "").strip()[-260:]
    if any(word in tail for word in ("总之", "综上", "总结", "最后")):
        return "总结式收尾，回扣核心判断", "结尾出现总结标记"
    if any(word in tail for word in ("不妨", "建议", "试试", "下一步", "行动")):
        return "行动建议式收尾", "结尾出现建议/行动词"
    if "？" in tail or "?" in tail:
        return "以问题收尾，引导读者思考或讨论", "结尾出现问句"
    return "以判断或展望收束", "结尾无明显总结/行动标记"


def _emoji_usage(content: str) -> tuple[str, str, int]:
    count = len(_EMOJI_RE.findall(content or ""))
    length = max(1, len(content or ""))
    rate = count / length
    if count == 0:
        return "基本不使用 Emoji", "全文 0 个 Emoji", count
    if rate < 0.004:
        return "少量使用 Emoji 点缀", f"约每 {int(1 / max(rate, 1e-9))} 字 1 个", count
    return "较频繁使用 Emoji", f"约每 {max(1, int(1 / rate))} 字 1 个", count


def _colloquial_level(content: str) -> str:
    colloquial_hits = sum(content.count(word) for word in ("其实", "说白了", "吧", "呢", "咱们", "挺", "特别"))
    formal_hits = sum(content.count(word) for word in ("因此", "综上", "旨在", "显著", "鉴于", " hereby"))
    if colloquial_hits > formal_hits * 1.5 and colloquial_hits >= 2:
        return "偏高：自然口语，像同事交流，允许少量语气词"
    if formal_hits > colloquial_hits * 1.2 and formal_hits >= 2:
        return "偏低：偏正式书面，逻辑连接词清晰"
    return "中等：自然口语与书面表达平衡"


def _opinion_expression(content: str) -> str:
    if any(word in content for word in ("我认为", "我觉得", "我的判断", "我倾向于", "结论是")):
        return "明确给出个人判断，再说明依据与适用边界"
    if any(word in content for word in ("可能", "也许", "或许", "取决于")):
        return "谨慎限定式表达，强调结论的适用条件"
    return "先陈述事实与证据，再给出判断"


def _title_habit(title: str, headings: list[str]) -> str:
    sample = " ".join([title, *headings])
    if "？" in sample or "?" in sample:
        return "常用问题式标题/小标题，直接点出读者疑问"
    if _NUMBER_RE.search(sample):
        return "常用数字或结果式标题，强调具体收益"
    return "标题偏陈述式，直接说明主题与判断"


def _sentence_length(sentences: list[str]) -> tuple[str, float]:
    avg = _avg([len(sentence) for sentence in sentences])
    if avg <= 20:
        return "短句为主，每句约 15-25 字", avg
    if avg <= 34:
        return "中等句长，每句约 20-35 字", avg
    return "偏长句，信息密度高，注意拆分", avg


def _paragraph_habit(paragraphs: list[str]) -> tuple[str, float]:
    avg = _avg([len(paragraph) for paragraph in paragraphs])
    if avg <= 90:
        return "短段落，每段 1-3 句，适合手机阅读", avg
    if avg <= 180:
        return "中等段落，一段集中讲清一个要点", avg
    return "偏长段落，信息密集，建议适当分段", avg


def extract_style_features(content: str, title: str = "") -> dict[str, Any]:
    """从范文提取结构化风格特征（不保存/不注入范文原文）。"""
    text = content or ""
    paragraphs = _paragraphs(text)
    sentences = _sentences(text)
    headings = [match.group(2).strip() for match in _HEADING_RE.finditer(text)]
    self_ref, self_ref_evidence = _self_reference(text)
    opening, opening_evidence = _opening_pattern(text)
    ending, ending_evidence = _ending_pattern(text)
    emoji_text, emoji_evidence, emoji_count = _emoji_usage(text)
    sentence_text, sentence_avg = _sentence_length(sentences)
    paragraph_text, paragraph_avg = _paragraph_habit(paragraphs)
    vocabulary = _common_vocabulary(text)
    features: dict[str, Any] = {
        "char_count": len(text),
        "paragraph_count": len(paragraphs),
        "sentence_count": len(sentences),
        "avg_paragraph_chars": paragraph_avg,
        "avg_sentence_chars": sentence_avg,
        "emoji_count": emoji_count,
        "heading_count": len(headings),
        "self_reference": self_ref,
        "self_reference_evidence": self_ref_evidence,
        "opening_pattern": opening,
        "opening_evidence": opening_evidence,
        "ending_pattern": ending,
        "ending_evidence": ending_evidence,
        "common_vocabulary": vocabulary,
        "sentence_length": sentence_text,
        "paragraph_habit": paragraph_text,
        "opinion_expression": _opinion_expression(text),
        "colloquial_level": _colloquial_level(text),
        "emoji_usage": emoji_text,
        "emoji_evidence": emoji_evidence,
        "title_habit": _title_habit(title, headings),
    }
    values = {
        "self_reference": self_ref,
        "fixed_opening": opening,
        "fixed_ending": ending,
        "common_vocabulary": vocabulary,
        "sentence_length": sentence_text,
        "paragraph_habit": paragraph_text,
        "opinion_expression": features["opinion_expression"],
        "colloquial_level": features["colloquial_level"],
        "emoji_usage": emoji_text,
        "title_habit": features["title_habit"],
    }
    features["proposed_values"] = values
    return features


def derive_rule_proposals(features: dict[str, Any], reference_id: str = "") -> list[dict[str, Any]]:
    """把结构化特征转成可人工审核的风格规则提案。"""
    proposals: list[dict[str, Any]] = []

    def add(field: str, label: str, value: Any, confidence: float, evidence: str) -> None:
        if isinstance(value, list):
            if not value:
                return
            rule = f"{label}：{'、'.join(value)}"
        else:
            text = str(value or "").strip()
            if not text:
                return
            rule = f"{label}：{text}"
        proposals.append(
            {
                "reference_id": reference_id,
                "field": field,
                "category": field,
                "label": label,
                "rule": rule,
                "rule_value": value,
                "description": f"从范文结构化特征提取：{evidence}",
                "confidence": confidence,
                "evidence": evidence,
            }
        )

    add(
        "self_reference",
        "自称方式",
        features.get("self_reference"),
        0.78,
        str(features.get("self_reference_evidence") or ""),
    )
    add("fixed_opening", "开场方式", features.get("opening_pattern"), 0.7, str(features.get("opening_evidence") or ""))
    add("fixed_ending", "结尾方式", features.get("ending_pattern"), 0.7, str(features.get("ending_evidence") or ""))
    add(
        "common_vocabulary",
        "常用词汇",
        features.get("common_vocabulary") or [],
        0.65,
        f"高频复用词 {len(features.get('common_vocabulary') or [])} 个",
    )
    add("sentence_length", "句子长度", features.get("sentence_length"), 0.8, f"平均句长 {features.get('avg_sentence_chars')} 字")
    add(
        "paragraph_habit",
        "段落习惯",
        features.get("paragraph_habit"),
        0.8,
        f"平均段长 {features.get('avg_paragraph_chars')} 字 / {features.get('paragraph_count')} 段",
    )
    add("opinion_expression", "观点表达", features.get("opinion_expression"), 0.7, "判断与限定词分布")
    add("colloquial_level", "口语化程度", features.get("colloquial_level"), 0.7, "口语/书面标记统计")
    add("emoji_usage", "Emoji 使用", features.get("emoji_usage"), 0.85, str(features.get("emoji_evidence") or ""))
    add("title_habit", "标题习惯", features.get("title_habit"), 0.7, "标题/小标题结构特征")
    return proposals


def compare_style_features(reference: dict[str, Any], article: dict[str, Any]) -> dict[str, Any]:
    """对比范文与生成文章的结构化风格差异（确定性指标，不做模型自评分）。"""
    numeric_keys = (
        ("avg_sentence_chars", "平均句长"),
        ("avg_paragraph_chars", "平均段长"),
        ("emoji_count", "Emoji 数量"),
        ("heading_count", "小标题数量"),
        ("paragraph_count", "段落数"),
    )
    differences: list[dict[str, Any]] = []
    for key, label in numeric_keys:
        ref_value = reference.get(key, 0)
        art_value = article.get(key, 0)
        try:
            delta = round(float(art_value) - float(ref_value), 1)
        except (TypeError, ValueError):
            delta = 0.0
        differences.append(
            {
                "metric": key,
                "label": label,
                "reference": ref_value,
                "article": art_value,
                "delta": delta,
                "message": f"{label}：范文 {ref_value}，生成文章 {art_value}（差 {delta:+}）",
            }
        )
    text_keys = (
        ("self_reference", "自称方式"),
        ("opening_pattern", "开场方式"),
        ("ending_pattern", "结尾方式"),
        ("sentence_length", "句子长度"),
        ("paragraph_habit", "段落习惯"),
        ("opinion_expression", "观点表达"),
        ("colloquial_level", "口语化程度"),
        ("emoji_usage", "Emoji 使用"),
        ("title_habit", "标题习惯"),
    )
    for key, label in text_keys:
        ref_value = str(reference.get(key) or "")
        art_value = str(article.get(key) or "")
        same = ref_value == art_value
        differences.append(
            {
                "metric": key,
                "label": label,
                "reference": ref_value,
                "article": art_value,
                "same": same,
                "message": f"{label}：{'一致' if same else '不一致'}（范文：{ref_value or '—'}；生成：{art_value or '—'}）",
            }
        )
    same_count = sum(1 for item in differences if item.get("same") is True)
    text_total = len(text_keys)
    return {
        "differences": differences,
        "summary": {
            "style_match_score": round(same_count / max(1, text_total), 2),
            "matched_dimensions": same_count,
            "total_text_dimensions": text_total,
        },
        "note": "确定性结构指标对比，不代表 AI 检测结果",
    }
