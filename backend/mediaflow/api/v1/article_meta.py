"""文章分类与标签独立管理 API（Prompt 06）。"""

from __future__ import annotations

from fastapi import APIRouter, Request

from mediaflow.api.deps import get_container
from mediaflow.api.schemas import CategoryCreate, CategoryUpdate, TagCreate, TagUpdate

categories_router = APIRouter(prefix="/article-categories", tags=["article-meta"])
tags_router = APIRouter(prefix="/article-tags", tags=["article-meta"])


@categories_router.get("")
async def list_categories(request: Request) -> list[dict]:
    container = get_container(request)
    return await container.article_service.list_categories()


@categories_router.post("")
async def create_category(body: CategoryCreate, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.create_category(
        name=body.name, color=body.color, sort_order=body.sort_order
    )


@categories_router.patch("/{category_id}")
async def update_category(category_id: str, body: CategoryUpdate, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.update_category(
        category_id, name=body.name, color=body.color, sort_order=body.sort_order
    )


@categories_router.delete("/{category_id}")
async def delete_category(category_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.delete_category(category_id)


@tags_router.get("")
async def list_tags(request: Request) -> list[dict]:
    container = get_container(request)
    return await container.article_service.list_tags()


@tags_router.post("")
async def create_tag(body: TagCreate, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.create_tag(name=body.name, color=body.color)


@tags_router.patch("/{tag_id}")
async def update_tag(tag_id: str, body: TagUpdate, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.update_tag(
        tag_id, name=body.name, color=body.color
    )


@tags_router.delete("/{tag_id}")
async def delete_tag(tag_id: str, request: Request) -> dict:
    container = get_container(request)
    return await container.article_service.delete_tag(tag_id)
