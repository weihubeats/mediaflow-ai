"""新生成架构测试辅助：基于 Mock 产物的可编排 ScriptedProvider。"""

from __future__ import annotations

from collections.abc import Callable

from mediaflow.ai.base import GenerateRequest, GenerateResult
from mediaflow.ai.mock import _STAGE_RE, MockProvider

__all__ = ["ScriptedProvider", "stage_of"]


def stage_of(prompt: str) -> str:
    match = _STAGE_RE.search(prompt or "")
    return match.group(1) if match else ""


class ScriptedProvider(MockProvider):
    """记录每次调用阶段；可按阶段注入失败或自定义输出（离线可控）。"""

    name = "scripted"

    def __init__(
        self,
        *,
        fail_stages: set[str] | None = None,
        overrides: dict[str, Callable[[str], str] | str] | None = None,
        model: str = "scripted-1",
        delay_seconds: float = 0.001,
    ):
        super().__init__(model=model, delay_seconds=delay_seconds)
        self.fail_stages = set(fail_stages or set())
        self.overrides = dict(overrides or {})
        self.calls: list[str] = []
        self.prompts: dict[str, list[str]] = {}

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        import asyncio

        if self._delay > 0:
            await asyncio.sleep(self._delay)
        prompt = request.prompt or ""
        stage = stage_of(prompt)
        self.calls.append(stage)
        self.prompts.setdefault(stage, []).append(prompt)
        if stage in self.fail_stages:
            raise RuntimeError(f"模拟阶段失败: {stage}")
        override = self.overrides.get(stage)
        if override is not None:
            text = override(prompt) if callable(override) else override
        else:
            text = self._compose(stage, prompt)
        return GenerateResult(
            text=text,
            model=self.model,
            provider=self.name,
            input_tokens=len(prompt),
            output_tokens=len(text),
            finish_reason="stop",
        )

    async def health_check(self) -> dict:
        return {"ok": True, "message": "scripted ok"}
