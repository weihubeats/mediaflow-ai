"""作者独立观点的识别与事实边界检查（确定性）。

要求：最终文章保留作者独立观点，但不得把没有证据的观点包装成事实。
本模块不删除/改写内容，只输出可核对的观点段落与高风险表述，供质量检查、
最终校验与编辑器提示使用。
"""

from __future__ import annotations

import re
from typing import Any

_OPINION_MARKERS = (
    "我认为", "我的判断", "在我看来", "我更倾向", "我倾向于", "我会建议",
    "我不建议", "我选择", "值得关注", "不值得", "更适合", "不适合",
    "问题在于", "关键在于", "真正的重点", "反过来说",
)
_CERTAINTY_RE = re.compile(
    r"已经|必然|完全|一定|绝对|毫无|从不|所有|全部|证明|无疑|根本|彻底|必然导致"
)
_HEDGE_RE = re.compile(
    r"可能|也许|未必|大概|从现有|当前|如果|若|推断|推测|判断|取决于|尚待|待验证|"
    r"不足以|尚不能|值得注意的是|在我看来"
)
_EVIDENCE_RE = re.compile(r"\d|`[^`]+`|[A-Za-z][A-Za-z0-9_./-]{2,}|因为|依据|根据|数据|源码|测试|基准|benchmark")
_SENTENCE_RE = re.compile(r"(?<=[。！？!?；;])|\n+")
_OPINION_BLOCK_RE = re.compile(r":::\s*opinion\b[^\n]*\n([\s\S]*?)\n:::")
# 仅用于作者风格/阅读节奏统计，不用于判断观点真假。
_STYLE_JUDGMENT_MARKERS = (
    *_OPINION_MARKERS,
    "值得试", "值得一试", "先等等", "先别急", "别急着", "建议先", "推荐给",
    "我的建议", "我会选", "我会先", "不建议", "观望", "谨慎", "先观察",
)
_COLLOQUIAL_MARKERS = (
    "说白了", "用人话", "咱们", "别急", "其实", "你看", "有点", "挺",
    "踩坑", "翻半天", "来回切换", "找东西", "这玩意儿", "不绕弯",
)
_METAPHOR_MARKERS = ("就像", "好比", "仿佛", "如同", "像是", "简直像", "像把", "像一条")
_MARKETING_MARKERS = (
    "革命性", "颠覆", "秒杀", "吊打", "碾压", "最强", "神器", "完美",
    "绝对", "100%", "彻底解决", "无敌", "封神", "天花板", "震撼", "重磅",
)
_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF]"
)
_CODE_FENCE_BLOCK_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n")


def _sentences(text: str) -> list[str]:
    return [
        part.strip()
        for part in _SENTENCE_RE.split(text or "")
        if len(part.strip()) >= 8
    ]


def _plain_style_text(text: str) -> str:
    value = _CODE_FENCE_BLOCK_RE.sub("", text or "")
    value = re.sub(r"(?m)^#{1,6}\s+.*$", "", value)
    value = re.sub(r"(?m)^:::.*$", "", value)
    return value


def _style_paragraphs(text: str) -> list[str]:
    plain = _plain_style_text(text)
    return [
        re.sub(r"\s+", "", part)
        for part in _PARAGRAPH_SPLIT_RE.split(plain)
        if re.sub(r"\s+", "", part)
    ]


def author_style_metrics(content: str) -> dict[str, Any]:
    """确定性统计作者表达与公众号阅读节奏（不评分、不改稿）。

    只记录可比较的原始指标：短段落比例、句长、反问/比喻/Emoji/口语标记、
    明确判断、营销词与第一人称。供 Editorial Quality、回归测试与最终报告对比，
    不替代事实审查，也不把“没有比喻/Emoji”当成错误。
    """
    text = content or ""
    plain = _plain_style_text(text)
    paragraphs = _style_paragraphs(text)
    paragraph_lengths = [len(part) for part in paragraphs if part]
    sentences = [
        re.sub(r"\s+", "", part)
        for part in _SENTENCE_RE.split(plain)
        if len(re.sub(r"\s+", "", part)) >= 4
    ]
    sentence_lengths = [len(part) for part in sentences if part]
    short_threshold = 100
    long_threshold = 140
    question_count = plain.count("？") + plain.count("?")
    emoji_count = len(_EMOJI_RE.findall(plain))
    metaphor_count = sum(plain.count(marker) for marker in _METAPHOR_MARKERS)
    colloquial_count = sum(plain.count(marker) for marker in _COLLOQUIAL_MARKERS)
    explicit_judgment_count = sum(
        plain.count(marker) for marker in _STYLE_JUDGMENT_MARKERS
    )
    marketing_terms = [marker for marker in _MARKETING_MARKERS if marker in plain]
    marketing_count = sum(plain.count(marker) for marker in marketing_terms)
    first_person_count = len(re.findall(r"我(?:们)?|笔者", plain))
    short_paragraphs = sum(
        1 for length in paragraph_lengths if length <= short_threshold
    )
    long_paragraphs = sum(1 for length in paragraph_lengths if length > long_threshold)
    short_paragraph_ratio = (
        round(short_paragraphs / len(paragraph_lengths), 3) if paragraph_lengths else 0.0
    )
    natural_voice_present = bool(
        explicit_judgment_count
        or question_count
        or metaphor_count
        or colloquial_count
        or first_person_count
        or short_paragraph_ratio >= 0.5
    )
    return {
        "paragraph_count": len(paragraph_lengths),
        "avg_paragraph_chars": (
            round(sum(paragraph_lengths) / len(paragraph_lengths), 1)
            if paragraph_lengths
            else 0.0
        ),
        "max_paragraph_chars": max(paragraph_lengths) if paragraph_lengths else 0,
        "short_paragraph_threshold": short_threshold,
        "short_paragraph_count": short_paragraphs,
        "short_paragraph_ratio": short_paragraph_ratio,
        "long_paragraph_count": long_paragraphs,
        "sentence_count": len(sentence_lengths),
        "avg_sentence_chars": (
            round(sum(sentence_lengths) / len(sentence_lengths), 1)
            if sentence_lengths
            else 0.0
        ),
        "max_sentence_chars": max(sentence_lengths) if sentence_lengths else 0,
        "question_count": question_count,
        "emoji_count": emoji_count,
        "metaphor_count": metaphor_count,
        "colloquial_count": colloquial_count,
        "explicit_judgment_count": explicit_judgment_count,
        "first_person_count": first_person_count,
        "marketing_term_count": marketing_count,
        "marketing_terms": marketing_terms[:8],
        "natural_voice_present": natural_voice_present,
    }


def _line_of(text: str, snippet: str) -> int:
    pos = (text or "").find(snippet[:40])
    if pos < 0:
        return 0
    return (text or "").count("\n", 0, pos) + 1


def analyze_author_voice(
    content: str,
    *,
    claims: list[dict[str, Any]] | None = None,
    narrative_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    text = content or ""
    blocks = [block.strip() for block in _OPINION_BLOCK_RE.findall(text) if block.strip()]
    passages: list[dict[str, Any]] = []
    for block in blocks:
        first = _sentences(block)[0] if _sentences(block) else block[:120]
        passages.append({
            "text": first[:200],
            "marker": ":::opinion",
            "explicit_opinion_block": True,
            "line": _line_of(text, first),
            "has_evidence": bool(_EVIDENCE_RE.search(block)),
        })
    # 普通段落中的明确判断句（排除已在 opinion 块中的重复）
    outside_blocks = _OPINION_BLOCK_RE.sub("", text)
    for sentence in _sentences(outside_blocks):
        marker = next((m for m in _OPINION_MARKERS if m in sentence), "")
        if not marker:
            continue
        if any(sentence[:80] in item["text"] for item in passages):
            continue
        passages.append({
            "text": sentence[:200],
            "marker": marker,
            "explicit_opinion_block": False,
            "line": _line_of(text, sentence),
            "has_evidence": bool(_EVIDENCE_RE.search(sentence)),
        })
    passages = passages[:12]

    unsupported_as_fact: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in passages:
        sentence = str(item.get("text") or "")
        if not sentence or sentence in seen:
            continue
        if _HEDGE_RE.search(sentence):
            continue
        if not _CERTAINTY_RE.search(sentence):
            continue
        # 明确有依据且没有把推断包装成确定事实时，不误报
        if item.get("has_evidence") and not _CERTAINTY_RE.search(sentence):
            continue
        # 只把「判断句 + 绝对化结论」列为高风险；普通事实陈述由 Claims 审查负责
        if not any(marker in sentence for marker in _OPINION_MARKERS):
            continue
        seen.add(sentence)
        unsupported_as_fact.append({
            "text": sentence[:200],
            "line": item.get("line") or 0,
            "reason": "作者判断使用绝对化/确定措辞，但缺少证据限定，可能把观点包装成事实",
            "action": "hedge",
        })

    for claim in claims or []:
        if not isinstance(claim, dict):
            continue
        ctype = str(claim.get("claim_type") or "")
        if ctype not in ("OPINION", "INFERENCE"):
            continue
        claim_text = str(claim.get("claim_text") or "").strip()
        if not claim_text or claim_text in seen:
            continue
        if not _CERTAINTY_RE.search(claim_text) or _HEDGE_RE.search(claim_text):
            continue
        seen.add(claim_text)
        unsupported_as_fact.append({
            "text": claim_text[:200],
            "line": _line_of(text, claim_text),
            "reason": "观点/推断结论使用确定措辞且没有证据限定",
            "action": "hedge",
            "claim_id": claim.get("claim_id", ""),
        })

    style_metrics = author_style_metrics(text)
    metrics = {
        "opinion_block_count": len(blocks),
        "opinion_passage_count": len(passages),
        "passages_with_evidence": sum(1 for item in passages if item.get("has_evidence")),
        "unsupported_opinion_as_fact_count": len(unsupported_as_fact),
        "first_person_count": style_metrics["first_person_count"],
        "short_paragraph_ratio": style_metrics["short_paragraph_ratio"],
        "avg_paragraph_chars": style_metrics["avg_paragraph_chars"],
        "question_count": style_metrics["question_count"],
        "emoji_count": style_metrics["emoji_count"],
        "metaphor_count": style_metrics["metaphor_count"],
        "explicit_judgment_count": style_metrics["explicit_judgment_count"],
        "marketing_term_count": style_metrics["marketing_term_count"],
    }
    unsupported_texts = {item.get("text") for item in unsupported_as_fact}
    valid_passages = [
        item for item in passages if str(item.get("text") or "") not in unsupported_texts
    ]
    independent_view_present = bool(valid_passages) and (
        metrics["passages_with_evidence"] > 0
        or any(item.get("explicit_opinion_block") for item in valid_passages)
        or len(valid_passages) >= 1
    )
    return {
        "ok": not unsupported_as_fact,
        "independent_view_present": independent_view_present,
        "opinion_blocks": blocks[:4],
        "opinion_passages": passages,
        "unsupported_opinion_as_fact": unsupported_as_fact[:6],
        "metrics": metrics,
        "style_metrics": style_metrics,
        "narrative_type": str((narrative_plan or {}).get("narrative_type") or ""),
    }


__all__ = ["analyze_author_voice", "author_style_metrics"]
