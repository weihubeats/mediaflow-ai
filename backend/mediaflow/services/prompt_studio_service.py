"""Prompt Studio 服务：独立测试调用、调用日志持久化与 Run 级 Prompt 执行回放。"""

from __future__ import annotations

import copy
import time
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.base import GenerateRequest
from mediaflow.ai.config import normalize_ai_config
from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import ExternalServiceError, NotFoundError, ValidationError
from mediaflow.generation.models import GenerationJob, GenerationStageRun, PromptTestRun
from mediaflow.generation.prompt_store import PromptStore
from mediaflow.generation.redaction import extract_secrets, redact_text, redact_value
from mediaflow.generation.schemas import STAGE_LABELS
from mediaflow.services.settings_service import SETTING_AI, SettingsService


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def serialize_test_run(row: PromptTestRun) -> dict[str, Any]:
    return {
        "id": row.id,
        "prompt_key": row.prompt_key,
        "prompt_id": row.prompt_key,
        "prompt_version": row.prompt_version,
        "prompt_hash": row.prompt_hash,
        "template_content": row.template_content,
        "rendered_prompt": row.rendered_prompt,
        "variables_snapshot": row.variables_snapshot or {},
        "missing_variables": row.missing_variables or [],
        "model": row.model,
        "provider": row.provider,
        "model_parameters": row.model_parameters or {},
        "input_tokens": row.input_tokens,
        "output_tokens": row.output_tokens,
        "latency_ms": row.latency_ms,
        "latency": row.latency_ms,
        "raw_output": row.raw_output,
        "model_output": row.raw_output,
        "error": row.error,
        "redacted": bool(row.redacted),
        "created_at": _iso(row.created_at),
    }


class PromptStudioService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings_service: SettingsService,
    ):
        self._factory = session_factory
        self._settings = settings_service
        self._prompts = PromptStore(session_factory)

    async def _ai_config_for_test(self, model_override: str = "") -> dict[str, Any]:
        raw = await self._settings.get(SETTING_AI)
        config = copy.deepcopy(normalize_ai_config(raw if isinstance(raw, dict) else {}))
        if model_override.strip():
            active = config.get("active_provider_id")
            entries = config.get("providers") or []
            for entry in entries:
                if str(entry.get("id")) == str(active):
                    entry["model"] = model_override.strip()
                    break
        return config

    async def test_prompt(self, key: str, body: dict[str, Any]) -> dict[str, Any]:
        """独立调用模型测试 Prompt；AI 调用期间不持有数据库事务。"""
        variables = body.get("variables") if isinstance(body.get("variables"), dict) else {}
        content = body.get("content") if isinstance(body.get("content"), str) else None
        try:
            preview = await self._prompts.render_preview(key, variables, content=content)
        except NotFoundError as exc:
            raise exc
        if preview.get("missing_variables"):
            raise ValidationError(
                "缺少模板变量：" + "、".join(preview["missing_variables"])
            )
        if preview.get("error") or not preview.get("rendered"):
            raise ValidationError(str(preview.get("error") or "Prompt 渲染失败"))

        try:
            max_tokens = int(body.get("max_tokens") or 4096)
        except (TypeError, ValueError) as exc:
            raise ValidationError("max_tokens 必须是整数") from exc
        max_tokens = max(64, min(32768, max_tokens))
        raw_temperature = body.get("temperature", 0.4)
        try:
            temperature = float(raw_temperature)
        except (TypeError, ValueError) as exc:
            raise ValidationError("temperature 必须是数字") from exc
        temperature = max(0.0, min(2.0, temperature))
        json_mode = bool(body.get("json_mode", False))
        model_override = str(body.get("model_override") or body.get("model") or "").strip()

        config = await self._ai_config_for_test(model_override)
        provider = build_provider(config)
        request = GenerateRequest(
            prompt=preview["rendered"],
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=json_mode,
        )
        secrets = extract_secrets(config)
        params = {
            "max_tokens": max_tokens,
            "temperature": temperature,
            "json_mode": json_mode,
        }
        started = time.perf_counter()
        error_text = ""
        result = None
        try:
            result = await provider.generate(request)
        except Exception as exc:  # noqa: BLE001 记录脱敏错误并返回给 Studio
            error_text = redact_text(str(exc), secrets)
        latency_ms = int((time.perf_counter() - started) * 1000)
        model = (
            (result.model if result is not None else "")
            or getattr(provider, "model", "")
            or model_override
        )
        provider_name = (
            (result.provider if result is not None else "")
            or getattr(provider, "name", "")
            or ""
        )
        row = PromptTestRun(
            prompt_key=key,
            prompt_version=str(preview.get("version") or ""),
            prompt_hash=str(preview.get("content_hash") or ""),
            template_content=redact_text(str(preview.get("template_content") or ""), secrets),
            rendered_prompt=redact_text(str(preview.get("rendered") or ""), secrets),
            variables_snapshot=redact_value(variables, secrets),
            missing_variables=list(preview.get("missing_variables") or []),
            model=model,
            provider=provider_name,
            model_parameters=params,
            input_tokens=result.input_tokens if result is not None else None,
            output_tokens=result.output_tokens if result is not None else None,
            latency_ms=latency_ms,
            raw_output=redact_text(result.text if result is not None else "", secrets),
            error=error_text,
            redacted=True,
        )
        async with self._factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
        data = serialize_test_run(row)
        data.update(
            {
                "key": key,
                "template_source": preview.get("source"),
                "active_version": preview.get("active_version"),
                "variables": preview.get("variables"),
                "extra_variables": preview.get("extra_variables"),
                "model_output": data["raw_output"],
                "rendered_prompt": data["rendered_prompt"],
            }
        )
        if error_text:
            raise ExternalServiceError(f"模型调用失败：{error_text}")
        return data

    async def list_test_runs(self, *, key: str | None = None, limit: int = 30) -> dict[str, Any]:
        async with self._factory() as session:
            stmt = select(PromptTestRun).order_by(PromptTestRun.created_at.desc()).limit(
                max(1, min(100, limit))
            )
            if key:
                stmt = stmt.where(PromptTestRun.prompt_key == key)
            rows = (await session.execute(stmt)).scalars().all()
        return {"items": [serialize_test_run(row) for row in rows], "total": len(rows)}

    async def run_calls(self, job_id: str) -> dict[str, Any]:
        """回放某个 Run 的各阶段 Prompt：模板、变量、缺失变量、渲染结果、模型参数与原始输出。"""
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
        secrets = extract_secrets(job.config or {})
        stages: list[dict[str, Any]] = []
        for row in rows:
            trace = row.trace if isinstance(row.trace, dict) else {}
            raw_calls = trace.get("calls") if isinstance(trace.get("calls"), list) else []
            calls: list[dict[str, Any]] = []
            for call in raw_calls:
                if not isinstance(call, dict):
                    continue
                rendered = call.get("rendered_prompt") or call.get("prompt_content") or ""
                variables = call.get("variables_snapshot")
                calls.append(
                    {
                        "prompt_id": call.get("prompt_id") or call.get("prompt_key") or "",
                        "prompt_key": call.get("prompt_key") or "",
                        "prompt_version": call.get("prompt_version") or "",
                        "prompt_hash": call.get("prompt_hash") or "",
                        "template_content": call.get("template_content") or "",
                        "template_source": call.get("template_source") or "",
                        "rendered_prompt": redact_text(str(rendered), secrets),
                        "variables_snapshot": redact_value(
                            variables if isinstance(variables, dict) else {}, secrets
                        ),
                        "missing_variables": call.get("missing_variables") or [],
                        "model": call.get("model") or row.model or "",
                        "provider": call.get("provider") or row.provider_name or "",
                        "model_parameters": call.get("model_parameters") or {},
                        "input_tokens": call.get("input_tokens"),
                        "output_tokens": call.get("output_tokens"),
                        "latency_ms": call.get("latency_ms", call.get("duration_ms")),
                        "latency": call.get("latency_ms", call.get("duration_ms")),
                        "raw_output": redact_text(str(call.get("raw_output") or ""), secrets),
                        "error": call.get("error") or "",
                        "redacted": True,
                    }
                )
            stages.append(
                {
                    "stage_key": row.stage_key,
                    "stage_label": STAGE_LABELS.get(row.stage_key, row.stage_key),
                    "run_id": row.id,
                    "attempt": row.attempt,
                    "status": row.status,
                    "model": row.model,
                    "provider": row.provider_name,
                    "prompt_key": row.prompt_key,
                    "prompt_version": row.prompt_version,
                    "prompt_hash": row.prompt_hash,
                    "calls": calls,
                }
            )
        artifacts = job.artifacts or {}
        return {
            "job_id": job.id,
            "status": job.status,
            "model": job.model,
            "provider": job.provider_name,
            "article_type": job.article_type,
            "platform": job.platform,
            "target_words": job.target_words,
            "custom_instruction": job.custom_instruction,
            "style": {
                "author_profile": artifacts.get("author_profile"),
                "platform_profile": artifacts.get("platform_profile"),
                "resolution": artifacts.get("style_resolution"),
            },
            "stages": stages,
        }
