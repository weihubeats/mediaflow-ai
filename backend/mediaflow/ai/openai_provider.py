"""OpenAI 与 OpenAI-Compatible Provider（httpx 直连，不引 SDK）。

- OpenAIProvider：官方 https://api.openai.com/v1/chat/completions
- OpenAICompatibleProvider：任意兼容接口（自定义 base_url，如本地 LLM）
两者请求/响应结构一致，仅默认 base_url 不同。
"""

from __future__ import annotations

import logging

import httpx

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult
from mediaflow.ai.json_reliability import (
    TRUNCATION_FINISH_REASONS,
    ModelCapabilities,
    capabilities_for,
)
from mediaflow.core.errors import ExternalServiceError, ProviderTransientError

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 120


class _OpenAIStyleProvider(AIProvider):
    """chat/completions 协议公共实现。"""

    name = "openai-style"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ):
        if not api_key:
            raise ExternalServiceError(f"{self.name} 缺少 API Key，请先在设置中配置")
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds

    @property
    def model(self) -> str:
        return self._model

    @property
    def base_url(self) -> str:
        return self._base_url

    def capabilities(self) -> ModelCapabilities:
        return capabilities_for(self.name, self._model, base_url=self._base_url)

    def _endpoint(self) -> str:
        return f"{self._base_url}/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    def _body(self, request: GenerateRequest) -> dict:
        messages: list[dict] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages.append({"role": "user", "content": request.prompt})
        capabilities = self.capabilities()
        body: dict = {
            "model": self._model,
            "messages": messages,
            capabilities.max_tokens_parameter: request.max_tokens,
        }
        if request.temperature is not None and capabilities.supports_temperature:
            body["temperature"] = request.temperature
        if request.json_mode and capabilities.supports_json_mode:
            body["response_format"] = {"type": "json_object"}
        body.update(self._extra_body(request))
        return body

    def _extra_body(self, request: GenerateRequest) -> dict:
        """模型专属扩展参数（默认无）。"""
        return {}

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    self._endpoint(), headers=self._headers(), json=self._body(request)
                )
        except httpx.HTTPError as exc:
            raise ProviderTransientError(f"{self.name} 请求失败: {exc}") from exc

        if resp.status_code >= 400:
            detail = self._extract_error(resp)
            error_cls = (
                ProviderTransientError
                if _is_transient_status(resp.status_code)
                else ExternalServiceError
            )
            raise error_cls(f"{self.name} 返回 {resp.status_code}: {detail}")

        data = resp.json()
        try:
            choice = data["choices"][0]
            message = choice.get("message") or {}
            # 推理模型可能只返回 reasoning 而没有 content 字段，不能按缺失键处理成结构异常
            text = message.get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ExternalServiceError(f"{self.name} 响应结构异常: {data}") from exc

        usage = data.get("usage") or {}
        finish_reason = choice.get("finish_reason")
        if not str(text).strip():
            reasoning = message.get("reasoning") or message.get("reasoning_content") or ""
            reasoning_tokens = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
            hints = [f"finish_reason={finish_reason}"]
            if reasoning_tokens is not None:
                hints.append(f"reasoning_tokens={reasoning_tokens}")
            if reasoning:
                hints.append(f"reasoning_chars={len(str(reasoning))}")
            raise ExternalServiceError(
                f"{self.name} 返回空内容（{'，'.join(hints)}），"
                "可能是思考过程耗尽了 max_tokens；请提高 max_tokens 或关闭模型思考模式"
            )
        return GenerateResult(
            text=text,
            model=data.get("model") or self._model,
            provider=self.name,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            finish_reason=finish_reason,
            raw={
                "usage": usage,
                "finish_reason": finish_reason,
                # Provider 明确的截断状态：兼容层只需看这个标记，不必重新猜
                "truncated": str(finish_reason or "").lower() in TRUNCATION_FINISH_REASONS,
                "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get(
                    "reasoning_tokens"
                ),
            },
        )

    async def health_check(self) -> dict:
        try:
            # 推理模型会先消耗 reasoning token，max_tokens=8 会导致仅返回 reasoning、没有正文
            result = await self.generate(
                GenerateRequest(prompt="ping，只回复 pong", max_tokens=1024)
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}
        if not result.text.strip():
            return {"ok": False, "message": "连通成功但模型返回空内容（可能被 max_tokens 截断）"}
        return {"ok": True, "message": f"连通正常，模型 {result.model}"}

    async def list_models(self) -> list[str]:
        """GET {base_url}/models 拉取该接口可用模型 ID（OpenAI 兼容协议）。"""
        url = f"{self._base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=min(self._timeout, 30)) as client:
                resp = await client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"{self.name} 获取模型列表失败: {exc}") from exc
        if resp.status_code >= 400:
            detail = self._extract_error(resp)
            raise ExternalServiceError(f"{self.name} 返回 {resp.status_code}: {detail}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise ExternalServiceError(f"{self.name} 模型列表响应不是合法 JSON") from exc
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise ExternalServiceError(f"{self.name} 模型列表响应结构异常")
        models: list[str] = []
        for item in items:
            if isinstance(item, str):
                model_id = item
            elif isinstance(item, dict):
                model_id = item.get("id") or item.get("name") or ""
            else:
                model_id = ""
            model_id = str(model_id).strip()
            if model_id and model_id not in models:
                models.append(model_id)
        return models

    @staticmethod
    def _extract_error(resp: httpx.Response) -> str:
        try:
            data = resp.json()
            err = data.get("error")
            if isinstance(err, dict):
                return str(err.get("message") or data)
            return str(data)
        except Exception:  # noqa: BLE001
            return resp.text[:300]


def _is_transient_status(status_code: int) -> bool:
    """429 限流与 5xx/408 属于可重试；401/403/404/422 是配置问题，重试无意义。"""
    return status_code in {408, 409, 425, 429} or status_code >= 500


class OpenAIProvider(_OpenAIStyleProvider):
    name = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gpt-4o-mini",
        base_url: str = "https://api.openai.com/v1",
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ):
        super().__init__(
            api_key=api_key, model=model, base_url=base_url, timeout_seconds=timeout_seconds
        )


class OpenAICompatibleProvider(_OpenAIStyleProvider):
    """OpenAI-Compatible：任意自定义 base_url（本地 LLM、中转服务等）。"""

    name = "openai_compatible"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ):
        if not base_url:
            raise ExternalServiceError("OpenAI-Compatible Provider 需要配置 base_url")
        super().__init__(
            api_key=api_key or "not-needed",
            model=model,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
        )

    def _extra_body(self, request: GenerateRequest) -> dict:
        """思考开关只对能力表声明支持的模型下发（不再对所有模型无条件关闭）。

        - always_disabled（如商汤 SenseNova 默认常开思考）：总是显式关闭；
        - toggle（如 DeepSeek 思考模型）：由运行时按 JSON 模式或用户配置决定，
          是否关闭已体现在 request.disable_thinking 上。
        """
        capabilities = self.capabilities()
        if capabilities.thinking_mode == "unsupported":
            return {}
        disable = (
            capabilities.thinking_mode == "always_disabled"
            or request.disable_thinking
            or (request.json_mode and capabilities.disable_thinking_when_json)
        )
        if disable:
            return {"thinking": {"type": "disabled"}}
        return {}
