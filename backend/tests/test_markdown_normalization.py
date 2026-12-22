"""Markdown 输出规范化与公众号排版质量验收。

覆盖用户列出的 12 项：错误转义的标题/图片/链接修复、代码块/行内代码/数学公式保留、
合法 Markdown 不变、::: 块嵌套与未闭合、公众号 HTML、图片路径异常、预览与发布一致。
"""

from __future__ import annotations

from mediaflow.publishers.formatting import parse_markdown, render_wechat_html
from mediaflow.publishers.markdown_normalizer import normalize_markdown
from mediaflow.publishers.markdown_validation import (
    ImageValidationContext,
    analyze_markdown,
    validate_markdown_images,
)


def test_escaped_h3_heading_is_repaired():
    result = normalize_markdown("正文\n\n\\### 标题\n\n内容")
    assert result.normalized == "正文\n\n### 标题\n\n内容"
    assert [(c.kind, c.before, c.after) for c in result.changes] == [
        ("heading_escape", "\\### 标题", "### 标题")
    ]
    assert result.diff


def test_escaped_h2_reference_heading_is_repaired():
    result = normalize_markdown("\\## 参考来源\n\n- https://example.com")
    assert result.normalized == "## 参考来源\n\n- https://example.com"
    assert result.changes[0].kind == "heading_escape"


def test_escaped_image_markdown_is_repaired():
    result = normalize_markdown("正文\n\n\\![架构图]\\(/files/images/test.png\\)")
    assert result.normalized == "正文\n\n![架构图](/files/images/test.png)"
    assert result.changes[0].kind == "image_escape"
    html = render_wechat_html(result.normalized)
    assert 'src="/files/images/test.png"' in html
    assert "<figcaption" in html and "架构图" in html


def test_escaped_link_markdown_is_repaired():
    result = normalize_markdown("参考 \\[文档\\]\\(https://example.com\\) 结束")
    assert result.normalized == "参考 [文档](https://example.com) 结束"
    assert result.changes[0].kind == "link_escape"
    html = render_wechat_html(result.normalized)
    assert '<a href="https://example.com"' in html


def test_code_block_content_is_never_rewritten():
    markdown = """```python
\\### 不是标题
\\![不是图片]\\(x\\)
\\[不是链接\\]\\(https://example.com\\)
```

`\\### 行内代码` 与 `\\![fig]\\(x\\)`
"""
    result = normalize_markdown(markdown)
    assert result.changed is False
    assert result.normalized == markdown
    html = render_wechat_html(markdown)
    assert "\\### 不是标题" in html
    assert "`\\### 行内代码`" not in html  # 行内代码渲染为 code 标签，文本原样
    assert "\\### 行内代码" in html


def test_inline_code_and_math_formulas_are_preserved():
    markdown = """正文里的 `\\### 标题` 与 $a\\*b$ 行内公式。

$$
\\### 公式块内内容
E = mc^2
$$
"""
    result = normalize_markdown(markdown)
    assert result.changed is False
    assert result.normalized == markdown
    assert result.issues == []


def test_valid_markdown_is_unchanged():
    markdown = """## 二级标题

正文包含**加粗**、[链接](https://example.com) 与 `code`。

> 引用

```python
print("hello")
```

![架构图](https://cdn.example.com/a.png)

## 参考来源

- 来源 A
"""
    result = normalize_markdown(markdown)
    assert result.changed is False
    assert result.normalized == markdown
    assert result.changes == []
    assert result.diff == []


def test_nested_directives_are_supported_and_unclosed_directive_is_reported():
    nested = """:::important
外层

:::info
内层说明
:::

结尾
:::
"""
    result = normalize_markdown(nested)
    assert result.issues == []
    assert result.normalized == nested
    parsed = parse_markdown(nested)
    outer = [block for block in parsed.blocks if block.kind == "block"]
    assert [block.variant for block in outer] == ["important"]
    assert [block.variant for block in outer[0].children if block.kind == "block"] == [
        "info"
    ]

    unclosed = ":::warning\n未闭合的风险内容\n\n## 后续标题"
    result = normalize_markdown(unclosed)
    assert any(
        issue["code"] == "unclosed_directive" and issue["severity"] == "error"
        for issue in result.issues
    )
    # 不静默删除内容：后续标题仍在原文中
    assert "## 后续标题" in result.normalized


def test_duplicate_references_and_extra_blank_lines_are_normalized():
    markdown = """## 参考来源

- A

## 正文

内容



## 参考来源

- B
- A
"""
    result = normalize_markdown(markdown)
    assert result.normalized == "## 参考来源\n\n- A\n- B\n\n## 正文\n\n内容\n"
    assert any(change.kind == "duplicate_reference" for change in result.changes)
    assert any(change.kind == "blank_lines" for change in result.changes)
    assert "- A" in result.normalized and "- B" in result.normalized


def test_wechat_html_uses_theme_styles_and_consistent_structure():
    markdown = """# 一级标题

## 二级标题

正文段落。

![架构图](https://cdn.example.com/a.png)

> 引用内容

:::opinion
我的判断是这里需要权衡。
:::

```python
print("hello")
```

## 参考来源

- [来源](https://example.com)
"""
    html = render_wechat_html(markdown, theme="default")
    assert html.startswith('<section id="mediaflow-wechat-content"')
    assert '<h1 style="font-size:24px' in html
    assert '<h2 style="font-size:20px' in html
    assert '<p style="font-size:16px;line-height:1.9' in html
    assert "max-width:100%;height:auto" in html
    assert "<figcaption" in html and "架构图" in html
    assert 'data-mf-block="opinion"' in html
    assert "<blockquote style=" in html
    assert "<pre style=" in html
    assert 'data-mf-ref="1"' in html  # 参考来源列表有统一排版标记
    assert '<a href="https://example.com"' in html


def test_invalid_images_are_blocked_and_removed_from_render_copy():
    context = ImageValidationContext(
        allowed_urls={"https://cdn.example.com/a.png", "/files/images/missing.png"},
        excluded_urls={"https://cdn.example.com/sponsor.png"},
        excluded_reasons={"https://cdn.example.com/sponsor.png": "推广图片"},
        local_exists={"/files/images/missing.png": False},
    )
    markdown = """## 正文

![正常配图](https://cdn.example.com/a.png)

![缺失本地图](/files/images/missing.png)

![赞助图](https://cdn.example.com/sponsor.png)

![未知图](https://evil.example.com/x.png)

![重复配图](https://cdn.example.com/a.png)

![非法地址](javascript:alert(1))
"""
    direct = validate_markdown_images(markdown, context=context)
    assert direct["ok"] is False
    codes = {item["code"] for item in direct["findings"] if item["blocked"]}
    assert {
        "local_image_missing",
        "excluded_image",
        "unknown_image_source",
        "duplicate_image",
        "invalid_image_url",
    } <= codes

    report = analyze_markdown(markdown, image_context=context)
    assert report["image_report"]["invalid"] == 5
    assert any("图片：" in message for message in report["errors"])
    # 原文保留全部内容（不静默删除），渲染副本只包含合法图片
    assert "![缺失本地图](/files/images/missing.png)" in report["normalized_markdown"]
    assert "![正常配图](https://cdn.example.com/a.png)" in report["render_markdown"]
    for blocked in (
        "![缺失本地图]",
        "![赞助图]",
        "![未知图]",
        "![重复配图]",
        "![非法地址]",
    ):
        assert blocked not in report["render_markdown"]


async def test_render_preview_and_publish_preview_share_normalized_markdown(client):
    markdown = """## 排版验收

正文中的 \\[文档\\]\\(https://example.com\\)。

\\### 错误标题

\\![架构图]\\(https://cdn.example.com/a.png\\)
"""
    created = await client.post(
        "/api/v1/articles",
        json={"title": "规范化验收", "content": markdown},
    )
    assert created.status_code == 200, created.text
    article_id = created.json()["id"]

    rendered = await client.post(
        "/api/v1/render/preview",
        json={
            "markdown": markdown,
            "title": "规范化验收",
            "platform": "wechat",
            "theme": "default",
        },
    )
    assert rendered.status_code == 200, rendered.text
    render_data = rendered.json()
    published = await client.post(
        "/api/v1/publish/preview",
        json={
            "article_id": article_id,
            "platform": "wechat",
            "options": {"theme": "default"},
        },
    )
    assert published.status_code == 200, published.text
    publish_data = published.json()

    for key in ("html", "preview_html", "text", "markdown", "normalization"):
        assert publish_data[key] == render_data["platform_html" if key == "html" else key]
    assert render_data["normalization"]["changed"] is True
    assert "\\### 错误标题" in render_data["normalization"]["original"]
    assert "### 错误标题" in render_data["normalization"]["normalized"]
    assert render_data["normalization"]["diff"]
    assert "<h3" in render_data["platform_html"]
    assert 'src="https://cdn.example.com/a.png"' in render_data["platform_html"]
    assert render_data["markdown"] == publish_data["markdown"]


async def test_api_preview_reports_blocked_image_and_does_not_render_it(client):
    markdown = "## 图片检查正文\n\n![可疑图片](javascript:alert(1))\n"
    response = await client.post(
        "/api/v1/render/preview",
        json={"markdown": markdown, "title": "图片检查", "platform": "wechat"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["errors"], "非法图片地址必须阻断发布预览"
    assert any("图片：" in message for message in data["errors"])
    assert "javascript:" not in data["platform_html"]
    assert data["image_report"]["invalid"] == 1
    assert data["structure"]["ok"] is True



def test_escaped_bold_and_heading_formatting_are_repaired():
    markdown = "\\## \\*\\*启动数字\\*\\*怎么读\n\n这是\\*\\*加粗\\*\\*文本，另一个 \\**强调\\**。"
    result = normalize_markdown(markdown)
    assert result.normalized == "## **启动数字**怎么读\n\n这是**加粗**文本，另一个 **强调**。"
    assert [change.kind for change in result.changes] == [
        "heading_escape",
        "bold_escape",
        "bold_escape",
        "bold_escape",
    ]
    html = render_wechat_html(result.normalized)
    assert "<h2" in html and "<strong>启动数字</strong>" in html
    assert "<strong>加粗</strong>" in html and "<strong>强调</strong>" in html


def test_escaped_table_pipes_are_repaired_as_a_table_block():
    markdown = """\\| 指标 \\| 数值 \\|
\\| --- \\| --- \\|
\\| 文件数 \\| 770 \\|
\\| 启动耗时 \\| 0.9 秒 \\|"""
    result = normalize_markdown(markdown)
    assert result.normalized == """| 指标 | 数值 |
| --- | --- |
| 文件数 | 770 |
| 启动耗时 | 0.9 秒 |"""
    assert [change.kind for change in result.changes] == ["table_escape"] * 4
    html = render_wechat_html(result.normalized)
    assert "<table" in html and "<th" in html and "0.9 秒" in html


def test_escaped_list_markers_are_repaired_but_inline_literals_are_preserved():
    markdown = """\\- 无序项
\\* 星号项
\\+ 加号项
1\\. 有序项
\\2. 另一种有序项

正文里的 \\*字面量星号\\*、C\\# 与 x \\| y 保持原样。"""
    result = normalize_markdown(markdown)
    assert result.normalized == """- 无序项
* 星号项
+ 加号项
1. 有序项
2. 另一种有序项

正文里的 \\*字面量星号\\*、C\\# 与 x \\| y 保持原样。"""
    assert [change.kind for change in result.changes] == ["list_escape"] * 5
    html = render_wechat_html(result.normalized)
    assert "<ul" in html and "<ol" in html


def test_valid_table_escaped_pipe_and_code_math_are_preserved():
    markdown = """| 表达式 | 结果 |
| --- | --- |
| A \\| B | 保留 |
| `a \\*\\* b` | 行内代码 |
| $x \\| y$ | 行内公式 |

正文保留 \\*单星字面量\\*、C\\# 与 x \\| y，代码块保留原文：

```text
\\## 代码标题
\\*\\*代码加粗\\*\\*
\\| 代码表格 \\|
```

$$
\\*\\*公式块\\*\\*
$$"""
    result = normalize_markdown(markdown)
    assert result.changed is False
    assert result.normalized == markdown
