"""文章策划（EditorialBrief）与重复检测（确定性核心）。

目标（技术文章策划与独立观点生成优化）：
- 大纲前先生成 EditorialBrief：核心问题/目标读者/读者痛点/核心判断/关键证据/
  反方观点/作者独立分析/独特角度/排除素材/读者价值；
- 章节必须有独立职责与信息增量，不能变成 README 目录翻译或功能清单；
- 全文重复检测：章节主题重复、语义重复、同一结论多次出现、段落无信息增量、
  标题句式重复；发现重复优先删减，不为了字数扩写。

本模块不调用模型，全部规则可离线单测；模型输出只作为候选内容。
"""

from __future__ import annotations

import math
import re
from typing import Any

BRIEF_FIELDS = (
    "core_question",
    "target_reader",
    "reader_pain",
    "central_thesis",
    "key_evidence",
    "competing_view",
    "author_insight",
    "article_angle",
    "excluded_topics",
    "article_value",
)

REQUIRED_BRIEF_FIELDS = (
    "core_question",
    "target_reader",
    "central_thesis",
    "author_insight",
    "article_angle",
)

SECTION_RESPONSIBILITY_FIELDS = (
    "section_purpose",
    "main_question",
    "key_claims",
    "required_evidence",
    "new_information",
    "previous_section_dependency",
    "avoid_repeating",
    "author_analysis",
)

# 分析性判断标记：README 复述通常没有这些词
ANALYTICAL_MARKERS = (
    "关键", "真正", "代价", "取舍", "问题", "风险", "取决于", "不是", "并非",
    "意味着", "本质", "为什么", "反而", "瓶颈", "边界", "判断", "值得", "隐患",
    "矛盾", "权衡", "前提", "误判", "盲区", "局限", "挑战", "局限", "真正",
)
README_PATTERNS = (
    "是一个", "是一款", "是一个开源", "主要功能", "功能介绍", "帮助团队",
    "致力于", "旨在", "提供了", "支持多种",
)
INSIGHT_REASONING_MARKERS = (
    "因为", "由于", "从现有", "如果", "意味着", "代价", "取决于", "相比",
    "而不是", "关键在于", "证据", "数据", "设计", "权衡", "前提", "说明",
)

_LEADING_CONNECTIVES = (
    "首先", "其次", "再次", "最后", "另外", "此外", "因此", "所以", "这意味着",
    "值得注意的是", "综上所述", "总而言之", "总的来说", "换句话说", "也就是说",
    "不难发现", "由此可见", "但是", "然而", "不过", "而且", "并且", "同时",
    "事实上", "实际上", "除此之外", "与此同时",
)

_TITLE_PATTERN_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^(为什么|为何)"), "为什么式"),
    (re.compile(r"^(如何|怎么|怎样)"), "如何式"),
    (re.compile(r"^从.+?(看|说起|谈起|切入)"), "从…看式"),
    (re.compile(r"^(拆解|聊聊|认识|理解|浅谈|深入|盘点|对比|分析)"), "动词开头式"),
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])|\n")


def _strip_punct(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", (text or "").lower())


def _bigrams(text: str) -> set[str]:
    cleaned = _strip_punct(text)
    grams = {cleaned[i : i + 2] for i in range(max(0, len(cleaned) - 1))}
    for token in re.findall(r"[a-z0-9_]{3,}", (text or "").lower()):
        grams.add(token)
    return grams


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _containment(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def _normalize_sentence(text: str) -> str:
    cleaned = _strip_punct(text)
    for prefix in _LEADING_CONNECTIVES:
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :]
            break
    return cleaned


def _as_text(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return "；".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


def _as_str_list(value: Any, limit: int = 8) -> list[str]:
    if isinstance(value, str):
        parts = re.split(r"[\n；;]+", value)
    elif isinstance(value, (list, tuple)):
        parts = [str(item) for item in value]
    else:
        parts = []
    result: list[str] = []
    for part in parts:
        text = part.strip()
        if text and text not in result:
            result.append(text[:300])
    return result[:limit]


def validate_editorial_brief(data: Any) -> dict:
    """校验并归一化 EditorialBrief（10 个字段），缺核心字段直接报错。"""
    if not isinstance(data, dict):
        raise ValueError("文章策划报告不是 JSON 对象")
    brief: dict[str, Any] = {}
    for field in ("core_question", "target_reader", "reader_pain", "central_thesis",
                  "competing_view", "author_insight", "article_angle", "article_value"):
        brief[field] = _as_text(data.get(field))[:600]
    evidence_raw = data.get("key_evidence") or []
    evidence: list[str] = []
    if isinstance(evidence_raw, (list, tuple)):
        for item in evidence_raw:
            if isinstance(item, dict):
                text = str(
                    item.get("evidence") or item.get("fact_text") or item.get("claim")
                    or item.get("text") or ""
                ).strip()
                fact_id = str(item.get("fact_id") or item.get("id") or "").strip()
                if fact_id and fact_id not in text:
                    text = f"{text}（{fact_id}）" if text else fact_id
            else:
                text = str(item).strip()
            if text and text not in evidence:
                evidence.append(text[:300])
    brief["key_evidence"] = evidence[:8]
    brief["excluded_topics"] = _as_str_list(data.get("excluded_topics"), limit=10)
    brief["primary_question"] = brief["core_question"]
    missing = [field for field in REQUIRED_BRIEF_FIELDS if not brief.get(field)]
    if missing:
        raise ValueError(f"文章策划报告缺少必填字段: {', '.join(missing)}")
    return brief


def brief_quality_checks(
    brief: dict, facts: list[dict] | None = None, material_text: str = ""
) -> dict:
    """EditorialBrief 质量检查：是否 README 复述、观点是否有推理、证据是否可追溯。"""
    facts = facts or []
    warnings: list[str] = []
    thesis = str(brief.get("central_thesis") or "")
    insight = str(brief.get("author_insight") or "")
    core_question = str(brief.get("core_question") or "")

    readme_like = (
        len(thesis) < 12
        or (
            not any(marker in thesis for marker in ANALYTICAL_MARKERS)
            and any(pattern in thesis for pattern in README_PATTERNS)
        )
    )
    if readme_like:
        warnings.append(
            "核心判断像 README 复述（缺少分析/取舍/判断），应改成可争论的观点而非项目简介"
        )

    insight_body = insight
    for prefix in ("我认为", "我觉得", "在我看来"):
        if insight_body.startswith(prefix):
            insight_body = insight_body[len(prefix) :].lstrip("，,：: ")
            break
    insight_ok = (
        len(insight) >= 12
        and not (insight.startswith(("我认为", "我觉得")) and len(insight_body) < 15)
        and not (
            not any(marker in insight for marker in INSIGHT_REASONING_MARKERS)
            and len(insight) < 30
        )
    )
    if not insight_ok:
        warnings.append("author_insight 缺少推理过程（不能只用「我认为」包装事实复述）")
    if insight and thesis and _jaccard(_bigrams(insight), _bigrams(thesis)) >= 0.75:
        warnings.append("author_insight 与 central_thesis 高度重复，没有提供独立分析")
        insight_ok = False

    question_marks = core_question.count("？") + core_question.count("?")
    single_focus = question_marks <= 1
    if not single_focus:
        warnings.append("core_question 包含多个问题，每篇文章必须只聚焦一个主要问题")

    excluded = brief.get("excluded_topics") or []
    if not excluded:
        warnings.append("excluded_topics 为空：未排除任何素材，容易写成功能清单堆砌")

    if not str(brief.get("competing_view") or "").strip():
        warnings.append("competing_view 为空：缺少反方观点/不同角度，观点容易一边倒")

    key_evidence = [str(item) for item in (brief.get("key_evidence") or [])]
    matched_evidence: list[str] = []
    unmatched_evidence: list[str] = []
    material_grams = _bigrams(material_text)
    for item in key_evidence:
        item_grams = _bigrams(item)
        linked = False
        for fact in facts:
            fact_text = f"{fact.get('fact_text') or ''} {fact.get('source_excerpt') or ''}"
            if str(fact.get("fact_id") or "") and str(fact.get("fact_id")) in item:
                linked = True
                break
            if _containment(item_grams, _bigrams(fact_text)) >= 0.5:
                linked = True
                break
        if not linked and material_grams and _containment(item_grams, material_grams) >= 0.6:
            linked = True
        (matched_evidence if linked else unmatched_evidence).append(item)
    if unmatched_evidence:
        warnings.append(
            f"{len(unmatched_evidence)} 条关键证据在事实清单/素材中找不到依据："
            + "；".join(unmatched_evidence[:2])
        )

    ok = (
        not readme_like
        and insight_ok
        and single_focus
        and not (facts and key_evidence and not matched_evidence)
    )
    return {
        "ok": ok,
        "readme_like": readme_like,
        "insight_ok": insight_ok,
        "single_focus": single_focus,
        "evidence_total": len(key_evidence),
        "evidence_matched": len(matched_evidence),
        "unmatched_evidence": unmatched_evidence,
        "excluded_topics_count": len(excluded),
        "warnings": warnings,
    }


def _title_pattern(title: str) -> str:
    raw = str(title or "").strip()
    for pattern, label in _TITLE_PATTERN_RULES:
        if pattern.search(raw):
            return label
    if "：" in raw or ":" in raw:
        return "冒号式"
    return ""


def _normalize_outline_section(section: dict) -> dict:
    section = section if isinstance(section, dict) else {}
    purpose = str(section.get("section_purpose") or section.get("purpose") or "").strip()
    return {
        "section_id": str(section.get("section_id") or ""),
        "title": str(section.get("title") or "").strip(),
        "section_purpose": purpose,
        "main_question": str(section.get("main_question") or "").strip(),
        "key_claims": _as_str_list(section.get("key_claims"), limit=6),
        "required_evidence": _as_str_list(section.get("required_evidence"), limit=6),
        "new_information": str(section.get("new_information") or "").strip(),
        "previous_section_dependency": str(section.get("previous_section_dependency") or "").strip(),
        "avoid_repeating": _as_str_list(section.get("avoid_repeating"), limit=6),
        "author_analysis": str(section.get("author_analysis") or "").strip(),
        "key_points": _as_str_list(section.get("key_points"), limit=8),
    }


def _material_headings(material_text: str) -> list[str]:
    headings: list[str] = []
    in_fence = False
    for line in (material_text or "").split("\n"):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = _HEADING_RE.match(stripped)
        if match and 2 <= len(match.group(1)) <= 3:
            title = match.group(2).strip()
            if title and title not in headings:
                headings.append(title)
    return headings


def analyze_outline_quality(
    sections: list[dict],
    brief: dict | None = None,
    facts: list[dict] | None = None,
    material_text: str = "",
) -> dict:
    """大纲质量分析：职责重复、信息增量、标题句式、README 翻译、是否偏离核心问题。"""
    items = [_normalize_outline_section(sec) for sec in (sections or []) if isinstance(sec, dict)]
    issues: list[str] = []
    warnings: list[str] = []
    duplicate_pairs: list[dict] = []

    def add_pair(kind: str, left: dict, right: dict, detail: str) -> None:
        key = (kind, left["section_id"], right["section_id"])
        if any((p["kind"], p["left"], p["right"]) == key for p in duplicate_pairs):
            return
        duplicate_pairs.append({
            "kind": kind,
            "left": left["section_id"],
            "right": right["section_id"],
            "left_title": left["title"],
            "right_title": right["title"],
            "detail": detail,
        })
        issues.append(
            f"章节「{left['title']}」与「{right['title']}」{detail}，建议合并或调整职责"
        )

    for index, left in enumerate(items):
        for right in items[index + 1 :]:
            title_sim = _jaccard(_bigrams(left["title"]), _bigrams(right["title"]))
            question_sim = _jaccard(
                _bigrams(left["main_question"]), _bigrams(right["main_question"])
            )
            purpose_sim = _jaccard(
                _bigrams(left["section_purpose"]), _bigrams(right["section_purpose"])
            )
            claims_left = set(left["key_claims"])
            claims_right = set(right["key_claims"])
            claims_overlap = len(claims_left & claims_right)
            if (
                title_sim >= 0.55
                or (left["main_question"] and right["main_question"] and question_sim >= 0.6)
                or (left["section_purpose"] and right["section_purpose"] and purpose_sim >= 0.7)
                or (claims_overlap >= 2 and _jaccard(claims_left, claims_right) >= 0.5)
            ):
                add_pair("responsibility_duplicate", left, right, "职责/主题重复")
            # 信息增量：后一章的 claims 全部被前一章覆盖
            if claims_right and claims_right <= claims_left:
                add_pair("no_information_gain", left, right, "后一章没有新增信息（论点已被前一章覆盖）")

    missing_fields: list[dict] = []
    for item in items:
        missing = []
        if not item["main_question"]:
            missing.append("main_question")
        if not item["new_information"]:
            missing.append("new_information")
        if not item["author_analysis"]:
            missing.append("author_analysis")
        if not item["required_evidence"]:
            missing.append("required_evidence")
        if not item["section_purpose"]:
            missing.append("section_purpose")
        if missing:
            missing_fields.append({"section_id": item["section_id"], "fields": missing})
            warnings.append(
                f"章节「{item['title']}」缺少章节职责字段：{'、'.join(missing)}"
            )

    # 标题句式重复
    pattern_groups: dict[str, list[str]] = {}
    for item in items:
        pattern = _title_pattern(item["title"])
        if pattern:
            pattern_groups.setdefault(pattern, []).append(item["title"])
    title_pattern_repeats: list[dict] = []
    for pattern, titles in pattern_groups.items():
        if len(titles) >= 2:
            title_pattern_repeats.append({"pattern": pattern, "titles": titles})
            issues.append(f"标题句式重复（{pattern}）：{' / '.join(titles[:4])}")

    # README 目录翻译检测
    readme_paraphrase = False
    readme_matched: list[str] = []
    headings = _material_headings(material_text)
    if headings and items:
        normalized_headings = [(h, _strip_punct(h)) for h in headings]
        for item in items:
            title_norm = _strip_punct(item["title"])
            if not title_norm:
                continue
            for heading, heading_norm in normalized_headings:
                if not heading_norm:
                    continue
                if (
                    heading_norm in title_norm
                    or title_norm in heading_norm
                    or _jaccard(_bigrams(item["title"]), _bigrams(heading)) >= 0.6
                ):
                    readme_matched.append(item["title"])
                    break
        threshold = max(2, math.ceil(len(items) * 0.5))
        if len(readme_matched) >= threshold:
            readme_paraphrase = True
            issues.append(
                "大纲标题与素材 README 目录高度一致，疑似按 README 目录翻译："
                + " / ".join(readme_matched[:4])
            )

    # 是否偏离 EditorialBrief 的核心问题/核心判断
    off_brief = False
    if brief:
        brief_text = " ".join(
            str(brief.get(key) or "")
            for key in ("core_question", "central_thesis", "article_angle", "author_insight")
        )
        outline_text = " ".join(
            " ".join(
                [item["title"], item["main_question"], item["new_information"], item["author_analysis"]]
                + item["key_claims"] + item["key_points"]
            )
            for item in items
        )
        shared = len(_bigrams(brief_text) & _bigrams(outline_text))
        # 中文常用二元组（如「分析」「延迟」）很容易偶然重合，低于 4 个共享二元组才判偏离
        if items and shared < 4:
            off_brief = True
            issues.append("大纲与 EditorialBrief 的核心问题/核心判断几乎没有关联，疑似偏离主线")

    # 禁止凑数：明显超出目标字数/重复观点导致章节虚多（由 validate_outline 字数告警补充）
    ok = not issues
    return {
        "ok": ok,
        "issues": issues,
        "warnings": warnings,
        "duplicate_pairs": duplicate_pairs,
        "missing_fields": missing_fields,
        "title_pattern_repeats": title_pattern_repeats,
        "readme_paraphrase": readme_paraphrase,
        "readme_matched": readme_matched,
        "off_brief": off_brief,
        "sections_total": len(items),
        "unique_responsibilities": len(items) - len(
            {p["right"] for p in duplicate_pairs if p["kind"] == "responsibility_duplicate"}
        ),
    }


def _split_sections(content: str) -> list[dict]:
    sections: list[dict] = []
    current: dict[str, Any] = {"title": "", "level": 0, "lines": [], "line_start": 1}
    in_fence = False
    for index, line in enumerate((content or "").split("\n"), start=1):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            current["lines"].append(line)
            continue
        match = None if in_fence else _HEADING_RE.match(stripped)
        if match:
            if current["title"] or any(item.strip() for item in current["lines"]):
                sections.append(current)
            current = {
                "title": match.group(2).strip(),
                "level": len(match.group(1)),
                "lines": [],
                "line_start": index,
            }
        else:
            current["lines"].append(line)
    if current["title"] or any(item.strip() for item in current["lines"]):
        sections.append(current)
    return [
        {
            "title": str(sec["title"]),
            "level": int(sec["level"]),
            "content": "\n".join(sec["lines"]).strip(),
            "line_start": int(sec["line_start"]),
        }
        for sec in sections
    ]


def _sentences_with_sections(content: str) -> tuple[list[dict], list[dict]]:
    sections = _split_sections(content)
    if not sections:
        sections = [{"title": "正文", "level": 0, "content": content or "", "line_start": 1}]
    sentences: list[dict] = []
    for sec_index, section in enumerate(sections):
        in_fence = False
        for line in section["content"].split("\n"):
            stripped = line.strip()
            if stripped.startswith("```") or stripped.startswith("~~~"):
                in_fence = not in_fence
                continue
            if in_fence or not stripped or stripped.startswith(("#", ">", "|", "![")):
                continue
            if stripped.startswith("```"):
                continue
            for part in _SENTENCE_SPLIT_RE.split(stripped):
                sentence = part.strip().lstrip("-*0123456789.、 ").strip()
                if len(_strip_punct(sentence)) < 12 or "http" in sentence:
                    continue
                sentences.append({
                    "section_index": sec_index,
                    "section_title": section["title"] or f"第{sec_index + 1}节",
                    "text": sentence[:240],
                    "normalized": _normalize_sentence(sentence),
                    "grams": _bigrams(sentence),
                })
    return sections, sentences[:400]


def detect_article_repetition(
    content: str, sections: list[dict] | None = None, brief: dict | None = None
) -> dict:
    """全文重复检测：章节主题/语义/同一结论/段落信息增量/标题句式。"""
    parsed_sections, sentences = _sentences_with_sections(content)
    issues: list[str] = []

    # 1) 章节主题重复（标题 + 正文开头）
    section_topic_duplicates: list[dict] = []
    for index, left in enumerate(parsed_sections):
        for right in parsed_sections[index + 1 :]:
            left_grams = _bigrams(f"{left['title']} {left['content'][:180]}")
            right_grams = _bigrams(f"{right['title']} {right['content'][:180]}")
            if (
                _jaccard(_bigrams(left["title"]), _bigrams(right["title"])) >= 0.6
                or _jaccard(left_grams, right_grams) >= 0.62
            ):
                section_topic_duplicates.append({
                    "left": left["title"],
                    "right": right["title"],
                })
                issues.append(
                    f"章节主题重复：「{left['title']}」与「{right['title']}」内容高度相似，建议合并或删减"
                )

    # 2) 同一结论多次出现 / 语义重复
    repeated_conclusions: list[dict] = []
    semantic_duplicates: list[dict] = []
    grouped: set[int] = set()
    for i, left in enumerate(sentences):
        if i in grouped or not left["grams"]:
            continue
        group = [i]
        for j in range(i + 1, len(sentences)):
            if j in grouped:
                continue
            right = sentences[j]
            if not right["grams"]:
                continue
            if (
                _containment(left["grams"], right["grams"]) >= 0.85
                or (left["normalized"] and left["normalized"] == right["normalized"])
            ):
                group.append(j)
        if len(group) >= 2:
            grouped.update(group)
            repeated_conclusions.append({
                "conclusion": left["text"][:120],
                "count": len(group),
                "sections": list(
                    dict.fromkeys(sentences[idx]["section_title"] for idx in group)
                ),
            })
    for i, left in enumerate(sentences):
        if i in grouped or not left["grams"]:
            continue
        for j in range(i + 1, len(sentences)):
            if j in grouped:
                continue
            right = sentences[j]
            if not right["grams"]:
                continue
            jaccard = _jaccard(left["grams"], right["grams"])
            if jaccard >= 0.62 and len(_strip_punct(left["text"])) >= 14:
                semantic_duplicates.append({
                    "left": left["text"][:100],
                    "right": right["text"][:100],
                    "left_section": left["section_title"],
                    "right_section": right["section_title"],
                    "similarity": round(jaccard, 3),
                })
    for item in repeated_conclusions[:8]:
        issues.append(
            f"同一结论重复出现 {item['count']} 次：「{item['conclusion'][:50]}」"
        )
    for item in semantic_duplicates[:8]:
        issues.append(
            f"语义重复（相似度 {item['similarity']}）：「{item['left'][:36]}」与「{item['right'][:36]}」"
        )

    # 3) 段落信息增量
    paragraphs: list[dict] = []
    for section in parsed_sections:
        in_fence = False
        buffer: list[str] = []
        for line in section["content"].split("\n"):
            stripped = line.strip()
            if stripped.startswith("```") or stripped.startswith("~~~"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            if not stripped:
                if buffer:
                    paragraphs.append({
                        "section_title": section["title"],
                        "text": "\n".join(buffer).strip(),
                    })
                    buffer = []
                continue
            if stripped.startswith("#"):
                continue
            buffer.append(stripped)
        if buffer:
            paragraphs.append({
                "section_title": section["title"],
                "text": "\n".join(buffer).strip(),
            })

    low_increment: list[dict] = []
    seen_grams: set[str] = set()
    seen_sentences: set[str] = set()
    for paragraph in paragraphs:
        text = paragraph["text"]
        normalized = _strip_punct(text)
        if len(normalized) < 30 or text.startswith(("## 参考来源", "参考来源")):
            continue
        grams = _bigrams(text)
        ratio = len(grams & seen_grams) / max(1, len(grams))
        sentence_norms = [
            _normalize_sentence(part)
            for part in _SENTENCE_SPLIT_RE.split(text)
            if len(_strip_punct(part)) >= 12
        ]
        all_known = bool(sentence_norms) and all(item in seen_sentences for item in sentence_norms)
        if ratio >= 0.72 or all_known:
            low_increment.append({
                "section": paragraph["section_title"],
                "excerpt": text[:100],
                "overlap_ratio": round(ratio, 3),
            })
        seen_grams |= grams
        seen_sentences.update(item for item in sentence_norms if item)
    for item in low_increment[:8]:
        issues.append(
            f"段落缺少信息增量（与上文重复度 {item['overlap_ratio']}）：「{item['excerpt'][:44]}」"
        )

    # 4) 标题句式重复
    pattern_groups: dict[str, list[str]] = {}
    titles = [sec["title"] for sec in parsed_sections if sec["title"]]
    if sections:
        titles = [str(sec.get("title") or "") for sec in sections if isinstance(sec, dict)]
        titles = [title for title in titles if title]
    for title in titles:
        pattern = _title_pattern(title)
        if pattern:
            pattern_groups.setdefault(pattern, []).append(title)
    title_pattern_repeats = [
        {"pattern": pattern, "titles": grouped}
        for pattern, grouped in pattern_groups.items()
        if len(grouped) >= 2
    ]
    for item in title_pattern_repeats:
        issues.append(f"标题句式重复（{item['pattern']}）：{' / '.join(item['titles'][:4])}")

    return {
        "ok": not issues,
        "issues": issues,
        "section_topic_duplicates": section_topic_duplicates,
        "semantic_duplicates": semantic_duplicates[:10],
        "repeated_conclusions": repeated_conclusions[:10],
        "low_increment_paragraphs": low_increment[:10],
        "title_pattern_repeats": title_pattern_repeats,
        "metrics": {
            "sections": len(parsed_sections),
            "sentences": len(sentences),
            "section_topic_duplicates": len(section_topic_duplicates),
            "semantic_duplicates": len(semantic_duplicates),
            "repeated_conclusions": len(repeated_conclusions),
            "low_increment_paragraphs": len(low_increment),
            "title_pattern_repeats": len(title_pattern_repeats),
        },
    }
