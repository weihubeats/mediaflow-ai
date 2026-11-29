"""任务 handler 注册表：type -> async handler(context) -> dict | None。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from mediaflow.core.errors import NotFoundError

if TYPE_CHECKING:
    from mediaflow.tasks.context import TaskContext

TaskHandler = Callable[["TaskContext"], Awaitable[dict | None]]

_HANDLERS: dict[str, TaskHandler] = {}


def register_handler(task_type: str, handler: TaskHandler) -> None:
    if task_type in _HANDLERS:
        raise ValueError(f"任务类型重复注册: {task_type}")
    _HANDLERS[task_type] = handler


def task_handler(task_type: str) -> Callable[[TaskHandler], TaskHandler]:
    def decorator(fn: TaskHandler) -> TaskHandler:
        register_handler(task_type, fn)
        return fn

    return decorator


def get_handler(task_type: str) -> TaskHandler:
    handler = _HANDLERS.get(task_type)
    if handler is None:
        raise NotFoundError(f"未知任务类型: {task_type}")
    return handler


def known_types() -> list[str]:
    return sorted(_HANDLERS)
