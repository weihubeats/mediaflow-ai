"""内部事实 ID（fact-1 / fact_13）隔离：检测、定向清理与快照屏蔽。

内部 fact ID 只用于 Pipeline 证据追踪，绝不能出现在面向读者的最终正文中。
本模块提供确定性扫描与定向清理：

- 只清理 ``fact-数字`` / ``fact_数字`` / ``fact #数字`` 这类内部标识；
- 不触碰正常数字、版本号（169MB、v2.3.1、42%）与普通括号文本；
- 代码围栏、行内代码与 URL 内的内容保持原样（避免破坏代码/链接）；
- 清理时连同包裹它的括号/引用括注（如 ``（fact-1）`` / ``【见 fact-13】``）与
  相邻顿号、逗号分隔符一起移除，避免留下空括号与孤立标点。
"""

from __future__ import annotations

import re

_FACT_TOKEN = r"fact[-_]\d+|fact\s*#\s*\d+"
INTERNAL_FACT_ID_RE = re.compile(
    rf"(?<![A-Za-z0-9_])(?:{_FACT_TOKEN})(?![A-Za-z0-9_])", re.IGNORECASE
)

# 受保护片段：围栏代码块、行内代码、URL。
_PROTECTED_RE = re.compile(r"(```[\s\S]*?```|`[^`\n]*`|https?://[^\s)>\]\"']+)")

_PREFIX = r"(?:见|参见|详见|参考|证据|事实|来源|数据来源|依据|引用|对应|来自)?\s*[:：]?\s*"
_SEP = r"\s*(?:[、,，/]|和|与|及|and)\s*"
_BRACKET_GROUP_RE = re.compile(
    rf"[（(【\[〔]\s*{_PREFIX}(?:{_FACT_TOKEN})"
    rf"(?:(?:{_SEP}){_PREFIX}(?:{_FACT_TOKEN}))*\s*[）)】\]〔]",
    re.IGNORECASE,
)
# 未包裹的 token，连同前置分隔符、引用前缀与连续列举一起移除。
_BARE_GROUP_RE = re.compile(
    rf"(?:\s*{_SEP})?(?:{_PREFIX})?(?:{_FACT_TOKEN})(?:(?:\s*{_SEP})(?:{_FACT_TOKEN}))*",
    re.IGNORECASE,
)


def _iter_segments(text: str):
    """把文本拆成 (是否受保护, 片段) 序列，受保护片段不做清理。"""
    position = 0
    for match in _PROTECTED_RE.finditer(text or ""):
        if match.start() > position:
            yield False, text[position:match.start()]
        yield True, match.group(0)
        position = match.end()
    if position < len(text or ""):
        yield False, text[position:]


def _cleanup_prose(text: str) -> str:
    text = _BRACKET_GROUP_RE.sub("", text)
    text = _BARE_GROUP_RE.sub("", text)
    # 空括号与残留分隔标点
    text = re.sub(r"[（(]\s*[）)]", "", text)
    text = re.sub(r"[【\[]\s*[】\]]", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\s+([，。；：！？、])", r"\1", text)
    text = re.sub(r"([，、；：])(?=[，。；：！？、])", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text


def find_internal_fact_ids(text: str) -> list[str]:
    """扫描正文（不含代码/URL）中的内部 fact ID，按出现顺序去重返回。"""
    found: list[str] = []
    for protected, segment in _iter_segments(text or ""):
        if protected:
            continue
        for match in INTERNAL_FACT_ID_RE.finditer(segment):
            token = match.group(0).strip()
            if token and token not in found:
                found.append(token)
    return found


def strip_internal_fact_ids(text: str) -> dict:
    """定向清理内部 fact ID；返回清理后的正文与清理记录。

    ``removed`` 记录被移除的 token，``changed`` 表示内容是否变化；
    ``normal_numbers_preserved`` 仅用于审计说明，不影响正文。
    """
    raw = str(text or "")
    removed = find_internal_fact_ids(raw)
    if not removed:
        return {"content": raw, "changed": False, "removed": []}
    pieces: list[str] = []
    for protected, segment in _iter_segments(raw):
        pieces.append(segment if protected else _cleanup_prose(segment))
    cleaned = "".join(pieces)
    return {
        "content": cleaned,
        "changed": cleaned != raw,
        "removed": removed,
    }
