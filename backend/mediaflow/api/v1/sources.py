"""来源采集 API（第七节）。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.api.v1.tasks import task_to_item
from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.services.source_service import parse_warnings

router = APIRouter(prefix="/sources", tags=["sources"])


def source_to_item(source) -> dict:  # noqa: ANN001
    return {
        "id": source.id,
        "url": source.url,
        "source_type": source.source_type,
        "target_kind": source.target_kind,
        "fetch_status": source.fetch_status,
        "title": source.title,
        "author": source.author,
        "description": source.description,
        "content": source.content,
        "markdown_content": source.markdown_content,
        "metadata": source.metadata_json or {},
        "error_message": source.error_message,
        "warnings": parse_warnings(source.warnings),
        "task_id": source.task_id,
        "has_analysis": source.analysis is not None,
        "created_at": source.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if source.created_at else None,
        "updated_at": source.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ") if source.updated_at else None,
        "fetched_at": source.fetched_at.strftime("%Y-%m-%dT%H:%M:%SZ") if source.fetched_at else None,
    }


def source_to_detail(source) -> dict:  # noqa: ANN001
    item = source_to_item(source)
    item["document"] = source.document
    return item


@router.post("/inspect")
async def inspect_source(request: Request, body: dict) -> dict:
    """轻探测：识别来源类型 + 目标信息（输入框即时反馈）。"""
    container = get_container(request)
    url = str((body or {}).get("url", ""))
    return await container.source_service.inspect(url)


@router.post("/fetch")
async def fetch_source(request: Request, body: dict) -> dict:
    """创建抓取任务；同 URL 已有成功记录时默认复用（force=True 强制重抓）。"""
    container = get_container(request)
    body = body or {}
    url = str(body.get("url", ""))
    force = bool(body.get("force", False))
    options = body.get("options") or {}
    result = await container.source_service.enqueue_fetch(url, force=force, options=options)
    return {
        "reused": result["reused"],
        "source": source_to_item(result["source"]),
        "task": task_to_item(await container.task_service.get(result["task_id"])) if result["task_id"] else None,
    }


@router.post("")
async def submit_manual(request: Request, body: dict) -> dict:
    """手动粘贴正文（任何来源的最终降级路径）。"""
    container = get_container(request)
    body = body or {}
    source = await container.source_service.submit_manual(
        url=body.get("url"),
        title=str(body.get("title") or ""),
        content=str(body.get("content") or ""),
    )
    return source_to_detail(source)


@router.get("")
async def list_sources(
    request: Request,
    status: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    items, total = await container.source_service.list(
        status=status, source_type=source_type, limit=limit, offset=offset
    )
    return {"items": [source_to_item(s) for s in items], "total": total, "limit": limit, "offset": offset}


@router.get("/{source_id}")
async def get_source(source_id: str, request: Request) -> dict:
    container = get_container(request)
    source = await container.source_service.get(source_id)
    detail = source_to_detail(source)
    if source.task_id:
        detail["task"] = task_to_item(await container.task_service.get(source.task_id))
    return detail


@router.post("/{source_id}/refetch")
async def refetch_source(source_id: str, request: Request) -> dict:
    """显式重新抓取（绕过去重复用）。"""
    container = get_container(request)
    result = await container.source_service.refetch(source_id)
    return {
        "source": source_to_item(result["source"]),
        "task": task_to_item(await container.task_service.get(result["task_id"])),
    }


@router.get("/{source_id}/analysis")
async def get_analysis(source_id: str, request: Request) -> dict:
    """RepositoryAnalysis 报告（仅 GitHub 仓库来源）。"""
    container = get_container(request)
    source = await container.source_service.get(source_id)
    if source.source_type != "github":
        raise ValidationError(f"仅 GitHub 来源有分析报告（当前 {source.source_type}）")
    if source.analysis is None:
        raise NotFoundError("该来源还没有分析报告")
    return source.analysis


@router.delete("/{source_id}")
async def delete_source(source_id: str, request: Request) -> dict:
    container = get_container(request)
    await container.source_service.delete(source_id)
    return {"deleted": source_id}
