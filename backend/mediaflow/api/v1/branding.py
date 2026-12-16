"""作者品牌 API：配置读写、模板校验/预览、正文应用。

配置复用 settings 表（author_brand），前端经此路由做真实持久化；
「应用到正文」 encodes 配置优先级，且不自动写库，交由调用方决定保存。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from mediaflow.api.deps import get_container

router = APIRouter(prefix="/branding", tags=["branding"])


@router.get("")
async def get_branding(request: Request) -> dict:
    """读取作者品牌配置（含只读元数据：变量/平台/文章类型/主题/示例模板）。"""
    container = get_container(request)
    return await container.author_branding_service.get_config()


@router.put("")
async def update_branding(request: Request, body: dict) -> dict:
    """增量更新配置；模板含非法变量时返回 422，不落库。

    手动保存会记录历史版本并把改动字段标记为 manual（手动配置优先于自动学习）。
    """
    container = get_container(request)
    before = await container.author_branding_service.get_config()
    result = await container.author_branding_service.update_config(body)
    if container.brand_learning_service is not None:
        await container.brand_learning_service.record_manual_update(before, result)
    return result


@router.post("/validate")
async def validate_template(request: Request, body: dict) -> dict:
    """校验单个模板是否安全、并回显其使用的变量（供配置页实时提示）。"""
    template = (body or {}).get("template", "")
    return get_container(request).author_branding_service.validate_single_template(
        template if isinstance(template, str) else ""
    )


@router.post("/preview")
async def preview_template(request: Request, body: dict) -> dict:
    """用示例上下文渲染模板；非法变量返回 valid=false 与错误，不返回占位符。"""
    payload = body or {}
    template = payload.get("template", "")
    return await get_container(request).author_branding_service.preview(
        template if isinstance(template, str) else "",
        article_title=str(payload.get("article_title") or "示例文章标题"),
        article_category=str(payload.get("article_category") or "技术"),
    )


@router.post("/apply")
async def apply_branding(request: Request, body: dict) -> dict:
    """按优先级解析配置并把开头/结尾/签名应用到正文（幂等，不写库）。"""
    payload: dict[str, Any] = body or {}
    container = get_container(request)
    return await container.author_branding_service.apply_to_article(
        str(payload.get("content") or ""),
        article_title=str(payload.get("article_title") or ""),
        article_category=str(payload.get("article_category") or ""),
        platform=(str(payload["platform"]) if payload.get("platform") else None),
        article_type=(str(payload["article_type"]) if payload.get("article_type") else None),
        article_id=(str(payload["article_id"]) if payload.get("article_id") else None),
        overrides=payload.get("overrides") if isinstance(payload.get("overrides"), dict) else None,
    )
