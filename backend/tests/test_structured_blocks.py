"""Prompt 02：结构化文章排版块（:::callout/opinion/info/warning/takeaway）测试。

覆盖：五种块、多行内容、块内代码/列表/引用、代码围栏内 :::、未闭合降级、
不支持块降级、XSS、主题切换、公众号内联样式、WordPress 语义化与降级、
Markdown 导出不丢内容、X/小红书纯文本降级、图片/链接收集、目录能力声明。
"""

from __future__ import annotations

import html as html_lib
import re
from pathlib import Path

from mediaflow.publishers.formatting import (
    format_for_platform,
    parse_markdown,
    render_plain_text,
    render_standalone_html,
    render_wechat_html,
    render_wordpress_html,
)
from mediaflow.publishers.themes import BLOCK_LABELS, BLOCK_VARIANTS, block_style

BLOCK_SAMPLE = """## 排版块总览

:::callout type="important"
第一行**重点**内容
第二行继续说明

- 列表一
- 列表二
:::

:::opinion
这是作者**自己的判断**，需要与素材事实区分。
:::

:::info
背景信息：SQLite 默认开启 WAL 模式。
:::

:::warning
风险提示：升级前需要备份数据库。
:::

:::takeaway
顺序写速度提升 42%。
:::

结尾段落。
"""

THEMES = ("default", "clean", "serif", "magazine", "minimal")


def strip_tags(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", value or "")
    return re.sub(r"\s+", "", html_lib.unescape(text))


async def _render(client, **payload) -> dict:
    resp = await client.post("/api/v1/render/preview", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---- Parser：五种块、多行、块内 Markdown、代码围栏、未闭合 ----

def test_parser_supports_all_five_block_types_and_multiline_markdown():
    parsed = parse_markdown(BLOCK_SAMPLE)
    assert parsed.warnings == []
    kinds = [(block.kind, block.variant) for block in parsed.blocks if block.kind == "block"]
    assert kinds == [("block", variant) for variant in BLOCK_VARIANTS]

    important = next(b for b in parsed.blocks if b.kind == "block" and b.variant == "important")
    # 多行内容 + 列表被解析为块内子块
    assert "第一行**重点**内容" in important.text
    assert "第二行继续说明" in important.text
    child_kinds = [child.kind for child in important.children]
    assert "paragraph" in child_kinds and "list" in child_kinds
    assert important.children[-1].items == ["列表一", "列表二"]


def test_parser_supports_code_block_quote_and_directive_fence_inside_code():
    markdown = """:::important
正文前

```python
# :::warning 这是代码里的字符，不能当作结束围栏
print(":::")
```

> 引用内容

1. 步骤一
2. 步骤二
:::

后续段落
"""
    parsed = parse_markdown(markdown)
    blocks = [b for b in parsed.blocks if b.kind != "block"]
    assert any(b.kind == "paragraph" and "后续段落" in b.text for b in blocks)
    block = next(b for b in parsed.blocks if b.kind == "block")
    assert block.variant == "important"
    child_kinds = [child.kind for child in block.children]
    assert "code" in child_kinds and "quote" in child_kinds and "list" in child_kinds
    code_block = next(child for child in block.children if child.kind == "code")
    assert ":::warning" in code_block.text

    wechat = render_wechat_html(markdown)
    assert "<pre style=" in wechat
    assert "print(&quot;:::&quot;)</code>" in wechat


def test_unclosed_block_degrades_without_breaking_following_structure():
    markdown = """## 标题

:::warning
未闭合的风险内容

## 后面的标题

后面仍然应该被解析为标题与段落。
"""
    parsed = parse_markdown(markdown)
    assert any("未闭合" in message and "warning" in message for message in parsed.warnings)
    headings = [b.text for b in parsed.blocks if b.kind == "heading"]
    assert headings == ["标题", "后面的标题"]
    paragraphs = [b.text for b in parsed.blocks if b.kind == "paragraph"]
    assert any("后面仍然应该被解析为标题与段落" in text for text in paragraphs)
    # 未闭合块按普通文本输出，不吞掉后续内容
    rendered = render_wechat_html(markdown)
    assert "未闭合的风险内容" in rendered
    assert "后面仍然应该被解析为标题与段落" in rendered
    assert ":::" in rendered  # 原始围栏行作为普通文本保留


def test_unsupported_block_degrades_to_plain_content_with_warning():
    markdown = """:::unknown type="x"
未知块的**正文**保留
:::

:::callout type="danger"
不支持的 callout 类型
:::

:::callout
缺少 type 的 callout
:::

:::callout type="important"
合法重点提示
:::
"""
    parsed = parse_markdown(markdown)
    assert len(parsed.warnings) == 3
    assert all("已降级为普通内容" in message for message in parsed.warnings)
    blocks = [b for b in parsed.blocks if b.kind == "block"]
    assert [b.variant for b in blocks] == ["important"]
    html = render_wechat_html(markdown)
    assert "未知块的<strong>正文</strong>保留" in html
    assert "不支持的 callout 类型" in html
    assert "缺少 type 的 callout" in html
    assert "合法重点提示" in html


def test_xss_and_attribute_injection_are_escaped():
    markdown = ''':::callout type="important" onmouseover="alert(1)"
<script>alert(1)</script>
<img src=x onerror="alert(1)">
[危险链接](javascript:alert(1))
:::

:::opinion
<iframe src="https://evil.example"></iframe>
:::
'''
    from mediaflow.publishers.renderers import get_renderer

    for platform in ("generic", "wechat", "zhihu", "wordpress"):
        rendered = get_renderer(platform).render(markdown, title="XSS", theme="default")
        data = rendered.to_dict()
        html = data["platform_html"] if platform != "generic" else data["preview_html"]
        # 原始 HTML 不执行：脚本标签被转义、事件属性不成为真实标签属性、javascript: 不成为可点击协议
        assert "<script>" not in html
        assert "<iframe" not in html
        assert not re.search(r"<[a-z][^>]*\sonerror\s*=", html, flags=re.I)
        assert not re.search(r"<[a-z][^>]*\sonmouseover\s*=", html, flags=re.I)
        assert not re.search(r'href="javascript:', html, flags=re.I)
        assert "&lt;script&gt;" in html


# ---- 渲染：五种主题、公众号内联样式、WordPress 语义化、通用独立 CSS ----

def test_five_themes_render_blocks_with_distinct_visual_styles():
    platform_htmls: dict[str, str] = {}
    texts: list[str] = []
    for theme in THEMES:
        html = render_wechat_html(BLOCK_SAMPLE, theme=theme)
        platform_htmls[theme] = html
        texts.append(render_plain_text("标题", BLOCK_SAMPLE))

        # 五种块全部以 data-mf-block 渲染，并带内联样式（不依赖 class）
        for variant, label in BLOCK_LABELS.items():
            assert f'data-mf-block="{variant}"' in html
            assert label in html
        style = block_style(theme, "important")
        container_style = "".join(f"{k}:{v};" for k, v in style["container"].items())
        assert f'<section data-mf-block="important" style="{container_style}">' in html

    # 主题切换不改可见正文，但样式确实不同（边框/圆角/背景/字体/字距）
    normalized = {strip_tags(html) for html in platform_htmls.values()}
    assert len(normalized) == 1
    assert len(set(platform_htmls.values())) == 5

    default_style = block_style("default", "important")["container"]
    clean_style = block_style("clean", "important")["container"]
    serif_style = block_style("serif", "important")["container"]
    magazine_style = block_style("magazine", "important")["container"]
    minimal_style = block_style("minimal", "important")["container"]

    # 每种主题在左侧边框/圆角/内边距/背景/字体层次上有明显差异
    assert default_style["border-left"] == "4px solid #f59e0b"
    assert default_style["border-radius"] == "8px"
    assert default_style["background"] == "#fffbeb"
    assert default_style["padding"] == "12px 16px"

    assert clean_style["border-radius"] == "0px"
    assert clean_style["background"] == "#ffffff"
    assert clean_style["padding"] == "10px 14px"
    assert "border-top" in clean_style  # clean 主题额外细边框

    assert serif_style["border-radius"] == "4px"
    assert serif_style["background"] == "#faf7f2"
    assert "Songti SC" in serif_style["font-family"]
    assert serif_style["padding"] == "14px 18px"

    assert magazine_style["border-left"] == "6px solid #f59e0b"
    assert magazine_style["border-radius"] == "0px"
    assert block_style("magazine", "important")["title"]["font-weight"] == "800"
    assert block_style("magazine", "important")["title"]["letter-spacing"] == "1px"

    assert minimal_style["background"] == "transparent"
    assert minimal_style["border-radius"] == "0px"
    assert minimal_style["padding"] == "8px 12px"
    assert "border-top" in minimal_style

    # 变体之间强调色/底色不同
    variant_colors = {block_style("default", v)["container"]["border-left"] for v in BLOCK_VARIANTS}
    assert len(variant_colors) == len(BLOCK_VARIANTS)


def test_wechat_uses_inline_styles_and_generic_uses_standalone_css():
    wechat = render_wechat_html(BLOCK_SAMPLE, theme="clean")
    assert 'data-mf-block="important" style="' in wechat
    assert "<aside" not in wechat  # 公众号使用 section + 内联样式
    assert platform_class_count(wechat) == 0  # 不依赖 class 选择器

    document = render_standalone_html("排版块", BLOCK_SAMPLE, theme="serif")
    assert document.startswith("<!DOCTYPE html>")
    assert '<aside class="mf-block mf-block-important" data-block="important" role="note">' in document
    assert '<p class="mf-block-title">重点提示</p>' in document
    # 通用 HTML 使用独立 CSS（<style> 中定义 aside.mf-block 规则），不写内联样式
    assert "aside.mf-block-important{" in document
    assert '<aside class="mf-block mf-block-important" style="' not in document
    assert "font-family:Georgia,'Songti SC'" in document


def platform_class_count(html: str) -> int:
    """统计带 class 属性的标签数量（公众号输出不应依赖 class）。"""
    return len(re.findall(r"<[a-z][^>]*\sclass=", html, flags=re.I))


def test_wordpress_uses_semantic_structure_and_declares_theme_degradation():
    wp = render_wordpress_html(BLOCK_SAMPLE, theme="magazine")
    assert wp.startswith('<div class="mf-wp mf-theme-magazine">')
    assert '<aside class="mf-block mf-block-warning" data-block="warning" role="note">' in wp
    assert '<p class="mf-block-title">风险提示</p>' in wp
    assert '<div class="mf-block-body">' in wp
    # 语义化结构不写内联样式，视觉交给站点主题
    assert 'class="mf-block mf-block-warning" data-block="warning" role="note" style=' not in wp

    from mediaflow.publishers.renderers import get_renderer

    capability = get_renderer("wordpress").capabilities().to_dict()
    assert capability["supports"]["structured_blocks"] is True
    assert capability["html_mode"] == "semantic_html"
    assert any("语义化" in item for item in capability["degradations"])


# ---- 平台降级：X / 小红书纯文本、Markdown 导出 ----

def test_x_and_xiaohongshu_degrade_blocks_to_plain_text_with_labels():
    for platform in ("x", "xiaohongshu"):
        from mediaflow.publishers.renderers import get_renderer

        result = get_renderer(platform).render(BLOCK_SAMPLE, title="标题", theme="default")
        text = result.text
        for label in BLOCK_LABELS.values():
            assert f"【{label}】" in text
        assert ":::" not in text
        assert "**" not in text
        assert result.capabilities.supports["structured_blocks"] is False
        assert any("结构化提示块降级" in item for item in result.capabilities.degradations)
        assert "顺序写速度提升 42%" in text


def test_markdown_export_keeps_original_block_syntax_and_content():
    from mediaflow.publishers.renderers import get_renderer

    # 本地 Markdown 导出：保留原始扩展语法，普通 Markdown 编辑器仍可读
    data = format_for_platform("local_markdown", "排版块", BLOCK_SAMPLE)
    assert data["format"] == "markdown"
    assert BLOCK_SAMPLE.strip() in data["content"]
    assert ':::callout type="important"' in data["content"]
    assert ":::takeaway" in data["content"]
    assert data["images"] == []

    result = get_renderer("generic").render(BLOCK_SAMPLE, title="排版块", theme="default")
    assert result.markdown == BLOCK_SAMPLE


async def test_render_api_reports_catalog_blocks_and_degradation_warnings(client):
    resp = await client.get("/api/v1/render/catalog")
    assert resp.status_code == 200
    body = resp.json()
    assert [item["variant"] for item in body["blocks"]] == list(BLOCK_VARIANTS)
    assert body["blocks"][0]["label"] == "重点提示"
    assert ':::callout type="important"' in body["blocks"][0]["syntax"]
    platforms = {item["platform"]: item for item in body["platforms"]}
    assert platforms["wechat"]["supports"]["structured_blocks"] is True
    assert platforms["wordpress"]["supports"]["structured_blocks"] is True
    assert platforms["x"]["supports"]["structured_blocks"] is False
    assert platforms["xiaohongshu"]["supports"]["structured_blocks"] is False

    # 未闭合/不支持的块在渲染结果里带 warning，不静默丢弃
    degraded = await _render(
        client,
        markdown=":::mystery\n内容\n:::\n\n:::warning\n未闭合",
        title="降级",
        platform="wechat",
    )
    assert any("不支持的扩展块" in item for item in degraded["warnings"])
    assert any("未闭合的扩展块" in item for item in degraded["warnings"])
    assert degraded["markdown"].startswith(":::mystery")
    assert "内容" in degraded["platform_html"]


async def test_blocks_render_identically_in_editor_preview_and_publish_center(client):
    created = await client.post(
        "/api/v1/articles", json={"title": "结构化块验收", "content": BLOCK_SAMPLE}
    )
    assert created.status_code == 200, created.text
    article_id = created.json()["id"]

    for platform, theme in (("wechat", "clean"), ("wordpress", "serif"), ("zhihu", "magazine")):
        rendered = await _render(
            client,
            markdown=BLOCK_SAMPLE,
            title="结构化块验收",
            platform=platform,
            theme=theme,
        )
        published_resp = await client.post(
            "/api/v1/publish/preview",
            json={"article_id": article_id, "platform": platform, "options": {"theme": theme}},
        )
        assert published_resp.status_code == 200, published_resp.text
        published = published_resp.json()
        assert published["html"] == rendered["platform_html"]
        assert published["preview_html"] == rendered["preview_html"]
        assert published["text"] == rendered["text"]
        assert published["markdown"] == BLOCK_SAMPLE


def test_images_and_links_inside_blocks_are_collected():
    markdown = """:::info
![块内图片](/files/images/2026/12/demo.png)

参考 [文档](https://example.com/docs)。
:::
"""
    parsed = parse_markdown(markdown)
    assert [img["url"] for img in parsed.images] == ["/files/images/2026/12/demo.png"]
    assert [link["url"] for link in parsed.links if link["url"].startswith("http")] == [
        "https://example.com/docs"
    ]


def test_writing_and_deai_prompts_include_structured_block_constraints():
    root = Path(__file__).resolve().parents[1] / "mediaflow" / "prompts"
    for name in ("article.j2", "technical.j2"):
        content = (root / name).read_text(encoding="utf-8")
        assert ':::callout type="important"' in content
        for variant in (":::opinion", ":::info", ":::warning", ":::takeaway"):
            assert variant in content
        assert "普通段落" in content and "强行包装" in content
        assert "作者观点" in content and "事实" in content
        assert "风险提示" in content and "依据" in content
    deai = (root / "deai.j2").read_text(encoding="utf-8")
    assert ":::callout" in deai and "原样保留" in deai
    faithful = (root / "faithful.j2").read_text(encoding="utf-8")
    assert ":::" in faithful and "原样保留" in faithful
