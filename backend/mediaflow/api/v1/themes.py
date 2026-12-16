"""自定义排版主题 API：目录/详情/创建副本/更新/复制/删除/恢复/作用域/草稿预览。

安全约束：
- 只接受安全 JSON Token（颜色/字号/行高/字体白名单），拒绝任意 CSS/JS；
- 内置主题只读：更新/删除返回 422 并提示基于内置创建副本；
- 草稿预览不落库，校验后构造临时 Theme 交给统一 ArticleRenderer 渲染。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from mediaflow.api.deps import get_container
from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.publishers.renderers import get_renderer
from mediaflow.publishers.themes import (
    DEFAULT_THEME,
    THEMES,
    ThemeTokenError,
    builtin_theme_tokens,
    clean_theme_tokens,
    custom_theme_from_tokens,
    is_builtin_theme,
    theme_snapshot,
)

router = APIRouter(prefix="/themes", tags=["themes"])


@router.get("")
async def list_themes(request: Request) -> dict:
    container = get_container(request)
    return await container.themes_service.list_themes()


@router.post("")
async def create_theme(request: Request, body: dict) -> dict:
    container = get_container(request)
    return await container.themes_service.create_theme(body or {})


@router.post("/scope")
@router.put("/scope")
async def set_theme_scope(request: Request, body: dict) -> dict:
    payload = body or {}
    container = get_container(request)
    return await container.themes_service.set_scope(
        str(payload.get("scope") or ""),
        payload.get("target") if payload.get("target") is not None else None,
        payload.get("theme") if payload.get("theme") is not None else None,
    )


@router.post("/preview")
async def preview_draft(request: Request, body: dict) -> dict:
    """草稿主题实时预览：token 未保存也可以先看渲染结果（不写库）。"""
    if await request.is_disconnected():
        return {}
    container = get_container(request)
    payload = body or {}
    markdown = str(payload.get("markdown") or "")
    title = str(payload.get("title") or "")
    platform = str(payload.get("platform") or "generic").strip() or "generic"
    try:
        renderer = get_renderer(platform)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    image_map = payload.get("image_map")
    if image_map is not None and not isinstance(image_map, dict):
        raise ValidationError("image_map 必须是 URL 映射对象")
    image_map_values = {str(k): str(v) for k, v in (image_map or {}).items()} or None

    theme_key = str(payload.get("theme_key") or payload.get("theme") or "").strip()
    raw_tokens = payload.get("tokens")
    if raw_tokens is None:
        if not theme_key:
            raise ValidationError("缺少主题：请提供 theme（已保存主题）或 tokens（草稿样式）")
        theme = await container.themes_service.resolve_theme(theme_key)
    else:
        if not isinstance(raw_tokens, dict):
            raise ValidationError("tokens 必须是 JSON 对象")
        base_theme = str(payload.get("base_theme") or "").strip()
        base_tokens: dict[str, str] | None = None
        draft_key = "custom_preview"
        if theme_key and not is_builtin_theme(theme_key):
            try:
                record = await container.themes_service.get_theme(theme_key)
            except NotFoundError:
                record = None
            if record is not None:
                base_tokens = dict(record.get("tokens") or {})
                base_theme = base_theme or str(record.get("base_theme") or DEFAULT_THEME)
                draft_key = theme_key
        if base_tokens is None:
            if not base_theme:
                base_theme = DEFAULT_THEME
            if base_theme not in THEMES:
                raise ValidationError(
                    f"未知基础主题: {base_theme}（可选 {'/'.join(THEMES)}）"
                )
            base_tokens = builtin_theme_tokens(base_theme)
        try:
            clean = clean_theme_tokens(raw_tokens, base=base_tokens)
        except ThemeTokenError as exc:
            raise ValidationError(f"主题样式校验失败：{exc}") from exc
        theme = custom_theme_from_tokens(
            draft_key,
            clean,
            base_theme=base_theme if base_theme in THEMES else DEFAULT_THEME,
            label=str(payload.get("label") or "草稿预览")[:40],
        )

    if await request.is_disconnected():
        return {}
    result = await run_in_threadpool(
        renderer.render,
        markdown,
        title=title,
        theme=theme,
        image_map=image_map_values,
    )
    if await request.is_disconnected():
        return {}
    data: dict[str, Any] = result.to_dict()
    data["theme_source"] = "draft"
    data["theme_snapshot"] = theme_snapshot(theme)
    return data


@router.get("/{key}")
async def get_theme(request: Request, key: str) -> dict:
    return await get_container(request).themes_service.get_theme(key)


@router.put("/{key}")
async def update_theme(request: Request, key: str, body: dict) -> dict:
    return await get_container(request).themes_service.update_theme(key, body or {})


@router.delete("/{key}")
async def delete_theme(request: Request, key: str) -> dict:
    return await get_container(request).themes_service.delete_theme(key)


@router.post("/{key}/duplicate")
async def duplicate_theme(request: Request, key: str, body: dict | None = None) -> dict:
    return await get_container(request).themes_service.duplicate_theme(key, body or {})


@router.post("/{key}/restore")
async def restore_theme(request: Request, key: str) -> dict:
    return await get_container(request).themes_service.restore_theme(key)


@router.post("/{key}/default")
async def set_default_theme(request: Request, key: str) -> dict:
    return await get_container(request).themes_service.set_default(key)
