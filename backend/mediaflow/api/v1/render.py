"""统一渲染 API：主题/平台能力目录 + 预览渲染（编辑器与发布中心共用）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from mediaflow.api.deps import get_container
from mediaflow.branding.service import load_effective_brand
from mediaflow.core.errors import ValidationError
from mediaflow.publishers.renderers import get_renderer, render_catalog
from mediaflow.publishers.themes import DEFAULT_THEME, THEME_KEYS

router = APIRouter(prefix="/render", tags=["render"])


@router.get("/catalog")
async def catalog() -> dict:
    """主题清单 + 各平台渲染能力/降级说明。"""
    return render_catalog()


def _resolve_theme_choice(
    *,
    explicit_theme: str,
    author_brand_input: dict[str, Any] | None,
    effective_brand: dict[str, Any],
) -> tuple[str, str]:
    """返回 (theme_key, theme_source)：显式 > 请求作者品牌 > 设置里的作者品牌 > default。"""
    if explicit_theme:
        if explicit_theme not in THEME_KEYS:
            raise ValidationError(f"未知排版主题: {explicit_theme}（可选 {'/'.join(THEME_KEYS)}）")
        return explicit_theme, "explicit"

    override_theme = ""
    if isinstance(author_brand_input, dict):
        override_theme = str(author_brand_input.get("default_theme") or "").strip()
    if override_theme:
        if override_theme not in THEME_KEYS:
            raise ValidationError(
                f"作者品牌默认主题无效: {override_theme}（可选 {'/'.join(THEME_KEYS)}）"
            )
        return override_theme, "author_brand"

    brand_theme = str(effective_brand.get("default_theme") or "").strip()
    if brand_theme:
        if brand_theme not in THEME_KEYS:
            raise ValidationError(
                f"作者品牌默认主题无效: {brand_theme}（可选 {'/'.join(THEME_KEYS)}）"
            )
        return brand_theme, "settings"

    return DEFAULT_THEME, "default"


@router.post("/preview")
async def preview(request: Request, body: dict) -> dict:
    """把 Markdown 渲染为统一产物：预览 HTML / 平台 HTML / 纯文本 / 原文。

    输入：Markdown、标题、目标平台、主题（可省略 → 作者品牌默认/设置默认）、
    作者品牌配置（可选覆盖）、图片资源映射（image_map）。
    预览只接收 Markdown 与渲染参数，不写入文章，因此切换主题/平台不会改动正文。
    """
    container = get_container(request)
    body = body or {}
    markdown = str(body.get("markdown") or "")
    title = str(body.get("title") or "")
    platform = str(body.get("platform") or "generic").strip() or "generic"
    explicit_theme = str(body.get("theme") or "").strip()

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

    effective_brand = await load_effective_brand(
        container.settings_service, platform=renderer.platform
    )
    merged_brand = dict(effective_brand)
    if isinstance(author_brand_input, dict):
        merged_brand.update(author_brand_input)

    theme, theme_source = _resolve_theme_choice(
        explicit_theme=explicit_theme,
        author_brand_input=author_brand_input if isinstance(author_brand_input, dict) else None,
        effective_brand=effective_brand,
    )

    result = renderer.render(
        markdown,
        title=title,
        theme=theme,
        image_map={str(k): str(v) for k, v in (image_map or {}).items()} or None,
        author_brand=merged_brand,
    )
    payload = result.to_dict()
    payload["theme_source"] = theme_source
    payload["author_brand"] = {
        key: merged_brand.get(key)
        for key in (
            "author_name",
            "author_signature",
            "default_platform",
            "default_theme",
        )
    }
    return payload
