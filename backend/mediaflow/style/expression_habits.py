"""从多篇历史终稿提取稳定表达习惯（确定性、无模型）。

目的不是复制某篇终稿的句子，而是归纳跨文章反复出现的表达模式：
开头/结尾方式、句子与段落节奏、第一人称使用、判断与限定习惯、证据密度、
小标题习惯。只有至少两篇终稿支持时才输出「稳定」习惯，单篇不作为稳定风格，
输出全部是可复用的抽象描述，不包含任何终稿原句。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

_HEADING_RE = re.compile(r"^#{1,6}\s+")
_FENCE_RE = re.compile(r"```[\s\S]*?```")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])|\n+")
_JUDGMENT_RE = re.compile(
    r"我认为|我的判断|我更倾向|更准确地说|问题在于|关键在于|值得|不值得|适合|不适合|应该|不应该|取舍|边界"
)
_HEDGE_RE = re.compile(
    r"可能|未必|待验证|尚未|不确定|取决于|如果|据称|存在差异|需要验证|需要核对|仍然有限|仍待"
)
_FIRST_PERSON_RE = re.compile(r"我(?:们)?|笔者")
_CODE_OR_PATH_RE = re.compile(r"```|`[^`]+`|[A-Za-z0-9_]+/[A-Za-z0-9_./-]+")


def _paragraphs(content: str) -> list[str]:
    body = _FENCE_RE.sub("\n\n", content or "")
    result: list[str] = []
    for part in re.split(r"\n\s*\n", body):
        text = part.strip()
        if not text or _HEADING_RE.match(text):
            continue
        # 去掉 ::: 围栏行，保留块内文字
        lines = [line for line in text.splitlines() if not line.strip().startswith(":::")]
        cleaned = "\n".join(lines).strip()
        if cleaned:
            result.append(cleaned)
    return result


def _sentences(text: str) -> list[str]:
    return [
        item.strip()
        for item in _SENTENCE_SPLIT_RE.split(text or "")
        if len(item.strip()) >= 6
    ]


def _headings(content: str) -> list[str]:
    return [
        line.strip()
        for line in (content or "").splitlines()
        if _HEADING_RE.match(line.strip())
    ]


def _classify_opening(paragraph: str) -> str:
    text = (paragraph or "").strip()
    first = text[:120]
    if "?" in first or "？" in first:
        return "question"
    if re.search(r"\d", first):
        return "data"
    if re.search(r"最近|当.{1,16}时|如果你|场景|在使用|面对|我在", first):
        return "scenario"
    if _JUDGMENT_RE.search(first):
        return "judgment"
    return "statement"


def _classify_ending(paragraph: str) -> str:
    text = (paragraph or "").strip()
    tail = text[-160:]
    if "?" in tail or "？" in tail:
        return "question"
    if re.search(r"下一步|未来|接下来|值得观察|继续观察|仍待|待验证|尚未", tail):
        return "outlook"
    if re.search(r"总之|综上|总的来说|归根结底", tail):
        return "summary"
    if _JUDGMENT_RE.search(tail):
        return "judgment"
    return "statement"


def _dominant_detail(counter: Counter[str]) -> tuple[str, int]:
    if not counter:
        return "", 0
    value, count = counter.most_common(1)[0]
    return value, count


def _habit(
    category: str,
    trait: str,
    *,
    evidence_count: int,
    total_drafts: int,
) -> dict[str, Any]:
    ratio = evidence_count / max(1, total_drafts)
    confidence = round(min(0.95, 0.5 + 0.1 * max(0, evidence_count - 1) + 0.1 * ratio), 2)
    return {
        "category": category,
        "trait": trait,
        "evidence_count": evidence_count,
        "total_drafts": total_drafts,
        "confidence": confidence,
    }


def extract_stable_expression_habits(
    drafts: list[dict[str, Any]],
    *,
    min_drafts: int = 2,
    max_habits: int = 8,
) -> list[dict[str, Any]]:
    """从多篇历史终稿归纳稳定表达习惯。

    drafts: [{title, content, platform?, article_type?}, ...]
    少于 min_drafts 篇返回 []（不把一篇终稿当成作者固定风格，避免复制单篇句式）。
    """
    records = [
        draft for draft in (drafts or [])
        if isinstance(draft, dict) and str(draft.get("content") or "").strip()
    ]
    if len(records) < max(2, min_drafts):
        return []
    total = len(records)
    opening_counts: Counter[str] = Counter()
    ending_counts: Counter[str] = Counter()
    sentence_avg: list[float] = []
    paragraph_avg: list[float] = []
    first_person_drafts = 0
    judgment_drafts = 0
    hedge_drafts = 0
    evidence_drafts = 0
    question_heading_drafts = 0
    statement_heading_drafts = 0
    short_sentence_drafts = 0
    long_sentence_drafts = 0

    for draft in records:
        content = str(draft.get("content") or "")
        paragraphs = _paragraphs(content)
        if not paragraphs:
            continue
        opening_counts[_classify_opening(paragraphs[0])] += 1
        ending_counts[_classify_ending(paragraphs[-1])] += 1
        sentences = [s for p in paragraphs for s in _sentences(p)]
        lengths = [len(re.sub(r"\s+", "", s)) for s in sentences if s]
        if lengths:
            avg = sum(lengths) / len(lengths)
            sentence_avg.append(avg)
            if avg <= 24:
                short_sentence_drafts += 1
            elif avg >= 38:
                long_sentence_drafts += 1
        paragraph_lengths = [len(re.sub(r"\s+", "", p)) for p in paragraphs]
        if paragraph_lengths:
            paragraph_avg.append(sum(paragraph_lengths) / len(paragraph_lengths))
        if any(_FIRST_PERSON_RE.search(s) for s in sentences):
            first_person_drafts += 1
        if any(_JUDGMENT_RE.search(s) for s in sentences):
            judgment_drafts += 1
        if any(_HEDGE_RE.search(s) for s in sentences):
            hedge_drafts += 1
        if any(_CODE_OR_PATH_RE.search(s) or re.search(r"\d", s) for s in sentences):
            evidence_drafts += 1
        headings = _headings(content)
        if headings:
            question_count = sum(1 for h in headings if "？" in h or "?" in h)
            if question_count / len(headings) >= 0.5:
                question_heading_drafts += 1
            else:
                statement_heading_drafts += 1

    habits: list[dict[str, Any]] = []
    opening_trait_map = {
        "question": "开头常用一个问题或疑问切入",
        "data": "开头常从一个具体数字或可核对事实切入",
        "scenario": "开头常从具体使用场景或读者处境切入",
        "judgment": "开头倾向直接给出判断或核心观点",
        "statement": "开头以直接陈述背景或主题为主",
    }
    opening_key, opening_count = _dominant_detail(opening_counts)
    if opening_key and opening_count >= 2:
        habits.append(
            _habit("opening", opening_trait_map[opening_key], evidence_count=opening_count, total_drafts=total)
        )

    ending_trait_map = {
        "question": "结尾常用开放问题或待验证问题收束",
        "outlook": "结尾常给出后续观察指标或待验证方向",
        "summary": "结尾倾向用简短总结收束",
        "judgment": "结尾常落到明确判断或适用边界",
        "statement": "结尾多落在具体事实或直接结论上",
    }
    ending_key, ending_count = _dominant_detail(ending_counts)
    if ending_key and ending_count >= 2:
        habits.append(
            _habit("ending", ending_trait_map[ending_key], evidence_count=ending_count, total_drafts=total)
        )

    if short_sentence_drafts >= 2 and short_sentence_drafts >= long_sentence_drafts:
        habits.append(
            _habit(
                "rhythm",
                "句子偏短，习惯用短句和直接陈述推进",
                evidence_count=short_sentence_drafts,
                total_drafts=total,
            )
        )
    elif long_sentence_drafts >= 2:
        habits.append(
            _habit(
                "rhythm",
                "句子较长，习惯展开条件和推理过程",
                evidence_count=long_sentence_drafts,
                total_drafts=total,
            )
        )
    elif sentence_avg and max(sentence_avg) - min(sentence_avg) >= 12:
        habits.append(
            _habit(
                "rhythm",
                "句长随内容变化，长短句交替而不是固定节奏",
                evidence_count=total,
                total_drafts=total,
            )
        )

    if paragraph_avg:
        short_para = sum(1 for value in paragraph_avg if value <= 80)
        long_para = sum(1 for value in paragraph_avg if value >= 170)
        if short_para >= 2 and short_para >= long_para:
            habits.append(
                _habit(
                    "paragraph",
                    "段落偏短，常用分段推进信息",
                    evidence_count=short_para,
                    total_drafts=total,
                )
            )
        elif long_para >= 2:
            habits.append(
                _habit(
                    "paragraph",
                    "段落偏长，习惯在一段内完成较多论证",
                    evidence_count=long_para,
                    total_drafts=total,
                )
            )

    if first_person_drafts >= max(2, total // 2):
        habits.append(
            _habit(
                "person",
                "会适度使用第一人称表达判断，但不虚构个人经历",
                evidence_count=first_person_drafts,
                total_drafts=total,
            )
        )
    elif first_person_drafts == 0 and total >= 2:
        habits.append(
            _habit(
                "person",
                "多数时候避免第一人称，以客观陈述为主",
                evidence_count=total,
                total_drafts=total,
            )
        )

    if judgment_drafts >= max(2, total // 2):
        habits.append(
            _habit(
                "judgment",
                "习惯在事实之后给出明确判断，并说明适用边界",
                evidence_count=judgment_drafts,
                total_drafts=total,
            )
        )
    if hedge_drafts >= max(2, total // 2):
        habits.append(
            _habit(
                "uncertainty",
                "对不确定结论保留限定或说明待验证条件",
                evidence_count=hedge_drafts,
                total_drafts=total,
            )
        )
    if evidence_drafts >= max(2, total // 2):
        habits.append(
            _habit(
                "evidence",
                "倾向用具体数字、代码或可核对事实支撑判断",
                evidence_count=evidence_drafts,
                total_drafts=total,
            )
        )

    if question_heading_drafts >= 2 and question_heading_drafts >= statement_heading_drafts:
        habits.append(
            _habit(
                "headings",
                "小标题常用问题句呈现待回答的问题",
                evidence_count=question_heading_drafts,
                total_drafts=total,
            )
        )
    elif statement_heading_drafts >= 2:
        habits.append(
            _habit(
                "headings",
                "小标题偏克制的陈述短语",
                evidence_count=statement_heading_drafts,
                total_drafts=total,
            )
        )

    # 按证据数/置信度稳定排序，最多 max_habits
    habits.sort(key=lambda item: (item["evidence_count"], item["confidence"]), reverse=True)
    return habits[:max_habits]


def render_stable_habits(habits: list[dict[str, Any]]) -> str:
    """渲染稳定表达习惯文本；明确禁止照抄历史文章原句。"""
    if not habits:
        return ""
    lines = [
        "【稳定表达习惯（由多篇历史终稿归纳，只模仿模式，禁止照抄任何历史文章原句或段落）】"
    ]
    for item in habits:
        lines.append(
            f"- {item.get('trait')}（{item.get('evidence_count')}/{item.get('total_drafts')} 篇支持，"
            f"置信度 {item.get('confidence')}）"
        )
    lines.append(
        "这些习惯只描述作者常见的表达方式，不代表每篇文章都必须使用同一种语气或结构；"
        "当前文章类型与叙事方式优先，允许作者在不同类型中调整表达。"
    )
    return "\n".join(lines)


__all__ = ["extract_stable_expression_habits", "render_stable_habits"]
