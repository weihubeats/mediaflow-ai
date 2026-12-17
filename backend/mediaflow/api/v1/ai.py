"""AI API：发起生成任务 / Provider 目录 / 连通性测试。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from mediaflow.ai.factory import provider_registry_info
from mediaflow.api.deps import get_container
from mediaflow.api.schemas import AIGenerateRequest, AIParagraphRequest, TaskItem
from mediaflow.api.v1.tasks import task_to_item
from mediaflow.services.ai_service import AI_MODES, PARAGRAPH_ACTIONS

router = APIRouter(prefix="/ai", tags=["ai"])


@router.post("/generate")
async def generate(body: AIGenerateRequest, request: Request) -> TaskItem:
    """创建 AI 生成任务；用 GET /tasks/{id} 轮询进度。"""
    container = get_container(request)
    task = await container.ai_service.enqueue_generation(
        body.article_id,
        instruction=body.instruction,
        mode=body.mode,
        timeout_seconds=body.timeout_seconds,
    )
    return task_to_item(task)


@router.post("/paragraph")
async def assist_paragraph(body: AIParagraphRequest, request: Request) -> dict:
    """段落级 AI 辅助（润色/去 AI 味/扩写/精简/改写/技术解释/补充案例/调整语气）。"""
    container = get_container(request)
    return await container.ai_service.assist_paragraph(
        selection=body.selection,
        action=body.action,
        article_id=body.article_id,
        source_id=body.source_id,
        context_before=body.context_before,
        context_after=body.context_after,
        tone=body.tone,
        instruction=body.instruction,
    )


@router.get("/providers")
async def providers() -> dict:
    """可用 Provider 目录与生成模式。"""
    return {
        "providers": provider_registry_info(),
        "modes": list(AI_MODES),
        "paragraph_actions": [
            {"key": k, "label": v} for k, v in PARAGRAPH_ACTIONS.items()
        ],
    }


@router.post("/models")
async def list_models(request: Request, config: dict | None = None) -> dict:
    """从 Provider 接口拉取可用模型列表（body 可传设置页临时配置）。"""
    container = get_container(request)
    return await container.ai_service.list_models(config)


@router.post("/test")
async def test_provider(request: Request, config: dict | None = None) -> dict:
    """连通性测试：body 可传临时配置（设置页“测试”按钮），否则用当前设置。"""
    container = get_container(request)
    return await container.ai_service.test_provider(config)
