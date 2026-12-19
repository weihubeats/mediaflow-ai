"""AI 上下文诊断与证据追溯测试（确定性审计 / 阶段与章节明细 / run 级聚合）。

覆盖：
- 每 AI 阶段审计字段完整（stage_key/model/input_budget/actual_input_tokens/context_usage/
  source_count/file_count/evidence_count/fact_count/truncated/omitted_items/warnings）；
- GitHub 37 个采集文件 / 12 个注入 Prompt / 25 个因预算排除，前后端统计与真实 Prompt 一致；
- 章节缺少证据时明确告警且不标记证据完整；
- 上下文超预算 / 截断明细；
- 只有 README 没有源码时给出 README-only 提示；
- 章节写作部分失败（不完整章节不标完整）与断点续跑后审计仍保留且最终完整。
"""

from __future__ import annotations

import json
import re

from mediaflow.models.source import SOURCE_FETCHED, Source
from mediaflow.pipeline.context import GenerationContext
from mediaflow.pipeline.context_diagnostics import (
    README_ONLY_NOTICE,
    analyze_github_sections,
    build_run_context_diagnostics,
    build_section_audit,
    build_stage_audit,
)
from mediaflow.sources.urls import url_hash
from tests.test_fact_evidence import _compaction_analysis
from tests.test_pipeline import _wait_run_status

README_MATERIAL = (
    "# Demo Project\n\n"
    "这是一款用于演示的性能优化工具，顺序写速度提升 42%，默认开启 WAL 模式。\n"
)


async def _add_github_source(client, analysis: dict, *, content: str = README_MATERIAL) -> str:
    container = client._transport.app.state.container
    url = f"https://github.com/o/r-{url_hash(str(id(analysis)))}"
    async with container.session_factory() as session:
        source = Source(
            url=url,
            url_hash=url_hash(url),
            source_type="github",
            target_kind="repo",
            fetch_status=SOURCE_FETCHED,
            title="o/r",
            content=content,
            analysis=analysis,
            metadata_json={"branch": "main"},
        )
        session.add(source)
        await session.commit()
        return source.id


def _patch_understand_no_github_material(scripted_provider) -> None:
    """保持默认脚本 Provider 行为（确认提示词标记可路由）。"""
    assert scripted_provider is not None


# ---------------------------------------------------------------------------
# 一、确定性审计单元测试
# ---------------------------------------------------------------------------


def test_stage_audit_contains_required_fields_and_omitted_details():
    ctx = GenerationContext(run_id="run-ctx-1")
    ctx.material["sources"] = [{"id": "s1"}]
    ctx.context_report.append(
        {
            "stage": "understand",
            "label": "素材",
            "kind": "truncation",
            "truncated": True,
            "original_chars": 12000,
            "kept_chars": 5000,
            "omitted_chars": 7000,
            "skipped_code_blocks": 1,
            "skipped_quotes": 0,
            "protected_truncated": False,
        }
    )
    ctx.warnings.append("上下文截断（understand·素材）：保留前 5000/12000 字符，省略 7000 字符")
    audit = build_stage_audit(
        ctx,
        "understand",
        model="demo-model",
        input_budget=6000,
        prompt="x" * 5200,
        warning_start=0,
        fact_count=3,
        file_count=7,
        evidence_count=5,
        included_file_paths=["src/a.py"],
        excerpt_file_paths=["src/a.py"],
        dropped_file_paths=["src/b.py"],
        dropped_evidence_ids=["ev-2"],
    )
    for key in (
        "stage_key",
        "model",
        "input_budget",
        "actual_input_tokens",
        "context_usage",
        "source_count",
        "file_count",
        "evidence_count",
        "fact_count",
        "truncated",
        "omitted_items",
        "warnings",
    ):
        assert key in audit, key
    assert audit["stage_key"] == "understand"
    assert audit["model"] == "demo-model"
    assert audit["input_budget"] == 6000
    assert audit["actual_input_tokens"] > 0
    assert audit["context_usage"] > 0
    assert audit["source_count"] == 1
    assert (audit["file_count"], audit["evidence_count"], audit["fact_count"]) == (7, 5, 3)
    assert audit["truncated"] is True
    assert audit["over_budget"] is True
    assert any(item["kind"] == "chars" for item in audit["omitted_items"])
    assert any(item["kind"] == "file" and item["path"] == "src/b.py" for item in audit["omitted_items"])
    assert any(item["kind"] == "evidence" and item["id"] == "ev-2" for item in audit["omitted_items"])
    assert any("上下文截断" in w for w in audit["warnings"])


def test_section_audit_missing_evidence_warns_and_never_marks_complete():
    ctx = GenerationContext(run_id="run-ctx-2")
    ctx.context_report.append(
        {
            "stage": "writing",
            "label": "第1章事实清单",
            "kind": "truncation",
            "truncated": True,
            "facts_total": 4,
            "facts_kept": 2,
            "facts_omitted": 2,
            "omitted_fact_ids": ["fact-3", "fact-4"],
            "budget": 100,
        }
    )
    ctx.warnings.append("上下文截断（writing·第1章事实清单）：保留 2/4 条完整事实，省略 2 条")
    stage_audit = build_stage_audit(
        ctx,
        "writing",
        model="demo-model",
        input_budget=2000,
        prompt="写作提示词",
        fact_count=2,
    )
    github_sections = analyze_github_sections(
        [
            {
                "section_id": "sec-missing",
                "title": "缺少证据的章节",
                "required_evidence": ["关键性能数据"],
            }
        ],
        {"sampling": {"files": []}, "evidence_index": []},
        {"sampling": {"files": []}, "evidence_index": []},
        {},
    )
    audit = build_section_audit(
        ctx,
        section={
            "section_id": "sec-missing",
            "title": "缺少证据的章节",
            "required_evidence": ["关键性能数据"],
        },
        index=1,
        total=1,
        prompt="写作提示词",
        stage_audit=stage_audit,
        github_sections=github_sections,
        selected_fact_ids=[],
        omitted_fact_ids=["fact-3", "fact-4"],
        github_collection={"readme_only": False, "has_source_code": False},
    )
    for key in (
        "section_id",
        "section_title",
        "selected_file_paths",
        "selected_evidence_ids",
        "selected_fact_ids",
        "omitted_file_paths",
        "omitted_evidence_ids",
    ):
        assert key in audit, key
    assert audit["section_id"] == "sec-missing"
    assert audit["selected_fact_ids"] == []
    assert audit["omitted_fact_ids"] == ["fact-3", "fact-4"]
    assert audit["missing_evidence"] is True
    assert audit["evidence_complete"] is False
    assert "missing_evidence" in audit["incomplete_reasons"]
    assert "facts_omitted_by_budget" in audit["incomplete_reasons"]
    assert any("缺少可用事实/证据支撑" in w for w in audit["warnings"])


# ---------------------------------------------------------------------------
# 二、GitHub 37 采集 / 12 注入 / 25 预算排除（与真实 Prompt 注入一致）
# ---------------------------------------------------------------------------


async def test_github_37_collected_12_injected_25_excluded_matches_prompt(
    client, scripted_provider
):
    analysis = _compaction_analysis(n_files=37, n_sections=10)
    source_id = await _add_github_source(client, analysis)
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "technical",
            "source_id": source_id,
            "target_words": 1200,
            "instruction": "面向后端开发者",
            "budgets": {
                "github_analysis_for_understand": 4200,
                "github_analysis_for_writing": 4200,
            },
        },
    )
    assert resp.status_code == 200, resp.text
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    diagnostics = run["context_diagnostics"]
    overview = diagnostics["github_overview"]
    assert overview["collected_files_count"] == 37
    assert overview["selected_files_count"] == 12
    assert overview["prompt_files_count"] == 12
    assert overview["excluded_files_count"] == 25
    assert overview["excluded_by_budget_count"] == 25
    assert len(overview["excluded_evidence_ids"]) == 25
    assert [item["key"] for item in overview["funnel"]] == [
        "collected",
        "selected",
        "prompt",
        "cited",
    ]
    assert [item["count"] for item in overview["funnel"]][:3] == [37, 12, 12]

    # 与真实 Prompt 注入记录交叉核对（分两层）：
    # 1) 文件索引层：写作 Prompt 的 github_analysis 索引恰好含 12 个文件路径
    collected = overview["collected_files"]
    writing_prompts = scripted_provider.prompts.get("writing", [])
    assert writing_prompts
    first_prompt = writing_prompts[0]
    marker = "仓库分析报告（已验证事实，只能引用其中的信息）："
    marker_idx = first_prompt.find(marker)
    assert marker_idx >= 0
    json_start = marker_idx + len(marker)
    index_payload, _end = json.JSONDecoder().raw_decode(first_prompt[json_start:])
    index_paths = [item["path"] for item in index_payload.get("sampling", {}).get("files", [])]
    index_paths += [
        item["path"] for item in index_payload.get("evidence_index", []) if item.get("path")
    ]
    index_paths = list(dict.fromkeys(index_paths))
    assert len(index_paths) == 12
    assert set(index_paths) == set(overview["selected_files"])
    assert set(index_paths) == set(overview["prompt_files"])
    excluded = set(collected) - set(index_paths)
    assert len(excluded) == 25
    assert set(overview["excluded_files"]) == excluded

    # 2) 源码摘录层：实际注入的源码证据路径确实出现在各章 Prompt 的源码证据块中，
    #    且与文件索引（selected_files）分开记录——文件索引保留不等于源码已注入。
    source_overview = diagnostics["source_evidence_overview"]
    injected_paths = set(source_overview["injected_file_paths"])
    assert injected_paths
    prompt_source_paths: set[str] = set()
    for prompt in writing_prompts:
        prompt_source_paths.update(re.findall(r"\[源码证据 [^\]\]]+\] `([^`]+)`", prompt))
    assert prompt_source_paths == injected_paths
    assert source_overview["injected_file_count"] == len(injected_paths)

    # 章节级审计 + 重要证据被预算省略的告警：影响章节绝不标记证据完整
    section_audits = diagnostics["section_audits"]
    assert len(section_audits) == 4
    for section in section_audits:
        assert set(section["selected_file_paths"]) == set(index_paths)
        assert len(section["omitted_file_paths"]) > 0
        assert len(section["omitted_evidence_ids"]) > 0
        assert section["affected_by_dropped_evidence"] is True
        assert "important_evidence_dropped" in section["incomplete_reasons"]
        assert section["evidence_complete"] is False
        assert "selected_fact_ids" in section
        # 源码摘录层独立记录：每章都能追溯实际进入 Prompt 的证据 ID 与来源路径
        assert section["source_evidence_ids"]
        assert set(section["source_evidence_paths"]) == injected_paths
        assert "source_evidence_excerpts" in section
    dropped_warnings = [w for w in diagnostics["warnings"] if w["kind"] == "evidence_dropped"]
    assert dropped_warnings
    assert dropped_warnings[0]["severity"] == "warning"
    assert "重要证据因上下文预算被省略" in dropped_warnings[0]["message"]
    assert dropped_warnings[0]["affected_sections"]
    assert diagnostics["sections_complete"] is False

    # 阶段审计字段与 Section 审计记录均在 StageRun.output 中
    writing_rows = [row for row in run["stage_runs"] if row["stage_key"] == "writing"]
    assert len(writing_rows) == 4
    for row in writing_rows:
        audit = row["output"]["context_audit"]
        assert audit["file_count"] == 12
        assert audit["evidence_count"] == 12
        assert audit["fact_count"] >= 0
        assert audit["actual_input_tokens"] > 0
        assert audit["input_budget"] > 0
        assert audit["context_usage"] > 0
        assert audit["truncated"] is True
        assert any(item["kind"] == "evidence" for item in audit["omitted_items"])
        section_audit = row["output"]["section_audit"]
        assert section_audit["section_id"]
        assert len(section_audit["selected_file_paths"]) == 12
        assert section_audit["source_evidence_ids"]


# ---------------------------------------------------------------------------
# 三、上下文超预算与截断明细
# ---------------------------------------------------------------------------


async def test_over_budget_context_diagnostics(client, scripted_provider):
    material = "\n\n".join(
        f"## 段落{i}\n\n" + ("这是用于测试上下文预算截断的长素材内容。WAL 模式提升 42%。" * 20)
        for i in range(10)
    )
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": material,
            "manual_title": "超预算素材",
            "target_words": 1200,
            "budgets": {
                "material_for_understand": 500,
                "material_for_writing": 320,
                "facts_for_writing": 50,
                "previous_context": 60,
            },
        },
    )
    assert resp.status_code == 200, resp.text
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    diagnostics = run["context_diagnostics"]
    assert diagnostics["available"] is True
    assert diagnostics["over_budget"] is True
    assert diagnostics["truncated"] is True
    assert diagnostics["truncation_count"] >= 1
    assert diagnostics["budget_usage"]["totals"]["over_budget"] is True
    assert diagnostics["budget_usage"]["totals"]["truncation_count"] >= 1
    assert diagnostics["budget_usage"]["totals"]["actual_input_tokens"] > 0
    assert diagnostics["budget_usage"]["totals"]["input_budget"] > 0
    assert all(
        key in diagnostics["budget_usage"]["totals"]
        for key in ("calls", "input_budget", "actual_input_chars", "actual_input_tokens",
                    "context_usage", "truncation_count", "over_budget")
    )
    kinds = {item.get("kind") for item in diagnostics["truncations"]}
    assert "chars" in kinds
    assert "fact" in kinds or "material_blocks" in kinds
    summaries = {item["stage_key"]: item for item in diagnostics["budget_usage"]["stages"]}
    assert summaries["understand"]["truncated"] is True
    assert summaries["writing"]["truncated"] is True
    assert summaries["writing"]["over_budget"] is True
    assert any(w["kind"] == "over_budget" for w in diagnostics["warnings"])
    # 每个 AI 阶段审计字段齐全
    ai_row_keys = set()
    for row in run["stage_runs"]:
        audit = (row.get("output") or {}).get("context_audit")
        if audit:
            ai_row_keys.add(audit["stage_key"])
            for key in (
                "stage_key", "model", "input_budget", "actual_input_tokens",
                "context_usage", "source_count", "file_count", "evidence_count",
                "fact_count", "truncated", "omitted_items", "warnings",
            ):
                assert key in audit, (row["stage_key"], key)
    assert {"understand", "fact_extraction", "writing", "deai"} <= ai_row_keys


# ---------------------------------------------------------------------------
# 四、只有 README 没有源码
# ---------------------------------------------------------------------------


async def test_readme_only_source_diagnostics(client, scripted_provider):
    readme_analysis = {
        "project": "o/readme-only",
        "repo_url": "https://github.com/o/readme-only",
        "branch": "main",
        "commit_sha": "abc1234",
        "sections": [
            {
                "key": "project_overview",
                "title": "项目概览",
                "content_summary": "这是一个只有 README 的项目介绍。",
                "content": "这是一个只有 README 的项目介绍，包含性能提升 42% 的描述。",
                "evidence": [{"kind": "readme", "ref": "README.md:1-5", "path": "README.md",
                              "line_start": 1, "line_end": 5}],
            }
        ],
        "sampling": {
            "files": [
                {
                    "path": "README.md",
                    "category": "readme",
                    "evidence_type": "README",
                    "chars": 120,
                    "line_start": 1,
                    "line_end": 5,
                    "excerpt": "这是一个只有 README 的项目介绍，包含性能提升 42% 的描述。",
                }
            ]
        },
        "evidence_index": [
            {
                "evidence_id": "ev-readme-1",
                "path": "README.md",
                "evidence_type": "README",
                "category": "readme",
                "line_start": 1,
                "line_end": 5,
                "claim_summary": "README 项目介绍与 42% 性能提升描述",
            }
        ],
    }
    source_id = await _add_github_source(client, readme_analysis)
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "technical",
            "source_id": source_id,
            "target_words": 1000,
            "instruction": "面向后端开发者",
        },
    )
    assert resp.status_code == 200, resp.text
    run = await _wait_run_status(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    diagnostics = run["context_diagnostics"]
    overview = diagnostics["github_overview"]
    assert overview["collected_files_count"] == 1
    assert overview["has_source_code"] is False
    assert overview["has_readme"] is True
    assert overview["readme_only"] is True
    assert diagnostics["readme_only"] is True
    assert diagnostics["readme_only_notice"] == README_ONLY_NOTICE
    readme_warnings = [w for w in diagnostics["warnings"] if w["kind"] == "readme_only"]
    assert readme_warnings
    assert readme_warnings[0]["message"] == README_ONLY_NOTICE
    sections = diagnostics["section_audits"]
    assert sections
    for section in sections:
        assert section["readme_only"] is True
        assert section["evidence_complete"] is False
        assert "readme_only" in section["incomplete_reasons"]
        assert README_ONLY_NOTICE in section["warnings"]
    assert diagnostics["sections_complete"] is False


# ---------------------------------------------------------------------------
# 五、章节部分失败 + 断点续跑
# ---------------------------------------------------------------------------


async def test_partial_section_failure_and_checkpoint_resume(client, scripted_provider):
    prompts_before: list[str] = []
    state = {"failed_once": False}

    def writing_hook(prompt: str) -> str:
        prompts_before.append(prompt)
        if "第 2/4 章" in prompt and not state["failed_once"]:
            state["failed_once"] = True
            raise RuntimeError("模拟第二章写作失败")
        title = "章节"
        import re

        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        if match:
            title = match.group(3).strip()
        return f"### {title}\n\n本章正文，顺序写速度提升 42%，默认开启 WAL 模式。"

    scripted_provider.hooks["writing"] = writing_hook
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "manual_title": "性能优化工具",
            "target_words": 1200,
        },
    )
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    failed_run = await _wait_run_status(client, run_id)
    assert failed_run["status"] == "FAILED"

    diagnostics = failed_run["context_diagnostics"]
    section_by_id = {s["section_id"]: s for s in diagnostics["section_audits"]}
    assert section_by_id["section-1"]["call_status"] == "SUCCESS"
    assert section_by_id["section-2"]["call_status"] == "FAILED"
    assert "section_call_failed" in section_by_id["section-2"]["incomplete_reasons"]
    assert section_by_id["section-2"]["evidence_complete"] is False
    assert section_by_id["section-3"]["call_status"] == "NOT_STARTED"
    assert section_by_id["section-3"]["evidence_complete"] is False
    assert diagnostics["sections_complete"] is False
    incomplete = [w for w in diagnostics["warnings"] if w["kind"] == "section_incomplete"]
    assert incomplete
    affected = set(incomplete[0]["affected_sections"])
    assert {"section-2", "section-3", "section-4"} <= affected

    # 断点续跑：不重复调用已完成的 section-1，只补写 2-4
    calls_before_resume = len(scripted_provider.prompts.get("writing", []))
    resume = await client.post(f"/api/v1/pipeline/runs/{run_id}/resume")
    assert resume.status_code == 200
    resumed = await _wait_run_status(client, run_id)
    assert resumed["status"] == "SUCCESS", resumed.get("error_message")
    writing_prompts = scripted_provider.prompts.get("writing", [])
    assert len(writing_prompts) == calls_before_resume + 3
    section1_calls = sum(1 for prompt in writing_prompts if "第 1/4 章" in prompt)
    assert section1_calls == 1

    # 续跑后四章审计完整、旧失败阶段行仍可追溯
    after = resumed["context_diagnostics"]
    final_sections = {s["section_id"]: s for s in after["section_audits"]}
    assert len(final_sections) == 4
    for section in final_sections.values():
        assert section["call_status"] == "SUCCESS"
        assert section["evidence_complete"] is True
    assert after["sections_complete"] is True
    assert not [w for w in after["warnings"] if w["kind"] == "section_incomplete"]
    writing_rows = [r for r in resumed["stage_runs"] if r["stage_key"] == "writing"]
    section2_rows = [r for r in writing_rows if r["item_key"] == "section-2"]
    assert [r["status"] for r in section2_rows] == ["FAILED", "SUCCESS"]
    for row in writing_rows:
        assert row["output"]["context_audit"]["stage_key"] == "writing"
        assert row["output"]["section_audit"]["section_id"] == row["item_key"]

    # 已完成的旧章节审计在 StageRun 中保留（未被续跑覆盖/丢失）
    section1_rows = [r for r in writing_rows if r["item_key"] == "section-1"]
    assert len(section1_rows) == 1
    old_audit = section1_rows[0]["output"]["section_audit"]
    rebuilt = build_run_context_diagnostics(
        resumed, resumed["stage_runs"], resumed.get("sources")
    )
    rebuilt_section = next(
        s for s in rebuilt["section_audits"] if s["section_id"] == "section-1"
    )
    assert rebuilt_section["selected_fact_ids"] == old_audit["selected_fact_ids"]
    assert rebuilt_section["selected_file_paths"] == old_audit["selected_file_paths"]
