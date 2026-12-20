"""文章类型目录 API：前端类型选择器与文档共用同一份注册表数据。"""

from __future__ import annotations

from fastapi import APIRouter

from mediaflow.pipeline.article_types import article_type_catalog

router = APIRouter(tags=["article-types"])


@router.get("/article-types")
async def list_article_types() -> dict:
    """返回全部已知文章类型（主类型在前、扩展类型在后）与默认类型。"""
    return article_type_catalog()
