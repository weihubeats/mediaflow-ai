"""阶段 10-13：Article Quality Engine（事实/结构/编辑/平台）与独立发布门禁。"""

from __future__ import annotations

from typing import Any

from mediaflow.evidence import EvidenceStore
from mediaflow.generation.context import StageInputView
from mediaflow.generation.contracts import Stage, StageFailure
from mediaflow.generation.editorial_engine import (
    build_claim_attribution_report,
    build_duplicate_viewpoint_report,
    evaluate_expression_style,
    render_claim_attributions_text,
    render_expression_guidance,
)
from mediaflow.generation.fact_ledger import apply_fact_protected_revision
from mediaflow.generation.profiles import (
    render_article_type_guidance,
    render_platform_profile_text,
)
from mediaflow.generation.schemas import (
    AuthorProfile,
    DuplicateViewpointFinding,
    DuplicateViewpointReport,
    EditorialBrief,
    EditorialQualityReport,
    FactualQualityReport,
    FinalArticle,
    PlatformProfile,
    PlatformQualityReport,
    PublicationPackage,
    QualityClaim,
    QualityFixTask,
    QualityIssue,
    QualityReport,
    RevisionReport,
    StructuralQualityReport,
    TaskConfig,
    TitleSet,
)
from mediaflow.generation.text import (
    apply_fixed_brand,
    content_hash,
    render_evidence_list,
)
from mediaflow.generation.titles import resolve_title_candidate
from mediaflow.markdown.normalizer import normalize_markdown
from mediaflow.quality.deterministic import (
    analyze_structure_quality,
    check_factual_rules,
)
from mediaflow.quality.engine import (
    assign_issue_ids,
    build_fix_tasks,
    dedupe_issues,
    mark_task_result,
    normalize_model_issues,
    remove_internal_ids,
    summarize_status,
)

analyze_structure = analyze_structure_quality


def _normalize_issue(issue: QualityIssue) -> QualityIssue:
    updates: dict[str, str] = {}
    if issue.category not in {"factual", "editorial", "structural", "platform"}:
        updates["category"] = "factual"
    if issue.severity not in {"blocker", "warning", "suggestion"}:
        updates["severity"] = "warning"
    if not issue.location:
        updates["location"] = "全文"
    if not issue.fix_suggestion:
        updates["fix_suggestion"] = "按质量审查意见修复该问题，保持事实与结构不变"
    if issue.revision_status not in {
        "open",
        "task_created",
        "fixed",
        "manual_required",
        "unresolved",
        "ignored",
        "confirmed",
    }:
        updates["revision_status"] = "open"
    return issue.model_copy(update=updates) if updates else issue


def _claim_issues(claims: list[QualityClaim]) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    for claim in claims:
        if claim.status == "supported":
            continue
        code = "unsupported_claim" if claim.status == "unsupported" else "overclaimed_claim"
        message = (
            f"陈述缺少证据支持：{claim.text[:100]}"
            if claim.status == "unsupported"
            else f"表述超出证据范围（官方声明/推断不能写成实测或普遍结论）：{claim.text[:100]}"
        )
        issues.append(
            QualityIssue(
                category="factual",
                code=code,
                severity="blocker",
                location="正文",
                message=message,
                fix_suggestion="补充证据或把表述降级为「项目方声称/可能/待验证」；无法确认则删除",
                excerpt=claim.text[:200],
                revision_status="open",
            )
        )
    return issues


class FactualValidationStage(Stage):
    """确定性数字/单位/ID/官方口径 + 模型语义事实审查。"""

    key = "factual_validation"
    label = "事实质量检查"
    reads = ("task_config", "editorial_brief", "evidence_store", "revision_report")
    writes = "factual_validation"
    output_model = FactualQualityReport

    async def run(self, inputs: StageInputView, runtime: Any) -> FactualQualityReport:
        config: TaskConfig = inputs.task_config
        brief: EditorialBrief = inputs.editorial_brief
        store: EvidenceStore = inputs.evidence_store
        revision: RevisionReport = inputs.revision_report

        deterministic = check_factual_rules(
            revision.content, store, fact_ledger=revision.fact_ledger
        )
        if not store.items:
            return deterministic

        payload, _ = await runtime.complete_json(
            "gen_factual_validation",
            {
                "article_content": revision.content,
                "evidence_list": render_evidence_list(store, limit=60, excerpt_chars=280),
                "claims_to_label": "；".join(brief.claims_to_label) or "（无）",
                "custom_instruction": config.custom_instruction or "（无额外要求）",
            },
        )
        known_ids = {item.evidence_id for item in store.items}
        raw_claims = payload.get("claims")
        if not isinstance(raw_claims, list):
            raw_claims = []
        claims: list[QualityClaim] = []
        for raw in raw_claims[:30]:
            if not isinstance(raw, dict):
                continue
            text = str(raw.get("text") or raw.get("claim") or "").strip()
            if not text:
                continue
            status = str(raw.get("status") or "overclaimed").strip().lower()
            if status not in ("supported", "unsupported", "overclaimed"):
                status = "overclaimed"
            evidence_ids = [
                str(x) for x in (raw.get("evidence_ids") or []) if str(x) in known_ids
            ][:6]
            if status == "supported" and not evidence_ids:
                status = "overclaimed"
            claim = QualityClaim(
                text=text[:300],
                status=status,
                evidence_ids=evidence_ids,
                note=str(raw.get("note") or "").strip()[:240],
            )
            claims.append(claim)

        issues = dedupe_issues(deterministic.issues + _claim_issues(claims))
        passed = not any(item.severity == "blocker" for item in issues)
        return FactualQualityReport(
            claims=claims,
            issues=issues,
            passed=passed,
            numbers_checked=deterministic.numbers_checked,
            deterministic_checks=deterministic.deterministic_checks,
        )


class StructuralValidationStage(Stage):
    """纯确定性结构质量检查；不调用模型。"""

    key = "structural_validation"
    label = "结构质量检查"
    reads = ("task_config", "platform_profile", "revision_report")
    writes = "structural_validation"
    output_model = StructuralQualityReport

    async def run(self, inputs: StageInputView, runtime: Any) -> StructuralQualityReport:
        _ = runtime
        config: TaskConfig = inputs.task_config
        revision: RevisionReport = inputs.revision_report
        proxy = inputs.platform_profile
        return analyze_structure_quality(
            revision.content,
            target_words=config.target_words,
            platform_profile=proxy,
        )


def _model_review_payload(
    payload: dict[str, Any] | None,
    category: str,
    *,
    default_code: str,
) -> tuple[list[QualityIssue], str]:
    if not isinstance(payload, dict):
        return [], ""
    summary = str(payload.get("summary") or "").strip()[:300]
    raw_issues = payload.get("issues")
    if raw_issues is None:
        raw_issues = payload.get("findings") or []
    return normalize_model_issues(
        raw_issues,
        category,
        default_code=default_code,
    ), summary


def _extra_issue_id(prefix: str, existing: set[str], index: int) -> str:
    candidate = f"q-{prefix}-{index:03d}"
    while candidate in existing:
        index += 1
        candidate = f"q-{prefix}-{index:03d}"
    return candidate


def _duplicates_text(report: DuplicateViewpointReport) -> str:
    lines = [report.summary] if report.summary else []
    for item in report.findings[:12]:
        lines.append(
            f"- {item.kind}（相似度 {item.similarity}）："
            f"{item.first_location} ↔ {item.second_location}；建议：{item.suggestion}"
        )
    return "\n".join(lines) or "未发现重复观点"


def _merge_model_duplicates(
    report: DuplicateViewpointReport, payload: dict[str, Any] | None
) -> DuplicateViewpointReport:
    if not isinstance(payload, dict):
        return report
    raw = payload.get("duplicate_viewpoints") or payload.get("duplicate_findings")
    if not isinstance(raw, list):
        return report
    findings = list(report.findings)
    existing = {
        (item.kind, item.first_location, item.second_location) for item in findings
    }
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "same_viewpoint").strip()
        first_location = str(
            item.get("first_location") or item.get("location") or "正文"
        ).strip()
        second_location = str(item.get("second_location") or "").strip()
        key = (kind, first_location, second_location)
        if key in existing:
            continue
        existing.add(key)
        try:
            similarity = float(item.get("similarity") or 0)
        except (TypeError, ValueError):
            similarity = 0.0
        findings.append(
            DuplicateViewpointFinding(
                finding_id=f"dup-model-{index:03d}",
                kind=kind,
                similarity=similarity,
                first_location=first_location,
                second_location=second_location,
                first_excerpt=str(item.get("first_excerpt") or "")[:160],
                second_excerpt=str(item.get("second_excerpt") or "")[:160],
                message=str(item.get("message") or "编辑质量模型报告了重复观点")[:300],
                suggestion=str(item.get("suggestion") or "合并或删除重复表达")[:300],
                recommended_action="merge_or_delete_duplicate",
            )
        )
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.kind] = counts.get(finding.kind, 0) + 1
    return DuplicateViewpointReport(
        findings=findings,
        has_duplicates=bool(findings),
        counts_by_kind=counts,
        summary=(
            f"发现 {len(findings)} 处重复观点/结论/caveat/复述："
            + "、".join(f"{key}={value}" for key, value in counts.items())
            if findings
            else "未发现需要处理的重复观点、结论、caveat 或换词复述"
        ),
    )


class FinalQualityGateStage(Stage):
    """模型编辑/平台审查 → 问题任务化 → 自动修复 → 四层汇总与独立门禁。"""

    key = "final_quality_gate"
    label = "编辑/平台质量审查与发布门禁"
    reads = (
        "task_config",
        "author_profile",
        "platform_profile",
        "editorial_brief",
        "article_outline",
        "title_plan_set",
        "evidence_store",
        "revision_report",
        "factual_validation",
        "structural_validation",
    )
    writes = "validation_report"
    output_model = QualityReport

    async def run(self, inputs: StageInputView, runtime: Any) -> QualityReport:
        config: TaskConfig = inputs.task_config
        brief: EditorialBrief = inputs.editorial_brief
        store: EvidenceStore = inputs.evidence_store
        revision: RevisionReport = inputs.revision_report
        factual: FactualQualityReport = inputs.factual_validation
        structural: StructuralQualityReport = inputs.structural_validation
        author_profile: AuthorProfile | None = inputs.author_profile
        platform_profile: PlatformProfile | None = inputs.platform_profile
        outline = inputs.article_outline
        planned_titles: TitleSet | None = inputs.get("title_plan_set")
        fallback_title = (
            (outline.working_title or outline.title)
            if outline is not None
            else revision.title
        )
        if planned_titles is not None:
            title, _ = resolve_title_candidate(
                planned_titles, fallback_title or revision.title
            )
        else:
            title = fallback_title or revision.title
        content = normalize_markdown(
            apply_fixed_brand(revision.content, author_profile)
        ).normalized

        initial_claim_report = build_claim_attribution_report(content, store)
        initial_duplicates = build_duplicate_viewpoint_report(content)
        initial_expression = evaluate_expression_style(
            content,
            article_type=config.article_type.value,
            platform=config.platform,
            author_profile=author_profile,
            target_audience=config.target_audience or brief.target_reader,
        )
        base_vars: dict[str, Any] = {
            "article_title": title,
            "article_content": content,
            "article_type_text": render_article_type_guidance(config.article_type),
            "platform": config.platform,
            "platform_profile_text": (
                render_platform_profile_text(platform_profile)
                if platform_profile is not None
                else "（无特定平台规范）"
            ),
            "target_audience": config.target_audience or brief.target_reader,
            "content_goal": config.content_goal or brief.desired_reader_action,
            "custom_instruction": config.custom_instruction or "（无额外要求）",
            "editorial_brief": brief.model_dump(mode="json"),
            "outline": outline.model_dump(mode="json") if outline is not None else {},
            "outline_text": "",
            "evidence_digest": render_evidence_list(store, limit=30, excerpt_chars=180),
            "fact_ledger": [item.model_dump(mode="json") for item in revision.fact_ledger],
            "fact_ledger_text": _fact_ledger_text(revision),
            "claim_attributions": [
                item.model_dump(mode="json") for item in initial_claim_report.claims
            ],
            "claim_attribution_text": render_claim_attributions_text(
                initial_claim_report.claims
            ),
            "duplicate_viewpoints": initial_duplicates.model_dump(mode="json"),
            "duplicate_viewpoints_text": _duplicates_text(initial_duplicates),
            "expression_evaluation": initial_expression.model_dump(mode="json"),
            "expression_guidance": render_expression_guidance(
                config.article_type.value, config.platform
            ),
        }

        editorial_payload: dict[str, Any] | None = None
        platform_payload: dict[str, Any] | None = None
        review_errors: list[QualityIssue] = []
        try:
            editorial_payload, _ = await runtime.complete_json(
                "gen_editorial_quality", base_vars
            )
        except StageFailure:
            review_errors.append(
                QualityIssue(
                    category="editorial",
                    code="editorial_review_unavailable",
                    severity="warning",
                    location="全文",
                    message="编辑质量模型审查失败，需人工确认阅读体验与观点质量",
                    fix_suggestion="重试质量审查或人工通读确认",
                    revision_status="manual_required",
                )
            )
        try:
            platform_payload, _ = await runtime.complete_json(
                "gen_platform_quality", base_vars
            )
        except StageFailure:
            review_errors.append(
                QualityIssue(
                    category="platform",
                    code="platform_review_unavailable",
                    severity="warning",
                    location="全文",
                    message="平台质量模型审查失败，需人工确认移动端阅读体验",
                    fix_suggestion="重试质量审查或人工确认平台阅读体验",
                    revision_status="manual_required",
                )
            )

        editorial_issues, editorial_summary = _model_review_payload(
            editorial_payload, "editorial", default_code="editorial_issue"
        )
        platform_issues, platform_summary = _model_review_payload(
            platform_payload, "platform", default_code="platform_issue"
        )
        editorial_duplicates = _merge_model_duplicates(
            initial_duplicates, editorial_payload
        )

        all_issues = dedupe_issues(
            [
                _normalize_issue(issue)
                for issue in (
                    list(factual.issues)
                    + editorial_issues
                    + list(structural.issues)
                    + platform_issues
                    + review_errors
                )
            ]
        )
        all_issues = assign_issue_ids(all_issues)
        all_issues, fix_tasks = build_fix_tasks(all_issues)

        # 1）确定性修复：内部 ID 泄漏直接移除，随后重算确定性规则
        for task in list(fix_tasks):
            if task.action != "remove_internal_ids":
                continue
            cleaned = normalize_markdown(remove_internal_ids(content)).normalized
            changed = cleaned != content
            content = cleaned
            still_leaking = "internal_id_leak" in {
                issue.code for issue in check_factual_rules(content, store).issues
            }
            status = "applied" if changed and not still_leaking else "failed"
            all_issues, fix_tasks = mark_task_result(
                all_issues,
                fix_tasks,
                task_id=task.task_id,
                status=status,
                fixed_issue_ids=task.issue_ids if status == "applied" else [],
                changed=changed,
                result="已删除正文中的内部 fact/evidence ID" if status == "applied" else "",
                error="" if status == "applied" else "内部 ID 仍存在或未找到可安全删除的 ID",
            )

        # 2）模型修复：事实口径、编辑质量、平台质量；结构破坏不让模型做正则检查，保留阻断
        for task in list(fix_tasks):
            if task.status != "pending":
                continue
            if task.action not in {
                "fix_factual_claims",
                "revise_editorial",
                "revise_platform",
            }:
                continue
            task_issues = [issue for issue in all_issues if issue.issue_id in task.issue_ids]
            issue_payload = [
                issue.model_dump(
                    mode="json",
                    include={
                        "issue_id",
                        "code",
                        "severity",
                        "location",
                        "message",
                        "fix_suggestion",
                        "excerpt",
                    },
                )
                for issue in task_issues
            ]
            variables = dict(base_vars)
            variables.update(
                {
                    "article_content": content,
                    "fix_category": task.category,
                    "fix_category_label": {
                        "factual": "事实质量",
                        "editorial": "编辑质量",
                        "platform": "平台质量",
                        "structural": "结构质量",
                    }.get(task.category, task.category),
                    "quality_issues": issue_payload,
                    "quality_issues_text": _issues_text(task_issues),
                    "fact_ledger": [item.model_dump(mode="json") for item in revision.fact_ledger],
                    "fact_ledger_text": _fact_ledger_text(revision),
                }
            )
            try:
                payload, _ = await runtime.complete_json("gen_quality_fix", variables)
            except StageFailure as exc:
                all_issues, fix_tasks = mark_task_result(
                    all_issues,
                    fix_tasks,
                    task_id=task.task_id,
                    status="failed",
                    changed=False,
                    error=f"质量修复调用失败：{exc.message}",
                )
                continue
            revised = str(payload.get("content") or payload.get("revised_content") or "").strip()
            if not revised:
                all_issues, fix_tasks = mark_task_result(
                    all_issues,
                    fix_tasks,
                    task_id=task.task_id,
                    status="failed",
                    changed=False,
                    error="质量修复未返回正文",
                )
                continue
            protection = apply_fact_protected_revision(
                content,
                revised,
                list(revision.fact_ledger),
                task=task.action,
            )
            accepted_content = normalize_markdown(protection.content).normalized
            fixed_ids = [
                str(item)
                for item in (payload.get("fixed_issue_ids") or [])
                if str(item) in task.issue_ids
            ]
            changed = accepted_content.strip() != content.strip()
            if not changed:
                all_issues, fix_tasks = mark_task_result(
                    all_issues,
                    fix_tasks,
                    task_id=task.task_id,
                    status="failed",
                    changed=False,
                    error="模型未对正文做有效修改",
                )
                continue
            if not fixed_ids:
                fixed_ids = list(task.issue_ids)
            content = accepted_content
            note = (
                f"已回退 {protection.reverted_count} 个破坏事实的段落"
                if protection.reverted_count
                else ""
            )
            all_issues, fix_tasks = mark_task_result(
                all_issues,
                fix_tasks,
                task_id=task.task_id,
                status="applied" if changed else "failed",
                fixed_issue_ids=fixed_ids if changed else [],
                changed=changed,
                result=note or ("已按质量 Issue 修复" if changed else ""),
                error="" if changed else "模型未返回有效修改",
            )

        # 3）重算确定性事实/结构规则，并把状态映射回 Issue（修复后仍存在的问题不能算 fixed）
        content = normalize_markdown(content).normalized
        rechecked_factual = check_factual_rules(
            content, store, fact_ledger=revision.fact_ledger
        )
        rechecked_structural = analyze_structure_quality(
            content,
            target_words=config.target_words,
            platform_profile=platform_profile,
        )
        all_issues = _merge_rechecked_issues(
            all_issues,
            [("factual", rechecked_factual.issues), ("structural", rechecked_structural.issues)],
        )

        # 没被自动任务覆盖的未解决问题（如结构破坏）明确标记为人工处理
        existing_ids = {issue.issue_id for issue in all_issues}
        existing_task_ids = {task.task_id for task in fix_tasks}
        counter = 1
        enriched: list[QualityIssue] = []
        for issue in all_issues:
            if issue.revision_status in {"open"} or not issue.revision_task_id:
                if issue.revision_status in {"fixed", "ignored", "confirmed"}:
                    enriched.append(issue)
                    continue
                manual = issue.category in {"factual", "structural"} or issue in review_errors
                task_id = f"fix-m{counter:03d}"
                while task_id in existing_task_ids:
                    counter += 1
                    task_id = f"fix-m{counter:03d}"
                counter += 1
                existing_task_ids.add(task_id)
                enriched.append(
                    issue.model_copy(
                        update={
                            "revision_task_id": issue.revision_task_id or task_id,
                            "revision_status": "manual_required" if manual else issue.revision_status,
                        }
                    )
                )
                if not issue.revision_task_id:
                    fix_tasks.append(
                        QualityFixTask(
                            task_id=task_id,
                            category=issue.category,
                            action="manual_review",
                            issue_ids=[issue.issue_id],
                            instruction=issue.fix_suggestion or "人工核实并修复该质量问题",
                            status="manual_required",
                        )
                    )
            else:
                enriched.append(issue)
        all_issues = dedupe_issues(enriched)
        _ = existing_ids

        status, blockers, warnings, suggestions = summarize_status(all_issues)
        if not status == "PASSED" and review_errors:
            # review_errors 已作为 warning 纳入 issues；保持状态由统一汇总决定
            status, blockers, warnings, suggestions = summarize_status(all_issues)
        factual_issues = [item for item in all_issues if item.category == "factual"]
        editorial_issues_final = [item for item in all_issues if item.category == "editorial"]
        structural_issues = [item for item in all_issues if item.category == "structural"]
        platform_issues_final = [item for item in all_issues if item.category == "platform"]

        def _layer_status(items: list[QualityIssue]) -> str:
            layer_status, _, _, _ = summarize_status(items)
            return layer_status

        factual_report = FactualQualityReport(
            claims=factual.claims,
            issues=factual_issues,
            passed=not any(
                item.severity == "blocker"
                and item.revision_status not in {"fixed", "ignored", "confirmed"}
                for item in factual_issues
            ),
            numbers_checked=rechecked_factual.numbers_checked,
            deterministic_checks=rechecked_factual.deterministic_checks,
        )
        structural_report = StructuralQualityReport(
            issues=structural_issues,
            passed=not any(
                item.severity == "blocker"
                and item.revision_status not in {"fixed", "ignored", "confirmed"}
                for item in structural_issues
            ),
            word_count=rechecked_structural.word_count,
            heading_count=rechecked_structural.heading_count,
            table_count=rechecked_structural.table_count,
            image_count=rechecked_structural.image_count,
            checks=rechecked_structural.checks,
        )
        final_claim_report = build_claim_attribution_report(content, store)
        final_duplicates = build_duplicate_viewpoint_report(content)
        # 合并模型审查中额外发现的重复观点，保留确定性检测结果
        final_duplicates = _merge_model_duplicates(
            final_duplicates,
            {
                "duplicate_viewpoints": [
                    item.model_dump(mode="json")
                    for item in editorial_duplicates.findings
                ]
            },
        )
        final_expression = evaluate_expression_style(
            content,
            article_type=config.article_type.value,
            platform=config.platform,
            author_profile=author_profile,
            target_audience=config.target_audience or brief.target_reader,
        )
        editorial_report = EditorialQualityReport(
            issues=editorial_issues_final,
            passed=not any(
                item.severity == "blocker"
                and item.revision_status not in {"fixed", "ignored", "confirmed"}
                for item in editorial_issues_final
            ),
            summary=editorial_summary,
            content_hash=content_hash(content),
            claim_attributions=final_claim_report.claims,
            claim_attribution_report=final_claim_report,
            duplicate_report=final_duplicates,
            duplicate_viewpoints=final_duplicates,
            expression_evaluation=final_expression,
        )
        platform_report = PlatformQualityReport(
            issues=platform_issues_final,
            passed=not any(
                item.severity == "blocker"
                and item.revision_status not in {"fixed", "ignored", "confirmed"}
                for item in platform_issues_final
            ),
            platform=config.platform,
            summary=platform_summary,
        )
        layers = {
            "factual": _layer_status(factual_issues),
            "editorial": _layer_status(editorial_issues_final),
            "structural": _layer_status(structural_issues),
            "platform": _layer_status(platform_issues_final),
        }
        summary = (
            f"质量状态 {status}；阻断 {len(blockers)} 项、需确认 {len(warnings)} 项、"
            f"建议 {len(suggestions)} 项；事实/编辑/结构/平台="
            f"{layers['factual']}/{layers['editorial']}/"
            f"{layers['structural']}/{layers['platform']}"
        )
        return QualityReport(
            status=status,
            publishable=status != "BLOCKED",
            requires_confirmation=status == "WARNING",
            blocked=status == "BLOCKED",
            factual=factual_report,
            editorial=editorial_report,
            structural=structural_report,
            platform=platform_report,
            issues=all_issues,
            blockers=blockers,
            warnings=warnings,
            suggestions=suggestions,
            fix_tasks=fix_tasks,
            revised_content=content,
            summary=summary,
            content_hash=content_hash(content),
            layers=layers,
            claim_attributions=final_claim_report.claims,
            claim_attribution_report=final_claim_report,
            duplicate_report=final_duplicates,
            duplicate_viewpoints=final_duplicates,
            expression_evaluation=final_expression,
        )


def _fact_ledger_text(revision: RevisionReport) -> str:
    lines = [
        f"- {item.fact_id} [{item.criticality}] {item.original_claim}"
        for item in revision.fact_ledger
    ]
    return "\n".join(lines) or "（无 Fact Ledger）"


def _issues_text(issues: list[QualityIssue]) -> str:
    lines = []
    for item in issues:
        lines.append(
            f"- {item.issue_id} [{item.severity}] {item.code} @ {item.location}: "
            f"{item.message}；建议：{item.fix_suggestion}"
        )
    return "\n".join(lines) or "（无）"


def _merge_rechecked_issues(
    all_issues: list[QualityIssue],
    rechecked: list[tuple[str, list[QualityIssue]]],
) -> list[QualityIssue]:
    """把重新确定性检查结果与已有 Issue 合并：仍存在则保持未解决，已消失则可标记 fixed。"""
    new_issues = list(all_issues)
    for category, refreshed in rechecked:
        old_items = [item for item in all_issues if item.category == category]
        old_by_code: dict[str, list[QualityIssue]] = {}
        for item in old_items:
            old_by_code.setdefault(item.code, []).append(item)
        existing_ids = {item.issue_id for item in new_issues}
        for fresh in refreshed:
            key = (fresh.category, fresh.code, fresh.location, fresh.message)
            matched = next(
                (
                    item
                    for item in new_issues
                    if (item.category, item.code, item.location, item.message) == key
                ),
                None,
            )
            if matched is not None:
                if matched.revision_status == "fixed":
                    new_issues = [
                        item.model_copy(update={"revision_status": "unresolved"})
                        if item.issue_id == matched.issue_id
                        else item
                        for item in new_issues
                    ]
                continue
            old = next(
                (item for item in old_by_code.get(fresh.code, []) if item.revision_task_id),
                None,
            )
            if old is not None:
                fresh = fresh.model_copy(
                    update={
                        "issue_id": old.issue_id,
                        "revision_status": "unresolved",
                        "revision_task_id": old.revision_task_id,
                    }
                )
            else:
                fresh = fresh.model_copy(
                    update={
                        "issue_id": _extra_issue_id(category[:3], existing_ids, len(existing_ids) + 1)
                    }
                )
            existing_ids.add(fresh.issue_id)
            new_issues.append(fresh)
    return dedupe_issues(new_issues)


class PublishingStage(Stage):
    key = "publishing"
    label = "发布打包与门禁"
    reads = ("task_config", "final_article", "validation_report", "platform_profile")
    writes = "publication_package"
    output_model = PublicationPackage

    async def run(self, inputs: StageInputView, runtime: Any) -> PublicationPackage:
        config: TaskConfig = inputs.task_config
        article: FinalArticle = inputs.final_article
        report: QualityReport = inputs.validation_report
        article_id = await runtime.persist_article(
            config.article_id, article, config, report
        )
        if not article_id:
            raise StageFailure("persist_failed", "文章落库失败，未返回 article_id")
        return PublicationPackage(
            article_id=article_id,
            title=article.title,
            platform=config.platform,
            content=article.content,
            word_count=article.word_count,
            gate_status=report.status,
            ready_to_publish=report.publishable,
            requires_confirmation=report.requires_confirmation,
            summary=report.summary,
            title_candidate_id=article.title_candidate_id,
        )
