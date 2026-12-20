"""真实文章质量回归：Prompt 版本溯源、阶段级 Claim 变化与首次引入定位。

覆盖五类真实问题：
1. 暖缓存被解释为第二次打开；
2. WebAssembly 沙箱被描述为安全保证；
3. README 声称被写成已实际验证；
4. 窗口打开时间与项目就绪时间混同；
5. Benchmark 复现入口被推导为同类项目很少见。

以及：Prompt 文件版本 vs 数据库生效版本、StageRun 实际 Prompt/模型参数记录、
quality_review→quality_revise 问题完整传递、quality_revise/deai 回归拦截、
历史 StageRun 兼容。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time

from mediaflow.pipeline.claims import coerce_claim, verify_claim
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.quality_regression import (
    build_stage_quality_trace,
    detect_quality_issues,
    summarize_quality_regression,
)
from tests.test_pipeline import _wait_run_status


def _fact(**overrides):
    fact = {
        "fact_id": "fact-1",
        "fact_text": "",
        "fact_type": "feature",
        "verification_status": "VERIFIED",
        "evidence_type": "README",
        "source_excerpt": "",
        "source_file_path": "README.md",
        "source_line_start": 1,
        "source_line_end": 1,
        "commit_sha": "abc1234",
    }
    fact.update(overrides)
    return fact


FIVE_ISSUE_FACTS = [
    _fact(
        fact_id="warm",
        fact_text="README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间",
        source_excerpt="热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间",
    ),
    _fact(
        fact_id="wasm",
        fact_text="运行时使用 WebAssembly 沙箱隔离插件",
        fact_type="architecture",
        evidence_type="SOURCE_CODE",
        source_excerpt="const module = new WebAssembly.Module(code);",
        source_file_path="src/sandbox.ts",
        source_title="src/sandbox.ts",
    ),
    _fact(
        fact_id="readme-api",
        fact_text="插件 API 支持扩展",
        source_excerpt="Plugin API supports extensions",
        source_file_path="README.md",
    ),
    _fact(
        fact_id="benchmark-entry",
        fact_text="项目提供 Benchmark 复现入口，README 给出 0.9 秒窗口启动耗时",
        source_excerpt="npm run bench（Benchmark 复现入口）",
        source_file_path="README.md",
    ),
]

FIVE_ISSUE_ARTICLE = "\n".join(
    [
        "热缓存就是第二次打开时缓存已命中，所以启动更快。",
        "WebAssembly 沙箱提供了安全保证，让用户放心使用。",
        "插件 API 已经过实际验证，是成熟可用的产品能力。",
        "项目窗口打开耗时 0.9 秒，也就是说 0.9 秒内即可就绪并开始检索。",
        "项目提供了 Benchmark 复现入口，这类性能声明在同类项目中并不多见。",
    ]
)


def test_five_real_article_issues_are_detected_by_claim_and_quality_scan():
    issues = detect_quality_issues(FIVE_ISSUE_ARTICLE, FIVE_ISSUE_FACTS)
    codes = {item["code"] for item in issues}
    assert {
        "warm_cache_as_second_open",
        "wasm_sandbox_as_security_guarantee",
        "readme_claim_as_verified",
        "window_open_as_ready_time",
        "benchmark_entry_as_rarity",
    } <= codes

    # 每条问题句在有事实清单时也不能被 verify_claim 判成 VERIFIED（有证据的事实）。
    checks = {
        "warm_cache_as_second_open": (
            "热缓存就是第二次打开时缓存已命中，所以启动更快。", "warm", "mechanism_detail"
        ),
        "wasm_sandbox_as_security_guarantee": (
            "WebAssembly 沙箱提供了安全保证，让用户放心使用。", "wasm", "security"
        ),
        "readme_claim_as_verified": (
            "插件 API 已经过实际验证，是成熟可用的产品能力。", "readme-api", "maturity"
        ),
        "window_open_as_ready_time": (
            "项目窗口打开耗时 0.9 秒，也就是说 0.9 秒内即可就绪并开始检索。", "warm", "time_scope"
        ),
        "benchmark_entry_as_rarity": (
            "项目提供了 Benchmark 复现入口，这类性能声明在同类项目中并不多见。",
            "benchmark-entry",
            "rarity",
        ),
    }
    for name, (text, fact_id, domain) in checks.items():
        claim = coerce_claim(
            {
                "claim_id": name,
                "claim_text": text,
                "claim_type": "DIRECT_FACT",
                "evidence_ids": [fact_id],
            },
            1,
            text,
        )
        result = verify_claim(claim, FIVE_ISSUE_FACTS)
        assert result["verification_status"] != "VERIFIED", name
        assert result.get("hedging_required") is True, name
        assert domain in (result.get("conclusion_domain") or ""), (name, result)


def test_correct_qualifications_are_not_flagged():
    safe = (
        "README 没有给出索引就绪时间，不能把开窗时间当成可检索时间。\n"
        "WebAssembly 沙箱用于隔离执行，当前素材没有安全审计，不能保证安全。\n"
        "插件 API 支持扩展，但 README 自述尚未经过源码验证。\n"
        "项目提供 Benchmark 复现入口，但素材没有同类项目对比，不足以判断是否少见。"
    )
    issues = detect_quality_issues(safe, FIVE_ISSUE_FACTS)
    assert issues == [], [item["code"] for item in issues]


def test_stage_trace_records_claim_changes_and_reintroduction_lineage():
    facts = FIVE_ISSUE_FACTS
    before = "WebAssembly 沙箱提供了安全保证，让用户放心使用。"
    fixed = "WebAssembly 沙箱用于隔离执行，安全效果仍需安全测试验证。"
    attempted = fixed + "\n\nWebAssembly 沙箱提供了安全保证，让用户放心使用。"
    traces = [
        build_stage_quality_trace(
            "quality_review", before, before, facts, prompt_meta={"template_key": "quality_review"}
        ),
        build_stage_quality_trace(
            "quality_revise", before, fixed, facts, prompt_meta={"template_key": "quality_revise"}
        ),
        build_stage_quality_trace(
            "deai",
            fixed,
            fixed,
            facts,
            prompt_meta={"template_key": "deai"},
            attempted_after_content=attempted,
            reverted=True,
        ),
    ]
    lineage = summarize_quality_regression(traces)
    record = next(
        item for item in lineage["issues"]
        if item["code"] == "wasm_sandbox_as_security_guarantee"
    )
    assert record["fixed_stage"] == "quality_revise"
    assert "deai" in record["attempted_reintroduced_stages"]
    assert "deai" in record["guard_reverted_stages"]
    assert record["status"] == "blocked_reverted"
    assert lineage["claim_changes"][1]["stage"] == "quality_revise"
    assert "claim_changes" in lineage["claim_changes"][1]


async def test_prompt_manager_distinguishes_file_and_db_effective_versions(app, tmp_path, monkeypatch):
    import mediaflow.pipeline.prompts as prompts_mod

    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    template = prompts_dir / "probe_template.j2"
    template.write_text(
        "[mediaflow-stage:probe_template]\nA {{ value }}", encoding="utf-8"
    )
    monkeypatch.setattr(prompts_mod, "PROMPTS_DIR", prompts_dir)
    manager = PromptManager(app.state.container.session_factory)

    rendered, label = await manager.render("probe_template", {"value": "one"})
    assert "A one" in rendered
    first = await manager.provenance("probe_template")
    assert first["active_source"] == "database"
    assert first["sync_status"] == "synced"
    assert first["db_version"] == 1
    assert first["file_hash"] == first["db_content_hash"]
    assert first["active_version"].endswith(":dbv1")
    assert first["active_hash"][:12] in label

    # 用户直接修改 .j2：数据库旧版本仍生效，但 provenance 必须明确区分文件与 DB。
    template.write_text(
        "[mediaflow-stage:probe_template]\nB {{ value }}", encoding="utf-8"
    )
    future = time.time() + 5
    os.utime(template, (future, future))
    second = await manager.provenance("probe_template")
    assert second["database_overrides_file"] is True
    assert second["file_changed_after_db"] is True
    assert second["sync_status"] == "file_changed_after_db"
    assert second["file_hash"] != second["db_content_hash"]
    assert second["active_source"] == "database"
    rendered_db, _ = await manager.render("probe_template", {"value": "two"})
    assert "A two" in rendered_db and "B two" not in rendered_db

    listing = await manager.list_templates()
    item = next(row for row in listing if row["key"] == "probe_template")
    assert item["file_hash"] == second["file_hash"]
    assert item["db_content_hash"] == second["db_content_hash"]
    assert item["database_overrides_file"] is True
    assert item["effective_version"] == item["active_version"]

    synced = await manager.sync_from_file("probe_template")
    assert synced["db_version"] == 2
    assert synced["sync_status"] == "synced"
    rendered_file, _ = await manager.render("probe_template", {"value": "three"})
    assert "B three" in rendered_file


async def test_stage_run_records_actual_prompt_content_hash_version_and_model_params(
    client, scripted_provider
):
    current = (await client.get("/api/v1/prompts/understand")).json()
    edited = current["content"] + "\n<!-- db-override-probe -->"
    put = await client.put("/api/v1/prompts/understand", json={"content": edited})
    assert put.status_code == 200

    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    row = next(item for item in run["stage_runs"] if item["stage_key"] == "understand")
    assert row["prompt_content"] and "db-override-probe" in row["prompt_content"]
    assert row["prompt_hash"] == hashlib.sha256(row["prompt_content"].encode()).hexdigest()
    assert row["model"] == "scripted-1"
    assert row["model_params"]["model"] == "scripted-1"
    assert row["model_params"]["max_tokens"] > 0
    assert row["model_params"]["json_mode"] is True
    meta = row["prompt_meta"]
    assert meta["template_key"] == "understand"
    assert meta["prompt_hash"] == row["prompt_hash"]
    assert meta["active_source"] == "database"
    assert meta["db_version"] == put.json().get("version", meta["db_version"])
    assert meta["db_version"] > current.get("version", 0)
    assert meta["db_content_hash"] != meta["file_hash"]
    assert meta["database_overrides_file"] is True
    assert meta["file_hash"]
    assert meta["sync_status"] in ("db_overrides_file", "file_changed_after_db")
    pv = run["prompt_versions"]["understand"]
    assert pv["template"] == "understand"
    assert pv["active_source"] == "database"
    assert pv["db_version"] == meta["db_version"]
    assert pv["prompt_hash"] == row["prompt_hash"]


async def test_historical_stage_run_without_new_provenance_fields_remains_readable(
    client, app
):
    from mediaflow.models.pipeline import GenerationRun, StageRun

    async with app.state.container.session_factory() as session:
        run = GenerationRun(
            mode="creative",
            status="SUCCESS",
            stage_outputs={},
            config_snapshot={},
            prompt_versions={},
        )
        session.add(run)
        await session.flush()
        session.add(
            StageRun(
                run_id=run.id,
                stage_key="understand",
                status="SUCCESS",
                template_key="understand",
                template_version="understand@legacy:dbv1",
                model="legacy-model",
                input_snapshot={"prompt": "历史 StageRun 的截断 Prompt 快照"},
            )
        )
        await session.commit()
        run_id = run.id

    detail = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
    row = detail["stage_runs"][0]
    assert row["template_version"] == "understand@legacy:dbv1"
    assert row["prompt_content"] == "历史 StageRun 的截断 Prompt 快照"
    assert row["prompt_hash"] == hashlib.sha256(
        "历史 StageRun 的截断 Prompt 快照".encode()
    ).hexdigest()
    assert row["prompt_meta"]["legacy"] is True
    assert row["model"] == "legacy-model"
    assert row["model_params"] == {}


async def test_quality_review_passes_all_issues_to_quality_revise(
    client, scripted_provider
):
    model_issues = [f"问题{i}：需要修订的第 {i} 个质量问题" for i in range(1, 16)]

    scripted_provider.hooks["quality_review"] = lambda prompt: json.dumps(
        {"score": 6, "issues": model_issues, "suggestions": []}, ensure_ascii=False
    )

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        return json.dumps(
            {"summary": "未改动", "revised_content": content, "applied_issue_ids": []},
            ensure_ascii=False,
        )

    scripted_provider.hooks["quality_revise"] = revise_hook
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    review = run["stage_outputs"]["quality_review"]
    assert review["issues_total"] == len(review["issue_records"])
    assert [record["message"] for record in review["issue_records"][:15]] == model_issues
    assert len(review["issues"]) == len(review["issue_records"])

    revise_prompt = scripted_provider.prompts["quality_revise"][-1]
    for issue in model_issues:
        assert issue in revise_prompt
    revise = run["stage_outputs"]["quality_revise"]
    assert revise["issues_forwarded"] >= 15
    assert [f"qr-{i}" for i in range(1, 16)] == revise["forwarded_issue_ids"][:15]


async def test_quality_revise_introducing_issue_is_reverted_and_located(
    client, scripted_provider
):
    scripted_provider.hooks["quality_review"] = lambda prompt: json.dumps(
        {"score": 6, "issues": ["需要精简表达"], "suggestions": []}, ensure_ascii=False
    )

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        bad = content + "\n\nWebAssembly 沙箱提供了安全保证，让用户放心使用。"
        return json.dumps(
            {"summary": "增加说明", "revised_content": bad, "applied_issue_ids": ["qr-1"]},
            ensure_ascii=False,
        )

    scripted_provider.hooks["quality_revise"] = revise_hook
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    revise = run["stage_outputs"]["quality_revise"]
    assert revise["skipped"] is True
    assert revise["reason"] == "quality_regression"
    assert "wasm_sandbox_as_security_guarantee" in revise["introduced_issues"]
    assert "安全保证" not in revise["content"]
    trace = revise["quality_trace"]
    assert trace["reverted"] is True
    assert "wasm_sandbox_as_security_guarantee" in trace["attempted_after"]["issue_codes"]
    final = run["stage_outputs"]["final_validation"]
    assert "安全保证" not in final["content"]
    record = next(
        item for item in final["quality_regression"]["issues"]
        if item["code"] == "wasm_sandbox_as_security_guarantee"
    )
    assert "quality_revise" in record["attempted_introduced_stages"]
    assert record["status"] == "blocked_reverted"


async def test_deai_reintroducing_fixed_issue_is_reverted_and_lineage_shows_deai(
    client, scripted_provider
):
    def writing_hook(prompt: str) -> str:
        match = re.search(r"正在写：第 \d+/\d+ 章 —— (.+)", prompt)
        title = match.group(1).strip() if match else "章节"
        if "认识这个工具" in title:
            return (
                f"### {title}\n\n"
                "WebAssembly 沙箱提供了安全保证，让用户放心使用。顺序写速度提升 42%。"
            )
        return f"### {title}\n\n本节讨论 42% 顺序写提升与 WAL 模式的适用边界。"

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        fixed = content.replace(
            "WebAssembly 沙箱提供了安全保证，让用户放心使用。",
            "WebAssembly 沙箱用于隔离执行，其安全效果仍需安全测试验证。",
        )
        return json.dumps(
            {"summary": "修正安全保证表述", "revised_content": fixed,
             "applied_issue_ids": ["qr-1"]},
            ensure_ascii=False,
        )

    def deai_hook(prompt: str) -> str:
        body = prompt.split("文章全文：", 1)[-1].split("\n规则：", 1)[0].strip()
        return body + "\n\n补充：WebAssembly 沙箱提供了安全保证，让用户放心使用。"

    scripted_provider.hooks["writing"] = writing_hook
    scripted_provider.hooks["quality_revise"] = revise_hook
    scripted_provider.hooks["deai"] = deai_hook
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    deai = run["stage_outputs"]["deai"]
    assert deai["semantic_guard"]["blocked"] is True
    assert "安全保证" not in deai["content"]
    assert "仍需安全测试验证" in deai["content"]
    assert deai["quality_trace"]["reverted"] is True
    assert "wasm_sandbox_as_security_guarantee" in deai["quality_trace"]["attempted_after"]["issue_codes"]
    assert "wasm_sandbox_as_security_guarantee" not in deai["quality_trace"]["after"]["issue_codes"]
    final = run["stage_outputs"]["final_validation"]
    assert "安全保证" not in final["content"]
    record = next(
        item for item in final["quality_regression"]["issues"]
        if item["code"] == "wasm_sandbox_as_security_guarantee"
    )
    assert "deai" in record["attempted_reintroduced_stages"]
    assert "deai" in record["guard_reverted_stages"]
    assert record["status"] == "blocked_reverted"
    assert final["quality_regression"]["prompt_provenance"]["quality_revise"]["template_key"] == "quality_revise"
