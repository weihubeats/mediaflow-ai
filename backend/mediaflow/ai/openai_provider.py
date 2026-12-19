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
        if request.json_mode:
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
            raise ExternalServiceError(f"{self.name} 请求失败: {exc}") from exc

        if resp.status_code >= 400:
            detail = self._extract_error(resp)
            raise ExternalServiceError(f"{self.name} 返回 {resp.status_code}: {detail}")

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
            raw={"usage": usage},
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
        """思考模型在结构化阶段显式关闭思考，避免耗尽正文 token 导致 JSON 截断。

        - 商汤 SenseNova：默认开启思考，所有阶段都关闭（沿用既有行为）。
        - DeepSeek V4 系列：思考默认开启且 effort=high，思考与正文共享 max_tokens；
          JSON 阶段对输出完整性要求高，关闭思考后输出稳定且更省 token。
          非 JSON 阶段保留思考，写作质量不受影响。
        """
        host = ""
        try:
            from urllib.parse import urlparse

            host = (urlparse(self._base_url).hostname or "").lower()
        except ValueError:
            host = ""
        model = (self._model or "").lower()
        if host == "token.sensenova.cn" or "sensenova" in model:
            return {"thinking": {"type": "disabled"}}
        if (request.json_mode or request.disable_thinking) and (
            host in {"api.deepseek.com", "maas-api.antdigital.com"} and "deepseek" in model
        ):
            return {"thinking": {"type": "disabled"}}
        return {}
