"""GitHub 图片解析（第二节）：提取 → 相对路径转 raw → 装饰图过滤。

装饰图识别名单来自 InkFlow images.py 的实证（shields.io 徽章、头像、logo 等）。
有效图片交由 AssetService（现有 StorageProvider 链路）下载，不重复实现存储。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import unquote, urlparse

from mediaflow.sources.base import SourceImage
from mediaflow.sources.github.urls import raw_github_url

_MARKDOWN_IMG_RE = re.compile(r"!\[\s*([^\]]*)\s*\]\(\s*([^)\s]+)\s*(?:\"[^\"]*\")?\s*\)")
_HTML_IMG_RE = re.compile(
    r"<img[^>]+(?:src|data-src)\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE | re.DOTALL
)
_GITHUB_BLOB_RE = re.compile(r"^https?://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$")
_RAW_RE = re.compile(r"^https?://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)$")

# 有内容价值图片的常见出处目录（docs 架构图等）
_DOC_IMAGE_DIR_HINTS = ("docs/", "doc/", ".github/assets", "assets/", "images/", "screenshots/", "architecture")

# GitHub README 里常见但无内容价值的装饰性图片域名/路径
_JUNK_HOSTS = {
    "img.shields.io", "shields.io", "badgen.net", "flat.badgen.net",
    "avatars.githubusercontent.com", "opengraph.githubassets.com",
    "github.githubassets.com", "contrib.rocks", "api.star-history.com",
    "ghchart.rshah.org", "api.dicebear.com", "placehold.co", "picsum.photos",
    "camo.githubusercontent.com",  # GitHub 代理图（多为徽章）
}
_JUNK_PATH_TOKENS = (
    "/logo", "/icon", "/badge", "/avatar", "/favicon", "/icons/", "/octicon",
    "logo.", "icon.", "badge.", "avatar", "favicon", "octicon", "emoji",
    "workflows/status", "actions/workflows", "badge.svg", "shields", "visitor",
    "hits.svg", "contributors", "star-history",
)
_JUNK_ALT_WORDS = (
    "logo", "icon", "badge", "avatar", "徽章", "图标",
    "build", "test", "coverage", "license badge", "discord", "twitter follow",
)


@dataclass(frozen=True)
class GitHubImageCandidate:
    url: str
    source_path: str
    alt: str


def is_junk_github_image(url: str) -> bool:
    """装饰性图片判断：徽章 / 头像 / logo / 图标 / 统计卡等。"""
    if not url:
        return True
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        path = unquote(parsed.path).lower()
    except Exception:  # noqa: BLE001
        return True
    for junk_host in _JUNK_HOSTS:
        if host == junk_host or host.endswith("." + junk_host):
            return True
    return any(tok in path for tok in _JUNK_PATH_TOKENS)


def is_junk_github_image_by_alt(alt: str) -> bool:
    alt = (alt or "").strip().lower()
    return any(word in alt for word in _JUNK_ALT_WORDS)


def resolve_github_image_url(
    src: str, *, owner: str, repo: str, branch: str, source_file: str = ""
) -> str | None:
    """图片 src → 可下载绝对 URL。

    - github.com blob 直链 → raw.githubusercontent.com
    - 相对路径 → 以 source_file 所在目录为基准转 raw（README 相对路径是相对 README 所在目录）
    - 绝对 http(s) 原样返回；data:/blob:/锚点返回 None
    """
    raw = (src or "").strip().split("#")[0].split("?")[0]
    if not raw or raw.lower().startswith(("data:", "blob:")):
        return None

    blob_m = _GITHUB_BLOB_RE.match(raw)
    if blob_m:
        return f"https://raw.githubusercontent.com/{blob_m.group(1)}/{blob_m.group(2)}/{blob_m.group(3)}/{blob_m.group(4)}"

    if raw.lower().startswith(("http://", "https://")):
        return raw

    if raw.startswith("/"):
        return raw_github_url(owner, repo, branch, raw)

    if owner and repo:
        # 相对于 source_file 所在目录解析（Markdown 规范行为）
        if source_file and "/" in source_file:
            base_dir = source_file.rsplit("/", 1)[0]
            raw = f"{base_dir}/{raw}"
        return raw_github_url(owner, repo, branch, raw)
    return None


def extract_github_images(
    text: str,
    *,
    owner: str,
    repo: str,
    branch: str,
    source_path: str = "README.md",
) -> list[SourceImage]:
    """从 Markdown/HTML 文本提取有效图片（已转 raw、已过滤装饰图、已去重）。"""
    result: list[SourceImage] = []
    seen: set[str] = set()

    def _accept(url: str, alt: str) -> bool:
        return not is_junk_github_image(url) and not is_junk_github_image_by_alt(alt)

    def _kind(url: str) -> str:
        path = unquote(urlparse(url).path).lower()
        if any(hint in path for hint in _DOC_IMAGE_DIR_HINTS):
            return "diagram"
        return "image"

    for match in _MARKDOWN_IMG_RE.finditer(text or ""):
        alt, src = match.group(1), match.group(2)
        url = resolve_github_image_url(src, owner=owner, repo=repo, branch=branch, source_file=source_path)
        if not url or url in seen or not _accept(url, alt):
            continue
        seen.add(url)
        result.append(SourceImage(url=url, source_path=source_path, alt=alt.strip(), kind=_kind(url)))

    for src in _HTML_IMG_RE.findall(text or ""):
        url = resolve_github_image_url(src, owner=owner, repo=repo, branch=branch, source_file=source_path)
        if not url or url in seen or not _accept(url, ""):
            continue
        seen.add(url)
        result.append(SourceImage(url=url, source_path=source_path, kind=_kind(url)))

    return result


# ---------------------------------------------------------------------------
# 图片语义分类（规则优先；文件名只是弱信号，不单独决定图片用途）
# ---------------------------------------------------------------------------


class ImageRole(StrEnum):
    """图片在来源文章中的真实用途。"""

    HERO = "HERO"
    SCREENSHOT = "SCREENSHOT"
    ARCHITECTURE = "ARCHITECTURE"
    PERFORMANCE = "PERFORMANCE"
    DEMO = "DEMO"
    DIAGRAM = "DIAGRAM"
    LOGO = "LOGO"
    BADGE = "BADGE"
    SPONSOR = "SPONSOR"
    PROMOTION = "PROMOTION"
    AVATAR = "AVATAR"
    UNKNOWN = "UNKNOWN"


IMAGE_ROLE_VALUES = tuple(role.value for role in ImageRole)
IMAGE_ROLE_LABELS = {
    ImageRole.HERO: "项目主视觉",
    ImageRole.SCREENSHOT: "软件截图",
    ImageRole.ARCHITECTURE: "架构图",
    ImageRole.PERFORMANCE: "性能图",
    ImageRole.DEMO: "演示图片",
    ImageRole.DIAGRAM: "技术流程图",
    ImageRole.LOGO: "项目 Logo",
    ImageRole.BADGE: "状态徽章",
    ImageRole.SPONSOR: "赞助商图片",
    ImageRole.PROMOTION: "推广图片",
    ImageRole.AVATAR: "头像",
    ImageRole.UNKNOWN: "未知图片",
}

_BADGE_HOSTS = {
    "img.shields.io", "shields.io", "badgen.net", "flat.badgen.net",
    "github.githubassets.com", "contrib.rocks", "api.star-history.com",
    "ghchart.rshah.org", "camo.githubusercontent.com",
}
_AVATAR_HOSTS = {"avatars.githubusercontent.com", "api.dicebear.com"}
_BADGE_TOKENS = (
    "badge", "shields", "workflows/status", "actions/workflows", "coverage",
    "visitor", "hits.svg", "star-history", "contributors", "开源码力榜",
)
_AVATAR_TOKENS = ("avatar", "gravatar", "favicon")
_LOGO_TOKENS = ("logo", "/icon", "icon.", "brand")
_SPONSOR_TOKENS = (
    "sponsor", "sponsors", "sponsoring", "patreon", "opencollective", "buy me a coffee",
    "ko-fi", "affiliate", "referral", "ref=", "promo", "coupon", "discount",
    "赞助", "资助", "支持我们", "捐赠", "返利", "优惠码", "推广", "注册送",
)
_ARCH_TOKENS = ("architecture", "arch ", "架构", "体系架构", "模块图", "拓扑", "系统设计")
_DIAGRAM_TOKENS = ("diagram", "flowchart", "flow chart", "mermaid", "流程图", "流程图", "流程", "调用链")
_PERF_TOKENS = (
    "performance", "benchmark", "throughput", "latency", "qps", "tps", "fps",
    "性能", "跑分", "吞吐", "延迟", "基准测试", "压测",
)
_SHOT_TOKENS = (
    "screenshot", "ui ", "editor", "dashboard", "console", "interface",
    "截图", "界面", "控制台", "编辑器", "工作台", "首页预览",
)
_DEMO_TOKENS = ("demo", "演示", "动图", "录屏", "preview gif")
_HERO_TOKENS = ("hero", "banner", "主视觉", "首图", "宣传图", "封面")


def _host_path(url: str) -> tuple[str, str]:
    try:
        parsed = urlparse((url or "").strip())
        return parsed.netloc.lower(), unquote(parsed.path).lower()
    except ValueError:
        return "", ""


def _hit(text: str, tokens: tuple[str, ...] | set[str]) -> bool:
    return any(str(token) in text for token in tokens)


def classify_image_role(
    *,
    alt: str = "",
    caption: str = "",
    source_path: str = "",
    url: str = "",
    section_heading: str = "",
    content_role: str = "",
    section_text: str = "",
    width: int | None = None,
    height: int | None = None,
    kind: str = "",
) -> tuple[ImageRole, float]:
    """规则优先判定图片用途，返回 (role, confidence)。

    优先级：来源章节角色 → 徽章/头像域名 → alt/caption 明确语义 → 章节上下文 →
    路径/文件名弱信号（绝不单独作为有内容价值的角色依据）→ UNKNOWN。
    """
    host, path = _host_path(url)
    heading = (section_heading or "").strip().lower()
    words = " ".join(filter(None, (alt, caption, heading))).lower()
    # URL 里的 https（含 tps）等片段不能充当正文语义信号
    clean_section_text = re.sub(r"https?://\S+", " ", section_text[:1200] or "")
    context = " ".join(filter(None, (words, clean_section_text))).lower()
    weak = f"{path} {source_path}".lower().strip()

    # 章节语义优先：Sponsors / 推广章节里的图片一律按推广处理
    section_role = (content_role or "").strip().upper()
    if section_role in ("SPONSOR", "PROMOTION"):
        role = ImageRole.SPONSOR if section_role == "SPONSOR" else ImageRole.PROMOTION
        return role, 0.95
    if section_role == "BADGE":
        return ImageRole.BADGE, 0.95
    if section_role == "COMMUNITY" and _hit(words, ("qr", "二维码", "群", "discord", "qq")):
        return ImageRole.PROMOTION, 0.85

    # 域名与 URL 明确信号：徽章 / 头像
    if host in _BADGE_HOSTS or host.endswith(tuple("." + h for h in _BADGE_HOSTS)):
        return ImageRole.BADGE, 0.98
    if host in _AVATAR_HOSTS or host.endswith(tuple("." + h for h in _AVATAR_HOSTS)):
        return ImageRole.AVATAR, 0.98
    if _hit(path, _BADGE_TOKENS) or _hit(words, ("badge", "徽章", "build passing", "coverage")):
        return ImageRole.BADGE, 0.95
    if _hit(path, _AVATAR_TOKENS) or _hit(words, ("avatar", "头像")):
        return ImageRole.AVATAR, 0.95

    # alt / caption / 章节标题的明确语义
    if _hit(words, _SPONSOR_TOKENS):
        role = ImageRole.SPONSOR if _hit(words, ("sponsor", "赞助", "资助", "支持我们", "捐赠")) else ImageRole.PROMOTION
        return role, 0.92
    if _hit(words, _ARCH_TOKENS):
        return ImageRole.ARCHITECTURE, 0.9
    if _hit(words, ("architecture", "架构")) and _hit(context, _DIAGRAM_TOKENS):
        return ImageRole.ARCHITECTURE, 0.85
    if _hit(words, _PERF_TOKENS):
        return ImageRole.PERFORMANCE, 0.9
    if _hit(words, _DIAGRAM_TOKENS):
        return ImageRole.DIAGRAM, 0.85
    if _hit(words, _SHOT_TOKENS):
        return ImageRole.SCREENSHOT, 0.85
    if _hit(words, _DEMO_TOKENS) or (kind or "").lower() == "demo":
        return ImageRole.DEMO, 0.8
    if _hit(words, ("logo", "标志")) or (_hit(weak, _LOGO_TOKENS) and not _hit(words, _SHOT_TOKENS)):
        return ImageRole.LOGO, 0.8 if _hit(words, ("logo", "标志")) else 0.55
    if _hit(words, _HERO_TOKENS):
        return ImageRole.HERO, 0.8
    if isinstance(width, int) and isinstance(height, int) and width >= 1000 and height <= 480 and width / max(height, 1) >= 3:
        # 宽幅图只有在项目介绍语境下才视为主视觉，避免把性能长图误判为 HERO
        if section_role == "PROJECT_OVERVIEW" or _hit(heading, ("openidea", "overview", "项目")):
            return ImageRole.HERO, 0.7

    # 章节正文上下文（图片本身缺少描述时的次级信号）
    if _hit(context, _ARCH_TOKENS):
        return ImageRole.ARCHITECTURE, 0.7
    if _hit(context, _PERF_TOKENS):
        return ImageRole.PERFORMANCE, 0.7
    if _hit(context, _SHOT_TOKENS):
        return ImageRole.SCREENSHOT, 0.65
    if _hit(context, _DEMO_TOKENS):
        return ImageRole.DEMO, 0.6
    return ImageRole.UNKNOWN, 0.3
