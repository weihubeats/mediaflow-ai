"""QualityService（Prompt 02）：评估 → 选择性修订 → 重评 → 接受/拒绝。

流程与约束：
- evaluate：确定性检查（不依赖模型）→ AI 审阅（失败降级，不影响报告产出）→ 落库；
- revise：按用户选中的问题子集调用模型修订 → 事实保护（FactSnapshot 比对 + 重跑事实核查）
  → 对修订稿重新评估（确定性 + AI 审阅）→ 落库为子报告（保留修订稿与 Diff）；
- accept：写入文章前保存「修订前原文」版本，写入后保存「修订结果」独立版本（source=quality）；
- 修订轮次有界（MAX_REVISION_ROUNDS），每条修订链独立计数；
- 全程短事务：AI 调用期间不持有数据库会话。
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.base import GenerateRequest
from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.deai.snapshot import compare_snapshots, extract_snapshot, line_diff
from mediaflow.models.article import VERSION_SOURCE_MANUAL, VERSION_SOURCE_QUALITY
from mediaflow.models.pipeline import GenerationRun
from mediaflow.models.quality import (
    MAX_REVISION_ROUNDS,
    STATUS_ACCEPTED,
    STATUS_EVALUATED,
    STATUS_REJECTED,
    STATUS_REVISE_FAILED,
    STATUS_REVISED,
    QualityReport,
)
from mediaflow.pipeline.article_types import (
    quality_review_profile_for,
    render_article_type_guidance,
    render_quality_review_guidance,
)
from mediaflow.pipeline.claims import build_claim_report, recheck_revision_claims
from mediaflow.pipeline.fact_evidence import check_fact_coverage, compact_facts_for_prompt
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.validators import load_json_from_llm
from mediaflow.quality.ai_review import mark_ai_unavailable, merge_ai_review, validate_ai_review
from mediaflow.quality.deterministic import run_deterministic_checks
from mediaflow.services.article_service import ArticleService
from mediaflow.services.settings_service import SETTING_AI, SettingsService

logger = logging.getLogger(__name__)

_MAX_PROMPT_CONTENT = 30_000
_MAX_PROMPT_ISSUES = 12
_MAX_REVISE_ISSUES = 8


def _hash_content(content: str) -> str:
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


@dataclass
class _EvalContext:
    run_id: str | None = None
    facts: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    material_text: str = ""
    manual_title: str = ""
    target_words: int = 0
    article_type: str = ""
    platform: str = ""
    effective_style: dict = field(default_factory=dict)


def _truncate_content(content: str) -> str:
    if len(content) <= _MAX_PROMPT_CONTENT:
        return content
    return (
        content[:_MAX_PROMPT_CONTENT]
        + f"\n\n（说明：正文共 {len(content)} 字，超出单次审阅上限，已截断为前 {_MAX_PROMPT_CONTENT} 字；"
        "确定性检查仍基于完整正文。）"
    )


def _facts_json(facts: list[dict]) -> str:
    if not facts:
        return "[]"
    return json.dumps(compact_facts_for_prompt(facts, limit=30), ensure_ascii=False)


def _sources_summary(sources: list[dict]) -> str:
    items = [
        {
            "source_id": str(s.get("id") or ""),
            "title": str(s.get("title") or ""),
            "url": str(s.get("url") or ""),
            "source_type": str(s.get("source_type") or ""),
        }
        for s in sources[:10]
    ]
    return json.dumps(items, ensure_ascii=False)


def _issue_prompt_view(issue: dict) -> dict:
    return {
        "issue_id": issue.get("issue_id"),
        "dimension": issue.get("dimension"),
        "severity": issue.get("severity"),
        "issue_type": issue.get("issue_type"),
        "excerpt": issue.get("excerpt"),
        "line": issue.get("line"),
        "message": issue.get("message"),
        "why": issue.get("why"),
        "suggestion": issue.get("suggestion"),
        "need_regenerate": issue.get("need_regenerate", False),
    }


def _coverage_summary(coverage: dict | None) -> dict:
    if not coverage:
        return {
            "coverage_ratio": 0.0,
            "facts_total": 0,
            "facts_referenced": 0,
            "unsupported_claims": 0,
            "uncertain_claims": 0,
            "unverified_facts": 0,
        }
    return {
        "coverage_ratio": coverage.get("coverage_ratio", 0.0),
        "facts_total": coverage.get("facts_total", 0),
        "facts_referenced": coverage.get("facts_referenced", 0),
        "unsupported_claims": len(coverage.get("unsupported_claims") or []),
        "uncertain_claims": len(coverage.get("uncertain_claims") or []),
        "unverified_facts": len(coverage.get("unverified_facts") or []),
    }


class QualityService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory
        self._prompts = PromptManager(session_factory)
        self._settings = SettingsService(session_factory)

    async def _provider(self):
        config = await self._settings.get(SETTING_AI)
        provider = build_provider(config)
        return provider, provider.name, provider.model

    # ---- 运行上下文（关联的事实清单与来源） ----

    async def _run_context(self, article_id: str, run_id: str | None = None) -> _EvalContext:
        from mediaflow.services.pipeline_service import PipelineService

        async with self._factory() as session:
            run: GenerationRun | None = None
            if run_id:
                run = await session.get(GenerationRun, run_id)
                if run is None:
                    raise NotFoundError(f"生成运行不存在: {run_id}")
                if run.article_id and run.article_id != article_id:
                    raise ValidationError("生成运行不属于当前文章")
            else:
                rows = (
                    await session.execute(
                        select(GenerationRun)
                        .where(GenerationRun.article_id == article_id)
                        .order_by(GenerationRun.created_at.desc())
                    )
                ).scalars().all()
                for candidate in rows:
                    outputs = candidate.stage_outputs or {}
                    facts = (outputs.get("fact_extraction") or {}).get("facts") or []
                    if facts:
                        run = candidate
                        break
                if run is None and rows:
                    run = rows[0]
            if run is None:
                return _EvalContext()
            session.expunge(run)

        outputs = run.stage_outputs or {}
        facts = [
            f
            for f in ((outputs.get("fact_extraction") or {}).get("facts") or [])
            if isinstance(f, dict)
        ]
        sources, material_text, manual_title = await PipelineService(
            self._factory, task_service=None
        )._run_sources(run)
        snapshot = run.config_snapshot or {}
        article_type = str(
            snapshot.get("article_type")
            or (outputs.get("article_type_selection") or {}).get("article_type")
            or ""
        )
        platform = str(snapshot.get("platform") or "")
        effective_style = dict(snapshot.get("effective_style") or {})
        return _EvalContext(
            run_id=run.id,
            facts=facts,
            sources=sources,
            material_text=material_text,
            manual_title=manual_title,
            target_words=int(run.target_words or 0),
            article_type=article_type,
            platform=platform,
            effective_style=effective_style,
        )

    # ---- 评估（确定性 + AI 审阅） ----

    async def evaluate(
        self,
        article_id: str,
        *,
        run_id: str | None = None,
        use_ai: bool = True,
        target_words: int | None = None,
    ) -> dict:
        article = await ArticleService(self._factory).get(article_id)
        content = article.content or ""
        ctx = await self._run_context(article_id, run_id)
        words = ctx.target_words if target_words is None else int(target_words or 0)
        style_rules = await self._prompts.style_rules()
        report, provider_name, model = await self._evaluate_content(
            content,
            title=article.title,
            target_words=words,
            ctx=ctx,
            style_rules=style_rules,
            use_ai=use_ai,
        )
        report_id = await self._insert_row(
            article_id=article_id,
            run_id=ctx.run_id,
            parent_report_id=None,
            revision_depth=0,
            status=STATUS_EVALUATED,
            report=report,
            content_hash=_hash_content(content),
            base_content_hash=_hash_content(content),
            version_no=article.current_version_no,
            provider_name=provider_name,
            model=model,
        )
        return await self.get_report(report_id)

    async def _evaluate_content(
        self,
        content: str,
        *,
        title: str,
        target_words: int,
        ctx: _EvalContext,
        style_rules: str,
        use_ai: bool,
    ) -> tuple[dict, str, str]:
        report = run_deterministic_checks(
            content,
            title=title,
            target_words=target_words,
            facts=ctx.facts,
            sources=ctx.sources,
            material_text=ctx.material_text,
            manual_title=ctx.manual_title,
            style_rules=style_rules,
            article_type=ctx.article_type,
            platform=ctx.platform,
            effective_style=ctx.effective_style,
        )
        if not use_ai:
            return report, "", ""
        provider_name = ""
        model = ""
        try:
            provider, provider_name, model = await self._provider()
            metrics = report.get("metrics") or {}
            prompt, _version = await self._prompts.render(
                "quality_evaluate",
                {
                    "title": title,
                    "target_words": target_words or "未指定",
                    "metrics_json": json.dumps(metrics, ensure_ascii=False),
                    "deterministic_issues_json": json.dumps(
                        [_issue_prompt_view(i) for i in (report.get("issues") or [])[:_MAX_PROMPT_ISSUES]],
                        ensure_ascii=False,
                    ),
                    "facts_json": _facts_json(ctx.facts),
                    "sources_json": _sources_summary(ctx.sources),
                    "article_type": ctx.article_type or "",
                    "article_type_guidance": (
                        render_article_type_guidance(ctx.article_type)
                        if ctx.article_type else ""
                    ),
                    "quality_review_guidance": (
                        render_quality_review_guidance(ctx.article_type)
                        if ctx.article_type else ""
                    ),
                    "quality_review_profile": (
                        quality_review_profile_for(ctx.article_type)
                        if ctx.article_type else {}
                    ),
                    "content": _truncate_content(content),
                },
                style_rules=style_rules,
            )
            result = await provider.generate(
                GenerateRequest(prompt=prompt, max_tokens=4000, temperature=0.2)
            )
            raw = load_json_from_llm(result.text)
            validated = validate_ai_review(content, raw)
            report = merge_ai_review(
                report,
                validated,
                model=model,
                provider_name=provider_name,
                raw_issue_count=len(raw.get("issues") or []),
            )
        except Exception as exc:  # noqa: BLE001 AI 审阅失败降级为确定性报告
            logger.warning("质量 AI 审阅失败（降级为确定性检查）：%s", exc)
            report = mark_ai_unavailable(report, str(exc))
        return report, provider_name, model

    # ---- 选择性修订 ----

    async def revise(
        self,
        report_id: str,
        *,
        issue_ids: list[str] | None = None,
        instructions: str = "",
        use_ai: bool = True,
    ) -> dict:
        parent = await self._load_row(report_id)
        if parent.status not in (STATUS_EVALUATED, STATUS_REJECTED):
            raise InvalidStateError(f"状态 {parent.status} 不能执行修订（请先接受/拒绝当前修订或重新评估）")
        if parent.revision_depth >= MAX_REVISION_ROUNDS:
            raise ValidationError(
                f"已达到最大修订轮次（{MAX_REVISION_ROUNDS} 轮），请重新评估或手动编辑文章"
            )
        article = await ArticleService(self._factory).get(parent.article_id)
        if _hash_content(article.content) != (parent.base_content_hash or parent.content_hash):
            raise InvalidStateError(
                "文章内容在评估后已被修改，请重新评估后再修订",
                code="conflict",
            )
        report = parent.report or {}
        issues = [i for i in (report.get("issues") or []) if isinstance(i, dict)]
        by_id = {str(i.get("issue_id")): i for i in issues if i.get("issue_id")}
        if issue_ids:
            selected: list[dict] = []
            seen: set[str] = set()
            for raw_id in issue_ids:
                iid = str(raw_id)
                if iid in seen:
                    continue
                issue = by_id.get(iid)
                if issue is None:
                    raise ValidationError(f"问题不存在: {iid}")
                if not issue.get("fixable", True):
                    raise ValidationError(f"问题 {iid} 不支持自动修订，请手动处理或重新生成")
                seen.add(iid)
                selected.append(issue)
        else:
            selected = [
                i
                for i in issues
                if i.get("fixable", True) and i.get("severity") in ("critical", "major", "minor")
            ][:_MAX_REVISE_ISSUES]
            if not selected:
                raise ValidationError("没有可自动修订的问题，请手动修改或重新生成文章")
        selected_ids = [str(i.get("issue_id")) for i in selected]

        ctx = await self._run_context(parent.article_id, parent.run_id)
        style_rules = await self._prompts.style_rules()

        provider_name = ""
        model = ""
        revised = ""
        try:
            provider, provider_name, model = await self._provider()
            prompt, _version = await self._prompts.render(
                "quality_revise",
                {
                    "title": article.title,
                    "instructions": instructions or "（无）",
                    "issues_json": json.dumps(
                        [_issue_prompt_view(i) for i in selected], ensure_ascii=False
                    ),
                    "facts_json": _facts_json(ctx.facts),
                    "claims_json": json.dumps(
                        [
                            i for i in issues
                            if str(i.get("issue_type") or "").startswith("claim")
                        ][:10],
                        ensure_ascii=False,
                    ),
                    "content": _truncate_content(article.content),
                },
                style_rules=style_rules,
            )
            result = await provider.generate(
                GenerateRequest(prompt=prompt, max_tokens=8000, temperature=0.2)
            )
            raw = load_json_from_llm(result.text)
            revised = str(raw.get("revised_content") or "").strip()
            if not revised:
                raise ValueError("模型未返回修订后正文")
        except Exception as exc:  # noqa: BLE001 模型失败保留现场，不覆盖原文
            logger.warning("质量修订失败：%s", exc)
            return await self._save_failed_revision(
                parent,
                article_content=article.content,
                selected_ids=selected_ids,
                error_message=f"修订失败：{exc}",
                provider_name=provider_name,
                model=model,
            )
        if revised == article.content.strip():
            return await self._save_failed_revision(
                parent,
                article_content=article.content,
                selected_ids=selected_ids,
                error_message="修订未产生任何内容变化（模型未对选中的问题作出修改）",
                provider_name=provider_name,
                model=model,
            )

        # 事实保护：快照比对（数字/链接/代码/表格/引用不得丢失）+ 重跑事实核查
        before_snap = extract_snapshot(article.content)
        after_snap = extract_snapshot(revised)
        snap_passed, snap_failures, snap_warnings = compare_snapshots(before_snap, after_snap)
        has_context = bool(ctx.facts or ctx.sources or ctx.material_text.strip())
        before_cov: dict | None = None
        after_cov: dict | None = None
        new_unsupported: list[dict] = []
        if has_context:
            before_cov = check_fact_coverage(
                article.content,
                ctx.facts,
                ctx.sources,
                material_text=ctx.material_text,
                manual_title=ctx.manual_title,
            )
            after_cov = check_fact_coverage(
                revised,
                ctx.facts,
                ctx.sources,
                material_text=ctx.material_text,
                manual_title=ctx.manual_title,
            )
            before_numbers = {
                token
                for claim in (before_cov.get("unsupported_claims") or [])
                for token in (claim.get("numbers") or [])
            }
            new_unsupported = [
                claim
                for claim in (after_cov.get("unsupported_claims") or [])
                if any(token not in before_numbers for token in (claim.get("numbers") or []))
            ]
        # 修订后重跑 Claim 检查（质量报告必须展示覆盖率/未验证结论/冲突检测）
        before_claim_report = build_claim_report(
            article.content, [], ctx.facts, ctx.sources, derived=True
        )
        claim_recheck = recheck_revision_claims(
            original_content=article.content,
            revised_content=revised,
            before_claims=before_claim_report["claims"],
            revised_claims_raw=raw.get("claims") or [],
            facts=ctx.facts,
            sources=ctx.sources,
            before_report=before_claim_report,
        )
        claim_after = claim_recheck["report"]
        failures = list(snap_failures)
        for claim in new_unsupported[:5]:
            numbers = "、".join(claim.get("numbers") or [])
            failures.append(f"修订后新增无来源数字断言：{numbers}")
        fact_passed = snap_passed and not new_unsupported
        fact_check = {
            "passed": fact_passed,
            "failures": failures,
            "warnings": snap_warnings,
            "has_context": has_context,
            "fact_guard": {
                "passed": snap_passed,
                "failures": snap_failures,
                "warnings": snap_warnings,
            },
            "before": _coverage_summary(before_cov),
            "after": _coverage_summary(after_cov),
            "new_unsupported_claims": new_unsupported[:5],
            "claim_recheck": {
                "rerun": True,
                "summary": claim_after["summary"],
                "evidence_coverage_ratio": claim_after["evidence_coverage_ratio"],
                "unverified_claims": claim_after["unverified_claims"][:8],
                "conflicts": claim_after["conflicts"][:8],
                "introduced_numbers": claim_recheck["introduced_numbers"],
                "regressions": claim_recheck["regressions"],
                "passed": claim_recheck["passed"],
            },
        }
        diff = line_diff(article.content, revised)
        if not fact_passed:
            report = run_deterministic_checks(
                revised,
                title=article.title,
                target_words=ctx.target_words,
                facts=ctx.facts,
                sources=ctx.sources,
                material_text=ctx.material_text,
                manual_title=ctx.manual_title,
                style_rules=style_rules,
                article_type=ctx.article_type,
            )
            new_id = await self._insert_row(
                article_id=parent.article_id,
                run_id=parent.run_id,
                parent_report_id=parent.id,
                revision_depth=parent.revision_depth + 1,
                status=STATUS_REVISE_FAILED,
                report=report,
                content_hash=_hash_content(revised),
                base_content_hash=_hash_content(article.content),
                version_no=article.current_version_no,
                selected_issue_ids=selected_ids,
                revised_content=revised,
                diff=diff,
                fact_check=fact_check,
                score_delta=None,
                provider_name=provider_name,
                model=model,
                error_message="事实保护检查未通过：" + "；".join(failures[:3]),
            )
            return await self.get_report(new_id)

        # 修订通过事实保护：对修订稿重新评估（确定性 + AI 审阅）
        new_report, eval_provider, eval_model = await self._evaluate_content(
            revised,
            title=article.title,
            target_words=ctx.target_words,
            ctx=ctx,
            style_rules=style_rules,
            use_ai=use_ai,
        )
        new_id = await self._insert_row(
            article_id=parent.article_id,
            run_id=parent.run_id,
            parent_report_id=parent.id,
            revision_depth=parent.revision_depth + 1,
            status=STATUS_REVISED,
            report=new_report,
            content_hash=_hash_content(revised),
            base_content_hash=_hash_content(article.content),
            version_no=article.current_version_no,
            selected_issue_ids=selected_ids,
            revised_content=revised,
            diff=diff,
            fact_check=fact_check,
            score_delta=round(float(new_report["overall_score"]) - float(parent.overall_score), 1),
            provider_name=eval_provider or provider_name,
            model=eval_model or model,
        )
        return await self.get_report(new_id)

    async def fix_issue(
        self,
        report_id: str,
        issue_id: str,
        *,
        instructions: str = "",
        use_ai: bool = True,
    ) -> dict:
        """一键修复单个问题：等价于只选中该 issue 的选择性修订。"""
        return await self.revise(
            report_id, issue_ids=[issue_id], instructions=instructions, use_ai=use_ai
        )

    async def _save_failed_revision(
        self,
        parent: QualityReport,
        *,
        article_content: str,
        selected_ids: list[str],
        error_message: str,
        provider_name: str,
        model: str,
    ) -> dict:
        report = parent.report or {}
        new_id = await self._insert_row(
            article_id=parent.article_id,
            run_id=parent.run_id,
            parent_report_id=parent.id,
            revision_depth=parent.revision_depth + 1,
            status=STATUS_REVISE_FAILED,
            report=report,
            content_hash=_hash_content(article_content),
            base_content_hash=_hash_content(article_content),
            version_no=parent.version_no,
            selected_issue_ids=selected_ids,
            provider_name=provider_name,
            model=model,
            error_message=error_message[:2000],
        )
        return await self.get_report(new_id)

    # ---- 接受 / 拒绝 ----

    async def accept(self, report_id: str, *, force: bool = False) -> dict:
        row = await self._load_row(report_id)
        if row.status != STATUS_REVISED:
            raise InvalidStateError(f"状态 {row.status} 不能接受（仅 REVISED 可接受）")
        revised = (row.revised_content or "").strip()
        if not revised:
            raise InvalidStateError("修订稿为空，无法接受")
        article_service = ArticleService(self._factory)
        article = await article_service.get(row.article_id)
        if not force and _hash_content(article.content) != row.base_content_hash:
            raise InvalidStateError(
                "文章内容在修订后已被修改，请重新评估后再应用修订",
                code="conflict",
            )
        original_version = await article_service.save_version(
            row.article_id,
            note=f"质量修订前原文（第 {row.round} 轮）",
            source=VERSION_SOURCE_MANUAL,
        )
        await article_service.update(row.article_id, content=revised)
        result_version = await article_service.save_version(
            row.article_id,
            note=f"质量修订结果（第 {row.round} 轮）",
            source=VERSION_SOURCE_QUALITY,
        )
        async with self._factory() as session:
            target = await session.get(QualityReport, report_id)
            if target is None:
                raise NotFoundError(f"质量报告不存在: {report_id}")
            target.status = STATUS_ACCEPTED
            target.original_version_no = original_version.version_no
            target.result_version_no = result_version.version_no
            target.accepted_at = _now()
            target.updated_at = utcnow()
            await session.commit()
        return await self.get_report(report_id)

    async def reject(self, report_id: str) -> dict:
        row = await self._load_row(report_id)
        if row.status not in (STATUS_EVALUATED, STATUS_REVISED, STATUS_REVISE_FAILED):
            raise InvalidStateError(f"状态 {row.status} 不能拒绝")
        async with self._factory() as session:
            target = await session.get(QualityReport, report_id)
            if target is None:
                raise NotFoundError(f"质量报告不存在: {report_id}")
            target.status = STATUS_REJECTED
            target.updated_at = utcnow()
            await session.commit()
        return await self.get_report(report_id)

    # ---- 查询 ----

    async def get_report(self, report_id: str) -> dict:
        row = await self._load_row(report_id)
        return self._serialize(row)

    async def list_reports(self, article_id: str, *, limit: int = 20) -> list[dict]:
        await ArticleService(self._factory).get(article_id)
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(QualityReport)
                    .where(QualityReport.article_id == article_id)
                    .order_by(QualityReport.round.desc(), QualityReport.created_at.desc())
                    .limit(max(1, min(limit, 100)))
                )
            ).scalars().all()
            return [self._serialize(row) for row in rows]

    # ---- 内部 ----

    async def _insert_row(
        self,
        *,
        article_id: str,
        run_id: str | None,
        parent_report_id: str | None,
        revision_depth: int,
        status: str,
        report: dict,
        content_hash: str,
        base_content_hash: str,
        version_no: int,
        selected_issue_ids: list[str] | None = None,
        revised_content: str | None = None,
        diff: list[dict] | None = None,
        fact_check: dict | None = None,
        score_delta: float | None = None,
        provider_name: str = "",
        model: str = "",
        error_message: str | None = None,
    ) -> str:
        async with self._factory() as session:
            max_round = (
                await session.execute(
                    select(func.max(QualityReport.round)).where(
                        QualityReport.article_id == article_id
                    )
                )
            ).scalar()
            row = QualityReport(
                article_id=article_id,
                run_id=run_id,
                parent_report_id=parent_report_id,
                round=int(max_round or 0) + 1,
                revision_depth=revision_depth,
                status=status,
                report=report,
                overall_score=float(report.get("overall_score") or 0.0),
                grade=str(report.get("grade") or ""),
                content_hash=content_hash,
                base_content_hash=base_content_hash,
                version_no=version_no,
                selected_issue_ids=selected_issue_ids or [],
                revised_content=revised_content,
                diff=diff,
                fact_check=fact_check,
                score_delta=score_delta,
                provider_name=provider_name,
                model=model,
                error_message=error_message,
            )
            session.add(row)
            await session.commit()
            return row.id

    async def _load_row(self, report_id: str) -> QualityReport:
        async with self._factory() as session:
            row = await session.get(QualityReport, report_id)
            if row is None:
                raise NotFoundError(f"质量报告不存在: {report_id}")
            session.expunge(row)
            return row

    @staticmethod
    def _serialize(row: QualityReport) -> dict:
        report = row.report or {}
        can_revise = (
            row.status in (STATUS_EVALUATED, STATUS_REJECTED)
            and row.revision_depth < MAX_REVISION_ROUNDS
        )
        can_accept = row.status == STATUS_REVISED and bool((row.revised_content or "").strip())
        return {
            "id": row.id,
            "article_id": row.article_id,
            "run_id": row.run_id,
            "parent_report_id": row.parent_report_id,
            "round": row.round,
            "revision_depth": row.revision_depth,
            "status": row.status,
            "report": report,
            "overall_score": row.overall_score,
            "grade": row.grade,
            "content_hash": row.content_hash,
            "base_content_hash": row.base_content_hash,
            "version_no": row.version_no,
            "selected_issue_ids": row.selected_issue_ids or [],
            "revised_content": row.revised_content,
            "diff": row.diff,
            "fact_check": row.fact_check,
            "score_delta": row.score_delta,
            "original_version_no": row.original_version_no,
            "result_version_no": row.result_version_no,
            "model": row.model,
            "provider_name": row.provider_name,
            "error_message": row.error_message,
            "accepted_at": _iso(row.accepted_at),
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
            "can_revise": can_revise,
            "can_accept": can_accept,
            "max_revision_rounds": MAX_REVISION_ROUNDS,
        }
