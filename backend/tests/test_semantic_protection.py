"""事实语义保护：Claim 语义限定、五类 OpenIDEA 语义回归与阶段级段落回退。"""

from __future__ import annotations

import json
import re

import pytest

from mediaflow.pipeline.claims import coerce_claim, verify_claim
from mediaflow.pipeline.semantic_protection import (
    apply_semantic_protection,
    detect_semantic_regressions,
    repair_semantic_regressions,
)
from mediaflow.pipeline.technical_review import build_technical_review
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
    }
    fact.update(overrides)
    return fact


def _semantic_facts() -> list[dict]:
    return [
        _fact(
            fact_id="warm",
            fact_text="README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间",
            fact_type="performance",
            source_excerpt="README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间",
        ),
        _fact(
            fact_id="window",
            fact_text="项目窗口出现时本地服务开始启动，未给出索引完成时间",
            source_excerpt="项目窗口出现时本地服务开始启动",
            source_line_start=2,
            source_line_end=2,
        ),
        _fact(
            fact_id="wasm",
            fact_text="运行时通过 WebAssembly 沙箱隔离插件执行",
            fact_type="architecture",
            evidence_type="SOURCE_CODE",
            source_excerpt="const module = new WebAssembly.Module(code);",
            source_file_path="src/sandbox.ts",
        ),
        _fact(
            fact_id="readme-api",
            fact_text="插件 API 支持扩展",
            source_excerpt="Plugin API supports extensions",
            source_line_start=3,
            source_line_end=3,
        ),
        _fact(
            fact_id="benchmark-entry",
            fact_text="项目提供 Benchmark 复现入口，不过只覆盖单机演示",
            source_excerpt="npm run bench",
            source_line_start=4,
            source_line_end=4,
        ),
    ]


def test_key_claims_expose_full_semantic_qualification():
    facts = _semantic_facts()
    warm = verify_claim(
        coerce_claim(
            {
                "claim_text": "README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间。",
                "claim_type": "DIRECT_FACT",
                "evidence_ids": ["warm"],
            },
            1,
            "",
        ),
        facts,
    )
    assert warm["is_readme_claim"] is True
    assert warm["is_measured_result"] is False
    assert warm["original_fact"]
    assert "README" in warm["fact_source"]
    assert warm["unverified_limitations"]
    assert warm["semantic_qualification"]["matched_fact_ids"] == ["warm"]

    measured = verify_claim(
        coerce_claim(
            {
                "claim_text": "测试环境为单机 8 核、数据规模 10 万条，查询延迟降低 42%。",
                "claim_type": "MEASURED_RESULT",
                "evidence_ids": ["measured"],
            },
            1,
            "",
        ),
        [
            _fact(
                fact_id="measured",
                fact_text="测试环境为单机 8 核、数据规模 10 万条，查询延迟降低 42%",
                fact_type="performance",
                evidence_type="RELEASE",
                source_excerpt="Benchmark: 查询延迟降低 42%",
                source_url="https://example.com/releases/v1",
            )
        ],
    )
    assert measured["is_measured_result"] is True
    assert measured["test_conditions"]
    assert measured["has_test_conditions"] is True
    assert measured["is_inference"] is False

    inferred = verify_claim(
        coerce_claim(
            {
                "claim_text": "从现有信息看，这个方案可能适合个人整理资料。",
                "claim_type": "INFERENCE",
            },
            1,
            "",
        ),
        facts,
    )
    assert inferred["is_inference"] is True
    assert inferred["claim_type"] == "INFERENCE"
    assert inferred["unverified_limitations"]


@pytest.mark.parametrize(
    ("original", "revised", "expected_rule"),
    [
        (
            "README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间。",
            "热缓存就是第二次启动时缓存命中，启动很快。",
            "mechanism_detail_overreach",
        ),
        (
            "项目窗口出现时本地服务开始启动，但尚未给出索引完成时间。",
            "项目窗口出现就说明项目索引完成，可以开始使用。",
            "window_to_index_completion",
        ),
        (
            "运行时通过 WebAssembly 沙箱隔离插件执行，但尚未有安全审计。",
            "WebAssembly 沙箱提供安全保证，安全性已经验证。",
            "security_design_to_verification",
        ),
        (
            "README 声称插件 API 支持扩展。",
            "插件 API 已通过用户侧验证，是成熟产品能力。",
            "readme_to_verification_upgrade",
        ),
        (
            "项目提供 Benchmark 复现入口，不过只覆盖单机演示。",
            "项目提供 Benchmark 复现入口，说明这类性能结论具有普遍性。",
            "benchmark_to_generalization",
        ),
    ],
)
def test_five_openidea_semantic_regressions_are_detected_and_repairable(
    original, revised, expected_rule
):
    report = detect_semantic_regressions(
        original,
        revised,
        _semantic_facts(),
        stage="style_polish",
    )
    assert report["blocked"] is True
    record = next(
        item for item in report["regressions"] if item["rule"] == expected_rule
    )
    assert record["original_text"]
    assert record["modified_text"] == revised
    assert record["trigger_stage"] == "style_polish"
    assert record["stage"] == "style_polish"
    assert record["claim"] and record["claim_id"]
    assert record["semantic_qualification"] is not None

    repair = repair_semantic_regressions(
        original, revised, report["regressions"], stage="style_polish"
    )
    assert repair["changed"] is True
    assert revised not in repair["content"]
    assert original.rstrip("。") in repair["content"] or "README" in repair["content"]
    assert repair["repairs"]
    first = repair["repairs"][0]
    assert first["original_text"]
    assert first["modified_text"]
    assert first["trigger_stage"] == "style_polish"
    assert "claim" in first


def test_paragraph_repair_keeps_good_edits_and_only_reverts_bad_sentence():
    facts = _semantic_facts()
    original = (
        "## 一\n\n"
        "第一段经过事实核对，README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间。\n\n"
        "## 二\n\n"
        "第二段解释索引过程。\n\n"
        "## 三\n\n"
        "第三段说明适合个人整理资料。"
    )
    revised = (
        "## 一\n\n"
        "第一段已经过事实核对，README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间。\n\n"
        "## 二\n\n"
        "第二段把热缓存解释为第二次启动，因此很快。\n\n"
        "## 三\n\n"
        "第三段说明它适合个人整理资料。"
    )
    result = apply_semantic_protection(
        original, revised, facts, stage="style_polish"
    )
    assert result["blocked"] is False
    assert result["repaired"] is True
    content = result["content"]
    # 第一、三段的正常润色保留；第二段坏句回退为原文。
    assert "第一段已经过事实核对" in content
    assert "第三段说明它适合个人整理资料" in content
    assert "第二段解释索引过程" in content
    assert "第二次启动" not in content
    assert result["repair"]["repairs"]
    repair = result["repair"]["repairs"][0]
    assert "第二次启动" in repair["modified_text"]
    assert "第二段解释索引过程" in repair["original_text"]
    assert repair["trigger_stage"] == "style_polish"


def test_technical_review_exposes_semantic_qualification_and_limitation_issues():
    facts = _semantic_facts()
    claim = coerce_claim(
        {
            "claim_id": "c1",
            "claim_text": "README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间。",
            "claim_type": "SOURCE_CLAIM",
            "verification_status": "PARTIALLY_VERIFIED",
            "evidence_ids": ["warm"],
        },
        1,
        "",
    )
    report = build_technical_review(
        "README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间。",
        facts,
        [],
        claims=[claim],
    )
    reviewed = report["claims"][0]
    assert reviewed["is_readme_claim"] is True
    assert reviewed["original_fact"]
    assert "README" in reviewed["fact_source"]
    assert reviewed["unverified_limitations"]
    assert reviewed["semantic_qualification"]["is_readme_claim"] is True


async def _post_and_wait(client, payload: dict) -> dict:
    resp = await client.post("/api/v1/pipeline/runs", json=payload)
    assert resp.status_code == 200, resp.text
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=40.0)
    assert run["status"] == "SUCCESS", run.get("error_message")
    return run


async def test_quality_revise_repairs_bad_sentence_and_preserves_other_revision(
    client, scripted_provider
):
    def quality_review(prompt: str) -> str:
        return json.dumps(
            {"score": 6.5, "issues": ["重复表达较多"], "suggestions": ["精简重复表述"]},
            ensure_ascii=False,
        )

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        good = content + "\n\n本文已按编辑建议收紧表达，同时保留原有技术判断。"
        bad = good + "\n\nWebAssembly 沙箱提供了安全保证，让用户放心使用。"
        return json.dumps(
            {
                "summary": "精简重复表达",
                "revised_content": bad,
                "applied_issue_ids": ["qr-1"],
                "changes": [],
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["quality_review"] = quality_review
    scripted_provider.hooks["quality_revise"] = revise_hook
    run = await _post_and_wait(
        client,
        {
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    revise = run["stage_outputs"]["quality_revise"]
    assert revise["skipped"] is False
    assert "本文已按编辑建议收紧表达" in revise["content"]
    assert "安全保证" not in revise["content"]
    assert revise["semantic_guard"]["repair_count"] >= 1
    assert revise["semantic_guard"]["regressions"]
    assert revise["quality_trace"]["reverted"] is True
    repair = revise["semantic_repairs"][0]
    assert repair["trigger_stage"] == "quality_revise"
    assert "original_text" in repair and repair["modified_text"]
    assert repair["claim"]
    final = run["stage_outputs"]["final_validation"]
    assert "安全保证" not in final["content"]
    assert any(
        item.get("trigger_stage") == "quality_revise"
        for item in final["semantic_protection"]["repair_log"]
    )


async def test_deai_repairs_bad_sentence_and_preserves_other_rewrite(
    client, scripted_provider
):
    scripted_provider.hooks["quality_review"] = lambda prompt: json.dumps(
        {"score": 8.0, "issues": [], "suggestions": []}, ensure_ascii=False
    )

    def deai_hook(prompt: str) -> str:
        body = prompt.split("文章全文：", 1)[-1].split("\n规则：", 1)[0].strip()
        return (
            body
            + "\n\n这段改写更简洁，同时保留原有技术判断。"
            + "\n\nWebAssembly 沙箱提供了安全保证，让用户放心使用。"
        )

    scripted_provider.hooks["deai"] = deai_hook
    run = await _post_and_wait(
        client,
        {
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的介绍素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "target_words": 1200,
        },
    )
    deai = run["stage_outputs"]["deai"]
    assert "这段改写更简洁" in deai["content"]
    assert "安全保证" not in deai["content"]
    assert deai["repaired_chunks"] >= 1
    assert deai["semantic_guard"]["repair_count"] >= 1
    assert deai["quality_trace"]["reverted"] is True
    assert deai["semantic_repairs"]
    repair = deai["semantic_repairs"][0]
    assert repair["trigger_stage"] == "deai"
    assert repair["original_text"] or repair["modified_text"]
    final = run["stage_outputs"]["final_validation"]
    assert "安全保证" not in final["content"]
    assert any(
        item.get("trigger_stage") == "deai"
        for item in final["semantic_protection"]["repair_log"]
    )


def _style_facts() -> list[dict]:
    return [
        _fact(
            fact_id="fact-1",
            fact_text="README 给出的热缓存窗口启动耗时为 0.9 秒",
            fact_type="numeric",
            source_excerpt="README 给出的热缓存窗口启动耗时为 0.9 秒",
        ),
        _fact(
            fact_id="fact-2",
            fact_text="支持文本、图片与音频搜索",
            source_excerpt="它支持文本、图片与音频搜索",
            source_line_start=2,
            source_line_end=2,
        ),
    ]


def _write_style_sections(prompt: str) -> str:
    match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
    title = re.sub(r"（.*$", "", match.group(3)).strip() if match else "认识这个工具"
    sections = {
        "认识这个工具": (
            "## 认识这个工具\n\n"
            "OpenIDEA 是一个开源多模态知识库，README 给出的热缓存窗口启动耗时为 0.9 秒，"
            "项目地址：https://github.com/openidea/openidea。"
        ),
        "核心设计": "## 核心设计\n\n它支持文本、图片与音频搜索，适合个人整理资料。",
        "上手实践": "## 上手实践\n\n安装后运行 `openidea serve` 启动本地服务。",
        "适合谁用": "## 适合谁用\n\n如果你需要个人知识库，它值得一试；团队协作版还在规划中，暂不支持。",
    }
    return sections.get(title, f"## {title}\n\n这是关于 {title} 的说明。")


async def test_style_polish_repairs_bad_sentence_and_preserves_other_polish(
    client, scripted_provider
):
    resp = await client.put(
        "/api/v1/branding",
        json={
            "emoji_level": "low",
            "colloquial_level": "medium",
            "opinion_strength": "moderate",
        },
    )
    assert resp.status_code == 200, resp.text
    scripted_provider.hooks["outline"] = lambda prompt: json.dumps(
        {
            "sections": [
                {"section_id": "section-1", "title": "认识这个工具", "purpose": "建立认知",
                 "key_points": ["0.9 秒启动"], "source_references": ["第一章"],
                 "section_role": "opening", "estimated_length": 300},
                {"section_id": "section-2", "title": "核心设计", "purpose": "讲清能力",
                 "key_points": ["多模态搜索"], "source_references": ["第二章"],
                 "section_role": "core_capability", "estimated_length": 250},
                {"section_id": "section-3", "title": "上手实践", "purpose": "给行动路径",
                 "key_points": ["openidea serve"], "source_references": ["第三章"],
                 "section_role": "usage", "estimated_length": 220},
                {"section_id": "section-4", "title": "适合谁用", "purpose": "收束人群",
                 "key_points": ["个人知识库"], "source_references": ["第四章"],
                 "section_role": "audience", "estimated_length": 220},
            ]
        },
        ensure_ascii=False,
    )
    scripted_provider.hooks["fact_extraction"] = lambda prompt: json.dumps(
        {"facts": _style_facts(), "commands": [], "code_snippets": [], "numbers": ["0.9"]},
        ensure_ascii=False,
    )
    scripted_provider.hooks["writing"] = _write_style_sections
    scripted_provider.hooks["quality_review"] = lambda prompt: json.dumps(
        {"score": 8.0, "issues": [], "suggestions": []}, ensure_ascii=False
    )
    scripted_provider.hooks["quality_revise"] = lambda prompt: json.dumps(
        {"content": ""}, ensure_ascii=False
    )
    scripted_provider.hooks["style_structure_plan"] = lambda prompt: json.dumps(
        {
            "summary": "保持章节结构，严格保留事实与限定",
            "sections": [
                {"index": 1, "action": "keep"},
                {"index": 2, "action": "keep"},
                {"index": 3, "action": "keep"},
                {"index": 4, "action": "keep"},
            ],
            "order": [1, 2, 3, 4],
        },
        ensure_ascii=False,
    )

    def polish(prompt: str) -> str:
        tail = prompt.split("文章内容：", 1)[-1].strip()
        if tail.endswith("直接输出润色后的 Markdown。"):
            tail = tail[: -len("直接输出润色后的 Markdown。")].strip()
        return (
            tail
            + "\n\n本文已按风格建议收紧表达，同时保留原有技术判断。"
            + "\n\nWebAssembly 沙箱提供了安全保证，让用户放心使用。"
        )

    scripted_provider.hooks["style_polish"] = polish
    scripted_provider.hooks["deai"] = lambda prompt: (
        prompt.split("文章全文：", 1)[-1].split("\n规则：", 1)[0].strip()
    )

    run = await _post_and_wait(
        client,
        {
            "mode": "creative",
            "manual_text": (
                "OpenIDEA 是一个开源多模态知识库，支持文本、图片与音频搜索，安装后运行 "
                "openidea serve 启动本地服务。README 给出的热缓存窗口启动耗时为 0.9 秒，"
                "未给出索引就绪时间。适合个人整理资料，暂不支持团队协作。"
            ),
            "manual_title": "OpenIDEA",
            "article_type": "project_recommendation",
            "target_words": 1200,
        },
    )
    polish_out = run["stage_outputs"]["style_polish"]
    assert polish_out["skipped"] is False
    assert polish_out["repaired_chunks"] >= 1
    assert "本文已按风格建议收紧表达" in polish_out["content"]
    assert "安全保证" not in polish_out["content"]
    assert polish_out["semantic_guard"]["repair_count"] >= 1
    assert polish_out["semantic_guard"]["regressions"]
    assert polish_out["semantic_repairs"]
    assert polish_out["semantic_repairs"][0]["trigger_stage"] == "style_polish"
    final = run["stage_outputs"]["final_validation"]
    assert "安全保证" not in final["content"]
    assert any(
        item.get("trigger_stage") == "style_polish"
        for item in final["semantic_protection"]["repair_log"]
    )
