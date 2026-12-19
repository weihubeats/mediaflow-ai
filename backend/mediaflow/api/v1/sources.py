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
    metadata = source.metadata_json or {}
    # 章节语义标注与过滤偏好随素材详情返回；原始 document/content 始终完整保留
    item["markdown_sections"] = metadata.get("markdown_sections") or []
    item["material_filter"] = metadata.get("material_filter") or {}
    return item


def _sections_payload(source, preferences: dict | None = None) -> dict:  # noqa: ANN001
    """按当前偏好实时计算章节分类视图与图片元数据（不改动 SourceDocument）。"""
    from mediaflow.pipeline.image_semantics import build_image_metadata
    from mediaflow.sources.material_view import build_material_view

    metadata = source.metadata_json or {}
    sections = list(metadata.get("markdown_sections") or [])
    filter_prefs = preferences if preferences is not None else (metadata.get("material_filter") or {})
    document = source.document if isinstance(source.document, dict) else {}
    images = [
        {
            "url": str(img.get("url") or ""),
            "source_url": str(img.get("url") or ""),
            "alt": str(img.get("alt") or ""),
            "source_path": str(img.get("source_path") or ""),
        }
        for img in (document.get("images") or [])
        if isinstance(img, dict) and img.get("url")
    ]
    view = build_material_view(
        sections,
        images,
        source.analysis,
        strategy=str(filter_prefs.get("strategy") or "auto"),
        overrides=filter_prefs.get("overrides") or [],
    )
    image_meta = build_image_metadata(
        images,
        sections,
        source_id=source.id,
        source_title=str(source.title or ""),
        strategy=str(filter_prefs.get("strategy") or "auto"),
        preferences=filter_prefs.get("image_preferences") or {},
    )
    # 素材视图阶段还没有文章大纲：按角色推荐来源章节标题，供前端展示
    role_to_section = {
        "ARCHITECTURE": ("ARCHITECTURE", "DIAGRAM"),
        "DIAGRAM": ("ARCHITECTURE", "DIAGRAM"),
        "PERFORMANCE": ("PERFORMANCE",),
        "SCREENSHOT": ("FEATURE", "SCREENSHOT", "DEMO"),
        "DEMO": ("DEMO", "SCREENSHOT"),
        "HERO": ("PROJECT_OVERVIEW",),
    }
    recommended: dict[str, dict] = {}
    for section in sections:
        key = str(section.get("key") or "")
        role = str(section.get("content_role") or "")
        if key and role:
            recommended.setdefault(role, {"key": key, "heading": str(section.get("heading") or "")})
    image_metadata = []
    for item in image_meta:
        data = item.to_dict()
        if not data.get("suggested_section_id"):
            for role in role_to_section.get(data["image_role"], ()):
                hit = recommended.get(role)
                if hit:
                    data["suggested_section_id"] = hit["key"]
                    data["suggested_section_title"] = hit["heading"]
                    break
        image_metadata.append(data)
    return {
        "source_id": source.id,
        "markdown_sections": sections,
        "material_filter": filter_prefs,
        "material_view": view.to_dict(),
        "image_metadata": image_metadata,
    }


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


@router.get("/{source_id}/sections")
async def get_source_sections(source_id: str, request: Request) -> dict:
    """素材内容分类视图：原始章节标注 + 当前过滤结果与原因。"""
    container = get_container(request)
    source = await container.source_service.get(source_id)
    return _sections_payload(source)


@router.put("/{source_id}/sections/preferences")
async def update_source_sections(source_id: str, request: Request, body: dict) -> dict:
    """调整过滤策略 / 手动改分类 / 恢复被排除章节（不删改原始 README）。"""
    container = get_container(request)
    preferences = await container.source_service.update_material_filter(source_id, body or {})
    source = await container.source_service.get(source_id)
    return _sections_payload(source, preferences)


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
