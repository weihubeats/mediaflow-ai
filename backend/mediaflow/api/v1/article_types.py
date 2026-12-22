"""文章类型目录 API：创作中心选择器与文档共用同一注册表。"""

from __future__ import annotations

from fastapi import APIRouter

from mediaflow.generation.article_types import (
    DEFAULT_ARTICLE_TYPE,
    article_type_catalog,
)

router = APIRouter(tags=["article-types"])


@router.get("/article-types")
@router.get("/goals")
async def list_article_types() -> dict:
    """返回 7 种文章类型的完整定义（写作目标/读者/核心内容/结构/必要章节/禁止项/字数/质量标准）。"""
    types = article_type_catalog()
    return {
        "types": types,
        "article_types": types,
        "default_type": DEFAULT_ARTICLE_TYPE.value,
        "default_article_type": DEFAULT_ARTICLE_TYPE.value,
    }
