"""确定性指令解析：把自由文本指令拆成意图、结构化素材与参考范文。

设计原则：
- 先确定性提取 @long-text / <long_text_quote> / URL，不靠模型猜素材；
- 原文完整保留，不做摘要式截断；
- URL 按域名分角色，公众号文章链接只作为风格范文而非事实来源；
- 解析失败或没有特殊标记时降级为整段文本，保证自由粘贴也能用。
"""

from __future__ import annotations

import re
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field

_LONG_TEXT_QUOTE_RE = re.compile(r"<long_text_quote>([\s\S]*?)</long_text_quote>", re.IGNORECASE)
_AT_LONG_TEXT_RE = re.compile(r'@long-text\s*:\s*"((?:\\.|[^"\\])*)"', re.IGNORECASE)
_URL_RE = re.compile(
    r"https?://[^\s<>\"'\)\]）】\u4e00-\u9fff，。；：！？、“”‘’]+", re.IGNORECASE
)
_TITLE_COUNT_RE = re.compile(r"(\d+|[三四五六七八])\s*个(?:吸引人的)?标题")
_CN_NUMBERS = {"三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8}
_URL_TRAILING = ".,;:!?，。；：！？、"

MaterialKind = Literal["text", "url"]
MaterialRole = Literal["primary", "reaction", "fact", "quote"]


class BriefMaterial(BaseModel):
    kind: MaterialKind
    role: MaterialRole = "primary"
    content: str = ""
    url: str = ""
    label: str = ""
    context_hint: str = ""


class BriefStyleReference(BaseModel):
    url: str = ""
    title: str = ""
    content: str = ""


class BriefIntent(BaseModel):
    platform: str = "wechat"
    article_type: str = "news_commentary"
    title_count: int = 5
    title_count_explicit: bool = False
    deliverables: list[str] = Field(
        default_factory=lambda: ["article", "titles", "copyable_html"]
    )
    goal_text: str = ""


class ParsedBrief(BaseModel):
    intent: BriefIntent = Field(default_factory=BriefIntent)
    materials: list[BriefMaterial] = Field(default_factory=list)
    style_reference: BriefStyleReference | None = None
    warnings: list[str] = Field(default_factory=list)


def _clean_url(raw: str) -> str:
    url = raw.strip().rstrip(_URL_TRAILING)
    return url


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _classify_url(url: str) -> tuple[str, str]:
    """返回 (role, label)：公众号链接单独归为风格范文。"""
    host = _host(url)
    if host == "mp.weixin.qq.com":
        return "style", "公众号参考范文"
    if host == "github.com" or host.endswith(".github.com"):
        return "fact", "GitHub 仓库"
    if host in ("twitter.com", "x.com", "mobile.twitter.com", "m.twitter.com"):
        return "quote", "社交平台引用"
    if host.endswith("anthropic.com"):
        return "fact", "官方公告"
    return "fact", "外部网页"


def _context_hint(source: str, start: int, end: int, radius: int = 120) -> str:
    return source[max(0, start - radius) : min(len(source), end + radius)].strip()


def _attributed_label(text: str) -> str:
    names: list[str] = []
    for name in ("Sam McCandlish", "马斯克", "Musk", "Elon Musk"):
        if name in text:
            display = "马斯克" if name in ("马斯克", "Musk", "Elon Musk") else name
            if display not in names:
                names.append(display)
    if "推特" in text or "twitter" in text.lower():
        names.append("推文")
    if "评论" in text:
        names.append("评论")
    return " / ".join(names) if names else "指令原文素材"


def _extract_title_count(text: str) -> tuple[int, bool]:
    match = _TITLE_COUNT_RE.search(text)
    if match:
        raw = match.group(1)
        try:
            count = int(raw) if raw.isdigit() else _CN_NUMBERS.get(raw, 5)
            return max(3, min(8, count)), True
        except ValueError:
            pass
    return 5, False


def parse_brief(raw_instruction: str) -> ParsedBrief:
    """把用户原始指令解析为强类型 Brief。纯函数，无 IO。"""
    source = (raw_instruction or "").strip()
    if not source:
        return ParsedBrief(warnings=["指令内容为空，请粘贴素材或说明"])

    quote_blocks: list[str] = []
    shell = source
    for pattern in (_LONG_TEXT_QUOTE_RE, _AT_LONG_TEXT_RE):
        matches = list(pattern.finditer(shell))
        for match in matches:
            text = match.group(1)
            if pattern is _AT_LONG_TEXT_RE:
                text = text.replace('\\"', '"').replace("\\\\", "\\")
            text = text.strip()
            if text and text not in quote_blocks:
                quote_blocks.append(text)
        shell = pattern.sub(" ", shell)

    # 若两个标记包的是同一段内容，只保留一份；否则按长度降序去重子串
    unique_blocks: list[str] = []
    for block in sorted(quote_blocks, key=len, reverse=True):
        if any(block in kept for kept in unique_blocks):
            continue
        unique_blocks.append(block)
    quote_text = "\n\n".join(unique_blocks).strip()

    goal_text = re.sub(r"\s+", " ", shell).strip()
    search_text = quote_text if quote_text else source
    warnings: list[str] = []

    # URL 提取与分类（避免重复）
    seen_urls: set[str] = set()
    url_items: list[tuple[str, str, str, str]] = []
    for match in _URL_RE.finditer(search_text):
        url = _clean_url(match.group(0))
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        role, label = _classify_url(url)
        url_items.append((url, role, label, _context_hint(search_text, match.start(), match.end())))

    style_ref: BriefStyleReference | None = None
    materials: list[BriefMaterial] = []
    if quote_text:
        materials.append(
            BriefMaterial(
                kind="text",
                role="primary",
                content=quote_text,
                label=_attributed_label(quote_text),
            )
        )
    elif goal_text:
        materials.append(
            BriefMaterial(kind="text", role="primary", content=source, label="指令原文素材")
        )

    for url, role, label, hint in url_items:
        if role == "style":
            if style_ref is None:
                style_ref = BriefStyleReference(url=url, title=label)
            continue
        materials.append(
            BriefMaterial(
                kind="url",
                role="fact" if role == "fact" else "quote",
                url=url,
                label=label,
                context_hint=hint,
            )
        )

    if not materials:
        warnings.append("没有识别到可用素材，请粘贴原文或链接")

    title_count, title_count_explicit = _extract_title_count(source)
    intent = BriefIntent(
        platform="wechat",
        article_type="news_commentary",
        title_count=title_count,
        title_count_explicit=title_count_explicit,
        goal_text=goal_text[:1500],
    )
    return ParsedBrief(
        intent=intent,
        materials=materials,
        style_reference=style_ref,
        warnings=warnings,
    )
