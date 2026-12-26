"""阶段 8-9：分章节文章写作 → 多任务编辑修订（段落级事实保护）。"""

from __future__ import annotations

import difflib
import re
from typing import Any

from mediaflow.evidence import EvidenceStore
from mediaflow.evidence.ranking import is_source_verified, key_decision_facts, rank_store
from mediaflow.generation.article_types import (
    definition_for,
    render_article_type_guidance,
)
from mediaflow.generation.context import StageInputView
from mediaflow.generation.contracts import Stage, StageFailure
from mediaflow.generation.editorial_engine import (
    SOURCE_QUALIFICATION_POLICY,
    apply_paragraph_edits,
    build_claim_attribution_report,
    build_claim_attributions,
    build_duplicate_viewpoint_report,
    build_revision_diffs,
    claims_from_evidence,
    evaluate_expression_style,
    format_unified_diff,
    refine_source_qualification,
    render_claim_attributions_text,
    render_expression_guidance,
)
from mediaflow.generation.editorial_tasks import (
    task_history_text,
    tasks_for_profile,
)
from mediaflow.generation.fact_ledger import (
    apply_fact_protected_revision,
    build_fact_ledger,
)
from mediaflow.generation.information_allocation import (
    build_information_allocation,
    check_section_information_increment,
    render_increment_reminder,
)
from mediaflow.generation.paragraph_patch import index_paragraphs
from mediaflow.generation.planning_engine import (
    build_section_increment_report,
    render_author_analysis_contract,
    render_local_revision_tasks,
    render_section_increment_report,
)
from mediaflow.generation.profiles import (
    render_author_profile_text,
    render_platform_profile_text,
)
from mediaflow.generation.schemas import (
    ArticleOutline,
    DraftSection,
    DraftSections,
    EditorialBrief,
    EditTaskResult,
    FactLedgerEntry,
    OutlineSection,
    RevisionChange,
    RevisionDiff,
    RevisionFactViolation,
    RevisionReport,
    TaskConfig,
)
from mediaflow.generation.style_resolver import resolve_style, style_prompt_variables
from mediaflow.generation.text import (
    content_hash,
    count_words,
    render_evidence_list,
    render_key_facts,
    render_outline_text,
    render_research_findings,
)
from mediaflow.generation.word_policy import resolve_word_policy
from mediaflow.generation.writing_profiles import (
    profile_checks,
    profile_prompt_text,
    resolve_writing_profile,
)
from mediaflow.markdown.normalizer import normalize_markdown
from mediaflow.quality.engine import remove_internal_ids

_HEADING_RE = re.compile(r"^#{1,6}\s+")
_MARKDOWN_BREAK_CODES = {
    "broken_table",
    "unclosed_code_block",
    "unclosed_extension_block",
    "malformed_markdown",
    "heading_hierarchy",
    "h1_in_body",
    "citation_format",
    "invalid_reference",
}


def _markdown_break_signature(content: str) -> set[tuple[str, str]]:
    """记录修订任务前的 Markdown 结构问题，用来定位哪个修订器破坏了结构。"""
    try:
        from mediaflow.quality.deterministic import analyze_structure_quality

        report = analyze_structure_quality(content or "")
    except Exception:  # noqa: BLE001 观测辅助不阻断编辑修订
        return set()
    return {
        (str(issue.code), str(issue.location or ""))
        for issue in report.issues
        if issue.code in _MARKDOWN_BREAK_CODES and issue.severity == "blocker"
    }


def _introduced_structural_issues(
    before: set[tuple[str, str]], content: str
) -> list[dict[str, str]]:
    try:
        from mediaflow.quality.deterministic import analyze_structure_quality

        report = analyze_structure_quality(content or "")
    except Exception:  # noqa: BLE001
        return []
    out: list[dict[str, str]] = []
    for issue in report.issues:
        if issue.code not in _MARKDOWN_BREAK_CODES or issue.severity != "blocker":
            continue
        key = (str(issue.code), str(issue.location or ""))
        if key in before:
            continue
        out.append(
            {
                "code": issue.code,
                "location": issue.location or "",
                "message": issue.message,
                "severity": issue.severity,
            }
        )
    return out


_H2_RE = re.compile(r"^##\s+.+$", re.MULTILINE)


def _style_variables(inputs: StageInputView, config: TaskConfig) -> dict[str, str]:
    resolution = inputs.get("style_resolution")
    if resolution is None:
        resolution = resolve_style(
            config,
            inputs.author_profile,
            inputs.platform_profile,
            article_type=config.article_type,
        )
    return style_prompt_variables(resolution)


def _strip_leading_heading(content: str, title: str) -> str:
    lines = (content or "").strip().splitlines()
    if lines and _HEADING_RE.match(lines[0].strip()):
        heading = lines[0].strip().lstrip("#").strip()
        if heading == title.strip():
            lines = lines[1:]
            while lines and not lines[0].strip():
                lines = lines[1:]
    return "\n".join(lines).strip()


def _section_word_budget(section: OutlineSection, total_target: int, total_sections: int) -> int:
    if section.estimated_words and section.estimated_words > 0:
        return int(section.estimated_words)
    return max(120, int(total_target / max(1, total_sections)))


def _section_relation(section: OutlineSection | None, position: str) -> str:
    if section is None:
        return "（无）"
    return (
        f"{position}章节：{section.id}《{section.section_title}》"
        f"（角色：{section.section_role}；核心信息：{section.key_message}）"
    )


def _section_context(
    brief: EditorialBrief,
    section: OutlineSection,
) -> str:
    lines = [
        f"文章核心信息：{brief.core_message}",
        f"文章角度：{brief.article_angle}",
        f"本章读者问题：{section.reader_question}",
        f"本章核心观点：{section.core_message or section.key_message}",
        f"本章写作目的：{section.section_goal or section.writing_direction or '完成本章独立任务'}",
        f"本章读者价值：{section.reader_value or brief.reader_payoff}",
        f"本章作者分析：{section.author_analysis or '结合证据给出独立判断，并标明推断性质'}",
        f"本章写作方向：{section.writing_direction or '围绕核心信息完成该章节'}",
    ]
    if section.must_include:
        lines.append("本章必须包含：" + "；".join(section.must_include))
    if section.must_avoid:
        lines.append("本章必须避免：" + "；".join(section.must_avoid))
    if section.previous_section_dependency:
        lines.append(f"前文依赖：{section.previous_section_dependency}")
    if section.research_depth:
        lines.append(f"本章研究深度：{section.research_depth}")
    if section.evidence_coverage and section.evidence_coverage != "sufficient":
        lines.append(
            f"本章证据完整度：{section.evidence_coverage}；结论策略：{section.conclusion_policy or 'hedge'}；"
            f"必需证据类型：{', '.join(section.required_evidence_types) or '未限定'}"
        )
        if section.conclusion_policy == "cannot_confirm":
            lines.append(
                "写作强约束：禁止写出未经证据支持的内部实现、调用流程或性能结论；"
                "证据不足处可明确写「目前无法确认」"
            )
        elif section.conclusion_policy == "attribute_claim":
            lines.append(
                "写作强约束：只能表述为「项目方/README 声称」，不得扩写成已验证实现"
            )
        elif section.conclusion_policy == "hedge":
            lines.append("写作强约束：判断须显式标注为作者推断，只基于已匹配证据")
        if section.unresolved_questions:
            lines.append("未解决研究问题：" + "；".join(section.unresolved_questions[:3]))
    if brief.known_facts:
        lines.append("已知事实：" + "；".join(brief.known_facts[:4]))
    if brief.project_claims:
        lines.append("项目方观点（不得升级为事实）：" + "；".join(brief.project_claims[:4]))
    if brief.author_conclusion:
        lines.append(f"作者结论（全文收束方向）：{brief.author_conclusion}")
    if brief.desired_reader_action:
        lines.append(f"读完后希望读者：{brief.desired_reader_action}")
    if brief.must_avoid:
        lines.append("必须避免：" + "；".join(brief.must_avoid))
    return "\n".join(lines)


def _extract_section_content(payload: dict[str, Any], section_title: str) -> str:
    raw = payload
    sections = payload.get("sections")
    if isinstance(sections, list) and sections:
        candidate = sections[0]
        if isinstance(candidate, dict):
            raw = candidate
    content = (
        raw.get("content")
        or raw.get("body")
        or raw.get("markdown")
        or raw.get("section_content")
        or ""
    )
    return _strip_leading_heading(str(content), str(raw.get("title") or section_title))


_HEADING_TEXT_RE = re.compile(r"^#{1,6}\s*")
_SMALL_TALK_TOKENS = {
    "什么", "怎么", "为什么", "如何", "可以", "一个", "这个", "那个", "我们", "你们",
    "自己", "这些", "那些", "以及", "时候", "如果", "因为", "所以", "但是", "而且",
    "或者", "还有", "就是", "已经", "没有", "需要", "应该", "先给", "值得", "到底",
}


def _title_units(text: str) -> set[str]:
    clean = _HEADING_TEXT_RE.sub("", (text or "").strip())
    units = {
        clean[index : index + 2]
        for index in range(len(clean) - 1)
        if re.fullmatch(r"[\u4e00-\u9fff]{2}", clean[index : index + 2])
    } - _SMALL_TALK_TOKENS
    units.update(
        token.lower()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9_.+-]{1,}", clean)
    )
    return units


def _section_body_after(nodes, index: int) -> str:
    from mediaflow.generation.paragraph_patch import classify_block

    level = 0
    for node in nodes[index : index + 1]:
        _, level = classify_block(node.text)
    body: list[str] = []
    for node in nodes[index + 1 :]:
        kind, node_level = classify_block(node.text)
        if kind == "heading" and node_level <= level:
            break
        body.append(node.text)
    return "\n".join(body)


def guard_heading_rewrites(
    payload: dict[str, Any], content: str, outline: ArticleOutline
) -> tuple[dict[str, Any], list[str]]:
    """拦截会把标题改到别章主题的 rewrite_heading（标题与正文错位的主要来源）。"""
    edits = payload.get("edits")
    if not isinstance(edits, list) or not edits:
        return payload, []
    nodes = index_paragraphs(content)
    by_id = {node.paragraph_id: node for node in nodes}
    plan_titles = [section.section_title for section in outline.sections if section.section_title]
    kept: list[Any] = []
    notes: list[str] = []
    for raw in edits:
        if not isinstance(raw, dict):
            kept.append(raw)
            continue
        operation = str(raw.get("operation") or raw.get("action") or "").strip().lower()
        if operation not in {"rewrite_heading", "update_heading"}:
            kept.append(raw)
            continue
        paragraph_id = str(raw.get("paragraph_id") or raw.get("id") or "").strip()
        node = by_id.get(paragraph_id)
        after = str(raw.get("after") or raw.get("revised_text") or "").strip()
        if node is None or not after:
            kept.append(raw)
            continue
        index = next((i for i, item in enumerate(nodes) if item.paragraph_id == paragraph_id), -1)
        body = _section_body_after(nodes, index) if index >= 0 else ""
        new_units = _title_units(after)
        body_lower = body.lower()
        shares_body = any(unit in body_lower for unit in new_units) if new_units else True
        old_units = _title_units(node.text)
        old_overlap = bool(new_units & old_units)
        other_plan_hit = any(
            title not in node.text
            and title != after.strip()
            and difflib.SequenceMatcher(
                None, _HEADING_TEXT_RE.sub("", after), title
            ).ratio()
            >= 0.8
            for title in plan_titles
        )
        if other_plan_hit or (not shares_body and not old_overlap):
            notes.append(
                f"标题改写被拦截：{_HEADING_TEXT_RE.sub('', node.text)[:24]} → "
                f"{_HEADING_TEXT_RE.sub('', after)[:24]}（与本节正文不匹配）"
            )
            continue
        kept.append(raw)
    if len(kept) == len(edits):
        return payload, notes
    return {**payload, "edits": kept}, notes
_H2_LINE_RE = re.compile(r"^##(?!#)\s+", re.MULTILINE)
_META_SENTENCE_RE = re.compile(
    r"^(上一章|下一章|这一章|本章|本节|前文|后文|接下来|往下看|往下|我们往下|"
    r"具体细节我会|我会在下一章|我会放到下一章|值得继续读|本文想|本文会)"
)


def demote_section_headings(text: str) -> str:
    """章节正文里只允许 H3 小节：把模型误写的 ## 降级为 ###。"""
    return _H2_LINE_RE.sub("### ", text or "")


def strip_meta_narration(text: str) -> str:
    """删除结构说明式句子（上一章/下一章/我会放到下一章讲…），保留内容承接。"""
    blocks = re.split(r"\n\s*\n+", text or "")
    cleaned_blocks: list[str] = []
    for block in blocks:
        stripped = block.strip()
        if not stripped or stripped.startswith(("#", "```", ":::", "|", ">", "-", "*")):
            cleaned_blocks.append(block)
            continue
        sentences = re.split(r"(?<=[。！？])", stripped)
        kept = [
            sentence
            for sentence in sentences
            if sentence.strip()
            and not (
                _META_SENTENCE_RE.match(sentence.strip())
                and not re.search(r"\d", sentence)
                and len(sentence.strip()) <= 90
            )
        ]
        cleaned_blocks.append("".join(kept))
    return "\n\n".join(block for block in cleaned_blocks if block.strip())


class ArticleDraftingStage(Stage):
    key = "article_drafting"
    label = "文章写作"
    reads = (
        "task_config",
        "author_profile",
        "platform_profile",
        "style_resolution",
        "evidence_store",
        "research_report",
        "editorial_brief",
        "article_outline",
    )
    writes = "draft_sections"
    output_model = DraftSections
    quality_conditions = (
        "每个大纲章节都产出非空正文",
        "正文可按章节组装并带事实账本",
    )
    accepted_warnings = ("单章篇幅低于预算", "章节证据引用为空但有研究结论")
    failure_conditions = ("某章节正文为空", "章节正文无法解析或组装", "模型调用失败")
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> DraftSections:
        config: TaskConfig = inputs.task_config
        store: EvidenceStore = inputs.evidence_store
        brief: EditorialBrief = inputs.editorial_brief
        outline: ArticleOutline = inputs.article_outline
        sections: list[DraftSection] = []
        total_sections = len(outline.sections)
        word_policy = resolve_word_policy(config)
        writing_profile = resolve_writing_profile(config)
        evidence_claims = claims_from_evidence(store)
        evidence_claim_text = render_claim_attributions_text(evidence_claims)
        expression_guidance = render_expression_guidance(
            config.article_type.value, config.platform
        )
        key_facts_text = render_key_facts(store, limit=6, chars=160)
        allocation = build_information_allocation(outline, brief)
        written_contents: dict[str, str] = {}
        increment_findings: list[dict[str, object]] = []
        for index, outline_section in enumerate(outline.sections):
            word_budget = word_policy.section_budget(
                _section_word_budget(
                    outline_section, config.target_words, total_sections
                )
            )
            previous_section = (
                outline.sections[index - 1] if index > 0 else None
            )
            next_section = (
                outline.sections[index + 1] if index + 1 < total_sections else None
            )
            section_evidence_ids = list(outline_section.evidence_ids)
            section_id = outline_section.section_id or outline_section.id
            writing_goal = (
                outline_section.writing_direction
                or f"完成 {outline_section.section_role} 章节的写作目标：{outline_section.key_message}"
            )
            payload, _ = await runtime.complete_json(
                "gen_article_drafting",
                {
                    "article_type_text": render_article_type_guidance(
                    config.article_type, word_policy=resolve_word_policy(config)
                ),
                    "article_type_key": config.article_type.value,
                    "platform": config.platform,
                    "target_audience": config.target_audience or brief.target_reader,
                    "content_goal": config.content_goal or brief.desired_reader_action,
                    "tone": config.tone or "（未指定，遵循作者档案）",
                    "custom_instruction": config.custom_instruction or "（无额外要求）",
                    "target_words": config.target_words,
                    "word_guidance": word_policy.guidance(),
                    "writing_profile_text": profile_prompt_text(writing_profile),
                    "word_budget_text": word_policy.section_guidance(word_budget),
                    "forbidden_content_text": "；".join(
                        definition_for(config.article_type).forbidden_content
                    ),
                    "epistemic_contract_text": render_author_analysis_contract(
                        config.article_type
                    ),
                    "author_profile_text": render_author_profile_text(inputs.author_profile),
                    "platform_profile_text": render_platform_profile_text(
                        inputs.platform_profile
                    ),
                    **_style_variables(inputs, config),
                    "editorial_brief": brief.model_dump(mode="json"),
                    "outline": outline.model_dump(mode="json"),
                    "outline_text": render_outline_text(outline),
                    "research_findings": render_research_findings(
                        inputs.research_report, include_claims=False
                    ),
                    # 单章生成所需显式上下文
                    "section_id": outline_section.id,
                    "section_index": outline_section.index,
                    "section_title": outline_section.section_title,
                    "section_role": outline_section.section_role,
                    "writing_goal": writing_goal,
                    "section_target_reader": brief.target_reader
                    or config.target_audience,
                    "key_message": outline_section.key_message,
                    "core_message": outline_section.core_message or outline_section.key_message,
                    "section_goal": outline_section.section_goal or writing_goal,
                    "reader_value": outline_section.reader_value or brief.reader_payoff,
                    "author_analysis": outline_section.author_analysis,
                    "must_include_text": "；".join(outline_section.must_include) or "（无）",
                    "must_avoid_text": "；".join(outline_section.must_avoid) or "（无）",
                    "previous_section_dependency": outline_section.previous_section_dependency,
                    "expected_word_budget": outline_section.expected_word_budget or word_budget,
                    "reader_question": outline_section.reader_question,
                    "evidence_ids": section_evidence_ids,
                    "evidence_ids_text": "、".join(section_evidence_ids) or "（无可用证据 ID）",
                    "word_budget": word_budget,
                    "section_context": _section_context(brief, outline_section),
                    "information_allocation_text": allocation.render(),
                    "section_information_allocation_text": allocation.render_for_section(
                        section_id
                    ),
                    "section_increment_reminder": render_increment_reminder(
                        increment_findings
                    ),
                    "previous_section": _section_relation(previous_section, "前一"),
                    "next_section": _section_relation(next_section, "后一"),
                    "section_outline": outline_section.model_dump(mode="json"),
                    "evidence_list": render_evidence_list(
                        store,
                        evidence_ids=section_evidence_ids,
                        limit=30,
                        excerpt_chars=420,
                    ),
                    "key_facts_text": key_facts_text,
                    "claim_attributions": [
                        item.model_dump(mode="json") for item in evidence_claims
                    ],
                    "claim_attribution_text": evidence_claim_text,
                    "source_qualification_policy": SOURCE_QUALIFICATION_POLICY,
                    "expression_guidance": expression_guidance,
                },
            )
            content = normalize_markdown(
                remove_internal_ids(
                    strip_meta_narration(
                        demote_section_headings(
                            _extract_section_content(
                                payload, outline_section.section_title
                            )
                        )
                    )
                )
            ).normalized
            if not content.strip():
                raise StageFailure(
                    "invalid_draft",
                    f"章节 {outline_section.id}（{outline_section.section_title}）正文为空",
                )
            finding = check_section_information_increment(
                outline_section,
                content,
                allocation=allocation,
                previous_contents=written_contents,
                later_sections=outline.sections[index + 1 :],
            )
            increment_findings.append(finding)
            written_contents[section_id] = content.strip()
            sections.append(
                DraftSection(
                    id=outline_section.id,
                    index=outline_section.index,
                    title=outline_section.section_title,
                    content=content.strip(),
                    evidence_ids=section_evidence_ids,
                    word_count=count_words(
                        f"{outline_section.section_title}\n{content.strip()}"
                    ),
                    section_role=outline_section.section_role,
                    writing_goal=writing_goal,
                    target_reader=brief.target_reader or config.target_audience,
                    key_message=outline_section.key_message,
                    core_message=outline_section.core_message or outline_section.key_message,
                    section_goal=outline_section.section_goal or writing_goal,
                    reader_value=outline_section.reader_value or brief.reader_payoff,
                    author_analysis=outline_section.author_analysis,
                    previous_section_dependency=outline_section.previous_section_dependency,
                    word_budget=word_budget,
                    expected_word_budget=(
                        outline_section.expected_word_budget or word_budget
                    ),
                    context=_section_context(brief, outline_section),
                    previous_section=_section_relation(previous_section, "前一"),
                    next_section=_section_relation(next_section, "后一"),
                )
            )
        ledger: list[FactLedgerEntry] = build_fact_ledger(sections, store)
        fact_ids_by_section: dict[str, list[str]] = {}
        for entry in ledger:
            fact_ids_by_section.setdefault(entry.section_id, []).append(entry.fact_id)
        sections = [
            section.model_copy(
                update={"fact_ids": fact_ids_by_section.get(section.id, [])}
            )
            for section in sections
        ]
        assembled = normalize_markdown(
            "\n\n".join(
                f"## {section.title}\n\n{section.content}" for section in sections
            )
        ).normalized
        claim_report = build_claim_attribution_report(assembled, store, sections=sections)
        increment_report = build_section_increment_report(sections, outline, ledger=ledger)
        return DraftSections(
            sections=sections,
            content=assembled,
            word_count=count_words(assembled),
            fact_ledger=ledger,
            claim_attributions=claim_report.claims,
            claim_attribution_report=claim_report,
            increment_report=increment_report,
            information_allocation=allocation.to_dict(),
            information_increment_findings=increment_findings,
        )


def _parse_changes(
    payload: dict[str, Any],
    *,
    task: dict[str, str],
    accepted: bool = True,
) -> list[RevisionChange]:
    raw_changes = payload.get("changes")
    changes: list[RevisionChange] = []
    if isinstance(raw_changes, list):
        for raw in raw_changes[:24]:
            if isinstance(raw, str):
                changes.append(
                    RevisionChange(
                        task=task["key"],
                        range="全文",
                        description=raw[:240],
                        reason="",
                        accepted=accepted,
                    )
                )
                continue
            if not isinstance(raw, dict):
                continue
            description = str(
                raw.get("description") or raw.get("change") or raw.get("summary") or ""
            ).strip()
            if not description:
                continue
            change_range = str(
                raw.get("range")
                or raw.get("scope")
                or raw.get("location")
                or raw.get("paragraph")
                or "全文"
            ).strip()
            reason = str(raw.get("reason") or raw.get("why") or "").strip()
            if not reason:
                reason = f"按「{task['label']}」任务要求修改"
            before_text = str(
                raw.get("before") or raw.get("original_text") or raw.get("original") or ""
            )
            after_text = str(
                raw.get("after") or raw.get("revised_text") or raw.get("revised") or ""
            )
            changes.append(
                RevisionChange(
                    task=task["key"],
                    location=str(raw.get("location") or change_range)[:160],
                    range=change_range[:160],
                    description=description[:300],
                    reason=reason[:300],
                    accepted=accepted,
                    paragraph_index=(
                        int(raw.get("paragraph_index") or 0)
                        if isinstance(raw.get("paragraph_index"), (int, str))
                        and str(raw.get("paragraph_index") or "0").isdigit()
                        else 0
                    ),
                    before=before_text[:2000],
                    after=after_text[:2000],
                    diff=str(raw.get("diff") or raw.get("unified_diff") or "")[:4000],
                )
            )
    return changes




_SCAFFOLD_PREFIX_RE = re.compile(r"^([\u4e00-\u9fff]{2,10})[：:]")
_SOURCE_TAG_RE = re.compile(r"[（(](?:采样)?源码(?:显示|可见)[)）]")
# 模型会换着说法挂来源：全部归入同一个「来源开头」桶，全篇只保留前两次
_ATTRIBUTION_RE = re.compile(
    r"^(?:"
    r"源码(?:显示|可见|里能看到|里显示|里写着|里也显示|里提到)?"
    r"|从源码(?:看|里看)?"
    r"|项目方文档(?:明确)?(?:说明|提到|写着)?"
    r"|项目\s*README(?:\s*(?:还提到|提到|介绍|给出的数据|显示|写着))?"
    r"|README\s*(?:里写着|里提到|里显示|介绍|提到)"
    r"|从实现(?:看|上)?"
    r")[，,:：]\s*"
)
_ATTRIBUTION_KEEP = 2
_CAVEAT_RE = re.compile(
    r"(没有|缺少|尚无)[^。！？]{0,16}(性能对比|基准|兼容性(?:测试|验证)|实测数据)"
    r"|不是独立(?:实测|验证)(?:结论)?"
    r"|并非[^。！？]{0,8}(实测|实测结论)"
    r"|不能外推成[^。！？]{0,16}"
)
_CAVEAT_KEEP = 1


def _merge_caveats(text: str) -> str:
    """同一类免责/口径说明重复出现时，只留信息最完整的一条。"""
    paragraphs = re.split(r"\n\s*\n+", text)
    kept_paragraphs: list[str] = []
    seen_caveat = False
    for paragraph in paragraphs:
        if not _CAVEAT_RE.search(paragraph) or paragraph.lstrip().startswith(("#", "```")):
            kept_paragraphs.append(paragraph)
            continue
        if seen_caveat:
            sentences = re.split(r"(?<=[。！？])", paragraph)
            remaining = [item for item in sentences if item.strip() and not _CAVEAT_RE.search(item)]
            rest = "".join(remaining).strip()
            if rest:
                kept_paragraphs.append(rest)
            continue
        seen_caveat = True
        kept_paragraphs.append(paragraph)
    return "\n\n".join(item for item in kept_paragraphs if item.strip() or item == "")


def _normalize_quick_take(raw: str) -> str:
    """轻量推荐确定性清理：统一 H2、去元叙述/内部 ID/重复脚手架，收口来源开头与免责，去重并拆长段。"""
    from mediaflow.markdown.normalizer import (
        dedupe_paragraphs,
        normalize_chinese_punctuation,
        split_long_paragraphs,
        strip_inline_reference_lines,
        strip_paragraph_end_punctuation,
        wrap_tech_terms,
    )

    text = normalize_markdown(strip_meta_narration(raw)).normalized
    text = normalize_markdown(remove_internal_ids(text)).normalized
    text = "\n".join(
        line.replace("**", "", 1) if line.count("**") % 2 == 1 and "**" in line else line
        for line in text.splitlines()
    )
    text = strip_inline_reference_lines(text)
    seen_prefixes: set[str] = set()
    attribution_count = 0
    cleaned_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        match = _SCAFFOLD_PREFIX_RE.match(stripped)
        if match and not stripped.startswith(("#", ">", "|", "-", "*", "`")):
            prefix = match.group(1)
            if prefix in seen_prefixes:
                stripped = stripped[match.end() :].strip()
            else:
                seen_prefixes.add(prefix)
        attribution = _ATTRIBUTION_RE.match(stripped)
        if attribution and not stripped.startswith(("#", ">", "|", "-", "*", "`")):
            attribution_count += 1
            if attribution_count > _ATTRIBUTION_KEEP:
                stripped = stripped[attribution.end() :].strip()
        cleaned_lines.append(stripped if stripped else line)
    text = "\n".join(cleaned_lines)
    if len(_SOURCE_TAG_RE.findall(text)) > 1:
        seen = False

        def _keep_first(match: re.Match[str]) -> str:
            nonlocal seen
            if seen:
                return ""
            seen = True
            return match.group(0)

        text = _SOURCE_TAG_RE.sub(_keep_first, text)
    text = _merge_caveats(text)
    text = _drop_prefix_duplicate_leads(text)
    text = dedupe_paragraphs(text)
    text = split_long_paragraphs(text, max_chars=130)
    text = normalize_chinese_punctuation(text)
    text = strip_paragraph_end_punctuation(text)
    text = _wrap_terms_by_line(text, wrap_tech_terms)
    text = _strip_heading_code(text)
    text = _merge_split_bold(text)
    text = _merge_bare_leads(text)
    text = _dedupe_repeated_sentences(text)
    return text


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?])")


def _strip_heading_code(text: str) -> str:
    """标题行去掉模型自己加上的反引号/加粗标记，标题里不放代码样式。"""
    lines: list[str] = []
    for line in (text or "").splitlines():
        if line.lstrip().startswith("#"):
            line = line.replace("`", "").replace("**", "")
        lines.append(line)
    return "\n".join(lines)


def _dedupe_repeated_sentences(text: str) -> str:
    """同一句事实性句子在全文只保留首次出现（跨小节重复的数字、文件路径等会被删掉）。"""
    blocks = [block.strip() for block in re.split(r"\n\s*\n+", text or "") if block.strip()]
    kept: list[str] = []
    seen: set[str] = set()
    for block in blocks:
        if block.startswith(("#", ">", "![", "```", "|", "-", "*")):
            kept.append(block)
            continue
        if "\n" in block:
            kept.append(block)
            continue
        sentences = [item for item in _SENTENCE_SPLIT_RE.split(block) if item.strip()]
        kept_sentences: list[str] = []
        for sentence in sentences:
            key = re.sub(r"[\s`*，。！？、；：:,.!?]", "", sentence)
            if len(key) >= 12 and key in seen:
                continue
            if len(key) >= 12:
                seen.add(key)
            kept_sentences.append(sentence)
        remaining = "".join(kept_sentences).strip()
        if remaining:
            kept.append(remaining)
    return "\n\n".join(kept)


_BARE_LEAD_BLOCKLIST = ("#", ">", "!", "-", "*", "|", "`", "```")


def _merge_split_bold(text: str) -> str:
    """加粗引导句被拆成两段（"**小标题" + "** 正文"）时重新合回一段。"""
    blocks = [block.strip() for block in re.split(r"\n\s*\n+", text or "") if block.strip()]
    merged: list[str] = []
    for block in blocks:
        if (
            merged
            and block.startswith("** ")
            and merged[-1].startswith("**")
            and merged[-1].count("**") % 2 == 1
        ):
            merged[-1] = f"{merged[-1]}** {block[3:].strip()}"
            continue
        merged.append(block)
    return "\n\n".join(merged)


def _drop_prefix_duplicate_leads(text: str) -> str:
    """短裸标题与下一段开头重复（模型把同一句先单列一行又加粗写一遍）时删掉孤立那行。"""
    blocks = [block.strip() for block in re.split(r"\n\s*\n+", text or "") if block.strip()]
    kept: list[str] = []
    for index, block in enumerate(blocks):
        if (
            len(block) <= 20
            and "\n" not in block
            and not re.search(r"[。！？：:；，、]", block)
            and not block.startswith(_BARE_LEAD_BLOCKLIST)
            and index + 1 < len(blocks)
        ):
            following = re.sub(r"[*。！？：:；，、\s]", "", blocks[index + 1])
            if following.startswith(re.sub(r"[*。！？：:；，、\s]", "", block)):
                continue
        kept.append(block)
    return "\n\n".join(kept)


def _merge_bare_leads(text: str) -> str:
    """把模型断开的裸短语小标题并入下一段，并去掉残留首行空格/重复段。"""
    blocks = [block.strip() for block in re.split(r"\n\s*\n+", text or "") if block.strip()]
    merged: list[str] = []
    pending = ""
    for block in blocks:
        if block.startswith(_BARE_LEAD_BLOCKLIST):
            if pending:
                merged.append(pending)
                pending = ""
            merged.append(block)
            continue
        if (
            len(block) <= 18
            and "\n" not in block
            and not re.search(r"[。！？：:；，、]", block)
            and not pending
        ):
            pending = block
            continue
        merged.append(f"{pending}：{block}" if pending else block)
        pending = ""
    if pending:
        merged.append(pending)
    result = "\n\n".join(merged)
    return re.sub(r"\n{3,}", "\n\n", result)


def _wrap_terms_by_line(text: str, wrap: Any) -> str:
    """术语包反引号：跳过标题行（标题里不放代码样式）。"""
    lines = text.split("\n")
    wrapped: list[str] = []
    in_fence = False
    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
            wrapped.append(line)
            continue
        if in_fence or line.lstrip().startswith("#") or line.lstrip().startswith("!["):
            wrapped.append(line)
            continue
        wrapped.append(wrap(line))
    return "\n".join(wrapped)


_NUMBER_TOKEN_RE = re.compile(r"\d+(?:\.\d+)*")


def _quick_take_invented_numbers(
    source_text: str, rewritten: str, ledger: list[FactLedgerEntry]
) -> list[str]:
    """重写后新出现的数字（素材与 Fact Ledger 都没有）视为编造。"""
    allowed = set(_NUMBER_TOKEN_RE.findall(source_text or ""))
    for fact in ledger:
        allowed.update(fact.numbers or [])
        allowed.update(_NUMBER_TOKEN_RE.findall(fact.original_claim or ""))
    return sorted(set(_NUMBER_TOKEN_RE.findall(rewritten or "")) - allowed)


def _quick_take_missing_facts(
    rewritten: str, ledger: list[FactLedgerEntry]
) -> list[str]:
    """关键事实里的数字一个都没保留下来的条目，供人工确认。"""
    present = set(_NUMBER_TOKEN_RE.findall(rewritten or ""))
    missing: list[str] = []
    for fact in ledger:
        numbers = set(fact.numbers or []) or set(
            _NUMBER_TOKEN_RE.findall(fact.original_claim or "")
        )
        if numbers and not numbers & present:
            missing.append(fact.fact_id or fact.original_claim[:30])
    return missing


def _quick_take_style_problems(text: str) -> list[str]:
    """结构与表达硬伤：机械编号亮点、首段以承接词开头。"""
    problems: list[str] = []
    if re.search(r"(?:^|\n)\s*(?:第[一二三123]个亮点|首先[，,]|其次[，,]|最后[，,])", text):
        problems.append("使用了“第一个亮点/首先/其次”这类机械编号")
    blocks = [block.strip() for block in re.split(r"\n\s*\n+", text or "") if block.strip()]
    first_para = next(
        (
            block
            for block in blocks
            if not block.startswith(("#", ">", "![", "```", "|", "-", "*"))
            and not re.fullmatch(r"第[一二三四五六七八九十\d]+步.*", block, flags=re.S)
        ),
        "",
    )
    if re.match(r"^(于是|所以|因此|但是|但|然而|而且)\b|^(于是|所以|因此|但是|但|然而|而且)", first_para):
        problems.append("开头第一段以承接词（于是/但是/所以）起句，缺少上文钩子场景，必须改写成完整场景")
    body = (text or "").split("## 参考来源")[0]
    tokens = {
        token
        for token in re.findall(r"(?<![.\d])\d{2,}(?![.\d])", body)
    }
    overused = sorted(token for token in tokens if body.count(token) > 5)
    if overused:
        problems.append(
            "以下证据/数字在正文被反复提及超过 5 次，每个只在最相关的一节展开，其余小节删掉复述："
            + "、".join(overused[:8])
        )
    audit_terms = ("口径", "可核对", "验证清单", "项目方声称", "不能外推", "证据显示", "证据链")
    hits = {term: body.count(term) for term in audit_terms if body.count(term) > 0}
    if sum(hits.values()) > 2:
        problems.append(
            "文章写成了证据审计报告，删除这些审计腔词，改成直接说结论与做法："
            + "、".join(f"{term}×{count}" for term, count in hits.items())
        )
    return problems


def _quick_take_within_contract(
    text: str, zh_chars: int, headings: list[str], profile: Any
) -> bool:
    """轻量推荐输出是否满足形态契约：只需 4-7 个不重复的 H2；字数由用户决定，不设区间。"""
    _ = (text, zh_chars, profile)
    return 4 <= len(headings) <= 7 and len(set(headings)) == len(headings)


def _quick_take_positioning_problems(project_positioning: str, content: str) -> list[str]:
    """通用定位一致性自检：约束只从本次素材的官方定位动态派生，不绑定任何具体项目。"""
    problems: list[str] = []
    position = project_positioning or ""
    subject_match = re.search(r"项目名称：([^\n]+)", position)
    subject = (subject_match.group(1) if subject_match else "").strip()
    # 官方定位首行可能带别名/副标题，取最前面的主名称
    if subject:
        subject = re.split(r"[（(—\-|:：/]", subject, maxsplit=1)[0].strip()
    if len(subject) >= 2 and subject not in content:
        problems.append(f"正文未点名文章对象「{subject}」，请在痛点或「它是什么」一节自然点名")
    if re.search(r"benchmark|基准|性能对比|release notes|发布页", position, re.I) and re.search(
        r"没有性能(?:对比|基准|数据)|无性能(?:对比|基准)|缺少性能(?:对比|基准)", content
    ):
        problems.append(
            "官方材料提供性能/基准入口，禁止断言「没有性能对比/基准」，"
            "应指向原始发布页或按素材实际口径陈述"
        )
    return problems


async def _run_quick_take_rewrite(
    *,
    inputs: StageInputView,
    runtime: Any,
    config: TaskConfig,
    draft: DraftSections,
    outline: ArticleOutline,
    brief: EditorialBrief,
    store: EvidenceStore,
    ledger: list[FactLedgerEntry],
    current_content: str,
    current_title: str,
) -> RevisionReport | None:
    """轻量推荐：整篇一次重写成短文（篇幅不限，只校验结构与数字）；不合规时返回 None 回退。"""
    profile = resolve_writing_profile(config)
    evidence_ids: list[str] = []
    for section in draft.sections:
        for evidence_id in section.evidence_ids:
            if evidence_id not in evidence_ids:
                evidence_ids.append(evidence_id)
    # 决策事实（渠道、排除项、覆盖率、成本、安装命令）无论大纲是否引用都要进入重写视野
    key_fact_items = key_decision_facts(store, limit=8)
    for item in key_fact_items:
        if item.evidence_id not in evidence_ids:
            evidence_ids.append(item.evidence_id)
    # 重写视野保底纳入源码验证证据，避免证据清单被 README 声明占满
    source_verified_in_scope = sum(
        1 for item in store.items if item.evidence_id in evidence_ids and is_source_verified(item)
    )
    if source_verified_in_scope < 4:
        for item in rank_store(store, limit=24, min_source_verified=4):
            if is_source_verified(item) and item.evidence_id not in evidence_ids:
                evidence_ids.append(item.evidence_id)
                source_verified_in_scope += 1
                if source_verified_in_scope >= 4:
                    break
    positioning_items = [
        item
        for item in store.items
        if "positioning" in (getattr(item, "tags", None) or ())
    ]
    project_positioning = "\n".join(item.content for item in positioning_items).strip()
    evidence_list_text = render_evidence_list(
        store, evidence_ids=evidence_ids or None, limit=40, excerpt_chars=280
    )
    key_facts_text = render_key_facts(store, limit=8, chars=170)
    variables = {
        "writing_profile_text": profile_prompt_text(profile),
        "project_positioning": project_positioning or "（素材未提供官方定位）",
        "target_audience": config.target_audience or brief.target_reader,
        "article_type_text": render_article_type_guidance(
            config.article_type, word_policy=resolve_word_policy(config)
        ),
        "word_guidance": resolve_word_policy(config).guidance(),
        "length_correction": "",
        "draft_content": current_content,
        "section_titles": "、".join(
            section.section_title for section in outline.sections if section.section_title
        ),
        "evidence_list": evidence_list_text,
        "key_facts_text": key_facts_text,
        "editorial_brief": brief.model_dump(mode="json"),
        "author_profile_text": render_author_profile_text(inputs.author_profile),
        "platform_profile_text": render_platform_profile_text(inputs.platform_profile),
        "expression_guidance": render_expression_guidance(
            config.article_type.value, config.platform
        ),
    }
    draft_content = normalize_markdown(remove_internal_ids(current_content)).normalized
    variables["draft_content"] = draft_content
    cleaned, zh_chars, headings = "", 0, []
    payload: dict[str, Any] = {}
    correction = ""
    for attempt in range(5):
        variables["length_correction"] = correction
        try:
            payload, _ = await runtime.complete_json("gen_quick_take_rewrite", variables)
        except StageFailure:
            return None
        raw = str(payload.get("content") or "").strip()
        if not raw:
            return None
        cleaned = _normalize_quick_take(raw)
        headings = re.findall(r"^##\s+(.+)$", cleaned, re.MULTILINE)
        zh_chars = len(re.findall(r"[\u4e00-\u9fff]", cleaned))
        problems: list[str] = []
        if not _quick_take_within_contract(cleaned, zh_chars, headings, profile):
            problems.append(
                f"正文只有 {len(headings)} 个小节（其中 {len(set(headings))} 个不重复），"
                "必须是 4-7 个不重复的 ## 小节"
            )
        invented = _quick_take_invented_numbers(
            f"{draft_content}\n{project_positioning}\n{key_facts_text}\n{evidence_list_text}",
            cleaned,
            ledger,
        )
        if invented:
            problems.append("出现了素材里没有的数字：" + "、".join(invented[:8]))
        problems.extend(_quick_take_style_problems(cleaned))
        if project_positioning:
            problems.extend(_quick_take_positioning_problems(project_positioning, cleaned))
        candidate_title = str(payload.get("title") or "").strip()
        if re.search(r"(没有|无).*(数据|基准)|还值得.*吗", candidate_title):
            problems.append("标题是审计式问句（没有数据/还值得吗），请改成点出读者痛点或收益的陈述句")
        if re.match(r"^(我的判断|判断|结论|总结|复盘)\s*[：:]", candidate_title):
            problems.append("标题不要以「我的判断/结论」这类栏目词开头，直接写吸引人的主题")
        if profile.max_source_qualifiers:
            qualifier_count = len(
                re.findall(
                    r"项目方(?:声称|文档)|项目\s*README\s*(?:还提到|提到|介绍|显示|写着)|"
                    r"README\s*(?:还提到|里写着|里提到)|源码显示|从源码看|源码里能看到|【推断】",
                    cleaned,
                )
            )
            if qualifier_count > profile.max_source_qualifiers:
                problems.append(
                    f"来源限定出现 {qualifier_count} 次，{profile.label}要求不超过 "
                    f"{profile.max_source_qualifiers} 次（首次与文末各一次为宜）"
                )
        if not problems:
            break
        correction = "上一版存在以下问题，请修正后整篇重写：" + "；".join(problems) + "。"
        if attempt >= 2:
            correction += (
                "这是最后一次整篇重写机会：必须输出 4-7 个不重复的 ## 小节，"
                "正文只写素材中真实存在的事实与命令，不再使用审计腔词或机械来源限定，"
                "禁止退回逐段修补或输出多层级 ### 罗列。"
            )
    else:
        return None
    if _quick_take_invented_numbers(
        f"{draft_content}\n{project_positioning}\n{key_facts_text}\n{evidence_list_text}",
        cleaned,
        ledger,
    ):
        return None

    final = normalize_markdown(remove_internal_ids(cleaned)).normalized
    missing_facts = _quick_take_missing_facts(final, ledger)
    title = str(payload.get("title") or "").strip()[:160] or current_title
    reason = "整篇重写为轻量推荐：钩子、数字、上手步骤与判断"
    diffs = build_revision_diffs(
        current_content, final, task="quick_take_rewrite", reason=reason
    )
    change = RevisionChange(
        task="quick_take_rewrite",
        range="全文",
        location="全文",
        description=f"重写为 {zh_chars} 字轻量推荐文（{len(headings)} 个小节）",
        reason=reason,
        accepted=True,
    )
    notes: list[str] = [f"轻量推荐重写完成：{zh_chars} 字、{len(headings)} 个小节"]

    if missing_facts:
        notes.append(
            f"{len(missing_facts)} 个关键事实未在短文里保留，已记录供人工确认"
        )
    task_result = EditTaskResult(
        task="quick_take_rewrite",
        label="轻量推荐重写",
        status="partial" if missing_facts else "success",
        changes=[change],
        notes=notes,
        before_hash=content_hash(current_content),
        after_hash=content_hash(final),
    )
    claim_report = build_claim_attribution_report(final, store, sections=draft.sections)
    duplicates = build_duplicate_viewpoint_report(final)
    expression = evaluate_expression_style(
        final,
        article_type=config.article_type.value,
        platform=config.platform,
        author_profile=inputs.author_profile,
        target_audience=config.target_audience or brief.target_reader,
    )
    return RevisionReport(
        content=final,
        title=title,
        changes=[change],
        word_count=count_words(final),
        notes=notes,
        fact_ledger=ledger,
        task_results=[task_result],
        failed_changes=[],
        revision_diffs=diffs,
        diffs=diffs,
        claim_attributions=claim_report.claims,
        claim_attribution_report=claim_report,
        duplicate_report=duplicates,
        duplicate_viewpoints=duplicates,
        expression_evaluation=expression,
        increment_report=getattr(draft, "increment_report", None),
    )

class EditorialRevisionStage(Stage):
    """把编辑拆成 7 个独立任务，每个任务独立调用并只保护事实信号。"""

    key = "editorial_revision"
    label = "编辑修订"
    reads = (
        "task_config",
        "author_profile",
        "platform_profile",
        "style_resolution",
        "evidence_store",
        "editorial_brief",
        "article_outline",
        "draft_sections",
    )
    writes = "revision_report"
    output_model = RevisionReport
    quality_conditions = (
        "修订后正文非空且保留事实账本",
        "事实保护回退只影响被破坏的段落",
    )
    accepted_warnings = (
        "单个编辑任务失败时保留其他任务结果",
        "局部段落编辑无法应用被跳过",
        "事实保护回退部分段落",
    )
    failure_conditions = (
        "修订结果正文为空",
        "全部编辑任务失败导致修订未应用",
        "修订产物不符合 RevisionReport Schema",
    )
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> RevisionReport:
        config: TaskConfig = inputs.task_config
        draft: DraftSections = inputs.draft_sections
        brief: EditorialBrief = inputs.editorial_brief
        outline: ArticleOutline = inputs.article_outline
        store: EvidenceStore = inputs.evidence_store
        ledger = list(draft.fact_ledger)
        if not ledger:
            ledger = build_fact_ledger(draft.sections, store)
        current_content = draft.content
        current_title = outline.working_title or outline.title
        quick_report = None
        if resolve_writing_profile(config).key == "quick_take":
            quick_report = await _run_quick_take_rewrite(
                inputs=inputs,
                runtime=runtime,
                config=config,
                draft=draft,
                outline=outline,
                brief=brief,
                store=store,
                ledger=ledger,
                current_content=current_content,
                current_title=current_title,
            )
        if quick_report is not None:
            return quick_report
        fallback_notes: list[str] = []
        if resolve_writing_profile(config).key == "quick_take":
            fallback_notes.append("轻量推荐整篇重写未满足形态契约，已回退到局部编辑修订")
        task_results: list[EditTaskResult] = []
        all_changes: list[RevisionChange] = []
        all_violations: list[RevisionFactViolation] = []
        all_diffs: list[RevisionDiff] = []
        report_notes: list[str] = []
        evidence_ids: list[str] = []
        for section in draft.sections:
            for evidence_id in section.evidence_ids:
                if evidence_id not in evidence_ids:
                    evidence_ids.append(evidence_id)
        evidence_list = render_evidence_list(
            store,
            evidence_ids=evidence_ids or None,
            limit=60,
            excerpt_chars=320,
        )
        fact_ledger_json = [entry.model_dump(mode="json") for entry in ledger]
        increment_report = getattr(draft, "increment_report", None)
        increment_text = render_section_increment_report(increment_report)
        local_tasks = list(increment_report.local_revision_tasks) if increment_report else []
        local_tasks_text = render_local_revision_tasks(local_tasks)
        writing_profile = resolve_writing_profile(config)
        revision_tasks = tasks_for_profile(writing_profile.key)

        for index, task in enumerate(revision_tasks, start=1):
            before_content = current_content
            before_title = current_title
            before_breaks = _markdown_break_signature(before_content)
            task_claims = build_claim_attributions(
                current_content, store, sections=draft.sections
            )
            task_duplicates = build_duplicate_viewpoint_report(current_content)
            task_expression = evaluate_expression_style(
                current_content,
                article_type=config.article_type.value,
                platform=config.platform,
                author_profile=inputs.author_profile,
                target_audience=config.target_audience or brief.target_reader,
            )
            variables = {
                "article_type_text": render_article_type_guidance(
                    config.article_type, word_policy=resolve_word_policy(config)
                ),
                "article_type_key": config.article_type.value,
                "platform": config.platform,
                "target_audience": config.target_audience or brief.target_reader,
                "content_goal": config.content_goal or brief.desired_reader_action,
                "tone": config.tone or "（未指定，遵循作者档案）",
                "custom_instruction": config.custom_instruction or "（无额外要求）",
                "target_words": config.target_words,
                "word_guidance": resolve_word_policy(config).guidance(),
                "author_profile_text": render_author_profile_text(inputs.author_profile),
                "platform_profile_text": render_platform_profile_text(
                    inputs.platform_profile
                ),
                **_style_variables(inputs, config),
                "editorial_brief": brief.model_dump(mode="json"),
                "outline": outline.model_dump(mode="json"),
                "outline_text": render_outline_text(outline),
                "article_title": current_title,
                "article_content": current_content,
                "draft_content": current_content,
                "evidence_list": evidence_list,
                "fact_ledger": fact_ledger_json,
                "fact_ledger_text": "\n".join(
                    f"- [{entry.fact_id}] ({entry.criticality}) {entry.original_claim}"
                    for entry in ledger
                )
                or "（无 Fact Ledger）",
                "claim_attributions": [item.model_dump(mode="json") for item in task_claims],
                "claim_attribution_text": render_claim_attributions_text(task_claims),
                "source_qualification_policy": SOURCE_QUALIFICATION_POLICY,
                "duplicate_viewpoints": task_duplicates.model_dump(mode="json"),
                "duplicate_viewpoints_text": _duplicate_viewpoints_text(task_duplicates),
                "section_increment_report": (
                    increment_report.model_dump(mode="json") if increment_report else None
                ),
                "section_increment_text": increment_text,
                "local_revision_tasks": [task.model_dump(mode="json") for task in local_tasks],
                "local_revision_tasks_text": local_tasks_text,
                "expression_evaluation": task_expression.model_dump(mode="json"),
                "expression_guidance": render_expression_guidance(
                    config.article_type.value, config.platform
                ),
                "paragraph_units_text": _paragraph_units_text(current_content),
                "edit_task_key": task["key"],
                "edit_task_label": task["label"],
                "edit_task_instruction": task["instruction"],
                "edit_task_index": index,
                "edit_task_total": len(revision_tasks),
                "completed_tasks_text": task_history_text(task_results),
            }
            try:
                payload, _ = await runtime.complete_json(
                    "gen_editorial_revision", variables
                )
            except StageFailure as exc:
                change = RevisionChange(
                    task=task["key"],
                    range="未执行",
                    description="编辑任务调用失败，保留原文",
                    reason=exc.message[:300],
                    accepted=False,
                )
                task_results.append(
                    EditTaskResult(
                        task=task["key"],
                        label=task["label"],
                        status="failed",
                        failed_changes=[change],
                        notes=[f"编辑任务 {task['label']} 失败：{exc.message}"],
                        before_hash=content_hash(before_content),
                        after_hash=content_hash(before_content),
                    )
                )
                report_notes.append(f"{task['label']}失败，已保留其他任务结果")
                continue

            payload, heading_guard_notes = guard_heading_rewrites(
                payload, before_content, outline
            )
            edit_result = apply_paragraph_edits(
                before_content, payload, task=task["key"]
            )
            if edit_result.rolled_back:
                report_notes.append(
                    f"{task['label']}的 Patch 未通过结构保护，已保留原文："
                    + "；".join(
                        str(item.get("message") or item.get("code") or "")
                        for item in edit_result.issues[:3]
                    )
                )
            has_edits = isinstance(payload.get("edits"), list) and bool(
                payload.get("edits")
            )
            raw_content = payload.get("content")
            if raw_content is None:
                raw_content = payload.get("revised_content")
            if has_edits:
                proposed_content = normalize_markdown(edit_result.content).normalized.strip()
            else:
                proposed_content = (
                    normalize_markdown(str(raw_content)).normalized.strip()
                    if isinstance(raw_content, str) and str(raw_content).strip()
                    else before_content
                )
            task_notes: list[str] = list(heading_guard_notes)
            if not has_edits and (not isinstance(raw_content, str) or not raw_content.strip()):
                task_notes.append("模型未返回正文修改，保留本任务前的内容")

            # 标题优化任务可以更新文章标题；其他任务不修改标题。
            proposed_title = current_title
            if task["key"] == "title_optimization":
                raw_title = payload.get("title") or edit_result.title
                if isinstance(raw_title, str) and raw_title.strip():
                    proposed_title = raw_title.strip()[:160]

            proposed_changes = _parse_changes(payload, task=task, accepted=True)
            if not proposed_changes and edit_result.changes:
                proposed_changes = [
                    RevisionChange(
                        task=task["key"],
                        range=str(item.get("range") or item.get("location") or "段落")[:160],
                        location=str(
                            item.get("location") or item.get("range") or "段落"
                        )[:160],
                        description=str(item.get("description") or "按段落修改")[:300],
                        reason=str(item.get("reason") or f"按「{task['label']}」任务要求修改")[
                            :300
                        ],
                        accepted=True,
                    )
                    for item in edit_result.changes[:24]
                ]
            if not proposed_changes:
                proposed_changes = [
                    RevisionChange(
                        task=task["key"],
                        range="无改动" if proposed_content == before_content else "全文",
                        description=(
                            "未修改正文"
                            if proposed_content == before_content
                            else "修改正文"
                        ),
                        reason=(
                            "当前内容已满足本任务要求"
                            if proposed_content == before_content
                            else "模型未返回具体修改原因"
                        ),
                        accepted=proposed_content != before_content,
                    )
                ]

            # 新编辑协议允许按段落修改；事实保护只回退破坏事实的段落，不回退整篇。
            protection = apply_fact_protected_revision(
                before_content,
                proposed_content,
                ledger,
                task=task["key"],
            )
            task_violations = [
                RevisionFactViolation.model_validate(item)
                for item in protection.violations
            ]
            all_violations.extend(task_violations)
            current_content = protection.content

            task_failed_changes: list[RevisionChange] = []
            for violation in task_violations:
                task_failed_changes.append(
                    RevisionChange(
                        task=task["key"],
                        range=f"段落 {violation.paragraph_index}",
                        location=f"段落 {violation.paragraph_index}",
                        description=(
                            f"修订段落触发事实保护（{violation.kind}），已回退该段落"
                        ),
                        reason=violation.reason[:300],
                        accepted=False,
                    )
                )
            if protection.reverted_count:
                task_notes.append(
                    f"已回退 {protection.reverted_count} 个破坏事实的段落"
                )

            accepted_diffs = build_revision_diffs(
                before_content,
                current_content,
                task=task["key"],
                reason=f"按「{task['label']}」任务调整该段落",
            )
            proposed_diffs = build_revision_diffs(
                before_content,
                proposed_content,
                task=task["key"],
                reason=f"按「{task['label']}」任务调整该段落",
            )
            failed_diffs = [
                item.model_copy(update={"accepted": False})
                for item in proposed_diffs
                if item.changed
                and not any(
                    accepted.before == item.before and accepted.after == item.after
                    for accepted in accepted_diffs
                )
            ]
            failed_diffs.extend(
                item.model_copy(update={"accepted": False})
                for item in edit_result.failed
                if not any(
                    existing.before == item.before and existing.after == item.after
                    for existing in failed_diffs
                )
            )
            for failed_edit in edit_result.failed:
                task_failed_changes.append(
                    RevisionChange(
                        task=task["key"],
                        range=(failed_edit.location or "段落")[:160],
                        location=(failed_edit.location or "段落")[:160],
                        description="局部段落编辑未找到目标或无法应用，已跳过该段",
                        reason=(failed_edit.reason or "局部失败不影响其他段落")[:300],
                        accepted=False,
                        before=failed_edit.before[:2000],
                        after=failed_edit.after[:2000],
                        diff=failed_edit.unified_diff[:4000],
                    )
                )
            if edit_result.failed:
                task_notes.append(
                    f"{len(edit_result.failed)} 条段落编辑未能应用，已局部跳过，不影响其他段落"
                )

            if protection.violations and not protection.changed:
                status = "failed"
                accepted_changes: list[RevisionChange] = []
                task_failed_changes.extend(
                    change.model_copy(update={"accepted": False})
                    for change in proposed_changes
                )
                task_notes.append("本任务的所有修改均因事实保护被回退")
            elif protection.changed:
                status = (
                    "partial"
                    if protection.violations or edit_result.failed
                    else "success"
                )
                accepted_changes = proposed_changes
                # 把每条修改对应的 before/after Diff 写回 RevisionChange，便于审计
                enriched: list[RevisionChange] = []
                for change_index, change in enumerate(accepted_changes):
                    update: dict[str, Any] = {}
                    matched = (
                        accepted_diffs[change_index]
                        if change_index < len(accepted_diffs)
                        else None
                    )
                    if matched is not None:
                        if not change.before:
                            update["before"] = matched.before[:2000]
                        if not change.after:
                            update["after"] = matched.after[:2000]
                        if not change.diff:
                            update["diff"] = matched.unified_diff[:4000]
                        if not change.paragraph_index:
                            update["paragraph_index"] = matched.paragraph_index
                    enriched.append(
                        change.model_copy(update=update) if update else change
                    )
                accepted_changes = enriched
                all_changes.extend(accepted_changes)
            else:
                status = "failed" if edit_result.failed else "no_change"
                accepted_changes = proposed_changes
                task_notes.append("本任务未产生有效正文改动")

            title_diff: RevisionDiff | None = None
            if task["key"] == "title_optimization" and proposed_title != current_title:
                current_title = proposed_title
                title_change = RevisionChange(
                    task=task["key"],
                    range="文章标题",
                    location="文章标题",
                    description=f"标题优化为《{current_title}》",
                    reason="提升标题的阅读吸引力与信息量",
                    accepted=True,
                    before=before_title,
                    after=current_title,
                    diff=f"- {before_title}\n+ {current_title}",
                )
                accepted_changes.append(title_change)
                all_changes.append(title_change)
                title_diff = build_revision_diffs(
                    before_title,
                    current_title,
                    task=task["key"],
                    reason="优化文章标题",
                )
                if not title_diff:
                    title_diff = [
                        RevisionDiff(
                            task=task["key"],
                            location="文章标题",
                            action="rewrite_heading",
                            before=before_title,
                            after=current_title,
                            changed=True,
                            accepted=True,
                            reason="提升标题的阅读吸引力与信息量",
                            unified_diff=f"- {before_title}\n+ {current_title}",
                        )
                    ]

            task_diffs = accepted_diffs + failed_diffs
            if title_diff:
                task_diffs.extend(title_diff)
            all_diffs.extend(task_diffs)
            task_results.append(
                EditTaskResult(
                    task=task["key"],
                    label=task["label"],
                    status=status,
                    changes=accepted_changes,
                    failed_changes=task_failed_changes,
                    violations=task_violations,
                    diffs=task_diffs,
                    failed_diffs=failed_diffs,
                    notes=task_notes,
                    before_hash=content_hash(before_content),
                    after_hash=content_hash(current_content),
                    introduced_structural_issues=_introduced_structural_issues(
                        before_breaks, current_content
                    ),
                )
            )
            if protection.reverted_count:
                report_notes.append(
                    f"{task['label']}回退 {protection.reverted_count} 个破坏事实的段落，其余修改保留"
                )

        if task_results and all(result.status == "failed" for result in task_results):
            raise StageFailure(
                "content_application_failed",
                "全部编辑任务失败，修订未应用；保留初稿产物并允许从本阶段重试",
                category="content_application",
            )

        # 分层来源限定策略：自然交代来源、表格归属、重复 caveat 清理。
        before_qualification = current_content
        qualification = refine_source_qualification(current_content, store)
        qualified_content = normalize_markdown(qualification.content).normalized.strip()
        if qualified_content and qualified_content != before_qualification:
            current_content = qualified_content
            qualification_diffs = build_revision_diffs(
                before_qualification,
                current_content,
                task="source_qualification",
                reason="分层来源限定与重复免责声明清理",
            )
            all_diffs.extend(qualification_diffs)
            for item in qualification.changes:
                before_text = str(item.get("before") or "")[:2000]
                after_text = str(item.get("after") or "")[:2000]
                change_record = RevisionChange(
                    task="source_qualification",
                    range=str(item.get("location") or "正文")[:160],
                    location=str(item.get("location") or "正文")[:160],
                    description={
                        "naturalize_source_qualifier": "将机械来源限定改为自然表达",
                        "paragraph_first_attribution": "段落首次交代来源",
                        "table_attribution": "官方数据表格前统一说明数据归属",
                        "remove_duplicate_caveat": "删除重复 caveat/口径说明",
                        "source_switch_attribution": "切换来源时重新说明来源",
                        "third_party_attribution": "标注第三方来源",
                        "user_experience_attribution": "标注真实体验来源",
                        "remove_duplicate_paragraph": "删除跨章节完全重复段落",
                    }.get(str(item.get("type") or ""), "来源限定策略处理")[:300],
                    reason=str(item.get("reason") or "分层来源限定策略")[:300],
                    accepted=True,
                    before=before_text,
                    after=after_text,
                    diff=str(item.get("diff") or format_unified_diff(before_text, after_text))[
                        :4000
                    ],
                )
                all_changes.append(change_record)
            if qualification.changes:
                report_notes.append(
                    f"来源限定策略处理 {len(qualification.changes)} 处："
                    + "、".join(
                        sorted({str(item.get("type") or "source_qualification") for item in qualification.changes})
                    )
                )
        elif qualified_content:
            current_content = qualified_content

        current_content = normalize_markdown(current_content).normalized
        if not current_content.strip():
            raise StageFailure(
                "content_application_failed",
                "编辑修订后正文为空，拒绝把空内容传给质量检查阶段",
                category="content_application",
            )
        final_claim_report = build_claim_attribution_report(
            current_content, store, sections=draft.sections
        )
        final_duplicates = build_duplicate_viewpoint_report(current_content)
        final_expression = evaluate_expression_style(
            current_content,
            article_type=config.article_type.value,
            platform=config.platform,
            author_profile=inputs.author_profile,
            target_audience=config.target_audience or brief.target_reader,
        )
        if fallback_notes:
            profile = resolve_writing_profile(config)
            fallback_checks = profile_checks(
                current_content,
                profile,
                enforce_length=resolve_word_policy(config).enforced,
            )
            for check in fallback_checks:
                if check["key"] in {"sections", "source_qualifiers", "scaffolding"}:
                    fallback_notes.append(f"回退产物形态未达标：{check['message']}")
        return RevisionReport(
            content=current_content,
            title=current_title,
            changes=all_changes,
            word_count=count_words(current_content),
            notes=(report_notes + fallback_notes)[:30],
            fact_ledger=ledger,
            task_results=task_results,
            failed_changes=all_violations,
            revision_diffs=all_diffs,
            diffs=all_diffs,
            claim_attributions=final_claim_report.claims,
            claim_attribution_report=final_claim_report,
            duplicate_report=final_duplicates,
            duplicate_viewpoints=final_duplicates,
            expression_evaluation=final_expression,
            increment_report=increment_report,
        )


def _duplicate_viewpoints_text(report: Any) -> str:
    if not getattr(report, "findings", None):
        return getattr(report, "summary", "") or "未发现重复观点"
    lines = [getattr(report, "summary", "") or ""]
    for finding in report.findings[:12]:
        lines.append(
            f"- {finding.kind}（相似度 {finding.similarity}）："
            f"{finding.first_location} ↔ {finding.second_location}｜"
            f"建议：{finding.suggestion}"
        )
    return "\n".join(lines)


def _paragraph_units_text(content: str) -> str:
    """段落清单带稳定 paragraph_id，模型按 id 定位，不用文本相似度猜对应关系。"""
    nodes = index_paragraphs(content)
    lines: list[str] = []
    for node in nodes:
        one_line = re.sub(r"\s+", " ", node.text)
        if node.kind == "heading":
            lines.append(f"[{node.paragraph_id} 标题] {one_line[:80]}")
        else:
            lines.append(f"[{node.paragraph_id}] {one_line[:120]}")
    return "\n".join(lines[:120])
