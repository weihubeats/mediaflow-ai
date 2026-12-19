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
        json={
            "mode": "technical", "source_id": source_id, "target_words": 1200,
            # 旧测试素材无章节语义：用单篇偏好显式启用并指定插入章节
            "image_preferences": {"images": [{
                "source_url": remote_url, "enabled": True,
                "target_section_id": "section-1", "position": "after_point",
            }]},
        },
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
            # 显式指定来源图插入章节（旧夹具没有可语义匹配的章节标题）
            "image_preferences": {"images": [{
                "source_url": "https://cdn.example.com/source-demo.png",
                "enabled": True, "target_section_id": "section-1",
                "position": "after_point",
            }]},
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


# ---------------------------------------------------------------------------
# 图片本地化：取消传播、资源预算、去重/复用/Referer 与进度反馈
# ---------------------------------------------------------------------------


def _runner(app, *, check_cancel=None):
    from mediaflow.pipeline.runner import PipelineRunner

    return PipelineRunner(
        app.state.container.session_factory,
        storage=app.state.container.storage,
        check_cancel=check_cancel,
    )


def _stored_files(app):
    root = app.state.container.storage.root
    return [path for path in root.rglob("*") if path.is_file()] if root.exists() else []


async def _asset_count(app) -> int:
    from sqlalchemy import func, select

    async with app.state.container.session_factory() as session:
        return (
            await session.execute(select(func.count()).select_from(Asset))
        ).scalar_one()


def _refs(base: str, paths: list[str], *, source_path: str = "https://blog.example.com/post"):
    return [
        {
            "url": f"{base}{path}",
            "source_url": f"{base}{path}",
            "alt": f"图{index}",
            "source_path": source_path,
            "source_id": "",
            "source_title": "来源",
        }
        for index, path in enumerate(paths)
    ]


async def test_localize_dedupes_urls_reuses_assets_and_reports_progress(
    app, image_http_server, png_bytes
):
    """URL 归一化去重、同批次不重复下载、已存在 Asset 复用、进度字段完整。"""
    from mediaflow.pipeline.image_budget import ImageLocalizationBudget

    base = image_http_server.url
    refs = [
        {"url": f"{base}/img.png", "source_url": f"{base}/img.png", "alt": "一",
         "source_path": "https://blog.example.com/p1"},
        {"url": f"{base}/img.png#frag", "source_url": f"{base}/img.png#frag", "alt": "重复1",
         "source_path": "https://blog.example.com/p1"},
        {"url": f" {base}/img2.png?x=1 ", "source_url": f"{base}/img2.png?x=1", "alt": "二",
         "source_path": "https://blog.example.com/p1"},
        {"url": f"{base}/img2.png?x=1", "source_url": f"{base}/img2.png?x=1", "alt": "重复2",
         "source_path": "https://blog.example.com/p1"},
    ]
    messages: list[str] = []

    async def on_progress(message: str, stats: dict) -> None:
        messages.append(message)

    runner = _runner(app)
    localized, warnings, stats = await runner._localize_source_images(
        refs,
        source_row={"url": "https://blog.example.com/p1"},
        budget=ImageLocalizationBudget(max_concurrency=1),
        progress=on_progress,
    )
    # 同一批次相同（归一化后）URL 只下载一次
    assert [req["path"] for req in image_http_server.requests] == ["/img.png", "/img2.png"]
    assert len(localized) == 2
    assert all(item["url"].startswith("/files/") for item in localized)
    assert stats["discovered"] == 4
    assert stats["unique"] == 2
    assert stats["downloaded"] == 2
    assert stats["reused"] == 0
    assert stats["failed"] == 0
    assert stats["skipped"] == 2
    assert stats["bytes_downloaded"] == 2 * len(png_bytes)
    assert stats["progress_percent"] == 100.0
    assert [item["reason"] for item in stats["skip_reasons"]] == ["duplicate", "duplicate"]
    assert any("重复 URL" in warning for warning in warnings)
    assert messages and "已发现 4" in messages[-1]
    assert "已下载 2" in messages[-1] and "失败 0" in messages[-1]
    assert "2/2" in messages[-1] and "100%" in messages[-1]
    assert await _asset_count(app) == 2
    assert len(_stored_files(app)) == 2

    # 再次本地化同一批 refs：复用已存在 Asset，不重复请求
    localized_again, _warnings2, stats2 = await runner._localize_source_images(
        refs,
        source_row={"url": "https://blog.example.com/p1"},
        budget=ImageLocalizationBudget(max_concurrency=1),
    )
    assert len(image_http_server.requests) == 2
    assert [item["url"] for item in localized_again] == [item["url"] for item in localized]
    assert stats2["reused"] == 2
    assert stats2["downloaded"] == 0
    assert stats2["skipped"] == 2
    assert await _asset_count(app) == 2
    assert len(_stored_files(app)) == 2


async def test_localize_referer_per_source_not_mixed(app, image_http_server):
    """不同来源的图片各自使用自己的页面 Referer，不混用。"""
    from mediaflow.pipeline.image_budget import ImageLocalizationBudget

    base = image_http_server.url
    refs = [
        {"url": f"{base}/img.png", "source_url": f"{base}/img.png", "alt": "A",
         "source_path": "https://a.example.com/post-a", "source_id": "src-a"},
        {"url": f"{base}/img2.png", "source_url": f"{base}/img2.png", "alt": "B",
         "source_path": "manual_text", "source_id": "src-b"},
        {"url": f"{base}/img3.png", "source_url": f"{base}/img3.png", "alt": "C",
         "source_path": "", "source_id": ""},
    ]
    runner = _runner(app)
    localized, _warnings, stats = await runner._localize_source_images(
        refs,
        source_row={"url": "https://default.example.com/page"},
        source_referers={"src-b": "https://b.example.com/post-b"},
        budget=ImageLocalizationBudget(max_concurrency=1),
    )
    assert len(localized) == 3 and stats["downloaded"] == 3
    referers = {req["path"]: req["referer"] for req in image_http_server.requests}
    assert referers == {
        "/img.png": "https://a.example.com/post-a",
        "/img2.png": "https://b.example.com/post-b",
        "/img3.png": "https://default.example.com/page",
    }


async def test_localize_cancel_before_download_propagates(app, image_http_server):
    """下载前取消：TaskCancelledError 原样传播，不发请求、不落 Asset/文件。"""
    import pytest

    from mediaflow.pipeline.image_budget import ImageLocalizationBudget
    from mediaflow.tasks.context import TaskCancelledError

    def cancel() -> None:
        raise TaskCancelledError("任务已被用户取消")

    runner = _runner(app)
    with pytest.raises(TaskCancelledError):
        await runner._localize_source_images(
            _refs(image_http_server.url, ["/img.png"]),
            source_row={"url": "https://blog.example.com/post"},
            check_cancel=cancel,
            budget=ImageLocalizationBudget(max_concurrency=1),
        )
    assert image_http_server.requests == []
    assert await _asset_count(app) == 0
    assert _stored_files(app) == []


async def test_localize_multi_image_cancel_stops_next_download_and_cleans(
    app, image_http_server
):
    """多张图片中途取消：已成功的保留，取消后不再下载下一张，且无未关联文件。"""
    import pytest

    from mediaflow.pipeline.image_budget import ImageLocalizationBudget
    from mediaflow.tasks.context import TaskCancelledError

    base = image_http_server.url
    cancelled = {"flag": False}
    messages: list[str] = []

    async def on_progress(message: str, stats: dict) -> None:
        messages.append(message)
        if stats["downloaded"] >= 1:
            cancelled["flag"] = True

    def cancel() -> None:
        if cancelled["flag"]:
            raise TaskCancelledError("任务已被用户取消")

    runner = _runner(app)
    with pytest.raises(TaskCancelledError):
        await runner._localize_source_images(
            _refs(base, ["/img.png", "/img2.png", "/img3.png"]),
            source_row={"url": "https://blog.example.com/post"},
            check_cancel=cancel,
            progress=on_progress,
            budget=ImageLocalizationBudget(max_concurrency=1),
        )
    # 取消后不能继续下载下一张图片
    assert [req["path"] for req in image_http_server.requests] == ["/img.png"]
    # 已成功本地化的图片保留；没有未关联文件
    assert await _asset_count(app) == 1
    assert len(_stored_files(app)) == 1
    assert any("已发现 3" in message for message in messages)
    assert any("已下载 1" in message for message in messages)


async def test_localize_cancel_after_download_before_persist_discards_file(
    app, image_http_server, monkeypatch
):
    """下载完成、Asset 落库前取消：TaskCancelledError 传播且清理已写文件，不写 Asset。"""
    import pytest

    import mediaflow.services.asset_service as asset_module
    from mediaflow.pipeline.image_budget import ImageLocalizationBudget
    from mediaflow.tasks.context import TaskCancelledError

    original = asset_module.download_and_save_image
    downloaded = {"flag": False}

    async def download_then_flag(*args, **kwargs):
        saved = await original(*args, **kwargs)
        downloaded["flag"] = True
        return saved

    monkeypatch.setattr(asset_module, "download_and_save_image", download_then_flag)

    def cancel() -> None:
        if downloaded["flag"]:
            raise TaskCancelledError("任务已被用户取消")

    runner = _runner(app)
    with pytest.raises(TaskCancelledError):
        await runner._localize_source_images(
            _refs(image_http_server.url, ["/img.png"]),
            source_row={"url": "https://blog.example.com/post"},
            check_cancel=cancel,
            budget=ImageLocalizationBudget(max_concurrency=1),
        )
    assert [req["path"] for req in image_http_server.requests] == ["/img.png"]
    assert await _asset_count(app) == 0
    assert _stored_files(app) == []


async def test_localize_per_image_bytes_budget_skips_and_records_reason(
    app, image_http_server, png_bytes
):
    """超出单图字节预算：跳过并记录原因，不落 Asset/文件，不写远程 URL 回退。"""
    from mediaflow.pipeline.image_budget import ImageLocalizationBudget

    runner = _runner(app)
    localized, warnings, stats = await runner._localize_source_images(
        _refs(image_http_server.url, ["/img.png", "/img2.png"]),
        source_row={"url": "https://blog.example.com/post"},
        budget=ImageLocalizationBudget(
            max_bytes_per_image=16,
            max_total_bytes=10 * 1024 * 1024,
            max_concurrency=1,
        ),
    )
    assert localized == []
    assert stats["downloaded"] == 0 and stats["failed"] == 0 and stats["skipped"] == 2
    assert stats["bytes_downloaded"] == 0
    assert [item["reason"] for item in stats["skip_reasons"]] == [
        "per_image_bytes",
        "per_image_bytes",
    ]
    assert all("单图大小预算" in warning for warning in warnings)
    assert await _asset_count(app) == 0
    assert _stored_files(app) == []


async def test_localize_total_bytes_budget_preserves_success_and_skips_rest(
    app, image_http_server, png_bytes
):
    """超出总下载字节预算：保留已成功图片，跳过剩余图片并记录原因。"""
    from mediaflow.pipeline.image_budget import ImageLocalizationBudget

    base = image_http_server.url
    runner = _runner(app)
    localized, warnings, stats = await runner._localize_source_images(
        _refs(base, ["/img.png", "/img2.png"]),
        source_row={"url": "https://blog.example.com/post"},
        budget=ImageLocalizationBudget(
            max_bytes_per_image=len(png_bytes) + 100,
            max_total_bytes=len(png_bytes) + 10,
            max_concurrency=1,
        ),
    )
    assert len(localized) == 1
    assert localized[0]["url"].startswith("/files/")
    assert localized[0]["source_url"] == f"{base}/img.png"
    assert stats["downloaded"] == 1 and stats["skipped"] == 1
    assert stats["bytes_downloaded"] == len(png_bytes)
    assert stats["skip_reasons"][0]["reason"] == "total_bytes"
    assert any("总下载字节预算" in warning for warning in warnings)
    # 被跳过的远程 URL 不得出现在本地化结果里（不会回退写进正文）
    assert f"{base}/img2.png" not in [item["source_url"] for item in localized]
    assert await _asset_count(app) == 1
    assert len(_stored_files(app)) == 1


async def test_localize_max_images_budget_skips_remaining(app, image_http_server):
    """超出图片数量预算：只下载前 N 张，其余跳过并记录原因。"""
    from mediaflow.pipeline.image_budget import ImageLocalizationBudget

    runner = _runner(app)
    localized, warnings, stats = await runner._localize_source_images(
        _refs(image_http_server.url, ["/img.png", "/img2.png", "/img3.png"]),
        source_row={"url": "https://blog.example.com/post"},
        budget=ImageLocalizationBudget(max_images=1, max_concurrency=1),
    )
    assert len(localized) == 1
    assert [req["path"] for req in image_http_server.requests] == ["/img.png"]
    assert stats["downloaded"] == 1 and stats["skipped"] == 2
    assert [item["reason"] for item in stats["skip_reasons"]] == ["max_images", "max_images"]
    assert all("图片数量预算" in warning for warning in warnings)
    assert await _asset_count(app) == 1
    assert len(_stored_files(app)) == 1


async def test_localize_duration_budget_skips_slow_images(
    app, image_http_server, png_bytes
):
    """超出本地化耗时预算：跳过慢图并记录原因，不落文件，不阻断后续流程。"""
    import time

    from mediaflow.pipeline.image_budget import ImageLocalizationBudget

    image_http_server.routes["/slow.png"] = {
        "body": png_bytes,
        "ctype": "image/png",
        "delay": 0.8,
    }
    runner = _runner(app)
    begin = time.monotonic()
    localized, warnings, stats = await runner._localize_source_images(
        _refs(image_http_server.url, ["/slow.png"]),
        source_row={"url": "https://blog.example.com/post"},
        budget=ImageLocalizationBudget(max_duration_seconds=0.15, max_concurrency=1),
    )
    elapsed = time.monotonic() - begin
    assert elapsed < 1.0, f"耗时预算未生效：{elapsed:.2f}s"
    assert localized == []
    assert stats["skipped"] == 1 and stats["failed"] == 0
    assert stats["skip_reasons"][0]["reason"] == "duration"
    assert any("耗时预算" in warning for warning in warnings)
    assert await _asset_count(app) == 0
    assert _stored_files(app) == []


async def test_localize_single_failure_continues(app, image_http_server):
    """单张图片失败只告警剔除，后续图片继续本地化。"""
    from mediaflow.pipeline.image_budget import ImageLocalizationBudget

    base = image_http_server.url
    runner = _runner(app)
    localized, warnings, stats = await runner._localize_source_images(
        _refs(base, ["/text.txt", "/img.png"]),
        source_row={"url": "https://blog.example.com/post"},
        budget=ImageLocalizationBudget(max_concurrency=1),
    )
    assert len(localized) == 1
    assert localized[0]["source_url"] == f"{base}/img.png"
    assert stats["failed"] == 1 and stats["downloaded"] == 1
    assert any("图片本地化失败，已剔除" in warning for warning in warnings)
    assert await _asset_count(app) == 1
    assert len(_stored_files(app)) == 1


async def test_localize_concurrency_budget_limits_parallel_downloads(app, image_http_server):
    """单任务最大并发下载数生效：并发请求数不超过预算。"""
    from mediaflow.pipeline.image_budget import ImageLocalizationBudget

    for path in ("/img.png", "/img2.png", "/img3.png", "/img4.png"):
        image_http_server.routes[path] = {
            "body": image_http_server.routes[path]["body"],
            "ctype": "image/png",
            "delay": 0.2,
        }
    runner = _runner(app)
    localized, _warnings, stats = await runner._localize_source_images(
        _refs(image_http_server.url, ["/img.png", "/img2.png", "/img3.png", "/img4.png"]),
        source_row={"url": "https://blog.example.com/post"},
        budget=ImageLocalizationBudget(max_concurrency=2, max_images=4),
    )
    assert len(localized) == 4 and stats["downloaded"] == 4
    assert len(image_http_server.requests) == 4
    assert image_http_server.max_active <= 2
    assert image_http_server.max_active == 2
    assert await _asset_count(app) == 4
    assert len(_stored_files(app)) == 4


async def _seed_source_with_remote_images(app, urls: list[str]) -> str:
    container = app.state.container
    async with container.session_factory() as session:
        source = Source(
            url="https://blog.example.com/post-multi",
            url_hash=uuid4().hex,
            source_type="blog",
            fetch_status="FETCHED",
            title="多图来源",
            content="博客正文：顺序写速度提升 42%，默认开启 WAL 模式。",
            markdown_content="博客正文：顺序写速度提升 42%，默认开启 WAL 模式。",
            document={
                "images": [
                    {
                        "url": url,
                        "source_path": "https://blog.example.com/post-multi",
                        "alt": f"远程图{index}",
                        "kind": "image",
                    }
                    for index, url in enumerate(urls)
                ]
            },
            metadata_json={},
        )
        session.add(source)
        await session.commit()
        return source.id


async def test_pipeline_image_budget_exhausted_still_generates_article(
    app, client, image_http_server, png_bytes, scripted_provider
):
    """预算耗尽：保留已成功图片、跳过剩余、记录原因、文章继续生成且正文不含远程 URL。"""
    base = image_http_server.url
    urls = [f"{base}/img.png", f"{base}/img2.png"]
    source_id = await _seed_source_with_remote_images(app, urls)

    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "technical",
            "source_id": source_id,
            "target_words": 1200,
            "image_budget": {
                "max_total_bytes": len(png_bytes) + 10,
                "max_concurrency": 1,
            },
            # 旧夹具图片无语义章节：指定第一张图进入首章，验证预算耗尽仍保留已下载图
            "image_preferences": {"images": [{
                "source_url": urls[0], "enabled": True,
                "target_section_id": "section-1", "position": "after_point",
            }]},
        },
    )
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    task_id = resp.json()["task"]["id"]
    run = await _wait_run_status(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    # 进度反馈：任务日志包含「已发现/已下载/失败/字节/进度」
    logs = (await client.get(f"/api/v1/tasks/{task_id}/logs")).json()
    image_logs = [item["message"] for item in logs if "图片本地化" in item["message"]]
    assert image_logs, logs
    assert any("已发现 2" in message and "已下载 1" in message for message in image_logs)
    assert any("失败 0" in message and "已下载" in message for message in image_logs)

    snapshot = run["config_snapshot"]["image_budget"]
    assert snapshot["max_total_bytes"] == len(png_bytes) + 10
    assert snapshot["max_concurrency"] == 1
    assert snapshot["max_images"] >= 1

    stats = run["stage_outputs"]["source_analysis"]["image_localization"]
    assert stats["discovered"] == 2
    assert stats["downloaded"] == 1
    assert stats["skipped"] == 1
    assert stats["failed"] == 0
    assert stats["bytes_downloaded"] == len(png_bytes)
    assert stats["skip_reasons"][0]["reason"] == "total_bytes"

    article = (await client.get(f"/api/v1/articles/{run['article_id']}")).json()
    content = article["content"]
    assert "/files/images/" in content
    for url in urls:
        assert url not in content  # 远程 URL 绝不回退写入正文
    assets = (await client.get("/api/v1/assets", params={"source_id": source_id})).json()
    assert assets["total"] == 1


async def test_pipeline_cancel_during_image_download_marks_run_cancelled(
    app, client, image_http_server, png_bytes, scripted_provider
):
    """管线图片下载期间取消：run 标记 CANCELLED，不留 Asset 与孤儿文件。"""
    import asyncio

    image_http_server.routes["/slow.png"] = {
        "body": png_bytes * 20,
        "ctype": "image/png",
        "chunk_size": 32,
        "chunk_delay": 0.05,
    }
    source_id = await _seed_source_with_remote_images(
        app, [f"{image_http_server.url}/slow.png"]
    )
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={"mode": "technical", "source_id": source_id, "target_words": 1200},
    )
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]

    for _ in range(100):
        if any(req["path"] == "/slow.png" for req in image_http_server.requests):
            break
        await asyncio.sleep(0.05)
    assert image_http_server.requests, "图片下载未开始"

    cancel_resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/cancel")
    assert cancel_resp.status_code == 200, cancel_resp.text
    run = await _wait_run_status(client, run_id, timeout=8.0)
    assert run["status"] == "CANCELLED", run
    assert await _asset_count(app) == 0
    assert _stored_files(app) == []


async def test_localize_hard_cancel_asyncio_error_propagates_and_cleans(
    app, image_http_server, png_bytes
):
    """Worker 硬中断（asyncio.CancelledError）原样传播，不留 Asset/孤儿文件。"""
    import asyncio

    import pytest

    from mediaflow.pipeline.image_budget import ImageLocalizationBudget

    image_http_server.routes["/slow.png"] = {
        "body": png_bytes * 20,
        "ctype": "image/png",
        "chunk_size": 32,
        "chunk_delay": 0.05,
    }
    runner = _runner(app)
    task = asyncio.create_task(
        runner._localize_source_images(
            _refs(image_http_server.url, ["/slow.png"]),
            source_row={"url": "https://blog.example.com/post"},
            budget=ImageLocalizationBudget(max_concurrency=1),
        )
    )
    for _ in range(100):
        if image_http_server.requests:
            break
        await asyncio.sleep(0.05)
    assert image_http_server.requests
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _asset_count(app) == 0
    assert _stored_files(app) == []


def test_image_budget_defaults_and_override_parsing():
    """预算集中定义：保守默认值、字段别名解析与合法配置兼容。"""
    from mediaflow.pipeline.image_budget import (
        DEFAULT_IMAGE_BUDGET,
        MAX_BYTES_PER_IMAGE,
        MAX_CONCURRENCY,
        MAX_DURATION_SECONDS,
        MAX_IMAGES,
        MAX_TOTAL_BYTES,
        budget_to_dict,
        resolve_image_budget,
    )

    assert DEFAULT_IMAGE_BUDGET.max_images == 8
    assert DEFAULT_IMAGE_BUDGET.max_bytes_per_image == 5 * 1024 * 1024
    assert DEFAULT_IMAGE_BUDGET.max_total_bytes == 20 * 1024 * 1024
    assert DEFAULT_IMAGE_BUDGET.max_duration_seconds == 45.0
    assert DEFAULT_IMAGE_BUDGET.max_concurrency == 3
    assert budget_to_dict()["max_concurrency"] == 3
    # 默认值必须在硬上限内
    assert 0 < DEFAULT_IMAGE_BUDGET.max_images <= MAX_IMAGES
    assert 0 < DEFAULT_IMAGE_BUDGET.max_bytes_per_image <= MAX_BYTES_PER_IMAGE
    assert 0 < DEFAULT_IMAGE_BUDGET.max_total_bytes <= MAX_TOTAL_BYTES
    assert 0 < DEFAULT_IMAGE_BUDGET.max_duration_seconds <= MAX_DURATION_SECONDS
    assert 0 < DEFAULT_IMAGE_BUDGET.max_concurrency <= MAX_CONCURRENCY

    parsed = resolve_image_budget(
        {
            "max_image_count": 4,
            "max_image_bytes": 1024,
            "max_total_download_bytes": 2048,
            "max_seconds": 5,
            "max_concurrent_downloads": 2,
        }
    )
    assert parsed.max_images == 4
    assert parsed.max_bytes_per_image == 1024
    assert parsed.max_total_bytes == 2048
    assert parsed.max_duration_seconds == 5.0
    assert parsed.max_concurrency == 2

    # 刚好等于硬上限是合法配置（边界可通过）
    at_cap = resolve_image_budget(
        {
            "max_images": MAX_IMAGES,
            "max_bytes_per_image": MAX_BYTES_PER_IMAGE,
            "max_total_bytes": MAX_TOTAL_BYTES,
            "max_duration_seconds": MAX_DURATION_SECONDS,
            "max_concurrency": MAX_CONCURRENCY,
        }
    )
    assert budget_to_dict(at_cap) == {
        "max_images": MAX_IMAGES,
        "max_bytes_per_image": MAX_BYTES_PER_IMAGE,
        "max_total_bytes": MAX_TOTAL_BYTES,
        "max_duration_seconds": MAX_DURATION_SECONDS,
        "max_concurrency": MAX_CONCURRENCY,
    }


def test_image_budget_illegal_values_are_rejected_and_sanitized():
    """0 / -1 / 极大整数 / Infinity / NaN / bool / 非数字 都不能影响预算或导致 500。"""
    import pytest

    from mediaflow.core.errors import ValidationError
    from mediaflow.pipeline.image_budget import (
        DEFAULT_IMAGE_BUDGET,
        MAX_IMAGES,
        resolve_image_budget,
        sanitize_image_budget,
    )

    cases = [
        ("max_images", 0, "必须至少为 1", True),
        ("max_images", -1, "不能为负数", True),
        ("max_images", 10**100, "超出硬上限", False),
        ("max_duration_seconds", float("inf"), "必须是有限数字", True),
        ("max_duration_seconds", float("nan"), "必须是有限数字", True),
        ("max_duration_seconds", "Infinity", "必须是有限数字", True),
        ("max_images", True, "必须是有限数字", True),
        ("max_bytes_per_image", "oops", "必须是有限数字", True),
        ("max_images", [], "必须是有限数字", True),
    ]
    for field, value, fragment, expect_default in cases:
        with pytest.raises(ValidationError, match=re.escape(fragment)):
            resolve_image_budget({field: value})
        # 容错路径永不抛异常：非法值回退默认，越界值钳制到硬上限
        safe = sanitize_image_budget({field: value})
        expected = getattr(DEFAULT_IMAGE_BUDGET, field) if expect_default else MAX_IMAGES
        assert getattr(safe, field) == expected

    with pytest.raises(ValidationError):
        resolve_image_budget(["max_images", 4])  # 非对象配置明确报错
    assert sanitize_image_budget(["broken"]) == DEFAULT_IMAGE_BUDGET


def test_image_budget_string_decimals_unknown_fields_and_alias_conflicts():
    """字符串数字接受、小数向零取整、未知字段忽略、别名冲突确定性处理。"""
    import pytest

    from mediaflow.core.errors import ValidationError
    from mediaflow.pipeline.image_budget import (
        budget_to_dict,
        resolve_image_budget,
    )

    parsed = resolve_image_budget(
        {
            "max_images": "4",
            "max_bytes_per_image": "2048.9",
            "max_duration_seconds": "5.5",
        }
    )
    assert parsed.max_images == 4
    assert parsed.max_bytes_per_image == 2048  # 向零取整，而非四舍五入
    assert parsed.max_duration_seconds == 5.5  # 耗时保留浮点

    plain = budget_to_dict(resolve_image_budget({"max_images": 3}))
    assert plain == budget_to_dict(
        resolve_image_budget({"max_images": 3, "unknown_field": 10**100})
    )

    # 严格模式：别名冲突报错；容错模式：规范字段名优先，与插入顺序无关
    for raw in (
        {"max_images": 3, "max_image_count": 4},
        {"max_image_count": 4, "max_images": 3},
        {"max_seconds": 5, "max_duration_seconds": 8},
    ):
        with pytest.raises(ValidationError, match="别名字段冲突"):
            resolve_image_budget(raw)
        safe = resolve_image_budget(raw, strict=False)
        field = "max_duration_seconds" if "max_seconds" in raw else "max_images"
        expected = 8 if field == "max_duration_seconds" else 3
        assert getattr(safe, field) == expected


def test_image_budget_old_snapshot_and_handmade_budget_cannot_bypass_caps():
    """旧版本运行快照 / 手工构造对象都在下载阶段收敛到硬上限内。"""
    from mediaflow.pipeline.image_budget import (
        DEFAULT_IMAGE_BUDGET,
        MAX_BYTES_PER_IMAGE,
        MAX_CONCURRENCY,
        MAX_DURATION_SECONDS,
        MAX_IMAGES,
        MAX_TOTAL_BYTES,
        ImageLocalizationBudget,
        budget_to_dict,
        resolve_image_budget,
        sanitize_image_budget,
    )

    old_snapshot = {
        "max_images": -1,
        "max_concurrency": 10**9,
        "max_seconds": None,
        "legacy_unknown": "whatever",
    }
    safe = resolve_image_budget(old_snapshot, strict=False)
    assert safe.max_images == DEFAULT_IMAGE_BUDGET.max_images
    assert safe.max_concurrency == MAX_CONCURRENCY
    assert safe.max_duration_seconds == DEFAULT_IMAGE_BUDGET.max_duration_seconds
    assert budget_to_dict(safe) == budget_to_dict(sanitize_image_budget(safe))

    handmade = ImageLocalizationBudget(
        max_images=10**9,
        max_bytes_per_image=10**12,
        max_total_bytes=10**15,
        max_duration_seconds=1e12,
        max_concurrency=10**6,
    )
    assert budget_to_dict(sanitize_image_budget(handmade)) == {
        "max_images": MAX_IMAGES,
        "max_bytes_per_image": MAX_BYTES_PER_IMAGE,
        "max_total_bytes": MAX_TOTAL_BYTES,
        "max_duration_seconds": MAX_DURATION_SECONDS,
        "max_concurrency": MAX_CONCURRENCY,
    }


async def test_localize_runtime_rechecks_hard_caps_on_oversized_budget(
    app, image_http_server, monkeypatch
):
    """下载阶段再次验证预算：单图/总量/数量/并发/耗时硬上限都不可绕过。"""
    import mediaflow.services.asset_service as asset_module
    from mediaflow.pipeline.image_budget import (
        MAX_BYTES_PER_IMAGE,
        MAX_CONCURRENCY,
        ImageLocalizationBudget,
    )

    captured: dict = {}
    original = asset_module.download_and_save_image

    async def spy(*args, **kwargs):
        captured["max_bytes"] = kwargs.get("max_bytes")
        return await original(*args, **kwargs)

    monkeypatch.setattr(asset_module, "download_and_save_image", spy)
    for path in ("/img.png", "/img2.png", "/img3.png", "/img4.png"):
        image_http_server.routes[path] = {
            "body": image_http_server.routes[path]["body"],
            "ctype": "image/png",
            "delay": 0.05,
        }

    handmade = ImageLocalizationBudget(
        max_images=10**9,
        max_bytes_per_image=10**12,
        max_total_bytes=10**12,
        max_duration_seconds=1e12,
        max_concurrency=10**6,
    )
    runner = _runner(app)
    localized, _warnings, stats = await runner._localize_source_images(
        _refs(image_http_server.url, ["/img.png", "/img2.png", "/img3.png", "/img4.png"]),
        source_row={"url": "https://blog.example.com/post"},
        budget=handmade,
    )

    assert len(localized) == 4 and stats["downloaded"] == 4
    assert stats["budget"]["max_images"] <= 32
    assert stats["budget"]["max_bytes_per_image"] == MAX_BYTES_PER_IMAGE
    assert stats["budget"]["max_total_bytes"] <= 100 * 1024 * 1024
    assert stats["budget"]["max_duration_seconds"] <= 300.0
    assert stats["budget"]["max_concurrency"] == MAX_CONCURRENCY
    assert captured["max_bytes"] <= MAX_BYTES_PER_IMAGE  # 单图限制真实传递到下载器
    assert image_http_server.max_active <= MAX_CONCURRENCY  # 并发限制真实生效


async def test_create_run_rejects_invalid_image_budget_with_422(client):
    """非法图片预算返回明确配置校验错误（422），不是 500，也不创建任务。"""
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "测试正文素材",
            "image_budget": {"max_images": True},
        },
    )
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "validation_error"
    assert "max_images" in body["message"]
