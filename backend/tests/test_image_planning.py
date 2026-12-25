"""配图规划回归：角色筛选、推广图剔除、章节匹配、本地化失败剔除与插入位置。"""

from __future__ import annotations

from mediaflow.generation.schemas import (
    ArticleOutline,
    ImagePlanReport,
    OutlineSection,
    PlannedImage,
    TaskConfig,
)
from mediaflow.generation.stages.images import (
    build_image_plan,
    insert_planned_images,
)


def _outline() -> ArticleOutline:
    return ArticleOutline(
        working_title="RSCode 值不值得试",
        sections=[
            OutlineSection(
                id="sec-1",
                index=1,
                section_title="编辑器截图与真实使用",
                section_role="FEATURE",
                reader_question="界面长什么样",
                key_message="编辑器界面与VS Code一致",
            ),
            OutlineSection(
                id="sec-2",
                index=2,
                section_title="性能与资源占用对比",
                section_role="PERFORMANCE",
                reader_question="到底快多少",
                key_message="性能开销更低",
            ),
        ],
    )


def test_promo_and_badge_images_are_excluded():
    images = [
        {
            "url": "https://example.com/wx-group.png",
            "alt": "扫码加入交流群",
            "source_path": "README.md",
        },
        {
            "url": "https://example.com/coverage.svg",
            "alt": "build passing coverage",
            "source_path": "README.md",
        },
        {
            "url": "https://example.com/editor.png",
            "alt": "编辑器截图：在 VS Code 界面里编辑代码",
            "source_path": "README.md",
        },
    ]
    plan = build_image_plan(
        config=TaskConfig(writing_profile="quick_take"),
        source_images=images,
        outline=_outline(),
    )
    reasons = {item.url: item.exclusion_reason for item in plan.items}
    assert reasons["https://example.com/wx-group.png"]
    assert reasons["https://example.com/coverage.svg"]
    included = [item for item in plan.items if item.included]
    assert [item.url for item in included] == ["https://example.com/editor.png"]
    assert included[0].target_section_id == "sec-1"


def test_quick_take_caps_images_and_skips_unmatched():
    images = [
        {"url": "https://example.com/a.png", "alt": "编辑器截图", "source_path": "README.md"},
        {"url": "https://example.com/b.png", "alt": "性能对比图", "source_path": "README.md"},
        {"url": "https://example.com/c.png", "alt": "编辑器截图", "source_path": "README.md"},
    ]
    plan = build_image_plan(
        config=TaskConfig(writing_profile="quick_take"),
        source_images=images,
        outline=_outline(),
    )
    assert plan.included_count <= 2
    assert any(
        "上限" in item.exclusion_reason or "已有配图" in item.exclusion_reason
        for item in plan.items
    )

    no_alt = build_image_plan(
        config=TaskConfig(writing_profile="quick_take"),
        source_images=[{"url": "https://example.com/x.png", "alt": "", "source_path": ""}],
        outline=_outline(),
    )
    assert no_alt.included_count == 0

    fallback = build_image_plan(
        config=TaskConfig(writing_profile="quick_take"),
        source_images=[
            {"url": "https://example.com/shot.png", "alt": "RSCode editor window", "source_path": ""}
        ],
        outline=_outline(),
    )
    assert fallback.included_count == 1
    assert fallback.items[0].target_section_id == "sec-1"
    assert fallback.items[0].score == 0.5


def test_insert_planned_images_places_after_first_paragraph():
    plan = ImagePlanReport(
        items=[
            PlannedImage(
                image_id="img-01",
                url="https://example.com/a.png",
                local_url="/files/images/2026/12/a.png",
                alt="编辑器截图",
                role="SCREENSHOT",
                target_section_id="sec-1",
                target_section_title="编辑器截图与真实使用",
                included=True,
            )
        ],
        included_count=1,
    )
    content = (
        "## 编辑器截图与真实使用\n\n第一段正文。\n\n第二段正文。\n\n"
        "## 性能与资源占用对比\n\n性能段落。"
    )
    inserted = insert_planned_images(content, plan)
    lines = inserted.split("\n")
    image_index = next(i for i, line in enumerate(lines) if line.startswith("![编辑器截图]"))
    assert lines[image_index] == "![编辑器截图](/files/images/2026/12/a.png)"
    assert lines[image_index - 2].strip() == "第二段正文。"
    assert lines[image_index + 2].strip().startswith("## 性能与资源占用对比")
    assert inserted.count("![编辑器截图]") == 1


async def test_localize_plan_drops_failed_downloads(monkeypatch):
    from mediaflow.generation.stages import images as images_module

    async def _fail(url, *, referer="", source_id=""):
        return "", "下载失败：HTTP 404"

    monkeypatch.setattr(images_module, "localize_image", _fail)
    plan = ImagePlanReport(
        items=[
            PlannedImage(
                image_id="img-01",
                url="https://example.com/a.png",
                alt="编辑器截图",
                included=True,
            )
        ],
        included_count=1,
    )
    localized = await images_module.localize_plan(plan, referer_by_source={})
    assert localized.included_count == 0
    assert "本地化失败" in localized.items[0].exclusion_reason
    assert localized.items[0].local_url == ""
    assert localized.notes


def test_insert_planned_images_falls_back_to_section_order():
    plan = ImagePlanReport(
        items=[
            PlannedImage(
                image_id="img-01",
                url="https://example.com/a.png",
                local_url="/files/images/2026/12/a.png",
                alt="RSCode editor window",
                role="SCREENSHOT",
                target_section_id="sec-2",
                target_section_title="性能与资源占用对比（重写后标题已变）",
                target_section_index=2,
                included=True,
            )
        ],
        included_count=1,
    )
    content = "## 开场\n\n开场段。\n\n## 第二个小节\n\n第二个小节正文。\n\n## 第三个小节\n\n内容。"
    inserted = insert_planned_images(content, plan)
    lines = inserted.split("\n")
    image_index = next(i for i, line in enumerate(lines) if line.startswith("!["))
    assert lines[image_index - 2].strip() == "第二个小节正文。"


async def test_localize_image_reuses_cached_asset_without_downloading(monkeypatch):
    """同 URL 已有本地化 Asset 且存储对象存在时，直接复用，不受外部 CDN 故障影响。"""
    from types import SimpleNamespace

    from mediaflow.core.errors import ValidationError
    from mediaflow.generation.stages import images as images_module
    from mediaflow.repositories.assets import SqlAlchemyAssetRepository
    from mediaflow.tasks.handlers import deps

    fake_asset = SimpleNamespace(relative_path="images/2026/12/cached.png")
    fake_session = SimpleNamespace()

    class _SessionCtx:
        async def __aenter__(self):
            return fake_session

        async def __aexit__(self, *args):
            return None

    fake_services = SimpleNamespace(
        session_factory=lambda: _SessionCtx(),
        storage=SimpleNamespace(exists=lambda _key: _async_true()),
    )

    async def _async_true():
        return True

    async def _get_by_url(self, url):
        assert url == "https://example.com/shot.png"
        return fake_asset

    monkeypatch.setattr(deps, "get_services", lambda: fake_services)
    monkeypatch.setattr(SqlAlchemyAssetRepository, "get_by_url", _get_by_url)

    calls = []

    async def _download(*args, **kwargs):
        calls.append(args)
        raise ValidationError("下载失败：HTTP 503")

    from mediaflow.services import asset_service

    monkeypatch.setattr(asset_service, "download_and_save_image", _download)

    local_url, error = await images_module.localize_image("https://example.com/shot.png")
    assert error == ""
    assert local_url == "/files/images/2026/12/cached.png"
    assert calls == []


async def test_localize_image_retries_503_but_not_404(monkeypatch):
    from types import SimpleNamespace

    from mediaflow.core.errors import ValidationError
    from mediaflow.generation.stages import images as images_module
    from mediaflow.services import asset_service

    monkeypatch.setattr(images_module, "_cached_asset_url", lambda _services, _url: _empty())
    monkeypatch.setattr(images_module, "_RETRY_DELAYS", (0, 0))

    async def _empty():
        return ""

    fake_services = SimpleNamespace(
        session_factory=None,
        storage=None,
    )
    from mediaflow.tasks.handlers import deps

    monkeypatch.setattr(deps, "get_services", lambda: fake_services)

    calls = []

    async def _download_503(*args, **kwargs):
        calls.append("503")
        raise ValidationError("下载失败：HTTP 503")

    async def _ok_download(*args, **kwargs):
        calls.append("ok")
        return SimpleNamespace(url="https://example.com/shot.png", relative_path="images/2026/12/new.png")

    async def _persist(saved, *_args, **_kwargs):
        return SimpleNamespace(relative_path=saved.relative_path)

    monkeypatch.setattr(asset_service, "download_and_save_image", _download_503)
    monkeypatch.setattr(asset_service, "persist_asset", _persist)
    url, error = await images_module.localize_image("https://example.com/shot.png")
    assert error == "ValidationError: 下载失败：HTTP 503"
    assert url == ""
    assert calls == ["503", "503", "503"]

    calls.clear()

    async def _download_404(*args, **kwargs):
        calls.append("404")
        raise ValidationError("下载失败：HTTP 404")

    monkeypatch.setattr(asset_service, "download_and_save_image", _download_404)
    url, error = await images_module.localize_image("https://example.com/shot.png")
    assert error == "ValidationError: 下载失败：HTTP 404"
    assert calls == ["404"]

    calls.clear()
    monkeypatch.setattr(asset_service, "download_and_save_image", _ok_download)
    url, error = await images_module.localize_image("https://example.com/shot.png")
    assert error == ""
    assert url == "/files/images/2026/12/new.png"
    assert calls == ["ok"]


async def test_localize_image_tags_auto_category_with_project(monkeypatch):
    """管线本地化走 auto 分类，并把 source_id 传给下载与落库，实现按项目分目录。"""
    from types import SimpleNamespace

    from mediaflow.generation.stages import images as images_module
    from mediaflow.services import asset_service
    from mediaflow.tasks.handlers import deps

    monkeypatch.setattr(images_module, "_cached_asset_url", lambda _services, _url: _empty())

    async def _empty():
        return ""

    monkeypatch.setattr(deps, "get_services", lambda: SimpleNamespace(
        session_factory=None, storage=None
    ))

    seen = {}

    async def _download(_url, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(relative_path="images/auto/proj-x/2026/12/abcdef.png")

    async def _persist(_saved, _factory, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(relative_path="images/auto/proj-x/2026/12/abcdef.png")

    monkeypatch.setattr(asset_service, "download_and_save_image", _download)
    monkeypatch.setattr(asset_service, "persist_asset", _persist)

    url, error = await images_module.localize_image(
        "https://example.com/shot.png", source_id="proj-x"
    )
    assert error == ""
    assert url == "/files/images/auto/proj-x/2026/12/abcdef.png"
    assert seen["category"] == "auto"
    assert seen["source_id"] == "proj-x"
