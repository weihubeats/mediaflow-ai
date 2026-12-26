"""指令直达出稿编排服务。

把一段自由文本指令编译成一次完整生成：
解析 → 素材落地与时效核验 → 风格锚定 → 复用 16 阶段生成管线 →
标题组 + 微信可复制 HTML 交付。全程短事务，等待子任务期间不持数据库会话。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.briefs.freshness import detect_freshness_conflicts
from mediaflow.briefs.models import (
    BRIEF_DRAFT,
    BRIEF_FAILED,
    BRIEF_QUEUED,
    BRIEF_RUNNING,
    BRIEF_SUCCEEDED,
    BriefRecord,
)
from mediaflow.briefs.parser import ParsedBrief, parse_brief
from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.models.source import SOURCE_FETCHED
from mediaflow.tasks.handlers.deps import get_services
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

TASK_TYPE_BRIEF_COMPOSE = "brief_compose"
_CHECK_CANCEL = Callable[[], None] | None


def _loads(raw: Any, fallback: Any) -> Any:
    if raw is None:
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def serialize_brief(row: BriefRecord) -> dict[str, Any]:
    return {
        "id": row.id,
        "status": row.status,
        "raw_instruction": row.raw_instruction,
        "parsed": _loads(row.parsed_json, {}),
        "source_ids": _loads(row.source_ids_json, []),
        "style_reference_id": row.style_reference_id,
        "style_features": _loads(row.style_features_json, {}),
        "warnings": _loads(row.warnings_json, []),
        "result": _loads(row.result_json, {}),
        "task_id": row.task_id,
        "job_id": row.job_id,
        "article_id": row.article_id,
        "error_message": row.error_message,
        "created_at": row.created_at.isoformat() + "Z" if row.created_at else None,
        "updated_at": row.updated_at.isoformat() + "Z" if row.updated_at else None,
    }


def _render_style_anchor(features: dict[str, Any], title: str = "") -> str:
    """把范文的确定性风格特征渲染成写作约束，只学结构与节奏。"""
    if not features:
        return ""
    lines = [
        "【本次参考文风锚（仅学习结构与节奏，严禁搬运该范文的事实、人物、观点与数据）】",
        f"- 参考范文标题：{title or '用户提供的公众号文章'}",
        f"- 段落：{features.get('paragraph_habit') or '短段落为主'}，"
        f"平均每段约 {round(float(features.get('avg_paragraph_chars') or 0))} 字，适当单句成段",
        f"- 句式：{features.get('sentence_length') or '简短直白'}，"
        f"平均约 {round(float(features.get('avg_sentence_chars') or 0))} 字",
        f"- 语感：{features.get('colloquial_level') or '口语化'}，"
        f"观点表达：{features.get('opinion_expression') or '关键判断独立成句并加粗'}",
    ]
    if features.get("heading_count"):
        lines.append(f"- 小标题：约 {features['heading_count']} 个，口语化陈述或提问式")
    if features.get("opening_pattern"):
        lines.append(f"- 开头模式：{features['opening_pattern']}（只学切入点，不复制内容）")
    if features.get("ending_pattern"):
        lines.append(f"- 结尾模式：{features['ending_pattern']}（只学收束方式，不复制观点）")
    if features.get("title_habit"):
        lines.append(f"- 标题习惯：{features['title_habit']}")
    lines.append(f"- 表情符号：{'不使用' if not features.get('emoji_count') else '克制使用'}")
    lines.append("- 事实边界：所有事实、引语、评论必须来自本次指令素材或已核验来源，不得从参考范文搬用")
    return "\n".join(lines)


class BriefService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        task_service: TaskService,
    ):
        self._factory = session_factory
        self._tasks = task_service

    async def _get_row(self, brief_id: str) -> BriefRecord:
        async with self._factory() as session:
            row = await session.get(BriefRecord, brief_id)
            if row is None:
                raise NotFoundError(f"出稿指令不存在: {brief_id}")
            return row

    async def create(self, raw_instruction: str, *, auto_start: bool = True) -> dict[str, Any]:
        text = str(raw_instruction or "").strip()
        if not text:
            raise ValidationError("请粘贴指令或素材内容")
        parsed = parse_brief(text)
        row = BriefRecord(
            status=BRIEF_DRAFT,
            raw_instruction=text,
            parsed_json=parsed.model_dump(mode="json"),
            warnings_json=parsed.warnings,
        )
        async with self._factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
        if auto_start:
            return await self.start(row.id)
        return serialize_brief(row)

    async def get(self, brief_id: str) -> dict[str, Any]:
        return serialize_brief(await self._get_row(brief_id))

    def _settings(self) -> Any:
        from mediaflow.services.settings_service import SETTING_BRIEF_DEFAULTS

        settings = getattr(get_services(), "settings_service", None)
        if settings is None:
            raise ValidationError("设置服务尚未初始化")
        return settings, SETTING_BRIEF_DEFAULTS

    async def get_defaults(self) -> dict[str, Any]:
        """读取指令出稿默认配置（默认风格锚 + 标题数量）。"""
        settings, key = self._settings()
        raw = await settings.get(key)
        features = raw.get("style_features") if isinstance(raw.get("style_features"), dict) else {}
        return {
            "style_reference_id": str(raw.get("style_reference_id") or ""),
            "style_reference_url": str(raw.get("style_reference_url") or ""),
            "style_title": str(raw.get("style_title") or ""),
            "style_features": features,
            "title_count": int(raw.get("title_count") or 5),
            "platform": str(raw.get("platform") or "wechat"),
            "has_style_anchor": bool(features or raw.get("style_reference_id") or raw.get("style_reference_url")),
        }

    async def _apply_defaults(self, parsed: ParsedBrief) -> None:
        """指令未显式指定标题数时套用默认配置；风格锚在采集阶段套用。"""
        defaults = await self.get_defaults()
        if not parsed.intent.title_count_explicit:
            parsed.intent.title_count = defaults["title_count"]

    async def _build_anchor_from_input(
        self,
        body: dict[str, Any],
        *,
        check_cancel: _CHECK_CANCEL = None,
    ) -> tuple[str, str, str, dict[str, Any]]:
        """从 style_references.id 或范文 URL 生成确定性风格锚。"""
        from mediaflow.models.style import StyleReference
        from mediaflow.services.style_learning_service import StyleLearningService

        ref_id = str(body.get("style_reference_id") or "").strip()
        if ref_id:
            async with self._factory() as session:
                row = await session.get(StyleReference, ref_id)
                if row is None:
                    raise ValidationError(f"参考范文不存在: {ref_id}")
                meta = row.metadata_json if isinstance(row.metadata_json, dict) else {}
                features = row.features if isinstance(row.features, dict) else {}
                return row.id, str(meta.get("url") or ""), row.title or "", features

        url = str(body.get("style_reference_url") or "").strip()
        if not url:
            raise ValidationError("请提供 style_reference_id 或 style_reference_url")
        source = await self._fetch_source(url, check_cancel=check_cancel)
        body_text = (source.markdown_content or source.content or "").strip()
        if source.fetch_status != SOURCE_FETCHED or not body_text:
            raise ValidationError(f"参考范文抓取失败：{source.error_message or '正文为空'}")
        created = await StyleLearningService(self._factory).create_reference(
            {
                "title": source.title or "公众号参考范文",
                "content": body_text,
                "source": "wechat_url",
                "platform": "wechat",
                "metadata": {"url": url, "brief_default": True},
            }
        )
        return str(created["id"]), url, str(created.get("title") or ""), created.get("features") or {}

    async def save_defaults(
        self,
        body: dict[str, Any],
        *,
        check_cancel: _CHECK_CANCEL = None,
    ) -> dict[str, Any]:
        """保存默认风格锚与出稿偏好；整份写回避免深合并残留旧特征。"""
        settings, key = self._settings()
        patch: dict[str, Any] = {}
        if "title_count" in body:
            try:
                count = int(body["title_count"])
            except (TypeError, ValueError) as exc:
                raise ValidationError("title_count 必须是整数") from exc
            patch["title_count"] = max(3, min(8, count))
        if "platform" in body:
            patch["platform"] = str(body.get("platform") or "wechat")

        if body.get("clear_style_anchor"):
            patch.update(
                {
                    "style_reference_id": "",
                    "style_reference_url": "",
                    "style_title": "",
                    "style_features": {},
                }
            )
        elif body.get("style_reference_id") or body.get("style_reference_url"):
            ref_id, url, title, features = await self._build_anchor_from_input(
                body, check_cancel=check_cancel
            )
            patch.update(
                {
                    "style_reference_id": ref_id,
                    "style_reference_url": url,
                    "style_title": title,
                    "style_features": features,
                }
            )

        if patch:
            await settings.mutate(key, lambda current: {**current, **patch})
        return await self.get_defaults()

    async def _resolve_default_anchor(self) -> dict[str, Any]:
        """读取默认风格锚；缓存特征为空时回退查 style_references 表。"""
        from mediaflow.models.style import StyleReference

        defaults = await self.get_defaults()
        features: dict[str, Any] = defaults["style_features"]
        title = defaults["style_title"]
        ref_id = defaults["style_reference_id"]
        if not features and ref_id:
            async with self._factory() as session:
                row = await session.get(StyleReference, ref_id)
                if row is not None:
                    features = row.features if isinstance(row.features, dict) else {}
                    title = title or row.title or ""
        return {
            "features": features,
            "title": title,
            "ref_id": ref_id,
            "url": defaults["style_reference_url"],
        }

    async def start(self, brief_id: str, *, parsed_override: dict | None = None) -> dict[str, Any]:
        row = await self._get_row(brief_id)
        if row.status in (BRIEF_QUEUED, BRIEF_RUNNING):
            raise ValidationError("该出稿任务已在执行中")
        parsed = (
            ParsedBrief.model_validate(parsed_override)
            if isinstance(parsed_override, dict)
            else ParsedBrief.model_validate(_loads(row.parsed_json, {}))
        )
        await self._apply_defaults(parsed)
        async with self._factory() as session:
            current = await session.get(BriefRecord, brief_id)
            if current is None:
                raise NotFoundError(f"出稿指令不存在: {brief_id}")
            current.parsed_json = parsed.model_dump(mode="json")
            current.warnings_json = list(parsed.warnings)
            current.status = BRIEF_QUEUED
            current.error_message = None
            current.result_json = {}
            current.updated_at = utcnow()
            await session.commit()

        task = await self._tasks.create(
            TASK_TYPE_BRIEF_COMPOSE,
            {"brief_id": brief_id},
            timeout_seconds=3600,
            max_attempts=1,
        )
        async with self._factory() as session:
            current = await session.get(BriefRecord, brief_id)
            if current is not None:
                current.task_id = task.id
                current.updated_at = utcnow()
                await session.commit()
        return await self.get(brief_id)

    async def _wait_task(
        self,
        task_id: str,
        *,
        timeout: float,
        check_cancel: _CHECK_CANCEL = None,
    ) -> Any:
        from mediaflow.models.task import TASK_CANCELLED, TASK_FAILED, TASK_SUCCESS

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if check_cancel is not None:
                check_cancel()
            task = await self._tasks.get(task_id)
            if task.status in (TASK_SUCCESS, TASK_FAILED, TASK_CANCELLED):
                return task
            await asyncio.sleep(0.2)
        raise ValidationError(f"等待任务超时: {task_id}")

    async def _fetch_source(
        self,
        url: str,
        *,
        check_cancel: _CHECK_CANCEL = None,
    ) -> Any:
        services = get_services()
        source_service = getattr(services, "source_service", None)
        if source_service is None:
            raise ValidationError("来源采集服务尚未初始化")
        fetched = await source_service.enqueue_fetch(url, force=True)
        source = fetched["source"]
        task_id = fetched.get("task_id")
        if not fetched["reused"] or source.fetch_status != SOURCE_FETCHED:
            if not task_id:
                raise ValidationError(f"来源采集任务未创建: {url}")
            finished = await self._wait_task(str(task_id), timeout=240, check_cancel=check_cancel)
            if finished.status != "SUCCESS":
                raise ValidationError(f"来源采集失败：{finished.last_error or finished.status}")
            source = await source_service.get(source.id)
        return source

    async def _collect(
        self,
        brief_id: str,
        parsed: ParsedBrief,
        *,
        check_cancel: _CHECK_CANCEL = None,
    ) -> tuple[str, list[str], list[str], dict[str, Any], str | None, str]:
        """落地素材、核实时效并提取风格锚。返回 (manual_text, source_ids, warnings, features, ref_id, style_title)。"""
        from mediaflow.services.style_learning_service import StyleLearningService

        warnings: list[str] = list(parsed.warnings)
        manual_parts: list[str] = []
        source_ids: list[str] = []
        fetched_docs: list[tuple[str, str, str]] = []

        for item in parsed.materials:
            if check_cancel is not None:
                check_cancel()
            if item.kind == "text":
                label = item.label or "指令素材"
                manual_parts.append(f"【{label}】\n{item.content.strip()}")
                continue
            try:
                source = await self._fetch_source(item.url, check_cancel=check_cancel)
            except Exception as exc:  # noqa: BLE001 单条来源失败不阻断整体出稿
                warnings.append(f"来源抓取失败（{item.url}）：{exc}")
                continue
            body = (source.markdown_content or source.content or "").strip()
            if source.fetch_status != SOURCE_FETCHED or not body:
                warnings.append(f"来源未抓到正文（{item.url}）：{source.error_message or '正文为空'}")
                continue
            source_ids.append(source.id)
            fetched_docs.append((item.url, source.title or "", body))
            if item.context_hint:
                warnings.extend(
                    detect_freshness_conflicts(item.url, item.context_hint, source.title or "", body)
                )

        style_features: dict[str, Any] = {}
        style_ref_id: str | None = None
        style_title = ""
        ref = parsed.style_reference
        if ref and ref.url:
            try:
                source = await self._fetch_source(ref.url, check_cancel=check_cancel)
                body = (source.markdown_content or source.content or "").strip()
                if source.fetch_status == SOURCE_FETCHED and body:
                    style_service = StyleLearningService(self._factory)
                    created = await style_service.create_reference(
                        {
                            "title": source.title or ref.title or "公众号参考范文",
                            "content": body,
                            "source": "wechat_url",
                            "platform": "wechat",
                            "metadata": {"url": ref.url, "brief_id": brief_id},
                        }
                    )
                    style_ref_id = created["id"]
                    style_features = created.get("features") or {}
                    style_title = created.get("title") or ""
                else:
                    warnings.append(f"参考范文抓取失败（{ref.url}），本次不应用风格锚")
            except Exception as exc:  # noqa: BLE001 范文抓取失败仅降级，不阻断生成
                warnings.append(f"参考范文抓取失败（{ref.url}）：{exc}，本次不应用风格锚")

        if not style_features:
            try:
                anchor = await self._resolve_default_anchor()
            except Exception:  # noqa: BLE001 默认锚不可用时降级为不使用
                anchor = {"features": {}, "title": "", "ref_id": ""}
            if anchor["features"]:
                style_features = anchor["features"]
                style_ref_id = anchor["ref_id"] or None
                style_title = anchor["title"]
                warnings.append(
                    f"已套用默认风格锚：{style_title or '公众号参考范文'}（仅学习结构与节奏，不搬运事实）"
                )

        async with self._factory() as session:
            row = await session.get(BriefRecord, brief_id)
            if row is not None:
                row.source_ids_json = source_ids
                row.style_reference_id = style_ref_id
                row.style_features_json = style_features
                row.warnings_json = warnings
                row.updated_at = utcnow()
                await session.commit()

        return "\n\n".join(manual_parts), source_ids, warnings, style_features, style_ref_id, style_title

    def _build_gen_config(
        self,
        parsed: ParsedBrief,
        *,
        manual_text: str,
        source_ids: list[str],
        warnings: list[str],
        style_features: dict[str, Any],
        style_title: str = "",
    ) -> dict[str, Any]:
        intent = parsed.intent
        parts: list[str] = []
        goal = (intent.goal_text or "").strip()
        if goal:
            parts.append(f"【发布意图】\n{goal}")
        parts.append(
            f"【交付要求】platform={intent.platform}；提供 {intent.title_count} 个吸引人的标题；"
            "正文为可直接复制到微信公众号发布的完整文章，不输出解释性前言或元说明。"
        )
        anchor = _render_style_anchor(style_features, title=style_title)
        if anchor:
            parts.append(anchor)
        freshness = [w for w in warnings if w.startswith("时效核验")]
        if freshness:
            parts.append("【时效核验提示（请以实时抓取来源为准）】\n" + "\n".join(freshness))
        parts.append(
            "【事实红线】只使用本次指令素材与已采集来源中的可核验事实；"
            "参考范文仅供学习结构与节奏，严禁搬运其事实、评论人物、观点或数据；"
            "无法核实的内容不得写成确定事实。"
        )
        return {
            "platform": intent.platform,
            "article_type": intent.article_type,
            "source_ids": source_ids,
            "manual_text": manual_text,
            "custom_instruction": "\n\n".join(parts),
            "word_mode": "free",
        }

    async def execute(self, brief_id: str, *, check_cancel: _CHECK_CANCEL = None) -> dict[str, Any]:
        row = await self._get_row(brief_id)
        parsed = ParsedBrief.model_validate(_loads(row.parsed_json, {}))
        async with self._factory() as session:
            current = await session.get(BriefRecord, brief_id)
            if current is not None:
                current.status = BRIEF_RUNNING
                current.updated_at = utcnow()
                await session.commit()

        services = get_services()
        generation_service = getattr(services, "generation_service", None)
        publish_service = getattr(services, "publish_service", None)
        if generation_service is None or publish_service is None:
            raise ValidationError("出稿服务尚未初始化")

        manual_text, source_ids, warnings, style_features, _, style_title = await self._collect(
            brief_id, parsed, check_cancel=check_cancel
        )
        if check_cancel is not None:
            check_cancel()

        config = self._build_gen_config(
            parsed,
            manual_text=manual_text,
            source_ids=source_ids,
            warnings=warnings,
            style_features=style_features,
            style_title=style_title,
        )
        created = await generation_service.create_job(config)
        job_id = created["job"]["id"]
        async with self._factory() as session:
            current = await session.get(BriefRecord, brief_id)
            if current is not None:
                current.job_id = job_id
                current.updated_at = utcnow()
                await session.commit()

        finished = await self._wait_task(
            str(created["task_id"]), timeout=1800, check_cancel=check_cancel
        )
        job = await generation_service.get_job(job_id)
        if finished.status != "SUCCESS" or job.get("status") != "SUCCEEDED":
            raise ValidationError(
                f"文章生成失败：{job.get('error_message') or finished.last_error or finished.status}"
            )
        article_id = job.get("article_id")
        if not article_id:
            raise ValidationError("生成任务完成但未产出文章")

        preview = await publish_service.preview(str(article_id), "wechat")
        titles = _extract_titles(job.get("title_set"))
        result = {
            "article_id": str(article_id),
            "job_id": job_id,
            "title": job.get("title") or preview.get("title") or "",
            "titles": titles,
            "title_count": parsed.intent.title_count,
            "markdown": preview.get("markdown") or "",
            "preview_html": preview.get("preview_html") or "",
            "wechat_html": preview.get("platform_html") or preview.get("html") or "",
            "plain_text": preview.get("text") or "",
            "copy_guard": {
                "article_version_no": preview.get("article_version_no"),
                "article_updated_at": preview.get("article_updated_at"),
                "reference_status": preview.get("reference_status"),
                "publishable": preview.get("publishable"),
            },
            "quality": job.get("quality") or {},
            "warnings": warnings,
        }
        async with self._factory() as session:
            current = await session.get(BriefRecord, brief_id)
            if current is not None:
                current.status = BRIEF_SUCCEEDED
                current.article_id = str(article_id)
                current.result_json = result
                current.error_message = None
                current.updated_at = utcnow()
                await session.commit()
        return await self.get(brief_id)


def _extract_titles(title_set: Any) -> list[dict[str, Any]]:
    if not isinstance(title_set, dict):
        return []
    recommended = title_set.get("recommended_candidate_id") or ""
    selected = title_set.get("selected_candidate_id") or ""
    for key in ("candidates", "titles", "items"):
        raw = title_set.get(key)
        if isinstance(raw, list):
            items = [item for item in raw if isinstance(item, dict)]
            for item in items:
                cid = str(item.get("id") or "")
                item["recommended"] = bool(cid and cid == recommended)
                item["selected"] = bool(cid and cid == selected)
            return items
    return []


@task_handler(TASK_TYPE_BRIEF_COMPOSE)
async def brief_compose_handler(ctx: Any) -> dict[str, Any]:
    from mediaflow.tasks.handlers.deps import get_services

    brief_id = str((ctx.payload or {}).get("brief_id") or "").strip()
    if not brief_id:
        raise ValidationError("出稿任务缺少 brief_id")
    service = BriefService(get_services().session_factory, get_services().task_service)
    try:
        result = await service.execute(brief_id, check_cancel=ctx.check_cancel)
        await ctx.log(f"出稿完成：{brief_id} → 文章 {result['article_id']}")
        return {"brief_id": brief_id, "article_id": result["article_id"]}
    except Exception as exc:
        async with service._factory() as session:
            row = await session.get(BriefRecord, brief_id)
            if row is not None:
                row.status = BRIEF_FAILED
                row.error_message = str(exc)
                row.updated_at = utcnow()
                await session.commit()
        raise
