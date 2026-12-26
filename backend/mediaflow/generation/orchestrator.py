"""生成编排器：按固定阶段序列执行，短事务持久化，失败可定位可重试。"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import MediaflowError
from mediaflow.db.base import utcnow
from mediaflow.generation.context import PipelineState, build_input_view
from mediaflow.generation.contracts import (
    Stage,
    StageFailure,
    StageWarning,
    failure_category,
)
from mediaflow.generation.models import (
    JOB_CANCELLED,
    JOB_FAILED,
    JOB_RUNNING,
    JOB_SUCCEEDED,
    STAGE_CANCELLED,
    STAGE_FAILED,
    STAGE_RETRYING,
    STAGE_RUNNING,
    STAGE_SUCCEEDED_WITH_WARNINGS,
    STAGE_SUCCESS,
    GenerationJob,
    GenerationStageRun,
)
from mediaflow.generation.profiles import (
    SETTING_AUTHOR_PROFILE,
    SETTING_PLATFORM_PROFILES,
    author_profile_has_content,
    merge_author_profile,
    platform_profile_for,
    profile_from_settings,
)
from mediaflow.generation.prompt_store import PromptStore
from mediaflow.generation.runtime import GenerationRuntime
from mediaflow.generation.schemas import (
    ArticleOutline,
    FinalArticle,
    QualityReport,
    RevisionReport,
    TaskConfig,
    TitleSet,
)
from mediaflow.generation.sources import load_material_collection
from mediaflow.generation.stages import build_stages
from mediaflow.generation.style_resolver import resolve_style
from mediaflow.generation.text import content_hash, count_words
from mediaflow.generation.titles import resolve_title_candidate
from mediaflow.markdown.normalizer import normalize_markdown
from mediaflow.services.settings_service import SETTING_AI, SettingsService
from mediaflow.tasks.context import TaskCancelledError

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str, str], Awaitable[None]]
RuntimeFactory = Callable[[GenerationJob, Stage], Any]


class GenerationCancelled(Exception):
    """内部信号：任务被用户取消。"""


class GenerationOrchestrator:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings_service: SettingsService | None = None,
        prompt_store: PromptStore | None = None,
        runtime_factory: RuntimeFactory | None = None,
    ):
        self._factory = session_factory
        self._settings = settings_service or SettingsService(session_factory)
        self._prompts = prompt_store or PromptStore(session_factory)
        self._runtime_factory = runtime_factory

    # ---- 公开入口 ----

    async def execute(
        self,
        job_id: str,
        *,
        check_cancel: Callable[[], None] | None = None,
        progress: ProgressCallback | None = None,
        force_from: str | None = None,
    ) -> str:
        job = await self._load_job(job_id)
        if job is None:
            raise MediaflowError(f"生成任务不存在: {job_id}")
        if job.status == JOB_SUCCEEDED and not force_from:
            return JOB_SUCCEEDED

        stages = build_stages()
        try:
            state = PipelineState.from_artifacts(job.artifacts)
        except MediaflowError as exc:
            await self._fail_job(job_id, "invalid_artifacts", exc.message)
            return JOB_FAILED

        if state.task_config is not None and (
            state.author_profile is None
            or state.platform_profile is None
            or state.style_resolution is None
        ):
            await self._resolve_profiles(state)

        # 强制从某阶段重跑：清理该阶段及后续产物，保留前置阶段
        if force_from:
            stage_keys = [stage.key for stage in stages]
            if force_from not in stage_keys:
                await self._fail_job(job_id, "unknown_stage", f"未知阶段: {force_from}")
                return JOB_FAILED
            start_index = stage_keys.index(force_from)
            for stage_key in stage_keys[start_index:]:
                self._clear_stage_artifact(state, stage_key)

        await self._mark_job_running(job_id)
        current_job = job
        try:
            for stage in stages:
                if check_cancel is not None:
                    check_cancel()
                if self._has_stage_output(state, stage):
                    continue
                if progress is not None:
                    await progress(stage.key, f"开始执行：{stage.label}")
                outcome = await self._run_stage(job_id, current_job, stage, state, check_cancel)
                if outcome == STAGE_FAILED:
                    return JOB_FAILED
                if outcome == STAGE_CANCELLED:
                    return JOB_CANCELLED
                current_job = await self._load_job(job_id) or current_job
                if stage.key == "title_finalization":
                    await self._derive_final_article(job_id, state)
                    current_job = await self._load_job(job_id) or current_job
                if progress is not None:
                    await progress(stage.key, f"完成：{stage.label}")
        except TaskCancelledError:
            await self._cancel_job(job_id)
            return JOB_CANCELLED
        except asyncio.CancelledError:
            await self._cancel_job(job_id)
            raise
        except GenerationCancelled:
            await self._cancel_job(job_id)
            return JOB_CANCELLED
        await self._mark_job_succeeded(job_id)
        return JOB_SUCCEEDED

    # ---- 单阶段执行 ----

    async def _run_stage(
        self,
        job_id: str,
        job: GenerationJob,
        stage: Stage,
        state: PipelineState,
        check_cancel: Callable[[], None] | None,
    ) -> str:
        try:
            view = build_input_view(
                state, stage.reads, getattr(stage, "optional_reads", ())
            )
        except MediaflowError as exc:
            await self._record_stage_failure(
                job_id, stage, 1, "missing_input", exc.message, None, category="input"
            )
            await self._fail_job(job_id, "missing_input", f"阶段 {stage.key}: {exc.message}")
            return STAGE_FAILED

        attempt = await self._next_attempt(job_id, stage.key)
        started_at = utcnow()
        started = time.perf_counter()
        await self._create_stage_row(job_id, stage, attempt, started_at, view.snapshot())
        runtime = self._build_runtime(job, stage)
        try:
            output = await stage.run(view, runtime)
            if isinstance(output, dict):
                output = stage.output_model.model_validate(output)
            if not isinstance(output, stage.output_model):
                raise PydanticValidationError.from_exception_data(
                    stage.output_model.__name__,
                    [
                        {
                            "type": "is_instance_of",
                            "loc": ("output",),
                            "input": output,
                            "ctx": {"class": stage.output_model.__name__},
                        }
                    ],
                )
        except TaskCancelledError:
            await self._finish_stage_cancelled(job_id, stage, attempt)
            raise
        except asyncio.CancelledError:
            await self._finish_stage_cancelled(job_id, stage, attempt)
            raise
        except StageFailure as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            await self._record_stage_failure(
                job_id,
                stage,
                attempt,
                exc.code,
                exc.message,
                runtime.calls,
                duration_ms,
                category=exc.category.value,
                retryable=exc.retryable,
            )
            await self._fail_job(job_id, exc.code, f"[{stage.key}] {exc.message}")
            return STAGE_FAILED
        except PydanticValidationError as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            message = f"阶段输出不符合 Schema：{exc}"
            await self._record_stage_failure(
                job_id,
                stage,
                attempt,
                "invalid_stage_output",
                message,
                runtime.calls,
                duration_ms,
                category="schema",
            )
            await self._fail_job(job_id, "invalid_stage_output", f"[{stage.key}] {message}")
            return STAGE_FAILED
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.perf_counter() - started) * 1000)
            logger.exception("阶段执行异常 job=%s stage=%s", job_id, stage.key)
            await self._record_stage_failure(
                job_id,
                stage,
                attempt,
                "stage_exception",
                str(exc),
                runtime.calls,
                duration_ms,
                category="internal",
            )
            await self._fail_job(job_id, "stage_exception", f"[{stage.key}] {exc}")
            return STAGE_FAILED

        if check_cancel is not None:
            check_cancel()
        duration_ms = int((time.perf_counter() - started) * 1000)
        warnings = self._assess_stage(stage, output)
        state.apply(stage.key, output)
        if stage.key == "task_config":
            await self._resolve_profiles(state)
        artifacts = state.model_dump_for_storage()
        await self._finish_stage_success(
            job_id, stage, attempt, output, runtime.calls, duration_ms, artifacts, warnings
        )
        return STAGE_SUCCEEDED_WITH_WARNINGS if warnings else STAGE_SUCCESS

    @staticmethod
    def _assess_stage(stage: Stage, output: Any) -> list[StageWarning]:
        """质量评估失败不能反过来伪造阶段成功或吞掉产物，只记录评估异常。"""
        try:
            return stage.assess(output)
        except Exception as exc:  # noqa: BLE001
            logger.warning("阶段质量评估异常 stage=%s: %s", stage.key, exc)
            return [
                StageWarning(
                    code="quality_assessment_error",
                    message=f"阶段质量评估异常：{exc}",
                    severity="warning",
                )
            ]

    # ---- 作者档案 / 平台规则解析（配置派生，非 AI 阶段） ----

    async def _resolve_profiles(self, state: PipelineState) -> None:
        config: TaskConfig = state.task_config
        raw_author = await self._settings.get(SETTING_AUTHOR_PROFILE)
        raw_platforms = await self._settings.get(SETTING_PLATFORM_PROFILES)
        profile = profile_from_settings(
            raw_author if isinstance(raw_author, dict) else None
        )
        if author_profile_has_content(config.author_profile):
            profile = merge_author_profile(profile, config.author_profile)
        # 显式 tone 由 StyleResolution 按优先级裁决并诊断，不在解析前静默覆盖作者档案
        platform_profile = platform_profile_for(
            config.platform,
            raw_platforms if isinstance(raw_platforms, dict) else None,
        )
        learned_rules: list[Any] = []
        try:
            from mediaflow.services.style_learning_service import StyleLearningService

            service = StyleLearningService(self._factory)
            learned_rules = list(await service.approved_rule_texts())
            learned_rules.extend(
                await service.learned_rule_context(
                    article_type=config.article_type.value,
                    platform=config.platform,
                )
            )
        except Exception:  # noqa: BLE001 范文/学习规则表缺失或不可读不阻断生成
            learned_rules = []
        resolution = resolve_style(
            config,
            profile,
            platform_profile,
            article_type=config.article_type,
            learned_rules=learned_rules,
        )
        state.author_profile = profile
        state.platform_profile = platform_profile
        state.style_resolution = resolution

    # ---- 最终文章派生 ----

    @staticmethod
    def _apply_fixed_brand(content: str, state: PipelineState) -> str:
        from mediaflow.generation.text import apply_fixed_brand

        return apply_fixed_brand(content, state.author_profile)

    async def _derive_final_article(self, job_id: str, state: PipelineState) -> None:
        report: QualityReport = state.validation_report
        revision: RevisionReport = state.revision_report
        outline: ArticleOutline | None = state.article_outline
        title_set: TitleSet | None = state.title_set
        fallback_title = (
            (outline.working_title or outline.title)
            if outline is not None
            else revision.title
        )
        from mediaflow.generation.writing_profiles import resolve_writing_profile as _profile

        is_quick_take = (
            state.task_config is not None and _profile(state.task_config).key == "quick_take"
        )
        if is_quick_take and (revision.title or "").strip():
            selected_title, candidate_id = revision.title.strip(), ""
        else:
            selected_title, candidate_id = resolve_title_candidate(
                title_set, fallback_title or revision.title or "未命名文章"
            )
        title = selected_title or "未命名文章"
        evidence_ids: list[str] = []
        if outline is not None:
            for section in outline.sections:
                for evidence_id in section.evidence_ids:
                    if evidence_id not in evidence_ids:
                        evidence_ids.append(evidence_id)
        from mediaflow.generation.stages.images import insert_planned_images
        from mediaflow.generation.stages.writing import _normalize_quick_take
        from mediaflow.generation.tech_terms import collect_tech_terms, wrap_document_terms
        from mediaflow.generation.text import brand_report
        from mediaflow.generation.writing_profiles import resolve_writing_profile

        base_content = report.revised_content or revision.content
        if (
            state.task_config is not None
            and resolve_writing_profile(state.task_config).key == "quick_take"
        ):
            # 终稿最后一道确定性保险：质量修复可能再塞回重复段落或来源开头
            base_content = _normalize_quick_take(base_content)
        # 统一落稿前的确定性术语包裹：项目名/竞品名/技术栈一律行内代码，标题保持裸名
        base_content = wrap_document_terms(
            base_content, terms=collect_tech_terms(state)
        )
        with_images = insert_planned_images(base_content, state.image_plan)
        branded = self._apply_fixed_brand(with_images, state)
        content = normalize_markdown(branded).normalized
        state.brand_report = brand_report(content, state.author_profile)
        article = FinalArticle(
            title=title,
            content=content,
            word_count=count_words(content),
            gate_status=report.status,
            evidence_used=evidence_ids,
            content_hash=content_hash(content),
            title_candidate_id=candidate_id,
        )
        state.final_article = article
        artifacts = state.model_dump_for_storage()
        if state.brand_report:
            artifacts["brand"] = state.brand_report
        async with self._factory() as session:
            row = await session.get(GenerationJob, job_id)
            if row is not None:
                row.artifacts = artifacts
                row.updated_at = utcnow()
                await session.commit()

    # ---- 运行时构造 ----

    def _build_runtime(self, job: GenerationJob, stage: Stage) -> Any:
        if self._runtime_factory is not None:
            return self._runtime_factory(job, stage)
        return self._default_runtime(job)

    def _default_runtime(self, job: GenerationJob) -> Any:
        async def _source_loader(task_config: TaskConfig) -> Any:
            return await load_material_collection(self._factory, task_config)

        async def _article_writer(
            existing_article_id: str | None,
            final_article: FinalArticle,
            task_config: TaskConfig,
            report: QualityReport,
        ) -> str:
            from mediaflow.services.article_service import ArticleService

            return await ArticleService(self._factory).persist_generated_article(
                article_id=existing_article_id or task_config.article_id or job.article_id,
                job_id=job.id,
                title=final_article.title,
                content=final_article.content,
                source_ids=list(task_config.source_ids),
                article_type=task_config.article_type.value,
                platform=task_config.platform,
                gate_status=report.status,
                note=f"生成任务 {job.id[:8]}（门禁 {report.status}）",
            )

        return _DeferredRuntime(
            self._settings, self._prompts, job, _source_loader, _article_writer
        )

    # ---- 持久化辅助 ----

    def _clear_stage_artifact(self, state: PipelineState, stage_key: str) -> None:
        field = PipelineState.field_for_stage(stage_key)
        setattr(state, field, None)
        if stage_key in ("final_quality_gate", "title_finalization", "publishing"):
            state.final_article = None

    def _has_stage_output(self, state: PipelineState, stage: Stage) -> bool:
        field = PipelineState.field_for_stage(stage.key)
        return getattr(state, field, None) is not None

    async def _load_job(self, job_id: str) -> GenerationJob | None:
        async with self._factory() as session:
            return await session.get(GenerationJob, job_id)

    async def _next_attempt(self, job_id: str, stage_key: str) -> int:
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(GenerationStageRun.attempt).where(
                        GenerationStageRun.job_id == job_id,
                        GenerationStageRun.stage_key == stage_key,
                    )
                )
            ).scalars().all()
            return (max(rows) + 1) if rows else 1

    async def _create_stage_row(
        self,
        job_id: str,
        stage: Stage,
        attempt: int,
        started_at,
        input_snapshot: dict[str, Any],
    ) -> None:
        async with self._factory() as session:
            row = GenerationStageRun(
                job_id=job_id,
                stage_key=stage.key,
                attempt=attempt,
                status=STAGE_RETRYING if attempt > 1 else STAGE_RUNNING,
                input_snapshot=input_snapshot,
                started_at=started_at,
            )
            session.add(row)
            job = await session.get(GenerationJob, job_id)
            if job is not None:
                job.current_stage = stage.key
                job.updated_at = utcnow()
            await session.commit()

    async def _finish_stage_success(
        self,
        job_id: str,
        stage: Stage,
        attempt: int,
        output: Any,
        calls: list[Any],
        duration_ms: int,
        artifacts: dict[str, Any],
        warnings: list[StageWarning] | None = None,
    ) -> None:
        warnings = warnings or []
        traces = [call.to_trace() for call in calls]
        trace_payload: dict[str, Any] = {"calls": traces}
        if warnings:
            trace_payload["warnings"] = [item.to_dict() for item in warnings]
            trace_payload["outcome"] = STAGE_SUCCEEDED_WITH_WARNINGS
        first = calls[0] if calls else None
        input_tokens = sum(int(call.input_tokens or 0) for call in calls)
        output_tokens = sum(int(call.output_tokens or 0) for call in calls)
        async with self._factory() as session:
            row = (
                await session.execute(
                    select(GenerationStageRun).where(
                        GenerationStageRun.job_id == job_id,
                        GenerationStageRun.stage_key == stage.key,
                        GenerationStageRun.attempt == attempt,
                    )
                )
            ).scalars().first()
            if row is not None:
                row.status = (
                    STAGE_SUCCEEDED_WITH_WARNINGS if warnings else STAGE_SUCCESS
                )
                row.output = output.model_dump(mode="json")
                row.trace = trace_payload
                row.finished_at = utcnow()
                row.duration_ms = duration_ms
                row.input_tokens = input_tokens
                row.output_tokens = output_tokens
                if first is not None:
                    row.model = first.model
                    row.provider_name = first.provider
                    row.prompt_key = first.prompt_key
                    row.prompt_version = first.prompt_version
                    row.prompt_hash = first.prompt_hash
            job = await session.get(GenerationJob, job_id)
            if job is not None:
                job.artifacts = artifacts
                job.current_stage = stage.key
                job.total_input_tokens = int(job.total_input_tokens or 0) + input_tokens
                job.total_output_tokens = int(job.total_output_tokens or 0) + output_tokens
                job.total_duration_ms = int(job.total_duration_ms or 0) + duration_ms
                if first is not None:
                    job.model = first.model or job.model
                    job.provider_name = first.provider or job.provider_name
                job.updated_at = utcnow()
            await session.commit()

    async def _record_stage_failure(
        self,
        job_id: str,
        stage: Stage,
        attempt: int,
        code: str,
        message: str,
        calls: list[Any] | None,
        duration_ms: int | None = None,
        *,
        category: str = "",
        retryable: bool = True,
    ) -> None:
        call_list = calls or []
        traces = [call.to_trace() for call in call_list]
        first = call_list[0] if call_list else None
        failure_category_name = category or failure_category(code).value
        disposition = stage.failure_disposition if retryable else "manual_fix"
        async with self._factory() as session:
            row = (
                await session.execute(
                    select(GenerationStageRun).where(
                        GenerationStageRun.job_id == job_id,
                        GenerationStageRun.stage_key == stage.key,
                        GenerationStageRun.attempt == attempt,
                    )
                )
            ).scalars().first()
            if row is not None:
                row.status = STAGE_FAILED
                row.error_code = code
                row.error_message = message
                row.trace = {
                    "calls": traces,
                    "failure": {
                        "code": code,
                        "category": failure_category_name,
                        "retryable": retryable,
                        "disposition": disposition,
                        "stage_key": stage.key,
                    },
                }
                row.finished_at = utcnow()
                row.duration_ms = duration_ms
                row.input_tokens = sum(int(call.input_tokens or 0) for call in call_list) or None
                row.output_tokens = sum(int(call.output_tokens or 0) for call in call_list) or None
                if first is not None:
                    row.model = first.model
                    row.provider_name = first.provider
                    row.prompt_key = first.prompt_key
                    row.prompt_version = first.prompt_version
                    row.prompt_hash = first.prompt_hash
            await session.commit()

    async def _finish_stage_cancelled(self, job_id: str, stage: Stage, attempt: int) -> None:
        async with self._factory() as session:
            row = (
                await session.execute(
                    select(GenerationStageRun).where(
                        GenerationStageRun.job_id == job_id,
                        GenerationStageRun.stage_key == stage.key,
                        GenerationStageRun.attempt == attempt,
                    )
                )
            ).scalars().first()
            if row is not None:
                row.status = STAGE_CANCELLED
                row.finished_at = utcnow()
                row.error_code = "cancelled"
                row.error_message = "任务已取消"
            await session.commit()

    async def _mark_job_running(self, job_id: str) -> None:
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                return
            job.status = JOB_RUNNING
            job.error_code = ""
            job.error_message = None
            job.updated_at = utcnow()
            await session.commit()

    async def _mark_job_succeeded(self, job_id: str) -> None:
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                return
            job.status = JOB_SUCCEEDED
            job.error_code = ""
            job.error_message = None
            job.updated_at = utcnow()
            await session.commit()

    async def _fail_job(self, job_id: str, code: str, message: str) -> None:
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                return
            job.status = JOB_FAILED
            job.error_code = code
            job.error_message = message
            job.updated_at = utcnow()
            await session.commit()

    async def _cancel_job(self, job_id: str) -> None:
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                return
            job.status = JOB_CANCELLED
            job.error_code = "cancelled"
            job.error_message = "任务已取消"
            job.updated_at = utcnow()
            await session.commit()


class _DeferredRuntime:
    """延迟构造 Provider，保证测试/设置修改在阶段执行时生效，并统一追踪 calls。"""

    def __init__(self, settings, prompts, job, source_loader, article_writer):
        self._settings = settings
        self._prompts = prompts
        self._job = job
        self._source_loader = source_loader
        self._article_writer = article_writer
        self.calls = []
        self.config_payload = job.config or {}
        self.job_id = job.id
        self._inner: GenerationRuntime | None = None

    async def _ensure(self) -> GenerationRuntime:
        if self._inner is None:
            ai_config = await self._settings.get(SETTING_AI)
            provider = build_provider(ai_config)
            model_override = str(self.config_payload.get("model") or "").strip()
            if model_override and hasattr(provider, "_model"):
                provider._model = model_override
            self._inner = GenerationRuntime(
                provider,
                self._prompts,
                config_payload=self.config_payload,
                job_id=self.job_id,
                source_loader=self._source_loader,
                article_writer=self._article_writer,
            )
        return self._inner

    async def complete_json(self, prompt_key: str, variables: dict[str, Any]):
        inner = await self._ensure()
        try:
            return await inner.complete_json(prompt_key, variables)
        finally:
            self.calls = inner.calls

    async def complete_text(self, prompt_key: str, variables: dict[str, Any]):
        inner = await self._ensure()
        try:
            return await inner.complete_text(prompt_key, variables)
        finally:
            self.calls = inner.calls

    async def collect_sources(self, task_config: TaskConfig) -> Any:
        return await self._source_loader(task_config)

    async def persist_article(self, existing_article_id, final_article, task_config, report) -> str:
        return await self._article_writer(existing_article_id, final_article, task_config, report)

    def record(self, **kwargs: Any) -> None:
        _ = kwargs
