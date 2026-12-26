"""统一文章渲染器：编辑预览 / 发布中心 / 平台发布共用同一套渲染规则。

三种产物来自同一份 Markdown 与同一套块级解析（`formatting.parse_markdown`）：
- `preview_html`：预览文档（iframe srcDoc），只做画布包装，不重新解释 Markdown；
- `platform_html`：真正复制 / 发送到平台的 HTML（微信内联、知乎内联、WP 语义化、通用文档）；
- `text` / `markdown`：纯文本降级与原文（不因主题变化而变化）。

平台不支持的样式通过 `capabilities` + `degradations` 显式声明，禁止假装支持。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mediaflow.publishers.formatting import (
    format_for_platform,
    parse_markdown,
    render_plain_text,
    render_preview_document,
    render_standalone_html,
)
from mediaflow.publishers.markdown_validation import ImageValidationContext
from mediaflow.publishers.themes import (
    BLOCK_LABELS,
    BLOCK_SYNTAX,
    BLOCK_VARIANTS,
    DEFAULT_THEME,
    Theme,
    resolve_theme,
    theme_snapshot,
)

_SUPPORT_KEYS = (
    "headings",
    "tables",
    "code_blocks",
    "images",
    "links",
    "inline_styles",
    "structured_blocks",
)


@dataclass(frozen=True)
class PlatformCapabilities:
    platform: str
    label: str
    html_mode: str  # document | inline_html | semantic_html | plain_text
    supports: dict[str, bool]
    degradations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "label": self.label,
            "html_mode": self.html_mode,
            "supports": dict(self.supports),
            "degradations": list(self.degradations),
        }


@dataclass
class RenderResult:
    platform: str
    theme: str
    title: str
    format: str
    preview_html: str
    platform_html: str
    text: str
    markdown: str
    capabilities: PlatformCapabilities
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    images: list[dict[str, str]] = field(default_factory=list)
    links: list[dict[str, str]] = field(default_factory=list)
    char_count: int = 0
    max_length: int | None = None
    length_unit: str = "chars"
    title_max_length: int | None = None
    suggested_mode: str | None = None
    long_form_supported: bool | None = None
    author_brand: dict[str, Any] | None = None
    theme_snapshot: dict[str, Any] | None = None
    markdown_original: str = ""
    normalization: dict[str, Any] | None = None
    structure: dict[str, Any] | None = None
    image_report: dict[str, Any] | None = None
    reference_report: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "platform": self.platform,
            "theme": self.theme,
            "theme_snapshot": self.theme_snapshot,
            "title": self.title,
            "format": self.format,
            "preview_html": self.preview_html,
            "platform_html": self.platform_html,
            "text": self.text,
            "markdown": self.markdown,
            "markdown_original": self.markdown_original or self.markdown,
            "normalization": self.normalization,
            "structure": self.structure,
            "image_report": self.image_report,
            "reference_report": self.reference_report,
            "capabilities": self.capabilities.to_dict(),
            "degradations": list(self.capabilities.degradations),
            "warnings": list(self.warnings),
            "errors": list(self.errors),
            "images": [dict(item) for item in self.images],
            "links": [dict(item) for item in self.links],
            "char_count": self.char_count,
            "max_length": self.max_length,
            "length_unit": self.length_unit,
            "author_brand": self.author_brand,
        }
        if self.title_max_length is not None:
            payload["title_max_length"] = self.title_max_length
        if self.suggested_mode is not None:
            payload["suggested_mode"] = self.suggested_mode
        if self.long_form_supported is not None:
            payload["long_form_supported"] = self.long_form_supported
        return payload


def _resolved_image_src(url: str, image_map: dict[str, str] | None) -> str:
    if image_map and url in image_map:
        return image_map[url]
    if image_map:
        key = url[7:] if url.startswith("/files/") else url
        if key in image_map:
            return image_map[key]
    return url


def _collect_assets(
    markdown: str, image_map: dict[str, str] | None
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    parsed = parse_markdown(markdown or "")
    images = [
        {
            "alt": item.get("alt", ""),
            "url": item.get("url", ""),
            "src": _resolved_image_src(item.get("url", ""), image_map),
        }
        for item in parsed.images
    ]
    return images, [dict(item) for item in parsed.links]


class ArticleRenderer:
    """渲染器基类：只声明能力，渲染统一走 `format_for_platform`。"""

    platform: str = "generic"
    format_key: str = "local_markdown"
    label: str = "通用"
    html_mode: str = "document"
    supports: dict[str, bool] = dict.fromkeys(_SUPPORT_KEYS, True)
    degradations: tuple[str, ...] = ()

    def capabilities(self) -> PlatformCapabilities:
        return PlatformCapabilities(
            platform=self.platform,
            label=self.label,
            html_mode=self.html_mode,
            supports=dict(self.supports),
            degradations=self.degradations,
        )

    def _resolve_theme(
        self, theme: Theme | str | None, author_brand: dict[str, Any] | None
    ) -> Theme:
        if isinstance(theme, Theme):
            return theme
        candidate = (theme or "").strip()
        if not candidate and isinstance(author_brand, dict):
            candidate = str(author_brand.get("default_theme") or "").strip()
        # 未知主题 key（例如历史引用已删除的自定义主题）统一回退 default，不阻断预览
        return resolve_theme(candidate or DEFAULT_THEME)

    def platform_html(
        self,
        markdown: str,
        *,
        title: str = "",
        theme: Theme | str = DEFAULT_THEME,
        image_map: dict[str, str] | None = None,
        image_context: ImageValidationContext | None = None,
        article_type: str = "",
    ) -> str:
        data = format_for_platform(
            self.format_key,
            title,
            markdown,
            image_map=image_map,
            theme=theme,
            image_context=image_context,
            article_type=article_type,
        )
        return str(data.get("html") or "")

    def render(
        self,
        markdown: str,
        *,
        title: str = "",
        theme: Theme | str | None = None,
        image_map: dict[str, str] | None = None,
        author_brand: dict[str, Any] | None = None,
        image_context: ImageValidationContext | None = None,
        article_type: str = "",
    ) -> RenderResult:
        resolved = self._resolve_theme(theme, author_brand)
        data = format_for_platform(
            self.format_key,
            title,
            markdown,
            image_map=image_map,
            theme=resolved,
            image_context=image_context,
            article_type=article_type,
        )
        html = str(data.get("html") or "")
        text = str(data.get("text") or ("" if html else data.get("content") or ""))
        preview_html = str(data.get("preview_html") or "")
        if not preview_html:
            preview_html = render_preview_document(
                title, self.platform, html, theme=resolved, text=text
            )
        normalized_markdown = str(data.get("normalized_markdown") or markdown)
        render_markdown = str(data.get("render_markdown") or normalized_markdown)
        images, links = _collect_assets(render_markdown, image_map)
        return RenderResult(
            platform=self.platform,
            theme=resolved.key,
            theme_snapshot=theme_snapshot(resolved),
            title=title,
            format=str(data.get("format") or ""),
            preview_html=preview_html,
            platform_html=html,
            text=text,
            markdown=normalized_markdown,
            markdown_original=str(data.get("markdown_original") or markdown),
            normalization=data.get("normalization"),
            structure=data.get("structure"),
            image_report=data.get("image_report"),
            reference_report=data.get("reference_report"),
            capabilities=self.capabilities(),
            warnings=list(data.get("warnings") or []),
            errors=list(data.get("errors") or []),
            images=images,
            links=links,
            char_count=int(data.get("char_count") or 0),
            max_length=data.get("max_length"),
            length_unit=str(data.get("length_unit") or "chars"),
            title_max_length=data.get("title_max_length"),
            suggested_mode=data.get("suggested_mode"),
            long_form_supported=data.get("long_form_supported"),
            author_brand=dict(author_brand) if isinstance(author_brand, dict) else None,
        )


def render_preview_fallback(
    platform: str, title: str, html: str, theme: Theme | str, data: dict[str, Any]
) -> str:
    return render_preview_document(
        title,
        platform,
        html,
        theme=theme,
        text=str(data.get("text") or data.get("content") or ""),
    )


class GenericRenderer(ArticleRenderer):
    platform = "generic"
    format_key = "local_markdown"
    label = "通用文章（完整文档）"
    html_mode = "document"
    supports = dict.fromkeys(_SUPPORT_KEYS, True)
    degradations = ()

    def render(
        self,
        markdown: str,
        *,
        title: str = "",
        theme: Theme | str | None = None,
        image_map: dict[str, str] | None = None,
        author_brand: dict[str, Any] | None = None,
        image_context: ImageValidationContext | None = None,
        article_type: str = "",
    ) -> RenderResult:
        resolved = self._resolve_theme(theme, author_brand)
        data = format_for_platform(
            self.format_key,
            title,
            markdown,
            image_map=image_map,
            theme=resolved,
            image_context=image_context,
            article_type=article_type,
        )
        normalized_markdown = str(data.get("normalized_markdown") or markdown)
        render_markdown = str(data.get("render_markdown") or normalized_markdown)
        html = render_standalone_html(
            title, render_markdown, image_map=image_map, theme=resolved, article_type=article_type
        )
        images, links = _collect_assets(render_markdown, image_map)
        text = render_plain_text(title, render_markdown)
        return RenderResult(
            platform=self.platform,
            theme=resolved.key,
            theme_snapshot=theme_snapshot(resolved),
            title=title,
            format="document_html",
            preview_html=html,
            platform_html=html,
            text=text,
            markdown=normalized_markdown,
            markdown_original=str(data.get("markdown_original") or markdown),
            normalization=data.get("normalization"),
            structure=data.get("structure"),
            image_report=data.get("image_report"),
            reference_report=data.get("reference_report"),
            capabilities=self.capabilities(),
            warnings=list(data.get("warnings") or []),
            errors=list(data.get("errors") or []),
            images=images,
            links=links,
            char_count=len(text),
            max_length=data.get("max_length"),
            length_unit="chars",
            author_brand=dict(author_brand) if isinstance(author_brand, dict) else None,
        )


class WeChatRenderer(ArticleRenderer):
    platform = "wechat"
    format_key = "wechat"
    label = "微信公众号"
    html_mode = "inline_html"
    supports = dict.fromkeys(_SUPPORT_KEYS, True)
    degradations = (
        "公众号会剥离 class 与自定义 CSS，主题统一降级为内联样式（字体回退为系统字体）",
        "正文中的外部链接在公众号内可能无法点击，建议在文末列出参考来源",
        "悬停、动画和无障碍标签不随复制内容保留",
    )


class ZhihuRenderer(ArticleRenderer):
    platform = "zhihu"
    format_key = "zhihu"
    label = "知乎"
    html_mode = "inline_html"
    supports = dict.fromkeys(_SUPPORT_KEYS, True)
    degradations = (
        "知乎会覆盖自定义字体与页面背景，仅保留字号、行距与颜色近似值",
        "外部链接可能被平台转换为链接卡片",
        "当前未开放直接发布 API，只能复制富文本后手动粘贴",
    )


class WordPressRenderer(ArticleRenderer):
    platform = "wordpress"
    format_key = "wordpress"
    label = "WordPress"
    html_mode = "semantic_html"
    supports = dict.fromkeys(_SUPPORT_KEYS, True)
    degradations = (
        "发布只发送语义化 class，主题样式由站点主题决定，预览 CSS 不会随文章发送",
        "内联样式在部分站点安全插件下会被过滤，视觉可能与预览存在差异",
    )


class XRenderer(ArticleRenderer):
    platform = "x"
    format_key = "twitter"
    label = "X / Twitter"
    html_mode = "plain_text"
    supports = {
        "headings": False,
        "tables": False,
        "code_blocks": False,
        "images": False,
        "links": True,
        "inline_styles": False,
        "structured_blocks": False,
    }
    degradations = (
        "标题层级、表格、代码块、引用样式降级为纯文本，仅保留顺序阅读结构",
        "结构化提示块降级为【重点提示】等纯文本标签 + 内容",
        "图片不会随文本发送，需在客户端补充",
        "单条推文按加权长度 280 限制，超限只能拆分推文串",
    )


class XiaohongshuRenderer(ArticleRenderer):
    platform = "xiaohongshu"
    format_key = "xiaohongshu"
    label = "小红书（纯文本）"
    html_mode = "plain_text"
    supports = {
        "headings": False,
        "tables": False,
        "code_blocks": False,
        "images": False,
        "links": True,
        "inline_styles": False,
        "structured_blocks": False,
    }
    degradations = (
        "仅提供纯文本，标题/表格/代码块降级为文本行",
        "结构化提示块降级为【重点提示】等纯文本标签 + 内容",
        "图片需要手动上传，文本中保留图片位说明",
        "当前未开放发布 API，只能手动发布",
    )


RENDERERS: dict[str, ArticleRenderer] = {
    "generic": GenericRenderer(),
    "wechat": WeChatRenderer(),
    "zhihu": ZhihuRenderer(),
    "wordpress": WordPressRenderer(),
    "x": XRenderer(),
    "xiaohongshu": XiaohongshuRenderer(),
}

_ALIASES = {
    "local_markdown": "generic",
    "twitter": "x",
    "plain": "generic",
}


def get_renderer(platform: str | None) -> ArticleRenderer:
    key = (platform or "").strip().lower()
    key = _ALIASES.get(key, key)
    if key not in RENDERERS:
        raise ValueError(f"未知渲染平台: {platform}")
    return RENDERERS[key]


def render_catalog(extra_themes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from mediaflow.publishers.themes import theme_catalog

    return {
        "themes": theme_catalog(extra_themes),
        "default_theme": DEFAULT_THEME,
        "platforms": [r.capabilities().to_dict() for r in RENDERERS.values()],
        "blocks": [
            {
                "variant": variant,
                "label": BLOCK_LABELS[variant],
                "syntax": BLOCK_SYNTAX[variant],
            }
            for variant in BLOCK_VARIANTS
        ],
    }
