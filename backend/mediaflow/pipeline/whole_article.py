"""整体阅读与编辑报告（生成完成后的全文检查，不逐章割裂）。

生成完成后的「整体阅读与编辑」不能只看单章问题。本模块确定性检查：
- 章节开头是否出现重复模板、章节间是否有推进/衔接；
- 叙述类型是否与全文内容匹配（项目介绍/开源深挖/原理解释/产品对比/趋势/个人观点）；
- 作者独立观点是否保留，是否存在把无证据观点写成确定事实；
- 输出整体编辑建议与必须修改项，供 quality_review / quality_revise 与最终报告使用。
"""

from __future__ import annotations

import re
from collections import Counter
from statistics import mean
from typing import Any

from mediaflow.pipeline.article_types import (
    article_type_content_checks,
    article_type_label,
    normalize_article_type,
    review_checklist_for,
)
from mediaflow.pipeline.author_voice import analyze_author_voice

_HEADING_RE = re.compile(r"^(#{2,4})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"```[\s\S]*?```")
_SENTENCE_RE = re.compile(r"(?<=[。！？!?；;])|\n+")
_FORMULAIC_OPENING_RE = re.compile(
    r"^(?:本章|本节|首先|其次|最后|综上所述|总而言之|在当今|随着|众所周知|毋庸置疑|值得注意的是)"
)
_TRANSITION_RE = re.compile(
    r"上一节|前文|接下来|另一方面|不过|但是|然而|反过来|进一步|承接|回到|问题在于|"
    r"相比之下|具体来说|这意味着|如果说|先看|再看"
)
_TRANSITION_PHRASE_RE = re.compile(
    r"^(?:首先|其次|再次|最后|此外|同时|另外|接下来|然后|与此同时|值得注意的是|"
    r"需要指出的是|不可否认|众所周知|总的来说|综上所述|总而言之|换句话说|也就是说|"
    r"不难发现|由此可见|从[^，。；\n]{1,10}来看|随着[^，。；\n]{1,24}(?:的发展|兴起|普及)|"
    r"在当今|本章将|本节将|下面我们|接下来我们|上一节|前文|另一方面|不过|但是|然而|"
    r"反过来|进一步|承接|回到|问题在于|相比之下|具体来说|这意味着|如果说|先看|再看)"
)
_SEQUENTIAL_TRANSITION_MARKERS = {"首先", "其次", "再次", "最后", "此外", "同时", "另外", "接下来", "然后"}


def _transition_group(phrase: str) -> str:
    return "顺序套话" if phrase in _SEQUENTIAL_TRANSITION_MARKERS else phrase
_NARRATIVE_SIGNALS: dict[str, tuple[tuple[str, ...], str]] = {
    "project_intro": (
        ("解决", "适合", "场景", "能力", "使用", "采用", "定位", "问题", "成本", "限制"),
        "项目定位/能力/适用边界",
    ),
    "github_deep_dive": (
        ("源码", "实现", "模块", "调用", "函数", "文件", "架构", "测试", "基准", "性能", "接口"),
        "源码实现/架构/测试证据",
    ),
    "technical_explainer": (
        ("原理", "机制", "步骤", "过程", "定义", "概念", "例如", "输入", "输出", "状态"),
        "概念/机制/例子/边界",
    ),
    "product_comparison": (
        ("对比", "比较", "相比", "差异", "维度", "两者", "前者", "后者", "选择", "替代", "vs"),
        "比较维度/差异/选择条件",
    ),
    "industry_trend": (
        ("趋势", "增长", "变化", "信号", "未来", "驱动", "行业", "阶段", "观察", "预计"),
        "趋势信号/驱动因素/情景与观察指标",
    ),
    "personal_opinion": (
        ("我认为", "我的判断", "在我看来", "更倾向", "应该", "不应该", "问题在于", "关键在于"),
        "个人判断/推理/反方/边界",
    ),
}


def _sections(content: str) -> list[dict[str, Any]]:
    lines = (content or "").splitlines()
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    buffer: list[str] = []
    in_fence = False

    def flush() -> None:
        nonlocal current, buffer
        if current is not None:
            current["text"] = "\n".join(buffer).strip()
            sections.append(current)
        current = None
        buffer = []

    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
        match = None if in_fence else _HEADING_RE.match(line.strip())
        if match:
            flush()
            current = {"level": len(match.group(1)), "title": match.group(2).strip(), "text": ""}
            continue
        if current is not None:
            buffer.append(line)
    flush()
    if not sections and (content or "").strip():
        sections.append({"level": 1, "title": "正文", "text": content.strip()})
    return [
        item for item in sections
        if not re.search(r"参考来源|参考资料|references?", str(item.get("title") or ""), re.IGNORECASE)
    ]


def _paragraphs(text: str) -> list[str]:
    body = _FENCE_RE.sub("", text or "")
    return [
        part.strip()
        for part in re.split(r"\n\s*\n", body)
        if part.strip() and not part.strip().startswith(("#", ":::"))
    ]


def _first_sentence(text: str) -> str:
    for part in _SENTENCE_RE.split(text or ""):
        clean = part.strip()
        if clean and not clean.startswith(("#", ":::", "```")):
            return clean
    return ""


def _opening_style(section: dict[str, Any]) -> str:
    first = _first_sentence(section.get("text") or "")
    if "?" in first or "？" in first:
        return "question"
    if _FORMULAIC_OPENING_RE.match(first):
        return "formulaic"
    if re.search(r"\d", first):
        return "data"
    if re.search(r"我认为|我的判断|问题在于|关键在于|真正", first):
        return "judgment"
    return "statement"


def build_whole_article_review(
    content: str,
    *,
    narrative_plan: dict[str, Any] | None = None,
    sections: list[dict[str, Any]] | None = None,
    brief: dict[str, Any] | None = None,
    claims: list[dict[str, Any]] | None = None,
    author_voice: dict[str, Any] | None = None,
    article_type: str = "",
    review_checklist: list[str] | None = None,
) -> dict[str, Any]:
    """整体阅读全文并输出编辑建议；只检查跨章节/整体层问题，不替代单章事实审查。

    传入 `article_type` 时追加类型特征的确定性检查（只提示不阻断）。
    """
    text = content or ""
    parsed_sections = _sections(text)
    if sections:
        # 大纲章节标题用于对齐；正文仍以实际内容为准
        for item in parsed_sections:
            match = next(
                (
                    s for s in sections
                    if isinstance(s, dict) and str(s.get("title") or "").strip() == item["title"]
                ),
                None,
            )
            if match:
                item["section_role"] = str(match.get("section_role") or "")
    narrative_type = str((narrative_plan or {}).get("narrative_type") or "project_intro")
    narrative_label = str((narrative_plan or {}).get("label") or narrative_type)
    voice = author_voice or analyze_author_voice(text, claims=claims, narrative_plan=narrative_plan)
    paragraphs = _paragraphs(text)
    section_texts = [str(section.get("text") or "") for section in parsed_sections]
    section_chars = [len(re.sub(r"\s+", "", item)) for item in section_texts]
    opening_styles = [_opening_style(section) for section in parsed_sections]
    formulaic_openings = [
        section["title"]
        for section, style in zip(parsed_sections, opening_styles, strict=False)
        if style == "formulaic"
    ]
    # 不要求每节都有过渡词；只拦截反复使用同一过渡句造成的拼接感。
    transition_phrases: list[str] = []
    for index, section in enumerate(parsed_sections):
        if index == 0:
            continue
        first = _first_sentence(section.get("text") or "")
        match = _TRANSITION_PHRASE_RE.match(first[:160])
        if match:
            transition_phrases.append(_transition_group(match.group(0)))
    transition_counts = Counter(transition_phrases)
    repeated_transition_phrases = {
        phrase: count
        for phrase, count in transition_counts.items()
        if count >= 2 or count >= max(2, len(parsed_sections) // 2)
    }
    signals, expected = _NARRATIVE_SIGNALS.get(narrative_type, ((), ""))
    signal_hits = sum(1 for marker in signals if marker.lower() in text.lower())
    signal_sufficient = signal_hits >= 2
    narrative_fit = {
        "narrative_type": narrative_type,
        "label": narrative_label,
        "expected": expected,
        "signal_hits": signal_hits,
        "sufficient": signal_sufficient,
    }
    must_edit: list[dict[str, Any]] = []
    if voice.get("unsupported_opinion_as_fact"):
        for item in voice["unsupported_opinion_as_fact"][:3]:
            must_edit.append({
                "issue_id": f"whole-voice-{len(must_edit) + 1}",
                "issue_type": "unsupported_opinion_as_fact",
                "dimension": "author_voice",
                "severity": "major",
                "message": "作者判断使用确定措辞但缺少证据限定，可能把没有证据的观点包装成事实",
                "excerpt": item.get("text", ""),
                "line": item.get("line", 0),
                "action": "hedge",
                "suggestion": "保留作者独立观点，但降为明确的判断/推断措辞，或补充可核对证据",
            })
    if narrative_type == "personal_opinion" and not voice.get("independent_view_present"):
        must_edit.append({
            "issue_id": "whole-opinion-1",
            "issue_type": "missing_independent_view",
            "dimension": "author_voice",
            "severity": "major",
            "message": "个人观点文章缺少明确的作者独立判断，读起来更像资料介绍",
            "excerpt": _first_sentence(text)[:160],
            "line": 1,
            "action": "add_info",
            "suggestion": "亮出作者自己的判断与推理依据，并说明反方或适用边界",
        })
    edits: list[dict[str, Any]] = []
    if formulaic_openings:
        edits.append({
            "issue_id": "whole-opening-1",
            "issue_type": "repeated_formulaic_section_opening",
            "dimension": "whole_article_flow",
            "severity": "minor",
            "message": "多节使用「本章/首先/综上所述」等模板化开头："
            + "、".join(formulaic_openings[:4]),
            "excerpt": formulaic_openings[0],
            "action": "rewrite_flow",
            "suggestion": "从每节要解决的问题或具体事实自然进入，不必每节套用相同开头",
        })
    if repeated_transition_phrases:
        phrases = "、".join(
            f"{phrase}（{count} 次）"
            for phrase, count in sorted(
                repeated_transition_phrases.items(), key=lambda item: -item[1]
            )[:4]
        )
        edits.append({
            "issue_id": "whole-transition-1",
            "issue_type": "repeated_cross_section_transition",
            "dimension": "whole_article_flow",
            "severity": "major" if max(repeated_transition_phrases.values()) >= 3 else "minor",
            "message": "多个章节重复使用固定过渡句，整体读起来像独立段落拼接：" + phrases,
            "excerpt": phrases,
            "action": "rewrite_flow",
            "suggestion": "删除固定过渡句，直接用每章的核心问题、新事实或判断推进；不要新增总结句",
        })
    if not signal_sufficient:
        edits.append({
            "issue_id": "whole-narrative-1",
            "issue_type": "narrative_fit_gap",
            "dimension": "narrative",
            "severity": "info",
            "message": f"全文叙述类型为「{narrative_label}」，但与该类型相关的特征信号较少",
            "excerpt": _first_sentence(text)[:120],
            "action": "adjust_narrative",
            "suggestion": f"按「{narrative_label}」的叙述目标补足：{expected}",
        })
    # 章节长度极端失衡只提示，不强行要求均匀
    balance_warning = ""
    if len(section_chars) >= 3 and min(section_chars) > 0:
        avg = mean(section_chars)
        if max(section_chars) > avg * 2.6 or min(section_chars) < avg * 0.25:
            balance_warning = "各章节篇幅差异较大，建议整体阅读后确认是否存在头重脚轻或凑数段落"
    canonical_type = normalize_article_type(article_type) if article_type else ""
    type_checks = (
        article_type_content_checks(text, canonical_type)
        if canonical_type
        else {"article_type": "", "label": "", "ok": True, "warnings": [], "metrics": {}}
    )
    checklist = (
        [str(item) for item in review_checklist if str(item).strip()]
        if review_checklist
        else review_checklist_for(canonical_type)
    )
    for gap in type_checks.get("fit_gaps") or []:
        if not isinstance(gap, dict):
            continue
        warning = str(gap.get("message") or "")
        mismatch = bool(gap.get("mismatch")) or gap.get("kind") in {
            "type_mismatch", "technical_rigor_loss",
        }
        edits.append({
            "issue_id": f"whole-type-{len(edits) + 1}",
            "issue_type": "article_type_mismatch" if mismatch else "article_type_fit_gap",
            "dimension": "article_type",
            "severity": "major" if mismatch else "info",
            "message": f"文章类型（{type_checks.get('label') or article_type_label(canonical_type)}）：{warning}",
            "excerpt": _first_sentence(text)[:120],
            "action": "restructure" if mismatch else "adjust_article_type_fit",
            "suggestion": (
                "重新组织章节（增删、合并、调序、改标题/章节职责）后重写受影响段落，"
                "不能只做句子级修补"
                if mismatch else
                str(gap.get("suggestion") or "按文章类型的特征补齐对应内容（可参考类型审查清单）")
            ),
        })

    metrics = {
        "section_count": len(parsed_sections),
        "paragraph_count": len(paragraphs),
        "avg_section_chars": round(mean(section_chars), 1) if section_chars else 0.0,
        "formulaic_openings": len(formulaic_openings),
        "repeated_transition_phrases": repeated_transition_phrases,
        "missing_transition_sections": 0,
        "transition_gap": bool(repeated_transition_phrases),
        "opinion_block_count": voice["metrics"]["opinion_block_count"],
        "opinion_passage_count": voice["metrics"]["opinion_passage_count"],
        "independent_view_present": bool(voice.get("independent_view_present")),
        "unsupported_opinion_as_fact_count": len(voice.get("unsupported_opinion_as_fact") or []),
        "narrative_signal_hits": signal_hits,
        "section_balance_warning": balance_warning,
    }
    warnings = [item["message"] for item in edits]
    if balance_warning:
        warnings.append(balance_warning)
    return {
        "ok": not must_edit,
        "report_type": "whole_article_edit_review",
        "narrative_type": narrative_type,
        "narrative_label": narrative_label,
        "summary": (
            f"整体阅读：{len(parsed_sections)} 节，必须修改 {len(must_edit)} 项，"
            f"整体编辑建议 {len(edits)} 项；叙述类型「{narrative_label}」"
            f"（特征信号 {signal_hits}）"
        ),
        "must_edit": must_edit,
        "edits": edits,
        "warnings": warnings,
        "metrics": metrics,
        "narrative_fit": narrative_fit,
        "author_voice": voice,
        "article_type": {
            "key": canonical_type,
            "label": article_type_label(canonical_type) if canonical_type else "",
            "content_checks": type_checks,
            "review_checklist": checklist,
        },
        "whole_article_guidance": [
            "先通读全文再修改，不要只按章节清单逐条打补丁",
            "检查章节之间的推进关系与叙述节奏，删除重复开头/过渡，不破坏已有技术细节与证据",
            "保留作者独立观点；无证据的观点保留为判断/推断并写清边界，不得包装成事实",
            "不同文章类型可以使用不同叙述方式，不把某一篇的结构或句子复制到其他文章",
        ],
    }


__all__ = ["build_whole_article_review"]
