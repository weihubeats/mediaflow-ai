"""阶段 8-9：分章节文章写作 → 多任务编辑修订（段落级事实保护）。"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.evidence import EvidenceStore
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
    EDITORIAL_TASKS,
    task_history_text,
)
from mediaflow.generation.fact_ledger import (
    apply_fact_protected_revision,
    build_fact_ledger,
)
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
    render_outline_text,
    render_research_findings,
)
from mediaflow.markdown.normalizer import normalize_markdown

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

    async def run(self, inputs: StageInputView, runtime: Any) -> DraftSections:
        config: TaskConfig = inputs.task_config
        store: EvidenceStore = inputs.evidence_store
        brief: EditorialBrief = inputs.editorial_brief
        outline: ArticleOutline = inputs.article_outline
        sections: list[DraftSection] = []
        total_sections = len(outline.sections)
        evidence_claims = claims_from_evidence(store)
        evidence_claim_text = render_claim_attributions_text(evidence_claims)
        expression_guidance = render_expression_guidance(
            config.article_type.value, config.platform
        )
        for index, outline_section in enumerate(outline.sections):
            word_budget = _section_word_budget(
                outline_section, config.target_words, total_sections
            )
            previous_section = (
                outline.sections[index - 1] if index > 0 else None
            )
            next_section = (
                outline.sections[index + 1] if index + 1 < total_sections else None
            )
            section_evidence_ids = list(outline_section.evidence_ids)
            writing_goal = (
                outline_section.writing_direction
                or f"完成 {outline_section.section_role} 章节的写作目标：{outline_section.key_message}"
            )
            payload, _ = await runtime.complete_json(
                "gen_article_drafting",
                {
                    "article_type_text": render_article_type_guidance(config.article_type),
                    "article_type_key": config.article_type.value,
                    "platform": config.platform,
                    "target_audience": config.target_audience or brief.target_reader,
                    "content_goal": config.content_goal or brief.desired_reader_action,
                    "tone": config.tone or "（未指定，遵循作者档案）",
                    "custom_instruction": config.custom_instruction or "（无额外要求）",
                    "target_words": config.target_words,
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
                    "previous_section": _section_relation(previous_section, "前一"),
                    "next_section": _section_relation(next_section, "后一"),
                    "section_outline": outline_section.model_dump(mode="json"),
                    "evidence_list": render_evidence_list(
                        store,
                        evidence_ids=section_evidence_ids,
                        limit=30,
                        excerpt_chars=420,
                    ),
                    "claim_attributions": [
                        item.model_dump(mode="json") for item in evidence_claims
                    ],
                    "claim_attribution_text": evidence_claim_text,
                    "source_qualification_policy": SOURCE_QUALIFICATION_POLICY,
                    "expression_guidance": expression_guidance,
                },
            )
            content = normalize_markdown(
                _extract_section_content(payload, outline_section.section_title)
            ).normalized
            if not content.strip():
                raise StageFailure(
                    "invalid_draft",
                    f"章节 {outline_section.id}（{outline_section.section_title}）正文为空",
                )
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

        for index, task in enumerate(EDITORIAL_TASKS, start=1):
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
                "article_type_text": render_article_type_guidance(config.article_type),
                "article_type_key": config.article_type.value,
                "platform": config.platform,
                "target_audience": config.target_audience or brief.target_reader,
                "content_goal": config.content_goal or brief.desired_reader_action,
                "tone": config.tone or "（未指定，遵循作者档案）",
                "custom_instruction": config.custom_instruction or "（无额外要求）",
                "target_words": config.target_words,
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
                "edit_task_total": len(EDITORIAL_TASKS),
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

            edit_result = apply_paragraph_edits(
                before_content, payload, task=task["key"]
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
            task_notes: list[str] = []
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
        return RevisionReport(
            content=current_content,
            title=current_title,
            changes=all_changes,
            word_count=count_words(current_content),
            notes=report_notes[:30],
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
    blocks = [block.strip() for block in re.split(r"\n\s*\n+", content or "") if block.strip()]
    lines: list[str] = []
    for index, block in enumerate(blocks, start=1):
        one_line = re.sub(r"\s+", " ", block)
        if one_line.startswith("#"):
            lines.append(f"[段落 {index} 标题] {one_line[:80]}")
        else:
            lines.append(f"[段落 {index}] {one_line[:120]}")
    return "\n".join(lines[:80])
