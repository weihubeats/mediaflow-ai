"""生成任务服务：创建/查询/取消/重试/重新生产 16 阶段生成任务。

所有方法使用独立短事务；AI 调用发生在 Worker 内的 GenerationOrchestrator，
不在任何数据库事务中执行。
"""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import (
    ExternalServiceError,
    InvalidStateError,
    NotFoundError,
    ValidationError,
)
from mediaflow.db.base import utcnow
from mediaflow.generation.article_types import (
    DEFAULT_ARTICLE_TYPE,
    article_type_catalog,
    default_words_for,
    resolve_article_type,
)
from mediaflow.generation.contracts import is_retryable_failure
from mediaflow.generation.creation import (
    REGEN_MODE_INHERIT,
    REGEN_MODE_RECONFIGURE,
    REGEN_MODES,
    CreationTemplateService,
    build_config_diff,
    build_defaults_snapshot,
    build_preflight,
    extract_user_overrides,
    make_config_snapshot,
    task_config_public,
)
from mediaflow.generation.models import (
    JOB_CANCELLED,
    JOB_FAILED,
    JOB_PENDING,
    JOB_RUNNING,
    JOB_SUCCEEDED,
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
    author_profile_from_partial,
    author_profile_has_content,
    merge_author_profile,
    profile_from_settings,
)
from mediaflow.generation.schemas import (
    STAGE_SEQUENCE,
    AnglePlan,
    ArticleOutline,
    AuthorProfile,
    EditorialBrief,
    EvidenceStore,
    FactualQualityReport,
    PlatformProfile,
    QualityReport,
    RevisionReport,
    StructuralQualityReport,
    TaskConfig,
    TitleSet,
)
from mediaflow.generation.stages import stage_catalog
from mediaflow.services.settings_service import SettingsService
from mediaflow.tasks.context import TaskCancelledError
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

DEFAULT_MODEL_PARAMETERS: dict[str, Any] = {
    "max_tokens": 8192,
    "temperature": 0.4,
    "disable_thinking": False,
}


def normalize_model_parameters(raw: Any) -> dict[str, Any]:
    """规范化 A/B 可固定的模型参数；仅接受真正传给 Provider 的参数。"""
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise ValidationError("model_parameters 必须是对象")
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "max_tokens":
            try:
                number = int(value)
            except (TypeError, ValueError) as exc:
                raise ValidationError("model_parameters.max_tokens 必须是整数") from exc
            if number < 1 or number > 32768:
                raise ValidationError("model_parameters.max_tokens 必须在 1-32768 之间")
            out[key] = number
        elif key == "temperature":
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValidationError("model_parameters.temperature 必须是数字") from exc
            if number < 0 or number > 2:
                raise ValidationError("model_parameters.temperature 必须在 0-2 之间")
            out[key] = number
        elif key == "disable_thinking":
            if not isinstance(value, bool):
                raise ValidationError("model_parameters.disable_thinking 必须是布尔值")
            out[key] = value
        else:
            raise ValidationError(
                f"不支持的 model_parameters 字段: {key}（支持 max_tokens/temperature/disable_thinking）"
            )
    return out


def normalize_prompt_overrides(raw: Any) -> dict[str, Any]:
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise ValidationError("prompt_overrides 必须是对象")
    out: dict[str, Any] = {}
    for key, value in raw.items():
        name = str(key or "").strip()
        if not name.startswith("gen_"):
            raise ValidationError(f"prompt_overrides 只支持 gen_* Prompt: {name}")
        if isinstance(value, str):
            if value.strip():
                out[name] = value
        elif isinstance(value, dict):
            content = value.get("content")
            if not isinstance(content, str) or not content.strip():
                raise ValidationError(f"prompt_overrides[{name}] 必须包含非空 content")
            out[name] = dict(value)
        else:
            raise ValidationError(f"prompt_overrides[{name}] 必须是字符串或对象")
    return out

TASK_TYPE_GENERATION = "generation_run"


def _iso(value) -> str | None:  # noqa: ANN001
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _optional_words(value: Any) -> int:
    """字数上下限：缺省/非法值都按 0（未设置）处理，不引入额外配置体系。"""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return parsed if 0 <= parsed <= 20000 else 0


def build_task_config(body: dict[str, Any] | None) -> TaskConfig:
    """把 API 请求体规范化为强类型 TaskConfig；非法字段直接拒绝。"""
    data = dict(body or {})
    try:
        article_type = resolve_article_type(str(data.get("article_type") or ""))
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    raw_source_ids = data.get("source_ids")
    if not isinstance(raw_source_ids, list):
        raw_source_ids = [data.get("source_id")] if data.get("source_id") else []
    source_ids: list[str] = []
    for item in raw_source_ids:
        sid = str(item or "").strip()
        if sid and sid not in source_ids:
            source_ids.append(sid)

    article_id = str(data.get("article_id") or "").strip() or None
    manual_text = str(data.get("manual_text") or "").strip()
    manual_title = str(data.get("manual_title") or "").strip()
    if not source_ids and article_id is None and not manual_text:
        raise ValidationError("必须提供 source_ids、article_id 或 manual_text 之一作为素材")

    target_words_raw = data.get("target_words")
    if target_words_raw in (None, "", 0):
        target_words = int(default_words_for(article_type))
    else:
        try:
            target_words = int(target_words_raw)
        except (TypeError, ValueError) as exc:
            raise ValidationError("target_words 必须是 300-20000 之间的整数") from exc

    raw_profile = data.get("author_profile")
    if isinstance(raw_profile, bool):
        from mediaflow.generation.schemas import AuthorProfile

        author_profile = AuthorProfile(enabled=raw_profile)
    elif isinstance(raw_profile, dict):
        author_profile = author_profile_from_partial(raw_profile) or AuthorProfile()
    elif isinstance(raw_profile, str):
        from mediaflow.generation.schemas import AuthorProfile

        author_profile = AuthorProfile(name=raw_profile.strip())
    elif raw_profile in (None, ""):
        from mediaflow.generation.schemas import AuthorProfile

        author_profile = AuthorProfile()
    else:
        raise ValidationError("author_profile 必须是对象、字符串或布尔值")

    platform = str(data.get("platform") or "wechat").strip() or "wechat"
    model = str(data.get("model") or "").strip()[:100]
    payload = {
        "source_ids": source_ids,
        "article_id": article_id,
        "manual_title": manual_title,
        "manual_text": manual_text,
        "platform": platform,
        "article_type": article_type.value,
        "target_audience": str(data.get("target_audience") or "").strip(),
        "content_goal": str(data.get("content_goal") or "").strip(),
        "target_words": target_words,
        "word_mode": str(data.get("word_mode") or "").strip().lower(),
        "word_min": _optional_words(data.get("word_min")),
        "word_max": _optional_words(data.get("word_max")),
        "tone": str(data.get("tone") or "").strip(),
        "writing_profile": str(data.get("writing_profile") or "").strip().lower(),
        "reference_policy": str(data.get("reference_policy") or "auto").strip().lower(),
        "author_profile": author_profile,
        "custom_instruction": str(data.get("custom_instruction") or "").strip(),
        "model": model,
        "model_parameters": normalize_model_parameters(data.get("model_parameters")),
        "prompt_overrides": normalize_prompt_overrides(data.get("prompt_overrides")),
    }
    try:
        return TaskConfig.model_validate(payload)
    except PydanticValidationError as exc:
        raise ValidationError(f"生成任务配置不合法：{exc}") from exc


def serialize_stage_run(row: GenerationStageRun) -> dict[str, Any]:
    return {
        "id": row.id,
        "job_id": row.job_id,
        "stage_key": row.stage_key,
        "attempt": row.attempt,
        "status": row.status,
        "model": row.model,
        "provider_name": row.provider_name,
        "prompt_key": row.prompt_key,
        "prompt_version": row.prompt_version,
        "prompt_hash": row.prompt_hash,
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "duration_ms": row.duration_ms,
        "input_snapshot": row.input_snapshot,
        "output": row.output,
        "trace": row.trace,
        "error_code": row.error_code,
        "error_message": row.error_message,
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
    }


def serialize_job(job: GenerationJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "article_id": job.article_id,
        "task_id": job.task_id,
        "status": job.status,
        "current_stage": job.current_stage,
        "article_type": job.article_type,
        "platform": job.platform,
        "target_words": job.target_words,
        "target_audience": str((job.config or {}).get("target_audience") or ""),
        "content_goal": str((job.config or {}).get("content_goal") or ""),
        "tone": str((job.config or {}).get("tone") or ""),
        "source_ids": list(job.source_ids or []),
        "config": dict(job.config or {}),
        "config_snapshot": dict(job.config_snapshot or {}),
        "custom_instruction": job.custom_instruction,
        "model": job.model,
        "provider_name": job.provider_name,
        "total_input_tokens": job.total_input_tokens,
        "total_output_tokens": job.total_output_tokens,
        "total_duration_ms": job.total_duration_ms,
        "retry_count": job.retry_count,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "created_at": _iso(job.created_at),
        "updated_at": _iso(job.updated_at),
    }


class GenerationService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        task_service: TaskService,
        settings_service: SettingsService | None = None,
    ):
        self._factory = session_factory
        self._tasks = task_service
        self._settings = settings_service or SettingsService(session_factory)

    async def _resolve_config_profile(self, config: TaskConfig) -> TaskConfig:
        """把请求配置与设置页作者档案合并为不可变配置快照。"""
        raw_author = await self._settings.get(SETTING_AUTHOR_PROFILE)
        base = profile_from_settings(raw_author if isinstance(raw_author, dict) else None)
        profile = (
            merge_author_profile(base, config.author_profile)
            if author_profile_has_content(config.author_profile)
            else base
        )
        merged_config = config.model_copy(update={"author_profile": profile})
        from mediaflow.generation.writing_profiles import apply_writing_profile

        return apply_writing_profile(merged_config)

    # ---- 创建 ----

    async def create_job(
        self,
        body: dict[str, Any] | None,
        *,
        task_service: TaskService | None = None,
    ) -> dict[str, Any]:
        raw_body = dict(body or {})
        template = None
        template_id = str(raw_body.get("template_id") or "").strip()
        effective_input = dict(raw_body)
        if template_id:
            template = await CreationTemplateService(self._factory).get_template(template_id)
            template_config = dict(template.get("config") or {})
            explicit_author = raw_body.get("author_profile")
            merged = {**template_config, **raw_body}
            if isinstance(explicit_author, dict) and isinstance(
                template_config.get("author_profile"), dict
            ):
                merged["author_profile"] = {
                    **template_config["author_profile"],
                    **explicit_author,
                }
            effective_input = merged
        config = await self._resolve_config_profile(build_task_config(effective_input))
        preflight = await self._build_preflight(config)
        defaults = await build_defaults_snapshot(config, settings_service=self._settings)
        snapshot = make_config_snapshot(
            mode="create",
            submitted=raw_body,
            defaults=defaults,
            user_overrides=extract_user_overrides(raw_body),
            effective=config,
            preflight=preflight,
            template=template,
            template_values=dict(template.get("config") or {}) if template else None,
        )
        # 创建阶段也可能有模板；模板来源与提交值都写入快照
        snapshot["template_id"] = template_id or None
        return await self._persist_new_job(config, snapshot, tasks=task_service or self._tasks)

    async def _build_preflight(
        self,
        config: TaskConfig,
        *,
        old_job: dict[str, Any] | None = None,
        template: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from mediaflow.generation.prompt_store import PromptStore

        return await build_preflight(
            config,
            settings_service=self._settings,
            prompt_store=PromptStore(self._factory),
            old_job=old_job,
            template=template,
            session_factory=self._factory,
        )

    async def _persist_new_job(
        self,
        config: TaskConfig,
        snapshot: dict[str, Any],
        *,
        tasks: TaskService,
    ) -> dict[str, Any]:
        if config.article_id:
            await self._ensure_no_active_job(config.article_id)

        async with self._factory() as session:
            job = GenerationJob(
                article_id=config.article_id,
                status=JOB_PENDING,
                current_stage="",
                article_type=config.article_type.value,
                platform=config.platform,
                target_words=config.target_words,
                source_ids=list(config.source_ids),
                config=config.model_dump(mode="json"),
                config_snapshot=snapshot,
                artifacts={},
                custom_instruction=config.custom_instruction,
            )
            session.add(job)
            await session.commit()
            job_id = job.id

        task = await tasks.create(
            TASK_TYPE_GENERATION,
            {"job_id": job_id},
            timeout_seconds=1800,
            max_attempts=3,
        )
        async with self._factory() as session:
            row = await session.get(GenerationJob, job_id)
            if row is not None:
                row.task_id = task.id
                row.updated_at = utcnow()
                await session.commit()
        return {"job": await self.get_job(job_id), "task_id": task.id}

    async def _ensure_no_active_job(self, article_id: str) -> None:
        async with self._factory() as session:
            active = (
                await session.execute(
                    select(GenerationJob.id).where(
                        GenerationJob.article_id == article_id,
                        GenerationJob.status.in_([JOB_PENDING, JOB_RUNNING]),
                    )
                )
            ).scalars().all()
        if active:
            raise InvalidStateError(
                "该文章已有正在生成或排队中的任务，请等待完成或先取消后再重新生成",
                code="generation_in_progress",
            )

    # ---- 查询 ----

    async def get_job(self, job_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                raise NotFoundError(f"生成任务不存在: {job_id}")
            rows = (
                await session.execute(
                    select(GenerationStageRun)
                    .where(GenerationStageRun.job_id == job_id)
                    .order_by(GenerationStageRun.started_at.asc(), GenerationStageRun.attempt.asc())
                )
            ).scalars().all()
        data = serialize_job(job)
        data["artifacts"] = dict(job.artifacts or {})
        data["stage_runs"] = [serialize_stage_run(row) for row in rows]
        data["stages"] = self._stage_summaries(rows)
        data["recovery"] = self._recovery_summary(data["stages"], job)
        artifacts = dict(job.artifacts or {})
        data["title_plan_set"] = (
            artifacts.get("title_plan_set") or artifacts.get("title_planning")
        )
        data["title_set"] = artifacts.get("title_set") or artifacts.get("title_finalization")
        validation = artifacts.get("final_quality_gate")
        data["validation"] = validation if isinstance(validation, dict) else None
        report = validation if isinstance(validation, dict) else {}
        data["quality"] = {
            "status": str(report.get("status") or ""),
            "summary": str(report.get("summary") or ""),
            "blockers": list(report.get("blockers") or []),
            "warnings": list(report.get("warnings") or []),
            "suggestions": list(report.get("suggestions") or []),
            "unresolved_issue_ids": list(report.get("unresolved_issue_ids") or []),
            "manual_required_issue_ids": list(report.get("manual_required_issue_ids") or []),
        }
        data["final_article"] = artifacts.get("final_article")
        data["style"] = {
            "article_type": job.article_type,
            "author_profile": artifacts.get("author_profile"),
            "platform_profile": artifacts.get("platform_profile"),
            "resolution": artifacts.get("style_resolution"),
        }
        from mediaflow.generation.observability import (
            build_diagnostics,
            build_evidence_trace,
            build_stage_trace,
        )

        trace = build_stage_trace(rows, stage_catalog_items=stage_catalog())
        evidence_trace = build_evidence_trace(artifacts, final_article=artifacts.get("final_article"))
        diagnostics = build_diagnostics(artifacts, trace, evidence_trace)
        trace["evidence_trace"] = evidence_trace
        trace["diagnostics"] = diagnostics
        data["trace"] = trace
        data["evidence_trace"] = evidence_trace
        data["diagnostics"] = diagnostics
        return data

    async def get_trace(self, job_id: str) -> dict[str, Any]:
        job = await self.get_job(job_id)
        trace = job.get("trace") or {}
        quality = job.get("validation") or {}
        return {
            "job_id": job["id"],
            "status": job["status"],
            "quality_status": quality.get("status") if isinstance(quality, dict) else "",
            **trace,
        }

    async def get_evidence_trace(self, job_id: str) -> dict[str, Any]:
        job = await self.get_job(job_id)
        evidence_trace = job.get("evidence_trace") or {}
        return {
            "job_id": job["id"],
            "status": job["status"],
            "quality_status": (job.get("validation") or {}).get("status")
            if isinstance(job.get("validation"), dict)
            else "",
            **evidence_trace,
            "diagnostics": job.get("diagnostics") or [],
        }

    async def compare_jobs(self, left_id: str, right_id: str) -> dict[str, Any]:
        from mediaflow.generation.comparison import compare_runs

        left = await self.get_job(left_id)
        right = await self.get_job(right_id)
        return compare_runs(left, right)

    @staticmethod
    def _stage_summaries(rows: list[GenerationStageRun]) -> list[dict[str, Any]]:
        latest: dict[str, GenerationStageRun] = {}
        for row in rows:
            current = latest.get(row.stage_key)
            if current is None or int(row.attempt or 0) >= int(current.attempt or 0):
                latest[row.stage_key] = row
        out: list[dict[str, Any]] = []
        for item in stage_catalog():
            run_row = latest.get(item["key"])
            out.append(
                {
                    **item,
                    "status": run_row.status if run_row is not None else "PENDING",
                    "attempt": run_row.attempt if run_row is not None else 0,
                    "error_code": run_row.error_code if run_row is not None else "",
                    "error_message": run_row.error_message if run_row is not None else None,
                    "duration_ms": run_row.duration_ms if run_row is not None else None,
                    "model": run_row.model if run_row is not None else "",
                }
            )
        return out

    @staticmethod
    def _recovery_summary(
        stages: list[dict[str, Any]], job: GenerationJob
    ) -> dict[str, Any]:
        """从阶段状态推导可恢复位置：已完成阶段跳过，失败阶段作为续跑起点。"""
        completed = [
            item["key"]
            for item in stages
            if item["status"] in (STAGE_SUCCESS, STAGE_SUCCEEDED_WITH_WARNINGS)
        ]
        failed = next((item for item in stages if item["status"] == STAGE_FAILED), None)
        if failed is None and job.status in (JOB_FAILED, JOB_CANCELLED):
            # 服务中断/取消时阶段行可能停在 RUNNING/RETRYING：它就是续跑起点。
            failed = next(
                (
                    item
                    for item in stages
                    if item["status"] in (STAGE_RUNNING, STAGE_RETRYING)
                ),
                None,
            )
        contract = (failed or {}).get("quality_contract") or {}
        resumable = job.status in (JOB_FAILED, JOB_CANCELLED) and failed is not None
        error_code = str(
            (failed or {}).get("error_code") or (job.error_code if resumable else "") or ""
        )
        retryable = resumable and is_retryable_failure(error_code)
        return {
            "completed_stages": completed,
            "pending_stages": [item["key"] for item in stages if item["status"] == "PENDING"],
            "failed_stage": failed["key"] if failed else "",
            "failed_error_code": error_code,
            "resume_from": failed["key"] if resumable else "",
            "failure_disposition": str(contract.get("failure_disposition") or ""),
            "retryable": retryable,
        }

    async def list_jobs(
        self,
        *,
        status: str | None = None,
        article_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        stmt = select(GenerationJob)
        count_stmt = select(func.count()).select_from(GenerationJob)
        if status:
            stmt = stmt.where(GenerationJob.status == status)
            count_stmt = count_stmt.where(GenerationJob.status == status)
        if article_id:
            stmt = stmt.where(GenerationJob.article_id == article_id)
            count_stmt = count_stmt.where(GenerationJob.article_id == article_id)
        async with self._factory() as session:
            total = int((await session.execute(count_stmt)).scalar_one())
            rows = (
                await session.execute(
                    stmt.order_by(GenerationJob.created_at.desc()).limit(limit).offset(offset)
                )
            ).scalars().all()
        return {"items": [serialize_job(row) for row in rows], "total": total}

    # ---- 取消 / 重试 / 重新生产 ----

    async def cancel_job(self, job_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                raise NotFoundError(f"生成任务不存在: {job_id}")
            if job.status in (JOB_SUCCEEDED, JOB_FAILED, JOB_CANCELLED):
                return await self.get_job(job_id)
            job.status = JOB_CANCELLED
            job.error_code = "cancelled"
            job.error_message = "任务已取消"
            job.updated_at = utcnow()
            task_id = job.task_id
            await session.commit()
        if task_id:
            try:
                await self._tasks.cancel(task_id)
            except Exception:  # noqa: BLE001 任务已终态/已取消均视为成功
                pass
        return await self.get_job(job_id)

    async def retry_job(self, job_id: str, *, from_stage: str | None = None) -> dict[str, Any]:
        """失败/取消任务从失败阶段（或指定阶段）继续，已成功阶段不重跑。"""
        if from_stage is not None and from_stage not in STAGE_SEQUENCE:
            raise ValidationError(f"未知阶段: {from_stage}（可选 {'/'.join(STAGE_SEQUENCE)}）")
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                raise NotFoundError(f"生成任务不存在: {job_id}")
            if job.status not in (JOB_FAILED, JOB_CANCELLED):
                raise InvalidStateError(
                    f"仅失败或已取消的生成任务可重试（当前 {job.status}）"
                )
            artifacts = dict(job.artifacts or {})
            if from_stage:
                artifacts = self._clear_artifacts_from(job.artifacts or {}, from_stage)
                job.artifacts = artifacts
                job.current_stage = from_stage
            job.status = JOB_PENDING
            job.error_code = ""
            job.error_message = None
            job.retry_count = int(job.retry_count or 0) + 1
            job.updated_at = utcnow()
            await session.commit()

        payload: dict[str, Any] = {"job_id": job_id}
        if from_stage:
            payload["force_from"] = from_stage
        task = await self._tasks.create(
            TASK_TYPE_GENERATION, payload, timeout_seconds=1800, max_attempts=3
        )
        async with self._factory() as session:
            row = await session.get(GenerationJob, job_id)
            if row is not None:
                row.task_id = task.id
                row.updated_at = utcnow()
                await session.commit()
        return {"job": await self.get_job(job_id), "task_id": task.id}

    async def retry_stage(self, job_id: str, stage_key: str) -> dict[str, Any]:
        """阶段级重试：只从指定阶段继续，前置成功阶段不重跑。"""
        if stage_key not in STAGE_SEQUENCE:
            raise ValidationError(f"未知阶段: {stage_key}")
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                raise NotFoundError(f"生成任务不存在: {job_id}")
            if job.status not in (JOB_FAILED, JOB_CANCELLED):
                raise InvalidStateError(
                    f"仅失败或已取消的生成任务可重试阶段（当前 {job.status}）"
                )
        return await self.retry_job(job_id, from_stage=stage_key)

    @staticmethod
    def _clear_artifacts_from(raw: dict[str, Any], from_stage: str) -> dict[str, Any]:
        artifacts = dict(raw or {})
        start = STAGE_SEQUENCE.index(from_stage)
        for stage_key in STAGE_SEQUENCE[start:]:
            artifacts.pop(stage_key, None)
        if start <= STAGE_SEQUENCE.index("title_planning"):
            artifacts.pop("title_plan_set", None)
        if start <= STAGE_SEQUENCE.index("title_finalization"):
            artifacts.pop("title_set", None)
        if start <= STAGE_SEQUENCE.index("final_quality_gate"):
            artifacts.pop("final_article", None)
        return artifacts

    # ---- 标题候选：选择 / 重新生成（统一标题引擎，独立 Stage Trace） ----

    async def _title_runtime(self, job: GenerationJob) -> Any:
        from mediaflow.ai.factory import build_provider
        from mediaflow.generation.prompt_store import PromptStore
        from mediaflow.generation.runtime import GenerationRuntime
        from mediaflow.services.settings_service import SETTING_AI

        ai_config = await self._settings.get(SETTING_AI)
        provider = build_provider(ai_config)
        config = job.config if isinstance(job.config, dict) else {}
        model_override = str(config.get("model") or "").strip()
        if model_override and hasattr(provider, "_model"):
            provider._model = model_override
        return GenerationRuntime(
            provider,
            PromptStore(self._factory),
            config_payload=dict(config),
            job_id=job.id,
        )

    @staticmethod
    def _title_stage_inputs(job: GenerationJob) -> dict[str, Any]:
        artifacts = dict(job.artifacts or {})
        config = TaskConfig.model_validate(job.config or {})
        store = EvidenceStore()
        raw_store = artifacts.get("evidence_extraction")
        if isinstance(raw_store, dict):
            try:
                store = EvidenceStore.model_validate(raw_store)
            except Exception:  # noqa: BLE001 历史数据损坏时不阻断标题重新生成
                store = EvidenceStore()
        outline = ArticleOutline()
        if isinstance(artifacts.get("outline_generation"), dict):
            try:
                outline = ArticleOutline.model_validate(artifacts["outline_generation"])
            except Exception:  # noqa: BLE001
                pass
        brief = EditorialBrief(
            target_reader="",
            reader_problem="",
            reader_payoff="",
            core_message="",
            article_angle="",
            hook="",
        )
        if isinstance(artifacts.get("editorial_brief"), dict):
            try:
                brief = EditorialBrief.model_validate(artifacts["editorial_brief"])
            except Exception:  # noqa: BLE001
                pass
        angle_payload = artifacts.get("angle_plan")
        angle = (
            AnglePlan.model_validate(angle_payload)
            if isinstance(angle_payload, dict)
            else None
        )
        revision_payload = artifacts.get("editorial_revision")
        revision = (
            RevisionReport.model_validate(revision_payload)
            if isinstance(revision_payload, dict)
            else None
        )
        report_payload = artifacts.get("final_quality_gate")
        report = (
            QualityReport.model_validate(report_payload)
            if isinstance(report_payload, dict)
            else None
        )
        factual_payload = artifacts.get("factual_validation")
        factual = (
            FactualQualityReport.model_validate(factual_payload)
            if isinstance(factual_payload, dict)
            else FactualQualityReport()
        )
        structural_payload = artifacts.get("structural_validation")
        structural = (
            StructuralQualityReport.model_validate(structural_payload)
            if isinstance(structural_payload, dict)
            else StructuralQualityReport()
        )
        raw_final = artifacts.get("final_article")
        final_article = raw_final if isinstance(raw_final, dict) else {}
        content = str(
            final_article.get("content")
            or (report.revised_content if report is not None else "")
            or (revision.content if revision is not None else "")
        ).strip()
        title_payload = artifacts.get("title_set") or artifacts.get("title_finalization")
        title_set = (
            TitleSet.model_validate(title_payload)
            if isinstance(title_payload, dict)
            else TitleSet()
        )
        author_profile = AuthorProfile(enabled=False)
        if isinstance(artifacts.get("author_profile"), dict):
            try:
                author_profile = AuthorProfile.model_validate(artifacts["author_profile"])
            except Exception:  # noqa: BLE001
                pass
        platform_profile = PlatformProfile(key=config.platform, label=config.platform)
        if isinstance(artifacts.get("platform_profile"), dict):
            try:
                platform_profile = PlatformProfile.model_validate(
                    artifacts["platform_profile"]
                )
            except Exception:  # noqa: BLE001
                pass
        return {
            "artifacts": artifacts,
            "config": config,
            "store": store,
            "outline": outline,
            "brief": brief,
            "angle": angle,
            "revision": revision,
            "report": report,
            "factual": factual,
            "structural": structural,
            "content": content,
            "title_set": title_set,
            "final_article": final_article,
            "author_profile": author_profile,
            "platform_profile": platform_profile,
        }

    async def regenerate_job_titles(
        self, job_id: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """以当前终稿为基准重新生成标题候选，并追加独立 title_finalization Stage Trace。"""
        import time

        from mediaflow.evidence import EvidenceStore as _EvidenceStore
        from mediaflow.generation.models import (
            STAGE_FAILED,
            STAGE_SUCCESS,
        )
        from mediaflow.generation.profiles import (
            render_author_profile_text,
            render_platform_profile_text,
        )
        from mediaflow.generation.text import render_evidence_list
        from mediaflow.generation.titles import (
            TITLE_CATEGORIES,
            TITLE_CATEGORY_LABELS,
            TitleSetError,
            build_title_set,
        )

        payload = dict(body or {})
        instruction = str(payload.get("instruction") or "").strip()
        tags_text = "、".join(
            f"{key}（{TITLE_CATEGORY_LABELS[key]}）" for key in TITLE_CATEGORIES
        )
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                raise NotFoundError(f"生成任务不存在: {job_id}")
            if job.status in (JOB_PENDING, JOB_RUNNING):
                raise InvalidStateError("任务进行中，暂不能重新生成标题")
            context = self._title_stage_inputs(job)
            if not context["content"]:
                raise ValidationError("当前 Run 没有可用正文，无法重新生成标题")
            config: TaskConfig = context["config"]
            outline: ArticleOutline = context["outline"]
            brief: EditorialBrief = context["brief"]
            angle = context["angle"]
            store: _EvidenceStore = context["store"]
            planning: TitleSet = context["title_set"]
            content: str = context["content"]
            working_title = outline.working_title or outline.title or brief.working_title
            variables = {
                "article_type_text": "标题重新生成",
                "article_type_key": config.article_type.value,
                "target_audience": config.target_audience or brief.target_reader,
                "content_goal": config.content_goal or brief.desired_reader_action,
                "platform": config.platform,
                "custom_instruction": config.custom_instruction or "（无额外要求）",
                "working_title": working_title,
                "article_content": content,
                "planned_title_set": planning.model_dump(mode="json"),
                "evidence_list": render_evidence_list(store, limit=60, excerpt_chars=320),
                "factual_validation": context["factual"].model_dump(mode="json"),
                "structural_validation": context["structural"].model_dump(mode="json"),
                "editorial_brief": brief.model_dump(mode="json"),
                "angle_plan": (angle.model_dump(mode="json") if angle is not None else {}),
                "article_outline": outline.model_dump(mode="json"),
                "author_profile_text": render_author_profile_text(
                    context["author_profile"]
                ),
                "platform_profile_text": render_platform_profile_text(
                    context["platform_profile"]
                ),
                "title_count": 8,
                "title_categories_text": tags_text,
            }
            attempts = (
                await session.execute(
                    select(GenerationStageRun.attempt).where(
                        GenerationStageRun.job_id == job_id,
                        GenerationStageRun.stage_key == "title_finalization",
                    )
                )
            ).scalars().all()
            attempt = (max(attempts) + 1) if attempts else 1
            started_at = utcnow()
            row = GenerationStageRun(
                job_id=job_id,
                stage_key="title_finalization",
                attempt=attempt,
                status=STAGE_RETRYING if attempt > 1 else STAGE_RUNNING,
                input_snapshot=variables,
                started_at=started_at,
            )
            session.add(row)
            await session.commit()
            row_id = row.id

        started = time.perf_counter()
        runtime = None
        try:
            runtime = await self._title_runtime(job)
            model_payload, record = await runtime.complete_json(
                "gen_title_finalization", variables
            )
            try:
                title_set = build_title_set(
                    model_payload,
                    source_stage="title_finalization",
                    target_audience=config.target_audience or brief.target_reader,
                    evidence_store=store,
                    final_content=content,
                    strict_body=True,
                    fallback_titles=[working_title, brief.working_title],
                    instruction=instruction,
                    model=record.model,
                    prompt_version=record.prompt_version,
                    selected_candidate_id=planning.selected_candidate_id,
                    min_candidates=6,
                    max_candidates=8,
                )
            except TitleSetError as exc:
                raise ValueError(f"标题候选校验失败：{exc}") from exc
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.perf_counter() - started) * 1000)
            calls = [call.to_trace() for call in getattr(runtime, "calls", [])]
            async with self._factory() as session:
                failed = await session.get(GenerationStageRun, row_id)
                if failed is not None:
                    failed.status = STAGE_FAILED
                    failed.error_code = "title_regeneration_failed"
                    failed.error_message = str(exc)[:500]
                    failed.trace = {"calls": calls}
                    failed.finished_at = utcnow()
                    failed.duration_ms = duration_ms
                    await session.commit()
            raise ExternalServiceError(f"标题重新生成失败：{exc}") from exc

        duration_ms = int((time.perf_counter() - started) * 1000)
        calls = [call.to_trace() for call in runtime.calls]
        input_tokens = sum(int(call.input_tokens or 0) for call in runtime.calls)
        output_tokens = sum(int(call.output_tokens or 0) for call in runtime.calls)
        async with self._factory() as session:
            stored_row = await session.get(GenerationStageRun, row_id)
            if stored_row is not None:
                stored_row.status = STAGE_SUCCESS
                stored_row.output = title_set.model_dump(mode="json")
                stored_row.trace = {"calls": calls}
                stored_row.finished_at = utcnow()
                stored_row.duration_ms = duration_ms
                stored_row.input_tokens = input_tokens
                stored_row.output_tokens = output_tokens
                stored_row.model = record.model
                stored_row.provider_name = record.provider
                stored_row.prompt_key = record.prompt_key
                stored_row.prompt_version = record.prompt_version
                stored_row.prompt_hash = record.prompt_hash
            current = await session.get(GenerationJob, job_id)
            if current is not None:
                artifacts = dict(current.artifacts or {})
                artifacts["title_finalization"] = title_set.model_dump(mode="json")
                artifacts["title_set"] = title_set.model_dump(mode="json")
                current.artifacts = artifacts
                current.total_input_tokens = int(current.total_input_tokens or 0) + input_tokens
                current.total_output_tokens = int(current.total_output_tokens or 0) + output_tokens
                current.total_duration_ms = int(current.total_duration_ms or 0) + duration_ms
                current.updated_at = utcnow()
            await session.commit()
        job_detail = await self.get_job(job_id)
        return {"job": job_detail, "title_set": job_detail.get("title_set")}

    async def select_job_title(
        self, job_id: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """选择或编辑最终标题：同步 TitleSet / FinalArticle / PublicationPackage 与文章版本。"""
        from mediaflow.generation.models import GenerationJob as _Job  # noqa: F401
        from mediaflow.generation.titles import (
            CRITICAL_RISK_FLAGS,
            validate_single_candidate,
        )
        from mediaflow.models.article import VERSION_SOURCE_TITLE
        from mediaflow.services.article_service import ArticleService

        payload = dict(body or {})
        candidate_id = str(payload.get("candidate_id") or "").strip()
        edited_title = str(payload.get("title") or "").strip()
        if not candidate_id and not edited_title:
            raise ValidationError("必须提供 candidate_id 或 title")
        async with self._factory() as session:
            job = await session.get(GenerationJob, job_id)
            if job is None:
                raise NotFoundError(f"生成任务不存在: {job_id}")
            context = self._title_stage_inputs(job)
            title_set: TitleSet = context["title_set"]
            if not title_set.candidates:
                raise ValidationError("当前 Run 尚无标题候选，请先生成标题")
            candidate = next(
                (item for item in title_set.candidates if item.id == candidate_id),
                None,
            )
            if candidate is None:
                if candidate_id:
                    raise NotFoundError(f"标题候选不存在: {candidate_id}")
                if edited_title:
                    candidate = title_set.candidates[0]
                else:
                    raise ValidationError("未找到可选择的标题候选")
            if edited_title and edited_title != candidate.title:
                edited = candidate.model_copy(update={"title": edited_title[:120]})
                candidate = validate_single_candidate(
                    edited,
                    evidence_store=context["store"],
                    final_content=context["content"],
                )
                if CRITICAL_RISK_FLAGS.intersection(candidate.risk_flags):
                    flags = "、".join(sorted(CRITICAL_RISK_FLAGS.intersection(candidate.risk_flags)))
                    raise ValidationError(f"标题与正文或证据不一致，不能作为最终标题：{flags}")
            updated_candidates = [
                candidate if item.id == candidate.id else item
                for item in title_set.candidates
            ]
            title_set = title_set.model_copy(
                update={
                    "candidates": updated_candidates,
                    "selected_candidate_id": candidate.id,
                }
            )
            artifacts = dict(job.artifacts or {})
            title_payload = title_set.model_dump(mode="json")
            artifacts["title_set"] = title_payload
            artifacts["title_finalization"] = title_payload
            final_article = dict(artifacts.get("final_article") or {})
            old_title = str(final_article.get("title") or "")
            final_article["title"] = candidate.title
            final_article["title_candidate_id"] = candidate.id
            artifacts["final_article"] = final_article
            publication = dict(artifacts.get("publishing") or {})
            if publication:
                publication["title"] = candidate.title
                publication["title_candidate_id"] = candidate.id
                artifacts["publishing"] = publication
            job.artifacts = artifacts
            job.updated_at = utcnow()
            article_id = job.article_id
            await session.commit()

        if article_id:
            article_service = ArticleService(self._factory)
            await article_service.update(article_id, title=candidate.title)
            if candidate.title != old_title:
                await article_service.save_version(
                    article_id,
                    note=f"选择标题候选 {candidate.id}",
                    source=VERSION_SOURCE_TITLE,
                )
        job_detail = await self.get_job(job_id)
        return {"job": job_detail, "title_set": job_detail.get("title_set")}

    async def _load_job_context(self, job_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            old = await session.get(GenerationJob, job_id)
            if old is None:
                raise NotFoundError(f"生成任务不存在: {job_id}")
            return {
                "id": old.id,
                "article_id": old.article_id,
                "status": old.status,
                "task_id": old.task_id,
                "config": dict(old.config or {}),
                "artifacts": dict(old.artifacts or {}),
            }

    @staticmethod
    def _old_task_config(old: dict[str, Any]) -> TaskConfig:
        raw = {
            key: value
            for key, value in dict(old.get("config") or {}).items()
            if key in TaskConfig.model_fields
        }
        if old.get("article_id") and not raw.get("article_id"):
            raw["article_id"] = old["article_id"]
        return build_task_config(raw)

    async def _prepare_regeneration(
        self, job_id: str, body: dict[str, Any] | None
    ) -> dict[str, Any]:
        """解析重新生产请求：生成新配置、差异、预检和快照；不创建任务、不修改数据。"""
        old = await self._load_job_context(job_id)
        old_task = self._old_task_config(old)
        raw_body = dict(body or {})
        interrupt = bool(raw_body.pop("interrupt", False))
        requested_mode = str(raw_body.pop("mode", "") or "").strip().lower()
        template_id = str(raw_body.pop("template_id", "") or "").strip()
        explicit = extract_user_overrides(raw_body)
        if not requested_mode:
            changed_explicit = {
                key: value
                for key, value in explicit.items()
                if key != "custom_instruction"
            }
            requested_mode = (
                REGEN_MODE_RECONFIGURE
                if template_id or changed_explicit
                else REGEN_MODE_INHERIT
            )
        if requested_mode not in REGEN_MODES:
            raise ValidationError("mode 只支持 inherit（按原配置重新生成）或 reconfigure（重新配置创作任务）")
        mode = requested_mode
        template: dict[str, Any] | None = None
        produced_article_id = old.get("article_id") or old_task.article_id

        if mode == REGEN_MODE_INHERIT:
            if template_id:
                raise ValidationError("按原配置重新生成模式不能选择创作模板；如需模板请切换到重新配置模式")
            candidate_data = old_task.model_dump(mode="json")
            for key, value in explicit.items():
                if key == "custom_instruction":
                    continue
                candidate_data[key] = value
            candidate = build_task_config(candidate_data)
            changed = [
                key
                for key in explicit
                if key != "custom_instruction"
                and getattr(candidate, key) != getattr(old_task, key)
            ]
            if changed:
                raise ValidationError(
                    "按原配置重新生成模式只允许修改 custom_instruction（instruction），"
                    "不能修改：" + "、".join(changed)
                )
            new_instruction = (
                str(raw_body.get("custom_instruction") or "").strip()
                if "custom_instruction" in raw_body
                else old_task.custom_instruction
            )
            update: dict[str, Any] = {"custom_instruction": new_instruction}
            if produced_article_id:
                update["article_id"] = produced_article_id
            new_config = old_task.model_copy(update=update)
        else:
            base = old_task.model_dump(mode="json")
            if template_id:
                template = await CreationTemplateService(self._factory).get_template(template_id)
                template_config = dict(template.get("config") or {})
                for key, value in template_config.items():
                    if key not in TaskConfig.model_fields:
                        continue
                    if key == "author_profile" and isinstance(value, dict) and isinstance(
                        base.get("author_profile"), dict
                    ):
                        base["author_profile"] = {**base["author_profile"], **value}
                    elif key == "model_parameters" and isinstance(value, dict) and isinstance(
                        base.get("model_parameters"), dict
                    ):
                        base["model_parameters"] = {**base["model_parameters"], **value}
                    else:
                        base[key] = value
            for key, value in explicit.items():
                if key == "author_profile":
                    if isinstance(value, dict) and isinstance(base.get("author_profile"), dict):
                        base["author_profile"] = {**base["author_profile"], **value}
                    else:
                        base["author_profile"] = value
                elif key == "model_parameters":
                    if isinstance(value, dict) and isinstance(base.get("model_parameters"), dict):
                        base["model_parameters"] = {**base["model_parameters"], **value}
                    else:
                        base["model_parameters"] = value
                else:
                    base[key] = value
            if produced_article_id:
                base["article_id"] = produced_article_id
            new_config = await self._resolve_config_profile(build_task_config(base))

        old_public = task_config_public(old_task)
        new_public = task_config_public(new_config)
        diff = build_config_diff(old_task, new_config)
        preflight = await self._build_preflight(new_config, old_job=old, template=template)
        defaults = await build_defaults_snapshot(new_config, settings_service=self._settings)
        snapshot = make_config_snapshot(
            mode=mode,
            submitted=raw_body,
            defaults=defaults,
            user_overrides=explicit,
            effective=new_config,
            preflight=preflight,
            template=template,
            template_values=dict(template.get("config") or {}) if template else None,
            source_job_id=job_id,
            diff=diff,
        )
        snapshot["template_id"] = template_id or None
        snapshot["interrupt"] = interrupt
        return {
            "old": old,
            "old_task": old_task,
            "old_config": old_public,
            "new_config": new_config,
            "new_config_public": new_public,
            "mode": mode,
            "interrupt": interrupt,
            "template": template,
            "diff": diff,
            "preflight": preflight,
            "snapshot": snapshot,
            "produced_article_id": produced_article_id,
        }

    async def preview_regeneration(
        self, job_id: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """预检重新生产配置：返回配置差异与 warning/建议，不创建任务也不修改原 Run。"""
        ctx = await self._prepare_regeneration(job_id, body)
        return {
            "job_id": job_id,
            "source_job_id": job_id,
            "mode": ctx["mode"],
            "old_config": ctx["old_config"],
            "new_config": ctx["new_config_public"],
            "effective_config": ctx["new_config"].model_dump(mode="json"),
            "diff": ctx["diff"],
            "preflight": ctx["preflight"],
            "template": ctx["template"],
            "config_snapshot": ctx["snapshot"],
        }

    async def regenerate_job(
        self, job_id: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """重新生产：新建 Run，完整保存最终有效配置快照；产出写回同一篇文章新版本。"""
        ctx = await self._prepare_regeneration(job_id, body)
        old = ctx["old"]
        interrupt = ctx["interrupt"]
        if old["status"] in (JOB_PENDING, JOB_RUNNING):
            alive = False
            old_task_id = old.get("task_id")
            if old_task_id:
                try:
                    task = await self._tasks.get(old_task_id)
                    alive = task.status in ("PENDING", "RUNNING") and (
                        task.status == "PENDING" or self._tasks.is_active(old_task_id)
                    )
                except Exception:  # noqa: BLE001
                    alive = False
            if alive:
                if not interrupt:
                    raise InvalidStateError("任务进行中，不能重新生产（可先取消当前任务）")
                await self.cancel_job(job_id)
                await self._wait_job_terminal(job_id)
        result = await self._persist_new_job(
            ctx["new_config"], ctx["snapshot"], tasks=self._tasks
        )
        # 记录派生关系，便于追溯
        async with self._factory() as session:
            old_row = await session.get(GenerationJob, job_id)
            new_id = result["job"]["id"]
            if old_row is not None:
                cfg = dict(old_row.config or {})
                derived = list(cfg.get("derived_jobs") or [])
                if new_id not in derived:
                    derived.append(new_id)
                    cfg["derived_jobs"] = derived
                    old_row.config = cfg
                    old_row.updated_at = utcnow()
                    await session.commit()
        result.update(
            {
                "mode": ctx["mode"],
                "old_config": ctx["old_config"],
                "new_config": ctx["new_config_public"],
                "diff": ctx["diff"],
                "preflight": ctx["preflight"],
                "template": ctx["template"],
                "config_snapshot": ctx["snapshot"],
            }
        )
        return result

    async def _wait_job_terminal(self, job_id: str, timeout: float = 5.0) -> None:
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            async with self._factory() as session:
                row = await session.get(GenerationJob, job_id)
                status = row.status if row is not None else JOB_CANCELLED
            if status not in (JOB_PENDING, JOB_RUNNING):
                return
            await asyncio.sleep(0.05)

    # ---- 启动恢复 ----

    async def reconcile_orphan_jobs(self) -> int:
        """服务重启后收尾僵尸任务：无存活执行进程的 PENDING/RUNNING 任务明确失败。"""
        fixed = 0
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(GenerationJob).where(
                        GenerationJob.status.in_([JOB_PENDING, JOB_RUNNING])
                    )
                )
            ).scalars().all()
            for job in rows:
                task = None
                if job.task_id:
                    try:
                        task = await self._tasks.get(job.task_id)
                    except Exception:  # noqa: BLE001
                        task = None
                alive = False
                if task is not None:
                    if task.status == "PENDING":
                        alive = True
                    elif task.status == "RUNNING" and self._tasks.is_active(task.id):
                        alive = True
                if alive:
                    continue
                if task is not None and task.status == "SUCCESS":
                    job.status = JOB_SUCCEEDED
                elif task is not None and task.status == "CANCELLED":
                    job.status = JOB_CANCELLED
                    job.error_code = "cancelled"
                    job.error_message = "任务已取消"
                else:
                    job.status = JOB_FAILED
                    job.error_code = "interrupted"
                    job.error_message = "服务重启时生成任务中断，请重试（已完成阶段保留）"
                job.updated_at = utcnow()
                fixed += 1
            if fixed:
                await session.commit()
        return fixed

    # ---- 目录 ----

    @staticmethod
    def catalog() -> dict[str, Any]:
        return {
            "stages": stage_catalog(),
            "article_types": article_type_catalog(),
            "default_article_type": DEFAULT_ARTICLE_TYPE.value,
        }


@task_handler(TASK_TYPE_GENERATION)
async def generation_run_handler(ctx) -> dict:  # noqa: ANN001
    from mediaflow.generation.orchestrator import GenerationOrchestrator
    from mediaflow.tasks.handlers.deps import get_services

    services = get_services()
    job_id = str(ctx.payload.get("job_id") or "").strip()
    if not job_id:
        raise ValidationError("缺少 job_id")
    orchestrator = getattr(services, "generation_orchestrator", None)
    if orchestrator is None:
        orchestrator = GenerationOrchestrator(ctx.session_factory)

    async def progress(stage_key: str, message: str) -> None:
        await ctx.log(f"[{stage_key}] {message}")
        await ctx.set_progress_message(f"[{stage_key}] {message}")

    force_from = ctx.payload.get("force_from")
    status = await orchestrator.execute(
        job_id,
        check_cancel=ctx.check_cancel,
        progress=progress,
        force_from=str(force_from) if force_from else None,
    )
    if status == JOB_CANCELLED:
        raise TaskCancelledError("任务已取消")
    service = GenerationService(ctx.session_factory, task_service=services.task_service)
    job = await service.get_job(job_id)
    return {
        "job_id": job_id,
        "status": status,
        "article_id": job.get("article_id"),
        "error_code": job.get("error_code"),
        "current_stage": job.get("current_stage"),
    }
