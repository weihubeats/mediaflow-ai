"""Markdown 内容处理四层模型。

``ModelRawOutput`` → ``NormalizedMarkdown`` → ``RenderedArticle`` → ``PublicationMarkdown``

每一层都只依赖上一层和统一解析器：模型原始输出先规范化，任何存储/预览/导出都读取
同一份 NormalizedMarkdown；渲染层与发布层复用同一个 Markdown Parser 与同一套扩展块规则。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mediaflow.markdown.ast import (
    MarkdownAst,
    parse_markdown_ast,
    validate_markdown_ast,
)
from mediaflow.markdown.normalizer import NormalizationResult, normalize_markdown

EXTENSION_LABELS: dict[str, str] = {
    "important": "重点提示",
    "opinion": "作者观点",
    "info": "信息卡片",
    "warning": "风险提示",
    "takeaway": "数据结论",
}


@dataclass
class ModelRawOutput:
    """模型原始输出（未经任何 Markdown 处理的文本）。"""

    content: str
    source_stage: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def markdown(self) -> str:
        return self.content

    def normalize(self) -> NormalizedMarkdown:
        return NormalizedMarkdown.from_result(normalize_markdown(self.content))


@dataclass
class NormalizedMarkdown:
    """标准 Markdown 唯一存储形态：规范化结果与变更记录。"""

    original: str
    content: str
    changes: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    diff: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_result(cls, result: NormalizationResult) -> NormalizedMarkdown:
        return cls(
            original=result.original,
            content=result.normalized,
            changes=[change.to_dict() for change in result.changes],
            issues=list(result.issues),
            diff=list(result.diff),
        )

    @classmethod
    def from_text(cls, markdown: str) -> NormalizedMarkdown:
        return ModelRawOutput(markdown).normalize()

    @property
    def markdown(self) -> str:
        return self.content

    @property
    def changed(self) -> bool:
        return self.original != self.content

    def ast(self, *, main_title: str = "") -> MarkdownAst:
        return parse_markdown_ast(self.content, main_title=main_title)

    def validate(self, *, main_title: str = "") -> dict[str, Any]:
        return validate_markdown_ast(self.content, main_title=main_title)

    def render(
        self,
        title: str,
        platform: str = "wechat",
        **kwargs: Any,
    ) -> RenderedArticle:
        return render_article(self, title=title, platform=platform, **kwargs)

    def to_publication(
        self,
        title: str,
        platform: str = "wechat",
        **kwargs: Any,
    ) -> PublicationMarkdown:
        return to_publication_markdown(
            self.content, title=title, platform=platform, **kwargs
        )


@dataclass
class RenderedArticle:
    """渲染层产物：统一由同一个渲染器/Markdown Parser 生成。"""

    title: str
    platform: str
    markdown: str
    format: str = ""
    preview_html: str = ""
    platform_html: str = ""
    text: str = ""
    char_count: int = 0
    max_length: int | None = None
    theme: str = ""
    images: list[dict[str, str]] = field(default_factory=list)
    links: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    normalization: dict[str, Any] = field(default_factory=dict)
    structure: dict[str, Any] = field(default_factory=dict)
    image_report: dict[str, Any] = field(default_factory=dict)
    ast: dict[str, Any] = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return bool(self.errors)


@dataclass
class PublicationMarkdown:
    """发布层产物：平台适配后的正文与校验结果。

    ``content`` 是真正发送到平台的正文（公众号为 HTML，本地导出为 Markdown）；
    ``markdown`` 是同一份规范化 Markdown，便于核对预览/发布/导出一致性。
    ``extensions_converted`` 记录发布前对扩展块的处理，禁止原始 ``:::`` 语法进入平台正文。
    """

    title: str
    platform: str
    markdown: str
    content: str
    format: str = ""
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    extensions_converted: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        return bool(self.errors)

    @property
    def publishable(self) -> bool:
        return not self.errors

    def require_publishable(self) -> None:
        if self.errors:
            from mediaflow.core.errors import ValidationError

            raise ValidationError("发布前 Markdown 校验未通过：" + "；".join(self.errors))


@dataclass
class MarkdownPipelineResult:
    model_raw: ModelRawOutput
    normalized: NormalizedMarkdown
    rendered: RenderedArticle | None = None
    publication: PublicationMarkdown | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_raw": self.model_raw.content,
            "normalized_markdown": self.normalized.content,
            "normalization": {
                "changed": self.normalized.changed,
                "changes": self.normalized.changes,
                "issues": self.normalized.issues,
                "diff": self.normalized.diff,
            },
            "rendered": None
            if self.rendered is None
            else {
                "platform": self.rendered.platform,
                "format": self.rendered.format,
                "preview_html": self.rendered.preview_html,
                "platform_html": self.rendered.platform_html,
                "text": self.rendered.text,
                "errors": self.rendered.errors,
                "warnings": self.rendered.warnings,
                "ast": self.rendered.ast,
            },
            "publication": None
            if self.publication is None
            else {
                "platform": self.publication.platform,
                "format": self.publication.format,
                "content": self.publication.content,
                "markdown": self.publication.markdown,
                "blocked": self.publication.blocked,
                "errors": self.publication.errors,
                "warnings": self.publication.warnings,
                "extensions_converted": self.publication.extensions_converted,
            },
        }


def render_article(
    normalized: NormalizedMarkdown | str,
    *,
    title: str,
    platform: str = "wechat",
    **kwargs: Any,
) -> RenderedArticle:
    """用统一渲染链路把 NormalizedMarkdown 渲染为 RenderedArticle。"""
    from mediaflow.publishers.formatting import format_for_platform

    norm = (
        normalized
        if isinstance(normalized, NormalizedMarkdown)
        else NormalizedMarkdown.from_text(normalized)
    )
    result = format_for_platform(platform, title, norm.content, **kwargs)
    ast_payload = validate_markdown_ast(norm.content, main_title=title)
    errors = list(result.get("errors") or [])
    warnings = list(result.get("warnings") or [])
    if not result.get("structure"):
        for issue in ast_payload.get("errors") or []:
            message = f"排版：{issue['message']}"
            if message not in errors:
                errors.append(message)
        for issue in ast_payload.get("warnings") or []:
            message = f"排版：{issue['message']}"
            if message not in warnings:
                warnings.append(message)
    return RenderedArticle(
        title=title,
        platform=platform,
        markdown=norm.content,
        format=str(result.get("format") or ""),
        preview_html=str(result.get("preview_html") or result.get("html") or ""),
        platform_html=str(result.get("html") or result.get("content") or ""),
        text=str(result.get("text") or ""),
        char_count=int(result.get("char_count") or 0),
        max_length=result.get("max_length"),
        theme=str(result.get("theme") or ""),
        images=list(result.get("images") or []),
        links=list(result.get("links") or []),
        warnings=warnings,
        errors=errors,
        normalization=dict(result.get("normalization") or {}),
        structure=dict(result.get("structure") or {}),
        image_report=dict(result.get("image_report") or {}),
        ast=ast_payload.get("ast") or {},
    )


def convert_extensions_to_markdown(markdown: str) -> tuple[str, list[dict[str, Any]]]:
    """把支持的扩展块转换为标准 Markdown 引用块，移除原始 ``:::`` 语法。

    用于不支持自定义块的平台出口（例如纯 Markdown 发布/复制），并与渲染器保持
    同一套扩展块解析与标签映射。未闭合/不支持的块由校验层阻断，不在此静默吞掉。
    """
    converted: list[dict[str, Any]] = []
    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ast = parse_markdown_ast(markdown or "")
    spans = [
        node
        for node in ast.nodes
        if node.type == "extension_block" and node.attrs.get("supported") and node.attrs.get("closed")
    ]
    if not spans:
        return markdown, converted
    # 从后往前替换，保持其它行号不变
    span_by_start = {node.start_line: node for node in spans}
    output: list[str] = []
    index = 0
    while index < len(lines):
        line_number = index + 1
        node = span_by_start.get(line_number)
        if node is None:
            output.append(lines[index])
            index += 1
            continue
        variant = str(node.attrs.get("variant") or "info")
        label = EXTENSION_LABELS.get(variant, "提示")
        inner = str(node.attrs.get("raw_inner") or "")
        converted.append(
            {
                "type": "extension_block",
                "variant": variant,
                "start_line": node.start_line,
                "end_line": node.end_line,
                "action": "converted_to_blockquote",
            }
        )
        output.append(f"> **【{label}】**")
        for inner_line in inner.split("\n"):
            output.append(f"> {inner_line}" if inner_line else ">")
        index = node.end_line
    return "\n".join(output), converted


def to_publication_markdown(
    markdown: str,
    *,
    title: str,
    platform: str = "wechat",
    normalized: NormalizedMarkdown | None = None,
    rendered: RenderedArticle | None = None,
    **kwargs: Any,
) -> PublicationMarkdown:
    """生成 PublicationMarkdown：统一校验 + 平台转换 + 禁止原始扩展语法泄漏。"""
    norm = normalized or NormalizedMarkdown.from_text(markdown)
    rendered_article = rendered or render_article(norm, title=title, platform=platform, **kwargs)
    errors = list(rendered_article.errors)
    ast_result = validate_markdown_ast(norm.content, main_title=title)
    if not rendered_article.structure:
        for issue in ast_result.get("errors") or []:
            message = f"排版：{issue['message']}"
            if message not in errors:
                errors.append(message)
    warnings = list(rendered_article.warnings)
    converted: list[dict[str, Any]] = []
    publication_markdown, _ = convert_extensions_to_markdown(norm.content)
    if platform in ("wechat", "twitter", "wordpress", "zhihu", "xiaohongshu"):
        # 平台正文由渲染器输出；扩展块已经由统一 AST 渲染为平台结构，绝不再拼原始语法
        converted = []
        for node in parse_markdown_ast(norm.content).extension_blocks:
            converted.append(
                {
                    "type": "extension_block",
                    "variant": str(node.attrs.get("variant") or ""),
                    "start_line": node.start_line,
                    "end_line": node.end_line,
                    "action": "rendered_by_platform",
                }
            )
        content = rendered_article.platform_html or rendered_article.text
        if ":::" in content:
            # 如果仍有扩展语法残留（通常由未解析块导致），发布前直接阻断
            message = "排版：公众号正文残留原始扩展块语法 :::，已阻断发布"
            if message not in errors:
                errors.append(message)
    else:
        publication_markdown, converted = convert_extensions_to_markdown(norm.content)
    return PublicationMarkdown(
        title=title,
        platform=platform,
        markdown=publication_markdown,
        content=rendered_article.platform_html or rendered_article.text,
        format=rendered_article.format,
        warnings=warnings,
        errors=errors,
        extensions_converted=converted,
        metadata={"normalization": rendered_article.normalization},
    )


def process_markdown(
    raw: ModelRawOutput | str,
    *,
    title: str,
    platform: str = "wechat",
    **kwargs: Any,
) -> MarkdownPipelineResult:
    """一次跑完四层链路，便于测试与发布前统一调用。"""
    model_raw = raw if isinstance(raw, ModelRawOutput) else ModelRawOutput(str(raw))
    normalized = model_raw.normalize()
    rendered = render_article(normalized, title=title, platform=platform, **kwargs)
    publication = to_publication_markdown(
        normalized.content,
        title=title,
        platform=platform,
        normalized=normalized,
        rendered=rendered,
        **kwargs,
    )
    return MarkdownPipelineResult(
        model_raw=model_raw,
        normalized=normalized,
        rendered=rendered,
        publication=publication,
    )


__all__ = [
    "EXTENSION_LABELS",
    "MarkdownPipelineResult",
    "ModelRawOutput",
    "NormalizedMarkdown",
    "PublicationMarkdown",
    "RenderedArticle",
    "convert_extensions_to_markdown",
    "process_markdown",
    "render_article",
    "to_publication_markdown",
]
