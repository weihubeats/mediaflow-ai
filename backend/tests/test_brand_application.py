"""Prompt 01：作者品牌确定性注入与最终校验测试。

覆盖：固定开头/结尾/签名插入与幂等、段落级精确匹配、相似重复告警、
开关关闭、faithful 模式、单篇覆盖、空作者/非法模板、去 AI 味保护、
断点恢复、单章重生成、手动修改配置不被旧快照覆盖、历史版本不受影响。
"""

from __future__ import annotations

import asyncio

from mediaflow.branding.config import AUTHOR_BRAND_DEFAULTS, resolve_author_brand
from mediaflow.branding.service import (
    apply_brand_to_content_detailed,
    validate_brand_application,
)


def _brand(**overrides) -> dict:
    config = {
        **AUTHOR_BRAND_DEFAULTS,
        "author_name": "小奏",
        "author_signature": "小奏技术",
        "opening_enabled": True,
        "opening_template": "大家好，这里是小奏技术，觉得文章不错可以点个赞和关注",
        "ending_enabled": True,
        "ending_template": "我是{{author_name}}，我们下篇见。",
        "signature_enabled": True,
        "signature_template": "—— {{author_signature}}",
    }
    config.update(overrides)
    return config


OPENING = "大家好，这里是小奏技术，觉得文章不错可以点个赞和关注"
ENDING = "我是小奏，我们下篇见。"
SIGNATURE = "—— 小奏技术"


# ---- 纯函数：确定性应用 / 幂等 / 去重 / 校验 ----


def test_apply_inserts_opening_before_all_headings_and_ending_signature_once():
    content = "### 第一节\n\n正文第一段。\n\n### 第二节\n\n正文第二段。"
    report = apply_brand_to_content_detailed(content, _brand())
    result = report["content"]

    assert report["changed"] is True
    assert report["applied"] == {"opening": True, "ending": True, "signature": True}
    # 固定开头必须放在正文最前面、所有章节标题之前
    assert result.startswith(OPENING)
    assert result.index(OPENING) < result.index("### 第一节") < result.index("正文第一段")
    # 结尾在签名之前，签名在全文最后且各只出现一次
    assert result.count(OPENING) == 1
    assert result.count(ENDING) == 1
    assert result.count(SIGNATURE) == 1
    assert result.endswith(SIGNATURE)
    assert result.index(ENDING) < result.index(SIGNATURE)

    validation = validate_brand_application(result, _brand())
    assert validation["ok"] is True, validation["issues"]
    assert validation["checks"]["opening"]["passed"] is True
    assert validation["checks"]["ending"]["passed"] is True
    assert validation["checks"]["signature"]["found_count"] == 1


def test_apply_is_idempotent_and_mid_body_mention_not_treated_as_applied():
    config = _brand()
    first = apply_brand_to_content_detailed("### 章\n\n正文。", config)
    second = apply_brand_to_content_detailed(first["content"], config)
    assert second["changed"] is False
    assert second["content"] == first["content"]
    assert second["content"].count(OPENING) == 1

    # 正文中间恰好出现相同文字，不能当作「开头已应用」
    mid = f"### 章\n\n前文引用：\n\n{OPENING}\n\n正文。"
    report = apply_brand_to_content_detailed(mid, config)
    assert report["applied"]["opening"] is True
    assert any("正文中间" in warning for warning in report["warnings"])
    # 不删除原引用段落；固定开头位于正文最前
    assert report["content"].count(OPENING) == 2
    assert report["content"].split("\n\n")[0] == OPENING
    assert report["content"].split("\n\n")[1] == "### 章"


def test_similar_rewritten_opening_produces_warning_without_deleting_body():
    config = _brand(
        opening_template="大家好，我是 {{author_name}}。",
        ending_enabled=False,
        signature_enabled=False,
    )
    rewritten = "大家好，我是小奏，今天想和大家聊聊这个项目。"
    content = f"### 章\n\n{rewritten}\n\n正文。"
    report = apply_brand_to_content_detailed(content, config)
    assert any("与固定开头相似" in warning for warning in report["warnings"])
    # 不自动删除用户/模型原文
    assert rewritten in report["content"]
    # 固定开头仍确定性插入
    assert "大家好，我是 小奏。" in report["content"]


def test_switches_off_empty_author_and_invalid_template():
    disabled = _brand(opening_enabled=False, ending_enabled=False, signature_enabled=False)
    report = apply_brand_to_content_detailed("### 章\n\n正文。", disabled)
    assert report["changed"] is False
    assert report["content"] == "### 章\n\n正文。"

    # 空作者名：跳过引用作者信息的模板，不渲染 undefined/None/残缺句
    empty_author = _brand(
        author_name="",
        opening_enabled=True,
        opening_template="大家好，我是 {{author_name}}。",
        ending_enabled=False,
        signature_enabled=False,
    )
    report = apply_brand_to_content_detailed("### 章\n\n正文。", empty_author)
    assert report["changed"] is False
    assert "undefined" not in report["content"]
    assert "None" not in report["content"]
    assert "我是 。" not in report["content"]
    assert any("作者身份信息为空" in warning for warning in report["warnings"])

    # 非法模板：跳过并报告，不把占位符/代码写进正文
    bad = _brand(opening_template="欢迎 {{ __import__('os').system('id') }}", ending_enabled=False, signature_enabled=False)
    report = apply_brand_to_content_detailed("### 章\n\n正文。", bad)
    assert report["changed"] is False
    assert "{{" not in report["content"]
    validation = validate_brand_application(report["content"], bad)
    assert validation["ok"] is False
    assert any("模板配置错误" in issue for issue in validation["issues"])


def test_validate_reports_missing_opening_and_duplicate_signature():
    config = _brand(ending_enabled=False)
    missing = validate_brand_application("### 章\n\n正文。", config)
    assert missing["ok"] is False
    assert any("固定开头未生效" in issue for issue in missing["issues"])

    applied = apply_brand_to_content_detailed("### 章\n\n正文。", config)["content"]
    duplicated = applied + "\n\n" + SIGNATURE
    result = validate_brand_application(duplicated, config)
    assert result["ok"] is False
    assert any("作者签名出现 2 次" in issue for issue in result["issues"])

    # 重复自我介绍（合法开头之外又出现打招呼）
    repeated = applied.replace("正文。", "正文。\n\n大家好，我是小奏。")
    result = validate_brand_application(repeated, config)
    assert result["ok"] is False
    assert any("重复自我介绍" in issue for issue in result["issues"])


def test_single_article_override_has_highest_priority():
    config = _brand(
        opening_template="全局开头 {{author_name}}",
        platform_overrides={"wechat": {"opening_template": "平台开头 {{author_name}}"}},
        article_type_overrides={"technical": {"opening_template": "类型开头 {{author_name}}"}},
        article_overrides={"a1": {"opening_template": "单篇开头 {{author_name}}"}},
    )
    effective = resolve_author_brand(
        config, platform="wechat", article_type="technical", article_id="a1"
    )
    report = apply_brand_to_content_detailed("### 章\n\n正文。", effective)
    assert "单篇开头 小奏" in report["content"]
    assert "类型开头" not in report["content"]


# ---- Pipeline 集成 ----


async def _save_brand(client, patch: dict) -> None:
    resp = await client.put("/api/v1/branding", json=patch)
    assert resp.status_code == 200, resp.text


async def _wait_run(client, run_id: str, timeout: float = 20.0) -> dict:
    run: dict = {}
    for _ in range(int(timeout * 10)):
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
    return run


async def _generate(client, **payload) -> dict:
    body = {
        "mode": "creative",
        "manual_text": "这是一个性能优化工具的素材。顺序写速度提升 42%，默认开启 WAL 模式。",
        "manual_title": "性能优化工具",
        "target_words": 1500,
    }
    body.update(payload)
    resp = await client.post("/api/v1/pipeline/runs", json=body)
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    return await _wait_run(client, run_id)


async def test_pipeline_assembly_applies_brand_and_final_validation_ok(client, scripted_provider):
    await _save_brand(client, _brand())
    run = await _generate(client)

    assert run["status"] == "SUCCESS", run.get("error_message")
    assembly = run["stage_outputs"]["article_assembly"]
    assert assembly["brand"]["applied"]["opening"] is True
    assert assembly["brand"]["applied"]["ending"] is True
    assert assembly["brand"]["applied"]["signature"] is True
    assert assembly["content"].count(OPENING) == 1

    article = (await client.get(f"/api/v1/articles/{run['article_id']}")).json()
    content = article["content"]
    assert content.startswith(OPENING)
    assert content.index(OPENING) < content.index("###")
    assert content.count(OPENING) == 1
    assert content.count(ENDING) == 1
    assert content.count(SIGNATURE) == 1
    assert content.endswith(SIGNATURE)
    assert content.index(ENDING) < content.index(SIGNATURE)

    final = run["stage_outputs"]["final_validation"]
    validation = final["brand"]["validation"]
    assert validation["ok"] is True, validation["issues"]
    assert validation["checks"]["opening"]["passed"] is True
    assert validation["checks"]["ending"]["passed"] is True
    assert validation["checks"]["signature"]["found_count"] == 1
    assert final["checks"]["brand_ok"] is True


async def test_deai_preserves_brand_and_never_sees_brand_blocks(client, scripted_provider):
    await _save_brand(client, _brand())

    def deai_hook(prompt: str) -> str:
        tail = prompt.split("文章全文：", 1)[-1].strip()
        return f"{tail}\n\n去 AI 味改写后的补充说明：保留 42% 的顺序写提升事实。"

    scripted_provider.hooks["deai"] = deai_hook
    run = await _generate(client)

    assert run["status"] == "SUCCESS", run.get("error_message")
    deai_prompts = "\n".join(scripted_provider.prompts.get("deai", []))
    # 固定品牌块在去 AI 味前被剥离，模型既看不到也不会改写/删除它们
    assert OPENING not in deai_prompts
    assert SIGNATURE not in deai_prompts

    article = (await client.get(f"/api/v1/articles/{run['article_id']}")).json()
    content = article["content"]
    assert content.count(OPENING) == 1
    assert content.count(ENDING) == 1
    assert content.count(SIGNATURE) == 1
    assert content.endswith(SIGNATURE)
    assert "去 AI 味改写后的补充说明" in content
    assert run["stage_outputs"]["final_validation"]["brand"]["validation"]["ok"] is True


async def test_faithful_mode_skips_brand_injection(client, scripted_provider):
    await _save_brand(client, _brand())
    run = await _generate(
        client,
        mode="faithful",
        manual_text="SQLite uses WAL mode by default. WAL improves concurrency for readers.",
    )
    assert run["status"] == "SUCCESS", run.get("error_message")
    article = (await client.get(f"/api/v1/articles/{run['article_id']}")).json()
    assert OPENING not in article["content"]
    assert ENDING not in article["content"]
    assert SIGNATURE not in article["content"]
    validation = run["stage_outputs"]["final_validation"]["brand"]["validation"]
    assert validation.get("skipped") == "faithful"


async def test_resume_and_section_regeneration_do_not_duplicate_brand(client, scripted_provider):
    await _save_brand(client, _brand())
    run = await _generate(client)
    assert run["status"] == "SUCCESS"
    run_id = run["id"]

    # 断点恢复（从组装阶段重跑）
    resp = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume", json={"from_stage": "article_assembly"})
    assert resp.status_code == 200, resp.text
    resumed = await _wait_run(client, run_id)
    assert resumed["status"] == "SUCCESS", resumed.get("error_message")
    article = (await client.get(f"/api/v1/articles/{resumed['article_id']}")).json()
    assert article["content"].count(OPENING) == 1
    assert article["content"].count(ENDING) == 1
    assert article["content"].count(SIGNATURE) == 1

    # 单章重生成：只重写该章，不会重复添加作者介绍/结尾/签名
    resp = await client.post(
        f"/api/v1/pipeline/runs/{run_id}/sections/section-1/regenerate"
    )
    assert resp.status_code == 200, resp.text
    regenerated = await _wait_run(client, run_id)
    assert regenerated["status"] == "SUCCESS", regenerated.get("error_message")
    final_content = (await client.get(f"/api/v1/articles/{regenerated['article_id']}")).json()["content"]
    assert final_content.count(OPENING) == 1
    assert final_content.count(ENDING) == 1
    assert final_content.count(SIGNATURE) == 1
    assert final_content.endswith(SIGNATURE)


async def test_disable_opening_on_rerun_removes_auto_inserted_opening(client, scripted_provider):
    await _save_brand(client, _brand())
    run = await _generate(client)
    assert run["status"] == "SUCCESS"
    article_id = run["article_id"]
    assert OPENING in (await client.get(f"/api/v1/articles/{article_id}")).json()["content"]

    # 用户关闭固定开头后重新运行（旧快照不得继续保留自动插入内容）
    await _save_brand(client, {"opening_enabled": False})
    resp = await client.post(
        f"/api/v1/pipeline/runs/{run['id']}/resume",
        json={"from_stage": "article_assembly"},
    )
    assert resp.status_code == 200, resp.text
    rerun = await _wait_run(client, run["id"])
    assert rerun["status"] == "SUCCESS", rerun.get("error_message")
    content = (await client.get(f"/api/v1/articles/{article_id}")).json()["content"]
    assert OPENING not in content

    # 新运行也不插入
    scripted_provider.prompts.clear()
    fresh = await _generate(client)
    assert fresh["status"] == "SUCCESS"
    fresh_content = (await client.get(f"/api/v1/articles/{fresh['article_id']}")).json()["content"]
    assert OPENING not in fresh_content


async def test_manual_brand_update_wins_over_old_snapshot_and_history_versions_kept(client, scripted_provider):
    await _save_brand(client, _brand())
    run = await _generate(client)
    assert run["status"] == "SUCCESS"
    article_id = run["article_id"]
    old_content = (await client.get(f"/api/v1/articles/{article_id}")).json()["content"]
    assert OPENING in old_content

    new_opening = "新的固定开头：小奏技术，专注后端与 AI 工程"
    await _save_brand(client, {"opening_template": new_opening})

    # 只改配置不重跑：历史文章与旧运行快照保持不变
    assert "opening_template" in (await client.get(f"/api/v1/pipeline/runs/{run['id']}")).json()[
        "config_snapshot"
    ]["author_brand_snapshot"]
    assert new_opening not in (await client.get(f"/api/v1/articles/{article_id}")).json()["content"]
    versions_before = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    contents_before = [
        (await client.get(f"/api/v1/articles/{article_id}/versions/{v['version_no']}")).json()["content"]
        for v in versions_before
    ]
    assert any(OPENING in content for content in contents_before)

    # 用户手动修改固定开头后再重跑：不被旧快照覆盖
    resp = await client.post(
        f"/api/v1/pipeline/runs/{run['id']}/resume",
        json={"from_stage": "article_assembly"},
    )
    assert resp.status_code == 200, resp.text
    rerun = await _wait_run(client, run["id"])
    assert rerun["status"] == "SUCCESS", rerun.get("error_message")
    updated = (await client.get(f"/api/v1/articles/{article_id}")).json()["content"]
    assert new_opening in updated
    assert OPENING not in updated
    # 历史版本仍保留旧开头，不被当前配置改写
    versions_after = (await client.get(f"/api/v1/articles/{article_id}/versions")).json()
    contents_after = [
        (await client.get(f"/api/v1/articles/{article_id}/versions/{v['version_no']}")).json()["content"]
        for v in versions_after
    ]
    assert any(OPENING in content for content in contents_after)
    assert len(versions_after) >= len(versions_before)
