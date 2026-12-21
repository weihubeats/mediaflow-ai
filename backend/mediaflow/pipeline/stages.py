"""13 个生成阶段（第二节）。

每个阶段只负责「取上下文 → 渲染 prompt → 调 Provider → 校验/兜底 → 返回输出」；
编排、进度持久化、取消、恢复由 runner 负责。AI 调用期间不持有任何数据库事务。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

from mediaflow.ai.base import GenerateRequest, GenerateResult
from mediaflow.branding.service import (
    apply_brand_to_content_detailed,
    detach_brand_segments,
    validate_brand_application,
)
from mediaflow.branding.style_inheritance import resolve_effective_style
from mediaflow.branding.style_profile import (
    count_emoji,
    normalize_emoji,
    render_style_guidance,
    style_compliance_checks,
)
from mediaflow.core.errors import ValidationError
from mediaflow.models.pipeline import STAGE_CANCELLED, STAGE_FAILED, STAGE_SUCCESS
from mediaflow.pipeline.article_types import (
    allowed_section_roles,
    angle_strategy_for_type,
    article_type_catalog,
    article_type_content_checks,
    article_type_label,
    article_type_profile_snapshot,
    brief_strategy_for_type,
    build_article_type_plan,
    content_goal_for_type,
    default_target_words_for_type,
    get_article_type,
    infer_article_type,
    is_project_recommendation_content,
    narrative_type_for_article_type,
    outline_strategy_for_type,
    quality_claim_policy_for,
    quality_review_profile_for,
    render_angle_strategy_guidance,
    render_article_type_guidance,
    render_brief_strategy_guidance,
    render_content_goal_guidance,
    render_outline_strategy_guidance,
    render_project_editorial_guidance,
    render_quality_review_guidance,
    research_budget_for_type,
    research_dimensions_for_type,
    research_profile_for_type,
    resolve_article_type,
    review_checklist_for,
    section_roles_catalog,
    target_words_guidance_for_type,
    type_fit_warnings,
)
from mediaflow.pipeline.author_style_context import (
    build_author_style_context,
    build_author_style_text,
    effective_style_from_ctx,
)
from mediaflow.pipeline.author_voice import analyze_author_voice
from mediaflow.pipeline.benchmark_research import (
    build_benchmark_facts_from_analysis,
    render_benchmark_evidence_rules,
)
from mediaflow.pipeline.claims import (
    attach_semantic_qualification,
    build_claim_report,
    detect_risky_deai_introductions,
    recheck_revision_claims,
)
from mediaflow.pipeline.context import GenerationContext, safe_truncate, split_markdown_blocks
from mediaflow.pipeline.context_diagnostics import (
    PROMPT_OVERHEAD_CHARS,
    analyze_github_sections,
    build_section_audit,
    build_stage_audit,
    compact_payload_paths,
    stage_input_budget,
    summarize_github_collection,
)
from mediaflow.pipeline.cost import compute_cost
from mediaflow.pipeline.deai_guard import (
    check_deai_preservation,
    check_style_polish_preservation,
    detect_provenance_or_certainty_upgrade,
    validate_polished_facts,
)
from mediaflow.pipeline.editorial import (
    analyze_outline_quality,
    brief_quality_checks,
    build_section_increment_report,
    build_section_research_plan,
    detect_article_repetition,
    extract_section_core_conclusions,
    merge_similar_outline_sections,
)
from mediaflow.pipeline.editorial_quality import build_editorial_quality_review
from mediaflow.pipeline.fact_evidence import (
    build_fact_index,
    build_fact_references,
    build_global_summary,
    canonical_reference_url,
    check_fact_coverage,
    compact_facts_for_prompt,
    dedupe_facts_global,
    detect_fact_conflicts,
    format_reference_line,
    is_pseudo_source_item,
    link_claims_to_references,
    normalize_sources,
    resolve_reference_url,
    retrieve_facts_for_query,
    validate_reference_quality,
    verify_facts,
)
from mediaflow.pipeline.fulltext_edit import (
    apply_section_edit_contracts,
    build_fulltext_edit_plan,
    render_fulltext_edit_plan,
    render_section_edit_contract,
)
from mediaflow.pipeline.image_semantics import build_image_metadata
from mediaflow.pipeline.images import (
    allowed_image_urls,
    filter_unknown_images,
    inject_semantic_images,
    match_images_to_sections,
)
from mediaflow.pipeline.layered_analysis import (
    build_coverage_report,
    chunk_cache_key,
    coverage_warning,
    detect_uncovered_sources,
    plan_chunks,
    summarize_chunk,
)
from mediaflow.pipeline.narrative import (
    build_narrative_plan,
    normalize_narrative_type,
    render_narrative_guidance,
    resolve_narrative_type,
)
from mediaflow.pipeline.platform_style import (
    normalize_platform,
    platform_style_profile_for,
    render_platform_quality_checks,
    render_platform_style_guidance,
)
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.quality_regression import (
    CRITICAL_ISSUE_CODES,
    build_stage_quality_trace,
    detect_quality_issues,
    summarize_quality_regression,
    technical_review_issues,
)
from mediaflow.pipeline.research import (
    build_research_facts,
    build_research_prompt_payload,
    enrich_analysis_with_research,
    render_research_findings,
    validate_research_output,
)
from mediaflow.pipeline.section_evidence import build_section_evidence_index
from mediaflow.pipeline.semantic_protection import (
    detect_semantic_regressions,
    repair_semantic_regressions,
)
from mediaflow.pipeline.style_issue_review import (
    MAX_STYLE_REVISION_ROUNDS,
    SEVERITY_RECORD_ONLY,
    build_author_style_issues,
    compare_style_revision,
)
from mediaflow.pipeline.style_polish_policy import (
    apply_style_structure_plan,
    duplicate_text_metrics,
    parse_article_sections,
    render_section_outline,
    render_structure_plan_summary,
    render_style_polish_guidance,
    style_polish_profile_for,
)
from mediaflow.pipeline.technical_fact_rules import render_common_technical_rules
from mediaflow.pipeline.technical_review import build_technical_review
from mediaflow.pipeline.validators import (
    detect_experience_fabrication,
    filter_fabricated_data,
    final_checks,
    load_json_from_llm,
    normalize_article_punctuation,
    repeated_self_intro_warning,
    section_overlap_warning,
    soften_ai_cliches,
    strip_trailing_punctuation,
    validate_claims,
    validate_editorial_brief,
    validate_facts,
    validate_markdown_output,
    validate_outline,
    validate_understanding,
)
from mediaflow.pipeline.whole_article import build_whole_article_review
from mediaflow.publishers.markdown_normalizer import (
    normalize_markdown,
    strip_reference_sections,
)
from mediaflow.quality.fact_guard_repair import repair_fact_guard_violations
from mediaflow.quality.final_audit import (
    build_quality_report_sections,
    run_final_audit,
    summarize_quality_sections,
)
from mediaflow.quality.internal_fact_id import strip_internal_fact_ids
from mediaflow.sources.material_view import ArticleMaterialView, build_material_view
from mediaflow.style.expression_habits import render_stable_habits
from mediaflow.style.template_reuse import (
    build_style_guard_report,
    render_style_guard_guidance,
)
from mediaflow.tasks.context import TaskCancelledError

logger = logging.getLogger(__name__)

ProgressHook = Callable[[str, str], Awaitable[None]]  # (stage_key, message)

# 阶段序列（唯一事实来源；runner 按此执行/恢复）
STAGE_SEQUENCE: list[str] = [
    "source_analysis",
    "understand",
    "article_type_selection",
    "source_research",
    "fact_extraction",
    "angle_selection",
    "editorial_brief",
    "outline",
    "outline_review",
    "targeted_research",
    "writing",
    "article_assembly",
    "style_polish",
    "title_generation",
    "quality_review",
    "editorial_quality_review",
    "quality_revise",
    "deai",
    "technical_review",
    "final_validation",
]

STAGE_LABELS: dict[str, str] = {
    "source_analysis": "读取素材",
    "understand": "AI 理解素材",
    "article_type_selection": "确定文章类型",
    "source_research": "源码研究",
    "fact_extraction": "提取关键事实",
    "angle_selection": "选择创作角度",
    "editorial_brief": "生成文章策划",
    "outline": "生成大纲",
    "outline_review": "大纲审查",
    "targeted_research": "按章节定向检索",
    "writing": "分章节写作",
    "article_assembly": "组装文章",
    "style_polish": "作者风格润色",
    "title_generation": "生成标题候选",
    "quality_review": "质量检查",
    "editorial_quality_review": "编辑质量审查",
    "quality_revise": "按问题清单修订",
    "deai": "去 AI 味",
    "technical_review": "最终技术审查",
    "final_validation": "最终校验",
}

# 本地确定性阶段（无模型调用）：同样记录 StageRun（耗时/重试/失败观测），但不计入 Token/费用
LOCAL_STAGE_KEYS: frozenset[str] = frozenset(
    {
        "source_analysis",
        "targeted_research",
        "article_assembly",
        "editorial_quality_review",
        "technical_review",
        "final_validation",
    }
)


class PipelineCancelled(Exception):
    """任务在阶段之间/章节之间被取消（runner 捕获后标记 CANCELLED）。"""


class StageTimeoutError(TimeoutError):
    """单次 AI 调用超过阶段级超时时间（可配置 ai.timeout_seconds）。"""


class StageDeps:
    """阶段共享依赖：Provider / PromptManager / Recorder / 进度与取消 / 费用与超时。"""

    def __init__(
        self,
        provider,  # AIProvider
        prompts: PromptManager,
        recorder,  # StageRecorder
        run_id: str,
        progress: ProgressHook | None = None,
        *,
        check_cancel: Callable[[], None] | None = None,
        model: str = "",
        provider_name: str = "",
        pricing: dict | None = None,
        call_timeout_seconds: float | None = 120.0,
        template_version_overrides: dict[str, str] | None = None,
    ):
        self.provider = provider
        self.prompts = prompts
        self.recorder = recorder
        self.run_id = run_id
        self.progress = progress or (lambda stage, message: _noop())
        self.check_cancel = check_cancel or (lambda: None)
        self.model = model or getattr(provider, "model", "") or ""
        self.provider_name = provider_name or getattr(provider, "name", "") or ""
        self.pricing = pricing or {}
        try:
            timeout = float(call_timeout_seconds) if call_timeout_seconds is not None else 0.0
        except (TypeError, ValueError):
            timeout = 0.0
        self.call_timeout_seconds = timeout if timeout > 0 else None
        self._overrides = template_version_overrides or {}
        self._stage_attempt = 1
        self._call_counts: dict[str, int] = {}
        # 上下文诊断：按 stage_run_id 暂存审计记录，在 end_ai 落库时自动合并进 StageRun.output
        self._pending_audits: dict[str, dict[str, Any]] = {}
        self._pending_model_params: dict[str, dict[str, Any]] = {}
        self._prompt_meta_by_stage: dict[str, dict[str, Any]] = {}
        self._report_cursors: dict[str, int] = {}
        self._warning_cursors: dict[str, int] = {}

    @property
    def current_attempt(self) -> int:
        return self._stage_attempt

    async def prepare_stage(self, stage_key: str, ctx: GenerationContext | None = None) -> int:
        """进入阶段：确定本次尝试序号（该阶段历史最大 attempt + 1），重置调用计数与审计游标。"""
        self._stage_attempt = await self.recorder.next_stage_attempt(self.run_id, stage_key)
        self._call_counts[stage_key] = 0
        self._report_cursors[stage_key] = len(getattr(ctx, "context_report", []) or []) if ctx is not None else 0
        self._warning_cursors[stage_key] = len(getattr(ctx, "warnings", []) or []) if ctx is not None else 0
        return self._stage_attempt

    # ---- 上下文诊断审计 ----

    def set_stage_audit(
        self,
        stage_run_id: str,
        *,
        context_audit: dict[str, Any] | None = None,
        section_audit: dict[str, Any] | None = None,
    ) -> None:
        bucket = self._pending_audits.setdefault(stage_run_id, {})
        if context_audit is not None:
            bucket["context_audit"] = context_audit
        if section_audit is not None:
            bucket["section_audit"] = section_audit

    def record_request_params(self, stage_run_id: str, request: GenerateRequest) -> None:
        """记录本次 AI 调用的实际生成参数（含生效模型），同时落 StageRun.model_params/output。"""
        params = {
            "model": self.model,
            "provider": self.provider_name,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "json_mode": request.json_mode,
            "disable_thinking": request.disable_thinking,
        }
        self._pending_model_params[stage_run_id] = params
        bucket = self._pending_audits.setdefault(stage_run_id, {})
        bucket["request_params"] = params

    def prompt_trace_meta(self, stage_key: str) -> dict[str, Any]:
        """最近一次该阶段 AI 调用的 Prompt 溯源信息（供阶段质量 trace 记录）。"""
        return dict(self._prompt_meta_by_stage.get(stage_key) or {})

    async def _build_prompt_meta(
        self, template_key: str, template_version: str, rendered_prompt: str | None
    ) -> dict[str, Any]:
        provenance: dict[str, Any] = {}
        if template_key:
            try:
                provenance = await self.prompts.provenance(template_key)
            except Exception:  # noqa: BLE001 溯源失败不能阻断生成
                provenance = {"template_key": template_key, "active_source": "unknown"}
        prompt_text = rendered_prompt or ""
        rendered_hash = hashlib.sha256(prompt_text.encode()).hexdigest()
        return {
            **provenance,
            "template_key": template_key,
            "template_version": template_version,
            "prompt_hash": rendered_hash,
            "rendered_prompt_hash": rendered_hash,
            "rendered_chars": len(prompt_text),
            "model": self.model,
            "provider": self.provider_name,
        }

    def consume_context_entries(self, ctx: GenerationContext, stage_key: str) -> list[dict[str, Any]]:
        report = list(getattr(ctx, "context_report", []) or [])
        start = int(self._report_cursors.get(stage_key, 0) or 0)
        self._report_cursors[stage_key] = len(report)
        return [
            entry
            for entry in report[max(0, start):]
            if isinstance(entry, dict) and str(entry.get("stage") or "") == stage_key
        ]

    def consume_warning_slice(
        self, ctx: GenerationContext, stage_key: str
    ) -> tuple[int, list[str]]:
        warnings = list(getattr(ctx, "warnings", []) or [])
        start = int(self._warning_cursors.get(stage_key, 0) or 0)
        if start > len(warnings):
            start = 0
        self._warning_cursors[stage_key] = len(warnings)
        return start, [str(w) for w in warnings[start:]]

    async def begin_ai(
        self,
        stage_key: str,
        template_key: str,
        template_version: str,
        rendered_prompt: str,
        *,
        item_key: str = "",
    ) -> str:
        """记录 StageRun RUNNING（含渲染后的 prompt 快照、尝试序号与调用序号）。"""
        call_index = self._call_counts.get(stage_key, 0) + 1
        self._call_counts[stage_key] = call_index
        prompt_meta = await self._build_prompt_meta(
            template_key, template_version, rendered_prompt
        )
        self._prompt_meta_by_stage[stage_key] = {**prompt_meta, "item_key": item_key}
        return await self.recorder.start_stage(
            self.run_id,
            stage_key,
            attempt=self._stage_attempt,
            call_index=call_index,
            item_key=item_key,
            template_key=template_key,
            template_version=template_version,
            model=self.model,
            provider_name=self.provider_name,
            rendered_prompt=rendered_prompt,
            prompt_hash=prompt_meta.get("prompt_hash", ""),
            prompt_content=rendered_prompt,
            prompt_meta=prompt_meta,
        )

    async def begin_local_stage(self, stage_key: str) -> str:
        """记录本地确定性阶段（无模型调用）的 StageRun，用于耗时/重试/失败观测。"""
        prompt_meta = {
            "template_key": "",
            "template_version": "local",
            "local": True,
            "active_source": "local",
            "prompt_hash": "",
        }
        self._prompt_meta_by_stage[stage_key] = prompt_meta
        return await self.recorder.start_stage(
            self.run_id,
            stage_key,
            attempt=self._stage_attempt,
            call_index=1,
            item_key="",
            template_key="",
            template_version="local",
            model="",
            provider_name="",
            rendered_prompt=None,
            prompt_meta=prompt_meta,
        )

    async def call_provider(self, stage_run_id: str, request: GenerateRequest) -> GenerateResult:
        """带超时的 Provider 调用；超时类错误自动重试一次，仍失败再把 StageRun 标为终态并抛出。"""
        # 记录本次调用的实际参数（跨模型评测用）；失败/成功都会经 end_ai 落进 StageRun.output。
        self.record_request_params(stage_run_id, request)
        attempts = 2
        for attempt in range(1, attempts + 1):
            try:
                if self.call_timeout_seconds:
                    return await asyncio.wait_for(
                        self.provider.generate(request), timeout=self.call_timeout_seconds
                    )
                return await self.provider.generate(request)
            except asyncio.CancelledError:
                await self.end_ai(
                    stage_run_id,
                    status=STAGE_CANCELLED,
                    error="任务被取消（AI 调用中断）",
                    error_code="cancelled",
                )
                raise
            except TimeoutError as exc:
                error = StageTimeoutError(
                    f"AI 调用超时（超过 {self.call_timeout_seconds:g}s）"
                    if self.call_timeout_seconds
                    else "AI 调用超时"
                )
                if attempt < attempts:
                    logger.warning("AI 调用超时，重试第 %s 次（stage_run=%s）", attempt, stage_run_id)
                    await asyncio.sleep(0.5)
                    continue
                await self.end_ai(
                    stage_run_id, status=STAGE_FAILED, error=str(error), error_code="timeout"
                )
                raise error from exc
            except Exception as exc:
                message = str(exc) or exc.__class__.__name__
                is_timeout = "timed out" in message.lower() or "timeout" in message.lower()
                if is_timeout and attempt < attempts:
                    logger.warning("Provider 超时，重试第 %s 次（stage_run=%s）：%s", attempt, stage_run_id, message)
                    await asyncio.sleep(0.5)
                    continue
                error_code = "timeout" if is_timeout else "provider_error"
                await self.end_ai(
                    stage_run_id,
                    status=STAGE_FAILED,
                    error=f"Provider 调用失败：{message}",
                    error_code=error_code,
                )
                raise

    async def end_ai(
        self,
        stage_run_id: str,
        *,
        status: str,
        output: dict | None = None,
        error: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        error_code: str = "",
        raw_output: str | None = None,
    ) -> None:
        cost: float | None = None
        currency = ""
        if input_tokens is not None or output_tokens is not None:
            cost, currency = compute_cost(
                self.pricing,
                self.provider_name,
                self.model,
                input_tokens or 0,
                output_tokens or 0,
            )
        pending_audit = self._pending_audits.pop(stage_run_id, None)
        model_params = self._pending_model_params.pop(stage_run_id, None)
        merged_output = dict(output or {}) if (output is not None or pending_audit) else None
        if pending_audit:
            merged_output = {**(merged_output or {}), **pending_audit}
        await self.recorder.finish_stage(
            stage_run_id,
            status=status,
            output=merged_output,
            error=error,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost=cost,
            currency=currency,
            error_code=error_code,
            model_params=model_params,
            raw_output=raw_output,
        )


async def _noop() -> None:
    return None


async def _generate_json(deps: StageDeps, stage_key: str, prompt: str,
                         template_key: str, template_version: str, *,
                         max_tokens: int = 8192,
                         temperature: float = 0.6,
                         ctx: GenerationContext | None = None,
                         input_budget: int | None = None,
                         audit_meta: dict[str, Any] | None = None,
                         item_key: str = "") -> tuple[dict, int, int]:
    """调 Provider 解析 JSON，同时记录 StageRun 与确定性上下文审计；返回 (data, input_tokens, output_tokens)。

    失败分类：超时（timeout）、Provider 错误（provider_error）、空内容（empty_response）、
    非法 JSON（invalid_json）；已返回的 Token 在失败时也照常记账（真实消耗）。
    上下文审计在 Provider 调用前挂到 StageRun 上，失败路径同样保留输入上下文记录。
    """
    context_audit: dict[str, Any] | None = None
    if ctx is not None:
        entries = deps.consume_context_entries(ctx, stage_key)
        _warn_start, new_warnings = deps.consume_warning_slice(ctx, stage_key)
        budget = int(
            input_budget
            if input_budget is not None
            else stage_input_budget(ctx)
        )
        meta = dict(audit_meta or {})
        context_audit = build_stage_audit(
            ctx,
            stage_key,
            model=deps.model,
            input_budget=budget,
            prompt=prompt,
            context_entries=entries,
            extra_warnings=new_warnings,
            item_key=item_key,
            **meta,
        )
    stage_run_id = await deps.begin_ai(
        stage_key, template_key, template_version, prompt, item_key=item_key
    )
    if context_audit is not None:
        deps.set_stage_audit(stage_run_id, context_audit=context_audit)
    result = await deps.call_provider(
        stage_run_id,
        GenerateRequest(
            prompt=prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=True,
        ),
    )
    input_tokens = int(result.input_tokens or 0)
    output_tokens = int(result.output_tokens or 0)
    raw_text = result.text or ""
    if not raw_text.strip():
        error = ValidationError(f"AI 返回空内容（阶段 {stage_key}）")
        await deps.end_ai(
            stage_run_id,
            status=STAGE_FAILED,
            error=str(error),
            error_code="empty_response",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            raw_output=raw_text,
        )
        raise error
    repaired = False
    try:
        data = load_json_from_llm(raw_text)
    except ValueError as exc:
        # 模型偶尔会输出解释文字/无 JSON（推理模型尤其常见）：用一次「只输出 JSON」
        # 的修复调用重试；截断时同时放宽 max_tokens。修复仍失败才按 invalid_json 失败。
        truncated = bool(
            result.finish_reason == "length" or (max_tokens and output_tokens >= max_tokens)
        )
        logger.warning(
            "阶段 %s JSON 解析失败，触发一次格式修复重试：%s", stage_key, exc
        )
        repair_prompt = (
            f"{prompt}\n\n【输出格式修复】\n"
            f"你上一次的回复无法解析为 JSON（{exc}）。\n"
            "请重新回答：只输出一个合法的 JSON 对象（以 { 开头、以 } 结尾），"
            "不要输出解释文字、Markdown 代码围栏或任何前后缀；宁可少写内容，也要保证 JSON 完整闭合。"
        )
        repair_max_tokens = (
            min(int(max_tokens or 8192) * 2, 16384) if truncated else max_tokens
        )
        result = await deps.call_provider(
            stage_run_id,
            GenerateRequest(
                prompt=repair_prompt,
                max_tokens=repair_max_tokens,
                temperature=min(temperature, 0.2),
                json_mode=True,
            ),
        )
        input_tokens += int(result.input_tokens or 0)
        output_tokens += int(result.output_tokens or 0)
        raw_text = result.text or ""
        if not raw_text.strip():
            error = ValidationError(f"AI 返回空内容（阶段 {stage_key}）")
            await deps.end_ai(
                stage_run_id,
                status=STAGE_FAILED,
                error=str(error),
                error_code="empty_response",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                raw_output=raw_text,
            )
            raise error from exc
        try:
            data = load_json_from_llm(raw_text)
            repaired = True
        except ValueError as exc2:
            truncation = ""
            if result.finish_reason == "length" or (
                repair_max_tokens and output_tokens >= repair_max_tokens
            ):
                truncation = (
                    f"（输出 {output_tokens} token，达到上限 {repair_max_tokens}，疑似截断）"
                )
            error = ValidationError(
                f"AI 返回非法 JSON{truncation}：{exc2}（已尝试一次格式修复仍失败）"
            )
            await deps.end_ai(
                stage_run_id,
                status=STAGE_FAILED,
                error=str(error),
                error_code="invalid_json",
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                raw_output=raw_text,
            )
            raise error from exc2
    await deps.end_ai(
        stage_run_id,
        status=STAGE_SUCCESS,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        output={"json_repair": True} if repaired else None,
        raw_output=raw_text,
    )
    return data, input_tokens, output_tokens


# ---------------------------------------------------------------------------
# 事实证据链辅助
# ---------------------------------------------------------------------------


def _ctx_sources(ctx: GenerationContext) -> list[dict]:
    """当前运行可用的来源列表（多来源/单来源/手动素材兜底）。"""
    sources = ctx.material.get("sources")
    if isinstance(sources, list) and sources:
        return [item for item in sources if isinstance(item, dict)]
    source_row = ctx.material.get("source_row")
    if isinstance(source_row, dict) and source_row:
        return [source_row]
    return []


def _material_kwargs(ctx: GenerationContext) -> dict:
    return {
        "material_text": str(ctx.material.get("material_text") or ""),
        "manual_title": str(ctx.material.get("manual_title") or ctx.material.get("title") or ""),
    }


def _writing_material_text(ctx: GenerationContext) -> str:
    """写作阶段专用素材：优先使用筛选后的 ArticleMaterialView。

    完整原文仍保留在 ctx.material["material_text"]，供 fact_extraction 等核查阶段使用。
    """
    view_data = ctx.material.get("material_view")
    full_text = str(ctx.material.get("material_text") or "")
    if not isinstance(view_data, dict) or not view_data:
        return full_text
    view = ArticleMaterialView.from_dict(view_data)
    # 没有可识别章节且没有排除项：手动素材/非 GitHub 来源，退回完整原文，
    # 避免把筛选视图的空壳当成素材（历史行为保持兼容）。
    if not view.included_sections and not view.excluded_content:
        return full_text
    return view.to_prompt_text(max_chars=40000) or full_text


def _collect_source_sections(ctx: GenerationContext) -> list[dict]:
    """汇总所有来源的 README 章节语义标注（多来源合并时按 key 去重）。"""
    sections: list[dict] = []
    seen: set[str] = set()
    sources = ctx.material.get("sources")
    if not isinstance(sources, list) or not sources:
        meta = ctx.material.get("source_row") or {}
        sources = [meta] if isinstance(meta, dict) else []
    for source in sources:
        if not isinstance(source, dict):
            continue
        metadata = source.get("metadata") or {}
        if not isinstance(metadata, dict):
            continue
        for section in metadata.get("markdown_sections") or []:
            if not isinstance(section, dict):
                continue
            key = str(section.get("key") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            sections.append(dict(section))
    return sections


def _writing_facts(ctx: GenerationContext, facts: list[dict]) -> list[dict]:
    """写作阶段的事实过滤：排除落在被过滤章节（行号/推广链接）内的事实。

    事实核查阶段仍可用完整原文；这里只限制进入写作 Prompt 的事实清单。
    """
    view = ctx.material.get("material_view") or {}
    excluded = view.get("excluded_content") or []
    if not excluded or not isinstance(excluded, list):
        return facts
    ranges: list[tuple[int, int]] = []
    promo_urls: set[str] = set()
    for item in excluded:
        if not isinstance(item, dict):
            continue
        start, end = item.get("start_line"), item.get("end_line")
        if isinstance(start, int) and isinstance(end, int) and start > 0:
            ranges.append((start, end))
        for url in item.get("link_urls") or []:
            if len(str(url)) > 12:
                promo_urls.add(str(url).lower())
    if not ranges and not promo_urls:
        return facts

    def _as_int(value: Any) -> int | None:
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    result: list[dict] = []
    for fact in facts or []:
        if not isinstance(fact, dict):
            continue
        ref = str(fact.get("source_file_path") or fact.get("source_ref") or "")
        start = _as_int(fact.get("source_line_start"))
        end = _as_int(fact.get("source_line_end"))
        if (start is None or end is None) and ("README" in ref.upper() or not ref):
            match = re.search(r"第\s*(\d+)\s*[-–]\s*(\d+)\s*行", str(fact.get("source_location") or ""))
            if match:
                start, end = int(match.group(1)), int(match.group(2))
        if start is not None and end is not None and ("README" in ref.upper() or not ref):
            if any(start <= excluded_end and end >= excluded_start for excluded_start, excluded_end in ranges):
                continue
        blob = json.dumps(fact, ensure_ascii=False).lower()
        if any(url in blob for url in promo_urls):
            continue
        result.append(fact)
    return result


def _narrative_type_for_ctx(ctx: GenerationContext) -> str:
    """优先使用运行快照里的叙述类型；旧运行/直接构造的上下文按素材与配置推断。"""
    stored = normalize_narrative_type(ctx.narrative_type)
    if stored:
        return stored
    material_text = str(ctx.material.get("material_text") or ctx.material.get("manual_text") or "")
    return resolve_narrative_type(
        article_type=ctx.article_type,
        mode=ctx.mode,
        instruction=ctx.instruction,
        material_text=material_text,
        has_github=bool(ctx.material.get("github_analysis")),
    )


def _narrative_plan_for_ctx(
    ctx: GenerationContext,
    *,
    sections: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    # 延迟读取 brief，允许在写作/质量阶段使用已生成的 EditorialBrief
    brief_output = ctx.outputs.get("editorial_brief") or {}
    brief = (
        {k: v for k, v in brief_output.items() if k not in ("quality", "tokens")}
        if isinstance(brief_output, dict)
        else {}
    )
    return build_narrative_plan(
        _narrative_type_for_ctx(ctx),
        sections=sections,
        brief=brief,
        author_brand=ctx.author_brand or {},
    )


def _writing_identity(
    ctx: GenerationContext,
    *,
    section_index: int = 1,
    section_total: int = 1,
    include_brand: bool = True,
) -> str:
    """作者身份/表达习惯（Prompt 02）；无配置或未生成快照时返回空字符串。"""
    if ctx.writing_context is None:
        return ""
    return ctx.writing_context.render(
        article_title=str(ctx.material.get("title") or ""),
        article_category=ctx.article_type or ctx.mode,
        section_index=section_index,
        section_total=section_total,
        include_brand=include_brand,
    )


# ---------------------------------------------------------------------------
# 文章类型与结构化风格辅助（Phase 2）
# ---------------------------------------------------------------------------


def _effective_style_for_ctx(ctx: GenerationContext) -> dict[str, Any]:
    """读取运行快照里的风格继承结果；快照缺失时按类型基线 + 作者显式配置重算。

    实现下沉到 ``author_style_context``，与统一作者风格上下文共用同一口径。
    """
    return effective_style_from_ctx(ctx)


def _author_style_context_for_ctx(ctx: GenerationContext) -> str:
    """统一作者风格约束文本（9 个字段，stage 无关）；供所有写作/改写阶段共用。"""
    return build_author_style_text(ctx)


def _style_guidance_for_ctx(ctx: GenerationContext, *, max_chars: int = 700) -> str:
    """结构化作者风格的可执行表达基线（类型默认 + 作者显式覆盖）；无字段返回空串。"""
    return render_style_guidance(_effective_style_for_ctx(ctx), max_chars=max_chars)


def _style_habits_for_ctx(ctx: GenerationContext) -> str:
    """多篇终稿归纳的稳定表达习惯（抽象模式，不含原句）；无习惯返回空串。"""
    return render_stable_habits(list(ctx.style_stable_habits or []))


def _style_guard_for_ctx(ctx: GenerationContext, content: str) -> dict[str, Any]:
    """模板化表达 / 篇内重复句式 / 近期文章复用 / 热词夸张 检查（只提示，不改写）。"""
    return build_style_guard_report(
        content,
        recent_profiles=list(ctx.style_recent_profiles or []),
        article_type=ctx.article_type or "",
    )


def _article_type_guidance_for_ctx(ctx: GenerationContext, *, max_chars: int = 1100) -> str:
    if not ctx.article_type:
        return ""
    return render_article_type_guidance(ctx.article_type, max_chars=max_chars)


def _review_checklist_text_for_ctx(ctx: GenerationContext) -> str:
    items = review_checklist_for(ctx.article_type) if ctx.article_type else []
    return "\n".join(f"- {item}" for item in items)


def _section_role_options_for_ctx(ctx: GenerationContext) -> str:
    catalog = section_roles_catalog(ctx.article_type)
    roles = allowed_section_roles(ctx.article_type)
    return "、".join(f"{role}（{catalog.get(role, role)}）" for role in roles)


def _outline_guidance_for_ctx(ctx: GenerationContext) -> str:
    meta = get_article_type(ctx.article_type) if ctx.article_type else None
    if not meta:
        return ""
    return str(meta.get("outline_guidance") or "")


def _type_style_vars(ctx: GenerationContext) -> dict[str, Any]:
    """文章类型与结构化风格相关的模板变量（各阶段共用，保证 Prompt 口径一致）。"""
    review_profile = (
        quality_review_profile_for(ctx.article_type) if ctx.article_type else {}
    )
    return {
        "common_technical_rules": render_common_technical_rules(),
        "benchmark_evidence_rules": render_benchmark_evidence_rules(),
        "article_type": ctx.article_type or "",
        "article_type_label": article_type_label(ctx.article_type) if ctx.article_type else "",
        "article_type_guidance": _article_type_guidance_for_ctx(ctx),
        "author_style_guidance": _style_guidance_for_ctx(ctx),
        "author_style_context": _author_style_context_for_ctx(ctx),
        "review_checklist": _review_checklist_text_for_ctx(ctx),
        "quality_review_profile": review_profile,
        "quality_review_guidance": (
            render_quality_review_guidance(ctx.article_type) if ctx.article_type else ""
        ),
        "quality_claim_policy": (
            quality_claim_policy_for(ctx.article_type) if ctx.article_type else {}
        ),
        "section_role_options": _section_role_options_for_ctx(ctx),
        "outline_guidance": _outline_guidance_for_ctx(ctx),
        "brief_strategy": brief_strategy_for_type(ctx.article_type),
        "brief_strategy_guidance": render_brief_strategy_guidance(ctx.article_type),
        "outline_strategy": outline_strategy_for_type(ctx.article_type),
        "outline_strategy_guidance": render_outline_strategy_guidance(ctx.article_type),
        "target_words_guidance": target_words_guidance_for_type(
            ctx.article_type, ctx.target_words
        ),
        # 发布平台表达风格（与文章体裁正交）：只影响段落/语言/标题节奏/开头结尾/Emoji/阅读体验
        "platform": normalize_platform(ctx.platform),
        "platform_style_profile": platform_style_profile_for(ctx.platform),
        "platform_style_guidance": render_platform_style_guidance(
            ctx.platform, article_type=ctx.article_type or ""
        ),
        "platform_quality_checks": render_platform_quality_checks(ctx.platform),
    }


def _project_url_for_ctx(
    ctx: GenerationContext,
    facts: list[dict[str, Any]] | None = None,
) -> str:
    """项目推荐结尾可用的真实项目地址（只取来源/事实中已有的 URL，不编造）。"""
    material = ctx.material if isinstance(ctx.material, dict) else {}
    candidates: list[Any] = []
    for source in material.get("sources") or []:
        if isinstance(source, dict):
            candidates.append(source.get("url"))
    source_row = material.get("source_row")
    if isinstance(source_row, dict):
        candidates.append(source_row.get("url"))
    analysis = material.get("github_analysis")
    if isinstance(analysis, dict):
        candidates.append(analysis.get("repo_url"))
    for fact in facts or []:
        if isinstance(fact, dict):
            candidates.append(fact.get("source_url") or fact.get("url"))
    for raw in candidates:
        url = str(raw or "").strip()
        if url.startswith(("http://", "https://")):
            return url
    # 手动粘贴素材没有 source 行时，从素材正文里提取明确写出的第一个 URL。
    match = re.search(r"https?://[^\s)\]}>\"']+", str(material.get("material_text") or ""))
    return match.group(0).rstrip(".,;，。；") if match else ""


def _targeted_evidence_for_section(ctx: GenerationContext, section_id: str) -> str:
    """写作阶段注入本章定向检索证据包（事实 + 源码摘录 + 素材片段）。"""
    data = ctx.targeted_evidence if isinstance(ctx.targeted_evidence, dict) else {}
    by_section = data.get("by_section") if isinstance(data.get("by_section"), dict) else {}
    bundle = by_section.get(str(section_id))
    if not isinstance(bundle, dict):
        return ""
    parts: list[str] = []
    facts = bundle.get("facts") or []
    if facts:
        parts.append("定向事实：" + json.dumps(facts[:10], ensure_ascii=False))
    if bundle.get("source_evidence_prompt"):
        parts.append(str(bundle["source_evidence_prompt"])[:2400])
    if bundle.get("material_excerpt"):
        parts.append("定向素材片段：\n" + str(bundle["material_excerpt"])[:1600])
    if bundle.get("scope_instruction"):
        parts.append("证据边界：" + str(bundle["scope_instruction"]))
    return "\n".join(parts)[:4200]


def _quality_trace_for_ctx(
    ctx: GenerationContext,
    stage_key: str,
    before_content: str,
    after_content: str,
    *,
    prompt_meta: dict[str, Any] | None = None,
    extra_after_issues: list[dict[str, Any]] | None = None,
    attempted_after_content: str | None = None,
    reverted: bool = False,
) -> dict[str, Any]:
    """阶段级质量回归 trace：比较前后正文的 Claim 与风险问题。"""
    facts = ((ctx.outputs.get("fact_extraction") or {}).get("facts") or [])
    return build_stage_quality_trace(
        stage_key,
        before_content,
        after_content,
        facts,
        _ctx_sources(ctx),
        prompt_meta=prompt_meta,
        extra_after_issues=extra_after_issues,
        attempted_after_content=attempted_after_content,
        reverted=reverted,
    )


def _semantic_stage_output(
    stage: str,
    regressions: list[dict[str, Any]] | None = None,
    repairs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """阶段语义保护审计摘要：记录触发阶段、原始/修改文本、Claim 与修复动作。"""
    regressions = [item for item in (regressions or []) if isinstance(item, dict)]
    repairs = [item for item in (repairs or []) if isinstance(item, dict)]
    return {
        "stage": stage,
        "trigger_stage": stage,
        "blocked": bool(regressions),
        "regression_count": len(regressions),
        "repair_count": len(repairs),
        "regressions": regressions[:30],
        "repairs": repairs[:30],
    }


def _collect_quality_traces(
    outputs: dict[str, Any], final_trace: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """按阶段顺序收集质量 trace；历史 Run 缺 trace 时静默跳过（兼容旧数据）。"""
    traces: list[dict[str, Any]] = []
    for stage in STAGE_SEQUENCE:
        output = outputs.get(stage)
        if not isinstance(output, dict):
            continue
        trace = output.get("quality_trace")
        if isinstance(trace, dict) and trace.get("stage"):
            traces.append(trace)
    if final_trace and all(trace.get("stage") != final_trace.get("stage") for trace in traces):
        traces.append(final_trace)
    return traces


def _collect_semantic_stage_logs(
    outputs: dict[str, Any],
    extra_regressions: list[dict[str, Any]] | None = None,
    extra_repairs: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按阶段顺序聚合语义回归与段落回退记录，供 final_validation 展示完整链路。"""
    regressions: list[dict[str, Any]] = []
    repairs: list[dict[str, Any]] = []
    seen_reg: set[tuple[str, str, str, str]] = set()
    seen_rep: set[tuple[str, str, str, str]] = set()

    def add_reg(item: dict[str, Any], stage: str) -> None:
        if not isinstance(item, dict):
            return
        record = dict(item)
        record.setdefault("trigger_stage", stage)
        record.setdefault("stage", stage)
        key = (
            str(record.get("trigger_stage") or stage),
            str(record.get("rule") or ""),
            str(record.get("claim_id") or ""),
            str(record.get("modified_text") or record.get("revised_text") or ""),
        )
        if key in seen_reg:
            return
        seen_reg.add(key)
        regressions.append(record)

    def add_repair(item: dict[str, Any], stage: str) -> None:
        if not isinstance(item, dict):
            return
        record = dict(item)
        record.setdefault("trigger_stage", stage)
        record.setdefault("stage", stage)
        key = (
            str(record.get("trigger_stage") or stage),
            str(record.get("rule") or ""),
            str(record.get("claim_id") or ""),
            str(record.get("modified_text") or record.get("revised_text") or ""),
        )
        if key in seen_rep:
            return
        seen_rep.add(key)
        repairs.append(record)

    for stage in STAGE_SEQUENCE:
        output = outputs.get(stage)
        if not isinstance(output, dict):
            continue
        semantic_guard = output.get("semantic_guard")
        if isinstance(semantic_guard, dict):
            for item in semantic_guard.get("regressions") or []:
                add_reg(item, stage)
            for item in semantic_guard.get("repairs") or []:
                add_repair(item, stage)
        for item in output.get("semantic_repairs") or []:
            add_repair(item, stage)
    for item in extra_regressions or []:
        add_reg(item, "final_validation")
    for item in extra_repairs or []:
        add_repair(item, "final_validation")
    return regressions, repairs


def _assembled_content(ctx: GenerationContext) -> str:
    """当前最新正文：style_polish 生效时优先于 article_assembly（后续审查/修订都基于它）。"""
    polished = ctx.outputs.get("style_polish")
    if isinstance(polished, dict):
        polished_content = str(polished.get("content") or "").strip()
        if polished_content and not polished.get("skipped"):
            return polished_content
    assembled = ctx.outputs.get("article_assembly") or {}
    return str(assembled.get("content") or "")


# ---------------------------------------------------------------------------
# 作者品牌确定性应用辅助（Program-controlled opening / ending / signature）
# ---------------------------------------------------------------------------


def _brand_config_for_ctx(ctx: GenerationContext) -> dict:
    """取本次运行固化的有效品牌配置；faithful 模式固定返回空（不注入品牌）。"""
    if ctx.mode == "faithful":
        return {}
    config = ctx.author_brand or {}
    if not config and ctx.writing_context is not None:
        config = dict(ctx.writing_context.author_brand or {})
    return dict(config) if isinstance(config, dict) else {}


def _brand_article_title(ctx: GenerationContext) -> str:
    return str(
        ctx.extra.get("selected_title")
        or ctx.material.get("manual_title")
        or ctx.material.get("title")
        or ""
    )


def _brand_article_category(ctx: GenerationContext) -> str:
    return str(ctx.article_type or ctx.mode or "")


def _add_warning_once(ctx: GenerationContext, message: str) -> None:
    if message and message not in ctx.warnings:
        ctx.warnings.append(message)


def _brand_report_summary(report: dict) -> dict:
    return {
        "enabled": report.get("enabled", {}),
        "applied": report.get("applied", {}),
        "present": report.get("present", {}),
        "duplicate_warnings": report.get("duplicate_warnings", []),
        "warnings": report.get("warnings", []),
        "template_errors": report.get("template_errors", {}),
    }


def _apply_author_brand(
    ctx: GenerationContext,
    content: str,
    *,
    article_title: str | None = None,
    article_category: str | None = None,
) -> dict:
    config = _brand_config_for_ctx(ctx)
    report = apply_brand_to_content_detailed(
        content,
        config,
        article_title=_brand_article_title(ctx) if article_title is None else article_title,
        article_category=(
            _brand_article_category(ctx) if article_category is None else article_category
        ),
    )
    for warning in report["warnings"]:
        _add_warning_once(ctx, f"作者品牌：{warning}")
    return report


def _sources_summary(ctx: GenerationContext) -> list[dict]:
    normalized = normalize_sources(_ctx_sources(ctx), **_material_kwargs(ctx))
    return [
        {
            "source_id": str(item.get("id") or ""),
            "source_title": str(item.get("title") or item.get("url") or "未命名来源"),
            "source_url": str(item.get("url") or ""),
            "source_type": str(item.get("source_type") or ""),
        }
        for item in normalized
    ]


def _github_source_files(ctx: GenerationContext) -> list[str]:
    analysis = ctx.material.get("github_analysis")
    if not isinstance(analysis, dict):
        return []
    paths: list[str] = []
    for item in ((analysis.get("sampling") or {}).get("files") or []):
        if isinstance(item, dict) and item.get("path"):
            paths.append(str(item["path"]))
    return paths[:30]


# ---------------------------------------------------------------------------
# 上下文管理辅助（Prompt 03：按阶段/章节选素材、选事实、截断告警）
# ---------------------------------------------------------------------------


def _record_context(
    ctx: GenerationContext,
    stage_key: str,
    label: str,
    info: dict[str, Any],
    *,
    kind: str = "truncation",
    warning: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    entry: dict[str, Any] = {"stage": stage_key, "label": label, "kind": kind}
    for key, value in (info or {}).items():
        if key in ("truncated", "original_chars", "kept_chars", "omitted_chars",
                   "skipped_code_blocks", "skipped_quotes", "protected_truncated"):
            entry[key] = value
    if extra:
        entry.update(extra)
    ctx.context_report.append(entry)
    if warning and warning not in ctx.warnings:
        ctx.warnings.append(warning)


def _ctx_truncate(
    ctx: GenerationContext, stage_key: str, text: str, budget: int, label: str
) -> str:
    """安全截断 + 明确告警（记录到 ctx.context_report 与 ctx.warnings）。"""
    clipped, info = safe_truncate(text, budget, label)
    if info.get("truncated"):
        warning = (
            f"上下文截断（{stage_key}·{label}）：保留前 {info['kept_chars']}/"
            f"{info['original_chars']} 字符，省略 {info['omitted_chars']} 字符"
        )
        skipped_code = int(info.get("skipped_code_blocks") or 0)
        skipped_quote = int(info.get("skipped_quotes") or 0)
        if skipped_code or skipped_quote:
            warning += f"，跳过 {skipped_code} 个代码块、{skipped_quote} 个引用块（避免块内截断）"
        if info.get("protected_truncated"):
            warning += "；含超出预算的代码块/引用被截断（内容不完整）"
        _record_context(ctx, stage_key, label, info, warning=warning)
    return clipped


def _select_compact_facts(
    ctx: GenerationContext,
    stage_key: str,
    facts: list[dict],
    budget: int,
    label: str,
) -> tuple[list[dict], int]:
    """按预算选择完整事实条目（绝不切半条事实/证据），超出时明确告警。"""
    compact = compact_facts_for_prompt(_writing_facts(ctx, facts), limit=60, excerpt_chars=160)
    if not compact:
        return [], 0
    selected: list[dict] = []
    used = 2
    for item in compact:
        size = len(json.dumps(item, ensure_ascii=False)) + 2
        if selected and used + size > budget:
            break
        selected.append(item)
        used += size
    omitted = len(compact) - len(selected)
    if omitted:
        selected_ids = {str(item.get("fact_id") or "") for item in selected}
        omitted_fact_ids = [
            str(item.get("fact_id"))
            for item in compact
            if item.get("fact_id") and str(item.get("fact_id")) not in selected_ids
        ]
        warning = (
            f"上下文截断（{stage_key}·{label}）：保留 {len(selected)}/{len(compact)} "
            f"条完整事实，省略 {omitted} 条（不拆分事实条目与证据）"
        )
        _record_context(
            ctx,
            stage_key,
            label,
            {
                "truncated": True,
                "original_chars": len(json.dumps(compact, ensure_ascii=False)),
                "kept_chars": len(json.dumps(selected, ensure_ascii=False)),
                "omitted_chars": 0,
                "skipped_code_blocks": 0,
                "skipped_quotes": 0,
                "protected_truncated": False,
            },
            warning=warning,
            extra={
                "facts_total": len(compact),
                "facts_kept": len(selected),
                "facts_omitted": omitted,
                "omitted_fact_ids": omitted_fact_ids,
                "budget": budget,
            },
        )
    return selected, len(compact)


# 长素材事实提取：按段落分块逐块提取，避免 head-only 截断丢掉素材后半部分
MAX_FACT_EXTRACTION_CHUNKS = 10
MAX_MERGED_FACTS = 60


def _split_material_chunks(
    text: str, chunk_chars: int, max_chunks: int = MAX_FACT_EXTRACTION_CHUNKS
) -> tuple[list[str], bool]:
    """把素材按 Markdown 段落边界切成不超过 chunk_chars 的块。

    返回 (chunks, truncated)：仅当块数超过 max_chunks 时截断并返回 truncated=True。
    块内不切断代码块/引用块；单个超长块按字符硬切兜底。
    """
    if chunk_chars <= 0 or len(text) <= chunk_chars:
        return ([text] if text else []), False
    blocks = split_markdown_blocks(text)
    if not blocks:
        return [text[:chunk_chars]], len(text) > chunk_chars
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for block in blocks:
        pieces = [block]
        if len(block) > chunk_chars:
            pieces = [
                block[i : i + chunk_chars] for i in range(0, len(block), chunk_chars)
            ]
        for piece in pieces:
            piece_size = len(piece) + 2
            if current and size + piece_size > chunk_chars:
                chunks.append("\n\n".join(current))
                current, size = [], 0
            current.append(piece)
            size += piece_size
    if current:
        chunks.append("\n\n".join(current))
    truncated = len(chunks) > max_chunks
    return chunks[:max_chunks], truncated


def _merge_chunk_facts(
    chunk_fact_lists: list[list[dict]], limit: int = MAX_MERGED_FACTS
) -> list[dict]:
    """合并各分块提取的事实：轮询交错保留各段覆盖度，按 fact_text 去重并重编 fact_id。"""
    seen: set[str] = set()
    merged: list[dict] = []
    max_len = max((len(items) for items in chunk_fact_lists), default=0)
    for position in range(max_len):
        for items in chunk_fact_lists:
            if position >= len(items):
                continue
            item = items[position]
            text = str(
                item.get("fact_text")
                or item.get("fact")
                or item.get("value")
                or ""
            )
            key = re.sub(r"\s+", "", text).lower()
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(item)
            if len(merged) >= limit:
                break
        if len(merged) >= limit:
            break
    renumbered: list[dict] = []
    for index, item in enumerate(merged, start=1):
        clone = dict(item)
        clone["fact_id"] = f"fact-{index}"
        renumbered.append(clone)
    return renumbered


def _dedupe_strings(items: list[Any], limit: int) -> list[str]:
    out: list[str] = []
    for item in items:
        value = str(item).strip()
        if value and value not in out:
            out.append(value)
        if len(out) >= limit:
            break
    return out


def _keywords(texts: list[Any]) -> set[str]:
    tokens: set[str] = set()
    for text in texts:
        value = str(text or "")
        for match in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]{1,}", value):
            tokens.add(match.lower())
        for run in re.findall(r"[\u4e00-\u9fff]{2,}", value):
            if len(run) <= 4:
                tokens.add(run)
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    return {token for token in tokens if len(token) >= 2}


_GHA_SECTION_IMPORTANCE = {
    "project_overview": 0.95,
    "features": 0.95,
    "key_implementation_details": 0.90,
    "architecture": 0.85,
    "important_files": 0.80,
    "project_highlights": 0.70,
    "installation": 0.65,
    "references": 0.45,
    "limitations": 0.35,
}

_GHA_LOCATION_RE = re.compile(r":(\d+)(?:-(\d+))?$")


def _gha_json_size(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False))


def _gha_clip(text: Any, limit: int | None) -> str:
    value = str(text or "")
    if limit is None:
        return value
    if limit <= 0:
        return ""
    if len(value) <= limit:
        return value
    return value[:limit].rstrip()


def _gha_clean_text(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _gha_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _gha_parse_location(value: Any) -> tuple[str, int | None, int | None]:
    text = str(value or "").strip()
    if not text:
        return "", None, None
    match = _GHA_LOCATION_RE.search(text)
    if not match:
        return text, None, None
    path = text[: match.start()].strip()
    start = int(match.group(1))
    end = int(match.group(2) or start)
    return path, start, end


def _gha_file_evidence_type(path: str, category: str) -> str:
    lowered = path.lower()
    if category == "readme" or lowered.rsplit("/", 1)[-1] in ("readme.md", "readme.rst", "readme"):
        return "README"
    if category == "doc" or lowered.endswith((".md", ".rst", ".txt")):
        return "DOCUMENTATION"
    return "SOURCE_CODE"


def _gha_infer_category(evidence_type: str, category: str = "") -> str:
    if category:
        return category
    etype = str(evidence_type or "").upper()
    if etype == "README":
        return "readme"
    if etype == "DOCUMENTATION":
        return "doc"
    if etype == "SOURCE_CODE":
        return "source"
    return "other"


def _gha_default_relevance(
    evidence_type: str,
    path: str,
    line_start: int | None,
    line_end: int | None,
    claim_summary: str,
) -> float:
    score = 0.50
    etype = str(evidence_type or "").upper()
    if etype == "SOURCE_CODE":
        score += 0.15
    elif etype == "README":
        score += 0.10
    elif etype == "DOCUMENTATION":
        score += 0.08
    if line_start is not None and line_end is not None:
        score += 0.10
    if claim_summary:
        score += 0.10
    basename = str(path or "").lower().rsplit("/", 1)[-1]
    if any(
        token in basename
        for token in ("main", "index", "app", "core", "engine", "router", "server", "cli", "api")
    ):
        score += 0.05
    return round(min(1.0, max(0.0, score)), 3)


def _gha_parse_relevance(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number > 1.0:
        number = number / 100.0 if number <= 100.0 else 1.0
    return round(min(1.0, max(0.0, number)), 3)


def _gha_raw_relevance(item: dict) -> float | None:
    """读取显式重要性字段（兼容不同版本的 analysis JSON）。"""
    for key in ("relevance", "relevance_score", "importance", "score", "priority"):
        if key not in item:
            continue
        parsed = _gha_parse_relevance(item.get(key))
        if parsed is not None:
            return parsed
    return None


def _gha_section_importance(sec: dict, evidence_count: int) -> float:
    for key in ("importance", "relevance", "relevance_score", "score"):
        parsed = _gha_parse_relevance(sec.get(key))
        if parsed is not None:
            return parsed
    key = str(sec.get("key") or "").lower()
    score = _GHA_SECTION_IMPORTANCE.get(key, 0.55)
    if score == 0.55:
        if any(token in key for token in ("feature", "overview")):
            score = 0.85
        elif any(token in key for token in ("arch", "impl", "core", "usage")):
            score = 0.78
    score += min(0.10, evidence_count * 0.03)
    if len(str(sec.get("content") or "")) >= 120:
        score += 0.04
    return round(min(1.0, max(0.0, score)), 3)


def _gha_extract_path(item: dict) -> tuple[str, int | None, int | None]:
    line_start = _gha_int(item.get("line_start"))
    line_end = _gha_int(item.get("line_end"))
    path = str(
        item.get("path") or item.get("file_path") or item.get("source_path") or ""
    ).strip()
    if path:
        return path, line_start, line_end
    kind = str(item.get("kind") or "").lower()
    for key in ("location", "ref"):
        candidate = str(item.get(key) or "").strip()
        if not candidate:
            continue
        parsed_path, parsed_start, parsed_end = _gha_parse_location(candidate)
        if not parsed_path:
            continue
        if kind in ("api", "heuristic") and key == "ref":
            continue
        if candidate.startswith(("http://", "https://")):
            continue
        if (
            kind in ("file", "readme", "doc", "documentation", "source_code")
            or key == "location"
            or "/" in parsed_path
            or bool(re.search(r"\.[A-Za-z0-9]{1,8}$", parsed_path))
        ):
            return (
                parsed_path,
                line_start if line_start is not None else parsed_start,
                line_end if line_end is not None else parsed_end,
            )
    return "", line_start, line_end


def _compact_github_analysis_payload(
    analysis: Any, budget: int
) -> tuple[dict | None, dict[str, Any]]:
    """压缩 GitHub 仓库分析并返回 (compact_analysis, compression_report)。

    四类内容严格按优先级保留：元数据 > 证据索引 > 文件路径/行号 > 章节摘要 >
    章节详细内容 > 次要描述。证据索引/文件列表按重要性排序，预算不足时优先
    压缩描述与详细正文，只有最小必要索引仍超预算时才降级删减并显式标记。
    """
    if not isinstance(analysis, dict) or not analysis:
        return None, {}
    budget = max(0, int(budget or 0))
    original_size = _gha_json_size(analysis)

    raw_sections = analysis.get("sections") or []
    if not isinstance(raw_sections, list):
        raw_sections = []
    raw_sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    raw_files = raw_sampling.get("files") or []
    if not isinstance(raw_files, list):
        raw_files = []

    # ---- 规范化采样文件（保留原始顺序作为同分稳定排序依据）----
    files: list[dict[str, Any]] = []
    file_by_path: dict[str, dict[str, Any]] = {}
    for order, raw in enumerate(raw_files):
        if not isinstance(raw, dict):
            continue
        path = str(raw.get("path") or "").strip()
        if not path:
            continue
        category = str(raw.get("category") or "source")
        evidence_type = str(raw.get("evidence_type") or _gha_file_evidence_type(path, category))
        item: dict[str, Any] = {
            "path": path,
            "category": category,
            "evidence_type": evidence_type,
            "_order": order,
            "_relevance": None,
            "_explicit_relevance": _gha_raw_relevance(raw),
            "_chars": raw.get("chars"),
            "_line_start": _gha_int(raw.get("line_start")),
            "_line_end": _gha_int(raw.get("line_end")),
            "_excerpt": str(raw.get("excerpt") or ""),
        }
        files.append(item)
        file_by_path.setdefault(path, item)
    original_files = len(files)

    # ---- 证据索引收集：新格式 evidence_index + sampling.files + sections.evidence ----
    evidence: list[dict[str, Any]] = []
    evidence_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    evidence_by_path: dict[str, list[dict[str, Any]]] = {}
    evidence_by_id: dict[str, dict[str, Any]] = {}
    id_counter = 1

    def _make_id(preferred: Any = None) -> str:
        nonlocal id_counter
        if preferred not in (None, ""):
            candidate = str(preferred)
            if candidate not in evidence_by_id:
                return candidate
        while True:
            candidate = f"e{id_counter}"
            id_counter += 1
            if candidate not in evidence_by_id:
                return candidate

    def _find_evidence(
        path: str, line_start: int | None, line_end: int | None
    ) -> dict[str, Any] | None:
        if line_start is not None or line_end is not None:
            exact = evidence_by_key.get((path, line_start, line_end))
            if exact is not None:
                return exact
        candidates = evidence_by_path.get(path) or []
        if not candidates:
            return None
        if line_start is not None:
            for cand in candidates:
                if cand.get("line_start") == line_start and cand.get("line_end") == line_end:
                    return cand
        if len(candidates) == 1:
            return candidates[0]
        return None

    def _add_evidence(
        *,
        path: str,
        line_start: int | None,
        line_end: int | None,
        evidence_type: str,
        category: str,
        claim_summary: str,
        excerpt: str = "",
        relevance: float | None = None,
        evidence_id: Any = None,
        order: int = 0,
    ) -> dict[str, Any] | None:
        path = str(path or "").strip()
        if not path:
            return None
        if line_start is not None and line_end is None:
            line_end = line_start
        if line_end is not None and line_start is None:
            line_start = line_end
        etype = str(evidence_type or _gha_file_evidence_type(path, category)).upper()
        if etype not in ("README", "DOCUMENTATION", "SOURCE_CODE", "API", "HEURISTIC"):
            etype = "SOURCE_CODE"
        cat = _gha_infer_category(etype, category)
        summary = _gha_clean_text(claim_summary)
        existing = _find_evidence(path, line_start, line_end)
        if existing is not None:
            if existing.get("line_start") is None and line_start is not None:
                existing["line_start"] = line_start
                existing["line_end"] = line_end
            if not existing.get("category"):
                existing["category"] = cat
            if not existing.get("claim_summary") and summary:
                existing["claim_summary"] = summary
            if not existing.get("evidence_type"):
                existing["evidence_type"] = etype
            if relevance is not None and not existing.get("_explicit_relevance"):
                existing["relevance"] = relevance
                existing["_explicit_relevance"] = True
            return existing
        key = (path, line_start, line_end)
        item = {
            "evidence_id": _make_id(evidence_id),
            "path": path,
            "evidence_type": etype,
            "line_start": line_start,
            "line_end": line_end,
            "category": cat,
            "relevance": relevance
            if relevance is not None
            else _gha_default_relevance(etype, path, line_start, line_end, summary),
            "claim_summary": summary,
            "_excerpt": str(excerpt or ""),
            "_order": order,
            "_explicit_relevance": relevance is not None,
        }
        evidence.append(item)
        evidence_by_id[item["evidence_id"]] = item
        evidence_by_key[key] = item
        evidence_by_path.setdefault(path, []).append(item)
        return item

    raw_evidence_index = analysis.get("evidence_index")
    if isinstance(raw_evidence_index, list):
        for order, raw in enumerate(raw_evidence_index):
            if not isinstance(raw, dict):
                continue
            path, line_start, line_end = _gha_extract_path(raw)
            if not path:
                continue
            file_info = file_by_path.get(path) or {}
            category = str(
                raw.get("category")
                or file_info.get("category")
                or _gha_infer_category(str(raw.get("evidence_type") or ""), "")
            )
            evidence_type = str(
                raw.get("evidence_type")
                or file_info.get("evidence_type")
                or _gha_file_evidence_type(path, category)
            )
            claim = (
                raw.get("claim_summary")
                or raw.get("summary")
                or raw.get("claim")
                or raw.get("excerpt")
                or file_info.get("_excerpt")
                or ""
            )
            _add_evidence(
                path=path,
                line_start=line_start,
                line_end=line_end,
                evidence_type=evidence_type,
                category=category,
                claim_summary=str(claim),
                excerpt=str(raw.get("excerpt") or ""),
                relevance=_gha_raw_relevance(raw),
                evidence_id=raw.get("evidence_id") or raw.get("ev_id") or raw.get("id"),
                order=order,
            )

    # 旧版/新格式 sampling.files 都补充进证据索引（路径、分类、行号、摘录）
    for file_order, file_info in enumerate(files):
        path = file_info["path"]
        line_start = file_info.get("_line_start")
        line_end = file_info.get("_line_end")
        excerpt = str(file_info.get("_excerpt") or "")
        existing = _find_evidence(path, line_start, line_end)
        if existing is None:
            # 只有单条同路径证据时复用，避免同一文件生成重复索引项
            same_path = evidence_by_path.get(path) or []
            if len(same_path) == 1 and (
                line_start is None or same_path[0].get("line_start") is None
            ):
                existing = same_path[0]
        if existing is not None:
            if existing.get("line_start") is None and line_start is not None:
                existing["line_start"] = line_start
                existing["line_end"] = line_end
            if not existing.get("claim_summary") and excerpt:
                existing["claim_summary"] = _gha_clean_text(excerpt)
            if not existing.get("category"):
                existing["category"] = file_info["category"]
            if not existing.get("evidence_type"):
                existing["evidence_type"] = file_info["evidence_type"]
            if (
                file_info.get("_explicit_relevance") is not None
                and not existing.get("_explicit_relevance")
            ):
                existing["relevance"] = file_info["_explicit_relevance"]
                existing["_explicit_relevance"] = True
            continue
        _add_evidence(
            path=path,
            line_start=line_start,
            line_end=line_end,
            evidence_type=file_info["evidence_type"],
            category=file_info["category"],
            claim_summary=excerpt,
            excerpt=excerpt,
            relevance=file_info.get("_explicit_relevance"),
            order=1000 + file_order,
        )

    # 旧版分析可能没有 evidence_index：从 sections.evidence 补建并建立章节关联
    section_evidence_ids: dict[int, list[str]] = {}
    for sec_index, raw_sec in enumerate(raw_sections):
        if not isinstance(raw_sec, dict):
            continue
        ids: list[str] = []
        for ev_index, raw_ev in enumerate(raw_sec.get("evidence") or []):
            if isinstance(raw_ev, str):
                matched = evidence_by_id.get(raw_ev)
                if matched:
                    ids.append(str(matched["evidence_id"]))
                continue
            if not isinstance(raw_ev, dict):
                continue
            path, line_start, line_end = _gha_extract_path(raw_ev)
            if not path:
                continue
            file_info = file_by_path.get(path) or {}
            kind = str(raw_ev.get("kind") or "").lower()
            evidence_type = str(
                raw_ev.get("evidence_type")
                or file_info.get("evidence_type")
                or ("README" if kind == "readme" else "SOURCE_CODE")
            )
            category = str(
                raw_ev.get("category")
                or file_info.get("category")
                or _gha_infer_category(evidence_type, "")
            )
            claim = (
                raw_ev.get("claim_summary")
                or raw_ev.get("excerpt")
                or raw_ev.get("summary")
                or ""
            )
            added = _add_evidence(
                path=path,
                line_start=line_start,
                line_end=line_end,
                evidence_type=evidence_type,
                category=category,
                claim_summary=str(claim),
                excerpt=str(raw_ev.get("excerpt") or ""),
                relevance=_gha_raw_relevance(raw_ev),
                evidence_id=raw_ev.get("evidence_id"),
                order=2000 + sec_index * 10 + ev_index,
            )
            if added is not None:
                ids.append(str(added["evidence_id"]))
        if ids:
            section_evidence_ids[sec_index] = ids

    # 最终章节证据引用解析（兼容旧数据里 section.evidence 只有 kind/ref/path）
    for sec_index, raw_sec in enumerate(raw_sections):
        if not isinstance(raw_sec, dict):
            continue
        ids = section_evidence_ids.setdefault(sec_index, [])
        for raw_id in raw_sec.get("evidence_ids") or []:
            text = str(raw_id)
            if text in evidence_by_id and text not in ids:
                ids.append(text)
        if ids:
            continue
        for raw_ev in raw_sec.get("evidence") or []:
            if not isinstance(raw_ev, dict):
                continue
            path, line_start, line_end = _gha_extract_path(raw_ev)
            if not path:
                continue
            matched = _find_evidence(path, line_start, line_end)
            if matched and str(matched["evidence_id"]) not in ids:
                ids.append(str(matched["evidence_id"]))

    # 证据补齐默认重要性、按证据重要性排序（高 -> 低，稳定）
    for item in evidence:
        if not item.get("category"):
            item["category"] = _gha_infer_category(item.get("evidence_type") or "")
        if not item.get("_explicit_relevance"):
            item["relevance"] = _gha_default_relevance(
                str(item.get("evidence_type") or ""),
                str(item.get("path") or ""),
                item.get("line_start"),
                item.get("line_end"),
                str(item.get("claim_summary") or ""),
            )
    evidence.sort(key=lambda item: (-float(item["relevance"]), int(item["_order"])))
    original_evidence = len(evidence)

    # 文件索引按对应证据重要性排序（不按原始顺序/末尾 pop）
    for file_info in files:
        same_path = evidence_by_path.get(file_info["path"]) or []
        explicit_evidence = [
            float(item["relevance"])
            for item in same_path
            if item.get("_explicit_relevance")
        ]
        if explicit_evidence:
            file_info["_relevance"] = max(explicit_evidence)
        elif file_info.get("_explicit_relevance") is not None:
            file_info["_relevance"] = float(file_info["_explicit_relevance"])
        elif same_path:
            file_info["_relevance"] = max(float(item["relevance"]) for item in same_path)
        else:
            file_info["_relevance"] = _gha_default_relevance(
                file_info["evidence_type"],
                file_info["path"],
                file_info.get("_line_start"),
                file_info.get("_line_end"),
                file_info.get("_excerpt") or "",
            )
    files.sort(key=lambda item: (-float(item["_relevance"]), int(item["_order"])))

    # ---- 章节摘要规范化 ----
    sections: list[dict[str, Any]] = []
    for sec_index, raw_sec in enumerate(raw_sections):
        if not isinstance(raw_sec, dict):
            continue
        key = str(raw_sec.get("key") or raw_sec.get("section_key") or f"section-{sec_index + 1}")
        title = str(raw_sec.get("title") or key)
        content = str(raw_sec.get("content") or raw_sec.get("content_detail") or "")
        raw_summary = raw_sec.get("content_summary")
        if raw_summary not in (None, ""):
            summary = _gha_clean_text(raw_summary)
        else:
            summary = _gha_clean_text(content)
        if len(summary) > 240:
            summary = summary[:240].rstrip()
        ids = section_evidence_ids.get(sec_index, [])
        deduped_ids: list[str] = []
        for eid in ids:
            if eid in evidence_by_id and eid not in deduped_ids:
                deduped_ids.append(eid)
        item = {
            "key": key,
            "title": title,
            "content_summary": summary,
            "evidence_ids": deduped_ids,
            "importance": _gha_section_importance(raw_sec, len(deduped_ids)),
            "_content": content,
            "_order": sec_index,
        }
        sections.append(item)
    original_sections = len(sections)

    # ---- 压缩状态与重建 ----
    state: dict[str, Any] = {
        "note": bool(analysis.get("note")),
        "file_chars": True,
        "file_basic": False,
        "include_section_summary": True,
        "section_summary_limit": None,
        "include_evidence_summary": True,
        "evidence_summary_limit": None,
        "include_sections": True,
        "contents": {},
    }
    metadata: dict[str, Any] = {}
    for key in ("project", "repo_url", "branch", "commit_sha"):
        if analysis.get(key) not in (None, ""):
            metadata[key] = analysis.get(key)
    note_text = str(analysis.get("note") or "")
    dropped_evidence_ids: list[str] = []
    dropped_file_paths: list[str] = []
    dropped_sections: list[str] = []
    reasons: list[str] = []

    def _add_reason(reason: str) -> None:
        if reason not in reasons:
            reasons.append(reason)

    def _active_evidence_ids() -> set[str]:
        return {str(item["evidence_id"]) for item in evidence}

    def _build() -> dict[str, Any]:
        out: dict[str, Any] = dict(metadata)
        if state["note"] and note_text:
            out["note"] = note_text
        if evidence:
            ev_out: list[dict[str, Any]] = []
            for item in evidence:
                entry: dict[str, Any] = {
                    "evidence_id": item["evidence_id"],
                    "path": item["path"],
                    "evidence_type": item.get("evidence_type") or "SOURCE_CODE",
                }
                if item.get("line_start") is not None:
                    entry["line_start"] = item["line_start"]
                if item.get("line_end") is not None:
                    entry["line_end"] = item["line_end"]
                entry["category"] = item.get("category") or "other"
                entry["relevance"] = item.get("relevance", 0.5)
                if state["include_evidence_summary"]:
                    entry["claim_summary"] = _gha_clip(
                        item.get("claim_summary") or "", state["evidence_summary_limit"]
                    )
                ev_out.append(entry)
            out["evidence_index"] = ev_out
        if files:
            file_out: list[dict[str, Any]] = []
            for item in files:
                entry = {"path": item["path"]}
                if not state["file_basic"]:
                    entry["category"] = item.get("category") or "source"
                    entry["evidence_type"] = item.get("evidence_type") or "SOURCE_CODE"
                if item.get("_line_start") is not None:
                    entry["line_start"] = item["_line_start"]
                if item.get("_line_end") is not None:
                    entry["line_end"] = item["_line_end"]
                if (
                    not state["file_basic"]
                    and state["file_chars"]
                    and item.get("_chars") is not None
                ):
                    entry["chars"] = item.get("_chars")
                file_out.append(entry)
            out["sampling"] = {"files": file_out}
        if state.get("include_sections", True):
            active_ids = _active_evidence_ids()
            sec_out: list[dict[str, Any]] = []
            for sec in sections:
                entry: dict[str, Any] = {"key": sec["key"], "title": sec["title"]}
                if state["include_section_summary"]:
                    entry["content_summary"] = _gha_clip(
                        sec.get("content_summary") or "", state["section_summary_limit"]
                    )
                ids = [eid for eid in sec["evidence_ids"] if eid in active_ids]
                entry["evidence_ids"] = ids
                entry["importance"] = sec["importance"]
                original_content = sec.get("_content") or ""
                included = state["contents"].get(sec["key"])
                if included is not None:
                    entry["content"] = included
                entry["content_truncated"] = (
                    bool(original_content) and included != original_content
                )
                sec_out.append(entry)
            out["sections"] = sec_out
        return out

    def _size() -> int:
        return _gha_json_size(_build())

    # 最小必要索引（全部证据核心字段 + 元数据）用于判断是否发生预算降级
    minimal_core = dict(metadata)
    minimal_core["evidence_index"] = [
        {
            "evidence_id": item["evidence_id"],
            "path": item["path"],
            "evidence_type": item.get("evidence_type") or "SOURCE_CODE",
            **(
                {"line_start": item["line_start"]}
                if item.get("line_start") is not None
                else {}
            ),
            **(
                {"line_end": item["line_end"]}
                if item.get("line_end") is not None
                else {}
            ),
            "category": item.get("category") or "other",
            "relevance": item.get("relevance", 0.5),
            "claim_summary": "",
        }
        for item in evidence
    ]
    minimal_index_size = _gha_json_size(minimal_core) if evidence else _gha_json_size(metadata)
    budget_exceeded = minimal_index_size > budget

    def _fits() -> bool:
        return _size() <= budget

    # 1) 先放弃全部章节详细正文（仅保留摘要），并移除次要说明
    if not _fits():
        if state["note"]:
            state["note"] = False
            _add_reason("secondary_note_removed")
    # 2) 文件次要元数据（chars）
    if not _fits():
        state["file_chars"] = False
    # 3) 先压缩章节摘要（优先级 4），再压缩证据摘要（优先级 2 的描述部分）
    if not _fits():
        for limit in (120, 80, 48, 24, 12, 6):
            state["section_summary_limit"] = limit
            if _fits():
                break
    if not _fits() and state["section_summary_limit"] != 6:
        state["section_summary_limit"] = 6
    if state["section_summary_limit"] is not None and any(
        len(str(sec.get("content_summary") or "")) > int(state["section_summary_limit"])
        for sec in sections
    ):
        _add_reason("section_summary_truncated")
    if not _fits():
        for limit in (120, 80, 48, 24, 12, 6):
            state["evidence_summary_limit"] = limit
            if _fits():
                break
        if not _fits() and state["evidence_summary_limit"] != 6:
            state["evidence_summary_limit"] = 6
    if state["evidence_summary_limit"] is not None and any(
        len(str(item.get("claim_summary") or "")) > int(state["evidence_summary_limit"])
        for item in evidence
    ):
        _add_reason("evidence_summary_truncated")
    # 4) 文件仅保留路径与行号（最紧凑文件索引）
    if not _fits():
        state["file_basic"] = True
    # 5) 保留至少少量高重要性文件索引，再按证据重要性从低到高移除文件
    file_floor = min(5, len(files))
    while files and len(files) > file_floor and not _fits():
        removed = files.pop()
        dropped_file_paths.append(str(removed["path"]))
    if dropped_file_paths:
        _add_reason("files_truncated")
    # 5.1) 最小必要索引仍在预算内时，绝不因章节/文件占用预算而删减证据索引：
    #      先压缩并移除低优先级的章节摘要/章节与文件，保留全部证据条目。
    if not _fits() and minimal_index_size <= budget:
        if any(sec.get("content_summary") for sec in sections):
            state["section_summary_limit"] = 0
            _add_reason("section_summary_truncated")
        while len(sections) > 1 and not _fits():
            lowest_idx = min(
                range(len(sections)),
                key=lambda idx: (
                    float(sections[idx]["importance"]),
                    -int(sections[idx]["_order"]),
                ),
            )
            removed = sections.pop(lowest_idx)
            dropped_sections.append(str(removed["key"]))
        if not _fits() and state["evidence_summary_limit"] != 0:
            if any(item.get("claim_summary") for item in evidence):
                state["evidence_summary_limit"] = 0
                _add_reason("evidence_summary_truncated")
        while len(files) > 1 and not _fits():
            removed = files.pop()
            dropped_file_paths.append(str(removed["path"]))
        while sections and not _fits():
            removed = sections.pop()
            dropped_sections.append(str(removed["key"]))
        if dropped_sections:
            _add_reason("sections_truncated")
        if dropped_file_paths:
            _add_reason("files_truncated")
    # 6) 证据索引仍超预算：按重要性从低到高移除证据条目（记录被省略 ID）
    while len(evidence) > 1 and not _fits():
        removed = evidence.pop()
        dropped_evidence_ids.append(str(removed["evidence_id"]))
    if dropped_evidence_ids:
        _add_reason("evidence_index_truncated")
    # 7) 仍超预算：压缩到 0 摘要并保留章节标题；再按重要性移除章节
    if not _fits():
        state["section_summary_limit"] = 0
        if any(sec.get("content_summary") for sec in sections):
            _add_reason("section_summary_truncated")
    if not _fits():
        state["evidence_summary_limit"] = 0
        if any(item.get("claim_summary") for item in evidence):
            _add_reason("evidence_summary_truncated")
    while len(sections) > 1 and not _fits():
        lowest_idx = min(
            range(len(sections)),
            key=lambda idx: (float(sections[idx]["importance"]), -int(sections[idx]["_order"])),
        )
        removed = sections.pop(lowest_idx)
        dropped_sections.append(str(removed["key"]))
    if dropped_sections:
        _add_reason("sections_truncated")
    # 8) 极端预算：继续移除低优先级索引/文件/章节摘要字段
    while files and not _fits():
        removed = files.pop()
        dropped_file_paths.append(str(removed["path"]))
    while evidence and not _fits():
        removed = evidence.pop()
        dropped_evidence_ids.append(str(removed["evidence_id"]))
    if not _fits():
        state["include_section_summary"] = False
        if any(sec.get("content_summary") for sec in sections):
            _add_reason("section_summary_truncated")
    if not _fits():
        state["include_evidence_summary"] = False
        if any(item.get("claim_summary") for item in evidence):
            _add_reason("evidence_summary_truncated")
    while sections and not _fits():
        removed = sections.pop()
        dropped_sections.append(str(removed["key"]))
    # 9) 最后手段：压缩/移除元数据以满足硬预算（正常预算不会走到这里）
    if not _fits() and metadata:
        for field in ("project", "repo_url", "branch", "commit_sha"):
            if _fits():
                break
            if field not in metadata:
                continue
            original_value = str(metadata[field])
            low, high = 0, len(original_value)
            best = 0
            while low <= high:
                mid = (low + high) // 2
                if mid > 0:
                    metadata[field] = original_value[:mid]
                else:
                    metadata.pop(field, None)
                if _size() <= budget:
                    best = mid
                    low = mid + 1
                else:
                    high = mid - 1
                if mid > 0:
                    metadata[field] = original_value
            if best > 0:
                metadata[field] = original_value[:best]
            else:
                metadata.pop(field, None)
            _add_reason("metadata_truncated")

    # 10) 预算有剩余时按章节重要性分配章节详细正文（优先级最低，能放多少放多少）
    if sections and _fits():
        ordered = sorted(
            sections,
            key=lambda sec: (-float(sec["importance"]), int(sec["_order"])),
        )
        for sec in ordered:
            if not sec.get("_content"):
                continue
            key = str(sec["key"])
            original_content = str(sec["_content"])
            state["contents"][key] = original_content
            if _fits():
                continue
            state["contents"].pop(key, None)
            # 二分查找能容纳的最大截断长度（safe_truncate 保留代码块/引用块边界）
            low, high = 1, max(1, len(original_content) - 1)
            best_snippet: str | None = None
            while low <= high:
                mid = (low + high) // 2
                snippet, _info = safe_truncate(original_content, mid, "仓库分析章节")
                state["contents"][key] = snippet
                if _fits():
                    best_snippet = snippet
                    low = mid + 1
                else:
                    high = mid - 1
                state["contents"].pop(key, None)
            if best_snippet is not None and len(best_snippet.strip()) >= 16:
                state["contents"][key] = best_snippet

    # 记录内容截断章节；若正文未完整保留则加入截断原因
    truncated_sections: list[str] = []
    for sec in sections:
        original_content = str(sec.get("_content") or "")
        if not original_content:
            continue
        included = state["contents"].get(sec["key"])
        if included != original_content:
            truncated_sections.append(str(sec["key"]))
    if truncated_sections:
        _add_reason("section_content_truncated")

    # 最终硬预算兜底（保证 JSON 严格 <= budget）
    while _size() > budget and sections:
        removed = sections.pop()
        dropped_sections.append(str(removed["key"]))
    while _size() > budget and files:
        removed = files.pop()
        dropped_file_paths.append(str(removed["path"]))
    while _size() > budget and evidence:
        removed = evidence.pop()
        dropped_evidence_ids.append(str(removed["evidence_id"]))
    if not _fits() and metadata:
        for field in ("project", "repo_url", "branch", "commit_sha"):
            if _fits():
                break
            metadata.pop(field, None)
    if not _fits() and not sections:
        state["include_sections"] = False
    compact: dict[str, Any] | None
    if _size() > budget and budget < 2:
        compact = None
        final_size = 0
    else:
        compact = _build()
        final_size = _gha_json_size(compact)
    retained_ids = {str(item["evidence_id"]) for item in evidence}
    dropped_evidence_unique: list[str] = []
    for eid in dropped_evidence_ids:
        if eid not in dropped_evidence_unique and eid not in retained_ids:
            dropped_evidence_unique.append(eid)
    retained_file_paths = {str(item["path"]) for item in files}
    dropped_file_unique: list[str] = []
    for path in dropped_file_paths:
        if path not in dropped_file_unique and path not in retained_file_paths:
            dropped_file_unique.append(path)
    if dropped_evidence_unique:
        budget_exceeded = True
    report: dict[str, Any] = {
        "original_size_chars": original_size,
        "final_size_chars": final_size,
        "budget_chars": budget,
        "original_sections": original_sections,
        "retained_sections": len(sections),
        "original_files": original_files,
        "retained_files": len(files),
        "original_evidence": original_evidence,
        "retained_evidence": len(evidence),
        "dropped_file_paths": dropped_file_unique,
        "dropped_evidence_ids": dropped_evidence_unique,
        "truncated_sections": truncated_sections,
        "truncation_reason": ", ".join(reasons) if reasons else "",
        "budget_exceeded": bool(budget_exceeded or final_size > budget),
        "minimal_index_chars": minimal_index_size,
        "dropped_sections": dropped_sections,
        "degradation_applied": bool(
            reasons or budget_exceeded or final_size < original_size
        ),
    }
    if report["budget_exceeded"] and "budget_exceeded" not in reasons:
        report["truncation_reason"] = (
            (report["truncation_reason"] + ", budget_exceeded_degraded").strip(", ")
        )
    return compact, report


def _compact_github_analysis(
    ctx: GenerationContext,
    stage_key: str,
    analysis: Any,
    budget: int,
    label: str = "GitHub 仓库分析",
) -> dict | None:
    """仓库分析报告按预算压缩（保留来源元数据、证据索引、章节摘要与必要正文）。"""
    compact, report = _compact_github_analysis_payload(analysis, budget)
    if compact is None:
        return None
    ctx.material.setdefault("_github_analysis_compacts", {})[stage_key] = {
        "compact": compact,
        "report": dict(report or {}),
    }
    if report.get("truncation_reason") or report.get("budget_exceeded"):
        budget_exceeded = bool(report.get("budget_exceeded"))
        warning = (
            f"上下文截断（{stage_key}·{label}）：保留 {report['retained_sections']}/"
            f"{report['original_sections']} 个章节、{report['retained_files']}/"
            f"{report['original_files']} 个采样文件、{report['retained_evidence']}/"
            f"{report['original_evidence']} 条证据索引；"
            f"压缩后 {report['final_size_chars']}/{report['budget_chars']} 字符"
        )
        if report.get("truncated_sections"):
            warning += (
                f"；正文截断 {len(report['truncated_sections'])} 个章节"
                f"（{', '.join(report['truncated_sections'][:6])}）"
            )
        if report.get("dropped_evidence_ids"):
            warning += f"；省略 {len(report['dropped_evidence_ids'])} 条证据索引"
        if report.get("dropped_file_paths"):
            warning += f"；省略 {len(report['dropped_file_paths'])} 个文件索引"
        if budget_exceeded:
            warning += "；最小必要索引超出预算，已触发降级策略并记录被省略内容"
        if report.get("truncation_reason"):
            warning += f"；原因：{report['truncation_reason']}"
        _record_context(
            ctx,
            stage_key,
            label,
            {
                "truncated": True,
                "original_chars": report["original_size_chars"],
                "kept_chars": report["final_size_chars"],
                "omitted_chars": max(
                    0, report["original_size_chars"] - report["final_size_chars"]
                ),
                "skipped_code_blocks": 0,
                "skipped_quotes": 0,
                "protected_truncated": False,
            },
            kind="compression",
            warning=warning,
            extra=report,
        )
        ctx.material.setdefault("_github_analysis_compression", []).append(
            {"stage": stage_key, "label": label, **report}
        )
    return compact


def _github_stage_audit_meta(ctx: GenerationContext, stage_key: str) -> dict[str, Any]:
    """返回该阶段实际注入 Prompt 的 GitHub 文件/证据统计（来自真实压缩结果，不估算）。"""
    compacts = ctx.material.get("_github_analysis_compacts")
    entry = compacts.get(stage_key) if isinstance(compacts, dict) else None
    if not isinstance(entry, dict):
        return {}
    compact = entry.get("compact")
    report = entry.get("report") if isinstance(entry.get("report"), dict) else {}
    if not isinstance(compact, dict):
        return {}
    files, excerpt_paths, evidence_items = compact_payload_paths(compact)
    included_set = set(files)
    evidence_ids = list(evidence_items.keys())
    evidence_set = set(evidence_ids)
    dropped_files = [
        str(path)
        for path in (report.get("dropped_file_paths") or [])
        if str(path) not in included_set
    ]
    dropped_evidence = [
        str(eid)
        for eid in (report.get("dropped_evidence_ids") or [])
        if str(eid) not in evidence_set
    ]
    meta: dict[str, Any] = {
        "file_count": len(files),
        "evidence_count": len(evidence_ids),
        "included_file_paths": files,
        "excerpt_file_paths": excerpt_paths,
        "included_evidence_ids": evidence_ids,
        "dropped_file_paths": dropped_files,
        "dropped_evidence_ids": dropped_evidence,
    }
    if report:
        meta["compression_reports"] = [{"stage": stage_key, **report}]
    return meta


def _select_material_for_section(
    ctx: GenerationContext,
    stage_key: str,
    section: dict,
    material: str,
    budget: int,
    *,
    index: int,
    total: int,
) -> str:
    """按章节主题从长素材中选取相关段落（代码块/引用块整块保留），避免每章重复塞入全文。"""
    text = material or ""
    if not text:
        return ""
    if len(text) <= budget:
        return text
    blocks = split_markdown_blocks(text)
    if not blocks:
        return _ctx_truncate(ctx, stage_key, text, budget, f"第{index}章素材")
    keywords = _keywords(
        [
            section.get("title"),
            section.get("purpose"),
            section.get("section_purpose"),
            section.get("main_question"),
            section.get("research_question"),
            section.get("new_information"),
            section.get("information_gain_target"),
            *(section.get("key_claims") or []),
            *(section.get("must_study") or []),
            *(section.get("required_evidence") or []),
            *(section.get("allowed_evidence") or []),
            *(section.get("key_points") or []),
            *(section.get("source_references") or []),
        ]
    )
    scored: list[tuple[int, int, str]] = []
    for idx, block in enumerate(blocks):
        lowered = block.lower()
        score = sum(1 for kw in keywords if kw in lowered)
        if score > 0:
            scored.append((idx, score, block))

    chosen: list[tuple[int, str]] = []
    used = 0
    omitted_relevant = 0
    protected_clipped = False
    if scored:
        ranked = sorted(scored, key=lambda item: (-item[1], item[0]))
        for idx, _score, block in ranked:
            size = len(block) + 2
            if used + size <= budget:
                chosen.append((idx, block))
                used += size
            elif not chosen:
                clipped, info = safe_truncate(block, budget, f"第{index}章素材")
                chosen.append((idx, clipped))
                used = budget
                protected_clipped = bool(info.get("protected_truncated"))
                break
            else:
                omitted_relevant += 1
        chosen.sort(key=lambda item: item[0])
    else:
        for idx, block in enumerate(blocks):
            size = len(block) + 2
            if used + size <= budget:
                chosen.append((idx, block))
                used += size
            elif not chosen:
                clipped, info = safe_truncate(block, budget, f"第{index}章素材")
                chosen.append((idx, clipped))
                used = budget
                protected_clipped = bool(info.get("protected_truncated"))
                break
            else:
                break

    omitted_blocks = len(blocks) - len(chosen)
    selection_note = (
        f"\n\n[系统提示：以上素材为按本章主题从全部 {len(blocks)} 个段落中选取的 "
        f"{len(chosen)} 个相关段落节选（非全文），请勿假设未提供段落的内容]"
    )
    warning = None
    if omitted_relevant or protected_clipped:
        warning = (
            f"上下文截断（{stage_key}·第{index}章素材节选）：{len(blocks)} 个段落中选取 "
            f"{len(chosen)} 个，{omitted_relevant} 个相关段落因预算未纳入"
        )
        if protected_clipped:
            warning += "；含超出预算的代码块/引用被截断（内容不完整）"
    _record_context(
        ctx,
        stage_key,
        f"第{index}章素材节选",
        {
            "truncated": True,
            "original_chars": len(text),
            "kept_chars": sum(len(block) for _, block in chosen),
            "omitted_chars": len(text) - sum(len(block) for _, block in chosen),
            "skipped_code_blocks": 0,
            "skipped_quotes": 0,
            "protected_truncated": protected_clipped,
        },
        kind="selection",
        warning=warning,
        extra={
            "section_id": section.get("section_id"),
            "section_index": index,
            "section_total": total,
            "blocks_total": len(blocks),
            "blocks_selected": len(chosen),
            "blocks_omitted": omitted_blocks,
            "omitted_relevant_blocks": omitted_relevant,
            "budget": budget,
        },
    )
    return "\n\n".join(block for _, block in chosen) + selection_note


def _compact_outline(sections: list[dict]) -> list[dict]:
    """精简大纲视图：保留章节标题/目的/本章研究问题/预估字数（当前章节职责另行传递）。"""
    compact: list[dict] = []
    for sec in sections or []:
        compact.append(
            {
                "section_id": sec.get("section_id"),
                "title": sec.get("title"),
                "purpose": sec.get("purpose") or sec.get("section_purpose"),
                "main_question": sec.get("research_question") or sec.get("main_question"),
                "core_message": sec.get("core_message") or "",
                "recommended_expression": sec.get("recommended_expression") or "",
            }
        )
    return compact


def _select_section_facts(
    all_facts: list[dict], section: dict, *, fact_index: list[dict] | None = None
) -> tuple[list[dict], list[str]]:
    """按大纲 fact_ids 或章节关键词为本节挑选事实（复用分层重要事实索引，优先已验证）。

    fact_index 由分层分析的 build_fact_index 生成（关键词+证据权重），存在时用
    fact_evidence.retrieve_facts_for_query 统一检索，避免每个章节重写一套关键词打分。
    """
    requested = [str(fid) for fid in (section.get("fact_ids") or []) if str(fid)]
    if requested:
        wanted = set(requested)
        selected = [f for f in all_facts if str(f.get("fact_id") or "") in wanted]
        if selected:
            return selected, requested
    query = " ".join(
        str(part or "")
        for part in [
            section.get("title"),
            section.get("purpose"),
            section.get("section_purpose"),
            section.get("main_question"),
            section.get("research_question"),
            section.get("new_information"),
            section.get("information_gain_target"),
            section.get("core_message"),
            section.get("recommended_expression"),
            *(section.get("key_claims") or []),
            *(section.get("must_study") or []),
            *(section.get("required_evidence") or []),
            *(section.get("allowed_evidence") or []),
            *(section.get("necessary_facts") or []),
            section.get("author_analysis"),
            *(section.get("key_points") or []),
            *(section.get("source_references") or []),
        ]
    )
    if fact_index is not None:
        selected = retrieve_facts_for_query(all_facts, query, index=fact_index, limit=12)
        if selected:
            return selected, requested
    # 兜底：无索引时沿用关键词逐条打分（兼容旧 run / 单章重生成的旧输出）
    verified = [
        f for f in all_facts if f.get("verification_status") in ("VERIFIED", "PARTIALLY_VERIFIED")
    ]
    pool = verified or all_facts
    keywords = _keywords([query])
    if keywords:
        scored: list[tuple[int, int, dict]] = []
        for idx, fact in enumerate(pool):
            text = " ".join(
                str(fact.get(key) or "")
                for key in ("fact_text", "fact", "source_excerpt", "source_title", "source_location")
            ).lower()
            score = sum(1 for kw in keywords if kw in text)
            if score > 0:
                scored.append((score, idx, fact))
        if scored:
            scored.sort(key=lambda item: (-item[0], item[1]))
            chosen = scored[:12]
            chosen.sort(key=lambda item: item[1])
            return [fact for _, _, fact in chosen], requested
    return pool[:12], requested


# ---------------------------------------------------------------------------
# 1. source_analysis：读取结构化素材（无 AI；第八节：不再重新抓取来源）
# ---------------------------------------------------------------------------

async def stage_source_analysis(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("source_analysis", "读取来源素材")
    material_text = ""
    title = ""
    source_type = "manual"
    github_analysis: dict | None = None
    source_meta: dict = {}

    if ctx.material.get("manual_text"):
        material_text = str(ctx.material["manual_text"])
        title = str(ctx.material.get("title") or "手动素材")
        source_type = "manual"
    else:
        # 由 runner 预加载的 Source 行数据（短事务读取，见 runner）
        source = ctx.material.get("source_row") or {}
        material_text = str(source.get("content") or "")
        title = str(source.get("title") or "")
        source_type = str(source.get("source_type") or "manual")
        source_meta = dict(source.get("metadata") or {})
        analysis = source.get("analysis")
        github_analysis = analysis if isinstance(analysis, dict) else None
        if not material_text and github_analysis:
            # 纯仓库来源：用分析报告作为素材（各阶段按自身预算安全截断并告警）
            material_text = json.dumps(github_analysis, ensure_ascii=False)
            title = title or str(github_analysis.get("project") or "GitHub 项目")

    if not material_text.strip():
        raise ValidationError("素材内容为空（来源未抓取成功或未粘贴正文）")

    if not title:
        title = material_text.split("\n", 1)[0][:60] or "未命名素材"

    # 生成筛选后的写作素材视图（原始 content/document 不改动，事实核查仍可用完整原文）
    preferences = source_meta.get("material_filter") or {}
    if not isinstance(preferences, dict):
        preferences = {}
    material_view = build_material_view(
        _collect_source_sections(ctx),
        images=ctx.material.get("source_images") or [],
        analysis=github_analysis,
        strategy=str(preferences.get("strategy") or "auto"),
        article_type=ctx.article_type,
        instruction=ctx.instruction,
        overrides=preferences.get("overrides") or [],
    )
    ctx.material["material_view"] = material_view.to_dict()
    ctx.material["material_filter_preferences"] = preferences

    # 图片语义元数据：原始图片清单不删改，只标注角色/准入/原因；run 级偏好可覆盖来源级
    source_sections = _collect_source_sections(ctx)
    image_meta = build_image_metadata(
        ctx.material.get("source_images") or [],
        source_sections,
        source_id=str((ctx.material.get("source_row") or {}).get("id") or ""),
        source_title=str((ctx.material.get("source_row") or {}).get("title") or title),
        strategy=str(preferences.get("strategy") or "auto"),
        article_type=ctx.article_type,
        instruction=ctx.instruction,
        preferences=ctx.material.get("image_preferences") or {},
    )
    ctx.material["image_metadata"] = [item.to_dict() for item in image_meta]

    budget = ctx.budget("material_for_understand")
    github_collection = summarize_github_collection(github_analysis)
    output = {
        "title": title,
        "source_type": source_type,
        "material_chars": len(material_text),
        "material_truncated": len(material_text) > budget,
        "has_github_analysis": github_analysis is not None,
        "source_meta_preview": {k: source_meta.get(k) for k in ("branch", "target_kind") if k in source_meta},
        "sources": _sources_summary(ctx),
        "sources_count": len(_sources_summary(ctx)),
        "source_images_count": len(ctx.material.get("source_images") or []),
        "image_localization": ctx.material.get("image_localization") or {},
        "image_semantics": {
            "total": len(image_meta),
            "allowed": sum(1 for item in image_meta if item.allowed),
            "excluded": sum(1 for item in image_meta if not item.allowed),
        },
        "material_view": {
            "strategy": material_view.strategy,
            "included_sections": len(material_view.included_sections),
            "excluded_sections": len(material_view.excluded_content),
            "excluded_images": len(material_view.excluded_images),
            "available_images": len(material_view.available_images),
            "warnings": material_view.warnings,
        },
    }
    if github_collection is not None:
        output["github_collection"] = github_collection
    # 素材本体放入 ctx（不落 stage_outputs 全文，run.stage_outputs 只存结构化摘要）
    ctx.material["material_text"] = material_text
    ctx.material["title"] = title
    ctx.material["source_type"] = source_type
    ctx.material["github_analysis"] = github_analysis
    if not ctx.material.get("manual_title"):
        ctx.material["manual_title"] = title
    return output


# ---------------------------------------------------------------------------
# 2. understand：AI 理解素材（第三节结构化输出）
# ---------------------------------------------------------------------------

async def stage_understand(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("understand", "AI 理解素材中")
    budget = ctx.budget("material_for_understand")
    github_analysis = ctx.material.get("github_analysis")
    compact_analysis = _compact_github_analysis(
        ctx,
        "understand",
        github_analysis,
        ctx.budget("github_analysis_for_understand"),
    )
    prompt, version = await deps.prompts.render(
        "understand",
        {
            "title": ctx.material.get("title", ""),
            "source_type": ctx.material.get("source_type", ""),
            "content": _ctx_truncate(
                ctx,
                "understand",
                _writing_material_text(ctx),
                budget,
                "素材",
            ),
            "budget": budget,
            "github_analysis": compact_analysis,
            "style_context": ctx.style_context or None,
            "user_requirements": ctx.instruction or "无特殊要求",
        },
        style_rules=ctx.style_rules,
    )
    gha_meta = _github_stage_audit_meta(ctx, "understand")
    data, input_tokens, output_tokens = await _generate_json(
        deps,
        "understand",
        prompt,
        "understand",
        version,
        ctx=ctx,
        input_budget=stage_input_budget(
            ctx, "material_for_understand", "github_analysis_for_understand"
        ),
        audit_meta={
            "github_collection": summarize_github_collection(ctx.material.get("github_analysis")),
            **gha_meta,
        },
    )
    understanding = validate_understanding(data)

    # 反编造过滤：key_data 数值必须出现在素材原文
    kept, dropped = filter_fabricated_data(understanding["key_data"], _writing_material_text(ctx))
    understanding["key_data"] = kept
    if dropped:
        ctx.warnings.append(f"理解阶段剔除 {len(dropped)} 条疑似编造数据")
        await deps.progress("understand", f"剔除 {len(dropped)} 条编造数据")

    output = {**understanding, "tokens": {"input": input_tokens, "output": output_tokens}}
    return output


# ---------------------------------------------------------------------------
# 2b. article_type_selection：确定文章类型（显式零调用；auto 轻量判断 + 确定性兜底）
# ---------------------------------------------------------------------------

def _article_type_alternatives(raw: Any) -> list[dict[str, str]]:
    alternatives: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return alternatives
    for item in raw[:4]:
        if isinstance(item, dict):
            key = resolve_article_type(str(item.get("article_type") or item.get("type") or ""))
            if key.known:
                alternatives.append({
                    "article_type": key.canonical_key,
                    "label": key.display_name,
                    "reason": str(item.get("reason") or "")[:120],
                })
        elif str(item).strip():
            key = resolve_article_type(str(item))
            if key.known:
                alternatives.append({
                    "article_type": key.canonical_key,
                    "label": key.display_name,
                    "reason": "",
                })
    return alternatives


def _apply_article_type_plan(ctx: GenerationContext, plan: dict[str, Any]) -> None:
    """把类型计划写回上下文，并重算结构化风格/叙述维度（两者随类型变化）。"""
    ctx.article_type = str(plan.get("article_type") or "")
    ctx.article_type_source = str(plan.get("source") or "")
    ctx.article_type_profile = dict(plan.get("profile_snapshot") or {})
    ctx.article_type_plan = dict(plan)
    # 运行创建时可能按「GitHub 素材」预填了 github_deep_dive；
    # 文章类型确定后必须以最终类型为准，否则后续大纲/写作仍会按深度分析的叙述方式执行。
    narrative_type = narrative_type_for_article_type(ctx.article_type)
    if narrative_type:
        ctx.narrative_type = narrative_type
    ctx.effective_style = resolve_effective_style(
        dict(ctx.author_brand or {}),
        article_type=ctx.article_type,
        platform=ctx.platform,
        mode=ctx.mode,
    )


async def stage_article_type_selection(ctx: GenerationContext, deps: StageDeps) -> dict:
    """确定本次文章类型。

    - 显式指定（article_type_source=explicit）：零模型调用，直接使用用户类型；
    - auto：一次轻量模型判断；输出非法/未知时回退到确定性推断（infer_article_type），
      不让类型选择阻断整条管线。
    """
    await deps.progress("article_type_selection", "确定文章类型")
    understanding = ctx.output("understand") if "understand" in ctx.outputs else {}
    material_text = str(ctx.material.get("material_text") or "")
    instruction = str(ctx.instruction or "")
    source_type = str(ctx.material.get("source_type") or "")
    has_github = bool(ctx.material.get("github_analysis"))
    stored_resolution = resolve_article_type(ctx.article_type)
    explicit = bool(ctx.article_type) and stored_resolution.known and ctx.article_type_source != "auto"

    warnings: list[str] = []
    alternatives: list[dict[str, str]] = []
    rationale = ""
    confidence = 1.0
    source = "explicit"
    canonical = ""
    model_used = False
    tokens = {"input": 0, "output": 0}
    fallback_reason = ""

    if explicit:
        canonical = stored_resolution.canonical_key
        rationale = "用户显式指定文章类型"
    else:
        catalog = article_type_catalog().get("types") or []
        prompt, version = await deps.prompts.render(
            "article_type_select",
            {
                "mode": ctx.mode,
                "instruction": instruction,
                "summary": understanding.get("summary", "") if isinstance(understanding, dict) else "",
                "key_points": understanding.get("key_points", []) if isinstance(understanding, dict) else [],
                "material_excerpt": " ".join(material_text.split())[:600],
                "target_audience": (
                    understanding.get("target_audience", "") if isinstance(understanding, dict) else ""
                ),
                "source_features": {
                    "source_type": source_type,
                    "has_github_analysis": has_github,
                    "material_chars": len(material_text),
                    "has_code_block": "```" in material_text,
                },
                "type_catalog": [
                    {
                        key: item.get(key)
                        for key in (
                            "key", "label", "description", "target_reader",
                            "writing_purpose", "technical_depth",
                        )
                    }
                    for item in catalog
                ],
                "user_requirements": instruction or "无特殊要求",
            },
        )
        stage_run_id = await deps.begin_ai(
            "article_type_selection", "article_type_select", version, prompt
        )
        result = None
        try:
            result = await deps.call_provider(
                stage_run_id,
                GenerateRequest(prompt=prompt, max_tokens=800, temperature=0.2, json_mode=True),
            )
        except Exception as exc:  # noqa: BLE001 - 类型选择失败不得阻断整条管线
            # call_provider 已按失败/超时把 StageRun 标为终态，这里不再重复 end_ai
            fallback_reason = f"模型调用失败（{str(exc) or exc.__class__.__name__}），使用确定性兜底"

        data: dict[str, Any] = {}
        if result is not None:
            inp = int(result.input_tokens or 0)
            outp = int(result.output_tokens or 0)
            tokens = {"input": inp, "output": outp}
            try:
                parsed = load_json_from_llm(result.text or "")
                if isinstance(parsed, dict):
                    data = parsed
                else:
                    fallback_reason = "模型输出不是 JSON 对象"
            except ValueError as exc:
                fallback_reason = f"模型输出无法解析为 JSON（{exc}）"
        chosen = resolve_article_type(str(data.get("article_type") or "")) if data else None
        if data and (chosen is None or not chosen.known):
            fallback_reason = f"模型返回未知文章类型：{data.get('article_type')!r}"
            chosen = None
        if chosen is not None and chosen.known:
            model_used = True
            canonical = chosen.canonical_key
            source = "auto"
            try:
                confidence = float(data.get("confidence", 0.8))
            except (TypeError, ValueError):
                confidence = 0.8
            confidence = max(0.0, min(1.0, confidence))
            rationale = str(data.get("rationale") or "")[:300]
            alternatives = _article_type_alternatives(data.get("alternatives"))
            model_fit = data.get("type_fit") if isinstance(data.get("type_fit"), dict) else {}
            warnings.extend(
                str(item).strip()
                for item in (model_fit.get("warnings") or [])
                if str(item).strip()
            )
        else:
            if not fallback_reason:
                fallback_reason = "模型未提供可用的文章类型"
            fallback_type = infer_article_type(
                ctx.mode,
                has_github=has_github,
                source_type=source_type,
                instruction=instruction,
                material_text=material_text,
            )
            canonical = resolve_article_type(fallback_type).canonical_key
            source = "default"
            confidence = 0.5
            rationale = fallback_reason
        # 只有 Provider 调用成功时 StageRun 仍处于 RUNNING，需要显式收口；
        # 调用失败/超时已由 deps.call_provider 标记为失败终态。
        if result is not None:
            await deps.end_ai(
                stage_run_id,
                status=STAGE_SUCCESS,
                output={
                    "article_type": canonical,
                    "source": source,
                    "model_used": model_used,
                    **({"fallback": True, "fallback_reason": fallback_reason} if fallback_reason else {}),
                },
                input_tokens=tokens["input"],
                output_tokens=tokens["output"],
                raw_output=result.text or "",
            )

    fit_warnings = type_fit_warnings(
        canonical,
        material_text=material_text,
        has_github=has_github,
        source_type=source_type,
        instruction=instruction,
    )
    all_fit_warnings = list(dict.fromkeys([*fit_warnings, *warnings]))
    plan = build_article_type_plan(
        canonical,
        source=source,
        mode=ctx.mode,
        confidence=confidence,
        rationale=rationale,
        alternatives=alternatives,
        type_fit={"ok": not all_fit_warnings, "warnings": all_fit_warnings},
    )
    for warning in all_fit_warnings:
        _add_warning_once(ctx, f"文章类型：{warning}")
    _apply_article_type_plan(ctx, plan)
    # 未显式指定字数时，项目推荐按公众号短推荐文默认 1500 字（用户显式指定则完全保留）
    if not getattr(ctx, "target_words_explicit", False):
        ctx.target_words = default_target_words_for_type(
            ctx.article_type, fallback=ctx.target_words
        )
    return {
        **plan,
        "model_used": model_used,
        "tokens": tokens,
        "target_words": ctx.target_words,
        **({"fallback": True, "fallback_reason": fallback_reason} if fallback_reason else {}),
    }


def _research_profile_for_ctx(ctx: GenerationContext) -> dict:
    """当前文章类型的研究策略/预算（未指定类型时退化为 deep_analysis 旧行为）。"""
    return research_profile_for_type(ctx.article_type)


def _research_report_from_ctx(ctx: GenerationContext) -> dict:
    """读取源码研究报告（source_research 阶段输出优先，其次 ctx.material）。"""
    report = ctx.material.get("research_report")
    if isinstance(report, dict) and report:
        return report
    output = ctx.outputs.get("source_research") if isinstance(ctx.outputs, dict) else None
    if isinstance(output, dict):
        nested = output.get("research_report")
        if isinstance(nested, dict):
            return nested
        if output.get("findings") is not None:
            return output
    return {}


def _research_findings_for_prompt(ctx: GenerationContext, *, max_chars: int = 1800) -> str:
    report = _research_report_from_ctx(ctx)
    if not report:
        return ""
    return render_research_findings(
        report, max_chars=max_chars, profile=_research_profile_for_ctx(ctx)
    )


def _research_topic_text(ctx: GenerationContext, understanding: dict | None = None) -> str:
    understanding = understanding or {}
    parts: list[Any] = [
        ctx.material.get("title"),
        ctx.instruction,
        understanding.get("summary"),
        understanding.get("key_points"),
        understanding.get("key_entities"),
    ]
    angles = understanding.get("recommended_angles") or []
    if isinstance(angles, list):
        parts.append([
            item.get("name") if isinstance(item, dict) else item for item in angles
        ])
    return " ".join(str(part or "") for part in parts if part)


async def stage_source_research(ctx: GenerationContext, deps: StageDeps) -> dict:
    """源码研究：对重要技术问题建立任务，先让模型基于动态选择的源码模块回答，再进入写作。"""
    await deps.progress("source_research", "建立源码研究任务并核对证据")
    research_profile = _research_profile_for_ctx(ctx)
    analysis = ctx.material.get("github_analysis")
    if not isinstance(analysis, dict):
        return {
            "skipped": True,
            "reason": "no_github_analysis",
            "article_type": research_profile.get("article_type", ""),
            "research_dimensions": list(research_profile.get("research_dimensions") or []),
            "selected_modules": [],
            "findings": [],
            "unknowns": [],
            "research_report": None,
        }
    understanding = ctx.outputs.get("understand") if isinstance(ctx.outputs, dict) else {}
    if not isinstance(understanding, dict):
        understanding = {}
    topic_text = _research_topic_text(ctx, understanding)
    readme_text = str(ctx.material.get("material_text") or "")
    enriched, base_report = enrich_analysis_with_research(
        analysis,
        topic_text=topic_text,
        readme_text=readme_text,
        profile=research_profile,
    )
    has_research_material = bool(
        base_report
        and (
            base_report.get("modules")
            or base_report.get("documentation")
            or base_report.get("readme_claims")
        )
    )
    if not has_research_material:
        ctx.material["github_analysis"] = enriched
        return {
            "skipped": True,
            "reason": "no_sampled_source",
            "article_type": research_profile.get("article_type", ""),
            "research_dimensions": list(research_profile.get("research_dimensions") or []),
            "selected_modules": [],
            "findings": [],
            "unknowns": ["未采样到可分析的源码/文档文件，无法形成研究结论"],
            "research_report": base_report or None,
        }

    # 用补齐了源码证据索引的分析替换上下文与 sources 内的分析，供事实核验与章节证据检索使用
    ctx.material["github_analysis"] = enriched
    for source in ctx.material.get("sources") or []:
        if isinstance(source, dict) and isinstance(source.get("analysis"), dict):
            if source["analysis"].get("project") == enriched.get("project"):
                source["analysis"] = enriched
    source_row = ctx.material.get("source_row")
    if isinstance(source_row, dict) and isinstance(source_row.get("analysis"), dict):
        source_row["analysis"] = enriched

    payload = build_research_prompt_payload(
        base_report, topic_text=topic_text, profile=research_profile
    )
    prompt, version = await deps.prompts.render(
        "source_research",
        {
            "title": ctx.material.get("title", ""),
            "instruction": ctx.instruction or "无特殊要求",
            "topic": topic_text[:1200],
            "tasks": payload.get("tasks") or [],
            "modules": payload.get("modules") or [],
            "readme_claims": payload.get("readme_claims") or [],
            "deterministic_findings": payload.get("deterministic_findings") or [],
            "research_mode": research_profile.get("mode", "source_deep"),
            "research_dimensions": list(research_profile.get("research_dimensions") or []),
            "research_budget": research_budget_for_type(research_profile.get("article_type", "")),
            "documentation": payload.get("documentation") or [],
            "project_facts": payload.get("project_facts") or [],
        },
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps,
        "source_research",
        prompt,
        "source_research",
        version,
        ctx=ctx,
        input_budget=stage_input_budget(ctx, "source_research_prompt"),
        audit_meta={
            "github_collection": summarize_github_collection(ctx.material.get("github_analysis")),
            "file_count": len(payload.get("modules") or []),
            "evidence_count": len(payload.get("tasks") or []),
            "fact_count": 0,
        },
    )
    report = validate_research_output(
        data,
        base_report=base_report,
        analysis=enriched,
        profile=research_profile,
    )
    report["tokens"] = {"input": input_tokens, "output": output_tokens}
    report["model_used"] = True
    # evidence_entries 已并入分析 evidence_index，不必在 stage_outputs/研究报告里重复持久化
    report = {key: value for key, value in report.items() if key != "evidence_entries"}
    # 把最终研究报告挂回分析上下文（含回答与独立发现），供后续阶段和审计使用
    enriched["research"] = report
    ctx.material["github_analysis"] = enriched
    for source in ctx.material.get("sources") or []:
        if isinstance(source, dict) and isinstance(source.get("analysis"), dict):
            if source["analysis"].get("project") == enriched.get("project"):
                source["analysis"] = enriched
    source_row = ctx.material.get("source_row")
    if isinstance(source_row, dict) and isinstance(source_row.get("analysis"), dict):
        source_row["analysis"] = enriched
    ctx.material["research_report"] = report

    validation = report.get("validation") or {}
    if validation.get("evidence_rejected"):
        _add_warning_once(
            ctx,
            f"源码研究：{validation.get('evidence_rejected')} 条模型证据未能通过源码核对，已剔除/降级",
        )
    unverified_count = int(validation.get("readme_claims_unverified") or 0)
    if unverified_count:
        _add_warning_once(
            ctx,
            f"源码研究：{unverified_count} 条 README 声称缺少源码实现证据，已标记为待验证，不能写成已实现",
        )
    unknown_tasks = int(validation.get("tasks_unknown") or 0)
    if unknown_tasks:
        _add_warning_once(
            ctx,
            f"源码研究：{unknown_tasks} 个研究任务证据不足，已明确标注未知（不生成猜测内容）",
        )
    coverage = report.get("coverage") or {}
    return {
        "skipped": False,
        "article_type": research_profile.get("article_type", ""),
        "research_dimensions": list(research_profile.get("research_dimensions") or []),
        "research_budget": research_budget_for_type(research_profile.get("article_type", "")),
        "source_sampling": {
            "sampled_source_files": int(coverage.get("sampled_source_files") or len(base_report.get("modules") or [])),
            "selected_modules": len(report.get("selected_modules") or []),
            "limit": int(research_profile.get("source_module_limit") or 0),
        },
        "documentation_count": len(report.get("documentation") or []),
        "areas": report.get("areas") or [],
        "selected_modules": report.get("selected_modules") or [],
        "selected_module_details": report.get("selected_module_details") or [],
        "tasks": report.get("tasks") or [],
        "answers": report.get("answers") or [],
        "findings": report.get("findings") or [],
        "unknowns": report.get("unknowns") or [],
        "unverified_readme_claims": report.get("unverified_readme_claims") or [],
        "validation": validation,
        "research_report": report,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }


# ---------------------------------------------------------------------------
# 3. fact_extraction：提取关键事实
# ---------------------------------------------------------------------------

def _sync_layered_progress(ctx: GenerationContext, prior: dict, done: dict, version: str) -> None:
    """把已完成的分块缓存实时写入 ctx.outputs，使失败/取消路径也能被 runner 落库。

    runner 在阶段失败/取消时用 ctx.outputs 写回 stage_outputs；这里把部分进度挂在
    fact_extraction 输出下，恢复时 stage_fact_extraction 从 _layered.done 读取并跳过
    已完成分块，实现「失败后从未完成分块恢复」。
    """
    output = dict(prior)
    output["_layered"] = {"prompt_version": version, "done": dict(done)}
    # 关键：标记为「未完成」的阶段性缓存。runner 恢复/完成度判断必须忽略它，
    # 否则该阶段会被当成已完成而跳过，导致恢复后得到零事实的半成品输出。
    output["_incomplete"] = True
    ctx.outputs["fact_extraction"] = output


async def stage_fact_extraction(ctx: GenerationContext, deps: StageDeps) -> dict:
    """分层事实提取：分块 → 逐块提取 → 逐块摘要 → 合并 → 去重 → 冲突 → 全局摘要 → 索引。

    九步中的确定性部分（分块规划/缓存/去重/冲突/摘要/索引/覆盖率）由
    layered_analysis + fact_evidence 承担；本阶段只做编排（渲染 prompt → 调 Provider）。
    - 分块数按上下文窗口 × Token 预算动态决定，不再写死 10 块；
    - 已成功分块缓存到输出，失败恢复只补未完成块；取消在每个分块边界检查；
    - 重复素材（相同指纹+提示词版本）复用缓存，不重复调用模型。
    """
    await deps.progress("fact_extraction", "分层提取可引用事实并核验证据链")
    understanding = ctx.output("understand")
    material_text = str(ctx.material.get("material_text", ""))
    sources = _ctx_sources(ctx)
    plan = plan_chunks(ctx, material_text, source_count=len(sources))

    # 恢复：读取已完成分块的缓存（阶段输出在 runner 失败时已落库）
    prior = dict(ctx.outputs.get("fact_extraction") or {})
    layered_cache = dict(prior.get("_layered") or {})
    done: dict[str, dict] = dict(layered_cache.get("done") or {})
    prompt_context = {
        "key_data": understanding.get("key_data", []),
        "sources": _sources_summary(ctx),
        "source_files": _github_source_files(ctx),
    }
    prompt_context_key = json.dumps(prompt_context, ensure_ascii=False, sort_keys=True, default=str)
    # 缓存键必须用「当前」Prompt 版本：上次运行留下的版本只能作参考，
    # 否则模板更新后 resume 仍用旧版本作 key，会错误复用旧分析结果。
    _, current_prompt_version = await deps.prompts.render(
        "fact_extraction",
        {
            "content": "",
            "budget": 0,
            "key_data": [],
            "sources": [],
            "source_files": [],
            "chunk_index": 0,
            "chunk_total": 1,
        },
    )

    total_chunks = max(1, plan.total_chunks or len(plan.chunks) or 1)
    if plan.truncated or total_chunks > 1:
        _record_context(
            ctx,
            "fact_extraction",
            "分层素材分块",
            {
                "truncated": bool(plan.truncated),
                "original_chars": plan.original_chars,
                "kept_chars": plan.processed_chars,
                "omitted_chars": plan.omitted_chars,
                "skipped_code_blocks": 0,
                "skipped_quotes": 0,
                "protected_truncated": bool(plan.budget_exhausted),
            },
            kind="chunking",
            extra={
                "chunks": total_chunks,
                "planned_chunks": plan.planned_chunks,
                "budget": plan.chunk_chars,
                "token_budget": plan.token_budget,
                "estimated_input_tokens": plan.estimated_input_tokens,
                "context_window": plan.context_window,
                "prompt_reserved": plan.prompt_reserved,
                "output_reserved": plan.output_reserved,
                "budget_fingerprint": plan.budget_fingerprint,
                "truncation_reasons": list(plan.truncation_reasons),
            },
        )

    chunk_fact_lists: list[list[dict]] = []
    chunk_summaries: list[str] = []
    commands: list[Any] = []
    code_snippets: list[Any] = []
    numbers: list[Any] = []
    tokens_in = tokens_out = 0
    cached_chunks = 0
    failed_chunks = 0
    chunks_to_process = plan.chunks or [""]

    for index, chunk in enumerate(chunks_to_process, start=1):
        deps.check_cancel()  # 取消在每个分块边界检查，绝不吞成普通失败
        cache_key = chunk_cache_key(
            chunk,
            current_prompt_version,
            prompt_context_key,
            config_key=plan.budget_fingerprint,
        )
        cached = done.get(cache_key)
        if cached is not None:
            chunk_facts = list(cached.get("facts") or [])
            chunk_fact_lists.append(chunk_facts)
            chunk_summaries.append(str(cached.get("summary") or ""))
            commands.extend(cached.get("commands") or [])
            code_snippets.extend(cached.get("code_snippets") or [])
            numbers.extend(cached.get("numbers") or [])
            tokens_in += int(cached.get("tokens_in") or 0)
            tokens_out += int(cached.get("tokens_out") or 0)
            cached_chunks += 1
            continue

        await deps.progress(
            "fact_extraction",
            f"分层分析第 {index}/{total_chunks} 段（已缓存 {cached_chunks} 段）",
        )
        version = str(layered_cache.get("prompt_version", ""))
        try:
            prompt, version = await deps.prompts.render(
                "fact_extraction",
                {
                    "content": chunk,
                    "budget": len(chunk),
                    "key_data": understanding.get("key_data", []),
                    "sources": _sources_summary(ctx),
                    "source_files": _github_source_files(ctx),
                    "chunk_index": index,
                    "chunk_total": total_chunks,
                },
            )
            data, input_tokens, output_tokens = await _generate_json(
                deps,
                "fact_extraction",
                prompt,
                "fact_extraction",
                version,
                max_tokens=8192,
                ctx=ctx,
                input_budget=PROMPT_OVERHEAD_CHARS + int(plan.chunk_chars or 0),
                audit_meta={
                    "file_count": len(prompt_context.get("source_files") or []),
                    "fact_count": 0,
                    "github_collection": summarize_github_collection(
                        ctx.material.get("github_analysis")
                    ),
                },
                item_key=f"chunk-{index}/{total_chunks}",
            )
        except (TaskCancelledError, PipelineCancelled, asyncio.CancelledError):
            # 取消不吞：让 runner 走取消路径；已完成的块缓存已实时写入 ctx.outputs
            raise
        except Exception as exc:  # noqa: BLE001 单块失败 → 整个阶段失败，可从已完成块恢复
            failed_chunks += 1
            # 先同步已完成块缓存到 ctx.outputs，确保失败路径 runner 落库后可恢复
            _sync_layered_progress(ctx, prior, done, version)
            logger.warning("分层事实提取第 %s/%s 块失败（可从已完成块恢复）：%s", index, total_chunks, exc)
            raise
        chunk_validated = validate_facts(data)
        chunk_facts = chunk_validated["facts"]
        chunk_fact_lists.append(chunk_facts)
        # 每块摘要：优先用模型在本块提取时顺带产出的 chunk_summary（不额外调用模型），
        # 缺失时确定性从本块事实/原文补齐（兼容旧模板 DB 覆盖层与测试 ScriptedProvider）。
        model_summary = str(
            data.get("chunk_summary")
            or data.get("summary")
            or ""
        ).strip()
        chunk_summaries.append(model_summary or summarize_chunk(chunk, chunk_facts))
        commands.extend(chunk_validated["commands"])
        code_snippets.extend(chunk_validated["code_snippets"])
        numbers.extend(chunk_validated["numbers"])
        tokens_in += input_tokens
        tokens_out += output_tokens
        # 缓存已成功分块（含真实 Token，恢复时统计口径不变）
        done[cache_key] = {
            "facts": chunk_facts,
            "summary": chunk_summaries[-1],
            "commands": chunk_validated["commands"],
            "code_snippets": chunk_validated["code_snippets"],
            "numbers": chunk_validated["numbers"],
            "tokens_in": input_tokens,
            "tokens_out": output_tokens,
        }
        _sync_layered_progress(ctx, prior, done, version)

    # 合并 → 全局去重（跨分块重复事实合并证据，不丢来源）
    merged = _merge_chunk_facts(
        chunk_fact_lists, limit=max(MAX_MERGED_FACTS, min(200, total_chunks * 8))
    )
    merged, duplicates = dedupe_facts_global(merged, limit=max(MAX_MERGED_FACTS, total_chunks * 6))

    # 确定性证据核验（唯一核验来源）：语义单位匹配 + 路径/行号 + 多来源冲突
    verified = verify_facts(merged, sources, **_material_kwargs(ctx))
    # 源码研究阶段已回答的源码发现转为事实（带真实源码文件/行号/摘录），
    # 避免事实清单只来自 README；模型研究回答与发现已在 source_research 中逐条核验。
    research_report = _research_report_from_ctx(ctx)
    research_facts_raw = build_research_facts(
        research_report,
        source_id=str(sources[0].get("id") or "") if sources else "",
        commit_sha=str(
            (ctx.material.get("github_analysis") or {}).get("commit_sha")
            if isinstance(ctx.material.get("github_analysis"), dict)
            else ""
        ),
        profile=_research_profile_for_ctx(ctx),
    )
    research_facts_added = 0
    if research_facts_raw:
        research_facts_verified = verify_facts(
            research_facts_raw, sources, **_material_kwargs(ctx)
        )
        existing_fact_keys = {
            (
                re.sub(r"\s+", "", str(item.get("fact_text") or "")),
                str(item.get("source_file_path") or ""),
                item.get("source_line_start"),
            )
            for item in verified
            if isinstance(item, dict)
        }
        for fact in research_facts_verified:
            key = (
                re.sub(r"\s+", "", str(fact.get("fact_text") or "")),
                str(fact.get("source_file_path") or ""),
                fact.get("source_line_start"),
            )
            if key in existing_fact_keys:
                continue
            existing_fact_keys.add(key)
            verified.append(fact)
            research_facts_added += 1
    # Benchmark 指标定义事实：从已采样的 perf/compare 文档确定性提取指标口径，
    # 与 research_facts 一样经过 verify_facts 核验后并入，避免事实清单只有数字没有口径。
    github_analysis = ctx.material.get("github_analysis")
    benchmark_facts_raw = build_benchmark_facts_from_analysis(
        github_analysis if isinstance(github_analysis, dict) else None,
        source_id=str(sources[0].get("id") or "") if sources else "",
    )
    benchmark_facts_added = 0
    if benchmark_facts_raw:
        benchmark_facts_verified = verify_facts(
            benchmark_facts_raw, sources, **_material_kwargs(ctx)
        )
        for fact in benchmark_facts_verified:
            key = (
                re.sub(r"\s+", "", str(fact.get("fact_text") or "")),
                str(fact.get("source_file_path") or ""),
                fact.get("source_line_start"),
            )
            if key in existing_fact_keys:
                continue
            existing_fact_keys.add(key)
            verified.append(fact)
            benchmark_facts_added += 1
    # 横向冲突检测（不同分块/来源对同一模板给出不同数值）
    conflicts = detect_fact_conflicts(verified)
    conflict_ids = {str(c["fact_id"]) for c in conflicts} | {
        str(c["conflict_with"]) for c in conflicts if c.get("conflict_with")
    }
    for item in verified:
        if str(item.get("fact_id")) in conflict_ids:
            item["verification_status"] = "CONFLICTED"
            item.setdefault("verification_note", "分层冲突检测：不同来源数值不一致")
    counts = Counter(str(item.get("verification_status") or "UNVERIFIED") for item in verified)
    verification_summary = {
        "total": len(verified),
        "verified": counts.get("VERIFIED", 0),
        "partially_verified": counts.get("PARTIALLY_VERIFIED", 0),
        "unverified": counts.get("UNVERIFIED", 0),
        "conflicted": counts.get("CONFLICTED", 0),
    }

    # 全局结构化摘要 + 重要事实索引 + 按章节检索函数所需索引
    global_summary = build_global_summary(
        verified, chunk_summaries, understanding=understanding
    )
    fact_index = build_fact_index(verified)

    # 覆盖率统计（含未覆盖来源）：一是分块截断导致整段未分析，二是无事实指向该来源
    covered_source_ids = {
        str(f.get("source_id") or "") for f in verified if f.get("source_id")
    }
    uncovered = detect_uncovered_sources(material_text, plan, sources)
    for source in sources:
        sid = str(source.get("id") or "")
        label = str(source.get("title") or source.get("url") or sid or "未命名来源")
        if (
            sid
            and sid not in covered_source_ids
            and label not in uncovered
            and plan.processed_chars >= plan.original_chars
        ):
            # 原文已全部处理但该来源无任何事实：提示（可能因无证据未提取，不假装覆盖）
            uncovered.append(label)
    coverage = build_coverage_report(
        plan,
        done_chunks=len(chunk_fact_lists),
        failed_chunks=failed_chunks,
        cached_chunks=cached_chunks,
        raw_fact_count=sum(len(items) for items in chunk_fact_lists),
        merged_fact_count=len(verified),
        uncovered_sources=uncovered,
    )
    warning = coverage_warning(coverage)
    if warning:
        _add_warning_once(ctx, warning)
    if duplicates:
        _add_warning_once(ctx, f"全局去重合并 {duplicates} 条重复事实（已并入证据链，未丢失来源）")
    if counts.get("UNVERIFIED") or counts.get("CONFLICTED"):
        _add_warning_once(
            ctx,
            f"事实核查：{counts.get('UNVERIFIED', 0)} 条未验证、"
            f"{counts.get('CONFLICTED', 0)} 条存在来源冲突（写作将标注不确定性）",
        )

    result = {
        "facts": verified,
        "commands": _dedupe_strings(commands, 20),
        "code_snippets": _dedupe_strings(code_snippets, 10),
        "numbers": _dedupe_strings(numbers, 30),
        "verification_summary": verification_summary,
        "conflicts": conflicts,
        "global_summary": global_summary,
        "chunk_summaries": chunk_summaries,
        "fact_index": fact_index,
        "coverage": coverage,
        "chunks": total_chunks,
        "duplicates_merged": duplicates,
        "research_fact_count": research_facts_added,
        "benchmark_fact_count": benchmark_facts_added,
        "tokens": {"input": tokens_in, "output": tokens_out},
        "_layered": {
            "prompt_version": current_prompt_version,
            "budget_fingerprint": plan.budget_fingerprint,
            "done": done,
        },
    }
    return result


# ---------------------------------------------------------------------------
# 4. angle_selection：选择创作角度
# ---------------------------------------------------------------------------

async def stage_angle_selection(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("angle_selection", "选择创作角度")
    understanding = ctx.output("understand")
    facts = ctx.output("fact_extraction")
    narrative_plan = _narrative_plan_for_ctx(ctx)
    angle_facts, _ = _select_compact_facts(
        ctx, "angle_selection", facts.get("facts", []), ctx.budget("facts_for_outline"), "事实清单"
    )
    prompt, version = await deps.prompts.render(
        "angle",
        {
            "summary": understanding.get("summary", ""),
            "key_points": understanding.get("key_points", []),
            "recommended_angles": understanding.get("recommended_angles", []),
            "target_audience": understanding.get("target_audience", ""),
            "limitations": understanding.get("limitations", []),
            "facts": angle_facts,
            "mode": ctx.mode,
            "user_requirements": ctx.instruction or "无特殊要求",
            "research_findings": _research_findings_for_prompt(ctx, max_chars=1200),
            "writing_context": _writing_identity(ctx, include_brand=False) or None,
            "style_context": ctx.style_context or None,
            "narrative_plan": narrative_plan,
            "narrative_type": narrative_plan["narrative_type"],
            "narrative_label": narrative_plan["label"],
            "narrative_guidance": render_narrative_guidance(narrative_plan),
            "content_goal_guidance": (
                render_content_goal_guidance(ctx.article_type) if ctx.article_type else ""
            ),
            "angle_strategy": angle_strategy_for_type(ctx.article_type),
            "angle_strategy_guidance": render_angle_strategy_guidance(ctx.article_type),
            **_type_style_vars(ctx),
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps,
        "angle_selection",
        prompt,
        "angle",
        version,
        ctx=ctx,
        input_budget=stage_input_budget(ctx, "facts_for_outline"),
        audit_meta={"fact_count": len(angle_facts)},
    )
    excluded_angles = [
        str(item).strip() for item in (data.get("excluded_angles") or []) if str(item).strip()
    ][:6]
    # 结构化读者字段：模型可能漏填，按内容目标做确定性兜底，保证下游 brief/outline 有锚点。
    reader_value_mode = is_project_recommendation_content(ctx.article_type)
    target_reader = str(data.get("target_reader") or "").strip()
    if reader_value_mode and not target_reader:
        target_reader = str(understanding.get("target_audience") or "").strip()
    reader_payoff = str(data.get("reader_payoff") or "").strip()
    raw_strength = str(data.get("recommendation_strength") or "").strip().lower()
    strength_values = {"positive", "balanced", "cautious", "neutral"}
    if raw_strength in strength_values:
        recommendation_strength = raw_strength
    elif reader_value_mode:
        # 没有显式强度时，不凭空降级为 cautious；按内容目标默认积极推荐。
        recommendation_strength = str(
            angle_strategy_for_type(ctx.article_type).get("recommendation_strength_default")
            or "balanced"
        )
    else:
        recommendation_strength = "neutral"
    return {
        "angle": str(data.get("angle") or "技术解读"),
        "primary_question": str(data.get("primary_question") or ""),
        "rationale": str(data.get("rationale") or ""),
        "hook": str(data.get("hook") or ""),
        "reader_payoff": reader_payoff,
        "target_reader": target_reader,
        "recommendation_strength": recommendation_strength,
        "content_goal": content_goal_for_type(ctx.article_type),
        "excluded_angles": excluded_angles,
        "narrative_type": narrative_plan["narrative_type"],
        "narrative_label": narrative_plan["label"],
        "narrative_plan": narrative_plan,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }


# ---------------------------------------------------------------------------
# 4b. editorial_brief：写作前的文章策划报告（EditorialBrief）
# ---------------------------------------------------------------------------

def _brief_from_ctx(ctx: GenerationContext) -> dict:
    """读取策划报告（stage 输出本身即 brief 字段 + quality/tokens 附加信息）。"""
    output = ctx.outputs.get("editorial_brief") or {}
    if not isinstance(output, dict):
        return {}
    return {
        key: value
        for key, value in output.items()
        if key not in ("quality", "tokens")
    }


async def stage_editorial_brief(ctx: GenerationContext, deps: StageDeps) -> dict:
    """生成 EditorialBrief：核心问题/核心判断/证据/反方观点/作者洞察/排除素材。"""
    await deps.progress("editorial_brief", "生成文章策划报告")
    understanding = ctx.output("understand")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    narrative_plan = _narrative_plan_for_ctx(ctx)
    brief_facts, _ = _select_compact_facts(
        ctx, "editorial_brief", facts.get("facts", []), ctx.budget("facts_for_outline"), "事实清单"
    )
    prompt, version = await deps.prompts.render(
        "editorial_brief",
        {
            "title": ctx.material.get("title", ""),
            "angle": angle,
            "summary": understanding.get("summary", ""),
            "key_points": understanding.get("key_points", []),
            "advantages": understanding.get("advantages", []),
            "limitations": understanding.get("limitations", []),
            "target_audience": understanding.get("target_audience", ""),
            "facts": brief_facts,
            "target_words": ctx.target_words,
            "material": _ctx_truncate(
                ctx,
                "editorial_brief",
                _writing_material_text(ctx),
                ctx.budget("material_for_outline"),
                "素材",
            ),
            "user_requirements": ctx.instruction or "无特殊要求",
            "writing_context": _writing_identity(ctx, include_brand=False) or None,
            "style_context": ctx.style_context or None,
            "research_findings": _research_findings_for_prompt(ctx, max_chars=1200),
            "narrative_plan": narrative_plan,
            "narrative_type": narrative_plan["narrative_type"],
            "narrative_label": narrative_plan["label"],
            "narrative_guidance": render_narrative_guidance(narrative_plan),
            **_type_style_vars(ctx),
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps,
        "editorial_brief",
        prompt,
        "editorial_brief",
        version,
        ctx=ctx,
        input_budget=stage_input_budget(ctx, "facts_for_outline", "material_for_outline"),
        audit_meta={"fact_count": len(brief_facts)},
    )
    brief = validate_editorial_brief(data, article_type=ctx.article_type)
    quality = brief_quality_checks(
        brief,
        facts.get("facts", []),
        material_text=str(ctx.material.get("material_text", "")),
        article_type=ctx.article_type,
    )
    for warning in quality["warnings"]:
        _add_warning_once(ctx, f"文章策划：{warning}")
    return {
        **brief,
        "narrative_type": narrative_plan["narrative_type"],
        "narrative_label": narrative_plan["label"],
        "quality": quality,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }


# ---------------------------------------------------------------------------
# 5. outline：生成大纲（第四节字段 + 章节职责）
# ---------------------------------------------------------------------------

async def _generate_outline(
    ctx: GenerationContext,
    deps: StageDeps,
    *,
    review_issues: list[str] | None = None,
    record_stage_key: str = "outline",
) -> tuple[dict, int, int]:
    """渲染 outline Prompt → 调 Provider → 校验；可带审查问题清单重写。"""
    understanding = ctx.output("understand")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    narrative_plan = _narrative_plan_for_ctx(ctx)
    budget = ctx.budget("material_for_outline")
    outline_facts, _ = _select_compact_facts(
        ctx, "outline", facts.get("facts", []), ctx.budget("facts_for_outline"), "事实清单"
    )
    prompt, version = await deps.prompts.render(
        "outline",
        {
            "title": ctx.material.get("title", ""),
            "angle": angle.get("angle", ""),
            "hook": angle.get("hook", ""),
            "brief": _brief_from_ctx(ctx),
            "summary": understanding.get("summary", ""),
            "key_points": understanding.get("key_points", []),
            "facts": outline_facts,
            "target_words": ctx.target_words,
            "material": _ctx_truncate(
                ctx,
                "outline",
                _writing_material_text(ctx),
                budget,
                "素材",
            ),
            "user_requirements": ctx.instruction or "无特殊要求",
            "writing_context": _writing_identity(ctx, include_brand=False) or None,
            "style_context": ctx.style_context or None,
            "review_issues": review_issues or None,
            "research_findings": _research_findings_for_prompt(ctx, max_chars=1500),
            "narrative_plan": narrative_plan,
            "narrative_type": narrative_plan["narrative_type"],
            "narrative_label": narrative_plan["label"],
            "narrative_guidance": render_narrative_guidance(narrative_plan),
            **_type_style_vars(ctx),
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps,
        record_stage_key,
        prompt,
        "outline",
        version,
        ctx=ctx,
        input_budget=stage_input_budget(ctx, "facts_for_outline", "material_for_outline"),
        audit_meta={"fact_count": len(outline_facts)},
    )
    outline = validate_outline(data, ctx.target_words, article_type=ctx.article_type)
    if not outline.get("target_reader"):
        brief = _brief_from_ctx(ctx)
        outline["target_reader"] = str(brief.get("target_reader") or "").strip()
    outline["tokens"] = {"input": input_tokens, "output": output_tokens}
    return outline, input_tokens, output_tokens


def _finalize_outline_research(
    ctx: GenerationContext, outline: dict
) -> tuple[dict, dict]:
    """生成/修订大纲后、进入写作前：合并同题章节并生成章节研究规划。"""
    sections = outline.get("sections") if isinstance(outline, dict) else []
    merged = merge_similar_outline_sections(sections or [], article_type=ctx.article_type)
    merges = merged.get("merges") or []
    if merges:
        try:
            rebuilt = validate_outline(
                {"sections": merged["sections"]},
                ctx.target_words,
                article_type=ctx.article_type,
            )
        except ValueError:
            rebuilt = {
                "sections": merged["sections"],
                "estimated_total": outline.get("estimated_total", 0),
                "drift_warning": outline.get("drift_warning", ""),
            }
        preserved = {
            key: value
            for key, value in outline.items()
            if key not in ("sections", "estimated_total", "drift_warning")
        }
        outline = {**rebuilt, **preserved, "sections": rebuilt["sections"]}
        reader_value_mode = outline_strategy_for_type(ctx.article_type).get("mode") == "reader_value"
        for merge in merges:
            _add_warning_once(
                ctx,
                "章节研究问题高度相似，已合并："
                + f"「{merge['merged_title']}」并入「{merge['kept_title']}」"
                + f"（相似度 {merge['similarity']}），不再分别扩写"
                + ("（项目推荐：同一卖点只讲一次）" if reader_value_mode else ""),
            )
    facts_output = ctx.outputs.get("fact_extraction") or {}
    facts_list = facts_output.get("facts") if isinstance(facts_output, dict) else []
    plan = build_section_research_plan(
        outline.get("sections", []),
        brief=_brief_from_ctx(ctx),
        facts=facts_list if isinstance(facts_list, list) else [],
        material_text=str(ctx.material.get("material_text") or ""),
        article_type=ctx.article_type,
    )
    # 每章写入全文编辑契约：唯一职责、核心问题、新信息、可引用事实、禁止重复、
    # 前后章节关系。写作与写作完成后的全文编辑共用同一份数据，避免只靠 Prompt 约束。
    outline = apply_section_edit_contracts(outline)
    outline["research_plan"] = plan
    outline["merged_sections"] = merges
    for warning in plan.get("warnings") or []:
        _add_warning_once(ctx, f"章节研究规划：{warning}")
    return outline, merged


async def stage_outline(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("outline", "生成文章大纲")
    outline, _input_tokens, _output_tokens = await _generate_outline(ctx, deps)
    outline, _merged = _finalize_outline_research(ctx, outline)
    if outline.get("drift_warning"):
        ctx.warnings.append(outline["drift_warning"])
    return outline


# ---------------------------------------------------------------------------
# 6. outline_review：检查大纲完整性（可自动修订 / 未通过时按审查意见自动重写）
# ---------------------------------------------------------------------------

async def stage_outline_review(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("outline_review", "审查大纲")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    outline = ctx.output("outline")
    manual_or_legacy_outline = not bool(outline.get("research_plan"))
    if manual_or_legacy_outline:
        outline, _ = _finalize_outline_research(ctx, outline)
        ctx.set_output("outline", outline)
    brief = _brief_from_ctx(ctx)
    facts_list = facts.get("facts", [])
    material_text = str(ctx.material.get("material_text", ""))
    outline_quality = analyze_outline_quality(
        outline.get("sections", []),
        brief,
        facts_list,
        material_text,
        article_type=ctx.article_type,
        platform=ctx.platform,
    )
    review_facts, _ = _select_compact_facts(
        ctx, "outline_review", facts_list, ctx.budget("facts_for_outline"), "事实清单"
    )
    prompt, version = await deps.prompts.render(
        "outline_review",
        {
            "angle": angle.get("angle", ""),
            "brief": brief,
            "target_reader": str(
                outline.get("target_reader") or brief.get("target_reader") or ""
            ),
            "outline": outline.get("sections", []),
            "facts": review_facts,
            "outline_quality": {
                "ok": outline_quality["ok"],
                "issues": outline_quality["issues"],
                "warnings": outline_quality["warnings"],
                "duplicate_pairs": outline_quality["duplicate_pairs"],
                "title_pattern_repeats": outline_quality["title_pattern_repeats"],
                "readme_paraphrase": outline_quality["readme_paraphrase"],
                "off_brief": outline_quality["off_brief"],
                "similar_question_pairs": outline_quality.get("similar_question_pairs") or [],
                "information_gain_issues": outline_quality.get("information_gain_issues") or [],
                "evidence_gaps": outline_quality.get("evidence_gaps") or [],
                "dependencies": outline_quality.get("dependencies") or {},
                "role_counts": outline_quality.get("role_counts") or {},
                "research_report_consecutive": outline_quality.get("research_report_consecutive") or [],
            },
            "target_words": ctx.target_words,
            "research_findings": _research_findings_for_prompt(ctx, max_chars=1500),
            **_type_style_vars(ctx),
        },
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps,
        "outline_review",
        prompt,
        "outline_review",
        version,
        ctx=ctx,
        input_budget=stage_input_budget(ctx, "facts_for_outline"),
        audit_meta={"fact_count": len(review_facts)},
    )
    deterministic_issues = list(outline_quality.get("issues") or [])
    missing_contract_markers = (
        "没有定义独立研究问题",
        "没有声明必须研究的素材",
        "没有声明允许使用的事实",
        "没有定义信息增量目标",
    )
    blocking_issues = [
        issue
        for issue in deterministic_issues
        if not (
            manual_or_legacy_outline
            and any(marker in issue for marker in missing_contract_markers)
        )
    ]
    effective_blocking_issues = [
        issue
        for issue in [*deterministic_issues, *[str(i) for i in (data.get("issues") or [])]]
        if issue.strip()
        and not (
            manual_or_legacy_outline
            and any(marker in issue for marker in missing_contract_markers)
        )
    ]
    issues: list[str] = []
    for raw in deterministic_issues + [str(i) for i in (data.get("issues") or [])]:
        text = raw.strip()
        if text and text not in issues:
            issues.append(text)
    revised = data.get("revised_outline")
    result: dict[str, Any] = {
        "ok": bool(data.get("ok")) and not blocking_issues,
        "issues": issues,
        "revised": False,
        "outline_quality": outline_quality,
        "section_research_plan": outline_quality.get("section_research_plan")
        or outline.get("research_plan"),
        "merges": outline.get("merged_sections") or [],
        "tokens": {"input": input_tokens, "output": output_tokens},
    }
    if revised:
        try:
            new_outline = validate_outline(
                revised, ctx.target_words, article_type=ctx.article_type
            )
            new_outline, merged = _finalize_outline_research(ctx, new_outline)
            ctx.set_output("outline", new_outline)
            result["revised"] = True
            new_quality = analyze_outline_quality(
                new_outline.get("sections", []),
                brief,
                facts_list,
                material_text,
                article_type=ctx.article_type,
                platform=ctx.platform,
            )
            result["outline_quality"] = new_quality
            result["section_research_plan"] = new_quality.get("section_research_plan")
            result["merges"] = merged.get("merges") or []
            if new_quality.get("issues"):
                result["issues"] = list(dict.fromkeys(issues + list(new_quality["issues"])))
            else:
                result["ok"] = bool(data.get("ok"))
        except ValueError as exc:
            result["issues"] = issues + [f"修订大纲无效（保留原大纲）：{exc}"]
    if not result["ok"] and not result["revised"] and effective_blocking_issues:
        # 审查未通过且模型未给修订稿：带着问题清单自动重写一次大纲，
        # 避免带着重复/编造章节继续写作。
        await deps.progress("outline_review", "按审查意见自动重写大纲")
        try:
            repaired, in2, out2 = await _generate_outline(
                ctx, deps, review_issues=issues, record_stage_key="outline_review"
            )
        except Exception as exc:  # noqa: BLE001 自动重写失败不阻断（保留原大纲并告警）
            result["issues"] = issues + [f"自动重写大纲失败（保留原大纲）：{exc}"]
        else:
            repaired, merged = _finalize_outline_research(ctx, repaired)
            ctx.set_output("outline", repaired)
            result["revised"] = True
            result["auto_revised"] = True
            result["merges"] = merged.get("merges") or []
            repaired_quality = analyze_outline_quality(
                repaired.get("sections", []),
                brief,
                facts_list,
                material_text,
                article_type=ctx.article_type,
                platform=ctx.platform,
            )
            result["outline_quality"] = repaired_quality
            result["section_research_plan"] = repaired_quality.get("section_research_plan")
            if repaired_quality.get("issues"):
                result["issues"] = list(
                    dict.fromkeys(issues + list(repaired_quality["issues"]))
                )
            input_tokens += in2
            output_tokens += out2
            result["tokens"] = {"input": input_tokens, "output": output_tokens}
            if repaired.get("drift_warning"):
                ctx.warnings.append(repaired["drift_warning"])
            ctx.warnings.append("大纲审查未通过，已按审查意见自动重写大纲")
    if not result["ok"] and not result["revised"]:
        # 结构性缺陷且无修订 → 记录问题但继续（人工可在前端编辑大纲后继续）
        ctx.warnings.append("大纲审查未通过且无自动修订：可人工编辑大纲后从 writing 继续")
    return result


# ---------------------------------------------------------------------------
# 6b. targeted_research：写作前按章节定向检索证据（本地确定性，无模型调用）
# ---------------------------------------------------------------------------

async def stage_targeted_research(ctx: GenerationContext, deps: StageDeps) -> dict:
    """为每章构建确定性证据包：相关事实 + 源码摘录 + 素材片段 + 证据边界。

    复用 `build_section_research_plan` / `retrieve_facts_for_query` /
    `SectionEvidenceIndex.select_for_section`，不调用模型；结果写入
    `ctx.targeted_evidence`，写作阶段按章节注入 `targeted_evidence`。
    """
    await deps.progress("targeted_research", "按章节定向检索证据")
    outline = ctx.output("outline")
    sections = outline.get("sections") or []
    facts_output = ctx.outputs.get("fact_extraction") or {}
    all_facts = _writing_facts(ctx, facts_output.get("facts") or [])
    fact_index = _writing_facts(ctx, facts_output.get("fact_index") or [])
    brief = _brief_from_ctx(ctx)
    plan = outline.get("research_plan") if isinstance(outline.get("research_plan"), dict) else None
    if not plan:
        plan = build_section_research_plan(
            sections,
            brief=brief,
            facts=all_facts,
            material_text=str(ctx.material.get("material_text") or ""),
            article_type=ctx.article_type,
        )
    plan_by_id = {
        str(item.get("section_id")): item
        for item in (plan.get("sections") or [])
        if isinstance(item, dict)
    }
    research_profile = _research_profile_for_ctx(ctx)
    evidence_index = build_section_evidence_index(
        ctx.material.get("github_analysis"), profile=research_profile
    )
    material_text = _writing_material_text(ctx)
    evidence_budget = min(
        ctx.budget("targeted_evidence_per_section"),
        int(research_profile.get("section_evidence_chars") or 2400),
    )
    material_budget = ctx.budget("material_for_writing")
    total = len(sections)
    bundles: dict[str, dict] = {}
    rows: list[dict] = []
    warnings: list[str] = []
    for index, section in enumerate(sections, start=1):
        section_id = str(section.get("section_id") or f"section-{index}")
        plan_section = plan_by_id.get(section_id) or {}
        section_facts, requested_ids = _select_section_facts(
            all_facts, section, fact_index=fact_index or None
        )
        compact = compact_facts_for_prompt(section_facts, limit=12, excerpt_chars=200)
        query = " ".join(
            str(part or "")
            for part in (
                plan_section.get("research_question")
                or section.get("research_question")
                or section.get("main_question"),
                section.get("title"),
                section.get("core_message"),
                *(section.get("key_claims") or []),
                *(section.get("necessary_facts") or []),
                *(section.get("must_study") or []),
                *(section.get("required_evidence") or []),
            )
        )
        allowed_fact_ids = {
            str(fid)
            for fid in (plan_section.get("allowed_fact_ids") or [])
            if str(fid)
        }
        if requested_ids or allowed_fact_ids:
            # 章节已绑定事实（大纲 fact_ids / 研究计划允许清单）时，
            # 定向检索不得引入未绑定事实，保持「写作阶段只注入本章绑定事实」不变量。
            allowed_pool = {*requested_ids, *allowed_fact_ids}
            retrieved = [
                fact
                for fact in all_facts
                if str(fact.get("fact_id") or "") in allowed_pool
            ]
        else:
            retrieved = retrieve_facts_for_query(
                all_facts, query, index=fact_index or None, limit=8
            )
        seen_ids = {str(item.get("fact_id")) for item in compact if item.get("fact_id")}
        for fact in retrieved:
            fid = str(fact.get("fact_id") or "")
            if fid and fid in seen_ids:
                continue
            compact.append({
                "fact_id": fid,
                "fact_text": str(fact.get("fact_text") or fact.get("fact") or "")[:200],
                "verification_status": str(fact.get("verification_status") or ""),
                "source_ref": str(
                    fact.get("source_ref") or fact.get("source_location") or ""
                )[:120],
            })
            if fid:
                seen_ids.add(fid)
            if len(compact) >= 16:
                break
        selection = (
            evidence_index.select_for_section(
                section,
                section_index=index,
                section_total=total,
                budget=evidence_budget,
                per_evidence_chars=int(
                    research_profile.get("section_evidence_per_item_chars") or 2400
                ),
                max_items=int(research_profile.get("section_evidence_max_items") or 4),
            )
            if evidence_index is not None
            else None
        )
        excerpt = _select_material_for_section(
            ctx,
            "targeted_research",
            section,
            material_text,
            material_budget,
            index=index,
            total=total,
        )
        bundle = {
            "section_id": section_id,
            "title": str(section.get("title") or ""),
            "research_question": str(
                plan_section.get("research_question")
                or section.get("research_question")
                or section.get("main_question")
                or ""
            ),
            "core_message": str(
                plan_section.get("core_message") or section.get("core_message") or ""
            ),
            "recommended_expression": str(
                section.get("recommended_expression") or ""
            ),
            "facts": compact,
            "fact_ids": [str(item.get("fact_id")) for item in compact if item.get("fact_id")],
            "requested_fact_ids": requested_ids,
            "source_evidence": (
                [item.to_dict() for item in selection.injected] if selection is not None else []
            ),
            "source_evidence_prompt": (
                selection.prompt_text if selection is not None else ""
            ),
            "source_evidence_ids": (
                selection.injected_ids if selection is not None else []
            ),
            "source_evidence_paths": (
                selection.injected_paths if selection is not None else []
            ),
            "material_excerpt": excerpt,
            "evidence_status": str(plan_section.get("evidence_status") or "supported"),
            "scope_instruction": str(plan_section.get("scope_instruction") or ""),
            "must_study": list(plan_section.get("must_study") or section.get("must_study") or []),
            "allowed_evidence": list(
                plan_section.get("allowed_evidence") or section.get("allowed_evidence") or []
            ),
            "evidence_count": len(compact)
            + (len(selection.injected) if selection is not None else 0),
        }
        bundles[section_id] = bundle
        rows.append(bundle)
        if not compact and not bundle["source_evidence"]:
            warnings.append(
                f"第 {index} 章「{section.get('title') or section_id}」定向检索未找到事实或源码证据"
            )
    for warning in warnings[:6]:
        _add_warning_once(ctx, f"定向检索：{warning}")
    output = {
        "sections": rows,
        "by_section": bundles,
        "research_dimensions": list(research_dimensions_for_type(ctx.article_type)),
        "research_budget": research_budget_for_type(ctx.article_type),
        "warnings": warnings,
        "local": True,
    }
    ctx.targeted_evidence = output
    return output


# ---------------------------------------------------------------------------
# 7. writing：分章节生成正文（第五节：逐章 + 上下文衔接 + 防重复）
# ---------------------------------------------------------------------------

def _normalize_ai_markdown(content: str) -> str:
    """AI 生成的 Markdown 在阶段边界统一做 Markdown-aware 规范化。

    只修复错误转义/重复参考来源/多余空行；代码块、行内代码、数学公式、链接地址
    与单字符字面量转义保持原样。阶段输入输出均保持纯 Markdown 文本，不依赖 JSON
    传输层或前端渲染器兜底。
    """
    if not content:
        return content
    return normalize_markdown(content).normalized


async def stage_writing(ctx: GenerationContext, deps: StageDeps) -> dict:
    outline = ctx.output("outline")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    understanding = ctx.output("understand")
    sections = outline["sections"]
    total = len(sections)

    template_key = await deps.prompts.writing_template_key(ctx.mode, ctx.article_type)
    regen_section = str(ctx.extra.get("regen_section") or "")
    existing_complete = (ctx.outputs.get("writing") or {}).get("sections", [])
    existing_partial = (ctx.outputs.get("_writing_partial") or {}).get("sections", [])
    written: dict[str, dict] = {}
    for item in (existing_complete or existing_partial or []):
        sid = item.get("section_id")
        if sid:
            written[str(sid)] = item
    material_budget = ctx.budget("material_for_writing")
    facts_budget = ctx.budget("facts_for_writing")
    prev_budget = ctx.budget("previous_context")
    source_evidence_budget = ctx.budget("section_source_evidence")
    github_analysis = _compact_github_analysis(
        ctx,
        "writing",
        ctx.material.get("github_analysis"),
        ctx.budget("github_analysis_for_writing"),
    )
    # 章节级源码证据索引：从原始分析构建一次，逐章检索并注入实际源码摘录
    # （与上面的索引压缩无关；压缩后的 evidence_index 仍作为全仓库文件索引进入每章）。
    section_evidence_index = build_section_evidence_index(ctx.material.get("github_analysis"))
    # 写作只用筛选后的素材视图；完整 README 原文仅供 fact_extraction 核查阶段使用
    material_text = _writing_material_text(ctx)

    source_analysis_output = ctx.outputs.get("source_analysis")
    github_collection = (
        source_analysis_output.get("github_collection")
        if isinstance(source_analysis_output, dict)
        and isinstance(source_analysis_output.get("github_collection"), dict)
        else summarize_github_collection(ctx.material.get("github_analysis"))
    )
    compact_info = (
        (ctx.material.get("_github_analysis_compacts") or {}).get("writing")
        if isinstance(ctx.material.get("_github_analysis_compacts"), dict)
        else None
    )
    compact_info = compact_info if isinstance(compact_info, dict) else {}
    github_sections = (
        analyze_github_sections(
            sections,
            ctx.material.get("github_analysis"),
            compact_info.get("compact"),
            compact_info.get("report") if isinstance(compact_info.get("report"), dict) else {},
        )
        if compact_info.get("compact") is not None
        else None
    )
    writing_budget = stage_input_budget(
        ctx,
        "material_for_writing",
        "facts_for_writing",
        "github_analysis_for_writing",
        "section_source_evidence",
        "previous_context",
    )
    writing_gh_meta = _github_stage_audit_meta(ctx, "writing")
    section_warnings_collected: list[str] = []
    section_audits_collected: list[dict[str, Any]] = []

    tokens_in = tokens_out = 0
    prompts_used: list[str] = []
    outline_for_prompt = {"sections": _compact_outline(sections)}
    research_findings_text = _research_findings_for_prompt(ctx, max_chars=1800)
    editorial_brief = _brief_from_ctx(ctx)
    narrative_plan = _narrative_plan_for_ctx(ctx, sections=sections)
    narrative_guidance = render_narrative_guidance(narrative_plan)
    all_facts = _writing_facts(ctx, facts.get("facts", []))
    fact_index = _writing_facts(ctx, facts.get("fact_index") or [])
    # 每章写作前重新计算研究规划（人工编辑大纲后直接从 writing 恢复也能生效）
    section_research_plan = build_section_research_plan(
        sections,
        brief=editorial_brief,
        facts=all_facts,
        material_text=str(ctx.material.get("material_text") or ""),
        article_type=ctx.article_type,
    )
    research_plan_by_id = {
        str(item.get("section_id")): item
        for item in (section_research_plan.get("sections") or [])
        if isinstance(item, dict)
    }
    edit_contract_by_id = {
        str(item.get("section_id")): item
        for item in (outline.get("edit_contracts") or [])
        if isinstance(item, dict)
    }
    current_section: dict[str, Any] | None = None

    try:
        for index, section in enumerate(sections, start=1):
            current_section = section
            section_id = section["section_id"]
            if section_id in written and (not regen_section or section_id != regen_section):
                continue  # 已写章节复用（单章重生成只重写目标章节；断点恢复只补缺失章节）
            deps.check_cancel()
            await deps.progress(
                "writing", f"写作 {index}/{total}：{section['title']}（模板 {template_key}）"
            )
            # 作者身份按章节定位：开头只在第一章、结尾/签名只在最后一章（Prompt 02）
            section_writing_context = _writing_identity(
                ctx, section_index=index, section_total=total
            )

            # 前文摘要：只取前一章结尾 + 之前章节标题（不含当前章节与后续章节）
            previous_sections = [
                written[str(s["section_id"])]
                for s in sections[: index - 1]
                if str(s["section_id"]) in written
            ]
            previous_contents = [
                str(s.get("content")) for s in previous_sections if s.get("content")
            ]
            previous_tail = previous_contents[-1][-prev_budget:] if previous_contents else ""
            written_titles = [
                s.get("title") for s in previous_sections if s.get("title")
            ]
            plan_section = research_plan_by_id.get(str(section_id)) or {}
            actual_previous_conclusions: list[str] = []
            for previous_section in previous_sections:
                actual_previous_conclusions.extend(
                    extract_section_core_conclusions(
                        str(previous_section.get("content") or ""), limit=3
                    )
                )
            previous_core_conclusions = list(
                dict.fromkeys(
                    [
                        *(plan_section.get("previous_core_conclusions") or []),
                        *actual_previous_conclusions,
                    ]
                )
            )[:12]
            forbidden_repeats = list(
                dict.fromkeys(
                    [
                        *(plan_section.get("forbidden_repeats") or []),
                        *previous_core_conclusions,
                    ]
                )
            )[:16]
            section_role_label = plan_section.get("section_role_label") or section.get("section_role_label") or ""
            research_question = (
                plan_section.get("research_question")
                or section.get("research_question")
                or section.get("main_question")
                or ""
            )

            section_facts: list[dict] = []
            included_fact_ids: list[str] = []
            omitted_fact_ids: list[str] = []
            compact_section_facts: list[dict] = []
            material_excerpt = ""
            section_evidence_injected: list[dict] = []
            section_evidence_ids: list[str] = []
            section_evidence_paths: list[str] = []
            section_evidence_omitted_ids: list[str] = []
            section_evidence_omitted_paths: list[str] = []
            section_evidence_unavailable_ids: list[str] = []
            section_evidence_unavailable_paths: list[str] = []
            section_evidence_used_chars = 0
            if ctx.mode == "faithful":
                chunk = _faithful_chunk_for(section, material_text)
                material_excerpt = chunk
                prompt, version = await deps.prompts.render(
                    template_key,
                    {
                        "chunk": _ctx_truncate(
                            ctx,
                            "writing",
                            chunk,
                            material_budget,
                            f"原文片段（第{index}章）",
                        ),
                        "style_context": ctx.style_context or None,
                        "writing_context": section_writing_context or None,
                        "author_style_context": _author_style_context_for_ctx(ctx),
                    },
                )
            else:
                plan_allowed_ids = [
                    str(fid)
                    for fid in (plan_section.get("allowed_fact_ids") or [])
                    if str(fid)
                ]
                section_for_facts = section
                if plan_allowed_ids and section.get("fact_ids"):
                    section_for_facts = {
                        **section,
                        "fact_ids": list(
                            dict.fromkeys(
                                [*(section.get("fact_ids") or []), *plan_allowed_ids]
                            )
                        ),
                    }
                section_facts, requested_fact_ids = _select_section_facts(
                    all_facts, section_for_facts, fact_index=fact_index
                )
                all_compact = compact_facts_for_prompt(section_facts, limit=60, excerpt_chars=160)
                compact_section_facts, _ = _select_compact_facts(
                    ctx,
                    "writing",
                    section_facts,
                    facts_budget,
                    f"第{index}章事实清单",
                )
                facts_text = json.dumps(compact_section_facts, ensure_ascii=False)
                if len(compact_section_facts) < len(all_compact):
                    facts_text += (
                        f"\n[系统提示：第{index}章事实清单因上下文预算被截断，已保留 "
                        f"{len(compact_section_facts)}/{len(all_compact)} 条完整事实，"
                        "请勿假设未提供事实的内容]"
                    )
                included_fact_ids = [
                    str(item.get("fact_id"))
                    for item in compact_section_facts
                    if item.get("fact_id")
                ]
                selected_ids_set = set(included_fact_ids)
                omitted_fact_ids = [
                    str(item.get("fact_id"))
                    for item in all_compact
                    if item.get("fact_id")
                    and str(item.get("fact_id")) not in selected_ids_set
                ]
                material_excerpt = _select_material_for_section(
                    ctx,
                    "writing",
                    section,
                    material_text,
                    material_budget,
                    index=index,
                    total=total,
                )
                # 章节级源码证据：按本章职责检索、排序并按独立预算注入实际源码摘录。
                # 未注入的候选（预算不足/无正文）显式记录，绝不当作模型已阅读。
                section_evidence = (
                    section_evidence_index.select_for_section(
                        section,
                        section_index=index,
                        section_total=total,
                        budget=source_evidence_budget,
                    )
                    if section_evidence_index is not None
                    else None
                )
                section_source_evidence_text = (
                    section_evidence.prompt_text if section_evidence is not None else ""
                )
                section_evidence_ids = (
                    section_evidence.injected_ids if section_evidence is not None else []
                )
                section_evidence_paths = (
                    section_evidence.injected_paths if section_evidence is not None else []
                )
                section_evidence_omitted_ids = (
                    section_evidence.omitted_ids if section_evidence is not None else []
                )
                section_evidence_omitted_paths = (
                    section_evidence.omitted_paths if section_evidence is not None else []
                )
                section_evidence_unavailable_ids = (
                    section_evidence.unavailable_ids if section_evidence is not None else []
                )
                section_evidence_unavailable_paths = (
                    section_evidence.unavailable_paths if section_evidence is not None else []
                )
                section_evidence_used_chars = (
                    section_evidence.used_chars if section_evidence is not None else 0
                )
                section_evidence_injected = (
                    [item.to_dict() for item in section_evidence.injected]
                    if section_evidence is not None
                    else []
                )
                if section_evidence is not None and (
                    section_evidence.omitted_by_budget or section_evidence.unavailable
                ):
                    warning = (
                        f"上下文截断（writing·第{index}章源码证据）：注入 "
                        f"{len(section_evidence.injected)} 条源码摘录"
                        f"（{section_evidence.used_chars} 字符），"
                        f"因预算省略 {len(section_evidence.omitted_by_budget)} 条"
                    )
                    if section_evidence.unavailable:
                        warning += f"，缺少正文 {len(section_evidence.unavailable)} 条"
                    _record_context(
                        ctx,
                        "writing",
                        f"第{index}章源码证据",
                        {
                            "truncated": bool(
                                section_evidence.omitted_by_budget
                                or section_evidence.unavailable
                            ),
                            "original_chars": (
                                section_evidence.used_chars + section_evidence.omitted_chars
                            ),
                            "kept_chars": section_evidence.used_chars,
                            "omitted_chars": section_evidence.omitted_chars,
                            "skipped_code_blocks": 0,
                            "skipped_quotes": 0,
                            "protected_truncated": False,
                        },
                        kind="source_evidence",
                        warning=warning,
                        extra={
                            "section_id": str(section_id),
                            "section_index": index,
                            "budget": source_evidence_budget,
                            "source_evidence_injected_count": len(section_evidence.injected),
                            "source_evidence_omitted_count": len(section_evidence.omitted_by_budget),
                            "source_evidence_unavailable_count": len(section_evidence.unavailable),
                            "source_evidence_omitted": [
                                item.to_dict() for item in section_evidence.omitted_by_budget
                            ],
                            "source_evidence_injected_ids": section_evidence_ids,
                            "source_evidence_injected_paths": section_evidence_paths,
                        },
                    )
                common_vars = {
                    "title": ctx.material.get("title", ""),
                    "angle": angle.get("angle", ""),
                    "outline": outline_for_prompt,
                    "section_index": index,
                    "section_total": total,
                    "section_title": section["title"],
                    "section_length": plan_section.get("suggested_length")
                    or section["estimated_length"],
                    "target_words": ctx.target_words,
                    "section_key_points": section["key_points"],
                    "editorial_brief": editorial_brief,
                    "target_reader": str(
                        outline.get("target_reader")
                        or editorial_brief.get("target_reader")
                        or ""
                    ),
                    "section_purpose": section.get("section_purpose") or section.get("purpose") or "",
                    "section_core_message": section.get("core_message") or "",
                    "section_edit_contract": render_section_edit_contract(
                        edit_contract_by_id.get(str(section_id)) or section
                    ),
                    "section_necessary_facts": section.get("necessary_facts") or [],
                    "section_recommended_expression": section.get("recommended_expression") or "",
                    "section_role": section_role_label,
                    "section_role_key": plan_section.get("section_role")
                    or section.get("section_role")
                    or "",
                    "main_question": research_question,
                    "research_question": research_question,
                    "section_key_claims": section.get("key_claims", []),
                    "required_evidence": section.get("required_evidence", []),
                    "must_study": plan_section.get("must_study")
                    or section.get("must_study")
                    or [],
                    "allowed_evidence": plan_section.get("allowed_evidence")
                    or section.get("allowed_evidence")
                    or [],
                    "new_information": plan_section.get("information_gain_target")
                    or section.get("new_information", ""),
                    "information_gain_target": plan_section.get("information_gain_target")
                    or section.get("information_gain_target")
                    or section.get("new_information", ""),
                    "previous_section_dependency": section.get("previous_section_dependency", ""),
                    "depends_on": plan_section.get("depends_on")
                    or section.get("depends_on")
                    or [],
                    "avoid_repeating": section.get("avoid_repeating", []),
                    "previous_core_conclusions": previous_core_conclusions,
                    "forbidden_repeats": forbidden_repeats,
                    "evidence_status": plan_section.get("evidence_status", "supported"),
                    "scope_instruction": plan_section.get("scope_instruction", ""),
                    "author_analysis": section.get("author_analysis", ""),
                    "section_fact_ids": requested_fact_ids,
                    "facts": facts_text,
                    "material": material_excerpt,
                    "previous_tail": previous_tail,
                    "written_titles": written_titles,
                    "style_context": ctx.style_context or None,
                    "writing_context": section_writing_context or None,
                    "narrative_plan": narrative_plan,
                    "narrative_type": narrative_plan["narrative_type"],
                    "narrative_label": narrative_plan["label"],
                    "narrative_guidance": narrative_guidance,
                    "section_narrative_guidance": render_narrative_guidance(
                        narrative_plan,
                        section_id=str(section_id),
                        include_overview=False,
                    ),
                    "project_url": _project_url_for_ctx(ctx, all_facts),
                    "user_requirements": ctx.instruction or "无特殊要求",
                    "github_analysis": github_analysis or {},
                    "section_source_evidence": section_source_evidence_text,
                    "research_findings": research_findings_text,
                    "summary": understanding.get("summary", ""),
                    "targeted_evidence": _targeted_evidence_for_section(ctx, str(section_id)),
                    **_type_style_vars(ctx),
                }
                prompt, version = await deps.prompts.render(
                    template_key, common_vars, style_rules=ctx.style_rules
                )

            writing_entries = deps.consume_context_entries(ctx, "writing")
            _warn_start, writing_new_warnings = deps.consume_warning_slice(ctx, "writing")
            non_faithful = ctx.mode != "faithful"
            gh_meta = writing_gh_meta if non_faithful else {}
            stage_audit = build_stage_audit(
                ctx,
                "writing",
                model=deps.model,
                input_budget=writing_budget,
                prompt=prompt,
                context_entries=writing_entries,
                extra_warnings=writing_new_warnings,
                item_key=str(section_id),
                section_id=str(section_id),
                fact_count=len(included_fact_ids) if non_faithful else 0,
                file_count=int(gh_meta.get("file_count") or 0),
                evidence_count=int(gh_meta.get("evidence_count") or 0),
                included_file_paths=gh_meta.get("included_file_paths") or [],
                excerpt_file_paths=gh_meta.get("excerpt_file_paths") or [],
                included_evidence_ids=gh_meta.get("included_evidence_ids") or [],
                dropped_file_paths=gh_meta.get("dropped_file_paths") or [],
                dropped_evidence_ids=gh_meta.get("dropped_evidence_ids") or [],
                github_collection=github_collection,
                compression_reports=gh_meta.get("compression_reports")
                if non_faithful
                else None,
            )
            section_audit = build_section_audit(
                ctx,
                section=section,
                index=index,
                total=total,
                prompt=prompt,
                stage_audit=stage_audit,
                github_sections=github_sections if non_faithful else None,
                selected_fact_ids=included_fact_ids if non_faithful else [],
                omitted_fact_ids=omitted_fact_ids if non_faithful else [],
                selected_facts=compact_section_facts if non_faithful else [],
                material_excerpt=material_excerpt,
                github_collection=github_collection,
                mode=ctx.mode,
                source_evidence=section_evidence_injected if non_faithful else None,
                source_evidence_omitted_ids=(
                    section_evidence_omitted_ids if non_faithful else []
                ),
                source_evidence_omitted_paths=(
                    section_evidence_omitted_paths if non_faithful else []
                ),
                source_evidence_unavailable_ids=(
                    section_evidence_unavailable_ids if non_faithful else []
                ),
                source_evidence_unavailable_paths=(
                    section_evidence_unavailable_paths if non_faithful else []
                ),
                source_evidence_budget=source_evidence_budget if non_faithful else 0,
                source_evidence_chars=section_evidence_used_chars if non_faithful else 0,
            )
            section_audits_collected.append(section_audit)
            section_warnings_collected.extend(section_audit.get("warnings") or [])

            section_stage_id = await deps.begin_ai(
                "writing", template_key, version, prompt, item_key=str(section_id)
            )
            deps.set_stage_audit(
                section_stage_id,
                context_audit=stage_audit,
                section_audit=section_audit,
            )
            result = await deps.call_provider(
                section_stage_id,
                GenerateRequest(prompt=prompt, max_tokens=8000, temperature=0.7),
            )
            inp = int(result.input_tokens or 0)
            outp = int(result.output_tokens or 0)
            tokens_in += inp
            tokens_out += outp
            prompts_used.append(version)

            content = _normalize_ai_markdown((result.text or "").strip())
            if not content:
                error = ValidationError(f"章节 {section_id} 生成结果为空")
                await deps.end_ai(
                    section_stage_id,
                    status=STAGE_FAILED,
                    error=str(error),
                    error_code="empty_response",
                    input_tokens=inp,
                    output_tokens=outp,
                    raw_output=result.text or "",
                )
                raise error
            await deps.end_ai(
                section_stage_id,
                status=STAGE_SUCCESS,
                output={"section_id": section_id, "chars": len(content)},
                input_tokens=inp,
                output_tokens=outp,
                raw_output=result.text or "",
            )
            overlap = section_overlap_warning(content, previous_contents)
            if overlap:
                ctx.warnings.append(f"章节 {section_id}：{overlap}")
            if index > 1:
                author_name = (
                    str(ctx.writing_context.author_profile.get("author_name") or "")
                    if ctx.writing_context
                    else ""
                )
                intro_warning = repeated_self_intro_warning(content, author_name)
                if intro_warning:
                    ctx.warnings.append(f"章节 {section_id}：{intro_warning}")

            written[str(section_id)] = {
                "section_id": section_id,
                "title": section["title"],
                "content": content,
                "template_version": version,
                "research_question": research_question,
                "section_role": plan_section.get("section_role")
                or section.get("section_role")
                or "",
                "information_gain_target": plan_section.get("information_gain_target")
                or section.get("information_gain_target")
                or section.get("new_information")
                or "",
                "evidence_status": plan_section.get("evidence_status", "supported"),
                "fact_ids": included_fact_ids if ctx.mode != "faithful" else [],
                # 章节实际使用的源码证据 ID 与来源路径（逐章落库，可追溯实际进入 Prompt 的摘录）
                "evidence_ids": section_evidence_ids if ctx.mode != "faithful" else [],
                "source_paths": section_evidence_paths if ctx.mode != "faithful" else [],
                "input_tokens": inp,
                "output_tokens": outp,
            }
            current_section = None
            # 逐章落库已完成章节：进程在后续章节 AI 调用中被硬杀也能断点恢复，不重写已完成章节
            await deps.recorder.save_writing_partial(
                ctx.run_id,
                [written[str(s["section_id"])] for s in sections if str(s["section_id"]) in written],
            )
    except BaseException:
        # 章节写作中途失败/取消：保留已完成章节，恢复时只补写缺失章节，不重复调用模型
        for warning in section_warnings_collected:
            _add_warning_once(ctx, warning)
        if current_section is not None:
            failed_title = str(current_section.get("title") or current_section.get("section_id") or "")
            _add_warning_once(
                ctx,
                f"章节「{failed_title}」写作调用失败或未完成（未标记为证据完整）",
            )
        partial_sections = [written[s["section_id"]] for s in sections if s["section_id"] in written]
        if partial_sections:
            ctx.outputs["_writing_partial"] = {"sections": partial_sections}
        raise

    for warning in section_warnings_collected:
        _add_warning_once(ctx, warning)
    ctx.outputs.pop("_writing_partial", None)
    return {
        "sections": [written[s["section_id"]] for s in sections if s["section_id"] in written],
        "template_key": template_key,
        "prompts_used": prompts_used,
        "section_research_plan": section_research_plan,
        "narrative_type": narrative_plan["narrative_type"],
        "narrative_label": narrative_plan["label"],
        "narrative_plan": narrative_plan,
        "tokens": {"input": tokens_in, "output": tokens_out},
        "regenerated_only": regen_section or None,
        "section_audits": section_audits_collected,
    }


def _faithful_chunk_for(section: dict, material_text: str) -> str:
    """faithful 模式：把原文按大纲章节数等分成块（保持段落完整），对号入座。"""
    text = (material_text or "").strip()
    try:
        index = int(section["section_id"].rsplit("-", 1)[-1])
    except (ValueError, AttributeError):
        index = 1
    # 大纲 section 数与分块数一致（faithful 大纲基于原文块生成）
    chunks = _split_chunks(text, max_chars=6000)
    if index <= len(chunks):
        return chunks[index - 1]
    return chunks[-1] if chunks else text


def _split_chunks(text: str, max_chars: int) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if not current:
            current = paragraph
        elif len(current) + len(paragraph) + 2 <= max_chars:
            current = f"{current}\n\n{paragraph}"
        else:
            chunks.append(current)
            current = paragraph
        while len(current) > max_chars:  # 单段超长兜底切分
            chunks.append(current[:max_chars])
            current = current[max_chars:]
    if current:
        chunks.append(current)
    return chunks or [text.strip()]


# ---------------------------------------------------------------------------
# 8. article_assembly：组装文章（确定性）
# ---------------------------------------------------------------------------

async def stage_article_assembly(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("article_assembly", "组装全文")
    writing = ctx.output("writing")
    written_sections = [dict(section) for section in writing["sections"] if isinstance(section, dict)]
    # 配图只用来源原图（优先已下载 Asset）；模型自行写入的未知图片地址一律移除
    source_images = list(ctx.material.get("source_images") or [])
    allowed = allowed_image_urls(source_images)
    for section in written_sections:
        section["content"] = filter_unknown_images(str(section.get("content") or "").strip(), allowed)

    # 语义配图：断点续跑可能跳过 source_analysis，此时按已加载素材重建元数据
    metadata = list(ctx.material.get("image_metadata") or [])
    if not metadata and source_images:
        metadata = [
            item.to_dict()
            for item in build_image_metadata(
                source_images,
                _collect_source_sections(ctx),
                source_id=str((ctx.material.get("source_row") or {}).get("id") or ""),
                source_title=str(ctx.material.get("title") or ""),
                strategy=str((ctx.material.get("material_filter_preferences") or {}).get("strategy") or "auto"),
                article_type=ctx.article_type,
                instruction=ctx.instruction,
                preferences=ctx.material.get("image_preferences") or {},
            )
        ]
    placements, match_skipped = match_images_to_sections(written_sections, metadata)
    sections, used_images, inject_skipped = inject_semantic_images(
        written_sections,
        placements,
        metadata,
        repo_title=str(ctx.material.get("title") or ""),
    )
    skipped_images = match_skipped + inject_skipped
    parts = [str(section.get("content") or "").strip() for section in sections if str(section.get("content") or "").strip()]
    writing_content = "\n\n".join(parts)
    assembled = writing_content
    # 组装后由程序确定性应用固定开头/结尾/签名（不依赖 AI 遵守 Prompt；faithful 跳过）
    brand_report = _apply_author_brand(ctx, assembled)
    assembled = _normalize_ai_markdown(brand_report["content"])
    word_count = len(assembled.replace(" ", "").replace("\n", ""))
    return {
        "content": assembled,
        "word_count": word_count,
        "sections_count": len(writing["sections"]),
        "images": used_images,
        "images_skipped": skipped_images,
        "brand": _brand_report_summary(brand_report),
        "quality_trace": _quality_trace_for_ctx(
            ctx, "article_assembly", writing_content, assembled
        ),
    }


# ---------------------------------------------------------------------------
# 8b. style_polish：作者风格落地润色（article_assembly 之后、标题/审查之前）
# ---------------------------------------------------------------------------

def _style_polish_metrics(
    before: str,
    after: str,
    *,
    ctx: GenerationContext,
    fact_validation: dict[str, Any],
    structure_plan: dict[str, Any],
) -> dict[str, Any]:
    """统计润色前后字数、章节、事实、重复内容与风格合规变化。"""
    def _count_chars(text: str) -> int:
        return len(text or "")

    def _count_words(text: str) -> int:
        return len(re.sub(r"\s+", "", text or ""))

    before_sections = parse_article_sections(before)["sections"]
    after_sections = parse_article_sections(after)["sections"]
    before_dup = duplicate_text_metrics(before)
    after_dup = duplicate_text_metrics(after)
    before_ed: dict[str, Any] = {}
    after_ed: dict[str, Any] = {}
    try:
        before_ed = build_editorial_quality_review(
            before, article_type=ctx.article_type or "", platform=ctx.platform
        )
        after_ed = build_editorial_quality_review(
            after, article_type=ctx.article_type or "", platform=ctx.platform
        )
        before_dup["chapter_repetition_degree"] = before_ed.get("chapter_repetition_degree", 0)
        after_dup["chapter_repetition_degree"] = after_ed.get("chapter_repetition_degree", 0)
    except Exception:  # noqa: BLE001 统计补充项不应让润色阶段失败
        pass
    effective_style = _effective_style_for_ctx(ctx)
    before_style = style_compliance_checks(
        before, effective_style, article_type=ctx.article_type or ""
    )
    after_style = style_compliance_checks(
        after, effective_style, article_type=ctx.article_type or ""
    )
    snapshot = fact_validation.get("snapshot") or {}
    before_fact_counts = snapshot.get("before_counts") or {}
    after_fact_counts = snapshot.get("after_counts") or {}
    return {
        "before": {
            "chars": _count_chars(before),
            "words": _count_words(before),
            "sections": len(before_sections),
            "paragraphs": before_dup.get("paragraph_count", 0),
            "duplicate_sentences": before_dup.get("duplicate_sentences", 0),
            "duplicate_sentence_ratio": before_dup.get("duplicate_sentence_ratio", 0.0),
            "duplicate_paragraphs": before_dup.get("duplicate_paragraphs", 0),
            "chapter_repetition_degree": before_dup.get("chapter_repetition_degree", 0),
        },
        "after": {
            "chars": _count_chars(after),
            "words": _count_words(after),
            "sections": len(after_sections),
            "paragraphs": after_dup.get("paragraph_count", 0),
            "duplicate_sentences": after_dup.get("duplicate_sentences", 0),
            "duplicate_sentence_ratio": after_dup.get("duplicate_sentence_ratio", 0.0),
            "duplicate_paragraphs": after_dup.get("duplicate_paragraphs", 0),
            "chapter_repetition_degree": after_dup.get("chapter_repetition_degree", 0),
        },
        "delta": {
            "chars": _count_chars(after) - _count_chars(before),
            "words": _count_words(after) - _count_words(before),
            "sections": len(after_sections) - len(before_sections),
            "duplicate_sentences": (
                after_dup.get("duplicate_sentences", 0)
                - before_dup.get("duplicate_sentences", 0)
            ),
            "duplicate_paragraphs": (
                after_dup.get("duplicate_paragraphs", 0)
                - before_dup.get("duplicate_paragraphs", 0)
            ),
            "chapter_repetition_degree": round(
                float(after_dup.get("chapter_repetition_degree", 0))
                - float(before_dup.get("chapter_repetition_degree", 0)),
                2,
            ),
        },
        "sections": {
            "before": [item["heading"] for item in before_sections],
            "after": [item["heading"] for item in after_sections],
            "changed": [item["heading"] for item in before_sections]
            != [item["heading"] for item in after_sections],
            "structure_changes": structure_plan.get("changes") or {},
        },
        "facts": {
            "revalidated": bool(fact_validation.get("revalidated")),
            "passed": bool(fact_validation.get("passed")),
            "before_counts": before_fact_counts,
            "after_counts": after_fact_counts,
            "missing": snapshot.get("missing") or {},
            "added": snapshot.get("added") or {},
            "changed": bool(snapshot.get("missing") or snapshot.get("added")),
            "verified_facts_total": (fact_validation.get("verified_facts") or {}).get("total", 0),
            "lost_verified_facts": (fact_validation.get("verified_facts") or {}).get("lost", []),
        },
        "duplicates": {
            "before": before_dup,
            "after": after_dup,
            "changed": before_dup != after_dup,
            "delta": {
                "duplicate_sentences": (
                    after_dup.get("duplicate_sentences", 0)
                    - before_dup.get("duplicate_sentences", 0)
                ),
                "duplicate_paragraphs": (
                    after_dup.get("duplicate_paragraphs", 0)
                    - before_dup.get("duplicate_paragraphs", 0)
                ),
                "chapter_repetition_degree": round(
                    float(after_dup.get("chapter_repetition_degree", 0))
                    - float(before_dup.get("chapter_repetition_degree", 0)),
                    2,
                ),
            },
        },
        "project_editorial": {
            "before": {
                "score": (before_ed.get("project_editorial") or {}).get("score"),
                "ok": (before_ed.get("project_editorial") or {}).get("ok"),
                "issues": (before_ed.get("project_editorial") or {}).get("metrics", {}).get("issues", 0),
            },
            "after": {
                "score": (after_ed.get("project_editorial") or {}).get("score"),
                "ok": (after_ed.get("project_editorial") or {}).get("ok"),
                "issues": (after_ed.get("project_editorial") or {}).get("metrics", {}).get("issues", 0),
            },
        },
        "deep_analysis_editorial": {
            "before": {
                "score": (before_ed.get("deep_analysis_editorial") or {}).get("score"),
                "ok": (before_ed.get("deep_analysis_editorial") or {}).get("ok"),
                "issues": (before_ed.get("deep_analysis_editorial") or {}).get("metrics", {}).get("issues", 0),
            },
            "after": {
                "score": (after_ed.get("deep_analysis_editorial") or {}).get("score"),
                "ok": (after_ed.get("deep_analysis_editorial") or {}).get("ok"),
                "issues": (after_ed.get("deep_analysis_editorial") or {}).get("metrics", {}).get("issues", 0),
            },
        },
        "style_compliance": {
            "ok": bool(after_style.get("ok")),
            "before_ok": bool(before_style.get("ok")),
            "before_issues": before_style.get("issues") or [],
            "after_issues": after_style.get("issues") or [],
            "before": before_style.get("metrics") or {},
            "after": after_style.get("metrics") or {},
            "improved": len(after_style.get("issues") or [])
            <= len(before_style.get("issues") or []),
        },
    }


def _style_structure_plan_output(plan_report: dict[str, Any]) -> dict[str, Any]:
    plan = plan_report.get("plan") if isinstance(plan_report.get("plan"), dict) else {}
    return {
        "applied": bool(plan_report.get("applied")),
        "changed": bool(plan_report.get("changed")),
        "summary": str(plan.get("summary") or "") if plan else "",
        "changes": plan_report.get("changes") or {},
        "warnings": plan_report.get("warnings") or [],
        "template_version": plan_report.get("template_version") or "",
    }


async def stage_style_polish(ctx: GenerationContext, deps: StageDeps) -> dict:
    """按文章类型与作者表达基线润色：项目推荐允许重组章节，深度分析保留论证结构。

    - faithful / 用户关闭 / 无有效风格时跳过；
    - 剥离品牌块 → 项目推荐先做一次整体结构规划并确定性执行 → 按需分块润色 →
      事实保护守卫 → 整篇 FactSnapshot 复核 → Emoji 确定性归一 → 装回品牌；
    - 单块失败或守卫拦截时回退该块原文；整篇事实复核失败时回退润色前原文，不让未校验内容落稿。
    - `metrics` 输出润色前后字数、章节、事实、重复内容与风格合规变化。
    """
    await deps.progress("style_polish", "按作者风格润色表达")
    assembled = ctx.output("article_assembly")
    original = _normalize_ai_markdown(str(assembled.get("content") or ""))
    if ctx.mode == "faithful":
        return {"content": original, "skipped": True, "reason": "faithful"}
    if ctx.extra.get("auto_style_polish") is False:
        return {"content": original, "skipped": True, "reason": "disabled_by_user"}
    guidance = _style_guidance_for_ctx(ctx)
    if not guidance:
        return {"content": original, "skipped": True, "reason": "no_style"}

    profile = style_polish_profile_for(ctx.article_type or "", platform=ctx.platform)
    canonical_type = profile.get("article_type") or ""
    restructure_allowed = bool(profile.get("restructure_allowed"))
    style_polish_guidance = render_style_polish_guidance(
        ctx.article_type or "", platform=ctx.platform
    )
    platform_style_guidance = render_platform_style_guidance(
        ctx.platform, article_type=ctx.article_type or ""
    )
    project_editorial_guidance = render_project_editorial_guidance(ctx.article_type or "")

    brand_config = _brand_config_for_ctx(ctx)
    brand_title = _brand_article_title(ctx)
    brand_category = _brand_article_category(ctx)
    # 与 deai 相同：先剥离程序注入的固定开头/结尾/签名，润色后原样装回
    detached = detach_brand_segments(
        original,
        brand_config,
        article_title=brand_title,
        article_category=brand_category,
    )
    for warning in detached["warnings"]:
        _add_warning_once(ctx, f"作者品牌：{warning}")
    body = _normalize_ai_markdown(detached["content"])
    if not body.strip():
        return {"content": original, "skipped": True, "reason": "brand_only"}

    budget = ctx.budget("article_for_style_polish")
    all_facts = ((ctx.outputs.get("fact_extraction") or {}).get("facts") or [])
    writing_context = _writing_identity(ctx, include_brand=False) or None
    style_habits_guidance = _style_habits_for_ctx(ctx)
    style_guard = _style_guard_for_ctx(ctx, body)
    style_guard_guidance = render_style_guard_guidance(style_guard)
    tokens_in = tokens_out = 0
    version = ""
    plan_report: dict[str, Any] = {
        "applied": False,
        "changed": False,
        "plan": {},
        "changes": {},
        "warnings": [],
        "sections_before": [],
        "sections_after": [],
    }
    planned_body = body
    parsed_before = parse_article_sections(body)
    if restructure_allowed and parsed_before["sections"]:
        await deps.progress("style_polish", "先做一次整体结构规划")
        section_outline = render_section_outline(body)
        fulltext_plan = build_fulltext_edit_plan(
            body,
            outline_sections=(ctx.output("outline").get("sections") or []),
            facts=all_facts,
            brief=_brief_from_ctx(ctx),
            article_type=ctx.article_type,
        )
        plan_article = (
            body
            if len(body) <= budget
            else "（正文较长，以下为完整章节标题与摘要；请据此规划章节，不要输出全文）\n" + section_outline
        )
        plan_prompt, plan_version = await deps.prompts.render(
            "style_structure_plan",
            {
                "article": plan_article,
                "section_outline": section_outline,
                "article_type": ctx.article_type or "",
                "article_type_label": (
                    article_type_label(ctx.article_type) if ctx.article_type else ""
                ),
                "style_polish_profile": profile,
                "style_polish_guidance": style_polish_guidance,
                "platform_style_guidance": platform_style_guidance,
                "project_editorial_guidance": project_editorial_guidance,
                "fulltext_edit_plan": render_fulltext_edit_plan(fulltext_plan),
                "author_style_guidance": guidance,
                "writing_context": writing_context,
                "style_habits_guidance": style_habits_guidance,
                "style_guard_guidance": style_guard_guidance,
                "author_style_context": _author_style_context_for_ctx(ctx),
            },
            style_rules=ctx.style_rules,
        )
        plan_run_version = plan_version
        try:
            plan_data, plan_in, plan_out = await _generate_json(
                deps,
                "style_polish",
                plan_prompt,
                "style_structure_plan",
                plan_run_version,
                max_tokens=3072,
                temperature=0.2,
                ctx=ctx,
                input_budget=PROMPT_OVERHEAD_CHARS + max(2500, min(budget, 24000)),
                item_key="structure-plan",
            )
            tokens_in += plan_in
            tokens_out += plan_out
            plan_report = apply_style_structure_plan(body, plan_data, facts=all_facts)
            plan_report["template_version"] = plan_run_version
            plan_report["tokens"] = {"input": plan_in, "output": plan_out}
            planned_body = plan_report["content"]
            for warning in plan_report.get("warnings") or []:
                _add_warning_once(ctx, f"风格润色结构规划：{warning}")
        except Exception as exc:  # noqa: BLE001 规划失败降级为保持原结构，不阻断润色
            message = str(exc) or exc.__class__.__name__
            plan_report = {
                **plan_report,
                "applied": False,
                "changed": False,
                "content": body,
                "warnings": [f"结构规划失败：{message[:160]}"],
                "error": message[:240],
            }
            _add_warning_once(
                ctx,
                "风格润色结构规划失败，保留原章节结构继续分块润色：" + message[:160],
            )

    chunks = _split_deai_chunks(planned_body)
    total_chunks = len(chunks)
    await deps.progress(
        "style_polish",
        "按作者表达基线润色" if total_chunks == 1 else f"分 {total_chunks} 段按作者表达基线润色",
    )
    plan_summary = render_structure_plan_summary(plan_report)
    min_ratio = 0.15 if restructure_allowed else 0.5
    outputs: list[str] = []
    failed_chunks = 0
    guarded_chunks = 0
    repaired_chunks = 0
    guard_details: list[dict] = []
    semantic_regressions: list[dict[str, Any]] = []
    semantic_repairs: list[dict[str, Any]] = []
    for index, chunk in enumerate(chunks, start=1):
        prompt, version = await deps.prompts.render(
            "style_polish",
            {
                "article": chunk,
                "chunk_index": index,
                "chunk_total": total_chunks,
                "article_type": ctx.article_type or "",
                "article_type_label": (
                    article_type_label(ctx.article_type) if ctx.article_type else ""
                ),
                "author_style_guidance": guidance,
                "writing_context": writing_context,
                "style_polish_profile": profile,
                "style_polish_guidance": style_polish_guidance,
                "platform_style_guidance": platform_style_guidance,
                "project_editorial_guidance": project_editorial_guidance,
                "structure_plan_summary": plan_summary,
                "style_habits_guidance": style_habits_guidance,
                "style_guard_guidance": style_guard_guidance,
                "author_style_context": _author_style_context_for_ctx(ctx),
            },
            style_rules=ctx.style_rules,
        )
        item_key = f"chunk-{index}" if total_chunks > 1 else ""
        entries = deps.consume_context_entries(ctx, "style_polish")
        _warn_start, new_warnings = deps.consume_warning_slice(ctx, "style_polish")
        audit = build_stage_audit(
            ctx,
            "style_polish",
            model=deps.model,
            input_budget=PROMPT_OVERHEAD_CHARS + DEAI_CHUNK_CHARS,
            prompt=prompt,
            context_entries=entries,
            extra_warnings=new_warnings,
            item_key=item_key,
        )
        stage_run_id = await deps.begin_ai(
            "style_polish", "style_polish", version, prompt, item_key=item_key
        )
        deps.set_stage_audit(stage_run_id, context_audit=audit)
        result, error = await _call_deai_provider(
            deps,
            stage_run_id,
            GenerateRequest(
                prompt=prompt,
                max_tokens=4000,
                temperature=0.4,
                disable_thinking=True,
            ),
        )
        if result is None:
            failed_chunks += 1
            outputs.append(chunk)
            ctx.warnings.append(
                f"风格润色第 {index}/{total_chunks} 段降级为保留原文（{error}）"
            )
            continue
        inp = int(result.input_tokens or 0)
        outp = int(result.output_tokens or 0)
        tokens_in += inp
        tokens_out += outp
        revised = _normalize_ai_markdown((result.text or "").strip())
        min_chars = max(1, int(len(chunk) * min_ratio))
        if not revised or len(revised) < min_chars:
            failed_chunks += 1
            outputs.append(chunk)
            await deps.end_ai(
                stage_run_id,
                status=STAGE_SUCCESS,
                output={"kept_original": True, "empty_response": not bool(revised)},
                input_tokens=inp,
                output_tokens=outp,
                raw_output=result.text or "",
            )
            ctx.warnings.append(
                f"风格润色第 {index}/{total_chunks} 段输出异常（空内容或明显过短），保留原文"
            )
            continue
        chunk_guard = check_style_polish_preservation(
            chunk,
            revised,
            facts=all_facts,
            article_type=ctx.article_type or "",
            structure_policy="restructure" if restructure_allowed else "preserve",
            check_fact_snapshot=not restructure_allowed,
        )
        semantic = chunk_guard.get("semantic") or detect_semantic_regressions(
            chunk, revised, all_facts, stage="style_polish"
        )
        semantic_regressions.extend(semantic.get("regressions") or [])
        if chunk_guard["blocked"] or semantic.get("blocked"):
            # 优先做句子/段落级回退：保留同段其他无问题改写，不因一个 Claim 丢弃整块/整篇。
            repaired_content = ""
            repair_records: list[dict[str, Any]] = []
            if semantic.get("regressions"):
                repair = repair_semantic_regressions(
                    chunk, revised, semantic["regressions"], stage="style_polish"
                )
                candidate = _normalize_ai_markdown(repair["content"])
                if repair["changed"] and candidate:
                    recheck_guard = check_style_polish_preservation(
                        chunk,
                        candidate,
                        facts=all_facts,
                        article_type=ctx.article_type or "",
                        structure_policy="restructure" if restructure_allowed else "preserve",
                        check_fact_snapshot=not restructure_allowed,
                    )
                    recheck_semantic = detect_semantic_regressions(
                        chunk, candidate, all_facts, stage="style_polish"
                    )
                    if not recheck_guard["blocked"] and not recheck_semantic["blocked"]:
                        repaired_content = candidate
                        repair_records = repair["repairs"]
            if repaired_content:
                repaired_chunks += 1
                semantic_repairs.extend(repair_records)
                outputs.append(repaired_content)
                guard_details.append({
                    "chunk_index": index,
                    "paragraph_rollback": True,
                    "repairs": repair_records,
                    "semantic": semantic,
                })
                await deps.end_ai(
                    stage_run_id,
                    status=STAGE_SUCCESS,
                    output={
                        "chunk_index": index,
                        "chars": len(repaired_content),
                        "paragraph_rollback": True,
                        "repairs_count": len(repair_records),
                    },
                    input_tokens=inp,
                    output_tokens=outp,
                    raw_output=result.text or "",
                )
                ctx.warnings.append(
                    f"风格润色第 {index}/{total_chunks} 段发现语义回归，已优先回退 "
                    f"{len(repair_records)} 个问题句/段落，保留其余改写"
                )
                continue
            guarded_chunks += 1
            outputs.append(chunk)
            guard_details.append({"chunk_index": index, **chunk_guard, "semantic": semantic})
            await deps.end_ai(
                stage_run_id,
                status=STAGE_SUCCESS,
                output={"kept_original": True, "claim_guard": True, **chunk_guard},
                input_tokens=inp,
                output_tokens=outp,
                raw_output=result.text or "",
            )
            failure_text = "；".join(
                list(chunk_guard.get("failures", [])[:2])
                + [
                    str(item.get("reason") or item.get("rule") or "")
                    for item in (semantic.get("regressions") or [])[:2]
                    if item.get("reason")
                ]
            )
            if semantic.get("blocked"):
                ctx.warnings.append(
                    f"风格润色第 {index}/{total_chunks} 段触发事实语义保护"
                    f"（{failure_text}），已保留原文"
                )
            elif restructure_allowed:
                ctx.warnings.append(
                    f"风格润色第 {index}/{total_chunks} 段未通过事实/来源限定保护"
                    f"（{failure_text}），已保留原文"
                )
            elif chunk_guard.get("risky", {}).get("blocked"):
                ctx.warnings.append(
                    f"风格润色第 {index}/{total_chunks} 段引入未经核实的新数字/因果结论，已保留原文"
                )
            elif chunk_guard.get("provenance", {}).get("blocked") or (
                chunk_guard.get("experience", {}).get("introduced")
            ):
                ctx.warnings.append(
                    f"风格润色第 {index}/{total_chunks} 段删除事实限定或新增个人体验"
                    f"（{failure_text}），已保留原文"
                )
            else:
                ctx.warnings.append(
                    f"风格润色第 {index}/{total_chunks} 段删除了技术细节、数据或关键论证"
                    f"（{failure_text}），已保留原文"
                )
            continue
        outputs.append(revised)
        await deps.end_ai(
            stage_run_id,
            status=STAGE_SUCCESS,
            output={"chunk_index": index, "chars": len(revised)},
            input_tokens=inp,
            output_tokens=outp,
            raw_output=result.text or "",
        )

    all_failed = failed_chunks == total_chunks
    if all_failed:
        return {
            "content": original,
            "skipped": True,
            "reason": "degraded_all_chunks",
            "template_version": version,
            "chunks": total_chunks,
            "failed_chunks": failed_chunks,
            "guarded_chunks": guarded_chunks,
            "repaired_chunks": repaired_chunks,
            "guard_details": guard_details,
            "semantic_guard": _semantic_stage_output(
                "style_polish", semantic_regressions, semantic_repairs
            ),
            "semantic_repairs": semantic_repairs,
            "structure_plan": _style_structure_plan_output(plan_report),
            "style_polish_profile": {
                "article_type": canonical_type,
                "platform": profile.get("platform") or "",
                "structure_policy": profile.get("structure_policy") or "preserve",
                "restructure_allowed": restructure_allowed,
            },
            "tokens": {"input": tokens_in, "output": tokens_out},
        }
    base_content = _normalize_ai_markdown("\n\n".join(outputs))
    fact_validation = validate_polished_facts(
        body,
        base_content,
        all_facts,
        article_type=ctx.article_type or "",
        structure_policy="restructure" if restructure_allowed else "preserve",
    )
    if fact_validation["blocked"]:
        # 整篇复核若仅因可定位的语义回归失败，先尝试回退问题句/段落，保留其它有效润色。
        whole_semantic = detect_semantic_regressions(
            body, base_content, all_facts, stage="style_polish"
        )
        if whole_semantic.get("regressions"):
            semantic_regressions.extend(whole_semantic["regressions"])
            whole_repair = repair_semantic_regressions(
                body, base_content, whole_semantic["regressions"], stage="style_polish"
            )
            candidate = _normalize_ai_markdown(whole_repair["content"])
            if whole_repair["changed"] and candidate:
                candidate_validation = validate_polished_facts(
                    body,
                    candidate,
                    all_facts,
                    article_type=ctx.article_type or "",
                    structure_policy="restructure" if restructure_allowed else "preserve",
                )
                candidate_semantic = detect_semantic_regressions(
                    body, candidate, all_facts, stage="style_polish"
                )
                if not candidate_validation["blocked"] and not candidate_semantic["blocked"]:
                    semantic_repairs.extend(whole_repair["repairs"])
                    repaired_chunks += 1
                    base_content = candidate
                    fact_validation = candidate_validation
                    guard_details.append({
                        "chunk_index": 0,
                        "paragraph_rollback": True,
                        "repairs": whole_repair["repairs"],
                        "semantic": whole_semantic,
                    })
                    ctx.warnings.append(
                        f"风格润色整篇事实复核发现语义回归，已优先回退 "
                        f"{len(whole_repair['repairs'])} 个问题句/段落并保留其它润色"
                    )
        if fact_validation["blocked"]:
            guard_details.append({"chunk_index": 0, "residual": True, **fact_validation.get("guard", {})})
            failure_text = "；".join(fact_validation.get("failures", [])[:3])
            ctx.warnings.append(
                "风格润色整篇事实复核发现事实、来源限定或关键论证丢失，已保留润色前原文："
                + failure_text
            )
            return {
                "content": original,
                "skipped": True,
                "reason": "preservation_guard",
                "template_version": version,
                "chunks": total_chunks,
                "failed_chunks": failed_chunks,
                "guarded_chunks": guarded_chunks,
                "repaired_chunks": repaired_chunks,
                "guard_details": guard_details,
                "semantic_guard": _semantic_stage_output(
                    "style_polish", semantic_regressions, semantic_repairs
                ),
                "semantic_repairs": semantic_repairs,
                "fact_validation": fact_validation,
                "structure_plan": _style_structure_plan_output(plan_report),
                "style_polish_profile": {
                    "article_type": canonical_type,
                    "platform": profile.get("platform") or "",
                    "structure_policy": profile.get("structure_policy") or "preserve",
                    "restructure_allowed": restructure_allowed,
                },
                "tokens": {"input": tokens_in, "output": tokens_out},
            }
    effective_result = _effective_style_for_ctx(ctx)
    effective_values = effective_result.get("effective_style") or {}
    emoji_level = str(effective_values.get("emoji_level") or "")
    emoji_max = effective_result.get("emoji_max")
    if emoji_max is None and isinstance(effective_result.get("layered_style"), dict):
        emoji_max = effective_result["layered_style"].get("emoji_max")
    before_emoji = count_emoji(base_content)
    normalized_body = (
        normalize_emoji(base_content, emoji_level, emoji_max=emoji_max)
        if emoji_level else base_content
    )
    emoji_adjusted = max(0, before_emoji - count_emoji(normalized_body))
    style_id_cleanup = strip_internal_fact_ids(normalized_body)
    if style_id_cleanup["changed"]:
        normalized_body = _normalize_ai_markdown(style_id_cleanup["content"])
        _add_warning_once(
            ctx,
            "风格润色：确定性清理正文中的内部事实 ID："
            + "、".join(style_id_cleanup["removed"][:6]),
        )
    metrics = _style_polish_metrics(
        body,
        normalized_body,
        ctx=ctx,
        fact_validation=fact_validation,
        structure_plan=plan_report,
    )
    brand_report = _apply_author_brand(ctx, normalized_body)
    final_content = brand_report["content"]
    return {
        "content": final_content,
        "skipped": False,
        "quality_trace": _quality_trace_for_ctx(
            ctx,
            "style_polish",
            original,
            final_content,
            prompt_meta=deps.prompt_trace_meta("style_polish"),
        ),
        "template_version": version,
        "chunks": total_chunks,
        "failed_chunks": failed_chunks,
        "guarded_chunks": guarded_chunks,
        "repaired_chunks": repaired_chunks,
        "guard_details": guard_details,
        "semantic_guard": _semantic_stage_output(
            "style_polish", semantic_regressions, semantic_repairs
        ),
        "semantic_repairs": semantic_repairs,
        "emoji_level": emoji_level,
        "emoji_adjusted": emoji_adjusted,
        "style_fields": sorted(effective_values.keys()),
        "brand": _brand_report_summary(brand_report),
        "article_type": canonical_type,
        "structure_policy": profile.get("structure_policy") or "preserve",
        "restructure_allowed": restructure_allowed,
        "structure_plan": _style_structure_plan_output(plan_report),
        "fact_validation": fact_validation,
        "metrics": metrics,
        "style_guard": style_guard,
        "style_polish_profile": {
            "article_type": canonical_type,
            "platform": profile.get("platform") or "",
            "structure_policy": profile.get("structure_policy") or "preserve",
            "restructure_allowed": restructure_allowed,
        },
        "tokens": {"input": tokens_in, "output": tokens_out},
    }


# ---------------------------------------------------------------------------
# 9. title_generation：标题候选（第六节：5-8 个 + 类型 + 解释 + 评分）
# ---------------------------------------------------------------------------

async def stage_title_generation(ctx: GenerationContext, deps: StageDeps) -> dict:
    if ctx.extra.get("auto_title") is False:
        await deps.progress("title_generation", "按创作配置跳过自动生成标题")
        base_title = (ctx.material.get("title") or "未命名文章").strip()
        angle_name = str(ctx.outputs.get("angle_selection", {}).get("angle") or "")
        fallback_titles = [
            {
                "title": base_title[:60],
                "type": "tech_value",
                "formula": "素材原题",
                "explanation": "已关闭自动生成标题，默认保留素材标题（可随时手动重新生成）",
                "score": 7.5,
            }
        ]
        if angle_name and angle_name != base_title:
            fallback_titles.append(
                {
                    "title": f"{base_title[:36]}：{angle_name[:24]}",
                    "type": "experience",
                    "formula": "角度直述型",
                    "explanation": "基于当前创作角度生成备选",
                    "score": 7.2,
                }
            )
        return {"titles": fallback_titles, "skipped": True}

    await deps.progress("title_generation", "生成标题候选")
    understanding = ctx.output("understand")
    angle = ctx.output("angle_selection")
    prompt, version = await deps.prompts.render(
        "titles",
        {
            "title_count": 6,
            "summary": understanding.get("summary", ""),
            "angle": angle.get("angle", ""),
            "key_data": understanding.get("key_data", []),
            "user_requirements": ctx.instruction or "无特殊要求",
            "writing_context": _writing_identity(ctx, include_brand=False) or None,
            "project_editorial_guidance": render_project_editorial_guidance(
                ctx.article_type or ""
            ),
            **_type_style_vars(ctx),
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps,
        "title_generation",
        prompt,
        "titles",
        version,
        ctx=ctx,
        input_budget=stage_input_budget(ctx),
    )
    titles = []
    for item in (data.get("titles") or [])[:8]:
        if not isinstance(item, dict) or not str(item.get("title") or "").strip():
            continue
        titles.append({
            "title": str(item["title"]).strip(),
            "type": str(item.get("type") or "tech_value"),
            "formula": str(item.get("formula") or ""),
            "explanation": str(item.get("explanation") or ""),
            "score": float(item.get("score") or 6.0),
        })
    if len(titles) < 5:
        raise ValidationError(f"标题候选不足 5 个（收到 {len(titles)}）")
    return {
        "titles": titles,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }


# ---------------------------------------------------------------------------
# 10. quality_review：质量检查（非阻断，产出 issues/suggestions）
# ---------------------------------------------------------------------------

async def stage_quality_review(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("quality_review", "质量检查中")
    facts = ctx.output("fact_extraction")
    budget = ctx.budget("article_for_review")
    review_facts, _ = _select_compact_facts(
        ctx, "quality_review", facts.get("facts", []), ctx.budget("facts_for_review"), "事实清单"
    )
    outline_sections = ctx.output("outline").get("sections") or []
    article_text = _assembled_content(ctx)
    narrative_plan = _narrative_plan_for_ctx(ctx, sections=outline_sections)
    # 生成完成后先做整体阅读：不是逐章打补丁，而是检查章节推进、叙述类型与作者观点边界
    whole_article_pre = build_whole_article_review(
        article_text,
        narrative_plan=narrative_plan,
        sections=outline_sections,
        brief=_brief_from_ctx(ctx),
        article_type=ctx.article_type,
    )
    prompt, version = await deps.prompts.render(
        "quality_review",
        {
            "article": _ctx_truncate(
                ctx, "quality_review", article_text, budget, "文章"
            ),
            "brief": _brief_from_ctx(ctx),
            "facts": review_facts,
            "target_words": ctx.target_words,
            "narrative_plan": narrative_plan,
            "narrative_type": narrative_plan["narrative_type"],
            "narrative_label": narrative_plan["label"],
            "narrative_guidance": render_narrative_guidance(narrative_plan),
            "whole_article_review": whole_article_pre,
            "whole_article_prompt": {
                key: whole_article_pre.get(key)
                for key in ("summary", "must_edit", "edits", "warnings", "metrics", "narrative_fit")
            },
            "author_voice": whole_article_pre.get("author_voice") or {},
            "project_editorial_guidance": render_project_editorial_guidance(
                ctx.article_type or ""
            ),
            **_type_style_vars(ctx),
        },
    )
    try:
        data, input_tokens, output_tokens = await _generate_json(
            deps,
            "quality_review",
            prompt,
            "quality_review",
            version,
            ctx=ctx,
            input_budget=stage_input_budget(
                ctx, "article_for_review", "facts_for_review"
            ),
            audit_meta={"fact_count": len(review_facts)},
        )
    except Exception as exc:  # noqa: BLE001 质量检查失败不阻断主流程
        ctx.warnings.append(f"质量检查阶段失败（保留原文）：{exc}")
        await deps.progress("quality_review", "质量检查失败，保留原文")
        return {
            "score": None, "issues": [], "suggestions": [], "failed": True,
            "claims": [], "claim_report": {}, "claim_coverage": {}, "repetition_report": {},
            "narrative_type": narrative_plan["narrative_type"],
            "narrative_label": narrative_plan["label"],
            "narrative_plan": narrative_plan,
            "whole_article_report": whole_article_pre,
            "author_voice": whole_article_pre.get("author_voice") or {},
            "issue_records": [],
            "issues_total": 0,
            "quality_trace": _quality_trace_for_ctx(
                ctx,
                "quality_review",
                article_text,
                article_text,
            ),
            "article_type_review": {
                "article_type": ctx.article_type or "",
                "profile": quality_review_profile_for(ctx.article_type) if ctx.article_type else {},
                "claim_policy": quality_claim_policy_for(ctx.article_type) if ctx.article_type else {},
            },
        }

    # Claim 检查：模型只给候选结论，类型/证据状态/冲突一律确定性重判。
    repetition_report = detect_article_repetition(
        article_text,
        sections=(ctx.output("outline").get("sections") or []),
        brief=_brief_from_ctx(ctx),
    )
    for warning in repetition_report["issues"][:5]:
        _add_warning_once(ctx, f"重复检测：{warning}")
    raw_claims = validate_claims(data.get("claims"))
    claim_policy = quality_claim_policy_for(ctx.article_type) if ctx.article_type else {}
    claim_limit = int(claim_policy.get("max_claims") or 0)
    if claim_limit:
        raw_claims = raw_claims[:claim_limit]
    claim_report = build_claim_report(
        article_text, raw_claims, facts.get("facts", []), _ctx_sources(ctx)
    )
    increment_report = build_section_increment_report(
        article_text,
        sections=(ctx.output("outline").get("sections") or []),
        brief=_brief_from_ctx(ctx),
        facts=facts.get("facts", []),
        claims=claim_report["claims"],
    )
    issue_records: list[dict[str, Any]] = []

    def add_issue(
        message: str,
        *,
        source: str,
        issue_type: str = "",
        claim_id: str = "",
        excerpt: str = "",
        action: str = "",
        suggestion: str = "",
        **extra: Any,
    ) -> None:
        text = str(message or "").strip()
        if not text:
            return
        record = {
            "issue_id": f"qr-{len(issue_records) + 1}",
            "issue_type": issue_type or source,
            "source": source,
            "message": text,
            "claim_id": claim_id,
            "excerpt": excerpt[:240],
            "action": action,
            "suggestion": suggestion,
        }
        record.update(extra)
        issue_records.append(record)

    for item in data.get("issues") or []:
        add_issue(str(item), source="model", issue_type="model_review")
    # 平台阅读体验问题：微信公众号等平台要求进入 must_fix（不只是 warning）
    for item in data.get("must_fix_issues") or []:
        if isinstance(item, dict):
            message = str(item.get("message") or "").strip()
            issue_type = str(item.get("issue_type") or "platform_reading_experience")
            excerpt = str(item.get("excerpt") or "")
            suggestion = str(item.get("suggestion") or "")
        else:
            message = str(item).strip()
            issue_type = "platform_reading_experience"
            excerpt = ""
            suggestion = ""
        if not message:
            continue
        add_issue(
            message if message.startswith("[platform") else f"[platform:{normalize_platform(ctx.platform)}] {message}",
            source="platform_reading_experience",
            issue_type=issue_type,
            excerpt=excerpt,
            suggestion=suggestion,
            severity="major",
            must_fix=True,
        )
    for item in data.get("whole_article_edits") or []:
        if isinstance(item, dict) and str(item.get("message") or "").strip():
            add_issue(
                f"[whole-model:{item.get('issue_type') or 'editing'}] {str(item.get('message')).strip()}",
                source="whole_model",
                issue_type=str(item.get("issue_type") or "editing"),
                excerpt=str(item.get("excerpt") or ""),
                action=str(item.get("action") or ""),
                suggestion=str(item.get("suggestion") or ""),
            )
    author_voice = analyze_author_voice(
        article_text,
        claims=claim_report.get("claims") or [],
        narrative_plan=narrative_plan,
    )
    whole_article_report = build_whole_article_review(
        article_text,
        narrative_plan=narrative_plan,
        sections=outline_sections,
        brief=_brief_from_ctx(ctx),
        claims=claim_report.get("claims") or [],
        author_voice=author_voice,
        article_type=ctx.article_type,
    )
    for item in whole_article_report.get("must_edit") or []:
        add_issue(
            f"[whole:{item['issue_type']}] {item['message']}",
            source="whole_article",
            issue_type=str(item.get("issue_type") or ""),
            excerpt=str(item.get("excerpt") or ""),
            action=str(item.get("action") or ""),
            suggestion=str(item.get("suggestion") or ""),
        )
    for warning in whole_article_report.get("warnings") or []:
        _add_warning_once(ctx, f"整体阅读：{warning}")
    for item in claim_report["unverified_claims"]:
        # 项目推荐的作者判断/使用建议不按「重要结论缺证据」追问；但事实类结论
        # （DIRECT_FACT / MEASURED_RESULT / CONFLICT）仍受事实准确性共同红线约束。
        if ctx.article_type == "project_recommendation" and str(
            item.get("declared_claim_type") or ""
        ).upper() not in ("DIRECT_FACT", "MEASURED_RESULT") and str(
            item.get("claim_type") or ""
        ).upper() not in ("DIRECT_FACT", "MEASURED_RESULT", "CONFLICT"):
            continue
        add_issue(
            f"[claim:{item['claim_id']}] 重要结论缺少明确证据：{str(item['claim_text'])[:60]}"
            f"（{item['reason']}）",
            source="claim",
            issue_type="claim_unverified",
            claim_id=str(item.get("claim_id") or ""),
            excerpt=str(item.get("line") or item.get("claim_text") or ""),
        )
    for item in claim_report["conflicts"]:
        add_issue(
            f"[claim-conflict:{item['kind']}] {item['message']}",
            source="claim_conflict",
            issue_type=str(item.get("kind") or "claim_conflict"),
            claim_id=",".join(str(cid) for cid in item.get("claim_ids") or []),
            excerpt=str(item.get("excerpt") or ""),
            suggestion=str(item.get("suggestion") or ""),
        )
    # 确定性质量扫描（事实分层五类风险）也进入问题清单，供 quality_revise 完整消费。
    for item in detect_quality_issues(
        article_text, facts.get("facts", []), _ctx_sources(ctx)
    ):
        add_issue(
            f"[quality:{item['code']}] {item['message']}：{item['excerpt']}",
            source="quality_scan",
            issue_type=item["code"],
            excerpt=item["excerpt"],
            suggestion="降级为推断/补充限定或删除无证据的确定性结论，不得删除技术细节与原始证据",
        )
    # 作者风格一致性（任务四）：显式风格被违反 → must_fix/suggest 结构化 issue 进修订清单；
    # 事实边界冲突 / 类型兜底 / 未知来源 → record_only 只告警不强制修订。
    author_style_review = build_author_style_issues(
        article_text,
        _effective_style_for_ctx(ctx),
        article_type=ctx.article_type or "",
        style_rules=ctx.style_rules or "",
    )
    for style_issue in author_style_review["actionable"]:
        add_issue(
            style_issue["message"],
            source="author_style",
            issue_type="author_style_mismatch",
            excerpt=str(style_issue.get("excerpt") or ""),
            action=str(style_issue.get("action") or ""),
            suggestion=str(style_issue.get("suggestion") or ""),
            severity=style_issue["severity"],
            fixable=style_issue["fixable"],
            style_field=style_issue["style_field"],
            dimensional_source=style_issue["fingerprint"],
            local_only=True,
            preserve_facts=True,
        )
    for style_issue in author_style_review[SEVERITY_RECORD_ONLY]:
        _add_warning_once(ctx, f"作者风格（仅记录）：{style_issue['message']}")
    for warning in claim_report["warnings"]:
        if warning not in ctx.warnings:
            ctx.warnings.append(warning)
    # 章节信息增量与重复检测保持一致：报告进入 stage output 与最终 checks，
    # 问题以 warning 呈现（不自动追加 quality_review.issues，避免无问题用例被强制
    # 修订，也避免模型用同义词替换来代替合并/删除）。
    for warning in increment_report["warnings"]:
        _add_warning_once(ctx, f"章节信息增量：{warning}")
    for issue in increment_report["issues"][:6]:
        _add_warning_once(ctx, f"章节信息增量：{issue}")
    quality_trace = _quality_trace_for_ctx(
        ctx,
        "quality_review",
        article_text,
        article_text,
        prompt_meta=deps.prompt_trace_meta("quality_review"),
    )
    return {
        "score": data.get("score"),
        "issues": [record["message"] for record in issue_records],
        "issue_records": issue_records,
        "issues_total": len(issue_records),
        "quality_trace": quality_trace,
        "suggestions": [str(s) for s in (data.get("suggestions") or [])][:5],
        "claims": claim_report["claims"],
        "claim_report": {k: v for k, v in claim_report.items() if k != "claims"},
        "claim_coverage": {
            "claims_total": claim_report["claims_total"],
            "important_claims": claim_report["important_claims"],
            "evidence_confirmed_claims": claim_report["evidence_confirmed_claims"],
            "evidence_coverage_ratio": claim_report["evidence_coverage_ratio"],
            "inference_claims": sum(
                1 for c in claim_report["claims"] if c.get("claim_type") in ("INFERENCE", "OPINION")
            ),
            "risky_conclusion_claims": sum(
                1 for c in claim_report["claims"] if c.get("conclusion_domain")
            ),
            "risky_unverified_claims": sum(
                1 for c in claim_report["unverified_claims"] if c.get("conclusion_domain")
            ),
        },
        "repetition_report": repetition_report,
        "increment_report": increment_report,
        "article_type_review": {
            "article_type": ctx.article_type or "",
            "profile": quality_review_profile_for(ctx.article_type) if ctx.article_type else {},
            "claim_policy": claim_policy,
            "platform": normalize_platform(ctx.platform),
        },
        "narrative_type": narrative_plan["narrative_type"],
        "narrative_label": narrative_plan["label"],
        "narrative_plan": narrative_plan,
        "whole_article_report": whole_article_report,
        "author_voice": author_voice,
        "author_style_review": author_style_review,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }


# ---------------------------------------------------------------------------
# 10a. editorial_quality_review：独立编辑质量审查（确定性，不与事实审查混同）
# ---------------------------------------------------------------------------

async def stage_editorial_quality_review(ctx: GenerationContext, deps: StageDeps) -> dict:
    """独立 Editorial Quality Review：章节重复/信息增量/论证/完整性/AI 模板化表达。"""
    await deps.progress("editorial_quality_review", "编辑质量审查中")
    review = ctx.outputs.get("quality_review") or {}
    report = build_editorial_quality_review(
        _assembled_content(ctx),
        sections=(ctx.output("outline").get("sections") or []),
        brief=_brief_from_ctx(ctx),
        facts=(ctx.output("fact_extraction").get("facts") or []),
        claims=review.get("claims") or [],
        target_words=ctx.target_words,
        title=str(ctx.material.get("title") or ""),
        article_type=ctx.article_type,
        platform=ctx.platform,
    )
    for warning in report.get("warnings") or []:
        _add_warning_once(ctx, warning)
    article_text = _assembled_content(ctx)
    fulltext_plan = build_fulltext_edit_plan(
        article_text,
        outline_sections=(ctx.output("outline").get("sections") or []),
        facts=(ctx.output("fact_extraction").get("facts") or []),
        claims=review.get("claims") or [],
        brief=_brief_from_ctx(ctx),
        article_type=ctx.article_type,
        repetition_report=review.get("repetition_report") or {},
        editorial_report=report,
        duplicate_metrics=duplicate_text_metrics(article_text),
    )
    report["fulltext_edit"] = fulltext_plan
    for item in fulltext_plan.get("must_fix") or []:
        if isinstance(item, dict) and item.get("message"):
            _add_warning_once(ctx, f"全文编辑：{item['message']}")
    narrative_plan = _narrative_plan_for_ctx(
        ctx, sections=(ctx.output("outline").get("sections") or [])
    )
    return {
        "ok": report["ok"],
        "fulltext_edit": fulltext_plan,
        "narrative_type": narrative_plan["narrative_type"],
        "narrative_label": narrative_plan["label"],
        "summary": report["summary"],
        "overall_score": report["overall_score"],
        "chapter_repetition_degree": report["chapter_repetition_degree"],
        "information_increment_score": report["information_increment_score"],
        "argumentation": report["argumentation"],
        "completeness": report["completeness"],
        "repetition": report["repetition"],
        "information_increment": report["information_increment"],
        "ai_template_expressions": report["ai_template_expressions"],
        "required_revisions": report["required_revisions"],
        "must_fix_paragraphs": report["must_fix_paragraphs"],
        "issue_messages": report["issue_messages"],
        "issue_counts": report["issue_counts"],
        "metrics": report["metrics"],
        "issues": report["issues"],
        "article_type": report.get("article_type") or {},
        "project_editorial": report.get("project_editorial") or {},
        "deep_analysis_editorial": report.get("deep_analysis_editorial") or {},
        "platform_reading_experience": report.get("platform_reading_experience") or {},
        "report": report,
    }


# ---------------------------------------------------------------------------
# 10b. quality_revise：按质量检查问题清单修订正文（事实保护，失败保留原文）
# ---------------------------------------------------------------------------

async def _stage_quality_revise_impl(ctx: GenerationContext, deps: StageDeps) -> dict:
    """消费 quality_review 的问题清单做一轮修订；未通过事实保护则回退问题段落再保留其余修订。"""
    original_raw = _normalize_ai_markdown(_assembled_content(ctx))
    internal_cleanup = strip_internal_fact_ids(original_raw)
    original = internal_cleanup["content"]
    if internal_cleanup["changed"]:
        _add_warning_once(
            ctx,
            "质量修订：确定性清理正文中的内部事实 ID："
            + "、".join(internal_cleanup["removed"][:6]),
        )
    review = ctx.outputs.get("quality_review") or {}
    issues = [str(item).strip() for item in (review.get("issues") or []) if str(item).strip()]
    review_records = [
        item for item in (review.get("issue_records") or [])
        if isinstance(item, dict) and str(item.get("message") or "").strip()
    ]
    # 防循环：作者风格修订按 run 计数，超过上限的单篇不再转发风格 issue（其余质量 issue 照常）。
    style_round = int(ctx.extra.get("style_revision_round") or 0)
    style_round_exhausted = style_round >= MAX_STYLE_REVISION_ROUNDS
    if style_round_exhausted:
        style_messages = {
            str(item.get("message") or "")
            for item in review_records
            if item.get("source") == "author_style"
        }
        review_records = [
            item for item in review_records
            if item.get("source") != "author_style"
        ]
        issues = [item for item in issues if item not in style_messages]
        _add_warning_once(
            ctx, "作者风格修订已达单篇轮次上限，本轮不再转发风格 issue（防循环）"
        )
    editorial = ctx.outputs.get("editorial_quality_review") or {}
    editorial_revisions = [
        item for item in (editorial.get("required_revisions") or [])
        if isinstance(item, dict) and item.get("must_fix")
    ]
    fulltext_plan = editorial.get("fulltext_edit") or (
        (editorial.get("report") or {}).get("fulltext_edit") or {}
    )
    fulltext_revisions = [
        item for item in (fulltext_plan.get("must_fix") or fulltext_plan.get("issues") or [])
        if isinstance(item, dict) and item.get("message")
    ]
    whole_review = review.get("whole_article_report") or {}
    whole_edits = [
        item for item in (whole_review.get("must_edit") or [])
        if isinstance(item, dict)
    ]
    if ctx.mode == "faithful":
        return {"content": original, "skipped": True, "reason": "faithful"}
    if (
        not issues and not review_records
        and not editorial_revisions and not whole_edits and not fulltext_revisions
    ):
        return {
            "content": original,
            "skipped": True,
            "reason": "no_issues",
            "issues_forwarded": 0,
            "forwarded_issue_ids": [],
            "quality_trace": _quality_trace_for_ctx(
                ctx, "quality_revise", original, original
            ),
        }

    await deps.progress("quality_revise", "按质量检查问题清单修订正文")
    facts = ctx.output("fact_extraction")
    review_facts, _ = _select_compact_facts(
        ctx, "quality_revise", facts.get("facts", []), ctx.budget("facts_for_review"), "事实清单"
    )
    if review_records:
        issues_payload = [
            {
                "issue_id": str(record.get("issue_id") or f"qr-{index}"),
                "issue_type": str(record.get("issue_type") or "quality_review"),
                "source": str(record.get("source") or ""),
                "message": str(record.get("message") or ""),
                "excerpt": str(record.get("excerpt") or ""),
                "claim_id": str(record.get("claim_id") or ""),
                "action": str(record.get("action") or ""),
                "suggestion": str(record.get("suggestion") or ""),
                **(
                    {
                        "severity": str(record.get("severity") or ""),
                        "fixable": bool(record.get("fixable")),
                        "style_field": str(record.get("style_field") or ""),
                        "fingerprint": str(record.get("dimensional_source") or ""),
                        "local_only": bool(record.get("local_only")),
                        "preserve_facts": bool(record.get("preserve_facts")),
                    }
                    if record.get("source") == "author_style"
                    else {}
                ),
            }
            for index, record in enumerate(review_records, start=1)
        ]
    else:
        # 历史 Run 兼容：旧 quality_review 只有 issues 字符串，没有 issue_records。
        issues_payload = [
            {
                "issue_id": f"qr-{index}",
                "issue_type": "quality_review",
                "message": text,
                "excerpt": "",
            }
            for index, text in enumerate(issues, start=1)
        ]
    for revision in editorial_revisions:
        issues_payload.append({
            "issue_id": revision.get("revision_id") or f"eq-{len(issues_payload) + 1}",
            "issue_type": "editorial_quality",
            "editorial_issue_type": revision.get("issue_type", ""),
            "message": revision.get("message") or revision.get("reason", ""),
            "excerpt": revision.get("excerpt", ""),
            "action": revision.get("action", ""),
            "suggestion": revision.get("suggestion", ""),
            "forbid_synonym_rewrite": True,
            "preserve_technical_accuracy": True,
        })
    for edit in whole_edits:
        issues_payload.append({
            "issue_id": edit.get("issue_id") or f"whole-{len(issues_payload) + 1}",
            "issue_type": "whole_article_edit",
            "message": edit.get("message", ""),
            "excerpt": edit.get("excerpt", ""),
            "action": edit.get("action", ""),
            "suggestion": edit.get("suggestion", ""),
            "preserve_technical_accuracy": True,
        })
    for item in fulltext_revisions:
        issues_payload.append({
            "issue_id": f"fulltext-{len(issues_payload) + 1}",
            "issue_type": "fulltext_edit",
            "message": item.get("message", ""),
            "excerpt": item.get("excerpt", ""),
            "action": item.get("action", "rewrite"),
            "suggestion": item.get("suggestion", ""),
            "sections": item.get("sections") or [],
            "forbid_synonym_rewrite": True,
            "preserve_technical_accuracy": True,
        })
    outline_sections = ctx.output("outline").get("sections") or []
    narrative_plan = _narrative_plan_for_ctx(ctx, sections=outline_sections)
    prompt, version = await deps.prompts.render(
        "quality_revise",
        {
            "title": ctx.material.get("title", ""),
            "instructions": ctx.instruction or "（无）",
            "issues_json": json.dumps(issues_payload, ensure_ascii=False),
            "facts_json": json.dumps(review_facts, ensure_ascii=False),
            "claims_json": json.dumps(
                (review.get("claim_report") or {}).get("unverified_claims", [])
                + [
                    {"issue": "claim_conflict", "message": c.get("message", ""),
                     "suggestion": c.get("suggestion", "")}
                    for c in (review.get("claim_report") or {}).get("conflicts", [])
                ]
                + [
                    {"issue": "claim_certainty_violation", "message": c.get("reason", ""),
                     "claim_text": c.get("claim_text", "")}
                    for c in (review.get("claim_report") or {}).get("certainty_violations", [])
                ],
                ensure_ascii=False,
            ),
            "editorial_revisions": editorial_revisions,
            "fulltext_edit_plan": render_fulltext_edit_plan(fulltext_plan),
            "narrative_plan": narrative_plan,
            "narrative_type": narrative_plan["narrative_type"],
            "narrative_label": narrative_plan["label"],
            "narrative_guidance": render_narrative_guidance(narrative_plan),
            "whole_article_review": whole_review,
            "whole_article_prompt": {
                key: whole_review.get(key)
                for key in ("summary", "must_edit", "edits", "warnings", "metrics", "narrative_fit")
            },
            "project_editorial_guidance": render_project_editorial_guidance(
                ctx.article_type or ""
            ),
            "project_editorial_report": (
                editorial.get("project_editorial")
                or (editorial.get("report") or {}).get("project_editorial")
                or {}
            ),
            "author_voice": review.get("author_voice") or whole_review.get("author_voice") or {},
            "content": _ctx_truncate(
                ctx, "quality_revise", original, ctx.budget("article_for_review"), "文章"
            ),
            **_type_style_vars(ctx),
        },
        style_rules=ctx.style_rules,
    )
    try:
        data, input_tokens, output_tokens = await _generate_json(
            deps,
            "quality_revise",
            prompt,
            "quality_revise",
            version,
            max_tokens=8192,
            temperature=0.3,
            ctx=ctx,
            input_budget=stage_input_budget(
                ctx, "article_for_review", "facts_for_review"
            ),
            audit_meta={"fact_count": len(review_facts)},
        )
    except Exception as exc:  # noqa: BLE001 修订失败不阻断主流程
        ctx.warnings.append(f"质量修订失败（保留原文）：{exc}")
        return {
            "content": original,
            "skipped": True,
            "reason": "provider_error",
            "error": str(exc),
            "issues_forwarded": len(issues_payload),
            "forwarded_issue_ids": [str(item.get("issue_id")) for item in issues_payload],
            "quality_trace": _quality_trace_for_ctx(
                ctx, "quality_revise", original, original,
                prompt_meta=deps.prompt_trace_meta("quality_revise"),
            ),
        }

    revised = _normalize_ai_markdown(str(data.get("revised_content") or "").strip())
    revised_cleanup = strip_internal_fact_ids(revised)
    if revised_cleanup["changed"]:
        revised = revised_cleanup["content"]
        _add_warning_once(
            ctx,
            "质量修订：确定性清理修订稿中的内部事实 ID："
            + "、".join(revised_cleanup["removed"][:6]),
        )
    tokens = {"input": input_tokens, "output": output_tokens}
    if not revised or len(revised) < len(original) * 0.5:
        ctx.warnings.append("质量修订输出为空或明显过短，保留原文")
        return {
            "content": original,
            "skipped": True,
            "reason": "invalid_output",
            "tokens": tokens,
            "issues_forwarded": len(issues_payload),
            "forwarded_issue_ids": [str(item.get("issue_id")) for item in issues_payload],
            "quality_trace": _quality_trace_for_ctx(
                ctx, "quality_revise", original, original,
                prompt_meta=deps.prompt_trace_meta("quality_revise"),
            ),
        }
    if revised == original.strip():
        return {
            "content": original,
            "skipped": True,
            "reason": "unchanged",
            "summary": str(data.get("summary") or ""),
            "tokens": tokens,
            "issues_forwarded": len(issues_payload),
            "forwarded_issue_ids": [str(item.get("issue_id")) for item in issues_payload],
            "quality_trace": _quality_trace_for_ctx(
                ctx, "quality_revise", original, original,
                prompt_meta=deps.prompt_trace_meta("quality_revise"),
            ),
        }

    # 事实保护 + Claim 重检 + 语义限定保护：允许删除/降调「证据不足」的结论，
    # 但禁止新增无来源事实，也禁止润色/压缩改变 README、推断、测试条件与未验证限制。
    sources = _ctx_sources(ctx)
    prompt_meta = deps.prompt_trace_meta("quality_revise")
    all_facts = facts.get("facts", [])

    def _revise_recheck(content: str) -> dict[str, Any]:
        return recheck_revision_claims(
            original_content=original,
            revised_content=content,
            before_claims=review.get("claims") or [],
            revised_claims_raw=validate_claims(data.get("claims")),
            facts=all_facts,
            sources=sources,
            before_report=review.get("claim_report") or {},
        )

    def _revise_trace(content: str) -> dict[str, Any]:
        return _quality_trace_for_ctx(
            ctx,
            "quality_revise",
            original,
            content,
            prompt_meta=prompt_meta,
        )

    def _style_comparison(content: str) -> dict[str, Any]:
        return compare_style_revision(
            original,
            content,
            _effective_style_for_ctx(ctx),
            article_type=ctx.article_type or "",
            forwarded=[
                item for item in issues_payload if item.get("source") == "author_style"
            ],
            round_no=style_round + 1,
        )

    claim_recheck = _revise_recheck(revised)
    semantic_report = detect_semantic_regressions(
        original,
        revised,
        all_facts,
        claims=review.get("claims") or [],
        stage="quality_revise",
    )
    semantic_regressions = list(semantic_report.get("regressions") or [])
    quality_trace = _revise_trace(revised)
    introduced_critical = [
        item for item in quality_trace["introduced_issues"]
        if item.get("code") in CRITICAL_ISSUE_CODES
    ]
    semantic_blocked = bool(semantic_regressions)
    if claim_recheck["blocked"] or introduced_critical or semantic_blocked:
        # 优先做句子/段落级回退：保留本阶段其它合格的修订，避免一个 Claim 出错丢掉整篇修订。
        repair_records: list[dict[str, Any]] = []
        fact_guard_repairs: list[dict[str, Any]] = []
        repaired_candidate = ""
        if semantic_regressions:
            repair = repair_semantic_regressions(
                original, revised, semantic_regressions, stage="quality_revise"
            )
            candidate = _normalize_ai_markdown(repair["content"])
            if repair["changed"] and candidate:
                candidate_recheck = _revise_recheck(candidate)
                candidate_semantic = detect_semantic_regressions(
                    original,
                    candidate,
                    all_facts,
                    claims=review.get("claims") or [],
                    stage="quality_revise",
                )
                candidate_trace = _revise_trace(candidate)
                candidate_critical = [
                    item for item in candidate_trace["introduced_issues"]
                    if item.get("code") in CRITICAL_ISSUE_CODES
                ]
                if (
                    not candidate_recheck["blocked"]
                    and not candidate_semantic["blocked"]
                    and not candidate_critical
                ):
                    repaired_candidate = candidate
                    repair_records = repair["repairs"]
        if not repaired_candidate and claim_recheck["fact_guard_failures"]:
            # 事实保护失败只回退出问题的段落块，保留同一轮其它合格的表达/结构修订。
            fact_repair = repair_fact_guard_violations(
                original, revised, claim_recheck, stage="quality_revise"
            )
            candidate = _normalize_ai_markdown(fact_repair["content"])
            if fact_repair["changed"] and candidate:
                candidate_cleanup = strip_internal_fact_ids(candidate)
                if candidate_cleanup["changed"]:
                    candidate = _normalize_ai_markdown(candidate_cleanup["content"])
                candidate_recheck = _revise_recheck(candidate)
                candidate_semantic = detect_semantic_regressions(
                    original,
                    candidate,
                    all_facts,
                    claims=review.get("claims") or [],
                    stage="quality_revise",
                )
                candidate_trace = _revise_trace(candidate)
                candidate_critical = [
                    item for item in candidate_trace["introduced_issues"]
                    if item.get("code") in CRITICAL_ISSUE_CODES
                ]
                if (
                    not candidate_recheck["blocked"]
                    and not candidate_semantic["blocked"]
                    and not candidate_critical
                ):
                    repaired_candidate = candidate
                    fact_guard_repairs = fact_repair["repairs"]
        if repaired_candidate:
            if re.sub(r"\s+", "", repaired_candidate) == re.sub(r"\s+", "", original):
                # 修正后等价于原文（例如只删掉新追加的坏句）：沿用既有 skipped 语义，
                # 但保留语义审计与段落修复记录，供最终校验追踪。
                if claim_recheck["fact_guard_failures"]:
                    reason = "fact_guard_failed"
                elif introduced_critical or semantic_blocked:
                    reason = "quality_regression"
                elif claim_recheck["blocked"]:
                    reason = "claim_guard_failed"
                else:
                    reason = "quality_regression"
                detail = "；".join(
                    [item["message"] for item in introduced_critical[:3]]
                    + [
                        str(item.get("reason") or item.get("rule") or "")
                        for item in semantic_regressions[:3]
                    ]
                )
                ctx.warnings.append(
                    "质量修订触发事实语义/质量回归保护，已回退问题句并保留原文："
                    + detail
                )
                return {
                    "content": original,
                    "skipped": True,
                    "reason": reason,
                    "introduced_issues": [item["code"] for item in introduced_critical],
                    "fact_failures": claim_recheck["fact_guard_failures"],
                    "claim_recheck": claim_recheck,
                    "semantic_guard": _semantic_stage_output(
                        "quality_revise", semantic_regressions, repair_records
                    ),
                    "semantic_repairs": repair_records,
                    "fact_guard_repairs": fact_guard_repairs,
                    "tokens": tokens,
                    "issues_forwarded": len(issues_payload),
                    "forwarded_issue_ids": [
                        str(item.get("issue_id")) for item in issues_payload
                    ],
                    "quality_trace": _quality_trace_for_ctx(
                        ctx,
                        "quality_revise",
                        original,
                        original,
                        prompt_meta=prompt_meta,
                        attempted_after_content=revised,
                        reverted=True,
                    ),
                }
            for item in claim_recheck.get("fact_guard_warnings", []):
                ctx.warnings.append(f"质量修订：{item}")
            repaired_count = len(repair_records) + len(fact_guard_repairs)
            if fact_guard_repairs and not repair_records:
                ctx.warnings.append(
                    f"质量修订触发事实保护，已定向回退 {repaired_count} 个问题段落块，"
                    "保留其余修订"
                )
            else:
                ctx.warnings.append(
                    f"质量修订发现语义回归，已优先回退 {repaired_count} 个问题句/段落，"
                    "保留其余修订"
                )
            return {
                "content": repaired_candidate,
                "skipped": False,
                "summary": str(data.get("summary") or ""),
                "applied_issue_ids": [
                    str(i) for i in (data.get("applied_issue_ids") or [])
                ],
                "issues_forwarded": len(issues_payload),
                "forwarded_issue_ids": [
                    str(item.get("issue_id")) for item in issues_payload
                ],
                "fact_guard_warnings": claim_recheck["fact_guard_warnings"],
                "fact_guard_repairs": fact_guard_repairs,
                "claim_recheck": claim_recheck,
                "semantic_guard": _semantic_stage_output(
                    "quality_revise", semantic_regressions, repair_records
                ),
                "semantic_repairs": repair_records,
                "quality_trace": _quality_trace_for_ctx(
                    ctx,
                    "quality_revise",
                    original,
                    repaired_candidate,
                    prompt_meta=prompt_meta,
                    attempted_after_content=revised,
                    reverted=True,
                ),
                "template_version": version,
                "tokens": tokens,
            }
        # 回退整篇（无法定位修复），兼容旧调用方的 reason/告警文案。
        if introduced_critical or semantic_blocked:
            reason = "quality_regression"
            detail = "；".join(
                [item["message"] for item in introduced_critical[:3]]
                + [
                    str(item.get("reason") or item.get("rule") or "")
                    for item in semantic_regressions[:3]
                ]
            )
            ctx.warnings.append(
                f"质量修订引入新的质量/语义回归（保留原文）：{detail}"
            )
            return {
                "content": original,
                "skipped": True,
                "reason": reason,
                "introduced_issues": [item["code"] for item in introduced_critical],
                "issues_forwarded": len(issues_payload),
                "forwarded_issue_ids": [
                    str(item.get("issue_id")) for item in issues_payload
                ],
                "semantic_guard": _semantic_stage_output(
                    "quality_revise", semantic_regressions, []
                ),
                "semantic_repairs": [],
                "quality_trace": _quality_trace_for_ctx(
                    ctx,
                    "quality_revise",
                    original,
                    original,
                    prompt_meta=prompt_meta,
                    attempted_after_content=revised,
                    reverted=True,
                ),
                "claim_recheck": claim_recheck,
                "tokens": tokens,
            }
        guard_only = bool(claim_recheck["fact_guard_failures"])
        prefix = "质量修订未通过事实保护检查" if guard_only else "质量修订未通过 Claim 重检"
        ctx.warnings.append(
            prefix + "（保留原文）：" + "；".join(claim_recheck["regressions"][:3])
        )
        reason = "fact_guard_failed" if guard_only else "claim_guard_failed"
        return {
            "content": original,
            "skipped": True,
            "reason": reason,
            "fact_failures": claim_recheck["fact_guard_failures"],
            "claim_recheck": claim_recheck,
            "semantic_guard": _semantic_stage_output("quality_revise", [], []),
            "semantic_repairs": [],
            "tokens": tokens,
            "issues_forwarded": len(issues_payload),
            "forwarded_issue_ids": [str(item.get("issue_id")) for item in issues_payload],
            "quality_trace": _quality_trace_for_ctx(
                ctx,
                "quality_revise",
                original,
                original,
                prompt_meta=prompt_meta,
                attempted_after_content=revised,
                reverted=True,
            ),
        }
    for item in claim_recheck["fact_guard_warnings"]:
        ctx.warnings.append(f"质量修订：{item}")
    style_comparison = _style_comparison(revised)
    if not style_comparison["facts_and_conclusions_preserved"]:
        _add_warning_once(
            ctx,
            "作者风格修订疑似丢失引用/来源："
            + "、".join(style_comparison["reference_preservation"]["lost"][:3]),
        )
    # 只有真正转发并执行了风格 issue 才占用一轮，避免把无风格问题的修订计入循环上限。
    if any(item.get("source") == "author_style" for item in issues_payload):
        ctx.extra["style_revision_round"] = style_round + 1
    return {
        "content": revised,
        "skipped": False,
        "summary": str(data.get("summary") or ""),
        "applied_issue_ids": [str(i) for i in (data.get("applied_issue_ids") or [])],
        "issues_forwarded": len(issues_payload),
        "forwarded_issue_ids": [str(item.get("issue_id")) for item in issues_payload],
        "fact_guard_warnings": claim_recheck["fact_guard_warnings"],
        "claim_recheck": claim_recheck,
        "semantic_guard": _semantic_stage_output("quality_revise", [], []),
        "semantic_repairs": [],
        "quality_trace": quality_trace,
        "style_revision": style_comparison,
        "template_version": version,
        "tokens": tokens,
    }


def _annotate_issue_statuses(result: dict) -> dict:
    """为每个转发到修订阶段的问题标注修复状态：fixed / unfixed / unfixable。"""
    forwarded_ids = [str(item) for item in (result.get("forwarded_issue_ids") or [])]
    if not forwarded_ids:
        return result
    applied = {str(item) for item in (result.get("applied_issue_ids") or [])}
    skipped = bool(result.get("skipped"))
    reason = str(result.get("reason") or "")
    guard_reasons = {"fact_guard_failed", "claim_guard_failed", "quality_regression"}
    statuses: list[dict] = []
    for issue_id in forwarded_ids:
        if not skipped and issue_id in applied:
            status, detail = "fixed", ""
        elif skipped and reason in guard_reasons:
            # 自动修订被事实/质量守卫拦截：本轮无法自动修复，需下一轮或人工处理
            status, detail = "unfixable", reason
        elif skipped and reason in {"provider_error", "invalid_output", "degraded_all_chunks"}:
            status, detail = "unfixed", reason
        elif skipped:
            status, detail = "unfixed", reason or "not_revised"
        else:
            status, detail = "unfixed", "model_not_applied"
        statuses.append({
            "issue_id": issue_id,
            "status": status,
            "reason": detail,
        })
    result["issue_statuses"] = statuses
    result["issue_status_summary"] = {
        "total": len(statuses),
        "fixed": sum(1 for item in statuses if item["status"] == "fixed"),
        "unfixed": sum(1 for item in statuses if item["status"] == "unfixed"),
        "unfixable": sum(1 for item in statuses if item["status"] == "unfixable"),
    }
    return result


async def stage_quality_revise(ctx: GenerationContext, deps: StageDeps) -> dict:
    result = await _stage_quality_revise_impl(ctx, deps)
    return _annotate_issue_statuses(result)


# ---------------------------------------------------------------------------
# 11. deai：去 AI 味（faithful 模式跳过，保持忠实性——InkFlow 实证规则）
# ---------------------------------------------------------------------------

DEAI_CHUNK_CHARS = 1800


def _split_deai_chunks(content: str, max_chars: int = DEAI_CHUNK_CHARS) -> list[str]:
    """按 Markdown 块切分去 AI 味输入：优先段落边界，代码块/引用块保持完整。"""
    blocks = split_markdown_blocks(content)
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for block in blocks:
        block_size = len(block) + 2
        if current and size + block_size > max_chars:
            chunks.append("\n\n".join(current))
            current = []
            size = 0
        current.append(block)
        size += block_size
    if current:
        chunks.append("\n\n".join(current))
    return chunks or [content]


async def _call_deai_provider(
    deps: StageDeps, stage_run_id: str, request: GenerateRequest
) -> tuple[GenerateResult | None, str]:
    """去 AI 味单段调用：超时/失败降级为保留原文，不让整个生成任务失败。"""
    deps.record_request_params(stage_run_id, request)
    try:
        if deps.call_timeout_seconds:
            result = await asyncio.wait_for(
                deps.provider.generate(request), timeout=deps.call_timeout_seconds
            )
        else:
            result = await deps.provider.generate(request)
        return result, ""
    except asyncio.CancelledError:
        await deps.end_ai(
            stage_run_id,
            status=STAGE_CANCELLED,
            error="任务被取消（AI 调用中断）",
            error_code="cancelled",
        )
        raise
    except TimeoutError:
        message = (
            f"AI 调用超时（超过 {deps.call_timeout_seconds:g}s）"
            if deps.call_timeout_seconds
            else "AI 调用超时"
        )
        await deps.end_ai(
            stage_run_id,
            status=STAGE_SUCCESS,
            output={"kept_original": True, "degraded": "timeout"},
            error_code="timeout_degraded",
        )
        return None, message
    except Exception as exc:  # noqa: BLE001 去 AI 味失败不阻断落稿
        message = f"Provider 调用失败：{str(exc) or exc.__class__.__name__}"
        await deps.end_ai(
            stage_run_id,
            status=STAGE_SUCCESS,
            output={"kept_original": True, "degraded": "provider_error"},
            error_code="provider_degraded",
        )
        return None, message


async def stage_deai(ctx: GenerationContext, deps: StageDeps) -> dict:
    # 质量修订后的正文优先于组装原文（quality_revise 未改写时内容与组装原文一致）
    revised_output = ctx.outputs.get("quality_revise") or {}
    if str(revised_output.get("content") or "").strip():
        original = str(revised_output["content"])
    else:
        original = _assembled_content(ctx)
    original = _normalize_ai_markdown(original)
    all_facts = ((ctx.outputs.get("fact_extraction") or {}).get("facts") or [])
    if ctx.mode == "faithful":
        await deps.progress("deai", "忠实模式跳过去 AI 味（保持忠实性）")
        return {"content": original, "skipped": True, "reason": "faithful"}
    if ctx.extra.get("auto_deai") is False:
        await deps.progress("deai", "按创作配置跳过自动去 AI 味（可在编辑器手动执行）")
        return {"content": original, "skipped": True, "reason": "disabled_by_user"}

    brand_config = _brand_config_for_ctx(ctx)
    brand_title = _brand_article_title(ctx)
    brand_category = _brand_article_category(ctx)

    # 去 AI 味不得改写/删除程序注入的固定开头、结尾、签名：
    # 先从正文剥离这些品牌块，只让模型处理剩余正文，结束后再由程序原样装回。
    detached = detach_brand_segments(
        original,
        brand_config,
        article_title=brand_title,
        article_category=brand_category,
    )
    for warning in detached["warnings"]:
        _add_warning_once(ctx, f"作者品牌：{warning}")
    body_for_deai = _normalize_ai_markdown(detached["content"])
    if not body_for_deai.strip():
        brand_report = _apply_author_brand(ctx, original)
        return {
            "content": brand_report["content"],
            "skipped": True,
            "reason": "brand_only",
            "brand": _brand_report_summary(brand_report),
        }

    budget = ctx.budget("article_for_deai")
    clipped = _ctx_truncate(ctx, "deai", body_for_deai, budget, "文章")
    chunks = _split_deai_chunks(clipped)
    total_chunks = len(chunks)
    await deps.progress(
        "deai",
        "对照清单去 AI 味" if total_chunks == 1 else f"对照清单分 {total_chunks} 段去 AI 味",
    )

    outputs: list[str] = []
    attempted_outputs: list[str] = []
    failed_chunks = 0
    guarded_chunks = 0
    repaired_chunks = 0
    guard_details: list[dict] = []
    preservation_guards: list[dict] = []
    semantic_regressions: list[dict[str, Any]] = []
    semantic_repairs: list[dict[str, Any]] = []
    tokens_in = tokens_out = 0
    version = ""
    pre_review = ctx.outputs.get("quality_review") or {}
    deai_key_claims = [
        dict(item) for item in (pre_review.get("claims") or []) if isinstance(item, dict)
    ]
    deai_style_guard = _style_guard_for_ctx(ctx, body_for_deai)
    deai_style_guard_guidance = render_style_guard_guidance(deai_style_guard)
    deai_style_habits = _style_habits_for_ctx(ctx)
    for index, chunk in enumerate(chunks, start=1):
        prompt, version = await deps.prompts.render(
            "deai",
            {
                "article": chunk,
                "chunk_index": index,
                "chunk_total": total_chunks,
                "author_style_guidance": _style_guidance_for_ctx(ctx),
                "style_guard_guidance": deai_style_guard_guidance,
                "style_habits_guidance": deai_style_habits,
                "author_style_context": build_author_style_text(ctx, stage="deai"),
            },
        )
        deai_item_key = f"chunk-{index}" if total_chunks > 1 else ""
        deai_entries = deps.consume_context_entries(ctx, "deai")
        _deai_warn_start, deai_warnings = deps.consume_warning_slice(ctx, "deai")
        deai_audit = build_stage_audit(
            ctx,
            "deai",
            model=deps.model,
            input_budget=PROMPT_OVERHEAD_CHARS + DEAI_CHUNK_CHARS,
            prompt=prompt,
            context_entries=deai_entries,
            extra_warnings=deai_warnings,
            item_key=deai_item_key,
        )
        stage_run_id = await deps.begin_ai(
            "deai",
            "deai",
            version,
            prompt,
            item_key=deai_item_key,
        )
        deps.set_stage_audit(stage_run_id, context_audit=deai_audit)
        result, error = await _call_deai_provider(
            deps,
            stage_run_id,
            GenerateRequest(
                prompt=prompt,
                max_tokens=4000,
                temperature=0.5,
                disable_thinking=True,
            ),
        )
        if result is None:
            failed_chunks += 1
            outputs.append(soften_ai_cliches(chunk))
            attempted_outputs.append(soften_ai_cliches(chunk))
            ctx.warnings.append(
                f"去 AI 味第 {index}/{total_chunks} 段降级为保留原文（{error}）"
            )
            continue
        inp = int(result.input_tokens or 0)
        outp = int(result.output_tokens or 0)
        tokens_in += inp
        tokens_out += outp
        revised = _normalize_ai_markdown((result.text or "").strip())
        # 输出不可用时保底该段原文（InkFlow 实证规则），但仍记录真实 Token 与告警
        if not revised or len(revised) < len(chunk) * 0.5:
            failed_chunks += 1
            outputs.append(soften_ai_cliches(chunk))
            attempted_outputs.append(soften_ai_cliches(chunk))
            await deps.end_ai(
                stage_run_id,
                status=STAGE_SUCCESS,
                output={"kept_original": True, "empty_response": not bool(revised)},
                input_tokens=inp,
                output_tokens=outp,
                raw_output=result.text or "",
            )
            ctx.warnings.append(
                f"去 AI 味第 {index}/{total_chunks} 段输出异常（空内容或明显过短），保留原文"
            )
            continue
        revised = soften_ai_cliches(revised)
        # 去 AI 味改写守卫：数字/因果 + 语义限定（README/实测/推断/测试条件/限定）双重复核。
        guard = detect_risky_deai_introductions(chunk, revised, all_facts)
        provenance_chunk = detect_provenance_or_certainty_upgrade(chunk, revised)
        semantic = detect_semantic_regressions(
            chunk, revised, all_facts, stage="deai"
        )
        semantic_regressions.extend(semantic.get("regressions") or [])
        if guard["blocked"] or semantic.get("blocked") or provenance_chunk.get("blocked"):
            # 优先回退有问题的句/段落，保留同一分块中其它合格的去 AI 味改写。
            repaired_content = ""
            repair_records: list[dict[str, Any]] = []
            if semantic.get("regressions"):
                repair = repair_semantic_regressions(
                    chunk, revised, semantic["regressions"], stage="deai"
                )
                candidate = _normalize_ai_markdown(repair["content"])
                if repair["changed"] and candidate:
                    recheck_guard = detect_risky_deai_introductions(
                        chunk, candidate, all_facts
                    )
                    recheck_provenance = detect_provenance_or_certainty_upgrade(
                        chunk, candidate
                    )
                    recheck_semantic = detect_semantic_regressions(
                        chunk, candidate, all_facts, stage="deai"
                    )
                    recheck_preservation = check_deai_preservation(
                        chunk, candidate, key_claims=deai_key_claims
                    )
                    if (
                        not recheck_guard["blocked"]
                        and not recheck_provenance.get("blocked")
                        and not recheck_semantic["blocked"]
                        and not recheck_preservation["blocked"]
                    ):
                        repaired_content = candidate
                        repair_records = repair["repairs"]
            if repaired_content:
                repaired_chunks += 1
                semantic_repairs.extend(repair_records)
                outputs.append(repaired_content)
                attempted_outputs.append(revised)
                guard_details.append({
                    "chunk_index": index,
                    "paragraph_rollback": True,
                    "repairs": repair_records,
                    "semantic": semantic,
                })
                await deps.end_ai(
                    stage_run_id,
                    status=STAGE_SUCCESS,
                    output={
                        "chunk_index": index,
                        "chars": len(repaired_content),
                        "paragraph_rollback": True,
                        "repairs_count": len(repair_records),
                    },
                    input_tokens=inp,
                    output_tokens=outp,
                    raw_output=result.text or "",
                )
                ctx.warnings.append(
                    f"去 AI 味第 {index}/{total_chunks} 段发现语义回归，已优先回退 "
                    f"{len(repair_records)} 个问题句/段落，保留其余改写"
                )
                continue
            guarded_chunks += 1
            outputs.append(soften_ai_cliches(chunk))
            attempted_outputs.append(revised)
            guard_details.append({
                "chunk_index": index,
                **guard,
                "semantic": semantic,
                "provenance": provenance_chunk,
            })
            await deps.end_ai(
                stage_run_id,
                status=STAGE_SUCCESS,
                output={
                    "kept_original": True,
                    "claim_guard": True,
                    "semantic_guard": bool(semantic.get("blocked")),
                    **guard,
                },
                input_tokens=inp,
                output_tokens=outp,
                raw_output=result.text or "",
            )
            risk_preview = "；".join(
                str(item.get("sentence") or "")[:60]
                for item in (guard["introduced_risky"] + guard.get("introduced_causal", []))[:2]
            ) or "、".join(guard["introduced_numbers"][:3])
            if semantic.get("blocked"):
                semantic_preview = "；".join(
                    str(item.get("reason") or item.get("rule") or "")
                    for item in (semantic.get("regressions") or [])[:2]
                )
                ctx.warnings.append(
                    f"去 AI 味第 {index}/{total_chunks} 段触发事实语义保护"
                    f"（{semantic_preview}），已保留原文"
                )
            else:
                ctx.warnings.append(
                    f"去 AI 味第 {index}/{total_chunks} 段改写引入未经核实的新数字/因果结论"
                    f"（{risk_preview}），已保留原文"
                )
            continue
        # 技术细节/数据/关键论证保护：去 AI 味只改表达，不得删除技术内容或作者观点块。
        preservation = check_deai_preservation(chunk, revised, key_claims=deai_key_claims)
        if preservation["blocked"]:
            guarded_chunks += 1
            outputs.append(soften_ai_cliches(chunk))
            attempted_outputs.append(revised)
            preservation_guards.append({"chunk_index": index, **preservation})
            await deps.end_ai(
                stage_run_id,
                status=STAGE_SUCCESS,
                output={"kept_original": True, "preservation_guard": True, **preservation},
                input_tokens=inp,
                output_tokens=outp,
                raw_output=result.text or "",
            )
            detail_preview = "；".join(preservation["failures"][:2])
            ctx.warnings.append(
                f"去 AI 味第 {index}/{total_chunks} 段删除了技术细节、数据或关键论证"
                f"（{detail_preview}），已保留原文"
            )
            continue
        if preservation.get("warnings"):
            for warning in preservation["warnings"][:2]:
                _add_warning_once(ctx, f"去 AI 味第 {index}/{total_chunks} 段：{warning}")
        outputs.append(revised)
        attempted_outputs.append(revised)
        await deps.end_ai(
            stage_run_id,
            status=STAGE_SUCCESS,
            output={"chunk_index": index, "chars": len(revised)},
            input_tokens=inp,
            output_tokens=outp,
            raw_output=result.text or "",
        )

    all_failed = failed_chunks == total_chunks
    base_content = (
        soften_ai_cliches(body_for_deai)
        if all_failed
        else _normalize_ai_markdown("\n\n".join(outputs))
    )
    # 再次由程序确定性装回固定开头/结尾/签名（幂等，避免模型遗漏或改写）
    brand_report = _apply_author_brand(ctx, base_content)
    final_content = _normalize_ai_markdown(brand_report["content"])
    brand_summary = _brand_report_summary(brand_report)
    chunk_guard_attempted = bool(guarded_chunks) or bool(preservation_guards)
    attempted_base = (
        soften_ai_cliches(body_for_deai)
        if all_failed
        else _normalize_ai_markdown("\n\n".join(attempted_outputs))
    )
    attempted_content = _normalize_ai_markdown(
        _apply_author_brand(ctx, attempted_base)["content"]
    )

    # 全文残差保护：若跨块拼接/兜底仍造成技术细节或关键论证丢失，回退到去 AI 味前原文
    residual_preservation = check_deai_preservation(
        clipped, final_content, key_claims=deai_key_claims
    )
    if residual_preservation["blocked"]:
        preservation_guards.append({"chunk_index": 0, "residual": True, **residual_preservation})
        ctx.warnings.append(
            "去 AI 味全文校验发现技术细节、数据或关键论证丢失，已保留去 AI 味前原文："
            + "；".join(residual_preservation["failures"][:3])
        )
        final_content = original
        brand_report = _apply_author_brand(ctx, final_content)
        final_content = brand_report["content"]
        chunk_guard_attempted = True

    # 去 AI 味后重跑语义守卫：DeAI 只改表达，不得把 quality_revise 已修复的问题
    # 重新引入，也不得删除事实限定、把 README 声称升级为已验证或把推断写成事实。
    sources = _ctx_sources(ctx)
    deai_prompt_meta = deps.prompt_trace_meta("deai")
    chunk_guard_attempted = bool(guarded_chunks or repaired_chunks or preservation_guards)
    audit_content = attempted_content if chunk_guard_attempted else final_content
    before_report = build_claim_report(
        original, [], all_facts, sources, derived=True
    )
    attempted_report = build_claim_report(
        audit_content, [], all_facts, sources, derived=True
    )
    attempted_claim_recheck = recheck_revision_claims(
        original_content=original,
        revised_content=audit_content,
        before_claims=before_report["claims"],
        revised_claims_raw=attempted_report["claims"],
        facts=all_facts,
        sources=sources,
        before_report=before_report,
    )
    attempted_provenance = detect_provenance_or_certainty_upgrade(
        original, audit_content
    )
    attempted_residual_guard = detect_risky_deai_introductions(
        original, audit_content, all_facts
    )
    attempted_semantic = detect_semantic_regressions(
        original, audit_content, all_facts, stage="deai"
    )
    attempted_trace = _quality_trace_for_ctx(
        ctx,
        "deai",
        original,
        audit_content,
        prompt_meta=deai_prompt_meta,
    )
    introduced_critical = [
        item for item in attempted_trace["introduced_issues"]
        if item.get("code") in CRITICAL_ISSUE_CODES
    ]
    attempted_failures: list[str] = []
    if introduced_critical:
        attempted_failures.append(
            "引入质量回归：" + "；".join(item["message"] for item in introduced_critical[:3])
        )
    if attempted_provenance.get("blocked"):
        attempted_failures.extend(attempted_provenance.get("failures") or [])
    if attempted_claim_recheck.get("introduced_risky_claims"):
        attempted_failures.append(
            "改写引入未经核实的结论："
            + "；".join(
                str(item.get("claim_text") or "")[:70]
                for item in attempted_claim_recheck["introduced_risky_claims"][:3]
            )
        )
    if attempted_claim_recheck.get("introduced_numbers"):
        attempted_failures.append(
            "改写引入新数字：" + "、".join(attempted_claim_recheck["introduced_numbers"][:8])
        )
    if attempted_claim_recheck.get("fact_guard_failures"):
        attempted_failures.extend(
            f"事实保护：{item}" for item in attempted_claim_recheck["fact_guard_failures"][:3]
        )
    if attempted_residual_guard.get("blocked"):
        attempted_failures.append(
            "新增未经核实数字/因果结论："
            + "；".join(
                str(item.get("sentence") or "")[:70]
                for item in (
                    attempted_residual_guard["introduced_risky"]
                    + attempted_residual_guard.get("introduced_causal", [])
                )[:2]
            )
            + ("、".join(attempted_residual_guard["introduced_numbers"][:3]))
        )
    if attempted_semantic.get("regressions"):
        attempted_failures.extend(
            f"语义保护：{item.get('reason') or item.get('rule')}"
            for item in attempted_semantic["regressions"][:4]
        )

    # 实际交付正文再做一次最终语义审计；若局部回退已修复，不以 attempted 内容误判整篇回退。
    final_report = build_claim_report(
        final_content, [], all_facts, sources, derived=True
    )
    final_claim_recheck = recheck_revision_claims(
        original_content=original,
        revised_content=final_content,
        before_claims=before_report["claims"],
        revised_claims_raw=final_report["claims"],
        facts=all_facts,
        sources=sources,
        before_report=before_report,
    )
    final_provenance = detect_provenance_or_certainty_upgrade(original, final_content)
    final_residual_guard = detect_risky_deai_introductions(
        original, final_content, all_facts
    )
    final_semantic = detect_semantic_regressions(
        original, final_content, all_facts, stage="deai"
    )
    reverted_for_trace = bool(chunk_guard_attempted)
    final_trace = _quality_trace_for_ctx(
        ctx,
        "deai",
        original,
        final_content,
        prompt_meta=deai_prompt_meta,
        attempted_after_content=attempted_content if chunk_guard_attempted else None,
        reverted=reverted_for_trace,
    )
    final_critical = [
        item for item in final_trace["introduced_issues"]
        if item.get("code") in CRITICAL_ISSUE_CODES
    ]
    final_semantic_failures: list[str] = []
    if final_critical:
        final_semantic_failures.append(
            "引入质量回归：" + "；".join(item["message"] for item in final_critical[:3])
        )
    if final_provenance.get("blocked"):
        final_semantic_failures.extend(final_provenance.get("failures") or [])
    if final_claim_recheck.get("introduced_risky_claims"):
        final_semantic_failures.append(
            "改写引入未经核实的结论："
            + "；".join(
                str(item.get("claim_text") or "")[:70]
                for item in final_claim_recheck["introduced_risky_claims"][:3]
            )
        )
    if final_claim_recheck.get("introduced_numbers"):
        final_semantic_failures.append(
            "改写引入新数字：" + "、".join(final_claim_recheck["introduced_numbers"][:8])
        )
    if final_claim_recheck.get("fact_guard_failures"):
        final_semantic_failures.extend(
            f"事实保护：{item}" for item in final_claim_recheck["fact_guard_failures"][:3]
        )
    if final_residual_guard.get("blocked"):
        final_semantic_failures.append(
            "新增未经核实数字/因果结论："
            + "；".join(
                str(item.get("sentence") or "")[:70]
                for item in (
                    final_residual_guard["introduced_risky"]
                    + final_residual_guard.get("introduced_causal", [])
                )[:2]
            )
            + ("、".join(final_residual_guard["introduced_numbers"][:3]))
        )
    if final_semantic.get("regressions"):
        final_semantic_failures.extend(
            f"语义保护：{item.get('reason') or item.get('rule')}"
            for item in final_semantic["regressions"][:4]
        )
    whole_article_reverted = bool(final_semantic_failures)
    guard_reverted = whole_article_reverted or chunk_guard_attempted
    if whole_article_reverted:
        ctx.warnings.append(
            "去 AI 味改写未通过语义/事实限定复核（保留去 AI 味前原文）："
            + "；".join(dict.fromkeys(final_semantic_failures))[:400]
        )
        final_content = original
        brand_report = _apply_author_brand(ctx, final_content)
        final_content = brand_report["content"]
        brand_summary = _brand_report_summary(brand_report)
        final_report = before_report
        final_claim_recheck = recheck_revision_claims(
            original_content=original,
            revised_content=final_content,
            before_claims=before_report["claims"],
            revised_claims_raw=before_report["claims"],
            facts=all_facts,
            sources=sources,
            before_report=before_report,
        )
        final_semantic = {"blocked": False, "regressions": []}
        final_provenance = {"blocked": False, "failures": []}
        final_residual_guard = {
            "blocked": False,
            "introduced_risky": [],
            "introduced_causal": [],
            "introduced_numbers": [],
        }
        final_trace = _quality_trace_for_ctx(
            ctx,
            "deai",
            original,
            final_content,
            prompt_meta=deai_prompt_meta,
            attempted_after_content=attempted_content,
            reverted=True,
        )
    if guard_reverted:
        quality_trace = final_trace
    else:
        quality_trace = attempted_trace

    # 实际交付正文中若仍有未关闭告警，给出可读提示。
    for item in (final_residual_guard.get("introduced_risky", []) + final_residual_guard.get("introduced_causal", []))[:3]:
        if not guard_reverted:
            _add_warning_once(
                ctx, f"去 AI 味后仍存在未经核实的因果/性能结论：{item['sentence']}"
            )
    for num in final_residual_guard.get("introduced_numbers", [])[:6]:
        if not guard_reverted:
            _add_warning_once(ctx, f"去 AI 味后新增无来源数字：{num}")
    for reg in final_claim_recheck["regressions"][:3]:
        if not guard_reverted:
            _add_warning_once(ctx, f"去 AI 味 Claim 重检：{reg}")

    # 内部 fact ID 隔离：去 AI 味不得把内部证据标识带回正文，落稿前做确定性清理。
    deai_id_cleanup = strip_internal_fact_ids(final_content)
    if deai_id_cleanup["changed"]:
        final_content = _normalize_ai_markdown(deai_id_cleanup["content"])
        _add_warning_once(
            ctx,
            "去 AI 味：确定性清理正文中的内部事实 ID："
            + "、".join(deai_id_cleanup["removed"][:6]),
        )

    semantic_failures = list(dict.fromkeys(final_semantic_failures or attempted_failures))
    deai_claim = {
        "claim_recheck": final_claim_recheck,
        "introduced_numbers": final_residual_guard.get("introduced_numbers", []),
        "introduced_risky": final_residual_guard.get("introduced_risky", []),
        "introduced_causal": final_residual_guard.get("introduced_causal", []),
        "guarded_chunks": guarded_chunks,
        "repaired_chunks": repaired_chunks,
        "guard_details": guard_details,
        "preservation_guards": preservation_guards,
        "semantic_reverted": whole_article_reverted,
        "chunk_guard_attempted": chunk_guard_attempted,
        "semantic_failures": semantic_failures,
        "provenance_guard": final_provenance,
    }
    semantic_guard = {
        "stage": "deai",
        "trigger_stage": "deai",
        "blocked": guard_reverted,
        "reverted": guard_reverted,
        "whole_article_reverted": whole_article_reverted,
        "chunk_guard_attempted": chunk_guard_attempted,
        "repaired_chunks": repaired_chunks,
        "regression_count": len(semantic_regressions) + len(final_semantic.get("regressions") or []),
        "repair_count": len(semantic_repairs),
        "failures": semantic_failures,
        "attempted_failures": list(dict.fromkeys(attempted_failures)),
        "attempted_content_sha256": hashlib.sha256(
            attempted_content.encode()
        ).hexdigest(),
        "attempted_issue_codes": list(attempted_trace["after"]["issue_codes"]),
        "introduced_issue_codes": [item["code"] for item in introduced_critical],
        "provenance": final_provenance,
        "attempted_provenance": attempted_provenance,
        "regressions": semantic_regressions + list(final_semantic.get("regressions") or []),
        "repairs": semantic_repairs,
        "claim_recheck": final_claim_recheck,
    }

    if all_failed:
        return {
            "content": final_content,
            "skipped": True,
            "reason": "degraded_all_chunks",
            "template_version": version,
            "chunks": total_chunks,
            "failed_chunks": failed_chunks,
            "guarded_chunks": guarded_chunks,
            "repaired_chunks": repaired_chunks,
            "semantic_repairs": semantic_repairs,
            "claim_recheck": deai_claim,
            "semantic_guard": semantic_guard,
            "quality_trace": quality_trace,
            "style_guard": deai_style_guard,
            "tokens": {"input": tokens_in, "output": tokens_out},
            "brand": brand_summary,
        }
    return {
        "content": final_content,
        "skipped": False,
        "template_version": version,
        "chunks": total_chunks,
        "failed_chunks": failed_chunks,
        "guarded_chunks": guarded_chunks,
        "repaired_chunks": repaired_chunks,
        "semantic_repairs": semantic_repairs,
        "claim_recheck": deai_claim,
        "semantic_guard": semantic_guard,
        "quality_trace": quality_trace,
        "style_guard": deai_style_guard,
        "style_guard_after": _style_guard_for_ctx(ctx, final_content),
        "tokens": {"input": tokens_in, "output": tokens_out},
        "brand": brand_summary,
    }


# ---------------------------------------------------------------------------
# 11b. technical_review：最终技术事实审查（确定性，无模型调用）
# ---------------------------------------------------------------------------

async def stage_technical_review(ctx: GenerationContext, deps: StageDeps) -> dict:
    """对 deai 之后的最终文章执行技术事实审查。

    三档结果（VERIFIED / INFERENCE / UNSUPPORTED）+ 每条结论的证据（文件/行号/
    commit SHA）+ 可定位问题清单；UNSUPPORTED 的重要结论要求修改或删除，INFERENCE
    要求明确推断措辞。全部确定性计算，不调用模型，不返回整体分数。
    """
    await deps.progress("technical_review", "最终技术事实审查")
    facts = ctx.output("fact_extraction")
    all_facts = facts.get("facts", []) if isinstance(facts, dict) else []
    deai = ctx.output("deai")
    content = str(deai.get("content") or "") if isinstance(deai, dict) else ""
    sources = _ctx_sources(ctx)
    mat_kwargs = _material_kwargs(ctx)

    # 优先复用去 AI 味后的 Claim 重检结果（已对最终正文重新核查），否则确定性推导兜底
    claim_recheck = {}
    if isinstance(deai, dict):
        claim_recheck = (deai.get("claim_recheck") or {}).get("claim_recheck") or {}
    claims = (claim_recheck.get("report") or {}).get("claims") or []

    report = build_technical_review(
        content,
        all_facts,
        sources,
        claims=claims,
        material_text=mat_kwargs["material_text"],
        manual_title=mat_kwargs["manual_title"],
    )

    for action in report["required_actions"][:8]:
        verb = "删除" if action["action"] == "delete" else "修改或补充证据"
        _add_warning_once(
            ctx,
            f"技术审查：{action['verdict']} 结论「{action['claim_text'][:48]}」"
            f"要求{verb}（{action['reason'][:60]}）",
        )
    for item in report["inference_hedging_required"][:6]:
        _add_warning_once(
            ctx, f"技术审查：推断结论「{item['claim_text'][:48]}」需使用推断措辞"
        )
    for problem in report["problems"][:10]:
        _add_warning_once(ctx, f"技术审查：{problem['message']}")

    technical_issues = technical_review_issues(report)
    quality_trace = _quality_trace_for_ctx(
        ctx,
        "technical_review",
        content,
        content,
        extra_after_issues=technical_issues,
    )
    return {
        "report": report,
        "verdicts": report["verdicts"],
        "required_actions": report["required_actions"],
        "inference_hedging_required": report["inference_hedging_required"],
        "omitted_facts": report["omitted_facts"],
        "contradictions": report["contradictions"],
        "ok": report["ok"],
        "summary": report["summary"],
        "quality_trace": quality_trace,
    }


# ---------------------------------------------------------------------------
# 12. final_validation：最终校验（确定性）+ 落终稿
# ---------------------------------------------------------------------------

async def stage_final_validation(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("final_validation", "最终校验")
    deai = ctx.output("deai")
    pre_final_content = str(deai.get("content") or "") if isinstance(deai, dict) else ""
    facts = ctx.output("fact_extraction")
    understanding = ctx.output("understand")
    titles = ctx.output("title_generation")
    review = ctx.outputs.get("quality_review", {})
    revise = ctx.outputs.get("quality_revise") or {}
    # 修订/去 AI 味后已重跑 Claim 检查；优先展示去 AI 味后的口径，其次修订后、再次质检
    deai_claim_recheck = (deai.get("claim_recheck") or {}).get("claim_recheck") or {}
    claim_recheck = deai_claim_recheck or (revise.get("claim_recheck") or {})
    # 质检/修订阶段的 Claim 报告是面向用户的权威口径；DeAI 的派生 Claim 仅用于
    # 语义复核与最终重提取，不用它覆盖 quality_review 的 Claim 列表/覆盖率。
    revise_report = (revise.get("claim_recheck") or {}).get("report") or {}
    review_report = dict(review.get("claim_report") or {})
    if not review_report.get("claims") and review.get("claims"):
        # 质检阶段把 claims 单独存，claim_report 只存统计；合并后再对外展示
        review_report = {**review_report, "claims": review["claims"]}
    claim_report = (
        revise_report if revise_report.get("claims")
        else review_report if review_report.get("claims")
        else (claim_recheck.get("report") or review_report)
    )

    brand_config = _brand_config_for_ctx(ctx)
    brand_title = _brand_article_title(ctx)
    brand_category = _brand_article_category(ctx)
    content = str(deai["content"])
    # 先剥离已应用的品牌块：参考来源与标点规范化只处理正文，末尾统一重排品牌块，
    # 保证签名/结尾位于全文最后且不因参考来源追加而错位。
    detached = detach_brand_segments(
        content,
        brand_config,
        article_title=brand_title,
        article_category=brand_category,
    )
    for warning in detached["warnings"]:
        _add_warning_once(ctx, f"作者品牌：{warning}")
    content = detached["content"]
    experience_hits = detect_experience_fabrication(content)
    if experience_hits:
        ctx.warnings.append(
            "最终校验：检测到疑似虚构个人经历表述（请确认有真实依据，或改为客观表述）："
            + "；".join(experience_hits)
        )
    sources = _ctx_sources(ctx)
    mat_kwargs = _material_kwargs(ctx)
    all_facts = facts.get("facts", [])
    # 事实覆盖率 + 无来源数字断言检测（在追加参考来源之前统计，避免行号被误判为正文数据）
    coverage = check_fact_coverage(content, all_facts, sources, **mat_kwargs)
    if coverage.get("unsupported_claims"):
        ctx.warnings.append(
            f"最终校验：发现 {len(coverage['unsupported_claims'])} 处缺少来源的数字断言，建议核对或改写为不确定性措辞"
        )
    for warning in claim_report.get("warnings") or []:
        _add_warning_once(ctx, f"最终校验：{warning}")
    fact_refs = build_fact_references(all_facts, sources)
    source_refs = _merge_references(_collect_source_references(ctx), fact_refs)
    if source_refs:
        # 模型自行生成的参考来源可能包含猜测链接/重复章节：统一替换为证据链生成的规范来源
        body_content, removed_ref_sections = strip_reference_sections(content)
        if removed_ref_sections:
            content = body_content
            _add_warning_once(ctx, "最终校验：已用证据链参考来源替换模型生成的参考来源章节")
        # 引用来源：明确列出原始素材与证据链定位（文件/行号/commit），避免读者把生成内容当作无出处信息
        ref_lines = ["## 参考来源", ""]
        for ref in source_refs:
            ref_lines.append(format_reference_line(ref))
        content = content.rstrip() + "\n\n" + "\n".join(ref_lines)
    # 文章末尾不要残留句读标点（包括参考来源之前的正文末句），标题行同步去尾标点
    content = normalize_article_punctuation(content)
    # Markdown 输出规范化 + 结构/图片校验：修复错误转义（\### / \[...\]\(...\) 等）、
    # 合并重复参考来源、压缩多余空行；代码块/行内代码/数学公式与普通文本原样保留。
    markdown_analysis = validate_markdown_output(content)
    content = markdown_analysis["normalized_markdown"]
    for message in markdown_analysis["warnings"]:
        _add_warning_once(ctx, message)
    for message in markdown_analysis["errors"]:
        _add_warning_once(ctx, f"最终校验：{message}")
    # 标题默认取评分最高者（用户选择可在前端改）；品牌模板里的 {{article_title}} 使用最终标题
    candidates = titles.get("titles", [])
    best_title = max(candidates, key=lambda t: t.get("score", 0), default=None)
    final_title = (
        ctx.extra.get("selected_title")
        or (best_title or {}).get("title")
        or ctx.material.get("title", "")
    )
    final_title = strip_trailing_punctuation(str(final_title))
    # 再次检查作者品牌：确定性补回固定开头/结尾/签名（幂等，不重复添加）
    brand_report = _apply_author_brand(
        ctx, content, article_title=final_title, article_category=brand_category
    )
    content = strip_trailing_punctuation(brand_report["content"])
    # 品牌模板也可能包含 Markdown；落库前最后一次规范化保证存储、API 与渲染一致
    content = _normalize_ai_markdown(content)
    # 引用质量校验：URL/标题/文件路径/行号/证据对应关系（BLOCKER/WARNING 分级）
    reference_quality = validate_reference_quality(
        content,
        source_refs,
        facts=all_facts,
        sources=sources,
        claims=claim_report.get("claims") or [],
    )
    for issue in (reference_quality.get("issues") or [])[:6]:
        if issue.get("severity") == "error":
            _add_warning_once(ctx, f"引用质量：{issue.get('message')}")
        elif issue.get("level") == "WARNING":
            _add_warning_once(ctx, f"引用质量提醒：{issue.get('message')}")
    # 最终校验：从真正落稿的正文重新提取关键 Claim，并与原始证据比对。
    # 前面的 claim_report 来自 deai/quality_review，正文此后又经过标点/品牌/参考来源/
    # Markdown 规范化；这里用 derived 模式对最终正文确定性重提取，捕捉规范化过程中
    # 被改写的风险结论（安全保证/成熟度/稀有性/机制细节等），不采用任何模型自评分。
    final_claim_recheck = recheck_revision_claims(
        original_content=str(deai.get("content") or ""),
        revised_content=content,
        before_claims=claim_report.get("claims") or [],
        revised_claims_raw=None,
        facts=all_facts,
        sources=sources,
        before_report=claim_report,
        derived=True,
    )
    final_claim_report = final_claim_recheck.get("report") or {}
    # 为展示层 Claim 补齐语义限定字段（历史 Run 缺失时按 facts 重新推导，不改判定）。
    claim_report = {
        **claim_report,
        "claims": [
            attach_semantic_qualification(c, all_facts, sources=sources)
            if isinstance(c, dict) and not c.get("semantic_qualification") else c
            for c in (claim_report.get("claims") or [])
        ],
    }
    final_claim_report = {
        **final_claim_report,
        "claims": [
            attach_semantic_qualification(c, all_facts, sources=sources)
            if isinstance(c, dict) and not c.get("semantic_qualification") else c
            for c in (final_claim_report.get("claims") or [])
        ],
    }
    claim_references = link_claims_to_references(
        final_claim_report.get("claims") or claim_report.get("claims") or [],
        source_refs,
    )
    reference_quality = {
        **reference_quality,
        "claim_links": claim_references.get("links") or [],
        "linked_claims": claim_references.get("linked_claims", 0),
        "unlinked_claims": claim_references.get("unlinked_claims") or [],
        "total_claims": claim_references.get("total_claims", 0),
    }
    final_semantic = detect_semantic_regressions(
        str(deai.get("content") or ""),
        content,
        all_facts,
        claims=claim_report.get("claims") or [],
        stage="final_validation",
    )
    final_semantic_regressions = list(final_semantic.get("regressions") or [])
    # 不覆盖 claim_report 的统计：原报告是质检阶段对候选 Claim 的权威判定，供前端/统计沿用；
    # 最终重提取作为独立审计结果（final_claim_recheck / final_claim_review）并列展示，
    # 两者口径不同都保留，避免同一 run 内 Claim 数量在展示层前后漂移。
    brand_validation = validate_brand_application(
        content,
        brand_config,
        article_title=final_title,
        article_category=brand_category,
    )
    if ctx.mode == "faithful":
        brand_validation["skipped"] = "faithful"
    for warning in brand_validation["warnings"]:
        _add_warning_once(ctx, f"作者品牌：{warning}")
    for issue in brand_validation["issues"]:
        message = f"作者品牌校验失败：{issue}"
        if message not in ctx.warnings:
            ctx.warnings.append(message)
    report = final_checks(content, all_facts, target_words=ctx.target_words)
    for issue in report.get("issues") or []:
        _add_warning_once(ctx, f"最终校验：{issue}")
    report["brand_ok"] = brand_validation["ok"]
    # 文章类型校验：记录本次实际使用的类型、来源、profile 与素材匹配提示
    type_plan = ctx.article_type_plan if isinstance(ctx.article_type_plan, dict) else {}
    report["article_type"] = {
        "ok": bool(ctx.article_type),
        "article_type": ctx.article_type,
        "label": article_type_label(ctx.article_type) if ctx.article_type else "",
        "source": ctx.article_type_source or str(type_plan.get("source") or ""),
        "confidence": type_plan.get("confidence"),
        "rationale": str(type_plan.get("rationale") or ""),
        "profile": ctx.article_type_profile or article_type_profile_snapshot(ctx.article_type),
        "type_fit": type_plan.get("type_fit") or {"ok": True, "warnings": []},
        "section_roles": list(
            (get_article_type(ctx.article_type) or {}).get("section_roles") or []
        ),
        "content_checks": (
            article_type_content_checks(content, ctx.article_type)
            if ctx.article_type
            else {}
        ),
    }
    # 结构化风格校验：段落/Emoji/小标题/口语/源码路径/钩子开头等确定性指标
    style_checks = style_compliance_checks(
        content,
        _effective_style_for_ctx(ctx),
        article_type=ctx.article_type,
    )
    report["style"] = style_checks
    # 记录与生成/改写阶段完全一致的统一作者风格约束（确定性校验阶段无 LLM Prompt，
    # 但报告必须携带同一份上下文，供追溯与前端展示；不参与任何评分判定）。
    unified_style = build_author_style_context(ctx)
    report["author_style_context"] = {
        "rendered": unified_style.render(),
        "fields": {
            name: getattr(unified_style, name)
            for name in (
                "expression_habits", "colloquial_level", "paragraph_length",
                "emoji_level", "title_habit", "opening_ending",
                "opinion_expression", "technical_explanation", "forbidden_expressions",
            )
        },
    }
    for issue in (style_checks.get("issues") or [])[:6]:
        _add_warning_once(ctx, f"风格校验：{issue}")
    # 模板化表达 / 篇内重复句式 / 近期文章复用 / 热词夸张（只提示，不改写正文）
    final_style_guard = _style_guard_for_ctx(ctx, content)
    report["style_guard"] = final_style_guard
    for issue in (final_style_guard.get("issues") or [])[:4]:
        _add_warning_once(ctx, f"表达复用提醒：{issue.get('message')}")
    report["fact_coverage"] = {
        "facts_total": coverage["facts_total"],
        "facts_referenced": coverage["facts_referenced"],
        "coverage_ratio": coverage["coverage_ratio"],
        "unsupported_claims_count": len(coverage["unsupported_claims"]),
        "uncertain_claims_count": len(coverage["uncertain_claims"]),
        "unverified_facts_count": len(coverage["unverified_facts"]),
    }
    # 最终重提取摘要：从落稿正文重新提取的 Claim 与原证据比对结果（确定性，不采信模型分数）
    report["final_claim_recheck"] = {
        "rerun": final_claim_recheck.get("rerun", True),
        "passed": final_claim_recheck.get("passed", True),
        "blocked": final_claim_recheck.get("blocked", False),
        "regressions": final_claim_recheck.get("regressions", [])[:10],
        "introduced_risky_claims": final_claim_recheck.get("introduced_risky_claims", [])[:10],
        "introduced_numbers": final_claim_recheck.get("introduced_numbers", [])[:12],
        "claim_type_counts": dict(
            Counter(
                str(c.get("claim_type") or "UNKNOWN")
                for c in (final_claim_report.get("claims") or [])
            )
        ),
        "claims_total": final_claim_report.get("claims_total", 0),
        "unverified_claims_count": len(final_claim_report.get("unverified_claims") or []),
        "certainty_violations_count": len(final_claim_report.get("certainty_violations") or []),
        "claims": [
            {
                "claim_id": c.get("claim_id"),
                "claim_text": str(c.get("claim_text") or "")[:200],
                "claim_type": c.get("claim_type"),
                "verification_status": c.get("verification_status"),
                "conclusion_domain": c.get("conclusion_domain"),
                "hedging_required": bool(c.get("hedging_required")),
                "evidence_gaps": list(c.get("evidence_gaps") or [])[:5],
                "original_fact": c.get("original_fact") or "",
                "fact_source": c.get("fact_source") or "",
                "is_readme_claim": bool(c.get("is_readme_claim")),
                "is_measured_result": bool(c.get("is_measured_result")),
                "is_inference": bool(c.get("is_inference")),
                "test_conditions": list(c.get("test_conditions") or []),
                "unverified_limitations": list(c.get("unverified_limitations") or []),
                "semantic_qualification": c.get("semantic_qualification") or {},
            }
            for c in (final_claim_report.get("claims") or [])
        ],
    }
    semantic_claims = [
        {
            "claim_id": c.get("claim_id"),
            "claim_text": str(c.get("claim_text") or "")[:160],
            "claim_type": c.get("claim_type"),
            "conclusion_domain": c.get("conclusion_domain") or "",
            "original_fact": c.get("original_fact") or "",
            "fact_source": c.get("fact_source") or "",
            "is_readme_claim": bool(c.get("is_readme_claim")),
            "is_measured_result": bool(c.get("is_measured_result")),
            "is_inference": bool(c.get("is_inference")),
            "test_conditions": list(c.get("test_conditions") or []),
            "has_test_conditions": bool(c.get("has_test_conditions")),
            "unverified_limitations": list(c.get("unverified_limitations") or []),
        }
        for c in (claim_report.get("claims") or [])
    ]
    semantic_qualification_summary = {
        "claims_total": len(semantic_claims),
        "readme_claim_count": sum(1 for c in semantic_claims if c["is_readme_claim"]),
        "measured_result_count": sum(1 for c in semantic_claims if c["is_measured_result"]),
        "inference_count": sum(1 for c in semantic_claims if c["is_inference"]),
        "claims_with_test_conditions": sum(
            1 for c in semantic_claims if c["test_conditions"]
        ),
        "claims_without_test_conditions": sum(
            1 for c in semantic_claims if not c["test_conditions"]
        ),
        "claims_with_unverified_limitations": sum(
            1 for c in semantic_claims if c["unverified_limitations"]
        ),
        "claims": semantic_claims,
    }
    for regression in (final_claim_recheck.get("regressions") or [])[:4]:
        _add_warning_once(ctx, f"最终校验（Claim 重提取）：{regression}")
    # 重要结论必须有证据：质量报告必须显式展示 Claim 覆盖率/未验证结论/冲突检测
    report["claim_coverage"] = {
        "claims_total": claim_report.get("claims_total", 0),
        "important_claims": claim_report.get("important_claims", 0),
        "evidence_confirmed_claims": claim_report.get("evidence_confirmed_claims", 0),
        "evidence_coverage_ratio": claim_report.get("evidence_coverage_ratio", 1.0),
        "unverified_claims_count": len(claim_report.get("unverified_claims") or []),
        "conflicts_count": len(claim_report.get("conflicts") or []),
        "certainty_violations_count": len(claim_report.get("certainty_violations") or []),
        "inference_claims": sum(
            1 for c in (claim_report.get("claims") or [])
            if c.get("claim_type") in ("INFERENCE", "OPINION")
        ),
        "risky_conclusion_claims": sum(
            1 for c in (claim_report.get("claims") or []) if c.get("conclusion_domain")
        ),
        "risky_unverified_claims": sum(
            1 for c in (claim_report.get("unverified_claims") or [])
            if c.get("conclusion_domain")
        ),
        "summary": claim_report.get("summary", ""),
    }
    # 重复检测：章节主题重复 / 语义重复 / 同一结论多次出现 / 段落无信息增量 / 标题句式重复
    brief = _brief_from_ctx(ctx)
    repetition_report = detect_article_repetition(
        content,
        sections=(ctx.output("outline").get("sections") or []),
        brief=brief,
    )
    increment_report = build_section_increment_report(
        content,
        sections=(ctx.output("outline").get("sections") or []),
        brief=brief,
        facts=all_facts,
        claims=claim_report.get("claims") or [],
    )
    report["repetition"] = {
        "ok": repetition_report["ok"],
        "issues_count": len(repetition_report["issues"]),
        "metrics": repetition_report["metrics"],
    }
    report["increment"] = {
        "ok": increment_report["ok"],
        "issues_count": len(increment_report["issues"]),
        "metrics": increment_report["metrics"],
    }
    # 独立 Editorial Quality Review：与 technical_review 事实审查分开，最终正文再复核一次，
    # 避免修订/去 AI 味后重新引入重复、低信息增量、模板化表达或结构损坏。
    editorial_quality = build_editorial_quality_review(
        content,
        sections=(ctx.output("outline").get("sections") or []),
        brief=brief,
        facts=all_facts,
        claims=claim_report.get("claims") or [],
        target_words=ctx.target_words,
        title=final_title,
        article_type=ctx.article_type,
        platform=ctx.platform,
    )
    report["editorial_quality"] = {
        "ok": editorial_quality["ok"],
        "summary": editorial_quality["summary"],
        "overall_score": editorial_quality["overall_score"],
        "chapter_repetition_degree": editorial_quality["chapter_repetition_degree"],
        "information_increment_score": editorial_quality["information_increment_score"],
        "argumentation_score": editorial_quality["argumentation"]["score"],
        "ai_template_expressions_score": editorial_quality["ai_template_expressions"]["score"],
        "completeness_ok": editorial_quality["completeness"]["ok"],
        "issue_counts": editorial_quality["issue_counts"],
        "metrics": editorial_quality["metrics"],
        "required_revisions": editorial_quality["must_fix_paragraphs"][:10],
        "article_type": editorial_quality.get("article_type") or {},
        "project_editorial": editorial_quality.get("project_editorial") or {},
        "deep_analysis_editorial": editorial_quality.get("deep_analysis_editorial") or {},
        "platform_reading_experience": editorial_quality.get("platform_reading_experience") or {},
    }
    final_fulltext_plan = build_fulltext_edit_plan(
        content,
        outline_sections=(ctx.output("outline").get("sections") or []),
        facts=all_facts,
        claims=claim_report.get("claims") or [],
        brief=brief,
        article_type=ctx.article_type,
        repetition_report=repetition_report,
        editorial_report=editorial_quality,
        duplicate_metrics=duplicate_text_metrics(content),
    )
    report["fulltext_edit"] = {
        "ok": final_fulltext_plan["ok"],
        "summary": final_fulltext_plan["summary"],
        "article_type_note": final_fulltext_plan["article_type_note"],
        "must_fix_count": len(final_fulltext_plan["must_fix"]),
        "allowed_reuse": final_fulltext_plan["allowed_reuse"],
        "actions": {
            key: len(value) for key, value in final_fulltext_plan["actions"].items()
        },
    }
    # 整体阅读与编辑 + 作者独立观点/证据边界：对最终成稿再复核一次
    outline_sections = ctx.output("outline").get("sections") or []
    narrative_plan = _narrative_plan_for_ctx(ctx, sections=outline_sections)
    author_voice = analyze_author_voice(
        content,
        claims=claim_report.get("claims") or [],
        narrative_plan=narrative_plan,
    )
    whole_article_report = build_whole_article_review(
        content,
        narrative_plan=narrative_plan,
        sections=outline_sections,
        brief=brief,
        claims=claim_report.get("claims") or [],
        author_voice=author_voice,
        article_type=ctx.article_type,
    )
    report["narrative"] = {
        "narrative_type": narrative_plan["narrative_type"],
        "label": narrative_plan["label"],
        "fixed_section_template": False,
        "reader_goal": narrative_plan.get("reader_goal", ""),
        "technical_focus": narrative_plan.get("technical_focus", []),
        "opinion_policy": narrative_plan.get("opinion_policy", ""),
    }
    report["whole_article"] = {
        "ok": whole_article_report["ok"],
        "summary": whole_article_report["summary"],
        "must_edit": whole_article_report["must_edit"],
        "edits": whole_article_report["edits"],
        "warnings": whole_article_report["warnings"],
        "metrics": whole_article_report["metrics"],
        "narrative_fit": whole_article_report["narrative_fit"],
        "article_type": whole_article_report.get("article_type") or {},
        "whole_article_guidance": whole_article_report["whole_article_guidance"],
    }
    report["author_voice"] = {
        "ok": author_voice["ok"],
        "independent_view_present": author_voice["independent_view_present"],
        "unsupported_opinion_as_fact": author_voice["unsupported_opinion_as_fact"],
        "metrics": author_voice["metrics"],
        "style_metrics": author_voice.get("style_metrics") or {},
    }
    for item in whole_article_report.get("must_edit") or []:
        _add_warning_once(ctx, f"最终校验（整体阅读）：{item.get('message', '')}")
    for item in whole_article_report.get("edits") or []:
        _add_warning_once(ctx, f"最终阅读建议：{item.get('message', '')}")
    for warning in whole_article_report.get("warnings") or []:
        _add_warning_once(ctx, f"最终阅读：{warning}")
    tech_review = ctx.outputs.get("technical_review") or {}
    report["technical_review"] = {
        "ok": tech_review.get("ok", True),
        "verdicts": tech_review.get("verdicts", {}),
        "required_actions_count": len(tech_review.get("required_actions") or []),
        "problems_count": len(tech_review.get("report", {}).get("problems") or []),
        "summary": tech_review.get("summary", ""),
        "semantic_qualification": {
            "claims_total": len(tech_review.get("report", {}).get("claims") or []),
            "readme_claims": sum(
                1 for c in (tech_review.get("report", {}).get("claims") or [])
                if c.get("is_readme_claim")
            ),
            "measured_results": sum(
                1 for c in (tech_review.get("report", {}).get("claims") or [])
                if c.get("is_measured_result")
            ),
            "inferences": sum(
                1 for c in (tech_review.get("report", {}).get("claims") or [])
                if c.get("is_inference")
            ),
        },
    }
    for issue in repetition_report["issues"][:5]:
        _add_warning_once(ctx, f"最终校验：{issue}")
    for issue in increment_report["issues"][:5]:
        _add_warning_once(ctx, f"最终校验（信息增量）：{issue}")
    for warning in increment_report["warnings"][:5]:
        _add_warning_once(ctx, f"最终校验（信息增量）：{warning}")
    for warning in editorial_quality["warnings"][:6]:
        _add_warning_once(ctx, f"最终校验：{warning}")
    report["markdown"] = {
        "normalization": markdown_analysis["normalization"],
        "structure": markdown_analysis["structure"],
        "image_report": markdown_analysis["image_report"],
        "errors": markdown_analysis["errors"],
        "warnings": markdown_analysis["warnings"],
    }
    # 最终确定性审计：内部 fact ID、标题层级、错误转义、表格、admonition、
    # 参考来源、引用行号范围、固定开头/结尾位置（代码块/URL/正常转义不误判）。
    final_audit = run_final_audit(
        content,
        facts=all_facts,
        sources=sources,
        references=source_refs,
        brand_config=brand_config,
        brand_validation=brand_validation,
        platform=ctx.platform or "",
        article_type=ctx.article_type or "",
        reference_quality=reference_quality,
    )
    report["final_audit"] = {
        "ok": final_audit["ok"],
        "summary": final_audit["summary"],
        "counts": final_audit["counts"],
        "checks": {
            key: {
                "ok": value.get("ok"),
                "issue_count": value.get("issue_count"),
            }
            for key, value in final_audit["checks"].items()
        },
        "issues": final_audit["issues"],
    }
    for item in final_audit["issues"]:
        if item.get("severity") in ("critical", "major"):
            _add_warning_once(ctx, f"最终校验：{item.get('message')}")
    # 分项质量报告（8 项）：每项列出具体问题、原文位置与处理状态。
    quality_sections = build_quality_report_sections(
        content,
        audit=final_audit,
        claims=claim_report,
        fact_coverage=coverage,
        editorial_quality=editorial_quality,
        style_checks=style_checks,
        markdown_analysis=markdown_analysis,
        reference_quality=reference_quality,
        image_report=markdown_analysis.get("image_report"),
        article_type=ctx.article_type or "",
        platform=ctx.platform or "",
    )
    quality_section_summary = summarize_quality_sections(quality_sections)
    report["quality_sections"] = quality_sections
    report["quality_summary"] = quality_section_summary
    # 语义保护链路：汇总 style_polish / quality_revise / deai 的回归记录与段落回退，
    # 并把 final_validation 对最终落稿正文的语义复核作为最后一道防线。
    semantic_regression_log, semantic_repair_log = _collect_semantic_stage_logs(
        ctx.outputs,
        extra_regressions=final_semantic_regressions,
        extra_repairs=[],
    )
    report["semantic_protection"] = {
        "summary": (
            f"语义限定 Claim {semantic_qualification_summary['claims_total']} 条，"
            f"语义回归 {len(semantic_regression_log)} 条，"
            f"段落/句子回退 {len(semantic_repair_log)} 条，"
            f"最终校验未关闭 {len(final_semantic_regressions)} 条"
        ),
        "stage_log": semantic_regression_log,
        "repair_log": semantic_repair_log,
        "final_regressions": final_semantic_regressions,
        "qualification_summary": semantic_qualification_summary,
        "final_audit": final_semantic,
        "ok": not final_semantic_regressions,
    }
    for item in final_semantic_regressions[:6]:
        _add_warning_once(
            ctx,
            f"语义保护（最终校验）：{item.get('reason') or item.get('rule')}",
        )

    # 阶段级质量回归：汇总各阶段 before/after Claim 与问题变化，定位首次引入/重新引入。
    final_quality_trace = _quality_trace_for_ctx(
        ctx, "final_validation", pre_final_content, content
    )
    quality_traces = _collect_quality_traces(ctx.outputs, final_quality_trace)
    quality_regression = summarize_quality_regression(quality_traces)
    report["quality_regression"] = {
        "summary": quality_regression["summary"],
        "open_issues": quality_regression["open_issues"],
        "blocked_reverted_issues": quality_regression["blocked_reverted_issues"],
        "issues": quality_regression["issues"],
        "stages": quality_regression["stages"],
        "prompt_provenance": quality_regression["prompt_provenance"],
    }
    revise_issue_statuses = revise.get("issue_statuses") or []
    report["issue_statuses"] = {
        "stage": "quality_revise",
        "summary": revise.get("issue_status_summary") or {},
        "items": revise_issue_statuses,
    }
    for item in quality_regression["open_issues"][:8]:
        _add_warning_once(
            ctx,
            f"质量回归：{item['message']}（首次出现：{item['first_seen_stage']}"
            + (
                f"，重新引入：{','.join(item['reintroduced_stages'])}"
                if item.get("reintroduced_stages") else ""
            )
            + "）",
        )

    return {
        "content": content,
        "title": final_title,
        "word_count": report["word_count"],
        "checks": report,
        "markdown_validation": report["markdown"],
        "final_audit": report["final_audit"],
        "quality_sections": report["quality_sections"],
        "quality_summary": report["quality_summary"],
        "issue_statuses": report["issue_statuses"],
        "quality_review_score": review.get("score"),
        "quality_issues": review.get("issues", []),
        "warnings": list(ctx.warnings),
        "title_candidates": candidates,
        "understanding_summary": understanding.get("summary", ""),
        "source_references": source_refs,
        "fact_references": fact_refs,
        "reference_quality": reference_quality,
        "claim_references": claim_references,
        "markdown_reference_report": markdown_analysis.get("reference_report") or {},
        "fact_coverage": coverage,
        "claims": claim_report.get("claims", []),
        "semantic_qualification_summary": semantic_qualification_summary,
        "semantic_regressions": semantic_regression_log,
        "semantic_repairs": semantic_repair_log,
        "semantic_protection": report["semantic_protection"],
        "claim_coverage": report["claim_coverage"],
        "claim_report": {k: v for k, v in claim_report.items() if k != "claims"},
        "editorial_brief": brief,
        "repetition_report": repetition_report,
        "increment_report": increment_report,
        "editorial_quality_report": editorial_quality,
        "project_editorial": editorial_quality.get("project_editorial") or {},
        "deep_analysis_editorial": editorial_quality.get("deep_analysis_editorial") or {},
        "article_type_plan": ctx.article_type_plan or {
            "article_type": ctx.article_type,
            "source": ctx.article_type_source,
            "profile_snapshot": ctx.article_type_profile,
        },
        "style": style_checks,
        "narrative_plan": narrative_plan,
        "narrative_type": narrative_plan["narrative_type"],
        "narrative_label": narrative_plan["label"],
        "whole_article_report": whole_article_report,
        "author_voice": author_voice,
        "technical_review": tech_review,
        "claim_recheck": {
            "rerun": bool(claim_recheck.get("rerun")),
            "passed": claim_recheck.get("passed"),
            "regressions": claim_recheck.get("regressions", []),
            "introduced_numbers": claim_recheck.get("introduced_numbers", []),
            "introduced_risky_claims": claim_recheck.get("introduced_risky_claims", []),
        } if claim_recheck else {},
        "quality_regression": quality_regression,
        "quality_trace": final_quality_trace,
        "context_report": list(ctx.context_report),
        "material_source": {
            "source_id": ctx.source_id,
            "source_type": ctx.material.get("source_type", ""),
            "material_chars": len(ctx.material.get("material_text", "")),
        },
        "brand": {
            **_brand_report_summary(brand_report),
            "validation": brand_validation,
        },
    }


def _merge_references(primary: list[dict], extra: list[dict]) -> list[dict]:
    """合并原始来源与证据链参考来源：主来源在前，按规范化 URL + 文件路径去重并保持简洁。"""
    merged: list[dict] = []
    seen: dict[str, int] = {}
    for ref in [*(primary or []), *(extra or [])]:
        if not isinstance(ref, dict) or is_pseudo_source_item(ref):
            continue
        url = resolve_reference_url(ref)
        canonical = canonical_reference_url(url) or str(ref.get("url") or "")
        file_path = str(ref.get("file_path") or "").strip().lstrip("/")
        key = f"{canonical}|{file_path}"
        if key in seen:
            existing = merged[seen[key]]
            for field in (
                "source_type",
                "evidence_type",
                "file_path",
                "location",
                "line_start",
                "line_end",
                "commit_sha",
                "url",
                "branch",
            ):
                if not existing.get(field) and ref.get(field):
                    existing[field] = ref.get(field)
            existing_facts = list(existing.get("fact_ids") or [])
            for fact_id in ref.get("fact_ids") or []:
                if fact_id and fact_id not in existing_facts:
                    existing_facts.append(fact_id)
            if existing_facts:
                existing["fact_ids"] = existing_facts
            existing_positions = list(existing.get("line_positions") or [])
            seen_positions = {
                (pos.get("line_start"), pos.get("line_end"))
                for pos in existing_positions if isinstance(pos, dict)
            }
            for pos in ref.get("line_positions") or []:
                if not isinstance(pos, dict):
                    continue
                key_pos = (pos.get("line_start"), pos.get("line_end"))
                if key_pos not in seen_positions:
                    seen_positions.add(key_pos)
                    existing_positions.append(pos)
            if existing_positions:
                existing["line_positions"] = sorted(
                    existing_positions,
                    key=lambda pos: (pos.get("line_start") or 0, pos.get("line_end") or 0),
                )
            continue
        item = dict(ref)
        if url:
            item["url"] = url
        seen[key] = len(merged)
        merged.append(item)
    return merged[:8]


def _collect_source_references(ctx: GenerationContext) -> list[dict]:
    """汇总可引用的原始来源（URL/标题/来源类型），手工素材不产生引用。"""
    refs: list[dict] = []
    seen: set[str] = set()
    source_row = ctx.material.get("source_row") or {}
    if isinstance(source_row, dict):
        url = str(source_row.get("url") or "").strip()
        title = str(source_row.get("title") or "").strip()
        candidate = {
            "title": title or url,
            "url": url,
            "source_id": str(source_row.get("id") or ctx.source_id or ""),
            "source_type": str(source_row.get("source_type") or ""),
        }
        if url and url not in seen and not is_pseudo_source_item(candidate):
            seen.add(url)
            refs.append(candidate)
    # 合并多来源时 runner 会把 primary 的 url 保留在 source_row；补充 source_ids 文本里的标题线索
    for item in (ctx.output("fact_extraction").get("facts") or []):
        ref = str(item.get("source_ref") or "").strip()
        if ref.startswith(("http://", "https://")) and ref not in seen:
            seen.add(ref)
            refs.append({"title": ref, "url": ref, "source_id": "", "source_type": ""})
    return refs[:8]


# 阶段注册表：key -> 函数
STAGE_FUNCTIONS: dict[str, Callable[[GenerationContext, StageDeps], Awaitable[dict]]] = {
    "source_analysis": stage_source_analysis,
    "understand": stage_understand,
    "article_type_selection": stage_article_type_selection,
    "source_research": stage_source_research,
    "fact_extraction": stage_fact_extraction,
    "angle_selection": stage_angle_selection,
    "editorial_brief": stage_editorial_brief,
    "outline": stage_outline,
    "outline_review": stage_outline_review,
    "targeted_research": stage_targeted_research,
    "writing": stage_writing,
    "article_assembly": stage_article_assembly,
    "style_polish": stage_style_polish,
    "title_generation": stage_title_generation,
    "quality_review": stage_quality_review,
    "editorial_quality_review": stage_editorial_quality_review,
    "quality_revise": stage_quality_revise,
    "deai": stage_deai,
    "technical_review": stage_technical_review,
    "final_validation": stage_final_validation,
}
