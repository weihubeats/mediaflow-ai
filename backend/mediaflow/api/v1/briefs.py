"""指令直达出稿 API：粘贴一段指令即可得到文章、标题组与可复制微信 HTML。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from mediaflow.api.deps import get_container
from mediaflow.briefs.parser import parse_brief
from mediaflow.briefs.service import BriefService
from mediaflow.core.errors import ValidationError

router = APIRouter(prefix="/briefs", tags=["briefs"])


def _service(request: Request) -> BriefService:
    container = get_container(request)
    return BriefService(container.session_factory, container.task_service)


@router.post("/parse")
async def parse_instruction(body: dict) -> dict:
    raw = str((body or {}).get("raw_instruction") or "")
    if not raw.strip():
        raise ValidationError("请粘贴指令或素材内容")
    return parse_brief(raw).model_dump(mode="json")


@router.post("")
async def create_brief(request: Request, body: dict) -> dict:
    payload = body if isinstance(body, dict) else {}
    raw = str(payload.get("raw_instruction") or "")
    auto_start = payload.get("auto_start", True)
    if not isinstance(auto_start, bool):
        raise ValidationError("auto_start 必须是布尔值")
    return await _service(request).create(raw, auto_start=auto_start)


@router.get("/defaults")
async def get_brief_defaults(request: Request) -> dict:
    """读取默认风格锚与出稿偏好。"""
    return await _service(request).get_defaults()


@router.put("/defaults")
async def update_brief_defaults(request: Request, body: dict) -> dict:
    """保存默认风格锚（通过范文 ID 或 URL）与标题数量等偏好。"""
    payload = body if isinstance(body, dict) else {}
    return await _service(request).save_defaults(payload)


@router.get("/{brief_id}")
async def get_brief(brief_id: str, request: Request) -> dict:
    return await _service(request).get(brief_id)


@router.post("/{brief_id}/start")
async def start_brief(brief_id: str, request: Request, body: dict | None = None) -> dict:
    payload = body if isinstance(body, dict) else {}
    override = payload.get("parsed")
    if override is not None and not isinstance(override, dict):
        raise ValidationError("parsed 必须是对象")
    return await _service(request).start(brief_id, parsed_override=override)
