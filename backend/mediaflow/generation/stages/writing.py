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
from mediaflow.generation.editorial_tasks import (
    EDITORIAL_TASKS,
    task_history_text,
)
from mediaflow.generation.fact_ledger import (
    apply_fact_protected_revision,
    build_fact_ledger,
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
        f"本章写作方向：{section.writing_direction or '围绕核心信息完成该章节'}",
    ]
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
                },
            )
            content = _extract_section_content(payload, outline_section.section_title)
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
                    word_budget=word_budget,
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
        assembled = "\n\n".join(
            f"## {section.title}\n\n{section.content}" for section in sections
        )
        return DraftSections(
            sections=sections,
            content=assembled,
            word_count=count_words(assembled),
            fact_ledger=ledger,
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
            changes.append(
                RevisionChange(
                    task=task["key"],
                    location=str(raw.get("location") or change_range)[:160],
                    range=change_range[:160],
                    description=description[:300],
                    reason=reason[:300],
                    accepted=accepted,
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
        current_title = outline.title
        task_results: list[EditTaskResult] = []
        all_changes: list[RevisionChange] = []
        all_violations: list[RevisionFactViolation] = []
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

        for index, task in enumerate(EDITORIAL_TASKS, start=1):
            before_content = current_content
            before_breaks = _markdown_break_signature(before_content)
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

            raw_content = payload.get("content")
            if raw_content is None:
                raw_content = payload.get("revised_content")
            proposed_content = (
                str(raw_content).strip()
                if isinstance(raw_content, str) and str(raw_content).strip()
                else before_content
            )
            task_notes: list[str] = []
            if not isinstance(raw_content, str) or not raw_content.strip():
                task_notes.append("模型未返回正文修改，保留本任务前的内容")

            # 标题优化任务可以更新文章标题；其他任务不修改标题。
            proposed_title = current_title
            if task["key"] == "title_optimization":
                raw_title = payload.get("title")
                if isinstance(raw_title, str) and raw_title.strip():
                    proposed_title = raw_title.strip()[:160]

            proposed_changes = _parse_changes(
                payload, task=task, accepted=True
            )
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

            expected_headings = len(_H2_RE.findall(before_content))
            actual_headings = len(_H2_RE.findall(proposed_content))
            if expected_headings and actual_headings < expected_headings:
                reason = (
                    f"任务修订丢失章节标题（期望至少 {expected_headings} 个 ##，"
                    f"实际 {actual_headings} 个），已保留本任务前内容"
                )
                failed = [
                    RevisionChange(
                        task=task["key"],
                        range="全文",
                        description="章节结构被破坏，本任务未应用",
                        reason=reason,
                        accepted=False,
                    )
                ]
                task_results.append(
                    EditTaskResult(
                        task=task["key"],
                        label=task["label"],
                        status="failed",
                        failed_changes=failed,
                        notes=[reason],
                        before_hash=content_hash(before_content),
                        after_hash=content_hash(before_content),
                    )
                )
                report_notes.append(f"{task['label']}未应用：章节标题丢失")
                continue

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

            if protection.violations and not protection.changed:
                status = "failed"
                accepted_changes: list[RevisionChange] = []
                task_failed_changes.extend(
                    change.model_copy(update={"accepted": False})
                    for change in proposed_changes
                )
                task_notes.append("本任务的所有修改均因事实保护被回退")
            elif protection.changed:
                status = "partial" if protection.violations else "success"
                accepted_changes = proposed_changes
                all_changes.extend(accepted_changes)
            else:
                status = "no_change"
                accepted_changes = proposed_changes
                task_notes.append("本任务未产生有效正文改动")

            if task["key"] == "title_optimization" and proposed_title != current_title:
                current_title = proposed_title
                title_change = RevisionChange(
                    task=task["key"],
                    range="文章标题",
                    location="文章标题",
                    description=f"标题优化为《{current_title}》",
                    reason="提升标题的阅读吸引力与信息量",
                    accepted=True,
                )
                accepted_changes.append(title_change)
                all_changes.append(title_change)

            task_results.append(
                EditTaskResult(
                    task=task["key"],
                    label=task["label"],
                    status=status,
                    changes=accepted_changes,
                    failed_changes=task_failed_changes,
                    violations=task_violations,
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

        return RevisionReport(
            content=current_content,
            title=current_title,
            changes=all_changes,
            word_count=count_words(current_content),
            notes=report_notes[:30],
            fact_ledger=ledger,
            task_results=task_results,
            failed_changes=all_violations,
        )
