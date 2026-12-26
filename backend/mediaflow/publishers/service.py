"""PublishService：本地导出、平台预览、真实平台发布、发布一致性与导出记录。

遵循全局约束：
- AI/外部请求期间不持有数据库事务（读文章短事务 → 关会话 → 调用 Provider → 新会话写记录）；
- 平台凭证只在内存使用，错误消息经 redact 脱敏，不写日志；
- 未授权/不支持的平台明确拒绝，绝不伪造发布成功；
- X/Twitter 发布使用 request_id 幂等、文章版本快照、逐条推文状态机：
  已成功推文不重复发布；超时/5xx 标记 UNKNOWN 并需人工确认；失败部分可显式重试；
  不宣称 X 平台提供其不存在的幂等能力。
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import (
    ExternalServiceError,
    InvalidStateError,
    MediaflowError,
    NotFoundError,
    PublishOutcomeUnknownError,
    ValidationError,
)
from mediaflow.db.base import utcnow
from mediaflow.models.article import ExportRecord
from mediaflow.models.publish import (
    PUBLISH_FAILED,
    PUBLISH_PARTIAL_SUCCESS,
    PUBLISH_PENDING,
    PUBLISH_PUBLISHING,
    PUBLISH_STATUS_LABELS,
    PUBLISH_SUCCESS,
    PUBLISH_UNKNOWN,
    TWEET_STATUS_LABELS,
    PublishRequest,
    PublishTweet,
)
from mediaflow.publishers.base import PublishPayload
from mediaflow.publishers.exporters import EXPORT_FORMATS
from mediaflow.publishers.formatting import (
    format_for_platform,
    render_plain_text,
    render_standalone_html,
)
from mediaflow.publishers.image_context import (
    apply_local_image_checks,
    build_article_image_context,
)
from mediaflow.publishers.local_markdown import LocalMarkdownPublisher
from mediaflow.publishers.markdown_validation import analyze_markdown
from mediaflow.publishers.platforms import (
    PLATFORM_SECRET_KEYS,
    build_publisher,
    capability,
    is_platform,
    list_capabilities,
    redact,
)
from mediaflow.publishers.renderers import get_renderer
from mediaflow.publishers.theme_service import ThemeService
from mediaflow.publishers.themes import Theme, theme_snapshot
from mediaflow.publishers.thread import ThreadComposer, validate_thread_tweets
from mediaflow.publishing_gate import (
    build_gate_confirmation as build_quality_confirmation,
)
from mediaflow.publishing_gate import (
    evaluate_publish_validation_gate as evaluate_publish_quality_gate,
)
from mediaflow.publishing_gate import (
    gate_audit_meta as quality_audit_meta,
)
from mediaflow.publishing_gate import (
    gate_warning_items as quality_warning_items,
)
from mediaflow.publishing_gate import (
    hash_content,
)
from mediaflow.publishing_gate import (
    load_latest_valid_validation_report as load_latest_valid_quality_report,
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


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _json_obj(text: str | None) -> dict:
    try:
        value = json.loads(text or "{}")
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _as_dict(value: Any) -> dict:
    """兼容 JSON 列可能返回 dict 或字符串的情况。"""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _parse_iso_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _normalize_request_id(request_id: str | None) -> str:
    value = str(request_id or "").strip()
    if not value:
        return uuid.uuid4().hex
    if len(value) > 64:
        raise ValidationError("request_id 过长（最多 64 字符）")
    return value


def _aggregate_status(statuses: list[str]) -> str:
    """聚合请求状态：成功 / 部分成功 / 失败 / 状态未知。"""
    if not statuses:
        return PUBLISH_FAILED
    if all(status == PUBLISH_SUCCESS for status in statuses):
        return PUBLISH_SUCCESS
    if any(status == PUBLISH_UNKNOWN for status in statuses):
        return PUBLISH_UNKNOWN
    has_success = any(status == PUBLISH_SUCCESS for status in statuses)
    has_unfinished = any(
        status in (PUBLISH_FAILED, PUBLISH_PENDING, PUBLISH_PUBLISHING) for status in statuses
    )
    if has_success and has_unfinished:
        return PUBLISH_PARTIAL_SUCCESS
    if has_success:
        return PUBLISH_SUCCESS
    return PUBLISH_FAILED


class PublishService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        storage: StorageProvider,
        settings_service: SettingsService,
        article_service: ArticleService,
        themes_service: ThemeService | None = None,
    ):
        self._factory = session_factory
        self._storage = storage
        self._settings = settings_service
        self._articles = article_service
        self._themes = themes_service or ThemeService(settings_service)
        self._local = LocalMarkdownPublisher(storage)

    # ---- 能力目录 ----

    async def providers(self) -> list[dict]:
        config = await self._settings.get(SETTING_PUBLISH)
        return list_capabilities(config)

    async def provider_capability(self, platform: str) -> dict:
        if not is_platform(platform):
            raise ValidationError(f"未知发布平台: {platform}")
        return capability(platform, await self._settings.get(SETTING_PUBLISH))

    async def render_theme(
        self,
        platform: str,
        options: dict | None = None,
        *,
        article_type: str | None = None,
        article_id: str | None = None,
        article_brand: dict | None = None,
    ) -> Theme:
        """解析排版主题（含自定义主题与作用域）：显式 options.theme > 单篇临时 >
        文章类型 > 平台 > 全局作者品牌 > default。

        预览与真实发布都走这里，保证「预览看到的就是发出去的」。
        """
        payload = options or {}
        brand_platform = "x" if platform in ("twitter", "x") else platform
        explicit = str(payload.get("theme") or "").strip()
        brand_input = article_brand if isinstance(article_brand, dict) else None
        if brand_input is None and isinstance(payload.get("author_brand"), dict):
            brand_input = payload["author_brand"]
        theme, _source = await self._themes.resolve_for_context(
            explicit_theme=explicit,
            author_brand_input=brand_input,
            platform=brand_platform,
            article_type=article_type or None,
            article_id=article_id or None,
        )
        return theme

    @staticmethod
    def _ensure_capability(platform: str, config: dict) -> dict:
        cap = capability(platform, config)
        if cap["mode"] == "unsupported":
            raise ValidationError(cap["reason"])
        if cap["mode"] == "requires_authorization":
            raise ValidationError(
                f"{cap['label']}需要用户授权配置：缺少 {'、'.join(cap['missing'])}（在设置页填写并保存后重试）"
            )
        return cap

    # ---- 发布前质量门禁（预览与正式发布共用） ----

    async def _quality_gate_for_article(
        self, article, *, reference_report: dict | None  # noqa: ANN001
    ) -> dict:
        """读取当前内容对应的最新有效质量报告并计算门禁（预览与发布共用）。"""
        report_state = await load_latest_valid_quality_report(
            self._factory,
            article.id,
            hash_content(article.content or ""),
        )
        return evaluate_publish_quality_gate(
            creation_source=getattr(article, "creation_source", "") or "",
            report_state=report_state,
            reference_report=reference_report,
            content=article.content or "",
        )

    @staticmethod
    def _quality_gate_response(gate: dict) -> dict:
        return {
            "quality_gate": gate,
            "quality_report": gate.get("report"),
            "quality_status": gate.get("quality_state") or gate.get("status"),
            "quality_state": gate.get("quality_state") or gate.get("status"),
            "quality_gate_status": gate.get("status"),
            "quality_blockers": len(gate.get("blockers") or []),
            "quality_warnings": len(gate.get("warnings") or []),
            "quality_suggestions": len(gate.get("suggestions") or []),
            "quality_fix_tasks": gate.get("fix_tasks") or [],
            "quality_requires_confirmation": bool(gate.get("requires_confirmation")),
        }

    @staticmethod
    def _enforce_quality_gate(gate: dict, options: dict) -> dict:
        """正式发布前强制执行门禁：阻断项不可绕过，警告项需确认并记录。"""
        if gate.get("blocked"):
            messages = "；".join(
                str(item.get("message") or "") for item in (gate.get("blockers") or [])[:5]
            )
            raise ValidationError(
                "发布前质量门禁未通过：" + (messages or str(gate.get("summary") or "存在阻断项"))
            )
        if not gate.get("requires_confirmation"):
            return {}
        quality_warnings = quality_warning_items(gate)
        reference_only = bool(gate.get("warnings")) and not quality_warnings
        confirm_quality = bool((options or {}).get("confirm_quality"))
        confirm_warnings = bool((options or {}).get("confirm_warnings"))
        confirmed_at = utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        if reference_only and (confirm_warnings or confirm_quality):
            return build_quality_confirmation(
                gate,
                confirmed=True,
                method="confirm_quality" if confirm_quality else "confirm_warnings",
                confirmed_at=confirmed_at,
            )
        if not confirm_quality:
            messages = "；".join(
                str(item.get("message") or "") for item in (gate.get("warnings") or [])[:5]
            )
            raise ValidationError(
                "发布前质量检查存在需确认项，请确认后重试（options.confirm_quality=true）："
                + messages
            )
        return build_quality_confirmation(
            gate,
            confirmed=True,
            method="confirm_quality",
            confirmed_at=confirmed_at,
        )

    @staticmethod
    def _quality_audit(gate: dict, confirmation: dict) -> dict:
        meta = quality_audit_meta(gate)
        return {
            "quality_report_id": meta.get("quality_report_id"),
            "quality_report_version": int(meta.get("quality_report_version") or 0),
            "quality_confirmed_at": _parse_iso_datetime(
                confirmation.get("confirmed_at")
            ),
            "quality_gate": gate,
            "quality_confirmation": confirmation,
        }

    @staticmethod
    def _quality_options(gate: dict, confirmation: dict) -> dict:
        meta = quality_audit_meta(gate)
        return {
            "quality_gate": gate,
            "quality_confirmation": confirmation,
            "quality_report_id": meta.get("quality_report_id"),
            "quality_report_version": int(meta.get("quality_report_version") or 0),
        }

    # ---- 预览 ----

    async def preview(self, article_id: str, platform: str, *, options: dict | None = None) -> dict:
        if not is_platform(platform):
            raise ValidationError(f"未知发布平台: {platform}")
        article = await self._articles.get(article_id)
        cap = await self.provider_capability(platform)
        options = options or {}
        theme = await self.render_theme(
            platform,
            options,
            article_type=getattr(article, "article_type", None) or None,
            article_id=article.id,
        )
        theme_snap = theme_snapshot(theme)
        image_ctx = await build_article_image_context(
            self._factory,
            article.id,
            article_type=getattr(article, "article_type", "") or "",
        )
        await apply_local_image_checks(article.content, image_ctx, self._storage)
        if platform == "local_markdown":
            fmt = str(options.get("format") or "markdown").lower()
            if fmt not in EXPORT_FORMATS:
                raise ValidationError(f"不支持的导出格式: {fmt}")
            preview = format_for_platform(
                "local_markdown",
                article.title,
                article.content,
                theme=theme,
                image_context=image_ctx,
            )
            preview["theme"] = theme.key
            preview["theme_snapshot"] = theme_snap
            preview["format"] = fmt
            preview["export_format_label"] = fmt
            render_markdown = str(preview.get("render_markdown") or article.content)
            if fmt == "html":
                preview["html"] = render_standalone_html(
                    article.title, render_markdown, theme=theme
                )
                preview["preview_html"] = preview["html"]
            elif fmt == "txt":
                preview["content"] = render_plain_text(article.title, render_markdown)
            elif fmt in ("pdf", "docx", "zip"):
                preview["text"] = render_plain_text(article.title, render_markdown)
            preview["warnings"] = list(preview.get("warnings") or [])
            if fmt in ("pdf", "docx"):
                preview["warnings"].append("导出时图片会读取本地存储并嵌入文档；缺失图片会以文字占位")
        else:
            # 发布中心与编辑器预览共用同一个 ArticleRenderer（同一主题/同一套块级解析）
            rendered = get_renderer(platform).render(
                article.content,
                title=article.title,
                theme=theme,
                image_context=image_ctx,
                article_type=str(article.article_type or ""),
            ).to_dict()
            html_mode = rendered["capabilities"]["html_mode"]
            content = rendered["text"] if html_mode == "plain_text" else rendered["platform_html"]
            preview = {
                "platform": platform,
                "format": rendered["format"],
                "title": article.title,
                "content": content,
                "html": rendered["platform_html"],
                "platform_html": rendered["platform_html"],
                "preview_html": rendered["preview_html"],
                "text": rendered["text"],
                "markdown": rendered["markdown"],
                "markdown_original": rendered.get("markdown_original") or rendered["markdown"],
                "normalization": rendered.get("normalization"),
                "structure": rendered.get("structure"),
                "image_report": rendered.get("image_report"),
                "theme": rendered["theme"],
                "theme_snapshot": rendered.get("theme_snapshot") or theme_snap,
                "char_count": rendered["char_count"],
                "max_length": rendered["max_length"],
                "length_unit": rendered["length_unit"],
                "warnings": rendered["warnings"],
                "errors": rendered["errors"],
                "images": [item["url"] for item in rendered["images"]],
                "links": rendered["links"],
                "degradations": rendered["degradations"],
                "capabilities": rendered["capabilities"],
            }
            for optional_key in (
                "title_max_length",
                "suggested_mode",
                "long_form_supported",
            ):
                if optional_key in rendered:
                    preview[optional_key] = rendered[optional_key]
        reference_report = preview.get("reference_report")
        if not isinstance(reference_report, dict):
            reference_report = analyze_markdown(article.content)["reference_report"]
        reference_blockers = int(reference_report.get("blockers") or 0)
        reference_warnings = int(reference_report.get("warnings") or 0)
        preview_errors = list(preview.get("errors") or [])
        reference_status = (
            "blocked" if reference_blockers > 0
            else "needs_confirmation" if reference_warnings > 0
            else "passed"
        )
        quality_gate = await self._quality_gate_for_article(
            article, reference_report=reference_report
        )
        quality_fields = self._quality_gate_response(quality_gate)
        can_publish = (
            bool(cap["can_publish"])
            and not preview_errors
            and not quality_gate["blocked"]
        )
        requires_confirmation = bool(
            quality_gate["requires_confirmation"]
            and not preview_errors
            and not quality_gate["blocked"]
        )
        publishable = bool(can_publish and quality_gate["publishable"])
        preview.update({
            "article_id": article.id,
            "article_title": article.title,
            "article_version_no": article.current_version_no,
            "article_updated_at": _iso(article.updated_at),
            "platform": platform,
            "provider": cap["label"],
            "capability": cap,
            "reference_report": reference_report,
            "reference_status": reference_status,
            "reference_blockers": reference_blockers,
            "reference_warnings": reference_warnings,
            "blocked": bool(quality_gate["blocked"] or preview_errors),
            "requires_confirmation": requires_confirmation,
            "can_publish": can_publish,
            "publishable": publishable,
            **quality_fields,
            "title": preview.get("title") if preview.get("title") is not None else article.title,
            "markdown": preview.get("markdown")
            or preview.get("normalized_markdown")
            or article.content,
            "markdown_original": preview.get("markdown_original")
            if preview.get("markdown_original") is not None
            else article.content,
            "normalization": preview.get("normalization"),
            "structure": preview.get("structure"),
            "image_report": preview.get("image_report"),
        })
        return preview

    async def thread_preview(self, article_id: str, *, options: dict | None = None) -> dict:
        """推文串发布前预览：按语义拆分并返回逐条加权长度与来源段落关联。"""
        article = await self._articles.get(article_id)
        cap = await self.provider_capability("twitter")
        options = dict(options or {})
        composer = ThreadComposer()
        result = composer.compose(
            article_id=article.id,
            title=article.title,
            markdown=article.content,
            article_version_no=article.current_version_no,
            first_tweet=str(options.get("first_tweet") or ""),
            ending=str(options.get("ending") or options.get("ending_guide") or ""),
            numbering=bool(options.get("numbering", False)),
            include_title=options.get("include_title") if "include_title" in options else None,
        )
        reference_report = analyze_markdown(article.content)["reference_report"]
        reference_blockers = int(reference_report.get("blockers") or 0)
        reference_warnings = int(reference_report.get("warnings") or 0)
        quality_gate = await self._quality_gate_for_article(
            article, reference_report=reference_report
        )
        quality_fields = self._quality_gate_response(quality_gate)
        can_publish = (
            bool(cap["can_publish"])
            and not result["errors"]
            and not quality_gate["blocked"]
        )
        requires_confirmation = bool(
            quality_gate["requires_confirmation"]
            and not result["errors"]
            and not quality_gate["blocked"]
        )
        result.update({
            "provider": cap["label"],
            "capability": cap,
            "reference_report": reference_report,
            "reference_status": (
                "blocked" if reference_blockers > 0
                else "needs_confirmation" if reference_warnings > 0
                else "passed"
            ),
            "reference_blockers": reference_blockers,
            "reference_warnings": reference_warnings,
            "blocked": bool(quality_gate["blocked"] or result["errors"]),
            "requires_confirmation": requires_confirmation,
            "can_publish": can_publish,
            "publishable": bool(can_publish and quality_gate["publishable"]),
            **quality_fields,
            "article_id": article.id,
            "article_title": article.title,
        })
        return result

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
        theme = await self.render_theme(
            platform or "local_markdown",
            article_type=getattr(article, "article_type", None) or None,
            article_id=article.id,
        )
        theme_snap = theme_snapshot(theme)
        try:
            result = await self._local.publish(
                PublishPayload(
                    article_id=article.id,
                    title=article.title,
                    content_markdown=article.content,
                    format=fmt,
                    options={"theme": theme.key, "theme_snapshot": theme_snap},
                )
            )
        except Exception as exc:
            failed_record = await self._record(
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
                theme_snapshot=theme_snap,
            )
            await self._articles.record_export_publication(
                article.id,
                platform=record_platform,
                export_status="FAILED",
                version_no=article.current_version_no,
                error_message=str(exc)[:2000],
                export_id=failed_record.get("id"),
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
            theme_snapshot=theme_snap,
        )
        await self._articles.record_export_publication(
            article.id,
            platform=record_platform,
            export_status="SUCCESS",
            url=result.url,
            version_no=article.current_version_no,
            export_id=record.get("id"),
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
        request_id: str | None = None,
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
        self._ensure_capability(platform, config)
        article = await self._articles.get(article_id)
        pre_analysis = await self._pre_publish_analysis(article)
        pre_errors = list(pre_analysis["errors"])
        if pre_errors:
            raise ValidationError("发布前 Markdown 校验未通过：" + "；".join(pre_errors))
        reference_report = pre_analysis.get("reference_report") or {}
        reference_warnings = list(reference_report.get("issues") or [])
        warning_items = [
            issue for issue in reference_warnings if issue.get("level") == "WARNING"
        ]
        if warning_items and not (
            (options or {}).get("confirm_warnings") or (options or {}).get("confirm_quality")
        ):
            messages = "；".join(str(issue.get("message") or "") for issue in warning_items[:3])
            raise ValidationError(
                "发布前参考来源存在 WARNING，请确认后重试（options.confirm_warnings=true）："
                + messages
            )

        quality_gate = await self._quality_gate_for_article(
            article, reference_report=reference_report
        )
        confirmation = self._enforce_quality_gate(quality_gate, options or {})
        quality_audit = self._quality_audit(quality_gate, confirmation)
        quality_options = self._quality_options(quality_gate, confirmation)

        if platform == "twitter":
            return await self._publish_twitter_single(
                article,
                config=config,
                request_id=request_id,
                mark_published=mark_published,
                options={**dict(options or {}), **quality_options},
            )

        secrets = _secret_values(platform, config)
        section = config.get(platform) if isinstance(config.get(platform), dict) else {}
        publisher = build_publisher(platform, config=config, storage=self._storage)
        publish_options = dict(options or {})
        theme = await self.render_theme(
            platform,
            publish_options,
            article_type=getattr(article, "article_type", None) or None,
            article_id=article.id,
        )
        theme_snap = theme_snapshot(theme)
        publish_options["theme"] = theme.key
        publish_options["theme_snapshot"] = theme_snap
        try:
            result = await publisher.publish(
                PublishPayload(
                    article_id=article.id,
                    title=article.title,
                    content_markdown=article.content,
                    format=platform,
                    options=publish_options,
                )
            )
        except Exception as exc:
            message = redact(getattr(exc, "message", str(exc)), secrets)
            failed_record = await self._record(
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
                theme_snapshot=theme_snap,
                **quality_audit,
            )
            await self._articles.record_export_publication(
                article.id,
                platform=platform,
                export_status="FAILED",
                version_no=article.current_version_no,
                error_message=message[:2000],
                export_id=failed_record.get("id"),
            )
            if isinstance(exc, MediaflowError):
                exc.message = message
                raise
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
            theme_snapshot=theme_snap,
            **quality_audit,
        )
        await self._articles.record_export_publication(
            article.id,
            platform=platform,
            export_status="SUCCESS",
            url=result.url,
            version_no=article.current_version_no,
            export_id=record.get("id"),
        )
        if mark_published and article.status != "published":
            await self._articles.update(article.id, status="published")
        return {
            **record,
            "message": result.message,
            "meta": result.meta,
            "status": "SUCCESS",
        }

    # ---- X / Twitter 单条推文（一致性流程） ----

    async def _pre_publish_analysis(self, article) -> dict:  # noqa: ANN001
        """发布前与预览共用同一套 Markdown 规范化/结构/图片/参考来源校验。"""
        image_ctx = await build_article_image_context(
            self._factory,
            article.id,
            article_type=getattr(article, "article_type", "") or "",
        )
        await apply_local_image_checks(article.content, image_ctx, self._storage)
        return analyze_markdown(
            article.content, image_context=image_ctx, title=article.title
        )

    async def _pre_publish_errors(self, article) -> list[str]:  # noqa: ANN001
        """BLOCKER 级问题（含参考来源伪来源/无效 URL/文件路径/行号）不得发出。"""
        analysis = await self._pre_publish_analysis(article)
        return list(analysis["errors"])

    async def _publish_twitter_single(
        self,
        article,
        *,
        config: dict,
        request_id: str | None,
        mark_published: bool,
        options: dict | None = None,
    ) -> dict:
        rid = _normalize_request_id(request_id)
        existing = await self._find_request_by_request_id(rid)
        if existing is not None:
            self._ensure_not_in_progress(existing)
            return await self._single_response(existing.id)

        preview = format_for_platform("twitter", article.title, article.content)
        if preview["errors"]:
            raise ValidationError("；".join(preview["errors"]))
        text = preview["content"]
        source = {
            "article_id": article.id,
            "article_version_no": article.current_version_no,
            "paragraph_indices": [],
            "origins": ["article"],
            "block_kinds": ["article"],
            "split_levels": ["single"],
        }
        tweets = [
            {
                "position": 0,
                "text": text,
                "weighted_length": preview["char_count"],
                "max_length": 280,
                "source": source,
            }
        ]
        req, created = await self._create_request(
            request_id=rid,
            article=article,
            platform="twitter",
            mode="single",
            tweets=tweets,
            options=dict(options or {}),
        )
        if not created:
            self._ensure_not_in_progress(req)
            return await self._single_response(req.id)

        await self._execute_request(req.id, config=config)
        await self._record_twitter_export(req.id, mark_published=mark_published)
        detail = await self.get_request(req.id)
        if detail["status"] == PUBLISH_SUCCESS:
            return await self._single_response(req.id)
        message = detail.get("error_message") or "X/Twitter 发布失败"
        if detail["status"] == PUBLISH_UNKNOWN:
            raise PublishOutcomeUnknownError(message)
        raise ExternalServiceError(message)

    # ---- X / Twitter 推文串发布 ----

    async def publish_thread(
        self,
        article_id: str,
        *,
        platform: str = "twitter",
        request_id: str | None = None,
        tweets: list[Any] | None = None,
        options: dict | None = None,
        mark_published: bool = False,
    ) -> dict:
        """发布推文串：逐条发送并串成回复链；返回发布请求（含逐条状态）。"""
        if platform != "twitter":
            raise ValidationError("仅 X / Twitter 支持推文串发布（其他平台未提供线程接口）")
        config = await self._settings.get(SETTING_PUBLISH)
        self._ensure_capability("twitter", config)
        article = await self._articles.get(article_id)
        rid = _normalize_request_id(request_id)
        existing = await self._find_request_by_request_id(rid)
        if existing is not None:
            self._ensure_not_in_progress(existing)
            detail = await self.get_request(existing.id)
            detail["duplicate"] = True
            return detail

        options = dict(options or {})
        pre_analysis = await self._pre_publish_analysis(article)
        pre_errors = list(pre_analysis["errors"])
        if pre_errors:
            raise ValidationError("发布前 Markdown 校验未通过：" + "；".join(pre_errors))
        reference_report = pre_analysis.get("reference_report") or {}
        reference_warnings = list(reference_report.get("issues") or [])
        warning_items = [
            issue for issue in reference_warnings if issue.get("level") == "WARNING"
        ]
        if warning_items and not (
            options.get("confirm_warnings") or options.get("confirm_quality")
        ):
            messages = "；".join(str(issue.get("message") or "") for issue in warning_items[:3])
            raise ValidationError(
                "发布前参考来源存在 WARNING，请确认后重试（options.confirm_warnings=true）："
                + messages
            )
        quality_gate = await self._quality_gate_for_article(
            article, reference_report=reference_report
        )
        confirmation = self._enforce_quality_gate(quality_gate, options)
        quality_options = self._quality_options(quality_gate, confirmation)
        if tweets is not None:
            normalized = validate_thread_tweets(
                tweets,
                article_id=article.id,
                article_version_no=article.current_version_no,
            )
            mode = "thread" if len(normalized) > 1 else "single"
            stored_options = {**options, "custom_tweets": True, **quality_options}
        else:
            composer = ThreadComposer()
            composed = composer.compose(
                article_id=article.id,
                title=article.title,
                markdown=article.content,
                article_version_no=article.current_version_no,
                first_tweet=str(options.get("first_tweet") or ""),
                ending=str(options.get("ending") or options.get("ending_guide") or ""),
                numbering=bool(options.get("numbering", False)),
                include_title=options.get("include_title") if "include_title" in options else None,
            )
            if composed["errors"]:
                raise ValidationError("；".join(composed["errors"]))
            normalized = validate_thread_tweets(
                composed["tweets"],
                article_id=article.id,
                article_version_no=article.current_version_no,
            )
            mode = composed["mode"]
            stored_options = {**options, **composed["options"], **quality_options}

        req, created = await self._create_request(
            request_id=rid,
            article=article,
            platform="twitter",
            mode=mode,
            tweets=normalized,
            options=stored_options,
        )
        if not created:
            self._ensure_not_in_progress(req)
            detail = await self.get_request(req.id)
            detail["duplicate"] = True
            return detail

        await self._execute_request(req.id, config=config)
        await self._record_twitter_export(req.id, mark_published=mark_published)
        return await self.get_request(req.id)

    # ---- 发布请求状态机 ----

    async def _find_request_by_request_id(self, request_id: str) -> PublishRequest | None:
        async with self._factory() as session:
            row = (
                await session.execute(
                    select(PublishRequest).where(PublishRequest.request_id == request_id)
                )
            ).scalar_one_or_none()
            if row is not None:
                session.expunge(row)
            return row

    @staticmethod
    def _ensure_not_in_progress(req: PublishRequest) -> None:
        if req.status in (PUBLISH_PENDING, PUBLISH_PUBLISHING):
            raise InvalidStateError("发布请求正在处理中，请勿重复提交（同一 request_id 不会重复发布）")

    async def _create_request(
        self,
        *,
        request_id: str,
        article,
        platform: str,
        mode: str,
        tweets: list[dict],
        options: dict,
    ) -> tuple[PublishRequest, bool]:
        snapshot = {
            "article_id": article.id,
            "title": article.title,
            "content": article.content,
            "version_no": article.current_version_no,
            "snapshot_at": utcnow().isoformat() + "Z",
        }
        if isinstance(options.get("theme_snapshot"), dict):
            snapshot["theme_snapshot"] = options["theme_snapshot"]
        async with self._factory() as session:
            existing = (
                await session.execute(
                    select(PublishRequest).where(PublishRequest.request_id == request_id)
                )
            ).scalar_one_or_none()
            if existing is not None:
                session.expunge(existing)
                return existing, False
            request = PublishRequest(
                request_id=request_id,
                article_id=article.id,
                article_title=article.title,
                article_version_no=article.current_version_no,
                article_snapshot=_dumps(snapshot),
                platform=platform,
                mode=mode,
                status=PUBLISH_PENDING,
                total_tweets=len(tweets),
                options=_dumps(options),
            )
            session.add(request)
            await session.flush()
            for item in tweets:
                session.add(
                    PublishTweet(
                        request_pk=request.id,
                        position=int(item.get("position", 0)),
                        text=str(item.get("text") or ""),
                        weighted_length=int(item.get("weighted_length") or 0),
                        max_length=int(item.get("max_length") or 280),
                        source=_dumps(item.get("source") or {}),
                        status=PUBLISH_PENDING,
                    )
                )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = (
                    await session.execute(
                        select(PublishRequest).where(PublishRequest.request_id == request_id)
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    session.expunge(existing)
                    return existing, False
                raise
            await session.refresh(request)
            session.expunge(request)
            return request, True

    async def _load_tweets(self, request_pk: str) -> list[PublishTweet]:
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(PublishTweet)
                    .where(PublishTweet.request_pk == request_pk)
                    .order_by(PublishTweet.position)
                )
            ).scalars().all()
            session.expunge_all()
            return list(rows)

    async def _execute_request(self, request_pk: str, *, config: dict) -> None:
        """逐条发送推文：已成功跳过；失败/未知立即停止并保留后续 PENDING。"""
        publisher = build_publisher("twitter", config=config, storage=self._storage)
        secrets = _secret_values("twitter", config)
        async with self._factory() as session:
            request = await session.get(PublishRequest, request_pk)
            if request is None:
                raise NotFoundError(f"发布请求不存在: {request_pk}")
            request.status = PUBLISH_PUBLISHING
            request.error_message = None
            await session.commit()

        tweets = await self._load_tweets(request_pk)
        last_success_id = ""
        for tweet in tweets:
            if tweet.status == PUBLISH_SUCCESS:
                if tweet.platform_tweet_id:
                    last_success_id = tweet.platform_tweet_id
                continue
            if tweet.status == PUBLISH_UNKNOWN:
                break
            if tweet.status not in (PUBLISH_PENDING, PUBLISH_FAILED):
                continue
            reply_to = last_success_id or None
            async with self._factory() as session:
                row = await session.get(PublishTweet, tweet.id)
                if row is None:
                    continue
                row.status = PUBLISH_PUBLISHING
                row.attempt_count = int(row.attempt_count or 0) + 1
                row.error_message = None
                row.in_reply_to_tweet_id = reply_to or ""
                await session.commit()
            try:
                result = await publisher.publish_tweet(tweet.text, in_reply_to_tweet_id=reply_to)
            except PublishOutcomeUnknownError as exc:
                message = redact(exc.message, secrets)[:2000]
                async with self._factory() as session:
                    row = await session.get(PublishTweet, tweet.id)
                    if row is not None:
                        row.status = PUBLISH_UNKNOWN
                        row.error_message = message
                        await session.commit()
                break
            except Exception as exc:  # noqa: BLE001
                message = redact(getattr(exc, "message", str(exc)), secrets)[:2000]
                async with self._factory() as session:
                    row = await session.get(PublishTweet, tweet.id)
                    if row is not None:
                        row.status = PUBLISH_FAILED
                        row.error_message = message
                        await session.commit()
                break
            tweet_id = str(result.meta.get("tweet_id") or "")
            async with self._factory() as session:
                row = await session.get(PublishTweet, tweet.id)
                if row is not None:
                    row.status = PUBLISH_SUCCESS
                    row.platform_tweet_id = tweet_id
                    row.platform_url = result.url
                    row.error_message = None
                    row.published_at = utcnow()
                    await session.commit()
            if tweet_id:
                last_success_id = tweet_id

        await self._finalize_request(request_pk)

    async def _finalize_request(self, request_pk: str) -> None:
        async with self._factory() as session:
            request = await session.get(PublishRequest, request_pk)
            if request is None:
                return
            tweets = (
                await session.execute(
                    select(PublishTweet)
                    .where(PublishTweet.request_pk == request_pk)
                    .order_by(PublishTweet.position)
                )
            ).scalars().all()
            status = _aggregate_status([tweet.status for tweet in tweets])
            request.status = status
            request.error_message = next(
                (tweet.error_message for tweet in tweets if tweet.error_message), None
            )
            if not request.root_tweet_id:
                for tweet in tweets:
                    if tweet.status == PUBLISH_SUCCESS and tweet.platform_tweet_id:
                        request.root_tweet_id = tweet.platform_tweet_id
                        request.root_url = tweet.platform_url
                        break
            request.completed_at = utcnow()
            await session.commit()

    async def _record_twitter_export(self, request_pk: str, *, mark_published: bool) -> dict:
        async with self._factory() as session:
            request = await session.get(PublishRequest, request_pk)
            if request is None:
                raise NotFoundError(f"发布请求不存在: {request_pk}")
            snapshot = _json_obj(request.article_snapshot)
            status = request.status
            article_id = request.article_id
            version_no = request.article_version_no
            root_url = request.root_url
            error_message = request.error_message
            request_options = _json_obj(request.options)
            quality_gate = _as_dict(request_options.get("quality_gate")) or None
            quality_confirmation = _as_dict(request_options.get("quality_confirmation"))
            quality_report_id = str(request_options.get("quality_report_id") or "") or None
            quality_report_version = int(request_options.get("quality_report_version") or 0)
            quality_confirmed_at = _parse_iso_datetime(
                quality_confirmation.get("confirmed_at")
            )
            existing = (
                await session.execute(
                    select(ExportRecord)
                    .where(ExportRecord.publish_request_id == request_pk)
                    .order_by(ExportRecord.created_at.desc())
                )
            ).scalars().first()
            if existing is not None:
                existing.status = status
                existing.url = request.root_url
                existing.target_url = request.root_url
                existing.error_message = request.error_message
                existing.quality_report_id = quality_report_id
                existing.quality_report_version = quality_report_version
                existing.quality_confirmed_at = quality_confirmed_at
                existing.quality_gate = quality_gate
                existing.quality_confirmation = quality_confirmation
                record = existing
            else:
                record = ExportRecord(
                    article_id=request.article_id,
                    version_no=request.article_version_no,
                    title=request.article_title,
                    provider="twitter",
                    platform="twitter",
                    format="thread" if request.mode == "thread" else "plain_text",
                    status=status,
                    location="",
                    url=request.root_url,
                    target_url=request.root_url,
                    error_message=request.error_message,
                    images_copied=0,
                    word_count=word_count_of(snapshot.get("content", "")),
                    publish_request_id=request.id,
                    theme_snapshot=_dumps(snapshot.get("theme_snapshot") or {}),
                    quality_report_id=quality_report_id,
                    quality_report_version=quality_report_version,
                    quality_confirmed_at=quality_confirmed_at,
                    quality_gate=quality_gate,
                    quality_confirmation=quality_confirmation,
                )
                session.add(record)
            await session.commit()
            await session.refresh(record)
            data = serialize_record(record)
            session.expunge(record)
        if article_id:
            await self._articles.record_export_publication(
                article_id,
                platform="twitter",
                export_status=status,
                url=root_url,
                version_no=version_no,
                error_message=error_message,
                export_id=data.get("id"),
            )
        if mark_published and status == PUBLISH_SUCCESS and article_id:
            article = await self._articles.get(article_id)
            if article is not None and article.status != "published":
                await self._articles.update(article.id, status="published")
        return data

    async def _single_response(self, request_pk: str) -> dict:
        async with self._factory() as session:
            request = await session.get(PublishRequest, request_pk)
            if request is None:
                raise NotFoundError(f"发布请求不存在: {request_pk}")
            tweets = (
                await session.execute(
                    select(PublishTweet)
                    .where(PublishTweet.request_pk == request_pk)
                    .order_by(PublishTweet.position)
                )
            ).scalars().all()
            record = (
                await session.execute(
                    select(ExportRecord)
                    .where(ExportRecord.publish_request_id == request_pk)
                    .order_by(ExportRecord.created_at.desc())
                )
            ).scalars().first()
            record_data = serialize_record(record) if record is not None else None
            snapshot = _json_obj(request.article_snapshot)
            payload = {
                "request_id": request.request_id,
                "publish_request_id": request.id,
                "status": request.status,
                "article_id": request.article_id,
                "version_no": request.article_version_no,
                "title": request.article_title,
                "error_message": request.error_message,
                "root_url": request.root_url,
                "snapshot": snapshot,
                "tweets": [serialize_publish_tweet(tweet) for tweet in tweets],
            }
        root = next(
            (tweet for tweet in payload["tweets"] if tweet["platform_tweet_id"]),
            payload["tweets"][0] if payload["tweets"] else None,
        )
        url = payload["root_url"] or (root["platform_url"] if root else "")
        meta = {
            "tweet_id": root["platform_tweet_id"] if root else "",
            "weighted_length": root["weighted_length"] if root else 0,
        }
        if root and root.get("in_reply_to_tweet_id"):
            meta["in_reply_to_tweet_id"] = root["in_reply_to_tweet_id"]
        return {
            **(record_data or {}),
            "id": (record_data or {}).get("id") or payload["publish_request_id"],
            "article_id": payload["article_id"],
            "version_no": payload["version_no"],
            "title": payload["title"],
            "provider": "twitter",
            "platform": "twitter",
            "format": "plain_text",
            "status": payload["status"],
            "location": "",
            "url": url,
            "target_url": url,
            "error_message": payload["error_message"],
            "images_copied": 0,
            "word_count": (record_data or {}).get(
                "word_count", word_count_of(payload["snapshot"].get("content", ""))
            ),
            "created_at": (record_data or {}).get("created_at") or _iso(utcnow()),
            "message": "推文已发布" if payload["status"] == PUBLISH_SUCCESS else (payload["error_message"] or ""),
            "meta": meta,
            "request_id": payload["request_id"],
            "publish_request_id": payload["publish_request_id"],
            "tweets": payload["tweets"],
        }

    # ---- 发布记录 / 重试 / 人工确认 / 重启恢复 ----

    async def list_requests(
        self,
        *,
        article_id: str | None = None,
        platform: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        async with self._factory() as session:
            stmt = select(PublishRequest).order_by(PublishRequest.created_at.desc()).limit(limit)
            if article_id:
                stmt = stmt.where(PublishRequest.article_id == article_id)
            if platform:
                stmt = stmt.where(PublishRequest.platform == platform)
            requests = (await session.execute(stmt)).scalars().all()
            if not requests:
                return []
            ids = [request.id for request in requests]
            tweets = (
                await session.execute(
                    select(PublishTweet)
                    .where(PublishTweet.request_pk.in_(ids))
                    .order_by(PublishTweet.position)
                )
            ).scalars().all()
            grouped: dict[str, list[PublishTweet]] = {}
            for tweet in tweets:
                grouped.setdefault(tweet.request_pk, []).append(tweet)
            result = [
                serialize_publish_request(request, grouped.get(request.id, []))
                for request in requests
            ]
        return result

    async def get_request(self, request_pk: str) -> dict:
        async with self._factory() as session:
            request = await session.get(PublishRequest, request_pk)
            if request is None:
                request = (
                    await session.execute(
                        select(PublishRequest).where(PublishRequest.request_id == request_pk)
                    )
                ).scalar_one_or_none()
            if request is None:
                raise NotFoundError(f"发布请求不存在: {request_pk}")
            tweets = (
                await session.execute(
                    select(PublishTweet)
                    .where(PublishTweet.request_pk == request.id)
                    .order_by(PublishTweet.position)
                )
            ).scalars().all()
            return serialize_publish_request(request, tweets)

    async def retry_request(self, request_pk: str) -> dict:
        """用户主动重试失败部分：只重发 FAILED/PENDING，已成功推文绝不重复发布。"""
        config = await self._settings.get(SETTING_PUBLISH)
        self._ensure_capability("twitter", config)
        async with self._factory() as session:
            request = await session.get(PublishRequest, request_pk)
            if request is None:
                raise NotFoundError(f"发布请求不存在: {request_pk}")
            if request.platform != "twitter":
                raise ValidationError("仅 X / Twitter 支持推文串重试")
            if request.status in (PUBLISH_PENDING, PUBLISH_PUBLISHING):
                raise InvalidStateError("发布请求正在处理中，请稍后再试")
            tweets = (
                await session.execute(
                    select(PublishTweet)
                    .where(PublishTweet.request_pk == request_pk)
                    .order_by(PublishTweet.position)
                )
            ).scalars().all()
            if any(tweet.status == PUBLISH_UNKNOWN for tweet in tweets):
                raise InvalidStateError("存在状态未知的推文，请先查询或人工确认后再重试")
            retryable = [
                tweet for tweet in tweets if tweet.status in (PUBLISH_FAILED, PUBLISH_PENDING)
            ]
            if not retryable:
                raise InvalidStateError("没有需要重试的失败推文")
            for tweet in retryable:
                tweet.status = PUBLISH_PENDING
                tweet.error_message = None
            request.status = PUBLISH_PUBLISHING
            request.error_message = None
            request.completed_at = None
            await session.commit()
        await self._execute_request(request_pk, config=config)
        await self._record_twitter_export(request_pk, mark_published=False)
        return await self.get_request(request_pk)

    async def confirm_tweet(
        self,
        request_pk: str,
        position: int,
        *,
        action: str,
        tweet_id: str | None = None,
        url: str | None = None,
    ) -> dict:
        """人工确认状态未知的推文：已发布（可附平台 ID/URL）或未发布（可重试）。"""
        normalized_action = str(action or "").strip().lower()
        if normalized_action not in ("published", "not_published"):
            raise ValidationError("action 仅支持 published 或 not_published")
        async with self._factory() as session:
            request = await session.get(PublishRequest, request_pk)
            if request is None:
                raise NotFoundError(f"发布请求不存在: {request_pk}")
            tweet = (
                await session.execute(
                    select(PublishTweet).where(
                        PublishTweet.request_pk == request_pk,
                        PublishTweet.position == position,
                    )
                )
            ).scalar_one_or_none()
            if tweet is None:
                raise NotFoundError(f"推文不存在: 第 {position + 1} 条")
            if tweet.status != PUBLISH_UNKNOWN:
                raise InvalidStateError("仅状态未知的推文需要人工确认")
            if normalized_action == "published":
                tid = str(tweet_id or "").strip()
                link = str(url or "").strip()
                if not tid and link:
                    marker = "/status/"
                    if marker in link:
                        tid = link.split(marker, 1)[1].split("?")[0].strip("/")
                if tid and not link:
                    link = f"https://x.com/i/web/status/{tid}"
                tweet.status = PUBLISH_SUCCESS
                tweet.platform_tweet_id = tid[:64]
                tweet.platform_url = link
                tweet.error_message = None
                tweet.published_at = utcnow()
                if not request.root_tweet_id and tid:
                    request.root_tweet_id = tid[:64]
                    request.root_url = link
            else:
                tweet.status = PUBLISH_FAILED
                tweet.error_message = "用户确认平台未接收该推文"
            await session.commit()
        await self._finalize_request(request_pk)
        await self._record_twitter_export(request_pk, mark_published=False)
        return await self.get_request(request_pk)

    async def recover_interrupted_requests(self) -> int:
        """服务重启恢复：把中断在 PUBLISHING 的推文标记为 UNKNOWN，等待人工确认。"""
        recovered = 0
        async with self._factory() as session:
            requests = (
                await session.execute(
                    select(PublishRequest).where(
                        PublishRequest.status.in_((PUBLISH_PENDING, PUBLISH_PUBLISHING))
                    )
                )
            ).scalars().all()
            for request in requests:
                tweets = (
                    await session.execute(
                        select(PublishTweet)
                        .where(PublishTweet.request_pk == request.id)
                        .order_by(PublishTweet.position)
                    )
                ).scalars().all()
                for tweet in tweets:
                    if tweet.status == PUBLISH_PUBLISHING:
                        tweet.status = PUBLISH_UNKNOWN
                        tweet.error_message = (
                            "服务重启时发布中断，平台可能已接收，状态未知；请查询或人工确认"
                        )
                status = _aggregate_status([tweet.status for tweet in tweets])
                request.status = status
                if status == PUBLISH_UNKNOWN:
                    request.error_message = next(
                        (tweet.error_message for tweet in tweets if tweet.status == PUBLISH_UNKNOWN),
                        "存在状态未知的推文，请查询或人工确认",
                    )
                elif all(tweet.status == PUBLISH_PENDING for tweet in tweets):
                    request.error_message = "服务重启前发布尚未开始，可主动重试"
                elif status == PUBLISH_PARTIAL_SUCCESS:
                    request.error_message = "服务重启时发布中断，部分推文已成功，可重试剩余部分"
                else:
                    request.error_message = request.error_message or "服务重启时发布中断"
                request.completed_at = utcnow()
                recovered += 1
            if recovered:
                await session.commit()
        return recovered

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
        publish_request_id: str | None = None,
        theme_snapshot: dict | None = None,
        quality_report_id: str | None = None,
        quality_report_version: int = 0,
        quality_confirmed_at: datetime | None = None,
        quality_gate: dict | None = None,
        quality_confirmation: dict | None = None,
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
                publish_request_id=publish_request_id,
                theme_snapshot=_dumps(theme_snapshot or {}),
                quality_report_id=quality_report_id,
                quality_report_version=int(quality_report_version or 0),
                quality_confirmed_at=quality_confirmed_at,
                quality_gate=quality_gate,
                quality_confirmation=quality_confirmation,
            )
            session.add(record)
            await session.commit()
            return serialize_record(record)

    async def get_article_for_export(self, article_id: str):  # noqa: ANN201
        article = await self._articles.get(article_id)
        if article is None:
            raise NotFoundError(f"文章不存在: {article_id}")
        return article


def serialize_publish_tweet(tweet: PublishTweet) -> dict:
    return {
        "id": tweet.id,
        "position": tweet.position,
        "text": tweet.text,
        "weighted_length": tweet.weighted_length,
        "max_length": tweet.max_length,
        "status": tweet.status,
        "status_label": TWEET_STATUS_LABELS.get(tweet.status, tweet.status),
        "source": _json_obj(tweet.source),
        "platform_tweet_id": tweet.platform_tweet_id,
        "platform_url": tweet.platform_url,
        "in_reply_to_tweet_id": tweet.in_reply_to_tweet_id,
        "error_message": tweet.error_message,
        "attempt_count": tweet.attempt_count,
        "published_at": _iso(tweet.published_at),
        "created_at": _iso(tweet.created_at),
        "updated_at": _iso(tweet.updated_at),
    }


def serialize_publish_request(request: PublishRequest, tweets: list[PublishTweet]) -> dict:
    serialized_tweets = [serialize_publish_tweet(tweet) for tweet in tweets]
    counts = {
        PUBLISH_SUCCESS: sum(1 for tweet in tweets if tweet.status == PUBLISH_SUCCESS),
        PUBLISH_FAILED: sum(1 for tweet in tweets if tweet.status == PUBLISH_FAILED),
        PUBLISH_UNKNOWN: sum(1 for tweet in tweets if tweet.status == PUBLISH_UNKNOWN),
        PUBLISH_PENDING: sum(1 for tweet in tweets if tweet.status == PUBLISH_PENDING),
    }
    return {
        "id": request.id,
        "publish_request_id": request.id,
        "request_id": request.request_id,
        "article_id": request.article_id,
        "article_title": request.article_title,
        "article_version_no": request.article_version_no,
        "title": request.article_title,
        "version_no": request.article_version_no,
        "platform": request.platform,
        "mode": request.mode,
        "status": request.status,
        "status_label": PUBLISH_STATUS_LABELS.get(request.status, request.status),
        "total_tweets": request.total_tweets,
        "tweet_count": request.total_tweets,
        "published_count": counts[PUBLISH_SUCCESS],
        "failed_count": counts[PUBLISH_FAILED],
        "unknown_count": counts[PUBLISH_UNKNOWN],
        "pending_count": counts[PUBLISH_PENDING],
        "error_message": request.error_message,
        "root_tweet_id": request.root_tweet_id,
        "root_url": request.root_url,
        "article_snapshot": _json_obj(request.article_snapshot),
        "options": _json_obj(request.options),
        "quality_gate": _as_dict(_json_obj(request.options).get("quality_gate")) or None,
        "quality_confirmation": _as_dict(
            _json_obj(request.options).get("quality_confirmation")
        ),
        "quality_report_id": _json_obj(request.options).get("quality_report_id"),
        "quality_report_version": _json_obj(request.options).get("quality_report_version"),
        "tweets": serialized_tweets,
        "created_at": _iso(request.created_at),
        "updated_at": _iso(request.updated_at),
        "completed_at": _iso(request.completed_at),
    }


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
        "publish_request_id": r.publish_request_id,
        "theme_snapshot": _json_obj(getattr(r, "theme_snapshot", "{}") or "{}"),
        "quality_report_id": getattr(r, "quality_report_id", None),
        "quality_report_version": int(getattr(r, "quality_report_version", 0) or 0),
        "quality_confirmed_at": _iso(getattr(r, "quality_confirmed_at", None)),
        "quality_gate": _as_dict(getattr(r, "quality_gate", None)) or None,
        "quality_confirmation": _as_dict(getattr(r, "quality_confirmation", None)),
        "created_at": r.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if r.created_at else None,
    }
