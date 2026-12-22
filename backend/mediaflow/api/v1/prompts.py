"""Prompt Studio API：模板目录、编辑、变量渲染、版本/发布/回滚、Diff、测试与 Run 回放。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.core.errors import NotFoundError, ValidationError

router = APIRouter(prefix="/prompts", tags=["prompts"])


def _store(request: Request):  # noqa: ANN202
    return get_container(request).prompt_store


def _studio(request: Request):  # noqa: ANN202
    container = get_container(request)
    service = getattr(container, "prompt_studio_service", None)
    if service is None:
        from mediaflow.services.prompt_studio_service import PromptStudioService

        service = PromptStudioService(container.session_factory, container.settings_service)
    return service


@router.get("")
async def list_prompts(
    request: Request, stage: str | None = Query(default=None, description="按 Pipeline 阶段筛选")
) -> dict:
    store = _store(request)
    all_items = await store.catalog()
    items = [item for item in all_items if not stage or item["stage_key"] == stage]
    stages: dict[str, dict] = {}
    for item in all_items:
        stages.setdefault(
            item["stage_key"],
            {
                "key": item["stage_key"],
                "label": item["stage_label"],
                "order": item["stage_order"],
                "count": 0,
            },
        )
        stages[item["stage_key"]]["count"] += 1
    return {
        "items": items,
        "total": len(items),
        "template_count": len(all_items),
        "stages": sorted(stages.values(), key=lambda item: (item["order"], item["key"])),
    }


@router.get("/test-runs")
async def list_prompt_test_runs(
    request: Request,
    key: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
) -> dict:
    return await _studio(request).list_test_runs(key=key, limit=limit)


@router.get("/runs/{job_id}")
async def get_prompt_run(request: Request, job_id: str) -> dict:
    """查看某个生成 Run 的实际 Prompt、变量、模型参数与原始输出。"""
    return await _studio(request).run_calls(job_id)


@router.get("/{key}")
async def get_prompt(key: str, request: Request) -> dict:
    if not key.startswith("gen_"):
        raise NotFoundError(f"Prompt 模板不存在: {key}")
    return await _store(request).get(key)


@router.put("/{key}")
async def save_prompt(key: str, request: Request, body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValidationError("请求体必须是对象")
    content = str(body.get("content") or "")
    try:
        return await _store(request).save(key, content, note=str(body.get("note") or ""))
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


@router.get("/{key}/versions")
async def list_prompt_versions(key: str, request: Request) -> dict:
    if not key.startswith("gen_"):
        raise NotFoundError(f"Prompt 模板不存在: {key}")
    return await _store(request).versions(key)


@router.get("/{key}/diff")
async def diff_prompt(
    key: str,
    request: Request,
    from_version: str | None = Query(default=None),
    to_version: str | None = Query(default=None),
) -> dict:
    if not key.startswith("gen_"):
        raise NotFoundError(f"Prompt 模板不存在: {key}")
    try:
        return await _store(request).diff(key, from_version=from_version, to_version=to_version)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


@router.post("/{key}/render")
async def render_prompt(key: str, request: Request, body: dict | None = None) -> dict:
    """只渲染、不调用模型；返回缺失变量/最终渲染 Prompt。"""
    if not key.startswith("gen_"):
        raise NotFoundError(f"Prompt 模板不存在: {key}")
    payload = body if isinstance(body, dict) else {}
    variables = payload.get("variables") if isinstance(payload.get("variables"), dict) else {}
    content = payload.get("content") if isinstance(payload.get("content"), str) else None
    try:
        return await _store(request).render_preview(key, variables, content=content)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


@router.post("/{key}/test")
async def test_prompt(key: str, request: Request, body: dict | None = None) -> dict:
    """独立调用模型测试模板；返回模型、参数、tokens、延迟与原始输出。"""
    if not key.startswith("gen_"):
        raise NotFoundError(f"Prompt 模板不存在: {key}")
    payload = body if isinstance(body, dict) else {}
    return await _studio(request).test_prompt(key, payload)


@router.post("/{key}/publish")
async def publish_prompt(key: str, request: Request, body: dict | None = None) -> dict:
    payload = body if isinstance(body, dict) else {}
    version = payload.get("version")
    if version in (None, ""):
        raise ValidationError("必须指定要发布的版本")
    if not key.startswith("gen_"):
        raise NotFoundError(f"Prompt 模板不存在: {key}")
    try:
        return await _store(request).publish(key, version)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


@router.post("/{key}/rollback")
async def rollback_prompt(key: str, request: Request, body: dict | None = None) -> dict:
    payload = body if isinstance(body, dict) else {}
    version = payload.get("version")
    if version in (None, ""):
        raise ValidationError("必须指定要回滚的版本")
    if not key.startswith("gen_"):
        raise NotFoundError(f"Prompt 模板不存在: {key}")
    try:
        return await _store(request).rollback(key, version)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
