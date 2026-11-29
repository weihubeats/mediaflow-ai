"""设置 API：读取（脱敏）与增量更新。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from mediaflow.api.deps import get_container
from mediaflow.core.errors import ValidationError

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("")
async def get_all_settings(request: Request) -> dict:
    """全部业务设置（密钥脱敏）。"""
    container = get_container(request)
    return await container.settings_service.all_masked()


@router.get("/{key}")
async def get_setting(key: str, request: Request) -> dict:
    container = get_container(request)
    value = await container.settings_service.get(key)
    return container.settings_service.mask(value, key)


@router.put("/{key}")
async def update_setting(key: str, body: dict, request: Request) -> dict:
    """增量更新（深合并）。api_key 传 null 表示清除，缺省保留。"""
    container = get_container(request)
    if not isinstance(body, dict):
        raise ValidationError("设置更新必须是对象")
    updated = await container.settings_service.update(key, body)
    return container.settings_service.mask(updated, key)
