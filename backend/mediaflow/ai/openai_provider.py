"""OpenAI 与 OpenAI-Compatible Provider（httpx 直连，不引 SDK）。

- OpenAIProvider：官方 https://api.openai.com/v1/chat/completions
- OpenAICompatibleProvider：任意兼容接口（自定义 base_url，如本地 LLM）
两者请求/响应结构一致，仅默认 base_url 不同。
"""

from __future__ import annotations

import logging

import httpx

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult
from mediaflow.core.errors import ExternalServiceError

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
        body: dict = {
            "model": self._model,
            "messages": messages,
            "max_tokens": request.max_tokens,
        }
        if request.temperature is not None:
            body["temperature"] = request.temperature
        return body

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    self._endpoint(), headers=self._headers(), json=self._body(request)
                )
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"{self.name} 请求失败: {exc}") from exc

        if resp.status_code >= 400:
            detail = self._extract_error(resp)
            raise ExternalServiceError(f"{self.name} 返回 {resp.status_code}: {detail}")

        data = resp.json()
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ExternalServiceError(f"{self.name} 响应结构异常: {data}") from exc

        usage = data.get("usage") or {}
        return GenerateResult(
            text=text,
            model=data.get("model") or self._model,
            provider=self.name,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            finish_reason=choice.get("finish_reason"),
            raw={"usage": usage},
        )

    async def health_check(self) -> dict:
        try:
            result = await self.generate(
                GenerateRequest(prompt="ping", max_tokens=8)
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}
        return {"ok": True, "message": f"连通正常，模型 {result.model}"}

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
