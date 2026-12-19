"""独立 Editorial Quality Review 回归测试。

覆盖：跨章节重复观点/合理呼应、低信息增量、无证据推断/相关因果/前后矛盾、
未完成结尾与未闭合 Markdown/错误链接/参考来源失配、AI 模板化表达、必须修改
段落与禁止同义词替换规则，以及管线中的独立阶段与最终质量报告。
"""

from __future__ import annotations

import json

from mediaflow.pipeline.editorial_quality import (
    build_editorial_quality_review,
    render_editorial_quality_report,
)
from tests.test_pipeline import _wait_run_status


def test_repetition_distinguishes_meaningless_from_reasonable_callback():
    repeated = """### 缓存实现

LRUCache 使用 OrderedDict 保存缓存项，put 在容量满时淘汰最旧项。

### 性能回顾

LRUCache 使用 OrderedDict 保存缓存项，put 在容量满时淘汰最旧项。
"""
    report = build_editorial_quality_review(repeated)
    assert report["chapter_repetition_degree"] > 0
    assert report["repetition"]["meaningless_repetitions"]
    assert report["repetition"]["degree_ratio"] > 0
    assert any(
        item["issue_type"] in ("meaningless_repetition", "repeated_conclusion")
        for item in report["must_fix_paragraphs"]
    )

    callback = """### 实现

LRUCache 使用 OrderedDict 保存缓存项，put 在容量满时淘汰最旧项。

### 性能

如前文所述，LRUCache 使用 OrderedDict 保存缓存项；但基准测试显示 100 万次读取耗时 12ms，这说明容量淘汰路径开销稳定。
"""
    callback_report = build_editorial_quality_review(callback)
    assert callback_report["repetition"]["reasonable_callbacks"]
    assert callback_report["repetition"]["meaningless_repetitions"] == []
    assert callback_report["chapter_repetition_degree"] == 0.0


def test_low_information_increment_section_is_flagged():
    article = """### 实现

LRUCache 使用 OrderedDict 保存缓存项，容量为 128 时读取延迟低于 2ms。

### 性能

缓存实现采用词典结构存放缓存条目，容量达到 128 时读取延迟不超过 2ms，整体表现不错。
"""
    report = build_editorial_quality_review(article)
    increment = report["information_increment"]
    assert increment["score"] < 70
    assert increment["low_increment_sections"]
    low = increment["low_increment_sections"][0]
    assert low["title"] == "性能"
    assert low["score"] < 35
    assert any(
        item["issue_type"] == "low_information_increment"
        and item["action"] in ("merge", "delete", "add_info")
        for item in report["must_fix_paragraphs"]
    )


def test_argumentation_detects_unsupported_inference_causality_and_contradiction():
    article = """### 功能

当前版本尚未实现持久化存储。

### 性能

项目使用 Rust 编写，因此性能更好。相关数据表明使用 Rust 与性能提升相关，因此 Rust 导致了性能提升。

### 架构

README 没有说明实现细节，但可以确定内部使用了多线程。项目已经完整实现持久化存储，支持所有场景。
"""
    report = build_editorial_quality_review(article)
    arg = report["argumentation"]
    counts = arg["metrics"]
    assert arg["score"] < 100
    assert counts["insufficient_evidence"] >= 1
    assert counts["unsupported_causality"] >= 1
    assert counts["correlation_as_causation"] >= 1
    assert counts["speculation_as_fact"] >= 1
    assert counts["unresolved_contradiction"] >= 1
    assert all(item.get("paragraph_id") and item.get("excerpt") for item in arg["issues"])
    assert any(
        item["issue_type"] == "correlation_as_causation" and item["action"] == "rewrite_claim"
        for item in report["must_fix_paragraphs"]
    )


def test_completeness_catches_unfinished_unclosed_links_and_unmatched_reference():
    article = """### 功能

[坏链接](http://exa mple.com) 和 [空链接]()

**未闭合加粗

这个方案还需要进一步

## 参考来源

- [Unrelated Reference](https://unrelated.example.com/nope)

```python
print("未闭合代码块")
"""
    report = build_editorial_quality_review(article)
    completeness = report["completeness"]
    assert completeness["ok"] is False
    metrics = completeness["metrics"]
    assert metrics["unfinished_sentences"] >= 1
    assert metrics["unclosed_structures"] >= 1
    assert metrics["malformed_links"] >= 2
    assert metrics["unmatched_references"] >= 1
    types = {item["issue_type"] for item in completeness["issues"]}
    assert {"unfinished_sentence", "unclosed_markdown_structure", "malformed_link",
            "reference_not_corresponding"} <= types
    actions = {item["action"] for item in report["must_fix_paragraphs"]}
    assert {"complete", "fix_markdown", "fix_link", "fix_reference"} <= actions


def test_ai_template_expressions_detects_repeated_openings_summaries_and_empty_transitions():
    article = """### 第一部分

首先，LRUCache 使用 OrderedDict 保存 128 个缓存项，因此读取延迟低于 2ms。

### 第二部分

首先，插件注册表通过 register_plugin 收集扩展，因此可以在启动时完成加载。

### 第三部分

首先，benchmark 测试记录 1000 次写入耗时 5ms。换句话说。

综上所述，这个项目适合所有场景。

### 第四部分

首先，源码中 `engine.py` 的调用链显示入口只做参数校验。换句话说。
"""
    report = build_editorial_quality_review(article)
    template = report["ai_template_expressions"]
    assert template["score"] < 100
    assert template["metrics"]["repeated_section_openings"] >= 1
    assert template["metrics"]["mechanical_summary"] >= 1
    assert template["metrics"]["empty_transitions"] >= 1
    issue_types = {item["issue_type"] for item in template["issues"]}
    assert {"repeated_section_opening", "mechanical_section_summary", "empty_transition"} <= issue_types
    rendered = render_editorial_quality_report(report)
    assert "编辑质量审查" in rendered
    assert "AI 模板化表达" in rendered


def test_required_revisions_never_suggest_synonym_rewrite_and_clean_article_passes():
    dirty = build_editorial_quality_review(
        "### 实现\n\nLRUCache 使用 OrderedDict 保存缓存项。\n\n"
        "### 回顾\n\nLRUCache 使用 OrderedDict 保存缓存项。\n"
    )
    assert dirty["must_fix_paragraphs"]
    assert all(item["forbid_synonym_rewrite"] is True for item in dirty["must_fix_paragraphs"])
    assert all(
        item["preserve_technical_accuracy"] is True for item in dirty["must_fix_paragraphs"]
    )
    assert any("合并" in item["suggestion"] or "删除" in item["suggestion"] for item in dirty["must_fix_paragraphs"])
    assert any("同义词" in rule for rule in dirty["revision_rules"])

    clean = build_editorial_quality_review(
        """### 认识这个工具

本章提出 42% 顺序写提升的可信度问题。源码中 `benchmark_data.py` 的记录显示，
单次演示无法覆盖随机写场景，因此需要先核对测量口径。

### 核心设计

WAL 模式下，`sqlite3` 先把日志写入 `wal` 文件再合并，因此事务提交路径更短。
代价是随机写与大事务检查点开销。

### 适合谁用

后端开发者可以先核对 `write_pattern` 与 42% 数据的适用条件。
我的判断是：单机低并发场景可先试用，高随机写场景应观望。
"""
    )
    assert clean["ok"] is True, clean["must_fix_paragraphs"]
    assert clean["must_fix_paragraphs"] == []
    assert clean["completeness"]["ok"] is True
    assert clean["chapter_repetition_degree"] < 15


async def test_pipeline_editorial_quality_stage_and_revision_prompt(client, scripted_provider):
    captured: dict[str, str] = {}

    def repeated_writing(prompt: str) -> str:
        return (
            "### 缓存实现\n\n"
            "LRUCache 使用 OrderedDict 保存缓存项，因此具备性能优势。\n\n"
            "### 性能表现\n\n"
            "LRUCache 使用 OrderedDict 保存缓存项，因此具备性能优势。README 没有说明实现，"
            "但可以确定内部使用了多线程。这个方案还需要进一步\n"
        )

    def review_empty(prompt: str) -> str:
        return json.dumps({"score": 7.0, "issues": [], "suggestions": []}, ensure_ascii=False)

    def revise_hook(prompt: str) -> str:
        captured["revise_prompt"] = prompt
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        return json.dumps(
            {
                "summary": "按编辑质量清单修订",
                "revised_content": content,
                "applied_issue_ids": [],
                "changes": [],
            },
            ensure_ascii=False,
        )

    scripted_provider.hooks["writing"] = repeated_writing
    scripted_provider.hooks["quality_review"] = review_empty
    scripted_provider.hooks["quality_revise"] = revise_hook
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个缓存工具的介绍素材，包含 LRU 缓存与性能描述。",
            "manual_title": "缓存工具",
            "target_words": 1200,
        },
    )
    assert resp.status_code == 200, resp.text
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    stage = run["stage_outputs"]["editorial_quality_review"]
    assert stage["report"]["report_type"] == "editorial_quality_review"
    assert stage["report"]["independent_from_fact_review"] is True
    for key in (
        "chapter_repetition_degree",
        "information_increment_score",
        "argumentation",
        "ai_template_expressions",
        "completeness",
        "required_revisions",
    ):
        assert key in stage["report"]
    assert stage["must_fix_paragraphs"]
    assert stage["chapter_repetition_degree"] > 0
    assert stage["information_increment_score"] < 100
    # 独立修订 Prompt 携带编辑质量行动项与「禁止同义词替换/保护技术准确性」约束
    prompt = captured.get("revise_prompt", "")
    assert "独立编辑质量修订项" in prompt
    assert "禁止只做同义词替换" in prompt
    assert "不得为了降低 AI 模板化痕迹而破坏技术准确性" in prompt
    assert "eq-rev-" in prompt

    final = run["stage_outputs"]["final_validation"]
    assert "editorial_quality" in final["checks"]
    assert "editorial_quality_report" in final
    final_report = final["editorial_quality_report"]
    assert final_report["report_type"] == "editorial_quality_review"
    assert final_report["completeness"]["ok"] is False
    assert any("编辑质量" in warning for warning in final.get("warnings") or [])
    # 事实审查与编辑质量审查是两个独立报告
    assert "technical_review" in final["checks"]
    assert final["checks"]["technical_review"] is not final["checks"]["editorial_quality"]
