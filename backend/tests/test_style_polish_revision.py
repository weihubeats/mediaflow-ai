"""style_polish 按文章类型授权、事实保护与结构重组回归测试。"""

from __future__ import annotations

import json
import re

from mediaflow.deai.snapshot import compare_snapshots, extract_snapshot
from mediaflow.pipeline.claims import detect_risky_deai_introductions
from mediaflow.pipeline.deai_guard import (
    check_deai_preservation,
    check_style_polish_preservation,
    validate_polished_facts,
)
from mediaflow.pipeline.style_polish_policy import (
    apply_style_structure_plan,
    duplicate_text_metrics,
    render_style_polish_guidance,
    style_polish_profile_for,
)

PROJECT_ARTICLE = """## 认识这个工具

你有没有翻半天 README 仍不知道它解决什么问题？OpenIDEA 是一个开源多模态知识库，README 给出的热缓存窗口启动耗时为 0.9 秒，项目地址：https://github.com/openidea/openidea。

## 核心设计

它支持文本、图片与音频搜索，适合个人整理资料。首次启动需要构建索引，时间取决于资料规模。首次启动需要构建索引，时间取决于资料规模。

## 更多实现细节

它内部采用了模块化设计，代码结构清晰，后续还会继续优化。

## 上手实践

安装后运行 `openidea serve` 启动本地服务。

## 适合谁用

如果你需要个人知识库，它值得一试；团队协作版还在规划中，暂不支持。
"""


def _verified_facts() -> list[dict]:
    return [
        {
            "fact_id": "fact-1",
            "fact_text": "热缓存窗口启动耗时为 0.9 秒",
            "fact_type": "numeric",
            "verification_status": "VERIFIED",
            "evidence_type": "README",
            "source_excerpt": "README 给出的热缓存窗口启动耗时为 0.9 秒",
            "source_file_path": "README.md",
            "source_line_start": 1,
            "source_line_end": 1,
        },
        {
            "fact_id": "fact-2",
            "fact_text": "支持文本、图片与音频搜索",
            "fact_type": "feature",
            "verification_status": "VERIFIED",
            "evidence_type": "README",
            "source_excerpt": "它支持文本、图片与音频搜索",
            "source_file_path": "README.md",
            "source_line_start": 2,
            "source_line_end": 2,
        },
    ]


def test_style_polish_permissions_differ_by_article_type():
    project = style_polish_profile_for("project_recommendation")
    deep = style_polish_profile_for("deep_analysis")
    assert project["restructure_allowed"] is True
    assert project["structure_policy"] == "restructure"
    joined = " ".join(project["allowed_actions"])
    for phrase in (
        "调整章节标题", "合并重复章节", "删除没有读者价值", "调整章节顺序",
        "合并过长段落", "拆分复杂段落", "强化项目亮点", "优化结尾推荐判断",
    ):
        assert phrase in joined
    assert deep["restructure_allowed"] is False
    assert deep["structure_policy"] == "preserve"
    assert "源码路径" in " ".join(deep["protected"])
    project_guidance = render_style_polish_guidance("project_recommendation")
    deep_guidance = render_style_polish_guidance("deep_analysis")
    assert "允许重组章节" in project_guidance
    assert "README/项目自述" in project_guidance
    assert "保留原有章节结构与论证链路" in deep_guidance
    assert "不得删除关键证据" in deep_guidance


def test_structure_plan_renames_merges_deletes_reorders_and_protects_unique_facts():
    a_article = PROJECT_ARTICLE
    plan = {
        "summary": "合并核心设计到适用人群，删除无价值技术细节，先讲读者问题",
        "sections": [
            {"index": 1, "action": "rename", "new_title": "先看读者的问题", "reason": "增强开头"},
            {"index": 2, "action": "merge", "merge_into": 5, "reason": "核心设计与适用判断合并"},
            {"index": 3, "action": "delete", "reason": "无读者价值的技术细节"},
            {"index": 4, "action": "keep"},
            {"index": 5, "action": "keep"},
        ],
        "order": [1, 5, 4],
        "opening_instruction": "先讲读者翻 README 的场景",
        "ending_instruction": "明确推荐与适用人群",
    }
    result = apply_style_structure_plan(a_article, plan, facts=_verified_facts())
    assert result["applied"] is True
    assert result["changed"] is True
    assert result["changes"]["sections_before"] == 5
    assert result["changes"]["sections_after"] == 3
    assert result["changes"]["deleted_sections"][0]["heading"] == "## 更多实现细节"
    assert result["changes"]["merged_sections"][0]["from"] == 2
    assert "## 先看读者的问题" in result["content"]
    assert "## 更多实现细节" not in result["content"]
    content = result["content"]
    assert content.index("## 先看读者的问题") < content.index("## 适合谁用") < content.index("## 上手实践")
    # 合并保留事实；删除只删除无保护 token 的章节
    assert "0.9 秒" in result["content"]
    assert "https://github.com/openidea/openidea" in result["content"]
    assert "`openidea serve`" in result["content"]
    assert "支持文本、图片与音频搜索" in result["content"]

    # 尝试删除含唯一数字/链接的章节：被事实保护拦截
    blocked_plan = {
        "sections": [{"index": 1, "action": "delete"}, {"index": 2, "action": "keep"},
                     {"index": 3, "action": "keep"}, {"index": 4, "action": "keep"},
                     {"index": 5, "action": "keep"}],
        "order": [2, 3, 4, 5],
    }
    blocked = apply_style_structure_plan(a_article, blocked_plan)
    assert "## 认识这个工具" in blocked["content"]
    assert blocked["changes"]["deleted_sections"] == []
    assert any("事实保护拦截" in warning for warning in blocked["warnings"])


def test_deai_preservation_structure_policy_preserves_license_and_protects_default():
    original = "## 第一节\n\n项目采用 MIT 许可证，支持 100 个节点。\n\n## 第二节\n\n速度提升 42%，因此适合大团队。\n"
    restructured = "## 推荐结论\n\n项目采用 MIT 许可证，支持 100 个节点，速度提升 42%，因此适合大团队。\n"
    strict = check_deai_preservation(original, restructured)
    assert strict["blocked"] is True
    assert any("标题层级" in item for item in strict["failures"])

    allowed = check_deai_preservation(original, restructured, structure_policy="restructure")
    assert allowed["blocked"] is False, allowed["failures"]

    changed_license = restructured.replace("MIT", "Apache-2.0")
    blocked_license = check_deai_preservation(original, changed_license, structure_policy="restructure")
    assert blocked_license["blocked"] is True
    assert any("许可证" in item for item in blocked_license["failures"])

    lost_number = restructured.replace("42%", "很多")
    blocked_number = check_deai_preservation(original, lost_number, structure_policy="restructure")
    assert blocked_number["blocked"] is True
    assert any("数字" in item for item in blocked_number["failures"])


def test_style_polish_blocks_readme_upgrade_and_inference_certainty_and_experience():
    facts = _verified_facts()
    original = (
        "README 给出的热缓存窗口启动耗时为 0.9 秒。"
        "从现有信息看，这个方案可能适合个人整理资料。"
        "它值得一试。"
    )
    rewritten = (
        "源码已验证，热缓存窗口启动耗时为 0.9 秒。"
        "这个方案适合个人整理资料。"
        "我实际测试后发现它值得一试。"
    )
    guard = check_style_polish_preservation(
        original, rewritten, facts=facts, article_type="project_recommendation"
    )
    assert guard["blocked"] is True
    failures = " ".join(guard["failures"])
    assert "源码/实测验证" in failures or "来源限定" in failures
    assert "推断/不确定措辞" in failures
    assert "个人体验" in failures
    # 风险守卫本身也不允许新增数字/因果结论
    risky = detect_risky_deai_introductions(
        original, "源码已验证，热缓存窗口启动耗时为 0.9 秒，因此性能提升 300%。", facts
    )
    assert risky["blocked"] is True

    clean = check_style_polish_preservation(
        original,
        "README 给出的热缓存窗口启动耗时为 0.9 秒。从现有信息看，这个方案可能适合个人整理资料。它值得一试。",
        facts=facts,
        article_type="project_recommendation",
    )
    assert clean["blocked"] is False, clean["failures"]


def test_validate_polished_facts_revalidates_after_reorder_and_blocks_lost_fact():
    original = PROJECT_ARTICLE
    revised = "## 先看读者的问题\n\n" + original.split("## 认识这个工具\n\n", 1)[1]
    report = validate_polished_facts(
        original, revised, _verified_facts(), article_type="project_recommendation"
    )
    assert report["revalidated"] is True
    assert report["passed"] is True, report["failures"]
    assert report["snapshot"]["ok"] is True
    assert report["verified_facts"]["total"] == 2
    assert report["snapshot"]["before_counts"]["numbers"] >= 1
    assert report["snapshot"]["after_counts"]["numbers"] >= 1

    lost = validate_polished_facts(
        original,
        revised.replace("0.9 秒", "很快"),
        _verified_facts(),
        article_type="project_recommendation",
    )
    assert lost["blocked"] is True
    assert any("FactSnapshot" in item or "已核实事实" in item for item in lost["failures"])
    assert "numbers" in lost["snapshot"]["missing"]


def test_snapshot_license_variation_and_duplicate_metrics():
    before = extract_snapshot("MIT 许可证，v1.2.3，https://github.com/example/repo")
    after = extract_snapshot("Apache-2.0 许可证，v1.2.3，https://github.com/example/repo")
    assert "MIT" in before.licenses
    assert "Apache-2.0" in after.licenses
    passed, failures, _ = compare_snapshots(before, after)
    assert passed is False
    assert any("许可证" in item for item in failures)
    metrics = duplicate_text_metrics(
        "## 一\n\n重复的句子内容超过十二个字。重复的句子内容超过十二个字。\n\n## 二\n\n另一个不同的句子内容。"
    )
    assert metrics["duplicate_sentences"] >= 1


async def _wait_run(client, run_id: str, timeout: float = 40.0) -> dict:
    import asyncio

    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    run: dict = {}
    while loop.time() < deadline:
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
        await asyncio.sleep(0.05)
    return run


def _write_project_sections(prompt: str) -> str:
    match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
    title = re.sub(r"（.*$", "", match.group(3)).strip() if match else "认识这个工具"
    sections = {
        "认识这个工具": (
            "## 认识这个工具\n\n"
            "你有没有翻半天 README 仍不知道它解决什么问题？OpenIDEA 是一个开源多模态知识库，"
            "README 给出的热缓存窗口启动耗时为 0.9 秒，项目地址：https://github.com/openidea/openidea。"
        ),
        "核心设计": (
            "## 核心设计\n\n"
            "它支持文本、图片与音频搜索，适合个人整理资料。首次启动需要构建索引，时间取决于资料规模。"
            "首次启动需要构建索引，时间取决于资料规模。"
        ),
        "上手实践": (
            "## 上手实践\n\n"
            "安装后运行 `openidea serve` 启动本地服务。如果你只是想找一个顺手的本地知识库，"
            "可以继续往下看这个工具。"
        ),
        "适合谁用": (
            "## 适合谁用\n\n"
            "如果你需要个人知识库，它值得一试；团队协作版还在规划中，暂不支持。"
        ),
    }
    return sections.get(title, f"## {title}\n\n这是关于 {title} 的说明。")


def _install_style_hooks(scripted_provider, *, plan: dict | None = None) -> None:
    scripted_provider.hooks["outline"] = lambda prompt: json.dumps({
        "sections": [
            {"section_id": "section-1", "title": "认识这个工具", "purpose": "建立认知",
             "key_points": ["0.9 秒启动"], "source_references": ["第一章"],
             "section_role": "opening", "estimated_length": 350},
            {"section_id": "section-2", "title": "核心设计", "purpose": "讲清能力",
             "key_points": ["多模态搜索"], "source_references": ["第二章"],
             "section_role": "core_capability", "estimated_length": 350},
            {"section_id": "section-3", "title": "上手实践", "purpose": "给行动路径",
             "key_points": ["openidea serve"], "source_references": ["第三章"],
             "section_role": "usage", "estimated_length": 300},
            {"section_id": "section-4", "title": "适合谁用", "purpose": "收束人群",
             "key_points": ["个人知识库"], "source_references": ["第四章"],
             "section_role": "audience", "estimated_length": 300},
        ]
    }, ensure_ascii=False)
    scripted_provider.hooks["fact_extraction"] = lambda prompt: json.dumps({
        "facts": _verified_facts(),
        "commands": [],
        "code_snippets": [],
        "numbers": ["0.9"],
    }, ensure_ascii=False)
    scripted_provider.hooks["writing"] = _write_project_sections
    scripted_provider.hooks["quality_review"] = lambda prompt: json.dumps({
        "score": 8.0, "issues": [], "suggestions": []
    }, ensure_ascii=False)
    scripted_provider.hooks["quality_revise"] = lambda prompt: json.dumps({"content": ""}, ensure_ascii=False)
    scripted_provider.hooks["style_structure_plan"] = lambda prompt: json.dumps(plan or {
        "summary": "合并核心设计到适合人群，删除无价值技术细节，先讲读者问题",
        "sections": [
            {"index": 1, "action": "rename", "new_title": "先看读者的问题", "reason": "增强开头"},
            {"index": 2, "action": "merge", "merge_into": 4, "reason": "核心设计与适用判断合并"},
            {"index": 3, "action": "keep"},
            {"index": 4, "action": "keep"},
        ],
        "order": [1, 4, 3],
        "opening_instruction": "先讲读者翻 README 的场景",
        "ending_instruction": "明确推荐与适用人群",
    }, ensure_ascii=False)

    def _polish(prompt: str) -> str:
        tail = prompt.split("文章内容：", 1)[-1].strip()
        if tail.endswith("直接输出润色后的 Markdown。"):
            tail = tail[: -len("直接输出润色后的 Markdown。")].strip()
        # 删除一个重复的非事实句子，验证重复内容指标变化
        tail = tail.replace("首次启动需要构建索引，时间取决于资料规模。", "", 1)
        return tail

    scripted_provider.hooks["style_polish"] = _polish
    scripted_provider.hooks["deai"] = lambda prompt: prompt.split("文章全文：", 1)[-1].strip()


async def test_style_polish_project_pipeline_plans_structure_and_revalidates(
    client, scripted_provider
):
    resp = await client.put(
        "/api/v1/branding",
        json={
            "emoji_level": "low",
            "colloquial_level": "medium",
            "opening_enabled": True,
            "auto_apply_opening": True,
            "opening_template": "作者固定开头：小奏技术",
            "signature_enabled": True,
            "signature_template": "—— 小奏技术",
        },
    )
    assert resp.status_code == 200, resp.text
    _install_style_hooks(scripted_provider)
    material = (
        "OpenIDEA 是一个开源多模态知识库，支持文本、图片与音频搜索，安装后运行 openidea serve 启动本地服务。"
        "README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间，首次索引取决于资料规模。"
        "适合个人整理资料，暂不支持团队协作。"
    )
    run_resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": material,
        "manual_title": "OpenIDEA",
        "article_type": "project_recommendation",
        "target_words": 1200,
    })
    assert run_resp.status_code == 200, run_resp.text
    run = await _wait_run(client, run_resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    polish = run["stage_outputs"]["style_polish"]
    assert polish["skipped"] is False
    assert polish["restructure_allowed"] is True
    assert polish["structure_policy"] == "restructure"
    assert polish["structure_plan"]["applied"] is True
    assert polish["metrics"]["delta"]["sections"] < 0
    assert polish["metrics"]["before"]["sections"] == 4
    assert polish["metrics"]["after"]["sections"] == 3
    assert polish["fact_validation"]["revalidated"] is True
    assert polish["fact_validation"]["passed"] is True, polish["fact_validation"]["failures"]
    assert polish["metrics"]["facts"]["revalidated"] is True
    assert polish["metrics"]["duplicates"]["before"]["duplicate_sentences"] >= 1
    assert (
        polish["metrics"]["duplicates"]["after"]["duplicate_sentences"]
        < polish["metrics"]["duplicates"]["before"]["duplicate_sentences"]
    )
    assert "style_compliance" in polish["metrics"]
    assert "## 先看读者的问题" in polish["content"]
    assert "## 核心设计" not in polish["content"]

    plan_prompts = scripted_provider.prompts.get("style_structure_plan", [])
    polish_prompts = scripted_provider.prompts.get("style_polish", [])
    assert plan_prompts and polish_prompts
    assert "调整章节标题" in plan_prompts[0]
    assert "文章内容／章节摘要" in plan_prompts[0]
    assert any("结构性授权" in prompt for prompt in polish_prompts)
    # 品牌块在润色 Prompt 中被剥离，最终只装回一次
    assert all("作者固定开头" not in prompt for prompt in polish_prompts)
    assert polish["content"].count("作者固定开头：小奏技术") == 1
    assert polish["content"].rstrip().endswith("—— 小奏技术")


async def test_style_polish_deep_pipeline_keeps_structure_and_no_planner(
    client, scripted_provider
):
    resp = await client.put(
        "/api/v1/branding",
        json={"emoji_level": "none", "colloquial_level": "low"},
    )
    assert resp.status_code == 200, resp.text
    _install_style_hooks(scripted_provider)
    material = (
        "OpenIDEA 是一个开源多模态知识库，支持文本、图片与音频搜索，安装后运行 openidea serve 启动本地服务。"
        "README 给出的热缓存窗口启动耗时为 0.9 秒，未给出索引就绪时间，首次索引取决于资料规模。"
    )
    run_resp = await client.post("/api/v1/pipeline/runs", json={
        "mode": "creative",
        "manual_text": material,
        "manual_title": "OpenIDEA",
        "article_type": "deep_analysis",
        "target_words": 1200,
    })
    assert run_resp.status_code == 200, run_resp.text
    run = await _wait_run(client, run_resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")
    polish = run["stage_outputs"]["style_polish"]
    assert polish["skipped"] is False, polish
    assert polish["structure_policy"] == "preserve"
    assert polish["structure_plan"]["applied"] is False
    assert "style_structure_plan" not in scripted_provider.prompts
    polish_prompts = scripted_provider.prompts.get("style_polish", [])
    assert polish_prompts
    assert all("deep_analysis / 默认结构边界" in prompt for prompt in polish_prompts)
    assert all("结构性授权" not in prompt for prompt in polish_prompts)
    assert polish["fact_validation"]["revalidated"] is True
    assert polish["fact_validation"]["passed"] is True, polish["fact_validation"]["failures"]
    assert polish["metrics"]["delta"]["sections"] == 0
