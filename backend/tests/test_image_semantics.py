"""GitHub 图片语义分类与文章智能配图（OpenIDEA 风格夹具）。

覆盖：图片角色分类、默认过滤、语义章节匹配、手动恢复、去重/堆叠/alt 约束，
以及原始 SourceDocument 完整保留与素材图片管理 API。
"""

from __future__ import annotations

import httpx
import pytest
import respx

from mediaflow.media.image_semantics import (
    build_image_metadata,
    image_id_for,
    normalize_image_preferences,
)
from mediaflow.media.images import (
    inject_semantic_images,
    match_images_to_sections,
)
from mediaflow.sources.github.images import ImageRole, classify_image_role
from mediaflow.sources.github.markdown_sections import parse_markdown_sections
from mediaflow.sources.github.provider import GitHubProvider

RAW = "https://raw.githubusercontent.com/openidea/openidea/main"

REPO_API = "https://api.github.com/repos/openidea/openidea"


def _mock_repo_api(readme: str):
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
    respx.get(f"{RAW}/src/main.py").mock(return_value=httpx.Response(200, content=b"print('x')\n"))
    respx.get(f"{RAW}/package.json").mock(return_value=httpx.Response(200, content=b'{"dependencies":{"react":"^18"}}'))
    respx.get(f"{REPO_API}/releases?per_page=3").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{REPO_API}/commits?per_page=3").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{REPO_API}/issues?per_page=3&state=open&sort=comments").mock(return_value=httpx.Response(200, json=[]))



OPENIDEA_IMAGE_README = f"""# OpenIDEA

![OpenIDEA 项目宣传图]({RAW}/docs/hero.png)

![OpenIDEA Logo]({RAW}/docs/logo.png)

![Build Status](https://img.shields.io/badge/build-passing-green)

OpenIDEA 是一个开源的多模态知识库项目。

## 核心功能

![编辑器界面截图]({RAW}/docs/editor.png)

支持多模态检索与块级引用。

## 技术架构

![系统架构图]({RAW}/docs/architecture.png)

采集层、索引层与服务层构成整体架构。

## 性能基准

![查询延迟性能图]({RAW}/docs/performance.png)

在 100 个节点上查询延迟低于 80ms。

## Sponsors

![赞助商]({RAW}/docs/sponsor.png)

感谢赞助商支持，立即注册享优惠码。

## 附录

![随手拍]({RAW}/docs/random.png)
"""

OUTLINE = [
    {
        "section_id": "section-1",
        "title": "项目介绍",
        "content": "### 项目介绍\n\nOpenIDEA 是一个开源知识库项目。\n\n它帮助团队组织资料。",
    },
    {
        "section_id": "section-2",
        "title": "核心功能",
        "content": "### 核心功能\n\n编辑器界面与多模态检索是核心功能。\n\n支持块级引用和双向链接。",
    },
    {
        "section_id": "section-3",
        "title": "技术架构",
        "content": "### 技术架构\n\n系统采用分层架构，包含采集层与索引层。\n\n模块之间通过事件总线通信。",
    },
    {
        "section_id": "section-4",
        "title": "性能分析",
        "content": "### 性能分析\n\n基准测试显示查询延迟与吞吐表现良好。\n\n性能数据来自 100 节点测试集。",
    },
    {
        "section_id": "section-5",
        "title": "商业模式",
        "content": "### 商业模式\n\n赞助生态与企业服务构成商业模式。\n\n赞助商支持项目长期维护。",
    },
]


def _refs():
    specs = [
        ("docs/hero.png", "OpenIDEA 项目宣传图"),
        ("docs/logo.png", "OpenIDEA Logo"),
        ("docs/editor.png", "编辑器界面截图"),
        ("docs/architecture.png", "系统架构图"),
        ("docs/performance.png", "查询延迟性能图"),
        ("docs/sponsor.png", "赞助商"),
        ("docs/random.png", "随手拍"),
    ]
    return [
        {
            # runner 本地化后 ref.url 是 /files/...，source_url 保留原图
            "url": f"/files/images/2026/12/{path.rsplit('/', 1)[-1]}",
            "source_url": f"{RAW}/{path}",
            "local_asset_url": f"/files/images/2026/12/{path.rsplit('/', 1)[-1]}",
            "source_path": "README.md",
            "alt": alt,
            "width": 1200 if "hero" in path else 800,
            "height": 420 if "hero" in path else 600,
            "mime_type": "image/png",
        }
        for path, alt in specs
    ]


def _metadata(**kwargs):
    sections = [section.to_dict() for section in parse_markdown_sections(OPENIDEA_IMAGE_README)]
    return build_image_metadata(_refs(), sections, source_id="src-1", source_title="OpenIDEA", **kwargs)


def _by_suffix(items, suffix):
    return next(item for item in items if item.source_url.endswith(suffix))


# ---------------------------------------------------------------------------
# 分类与默认过滤
# ---------------------------------------------------------------------------


def test_classification_prefers_section_context_and_signals():
    sections = [section.to_dict() for section in parse_markdown_sections(OPENIDEA_IMAGE_README)]
    meta = {item.source_url.rsplit("/", 1)[-1]: item for item in _metadata()}

    assert meta["hero.png"].image_role == ImageRole.HERO.value
    assert meta["editor.png"].image_role == ImageRole.SCREENSHOT.value
    assert meta["architecture.png"].image_role == ImageRole.ARCHITECTURE.value
    assert meta["performance.png"].image_role == ImageRole.PERFORMANCE.value
    assert meta["sponsor.png"].image_role == ImageRole.SPONSOR.value
    assert meta["logo.png"].image_role == ImageRole.LOGO.value
    assert meta["random.png"].image_role == ImageRole.UNKNOWN.value

    # Sponsor / Logo / Badge 默认不进正文，架构图与性能图放行
    assert meta["sponsor.png"].allowed is False
    assert "赞助" in meta["sponsor.png"].exclusion_reason
    assert meta["logo.png"].allowed is False
    assert meta["architecture.png"].allowed is True
    assert meta["performance.png"].allowed is True

    # 完整字段与稳定 id
    sponsor = meta["sponsor.png"]
    assert sponsor.image_id == image_id_for(sponsor.source_url)
    assert sponsor.source_section == "Sponsors"
    assert sponsor.source_line > 0
    assert sponsor.width == 800 and sponsor.mime_type == "image/png"
    assert any(section["heading"] == "Sponsors" for section in sections)
    badge_role, confidence = classify_image_role(
        alt="Build Status", url="https://img.shields.io/badge/build-passing-green"
    )
    assert badge_role == ImageRole.BADGE and confidence >= 0.9


def test_technical_article_uses_semantic_placement_and_excludes_sponsor():
    meta = _metadata()
    placements, skipped = match_images_to_sections(OUTLINE, meta)
    target = {item["image_id"]: item for item in placements}

    sponsor = _by_suffix(meta, "sponsor.png")
    assert sponsor.image_id not in target
    assert f"not_allowed:{sponsor.image_id}" in skipped

    for suffix, section_id, role in (
        ("architecture.png", "section-3", ImageRole.ARCHITECTURE.value),
        ("performance.png", "section-4", ImageRole.PERFORMANCE.value),
        ("editor.png", "section-2", ImageRole.SCREENSHOT.value),
    ):
        item = _by_suffix(meta, suffix)
        assert target[item.image_id]["target_section_id"] == section_id
        assert item.image_role == role
        assert target[item.image_id]["relevance_score"] >= 0.32
        assert target[item.image_id]["placement_reason"]

    updated, used, inject_skipped = inject_semantic_images(OUTLINE, placements, meta, repo_title="OpenIDEA")
    content = "\n\n".join(str(section["content"]) for section in updated)
    assert "![系统架构图](/files/images/2026/12/architecture.png)" in content
    assert "![查询延迟性能图](/files/images/2026/12/performance.png)" in content
    assert "sponsor.png" not in content
    assert "logo.png" not in content
    assert "random.png" not in content

    # 同一张图只出现一次，每个章节最多一张，图片不与图片直接相邻
    for image in used:
        assert content.count(f"![{image['alt']}](") == 1
    for section in updated:
        blocks = section["content"].split("\n\n")
        assert sum(1 for block in blocks if block.startswith("![")) <= 1
        assert not any(
            block.startswith("![") and blocks[index + 1].startswith("![")
            for index, block in enumerate(blocks[:-1])
        )
    assert inject_skipped == []


def test_no_suitable_section_means_no_image():
    meta = _metadata()
    random = _by_suffix(meta, "random.png")
    outline = [dict(section) for section in OUTLINE[:2]]  # 无附录章节
    placements, skipped = match_images_to_sections(outline, meta)
    assert random.image_id not in {item["image_id"] for item in placements}
    assert any(
        reason.endswith(random.image_id)
        for reason in skipped
        if reason.startswith(("no_section:", "low_relevance:", "not_allowed:"))
    )

    # 即使手动启用，没有语义匹配章节也不插图
    prefs = normalize_image_preferences({"images": [{"source_url": random.source_url, "enabled": True}]})
    enabled_meta = _metadata(preferences=prefs)
    placements, skipped = match_images_to_sections(outline, enabled_meta)
    assert random.image_id not in {item["image_id"] for item in placements}
    assert f"no_section:{random.image_id}" in skipped


def test_business_article_can_include_sponsor_image():
    meta = _metadata(article_type="商业模式分析", instruction="分析项目赞助生态")
    sponsor = _by_suffix(meta, "sponsor.png")
    assert sponsor.allowed is True
    placements, _ = match_images_to_sections(OUTLINE, meta)
    hit = next((item for item in placements if item["image_id"] == sponsor.image_id), None)
    assert hit is not None
    assert hit["target_section_id"] == "section-5"


def test_manual_restore_with_target_section_and_position():
    sponsor = _by_suffix(_metadata(), "sponsor.png")
    preferences = normalize_image_preferences({
        "images": [{
            "source_url": sponsor.source_url,
            "enabled": True,
            "target_section_id": "section-5",
            "position": "after_point",
        }]
    })
    meta = _metadata(preferences=preferences)
    restored = _by_suffix(meta, "sponsor.png")
    assert restored.allowed is True
    assert restored.suggested_section_id == "section-5"

    placements, _ = match_images_to_sections(OUTLINE, meta)
    hit = next(item for item in placements if item["image_id"] == restored.image_id)
    assert hit["target_section_id"] == "section-5"
    assert "用户手动指定" in hit["placement_reason"]

    updated, used, _ = inject_semantic_images(OUTLINE, placements, meta, repo_title="OpenIDEA")
    content = "\n\n".join(str(section["content"]) for section in updated)
    assert "sponsor.png" in content
    assert any(item["image_id"] == restored.image_id for item in used)


def test_no_duplicate_and_descriptive_alt():
    meta = _metadata()
    editor = _by_suffix(meta, "editor.png")
    duplicate = dict(editor.to_dict())
    placements = [
        {
            "image_id": editor.image_id,
            "target_section_id": "section-2",
            "relevance_score": 0.9,
            "placement_reason": "测试重复",
            "position": "after_point",
            "image": editor.to_dict(),
        },
        {
            **{
                "image_id": editor.image_id,
                "target_section_id": "section-3",
                "relevance_score": 0.8,
                "placement_reason": "测试重复",
                "position": "after_point",
                "image": duplicate,
            }
        },
    ]
    updated, used, skipped = inject_semantic_images(OUTLINE, placements, [editor], repo_title="OpenIDEA")
    content = "\n\n".join(str(section["content"]) for section in updated)
    assert content.count(f"![{editor.alt}](") == 1
    assert len(used) == 1
    assert any(reason.startswith("already_present:") for reason in skipped)

    # 仓库名不能作为所有图片的 alt；没有描述时退化为「角色 + 来源章节」
    blank = {**editor.to_dict(), "alt": "OpenIDEA", "image_role": ImageRole.ARCHITECTURE.value}
    from mediaflow.media.images import descriptive_alt

    alt = descriptive_alt(blank, repo_title="OpenIDEA")
    assert alt != "OpenIDEA"
    assert "架构图" in alt and "核心功能" in alt


# ---------------------------------------------------------------------------
# Provider 标注与 API
# ---------------------------------------------------------------------------


@respx.mock
async def test_provider_annotates_image_roles_without_deleting_originals():
    _mock_repo_api(OPENIDEA_IMAGE_README)
    document = await GitHubProvider().fetch("https://github.com/openidea/openidea")
    assert "立即注册享优惠码" in document.content
    assert any(image.url.endswith("sponsor.png") for image in document.images)
    sections = document.metadata["markdown_sections"]
    roles = {
        image["url"]: image.get("image_role")
        for section in sections
        for image in section["images"]
    }
    assert any(role == ImageRole.SPONSOR.value for url, role in roles.items() if "sponsor.png" in url)
    assert any(role == ImageRole.BADGE.value for url, role in roles.items() if "shields.io" in url)


async def test_image_preferences_api(client):
    with respx.mock:
        _mock_repo_api(OPENIDEA_IMAGE_README)
        created = (await client.post("/api/v1/sources/fetch", json={
            "url": "https://github.com/openidea/openidea",
        })).json()
        from tests.conftest import wait_task

        task = await wait_task(client, created["task"]["id"])
        assert task["status"] == "SUCCESS", task
        source_id = task["result"]["source_id"]

    payload = (await client.get(f"/api/v1/sources/{source_id}/sections")).json()
    assert payload["image_metadata"]
    sponsor = next(item for item in payload["image_metadata"] if item["image_role"] == "SPONSOR")
    assert sponsor["allowed"] is False and sponsor["exclusion_reason"]

    updated = (await client.put(f"/api/v1/sources/{source_id}/sections/preferences", json={
        "image_preferences": {
            "images": [{
                "image_id": sponsor["image_id"],
                "enabled": True,
                "target_section_id": "section-5",
                "position": "after_point",
            }]
        }
    })).json()
    saved = next(item for item in updated["image_metadata"] if item["image_id"] == sponsor["image_id"])
    assert saved["allowed"] is True
    assert saved["suggested_section_id"] == "section-5"
    assert saved["placement_reason"] == "after_point"
    # 原始 SourceDocument 不变
    assert "立即注册享优惠码" in (await client.get(f"/api/v1/sources/{source_id}")).text


@pytest.mark.parametrize("bad", ["not-a-dict", {"images": "not-a-map-or-list"}])
def test_normalize_image_preferences_ignores_invalid(bad):
    assert normalize_image_preferences(bad) == {}
