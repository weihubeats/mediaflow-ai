"""Publisher 抽象 + 本地导出实现（发布中心）。

V1.0 的本地发布 = 六种文件导出（Markdown / Markdown+图片 ZIP / HTML / TXT / PDF / DOCX），
统一保存到本地 `exports/` 目录；真实平台发布见 `platforms.py`。
"""

from __future__ import annotations

from mediaflow.core.errors import ValidationError
from mediaflow.publishers.base import PublisherProvider, PublishPayload, PublishResult
from mediaflow.publishers.exporters import EXPORT_FORMATS, export_article, slugify_title
from mediaflow.publishers.themes import DEFAULT_THEME, theme_from_snapshot
from mediaflow.storage.base import StorageProvider

__all__ = [
    "EXPORT_FORMATS",
    "LocalMarkdownPublisher",
    "PublisherProvider",
    "PublishPayload",
    "PublishResult",
    "slugify_title",
]


class LocalMarkdownPublisher(PublisherProvider):
    """本地导出 Provider（支持六种格式，manul_export_only）。"""

    name = "local_markdown"
    label = "本地导出"
    implementation = "manual_export"
    formats = EXPORT_FORMATS

    def __init__(self, storage: StorageProvider):
        self._storage = storage

    async def publish(self, payload: PublishPayload) -> PublishResult:
        if not payload.title.strip():
            raise ValidationError("导出文章标题不能为空")
        return await export_article(
            self._storage,
            article_id=payload.article_id,
            title=payload.title,
            content_markdown=payload.content_markdown,
            fmt=payload.format or "markdown",
            provider_name=self.name,
            theme=theme_from_snapshot(payload.options.get("theme_snapshot"))
            or str(payload.options.get("theme") or DEFAULT_THEME),
        )
