"""生成阶段运行时：Prompt 渲染 + AI Provider 调用 + 可追溯记录。"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

from mediaflow.ai.base import AIProvider, GenerateRequest
from mediaflow.core.errors import MediaflowError
from mediaflow.generation.contracts import ModelCallRecord, StageFailure
from mediaflow.generation.prompt_store import PromptStore
from mediaflow.generation.redaction import extract_secrets, redact_text, redact_value
from mediaflow.tasks.context import TaskCancelledError


def extract_json_object(text: str) -> dict[str, Any]:
    """从模型输出中提取 JSON 对象：容忍 ```json 围栏与前后说明文字。"""
    raw = (text or "").strip()
    if not raw:
        raise StageFailure("empty_model_output", "模型返回空内容")
    fenced = raw
    if "```" in raw:
        blocks = raw.split("```")
        for block in blocks:
            candidate = block.strip()
            if candidate.startswith("json"):
                candidate = candidate[4:].strip()
            if candidate.startswith("{") and candidate.endswith("}"):
                fenced = candidate
                break
    for candidate in (raw, fenced):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    start = fenced.find("{")
    end = fenced.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(fenced[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    raise StageFailure(
        "invalid_model_json",
        f"模型输出不是合法 JSON 对象（前 120 字：{raw[:120]}）",
    )


class GenerationRuntime:
    def __init__(
        self,
        provider: AIProvider,
        prompt_store: PromptStore,
        *,
        config_payload: dict[str, Any] | None = None,
        job_id: str = "",
        source_loader: Callable[[Any], Awaitable[Any]] | None = None,
        article_writer: Callable[[str | None, Any, Any, Any], Awaitable[str]] | None = None,
    ):
        self.provider = provider
        self.prompt_store = prompt_store
        self.config_payload = config_payload or {}
        self.job_id = job_id
        self.calls: list[ModelCallRecord] = []
        self._source_loader = source_loader
        self._article_writer = article_writer

    async def collect_sources(self, task_config: Any) -> Any:
        if self._source_loader is None:
            raise StageFailure("source_loader_missing", "未配置素材采集依赖")
        return await self._source_loader(task_config)

    async def persist_article(
        self,
        existing_article_id: str | None,
        final_article: Any,
        task_config: Any,
        validation_report: Any,
    ) -> str:
        if self._article_writer is None:
            raise StageFailure("article_writer_missing", "未配置文章落库依赖")
        return await self._article_writer(
            existing_article_id, final_article, task_config, validation_report
        )

    def _request(self, prompt: str, *, json_mode: bool) -> GenerateRequest:
        params = self.config_payload.get("model_parameters") or {}
        if not isinstance(params, dict):
            params = {}
        max_tokens = int(params.get("max_tokens") or 8192)
        raw_temp = params.get("temperature", 0.4)
        try:
            temperature = float(raw_temp) if raw_temp is not None else None
        except (TypeError, ValueError):
            temperature = 0.4
        return GenerateRequest(
            prompt=prompt,
            max_tokens=max_tokens,
            json_mode=json_mode,
            temperature=temperature,
            disable_thinking=bool(params.get("disable_thinking", False)),
        )

    def _secrets(self) -> list[str]:
        return extract_secrets(self.config_payload)

    @staticmethod
    def _request_parameters(request: GenerateRequest) -> dict[str, Any]:
        return {
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "json_mode": request.json_mode,
            "disable_thinking": request.disable_thinking,
        }

    async def _invoke(self, key: str, variables: dict[str, Any], *, json_mode: bool) -> tuple[str, ModelCallRecord]:
        override = (self.config_payload.get("prompt_overrides") or {}).get(key)
        override_content: str | None = None
        override_version: str | None = None
        if isinstance(override, str) and override.strip():
            override_content = override
        elif isinstance(override, dict):
            raw_content = override.get("content")
            if isinstance(raw_content, str) and raw_content.strip():
                override_content = raw_content
                raw_version = override.get("version")
                if raw_version:
                    override_version = str(raw_version)
        try:
            rendered = await self.prompt_store.render(
                key,
                variables,
                content_override=override_content,
                version_override=override_version,
            )
        except Exception as exc:  # noqa: BLE001
            raise StageFailure("prompt_render_failed", f"Prompt 渲染失败 {key}: {exc}") from exc
        request = self._request(rendered.text, json_mode=json_mode)
        secrets = self._secrets()
        started = time.perf_counter()
        try:
            result = await self.provider.generate(request)
        except TaskCancelledError:
            raise
        except MediaflowError as exc:
            self._record_failure(
                key, rendered, request, variables, secrets, started, "model_call_failed"
            )
            raise StageFailure("model_call_failed", f"模型调用失败: {exc.message}") from exc
        except Exception as exc:  # noqa: BLE001
            self._record_failure(
                key, rendered, request, variables, secrets, started, "model_call_failed"
            )
            raise StageFailure("model_call_failed", f"模型调用失败: {exc}") from exc
        duration_ms = int((time.perf_counter() - started) * 1000)
        record = ModelCallRecord(
            prompt_key=key,
            prompt_version=rendered.version,
            prompt_hash=rendered.content_hash,
            template_content=redact_text(rendered.template_content, secrets),
            template_source=rendered.template_source,
            rendered_prompt=redact_text(rendered.text, secrets),
            variables_snapshot=redact_value(variables, secrets),
            missing_variables=list(rendered.missing_variables),
            raw_output=redact_text(result.text or "", secrets),
            model=result.model or getattr(self.provider, "model", ""),
            provider=result.provider or getattr(self.provider, "name", ""),
            model_parameters=self._request_parameters(request),
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            duration_ms=duration_ms,
        )
        self.calls.append(record)
        return result.text or "", record

    def _record_failure(
        self,
        key: str,
        rendered: Any,
        request: GenerateRequest,
        variables: dict[str, Any],
        secrets: list[str],
        started: float,
        error: str,
    ) -> None:
        """模型调用失败也要留下 Prompt/变量/模型/参数/错误记录，便于定位根因。"""
        self.calls.append(
            ModelCallRecord(
                prompt_key=key,
                prompt_version=rendered.version,
                prompt_hash=rendered.content_hash,
                template_content=redact_text(rendered.template_content, secrets),
                template_source=rendered.template_source,
                rendered_prompt=redact_text(rendered.text, secrets),
                variables_snapshot=redact_value(variables, secrets),
                missing_variables=list(rendered.missing_variables),
                raw_output="",
                model=str(getattr(self.provider, "model", "") or ""),
                provider=str(getattr(self.provider, "name", "") or ""),
                model_parameters=self._request_parameters(request),
                duration_ms=int((time.perf_counter() - started) * 1000),
                error=error,
            )
        )

    async def complete_json(
        self, prompt_key: str, variables: dict[str, Any]
    ) -> tuple[dict[str, Any], ModelCallRecord]:
        text, record = await self._invoke(prompt_key, variables, json_mode=True)
        try:
            payload = extract_json_object(text)
        except StageFailure as exc:
            record.error = exc.code
            raise
        return payload, record

    async def complete_text(
        self, prompt_key: str, variables: dict[str, Any]
    ) -> tuple[str, ModelCallRecord]:
        text, record = await self._invoke(prompt_key, variables, json_mode=False)
        return text.strip(), record

    def record(self, **kwargs: Any) -> None:  # 测试钩子预留
        _ = kwargs
