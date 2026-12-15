"""PublishService：本地导出、平台预览、真实平台发布与导出记录。

遵循全局约束：
- AI/外部请求期间不持有数据库事务（读文章短事务 → 关会话 → 调用 Provider → 新会话写记录）；
- 平台凭证只在内存使用，错误消息经 redact 脱敏，不写日志；
- 未授权/不支持的平台明确拒绝，绝不伪造发布成功。
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.models.article import ExportRecord
from mediaflow.publishers.base import PublishPayload
from mediaflow.publishers.exporters import EXPORT_FORMATS
from mediaflow.publishers.formatting import format_for_platform, render_plain_text, render_standalone_html
from mediaflow.publishers.local_markdown import LocalMarkdownPublisher
from mediaflow.publishers.platforms import (
    PLATFORM_SECRET_KEYS,
    build_publisher,
    capability,
    is_platform,
    list_capabilities,
    redact,
)
from mediaflow.services.article_service import ArticleService
from mediaflow.services.settings_service import SETTING_PUBLISH, SettingsService
from mediaflow.storage.base import StorageProvider

logger = logging.getLogger(__name__)


def word_count_of(content: str) -> int:
    return len((content or "").replace(" ", "").replace("\n", ""))


def _secret_values(platform: str, publish_config: dict) -> list[str]:
    section = (publish_config or {}).get(platform)
    if not isinstance(section, dict):
        return []
    return [str(section.get(key) or "") for key in PLATFORM_SECRET_KEYS.get(platform, ())]


class PublishService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        storage: StorageProvider,
        settings_service: SettingsService,
        article_service: ArticleService,
    ):
        self._factory = session_factory
        self._storage = storage
        self._settings = settings_service
        self._articles = article_service
        self._local = LocalMarkdownPublisher(storage)

    # ---- 能力目录 ----

    async def providers(self) -> list[dict]:
        config = await self._settings.get(SETTING_PUBLISH)
        return list_capabilities(config)

    async def provider_capability(self, platform: str) -> dict:
        if not is_platform(platform):
            raise ValidationError(f"未知发布平台: {platform}")
        return capability(platform, await self._settings.get(SETTING_PUBLISH))

    # ---- 预览 ----

    async def preview(self, article_id: str, platform: str, *, options: dict | None = None) -> dict:
        if not is_platform(platform):
            raise ValidationError(f"未知发布平台: {platform}")
        article = await self._articles.get(article_id)
        cap = await self.provider_capability(platform)
        options = options or {}
        if platform == "local_markdown":
            fmt = str(options.get("format") or "markdown").lower()
            if fmt not in EXPORT_FORMATS:
                raise ValidationError(f"不支持的导出格式: {fmt}")
            preview = format_for_platform("local_markdown", article.title, article.content)
            preview["format"] = fmt
            preview["export_format_label"] = fmt
            if fmt == "html":
                preview["html"] = render_standalone_html(article.title, article.content)
            elif fmt == "txt":
                preview["content"] = render_plain_text(article.title, article.content)
            elif fmt in ("pdf", "docx", "zip"):
                preview["text"] = render_plain_text(article.title, article.content)
            preview["warnings"] = list(preview.get("warnings") or [])
            if fmt in ("pdf", "docx"):
                preview["warnings"].append("导出时图片会读取本地存储并嵌入文档；缺失图片会以文字占位")
        else:
            preview = format_for_platform(platform, article.title, article.content)
        preview.update({
            "article_id": article.id,
            "article_title": article.title,
            "platform": platform,
            "provider": cap["label"],
            "capability": cap,
            "publishable": bool(cap["can_publish"]) and not preview.get("errors"),
            "title": preview.get("title") if preview.get("title") is not None else article.title,
        })
        return preview

    # ---- 本地导出 ----

    async def export(
        self,
        article_id: str,
        fmt: str = "markdown",
        *,
        platform: str | None = None,
        mark_published: bool = False,
    ) -> dict:
        fmt = (fmt or "markdown").lower()
        if fmt not in EXPORT_FORMATS:
            raise ValidationError(f"不支持的导出格式: {fmt}（可选 {'/'.join(EXPORT_FORMATS)}）")
        article = await self._articles.get(article_id)
        record_platform = (platform or fmt)[:32]
        try:
            result = await self._local.publish(
                PublishPayload(
                    article_id=article.id,
                    title=article.title,
                    content_markdown=article.content,
                    format=fmt,
                )
            )
        except Exception as exc:
            await self._record(
                article_id=article.id,
                version_no=article.current_version_no,
                title=article.title,
                provider="local_markdown",
                platform=record_platform,
                fmt=fmt,
                status="FAILED",
                location="",
                url="",
                target_url="",
                images_copied=0,
                word_count=word_count_of(article.content),
                error_message=str(exc)[:2000],
            )
            raise
        record = await self._record(
            article_id=article.id,
            version_no=article.current_version_no,
            title=article.title,
            provider=result.provider,
            platform=record_platform,
            fmt=fmt,
            status="SUCCESS",
            location=result.location,
            url=result.url,
            target_url="",
            images_copied=result.images_copied,
            word_count=word_count_of(article.content),
        )
        if mark_published and article.status != "published":
            await self._articles.update(article.id, status="published")
        return {
            **record,
            "size_bytes": result.size_bytes,
            "format_label": fmt,
        }

    # ---- 真实平台发布 / 手动导出型平台 ----

    async def publish(
        self,
        platform: str,
        article_id: str,
        *,
        mark_published: bool = False,
        options: dict | None = None,
        provider_name: str | None = None,
    ) -> dict:
        """统一发布入口（旧 /system/publish 也走这里以保证记录一致）。"""
        if provider_name == "local_markdown" and platform not in ("wechat", "twitter", "wordpress", "zhihu", "xiaohongshu"):
            # 旧接口兼容：platform 字段是渠道标签，实际动作是本地 Markdown 导出
            return await self.export(
                article_id, "markdown", platform=platform, mark_published=mark_published
            )
        if platform == "local_markdown":
            fmt = str((options or {}).get("format") or "markdown")
            return await self.export(
                article_id, fmt, platform="local_markdown", mark_published=mark_published
            )
        if platform in EXPORT_FORMATS and not is_platform(platform):
            return await self.export(article_id, platform, platform=platform,
                                     mark_published=mark_published)
        if not is_platform(platform):
            raise ValidationError(f"未知发布平台: {platform}")

        config = await self._settings.get(SETTING_PUBLISH)
        cap = capability(platform, config)
        if cap["mode"] == "unsupported":
            raise ValidationError(cap["reason"])
        if cap["mode"] == "requires_authorization":
            raise ValidationError(
                f"{cap['label']}需要用户授权配置：缺少 {'、'.join(cap['missing'])}（在设置页填写并保存后重试）"
            )

        article = await self._articles.get(article_id)
        secrets = _secret_values(platform, config)
        section = config.get(platform) if isinstance(config.get(platform), dict) else {}
        publisher = build_publisher(platform, config=config, storage=self._storage)
        try:
            result = await publisher.publish(
                PublishPayload(
                    article_id=article.id,
                    title=article.title,
                    content_markdown=article.content,
                    format=platform,
                    options=dict(options or {}),
                )
            )
        except Exception as exc:
            from mediaflow.core.errors import MediaflowError

            message = redact(getattr(exc, "message", str(exc)), secrets)
            await self._record(
                article_id=article.id,
                version_no=article.current_version_no,
                title=article.title,
                provider=platform,
                platform=platform,
                fmt=str(section.get("format") or platform),
                status="FAILED",
                location="",
                url="",
                target_url="",
                images_copied=0,
                word_count=word_count_of(article.content),
                error_message=message[:2000],
            )
            if isinstance(exc, MediaflowError):
                exc.message = message
                raise
            from mediaflow.core.errors import ExternalServiceError

            raise ExternalServiceError(message) from None

        record = await self._record(
            article_id=article.id,
            version_no=article.current_version_no,
            title=article.title,
            provider=result.provider,
            platform=platform,
            fmt=result.format,
            status="SUCCESS",
            location=result.location,
            url=result.url,
            target_url=result.url,
            images_copied=result.images_copied,
            word_count=word_count_of(article.content),
        )
        if mark_published and article.status != "published":
            await self._articles.update(article.id, status="published")
        return {
            **record,
            "message": result.message,
            "meta": result.meta,
            "status": "SUCCESS",
        }

    # ---- 记录 ----

    async def _record(
        self,
        *,
        article_id: str | None,
        version_no: int,
        title: str,
        provider: str,
        platform: str,
        fmt: str,
        status: str,
        location: str,
        url: str,
        target_url: str,
        images_copied: int,
        word_count: int,
        error_message: str | None = None,
    ) -> dict:
        async with self._factory() as session:
            record = ExportRecord(
                article_id=article_id,
                version_no=version_no,
                title=title,
                provider=provider[:32],
                platform=platform[:32],
                format=fmt[:16],
                status=status[:16],
                location=location,
                url=url,
                target_url=target_url,
                error_message=error_message,
                images_copied=images_copied,
                word_count=word_count,
            )
            session.add(record)
            await session.commit()
            return serialize_record(record)

    async def get_article_for_export(self, article_id: str):  # noqa: ANN201
        article = await self._articles.get(article_id)
        if article is None:
            raise NotFoundError(f"文章不存在: {article_id}")
        return article


def serialize_record(r: ExportRecord) -> dict:
    return {
        "id": r.id,
        "article_id": r.article_id,
        "version_no": r.version_no,
        "title": r.title,
        "provider": r.provider,
        "platform": r.platform,
        "format": r.format,
        "status": r.status,
        "location": r.location,
        "url": r.url,
        "target_url": r.target_url,
        "error_message": r.error_message,
        "images_copied": r.images_copied,
        "word_count": r.word_count,
        "created_at": r.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if r.created_at else None,
    }
