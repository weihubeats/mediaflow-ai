"""GitHub README 章节语义识别与推广内容过滤（OpenIDEA 风格夹具）。

覆盖：多级标题 / 代码块伪标题 / 未闭合代码块 / 表格 / HTML 图片 / 无标题 README；
技术解读默认过滤赞助推广，商业模式文章可主动包含，用户可手动恢复；
原始 SourceDocument 永不删改，过滤结果可追溯。
"""

from __future__ import annotations

import httpx
import pytest
import respx

from mediaflow.pipeline.context import GenerationContext
from mediaflow.pipeline.stages import _writing_material_text, stage_source_analysis
from mediaflow.sources.github.markdown_sections import (
    ContentRole,
    collect_excluded_sections,
    parse_markdown_sections,
)
from mediaflow.sources.github.provider import GitHubProvider
from mediaflow.sources.material_view import build_material_view

REPO_API = "https://api.github.com/repos/openidea/openidea"
RAW_BASE = "https://raw.githubusercontent.com/openidea/openidea/main"

OPENIDEA_README = """# OpenIDEA

OpenIDEA 是一个开源的多模态知识库项目，帮助团队把分散的资料组织成可检索的知识网络。

## ✨ 核心功能

- 多模态检索：同时搜索文本、图片与音频
- 结构化笔记：支持块级引用与双向链接
- 协作空间：多人实时编辑

## 架构设计

系统由采集层、索引层与服务层组成。

| 层 | 职责 |
| --- | --- |
| 采集 | 抓取来源 |
| 索引 | 向量化 |

```python
# 代码块内的 Markdown 标记不是章节标题
## 这是假标题
print("hello")
```

## Demo 演示

![演示界面](docs/demo.png)

<img src="docs/ui.png" alt="界面截图" />

## 安装说明

```bash
pip install openidea
```

## Sponsors

感谢我们的赞助商支持！

[![赞助商](https://cdn.example.com/sponsor.png)](https://patreon.com/openidea)

### 商业服务

使用我们的企业版服务，立即注册享 8 折优惠码 OPENIDEA20，返利活动进行中。
[立即注册](https://example.com/ref/abc)

## 社区

加入 [Discord](https://discord.gg/openidea) 或 QQ群 123456，扫码进微信群。

## Badges

![License](https://img.shields.io/badge/license-MIT-blue)
![Stars](https://img.shields.io/star-history/openidea)

## 性能指标

在 100 个节点的测试集上，查询延迟低于 80ms。
"""

UNCLOSED_README = """# Broken

这是一段正文。

```python
print("never closed")

## 假标题：代码块未闭合

![伪造图片](docs/fake.png)
"""

NO_HEADING_README = """纯段落 README，没有任何标题。

![首页截图](docs/home.png)
"""


def _roles(sections):
    return {section.heading: section.content_role for section in sections}


# ---------------------------------------------------------------------------
# 解析器
# ---------------------------------------------------------------------------


def test_openidea_sections_structure_and_semantics():
    sections = parse_markdown_sections(OPENIDEA_README)
    roles = _roles(sections)
    assert roles["OpenIDEA"] == ContentRole.PROJECT_OVERVIEW.value
    assert roles["✨ 核心功能"] == ContentRole.FEATURE.value
    assert roles["架构设计"] == ContentRole.ARCHITECTURE.value
    assert roles["Demo 演示"] == ContentRole.DEMO.value
    assert roles["安装说明"] == ContentRole.INSTALLATION.value
    assert roles["Sponsors"] == ContentRole.SPONSOR.value
    assert roles["商业服务"] == ContentRole.PROMOTION.value
    assert roles["社区"] == ContentRole.COMMUNITY.value
    assert roles["Badges"] == ContentRole.BADGE.value
    assert roles["性能指标"] == ContentRole.PERFORMANCE.value

    # 代码块里的 ## 不是标题；其后的正文仍归属架构设计章节
    assert not any(section.heading == "这是假标题" for section in sections)
    arch = next(s for s in sections if s.heading == "架构设计")
    assert "这是假标题" in arch.raw_content
    assert "| 层 | 职责 |" in arch.raw_content  # 表格保留

    # 多级标题的父子关系与行号区间
    promo = next(s for s in sections if s.heading == "商业服务")
    assert promo.heading_level == 3
    assert promo.parent_section == "Sponsors"
    assert promo.start_line < promo.end_line
    assert all(s.start_line <= s.end_line for s in sections)

    # 图片：Markdown + HTML，均带作者原文行号
    demo = next(s for s in sections if s.heading == "Demo 演示")
    assert {img["url"] for img in demo.images} == {"docs/demo.png", "docs/ui.png"}
    assert any(img["source"] == "html" for img in demo.images)
    assert any(link["url"] == "https://discord.gg/openidea" for link in
               next(s for s in sections if s.heading == "社区").links)

    # 排除原因可追溯
    excluded = collect_excluded_sections(sections)
    assert {item["role"] for item in excluded} == {"SPONSOR", "PROMOTION"}
    assert all(item["reason"] and item["start_line"] for item in excluded)
    assert all(section.relevance == "excluded" for section in sections if section.exclusion_reason)


def test_unclosed_code_block_and_no_heading_readme():
    sections = parse_markdown_sections(UNCLOSED_README)
    assert len(sections) == 1
    assert sections[0].heading == "Broken"
    assert not any(s.heading.startswith("假标题") for s in sections)
    assert "docs/fake.png" in sections[0].raw_content
    # 代码块里的图片不应被识别为章节图片（原文仍保留在 raw_content）
    assert sections[0].images == []

    plain = parse_markdown_sections(NO_HEADING_README)
    assert len(plain) == 1
    assert plain[0].heading_level == 0
    assert plain[0].content_role in (
        ContentRole.PROJECT_OVERVIEW.value, ContentRole.UNKNOWN.value,
        ContentRole.SCREENSHOT.value,
    )
    assert plain[0].images[0]["url"] == "docs/home.png"


def test_ai_hint_cannot_override_rule_based_exclusion():
    sections = parse_markdown_sections(
        OPENIDEA_README,
        ai_role_hints={next(s for s in parse_markdown_sections(OPENIDEA_README)
                            if s.heading == "Sponsors").key: "FEATURE"},
    )
    sponsors = next(s for s in sections if s.heading == "Sponsors")
    assert sponsors.content_role == ContentRole.SPONSOR.value
    assert sponsors.exclusion_reason


# ---------------------------------------------------------------------------
# 素材视图与过滤策略
# ---------------------------------------------------------------------------


def _provider_images():
    return [
        {"url": "https://raw.githubusercontent.com/openidea/openidea/main/docs/demo.png",
         "source_url": "https://raw.githubusercontent.com/openidea/openidea/main/docs/demo.png",
         "alt": "演示界面", "source_path": "README.md"},
        {"url": "https://cdn.example.com/sponsor.png",
         "source_url": "https://cdn.example.com/sponsor.png",
         "alt": "赞助商", "source_path": "README.md"},
    ]


def test_technical_view_excludes_promotion_and_images():
    sections = parse_markdown_sections(OPENIDEA_README)
    view = build_material_view(sections, _provider_images(), strategy="auto")
    assert view.strategy == "technical"
    assert {item["role"] for item in view.excluded_content} >= {"SPONSOR", "PROMOTION"}
    assert any("patreon.com" in url for item in view.excluded_content for url in item["link_urls"])
    assert all("sponsor.png" not in str(img) for img in view.available_images)
    assert any("sponsor.png" in img["url"] for img in view.excluded_images)
    prompt = view.to_prompt_text()
    assert "立即注册享 8 折" not in prompt
    assert "多模态检索" in prompt
    assert "被排除内容" in prompt and "SPONSOR" in prompt


def test_business_view_can_include_promotion_and_manual_restore():
    sections = parse_markdown_sections(OPENIDEA_README)
    business = build_material_view(
        sections, _provider_images(), strategy="auto",
        article_type="deep_review", instruction="写一篇分析开源项目商业模式与赞助生态的文章",
    )
    assert business.strategy == "business"
    assert business.excluded_content == []
    assert any("商业服务" in text for text in business.business_context)
    assert "立即注册享 8 折" in business.to_prompt_text()

    sponsor = next(s for s in sections if s.heading == "Sponsors")
    restored = build_material_view(
        sections, _provider_images(), strategy="technical",
        overrides=[{"section_key": sponsor.key, "included": True}],
    )
    assert all(item["key"] != sponsor.key for item in restored.excluded_content)
    assert any("赞助商支持" in text for text in restored.restored_content)
    assert "赞助商支持" in restored.to_prompt_text()


# ---------------------------------------------------------------------------
# Provider：原文完整保留 + 分类元数据落库
# ---------------------------------------------------------------------------


def _mock_repo_api(readme: str = OPENIDEA_README):
    respx.get(REPO_API).mock(return_value=httpx.Response(200, json={
        "full_name": "openidea/openidea", "description": "openidea repo",
        "stargazers_count": 1200, "forks_count": 80, "language": "Python",
        "default_branch": "main", "topics": ["knowledge"], "license": {"name": "MIT"},
        "homepage": "", "created_at": "", "pushed_at": "", "open_issues_count": 2,
    }))
    respx.get(f"{REPO_API}/languages").mock(return_value=httpx.Response(200, json={"Python": 9000}))
    respx.get(f"{REPO_API}/git/trees/main?recursive=1").mock(return_value=httpx.Response(200, json={
        "truncated": False,
        "tree": [
            {"type": "blob", "path": "README.md", "size": 2000},
            {"type": "blob", "path": "src/main.py", "size": 200},
            {"type": "blob", "path": "package.json", "size": 100},
        ],
    }))
    respx.get(f"{REPO_API}/readme").mock(return_value=httpx.Response(200, content=readme.encode()))
    respx.get(f"{RAW_BASE}/src/main.py").mock(return_value=httpx.Response(200, content=b"print('x')\n"))
    respx.get(f"{RAW_BASE}/package.json").mock(return_value=httpx.Response(200, content=b'{"dependencies":{"react":"^18"}}'))
    respx.get(f"{REPO_API}/releases?per_page=3").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{REPO_API}/commits?per_page=3").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{REPO_API}/issues?per_page=3&state=open&sort=comments").mock(return_value=httpx.Response(200, json=[]))


@respx.mock
async def test_provider_keeps_raw_document_and_annotates_sections():
    _mock_repo_api()
    document = await GitHubProvider().fetch("https://github.com/openidea/openidea")

    # 原始内容完整保留（赞助/推广段落没有被删除）
    assert "立即注册享 8 折优惠码" in document.content
    assert "patreon.com/openidea" in document.content
    assert any("sponsor.png" in img.url for img in document.images)

    metadata = document.metadata
    sections = metadata["markdown_sections"]
    assert {s["heading"]: s["content_role"] for s in sections}["Sponsors"] == "SPONSOR"
    excluded = metadata["material_filter"]["excluded_sections"]
    assert {item["role"] for item in excluded} == {"SPONSOR", "PROMOTION"}
    assert any("赞助/推广章节" in warning for warning in document.warnings)

    # RepositoryAnalysis 结构不变，功能摘录不包含赞助推广文案
    analysis = document.metadata["analysis"]
    assert {"project_overview", "core_features", "architecture", "limitations"} <= {
        s["key"] for s in analysis["sections"]
    }
    core = next(s for s in analysis["sections"] if s["key"] == "core_features")
    assert "立即注册" not in core["content"]
    assert "多模态检索" in core["content"]
    for section in analysis["sections"]:
        assert "evidence" in section  # Evidence 数据结构未被破坏


# ---------------------------------------------------------------------------
# 管线上下文：写作视图 vs 事实核查原文
# ---------------------------------------------------------------------------


class _FakeDeps:
    async def progress(self, _stage: str, _message: str) -> None:
        return None


@respx.mock
async def test_pipeline_writing_uses_filtered_view_fact_check_keeps_full_text():
    _mock_repo_api()
    document = await GitHubProvider().fetch("https://github.com/openidea/openidea")
    ctx = GenerationContext(run_id="run-test", mode="creative", article_type="tech_analysis")
    source_row = {
        "id": "source-1",
        "title": document.title,
        "source_type": "github",
        "content": document.content,
        "metadata": document.metadata,
        "analysis": document.metadata["analysis"],
    }
    ctx.material["source_row"] = source_row
    ctx.material["sources"] = [source_row]
    ctx.material["source_images"] = [
        {"url": img.url, "source_url": img.url, "alt": img.alt, "source_path": img.source_path}
        for img in document.images
    ]
    output = await stage_source_analysis(ctx, _FakeDeps())

    assert output["material_view"]["strategy"] == "technical"
    assert output["material_view"]["excluded_sections"] >= 2
    # 完整原文仍可用于事实核查
    assert "立即注册享 8 折优惠码" in ctx.material["material_text"]
    # 写作 Prompt 只拿到筛选后的素材视图
    writing_text = _writing_material_text(ctx)
    assert "多模态检索" in writing_text
    assert "立即注册享 8 折" not in writing_text
    assert "sponsor.png" not in writing_text


# ---------------------------------------------------------------------------
# API：查看分类、调整策略与恢复内容
# ---------------------------------------------------------------------------


async def test_sections_api_strategy_and_restore(client):
    with respx.mock:
        _mock_repo_api()
        created = (await client.post("/api/v1/sources/fetch",
                                     json={"url": "https://github.com/openidea/openidea"})).json()
        from tests.conftest import wait_task

        task = await wait_task(client, created["task"]["id"])
        assert task["status"] == "SUCCESS", task
        source_id = task["result"]["source_id"]

    detail = (await client.get(f"/api/v1/sources/{source_id}")).json()
    assert detail["markdown_sections"], "素材详情应带章节分类"
    raw_detail = (await client.get(f"/api/v1/sources/{source_id}")).text
    assert "立即注册享 8 折优惠码" in raw_detail, "原始 README 不能被删除"

    payload = (await client.get(f"/api/v1/sources/{source_id}/sections")).json()
    assert payload["material_view"]["strategy"] == "technical"
    assert {item["role"] for item in payload["material_view"]["excluded_content"]} >= {
        "SPONSOR", "PROMOTION"
    }
    sponsor = next(s for s in payload["markdown_sections"] if s["heading"] == "Sponsors")
    assert sponsor["excluded"] is True

    updated = (await client.put(f"/api/v1/sources/{source_id}/sections/preferences", json={
        "strategy": "business",
    })).json()
    assert updated["material_filter"]["strategy"] == "business"
    assert updated["material_view"]["excluded_content"] == []
    assert any("商业服务" in text for text in updated["material_view"]["business_context"])

    restored = (await client.put(f"/api/v1/sources/{source_id}/sections/preferences", json={
        "strategy": "technical",
        "overrides": [{"section_key": sponsor["key"], "included": True}],
    })).json()
    assert restored["material_view"]["strategy"] == "technical"
    assert all(item["key"] != sponsor["key"]
               for item in restored["material_view"]["excluded_content"])
    # 重新抓取前的原文始终完整
    assert "patreon.com/openidea" in (await client.get(f"/api/v1/sources/{source_id}")).text


@pytest.mark.parametrize("bad", [{"strategy": "unknown"}, {"overrides": "not-a-list"}])
async def test_sections_api_rejects_invalid_preferences(client, bad):
    response = await client.put("/api/v1/sources/nonexistent/sections/preferences", json=bad)
    assert response.status_code in (404, 422)
