"""AIProvider 抽象（第九节）。

统一 generate() 入口；Provider 只负责「一次文本生成」，编排（多轮、
注入文章上下文等）属于 ai_service。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from mediaflow.core.errors import ExternalServiceError


@dataclass(frozen=True)
class GenerateRequest:
    prompt: str
    system: str | None = None
    max_tokens: int = 4096
    temperature: float | None = None
    # 结构化 JSON 阶段：请求模型强制返回 JSON 对象（OpenAI 兼容 response_format）
    json_mode: bool = False
    # 显式要求关闭思考模式（如去 AI 味：思考与正文共享 max_tokens，容易把正文挤没）
    disable_thinking: bool = False


@dataclass(frozen=True)
class GenerateResult:
    text: str
    model: str
    provider: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str | None = None
    raw: dict = field(default_factory=dict)


class AIProvider(ABC):
    """AI 生成抽象。所有实现必须可在事件循环中直接 await（内部用 httpx）。"""

    name: str = "abstract"

    @abstractmethod
    async def generate(self, request: GenerateRequest) -> GenerateResult:
        """执行一次生成；失败抛 MediaflowError 子类。"""

    @abstractmethod
    async def health_check(self) -> dict:
        """连通性自检（短超时），返回 {ok, message}。"""

    @property
    @abstractmethod
    def model(self) -> str: ...

    async def list_models(self) -> list[str]:
        """列出当前凭证可用的模型 ID（用于设置页下拉选择）；默认不支持。"""
        raise ExternalServiceError(f"{self.name} 不支持自动获取模型列表")
