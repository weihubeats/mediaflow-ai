"""ThreadComposer：将长文按语义段落拆分为 X/Twitter 推文串。

设计目标：
- 按语义段落/句子拆分，尽量保持句子完整，不简单按字符截断；
- 单句过长时先按子句、再按词元（URL/Emoji 保持原子）拆分；
- 每条推文计算 X 加权长度（中文/全角 2、URL 23、Emoji 簇 2）；
- 支持自定义第一条推文、结尾引导、编号；
- 每条推文保留来源文章、段落索引与来源类型，供后续编辑、排序与发布追踪。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from mediaflow.core.errors import ValidationError
from mediaflow.publishers.formatting import (
    _is_cjk_wide,
    _is_emoji_codepoint,
    _is_regional_indicator,
    _is_skin_tone,
    _is_tag_char,
    inline_text,
    parse_markdown,
    twitter_weighted_length,
)

DEFAULT_MAX_LENGTH = 280
MAX_THREAD_TWEETS = 100
_SENTENCE_END = "。！？!?；;"
_CLAUSE_END = "，,、：:"
_CLOSERS = "”’\"'）)】」』》>"
_EMOJI_ZWJ = "\u200d"
_EMOJI_VS16 = "\ufe0f"
_EMOJI_VS15 = "\ufe0e"


@dataclass
class _Piece:
    text: str
    paragraph_index: int | None
    block_kind: str
    origin: str
    split_level: str
    paragraph_indices: list[int] = field(default_factory=list)
    block_kinds: list[str] = field(default_factory=list)
    origins: list[str] = field(default_factory=list)
    split_levels: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.paragraph_indices and self.paragraph_index is not None:
            self.paragraph_indices = [self.paragraph_index]
        if not self.block_kinds and self.block_kind:
            self.block_kinds = [self.block_kind]
        if not self.origins and self.origin:
            self.origins = [self.origin]
        if not self.split_levels and self.split_level:
            self.split_levels = [self.split_level]


def _is_cjk_char(char: str) -> bool:
    return bool(char) and _is_cjk_wide(ord(char))


def _consume_emoji_cluster(text: str, start: int) -> int:
    """从 start 开始消费一个 Emoji 簇（含肤色/ZWJ/国旗/标签序列），返回结束下标。"""
    length = len(text)
    char = text[start]
    code = ord(char)
    if char in "#*0123456789":
        cursor = start + 1
        if cursor < length and text[cursor] == _EMOJI_VS16:
            cursor += 1
        if cursor < length and text[cursor] == "\u20e3":
            return cursor + 1
        return start + 1
    if _is_regional_indicator(code):
        cursor = start + 1
        if cursor < length and _is_regional_indicator(ord(text[cursor])):
            cursor += 1
        return cursor
    if not _is_emoji_codepoint(code):
        return start + 1
    cursor = start + 1
    while cursor < length:
        nxt = text[cursor]
        nxt_code = ord(nxt)
        if nxt in (_EMOJI_VS16, _EMOJI_VS15) or _is_skin_tone(nxt_code) or _is_tag_char(nxt_code):
            cursor += 1
        elif (
            nxt == _EMOJI_ZWJ
            and cursor + 1 < length
            and (
                _is_emoji_codepoint(ord(text[cursor + 1]))
                or _is_regional_indicator(ord(text[cursor + 1]))
                or text[cursor + 1] in "#*0123456789"
            )
        ):
            cursor += 2
        else:
            break
    return cursor


def _skip_url(text: str, start: int) -> int:
    """跳过 URL，避免把 URL 中的 . / ? 等当句子边界。"""
    cursor = start
    length = len(text)
    while cursor < length and not text[cursor].isspace() and text[cursor] not in "，。！？、；：":
        cursor += 1
    return cursor


def _is_url_start(text: str, index: int) -> bool:
    return text.startswith("http://", index) or text.startswith("https://", index)


def split_sentences(text: str) -> list[str]:
    """中英文混合句子切分：保留句末标点，URL 与小数/版本号不被误切。"""
    value = (text or "").strip()
    if not value:
        return []
    sentences: list[str] = []
    start = 0
    index = 0
    length = len(value)
    while index < length:
        char = value[index]
        if _is_url_start(value, index):
            index = _skip_url(value, index)
            continue
        boundary = False
        if char in _SENTENCE_END:
            boundary = True
        elif char == ".":
            prev = value[index - 1] if index > 0 else ""
            nxt = value[index + 1] if index + 1 < length else ""
            if not (prev.isdigit() and nxt.isdigit()):
                if nxt == "" or nxt.isspace() or nxt in _CLOSERS or _is_cjk_char(nxt):
                    boundary = True
        if boundary:
            cursor = index + 1
            while cursor < length and (
                value[cursor] in _SENTENCE_END or value[cursor] == "." or value[cursor] in _CLOSERS
            ):
                cursor += 1
            piece = value[start:cursor].strip()
            if piece:
                sentences.append(piece)
            start = cursor
            index = cursor
            continue
        index += 1
    tail = value[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def _split_clauses(text: str) -> list[str]:
    """按子句标点拆分长句；URL 内标点不切。"""
    value = (text or "").strip()
    if not value:
        return []
    clauses: list[str] = []
    start = 0
    index = 0
    length = len(value)
    while index < length:
        if _is_url_start(value, index):
            index = _skip_url(value, index)
            continue
        if value[index] in _CLAUSE_END:
            cursor = index + 1
            while cursor < length and value[cursor] in _CLAUSE_END:
                cursor += 1
            piece = value[start:cursor].strip()
            if piece:
                clauses.append(piece)
            start = cursor
            index = cursor
            continue
        index += 1
    tail = value[start:].strip()
    if tail:
        clauses.append(tail)
    return clauses or [value]


def _tokenize(text: str) -> list[tuple[str, bool]]:
    """拆成词元：URL/Emoji 簇为原子，CJK 单字成元，拉丁词/数字/标点成词；保留前置空格标记。"""
    tokens: list[tuple[str, bool]] = []
    index = 0
    length = len(text)
    pending_space = False
    while index < length:
        char = text[index]
        if char.isspace():
            pending_space = True
            index += 1
            continue
        if _is_url_start(text, index):
            cursor = _skip_url(text, index)
            tokens.append((text[index:cursor], pending_space))
            pending_space = False
            index = cursor
            continue
        code = ord(char)
        if (
            char in "#*0123456789"
            and index + 1 < length
            and (text[index + 1] == _EMOJI_VS16 or text[index + 1] == "\u20e3")
        ) or _is_emoji_codepoint(code) or _is_regional_indicator(code):
            cursor = _consume_emoji_cluster(text, index)
            tokens.append((text[index:cursor], pending_space))
            pending_space = False
            index = cursor
            continue
        if _is_cjk_wide(code):
            tokens.append((char, pending_space))
            pending_space = False
            index += 1
            continue
        cursor = index
        while cursor < length:
            nxt = text[cursor]
            if nxt.isspace() or _is_cjk_wide(ord(nxt)) or _is_emoji_codepoint(ord(nxt)):
                break
            if _is_regional_indicator(ord(nxt)) or _is_url_start(text, cursor):
                break
            cursor += 1
        if cursor == index:
            cursor = index + 1
        tokens.append((text[index:cursor], pending_space))
        pending_space = False
        index = cursor
    return tokens


def _join_tokens(tokens: list[tuple[str, bool]]) -> str:
    parts: list[str] = []
    for index, (token, space_before) in enumerate(tokens):
        if index > 0 and space_before:
            parts.append(" ")
        parts.append(token)
    return "".join(parts)


def _hard_split(text: str, max_length: int) -> list[str]:
    """极端情况（单个超长词元）按字符切分，尽量不拆开 Emoji 簇。"""
    chunks: list[str] = []
    current = ""
    index = 0
    length = len(text)
    while index < length:
        cursor = _consume_emoji_cluster(text, index)
        if cursor <= index:
            cursor = index + 1
        unit = text[index:cursor]
        candidate = current + unit
        if current and twitter_weighted_length(candidate) > max_length:
            chunks.append(current)
            current = unit
        else:
            current = candidate
        index = cursor
    if current:
        chunks.append(current)
    return chunks or [text]


def _split_long_clause(text: str, max_length: int) -> list[str]:
    tokens = _tokenize(text)
    chunks: list[str] = []
    current: list[tuple[str, bool]] = []
    for token in tokens:
        candidate = _join_tokens([*current, token])
        if current and twitter_weighted_length(candidate) > max_length:
            chunks.append(_join_tokens(current))
            current = [(token[0], False)]
        else:
            current.append(token)
    if current:
        chunks.append(_join_tokens(current))
    final: list[str] = []
    for chunk in chunks:
        if twitter_weighted_length(chunk) <= max_length:
            final.append(chunk)
        else:
            final.extend(_hard_split(chunk, max_length))
    return final


def _join_sentences(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    if left[-1] in "。！？；，、：":
        return left + right
    if left[-1] in ".!?;,":
        return left + " " + right
    if _is_cjk_wide(ord(left[-1])) and _is_cjk_wide(ord(right[0])):
        return left + right
    return left + " " + right


def _split_text_to_fit(text: str, max_length: int) -> list[tuple[str, str]]:
    """将一段文本拆成不超过 max_length 的片段，返回 (片段, 拆分级别)。"""
    if twitter_weighted_length(text) <= max_length:
        return [(text, "sentence")]
    clauses = _split_clauses(text)
    packed: list[tuple[str, str]] = []
    current = ""
    for clause in clauses:
        candidate = _join_sentences(current, clause)
        if current and twitter_weighted_length(candidate) > max_length:
            packed.append((current, "clause"))
            current = clause
        else:
            current = candidate
    if current:
        packed.append((current, "clause"))
    final: list[tuple[str, str]] = []
    for chunk, level in packed:
        if twitter_weighted_length(chunk) <= max_length:
            final.append((chunk, level))
        else:
            for sub in _split_long_clause(chunk, max_length):
                final.append((sub, "token"))
    return final


def _build_article_pieces(
    title: str,
    markdown: str,
    *,
    max_length: int,
    include_title: bool,
) -> tuple[list[_Piece], int]:
    """把文章拆成语义片段，返回 (片段列表, 段落总数)。"""
    pieces: list[_Piece] = []
    if include_title and title.strip():
        title_text = inline_text(title).strip()
        for sentence in split_sentences(title_text) or [title_text]:
            for chunk, level in _split_text_to_fit(sentence, max_length):
                pieces.append(_Piece(chunk, None, "title", "title", level))

    parsed = parse_markdown(markdown or "")
    paragraph_count = 0
    for block in parsed.blocks:
        if block.kind in ("image", "hr"):
            continue
        paragraph_index = paragraph_count
        paragraph_count += 1
        units: list[tuple[str, str]] = []
        if block.kind == "heading":
            text = inline_text(block.text).strip()
            if text:
                units.append((text, "heading"))
        elif block.kind == "paragraph":
            text = re.sub(r"\s*\n\s*", " ", inline_text(block.text)).strip()
            if text:
                units.append((text, "paragraph"))
        elif block.kind == "list":
            for idx, item in enumerate(block.items, start=1):
                text = inline_text(item).strip()
                if text:
                    prefix = f"{idx}. " if block.ordered else "• "
                    units.append((prefix + text, "list"))
        elif block.kind == "quote":
            inner = parse_markdown(block.text)
            inner_text = " ".join(
                inline_text(sub.text).strip() for sub in inner.blocks if sub.text and sub.text.strip()
            )
            inner_text = re.sub(r"\s+", " ", inner_text).strip()
            if inner_text:
                units.append((f"“{inner_text}”", "quote"))
        elif block.kind == "code":
            for line in block.text.splitlines():
                line = line.rstrip()
                if line.strip():
                    units.append((line.strip(), "code"))
        elif block.kind == "table":
            for row in block.rows:
                line = " | ".join(inline_text(cell).strip() for cell in row)
                if line.strip():
                    units.append((line.strip(), "table"))

        for text, kind in units:
            if kind == "code":
                if twitter_weighted_length(text) <= max_length:
                    pieces.append(_Piece(text, paragraph_index, kind, "article", "line"))
                else:
                    for sub in _split_long_clause(text, max_length):
                        pieces.append(_Piece(sub, paragraph_index, kind, "article", "token"))
                continue
            sentences = split_sentences(text) or [text]
            for sentence in sentences:
                for chunk, level in _split_text_to_fit(sentence, max_length):
                    pieces.append(_Piece(chunk, paragraph_index, kind, "article", level))
    return pieces, paragraph_count


def _separator(current_text: str, last_paragraph: int | None, last_kind: str, piece: _Piece) -> str:
    if last_kind == "code" or piece.block_kind == "code":
        return "\n"
    if last_kind == "list" and piece.block_kind == "list":
        return "\n"
    if (
        last_paragraph is not None
        and last_paragraph == piece.paragraph_index
        and last_kind == piece.block_kind
    ):
        if piece.block_kind in ("heading", "table"):
            return "\n"
        joined = _join_sentences(current_text, piece.text)
        return joined[len(current_text) : len(joined) - len(piece.text)]
    return "\n\n"


def _merge_metadata(target: _Piece, piece: _Piece) -> None:
    for attr in ("paragraph_indices", "block_kinds", "origins", "split_levels"):
        values = getattr(target, attr)
        for item in getattr(piece, attr):
            if item not in values:
                values.append(item)


def _source_for(
    *,
    article_id: str,
    article_version_no: int,
    paragraphs: list[int],
    origins: list[str],
    block_kinds: list[str],
    split_levels: list[str],
) -> dict[str, Any]:
    return {
        "article_id": article_id,
        "article_version_no": article_version_no,
        "paragraph_indices": sorted({int(p) for p in paragraphs}),
        "origins": origins or ["article"],
        "block_kinds": block_kinds,
        "split_levels": split_levels,
    }


class ThreadComposer:
    """确定性推文串拆分器（不调用外部服务，不截断丢弃正文）。"""

    def __init__(self, max_length: int = DEFAULT_MAX_LENGTH):
        self.max_length = int(max_length or DEFAULT_MAX_LENGTH)

    def compose(
        self,
        *,
        article_id: str,
        title: str,
        markdown: str,
        article_version_no: int = 0,
        first_tweet: str = "",
        ending: str = "",
        numbering: bool = False,
        include_title: bool | None = None,
    ) -> dict[str, Any]:
        max_length = self.max_length
        errors: list[str] = []
        warnings: list[str] = []
        first_clean = (first_tweet or "").strip()
        ending_clean = (ending or "").strip()
        if first_clean and twitter_weighted_length(first_clean) > max_length:
            errors.append(
                f"自定义第一条推文超过 X 长度限制（加权 {twitter_weighted_length(first_clean)}/{max_length}）"
            )
        if ending_clean and twitter_weighted_length(ending_clean) > max_length:
            errors.append(
                f"结尾引导超过 X 长度限制（加权 {twitter_weighted_length(ending_clean)}/{max_length}）"
            )
        if include_title is None:
            include_title = not bool(first_clean)

        reserve = twitter_weighted_length(" 100/100") if numbering else 0
        pack_limit = max(1, max_length - reserve)
        pieces, paragraph_count = _build_article_pieces(
            title, markdown, max_length=pack_limit, include_title=include_title
        )

        body_tweets: list[dict[str, Any]] = []
        current: _Piece | None = None
        current_last_paragraph: int | None = None
        current_last_kind = ""

        def flush() -> None:
            nonlocal current, current_last_paragraph, current_last_kind
            if current is None:
                return
            body_tweets.append(
                {
                    "text": current.text,
                    "weighted_length": twitter_weighted_length(current.text),
                    "max_length": max_length,
                    "source": _source_for(
                        article_id=article_id,
                        article_version_no=article_version_no,
                        paragraphs=current.paragraph_indices,
                        origins=current.origins,
                        block_kinds=current.block_kinds,
                        split_levels=current.split_levels,
                    ),
                }
            )
            current = None
            current_last_paragraph = None
            current_last_kind = ""

        def start(piece: _Piece) -> None:
            nonlocal current, current_last_paragraph, current_last_kind
            current = _Piece(
                piece.text,
                piece.paragraph_index,
                piece.block_kind,
                piece.origin,
                piece.split_level,
            )
            current_last_paragraph = piece.paragraph_index
            current_last_kind = piece.block_kind

        for piece in pieces:
            if current is None:
                start(piece)
                continue
            separator = _separator(
                current.text, current_last_paragraph, current_last_kind, piece
            )
            candidate = current.text + separator + piece.text
            if twitter_weighted_length(candidate) <= pack_limit:
                current.text = candidate
                _merge_metadata(current, piece)
                current_last_paragraph = piece.paragraph_index
                current_last_kind = piece.block_kind
            else:
                flush()
                start(piece)
        flush()

        tweets: list[dict[str, Any]] = []
        if first_clean:
            tweets.append(
                {
                    "text": first_clean,
                    "weighted_length": twitter_weighted_length(first_clean),
                    "max_length": max_length,
                    "source": _source_for(
                        article_id=article_id,
                        article_version_no=article_version_no,
                        paragraphs=[],
                        origins=["custom_first"],
                        block_kinds=[],
                        split_levels=["manual"],
                    ),
                }
            )
        tweets.extend(body_tweets)
        if ending_clean:
            tweets.append(
                {
                    "text": ending_clean,
                    "weighted_length": twitter_weighted_length(ending_clean),
                    "max_length": max_length,
                    "source": _source_for(
                        article_id=article_id,
                        article_version_no=article_version_no,
                        paragraphs=[],
                        origins=["ending"],
                        block_kinds=[],
                        split_levels=["manual"],
                    ),
                }
            )

        if not tweets:
            errors.append("文章正文为空，无法拆分推文串")

        if numbering and tweets:
            total = len(tweets)
            for index, tweet in enumerate(tweets, start=1):
                tweet["text"] = f"{tweet['text']} {index}/{total}"
                tweet["weighted_length"] = twitter_weighted_length(tweet["text"])

        if len(tweets) > MAX_THREAD_TWEETS:
            errors.append(
                f"拆分后共 {len(tweets)} 条推文，超过单次推文串上限 {MAX_THREAD_TWEETS} 条；请精简内容或分次发布"
            )

        for index, tweet in enumerate(tweets):
            tweet["index"] = index
            tweet["position"] = index
            tweet["exceeds"] = tweet["weighted_length"] > max_length
            if tweet["exceeds"]:
                errors.append(
                    f"第 {index + 1} 条推文超过 X 长度限制（加权 {tweet['weighted_length']}/{max_length}）"
                )

        split_stats = {"sentence": 0, "clause": 0, "token": 0, "line": 0, "manual": 0}
        for tweet in tweets:
            for level in tweet["source"].get("split_levels", []):
                split_stats[level] = split_stats.get(level, 0) + 1
        if split_stats["clause"] or split_stats["token"]:
            warnings.append(
                f"有 {split_stats['clause'] + split_stats['token']} 条推文因单句超过长度限制，"
                "已优先按子句/词元拆分（未截断丢弃正文）"
            )
        if len(tweets) > 1:
            warnings.append(f"已按语义拆分为 {len(tweets)} 条推文，将以回复链（Thread）形式逐条发布")
        if not first_clean and include_title:
            warnings.append("第一条推文会自动包含文章标题；可填写「自定义第一条推文」覆盖")
        if numbering:
            warnings.append("已开启推文编号（1/N）")

        return {
            "article_id": article_id,
            "article_title": title,
            "article_version_no": article_version_no,
            "platform": "twitter",
            "mode": "single" if len(tweets) <= 1 else "thread",
            "max_length": max_length,
            "length_unit": "weighted",
            "tweets": tweets,
            "tweet_count": len(tweets),
            "total_weighted_length": sum(t["weighted_length"] for t in tweets),
            "paragraph_count": paragraph_count,
            "split_stats": split_stats,
            "truncated": False,
            "long_form_supported": False,
            "warnings": warnings,
            "errors": errors,
            "options": {
                "first_tweet": first_clean,
                "ending": ending_clean,
                "numbering": bool(numbering),
                "include_title": bool(include_title),
            },
        }


def validate_thread_tweets(
    raw_tweets: Any,
    *,
    article_id: str,
    article_version_no: int,
    max_length: int = DEFAULT_MAX_LENGTH,
) -> list[dict[str, Any]]:
    """校验用户编辑/重排后的推文列表，并规范化来源关联。"""
    if not isinstance(raw_tweets, list) or not raw_tweets:
        raise ValidationError("推文列表不能为空")
    if len(raw_tweets) > MAX_THREAD_TWEETS:
        raise ValidationError(f"推文数量超过上限 {MAX_THREAD_TWEETS} 条")
    normalized: list[dict[str, Any]] = []
    errors: list[str] = []
    for position, item in enumerate(raw_tweets):
        if isinstance(item, str):
            text = item.strip()
            raw_source: dict[str, Any] = {}
        elif isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            raw_source = item.get("source") if isinstance(item.get("source"), dict) else {}
        else:
            errors.append(f"第 {position + 1} 条推文格式不正确")
            continue
        if not text:
            errors.append(f"第 {position + 1} 条推文内容为空")
            continue
        weighted = twitter_weighted_length(text)
        if weighted > max_length:
            errors.append(
                f"第 {position + 1} 条推文超过 X 长度限制（加权 {weighted}/{max_length}）"
            )
        paragraphs: list[int] = []
        for value in raw_source.get("paragraph_indices") or []:
            try:
                paragraphs.append(int(value))
            except (TypeError, ValueError):
                continue
        origins = [str(origin) for origin in (raw_source.get("origins") or []) if str(origin)]
        if not origins:
            origins = ["manual"]
        block_kinds = [str(kind) for kind in (raw_source.get("block_kinds") or []) if str(kind)]
        split_levels = [str(level) for level in (raw_source.get("split_levels") or []) if str(level)]
        if not split_levels:
            split_levels = ["manual"]
        normalized.append(
            {
                "position": position,
                "text": text,
                "weighted_length": weighted,
                "max_length": max_length,
                "source": _source_for(
                    article_id=article_id,
                    article_version_no=article_version_no,
                    paragraphs=paragraphs,
                    origins=origins,
                    block_kinds=block_kinds,
                    split_levels=split_levels,
                ),
            }
        )
    if errors:
        raise ValidationError("；".join(errors))
    return normalized
