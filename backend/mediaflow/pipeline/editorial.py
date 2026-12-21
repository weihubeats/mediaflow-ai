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

from mediaflow.pipeline.article_types import (
    allowed_section_roles,
    article_type_label,
    brief_extensions_for_type,
    brief_strategy_for_type,
    outline_strategy_for_type,
    role_legacy_map,
    section_roles_catalog,
)
from mediaflow.pipeline.platform_style import is_wechat_platform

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

# 章节研究规划：每章不是「一个标题 + 写作主题」，而是可执行的研究任务。
SECTION_RESEARCH_FIELDS = (
    "research_question",
    "section_role",
    "must_study",
    "allowed_evidence",
    "information_gain_target",
    "depends_on",
)

SECTION_ROLES = ("background", "principle", "implementation", "comparison", "evaluation", "conclusion")
SECTION_ROLE_LABELS = {
    "background": "背景",
    "principle": "原理",
    "implementation": "实现",
    "comparison": "对比",
    "evaluation": "评价",
    "conclusion": "结论",
}
_SECTION_ROLE_ALIASES = {
    "背景": "background", "背景介绍": "background", "background": "background",
    "原理": "principle", "机制": "principle", "原理分析": "principle", "principle": "principle",
    "实现": "implementation", "实现细节": "implementation", "架构": "implementation",
    "implementation": "implementation",
    "对比": "comparison", "比较": "comparison", "方案对比": "comparison",
    "comparison": "comparison",
    "评价": "evaluation", "评估": "evaluation", "判断": "evaluation",
    "适用边界": "evaluation", "evaluation": "evaluation",
    "结论": "conclusion", "总结": "conclusion", "conclusion": "conclusion",
}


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


def validate_editorial_brief(data: Any, *, article_type: str = "") -> dict:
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
    # 文章类型专属策划字段（type_extensions）：保留模型输出，缺失不阻断
    extensions: dict[str, str] = {}
    raw_extensions = data.get("type_extensions") if isinstance(data.get("type_extensions"), dict) else {}
    for key in brief_extensions_for_type(article_type):
        raw_value = raw_extensions.get(key, data.get(key))
        if isinstance(raw_value, (list, tuple)):
            value = "；".join(str(item).strip() for item in raw_value if str(item).strip())
        else:
            value = _as_text(raw_value)
        if value:
            extensions[key] = value[:300]
    brief["type_extensions"] = extensions
    brief["article_type"] = article_type or ""
    # 项目推荐可以用「推荐判断/亮点/受众」替代技术文章的作者独立分析字段；
    # 研究式文章（含 deep_analysis）仍要求完整 EditorialBrief 字段。
    strategy = brief_strategy_for_type(article_type)
    if strategy.get("mode") == "reader_value":
        required_fields = ("core_question", "target_reader", "central_thesis", "article_angle")
    else:
        required_fields = REQUIRED_BRIEF_FIELDS
    missing = [field for field in required_fields if not brief.get(field)]
    if missing:
        raise ValueError(f"文章策划报告缺少必填字段: {', '.join(missing)}")
    return brief


def brief_quality_checks(
    brief: dict,
    facts: list[dict] | None = None,
    material_text: str = "",
    *,
    article_type: str = "",
) -> dict:
    """EditorialBrief 质量检查：是否 README 复述、观点是否有推理、证据是否可追溯。"""
    facts = facts or []
    warnings: list[str] = []
    extensions = brief.get("type_extensions") if isinstance(brief.get("type_extensions"), dict) else {}
    extension_keys = brief_extensions_for_type(article_type)
    # 依赖素材是否存在的扩展项（如上手步骤）允许为空，不因素材缺失而报「建议字段未填写」
    optional_extensions = {"onboarding"}
    extension_missing = [
        key
        for key in extension_keys
        if key not in optional_extensions and not str(extensions.get(key) or "").strip()
    ]
    if extension_missing:
        warnings.append(
            "文章类型建议补充的策划字段未填写：" + "、".join(extension_missing)
        )
    strategy = brief_strategy_for_type(article_type)
    reader_value_mode = strategy.get("mode") == "reader_value"
    thesis = str(brief.get("central_thesis") or "")
    insight = str(brief.get("author_insight") or "")
    core_question = str(brief.get("core_question") or "")

    if reader_value_mode:
        recommendation_markers = (
            "值得", "适合", "解决", "痛点", "省", "推荐", "先等", "边界", "代价", "取舍",
            "判断", "提效", "不必", "告别", "不想", "麻烦", "门槛", "场景",
        )
        readme_like = len(thesis) < 12 or (
            any(pattern in thesis for pattern in README_PATTERNS)
            and not any(marker in thesis for marker in recommendation_markers)
        )
        if readme_like:
            warnings.append(
                "推荐判断像项目简介（缺少读者价值/适用边界），应写清「谁值得试、为什么、什么情况先等等」"
            )
    else:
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
    if reader_value_mode:
        if not insight.strip():
            # 项目推荐允许用 highlight_points/verdict 代替作者独立分析，不强制写 insight
            insight_ok = True
        else:
            reasoning_markers = (
                *INSIGHT_REASONING_MARKERS,
                "值得", "适合", "解决", "痛点", "亮点", "门槛", "成本", "场景", "限制", "省",
            )
            insight_ok = (
                len(insight) >= 10
                and not (insight.startswith(("我认为", "我觉得")) and len(insight_body) < 8)
                and not (
                    not any(marker in insight for marker in reasoning_markers)
                    and len(insight) < 24
                )
            )
            if not insight_ok:
                warnings.append("author_insight 需要说明「为什么值得试/为什么先等等」的依据")
    else:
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
        warnings.append(
            "excluded_topics 为空：未排除源码细节/评测方法等无读者价值内容，容易写成功能清单或技术报告"
            if reader_value_mode
            else "excluded_topics 为空：未排除任何素材，容易写成功能清单堆砌"
        )

    if not str(brief.get("competing_view") or "").strip():
        warnings.append(
            "competing_view 为空：缺少替代做法或使用门槛对比，读者难判断是否值得换"
            if reader_value_mode
            else "competing_view 为空：缺少反方观点/不同角度，观点容易一边倒"
        )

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
        "article_type": article_type or "",
        "type_extensions": extensions,
        "extension_missing": extension_missing,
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


_QUESTION_WORDS_RE = re.compile(
    r"为什么|为何|如何|怎样|怎么|什么|哪些|哪个|哪里|是否|能否|吗|呢|的|了"
)


def _question_kernel(text: str) -> str:
    cleaned = _strip_punct(str(text or "").lower())
    return _QUESTION_WORDS_RE.sub("", cleaned)


def _question_grams(text: str) -> set[str]:
    kernel = _question_kernel(text)
    grams = {kernel[i : i + 2] for i in range(max(0, len(kernel) - 1))}
    for token in re.findall(r"[a-z0-9_]{2,}", (text or "").lower()):
        grams.add(token)
    return grams or _bigrams(text)


def question_similarity(left: str, right: str) -> float:
    """核心研究问题相似度：去掉疑问词后比较内容二元组，识别换说法的同题章节。"""
    left_text = str(left or "").strip()
    right_text = str(right or "").strip()
    if not left_text or not right_text:
        return 0.0
    if _strip_punct(left_text) == _strip_punct(right_text):
        return 1.0
    left_grams = _question_grams(left_text)
    right_grams = _question_grams(right_text)
    if not left_grams or not right_grams:
        return 0.0
    jaccard = _jaccard(left_grams, right_grams)
    containment = _containment(left_grams, right_grams)
    # 只有「几乎完全包含 + 主体重合」才按包含度算高相似；避免仅共享主题词的
    # 不同问题（如「延迟表现如何」与「延迟可信吗」）被误合并。
    if containment >= 0.9 and jaccard >= 0.6:
        return containment
    return jaccard


def _text_similarity(left: str, right: str) -> float:
    """信息增量目标/结论的文本相似度（包含关系也判重，防换一种说法）。"""
    if not left or not right:
        return 0.0
    if _normalize_sentence(left) == _normalize_sentence(right):
        return 1.0
    return max(
        _jaccard(_bigrams(left), _bigrams(right)),
        _containment(_bigrams(left), _bigrams(right)),
    )


def section_topic_similarity(
    left: dict,
    right: dict,
    *,
    article_type: str = "",
) -> float:
    """章节主题相似度：研究式大纲比较研究问题；项目推荐比较核心信息/标题卖点。"""
    left_question = str(
        left.get("research_question") or left.get("main_question") or ""
    )
    right_question = str(
        right.get("research_question") or right.get("main_question") or ""
    )
    question_sim = question_similarity(left_question, right_question)
    if outline_strategy_for_type(article_type).get("mode") != "reader_value":
        return question_sim
    values = [question_sim]
    left_core = str(left.get("core_message") or "")
    right_core = str(right.get("core_message") or "")
    if len(left_core) >= 6 and len(right_core) >= 6:
        values.append(_text_similarity(left_core, right_core))
    title_sim = _jaccard(
        _bigrams(str(left.get("title") or "")), _bigrams(str(right.get("title") or ""))
    )
    values.append(title_sim)
    return max(values)


def _section_role(section: dict, index: int, total: int, article_type: str = "") -> tuple[str, bool]:
    raw = str(
        section.get("section_role")
        or section.get("role")
        or section.get("information_role")
        or ""
    ).strip()
    if raw:
        legacy_map = role_legacy_map(article_type) if article_type else {}
        if raw in legacy_map:
            return legacy_map[raw], False
        if raw.lower() in legacy_map:
            return legacy_map[raw.lower()], False
        role = _SECTION_ROLE_ALIASES.get(raw) or _SECTION_ROLE_ALIASES.get(raw.lower())
        if role:
            return role, False
    text = " ".join(
        str(section.get(key) or "")
        for key in ("title", "section_purpose", "purpose", "main_question", "new_information")
    )
    if index == 0:
        return "background", True
    if index == total - 1:
        return "conclusion", True
    if any(marker in text for marker in ("对比", "比较", "区别", "差异", " versus ", " vs ")):
        return "comparison", True
    if any(marker in text for marker in ("评价", "评估", "判断", "适用", "边界", "取舍", "风险", "局限")):
        return "evaluation", True
    if any(marker in text for marker in ("实现", "架构", "模块", "源码", "代码", "机制")):
        return "implementation", True
    if any(marker in text for marker in ("原理", "为什么", "为何", "如何工作", "设计")):
        return "principle", True
    if any(marker in text for marker in ("背景", "现状", "痛点", "问题")):
        return "background", True
    return "principle", True


def _parse_section_ordinal(token: str) -> int | None:
    token = str(token or "").strip()
    if token.isdigit():
        return int(token)
    mapping = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    if token in mapping:
        return mapping[token]
    if token.startswith("十") and len(token) == 2 and token[1] in mapping:
        return 10 + mapping[token[1]]
    return None


def _normalize_depends_on(
    section: dict,
    index: int,
    section_ids: list[str],
    *,
    allow_default_previous: bool = True,
) -> tuple[list[str], bool, list[str]]:
    raw = section.get("depends_on") or section.get("dependency_sections") or []
    if isinstance(raw, str):
        parts = re.split(r"[\s,，;；、]+", raw)
    elif isinstance(raw, (list, tuple)):
        parts = [str(item) for item in raw]
    else:
        parts = []
    known = set(section_ids)
    raw_parts = [part.strip() for part in parts if part.strip()]
    deps = [part for part in raw_parts if part in known]
    invalid = [part for part in raw_parts if part not in known]
    declared = bool(raw_parts)
    if not deps:
        text = str(section.get("previous_section_dependency") or "")
        for found in re.findall(r"section-\d+", text):
            if found in known:
                deps.append(found)
        for token in re.findall(r"第\s*([一二三四五六七八九十\d]+)\s*章", text):
            ordinal = _parse_section_ordinal(token)
            if ordinal and 1 <= ordinal <= len(section_ids):
                candidate = section_ids[ordinal - 1]
                if candidate not in deps:
                    deps.append(candidate)
        if not deps:
            previous_match = re.search(r"前\s*([一二三四五六七八九十\d]+)\s*章", text)
            if previous_match:
                ordinal = _parse_section_ordinal(previous_match.group(1)) or 0
                for candidate in section_ids[max(0, index - ordinal) : index]:
                    if candidate not in deps:
                        deps.append(candidate)
        if (
            allow_default_previous
            and not deps
            and index > 0
            and section_ids[index - 1] != section_ids[index]
        ):
            deps = [section_ids[index - 1]]
    self_id = section_ids[index] if index < len(section_ids) else ""
    deps = [dep for dep in deps if dep != self_id and dep in known]
    return list(dict.fromkeys(deps)), declared, list(dict.fromkeys(invalid))


def _material_evidence_match(evidence: str, facts: list[dict], material_text: str) -> tuple[list[str], bool]:
    """把章节声明的证据映射到事实 ID / 素材原文；返回 (fact_ids, matched_material)。"""
    text = str(evidence or "").strip()
    if not text:
        return [], False
    matched: list[str] = []
    lower = text.lower()
    for fact in facts:
        fid = str(fact.get("fact_id") or "").strip()
        if fid and fid in text:
            matched.append(fid)
            continue
        blob = " ".join(
            str(fact.get(key) or "")
            for key in ("fact_text", "fact", "source_excerpt", "source_title", "source_ref", "source_location")
        )
        if blob and (
            lower in blob.lower()
            or _containment(_bigrams(text), _bigrams(blob)) >= 0.55
        ):
            if fid:
                matched.append(fid)
    matched_material = bool(
        material_text
        and (
            lower in material_text.lower()
            or _containment(_bigrams(text), _bigrams(material_text)) >= 0.55
        )
    )
    return list(dict.fromkeys(matched)), matched_material


def _normalize_outline_section(
    section: dict,
    index: int = 0,
    total: int = 1,
    section_ids: list[str] | None = None,
    *,
    article_type: str = "",
) -> dict:
    section = section if isinstance(section, dict) else {}
    strategy = outline_strategy_for_type(article_type)
    reader_value_mode = strategy.get("mode") == "reader_value"
    purpose = str(section.get("section_purpose") or section.get("purpose") or "").strip()
    main_question = str(section.get("research_question") or section.get("main_question") or "").strip()
    if not main_question:
        main_question = str(section.get("main_question") or "").strip()
    # reader_question 是读者视角字段，与 research_question 正交：项目推荐只填前者，
    # 不把它塞进研究问题字段（否则 reader_value 模式会被误判为填了研究契约）。
    reader_question = str(
        section.get("reader_question") or section.get("core_question") or ""
    ).strip()
    reader_payoff = str(section.get("reader_payoff") or "").strip()
    role, role_inferred = _section_role(section, index, max(1, total), article_type)
    raw_role = str(
        section.get("section_role")
        or section.get("role")
        or section.get("information_role")
        or ""
    ).strip()
    catalog = section_roles_catalog(article_type) if article_type else {}
    type_role = ""
    if raw_role and raw_role not in SECTION_ROLES:
        if raw_role in catalog:
            type_role = raw_role
        elif raw_role.lower() in catalog and raw_role.lower() not in SECTION_ROLES:
            type_role = raw_role.lower()
    elif raw_role in catalog and raw_role not in SECTION_ROLES:
        type_role = raw_role
    required_evidence = _as_str_list(
        section.get("required_evidence") or section.get("evidence_required"), limit=6
    )
    must_study = _as_str_list(
        section.get("must_study") or section.get("required_material") or [], limit=6
    ) or list(required_evidence)
    allowed_evidence = _as_str_list(
        section.get("allowed_evidence")
        or section.get("allowed_facts")
        or section.get("required_evidence"),
        limit=8,
    )
    new_information = str(section.get("new_information") or "").strip()
    information_gain_target = str(
        section.get("information_gain_target")
        or section.get("increment_target")
        or new_information
    ).strip()
    key_claims = _as_str_list(section.get("key_claims"), limit=6)
    key_points = _as_str_list(section.get("key_points"), limit=8)
    core_message = str(
        section.get("core_message")
        or section.get("key_message")
        or section.get("main_message")
        or section.get("core_point")
        or section.get("main_point")
        or ""
    ).strip()
    key_message = str(section.get("key_message") or section.get("core_message") or "").strip()
    if not core_message:
        core_message = (
            (key_claims[0] if key_claims else "")
            or new_information
            or information_gain_target
            or ""
        )
    necessary_facts = _as_str_list(
        section.get("necessary_facts")
        or section.get("required_facts")
        or section.get("must_use_facts")
        or [],
        limit=6,
    )
    fact_ids = [
        str(fid).strip()
        for fid in (section.get("fact_ids") or section.get("required_fact_ids") or [])
        if str(fid).strip()
    ]
    for item in necessary_facts:
        for found in re.findall(r"fact-\d+", item):
            if found not in fact_ids:
                fact_ids.append(found)
    if not necessary_facts and fact_ids:
        necessary_facts = list(fact_ids)
    recommended_expression = str(
        section.get("recommended_expression")
        or section.get("recommended_style")
        or section.get("expression_style")
        or section.get("expression")
        or ""
    ).strip()
    if reader_value_mode:
        if not required_evidence and necessary_facts:
            required_evidence = list(necessary_facts[:4])
        if not must_study and necessary_facts:
            must_study = list(necessary_facts[:4])
        if not allowed_evidence:
            allowed_evidence = list(necessary_facts[:6] or fact_ids)
    ids = section_ids or []
    depends_on, depends_declared, invalid_depends_on = _normalize_depends_on(
        section, index, ids, allow_default_previous=not reader_value_mode
    )
    return {
        "section_id": str(section.get("section_id") or (ids[index] if index < len(ids) else "") or ""),
        "title": str(section.get("title") or "").strip(),
        "section_purpose": purpose,
        "main_question": main_question,
        "research_question": main_question,
        "section_role": role,
        "section_role_label": SECTION_ROLE_LABELS.get(role, role),
        "section_role_type": type_role,
        "section_role_type_label": catalog.get(type_role, "") if type_role else "",
        "section_role_inferred": role_inferred,
        # 项目推荐读者字段（与旧字段同源，缺字段时按旧字段/推断兜底）
        "reader_question": reader_question,
        "key_message": key_message or core_message,
        "reader_payoff": reader_payoff,
        "key_claims": key_claims,
        "core_message": core_message,
        "necessary_facts": necessary_facts,
        "recommended_expression": recommended_expression,
        "required_evidence": required_evidence,
        "must_study": must_study,
        "allowed_evidence": allowed_evidence,
        "new_information": new_information,
        "information_gain_target": information_gain_target,
        "previous_section_dependency": str(section.get("previous_section_dependency") or "").strip(),
        "depends_on": depends_on,
        "invalid_depends_on": invalid_depends_on,
        "depends_on_declared": depends_declared,
        "avoid_repeating": _as_str_list(section.get("avoid_repeating"), limit=6),
        "author_analysis": str(section.get("author_analysis") or "").strip(),
        "key_points": key_points,
        "fact_ids": fact_ids,
        "source_references": _as_str_list(section.get("source_references"), limit=8),
        "estimated_length": int(section.get("estimated_length") or 0),
        "merged_section_ids": list(section.get("merged_section_ids") or []),
        "merged_titles": list(section.get("merged_titles") or []),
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


def _outline_section_ids(sections: list[dict]) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(sections or []):
        raw = raw if isinstance(raw, dict) else {}
        sid = str(raw.get("section_id") or raw.get("id") or f"section-{index + 1}")
        if sid in seen:
            sid = f"{sid}-{index + 1}"
        seen.add(sid)
        ids.append(sid)
    return ids


def merge_similar_outline_sections(
    sections: list[dict],
    *,
    threshold: float = 0.75,
    article_type: str = "",
) -> dict:
    """生成前合并核心研究问题高度相似的章节，避免同一观点在多章反复扩写。"""
    raw_sections = [s for s in (sections or []) if isinstance(s, dict)]
    ids = _outline_section_ids(raw_sections)
    items = [
        _normalize_outline_section(
            sec, index, len(raw_sections), ids, article_type=article_type
        )
        for index, sec in enumerate(raw_sections)
    ]
    merges: list[dict] = []

    def _union(left: list[str], right: list[str], limit: int = 12) -> list[str]:
        return list(dict.fromkeys([*left, *right]))[:limit]

    def _join_text(left: str, right: str) -> str:
        parts = [part.strip() for part in (left, right) if str(part or "").strip()]
        return "；".join(dict.fromkeys(parts))[:600]

    def _merge_two(left: dict, right: dict, similarity: float) -> dict:
        merged = dict(left)
        merged["section_purpose"] = _join_text(left["section_purpose"], right["section_purpose"])
        merged["key_claims"] = _union(left["key_claims"], right["key_claims"], limit=10)
        merged["core_message"] = _join_text(
            left.get("core_message") or "", right.get("core_message") or ""
        )
        merged["necessary_facts"] = _union(
            left.get("necessary_facts") or [], right.get("necessary_facts") or []
        )
        merged["recommended_expression"] = _join_text(
            left.get("recommended_expression") or "",
            right.get("recommended_expression") or "",
        )
        merged["required_evidence"] = _union(left["required_evidence"], right["required_evidence"])
        merged["must_study"] = _union(left["must_study"], right["must_study"])
        merged["allowed_evidence"] = _union(left["allowed_evidence"], right["allowed_evidence"])
        merged["new_information"] = _join_text(left["new_information"], right["new_information"])
        merged["information_gain_target"] = _join_text(
            left["information_gain_target"], right["information_gain_target"]
        )
        merged["avoid_repeating"] = _union(left["avoid_repeating"], right["avoid_repeating"])
        merged["author_analysis"] = _join_text(left["author_analysis"], right["author_analysis"])
        merged["key_points"] = _union(left["key_points"], right["key_points"], limit=10)
        merged["fact_ids"] = _union(left["fact_ids"], right["fact_ids"])
        merged["source_references"] = _union(left["source_references"], right["source_references"])
        merged["depends_on"] = [
            dep for dep in _union(left["depends_on"], right["depends_on"])
            if dep not in {left["section_id"], right["section_id"]}
        ]
        merged["estimated_length"] = int(left["estimated_length"] or 0) + int(
            right["estimated_length"] or 0
        )
        merged["merged_section_ids"] = _union(
            left.get("merged_section_ids") or [left["section_id"]],
            right.get("merged_section_ids") or [right["section_id"]],
        )
        merged["merged_titles"] = _union(
            left.get("merged_titles") or [left["title"]],
            right.get("merged_titles") or [right["title"]],
        )
        merged["main_question"] = left["research_question"]
        merged["research_question"] = left["research_question"]
        merged["merged_similarity"] = round(similarity, 3)
        return merged

    def _topic_similarity(left: dict, right: dict) -> float:
        return section_topic_similarity(left, right, article_type=article_type)

    while True:
        found = False
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                similarity = _topic_similarity(items[i], items[j])
                if similarity < threshold:
                    continue
                left, right = items[i], items[j]
                merges.append({
                    "kept_section_id": left["section_id"],
                    "merged_section_id": right["section_id"],
                    "kept_title": left["title"],
                    "merged_title": right["title"],
                    "similarity": round(similarity, 3),
                    "reason": "核心研究问题高度相似，已在写作前合并，避免重复扩写",
                })
                items[i] = _merge_two(left, right, similarity)
                del items[j]
                found = True
                break
            if found:
                break
        if not found:
            break
    return {"sections": items, "merges": merges, "merge_count": len(merges)}


def build_section_research_plan(
    sections: list[dict],
    *,
    brief: dict | None = None,
    facts: list[dict] | None = None,
    material_text: str = "",
    article_type: str = "",
) -> dict:
    """章节研究规划：独立研究问题、信息依赖、证据范围、信息增量目标与防重复清单。"""
    raw_sections = [s for s in (sections or []) if isinstance(s, dict)]
    ids = _outline_section_ids(raw_sections)
    strategy = outline_strategy_for_type(article_type)
    reader_value_mode = strategy.get("mode") == "reader_value"
    facts = [f for f in (facts or []) if isinstance(f, dict)]
    fact_by_id = {
        str(f.get("fact_id") or ""): f for f in facts if str(f.get("fact_id") or "")
    }
    items = [
        _normalize_outline_section(
            sec, index, len(raw_sections), ids, article_type=article_type
        )
        for index, sec in enumerate(raw_sections)
    ]

    issues: list[str] = []
    warnings: list[str] = []
    similar_question_pairs: list[dict] = []
    information_gain_issues: list[dict] = []
    evidence_gaps: list[dict] = []
    dependency_edges: list[dict] = []
    dependency_issues: list[dict] = []
    plan_sections: list[dict] = []

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            similarity = section_topic_similarity(
                items[i], items[j], article_type=article_type
            )
            if similarity >= 0.75:
                pair = {
                    "left": items[i]["section_id"],
                    "right": items[j]["section_id"],
                    "left_title": items[i]["title"],
                    "right_title": items[j]["title"],
                    "similarity": round(similarity, 3),
                }
                similar_question_pairs.append(pair)
                if reader_value_mode:
                    issues.append(
                        f"章节「{items[i]['title']}」与「{items[j]['title']}」重复讲同一个卖点/主题"
                        f"（相似度 {similarity:.2f}），应合并为一章，不要重复解释同一卖点"
                    )
                else:
                    issues.append(
                        f"章节「{items[i]['title']}」与「{items[j]['title']}」核心研究问题高度相似"
                        f"（相似度 {similarity:.2f}），应在生成前合并而非分别扩写"
                    )

    prior_conclusions: list[str] = []
    prior_gain_targets: list[tuple[str, str]] = []
    prior_claims: list[tuple[str, str, str]] = []
    prior_supported = False
    known_ids = set(ids)

    for index, item in enumerate(items):
        section_id = item["section_id"]
        title = item["title"]
        role = item["section_role"]

        # 1) 独立研究问题（项目推荐允许省略研究字段，改用章节目的/核心信息/必要事实）
        if reader_value_mode:
            if not item["section_purpose"]:
                warnings.append(f"章节「{title}」缺少 section_purpose（本章目的）")
            if not item["core_message"]:
                warnings.append(f"章节「{title}」缺少 core_message（本章核心信息）")
            if not item["recommended_expression"]:
                warnings.append(f"章节「{title}」缺少 recommended_expression（推荐表达方式）")
            if not item["necessary_facts"] and not item["fact_ids"]:
                warnings.append(
                    f"章节「{title}」没有列出必要事实（necessary_facts/fact_ids），建议 1-2 条即可"
                )
        else:
            if not item["research_question"]:
                issues.append(f"章节「{title}」没有定义独立研究问题（main_question/research_question）")
            if not item["must_study"] and not item["required_evidence"]:
                issues.append(f"章节「{title}」没有声明必须研究的素材（must_study）")
            if not item["allowed_evidence"] and not item["fact_ids"]:
                issues.append(f"章节「{title}」没有声明允许使用的事实与证据（allowed_evidence/fact_ids）")
            if not item["information_gain_target"]:
                issues.append(f"章节「{title}」没有定义信息增量目标（information_gain_target/new_information）")
        if item["section_role_inferred"]:
            warnings.append(
                f"章节「{title}」未显式声明 section_role，已按内容推断为「{SECTION_ROLE_LABELS.get(role, role)}」"
            )

        # 2) 证据与素材范围（项目推荐以 necessary_facts/fact_ids 为准，允许 1-2 条事实）
        declared_evidence = list(
            dict.fromkeys(
                [
                    *item["required_evidence"],
                    *item["must_study"],
                    *item["allowed_evidence"],
                    *item["necessary_facts"],
                    *item["fact_ids"],
                ]
            )
        )
        matched_fact_ids: list[str] = []
        missing_fact_ids: list[str] = []
        for fid in item["fact_ids"]:
            if not fact_by_id or fid in fact_by_id:
                matched_fact_ids.append(fid)
            else:
                missing_fact_ids.append(fid)
        matched_material = False
        unmatched_evidence: list[str] = []
        for evidence in declared_evidence:
            found_ids, material_ok = _material_evidence_match(evidence, facts, material_text)
            matched_fact_ids.extend(found_ids)
            matched_material = matched_material or material_ok
            if not found_ids and not material_ok:
                unmatched_evidence.append(evidence)
        matched_fact_ids = list(dict.fromkeys(matched_fact_ids))
        evidence_found = bool(matched_fact_ids or matched_material)
        required_evidence_declared = bool(
            item["required_evidence"] or item["must_study"] or item["allowed_evidence"] or item["fact_ids"]
        )
        if reader_value_mode:
            if not required_evidence_declared:
                evidence_status = "supported"
            elif evidence_found and not unmatched_evidence and not missing_fact_ids:
                evidence_status = "supported"
            elif not evidence_found:
                evidence_status = "insufficient"
            else:
                evidence_status = "partial"
        elif not required_evidence_declared:
            evidence_status = "insufficient"
        elif evidence_found and not unmatched_evidence and not missing_fact_ids:
            evidence_status = "supported"
        elif evidence_found or missing_fact_ids:
            evidence_status = "partial"
        else:
            evidence_status = "insufficient"
        # 结论章可以综合前文已核验证据，但不能引入新事实
        depends_on = item["depends_on"]
        if evidence_status == "insufficient" and role == "conclusion" and depends_on and prior_supported:
            evidence_status = "supported" if not unmatched_evidence and not missing_fact_ids else "partial"
        if evidence_status in ("partial", "insufficient"):
            gap = {
                "section_id": section_id,
                "title": title,
                "status": evidence_status,
                "unmatched_evidence": unmatched_evidence[:6],
                "missing_fact_ids": missing_fact_ids[:6],
                "message": (
                    "素材不足以支撑本章完整论证：缩小章节范围，只写有证据的部分，"
                    "并明确标注「当前素材不足以确认」，禁止猜测填充"
                    if evidence_status == "insufficient"
                    else "部分素材或事实缺失：严格限定在已提供证据内，对缺口写明「当前素材不足以确认」"
                ),
            }
            evidence_gaps.append(gap)
            warnings.append(f"章节「{title}」{gap['message']}")
        if evidence_status == "insufficient":
            scope_instruction = (
                "素材不足：缩小本章范围到可核验部分；对无法确认的内容明确写"
                "「当前素材不足以确认」，禁止猜测、编造数据或凭空补全。"
            )
            suggested_length = min(int(item["estimated_length"] or 400), 320)
        elif evidence_status == "partial":
            scope_instruction = (
                "部分素材缺失：只使用已提供证据；对缺口明确写「当前素材不足以确认」，不得猜测填充。"
            )
            suggested_length = min(int(item["estimated_length"] or 500), 480)
        else:
            scope_instruction = ""
            suggested_length = int(item["estimated_length"] or 500)

        # 3) 信息增量目标不能只是换一种说法
        increment_issues_here: list[dict] = []
        gain_target = (
            item["information_gain_target"]
            or item["new_information"]
            or (item["core_message"] if reader_value_mode else "")
        )
        for prev_id, prev_target in prior_gain_targets:
            similarity = _text_similarity(gain_target, prev_target)
            if similarity >= 0.78:
                increment_issues_here.append({
                    "section_id": section_id,
                    "title": title,
                    "previous_section_id": prev_id,
                    "similarity": round(similarity, 3),
                    "reason": "信息增量目标与前文章节高度相似，只是换一种说法，不算新增信息",
                })
        if item["key_claims"] and prior_claims:
            covered: list[bool] = []
            for claim in item["key_claims"]:
                covered.append(any(
                    _text_similarity(claim, prev_claim) >= 0.78
                    for _, _, prev_claim in prior_claims
                ))
            if covered and all(covered):
                increment_issues_here.append({
                    "section_id": section_id,
                    "title": title,
                    "previous_section_id": prior_claims[0][0],
                    "similarity": 1.0,
                    "reason": "本章全部核心结论都已被前文章节表达，没有新增观点",
                })
        for issue in increment_issues_here:
            if not any(
                existing["section_id"] == issue["section_id"]
                and existing["reason"] == issue["reason"]
                for existing in information_gain_issues
            ):
                information_gain_issues.append(issue)
                issues.append(
                    f"章节「{title}」{issue['reason']}（对照章节：{issue['previous_section_id']}）"
                )

        # 4) 信息依赖关系
        for invalid_dep in item.get("invalid_depends_on") or []:
            dependency_issues.append({
                "section_id": section_id,
                "dependency": invalid_dep,
                "reason": "依赖章节不存在",
            })
        for dep in depends_on:
            if dep not in known_ids:
                dependency_issues.append({
                    "section_id": section_id, "dependency": dep, "reason": "依赖章节不存在",
                })
            elif ids.index(dep) >= index:
                dependency_issues.append({
                    "section_id": section_id,
                    "dependency": dep,
                    "reason": "依赖了当前或后续章节，信息依赖必须指向前文",
                })
            else:
                dependency_edges.append({
                    "from": dep,
                    "to": section_id,
                    "reason": item["previous_section_dependency"] or "前文结论依赖",
                })
        for dep_issue in dependency_issues:
            if dep_issue["section_id"] == section_id:
                issues.append(
                    f"章节「{title}」依赖关系无效：{dep_issue['dependency']}（{dep_issue['reason']}）"
                )

        # 5) 前文核心观点 / 禁止重复清单
        previous_core_conclusions = list(dict.fromkeys(prior_conclusions))[:12]
        forbidden_repeats = list(dict.fromkeys([
            *item["avoid_repeating"],
            *previous_core_conclusions,
        ]))[:16]
        plan_sections.append({
            **item,
            "research_question": item["research_question"],
            "main_question": item["research_question"],
            "section_role": role,
            "section_role_label": SECTION_ROLE_LABELS.get(role, role),
            "must_study": item["must_study"],
            "allowed_evidence": item["allowed_evidence"],
            "allowed_fact_ids": matched_fact_ids,
            "matched_material": matched_material,
            "missing_fact_ids": missing_fact_ids,
            "unmatched_evidence": unmatched_evidence[:6],
            "evidence_status": evidence_status,
            "evidence_gaps": unmatched_evidence[:6] + missing_fact_ids[:6],
            "scope_instruction": scope_instruction,
            "suggested_length": suggested_length,
            "information_gain_target": gain_target,
            "core_message": item["core_message"],
            "necessary_facts": item["necessary_facts"],
            "recommended_expression": item["recommended_expression"],
            "increment_ok": not increment_issues_here,
            "depends_on": depends_on,
            "depends_on_declared": item["depends_on_declared"],
            "previous_core_conclusions": previous_core_conclusions,
            "forbidden_repeats": forbidden_repeats,
            "author_analysis": item["author_analysis"],
        })

        prior_conclusions.extend(item["key_claims"])
        if gain_target:
            prior_gain_targets.append((section_id, gain_target))
        for claim in item["key_claims"]:
            prior_claims.append((section_id, title, claim))
        if evidence_status in ("supported", "partial"):
            prior_supported = True

    role_counts: dict[str, int] = {}
    type_role_counts: dict[str, int] = {}
    for item in plan_sections:
        role_counts[item["section_role"]] = role_counts.get(item["section_role"], 0) + 1
        type_key = item.get("section_role_type") or item["section_role"]
        type_role_counts[type_key] = type_role_counts.get(type_key, 0) + 1
    if len(plan_sections) >= 3 and len(role_counts) == 1:
        warnings.append("所有章节承担相同的 section_role，需明确区分背景/原理/实现/对比/评价/结论")

    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "sections": plan_sections,
        "article_type": article_type or "",
        "article_type_label": article_type_label(article_type) if article_type else "",
        "dependencies": {
            "nodes": [
                {
                    "section_id": item["section_id"],
                    "title": item["title"],
                    "section_role": item["section_role"],
                    "section_role_label": item["section_role_label"],
                    "section_role_type": item.get("section_role_type", ""),
                    "section_role_type_label": item.get("section_role_type_label", ""),
                }
                for item in plan_sections
            ],
            "edges": dependency_edges,
        },
        "dependency_issues": dependency_issues,
        "similar_question_pairs": similar_question_pairs,
        "information_gain_issues": information_gain_issues,
        "evidence_gaps": evidence_gaps,
        "role_counts": role_counts,
        "type_role_counts": type_role_counts,
    }


def analyze_outline_quality(
    sections: list[dict],
    brief: dict | None = None,
    facts: list[dict] | None = None,
    material_text: str = "",
    *,
    article_type: str = "",
    platform: str = "",
) -> dict:
    """大纲质量分析：职责重复、研究问题独立性、信息增量、标题句式、README 翻译、是否偏离核心问题。

    传入 platform="wechat" 时追加公众号阅读结构约束：第一章不得以测量口径/素材边界开篇；
    重要技术限制必须保留但只在一处讲透，不得多个章节反复论述同一限制。
    """
    raw_sections = [sec for sec in (sections or []) if isinstance(sec, dict)]
    ids = _outline_section_ids(raw_sections)
    strategy = outline_strategy_for_type(article_type)
    reader_value_mode = strategy.get("mode") == "reader_value"
    items = [
        _normalize_outline_section(
            sec, index, len(raw_sections), ids, article_type=article_type
        )
        for index, sec in enumerate(raw_sections)
    ]
    research_plan = build_section_research_plan(
        raw_sections,
        brief=brief,
        facts=facts,
        material_text=material_text,
        article_type=article_type,
    )
    issues: list[str] = []
    warnings: list[str] = []

    def add_issue(text: str) -> None:
        if text and text not in issues:
            issues.append(text)

    for warning in research_plan.get("warnings") or []:
        if warning not in warnings:
            warnings.append(warning)
    for issue in research_plan.get("issues") or []:
        # 研究问题/卖点相似由下面 pair 逻辑统一输出，避免重复条目
        if "核心研究问题高度相似" in issue or "重复讲同一个卖点/主题" in issue:
            continue
        add_issue(issue)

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
        add_issue(
            f"章节「{left['title']}」与「{right['title']}」{detail}，建议合并或调整职责"
        )

    similar_question_pairs: list[dict] = []
    for index, left in enumerate(items):
        for right in items[index + 1 :]:
            title_sim = _jaccard(_bigrams(left["title"]), _bigrams(right["title"]))
            question_sim = section_topic_similarity(
                left, right, article_type=article_type
            )
            purpose_sim = _jaccard(
                _bigrams(left["section_purpose"]), _bigrams(right["section_purpose"])
            )
            core_sim = (
                _text_similarity(left["core_message"], right["core_message"])
                if reader_value_mode and left["core_message"] and right["core_message"]
                else 0.0
            )
            claims_left = set(left["key_claims"])
            claims_right = set(right["key_claims"])
            claims_overlap = len(claims_left & claims_right)
            has_question_pair = bool(
                left["research_question"] and right["research_question"]
            ) or (reader_value_mode and left["core_message"] and right["core_message"])
            if has_question_pair and question_sim >= 0.75:
                similar_question_pairs.append({
                    "left": left["section_id"],
                    "right": right["section_id"],
                    "left_title": left["title"],
                    "right_title": right["title"],
                    "similarity": round(question_sim, 3),
                })
            if (
                title_sim >= 0.55
                or (has_question_pair and question_sim >= 0.75)
                or (left["section_purpose"] and right["section_purpose"] and purpose_sim >= 0.7)
                or (claims_overlap >= 2 and _jaccard(claims_left, claims_right) >= 0.5)
                or (reader_value_mode and core_sim >= 0.72)
            ):
                detail = (
                    "职责/主题重复"
                    if (
                        title_sim >= 0.55
                        or purpose_sim >= 0.7
                        or claims_overlap >= 2
                        or (reader_value_mode and core_sim >= 0.72)
                    )
                    else "核心研究问题高度相似，应在生成前合并"
                )
                add_pair("responsibility_duplicate", left, right, detail)
            # 信息增量：后一章的 claims 全部被前一章覆盖（项目推荐也检查重复卖点）
            if claims_right and claims_right <= claims_left:
                add_pair("no_information_gain", left, right, "后一章没有新增信息（论点已被前一章覆盖）")
            elif reader_value_mode and core_sim >= 0.9:
                add_pair("no_information_gain", left, right, "后一章核心信息与前一章重复，没有新增卖点")

    missing_fields: list[dict] = []
    for item in items:
        missing = []
        if reader_value_mode:
            # 项目推荐只要求读者价值字段；研究问题/证据链字段均为可选
            if not item["section_purpose"]:
                missing.append("section_purpose")
            if not item["core_message"]:
                missing.append("core_message")
            if not item["recommended_expression"]:
                missing.append("recommended_expression")
            if not item["necessary_facts"] and not item["fact_ids"]:
                missing.append("necessary_facts")
        else:
            if not item["research_question"]:
                missing.append("research_question")
            if not item["new_information"]:
                missing.append("new_information")
            if not item["information_gain_target"]:
                missing.append("information_gain_target")
            if not item["must_study"]:
                missing.append("must_study")
            if not item["allowed_evidence"] and not item["fact_ids"]:
                missing.append("allowed_evidence")
            if not item["author_analysis"]:
                missing.append("author_analysis")
            if not item["required_evidence"] and not item["must_study"]:
                missing.append("required_evidence")
            if not item["section_purpose"]:
                missing.append("section_purpose")
        if missing:
            missing_fields.append({"section_id": item["section_id"], "fields": missing})
            label = "项目推荐大纲字段" if reader_value_mode else "章节职责字段"
            warnings.append(
                f"章节「{item['title']}」缺少{label}：{'、'.join(missing)}"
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
                [
                    item["title"],
                    item["main_question"],
                    item["new_information"],
                    item["author_analysis"],
                    item["core_message"],
                    item["recommended_expression"],
                ]
                + item["key_claims"]
                + item["key_points"]
                + item["necessary_facts"]
            )
            for item in items
        )
        shared = len(_bigrams(brief_text) & _bigrams(outline_text))
        # 中文常用二元组（如「分析」「延迟」）很容易偶然重合，低于 4 个共享二元组才判偏离
        if items and shared < 4:
            off_brief = True
            issues.append("大纲与 EditorialBrief 的核心问题/核心判断几乎没有关联，疑似偏离主线")

    # 项目推荐不应连续出现性能评测方法/缺失基准/源码采样等研究型章节
    research_report_sections: list[dict] = []
    research_report_consecutive: list[list[str]] = []
    if reader_value_mode:
        research_markers = (
            "性能评测", "评测方法", "测试口径", "测量口径", "基准方法", "缺失基准",
            "没有基准", "基准代码", "源码采样", "采样数量", "采样文件", "源码里缺席",
            "先看数字", "先跑一遍", "证据缺口", "研究问题", "证据链",
        )
        for item in items:
            blob = " ".join(
                [item["title"], item["section_purpose"], item["core_message"]]
            )
            if any(marker in blob for marker in research_markers):
                research_report_sections.append({
                    "section_id": item["section_id"],
                    "title": item["title"],
                })
        for left, right in zip(items, items[1:], strict=False):
            left_blob = " ".join(
                [left["title"], left["section_purpose"], left["core_message"]]
            )
            right_blob = " ".join(
                [right["title"], right["section_purpose"], right["core_message"]]
            )
            if any(m in left_blob for m in research_markers) and any(
                m in right_blob for m in research_markers
            ):
                research_report_consecutive.append([left["title"], right["title"]])
        if research_report_consecutive:
            add_issue(
                "项目推荐大纲出现连续研究型章节（性能评测方法/缺失基准/源码采样等）："
                + " / ".join(
                    f"「{pair[0]}」→「{pair[1]}」" for pair in research_report_consecutive[:3]
                )
                + "；应改为读者问题、亮点与价值，技术细节只在支撑亮点时简述"
            )
        elif len(research_report_sections) >= 2:
            warnings.append(
                "多个章节偏研究/评测视角，建议改成读者问题、亮点与价值组织"
            )

    # 公众号阅读结构约束（只约束结构与阅读顺序，不降低文章体裁的技术深度与证据标准）
    platform_issues: list[dict] = []
    if is_wechat_platform(platform) and items:
        scope_markers = (
            "测量口径", "测试口径", "评测方法", "基准方法", "素材边界", "证据缺口",
            "采样数量", "源码采样", "数据范围", "研究方法", "口径说明", "素材不足",
            "资料不足", "证据不足", "研究范围", "数据来源说明",
        )
        first = items[0]
        first_blob = " ".join(
            [
                first["title"],
                first["section_purpose"],
                first["core_message"],
                first["research_question"],
            ]
        )
        hit_markers = [marker for marker in scope_markers if marker in first_blob]
        if hit_markers:
            detail = (
                f"大纲第一章「{first['title']}」以测量口径/素材边界/证据缺口开篇"
                f"（命中：{'、'.join(hit_markers[:3])}）；第一章应从读者痛点、核心问题或"
                "最吸引人的结论/场景切入，测量口径与素材边界放在对应能力章节或边界章节说明"
            )
            add_issue(detail)
            platform_issues.append({
                "kind": "outline_first_section_scope",
                "section_id": first["section_id"],
                "title": first["title"],
                "markers": hit_markers[:5],
                "message": detail,
            })
        limitation_markers = (
            "限制", "局限", "不足", "门槛", "不支持", "不能", "风险", "边界",
            "注意", "约束", "不适合", "代价", "缺点", "问题在于",
        )

        def _limitation_text(item: dict) -> str:
            blob = " ".join(
                [
                    item["title"],
                    item["section_purpose"],
                    item["core_message"],
                    item["main_question"],
                    " ".join(item["necessary_facts"]),
                    " ".join(item["key_points"]),
                ]
            )
            clauses = re.split(r"[。；;！？!?，,、\n]", blob)
            kept = [
                clause.strip()
                for clause in clauses
                if clause.strip() and any(marker in clause for marker in limitation_markers)
            ]
            return "；".join(kept)

        limitation_pairs: list[dict] = []
        for index, left in enumerate(items):
            left_limit = _limitation_text(left)
            if not left_limit:
                continue
            for right in items[index + 1 :]:
                right_limit = _limitation_text(right)
                if not right_limit:
                    continue
                left_grams, right_grams = _bigrams(left_limit), _bigrams(right_limit)
                jaccard = _jaccard(left_grams, right_grams)
                containment = len(left_grams & right_grams) / max(
                    1, min(len(left_grams), len(right_grams))
                )
                similarity = max(jaccard, containment)
                if similarity >= 0.6:
                    limitation_pairs.append({
                        "left": left["section_id"],
                        "right": right["section_id"],
                        "left_title": left["title"],
                        "right_title": right["title"],
                        "similarity": round(similarity, 3),
                    })
                    detail = (
                        f"多章反复论述同一技术限制：「{left['title']}」与「{right['title']}」"
                        f"（相似度 {similarity:.2f}）；重要限制必须保留，但只在一处讲透，"
                        "其他章节改为一句引用或不重复展开"
                    )
                    add_issue(detail)
                    platform_issues.append({
                        "kind": "outline_repeated_limitation",
                        "left": left["section_id"],
                        "right": right["section_id"],
                        "left_title": left["title"],
                        "right_title": right["title"],
                        "similarity": round(similarity, 3),
                        "message": detail,
                    })
        if not platform_issues:
            platform_issues = []
    # 禁止凑数：明显超出目标字数/重复观点导致章节虚多（由 validate_outline 字数告警补充）
    ok = not issues
    return {
        "ok": ok,
        "issues": issues,
        "warnings": warnings,
        "platform": "wechat" if is_wechat_platform(platform) else (platform or ""),
        "platform_issues": platform_issues,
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
        "similar_question_pairs": similar_question_pairs,
        "section_research_plan": research_plan,
        "dependencies": research_plan.get("dependencies") or {"nodes": [], "edges": []},
        "dependency_issues": research_plan.get("dependency_issues") or [],
        "information_gain_issues": research_plan.get("information_gain_issues") or [],
        "evidence_gaps": research_plan.get("evidence_gaps") or [],
        "role_counts": research_plan.get("role_counts") or {},
        "type_role_counts": research_plan.get("type_role_counts") or {},
        "research_report_style_sections": research_report_sections,
        "research_report_consecutive": research_report_consecutive,
        "article_type": article_type or "",
        "allowed_section_roles": list(allowed_section_roles(article_type)),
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


# ---------------------------------------------------------------------------
# 章节信息增量报告：结合 Claim / FactEvidence / Editorial 的确定性检查。
#
# 在「全文重复检测」之上进一步回答：每章是否有独立核心问题、是否带来新事实/
# 新证据/新分析、是否反复表达同一结论、是否存在「技术常识 → 项目实测」的逻辑
# 跳跃、同一事实是否被多章重复解释、章节结尾是否重复总结/过渡、是否过度使用
# 固定表达，并给出合并或删除建议。
# ---------------------------------------------------------------------------

_NUM_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?(?:%|％|ms|QPS|TPS|GB|MB|KB|s|倍|万|亿)?")

FIXED_EXPRESSIONS = (
    "我的判断是", "这意味着", "真正的问题是", "值得注意的是", "综上所述",
    "总而言之", "核心逻辑在于", "关键在于", "换句话说", "也就是说",
    "不难发现", "由此可见",
)

ENDING_MARKERS = (
    "总的来说", "综上所述", "总而言之", "换句话说", "也就是说", "简单来说",
    "归结起来", "这意味着", "不难发现", "由此可见", "不难看出",
)

ANALYSIS_SENTENCE_MARKERS = set(ANALYTICAL_MARKERS) | set(INSIGHT_REASONING_MARKERS) | {
    "是否", "如何", "为什么", "收益", "成本", "高于", "低于", "优于", "开销",
    "运维", "验证", "核对", "一致", "可接受",
}

COMMON_KNOWLEDGE_MARKERS = (
    "通常", "一般来说", "一般而言", "一般情况下", "普遍", "常见做法", "常规做法",
    "业界", "理论上", "标准做法", "传统上",
)

PROJECT_MEASURED_MARKERS = (
    "本项目", "该项目", "实测", "我们测得", "我们测试", "我们测", "压测", "跑分",
    "基准测试", "在我们的", "本工具",
)


def _match_outline_to_content(
    sections: list[dict], parsed: list[dict]
) -> list[dict]:
    """把大纲章节与解析出的正文章节按标题（归一化）对齐，退回按顺序对齐。"""
    result: list[dict] = []
    for index, outline in enumerate(sections):
        title_norm = _strip_punct(str(outline.get("title") or ""))
        parsed_section = None
        if title_norm:
            for candidate in parsed:
                if _strip_punct(str(candidate.get("title") or "")) == title_norm:
                    parsed_section = candidate
                    break
        if parsed_section is None and index < len(parsed):
            parsed_section = parsed[index]
        result.append({
            "section_id": str(outline.get("section_id") or f"section-{index + 1}"),
            "title": str(outline.get("title") or (parsed_section or {}).get("title") or "").strip(),
            "content": (parsed_section or {}).get("content") or "",
            "outline": outline,
            "main_question": str(outline.get("main_question") or "").strip(),
            "key_claims": _as_str_list(outline.get("key_claims"), limit=8),
            "author_analysis": str(outline.get("author_analysis") or "").strip(),
        })
    # 无大纲时直接用解析正文
    if not result:
        for index, sec in enumerate(parsed):
            result.append({
                "section_id": f"section-{index + 1}",
                "title": str(sec.get("title") or "").strip(),
                "content": str(sec.get("content") or ""),
                "outline": {},
                "main_question": "",
                "key_claims": [],
                "author_analysis": "",
            })
    return result


def _section_sentences(content: str) -> list[dict]:
    sentences: list[dict] = []
    in_fence = False
    for line in (content or "").split("\n"):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped or stripped.startswith(("#", ">", "|", "![")):
            continue
        for part in _SENTENCE_SPLIT_RE.split(stripped):
            sentence = part.strip().lstrip("-*0123456789.、 ").strip()
            if len(_strip_punct(sentence)) < 12 or "http" in sentence:
                continue
            sentences.append({
                "text": sentence[:240],
                "normalized": _normalize_sentence(sentence),
                "grams": _bigrams(sentence),
            })
    return sentences


def _last_content_sentence(content: str) -> dict | None:
    """章节最后一句（结尾过渡句通常较短，用更低的长度门槛）。"""
    last: str | None = None
    in_fence = False
    for line in (content or "").split("\n"):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped or stripped.startswith(("#", ">", "|", "![")):
            continue
        for part in _SENTENCE_SPLIT_RE.split(stripped):
            sentence = part.strip().lstrip("-*0123456789.、 ").strip()
            if len(_strip_punct(sentence)) >= 6 and "http" not in sentence:
                last = sentence
    if not last:
        return None
    return {"text": last[:240], "normalized": _normalize_sentence(last)}


def extract_section_core_conclusions(content: str, limit: int = 4) -> list[str]:
    """从已写正文提取核心观点句，供后续章节写作前做防重复检查。"""
    sentences = _section_sentences(content or "")
    ranked: list[tuple[int, int, str]] = []
    for index, sentence in enumerate(sentences):
        text = str(sentence.get("text") or "").strip()
        if not text:
            continue
        score = 0
        if any(marker in text for marker in ANALYSIS_SENTENCE_MARKERS):
            score += 2
        if any(marker in text for marker in ("认为", "判断", "结论", "意味着", "取决于", "优于", "不如")):
            score += 1
        if _NUM_TOKEN_RE.search(text):
            score += 1
        ranked.append((-score, index, text[:180]))
    ranked.sort()
    return [text for _, _, text in ranked[:limit]] if ranked else []


def _fact_signature(fact: dict) -> tuple[set[str], set[str]]:
    text = str(fact.get("fact_text") or fact.get("fact") or fact.get("value") or "")
    return set(_NUM_TOKEN_RE.findall(text)), _bigrams(text)


def _fact_in_text(fact: dict, text: str) -> bool:
    numbers, grams = _fact_signature(fact)
    if not numbers and not grams:
        return False
    if numbers:
        normalized = _strip_punct(text)
        hits = sum(1 for number in numbers if number in normalized or number in text)
        if hits / len(numbers) >= 0.5:
            return True
    return _containment(grams, _bigrams(text)) >= 0.55


def _fact_evidence_locator(fact: dict) -> str:
    return str(
        fact.get("source_file_path")
        or fact.get("source_ref")
        or fact.get("source_location")
        or fact.get("source_url")
        or fact.get("source_path")
        or fact.get("source_excerpt")
        or ""
    ).strip()


def _claim_in_section(claim: dict, content: str) -> bool:
    excerpt = str(claim.get("excerpt") or "")
    text = str(claim.get("claim_text") or "")
    if excerpt and excerpt in content:
        return True
    if text and _containment(_bigrams(text), _bigrams(content)) >= 0.55:
        return True
    return False


def _fact_supports_conclusion(fact: dict, conclusion: str) -> bool:
    numbers, _ = _fact_signature(fact)
    conclusion_norm = _strip_punct(conclusion)
    if numbers and any(number in conclusion_norm for number in numbers):
        return True
    fact_text = str(fact.get("fact_text") or fact.get("fact") or "")
    if _containment(_bigrams(fact_text), _bigrams(conclusion)) >= 0.5:
        return True
    return False


def build_section_increment_report(
    content: str,
    sections: list[dict] | None = None,
    brief: dict | None = None,
    facts: list[dict] | None = None,
    claims: list[dict] | None = None,
) -> dict:
    """章节信息增量报告：独立核心问题 / 新增事实 / 证据 / 分析 / 重复结论 / 逻辑跳跃。"""
    facts = [f for f in (facts or []) if isinstance(f, dict)]
    claims = [c for c in (claims or []) if isinstance(c, dict)]
    outline_sections = [s for s in (sections or []) if isinstance(s, dict)]
    parsed = _split_sections(content or "")
    matched = _match_outline_to_content(outline_sections, parsed)

    section_sentences = [_section_sentences(sec["content"]) for sec in matched]

    # 事实首次出现章节 + 同一事实跨章节重复解释
    fact_first_seen: dict[str, int] = {}
    fact_by_key: dict[str, dict] = {}
    for fact in facts:
        key = str(fact.get("fact_id") or fact.get("fact") or "")
        fact_by_key[key] = fact
    for index, sec in enumerate(matched):
        for fact in facts:
            key = str(fact.get("fact_id") or fact.get("fact") or "")
            if key in fact_first_seen:
                continue
            if _fact_in_text(fact, sec["content"]):
                fact_first_seen[key] = index
    fact_sections: dict[str, list[str]] = {}
    for fact in facts:
        key = str(fact.get("fact_id") or fact.get("fact") or "")
        hits = [
            sec["title"]
            for sec in matched
            if _fact_in_text(fact, sec["content"])
        ]
        if len(hits) >= 2:
            fact_sections[key] = hits
    repeated_facts = [
        {
            "fact_id": key,
            "fact_text": str((fact_by_key.get(key) or {}).get("fact_text") or "")[:120],
            "sections": titles,
        }
        for key, titles in fact_sections.items()
    ]

    # 章节报告
    seen_analysis_norms: set[str] = set()
    seen_content_norms: set[str] = set()
    section_reports: list[dict] = []
    repeated_conclusions: list[dict] = []
    missing_evidence: list[dict] = []
    logic_jumps: list[dict] = []
    no_core_question: list[dict] = []
    no_increment: list[dict] = []

    for index, sec in enumerate(matched):
        content_text = sec["content"]
        new_fact_ids: list[str] = []
        new_evidence_ids: list[str] = []
        for fact in facts:
            key = str(fact.get("fact_id") or fact.get("fact") or "")
            if fact_first_seen.get(key) != index:
                continue
            new_fact_ids.append(key)
            if _fact_evidence_locator(fact):
                new_evidence_ids.append(key)

        # 新增技术分析：本段中带分析标记、且未在前文出现过的句子
        new_analysis = 0
        for sentence in section_sentences[index]:
            if not any(marker in sentence["text"] for marker in ANALYSIS_SENTENCE_MARKERS):
                continue
            norm = sentence["normalized"]
            if norm and norm not in seen_analysis_norms:
                new_analysis += 1
                seen_analysis_norms.add(norm)

        # 新增内容句子：本段中未在前文出现过的任何句子（不含代码/标题/表格）
        new_sentences = 0
        for sentence in section_sentences[index]:
            norm = sentence["normalized"]
            if norm and norm not in seen_content_norms:
                new_sentences += 1
                seen_content_norms.add(norm)

        # 与前文重复的结论
        repeated_here: list[dict] = []
        for sentence in section_sentences[index]:
            norm = sentence["normalized"]
            grams = sentence["grams"]
            if not norm or not grams:
                continue
            source_title = None
            for prev_index in range(index):
                for prev_sentence in section_sentences[prev_index]:
                    prev_norm = prev_sentence["normalized"]
                    if _containment(grams, prev_sentence["grams"]) >= 0.85 or (
                        norm and norm == prev_norm
                    ):
                        source_title = matched[prev_index]["title"]
                        break
                if source_title:
                    break
            if source_title:
                repeated_here.append({"text": sentence["text"][:120], "source_section": source_title})
                repeated_conclusions.append({
                    "text": sentence["text"][:120],
                    "section": sec["title"],
                    "source_section": source_title,
                })

        # 缺少证据的核心结论：大纲 key_claims 落在正文但无事实/证据支撑
        for conclusion in sec["key_claims"]:
            if not conclusion:
                continue
            in_content = (
                _containment(_bigrams(conclusion), _bigrams(content_text)) >= 0.5
                or _strip_punct(conclusion) in _strip_punct(content_text)
            )
            if not in_content:
                continue
            supported = any(_fact_supports_conclusion(fact, conclusion) for fact in facts)
            verified_claim = any(
                c.get("verification_status") == "VERIFIED"
                and c.get("claim_type") in ("DIRECT_FACT", "MEASURED_RESULT")
                and _containment(_bigrams(str(c.get("claim_text") or "")), _bigrams(conclusion)) >= 0.5
                for c in claims
            )
            if not supported and not verified_claim:
                missing_evidence.append({
                    "section": sec["title"],
                    "section_id": sec["section_id"],
                    "conclusion": conclusion[:120],
                })

        # 技术常识 → 项目实测的逻辑跳跃
        for sentence in section_sentences[index]:
            if not any(marker in sentence["text"] for marker in COMMON_KNOWLEDGE_MARKERS):
                continue
            if not any(marker in sentence["text"] for marker in PROJECT_MEASURED_MARKERS):
                continue
            if not _NUM_TOKEN_RE.search(sentence["text"]):
                continue
            logic_jumps.append({
                "section": sec["title"],
                "section_id": sec["section_id"],
                "text": sentence["text"][:160],
            })

        has_core_question = bool(sec["main_question"])
        if outline_sections and not has_core_question:
            no_core_question.append({
                "section": sec["title"],
                "section_id": sec["section_id"],
            })

        # 信息增量以「新句子」为准：只要有未在前文出现过的新内容，就不算无增量；
        # 新事实/新证据/新分析单独统计用于报告。
        increment_total = len(new_fact_ids) + len(new_evidence_ids) + new_sentences
        if increment_total == 0 and len(_strip_punct(content_text)) >= 30:
            no_increment.append({
                "section": sec["title"],
                "section_id": sec["section_id"],
            })

        section_reports.append({
            "section_id": sec["section_id"],
            "title": sec["title"],
            "has_core_question": has_core_question,
            "core_question": sec["main_question"],
            "new_facts": len(new_fact_ids),
            "new_evidence": len(new_evidence_ids),
            "new_analysis": new_analysis,
            "new_sentences": new_sentences,
            "new_fact_ids": new_fact_ids,
            "new_evidence_ids": new_evidence_ids,
            "repeated_with_previous": repeated_here[:5],
        })

    # 章节结尾重复的总结/过渡句（结尾句通常较短，用更低长度门槛单独提取）
    endings: list[dict] = []
    for sec in matched:
        last = _last_content_sentence(sec["content"])
        if last and any(marker in last["text"] for marker in ENDING_MARKERS):
            endings.append({
                "section": sec["title"],
                "text": last["text"][:120],
                "normalized": _normalize_sentence(last["text"]),
            })
    repeated_endings: list[dict] = []
    for i, left in enumerate(endings):
        for right in endings[i + 1 :]:
            if _containment(_bigrams(left["text"]), _bigrams(right["text"])) >= 0.7 or (
                left["normalized"] and left["normalized"] == right["normalized"]
            ):
                repeated_endings.append({"left": left["text"][:80], "right": right["text"][:80]})
                break

    # 固定表达过度使用
    expression_counts: dict[str, int] = {}
    non_code = re.sub(r"```[\s\S]*?```", "", content or "")
    for marker in FIXED_EXPRESSIONS:
        count = non_code.count(marker)
        if count:
            expression_counts[marker] = count
    fixed_expression_overuse = [
        {"expression": marker, "count": count}
        for marker, count in expression_counts.items()
        if count >= 3
    ]

    # 合并/删除建议
    merge_delete: list[dict] = []
    for index, sec in enumerate(matched):
        report = section_reports[index]
        reasons: list[str] = []
        if outline_sections and not report["has_core_question"]:
            reasons.append("没有独立核心问题")
        no_new_content = (
            report["new_facts"] == 0
            and report["new_evidence"] == 0
            and report["new_sentences"] == 0
        )
        if no_new_content and (facts or outline_sections):
            reasons.append("没有新增事实/证据/新内容")
        if report["repeated_with_previous"]:
            reasons.append("重复表达前文结论")
        if reasons:
            action = (
                "delete"
                if report["new_facts"] == 0 and report["new_sentences"] == 0
                else "merge"
            )
            merge_delete.append({
                "section_id": sec["section_id"],
                "title": sec["title"],
                "action": action,
                "reason": "；".join(reasons),
            })

    issues: list[str] = []
    warnings: list[str] = []
    for item in no_core_question:
        issues.append(f"章节「{item['section']}」缺少独立的核心问题")
    for item in no_increment:
        issues.append(f"章节「{item['section']}」没有新增事实、证据或新内容")
    for item in repeated_conclusions[:8]:
        issues.append(
            f"章节「{item['section']}」重复表达前文「{item['source_section']}」的结论：{item['text'][:44]}"
        )
    for item in logic_jumps[:5]:
        issues.append(f"章节「{item['section']}」从技术常识直接跳到项目实测结论：{item['text'][:44]}")
    for item in repeated_endings[:5]:
        issues.append(f"章节结尾反复出现相似总结/过渡句：「{item['left'][:28]}」/「{item['right'][:28]}」")
    for item in fixed_expression_overuse[:5]:
        issues.append(f"固定表达「{item['expression']}」过度使用（{item['count']} 次）")
    for item in merge_delete[:6]:
        issues.append(f"建议{'删除' if item['action'] == 'delete' else '合并'}章节「{item['title']}」：{item['reason']}")
    for item in missing_evidence[:6]:
        warnings.append(f"章节「{item['section']}」的核心结论缺少证据：{item['conclusion'][:50]}")
    for item in repeated_facts[:6]:
        warnings.append(
            f"事实「{item['fact_id']}」在多个章节被重复解释：{'、'.join(item['sections'])}"
        )

    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "sections": section_reports,
        "repeated_conclusions": repeated_conclusions[:10],
        "repeated_facts": repeated_facts[:10],
        "missing_evidence_conclusions": missing_evidence[:10],
        "logic_jumps": logic_jumps[:6],
        "repeated_endings": repeated_endings[:6],
        "fixed_expression_counts": expression_counts,
        "fixed_expression_overuse": fixed_expression_overuse[:6],
        "merge_delete": merge_delete[:8],
        "metrics": {
            "sections": len(matched),
            "no_core_question": len(no_core_question),
            "no_increment_sections": len(no_increment),
            "repeated_conclusions": len(repeated_conclusions),
            "repeated_facts": len(repeated_facts),
            "missing_evidence_conclusions": len(missing_evidence),
            "logic_jumps": len(logic_jumps),
            "repeated_endings": len(repeated_endings),
            "fixed_expression_overuse": len(fixed_expression_overuse),
            "merge_delete": len(merge_delete),
            "total_new_facts": sum(sec["new_facts"] for sec in section_reports),
            "total_new_evidence": sum(sec["new_evidence"] for sec in section_reports),
            "total_new_analysis": sum(sec["new_analysis"] for sec in section_reports),
            "total_new_sentences": sum(sec["new_sentences"] for sec in section_reports),
        },
    }
