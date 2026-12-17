"""正文配图与收尾标点测试。

覆盖：
- 来源原图只使用已下载 Asset（/files/...）或原始 http 图片，优先本地 Asset；
- 模型自行写入/编造的图片地址被移除，来源原图按章节确定性插入；
- 已存在的原图不重复插入，超过上限跳过；
- 文章末尾（含参考来源之前的正文末句）与标题行不留句读标点。
"""

from __future__ import annotations

import re
from uuid import uuid4

from mediaflow.models.asset import Asset
from mediaflow.models.source import Source
from mediaflow.pipeline.images import (
    build_image_refs,
    filter_unknown_images,
    inject_images_into_sections,
)
from mediaflow.pipeline.validators import (
    normalize_article_punctuation,
    strip_trailing_punctuation,
)
from tests.test_pipeline import _wait_run_status


def test_build_image_refs_prefers_local_asset_and_falls_back_to_original():
    refs = build_image_refs(
        [
            {"url": "https://cdn.example.com/a.png", "alt": "架构图", "source_path": "README"},
            {"url": "https://cdn.example.com/b.png", "alt": "未下载图"},
        ],
        [{"url": "https://cdn.example.com/a.png", "relative_path": "images/2026/12/a.png"}],
        source_id="s1",
        source_title="示例项目",
    )
    assert [r["url"] for r in refs] == [
        "/files/images/2026/12/a.png",
        "https://cdn.example.com/b.png",
    ]
    assert refs[0]["source_url"] == "https://cdn.example.com/a.png"
    assert refs[0]["alt"] == "架构图"
    assert refs[0]["source_id"] == "s1"


def test_filter_unknown_images_removes_generated_and_keeps_original():
    content = (
        "### 小节\n\n"
        "正文段落。\n\n"
        "![自造图](https://generated.example.com/fake.png)\n\n"
        "![原图](/files/images/2026/12/a.png)\n\n"
        "行内 ![另一张自造](https://generated.example.com/b.png) 图。"
    )
    cleaned = filter_unknown_images(content, {"/files/images/2026/12/a.png"})
    assert "generated.example.com" not in cleaned
    assert "![原图](/files/images/2026/12/a.png)" in cleaned
    assert "行内  图。" in cleaned


def test_inject_images_distributes_and_skips_existing_or_over_limit():
    sections = [
        "### 第一节\n\n第一段。",
        "### 第二节\n\n第二段。",
        "### 第三节\n\n第三段。",
    ]
    refs = [
        {"url": "https://cdn.example.com/1.png", "alt": "图一"},
        {"url": "https://cdn.example.com/2.png", "alt": "图二"},
    ]
    updated, used, skipped = inject_images_into_sections(sections, refs)
    assert len(used) == 2 and not skipped
    assert "![图一](https://cdn.example.com/1.png)" in updated[0]
    assert "![图二](https://cdn.example.com/2.png)" in updated[-1]
    # 图片放在章节标题和首段之后，不会插到标题前
    assert updated[0].index("### 第一节") < updated[0].index("第一段。") < updated[0].index("![图一]")

    # 已包含的 URL 不重复插入（只注入尚未出现的那张）
    already = ["### 第一节\n\n第一段。\n\n![图一](https://cdn.example.com/1.png)"]
    updated2, used2, skipped2 = inject_images_into_sections(already, refs)
    assert [item["url"] for item in used2] == ["https://cdn.example.com/2.png"]
    assert any(item.startswith("already_present:") and "1.png" in item for item in skipped2)
    assert updated2[0].count("https://cdn.example.com/1.png") == 1
    assert "https://cdn.example.com/2.png" in updated2[0]

    # 超过上限跳过（同时只保留合法原图地址）
    many = [{"url": f"https://cdn.example.com/{i}.png", "alt": str(i)} for i in range(8)]
    many.append({"url": "javascript:alert(1)", "alt": "非法"})
    _updated, used3, skipped3 = inject_images_into_sections(sections, many, max_images=3)
    assert len(used3) == 3
    assert any(item.startswith("over_limit:") for item in skipped3)
    assert any(item.startswith("invalid:") for item in skipped3)


def test_normalize_article_punctuation_trims_edges_and_headings_only():
    content = (
        "### 标题一。\n\n"
        "正文第一段：保持原样。\n\n"
        "```python\n# 代码里的注释。\n```\n\n"
        "最后一句。\n\n"
        "## 参考来源\n\n- [来源](https://example.com/a)"
    )
    normalized = normalize_article_punctuation(content)
    assert "### 标题一\n" in normalized
    assert "正文第一段：保持原样。" in normalized
    assert "# 代码里的注释。" in normalized
    # 参考来源之前的正文末句去掉句号，参考来源本身保持
    assert "最后一句\n\n## 参考来源" in normalized
    assert normalized.endswith("- [来源](https://example.com/a)")

    assert strip_trailing_punctuation("结尾一句。") == "结尾一句"
    assert strip_trailing_punctuation("真的吗？！") == "真的吗"
    assert strip_trailing_punctuation("保留中间。的句号") == "保留中间。的句号"


async def _seed_source_with_remote_image(app, image_base: str) -> tuple[str, str]:
    """种一个来源：图片指向远程 URL 且尚无 Asset（模拟防盗链原始图）。"""
    from uuid import uuid4

    from mediaflow.models.source import Source

    container = app.state.container
    remote_url = f"{image_base}/img.png"
    async with container.session_factory() as session:
        source = Source(
            url="https://blog.example.com/post-remote",
            url_hash=uuid4().hex,
            source_type="blog",
            fetch_status="FETCHED",
            title="远程配图来源",
            content="博客正文：顺序写速度提升 42%，默认开启 WAL 模式。",
            markdown_content="博客正文：顺序写速度提升 42%，默认开启 WAL 模式。",
            document={"images": [{
                "url": remote_url,
                "source_path": "https://blog.example.com/post-remote",
                "alt": "远程架构图",
                "kind": "image",
            }]},
            metadata_json={},
        )
        session.add(source)
        await session.commit()
        return source.id, remote_url


async def test_pipeline_localizes_remote_image_to_local_asset(
    app, client, image_server, png_bytes, scripted_provider
):
    """来源图只有原始 http URL：生成时先下载为本地 Asset，正文只引用 /files/...。"""
    source_id, remote_url = await _seed_source_with_remote_image(app, image_server)

    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={"mode": "technical", "source_id": source_id, "target_words": 1200},
    )
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    article = (await client.get(f"/api/v1/articles/{run['article_id']}")).json()
    content = article["content"]
    assert remote_url not in content          # 原始防盗链地址不得出现在正文
    assert "![远程架构图](/files/images/" in content

    assets = (await client.get("/api/v1/assets", params={"source_id": source_id})).json()
    assert assets["total"] == 1
    assert assets["items"][0]["url"] == remote_url


async def _seed_source_with_image(app, png_bytes: bytes) -> tuple[str, str]:
    container = app.state.container
    relative_path = "images/2026/12/source-demo.png"
    await container.storage.save(relative_path, png_bytes)
    source_url = "https://blog.example.com/post-1"
    async with container.session_factory() as session:
        source = Source(
            url=source_url,
            url_hash=uuid4().hex,
            source_type="blog",
            fetch_status="FETCHED",
            title="原始博客标题",
            content="博客正文素材：顺序写速度提升 42%，默认开启 WAL 模式。",
            markdown_content="博客正文素材：顺序写速度提升 42%，默认开启 WAL 模式。",
            document={
                "images": [
                    {
                        "url": "https://cdn.example.com/source-demo.png",
                        "alt": "架构示意图",
                        "source_path": "post-1",
                    }
                ]
            },
            metadata_json={},
        )
        session.add(source)
        await session.flush()
        session.add(
            Asset(
                article_id=None,
                source_id=source.id,
                url="https://cdn.example.com/source-demo.png",
                relative_path=relative_path,
                filename="source-demo.png",
                mime="image/png",
                size_bytes=len(png_bytes),
                width=64,
                height=48,
                format="PNG",
            )
        )
        await session.commit()
        return source.id, relative_path


async def test_pipeline_article_uses_source_images_only_and_clean_ending(
    app, client, png_bytes, scripted_provider
):
    source_id, relative_path = await _seed_source_with_image(app, png_bytes)

    def writing_with_invented_image(prompt: str) -> str:
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "小节"
        if match and match.group(1) == "1":
            return (
                f"### {title}\n\n"
                "这一节有原始配图和模型自己编造的图片。\n\n"
                "![模型自造图](https://generated.example.com/fake.png)\n\n"
                "正文收尾仍围绕 42% 的顺序写提升。"
            )
        return f"### {title}\n\n正文围绕 42% 的顺序写提升与 WAL 模式展开。"

    scripted_provider.hooks["writing"] = writing_with_invented_image

    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "technical",
            "source_id": source_id,
            "target_words": 1200,
            "instruction": "面向后端开发者解读",
        },
    )
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    article = (await client.get(f"/api/v1/articles/{run['article_id']}")).json()
    content = article["content"]
    image_md = f"![架构示意图](/files/{relative_path})"
    assert image_md in content
    # 原文原图只保留本地 Asset 引入的一处；模型自造的图片地址被清除
    assert content.count(image_md) == 1
    assert "generated.example.com" not in content

    # 组装阶段输出记录使用的原图
    assembly = run["stage_outputs"]["article_assembly"]
    assert [item["url"] for item in assembly["images"]] == [f"/files/{relative_path}"]

    # 文章末尾（参考来源之前的正文）不带句读标点
    body = content.split("\n## 参考来源", 1)[0].rstrip()
    assert body
    assert body[-1] not in "。！？；：，、"
    assert not content.rstrip().endswith("。")
