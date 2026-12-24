"""阶段契约：显式输入依赖、输出 Schema、质量合同、统一错误分类与调用记录。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from mediaflow.generation.context import StageInputView


class FailureCategory(StrEnum):
    """失败类别：模型调用、JSON 解析、内容应用等必须分开记录。"""

    INPUT = "input"
    MODEL_CALL = "model_call"
    JSON_PARSE = "json_parse"
    SCHEMA = "schema"
    CONTENT_APPLICATION = "content_application"
    QUALITY_GATE = "quality_gate"
    CANCELLED = "cancelled"
    INTERNAL = "internal"


class FailureDisposition(StrEnum):
    """失败后的处理方式。"""

    RETRY_STAGE = "retry_stage"
    RETRY_FROM_STAGE = "retry_from_stage"
    MANUAL_FIX = "manual_fix"
    NO_RETRY = "no_retry"


_FAILURE_CATEGORY_BY_CODE: dict[str, FailureCategory] = {
    "missing_input": FailureCategory.INPUT,
    "invalid_task_config": FailureCategory.INPUT,
    "missing_material": FailureCategory.INPUT,
    "source_collection_failed": FailureCategory.INPUT,
    "model_call_failed": FailureCategory.MODEL_CALL,
    "model_call_rejected": FailureCategory.MODEL_CALL,
    "output_truncated": FailureCategory.MODEL_CALL,
    "empty_model_output": FailureCategory.MODEL_CALL,
    "prompt_render_failed": FailureCategory.INTERNAL,
    "invalid_model_json": FailureCategory.JSON_PARSE,
    "invalid_stage_output": FailureCategory.SCHEMA,
    "invalid_outline": FailureCategory.CONTENT_APPLICATION,
    "invalid_title_set": FailureCategory.CONTENT_APPLICATION,
    "invalid_draft": FailureCategory.CONTENT_APPLICATION,
    "content_application_failed": FailureCategory.CONTENT_APPLICATION,
    "persist_failed": FailureCategory.CONTENT_APPLICATION,
    "quality_blocked": FailureCategory.QUALITY_GATE,
    "stage_exception": FailureCategory.INTERNAL,
    "cancelled": FailureCategory.CANCELLED,
}

_NON_RETRYABLE_CODES = {
    "missing_material",
    "invalid_task_config",
    "model_call_rejected",
    "unknown_stage",
    "cancelled",
}


def failure_category(code: str) -> FailureCategory:
    return _FAILURE_CATEGORY_BY_CODE.get(code, FailureCategory.INTERNAL)


def is_retryable_failure(code: str) -> bool:
    """错误码是否允许重试（缺素材/配置错误/取消等重试无意义）。"""
    return bool(code) and code not in _NON_RETRYABLE_CODES


class StageFailure(Exception):
    """阶段执行失败：带稳定错误码与类别，便于 UI/API 定位根因与决定重试方式。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        category: FailureCategory | str | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.category = FailureCategory(category) if category else failure_category(code)
        self.retryable = code not in _NON_RETRYABLE_CODES


@dataclass(frozen=True)
class StageWarning:
    """阶段可接受的警告：不阻断流水线，但必须出现在阶段 Trace 里。"""

    code: str
    message: str
    severity: str = "warning"
    location: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "location": self.location,
            "details": self.details,
        }


@dataclass(frozen=True)
class StageQualityContract:
    """阶段质量合同：输入、输出、质量条件、可接受警告、失败条件与处理方式。"""

    stage_key: str
    label: str
    inputs: tuple[str, ...]
    output_schema: str
    quality_conditions: tuple[str, ...]
    accepted_warnings: tuple[str, ...]
    failure_conditions: tuple[str, ...]
    failure_disposition: str
    blocks_downstream: bool = True
    resumable: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage_key": self.stage_key,
            "label": self.label,
            "inputs": list(self.inputs),
            "output_schema": self.output_schema,
            "quality_conditions": list(self.quality_conditions),
            "accepted_warnings": list(self.accepted_warnings),
            "failure_conditions": list(self.failure_conditions),
            "failure_disposition": self.failure_disposition,
            "blocks_downstream": self.blocks_downstream,
            "resumable": self.resumable,
        }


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
    finish_reason: str = ""
    truncated: bool = False
    # 同一次逻辑调用内每次尝试的 Token/耗时/失败原因（含成功那一次）
    attempts: list[dict[str, Any]] = field(default_factory=list)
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
            "finish_reason": self.finish_reason,
            "truncated": self.truncated,
            "attempts": self.attempts,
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

    # 质量合同：每个阶段必须声明（默认值只覆盖最通用的条件）。
    quality_conditions: tuple[str, ...] = ("输出必须通过阶段 Schema 校验",)
    accepted_warnings: tuple[str, ...] = ()
    failure_conditions: tuple[str, ...] = ()
    failure_disposition: str = FailureDisposition.RETRY_FROM_STAGE.value
    blocks_downstream: bool = True
    resumable: bool = True

    @abstractmethod
    async def run(self, inputs: StageInputView, runtime: StageRuntimeProtocol) -> BaseModel:
        raise NotImplementedError

    def contract(self) -> StageQualityContract:
        return StageQualityContract(
            stage_key=self.key,
            label=self.label,
            inputs=tuple(self.reads),
            output_schema=self.output_model.__name__,
            quality_conditions=self.quality_conditions,
            accepted_warnings=self.accepted_warnings,
            failure_conditions=self.failure_conditions,
            failure_disposition=self.failure_disposition,
            blocks_downstream=self.blocks_downstream,
            resumable=self.resumable,
        )

    def assess(self, output: BaseModel) -> list[StageWarning]:
        """确定性质量评估：把报告中的问题转成可定位警告，绝不静默吞掉。

        只读取产物，不改写产物；警告写入阶段 Trace，供 API/UI 定位具体问题。
        """
        warnings: list[StageWarning] = []
        seen: set[tuple[str, str]] = set()
        for issue in getattr(output, "issues", ()) or ():
            code = str(getattr(issue, "code", "") or "quality_issue")
            message = str(getattr(issue, "message", "") or "")
            key = (code, message)
            if key in seen:
                continue
            seen.add(key)
            warnings.append(
                StageWarning(
                    code=code,
                    message=message,
                    severity=str(getattr(issue, "severity", "warning") or "warning"),
                    location=str(getattr(issue, "location", "") or ""),
                    details={"fix_suggestion": str(getattr(issue, "fix_suggestion", "") or "")},
                )
            )
        status = str(getattr(output, "status", "") or "")
        if status in {"WARNING", "BLOCKED"}:
            key = (f"quality_{status.lower()}", "")
            if key not in seen:
                warnings.append(
                    StageWarning(
                        code=f"quality_{status.lower()}",
                        message=str(getattr(output, "summary", "") or f"质量检查结果 {status}"),
                        severity="blocker" if status == "BLOCKED" else "warning",
                        details={"quality_status": status},
                    )
                )
        return warnings[:30]


@dataclass
class StageExecutionResult:
    stage_key: str
    status: str
    output: dict[str, Any] | None = None
    warnings: list[dict[str, Any]] = field(default_factory=list)
    failure_category: str = ""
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
