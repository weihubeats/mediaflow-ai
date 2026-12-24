"""handler 的依赖定位器：应用装配时注入 Container，handler 不直接 import app。

Container 只声明 handler 需要的属性；tests 可以塞一个简化容器。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from mediaflow.core.errors import MediaflowError
from mediaflow.storage.base import StorageProvider

if TYPE_CHECKING:
    from mediaflow.services.settings_service import SettingsService
    from mediaflow.services.trending_service import TrendingService
    from mediaflow.tasks.service import TaskService


class HandlerContainer(Protocol):
    storage: StorageProvider
    session_factory: Any
    trending_service: TrendingService
    settings_service: SettingsService
    task_service: TaskService


_services: HandlerContainer | None = None


def set_services(container: HandlerContainer | None) -> None:
    global _services
    _services = container


def get_services() -> HandlerContainer:
    if _services is None:
        raise MediaflowError("handler 依赖未初始化（应用未启动或测试未绑定容器）")
    return _services


@dataclass
class ContainerRef:
    """最小容器引用，用于类型标注与测试桩。"""

    storage: StorageProvider
    trending_service: TrendingService
    settings_service: SettingsService
    task_service: TaskService
