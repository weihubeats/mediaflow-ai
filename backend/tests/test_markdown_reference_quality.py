"""Markdown 规范化、参考来源生成与引用质量校验回归测试。

覆盖：
- 错误转义修复（标题/粗体/列表/链接/图片/引用/表格）与合法转义/代码/公式保护；
- 解析器级（parse_markdown）正确性与规范化幂等；
- GitHub README 真实 blob URL + 真实 README 行号（组合正文偏移映射）；
- 参考来源去重、简洁上限、伪来源过滤、普通网页真实 URL；
- 引用质量校验（URL/标题/路径/行号/证据对应/重复章节）。
"""

from __future__ import annotations

import re

from mediaflow.pipeline.fact_evidence import (
    build_documents,
    build_fact_references,
    format_reference_line,
    validate_reference_quality,
    verify_facts,
)
from mediaflow.pipeline.stages import _merge_references
from mediaflow.pipeline.validators import normalize_article_punctuation
from mediaflow.publishers.formatting import parse_markdown
from mediaflow.publishers.markdown_normalizer import (
    normalize_markdown,
    strip_reference_sections,
)
from mediaflow.sources.github.provider import _compose_content


def test_escaped_markdown_repaired_parser_level_and_idempotent():
    sample = (
        "\\### 小节标题\n\n"
        "\\*\\*加粗文字\\*\\* 与 \\[链接\\]\\(https://example.com/a\\) "
        "以及 !\\[图\\]\\(https://example.com/a.png\\)\n\n"
        "\\- 列表项一\n"
        "\\- 列表项二\n\n"
        "\\> 引用内容\n\n"
        "| 列A | 列B |\n"
        "| --- | --- |\n"
        "| 值1 | 值2 |\n\n"
        "正文保留 \\*字面星号\\* 与 `\\### 行内代码` 与 $a \\* b$。\n\n"
        "```python\n"
        "\\### 代码块内不改\n"
        "```\n"
    )
    result = normalize_markdown(sample)
    text = result.normalized
    assert text.startswith("### 小节标题")
    assert "**加粗文字**" in text
    assert "[链接](https://example.com/a)" in text
    assert "![图](https://example.com/a.png)" in text
    assert "- 列表项一" in text and "- 列表项二" in text
    assert "> 引用内容" in text
    # 合法转义、行内代码、公式与代码块原样保留
    assert "\\*字面星号\\*" in text
    assert "`\\### 行内代码`" in text
    assert "$a \\* b$" in text
    assert "```python\n\\### 代码块内不改\n```" in text

    # 解析器级校验：标题/列表/表格/代码块被正确识别，链接图片可提取
    parsed = parse_markdown(text)
    kinds = [block.kind for block in parsed.blocks]
    assert "heading" in kinds and "list" in kinds and "table" in kinds and "code" in kinds
    heading = next(block for block in parsed.blocks if block.kind == "heading")
    assert heading.level == 3 and heading.text == "小节标题"
    list_block = next(block for block in parsed.blocks if block.kind == "list")
    assert list_block.items == ["列表项一", "列表项二"]
    assert {link["url"] for link in parsed.links} >= {"https://example.com/a"}
    assert {image["url"] for image in parsed.images} >= {"https://example.com/a.png"}
    code_block = next(block for block in parsed.blocks if block.kind == "code")
    assert "\\### 代码块内不改" in code_block.text

    # 幂等：再次规范化不再产生变化
    second = normalize_markdown(text)
    assert second.normalized == text
    assert second.changed is False


def test_normalizer_preserves_already_correct_markdown():
    markdown = (
        "## 正确标题\n\n"
        "这是 **加粗** 与 [链接](https://example.com/path_(x))，"
        "保留 \\*字面星号\\* 和 `inline \\* code`。\n\n"
        "- 列表一\n- 列表二\n\n"
        "> 引用\n\n"
        "| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
        "```js\nconst x = '\\\\n';\n```\n\n"
        "$$E = mc^2$$\n"
    )
    result = normalize_markdown(markdown)
    assert result.normalized == markdown
    assert result.changed is False


def test_strip_reference_sections_removes_h2_h3_and_keeps_code_fence():
    content = (
        "## 正文\n\n"
        "正文内容\n\n"
        "```markdown\n## 参考来源\n- 代码块里的示例\n```\n\n"
        "### 参考来源\n\n- [旧来源](https://old.example.com)\n\n"
        "## 结尾\n\n"
        "收尾段落\n\n"
        "## 参考资料\n\n- [另一个](https://other.example.com)\n"
    )
    body, removed = strip_reference_sections(content)
    assert removed == 2
    assert "## 正文" in body and "## 结尾" in body
    assert "收尾段落" in body
    assert "## 参考来源" in body  # 代码块内示例保留
    assert "旧来源" not in body and "另一个" not in body
    # 再次执行幂等
    body_again, removed_again = strip_reference_sections(body)
    assert removed_again == 0 and body_again == body


def _github_source_with_readme() -> dict:
    repo = {"full_name": "o/r", "description": "demo", "topics": ["ai"]}
    readme = "# Demo\n\n支持 100 个节点。\n\n## 性能\n\n启动 0.9 秒。\n"
    content = _compose_content(repo, readme)
    offset = content[: content.rfind(readme)].count("\n")
    return {
        "id": "s1",
        "url": "https://github.com/o/r",
        "title": "o/r",
        "source_type": "github",
        "content": content,
        "markdown_content": content,
        "metadata": {
            "branch": "main",
            "commit_sha": "abc1234",
            "repo_url": "https://github.com/o/r",
            "readme_path": "README.md",
            "readme_line_offset": offset,
            "readme_line_count": readme.count("\n") + 1,
        },
        "analysis": {
            "repo_url": "https://github.com/o/r",
            "branch": "main",
            "commit_sha": "abc1234",
            "sampling": {"files": []},
            "evidence_index": [],
            "sections": [
                {
                    "key": "overview",
                    "title": "项目概览",
                    "content": "支持 100 个节点。",
                    "evidence": [
                        {
                            "kind": "readme",
                            "ref": "README",
                            "path": "README.md",
                            "line_start": 1,
                            "line_end": 2,
                        }
                    ],
                }
            ],
        },
    }


def test_build_documents_maps_readme_offset_to_real_readme_lines():
    source = _github_source_with_readme()
    docs, _paths, _summaries = build_documents([source])
    readme_docs = [doc for doc in docs if doc.file_path == "README.md" and not doc.is_report]
    target = next(doc for doc in readme_docs if "支持 100 个节点" in doc.text)
    # README 第 3 行才是「支持 100 个节点」，不是组合正文的第 11 行
    assert target.line_start == 3 and target.line_end == 3
    assert target.url == "https://github.com/o/r/blob/abc1234/README.md"
    # 组合正文里的仓库标题/描述不属于 README，不冒充 README 行号
    header_docs = [doc for doc in docs if doc.location == "仓库信息"]
    assert header_docs and all(doc.file_path == "" for doc in header_docs)
    # 分析报告章节标记为 report，不进入参考来源
    report_docs = [doc for doc in docs if doc.is_report]
    assert report_docs and all(doc.location.startswith("分析报告") for doc in report_docs)


def test_github_readme_reference_uses_real_blob_url_and_line_numbers():
    source = _github_source_with_readme()
    facts = verify_facts(
        [
            {
                "fact_id": "f1",
                "fact_text": "支持 100 个节点",
                "evidence": {
                    "evidence_type": "README",
                    "source_excerpt": "支持 100 个节点",
                },
            }
        ],
        [source],
    )
    assert facts[0]["verification_status"] == "VERIFIED"
    refs = build_fact_references(facts, [source])
    lines = [format_reference_line(ref) for ref in refs]
    readme_lines = [line for line in lines if "README.md" in line]
    assert len(readme_lines) == 1
    assert "https://github.com/o/r/blob/abc1234/README.md#L3" in readme_lines[0]
    assert "https://github.com/o/r#L" not in "\n".join(lines)
    assert all("分析报告" not in line for line in lines)

    # 旧数据里 source_url 是仓库首页 + file_path + commit_sha，也要升级为真实 blob 链接
    legacy_line = format_reference_line(
        {
            "title": "o/r",
            "url": "https://github.com/o/r",
            "file_path": "README.md",
            "line_start": 40,
            "line_end": 41,
            "commit_sha": "abc1234",
        }
    )
    assert "https://github.com/o/r/blob/abc1234/README.md#L40-L41" in legacy_line


def test_reference_generation_dedupes_homepage_and_keeps_concise():
    source = _github_source_with_readme()
    facts = [
        {
            "fact_id": "f1",
            "verification_status": "VERIFIED",
            "source_title": "o/r",
            "source_url": "https://github.com/o/r",
            "source_file_path": "README.md",
            "source_line_start": 3,
            "source_line_end": 3,
            "commit_sha": "abc1234",
            "evidence_type": "README",
            "source_location": "第 3-3 行（段落 5）",
        },
        {
            "fact_id": "f2",
            "verification_status": "VERIFIED",
            "source_title": "o/r - GitHub",
            "source_url": "https://github.com/o/r",
            "source_file_path": "README.md",
            "source_line_start": 7,
            "source_line_end": 7,
            "commit_sha": "abc1234",
            "evidence_type": "README",
            "source_location": "第 7-7 行（段落 7）",
        },
        {
            "fact_id": "f3",
            "verification_status": "VERIFIED",
            "source_title": "o/r",
            "source_url": "https://github.com/o/r",
            "source_file_path": "src/a.py",
            "source_line_start": 10,
            "source_line_end": 12,
            "commit_sha": "abc1234",
            "evidence_type": "SOURCE_CODE",
            "source_location": "src/a.py:10-12",
        },
    ]
    refs = build_fact_references(facts, [source])
    lines = [format_reference_line(ref) for ref in refs]
    # 同一 README 多个行号只保留一条；同一仓库首页只保留一条
    assert sum("README.md" in line for line in lines) == 1
    assert sum(line.count("https://github.com/o/r)") for line in lines) == 1
    assert len(refs) <= 8
    urls = [re.sub(r"#.*$", "", ref["url"]) for ref in refs]
    assert len(urls) == len(set(urls))

    merged = _merge_references(
        [
            {"title": "o/r", "url": "https://github.com/o/r", "source_type": "github"},
            {"title": "o/r 仓库", "url": "https://github.com/o/r/", "source_type": ""},
        ],
        refs,
    )
    merged_urls = [re.sub(r"#.*$", "", ref["url"]).rstrip("/") for ref in merged]
    assert merged_urls.count("https://github.com/o/r") == 1
    assert len(merged) <= 8


def test_reference_generation_filters_pseudo_report_sources():
    source = _github_source_with_readme()
    facts = [
        {
            "fact_id": "f1",
            "verification_status": "VERIFIED",
            "source_title": "o/r",
            "source_url": "https://github.com/o/r",
            "source_location": "分析报告 · 项目概览",
            "source_is_report": True,
            "commit_sha": "abc1234",
        },
        {
            "fact_id": "f2",
            "verification_status": "VERIFIED",
            "source_title": "o/r",
            "source_url": "https://github.com/o/r",
            "source_location": "分析报告 · 参考链接",
            "commit_sha": "abc1234",
        },
    ]
    refs = build_fact_references(facts, [source])
    lines = [format_reference_line(ref) for ref in refs]
    assert all("分析报告" not in line and "项目概览" not in line for line in lines)
    # 只保留来源本身的仓库首页，不产生伪来源条目
    assert lines == ["- [o/r](https://github.com/o/r)"]


def test_ordinary_web_source_keeps_real_url_without_fake_line_anchor():
    line = format_reference_line(
        {
            "title": "博客文章",
            "url": "https://blog.example.com/post-1",
            "file_path": "index.md",
            "line_start": 12,
            "line_end": 14,
        }
    )
    assert "https://blog.example.com/post-1" in line
    assert "#L12" not in line
    plain = format_reference_line(
        {"title": "博客文章", "url": "https://blog.example.com/post-1", "location": "正文第 2 段"}
    )
    assert plain == "- [博客文章（正文第 2 段）](https://blog.example.com/post-1)"


def test_validate_reference_quality_detects_problems():
    sources = [{"id": "s1", "url": "https://github.com/o/r", "title": "o/r", "source_type": "github"}]
    refs = [
        {"title": "o/r", "url": "", "source_type": "github"},  # 缺 URL
        {"title": "o/r", "url": "ftp://example.com/x"},  # 非 http(s)
        {"title": "other/repo", "url": "https://github.com/o/r", "source_type": "github"},  # 标题与目标不一致
        {
            "title": "o/r",
            "url": "https://github.com/o/r/blob/abc1234/src/b.py#L10",
            "file_path": "src/a.py",
            "line_start": 20,
            "line_end": 10,
        },  # 文件路径不一致 + 行号范围无效 + 锚点不一致
        {"title": "o/r", "url": "https://github.com/o/r", "location": "分析报告 · 项目概览"},  # 伪来源
        {"title": "o/r", "url": "https://github.com/o/r", "source_type": "github"},  # 重复
        {"title": "无关来源", "url": "https://unrelated.example.com/a"},  # 无对应证据
    ]
    content = "正文\n\n## 参考来源\n\n- A\n\n### 参考资料\n\n- B\n"
    report = validate_reference_quality(content, refs, facts=[], sources=sources)
    assert report["ok"] is False
    codes = {issue["code"] for issue in report["issues"]}
    assert {
        "missing_url",
        "invalid_url",
        "title_target_mismatch",
        "file_path_url_mismatch",
        "invalid_line_range",
        "line_anchor_mismatch",
        "pseudo_source",
        "duplicate_reference",
        "orphan_reference",
        "duplicate_reference_section",
    } <= codes


def test_validate_reference_quality_accepts_clean_references():
    sources = [
        {
            "id": "s1",
            "url": "https://github.com/o/r",
            "title": "o/r",
            "source_type": "github",
            "analysis": {
                "sampling": {
                    "files": [
                        {"path": "src/a.py", "content": "line1\nline2\nline3\n"},
                    ]
                }
            },
            "metadata": {"readme_path": "README.md", "readme_line_count": 20},
        }
    ]
    facts = [
        {
            "verification_status": "VERIFIED",
            "source_url": "https://github.com/o/r/blob/abc1234/README.md",
            "source_file_path": "README.md",
            "source_line_start": 3,
            "source_line_end": 3,
            "source_title": "o/r",
            "commit_sha": "abc1234",
        }
    ]
    refs = [
        {"title": "o/r", "url": "https://github.com/o/r", "source_type": "github"},
        {
            "title": "o/r",
            "url": "https://github.com/o/r/blob/abc1234/README.md#L3",
            "file_path": "README.md",
            "line_start": 3,
            "line_end": 3,
            "commit_sha": "abc1234",
        },
        {
            "title": "o/r",
            "url": "https://github.com/o/r/blob/abc1234/src/a.py#L1-L2",
            "file_path": "src/a.py",
            "line_start": 1,
            "line_end": 2,
            "commit_sha": "abc1234",
        },
    ]
    content = "正文\n\n## 参考来源\n\n- [o/r](https://github.com/o/r)\n"
    report = validate_reference_quality(content, refs, facts=facts, sources=sources)
    assert report["ok"] is True
    assert report["errors"] == 0
    assert report["checked"] == 3


def test_normalize_punctuation_handles_h3_reference_heading():
    content = (
        "正文最后一句。\n\n"
        "### 参考来源\n\n"
        "- [A](https://example.com/a)\n"
    )
    normalized = normalize_article_punctuation(content)
    assert "正文最后一句\n\n### 参考来源" in normalized
    assert "- [A](https://example.com/a)" in normalized
