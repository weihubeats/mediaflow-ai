"""PublisherProvider 抽象与数据类型（发布中心）。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from mediaflow.core.errors import ValidationError


@dataclass(frozen=True)
class PublishPayload:
    article_id: str
    title: str
    content_markdown: str
    format: str = "markdown"
    options: dict = field(default_factory=dict)


@dataclass(frozen=True)
class PublishResult:
    provider: str
    location: str  # 本地相对存储路径；平台发布为空串
    url: str       # 应用内访问地址或平台文章 URL
    images_copied: int = 0
    format: str = "markdown"
    status: str = "SUCCESS"
    message: str = ""
    size_bytes: int = 0
    meta: dict = field(default_factory=dict)


class PublisherProvider(ABC):
    name: str = "abstract"
    label: str = "Abstract"
    supports_thread: bool = False

    @abstractmethod
    async def publish(self, payload: PublishPayload) -> PublishResult:
        """发布/导出文章；返回可访问地址。真实平台失败必须抛错，不能模拟成功。"""

    async def publish_tweet(
        self,
        text: str,
        *,
        in_reply_to_tweet_id: str | None = None,
    ) -> PublishResult:
        """逐条发布推文（推文串用）；仅支持 Thread 的平台实现，不支持时明确报错。"""
        raise ValidationError(f"{self.label} 不支持逐条推文发布")
