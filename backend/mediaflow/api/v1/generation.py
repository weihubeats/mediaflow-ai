"""生成中心 API：创作任务创建/查询/取消/重试/重新生产与阶段目录。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.core.errors import ValidationError
from mediaflow.generation.experiments import (
    ExperimentService,
    experiment_variable_catalog,
)
from mediaflow.generation.service import GenerationService

router = APIRouter(prefix="/generation", tags=["generation"])


def _service(request: Request) -> GenerationService:
    return get_container(request).generation_service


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
    """13 阶段目录（key/label/reads/writes/output_schema）与文章类型目录。"""
    return GenerationService.catalog()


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
