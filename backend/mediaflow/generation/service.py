"""生成任务服务：创建/查询/取消/重试/重新生产 13 阶段生成任务。

所有方法使用独立短事务；AI 调用发生在 Worker 内的 GenerationOrchestrator，
不在任何数据库事务中执行。
"""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.generation.article_types import (
    DEFAULT_ARTICLE_TYPE,
    article_type_catalog,
    default_words_for,
    resolve_article_type,
)
from mediaflow.generation.models import (
    JOB_CANCELLED,
    JOB_FAILED,
    JOB_PENDING,
    JOB_RUNNING,
    JOB_SUCCEEDED,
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
from mediaflow.generation.schemas import STAGE_SEQUENCE, TaskConfig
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
        "tone": str(data.get("tone") or "").strip(),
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
        return config.model_copy(update={"author_profile": profile})

    # ---- 创建 ----

    async def create_job(
        self,
        body: dict[str, Any] | None,
        *,
        task_service: TaskService | None = None,
    ) -> dict[str, Any]:
        tasks = task_service or self._tasks
        config = await self._resolve_config_profile(build_task_config(body))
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
        artifacts = dict(job.artifacts or {})
        validation = artifacts.get("final_quality_gate")
        data["validation"] = validation if isinstance(validation, dict) else None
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

    @staticmethod
    def _clear_artifacts_from(raw: dict[str, Any], from_stage: str) -> dict[str, Any]:
        artifacts = dict(raw or {})
        start = STAGE_SEQUENCE.index(from_stage)
        for stage_key in STAGE_SEQUENCE[start:]:
            artifacts.pop(stage_key, None)
        if start <= STAGE_SEQUENCE.index("final_quality_gate"):
            artifacts.pop("final_article", None)
        return artifacts

    async def regenerate_job(
        self, job_id: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """以原任务配置为模板创建全新任务，产出写回同一篇文章（新版本）。"""
        overrides = dict(body or {})
        interrupt = bool(overrides.pop("interrupt", False))
        async with self._factory() as session:
            old = await session.get(GenerationJob, job_id)
            if old is None:
                raise NotFoundError(f"生成任务不存在: {job_id}")
            config = dict(old.config or {})
            produced_article_id = old.article_id
            old_status = old.status
            old_task_id = old.task_id

        if old_status in (JOB_PENDING, JOB_RUNNING):
            alive = False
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

        allowed = (
            "custom_instruction",
            "target_words",
            "article_type",
            "platform",
            "target_audience",
            "content_goal",
            "tone",
            "author_profile",
            "source_ids",
            "manual_text",
            "manual_title",
            "model",
            "model_parameters",
            "prompt_overrides",
        )
        for key in allowed:
            if key in overrides and overrides[key] is not None:
                config[key] = overrides[key]
        if produced_article_id:
            config["article_id"] = produced_article_id
        elif config.get("article_id"):
            config["article_id"] = config["article_id"]
        if config.get("article_id"):
            await self._ensure_no_active_job(str(config["article_id"]))
        result = await self.create_job(config)
        # 记录派生关系，便于追溯
        async with self._factory() as session:
            old = await session.get(GenerationJob, job_id)
            new_id = result["job"]["id"]
            if old is not None:
                cfg = dict(old.config or {})
                derived = list(cfg.get("derived_jobs") or [])
                if new_id not in derived:
                    derived.append(new_id)
                    cfg["derived_jobs"] = derived
                    old.config = cfg
                    old.updated_at = utcnow()
                    await session.commit()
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
