"""Prompt 可视化管理中心 API 测试。

覆盖：分类/元数据/变量/调用阶段、Jinja2 语法校验、在线保存版本与来源、
历史版本 Diff 与回滚、用户修改保护与显式同步、修改后下一次生成生效。
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest

from mediaflow.pipeline import prompts as prompts_mod


@pytest.fixture()
def prompts_dir(tmp_path, monkeypatch):
    directory = tmp_path / "prompts"
    directory.mkdir()
    (directory / "probe.j2").write_text(
        "[mediaflow-stage:probe]\nv1 {{ value }}\n", encoding="utf-8"
    )
    (directory / "understand.j2").write_text(
        "[mediaflow-stage:understand]\n理解 {{ title }} 与 {{ content }}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(prompts_mod, "PROMPTS_DIR", directory)
    return directory


def _bump_file(path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    future = time.time() + 5
    os.utime(path, (future, future))


async def _wait_run(client, run_id: str, timeout: float = 15.0) -> dict:
    run: dict = {}
    for _ in range(int(timeout * 10)):
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
    return run


async def test_prompt_list_has_categories_metadata_and_variables(client, prompts_dir):
    data = (await client.get("/api/v1/prompts")).json()
    assert [item["label"] for item in data["categories"]] == [
        "素材理解",
        "选题策划",
        "大纲生成",
        "正文写作",
        "风格润色",
        "去 AI 味",
        "质量审查",
        "质量修订",
        "技术审查",
        "最终校验",
    ]
    by_key = {item["key"]: item for item in data["templates"]}
    understand = by_key["understand"]
    assert understand["name"] == "素材理解"
    assert understand["category"] == "material_understanding"
    assert understand["category_label"] == "素材理解"
    assert "title" in understand["variables"]
    assert "content" in understand["variables"]
    assert any(stage["stage"] == "understand" for stage in understand["stages"])
    for field in (
        "db_version",
        "file_version",
        "active_source",
        "active_hash",
        "has_sync_diff",
        "last_modified_at",
        "is_user_modified",
        "content_hash",
        "file_content",
        "content",
        "warning",
    ):
        assert field in understand


async def test_validate_prompt_syntax_and_variables(client, prompts_dir):
    ok = (
        await client.post(
            "/api/v1/prompts/validate",
            json={"content": "你好 {{ name }} {% if flag %}x{% endif %}"},
        )
    ).json()
    assert ok["valid"] is True
    assert ok["error"] == ""
    assert "name" in ok["variables"] and "flag" in ok["variables"]
    assert ok["lines"] == 1

    bad = (
        await client.post(
            "/api/v1/prompts/validate",
            json={"content": "{% if broken %}"},
        )
    ).json()
    assert bad["valid"] is False
    assert "语法" in bad["error"]

    empty = (
        await client.post("/api/v1/prompts/validate", json={"content": "   "})
    ).json()
    assert empty["valid"] is False
    assert "不能为空" in empty["error"]


async def test_save_prompt_creates_version_and_rejects_invalid(client, app, prompts_dir):
    manager = app.state.container.prompt_manager
    await manager.render("probe", {"value": "A"})

    current = (await client.get("/api/v1/prompts/probe")).json()
    assert current["db_version"] == 1

    invalid = await client.put(
        "/api/v1/prompts/probe", json={"content": "{% if x %}"}
    )
    assert invalid.status_code == 422
    versions_before = (await client.get("/api/v1/prompts/probe/versions")).json()
    assert len(versions_before) == 1

    edited = "{{ value }} 用户版本"
    response = await client.put(
        "/api/v1/prompts/probe", json={"content": edited, "note": "改一下"}
    )
    assert response.status_code == 200
    saved = response.json()
    assert saved["version"] == 2
    assert saved["changed"] is True

    detail = (await client.get("/api/v1/prompts/probe")).json()
    assert detail["content"] == edited
    assert detail["is_user_modified"] is True
    assert detail["source"] == "user"

    versions = (await client.get("/api/v1/prompts/probe/versions")).json()
    assert versions[0]["version"] == 2
    assert versions[0]["source"] == "user"
    assert versions[0]["note"] == "改一下"
    assert versions[0]["is_current"] is True
    assert versions[1]["version"] == 1
    assert versions[1]["content"] == versions_before[0]["content"]

    # 内容未变化的保存是幂等的，不重复写版本记录
    again = (
        await client.put("/api/v1/prompts/probe", json={"content": edited})
    ).json()
    assert again["changed"] is False
    assert again["version"] == 2
    versions_after = (await client.get("/api/v1/prompts/probe/versions")).json()
    assert len(versions_after) == 2


async def test_prompt_version_diff_and_restore(client, app, prompts_dir):
    manager = app.state.container.prompt_manager
    await manager.render("probe", {"value": "A"})
    await client.put("/api/v1/prompts/probe", json={"content": "v2 {{ value }}"})
    await client.put("/api/v1/prompts/probe", json={"content": "v3 {{ value }}"})

    diff = (
        await client.get(
            "/api/v1/prompts/probe/versions/diff?from_version=1&to_version=3"
        )
    ).json()
    assert diff["identical"] is False
    assert "-v1 {{ value }}" in diff["diff"]
    assert "+v3 {{ value }}" in diff["diff"]

    restore = await client.post("/api/v1/prompts/probe/versions/1/restore")
    assert restore.status_code == 200
    restored = restore.json()
    assert restored["restored_from"] == 1
    assert restored["version"] == 4
    assert restored["changed"] is True
    assert restored["is_user_modified"] is True

    versions = (await client.get("/api/v1/prompts/probe/versions")).json()
    assert [item["version"] for item in versions[:4]] == [4, 3, 2, 1]
    assert versions[0]["source"] == "rollback"
    assert "v1 {{ value }}" in versions[0]["content"]
    assert versions[-1]["content"] == versions[0]["content"]

    rendered, _ = await manager.render("probe", {"value": "Z"})
    assert "v1 Z" in rendered

    missing = await client.post("/api/v1/prompts/probe/versions/99/restore")
    assert missing.status_code == 404
    missing_diff = await client.get(
        "/api/v1/prompts/probe/versions/diff?from_version=1&to_version=99"
    )
    assert missing_diff.status_code == 404


async def test_user_modified_template_protected_and_explicit_sync(
    client, app, prompts_dir
):
    manager = app.state.container.prompt_manager
    await manager.render("probe", {"value": "A"})
    await client.put("/api/v1/prompts/probe", json={"content": "USER {{ value }}"})
    _bump_file(prompts_dir / "probe.j2", "[mediaflow-stage:probe]\nFILE2 {{ value }}")

    report = (await client.post("/api/v1/prompts/sync-system")).json()
    assert "probe" in report["skipped_user_modified"]

    detail = (await client.get("/api/v1/prompts/probe")).json()
    assert detail["content"] == "USER {{ value }}"
    assert detail["is_user_modified"] is True
    assert detail["has_sync_diff"] is True
    assert detail["template_status"] == "user_modified_update_available"

    sync = (await client.get("/api/v1/prompts/probe/sync-status")).json()
    assert "FILE2" in sync["file_content"]
    assert "USER" in sync["db_content"]
    assert sync["diff"]

    synced = (await client.post("/api/v1/prompts/probe/sync-from-file")).json()
    assert synced["changed"] is True
    assert synced["is_user_modified"] is False
    assert synced["source"] == "system"
    assert synced["template_status"] == "synced"
    assert synced["has_sync_diff"] is False

    versions = (await client.get("/api/v1/prompts/probe/versions")).json()
    assert versions[0]["source"] == "system"
    assert "FILE2" in versions[0]["content"]

    rendered, _ = await manager.render("probe", {"value": "B"})
    assert "FILE2 B" in rendered


async def test_edited_prompt_is_used_by_next_generation(client, scripted_provider):
    """修改模板保存后，下一次生成立即使用新版本。"""
    current = (await client.get("/api/v1/prompts/understand")).json()
    edited = current["content"] + "\n<!-- PROMPT_EDIT_MARKER -->"
    response = await client.put("/api/v1/prompts/understand", json={"content": edited})
    assert response.status_code == 200

    created = await client.post(
        "/api/v1/pipeline/runs",
        json={"mode": "creative", "manual_text": "素材 42%。", "target_words": 800},
    )
    assert created.status_code == 200
    run = await _wait_run(client, created.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    prompts = scripted_provider.prompts.get("understand", [])
    assert prompts
    assert any("PROMPT_EDIT_MARKER" in prompt for prompt in prompts)
