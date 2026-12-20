"""corpus_service（第八节）：已确认终稿语料库 + FTS5 全文检索。

不强制引入向量数据库；未来可通过 EmbeddingProvider 增加本地向量检索。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.style.common import (
    article_type_query_values,
    normalize_article_type,
    normalize_platform,
)


@dataclass(frozen=True)
class CorpusHit:
    draft_id: str
    article_id: str
    title: str
    platform: str
    article_type: str
    snippet: str
    score: float
    section: str = ""  # opening | opinion | ending | related（Prompt 02：示例用途）


_HEADING_RE = re.compile(r"^#{1,6}\s+")
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_JUDGMENT_MARKERS = (
    "我认为", "我的判断", "在我看来", "更准确地说", "本质上", "实际上", "我更倾向",
    "关键在于", "问题在于", "优势", "缺点", "局限", "适合", "不适合", "不一定",
    "可能", "据称", "尚未证实",
)


def _body_paragraphs(content: str) -> list[str]:
    """正文段落（去掉代码块与标题行，保持原文顺序）。"""
    body = _CODE_FENCE_RE.sub("\n\n", content or "")
    paragraphs: list[str] = []
    for part in re.split(r"\n\s*\n", body):
        text = part.strip()
        if not text or _HEADING_RE.match(text):
            continue
        paragraphs.append(text)
    return paragraphs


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
                "atype": normalize_article_type(article_type),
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
            type_values = ("", *article_type_query_values(article_type))
            placeholders = ", ".join(f":atype_{index}" for index in range(len(type_values)))
            conditions.append(f"article_type IN ({placeholders})")
            for index, value in enumerate(type_values):
                params[f"atype_{index}"] = value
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
                article_type=normalize_article_type(draft.article_type),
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
            if article_type and row.article_type not in ("", *article_type_query_values(article_type)):
                continue
            opening = re.split(r"\n\s*\n", row.content.strip())[0][:300]
            hits.append(CorpusHit(
                draft_id=row.id, article_id=row.article_id, title=row.title,
                platform=row.platform, article_type=normalize_article_type(row.article_type),
                snippet=opening, score=0.0,
            ))
            if len(hits) >= limit:
                break
        return hits

    async def stable_expression_habits(
        self,
        *,
        platform: str | None = None,
        article_type: str | None = None,
        max_drafts: int = 20,
    ) -> list[dict]:
        """从多篇同平台历史终稿归纳稳定表达习惯（不返回原句）。

        优先取同类型终稿；同类型不足两篇时用同平台其他类型终稿补足，
        保证作者辨识度不因文章类型切换而丢失；类型差异只影响表达强度。
        只读取用户确认的 FinalDraft（最终编辑后的文章），不学习模型生成稿。
        """
        from mediaflow.style.expression_habits import extract_stable_expression_habits
        from mediaflow.style.models import FinalDraft

        target_platform = normalize_platform(platform) if platform else ""
        platform_allowed = (
            ("", "generic") if target_platform == "generic" else ("", "generic", target_platform)
        )

        async def _fetch(article_type_filter: str | None, limit: int) -> list[FinalDraft]:
            conditions = []
            if target_platform:
                conditions.append(FinalDraft.platform.in_(platform_allowed))
            if article_type_filter:
                conditions.append(
                    FinalDraft.article_type.in_(("", *article_type_query_values(article_type_filter)))
                )
            stmt = (
                select(FinalDraft)
                .where(*conditions)
                .order_by(FinalDraft.confirmed_at.desc())
                .limit(limit)
            )
            async with self._factory() as session:
                return list((await session.execute(stmt)).scalars().all())

        rows = await _fetch(article_type, max_drafts) if article_type else []
        if len([row for row in rows if str(row.content or "").strip()]) < 2 and article_type:
            # 同类型终稿不足两篇：补入同平台其他类型的终稿（保持作者辨识度）
            seen_ids = {row.id for row in rows}
            others = await _fetch(None, max_drafts)
            rows.extend(row for row in others if row.id not in seen_ids)
        if not article_type:
            rows = await _fetch(None, max_drafts)
        drafts = [
            {
                "title": row.title,
                "content": row.content,
                "platform": row.platform,
                "article_type": normalize_article_type(row.article_type),
            }
            for row in rows
            if str(row.content or "").strip()
        ]
        return extract_stable_expression_habits(drafts[:max_drafts])

    async def recent_article_contents(
        self,
        *,
        limit: int = 6,
        platform: str | None = None,
        article_type: str | None = None,
        exclude_article_id: str | None = None,
    ) -> list[str]:
        """近期文章正文（用于检测开头/过渡句/结尾是否跨篇复用）。

        优先取已确认终稿；不足两篇时用近期文章正文补足。只返回正文，不落库。
        """
        from mediaflow.models.article import Article
        from mediaflow.style.models import FinalDraft

        contents: list[str] = []
        target_platform = normalize_platform(platform) if platform else ""
        conditions = []
        if target_platform:
            allowed = ("", "generic") if target_platform == "generic" else ("", "generic", target_platform)
            conditions.append(FinalDraft.platform.in_(allowed))
        if article_type:
            conditions.append(
                FinalDraft.article_type.in_(("", *article_type_query_values(article_type)))
            )
        stmt = (
            select(FinalDraft)
            .where(*conditions)
            .order_by(FinalDraft.confirmed_at.desc())
            .limit(limit)
        )
        async with self._factory() as session:
            rows = (await session.execute(stmt)).scalars().all()
            for row in rows:
                if exclude_article_id and row.article_id == exclude_article_id:
                    continue
                if str(row.content or "").strip():
                    contents.append(str(row.content))
        if len(contents) < 2:
            article_stmt = select(Article).order_by(Article.updated_at.desc()).limit(limit * 2)
            async with self._factory() as session:
                articles = (await session.execute(article_stmt)).scalars().all()
            seen = set(contents)
            for article in articles:
                if exclude_article_id and article.id == exclude_article_id:
                    continue
                text = str(article.content or "").strip()
                if not text or text in seen:
                    continue
                seen.add(text)
                contents.append(text)
                if len(contents) >= limit:
                    break
        return contents[:limit]

    async def representative_examples(
        self,
        *,
        platform: str | None = None,
        article_type: str | None = None,
        per_section: int = 1,
        max_drafts: int = 12,
    ) -> dict[str, list[CorpusHit]]:
        """按「开头 / 观点表达 / 结尾」抽取代表性终稿片段（Prompt 02）。

        优先选择与当前平台、文章类型一致的终稿；每个用途默认只取 1 段，
        避免靠堆数量替代质量。返回 {section: [CorpusHit]}。
        """
        from mediaflow.style.models import FinalDraft

        conditions = []
        target_platform = normalize_platform(platform) if platform else ""
        if target_platform:
            allowed = ("", "generic") if target_platform == "generic" else ("", "generic", target_platform)
            conditions.append(FinalDraft.platform.in_(allowed))
        if article_type:
            conditions.append(
                FinalDraft.article_type.in_(("", *article_type_query_values(article_type)))
            )
        stmt = (
            select(FinalDraft)
            .where(*conditions)
            .order_by(FinalDraft.confirmed_at.desc())
            .limit(max(1, max_drafts * 3))
        )
        async with self._factory() as session:
            rows = (await session.execute(stmt)).scalars().all()

        buckets: dict[str, list[CorpusHit]] = {"opening": [], "opinion": [], "ending": []}
        used: set[str] = set()

        def _hit(row, snippet: str, section: str) -> CorpusHit:
            return CorpusHit(
                draft_id=row.id,
                article_id=row.article_id,
                title=row.title,
                platform=row.platform,
                article_type=normalize_article_type(row.article_type),
                snippet=re.sub(r"\s+", " ", snippet).strip()[:300],
                score=0.0,
                section=section,
            )

        for row in rows[:max_drafts]:
            if row.id in used:
                continue
            paragraphs = _body_paragraphs(row.content)
            if not paragraphs:
                continue
            picked = False
            if len(buckets["opening"]) < per_section:
                buckets["opening"].append(_hit(row, paragraphs[0], "opening"))
                picked = True
            if len(buckets["opinion"]) < per_section and len(paragraphs) > 2:
                opinion = next(
                    (p for p in paragraphs[1:-1] if any(m in p for m in _JUDGMENT_MARKERS)),
                    "",
                )
                if opinion:
                    buckets["opinion"].append(_hit(row, opinion, "opinion"))
                    picked = True
            if len(buckets["ending"]) < per_section and len(paragraphs) > 1:
                buckets["ending"].append(_hit(row, paragraphs[-1], "ending"))
                picked = True
            if picked:
                used.add(row.id)
            if all(len(items) >= per_section for items in buckets.values()):
                break
        return buckets
