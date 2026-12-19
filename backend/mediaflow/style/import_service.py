"""import_service（第七节）：范文风格导入（兼容入口）。

明确边界：导入的他人文章只用于「提炼风格规则」，不进入用户原创语料库；
导入记录标记来源与用途（usage=style_reference）。

Prompt「公众号文章范文导入与个人写作风格提取」后，实际导入逻辑由
`StyleReferenceImporter` 承担（URL/Markdown/TXT/粘贴、HTML→Markdown、结构保留、
确定性六维分析、证据与低置信度控制、按平台/文章类型聚合）。本类保留为兼容入口，
避免调用方（API/旧测试）感知实现迁移。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.style.reference_importer import (
    MAX_ARTICLE_CHARS,
    MAX_ARTICLES,
    StyleReferenceImporter,
)

__all__ = ["ImportService", "MAX_ARTICLES", "MAX_ARTICLE_CHARS"]


class ImportService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory
        self._importer = StyleReferenceImporter(session_factory)

    async def import_articles(
        self,
        *,
        urls: list[str] | None = None,
        markdowns: list[dict] | None = None,
        platform: str = "generic",
        article_type: str = "",
    ) -> dict:
        """导入范文（URL 抓取或直接粘贴 Markdown），确定性提炼风格 → 待审核提案。"""
        resolved_platform = "" if (platform or "").strip().lower() in ("", "auto") else platform
        return await self._importer.import_references(
            urls=urls,
            markdowns=markdowns,
            platform=resolved_platform,
            article_type=article_type,
        )

    async def list_imported(self, limit: int = 50) -> list[dict]:
        return await self._importer.list_imported(limit=limit)
