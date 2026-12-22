"""阶段契约：显式输入依赖、输出 Schema、统一错误分类与调用记录。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from mediaflow.generation.context import StageInputView


class StageFailure(Exception):
    """阶段执行失败：带稳定错误码，便于 UI/API 定位根因。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ModelCallRecord:
    prompt_key: str
    prompt_version: str
    prompt_hash: str
    rendered_prompt: str
    raw_output: str
    model: str
    provider: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    duration_ms: int = 0
    error: str = ""
    template_content: str = ""
    template_source: str = ""
    variables_snapshot: dict[str, Any] = field(default_factory=dict)
    missing_variables: list[str] = field(default_factory=list)
    model_parameters: dict[str, Any] = field(default_factory=dict)
    redacted: bool = True

    def to_trace(self) -> dict[str, Any]:
        return {
            "prompt_id": self.prompt_key,
            "prompt_key": self.prompt_key,
            "prompt_version": self.prompt_version,
            "prompt_hash": self.prompt_hash,
            "template_content": self.template_content,
            "template_source": self.template_source,
            "rendered_prompt": self.rendered_prompt,
            "prompt_content": self.rendered_prompt,
            "prompt_chars": len(self.rendered_prompt),
            "variables_snapshot": self.variables_snapshot,
            "missing_variables": self.missing_variables,
            "raw_output": self.raw_output,
            "model": self.model,
            "provider": self.provider,
            "model_parameters": self.model_parameters,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "latency_ms": self.duration_ms,
            "latency": self.duration_ms,
            "duration_ms": self.duration_ms,
            "error": self.error,
            "redacted": self.redacted,
        }


@dataclass
class StageRuntimeProtocol:
    """阶段运行时依赖（AI 调用/提示词渲染）。测试可注入假实现。"""

    async def complete_json(
        self, prompt_key: str, variables: dict[str, Any]
    ) -> tuple[dict[str, Any], ModelCallRecord]: ...

    async def complete_text(
        self, prompt_key: str, variables: dict[str, Any]
    ) -> tuple[str, ModelCallRecord]: ...

    def record(self, **kwargs: Any) -> None: ...


class Stage(ABC):
    key: str
    label: str
    reads: tuple[str, ...]
    writes: str
    output_model: type[BaseModel]

    @abstractmethod
    async def run(self, inputs: StageInputView, runtime: StageRuntimeProtocol) -> BaseModel:
        raise NotImplementedError


@dataclass
class StageExecutionResult:
    stage_key: str
    status: str
    output: dict[str, Any] | None = None
    error_code: str = ""
    error_message: str = ""
    duration_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    provider: str = ""
    prompt_key: str = ""
    prompt_version: str = ""
    prompt_hash: str = ""
    call_traces: list[dict[str, Any]] = field(default_factory=list)
