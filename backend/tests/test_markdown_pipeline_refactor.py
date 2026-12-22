"""统一 Markdown 处理链路验收：四层模型、AST 校验、扩展块与 OpenIDEA 固定样本回归。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from mediaflow.markdown import (
    ModelRawOutput,
    process_markdown,
    validate_markdown_ast,
)
from mediaflow.markdown.normalizer import normalize_markdown
from mediaflow.publishers.formatting import format_for_platform
from mediaflow.publishers.markdown_validation import analyze_markdown, validate_markdown_structure

FIXTURE = Path(__file__).parent / "fixtures" / "openidea_quality_regression.json"


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_legal_markdown_survives_without_added_backslashes_and_normalization_is_idempotent():
    markdown = """## 章节标题

正文包含 **加粗**、_斜体_、`inline code`、[链接](https://example.com) 与 ![架构图](https://cdn.example.com/a.png)。

| 指标 | 数值 |
| --- | --- |
| 启动 | 0.9 秒 |

- 无序项一
- 无序项二

1. 有序项一
2. 有序项二

> 引用内容

```python
print("hello")
```

:::opinion
这是作者观点。
:::
"""
    normalized = normalize_markdown(markdown)
    assert normalized.changed is False
    assert normalized.normalized == markdown
    assert "\\\\##" not in normalized.normalized
    assert "\\\\*\\\\*" not in normalized.normalized
    assert "\\\\|" not in normalized.normalized
    assert "1\\\\." not in normalized.normalized
    assert "\\\\>" not in normalized.normalized
    assert "\\\\`" not in normalized.normalized
    assert "\\\\[" not in normalized.normalized
    # 重复执行规范化不新增、不叠加反斜杠
    second = normalize_markdown(normalized.normalized)
    assert second.changed is False
    assert second.normalized == normalized.normalized


def test_escaped_syntax_is_repaired_without_touching_literals_or_code():
    markdown = r"""\## \*\*标题\*\*

正文中的 \*\*加粗\*\* 与 \`code\`、\_\_重点\_\_，以及链接 \[文档\]\(https://example.com\)。

\- 列表项
1\. 有序项
\> 引用

```text
\## 代码里的标题
\*\*代码里的加粗\*\*
```
"""
    result = normalize_markdown(markdown)
    assert "## **标题**" in result.normalized
    assert "**加粗**" in result.normalized
    assert "`code`" in result.normalized
    assert "__重点__" in result.normalized
    assert "[文档](https://example.com)" in result.normalized
    assert "- 列表项" in result.normalized
    assert "1. 有序项" in result.normalized
    assert "> 引用" in result.normalized
    # 围栏代码块内原样保留
    assert "\\## 代码里的标题" in result.normalized
    assert "\\*\\*代码里的加粗\\*\\*" in result.normalized
    assert normalize_markdown(result.normalized).normalized == result.normalized


def test_ast_parser_builds_all_required_node_types_with_locations():
    markdown = """## 章节

段落 **加粗** 与 [链接](https://example.com)。

- 无序项
- 第二项

1. 有序项

| 指标 | 数值 |
| --- | --- |
| 启动 | 0.9 秒 |

> 引用

```python
print(1)
```

![架构图](https://cdn.example.com/a.png)

:::opinion
作者观点
:::
"""
    ast = validate_markdown_ast(markdown, main_title="独立主标题")
    assert ast["ok"] is True
    counts = ast["counts"]
    assert counts["headings"] == 1
    assert counts["paragraphs"] >= 1
    assert counts["lists"] == 2
    assert counts["tables"] == 1
    assert counts["code_blocks"] == 1
    assert counts["blockquotes"] == 1
    assert counts["links"] == 1
    assert counts["images"] == 1
    assert counts["extension_blocks"] == 1
    types = {node["type"] for node in ast["ast"]["nodes"]}
    assert {"heading", "paragraph", "list", "table", "blockquote", "code_block", "extension_block"} <= types
    assert all(node["start_line"] >= 1 for node in ast["ast"]["nodes"])


def test_ast_validation_reports_heading_rules_internal_ids_and_extension_errors_with_lines():
    invalid_heading = """# 我的主标题

## 我的主标题

### 正常 H3

#### 正常 H4

## 新章节

#### 直接跳到 H4
"""
    result = validate_markdown_structure(invalid_heading, main_title="我的主标题")
    codes = {item["code"] for item in result["issues"]}
    assert "heading_h1" in codes
    assert "duplicate_article_title" in codes
    assert any(
        item["code"] == "duplicate_article_title" and item["severity"] == "error"
        for item in result["issues"]
    )
    assert "heading_level_jump" in codes
    assert result["ok"] is False
    for item in result["issues"]:
        if item["code"] in {"heading_h1", "duplicate_article_title", "heading_level_jump"}:
            assert item["line"] >= 1
            assert item["message"]

    leak = "## 章节\n\n正文包含 fact_id 与 evidence_id，以及 ev-0001。\n"
    leak_result = validate_markdown_ast(leak, main_title="标题")
    assert leak_result["ok"] is False
    assert any(item["code"] == "internal_id_leak" for item in leak_result["errors"])

    unclosed = "## 章节\n\n:::warning\n未闭合内容\n"
    unclosed_result = validate_markdown_ast(unclosed)
    assert {item["code"] for item in unclosed_result["errors"]} >= {"unclosed_directive"}

    unsupported = "## 章节\n\n:::mystery\n内容\n:::\n"
    unsupported_result = validate_markdown_ast(unsupported)
    assert {item["code"] for item in unsupported_result["errors"]} >= {"unsupported_directive"}


def test_extension_blocks_are_unified_and_never_leak_raw_syntax_to_wechat_body():
    markdown = """## 章节

正文段落。

:::opinion
这是作者观点，包含 **加粗**。
:::

:::warning
风险提示。
:::
"""
    result = process_markdown(ModelRawOutput(markdown), title="扩展块文章", platform="wechat")
    assert result.normalized.content == markdown
    assert result.publication is not None
    assert result.publication.errors == []
    assert ":::" not in result.publication.markdown
    assert ":::" not in result.publication.content
    assert "data-mf-block=\"opinion\"" in result.publication.content
    assert "data-mf-block=\"warning\"" in result.publication.content
    assert "这是作者观点" in result.publication.content
    assert "**加粗**" in result.publication.markdown
    assert result.publication.extensions_converted

    # 不支持的扩展块必须阻断发布；未闭合块同理，且公众号正文不出现原始 :::
    unsupported = process_markdown(
        "## 章节\n\n:::mystery\n内容\n:::\n", title="坏扩展块", platform="wechat"
    )
    assert unsupported.publication is not None
    assert unsupported.publication.blocked is True
    assert any("不支持的扩展块" in message for message in unsupported.publication.errors)
    assert ":::" not in unsupported.publication.content

    unclosed = process_markdown(
        "## 章节\n\n:::warning\n未闭合\n", title="未闭合", platform="wechat"
    )
    assert unclosed.publication is not None
    assert unclosed.publication.blocked is True
    assert any("未闭合" in message for message in unclosed.publication.errors)
    assert ":::" not in unclosed.publication.content


def test_format_for_platform_blocks_unparseable_markdown():
    result = format_for_platform(
        "wechat",
        "坏内容",
        "## 章节\n\n```python\nprint(1)\n",
    )
    assert result["errors"]
    assert any("代码块围栏未闭合" in message for message in result["errors"])


async def test_openidea_fixture_full_markdown_chain_preserves_semantics(app, client: httpx.AsyncClient):
    data = _fixture()
    raw = (
        data["content"]
        .replace("## 先给结论", "\\## 先给结论", 1)
        .replace("OpenIDEA 是一个", "这是 \\*\\*核心判断\\*\\*。\n\nOpenIDEA 是一个", 1)
        + "\n:::opinion\n这是作者观点。\n:::\n\n1. 安装\n2. 启动\n"
    )
    raw_output = ModelRawOutput(raw)
    normalized = raw_output.normalize().content
    assert "\\##" not in normalized
    assert "\\*\\*" not in normalized
    assert "## 先给结论" in normalized
    assert "**核心判断**" in normalized
    assert ":::opinion" in normalized
    assert normalized.count("## ") == 4
    assert "| 打开项目 | 0.9 秒 | 3.1 秒 |" in normalized
    assert "1. 安装" in normalized and "2. 启动" in normalized

    # 生成文章落库：ArticleService 写入的是标准 Markdown，FinalArticle 与 DB 一致
    service = app.state.container.article_service
    article_id = await service.persist_generated_article(
        article_id=None,
        job_id="job-markdown-chain",
        title=data["title"],
        content=normalized,
        note="markdown chain regression",
    )
    article = await service.get(article_id)
    assert article.content == normalized
    version = await service.get_version(article_id, article.current_version_no)
    assert version.content == normalized

    # 编辑器加载：API 返回正文原样，不二次转义
    loaded = await client.get(f"/api/v1/articles/{article_id}")
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["content"] == normalized

    # 预览：统一 Markdown Parser AST；预览正文与 DB 语义一致
    rendered = await client.post(
        "/api/v1/render/preview",
        json={
            "markdown": normalized,
            "title": data["title"],
            "platform": "wechat",
            "theme": "default",
        },
    )
    assert rendered.status_code == 200, rendered.text
    render_data = rendered.json()
    assert render_data["markdown"] == normalized
    assert render_data["normalization"]["changed"] is False
    assert render_data["structure"]["ast"]["counts"]["h2"] == 4
    assert render_data["structure"]["ast"]["counts"]["tables"] == 1
    assert render_data["structure"]["ast"]["counts"]["lists"] == 1
    assert render_data["structure"]["ast"]["counts"]["extension_blocks"] == 1
    assert ":::" not in render_data["platform_html"]
    assert 'data-mf-block="opinion"' in render_data["platform_html"]
    assert "<h2" in render_data["platform_html"]
    assert "<strong>核心判断</strong>" in render_data["platform_html"]
    assert "<table" in render_data["platform_html"]

    # 发布预览与编辑预览共用同一份规范化 Markdown 与同一个渲染器
    published = await client.post(
        "/api/v1/publish/preview",
        json={"article_id": article_id, "platform": "wechat", "options": {"theme": "default"}},
    )
    assert published.status_code == 200, published.text
    publish_data = published.json()
    assert publish_data["markdown"] == normalized
    assert publish_data["html"] == render_data["platform_html"]
    assert ":::" not in publish_data["html"]

    # Markdown 导出保留同一份标准 Markdown（含扩展块语法与表格/列表/加粗）
    exported = await client.post(
        "/api/v1/publish/export",
        json={"article_id": article_id, "format": "markdown"},
    )
    assert exported.status_code == 200, exported.text
    location = exported.json()["location"]
    exported_text = (await app.state.container.storage.read(location)).decode("utf-8")
    assert exported_text.startswith(f"# {data['title']}\n\n")
    assert "\\##" not in exported_text
    assert "\\*\\*" not in exported_text
    assert ":::opinion" in exported_text
    assert "| 打开项目 | 0.9 秒 | 3.1 秒 |" in exported_text
    assert "1. 安装" in exported_text and "2. 启动" in exported_text
    assert "**核心判断**" in exported_text

    # 发布前校验：固定样本可解析且无阻断错误
    analysis = analyze_markdown(normalized, title=data["title"])
    assert analysis["errors"] == []
