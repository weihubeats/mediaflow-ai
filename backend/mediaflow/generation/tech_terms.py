"""动态收集文章专有名词并统一包裹正文中的英文专业术语。

标题按公众号排版习惯保持裸名，只在正文段落/表格/列表中把项目名、竞品名、
技术栈、命令与标识符包成行内代码。
"""

from __future__ import annotations

import re
from typing import Any

from mediaflow.markdown.normalizer import (
    _TECH_TERMS,
    _TERM_STOPWORDS,
    wrap_tech_terms,
)

_PROPER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_`])[A-Z][A-Za-z0-9]*(?:[ -][A-Z][A-Za-z0-9]*)*(?![A-Za-z0-9_`])"
)
_REPO_SLUG_RE = re.compile(
    r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", re.IGNORECASE
)
_PLAIN_SLUG_RE = re.compile(r"(?<![A-Za-z0-9_/`])([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")


def _valid_term(term: str) -> bool:
    if len(term) < 2 or term in _TERM_STOPWORDS:
        return False
    if not term[0].isascii() or not term[0].isalpha():
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]*", term))


def collect_terms_from_texts(texts: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """从标题、主题、标题候选、来源标题与仓库名中提取专有名词词表。"""
    found: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        term = term.strip(" ._-")
        if not _valid_term(term) or term in seen:
            return
        seen.add(term)
        found.append(term)

    for text in texts:
        if not text or not isinstance(text, str):
            continue
        for match in _PROPER_TOKEN_RE.findall(text):
            add(match)
        for _owner, repo in _REPO_SLUG_RE.findall(text):
            add(repo.rsplit(".", 1)[0])
        for owner, repo in _PLAIN_SLUG_RE.findall(text):
            # 全小写仓库名/项目名只在 slug 中按整体收录，避免误收普通英文词
            if len(repo) >= 3 and repo.islower():
                add(owner)
                add(repo)
    return tuple(found)


def collect_tech_terms(state: Any) -> tuple[str, ...]:
    """从当前生成任务上下文收集本文章专属词表，合并通用技术词表由 wrap_tech_terms 使用。"""
    texts: list[str] = []
    config = getattr(state, "task_config", None)
    for attr in ("topic", "manual_text", "custom_instruction"):
        value = getattr(config, attr, "") if config is not None else ""
        if value:
            texts.append(str(value))

    source_collection = getattr(state, "source_collection", None)
    for source in getattr(source_collection, "sources", []) or []:
        for attr in ("title", "url"):
            value = getattr(source, attr, "") or ""
            if value:
                texts.append(str(value))

    for attr in ("title_set", "revision_report", "article_outline"):
        artifact = getattr(state, attr, None)
        if artifact is None:
            continue
        for field in ("title", "working_title", "candidates"):
            value = getattr(artifact, field, None)
            if isinstance(value, str):
                texts.append(value)
            elif isinstance(value, list):
                for item in value:
                    label = getattr(item, "title", None) or (
                        item.get("title") if isinstance(item, dict) else None
                    )
                    if label:
                        texts.append(str(label))

    evidence = getattr(state, "evidence_store", None)
    for item in getattr(evidence, "items", []) or []:
        for attr in ("title", "claim"):
            value = getattr(item, attr, "") or ""
            if value:
                texts.append(str(value)[:160])

    dynamic = collect_terms_from_texts(texts)
    return tuple(dict.fromkeys((*_TECH_TERMS, *dynamic)))


def wrap_document_terms(text: str, *, terms: tuple[str, ...] = ()) -> str:
    """正文统一术语包裹：跳过标题、图片行与代码块，保证标题不带反引号。"""
    combined = tuple(dict.fromkeys((*_TECH_TERMS, *terms)))
    lines: list[str] = []
    in_fence = False
    for line in (text or "").split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            lines.append(line)
            continue
        if in_fence or stripped.startswith("#") or stripped.startswith("!["):
            lines.append(line)
            continue
        lines.append(wrap_tech_terms(line, terms=combined))
    return "\n".join(lines)
