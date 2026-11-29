"""存储抽象（第四节）。

业务 Service 只允许依赖 StorageProvider，不允许直接操作本地文件系统。
V1.0 提供 LocalStorageProvider 实现；未来接对象存储时实现同一接口即可，
业务层零改动。

约定：
- key 是**相对存储路径**（如 images/2026/01/ab12.png），禁止绝对路径、
  禁止越界（..）；业务字段只允许保存这类相对路径；
- 所有方法 async，为未来远程存储（网络 IO）保持一致签名。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class StorageMetadata:
    key: str
    size_bytes: int
    modified_at: datetime | None
    mime: str | None


class StorageProvider(ABC):
    """统一存储接口。"""

    @abstractmethod
    async def save(self, key: str, data: bytes) -> str:
        """写入对象，返回规范化的相对 key。"""

    @abstractmethod
    async def read(self, key: str) -> bytes:
        """读取对象内容；不存在抛 NotFoundError。"""

    @abstractmethod
    async def delete(self, key: str) -> None:
        """删除对象；不存在时静默成功（幂等）。"""

    @abstractmethod
    async def exists(self, key: str) -> bool:
        """对象是否存在。"""

    @abstractmethod
    def get_url(self, key: str) -> str:
        """可访问地址。本地实现返回应用内相对 URL（/files/<key>）。

        同步方法：本地实现无 IO；远程实现（未来）通常拼 URL 也不需要 IO。
        """

    @abstractmethod
    async def get_metadata(self, key: str) -> StorageMetadata:
        """对象元数据；不存在抛 NotFoundError。"""

    @abstractmethod
    def resolve(self, key: str) -> object:
        """实现侧的原始句柄（本地实现返回 Path），供备份/导出等平台层使用。

        业务 Service 禁止把返回值当文件路径直接读写文件。
        """
