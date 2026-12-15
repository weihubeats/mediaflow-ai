"""import_service（第七节）：范文风格导入。

明确边界：导入的他人文章只用于「提炼风格规则」，不进入用户原创语料库；
导入记录标记来源与用途（usage=style_reference）。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import ValidationError
from mediaflow.style.common import normalize_category, normalize_platform, rule_fingerprint
from mediaflow.style.diff_service import analyze_paragraph_diff  # noqa: F401
from mediaflow.style.models import SOURCE_IMPORTED, ImportedArticle, StyleProposal

logger = logging.getLogger(__name__)

MAX_ARTICLES = 10
MAX_ARTICLE_CHARS = 8000


class ImportService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    async def import_articles(
        self,
        *,
        urls: list[str] | None = None,
        markdowns: list[dict] | None = None,
        platform: str = "generic",
        article_type: str = "",
    ) -> dict:
        """导入范文（URL 抓取或直接粘贴 Markdown），AI 提炼风格 → 待审核提案。"""
        from mediaflow.ai.factory import build_provider
        from mediaflow.pipeline.validators import load_json_from_llm
        from mediaflow.services.settings_service import SETTING_AI, SettingsService

        platform = normalize_platform(platform)
        collected: list[dict] = []
        fetch_errors: list[dict] = []

        for url in (urls or [])[:MAX_ARTICLES]:
            try:
                fetched = await self._fetch_article(url)
                collected.append({
                    "url": url,
                    "title": fetched.get("title", ""),
                    "content": fetched.get("content", "")[:MAX_ARTICLE_CHARS],
                })
            except Exception as exc:  # noqa: BLE001
                fetch_errors.append({"url": url, "error": str(exc)[:200]})

        for item in (markdowns or [])[:MAX_ARTICLES]:
            content = str(item.get("content") or "").strip()
            if content:
                collected.append({
                    "url": "",
                    "title": str(item.get("title") or "粘贴的范文"),
                    "content": content[:MAX_ARTICLE_CHARS],
                })

        if not collected:
            detail = "；".join(e["error"] for e in fetch_errors[:3])
            raise ValidationError(f"没有可用的范文（{detail or '输入为空'}）")

        # AI 提炼风格规则
        settings = SettingsService(self._factory)
        provider = build_provider(await settings.get(SETTING_AI))
        from mediaflow.pipeline.prompts import PromptManager

        prompts = PromptManager(self._factory)
        prompt, _version = await prompts.render(
            "style_import",
            {
                "articles": [
                    {"title": item["title"], "content": item["content"][:4000]}
                    for item in collected
                ],
                "platform": platform,
            },
        )
        from mediaflow.ai.base import GenerateRequest

        result = await provider.generate(
            GenerateRequest(prompt=prompt, max_tokens=3000, temperature=0.4)
        )
        try:
            data = load_json_from_llm(result.text)
        except Exception as exc:
            raise ValidationError(f"范文风格提炼失败：{exc}") from exc

        rules = [str(r).strip() for r in (data.get("style_rules") or []) if str(r).strip()][:15]
        if not rules:
            raise ValidationError("未从范文中提炼出风格规则，请换范文重试")

        # 落库：导入记录（标记来源与用途）+ 提案（PENDING，用户审核后写入风格系统）
        async with self._factory() as session:
            imported_ids: list[str] = []
            for item in collected:
                row = ImportedArticle(
                    url=item["url"],
                    title=item["title"],
                    content=item["content"],
                    platform=platform,
                    article_type=article_type or "",
                    analysis={"style_rules": rules, "articles_analyzed": data.get("articles", [])},
                    usage="style_reference",
                )
                session.add(row)
                await session.flush()
                imported_ids.append(row.id)

            proposals = []
            category = normalize_category(str(data.get("category") or "")) or "LANGUAGE"
            for rule_text in rules:
                proposal = StyleProposal(
                    category=category,
                    rule=rule_text[:200],
                    fingerprint=rule_fingerprint(rule_text),
                    confidence=0.6,  # 他人范文：中等置信度，用户确认后成为个人规则
                    evidence=[{
                        "source": "imported_article",
                        "usage": "style_reference",
                        "titles": [c["title"] for c in collected],
                        "excerpt": "来自他人范文（仅提炼写法，不作为用户原创）",
                    }],
                    suggested_action="确认后作为个人风格规则使用",
                    source=SOURCE_IMPORTED,
                    platform=platform,
                    article_type=article_type or "",
                )
                session.add(proposal)
                proposals.append(proposal)
            await session.commit()
            proposal_ids = [p.id for p in proposals]

        return {
            "imported_count": len(imported_ids),
            "fetch_errors": fetch_errors,
            "proposals_created": len(proposal_ids),
            "proposal_ids": proposal_ids,
            "style_rules": rules,
        }

    async def list_imported(self, limit: int = 50) -> list[dict]:
        async with self._factory() as session:
            rows = (await session.execute(
                select(ImportedArticle).order_by(ImportedArticle.created_at.desc()).limit(limit)
            )).scalars().all()
            return [
                {
                    "id": row.id,
                    "url": row.url,
                    "title": row.title,
                    "platform": row.platform,
                    "article_type": row.article_type,
                    "usage": row.usage,
                    "style_rules": (row.analysis or {}).get("style_rules", []),
                    "content_preview": (row.content or "")[:200],
                    "created_at": row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.created_at else None,
                }
                for row in rows
            ]

    @staticmethod
    async def _fetch_article(url: str) -> dict:
        """复用现有采集 Provider 抓范文（SSRF 防护/降级链全部继承）。"""
        from mediaflow.sources.factory import detect_and_build

        provider = detect_and_build(url)
        document = await provider.fetch(url)
        content = document.markdown_content or document.content
        if not content.strip():
            raise ValidationError(f"范文抓取失败（无正文）: {url}")
        return {"title": document.title or url, "content": content}
