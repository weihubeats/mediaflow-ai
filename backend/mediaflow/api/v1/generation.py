"""生成中心 API：创作任务创建/查询/取消/重试/重新生产与阶段目录。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.core.errors import ValidationError
from mediaflow.generation.creation import CreationTemplateService
from mediaflow.generation.experiments import (
    ExperimentService,
    experiment_variable_catalog,
)
from mediaflow.generation.service import GenerationService
from mediaflow.generation.titles import title_catalog

router = APIRouter(prefix="/generation", tags=["generation"])


def _service(request: Request) -> GenerationService:
    return get_container(request).generation_service


def _templates(request: Request) -> CreationTemplateService:
    return CreationTemplateService(get_container(request).session_factory)


def _experiments(request: Request) -> ExperimentService:
    container = get_container(request)
    service = getattr(container, "experiment_service", None)
    if service is not None:
        return service
    if container.generation_service is None:
        raise ValidationError("生成服务尚未初始化")
    return ExperimentService(
        container.session_factory,
        container.generation_service,
        settings_service=container.settings_service,
        prompt_store=getattr(container, "prompt_store", None),
    )


@router.get("/stages")
async def stage_catalog() -> dict:
    """15 阶段目录（key/label/reads/writes/output_schema）与文章类型目录。"""
    return GenerationService.catalog()


@router.get("/templates")
@router.get("/creation-templates")
async def list_creation_templates(request: Request) -> dict:
    return await _templates(request).list_templates()


@router.post("/templates")
@router.post("/creation-templates")
async def save_creation_template(request: Request, body: dict) -> dict:
    payload = body if isinstance(body, dict) else {}
    template = await _templates(request).save_template(payload)
    return {**template, "template": template}


@router.get("/templates/{template_id}")
@router.get("/creation-templates/{template_id}")
async def get_creation_template(template_id: str, request: Request) -> dict:
    template = await _templates(request).get_template(template_id)
    return {**template, "template": template}


@router.put("/templates/{template_id}")
@router.put("/creation-templates/{template_id}")
async def update_creation_template(
    template_id: str, request: Request, body: dict | None = None
) -> dict:
    payload = dict(body or {})
    payload.setdefault("id", template_id)
    template = await _templates(request).save_template(payload)
    return {**template, "template": template}


@router.delete("/templates/{template_id}")
@router.delete("/creation-templates/{template_id}")
async def delete_creation_template(template_id: str, request: Request) -> dict:
    return await _templates(request).delete_template(template_id)


@router.post("/jobs")
async def create_job(request: Request, body: dict) -> dict:
    payload = body if isinstance(body, dict) else {}
    return await _service(request).create_job(payload)


@router.get("/jobs")
async def list_jobs(
    request: Request,
    status: str | None = Query(default=None),
    article_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return await _service(request).list_jobs(
        status=status, article_id=article_id, limit=limit, offset=offset
    )


@router.get("/jobs/compare")
async def compare_jobs_alias(
    request: Request,
    left_id: str | None = Query(default=None),
    right_id: str | None = Query(default=None),
    left: str | None = Query(default=None),
    right: str | None = Query(default=None),
) -> dict:
    left_key = str(left_id or left or "").strip()
    right_key = str(right_id or right or "").strip()
    if not left_key or not right_key:
        raise ValidationError("必须提供 left_id/right_id 或 left/right")
    if left_key == right_key:
        raise ValidationError("对比的两个 Run 不能相同")
    return await _service(request).compare_jobs(left_key, right_key)


@router.get("/titles/meta")
async def title_meta() -> dict:
    return title_catalog()


@router.get("/jobs/{job_id}/titles")
async def get_job_titles(job_id: str, request: Request) -> dict:
    job = await _service(request).get_job(job_id)
    return {
        "job_id": job_id,
        "title_set": job.get("title_set"),
        "title_plan_set": job.get("title_plan_set"),
    }


@router.post("/jobs/{job_id}/titles/regenerate")
async def regenerate_job_titles(
    job_id: str, request: Request, body: dict | None = None
) -> dict:
    return await _service(request).regenerate_job_titles(job_id, body or {})


@router.post("/jobs/{job_id}/titles/select")
@router.post("/jobs/{job_id}/titles/select-title")
async def select_job_title(
    job_id: str, request: Request, body: dict | None = None
) -> dict:
    return await _service(request).select_job_title(job_id, body or {})


@router.get("/jobs/{job_id}/trace")
async def get_job_trace(job_id: str, request: Request) -> dict:
    return await _service(request).get_trace(job_id)


@router.get("/jobs/{job_id}/evidence-trace")
async def get_job_evidence_trace(job_id: str, request: Request) -> dict:
    return await _service(request).get_evidence_trace(job_id)


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request) -> dict:
    return await _service(request).get_job(job_id)


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request) -> dict:
    job = await _service(request).cancel_job(job_id)
    return {"job": job}


@router.post("/jobs/{job_id}/retry")
async def retry_job(job_id: str, request: Request, body: dict | None = None) -> dict:
    body = body or {}
    from_stage = body.get("from_stage")
    if from_stage is not None and not str(from_stage).strip():
        from_stage = None
    if from_stage is not None and not isinstance(from_stage, str):
        raise ValidationError("from_stage 必须是字符串")
    return await _service(request).retry_job(job_id, from_stage=from_stage)


@router.post("/jobs/{job_id}/stages/{stage_key}/retry")
async def retry_stage(job_id: str, stage_key: str, request: Request) -> dict:
    """阶段级重试：从指定阶段继续执行，已成功阶段不会重复调用模型。"""
    return await _service(request).retry_stage(job_id, stage_key)


@router.post("/jobs/{job_id}/regenerate/preview")
@router.post("/jobs/{job_id}/regenerate/preflight")
async def preview_regenerate_job(
    job_id: str, request: Request, body: dict | None = None
) -> dict:
    return await _service(request).preview_regeneration(job_id, body or {})


@router.post("/jobs/{job_id}/regenerate")
async def regenerate_job(job_id: str, request: Request, body: dict | None = None) -> dict:
    return await _service(request).regenerate_job(job_id, body or {})


@router.get("/compare")
async def compare_jobs(
    request: Request,
    left_id: str | None = Query(default=None),
    right_id: str | None = Query(default=None),
    left: str | None = Query(default=None),
    right: str | None = Query(default=None),
) -> dict:
    left_key = str(left_id or left or "").strip()
    right_key = str(right_id or right or "").strip()
    if not left_key or not right_key:
        raise ValidationError("必须提供 left_id/right_id 或 left/right")
    if left_key == right_key:
        raise ValidationError("对比的两个 Run 不能相同")
    return await _service(request).compare_jobs(left_key, right_key)


@router.get("/experiments/meta")
async def experiment_meta() -> dict:
    return {
        "variables": experiment_variable_catalog(),
        "fixed_fields": [
            "source",
            "model",
            "model_parameters",
            "article_type",
            "platform",
            "author_profile",
        ],
    }


@router.post("/experiments")
async def create_experiment(request: Request, body: dict) -> dict:
    return await _experiments(request).create_experiment(body if isinstance(body, dict) else {})


@router.get("/experiments")
async def list_experiments(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    return await _experiments(request).list_experiments(limit=limit, offset=offset)


@router.get("/experiments/{experiment_id}")
async def get_experiment(experiment_id: str, request: Request) -> dict:
    return await _experiments(request).get_experiment(experiment_id)


@router.post("/experiments/{experiment_id}/cancel")
async def cancel_experiment(experiment_id: str, request: Request) -> dict:
    return await _experiments(request).cancel_experiment(experiment_id)
