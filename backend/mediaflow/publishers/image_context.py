"""图片校验上下文构建：把文章关联来源素材/本地存储状态转成图片校验所需信息。

- 来源允许图片：文章通过 ``ArticleSourceLink`` 关联的来源，经 ``build_image_refs`` +
  ``build_image_metadata`` 得到与管线一致的准入判定（角色、推广/徽章/头像排除、用户偏好）；
- 本地图片存在性：正文里的 ``/files/...`` 地址用 ``StorageProvider.exists`` 检查；
- 没有关联来源的文章不启用来源白名单（``allowed_urls=None``），只做 URL/重复/本地存在校验。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.markdown.normalizer import normalize_markdown
from mediaflow.media.image_semantics import build_image_metadata
from mediaflow.media.images import build_image_refs
from mediaflow.models.article import ArticleSourceLink
from mediaflow.models.asset import Asset
from mediaflow.models.source import Source
from mediaflow.publishers.markdown_validation import (
    ImageValidationContext,
    collect_local_image_urls,
    normalize_image_url,
    resolve_image_src,
)
from mediaflow.sources.github.images import IMAGE_ROLE_LABELS
from mediaflow.storage.base import StorageProvider


async def build_article_image_context(
    session_factory: async_sessionmaker[AsyncSession] | None,
    article_id: str,
    *,
    image_map: dict[str, str] | None = None,
    article_type: str = "",
) -> ImageValidationContext:
    """按文章关联的来源素材构建允许/排除图片集合。"""
    ctx = ImageValidationContext(image_map=image_map)
    if not article_id or session_factory is None:
        return ctx
    async with session_factory() as session:
        links = (
            await session.execute(
                select(ArticleSourceLink).where(ArticleSourceLink.article_id == article_id)
            )
        ).scalars().all()
        source_ids = [link.source_id for link in links if link.source_id]
        if not source_ids:
            return ctx
        sources = (
            await session.execute(select(Source).where(Source.id.in_(source_ids)))
        ).scalars().all()
        from sqlalchemy import or_ as sql_or

        assets = (
            await session.execute(
                select(Asset).where(
                    sql_or(Asset.source_id.in_(source_ids), Asset.source_id.is_(None))
                )
            )
        ).scalars().all()

    assets_by_source: dict[str, list[dict[str, Any]]] = {}
    for asset in assets:
        for source_id in source_ids:
            if asset.source_id in (None, source_id):
                assets_by_source.setdefault(source_id, []).append(
                    {
                        "url": asset.url,
                        "relative_path": asset.relative_path,
                        "filename": asset.filename,
                    }
                )
                break

    allowed: set[str] = set()
    excluded: set[str] = set()
    reasons: dict[str, str] = {}
    for source in sources:
        document = source.document if isinstance(source.document, dict) else {}
        metadata = source.metadata_json or {}
        refs = build_image_refs(
            list(document.get("images") or []),
            assets_by_source.get(source.id, []),
            source_id=source.id,
            source_title=source.title or "",
        )
        sections = list(metadata.get("markdown_sections") or [])
        filter_prefs = metadata.get("material_filter") or {}
        meta_list = build_image_metadata(
            refs,
            sections,
            source_id=source.id,
            source_title=source.title or "",
            strategy=str(filter_prefs.get("strategy") or "auto"),
            article_type=article_type,
            preferences=filter_prefs.get("image_preferences") or {},
        )
        ref_by_source: dict[str, dict[str, Any]] = {}
        for ref in refs:
            for key in (
                ref.get("source_url"),
                ref.get("url"),
            ):
                normalized = normalize_image_url(str(key or ""))
                if normalized:
                    ref_by_source.setdefault(normalized, ref)
        for meta in meta_list:
            ref = ref_by_source.get(normalize_image_url(meta.source_url), {})
            candidates = {
                normalize_image_url(meta.source_url),
                normalize_image_url(meta.local_asset_url),
                normalize_image_url(str(ref.get("url") or "")),
                normalize_image_url(str(ref.get("source_url") or "")),
            }
            candidates.discard("")
            if meta.allowed:
                allowed |= candidates
            else:
                reason = meta.exclusion_reason or IMAGE_ROLE_LABELS.get(
                    meta.image_role, "不允许使用的图片"
                )
                for url in candidates:
                    excluded.add(url)
                    reasons[url] = reason
    # 同一张原图可能被多次下载成不同 Asset：允许列表里出现任一本地副本时，
    # 该原图对应的所有本地副本都应视为合法来源。
    for asset in assets:
        source_key = normalize_image_url(asset.url)
        local_key = normalize_image_url(f"/files/{asset.relative_path}")
        if source_key in allowed and local_key not in excluded:
            allowed.add(local_key)

    ctx.allowed_urls = allowed
    ctx.excluded_urls = excluded
    ctx.excluded_reasons = reasons
    return ctx


async def apply_local_image_checks(
    markdown: str,
    context: ImageValidationContext,
    storage: StorageProvider | None,
    *,
    image_map: dict[str, str] | None = None,
) -> ImageValidationContext:
    """检查正文中本地图片（/files/...）在存储中是否存在；已映射为远程地址的跳过。"""
    if storage is None:
        return context
    normalized = normalize_markdown(markdown or "").normalized
    mapping = image_map if image_map is not None else context.image_map
    for url in collect_local_image_urls(normalized):
        resolved = resolve_image_src(url, mapping)
        if resolved != url and resolved.startswith(("http://", "https://", "//")):
            continue
        key = url[len("/files/") :]
        if not key:
            context.local_exists[url] = False
            continue
        try:
            exists = await storage.exists(key)
        except Exception:  # noqa: BLE001 存储异常不误判为缺失
            exists = True
        context.local_exists[url] = bool(exists)
    return context
