"""生成阶段运行时：Prompt 渲染 + AI Provider 调用 + 可追溯记录。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult
from mediaflow.ai.json_reliability import (
    CallAttempt,
    CallPolicy,
    JsonCallError,
    call_json,
    call_text,
    resolve_capabilities,
    scan_json_output,
)
from mediaflow.generation.contracts import ModelCallRecord, StageFailure, failure_category
from mediaflow.generation.prompt_store import PromptStore
from mediaflow.generation.redaction import extract_secrets, redact_text, redact_value

# 结构化阶段的输出预算：编辑/审查类只返回局部修改，给整篇预算会放大截断与浪费。
# 初稿阶段不给额外上限——正文长度由用户 max_tokens 决定，截断由重试层抬预算兜底。
PROMPT_OUTPUT_BUDGETS: dict[str, int] = {
    "gen_editorial_revision": 4096,
    "gen_quick_take_rewrite": 4096,
    "gen_editorial_quality": 3072,
    "gen_platform_quality": 2048,
    "gen_quality_fix": 4096,
    "gen_title_planning": 2048,
    "gen_title_finalization": 2048,
    "gen_titles": 2048,
    "gen_paragraph_assist": 1536,
}
DEFAULT_JSON_ATTEMPTS = 3


def extract_json_object(text: str) -> dict[str, Any]:
    """从模型输出中提取 JSON 对象：容忍 ```json 围栏与前后说明文字。

    截断（结构未闭合）与语法错误分别报错：前者说明输出被截断，后者才是格式问题。
    """
    scan = scan_json_output(text)
    if scan.status == "ok" and scan.payload is not None:
        return scan.payload
    raw = (text or "").strip()
    if scan.status == "empty":
        raise StageFailure("empty_model_output", "模型返回空内容")
    if scan.status == "truncated":
        raise StageFailure(
            "output_truncated",
            f"模型输出 JSON 未闭合，疑似被 max_tokens 截断（前 120 字：{raw[:120]}）",
        )
    raise StageFailure(
        "invalid_model_json",
        f"模型输出不是合法 JSON 对象：{scan.detail}（前 120 字：{raw[:120]}）",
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

    def _model_parameters(self) -> dict[str, Any]:
        params = self.config_payload.get("model_parameters") or {}
        return params if isinstance(params, dict) else {}

    def _request(
        self, prompt: str, *, json_mode: bool, budget: int | None = None
    ) -> GenerateRequest:
        params = self._model_parameters()
        max_tokens = int(params.get("max_tokens") or 8192)
        if budget is not None:
            max_tokens = min(max_tokens, int(budget))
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
            # 只表达用户显式配置；是否真的能关闭思考由 Provider 能力表决定
            disable_thinking=bool(params.get("disable_thinking", False)),
        )

    def _call_policy(self, params: dict[str, Any]) -> CallPolicy:
        raw_attempts = params.get("json_max_attempts")
        try:
            attempts = int(raw_attempts) if raw_attempts is not None else DEFAULT_JSON_ATTEMPTS
        except (TypeError, ValueError):
            attempts = DEFAULT_JSON_ATTEMPTS
        return CallPolicy(max_attempts=attempts)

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

    async def _render(self, key: str, variables: dict[str, Any]) -> Any:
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
            return await self.prompt_store.render(
                key,
                variables,
                content_override=override_content,
                version_override=override_version,
            )
        except Exception as exc:  # noqa: BLE001
            raise StageFailure("prompt_render_failed", f"Prompt 渲染失败 {key}: {exc}") from exc

    def _attempt_record(
        self,
        *,
        key: str,
        rendered: Any,
        request: GenerateRequest,
        variables: dict[str, Any],
        secrets: list[str],
        attempt: CallAttempt,
        result: GenerateResult | None,
        attempts: list[CallAttempt],
    ) -> ModelCallRecord:
        """每次尝试都留一条记录：Token / 耗时 / finish_reason / 失败原因。"""
        return ModelCallRecord(
            prompt_key=key,
            prompt_version=rendered.version,
            prompt_hash=rendered.content_hash,
            template_content=redact_text(rendered.template_content, secrets),
            template_source=rendered.template_source,
            rendered_prompt=redact_text(rendered.text, secrets),
            variables_snapshot=redact_value(variables, secrets),
            missing_variables=list(rendered.missing_variables),
            raw_output=redact_text((result.text if result is not None else "") or "", secrets),
            model=(result.model if result is not None else "")
            or str(getattr(self.provider, "model", "") or ""),
            provider=(result.provider if result is not None else "")
            or str(getattr(self.provider, "name", "") or ""),
            model_parameters=self._request_parameters(request),
            input_tokens=attempt.input_tokens,
            output_tokens=attempt.output_tokens,
            duration_ms=attempt.duration_ms,
            finish_reason=attempt.finish_reason,
            truncated=bool(attempt.problem),
            attempts=[item.to_dict() for item in attempts],
            error=attempt.error_code or attempt.problem,
        )

    async def _invoke(
        self, key: str, variables: dict[str, Any], *, json_mode: bool
    ) -> tuple[dict[str, Any] | None, str, ModelCallRecord]:
        rendered = await self._render(key, variables)
        params = self._model_parameters()
        budget = PROMPT_OUTPUT_BUDGETS.get(key)
        request = self._request(rendered.text, json_mode=json_mode, budget=budget)
        secrets = self._secrets()
        capabilities = resolve_capabilities(self.provider)
        policy = self._call_policy(params)
        records: list[ModelCallRecord] = []
        attempts: list[CallAttempt] = []

        def _on_attempt(attempt: CallAttempt, result: GenerateResult | None) -> None:
            attempts.append(attempt)
            records.append(
                self._attempt_record(
                    key=key,
                    rendered=rendered,
                    request=request,
                    variables=variables,
                    secrets=secrets,
                    attempt=attempt,
                    result=result,
                    attempts=list(attempts),
                )
            )

        caller = call_json if json_mode else call_text
        try:
            outcome = await caller(
                self.provider,
                request,
                capabilities=capabilities,
                policy=policy,
                on_attempt=_on_attempt,
            )
        except JsonCallError as exc:
            self.calls.extend(records)
            raise self._stage_failure(exc) from exc
        self.calls.extend(records)
        record = self.calls[-1] if self.calls else records[-1]
        return outcome.payload, outcome.text, record

    @staticmethod
    def _stage_failure(exc: JsonCallError) -> StageFailure:
        code = exc.code or "model_call_failed"
        return StageFailure(
            code,
            exc.message,
            category=failure_category(code),
        )

    async def complete_json(
        self, prompt_key: str, variables: dict[str, Any]
    ) -> tuple[dict[str, Any], ModelCallRecord]:
        payload, _text, record = await self._invoke(prompt_key, variables, json_mode=True)
        if payload is None:
            raise StageFailure(
                "invalid_model_json",
                f"{prompt_key} 未返回可用 JSON 对象",
            )
        return payload, record

    async def complete_text(
        self, prompt_key: str, variables: dict[str, Any]
    ) -> tuple[str, ModelCallRecord]:
        _payload, text, record = await self._invoke(prompt_key, variables, json_mode=False)
        return text.strip(), record

    def record(self, **kwargs: Any) -> None:  # 测试钩子预留
        _ = kwargs
