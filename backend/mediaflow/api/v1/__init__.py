"""API v1 路由聚合。"""

from __future__ import annotations

from fastapi import APIRouter

from mediaflow.api.v1 import (
    ai,
    article_meta,
    article_types,
    articles,
    assets,
    briefs,
    generation,
    health,
    prompts,
    publish,
    render,
    settings,
    sources,
    style,
    system,
    tasks,
    themes,
    trending,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(briefs.router)
api_router.include_router(articles.router)
api_router.include_router(article_meta.categories_router)
api_router.include_router(article_meta.tags_router)
api_router.include_router(article_types.router)
api_router.include_router(assets.router)
api_router.include_router(tasks.router)
api_router.include_router(ai.router)
api_router.include_router(trending.router)
api_router.include_router(sources.router)
api_router.include_router(generation.router)
api_router.include_router(prompts.router)
api_router.include_router(style.router)
api_router.include_router(publish.router)
api_router.include_router(render.router)
api_router.include_router(themes.router)
api_router.include_router(settings.router)
api_router.include_router(system.router)
