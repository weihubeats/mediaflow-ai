"""任务 API：列表/详情/日志/取消/重试。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.api.schemas import TaskItem, TaskLogItem, iso_z

router = APIRouter(prefix="/tasks", tags=["tasks"])


def task_to_item(task) -> TaskItem:  # noqa: ANN001
    return TaskItem(
        id=task.id,
        type=task.type,
        payload=task.payload or {},
        status=task.status,
        priority=task.priority,
        progress=task.progress,
        progress_message=task.progress_message,
        attempts=task.attempts,
        max_attempts=task.max_attempts,
        timeout_seconds=task.timeout_seconds,
        last_error=task.last_error,
        next_run_at=iso_z(task.next_run_at),
        started_at=iso_z(task.started_at),
        finished_at=iso_z(task.finished_at),
        result=task.result,
        created_at=iso_z(task.created_at),
        updated_at=iso_z(task.updated_at),
    )


@router.get("")
async def list_tasks(
    request: Request,
    status: str | None = Query(default=None),
    type: str | None = Query(default=None),  # noqa: A002
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    items, total = await container.task_service.list(status=status, type=type, limit=limit, offset=offset)
    return {
        "items": [task_to_item(t) for t in items],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{task_id}")
async def get_task(task_id: str, request: Request) -> TaskItem:
    container = get_container(request)
    return task_to_item(await container.task_service.get(task_id))


@router.get("/{task_id}/logs")
async def get_task_logs(
    task_id: str, request: Request, limit: int = Query(default=500, ge=1, le=2000)
) -> list[TaskLogItem]:
    container = get_container(request)
    logs = await container.task_service.get_logs(task_id, limit=limit)
    return [
        TaskLogItem(level=log.level, message=log.message, created_at=iso_z(log.created_at))
        for log in logs
    ]


@router.post("/{task_id}/cancel")
async def cancel_task(task_id: str, request: Request) -> TaskItem:
    container = get_container(request)
    return task_to_item(await container.task_service.cancel(task_id))


@router.post("/{task_id}/retry")
async def retry_task(task_id: str, request: Request) -> TaskItem:
    container = get_container(request)
    return task_to_item(await container.task_service.retry(task_id))
