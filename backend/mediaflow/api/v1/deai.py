"""去 AI 味 API（第七节交互 + 第二节规则配置）。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.deai.rules import DEFAULT_CATALOG

router = APIRouter(prefix="/deai", tags=["deai"])


@router.get("/rules")
async def list_rules(request: Request) -> dict:
    """规则目录（含默认启停状态与用户配置合并结果）。"""
    container = get_container(request)
    config = await container.deai_rules_service.get_config()
    disabled = set(config.get("disabled_keys", []))
    rules = []
    for rule in DEFAULT_CATALOG.rules:
        rules.append({
            **rule.to_dict(),
            "enabled": rule.key not in disabled,
        })
    return {
        "categories": ["WORDING", "SENTENCE", "STRUCTURE", "TONE", "CONTENT", "FORMATTING", "CLOSING"],
        "rules": rules,
        "custom_rules": config.get("custom_rules", []),
    }


@router.put("/rules")
async def update_rules(request: Request, body: dict) -> dict:
    """在线配置审查规则：disabled_keys（启停）+ custom_rules（自定义）。"""
    container = get_container(request)
    return await container.deai_rules_service.save_config(body or {})


@router.post("/articles/{article_id}/analyze")
async def analyze(article_id: str, request: Request, body: dict | None = None) -> dict:
    """仅检测不修改（第七节）。"""
    container = get_container(request)
    intensity = str((body or {}).get("intensity") or "standard")
    return await container.deai_service.analyze(article_id, intensity=intensity)


@router.post("/passes/{pass_id}/rewrite")
async def rewrite(pass_id: str, request: Request, body: dict | None = None) -> dict:
    """按已检测问题执行修订（同步返回；事实保护失败时 status=FAILED）。"""
    container = get_container(request)
    return await container.deai_service.rewrite(pass_id)


@router.get("/articles/{article_id}/passes")
async def list_passes(
    article_id: str,
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
) -> list[dict]:
    container = get_container(request)
    passes = await container.deai_service.list_passes(article_id)
    return passes[:limit]


@router.get("/passes/{pass_id}")
async def get_pass(pass_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.deai_service.get_pass(pass_id)


@router.post("/passes/{pass_id}/apply")
async def apply(pass_id: str, request: Request, body: dict | None = None) -> dict:
    """接受修改：body.accepted_indexes 为空/缺省 = 接受全部；传索引 = 接受单段。"""
    container = get_container(request)
    accepted = (body or {}).get("accepted_indexes")
    if accepted is not None and not isinstance(accepted, list):
        from mediaflow.core.errors import ValidationError

        raise ValidationError("accepted_indexes 必须是分段索引数组")
    return await container.deai_service.apply(pass_id, accepted_indexes=accepted)


@router.post("/passes/{pass_id}/reject")
async def reject(pass_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.deai_service.reject(pass_id)


@router.post("/passes/{pass_id}/undo")
async def undo(pass_id: str, request: Request) -> dict:
    """撤销：文章回到处理前版本（历史可追溯）。"""
    container = get_container(request)
    return await container.deai_service.undo(pass_id)
