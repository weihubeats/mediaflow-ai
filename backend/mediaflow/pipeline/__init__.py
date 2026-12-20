"""Pipeline 包：延迟导出常用对象，避免子模块（如 article_types）被导入时触发循环依赖。"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    "GenerationContext": ("mediaflow.pipeline.context", "GenerationContext"),
    "PromptManager": ("mediaflow.pipeline.prompts", "PromptManager"),
    "StageRecorder": ("mediaflow.pipeline.recorder", "StageRecorder"),
    "PipelineRunner": ("mediaflow.pipeline.runner", "PipelineRunner"),
    "StageDeps": ("mediaflow.pipeline.stages", "StageDeps"),
    "PipelineCancelled": ("mediaflow.pipeline.stages", "PipelineCancelled"),
    "STAGE_SEQUENCE": ("mediaflow.pipeline.stages", "STAGE_SEQUENCE"),
    "STAGE_LABELS": ("mediaflow.pipeline.stages", "STAGE_LABELS"),
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr = target
    value = getattr(import_module(module_name), attr)
    globals()[name] = value
    return value
