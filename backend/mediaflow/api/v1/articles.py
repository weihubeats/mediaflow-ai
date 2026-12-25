"""文章、版本与内容链路 API（Prompt 06 扩展）。"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.api.schemas import (
    ArticleCreate,
    ArticleDetail,
    ArticleListItem,
    ArticleUpdate,
    BatchDeleteRequest,
    BatchExportRequest,
    BatchIdsRequest,
    LinkRepoRequest,
    LinkSourceRequest,
    LinkTopicRequest,
    PublicationUpdateRequest,
    VersionDetail,
    VersionItem,
    iso_z,
)
from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.generation.profiles import normalize_article_type_label as normalize_article_type
from mediaflow.models.article import ARTICLE_STATUS_LABELS, ARTICLE_STATUSES
from mediaflow.services.article_service import load_tags

router = APIRouter(prefix="/articles", tags=["articles"])


def _tags(raw: str | None) -> list[str]:
    return load_tags(raw)


def _parse_dt(value: str | None, *, end_of_day: bool = False) -> datetime | None:
    """解析时间范围参数：支持 YYYY-MM-DD、ISO8601（带 Z/时区自动转 UTC naive）。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    date_only = len(text) == 10 and text[4] == "-" and text[7] == "-"
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValidationError(f"非法时间格式: {value}（需 ISO8601 或 YYYY-MM-DD）") from exc
    if date_only:
        if end_of_day:
            dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        else:
            dt = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def _split_tag_ids(raw: list[str]) -> list[str]:
    result: list[str] = []
    for value in raw or []:
        for part in str(value).split(","):
            item = part.strip()
            if item and item not in result:
                result.append(item)
    return result


def article_to_item(article, meta: dict | None = None) -> ArticleListItem:  # noqa: ANN001
    tags = _tags(article.tags)
    tag_ids: list[str] = []
    category_name: str | None = None
    if meta:
        tags = meta.get("tags", {}).get(article.id, tags)
        tag_ids = meta.get("tag_ids", {}).get(article.id, [])
        if article.category_id:
            category_name = (meta.get("categories", {}).get(article.category_id) or {}).get("name")
    return ArticleListItem(
        id=article.id,
        title=article.title,
        status=article.status,
        status_label=ARTICLE_STATUS_LABELS.get(article.status, article.status),
        tags=tags,
        tag_ids=tag_ids,
        current_version_no=article.current_version_no,
        created_at=iso_z(article.created_at),
        updated_at=iso_z(article.updated_at),
        last_version_at=iso_z(article.last_version_at),
        category_id=article.category_id,
        category_name=category_name,
        article_type=normalize_article_type(article.article_type),
        publish_platform=article.publish_platform or "",
        creation_source=article.creation_source or "manual",
        last_published_at=iso_z(article.last_published_at),
    )


def article_to_detail(
    article, meta: dict | None = None, lineage: dict | None = None  # noqa: ANN001
) -> ArticleDetail:
    item = article_to_item(article, meta)
    return ArticleDetail(
        **item.model_dump(),
        content=article.content,
        lineage=lineage or {},
    )


@router.post("")
async def create_article(body: ArticleCreate, request: Request) -> ArticleDetail:
    container = get_container(request)
    article = await container.article_service.create(
        title=body.title,
        content=body.content,
        tags=body.tags,
        tag_ids=body.tag_ids or None,
        status=body.status,
        category_id=body.category_id,
        article_type=body.article_type,
        publish_platform=body.publish_platform,
        creation_source=body.creation_source,
    )
    meta = await container.article_service.fetch_meta([article.id])
    lineage = await container.article_service.get_associations(article.id)
    return article_to_detail(article, meta, lineage)


@router.get("")
async def list_articles(
    request: Request,
    q: str | None = Query(default=None, description="FTS5 全文检索关键词"),
    status: str | None = Query(default=None),
    category_id: str | None = Query(default=None),
    tag_ids: list[str] = Query(default=[], description="标签 ID，可重复或逗号分隔"),
    tag_match: str = Query(default="any", description="多标签匹配：any 任意 / all 全部"),
    created_from: str | None = Query(default=None),
    created_to: str | None = Query(default=None),
    updated_from: str | None = Query(default=None),
    updated_to: str | None = Query(default=None),
    sort: str | None = Query(default=None, description="updated_at/created_at/title/status/last_published_at/relevance"),
    order: str = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    if status is not None and status not in ARTICLE_STATUSES:
        raise ValidationError(f"未知文章状态: {status}")
    items, total = await container.article_service.list(
        status=status,
        q=q,
        category_id=category_id,
        tag_ids=_split_tag_ids(tag_ids),
        tag_match=tag_match,
        created_from=_parse_dt(created_from),
        created_to=_parse_dt(created_to, end_of_day=True),
        updated_from=_parse_dt(updated_from),
        updated_to=_parse_dt(updated_to, end_of_day=True),
        sort=sort,
        order=order,
        limit=limit,
        offset=offset,
    )
    meta = await container.article_service.fetch_meta([a.id for a in items])
    return {
        "items": [article_to_item(a, meta) for a in items],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# ---- 批量操作（必须定义在动态 /{article_id} 之前） ----


@router.post("/batch/archive")
async def batch_archive(body: BatchIdsRequest, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.archive_many(body.ids)


@router.post("/batch/delete")
async def batch_delete(body: BatchDeleteRequest, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.delete_many(body.ids, confirm=body.confirm)


@router.post("/batch/export")
async def batch_export(body: BatchExportRequest, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.export_many(body.ids, fmt=body.format)


@router.get("/{article_id}")
async def get_article(article_id: str, request: Request) -> ArticleDetail:
    container = get_container(request)
    article = await container.article_service.get(article_id)
    meta = await container.article_service.fetch_meta([article.id])
    lineage = await container.article_service.get_associations(article.id)
    return article_to_detail(article, meta, lineage)


@router.patch("/{article_id}")
async def update_article(article_id: str, body: ArticleUpdate, request: Request) -> ArticleDetail:
    container = get_container(request)
    tags_arg = body.tags
    tag_ids_arg = body.tag_ids
    article = await container.article_service.update(
        article_id,
        title=body.title,
        content=body.content,
        tags=tags_arg,
        tag_ids=tag_ids_arg,
        status=body.status,
        category_id=body.category_id,
        article_type=body.article_type,
        publish_platform=body.publish_platform,
        creation_source=body.creation_source,
        expected_updated_at=body.expected_updated_at,
        expected_version_no=body.expected_version_no,
    )
    meta = await container.article_service.fetch_meta([article.id])
    lineage = await container.article_service.get_associations(article.id)
    return article_to_detail(article, meta, lineage)


@router.get("/{article_id}/lineage")
async def get_article_lineage(article_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.get_associations(article_id)


@router.post("/{article_id}/sources")
async def link_article_source(article_id: str, body: LinkSourceRequest, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.link_source(
        article_id, body.source_id, role=body.role
    )


@router.delete("/{article_id}/sources/{source_id}")
async def unlink_article_source(article_id: str, source_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.unlink_source(article_id, source_id)


@router.post("/{article_id}/topics")
async def link_article_topic(article_id: str, body: LinkTopicRequest, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.link_topic(article_id, body.topic_id)


@router.delete("/{article_id}/topics/{topic_id}")
async def unlink_article_topic(article_id: str, topic_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.unlink_topic(article_id, topic_id)


@router.post("/{article_id}/repos")
async def link_article_repo(article_id: str, body: LinkRepoRequest, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.link_repo(
        article_id, full_name=body.full_name, url=body.url, source_id=body.source_id
    )


@router.delete("/{article_id}/repos/{repo_id}")
async def unlink_article_repo(article_id: str, repo_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.unlink_repo(article_id, repo_id)


@router.put("/{article_id}/publications/{platform}")
async def update_article_publication(
    article_id: str, platform: str, body: PublicationUpdateRequest, request: Request
) -> dict:
    container = get_container(request)
    return await container.article_service.update_publication(
        article_id,
        platform,
        status=body.status,
        url=body.url,
        version_no=body.version_no,
        error_message=body.error_message,
        export_id=body.export_id,
    )


@router.post("/{article_id}/titles")
async def generate_article_titles(
    article_id: str, request: Request, body: dict | None = None
) -> dict:
    """为独立文章生成标题候选（不覆盖当前文章标题/正文，AI 调用期间不持有事务）。"""
    container = get_container(request)
    instruction = str((body or {}).get("instruction") or "")
    return await container.ai_service.generate_titles_for_article(
        article_id, instruction=instruction
    )


@router.delete("/{article_id}")
async def delete_article(article_id: str, request: Request) -> dict:
    container = get_container(request)
    await container.article_service.delete(article_id)
    return {"deleted": article_id}


# ---- 版本 ----


def version_to_item(version) -> VersionItem:  # noqa: ANN001
    return VersionItem(
        version_no=version.version_no,
        title=version.title,
        source=version.source,
        note=version.note,
        created_at=iso_z(version.created_at),
    )


@router.post("/{article_id}/versions")
async def save_version(
    article_id: str,
    request: Request,
    note: str | None = None,
    source: str = Query(default="manual", description="版本来源：manual/ai/deai/final_draft"),
    confirm_style_sample: bool = Query(
        default=False, description="final_draft 时是否同时确认作为作者风格学习样本"
    ),
) -> VersionItem:
    container = get_container(request)
    from mediaflow.models.article import VERSION_SOURCE_AI, VERSION_SOURCE_DEAI, VERSION_SOURCE_MANUAL

    allowed = {VERSION_SOURCE_MANUAL, VERSION_SOURCE_AI, VERSION_SOURCE_DEAI, "final_draft"}
    if source not in allowed:
        raise ValidationError(f"非法版本来源: {source}（允许 {'/'.join(sorted(allowed))}）")
    version = await container.article_service.save_version(article_id, note=note, source=source)
    if source == "final_draft":
        # 保存人工终稿时记录风格学习样本；只有显式确认后才作为高权重学习样本参与规则推导
        try:
            from mediaflow.services.style_learning_service import StyleLearningService

            await StyleLearningService(container.session_factory).create_learning_sample(
                {
                    "article_id": article_id,
                    "final_content": version.content,
                    "final_title": version.title,
                    "modified_at": version.created_at,
                    "confirmed": bool(confirm_style_sample),
                }
            )
        except Exception:  # noqa: BLE001 样本记录失败不阻断版本保存
            pass
    return version_to_item(version)


@router.get("/{article_id}/versions")
async def list_versions(article_id: str, request: Request) -> list[VersionItem]:
    container = get_container(request)
    return [version_to_item(v) for v in await container.article_service.list_versions(article_id)]


@router.get("/{article_id}/versions/{version_no}")
async def get_version(article_id: str, version_no: int, request: Request) -> VersionDetail:
    container = get_container(request)
    if version_no < 1:
        raise NotFoundError(f"版本号非法: {version_no}")
    version = await container.article_service.get_version(article_id, version_no)
    return VersionDetail(
        version_no=version.version_no,
        title=version.title,
        source=version.source,
        note=version.note,
        created_at=iso_z(version.created_at),
        content=version.content,
    )


@router.post("/{article_id}/versions/{version_no}/restore")
async def restore_version(article_id: str, version_no: int, request: Request) -> ArticleDetail:
    container = get_container(request)
    article = await container.article_service.restore_version(article_id, version_no)
    meta = await container.article_service.fetch_meta([article.id])
    lineage = await container.article_service.get_associations(article.id)
    return article_to_detail(article, meta, lineage)
