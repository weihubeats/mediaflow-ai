"""Style Engine API：范文管理、结构化风格特征/规则提案、人工审批与文章对比。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.core.errors import ValidationError
from mediaflow.generation.profiles import (
    DEFAULT_AUTHOR_PROFILE,
    DEFAULT_PLATFORM_PROFILES,
    STYLE_PRIORITY,
    STYLE_PRIORITY_LABELS,
    platform_profile_for,
    profile_from_settings,
)
from mediaflow.generation.schemas import TaskConfig
from mediaflow.generation.style_resolver import resolve_style
from mediaflow.services.settings_service import SETTING_AUTHOR_PROFILE, SETTING_PLATFORM_PROFILES
from mediaflow.services.style_learning_service import StyleLearningService

router = APIRouter(prefix="/style", tags=["style"])


def _service(request: Request) -> StyleLearningService:
    return StyleLearningService(get_container(request).session_factory)


@router.get("/references")
async def list_references(request: Request, include_disabled: bool = Query(default=True)) -> dict:
    return await _service(request).list_references(include_disabled=include_disabled)


@router.post("/references")
async def create_reference(request: Request, body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValidationError("请求体必须是对象")
    return await _service(request).create_reference(body)


@router.get("/references/{reference_id}")
async def get_reference(reference_id: str, request: Request) -> dict:
    return await _service(request).get_reference(reference_id)


@router.patch("/references/{reference_id}")
async def update_reference(reference_id: str, request: Request, body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValidationError("请求体必须是对象")
    return await _service(request).update_reference(reference_id, body)


@router.delete("/references/{reference_id}")
async def delete_reference(reference_id: str, request: Request) -> dict:
    return await _service(request).delete_reference(reference_id)


@router.post("/references/{reference_id}/analyze")
async def analyze_reference(reference_id: str, request: Request) -> dict:
    return await _service(request).analyze_reference(reference_id)


@router.post("/references/{reference_id}/compare")
async def compare_reference(reference_id: str, request: Request, body: dict | None = None) -> dict:
    payload = body if isinstance(body, dict) else {}
    article_id = str(payload.get("article_id") or "").strip() or None
    content = payload.get("content")
    title = str(payload.get("title") or "")
    return await _service(request).compare_reference(
        reference_id,
        article_id=article_id,
        content=str(content) if content is not None else None,
        title=title,
    )


@router.get("/rules")
async def list_rules(
    request: Request,
    status: str | None = Query(default=None),
    reference_id: str | None = Query(default=None),
    field: str | None = Query(default=None),
) -> dict:
    return await _service(request).list_rules(status=status, reference_id=reference_id, field=field)


@router.patch("/rules/{rule_id}")
async def update_rule(rule_id: str, request: Request, body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValidationError("请求体必须是对象")
    return await _service(request).update_rule(rule_id, body)


@router.post("/rules/{rule_id}/approve")
async def approve_rule(rule_id: str, request: Request) -> dict:
    return await _service(request).approve_rule(rule_id)


@router.post("/rules/{rule_id}/disable")
async def disable_rule(rule_id: str, request: Request) -> dict:
    return await _service(request).disable_rule(rule_id)


@router.delete("/rules/{rule_id}")
async def delete_rule(rule_id: str, request: Request) -> dict:
    return await _service(request).delete_rule(rule_id)


@router.get("/profiles")
async def style_profiles(request: Request) -> dict:
    """风格配置目录与当前生效风格预览（不含密钥）。"""
    container = get_container(request)
    raw_author = await container.settings_service.get(SETTING_AUTHOR_PROFILE)
    raw_platforms = await container.settings_service.get(SETTING_PLATFORM_PROFILES)
    author = profile_from_settings(raw_author if isinstance(raw_author, dict) else None)
    platform = platform_profile_for("wechat", raw_platforms if isinstance(raw_platforms, dict) else None)
    service = _service(request)
    learned: list[object] = list(await service.approved_rule_texts())
    learned.extend(await service.learned_rule_context(platform="wechat"))
    resolution = resolve_style(
        TaskConfig(manual_text="预览"),
        author,
        platform,
        learned_rules=learned,
    )
    return {
        "priority": list(STYLE_PRIORITY),
        "priority_labels": STYLE_PRIORITY_LABELS,
        "author_profile_schema": DEFAULT_AUTHOR_PROFILE,
        "platform_profiles": DEFAULT_PLATFORM_PROFILES,
        "effective_preview": resolution.model_dump(mode="json"),
    }


# ---- 作者风格学习：人工终稿样本与学习规则 ----


@router.get("/learning/samples")
async def list_learning_samples(
    request: Request,
    confirmed: bool | None = Query(default=None),
    article_id: str | None = Query(default=None),
    article_type: str | None = Query(default=None),
    platform: str | None = Query(default=None),
) -> dict:
    return await _service(request).list_learning_samples(
        confirmed=confirmed,
        article_id=article_id,
        article_type=article_type,
        platform=platform,
    )


@router.post("/learning/samples")
async def create_learning_sample(request: Request, body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValidationError("请求体必须是对象")
    return await _service(request).create_learning_sample(body)


@router.get("/learning/samples/{sample_id}")
async def get_learning_sample(sample_id: str, request: Request) -> dict:
    return await _service(request).get_learning_sample(sample_id)


@router.post("/learning/samples/{sample_id}/confirm")
async def confirm_learning_sample(sample_id: str, request: Request) -> dict:
    return await _service(request).confirm_learning_sample(sample_id)


@router.delete("/learning/samples/{sample_id}")
async def delete_learning_sample(sample_id: str, request: Request) -> dict:
    return await _service(request).delete_learning_sample(sample_id)


@router.post("/learning/analyze")
async def analyze_learning_samples(request: Request) -> dict:
    return await _service(request).analyze_confirmed_samples()


@router.get("/learning/rules")
async def list_learned_rules(
    request: Request,
    status: str | None = Query(default=None),
    category: str | None = Query(default=None),
    article_type: str | None = Query(default=None),
    platform: str | None = Query(default=None),
    min_confidence: float | None = Query(default=None),
) -> dict:
    return await _service(request).list_learned_rules(
        status=status,
        category=category,
        article_type=article_type,
        platform=platform,
        min_confidence=min_confidence,
    )


@router.get("/learning/rules/{rule_id}")
async def get_learned_rule(rule_id: str, request: Request) -> dict:
    return await _service(request).get_learned_rule(rule_id)


@router.patch("/learning/rules/{rule_id}")
async def update_learned_rule(rule_id: str, request: Request, body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValidationError("请求体必须是对象")
    return await _service(request).update_learned_rule(rule_id, body)


@router.post("/learning/rules/{rule_id}/approve")
async def approve_learned_rule(rule_id: str, request: Request, body: dict | None = None) -> dict:
    return await _service(request).approve_learned_rule(
        rule_id, body if isinstance(body, dict) else None
    )


@router.post("/learning/rules/{rule_id}/disable")
async def disable_learned_rule(rule_id: str, request: Request, body: dict | None = None) -> dict:
    return await _service(request).disable_learned_rule(
        rule_id, body if isinstance(body, dict) else None
    )


@router.delete("/learning/rules/{rule_id}")
async def delete_learned_rule(rule_id: str, request: Request) -> dict:
    return await _service(request).delete_learned_rule(rule_id)


@router.get("/learning/rules/{rule_id}/versions")
async def list_learned_rule_versions(rule_id: str, request: Request) -> dict:
    return await _service(request).list_learned_rule_versions(rule_id)


@router.get("/learning/rules/{rule_id}/samples")
async def list_learned_rule_samples(rule_id: str, request: Request) -> dict:
    return await _service(request).list_learned_rule_samples(rule_id)
