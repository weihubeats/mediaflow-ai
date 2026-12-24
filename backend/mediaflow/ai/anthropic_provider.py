"""Anthropic Provider：直连 /v1/messages。"""

from __future__ import annotations

import httpx

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult
from mediaflow.ai.json_reliability import ModelCapabilities, capabilities_for
from mediaflow.core.errors import ExternalServiceError, ProviderTransientError

DEFAULT_BASE_URL = "https://api.anthropic.com"
API_VERSION = "2023-06-01"
DEFAULT_TIMEOUT_SECONDS = 120


class AnthropicProvider(AIProvider):
    name = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "claude-sonnet-4-20250514",
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ):
        if not api_key:
            raise ExternalServiceError("anthropic 缺少 API Key，请先在设置中配置")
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

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        body: dict = {
            "model": self._model,
            "max_tokens": request.max_tokens,
            "messages": [{"role": "user", "content": request.prompt}],
        }
        if request.system:
            body["system"] = request.system
        if request.temperature is not None:
            body["temperature"] = request.temperature

        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": API_VERSION,
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/v1/messages", headers=headers, json=body
                )
        except httpx.HTTPError as exc:
            raise ProviderTransientError(f"anthropic 请求失败: {exc}") from exc

        if resp.status_code >= 400:
            try:
                detail = resp.json().get("error", {}).get("message", resp.text[:300])
            except Exception:  # noqa: BLE001
                detail = resp.text[:300]
            error_cls = (
                ProviderTransientError
                if resp.status_code in {408, 409, 425, 429} or resp.status_code >= 500
                else ExternalServiceError
            )
            raise error_cls(f"anthropic 返回 {resp.status_code}: {detail}")

        data = resp.json()
        blocks = data.get("content") or []
        text = "".join(block.get("text", "") for block in blocks if block.get("type") == "text")
        usage = data.get("usage") or {}
        return GenerateResult(
            text=text,
            model=data.get("model") or self._model,
            provider=self.name,
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            finish_reason=data.get("stop_reason"),
            raw={
                "usage": usage,
                "finish_reason": data.get("stop_reason"),
                # Anthropic 用 stop_reason=max_tokens 表达输出被截断
                "truncated": data.get("stop_reason") == "max_tokens",
            },
        )

    async def health_check(self) -> dict:
        try:
            result = await self.generate(GenerateRequest(prompt="ping", max_tokens=8))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": str(exc)}
        return {"ok": True, "message": f"连通正常，模型 {result.model}"}

    async def list_models(self) -> list[str]:
        """GET /v1/models 拉取可用 Claude 模型 ID（Anthropic 分页最多取 5 页）。"""
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": API_VERSION,
        }
        models: list[str] = []
        after_id = ""
        for _ in range(5):
            params: dict[str, str | int] = {"limit": 1000}
            if after_id:
                params["after_id"] = after_id
            try:
                async with httpx.AsyncClient(timeout=min(self._timeout, 30)) as client:
                    resp = await client.get(
                        f"{self._base_url}/v1/models", headers=headers, params=params
                    )
            except httpx.HTTPError as exc:
                raise ExternalServiceError(f"anthropic 获取模型列表失败: {exc}") from exc
            if resp.status_code >= 400:
                try:
                    detail = resp.json().get("error", {}).get("message", resp.text[:300])
                except Exception:  # noqa: BLE001
                    detail = resp.text[:300]
                raise ExternalServiceError(f"anthropic 返回 {resp.status_code}: {detail}")
            data = resp.json()
            for item in data.get("data") or []:
                if isinstance(item, dict):
                    model_id = str(item.get("id") or "").strip()
                    if model_id and model_id not in models:
                        models.append(model_id)
            if not data.get("has_more") or not data.get("last_id"):
                break
            after_id = str(data["last_id"])
        return models
