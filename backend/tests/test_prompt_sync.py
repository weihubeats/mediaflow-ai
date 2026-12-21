"""系统 Prompt 模板版本管理测试（迁移 0021）。

覆盖：首次初始化 / 系统模板升级 / 用户修改后升级 / 用户主动同步 /
DB 不存在模板 / DB 与文件完全一致 / 同步失败及恢复 + legacy 基线保护 + API。
"""

from __future__ import annotations

import os
import time

import pytest

from mediaflow.pipeline import prompts as prompts_mod
from mediaflow.pipeline.prompts import (
    SOURCE_SYSTEM,
    SOURCE_USER,
    SYNC_LEGACY_BASELINE_MISSING,
    SYNC_SYSTEM_UPDATE_AVAILABLE,
    SYNC_USER_MODIFIED_UPDATE_AVAILABLE,
    PromptManager,
)


@pytest.fixture()
def prompts_dir(tmp_path, monkeypatch):
    """隔离的模板目录：PROMPTS_DIR 指向 tmp，避免污染真实 .j2 库。"""
    directory = tmp_path / "prompts"
    directory.mkdir()
    (directory / "probe.j2").write_text(
        "[mediaflow-stage:probe]\nv1 {{ value }}", encoding="utf-8"
    )
    monkeypatch.setattr(prompts_mod, "PROMPTS_DIR", directory)
    return directory


def _bump_file(path: prompts_mod.Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    future = time.time() + 5
    os.utime(path, (future, future))


async def test_first_init_seeds_system_template(app, prompts_dir):
    """首次 render 初始化 DB：来源 system、有基线、未标记用户修改。"""
    manager = PromptManager(app.state.container.session_factory)
    rendered, _ = await manager.render("probe", {"value": "A"})
    assert "v1 A" in rendered
    prov = await manager.provenance("probe")
    assert prov["source"] == SOURCE_SYSTEM
    assert prov["is_user_modified"] is False
    assert prov["baseline_hash"] == prov["file_hash"]
    assert prov["synced_at"]
    assert prov["template_status"] == "synced"
    assert prov["update_available"] is False


async def test_system_template_upgrade_auto_updates(app, prompts_dir):
    """未用户修改的系统模板：源文件变化后自动升级 DB 内容并升版本。"""
    manager = PromptManager(app.state.container.session_factory)
    await manager.render("probe", {"value": "A"})
    before = await manager.provenance("probe")
    _bump_file(prompts_dir / "probe.j2", "[mediaflow-stage:probe]\nv2 {{ value }}")

    pending = await manager.provenance("probe")
    assert pending["template_status"] == SYNC_SYSTEM_UPDATE_AVAILABLE
    assert pending["auto_update_allowed"] is True
    assert pending["update_available"] is True

    report = await manager.sync_system_templates()
    assert "probe" in report["auto_updated"]

    prov = await manager.provenance("probe")
    assert prov["db_version"] == before["db_version"] + 1
    assert prov["baseline_hash"] == prov["file_hash"]
    assert prov["template_status"] == "synced"
    rendered, _ = await manager.render("probe", {"value": "B"})
    assert "v2 B" in rendered


async def test_user_modified_template_upgrade_is_skipped(app, prompts_dir):
    """用户在线编辑后：源文件有新版也不能自动覆盖，仅提示需手动同步。"""
    manager = PromptManager(app.state.container.session_factory)
    await manager.render("probe", {"value": "A"})
    edited = await manager.save("probe", "[mediaflow-stage:probe]\nUSER {{ value }}")
    assert edited["version"] == 2
    prov = await manager.provenance("probe")
    assert prov["source"] == SOURCE_USER
    assert prov["is_user_modified"] is True

    _bump_file(prompts_dir / "probe.j2", "[mediaflow-stage:probe]\nv3 {{ value }}")
    pending = await manager.provenance("probe")
    assert pending["template_status"] == SYNC_USER_MODIFIED_UPDATE_AVAILABLE
    assert pending["auto_update_allowed"] is False

    report = await manager.sync_system_templates()
    assert "probe" in report["skipped_user_modified"]
    assert "probe" not in report["auto_updated"]

    rendered, _ = await manager.render("probe", {"value": "X"})
    assert "USER X" in rendered and "v3" not in rendered


async def test_user_explicit_sync_from_file(app, prompts_dir):
    """用户主动 sync-from-file：交还系统管理，清掉用户修改标记。"""
    manager = PromptManager(app.state.container.session_factory)
    await manager.render("probe", {"value": "A"})
    await manager.save("probe", "USER {{ value }}")
    _bump_file(prompts_dir / "probe.j2", "[mediaflow-stage:probe]\nv4 {{ value }}")

    synced = await manager.sync_from_file("probe")
    assert synced["source"] == SOURCE_SYSTEM
    assert synced["is_user_modified"] is False
    assert synced["template_status"] == "synced"
    assert synced["baseline_hash"] == synced["file_hash"]
    rendered, _ = await manager.render("probe", {"value": "Y"})
    assert "v4 Y" in rendered


async def test_db_missing_template_is_seeded(app, prompts_dir):
    """DB 不存在但文件存在：sync_system_templates 自动初始化新增模板。"""
    (prompts_dir / "brand_new.j2").write_text("NEW {{ value }}", encoding="utf-8")
    manager = PromptManager(app.state.container.session_factory)
    report = await manager.sync_system_templates()
    assert "brand_new" in report["seeded"]
    prov = await manager.provenance("brand_new")
    assert prov["source"] == SOURCE_SYSTEM
    assert prov["template_status"] == "synced"
    assert prov["db_version"] >= 1


async def test_db_matches_file_is_unchanged(app, prompts_dir):
    """DB 与文件完全一致：同步不升版本、不产生误报。"""
    manager = PromptManager(app.state.container.session_factory)
    await manager.render("probe", {"value": "A"})
    before = await manager.provenance("probe")
    report = await manager.sync_system_templates()
    assert "probe" in report["unchanged"]
    after = await manager.provenance("probe")
    assert after["db_version"] == before["db_version"]
    assert after["template_status"] == "synced"


async def test_sync_failure_is_isolated_and_recovers(app, prompts_dir, monkeypatch):
    """单模板同步失败被隔离，生成仍用现有 DB；恢复后再次同步成功。"""
    manager = PromptManager(app.state.container.session_factory)
    await manager.render("probe", {"value": "A"})
    _bump_file(prompts_dir / "probe.j2", "[mediaflow-stage:probe]\nv5 {{ value }}")

    original_save = manager.save
    calls = {"n": 0}

    async def flaky_save(key, content, **kwargs):
        if key == "probe" and calls["n"] == 0:
            calls["n"] += 1
            raise RuntimeError("simulated db failure")
        return await original_save(key, content, **kwargs)

    monkeypatch.setattr(manager, "save", flaky_save)
    report = await manager.sync_system_templates()
    assert any(e["key"] == "probe" for e in report["errors"])

    # 同步失败不影响生成：继续使用当前 DB 版本
    rendered, _ = await manager.render("probe", {"value": "Z"})
    assert "v1 Z" in rendered

    # 恢复后重试成功
    monkeypatch.setattr(manager, "save", original_save)
    report2 = await manager.sync_system_templates()
    assert "probe" in report2["auto_updated"]
    rendered2, _ = await manager.render("probe", {"value": "Z"})
    assert "v5 Z" in rendered2


async def test_legacy_baseline_missing_is_protected(app, prompts_dir):
    """历史行 baseline_hash='' 无法判定来源：不自动覆盖，提示需显式同步。"""
    manager = PromptManager(app.state.container.session_factory)
    await manager.render("probe", {"value": "A"})
    async with app.state.container.session_factory() as session:
        from mediaflow.models.pipeline import PromptTemplate

        row = await session.get(PromptTemplate, "probe")
        row.baseline_hash = ""
        row.source = SOURCE_SYSTEM
        row.is_user_modified = False
        await session.commit()
    _bump_file(prompts_dir / "probe.j2", "[mediaflow-stage:probe]\nv6 {{ value }}")
    prov = await manager.provenance("probe")
    assert prov["template_status"] == SYNC_LEGACY_BASELINE_MISSING
    report = await manager.sync_system_templates()
    assert "probe" in report["skipped_legacy"]
    rendered, _ = await manager.render("probe", {"value": "Q"})
    assert "v1 Q" in rendered

    # 管理员显式确认后批量纳入系统管理
    report2 = await manager.sync_system_templates(force_legacy=True)
    assert "probe" in report2["auto_updated"]
    prov2 = await manager.provenance("probe")
    assert prov2["template_status"] == "synced"
    assert prov2["baseline_hash"] == prov2["file_hash"]


async def test_sync_status_api_and_diff(client, prompts_dir):
    """同步状态查询 API：总览 + 单模板 diff，均不写库。"""
    listing = (await client.get("/api/v1/prompts")).json()
    overview = (await client.get("/api/v1/prompts/sync-status")).json()
    assert overview["summary"]["templates_total"] == listing["summary"]["templates_total"]
    assert "needs_attention" in overview["summary"]
    keys = {t["key"] for t in overview["templates"]}
    assert "probe" in keys

    one = (await client.get("/api/v1/prompts/probe/sync-status")).json()
    assert one["key"] == "probe"
    assert "diff" in one and "template_status" in one

    triggered = await client.post("/api/v1/prompts/sync-system")
    assert triggered.status_code == 200
    assert "auto_updated" in triggered.json()
