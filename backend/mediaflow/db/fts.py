"""FTS5 全文检索辅助（articles_fts 同步与查询）。

中文检索的关键：unicode61 分词器把连续汉字当成一个 token，因此入库前把
CJK 文本按单字切分（ASCII 词保持完整），查询侧用同样的归一化方式构造
phrase 条件。这保证任意长度中文短语都能命中，无需第三方分词器。

articles_fts 为独立 FTS5 表（非 external content），由应用层在文章
写入/更新/删除的同一事务里同步；迁移文件里建表。
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# CJK 统一表意文字 + 扩展A + 兼容表意 + 平假名/片假名 + 谚文
_CJK = re.compile(r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF\uF900-\uFAFF]")
_ASCII_WORD = re.compile(r"[A-Za-z0-9_]+")


def _tokenize_groups(value: str) -> list[list[str]]:
    """把文本切成 token 组（按原文空白/标点分组）；CJK 逐字成 token。"""
    groups: list[list[str]] = []
    tokens: list[str] = []
    ascii_buf = ""

    def _flush_ascii() -> None:
        nonlocal ascii_buf
        if ascii_buf:
            tokens.append(ascii_buf.lower())
            ascii_buf = ""

    for ch in value:
        if _CJK.match(ch):
            _flush_ascii()
            tokens.append(ch)
        elif _ASCII_WORD.match(ch):
            ascii_buf += ch
        else:
            # 空白与标点：结束当前 ASCII 词，本组收尾
            _flush_ascii()
            if tokens:
                groups.append(tokens)
                tokens = []
    _flush_ascii()
    if tokens:
        groups.append(tokens)
    return groups


def match_query(q: str) -> str | None:
    """构造 FTS5 MATCH 表达式；空查询返回 None。

    "react 性能优化" -> '"react" AND "性 能 优 化"'
    """
    groups = [g for g in _tokenize_groups(q) if g]
    if not groups:
        return None
    return " AND ".join('"' + " ".join(g) + '"' for g in groups)


def normalize_for_storage(value: str) -> str:
    """入库文本归一化：CJK 字符间补空格，ASCII 词保完整、转小写。"""
    groups = _tokenize_groups(value)
    return " ".join(" ".join(g) for g in groups)


async def sync_article_fts(
    session: AsyncSession,
    *,
    article_id: str,
    title: str,
    content: str,
    tags: list[str],
) -> None:
    """全量替换某文章的 FTS 行（与文章写库同一事务调用）。"""
    await session.execute(
        text("DELETE FROM articles_fts WHERE article_id = :aid"),
        {"aid": article_id},
    )
    await session.execute(
        text(
            "INSERT INTO articles_fts(article_id, title, content, tags) "
            "VALUES (:aid, :title, :content, :tags)"
        ),
        {
            "aid": article_id,
            "title": normalize_for_storage(title),
            "content": normalize_for_storage(content),
            "tags": normalize_for_storage(" ".join(tags)),
        },
    )


async def remove_article_fts(session: AsyncSession, article_id: str) -> None:
    await session.execute(
        text("DELETE FROM articles_fts WHERE article_id = :aid"),
        {"aid": article_id},
    )


async def search_article_ids(
    session: AsyncSession, q: str, *, limit: int = 50
) -> list[tuple[str, float]]:
    """返回按相关性排序的 (article_id, rank)。FTS5 rank 越小越相关。"""
    expr = match_query(q)
    if not expr:
        return []
    result = await session.execute(
        text(
            "SELECT article_id, rank FROM articles_fts "
            "WHERE articles_fts MATCH :expr "
            "ORDER BY rank LIMIT :limit"
        ),
        {"expr": expr, "limit": limit},
    )
    return [(row[0], float(row[1])) for row in result.fetchall()]


async def fts_available(session: AsyncSession) -> bool:
    try:
        await session.execute(text("SELECT 1 FROM articles_fts LIMIT 1"))
        return True
    except Exception:  # noqa: BLE001
        return False


def _fts_ddl() -> str:
    return (
        "CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5("
        "article_id UNINDEXED, title, content, tags, tokenize='unicode61')"
    )


def fts_ddl_params() -> dict[str, Any]:
    return {"ddl": _fts_ddl()}
