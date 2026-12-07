"""文章与版本 API。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from mediaflow.api.deps import get_container
from mediaflow.api.schemas import (
    ArticleCreate,
    ArticleDetail,
    ArticleListItem,
    ArticleUpdate,
    VersionDetail,
    VersionItem,
    iso_z,
)
from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.models.article import ARTICLE_STATUSES
from mediaflow.services.article_service import load_tags

router = APIRouter(prefix="/articles", tags=["articles"])


def _tags(raw: str | None) -> list[str]:
    return load_tags(raw)


def article_to_item(article) -> ArticleListItem:  # noqa: ANN001
    return ArticleListItem(
        id=article.id,
        title=article.title,
        status=article.status,
        tags=_tags(article.tags),
        current_version_no=article.current_version_no,
        created_at=iso_z(article.created_at),
        updated_at=iso_z(article.updated_at),
        last_version_at=iso_z(article.last_version_at),
    )


def article_to_detail(article) -> ArticleDetail:  # noqa: ANN001
    return ArticleDetail(
        id=article.id,
        title=article.title,
        status=article.status,
        tags=_tags(article.tags),
        current_version_no=article.current_version_no,
        created_at=iso_z(article.created_at),
        updated_at=iso_z(article.updated_at),
        last_version_at=iso_z(article.last_version_at),
        content=article.content,
    )


@router.post("")
async def create_article(body: ArticleCreate, request: Request) -> ArticleDetail:
    container = get_container(request)
    article = await container.article_service.create(
        title=body.title, content=body.content, tags=body.tags, status=body.status
    )
    return article_to_detail(article)


@router.get("")
async def list_articles(
    request: Request,
    q: str | None = Query(default=None, description="FTS5 全文检索关键词"),
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    container = get_container(request)
    if status is not None and status not in ARTICLE_STATUSES:
        raise ValidationError(f"未知文章状态: {status}")
    items, total = await container.article_service.list(
        status=status, q=q, limit=limit, offset=offset
    )
    return {
        "items": [article_to_item(a) for a in items],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{article_id}")
async def get_article(article_id: str, request: Request) -> ArticleDetail:
    container = get_container(request)
    return article_to_detail(await container.article_service.get(article_id))


@router.patch("/{article_id}")
async def update_article(article_id: str, body: ArticleUpdate, request: Request) -> ArticleDetail:
    container = get_container(request)
    article = await container.article_service.update(
        article_id,
        title=body.title,
        content=body.content,
        tags=body.tags,
        status=body.status,
        expected_updated_at=body.expected_updated_at,
        expected_version_no=body.expected_version_no,
    )
    return article_to_detail(article)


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
) -> VersionItem:
    container = get_container(request)
    from mediaflow.models.article import VERSION_SOURCE_AI, VERSION_SOURCE_DEAI, VERSION_SOURCE_MANUAL

    allowed = {VERSION_SOURCE_MANUAL, VERSION_SOURCE_AI, VERSION_SOURCE_DEAI, "final_draft"}
    if source not in allowed:
        from mediaflow.core.errors import ValidationError

        raise ValidationError(f"非法版本来源: {source}（允许 {'/'.join(sorted(allowed))}）")
    version = await container.article_service.save_version(article_id, note=note, source=source)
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
    return article_to_detail(article)
