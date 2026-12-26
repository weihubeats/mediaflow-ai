"""统一渲染 API：主题/平台能力目录 + 预览渲染（编辑器与发布中心共用）。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from mediaflow.api.deps import get_container
from mediaflow.core.errors import ValidationError
from mediaflow.publishers.image_context import (
    apply_local_image_checks,
    build_article_image_context,
)
from mediaflow.publishers.renderers import get_renderer, render_catalog
from mediaflow.publishers.themes import DEFAULT_THEME, theme_from_snapshot

router = APIRouter(prefix="/render", tags=["render"])


@router.get("/catalog")
async def catalog(request: Request) -> dict:
    """主题清单（内置 + 自定义）+ 各平台渲染能力/降级说明。"""
    container = get_container(request)
    themes_data = await container.themes_service.list_themes()
    extra = [
        {
            "key": item["key"],
            "label": item["label"],
            "description": item.get("description") or "",
            "base_theme": item.get("base_theme") or DEFAULT_THEME,
        }
        for item in themes_data["themes"]
        if not item.get("builtin")
    ]
    data = render_catalog(extra)
    data["default_theme"] = themes_data.get("default_theme", DEFAULT_THEME)
    data["custom_themes"] = [
        {
            "key": item["key"],
            "label": item["label"],
            "description": item.get("description") or "",
            "builtin": False,
            "base_theme": item.get("base_theme") or DEFAULT_THEME,
            "tokens": item.get("tokens") or {},
            "updated_at": item.get("updated_at") or "",
        }
        for item in themes_data["themes"]
        if not item.get("builtin")
    ]
    return data


def _absolutize_preview_assets(payload: dict, base_url: str) -> None:
    """把预览 HTML 里的 /files/ 本地图片改成绝对地址，iframe srcDoc 才能加载。"""
    import re

    base = (base_url or "").rstrip("/")
    pattern = re.compile(r"""(<img\b[^>]*?\bsrc=["'])(/files/[^"']+)(["'])""")
    image_count = 0
    for key in ("preview_html", "platform_html", "html"):
        html = payload.get(key)
        if not isinstance(html, str) or not html:
            continue
        if key == "preview_html":
            image_count = len(re.findall(r"<img\b", html))
        if base:
            payload[key] = pattern.sub(
                lambda m: f"{m.group(1)}{base}{m.group(2)}{m.group(3)}", html
            )
    payload["media_report"] = {"image_count": image_count, "has_local_files": image_count > 0}


@router.post("/preview")
async def preview(request: Request, body: dict) -> dict:
    """把 Markdown 渲染为统一产物：预览 HTML / 平台 HTML / 纯文本 / 原文。

    输入：Markdown、标题、目标平台、主题（可省略 → 作者品牌作用域解析）、
    作者品牌配置（可选覆盖）、文章类型/文章 ID（作用域解析）、历史主题快照
    （theme_snapshot，用于复现历史文章主题）、图片资源映射（image_map）。
    预览只接收 Markdown 与渲染参数，不写入文章，因此切换主题/平台不会改动正文。

    客户端可通过 AbortSignal 取消请求：入口先检查连接是否已断开，避免为已放弃的
    预览继续解析 Markdown；CPU 渲染放到线程池执行，避免阻塞事件循环影响取消与其他请求。
    """
    if await request.is_disconnected():
        return {}
    container = get_container(request)
    body = body or {}
    markdown = str(body.get("markdown") or "")
    title = str(body.get("title") or "")
    platform = str(body.get("platform") or "generic").strip() or "generic"
    explicit_theme = str(body.get("theme") or "").strip()
    article_type = str(body.get("article_type") or "").strip()
    article_id = str(body.get("article_id") or "").strip()

    try:
        renderer = get_renderer(platform)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    image_map = body.get("image_map")
    if image_map is not None and not isinstance(image_map, dict):
        raise ValidationError("image_map 必须是 URL 映射对象")

    author_brand_input = body.get("author_brand")
    if author_brand_input is not None and not isinstance(author_brand_input, dict):
        raise ValidationError("author_brand 必须是配置对象")

    merged_brand = dict(author_brand_input) if isinstance(author_brand_input, dict) else {}

    snapshot_theme = None
    if body.get("theme_snapshot") is not None:
        snapshot_theme = theme_from_snapshot(body.get("theme_snapshot"))
        if snapshot_theme is None:
            raise ValidationError("theme_snapshot 不是合法的主题快照")

    if snapshot_theme is not None:
        theme_obj, theme_source = snapshot_theme, "snapshot"
    else:
        theme_obj, theme_source = await container.themes_service.resolve_for_context(
            explicit_theme=explicit_theme,
            author_brand_input=author_brand_input if isinstance(author_brand_input, dict) else None,
            platform=renderer.platform,
            article_type=article_type or None,
            article_id=article_id or None,
        )

    if await request.is_disconnected():
        return {}

    image_map_values = {str(k): str(v) for k, v in (image_map or {}).items()} or None
    # 图片校验上下文与发布中心一致：文章关联来源的允许/排除图片 + 本地图片存在性
    image_context = await build_article_image_context(
        container.session_factory,
        article_id,
        image_map=image_map_values,
        article_type=article_type,
    )
    await apply_local_image_checks(
        markdown, image_context, container.storage, image_map=image_map_values
    )
    if await request.is_disconnected():
        return {}
    result = await run_in_threadpool(
        renderer.render,
        markdown,
        title=title,
        theme=theme_obj,
        image_map=image_map_values,
        author_brand=merged_brand,
        image_context=image_context,
        article_type=article_type,
    )
    if await request.is_disconnected():
        return {}
    payload = result.to_dict()
    _absolutize_preview_assets(payload, str(request.base_url))
    reference_report = payload.get("reference_report") or {}
    reference_blockers = int(reference_report.get("blockers") or 0)
    reference_warnings = int(reference_report.get("warnings") or 0)
    payload["reference_status"] = (
        "blocked" if reference_blockers > 0
        else "needs_confirmation" if reference_warnings > 0
        else "passed"
    )
    payload["requires_confirmation"] = bool(
        reference_warnings > 0 and reference_blockers == 0 and not payload.get("errors")
    )
    payload["theme_source"] = theme_source
    payload["author_brand"] = {
        key: merged_brand.get(key) for key in ("default_theme",)
    }
    return payload

