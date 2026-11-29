"""Mock Provider：零依赖离线可用，测试与未配置 API Key 时的默认实现。"""

from __future__ import annotations

import asyncio

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult


class MockProvider(AIProvider):
    name = "mock"

    def __init__(self, *, model: str = "mock-1", delay_seconds: float = 0.05):
        self._model = model
        self._delay = delay_seconds

    @property
    def model(self) -> str:
        return self._model

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        await asyncio.sleep(self._delay)  # 模拟网络延迟
        text = self._compose(request.prompt)
        return GenerateResult(
            text=text,
            model=self._model,
            provider=self.name,
            input_tokens=len(request.prompt),
            output_tokens=len(text),
            finish_reason="stop",
        )

    async def health_check(self) -> dict:
        return {"ok": True, "message": "Mock provider 始终可用（离线演示模式）"}

    def _compose(self, prompt: str) -> str:
        head = prompt.strip().splitlines()[0][:60] if prompt.strip() else "（无提示词）"
        return (
            f"# 模拟生成：{head}\n\n"
            "这是一篇由 Mock Provider 生成的演示文稿，用于在未配置真实 AI 服务时"
            "跑通全流程。内容结构如下：\n\n"
            "## 背景与动机\n\n"
            f"围绕主题「{head}」，本段会展开背景说明与写作动机，"
            "替换为真实 Provider 后将输出模型生成的内容。\n\n"
            "## 核心观点\n\n"
            "1. 观点一：先给结论，再给论据；\n"
            "2. 观点二：用具体例子支撑；\n"
            "3. 观点三：指出常见误区。\n\n"
            "## 小结\n\n"
            "Mock 输出结束。"
        )
