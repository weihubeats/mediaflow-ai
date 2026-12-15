"""corpus_service（第八节）：已确认终稿语料库 + FTS5 全文检索。

不强制引入向量数据库；未来可通过 EmbeddingProvider 增加本地向量检索。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.style.common import normalize_platform


@dataclass(frozen=True)
class CorpusHit:
    draft_id: str
    article_id: str
    title: str
    platform: str
    article_type: str
    snippet: str
    score: float


def _cjk_normalize(value: str) -> str:
    """与 db/fts.py 一致的 CJK 逐字切分（FTS5 unicode61 中文检索）。"""
    from mediaflow.db.fts import normalize_for_storage

    return normalize_for_storage(value)


class CorpusService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    async def index_draft(
        self,
        session: AsyncSession,
        *,
        draft_id: str,
        title: str,
        content: str,
        platform: str,
        article_type: str,
    ) -> None:
        """终稿入 FTS 索引（与 FinalDraft 写库同一事务调用）。"""
        await session.execute(
            text("DELETE FROM final_drafts_fts WHERE draft_id = :did"),
            {"did": draft_id},
        )
        await session.execute(
            text(
                "INSERT INTO final_drafts_fts(draft_id, title, content, platform, article_type) "
                "VALUES (:did, :title, :content, :platform, :atype)"
            ),
            {
                "did": draft_id,
                "title": _cjk_normalize(title),
                "content": _cjk_normalize(content),
                "platform": normalize_platform(platform),
                "atype": article_type or "",
            },
        )

    async def remove_draft(self, draft_id: str) -> None:
        async with self._factory() as session:
            await session.execute(
                text("DELETE FROM final_drafts_fts WHERE draft_id = :did"),
                {"did": draft_id},
            )
            await session.commit()

    async def search(
        self,
        q: str,
        *,
        platform: str | None = None,
        article_type: str | None = None,
        limit: int = 10,
    ) -> list[CorpusHit]:
        """按关键词检索历史终稿片段（FTS5，rank 越小越相关）。"""
        from mediaflow.db.fts import match_query

        expr = match_query(q)
        if not expr:
            return []
        conditions = ["final_drafts_fts MATCH :expr"]
        params: dict = {"expr": expr, "limit": limit}
        if platform:
            normalized = normalize_platform(platform)
            if normalized == "generic":
                conditions.append("platform IN ('', 'generic')")
            else:
                # 通用终稿对所有平台可用；具体平台终稿只在对应平台检索到（避免跨平台污染）
                conditions.append("platform IN ('', 'generic', :platform)")
                params["platform"] = normalized
        if article_type:
            conditions.append("article_type IN ('', :atype)")
            params["atype"] = article_type
        sql = (
            "SELECT draft_id, rank FROM final_drafts_fts "
            f"WHERE {' AND '.join(conditions)} ORDER BY rank LIMIT :limit"
        )
        async with self._factory() as session:
            rows = (await session.execute(text(sql), params)).fetchall()
        if not rows:
            return []

        # snippet 从原文 FinalDraft.content 截取（FTS 内容是归一化文本，不可直接展示）
        from mediaflow.style.models import FinalDraft

        draft_ids = [row[0] for row in rows]
        drafts = (await session.execute(
            select(FinalDraft).where(FinalDraft.id.in_(draft_ids))
        )).scalars().all()
        by_id = {row.id: row for row in drafts}

        first_token = ""
        from mediaflow.db.fts import _tokenize_groups

        groups = _tokenize_groups(q)
        if groups:
            first_token = "".join(groups[0]) if len(groups[0]) > 1 else groups[0][0]

        hits: list[CorpusHit] = []
        for row in rows:
            draft = by_id.get(row[0])
            if draft is None:
                continue
            snippet = draft.content[:220]
            if first_token:
                pos = draft.content.lower().find(first_token.lower())
                if pos >= 0:
                    start = max(0, pos - 40)
                    snippet = draft.content[start : pos + 180]
            hits.append(CorpusHit(
                draft_id=row[0],
                article_id=draft.article_id,
                title=draft.title,
                platform=draft.platform,
                article_type=draft.article_type,
                snippet=snippet.strip(),
                score=abs(float(row[1])),
            ))
        return hits

    async def latest_excerpts(
        self, *, platform: str | None = None, article_type: str | None = None, limit: int = 3
    ) -> list[CorpusHit]:
        """无关键词时的兜底：最近确认的终稿开头片段。"""
        from mediaflow.style.models import FinalDraft

        stmt = select(FinalDraft).order_by(FinalDraft.confirmed_at.desc()).limit(limit * 3)
        async with self._factory() as session:
            rows = (await session.execute(stmt)).scalars().all()
        hits: list[CorpusHit] = []
        target_platform = normalize_platform(platform) if platform else ""
        for row in rows:
            if target_platform:
                allowed = ("", "generic") if target_platform == "generic" else ("", "generic", target_platform)
                if row.platform not in allowed:
                    continue
            if article_type and row.article_type not in ("", article_type):
                continue
            opening = re.split(r"\n\s*\n", row.content.strip())[0][:300]
            hits.append(CorpusHit(
                draft_id=row.id, article_id=row.article_id, title=row.title,
                platform=row.platform, article_type=row.article_type,
                snippet=opening, score=0.0,
            ))
            if len(hits) >= limit:
                break
        return hits
