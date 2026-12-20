"""全文编辑契约与结构优化规划（写作完成后的编辑层，不调用模型）。

目标是把「章节拼接稿」变成「完整编辑稿」：

1. Outline 阶段为每章建立唯一职责契约：核心问题、必须新增信息、可引用事实、
   禁止重复观点、前后章节关系。
2. 写作完成后结合 duplicate_text_metrics、detect_article_repetition 与
   Editorial Quality Review，识别同一事实、同一结论、机械过渡与结尾复述。
3. 区分合理重复引用（开头钩子+正文完整分析、深度分析保留性能口径）与
   无意义重复，并输出 merge / delete / rewrite 三类修复策略。

本模块只做确定性分析和规划，不新增事实、不改正文；具体修订由 quality_revise
消费报告完成，且仍受 Claim / FactSnapshot 守卫保护。
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from mediaflow.pipeline.article_types import normalize_article_type
from mediaflow.pipeline.editorial import detect_article_repetition
from mediaflow.pipeline.editorial_quality import build_editorial_quality_review
from mediaflow.pipeline.style_polish_policy import duplicate_text_metrics, parse_article_sections

_EDIT_CONTRACT_FIELDS = (
    "core_question",
    "new_information_required",
    "reusable_facts",
    "forbidden_repeats",
    "neighbor_relation",
    "unique_responsibility",
)
_NUM_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|ms|毫秒|秒|倍|个节点|条|次|个)?", re.IGNORECASE)
_IDENTIFIER_RE = re.compile(r"`([^`\n]{2,80})`|\b([A-Za-z_][A-Za-z0-9_.-]{2,})\b")
_SENTENCE_RE = re.compile(r"(?<=[。！？!?；;])|\n+")
_NEW_INFO_MARKERS = (
    "因为", "所以", "因此", "取决于", "代价", "边界", "限制", "适合", "不适合",
    "建议", "判断", "测试", "实测", "来源", "样本", "口径", "对比", "风险", "收益",
)
_NEW_SYNTHESIS_MARKERS = (
    "我的判断", "我认为", "综合来看", "如果只看", "如果按", "适合", "不适合",
    "先等等", "值得试", "不值得", "下一步", "前提是", "取决于",
    "上线前", "应核对", "检查项", "维护成本", "收益", "引入成本",
)
_HOOK_MARKERS = ("问题", "场景", "麻烦", "痛点", "值不值得", "先看", " why ", "为什么")
_PERF_TOKEN_RE = re.compile(r"(?:%|％|ms|毫秒|秒|倍|QPS|TPS)", re.IGNORECASE)


def _as_text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _as_list(value: Any, limit: int = 10) -> list[str]:
    if isinstance(value, str):
        parts = re.split(r"[\n；;]+", value)
    elif isinstance(value, (list, tuple, set)):
        parts = list(value)
    else:
        parts = []
    result: list[str] = []
    for part in parts:
        text = _as_text(part)
        if text and text not in result:
            result.append(text[:300])
    return result[:limit]


def _compact(text: str) -> str:
    value = _as_text(text).lower()
    value = re.sub(r"[`*_>#\[\](){}，。！？!?；;：:、\s]+", "", value)
    return value


def _bigrams(text: str) -> set[str]:
    value = _compact(text)
    if len(value) < 2:
        return set()
    return {value[i : i + 2] for i in range(len(value) - 1)}


def _similarity(left: str, right: str) -> float:
    a, b = _bigrams(left), _bigrams(right)
    if not a or not b:
        return 0.0
    inter = len(a & b)
    jaccard = inter / len(a | b)
    containment = max(inter / len(a), inter / len(b))
    return max(jaccard, containment) if containment >= 0.78 else jaccard


def _tokens(text: str) -> set[str]:
    result: set[str] = set()
    for match in _NUM_RE.finditer(text or ""):
        token = re.sub(r"\s+", "", match.group(0))
        if token:
            result.add(token)
    for match in _IDENTIFIER_RE.finditer(text or ""):
        token = _as_text(match.group(1) or match.group(2))
        if token and token.lower() not in {"http", "https", "www"}:
            result.add(token)
    return result


def _is_perf_token(token: str) -> bool:
    return bool(_PERF_TOKEN_RE.search(token))


def _has_new_information(text: str) -> bool:
    value = text or ""
    return bool(_tokens(value)) or any(marker in value for marker in _NEW_INFO_MARKERS)


def _is_new_synthesis(text: str) -> bool:
    value = text or ""
    return any(marker in value for marker in _NEW_SYNTHESIS_MARKERS) and _has_new_information(value)


def _derive_section_contracts(
    outline_sections: list[dict] | None,
    facts: list[dict] | None = None,
) -> tuple[list[dict], list[dict]]:
    """把大纲章节职责转成稳定的全文编辑契约，并写回章节对象副本。"""
    sections = [item for item in (outline_sections or []) if isinstance(item, dict)]
    fact_ids = [
        _as_text(item.get("fact_id"))
        for item in (facts or [])
        if isinstance(item, dict) and _as_text(item.get("fact_id"))
    ]
    enriched: list[dict] = []
    contracts: list[dict] = []
    for index, section in enumerate(sections):
        previous_titles = [_as_text(item.get("title")) for item in sections[:index]]
        next_title = _as_text(sections[index + 1].get("title")) if index + 1 < len(sections) else ""
        attached = section.get("neighbor_relation")
        attached = attached if isinstance(attached, dict) else {}
        reusable = _as_list(section.get("reusable_facts"), limit=12)
        if not reusable:
            reusable = _as_list(
                [
                    *(section.get("fact_ids") or []),
                    *(section.get("necessary_facts") or []),
                    *(section.get("required_evidence") or []),
                    *(section.get("allowed_evidence") or []),
                ],
                limit=12,
            )
        if not reusable and fact_ids:
            reusable = fact_ids[:4]

        forbidden = _as_list(section.get("forbidden_repeats"), limit=12)
        if not forbidden:
            forbidden = _as_list(section.get("avoid_repeating"), limit=12)
        prior_points: list[str] = []
        for previous in sections[:index]:
            prior_points.extend(_as_list(previous.get("key_claims"), limit=3))
            if _as_text(previous.get("core_message")):
                prior_points.append(_as_text(previous.get("core_message")))
        forbidden = _as_list([*forbidden, *prior_points], limit=12)

        core_question = (
            _as_text(section.get("core_question"))
            or _as_text(section.get("research_question"))
            or _as_text(section.get("main_question"))
        )
        new_info = (
            _as_text(section.get("new_information_required"))
            or _as_text(section.get("information_gain_target"))
            or _as_text(section.get("new_information"))
            or _as_text(section.get("core_message"))
        )
        purpose = (
            _as_text(section.get("section_purpose"))
            or _as_text(section.get("purpose"))
            or _as_text(section.get("core_message"))
        )
        contract = {
            "section_id": _as_text(section.get("section_id")) or f"section-{index + 1}",
            "title": _as_text(section.get("title")),
            "unique_responsibility": _as_text(section.get("unique_responsibility")) or purpose,
            "core_question": core_question,
            "new_information_required": new_info,
            "reusable_facts": reusable,
            "forbidden_repeats": forbidden,
            "neighbor_relation": {
                "previous": _as_text(attached.get("previous"))
                or _as_text(section.get("previous_section_dependency"))
                or (previous_titles[-1] if previous_titles else "无"),
                "depends_on": _as_list(attached.get("depends_on") or section.get("depends_on")),
                "next": _as_text(attached.get("next")) or next_title,
            },
        }
        item = dict(section)
        item.update(contract)
        enriched.append(item)
        contracts.append(contract)
    return enriched, contracts


def apply_section_edit_contracts(outline: dict) -> dict:
    """在 Outline 终稿上写入每章编辑契约；写作 / 全文编辑共用同一份数据。"""
    if not isinstance(outline, dict):
        return outline
    sections, contracts = _derive_section_contracts(outline.get("sections") or [])
    result = dict(outline)
    result["sections"] = sections
    result["edit_contracts"] = contracts
    return result


def render_section_edit_contract(contract: dict | None, *, max_chars: int = 280) -> str:
    """把单章编辑契约压成写作 Prompt 可读文本。"""
    if not isinstance(contract, dict) or not contract:
        return ""
    relation = contract.get("neighbor_relation") or {}
    text = (
        f"职责：{contract.get('unique_responsibility', '')}｜"
        f"问题：{contract.get('core_question', '')}｜"
        f"新增：{contract.get('new_information_required', '')}｜"
        f"引：{_as_list(contract.get('reusable_facts'), 6)}｜"
        f"禁：{_as_list(contract.get('forbidden_repeats'), 6)}｜"
        f"前后：{relation.get('previous', '')} → {relation.get('next', '')}"
    )
    return text[: max_chars - 1].rstrip() + "…" if len(text) > max_chars else text


def _issue(
    issue_type: str,
    *,
    message: str,
    reason: str,
    suggestion: str,
    action: str,
    severity: str = "major",
    must_fix: bool = True,
    **extra: Any,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "issue_type": issue_type,
        "dimension": "fulltext_edit",
        "severity": severity,
        "message": message,
        "reason": reason,
        "suggestion": suggestion,
        "action": action,
        "must_fix": must_fix,
        "forbid_synonym_rewrite": True,
        "preserve_technical_accuracy": True,
    }
    item.update(extra)
    return item


def _fact_repetition_issues(
    article_sections: list[dict],
    *,
    is_project: bool,
    is_deep: bool,
) -> tuple[list[dict], list[dict]]:
    occurrences: dict[str, list[int]] = defaultdict(list)
    for index, section in enumerate(article_sections):
        for token in _tokens(section.get("body") or ""):
            occurrences[token].append(index)
    issues: list[dict] = []
    allowed: list[dict] = []
    seen_tokens: set[str] = set()
    for token, indexes in sorted(occurrences.items(), key=lambda item: (-len(item[1]), item[0])):
        indexes = sorted(set(indexes))
        if len(indexes) < 2 or token in seen_tokens:
            continue
        seen_tokens.add(token)
        titles = [_as_text(article_sections[idx].get("title")) for idx in indexes]
        perf = _is_perf_token(token)
        # 开头钩子 + 正文完整分析是合理复用，即使项目推荐文章也应保留。
        if len(indexes) == 2 and indexes[0] == 0 and not is_deep:
            allowed.append({
                "type": "opening_hook_reuse",
                "token": token,
                "sections": titles,
                "reason": "开头用核心数据作钩子，正文再做完整分析，属于合理重复引用",
            })
            continue
        if len(indexes) >= 3 or (is_project and perf and len(indexes) >= 2):
            issues.append(_issue(
                "repeated_fact_display",
                message=f"同一事实/数据「{token}」在 {len(indexes)} 个章节重复展示：{'、'.join(titles[:4])}",
                reason="同一数据或标识符反复出现，未承担新的分析或判断职责",
                suggestion=(
                    "保留承担完整分析的一处，合并其余重复说明；"
                    "开头钩子如已引用，只在正文补分析口径，不要再重复完整数据"
                ),
                action="merge" if len(indexes) >= 3 else "rewrite",
                severity="major" if perf else "minor",
                must_fix=perf or len(indexes) >= 3,
                token=token,
                sections=titles[:6],
            ))
            continue
        if is_deep and len(indexes) == 2:
            allowed.append({
                "type": "deep_analysis_measurement_context",
                "token": token,
                "sections": titles,
                "reason": "深度分析需要保留测试口径与证据，两处引用不强制删除",
            })
    return issues[:10], allowed[:10]


def _conclusion_repetition_issues(
    repetition_report: dict,
    editorial_report: dict,
    *,
    article_sections: list[dict],
) -> tuple[list[dict], list[dict]]:
    candidates: dict[str, dict] = {}
    for source, items in (
        ("detect_article_repetition", repetition_report.get("repeated_conclusions") or []),
        ("editorial_quality_review", (editorial_report.get("repetition") or {}).get("repeated_conclusions") or []),
    ):
        for item in items:
            if not isinstance(item, dict):
                continue
            conclusion = _as_text(item.get("conclusion"))
            if not conclusion:
                continue
            key = _compact(conclusion)[:80]
            if key not in candidates:
                candidates[key] = {
                    "conclusion": conclusion,
                    "count": int(item.get("count") or 2),
                    "sections": [str(s) for s in (item.get("sections") or []) if str(s)],
                    "source": source,
                }
    issues: list[dict] = []
    allowed: list[dict] = []
    for item in candidates.values():
        conclusion = item["conclusion"]
        if _is_new_synthesis(conclusion) and item["count"] <= 2:
            allowed.append({
                "type": "new_synthesis",
                "conclusion": conclusion[:120],
                "reason": "结尾或后文提供新的判断/建议，不是机械复述",
            })
            continue
        if item["count"] < 2:
            continue
        issues.append(_issue(
            "repeated_conclusion",
            message=f"同一结论在多个章节重复表达（{item['count']} 次）：{conclusion[:70]}",
            reason=f"重复出现在：{'、'.join(item['sections'][:4]) or '多个章节'}",
            suggestion="合并到论证最充分的一处，删除其余重复解释；不要只换同义词或再加一句总结",
            action="merge",
            sections=item["sections"][:6],
            source=item["source"],
        ))
    return issues[:8], allowed[:8]


def _template_issues(editorial_report: dict) -> list[dict]:
    template = editorial_report.get("ai_template_expressions") or {}
    issues: list[dict] = []
    for item in template.get("empty_transitions") or []:
        if not isinstance(item, dict):
            continue
        text = _as_text(item.get("text"))
        issues.append(_issue(
            "empty_transition_paragraph",
            message=f"无信息量过渡段落：{text[:60]}",
            reason="句子只承担过渡作用，没有新事实、判断或证据",
            suggestion="删除该过渡段落，用章节职责中的新问题或新证据直接衔接",
            action="delete",
            severity="minor",
            must_fix=False,
            section=_as_text(item.get("section")),
            excerpt=text[:160],
        ))
    for item in template.get("mechanical_summary_sections") or []:
        if not isinstance(item, dict):
            continue
        text = _as_text(item.get("text"))
        issues.append(_issue(
            "mechanical_section_summary",
            message=f"章节机械使用固定总结句：{text[:60]}",
            reason="多章以相同的总结/升华句式收束，形成拼接感",
            suggestion="删除空泛总结句，结尾改为具体限制、未决问题或新的判断",
            action="delete",
            section=_as_text(item.get("section")),
            excerpt=text[:160],
        ))
    for item in template.get("repeated_opening_patterns") or []:
        if not isinstance(item, dict):
            continue
        pattern = _as_text(item.get("pattern"))
        count = int(item.get("count") or 0)
        if count < 2 or not pattern:
            continue
        issues.append(_issue(
            "repeated_section_transition",
            message=f"章节开头/过渡模板「{pattern}」重复 {count} 次",
            reason="固定过渡句让文章像多个独立章节拼接",
            suggestion="删除重复过渡句，直接按每章唯一职责推进；禁止只替换同义词",
            action="rewrite",
            severity="major" if count >= 3 else "minor",
            must_fix=count >= 3,
            sections=[_as_text(s) for s in (item.get("sections") or [])][:6],
        ))
    return issues[:10]


def _ending_repetition_issues(
    repetition_report: dict,
    article_sections: list[dict],
) -> tuple[list[dict], list[dict]]:
    if not article_sections:
        return [], []
    last = article_sections[-1]
    last_title = _as_text(last.get("title"))
    last_text = _as_text(last.get("body"))
    issues: list[dict] = []
    allowed: list[dict] = []
    prior_tokens: set[str] = set()
    for section in article_sections[:-1]:
        prior_tokens |= _tokens(section.get("body") or "")
    overlap = sorted(_tokens(last_text) & prior_tokens)
    if overlap and not _is_new_synthesis(last_text):
        issues.append(_issue(
            "ending_restates_body",
            message=f"结尾复述正文已有事实/数据：{'、'.join(overlap[:5])}",
            reason="结尾没有提供新的归纳、取舍或下一步建议，只是把正文事实再说一遍",
            suggestion="重写结尾为新的判断、适用边界或下一步动作；若没有新信息则删除复述段",
            action="rewrite",
            severity="major",
            must_fix=True,
            section=last_title,
            tokens=overlap[:8],
        ))
    for pair in repetition_report.get("semantic_duplicates") or []:
        if not isinstance(pair, dict):
            continue
        if last_title not in {_as_text(pair.get("left_section")), _as_text(pair.get("right_section"))}:
            continue
        similarity = float(pair.get("similarity") or 0)
        if _is_new_synthesis(last_text) and similarity < 0.8:
            allowed.append({
                "type": "ending_synthesis",
                "reason": "结尾提供新的归纳或适用判断，允许保留",
            })
            continue
        issues.append(_issue(
            "ending_restates_body",
            message=f"结尾复述正文已有表达（相似度 {similarity:.2f}）：{_as_text(pair.get('right'))[:60]}",
            reason="结尾没有提供新的归纳、取舍或下一步建议",
            suggestion="重写结尾为新的判断/适用边界；若没有新信息，则删除复述段",
            action="rewrite",
            severity="major" if similarity >= 0.72 else "minor",
            must_fix=similarity >= 0.72,
            section=last_title,
        ))
    return issues[:4], allowed[:4]


def build_fulltext_edit_plan(
    content: str,
    *,
    outline_sections: list[dict] | None = None,
    facts: list[dict] | None = None,
    claims: list[dict] | None = None,
    brief: dict | None = None,
    article_type: str = "",
    repetition_report: dict | None = None,
    editorial_report: dict | None = None,
    duplicate_metrics: dict | None = None,
) -> dict[str, Any]:
    """生成全文编辑规划：定位重复、合理复用、合并/删除/重写策略。"""
    text = content or ""
    parsed = parse_article_sections(text)
    article_sections = parsed["sections"]
    enriched_sections, contracts = _derive_section_contracts(outline_sections, facts)
    canonical = normalize_article_type(article_type) if article_type else ""
    is_project = canonical == "project_recommendation"
    is_deep = canonical == "deep_analysis"

    dup_metrics = duplicate_metrics or duplicate_text_metrics(text)
    repetition = repetition_report or detect_article_repetition(
        text, sections=enriched_sections, brief=brief
    )
    editorial = editorial_report or build_editorial_quality_review(
        text,
        sections=enriched_sections,
        brief=brief,
        facts=facts or [],
        claims=claims or [],
        article_type=canonical,
    )

    issues: list[dict] = []
    allowed: list[dict] = []
    fact_issues, fact_allowed = _fact_repetition_issues(
        article_sections, is_project=is_project, is_deep=is_deep
    )
    issues.extend(fact_issues)
    allowed.extend(fact_allowed)
    conclusion_issues, conclusion_allowed = _conclusion_repetition_issues(
        repetition, editorial, article_sections=article_sections
    )
    issues.extend(conclusion_issues)
    allowed.extend(conclusion_allowed)
    issues.extend(_template_issues(editorial))
    ending_issues, ending_allowed = _ending_repetition_issues(repetition, article_sections)
    issues.extend(ending_issues)
    allowed.extend(ending_allowed)

    for item in repetition.get("section_topic_duplicates") or []:
        if not isinstance(item, dict):
            continue
        left, right = _as_text(item.get("left")), _as_text(item.get("right"))
        issues.append(_issue(
            "section_topic_duplicate",
            message=f"章节主题重复：「{left}」与「{right}」承担同一职责",
            reason="两章标题/开篇高度相似，不便读者建立清晰的阅读推进",
            suggestion="合并章节并保留双方独有证据；不要分别重写同一观点",
            action="merge",
            sections=[left, right],
        ))

    seen: set[tuple[str, str]] = set()
    unique_issues: list[dict] = []
    for issue in issues:
        key = (issue.get("issue_type", ""), _compact(issue.get("message", ""))[:80])
        if key in seen:
            continue
        seen.add(key)
        unique_issues.append(issue)
    must_fix = [item for item in unique_issues if item.get("must_fix")]
    actions = {
        "merge_sections": [
            item for item in unique_issues if item.get("action") == "merge"
        ][:8],
        "delete_paragraphs": [
            item for item in unique_issues if item.get("action") == "delete"
        ][:8],
        "rewrite_sections": [
            item for item in unique_issues if item.get("action") == "rewrite"
        ][:8],
        "preserve": allowed[:12],
    }
    profile_note = (
        "项目推荐：优先保留读者最关心的信息，删除低价值技术细节；性能数据只在钩子和分析处各出现一次。"
        if is_project else
        "深度分析：保留必要论证、证据与性能口径；精简只针对重复表达，不删关键证据。"
        if is_deep else
        "通用文章：按章节职责去重，不强制套用项目推荐的精简规则。"
    )
    return {
        "ok": not must_fix,
        "report_type": "fulltext_edit_plan",
        "summary": (
            f"全文编辑规划：{len(unique_issues)} 处重复/模板问题，"
            f"必须修复 {len(must_fix)} 处，合理复用 {len(allowed)} 处"
        ),
        "article_type": canonical,
        "article_type_note": profile_note,
        "section_contracts": contracts,
        "signals": {
            "duplicate_text_metrics": dup_metrics,
            "detect_article_repetition": {
                "ok": repetition.get("ok"),
                "metrics": repetition.get("metrics") or {},
                "issues": list(repetition.get("issues") or [])[:8],
            },
            "editorial_quality": {
                "chapter_repetition_degree": editorial.get("chapter_repetition_degree", 0),
                "information_increment_score": editorial.get("information_increment_score", 0),
                "ai_template_score": (editorial.get("ai_template_expressions") or {}).get("score", 100),
            },
        },
        "allowed_reuse": allowed[:12],
        "issues": unique_issues[:20],
        "must_fix": must_fix[:12],
        "actions": actions,
        "revision_rules": [
            "同一事实/结论重复时优先合并到承担完整分析的一处，删除其余解释",
            "无信息量过渡段落和机械总结句直接删除，不新增总结段落",
            "结尾只允许新的归纳、取舍判断或下一步建议，不复述正文观点",
            "开头钩子引用核心数据后，正文只补分析口径和边界，不重复完整数据",
            "项目推荐主动删除低价值技术细节，深度分析保留必要论证、证据与性能口径",
        ],
    }


def render_fulltext_edit_plan(plan: dict | None, *, limit: int = 12, max_chars: int = 2600) -> str:
    """把全文编辑规划渲染成修订 Prompt 的紧凑文本。"""
    if not isinstance(plan, dict) or not plan:
        return ""
    lines = [
        "【全文编辑规划（写作完成后）】",
        str(plan.get("summary") or ""),
        str(plan.get("article_type_note") or ""),
    ]
    for item in (plan.get("must_fix") or plan.get("issues") or [])[:limit]:
        if not isinstance(item, dict):
            continue
        lines.append(
            f"- [{item.get('action', 'rewrite')}] {item.get('message', '')}"
        )
        if item.get("suggestion"):
            lines.append(f"  修复：{item['suggestion']}")
    for item in (plan.get("allowed_reuse") or [])[:6]:
        if isinstance(item, dict):
            lines.append(f"- [保留] {item.get('reason', '')}")
    lines.append("执行原则：优先合并/删除/重写，不通过增加总结段落消除重复。")
    text = "\n".join(lines)
    return text[: max_chars - 1].rstrip() + "…" if len(text) > max_chars else text


__all__ = [
    "apply_section_edit_contracts",
    "build_fulltext_edit_plan",
    "render_fulltext_edit_plan",
    "render_section_edit_contract",
]
