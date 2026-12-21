"""范文结构解析与确定性写作风格分析。

职责：
1. 解析 Markdown 范文结构：标题/小标题、段落、图片位置、引用、特殊排版块、代码块、列表；
2. 按六个维度（开头/正文/小标题/观点/结尾/排版）提取可核对的写作习惯：
   - 每条习惯都有规则文本、解释、证据片段（excerpt + position/line）与置信度；
   - 单篇范文只产生低置信度建议（0.45，低于自动注入阈值 0.60）；
   - 同一规则在多篇范文重复出现时由导入服务聚合提升置信度；
3. 生成 RepresentativeSamples（开头/小标题/观点/结尾/排版代表样本）；
4. 聚合多篇范文为 StyleProfile（按平台 / 文章类型作用域隔离）。

全部为确定性统计与规则判断，不调用模型，不伪造证据。
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime

from mediaflow.style.common import (
    MIN_INJECT_CONFIDENCE,
    normalize_article_type,
    reference_confidence,
    rule_fingerprint,
)

DIMENSION_ORDER = ("opening", "body", "subheadings", "opinion", "ending", "formatting")
DIMENSION_LABELS = {
    "opening": "开头",
    "body": "正文",
    "subheadings": "小标题",
    "opinion": "观点",
    "ending": "结尾",
    "formatting": "排版",
}

REFERENCE_SINGLE_CONFIDENCE = 0.45

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)、])\s+(.+)$")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_IMAGE_ONLY_RE = re.compile(r"^(?:\s*!\[[^\]]*\]\([^)]+\)\s*)+$")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;\n]+")
_BOLD_RE = re.compile(r"\*\*([^*\n]+)\*\*")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_FIRST_PERSON_RE = re.compile(r"我们|我|笔者")

_JUDGMENT_MARKERS = (
    "我认为", "我的判断", "在我看来", "更准确地说", "关键是", "本质上", "实际上",
    "我更倾向", "我的观点", "我觉得", "我判断", "坦白说", "说实话", "核心是",
)
_UNCERTAINTY_MARKERS = (
    "可能", "或许", "大概率", "不确定", "尚不清楚", "待验证", "未必", "据称",
    "尚未证实", "也许", "大概",
)
_CONTRAST_MARKERS = ("不是", "而是", "反而", "恰恰相反", "反过来", "其实", "但是", "然而", "不过")
_TRANSITION_MARKERS = (
    "但", "不过", "其实", "换句话说", "接下来", "先说", "反过来", "然而", "另外", "再说",
)
_EXAMPLE_MARKERS = ("比如", "例如", "举个例子", "案例", "场景", "举例", "拿")
_ANALOGY_MARKERS = ("就像", "相当于", "打个比方", "可以理解为", "好比", "类比")
_CONCLUSION_MARKERS = ("所以", "因此", "这说明", "意味着", "结论是", "可见", "由此")
_RHETORICAL_MARKERS = ("不是吗", "难道", "凭什么", "为什么不", "何必", "怎么可能", "谁不想")
_STANCE_MARKERS = (
    "我同意", "我认同", "我不认同", "我不同意", "我反对", "我怀疑",
    "我倾向于", "我更倾向", "我支持", "我不看好",
)
_SUMMARY_MARKERS = ("总之", "总结", "回顾", "一句话", "综上", "归根结底", "说到底", "最后")
_SIGNATURE_MARKERS = (
    "我是", "作者", "公众号", "关注", "点赞", "在看", "转发", "往期",
    "推荐阅读", "星标", "二维码", "加我", "微信号",
)
_AUTHOR_INTRO_MARKERS = ("我是", "大家好", "欢迎关注", "点击上方", "作者简介", "关于我", "点击蓝字")
_PERSONAL_MARKERS = (
    "我去年", "我曾经", "我之前", "记得", "有一次", "我自己", "我的经历",
    "亲身体验", "做项目时", "去年", "前两天", "上周", "刚入行", "我遇到",
)
_PHENOMENON_MARKERS = (
    "最近", "这两年", "这几年", "随着", "越来越多", "相信很多人",
    "不知道你有没有", "大家有没有", "很多人", "眼下", "如今", "现在很多",
)
_OPENING_CONCLUSION_MARKERS = (
    "先说结论", "直接说", "结论", "其实", "答案", "一句话", "先说结果", "先给结论",
)
_INTERACTION_MARKERS = ("欢迎", "留言", "讨论", "你怎么看", "评论区", "说说你的")
_TECH_TERM_MARKERS = (
    "API", "SDK", "SQL", "数据库", "缓存", "架构", "算法", "接口", "部署", "容器",
    "性能", "并发", "事务", "索引", "模型", "推理", "训练", "框架", "协议", "服务端",
)


def _non_space_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def _count_markers(text: str, markers: tuple[str, ...]) -> int:
    body = text or ""
    return sum(body.count(marker) for marker in markers)


def _snippet(text: str, markers: tuple[str, ...] | None = None, limit: int = 140) -> str:
    raw = re.sub(r"\s+", " ", text or "").strip()
    if not raw:
        return ""
    if markers:
        for sentence in _SENTENCE_SPLIT_RE.split(raw):
            part = sentence.strip()
            if part and any(marker in part for marker in markers):
                return part[:limit]
    return raw[:limit]


def _find_paragraph(paragraphs: list[dict], markers: tuple[str, ...] | None = None) -> dict:
    if not paragraphs:
        return {"text": "", "position": 0, "line": 0}
    if markers:
        for paragraph in paragraphs:
            if any(marker in paragraph.get("text", "") for marker in markers):
                return paragraph
    return paragraphs[0]


def _item(paragraph: dict, text: str | None = None) -> dict:
    return {
        "text": (text if text is not None else paragraph.get("text", "")),
        "position": paragraph.get("position", 0),
        "line": paragraph.get("line", 0),
    }


def _trait(
    trait: str,
    category: str,
    dimension: str,
    rule: str,
    summary: str,
    items: list[dict],
    *,
    apply_eligible: bool = True,
    strength: float = 0.5,
) -> dict:
    cleaned: list[dict] = []
    seen: set[str] = set()
    for raw in items or []:
        text = re.sub(r"\s+", " ", str(raw.get("text") or "")).strip()
        if not text:
            continue
        key = text[:80]
        if key in seen:
            continue
        seen.add(key)
        cleaned.append({
            "text": text[:240],
            "position": raw.get("position", 0),
            "line": raw.get("line", 0),
        })
    if not cleaned:
        cleaned.append({"text": "（全文）", "position": 0, "line": 0})
    return {
        "trait": trait,
        "category": category,
        "dimension": dimension,
        "rule": rule,
        "summary": summary,
        "excerpts": [item["text"][:160] for item in cleaned[:3]],
        "_items": cleaned[:3],
        "apply_eligible": apply_eligible,
        "strength": round(strength, 2),
    }


def _classify_heading(text: str) -> str:
    value = (text or "").strip()
    if "？" in value or "?" in value or re.match(
        r"^(为什么|如何|怎么|怎样|凭什么|什么是|到底|哪)", value
    ):
        return "question"
    if re.search(r"(其实|不是|才是|关键|本质|别再|必须|应该|真相|误区|答案|正确)", value):
        return "judgment"
    if re.search(r"[你咱]|别|真的|到底|说白了|讲真", value):
        return "colloquial"
    if re.match(r"^[\d一二三四五六七八九十]+[、.．)）\s]", value):
        return "numbered"
    return "statement"


def parse_reference_markdown(
    markdown: str,
    *,
    title: str = "",
    author: str = "",
    source_url: str = "",
    source_kind: str = "",
) -> dict:
    """把范文 Markdown 解析为可分析结构（保留顺序与位置）。"""
    text = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = text.split("\n")
    paragraphs: list[dict] = []
    headings: list[dict] = []
    subheadings: list[dict] = []
    quotes: list[dict] = []
    blocks: list[dict] = []
    images: list[dict] = []
    list_samples: list[dict] = []
    code_blocks = 0
    inline_code = len(_INLINE_CODE_RE.findall(text))
    list_items = 0
    position = 0
    resolved_title = (title or "").strip()
    index = 0
    while index < len(lines):
        raw_line = lines[index]
        stripped = raw_line.strip()
        if not stripped:
            index += 1
            continue

        # 代码围栏：不计入段落/标题
        if stripped.startswith("```"):
            code_blocks += 1
            index += 1
            while index < len(lines) and not lines[index].strip().startswith("```"):
                index += 1
            index += 1
            continue

        # 特殊排版块 :::callout / takeaway / info / warning / opinion
        block_match = re.match(r"^:::\s*(\w+)?", stripped)
        if block_match:
            variant = (block_match.group(1) or "callout").lower()
            start_line = index + 1
            index += 1
            block_lines: list[str] = []
            while index < len(lines) and not lines[index].strip().startswith(":::"):
                if lines[index].strip():
                    block_lines.append(lines[index].strip())
                index += 1
            index += 1
            block_text = "\n".join(block_lines).strip()
            if block_text:
                position += 1
                blocks.append({
                    "kind": "block",
                    "variant": variant,
                    "text": block_text,
                    "position": position,
                    "line": start_line,
                })
            continue

        # 标题
        heading_match = _HEADING_RE.match(stripped)
        if heading_match:
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip()
            position += 1
            headings.append({
                "level": level,
                "text": heading_text,
                "position": position,
                "line": index + 1,
            })
            if level == 1 and not resolved_title:
                resolved_title = heading_text
            elif level >= 2 or (level == 1 and heading_text != resolved_title):
                subheadings.append({
                    "level": level,
                    "text": heading_text,
                    "position": position,
                    "line": index + 1,
                })
            index += 1
            continue

        # 引用块
        if stripped.startswith(">"):
            start_line = index + 1
            quote_lines: list[str] = []
            while index < len(lines) and lines[index].strip().startswith(">"):
                quote_lines.append(re.sub(r"^>\s?", "", lines[index].strip()))
                index += 1
            quote_text = " ".join(line.strip() for line in quote_lines if line.strip()).strip()
            if quote_text:
                position += 1
                quotes.append({
                    "text": quote_text,
                    "position": position,
                    "line": start_line,
                })
            continue

        # 独立图片行
        if _IMAGE_ONLY_RE.match(stripped):
            for image_match in _IMAGE_RE.finditer(stripped):
                position += 1
                images.append({
                    "alt": image_match.group(1).strip(),
                    "url": image_match.group(2).strip(),
                    "position": position,
                    "line": index + 1,
                })
            index += 1
            continue

        # 列表
        if _LIST_RE.match(stripped):
            start_line = index + 1
            while index < len(lines):
                current = lines[index].strip()
                if not current:
                    break
                list_match = _LIST_RE.match(current)
                if not list_match:
                    if current.startswith(("  ", "\t")):
                        index += 1
                        continue
                    break
                list_items += 1
                if len(list_samples) < 5:
                    position += 1
                    list_samples.append({
                        "text": list_match.group(1).strip(),
                        "position": position,
                        "line": index + 1,
                    })
                index += 1
            _ = start_line
            continue

        # 普通段落
        start_line = index + 1
        paragraph_lines: list[str] = []
        while index < len(lines):
            current = lines[index].strip()
            if not current:
                break
            if paragraph_lines and (
                _HEADING_RE.match(current)
                or current.startswith(("```", ":::", ">"))
                or _LIST_RE.match(current)
                or _IMAGE_ONLY_RE.match(current)
            ):
                break
            paragraph_lines.append(current)
            index += 1
        paragraph_text = " ".join(paragraph_lines).strip()
        if paragraph_text:
            position += 1
            for image_match in _IMAGE_RE.finditer(paragraph_text):
                images.append({
                    "alt": image_match.group(1).strip(),
                    "url": image_match.group(2).strip(),
                    "position": position,
                    "line": start_line,
                })
            paragraphs.append({
                "text": paragraph_text,
                "kind": "paragraph",
                "position": position,
                "line": start_line,
            })

    if not resolved_title:
        if headings:
            resolved_title = headings[0]["text"]
        elif paragraphs:
            resolved_title = paragraphs[0]["text"][:60]
    normalized_content = re.sub(r"\s+", "", text)
    content_hash = hashlib.sha256(normalized_content.encode("utf-8")).hexdigest()
    return {
        "title": resolved_title[:255],
        "author": (author or "").strip()[:255],
        "source_url": (source_url or "").strip(),
        "source_kind": (source_kind or "").strip(),
        "markdown": text,
        "content_hash": content_hash,
        "headings": headings,
        "subheadings": subheadings,
        "paragraphs": paragraphs,
        "quotes": quotes,
        "blocks": blocks,
        "images": images,
        "list_samples": list_samples,
        "list_items": list_items,
        "code_blocks": code_blocks,
        "inline_code": inline_code,
        "bold_samples": [
            {"text": match.group(1).strip()} for match in _BOLD_RE.finditer(text)
        ][:5],
        "bold_count": len(_BOLD_RE.findall(text)),
        "chars": _non_space_len(text),
    }


def _compute_metrics(structure: dict) -> dict:
    paragraphs = structure.get("paragraphs") or []
    quotes = structure.get("quotes") or []
    blocks = structure.get("blocks") or []
    subheadings = structure.get("subheadings") or []
    images = structure.get("images") or []

    paragraph_texts = [p["text"] for p in paragraphs]
    if not paragraph_texts and quotes:
        paragraph_texts = [q["text"] for q in quotes]
    if not paragraph_texts and blocks:
        paragraph_texts = [b["text"] for b in blocks]
    body_text = "\n".join(paragraph_texts)
    sentences = [
        part.strip()
        for part in _SENTENCE_SPLIT_RE.split(body_text)
        if part.strip()
    ]
    lengths = [_non_space_len(sentence) for sentence in sentences]
    paragraph_lengths = [_non_space_len(text) for text in paragraph_texts]
    one_sentence_paragraphs = len([
        text for text in paragraph_texts
        if len([part for part in _SENTENCE_SPLIT_RE.split(text) if part.strip()]) <= 1
    ])
    title = structure.get("title") or ""
    heading_lengths = [_non_space_len(h["text"]) for h in subheadings]
    heading_patterns = [_classify_heading(h["text"]) for h in subheadings]
    heading_count = len(subheadings)
    question_headings = len([p for p in heading_patterns if p == "question"])
    judgment_headings = len([p for p in heading_patterns if p == "judgment"])
    colloquial_headings = len([p for p in heading_patterns if p in ("colloquial", "question")])
    question_sentences = [s for s in sentences if "？" in s or "?" in s]
    body_chars = max(_non_space_len(body_text), 1)
    total_chars = max(structure.get("chars") or _non_space_len(structure.get("markdown") or ""), 1)
    images_count = len(images)

    first_person = len(_FIRST_PERSON_RE.findall(body_text))
    numbers = len(_NUMBER_RE.findall(body_text))
    judgment = _count_markers(body_text, _JUDGMENT_MARKERS)
    uncertainty = _count_markers(body_text, _UNCERTAINTY_MARKERS)
    tech_terms = _count_markers(body_text, _TECH_TERM_MARKERS)

    opening_text = paragraph_texts[0] if paragraph_texts else ""
    if "？" in opening_text or "?" in opening_text:
        opening_type = "question"
    elif _NUMBER_RE.search(opening_text):
        opening_type = "data"
    elif _count_markers(opening_text, _PERSONAL_MARKERS):
        opening_type = "personal"
    elif _count_markers(opening_text, _PHENOMENON_MARKERS):
        opening_type = "phenomenon"
    elif _count_markers(opening_text, _OPENING_CONCLUSION_MARKERS):
        opening_type = "conclusion"
    elif opening_text:
        opening_type = "statement"
    else:
        opening_type = "none"

    return {
        "chars": total_chars,
        "body_chars": body_chars,
        "paragraphs": len(paragraph_texts),
        "avg_paragraph_len": round(sum(paragraph_lengths) / len(paragraph_lengths), 1)
        if paragraph_lengths else 0.0,
        "one_sentence_paragraph_ratio": round(
            one_sentence_paragraphs / len(paragraph_texts), 2
        ) if paragraph_texts else 0.0,
        "sentences": len(sentences),
        "avg_sentence_len": round(sum(lengths) / len(lengths), 1) if lengths else 0.0,
        "short_sentence_ratio": round(
            len([n for n in lengths if n <= 15]) / len(lengths), 2
        ) if lengths else 0.0,
        "question_sentence_ratio": round(
            len(question_sentences) / len(sentences), 2
        ) if sentences else 0.0,
        "subheadings": heading_count,
        "heading_avg_len": round(sum(heading_lengths) / len(heading_lengths), 1)
        if heading_lengths else 0.0,
        "question_heading_ratio": round(question_headings / heading_count, 2)
        if heading_count else 0.0,
        "judgment_heading_ratio": round(judgment_headings / heading_count, 2)
        if heading_count else 0.0,
        "colloquial_heading_ratio": round(colloquial_headings / heading_count, 2)
        if heading_count else 0.0,
        "heading_variation": len(set(heading_patterns)) >= 2,
        "title_len": _non_space_len(title),
        "title_question": bool("？" in title or "?" in title),
        "first_person": first_person,
        "judgment": judgment,
        "uncertainty": uncertainty,
        "contrast": _count_markers(body_text, _CONTRAST_MARKERS),
        "transitions": _count_markers(body_text, _TRANSITION_MARKERS),
        "examples": _count_markers(body_text, _EXAMPLE_MARKERS),
        "analogy": _count_markers(body_text, _ANALOGY_MARKERS),
        "conclusion": _count_markers(body_text, _CONCLUSION_MARKERS),
        "rhetorical": _count_markers(body_text, _RHETORICAL_MARKERS),
        "stance": _count_markers(body_text, _STANCE_MARKERS),
        "numbers": numbers,
        "tech_terms": tech_terms,
        "code_blocks": structure.get("code_blocks", 0),
        "inline_code": structure.get("inline_code", 0),
        "list_items": structure.get("list_items", 0),
        "bold_count": structure.get("bold_count", 0),
        "quotes": len(quotes),
        "blocks": len(blocks),
        "images": images_count,
        "image_density": round(images_count / total_chars * 1000, 2) if total_chars else 0.0,
        "opening_type": opening_type,
    }


def _opening_traits(opening_paragraph: dict) -> list[dict]:
    opening_text = opening_paragraph.get("text", "")
    if not opening_text:
        return []
    traits: list[dict] = []
    base_item = _item(opening_paragraph)
    if _count_markers(opening_text, _AUTHOR_INTRO_MARKERS):
        traits.append(_trait(
            "opening_author_intro", "FORMATTING", "opening",
            "开头有固定的作者自我介绍或关注引导",
            "开篇出现作者身份介绍或关注引导模板",
            [_item(opening_paragraph, _snippet(opening_text, _AUTHOR_INTRO_MARKERS))],
            apply_eligible=False, strength=0.8,
        ))
    if "？" in opening_text or "?" in opening_text:
        traits.append(_trait(
            "opening_question", "STRUCTURE", "opening",
            "开头用提问切入，首段抛出问题",
            "首段以问句开场，先抛出读者关心的问题",
            [base_item], strength=0.85,
        ))
    elif _NUMBER_RE.search(opening_text):
        traits.append(_trait(
            "opening_data", "STRUCTURE", "opening",
            "开头用具体数据或数字切入",
            "首段引用具体数字/数据建立可信度",
            [_item(opening_paragraph, _snippet(opening_text))], strength=0.8,
        ))
    elif _count_markers(opening_text, _PERSONAL_MARKERS):
        traits.append(_trait(
            "opening_personal", "STRUCTURE", "opening",
            "开头从个人经历或亲身体验切入",
            "首段从作者自己的经历或踩坑故事讲起",
            [base_item], strength=0.75,
        ))
    elif _count_markers(opening_text, _PHENOMENON_MARKERS):
        traits.append(_trait(
            "opening_phenomenon", "STRUCTURE", "opening",
            "开头从行业现象或普遍困惑切入",
            "首段先描述行业现象或读者普遍困惑",
            [base_item], strength=0.7,
        ))
    elif _count_markers(opening_text, _OPENING_CONCLUSION_MARKERS):
        traits.append(_trait(
            "opening_conclusion", "STRUCTURE", "opening",
            "开头直接亮出结论或判断",
            "首段直接给出结论/判断，不绕弯子",
            [base_item], strength=0.8,
        ))
    else:
        traits.append(_trait(
            "opening_statement", "STRUCTURE", "opening",
            "开头直接陈述事实进入主题，少铺垫",
            "首段直接陈述事实或背景，不做额外铺垫",
            [base_item], strength=0.5,
        ))
    return traits


def _body_traits(paragraphs: list[dict], metrics: dict) -> list[dict]:
    if not paragraphs:
        return []
    traits: list[dict] = []
    first_para = _item(paragraphs[0])
    avg_sentence = metrics["avg_sentence_len"]
    if avg_sentence and avg_sentence <= 20:
        traits.append(_trait(
            "body_short_sentence", "LANGUAGE", "body",
            "正文以短句为主，句子普遍不超过 20 字",
            f"平均句长约 {avg_sentence} 字，短句占比 {int(metrics['short_sentence_ratio'] * 100)}%",
            [first_para], strength=0.8,
        ))
    elif avg_sentence >= 35:
        traits.append(_trait(
            "body_long_sentence", "LANGUAGE", "body",
            "正文句子偏长，习惯用复合句展开",
            f"平均句长约 {avg_sentence} 字，倾向长句连续论述",
            [first_para], strength=0.65,
        ))
    else:
        traits.append(_trait(
            "body_medium_sentence", "LANGUAGE", "body",
            "正文句子长短适中，以 20-35 字句为主",
            f"平均句长约 {avg_sentence} 字，长短句搭配",
            [first_para], strength=0.5,
        ))

    avg_paragraph = metrics["avg_paragraph_len"]
    if avg_paragraph and avg_paragraph <= 90:
        traits.append(_trait(
            "body_short_paragraph", "FORMATTING", "body",
            "段落偏短，常以一两句话成段",
            f"平均段长约 {avg_paragraph} 字，单段信息集中",
            [first_para], strength=0.8,
        ))
    elif avg_paragraph >= 200:
        traits.append(_trait(
            "body_long_paragraph", "FORMATTING", "body",
            "段落偏长，习惯整段连续论述",
            f"平均段长约 {avg_paragraph} 字，一个段落承载完整论述",
            [first_para], strength=0.65,
        ))
    else:
        traits.append(_trait(
            "body_medium_paragraph", "FORMATTING", "body",
            "段落长度适中，按语义自然分段",
            f"平均段长约 {avg_paragraph} 字",
            [first_para], strength=0.5,
        ))

    first_person_density = metrics["first_person"] / max(metrics["body_chars"], 1) * 1000
    if metrics["first_person"] >= 3 or first_person_density >= 8:
        traits.append(_trait(
            "body_first_person", "LANGUAGE", "body",
            "正文常用第一人称叙述个人视角",
            f"第一人称出现 {metrics['first_person']} 次，带明显个人视角",
            [_item(_find_paragraph(paragraphs, ("我", "我们", "笔者")))], strength=0.75,
        ))
    else:
        traits.append(_trait(
            "body_objective", "LANGUAGE", "body",
            "正文少用第一人称，以客观陈述为主",
            f"第一人称仅出现 {metrics['first_person']} 次",
            [first_para], strength=0.55,
        ))

    if metrics["judgment"] >= 2:
        traits.append(_trait(
            "body_opinion_frequent", "CONTENT", "body",
            "正文频繁给出个人判断",
            f"个人判断标记出现 {metrics['judgment']} 次",
            [_item(_find_paragraph(paragraphs, _JUDGMENT_MARKERS))], strength=0.8,
        ))
    else:
        traits.append(_trait(
            "body_opinion_sparse", "CONTENT", "body",
            "正文以事实陈述为主，个人判断较少",
            f"个人判断标记仅出现 {metrics['judgment']} 次",
            [first_para], strength=0.5,
        ))

    if metrics["code_blocks"] > 0 or metrics["inline_code"] >= 2:
        traits.append(_trait(
            "body_tech_code", "CONTENT", "body",
            "技术解释配合代码或命令示例",
            f"代码块 {metrics['code_blocks']} 个、行内代码 {metrics['inline_code']} 处",
            [first_para], strength=0.8,
        ))
    if metrics["analogy"] > 0:
        traits.append(_trait(
            "body_tech_analogy", "CONTENT", "body",
            "技术概念常用类比帮助理解",
            "正文出现类比/打比方表达",
            [_item(_find_paragraph(paragraphs, _ANALOGY_MARKERS))], strength=0.7,
        ))
    if metrics["examples"] > 0 or metrics["numbers"] >= 3:
        traits.append(_trait(
            "body_examples", "CONTENT", "body",
            "观点常用案例或数据支撑",
            f"案例标记 {metrics['examples']} 处、数字/参数 {metrics['numbers']} 处",
            [_item(_find_paragraph(paragraphs, _EXAMPLE_MARKERS))], strength=0.75,
        ))
    if metrics["transitions"] >= 2:
        traits.append(_trait(
            "body_transition", "STRUCTURE", "body",
            "章节或段落间常用转折与过渡",
            f"转折/过渡表达出现 {metrics['transitions']} 次",
            [_item(_find_paragraph(paragraphs, _TRANSITION_MARKERS))], strength=0.65,
        ))
    if metrics["numbers"] >= 1 and metrics["judgment"] >= 1:
        traits.append(_trait(
            "body_data_opinion", "CONTENT", "body",
            "习惯先给数据或细节再下判断",
            "正文同时包含具体数据与个人判断，先事实后观点",
            [_item(_find_paragraph(paragraphs, _JUDGMENT_MARKERS))], strength=0.7,
        ))
    return traits[:8]


def _subheading_traits(subheadings: list[dict], metrics: dict) -> list[dict]:
    if not subheadings:
        return []
    heading_items = [
        {"text": h["text"], "position": h.get("position", 0), "line": h.get("line", 0)}
        for h in subheadings
    ]
    first_item = heading_items[0]
    traits: list[dict] = []
    avg_len = metrics["heading_avg_len"]
    if avg_len and avg_len <= 12:
        traits.append(_trait(
            "heading_short", "TITLE", "subheadings",
            "小标题简短，平均不超过 12 字",
            f"小标题平均约 {avg_len} 字",
            [first_item], strength=0.75,
        ))
    elif avg_len >= 20:
        traits.append(_trait(
            "heading_long", "TITLE", "subheadings",
            "小标题信息完整，平均 20 字以上",
            f"小标题平均约 {avg_len} 字，倾向完整表达",
            [first_item], strength=0.65,
        ))
    else:
        traits.append(_trait(
            "heading_medium", "TITLE", "subheadings",
            "小标题长度适中，约 12-20 字",
            f"小标题平均约 {avg_len} 字",
            [first_item], strength=0.5,
        ))

    question_items = [
        item for item in heading_items if _classify_heading(item["text"]) == "question"
    ]
    if metrics["question_heading_ratio"] >= 0.5 and question_items:
        traits.append(_trait(
            "heading_question", "TITLE", "subheadings",
            "小标题多用问句",
            f"问句小标题占比 {int(metrics['question_heading_ratio'] * 100)}%",
            question_items[:2], strength=0.8,
        ))
    judgment_items = [
        item for item in heading_items if _classify_heading(item["text"]) == "judgment"
    ]
    if metrics["judgment_heading_ratio"] >= 0.5 and judgment_items:
        traits.append(_trait(
            "heading_judgment", "TITLE", "subheadings",
            "小标题多用判断句或结论句",
            f"判断句小标题占比 {int(metrics['judgment_heading_ratio'] * 100)}%",
            judgment_items[:2], strength=0.75,
        ))
    colloquial_items = [
        item for item in heading_items
        if _classify_heading(item["text"]) in ("colloquial", "question")
    ]
    if metrics["colloquial_heading_ratio"] >= 0.5 and colloquial_items:
        traits.append(_trait(
            "heading_colloquial", "TITLE", "subheadings",
            "小标题偏口语化，像和读者对话",
            "小标题使用口语化表达或直接提问",
            colloquial_items[:2], strength=0.7,
        ))
    if len(heading_items) >= 2:
        if metrics["heading_variation"]:
            traits.append(_trait(
                "heading_varied", "TITLE", "subheadings",
                "小标题句式有变化，不重复同一模板",
                "相邻小标题混合使用不同句式",
                heading_items[:3], strength=0.65,
            ))
        else:
            traits.append(_trait(
                "heading_uniform", "TITLE", "subheadings",
                "小标题句式统一，保持同一节奏",
                "所有小标题使用同一类句式",
                heading_items[:2], strength=0.55,
            ))
    return traits[:6]


def _opinion_traits(paragraphs: list[dict], metrics: dict) -> list[dict]:
    if not paragraphs:
        return []
    traits: list[dict] = []
    if metrics["stance"] > 0:
        traits.append(_trait(
            "opinion_direct_stance", "CONTENT", "opinion",
            "表达赞同或反对时直接亮明立场",
            "出现「我同意/我反对/我怀疑」等明确表态",
            [_item(_find_paragraph(paragraphs, _STANCE_MARKERS))], strength=0.8,
        ))
    if metrics["question_sentence_ratio"] >= 0.12 or metrics["rhetorical"] > 0:
        traits.append(_trait(
            "opinion_rhetorical", "LANGUAGE", "opinion",
            "常用反问句推进观点",
            f"问句占比 {int(metrics['question_sentence_ratio'] * 100)}%，反问 {metrics['rhetorical']} 处",
            [_item(_find_paragraph(paragraphs, _RHETORICAL_MARKERS + ("？", "?")))],
            strength=0.75,
        ))
    if metrics["contrast"] >= 2:
        traits.append(_trait(
            "opinion_contrast", "LANGUAGE", "opinion",
            "常用对比与反转强化观点",
            f"对比/转折表达出现 {metrics['contrast']} 次",
            [_item(_find_paragraph(paragraphs, _CONTRAST_MARKERS))], strength=0.7,
        ))
    if metrics["conclusion"] >= 1 and (
        metrics["numbers"] >= 1 or metrics["code_blocks"] >= 1
        or metrics["inline_code"] >= 1 or metrics["tech_terms"] >= 1
    ):
        traits.append(_trait(
            "opinion_from_detail", "CONTENT", "opinion",
            "结论从技术细节推导，不空泛表态",
            "先给技术细节/数据，再推导出结论",
            [_item(_find_paragraph(paragraphs, _CONCLUSION_MARKERS))], strength=0.8,
        ))
    if metrics["uncertainty"] > 0:
        traits.append(_trait(
            "opinion_uncertainty", "LANGUAGE", "opinion",
            "不确定时使用「可能」「大概率」等限定表达",
            f"不确定措辞出现 {metrics['uncertainty']} 次",
            [_item(_find_paragraph(paragraphs, _UNCERTAINTY_MARKERS))], strength=0.65,
        ))
    elif metrics["judgment"] > 0:
        traits.append(_trait(
            "opinion_certain", "LANGUAGE", "opinion",
            "观点表达笃定，少用模糊限定",
            "下判断时语气明确，较少使用模糊限定",
            [_item(_find_paragraph(paragraphs, _JUDGMENT_MARKERS))], strength=0.6,
        ))
    if metrics["judgment"] > 0:
        traits.append(_trait(
            "opinion_judgment", "CONTENT", "opinion",
            "文中明确写出个人判断",
            f"「我认为/关键是」等判断标记出现 {metrics['judgment']} 次",
            [_item(_find_paragraph(paragraphs, _JUDGMENT_MARKERS))], strength=0.7,
        ))
    if not traits:
        traits.append(_trait(
            "opinion_implicit", "CONTENT", "opinion",
            "观点多隐含在事实陈述中，较少直接下判断",
            "全文以事实陈述为主，较少直接表态",
            [_item(paragraphs[0])], strength=0.5,
        ))
    return traits[:5]


def _ending_traits(ending_paragraph: dict) -> list[dict]:
    ending_text = ending_paragraph.get("text", "")
    if not ending_text:
        return []
    traits: list[dict] = []
    item = _item(ending_paragraph)
    has_content_signal = False
    if _count_markers(ending_text, _SUMMARY_MARKERS):
        has_content_signal = True
        traits.append(_trait(
            "ending_summary", "STRUCTURE", "ending",
            "结尾会总结全文要点",
            "结尾出现总结/回顾式收束",
            [_item(ending_paragraph, _snippet(ending_text, _SUMMARY_MARKERS))], strength=0.75,
        ))
    if _count_markers(ending_text, _JUDGMENT_MARKERS):
        has_content_signal = True
        traits.append(_trait(
            "ending_judgment", "CONTENT", "ending",
            "结尾给出个人判断或建议",
            "结尾落到作者自己的判断或行动建议",
            [_item(ending_paragraph, _snippet(ending_text, _JUDGMENT_MARKERS))], strength=0.75,
        ))
    if "？" in ending_text or "?" in ending_text or _count_markers(ending_text, _INTERACTION_MARKERS):
        has_content_signal = True
        traits.append(_trait(
            "ending_open_question", "STRUCTURE", "ending",
            "结尾抛出开放问题与读者互动",
            "结尾用提问或邀请讨论收束",
            [_item(ending_paragraph, _snippet(ending_text, _INTERACTION_MARKERS + ("？", "?")))],
            strength=0.75,
        ))
    if _count_markers(ending_text, _SIGNATURE_MARKERS):
        traits.append(_trait(
            "ending_signature", "FORMATTING", "ending",
            "结尾有固定签名或关注引导",
            "结尾包含作者签名、公众号信息或关注引导",
            [_item(ending_paragraph, _snippet(ending_text, _SIGNATURE_MARKERS))],
            apply_eligible=False, strength=0.8,
        ))
    if not has_content_signal:
        traits.append(_trait(
            "ending_natural", "STRUCTURE", "ending",
            "结尾自然收束，不做模板化总结",
            "结尾没有套用总结模板，自然收住",
            [item], strength=0.5,
        ))
    return traits[:4]


def _formatting_traits(structure: dict, paragraphs: list[dict], metrics: dict) -> list[dict]:
    traits: list[dict] = []
    first_para = _item(paragraphs[0]) if paragraphs else {"text": "（全文）", "position": 0, "line": 0}
    if metrics["one_sentence_paragraph_ratio"] >= 0.5 and paragraphs:
        traits.append(_trait(
            "fmt_linebreak", "FORMATTING", "formatting",
            "习惯一两句就换行，段落间留白",
            f"单句段落占比 {int(metrics['one_sentence_paragraph_ratio'] * 100)}%",
            [first_para], strength=0.8,
        ))
    elif metrics["paragraphs"] >= 2:
        traits.append(_trait(
            "fmt_paragraph_flow", "FORMATTING", "formatting",
            "段落按语义自然切分，不刻意拆碎",
            "段落长度相对完整，按语义分段",
            [first_para], strength=0.55,
        ))
    quotes = structure.get("quotes") or []
    if quotes:
        traits.append(_trait(
            "fmt_quote", "FORMATTING", "formatting",
            "常用引用块强调原话或关键结论",
            f"引用块出现 {len(quotes)} 处",
            [
                {"text": q["text"], "position": q.get("position", 0), "line": q.get("line", 0)}
                for q in quotes[:2]
            ],
            strength=0.8,
        ))
    blocks = structure.get("blocks") or []
    if blocks:
        traits.append(_trait(
            "fmt_callout", "FORMATTING", "formatting",
            "使用 callout/重点卡片突出关键信息",
            f"特殊排版块出现 {len(blocks)} 处",
            [
                {"text": b["text"], "position": b.get("position", 0), "line": b.get("line", 0)}
                for b in blocks[:2]
            ],
            strength=0.8,
        ))
    if metrics["bold_count"] >= 2 or (
        metrics["bold_count"] >= 1 and metrics["chars"]
        and metrics["bold_count"] / metrics["chars"] * 1000 >= 1
    ):
        bold_samples = structure.get("bold_samples") or []
        traits.append(_trait(
            "fmt_bold", "FORMATTING", "formatting",
            "关键句使用加粗强调",
            f"加粗出现 {metrics['bold_count']} 处",
            [{"text": s["text"], "position": 0, "line": 0} for s in bold_samples[:2]]
            or [first_para],
            strength=0.7,
        ))
    images = structure.get("images") or []
    if not images:
        traits.append(_trait(
            "fmt_no_images", "FORMATTING", "formatting",
            "以纯文字为主，基本不配图",
            "全文未插入图片，依靠文字推进",
            [first_para], strength=0.6,
        ))
    elif metrics["image_density"] >= 1.0 or len(images) >= 3:
        traits.append(_trait(
            "fmt_image_dense", "FORMATTING", "formatting",
            "图文结合紧密，常用配图辅助说明",
            f"共 {len(images)} 张图，约每千字 {metrics['image_density']} 张",
            [
                {
                    "text": f"图片：{img.get('alt') or '无 alt'}（{img.get('url')}）",
                    "position": img.get("position", 0),
                    "line": img.get("line", 0),
                }
                for img in images[:2]
            ],
            strength=0.75,
        ))
    else:
        traits.append(_trait(
            "fmt_image_moderate", "FORMATTING", "formatting",
            "适度配图，图片服务于段落说明",
            f"共 {len(images)} 张图，约每千字 {metrics['image_density']} 张",
            [
                {
                    "text": f"图片：{img.get('alt') or '无 alt'}（{img.get('url')}）",
                    "position": img.get("position", 0),
                    "line": img.get("line", 0),
                }
                for img in images[:2]
            ],
            strength=0.55,
        ))
    if metrics["code_blocks"] >= 1:
        traits.append(_trait(
            "fmt_code_block", "FORMATTING", "formatting",
            "代码或命令使用代码块呈现",
            f"代码块出现 {metrics['code_blocks']} 处",
            [first_para], strength=0.75,
        ))
    if metrics["list_items"] >= 2:
        list_samples = structure.get("list_samples") or []
        traits.append(_trait(
            "fmt_list", "FORMATTING", "formatting",
            "要点或步骤用列表呈现",
            f"列表项出现 {metrics['list_items']} 处",
            [
                {"text": s["text"], "position": s.get("position", 0), "line": s.get("line", 0)}
                for s in list_samples[:2]
            ]
            or [first_para],
            strength=0.65,
        ))
    if not traits:
        traits.append(_trait(
            "fmt_paragraph_flow", "FORMATTING", "formatting",
            "段落按语义自然切分，不刻意拆碎",
            "段落长度相对完整，按语义分段",
            [first_para], strength=0.5,
        ))
    return traits[:7]


def _representative_samples(
    structure: dict,
    paragraphs: list[dict],
    *,
    article_id: str,
    article_title: str,
    metrics: dict,
) -> dict:
    def _base(item: dict, reason: str, kind: str = "paragraph") -> dict:
        return {
            "text": str(item.get("text") or "")[:320],
            "position": item.get("position", 0),
            "line": item.get("line", 0),
            "article_id": article_id,
            "article_title": article_title,
            "reason": reason,
            "kind": kind,
        }

    samples: dict[str, list[dict]] = {
        "opening": [],
        "subheadings": [],
        "opinion": [],
        "ending": [],
        "formatting": [],
    }
    if paragraphs:
        samples["opening"].append(_base(paragraphs[0], "开篇段落"))
        samples["ending"].append(_base(paragraphs[-1], "结尾段落"))
    subheadings = structure.get("subheadings") or []
    for heading in subheadings[:5]:
        samples["subheadings"].append({
            "text": heading["text"],
            "position": heading.get("position", 0),
            "line": heading.get("line", 0),
            "article_id": article_id,
            "article_title": article_title,
            "reason": "小标题",
            "kind": "heading",
            "level": heading.get("level", 2),
        })
    opinion_markers = (
        _JUDGMENT_MARKERS + _STANCE_MARKERS + _CONTRAST_MARKERS + _RHETORICAL_MARKERS
    )
    for paragraph in paragraphs:
        text = paragraph.get("text", "")
        if any(marker in text for marker in opinion_markers) or "？" in text or "?" in text:
            samples["opinion"].append(
                _base(_item(paragraph, _snippet(text, opinion_markers + ("？", "?"))), "观点表达")
            )
        if len(samples["opinion"]) >= 3:
            break
    if not samples["opinion"] and paragraphs:
        samples["opinion"].append(_base(paragraphs[0], "事实陈述"))
    for quote in (structure.get("quotes") or [])[:2]:
        samples["formatting"].append({
            "text": quote["text"][:320],
            "position": quote.get("position", 0),
            "line": quote.get("line", 0),
            "article_id": article_id,
            "article_title": article_title,
            "reason": "引用块",
            "kind": "quote",
        })
    for block in (structure.get("blocks") or [])[:2]:
        samples["formatting"].append({
            "text": block["text"][:320],
            "position": block.get("position", 0),
            "line": block.get("line", 0),
            "article_id": article_id,
            "article_title": article_title,
            "reason": f"特殊排版块（{block.get('variant', 'callout')}）",
            "kind": "block",
        })
    for image in (structure.get("images") or [])[:2]:
        samples["formatting"].append({
            "text": f"图片：{image.get('alt') or '无 alt'}（{image.get('url')}）",
            "position": image.get("position", 0),
            "line": image.get("line", 0),
            "article_id": article_id,
            "article_title": article_title,
            "reason": "图片位置",
            "kind": "image",
        })
    if not samples["formatting"] and paragraphs:
        samples["formatting"].append(
            _base(
                _item(
                    paragraphs[0],
                    f"段落排版：平均段长约 {metrics['avg_paragraph_len']} 字，"
                    f"单句段落占比 {int(metrics['one_sentence_paragraph_ratio'] * 100)}%",
                ),
                "排版习惯",
            )
        )
    return samples


def analyze_reference_article(
    structure: dict,
    *,
    article_id: str = "",
    platform: str = "",
    article_type: str = "",
) -> dict:
    """单篇范文的确定性风格分析 → StyleProfile / StyleRuleProposal / StyleEvidence / Samples。"""
    title = structure.get("title") or ""
    author = structure.get("author") or ""
    source_url = structure.get("source_url") or ""
    source_kind = structure.get("source_kind") or ""
    paragraphs = structure.get("paragraphs") or []
    metrics = _compute_metrics(structure)
    opening_paragraph = paragraphs[0] if paragraphs else {}
    ending_paragraph = paragraphs[-1] if paragraphs else {}

    traits: list[dict] = []
    traits.extend(_opening_traits(opening_paragraph))
    traits.extend(_body_traits(paragraphs, metrics))
    traits.extend(_subheading_traits(structure.get("subheadings") or [], metrics))
    traits.extend(_opinion_traits(paragraphs, metrics))
    traits.extend(_ending_traits(ending_paragraph))
    traits.extend(_formatting_traits(structure, paragraphs, metrics))

    evidence: list[dict] = []
    proposals: list[dict] = []
    public_traits: list[dict] = []
    for trait in traits:
        trait_evidence: list[dict] = []
        for idx, item in enumerate(trait.get("_items") or []):
            evidence_id = hashlib.sha256(
                f"{article_id}:{trait['trait']}:{idx}:{item['text'][:40]}".encode()
            ).hexdigest()[:12]
            entry = {
                "evidence_id": evidence_id,
                "imported_article_id": article_id,
                "article_id": article_id,
                "article_title": title,
                "dimension": trait["dimension"],
                "trait": trait["trait"],
                "excerpt": item["text"][:240],
                "position": item.get("position", 0),
                "line": item.get("line", 0),
                "source": "imported_article",
                "usage": "style_reference",
                "source_url": source_url,
            }
            trait_evidence.append(entry)
            evidence.append(entry)
        rule_text = trait["rule"]
        proposals.append({
            "rule": rule_text,
            "category": trait["category"],
            "dimension": trait["dimension"],
            "trait": trait["trait"],
            "confidence": REFERENCE_SINGLE_CONFIDENCE,
            "low_confidence": REFERENCE_SINGLE_CONFIDENCE < MIN_INJECT_CONFIDENCE,
            "apply_eligible": trait["apply_eligible"],
            "strength": trait["strength"],
            "summary": trait["summary"],
            "suggested_action": (
                "单篇范文仅作低置信度建议：建议再导入 2 篇以上同类范文，"
                "或人工确认后再采纳"
            ),
            "evidence": trait_evidence,
            "fingerprint": rule_fingerprint(
                rule_text, platform=platform, article_type=article_type
            ),
        })
        public_traits.append({
            "trait": trait["trait"],
            "category": trait["category"],
            "dimension": trait["dimension"],
            "rule": rule_text,
            "summary": trait["summary"],
            "excerpts": trait["excerpts"],
            "apply_eligible": trait["apply_eligible"],
            "strength": trait["strength"],
        })

    dimensions: dict[str, dict] = {}
    for dimension in DIMENSION_ORDER:
        dim_traits = [t for t in public_traits if t["dimension"] == dimension]
        dim_evidence = [e for e in evidence if e["dimension"] == dimension]
        dimensions[dimension] = {
            "key": dimension,
            "label": DIMENSION_LABELS[dimension],
            "summary": "；".join(t["summary"] for t in dim_traits)
            if dim_traits else f"未观察到明显的{DIMENSION_LABELS[dimension]}习惯",
            "traits": dim_traits,
            "evidence": dim_evidence[:8],
        }

    samples = _representative_samples(
        structure, paragraphs, article_id=article_id, article_title=title, metrics=metrics
    )
    profile = {
        "article_id": article_id,
        "title": title,
        "author": author,
        "platform": platform,
        "article_type": article_type,
        "source_url": source_url,
        "source_kind": source_kind,
        "content_hash": structure.get("content_hash", ""),
        "summary": (
            f"《{title or '未命名范文'}》共 {metrics['chars']} 字、"
            f"{metrics['paragraphs']} 段、{metrics['subheadings']} 个小标题、"
            f"{metrics['images']} 张图片；提取 {len(proposals)} 条低置信度风格建议"
            f"（单篇置信度 {REFERENCE_SINGLE_CONFIDENCE:.2f}）。"
        ),
        "dimensions": dimensions,
        "metrics": metrics,
        "evidence_count": len(evidence),
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    structure_summary = {
        "headings": structure.get("headings") or [],
        "subheadings": structure.get("subheadings") or [],
        "quotes": structure.get("quotes") or [],
        "blocks": structure.get("blocks") or [],
        "images": structure.get("images") or [],
        "list_samples": structure.get("list_samples") or [],
        "paragraphs": len(paragraphs),
        "code_blocks": structure.get("code_blocks", 0),
        "inline_code": structure.get("inline_code", 0),
        "list_items": structure.get("list_items", 0),
        "bold_count": structure.get("bold_count", 0),
    }
    return {
        "title": title,
        "author": author,
        "source_url": source_url,
        "source_kind": source_kind,
        "platform": platform,
        "article_type": article_type,
        "content_hash": structure.get("content_hash", ""),
        "structure": structure_summary,
        "metrics": metrics,
        "dimensions": dimensions,
        "profile": profile,
        "rule_proposals": proposals,
        "evidence": evidence,
        "representative_samples": samples,
        "style_rules": [p["rule"] for p in proposals],
    }


def _avg(values: list[float]) -> float:
    return round(sum(values) / len(values), 2) if values else 0.0


def aggregate_reference_profile(
    articles: list[dict],
    *,
    platform: str | None = None,
    article_type: str | None = None,
    proposals_map: dict[str, dict] | None = None,
) -> dict:
    """多篇范文聚合为 StyleProfile（含维度画像、规则聚合、代表样本与证据）。"""
    proposals_map = proposals_map or {}
    analyses = [item for item in articles if isinstance(item.get("analysis"), dict)]
    count = len(analyses)

    by_type: dict[str, int] = {}
    by_platform: dict[str, int] = {}
    for item in articles:
        by_type[item.get("article_type") or ""] = by_type.get(item.get("article_type") or "", 0) + 1
        by_platform[item.get("platform") or "generic"] = (
            by_platform.get(item.get("platform") or "generic", 0) + 1
        )

    dimensions: dict[str, dict] = {}
    for dimension in DIMENSION_ORDER:
        grouped: dict[str, dict] = {}
        for item in analyses:
            analysis = item["analysis"]
            article_id = item.get("id") or ""
            title = item.get("title") or analysis.get("title") or ""
            dim = (analysis.get("dimensions") or {}).get(dimension) or {}
            for trait in dim.get("traits") or []:
                key = trait.get("trait") or trait.get("rule")
                if not key:
                    continue
                bucket = grouped.setdefault(key, {
                    "trait": key,
                    "dimension": dimension,
                    "category": trait.get("category", ""),
                    "rule": trait.get("rule", ""),
                    "summaries": [],
                    "article_ids": [],
                    "article_titles": [],
                    "evidence": [],
                    "apply_eligible": trait.get("apply_eligible", True),
                })
                if article_id not in bucket["article_ids"]:
                    bucket["article_ids"].append(article_id)
                    bucket["article_titles"].append(title)
                    bucket["evidence"].extend([
                        {
                            "imported_article_id": article_id,
                            "article_id": article_id,
                            "article_title": title,
                            "evidence_id": ev.get("evidence_id", ""),
                            "excerpt": ev.get("excerpt", ""),
                            "position": ev.get("position", 0),
                            "line": ev.get("line", 0),
                            "source": "imported_article",
                            "usage": "style_reference",
                        }
                        for ev in (dim.get("evidence") or [])
                        if ev.get("trait") == key
                    ][:2])
                if trait.get("summary") and trait["summary"] not in bucket["summaries"]:
                    bucket["summaries"].append(trait["summary"])
        items: list[dict] = []
        for bucket in grouped.values():
            occurrences = len(bucket["article_ids"])
            confidence = reference_confidence(occurrences)
            auto_apply = (
                occurrences >= 2
                and confidence >= MIN_INJECT_CONFIDENCE
                and bool(bucket["apply_eligible"])
            )
            items.append({
                "trait": bucket["trait"],
                "dimension": dimension,
                "category": bucket["category"],
                "rule": bucket["rule"],
                "summary": "；".join(bucket["summaries"][:2]),
                "occurrences": occurrences,
                "confidence": confidence,
                "low_confidence": confidence < MIN_INJECT_CONFIDENCE,
                "style_stability": "long_term" if occurrences >= 2 else "single_article",
                "auto_apply": auto_apply,
                "needs_manual_approval": not auto_apply,
                "apply_eligible": bucket["apply_eligible"],
                "article_ids": bucket["article_ids"],
                "article_titles": bucket["article_titles"],
                "evidence": bucket["evidence"][:6],
            })
        items.sort(key=lambda entry: (-entry["occurrences"], -entry["confidence"], entry["trait"]))
        dimensions[dimension] = {
            "key": dimension,
            "label": DIMENSION_LABELS[dimension],
            "article_count": count,
            "summary": (
                "；".join(f"{entry['rule']}（{entry['occurrences']} 篇）" for entry in items[:3])
                if items else f"暂无{DIMENSION_LABELS[dimension]}维度的范文证据"
            ),
            "items": items,
        }

    rule_groups: dict[str, dict] = {}
    for item in analyses:
        analysis = item["analysis"]
        article_id = item.get("id") or ""
        title = item.get("title") or analysis.get("title") or ""
        for candidate in analysis.get("rule_proposals") or []:
            rule_text = candidate.get("rule") or ""
            if not rule_text:
                continue
            fingerprint = candidate.get("fingerprint") or rule_fingerprint(
                rule_text,
                platform=item.get("platform") or "",
                article_type=item.get("article_type") or "",
            )
            bucket = rule_groups.setdefault(fingerprint, {
                "fingerprint": fingerprint,
                "rule": rule_text,
                "category": candidate.get("category", "LANGUAGE"),
                "dimension": candidate.get("dimension", ""),
                "trait": candidate.get("trait", ""),
                "apply_eligible": bool(candidate.get("apply_eligible", True)),
                "article_ids": [],
                "evidence": [],
            })
            if article_id not in bucket["article_ids"]:
                bucket["article_ids"].append(article_id)
                bucket["evidence"].extend(list(candidate.get("evidence") or [])[:2])
    rules: list[dict] = []
    for fingerprint, bucket in rule_groups.items():
        occurrences = len(bucket["article_ids"])
        confidence = reference_confidence(occurrences)
        proposal = proposals_map.get(fingerprint) or {}
        auto_apply = (
            occurrences >= 2
            and confidence >= MIN_INJECT_CONFIDENCE
            and bool(bucket["apply_eligible"])
        )
        rules.append({
            "fingerprint": fingerprint,
            "rule": bucket["rule"],
            "category": bucket["category"],
            "dimension": bucket["dimension"],
            "trait": bucket["trait"],
            "occurrences": occurrences,
            "confidence": confidence,
            "low_confidence": confidence < MIN_INJECT_CONFIDENCE,
            "injectable": confidence >= MIN_INJECT_CONFIDENCE,
            "style_stability": "long_term" if occurrences >= 2 else "single_article",
            "auto_apply": auto_apply,
            "needs_manual_approval": not auto_apply,
            "apply_eligible": bucket["apply_eligible"],
            "article_ids": bucket["article_ids"],
            "evidence": bucket["evidence"][:6],
            "proposal_id": proposal.get("id"),
            "proposal_status": proposal.get("status"),
        })
    rules.sort(key=lambda entry: (-entry["occurrences"], -entry["confidence"], entry["rule"]))
    low_confidence_rules = len([rule for rule in rules if rule["low_confidence"]])
    high_confidence_rules = len(rules) - low_confidence_rules
    long_term_style = [rule for rule in rules if rule["style_stability"] == "long_term"]
    single_article_traits = [rule for rule in rules if rule["style_stability"] == "single_article"]

    sample_groups: dict[str, list[dict]] = {key: [] for key in (
        "opening", "subheadings", "opinion", "ending", "formatting",
    )}
    seen_samples: dict[str, set[str]] = {key: set() for key in sample_groups}
    for item in analyses:
        analysis = item["analysis"]
        samples = analysis.get("representative_samples") or {}
        for key in sample_groups:
            for sample in samples.get(key) or []:
                text = str(sample.get("text") or "").strip()
                if not text or text[:80] in seen_samples[key]:
                    continue
                seen_samples[key].add(text[:80])
                sample_groups[key].append(sample)
                if len(sample_groups[key]) >= 5:
                    break

    metrics_list = [item["analysis"].get("metrics") or {} for item in analyses]
    aggregate_metrics = {
        "articles": count,
        "avg_sentence_len": _avg([m.get("avg_sentence_len", 0) for m in metrics_list]),
        "avg_paragraph_len": _avg([m.get("avg_paragraph_len", 0) for m in metrics_list]),
        "short_sentence_ratio": _avg([m.get("short_sentence_ratio", 0) for m in metrics_list]),
        "question_sentence_ratio": _avg([m.get("question_sentence_ratio", 0) for m in metrics_list]),
        "question_heading_ratio": _avg([m.get("question_heading_ratio", 0) for m in metrics_list]),
        "one_sentence_paragraph_ratio": _avg([
            m.get("one_sentence_paragraph_ratio", 0) for m in metrics_list
        ]),
        "image_density": _avg([m.get("image_density", 0) for m in metrics_list]),
        "first_person": sum(int(m.get("first_person", 0)) for m in metrics_list),
        "judgment": sum(int(m.get("judgment", 0)) for m in metrics_list),
        "uncertainty": sum(int(m.get("uncertainty", 0)) for m in metrics_list),
        "code_blocks": sum(int(m.get("code_blocks", 0)) for m in metrics_list),
        "images": sum(int(m.get("images", 0)) for m in metrics_list),
    }

    top_dimensions = [
        f"{DIMENSION_LABELS[dim]}：{dimensions[dim]['summary']}"
        for dim in DIMENSION_ORDER
        if any(entry["occurrences"] >= 2 for entry in dimensions[dim]["items"])
    ]
    summary = (
        f"共分析 {count} 篇历史范文（{platform or '全部平台'} / "
        f"{article_type or '全部类型'}）：聚合出 {len(rules)} 条写法规则，"
        f"其中 {high_confidence_rules} 条在多篇范文中重复出现达到注入阈值，"
        f"{low_confidence_rules} 条为单篇低置信度建议。"
    )
    if top_dimensions:
        summary += "；高频习惯：" + "；".join(top_dimensions[:4])

    evidence_all: list[dict] = []
    for item in analyses:
        evidence_all.extend(list(item["analysis"].get("evidence") or []))
    return {
        "scope": {"platform": platform or "", "article_type": article_type or ""},
        "total_articles": count,
        "total_rules": len(rules),
        "high_confidence_rules": high_confidence_rules,
        "low_confidence_rules": low_confidence_rules,
        "long_term_style": long_term_style,
        "single_article_traits": single_article_traits,
        "by_article_type": by_type,
        "by_platform": by_platform,
        "metrics": aggregate_metrics,
        "dimensions": dimensions,
        "rules": rules,
        "representative_samples": sample_groups,
        "evidence": evidence_all[:60],
        "articles": [
            {
                "id": item.get("id"),
                "title": item.get("title"),
                "author": item.get("author", ""),
                "url": item.get("url", ""),
                "platform": item.get("platform", "generic"),
                "article_type": item.get("article_type", ""),
                "source_kind": item.get("source_kind", ""),
                "content_hash": item.get("content_hash", ""),
                "created_at": item.get("created_at"),
            }
            for item in articles
        ],
        "summary": summary,
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def normalize_reference_type(article_type: str) -> str:
    return normalize_article_type(article_type)
