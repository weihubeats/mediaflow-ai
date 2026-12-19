"""GitHub README 结构化章节解析与内容角色分类。

设计原则：
- 纯确定性解析：代码块/未闭合代码块里的 Markdown 标记绝不识别为标题；
- 只做「识别 + 标注」，不删改原文（SourceDocument 始终保留完整 README）；
- 过滤决策由规则给出并可追溯；AI 提示（ai_hint）只能微调非排除角色，
  不能单独决定把赞助/推广内容排除或纳入事实素材。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

# ---------------------------------------------------------------------------
# 内容角色与相关性
# ---------------------------------------------------------------------------


class ContentRole(StrEnum):
    PROJECT_OVERVIEW = "PROJECT_OVERVIEW"
    FEATURE = "FEATURE"
    ARCHITECTURE = "ARCHITECTURE"
    PERFORMANCE = "PERFORMANCE"
    INSTALLATION = "INSTALLATION"
    DEMO = "DEMO"
    SCREENSHOT = "SCREENSHOT"
    DOCUMENTATION = "DOCUMENTATION"
    COMMUNITY = "COMMUNITY"
    SPONSOR = "SPONSOR"
    PROMOTION = "PROMOTION"
    BADGE = "BADGE"
    AUTHOR_NOTICE = "AUTHOR_NOTICE"
    UNKNOWN = "UNKNOWN"


ROLE_VALUES = tuple(role.value for role in ContentRole)

# 默认技术解读文章不进入正文素材的角色；社区/徽章只标注、不默认丢弃。
DEFAULT_EXCLUDED_ROLES = (ContentRole.SPONSOR.value, ContentRole.PROMOTION.value)

EXCLUSION_REASONS = {
    ContentRole.SPONSOR.value: "赞助章节（SPONSOR）：默认不进入技术解读正文，可在素材中心手动恢复",
    ContentRole.PROMOTION.value: "商业推广内容（PROMOTION）：默认不进入技术解读正文，可在素材中心手动恢复",
}

_ROLE_RELEVANCE = {
    ContentRole.PROJECT_OVERVIEW.value: "high",
    ContentRole.FEATURE.value: "high",
    ContentRole.ARCHITECTURE.value: "high",
    ContentRole.PERFORMANCE.value: "high",
    ContentRole.DEMO.value: "medium",
    ContentRole.SCREENSHOT.value: "medium",
    ContentRole.DOCUMENTATION.value: "medium",
    ContentRole.INSTALLATION.value: "medium",
    ContentRole.COMMUNITY.value: "medium",
    ContentRole.BADGE.value: "low",
    ContentRole.AUTHOR_NOTICE.value: "medium",
    ContentRole.UNKNOWN.value: "low",
}

# ---------------------------------------------------------------------------
# 规则表：标题命中权重高，正文关键词权重低；排除类先看标题再看强信号。
# ---------------------------------------------------------------------------

_HEADING_RULES: dict[str, tuple[str, ...]] = {
    ContentRole.SPONSOR.value: (
        "sponsor", "sponsors", "sponsored", "backers", "backer", "supporters",
        "patreon", "opencollective", "open collective", "buy me a coffee", "ko-fi",
        "赞助", "资助", "打赏", "支持我们", "鸣谢", "捐赠",
    ),
    ContentRole.PROMOTION.value: (
        "promotion", "promo", "commercial", "advertis", "pricing", "affiliate",
        "referral", "商业服务", "商业合作", "推广", "优惠", "返利", "折扣",
        "付费订阅", "限时", "注册送", "advertise",
    ),
    ContentRole.COMMUNITY.value: (
        "community", "communities", "discord", "slack", "telegram", "qq群", "qq 群",
        "微信群", "微信交流", "交流群", "社区", "社群", "二维码", "qr code",
    ),
    ContentRole.BADGE.value: (
        "badges", "badge", "徽章", "star history", "star-history", "contributors",
    ),
    ContentRole.INSTALLATION.value: (
        "install", "installation", "installing", "quick start", "quickstart",
        "getting started", "setup", "安装", "部署", "快速开始", "快速上手", "入门",
    ),
    ContentRole.PERFORMANCE.value: (
        "performance", "benchmark", "benchmarks", "throughput", "latency",
        "性能", "压测", "基准测试", "吞吐", "耗时",
    ),
    ContentRole.ARCHITECTURE.value: (
        "architecture", "architectural", "design", "internal", "structure",
        "架构", "技术架构", "系统设计", "实现原理", "整体结构", "目录结构",
    ),
    ContentRole.FEATURE.value: (
        "feature", "features", "capabilit", "what can", "核心功能", "功能", "特性",
        "亮点", "特色", "能力", "功能一览", "主要功能",
    ),
    ContentRole.DEMO.value: (
        "demo", "playground", "online demo", "示例", "演示", "在线体验", "体验",
    ),
    ContentRole.SCREENSHOT.value: (
        "screenshot", "screenshots", "preview", "gallery", "界面", "截图", "预览",
    ),
    ContentRole.DOCUMENTATION.value: (
        "documentation", "docs", "document", "api reference", "usage", "tutorial",
        "文档", "使用说明", "教程", "接口", "指南",
    ),
    ContentRole.AUTHOR_NOTICE.value: (
        "author", "about the author", "about us", "disclaimer", "credits",
        "acknowledg", "license", "关于作者", "作者介绍", "免责声明", "版权", "许可",
    ),
    ContentRole.PROJECT_OVERVIEW.value: (
        "overview", "introduction", "intro", "about", "what is", "summary",
        "简介", "介绍", "项目介绍", "项目简介", "概述", "是什么", "关于本项目",
    ),
}

# 排除类正文强信号：出现任一 URL 立刻定性；关键词需达到阈值才算。
_STRONG_EXCLUSION_URLS: dict[str, tuple[str, ...]] = {
    ContentRole.SPONSOR.value: (
        "patreon.com", "opencollective.com", "buymeacoffee.com", "ko-fi.com",
        "afdian.com", "afdian.net", "github.com/sponsors/", "sponsorlink",
    ),
    ContentRole.PROMOTION.value: (
        "/ref/", "?ref=", "affiliate", "coupon", "promo-code", "promocode",
        "invite-code", "register", "signup", "sign-up",
    ),
    ContentRole.COMMUNITY.value: (
        "discord.gg", "discord.com/invite", "t.me/", "qq.com/", "weixin.qq.com",
    ),
}

_CONTENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    ContentRole.SPONSOR.value: (
        "sponsor", "sponsorship", "sponsored", "patreon", "opencollective", "赞助", "打赏", "捐赠",
    ),
    ContentRole.PROMOTION.value: (
        "promo", "promotion", "commercial", "affiliate", "referral", "coupon", "discount",
        "sign up", "register now", "优惠码", "返利", "推广", "商业服务", "立即注册", "折扣",
    ),
    ContentRole.COMMUNITY.value: (
        "discord", "slack", "telegram", "qq群", "qq 群", "微信群", "交流群", "社区群", "二维码",
    ),
    ContentRole.PERFORMANCE.value: (
        "benchmark", "qps", "tps", "latency", "throughput", "ms", "性能", "压测", "吞吐",
    ),
    ContentRole.ARCHITECTURE.value: (
        "architecture", "pipeline", "module", "engine", "架构", "模块", "引擎", "数据流",
    ),
    ContentRole.FEATURE.value: (
        "support", "supporting", "feature", "ability", "支持", "功能", "提供", "特性",
    ),
    ContentRole.INSTALLATION.value: (
        "pip install", "npm install", "docker run", "git clone", "安装", "部署", "配置",
    ),
    ContentRole.DEMO.value: ("demo", "playground", "示例", "演示"),
    ContentRole.SCREENSHOT.value: ("screenshot", "界面", "截图"),
    ContentRole.DOCUMENTATION.value: ("documentation", "docs", "文档", "api"),
    ContentRole.AUTHOR_NOTICE.value: ("author", "license", "copyright", "作者", "版权", "许可"),
    ContentRole.PROJECT_OVERVIEW.value: (
        "open source", "project", "framework", "tool", "开源", "项目", "框架", "工具",
    ),
}

# 正文命中的权重顺序（数值越大越靠前）
_ROLE_PRIORITY = {
    role: index for index, role in enumerate((
        ContentRole.PROJECT_OVERVIEW.value,
        ContentRole.FEATURE.value,
        ContentRole.ARCHITECTURE.value,
        ContentRole.PERFORMANCE.value,
        ContentRole.DEMO.value,
        ContentRole.SCREENSHOT.value,
        ContentRole.DOCUMENTATION.value,
        ContentRole.INSTALLATION.value,
        ContentRole.AUTHOR_NOTICE.value,
        ContentRole.COMMUNITY.value,
        ContentRole.BADGE.value,
        ContentRole.UNKNOWN.value,
    ))
}

# ---------------------------------------------------------------------------
# 解析正则
# ---------------------------------------------------------------------------

_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?)\s*)?$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_MD_IMAGE_RE = re.compile(r"!\[\s*([^\]]*)\s*\]\(\s*([^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
_MD_LINK_RE = re.compile(r"\[(?!\!)\s*([^\]]*)\s*\]\(\s*([^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
# [![alt](img)](target)：README 赞助商徽章常见写法，整体是一个链接
_MD_WRAPPED_LINK_RE = re.compile(
    r"\[!\[\s*([^\]]*)\s*\]\(\s*[^)\s]+\s*\)\s*\]\(\s*([^)\s]+)(?:\s+\"[^\"]*\")?\s*\)"
)
_HTML_IMG_RE = re.compile(
    r"<img\b[^>]*?(?:src|data-src)\s*=\s*[\"']([^\"']+)[\"'][^>]*>", re.IGNORECASE
)
_HTML_IMG_ALT_RE = re.compile(r"\balt\s*=\s*[\"']([^\"']*)[\"']", re.IGNORECASE)
_HTML_LINK_RE = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_BADGE_HOSTS = ("shields.io", "badgen.net", "img.shields.io", "githubassets.com", "contrib.rocks")


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass
class MarkdownSection:
    """README 中的单个章节（语义标注结果，原文不删改）。"""

    heading: str
    heading_level: int
    start_line: int
    end_line: int
    raw_content: str
    images: list[dict[str, Any]] = field(default_factory=list)
    links: list[dict[str, Any]] = field(default_factory=list)
    parent_section: str = ""
    content_role: str = ContentRole.UNKNOWN.value
    relevance: str = "low"
    exclusion_reason: str = ""
    score: float = 0.0
    key: str = ""
    source_path: str = "README.md"

    @property
    def is_excluded(self) -> bool:
        return bool(self.exclusion_reason)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "heading": self.heading,
            "heading_level": self.heading_level,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "raw_content": self.raw_content,
            "images": self.images,
            "links": self.links,
            "parent_section": self.parent_section,
            "content_role": self.content_role,
            "relevance": self.relevance,
            "exclusion_reason": self.exclusion_reason,
            "excluded": self.is_excluded,
            "score": round(self.score, 2),
            "source_path": self.source_path,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MarkdownSection:
        return cls(
            heading=str(data.get("heading") or ""),
            heading_level=int(data.get("heading_level") or 0),
            start_line=int(data.get("start_line") or 1),
            end_line=int(data.get("end_line") or 1),
            raw_content=str(data.get("raw_content") or ""),
            images=list(data.get("images") or []),
            links=list(data.get("links") or []),
            parent_section=str(data.get("parent_section") or ""),
            content_role=str(data.get("content_role") or ContentRole.UNKNOWN.value),
            relevance=str(data.get("relevance") or "low"),
            exclusion_reason=str(data.get("exclusion_reason") or ""),
            score=float(data.get("score") or 0.0),
            key=str(data.get("key") or ""),
            source_path=str(data.get("source_path") or "README.md"),
        )


# ---------------------------------------------------------------------------
# 分类规则
# ---------------------------------------------------------------------------


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _plain(text: str) -> str:
    """去掉 HTML 标签，保留可读文本（表格/列表标记保留，不影响词命中）。"""
    return _norm(_TAG_RE.sub(" ", text or ""))


def _hits(text: str, keywords: tuple[str, ...]) -> int:
    return sum(1 for word in keywords if word in text)


def _section_signal_text(heading: str, content: str, images: list[dict], links: list[dict]) -> str:
    parts = [heading, content[:2000]]
    parts.extend(str(img.get("alt") or "") for img in images[:12])
    parts.extend(str(link.get("text") or "") for link in links[:20])
    parts.extend(str(link.get("url") or "") for link in links[:20])
    parts.extend(str(img.get("url") or "") for img in images[:12])
    return _plain(" \n ".join(parts))


def _looks_like_badge_only(content: str, images: list[dict]) -> bool:
    text = _plain(content)
    if len(text) > 320 and len(images) < 4:
        return False
    badge_images = [
        img for img in images
        if any(host in str(img.get("url") or "").lower() for host in _BADGE_HOSTS)
    ]
    return len(badge_images) >= 2 and len(badge_images) >= len(images) * 0.6


def classify_section(
    heading: str,
    content: str,
    *,
    images: list[dict] | None = None,
    links: list[dict] | None = None,
    ai_hint: str | None = None,
) -> tuple[str, float, str]:
    """返回 (content_role, score, exclusion_reason)。

    规则优先：排除类角色（SPONSOR/PROMOTION）只由确定性规则产生；
    ai_hint 只在规则置信度为 0 时补充一个非排除角色，且永远不产生过滤决定。
    """
    images = images or []
    links = links or []
    heading_norm = _norm(heading)
    # 正文信号包含图片 alt 与链接文本/URL，徽章式推广也能被规则捕获
    content_norm = _section_signal_text("", content, images, links)

    # 1) 标题级排除规则（最强信号）
    for role in (ContentRole.SPONSOR.value, ContentRole.PROMOTION.value):
        if _hits(heading_norm, _HEADING_RULES[role]):
            return role, 10.0, EXCLUSION_REASONS[role]

    # 2) 正文强 URL 信号（赞助平台 / 推广返利注册链接）
    urls = " ".join(str(link.get("url") or "") for link in links)
    urls += " " + " ".join(str(img.get("url") or "") for img in images)
    for role in (ContentRole.SPONSOR.value, ContentRole.PROMOTION.value):
        if any(token in urls.lower() for token in _STRONG_EXCLUSION_URLS[role]):
            return role, 8.0, EXCLUSION_REASONS[role]

    # 3) 正文关键词阈值（>=2 次命中才排除，避免功能介绍里偶发一次赞助词被误杀）
    for role in (ContentRole.SPONSOR.value, ContentRole.PROMOTION.value):
        if _hits(content_norm, _CONTENT_KEYWORDS[role]) >= 2:
            return role, 6.0, EXCLUSION_REASONS[role]

    # 4) 社区 / 徽章：只标注，不默认排除
    community_hits = _hits(heading_norm, _HEADING_RULES[ContentRole.COMMUNITY.value]) * 2
    community_hits += _hits(content_norm, _CONTENT_KEYWORDS[ContentRole.COMMUNITY.value])
    if community_hits >= 2:
        return ContentRole.COMMUNITY.value, float(min(community_hits, 8)), ""

    if _hits(heading_norm, _HEADING_RULES[ContentRole.BADGE.value]) or _looks_like_badge_only(content, images):
        return ContentRole.BADGE.value, 5.0, ""

    # 5) 正向角色：标题命中权重 3，正文命中权重 1，取最高分（平局按角色优先级）
    scores: dict[str, float] = {}
    for role in _ROLE_PRIORITY:
        if role in (ContentRole.SPONSOR.value, ContentRole.PROMOTION.value,
                    ContentRole.COMMUNITY.value, ContentRole.BADGE.value):
            continue
        score = _hits(heading_norm, _HEADING_RULES.get(role, ())) * 3
        score += min(_hits(content_norm, _CONTENT_KEYWORDS.get(role, ())), 3)
        if score:
            scores[role] = float(score)

    # 6) AI 辅助只能在规则完全没有信号时补充一个安全角色，不能覆盖排除结论
    hint = _norm(ai_hint or "")
    if not scores and hint in _ROLE_PRIORITY and hint not in (
        ContentRole.SPONSOR.value, ContentRole.PROMOTION.value,
    ):
        scores[hint] = 1.0

    if not scores:
        return ContentRole.UNKNOWN.value, 0.0, ""

    best = max(scores, key=lambda role: (scores[role], -_ROLE_PRIORITY[role]))
    return best, scores[best], ""


# ---------------------------------------------------------------------------
# 章节解析
# ---------------------------------------------------------------------------


def _section_key(heading: str, index: int) -> str:
    slug = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "-", heading).strip("-").lower()[:24]
    return f"sec-{index:02d}-{slug or 'preamble'}"


def _extract_media(line: str, line_no: int) -> tuple[list[dict], list[dict]]:
    images: list[dict] = []
    links: list[dict] = []
    for match in _MD_IMAGE_RE.finditer(line):
        images.append({
            "url": match.group(2).strip(),
            "alt": match.group(1).strip(),
            "line": line_no,
            "source": "markdown",
        })
    for match in _HTML_IMG_RE.finditer(line):
        tag = match.group(0)
        alt_match = _HTML_IMG_ALT_RE.search(tag)
        images.append({
            "url": match.group(1).strip(),
            "alt": (alt_match.group(1) if alt_match else "").strip(),
            "line": line_no,
            "source": "html",
        })
    for match in _MD_LINK_RE.finditer(line):
        links.append({
            "text": match.group(1).strip(),
            "url": match.group(2).strip(),
            "line": line_no,
        })
    for match in _MD_WRAPPED_LINK_RE.finditer(line):
        links.append({
            "text": match.group(1).strip(),
            "url": match.group(2).strip(),
            "line": line_no,
        })
    for match in _HTML_LINK_RE.finditer(line):
        links.append({
            "text": _plain(match.group(2))[:80],
            "url": match.group(1).strip(),
            "line": line_no,
        })
    return images, links


def parse_markdown_sections(
    markdown: str,
    *,
    source_path: str = "README.md",
    ai_role_hints: dict[str, str] | None = None,
) -> list[MarkdownSection]:
    """把 Markdown 解析为带语义标注的章节列表。

    - 按 ATX 标题切分，最多 6 级；标题必须位于行首（最多 3 空格）且 `#` 后有空白；
    - 代码块（```/~~~）内的一切内容都不参与标题识别；未闭合代码块吞掉后续所有行；
    - HTML 注释里的标记同样不参与识别；
    - README 无标题时产出单个 UNKNOWN/PROJECT_OVERVIEW 兜底章节。
    """
    text = markdown or ""
    lines = text.splitlines()
    sections: list[MarkdownSection] = []
    heading_stack: list[tuple[int, str]] = []
    current: MarkdownSection | None = None
    content_lines: list[str] = []
    in_fence = False
    fence_marker = ""
    in_comment = False
    skip_media_lines: set[int] = set()
    hints = ai_role_hints or {}

    def flush(end_line: int) -> None:
        nonlocal current, content_lines
        if current is None:
            return
        current.end_line = max(current.start_line, end_line)
        current.raw_content = "\n".join(content_lines).strip("\n")
        for line_no, line in enumerate(
            content_lines, start=current.start_line + (1 if current.heading_level else 0)
        ):
            if line_no in skip_media_lines:
                continue  # 代码块/注释内的 Markdown 标记不参与语义识别
            imgs, links = _extract_media(line, line_no)
            current.images.extend(imgs)
            current.links.extend(links)
        role, score, reason = classify_section(
            current.heading,
            current.raw_content,
            images=current.images,
            links=current.links,
            ai_hint=hints.get(current.key),
        )
        current.content_role = role
        current.score = score
        current.exclusion_reason = reason
        current.relevance = "excluded" if reason else _ROLE_RELEVANCE.get(role, "low")
        current.source_path = source_path
        sections.append(current)
        current = None
        content_lines = []

    for index, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()

        # HTML 注释：保留原文，但不解析内部标记
        if in_comment:
            content_lines.append(raw_line)
            skip_media_lines.add(index)
            if "-->" in raw_line:
                in_comment = False
            continue
        if "<!--" in raw_line and "-->" not in raw_line.split("<!--", 1)[1]:
            in_comment = True

        # 代码块：整块保留原文，标题/图片/链接不参与章节语义识别
        if in_fence:
            content_lines.append(raw_line)
            skip_media_lines.add(index)
            bare = stripped.rstrip()
            if (
                bare.startswith(fence_marker[0])
                and len(bare) >= len(fence_marker)
                and set(bare) == {fence_marker[0]}
            ):
                in_fence = False
            continue
        fence_match = _FENCE_RE.match(raw_line)
        if fence_match:
            if current is None:
                current = MarkdownSection(
                    heading="", heading_level=0, start_line=index, end_line=index,
                    raw_content="", key=_section_key("", 0),
                )
            in_fence = True
            fence_marker = fence_match.group(1)
            content_lines.append(raw_line)
            continue

        heading_match = _HEADING_RE.match(raw_line)
        if heading_match:
            level = len(heading_match.group(1))
            heading = (heading_match.group(2) or "").strip()
            flush(index - 1)
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            parent = heading_stack[-1][1] if heading_stack else ""
            heading_stack.append((level, heading))
            current = MarkdownSection(
                heading=heading,
                heading_level=level,
                start_line=index,
                end_line=index,
                raw_content="",
                parent_section=parent,
                key=_section_key(heading, len(sections)),
            )
            content_lines = []
            continue

        if current is None:
            current = MarkdownSection(
                heading="", heading_level=0, start_line=index, end_line=index,
                raw_content="", key=_section_key("", 0),
            )
        content_lines.append(raw_line)

    flush(len(lines))

    # README 首段（无论是一级标题还是无标题开头）默认视为项目介绍，除非规则明确排除
    if sections and sections[0].heading_level in (0, 1) \
            and sections[0].content_role == ContentRole.UNKNOWN.value \
            and not sections[0].exclusion_reason:
        sections[0].content_role = ContentRole.PROJECT_OVERVIEW.value
        sections[0].relevance = "high"
        sections[0].score = 1.0

    if not sections:
        sections.append(MarkdownSection(
            heading="", heading_level=0, start_line=1, end_line=max(1, len(lines)),
            raw_content=text.strip("\n"), key=_section_key("", 0),
        ))
        role, score, reason = classify_section("", sections[0].raw_content)
        sections[0].content_role = role
        sections[0].score = score
        sections[0].exclusion_reason = reason
        sections[0].relevance = "excluded" if reason else _ROLE_RELEVANCE.get(role, "low")
        sections[0].source_path = source_path

    return sections


def collect_excluded_sections(sections: list[MarkdownSection | dict[str, Any]]) -> list[dict[str, Any]]:
    """可追溯的排除清单（章节 key、标题、角色、原因、行号区间）。"""
    result: list[dict[str, Any]] = []
    for section in sections:
        data = section.to_dict() if isinstance(section, MarkdownSection) else section
        if not data.get("exclusion_reason"):
            continue
        result.append({
            "key": data.get("key", ""),
            "heading": data.get("heading", ""),
            "role": data.get("content_role", ""),
            "reason": data.get("exclusion_reason", ""),
            "start_line": data.get("start_line", 0),
            "end_line": data.get("end_line", 0),
            "source_path": data.get("source_path", "README.md"),
            "image_urls": [img.get("url", "") for img in (data.get("images") or []) if isinstance(img, dict)],
            "link_urls": [link.get("url", "") for link in (data.get("links") or []) if isinstance(link, dict)],
        })
    return result
