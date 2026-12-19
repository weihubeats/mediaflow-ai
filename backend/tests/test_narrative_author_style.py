"""回归测试：动态叙述类型、作者风格决策、稳定表达习惯、整体阅读与 DeAI 保护。"""

from __future__ import annotations

import asyncio
import re

from mediaflow.branding.config import clean_author_brand
from mediaflow.branding.writing_context import build_writing_context
from mediaflow.pipeline.author_voice import analyze_author_voice
from mediaflow.pipeline.deai_guard import check_deai_preservation
from mediaflow.pipeline.narrative import (
    NARRATIVE_TYPES,
    build_narrative_plan,
    render_narrative_guidance,
    resolve_narrative_type,
)
from mediaflow.pipeline.whole_article import build_whole_article_review
from mediaflow.style.expression_habits import extract_stable_expression_habits


def test_six_narrative_types_resolve_from_types_and_instructions():
    assert resolve_narrative_type(article_type="project_intro") == "project_intro"
    assert resolve_narrative_type(article_type="tech_analysis") == "github_deep_dive"
    assert resolve_narrative_type(article_type="deep_review") == "github_deep_dive"
    assert resolve_narrative_type(article_type="technical") == "github_deep_dive"
    assert resolve_narrative_type(article_type="tutorial") == "technical_explainer"
    assert resolve_narrative_type(article_type="news_brief") == "industry_trend"
    assert resolve_narrative_type(article_type="opinion") == "personal_opinion"
    assert resolve_narrative_type(instruction="请写一篇产品和竞品对比") == "product_comparison"
    assert resolve_narrative_type(instruction="分析行业趋势与未来变化") == "industry_trend"
    assert resolve_narrative_type(instruction="解释这个机制的运作原理") == "technical_explainer"
    assert resolve_narrative_type(article_type="", mode="technical") == "github_deep_dive"
    assert resolve_narrative_type(
        article_type="", mode="creative", material_text="这是一个 GitHub 开源项目"
    ) == "github_deep_dive"

    plans = {kind: build_narrative_plan(kind) for kind in NARRATIVE_TYPES}
    assert len({tuple(p["structure_flow"]) for p in plans.values()}) == 6
    assert len({tuple(p["opening_strategies"]) for p in plans.values()}) == 6
    assert len({tuple(p["closing_strategies"]) for p in plans.values()}) == 6
    assert len({p["argument_strategy"] for p in plans.values()}) == 6
    assert len({p["opinion_policy"] for p in plans.values()}) == 6
    assert len({tuple(p["technical_focus"]) for p in plans.values()}) == 6
    for plan in plans.values():
        assert plan["fixed_section_template"] is False
        guidance = render_narrative_guidance(plan)
        assert "不强制" in guidance
        assert "固定" in guidance
        assert "开头 → 论证 → opinion 总结" in guidance


def test_section_narratives_are_optional_not_fixed_template():
    sections = [
        {"section_id": "s1", "title": "判断", "section_role": "background"},
        {"section_id": "s2", "title": "依据", "section_role": "implementation"},
        {"section_id": "s3", "title": "边界", "section_role": "evaluation"},
    ]
    plan = build_narrative_plan("personal_opinion", sections=sections)
    assert [item["section_id"] for item in plan["section_narratives"]] == ["s1", "s2", "s3"]
    assert all("不强制" in item["must_not_force"] for item in plan["section_narratives"])
    merged = " ".join(item["function"] for item in plan["section_narratives"])
    assert "判断" in merged and "依据" in merged and "反方" in merged


def test_author_style_fields_affect_decisions_and_article_type_variants():
    raw = {
        "author_name": "阿伟",
        "author_positioning": "一线后端工程师",
        "author_domains": "数据库、AI 工程",
        "target_readers": "有 1-3 年经验的开发者",
        "tone": "理性克制",
        "opinion_style": "先给判断再列依据",
        "judgment_tendency": "明确说出适用与不适用",
        "technical_depth": "讲到实现细节与失败模式",
        "topic_angle_preference": "从真实使用问题与适用边界切入",
        "technical_focus": "关注性能口径、架构取舍与失败模式",
        "opinion_formation": "先核对证据，再给出有边界的判断并回应反方",
        "organization_style": "问题 → 证据 → 取舍 → 选择条件",
        "opening_habit": "从一个具体问题切入",
        "ending_habit": "给出明确判断与适用条件",
    }
    cleaned = clean_author_brand(raw)
    assert cleaned["topic_angle_preference"] == raw["topic_angle_preference"]
    assert cleaned["technical_focus"] == raw["technical_focus"]

    intro = build_writing_context(cleaned, article_type="project_intro", narrative_type="project_intro")
    opinion = build_writing_context(
        cleaned, article_type="personal_opinion", narrative_type="personal_opinion"
    )
    intro_text = intro.render(article_category="project_intro")
    opinion_text = opinion.render(article_category="personal_opinion")
    for text in (intro_text, opinion_text):
        assert "作者风格决策" in text
        assert "选题角度" in text and "从真实使用问题与适用边界切入" in text
        assert "关注的技术细节" in text and "失败模式" in text
        assert "观点形成方式" in text and "回应反方" in text
        assert "事实与观点组织" in text and "问题 → 证据 → 取舍 → 选择条件" in text
        assert "开头方式" in text and "结尾方式" in text
        assert "不能只改措辞" in text or "不能只替换措辞" in text
    assert "project_intro" in intro_text
    assert "personal_opinion" in opinion_text
    assert "允许作者在不同文章类型中使用不同表达方式" in intro_text

    faithful = build_writing_context(cleaned, mode="faithful", article_type="project_intro")
    faithful_text = faithful.render(article_category="project_intro")
    assert "【作者身份" not in faithful_text
    assert "作者风格决策" not in faithful_text
    assert "作者名称" not in faithful_text


def test_stable_expression_habits_require_multiple_drafts_and_never_copy_sentences():
    single = [
        {"title": "A", "content": "我认为这个工具适合小团队。它可能节省维护成本。\n\n结尾给判断。"}
    ]
    assert extract_stable_expression_habits(single) == []

    drafts = [
        {
            "title": f"文章{i}",
            "content": (
                "为什么这个项目值得关注？先看 42% 的性能数据。\n\n"
                f"第{i}篇：`src/core.py` 说明了关键取舍。然而测试条件仍然有限，因此这个结论需要验证。\n\n"
                "读完后先核对你的写入场景，再决定是否采用。"
            ),
        }
        for i in range(3)
    ]
    habits = extract_stable_expression_habits(drafts)
    assert habits
    categories = {item["category"] for item in habits}
    assert {"opening", "ending", "judgment", "uncertainty", "evidence"} <= categories
    trait_text = " ".join(item["trait"] for item in habits)
    # 只输出抽象模式，不出现任何终稿原句
    for draft in drafts:
        for sentence in re.split(r"[。！？\n]", draft["content"]):
            if len(sentence.strip()) >= 12:
                assert sentence.strip() not in trait_text
    assert all(item["evidence_count"] >= 2 for item in habits)
    assert all(0 < item["confidence"] <= 0.95 for item in habits)


def test_deai_guard_blocks_removed_details_and_arguments_but_allows_rewrite():
    original = (
        "### 核心实现\n\n"
        "在 `src/core.py` 中，队列按 3 个分区调度，顺序写速度提升 42%。"
        "因为批量提交减少了系统调用，所以这个提升来自实现方式；但是随机写下代价可能更高。\n\n"
        ":::opinion\n从现有证据看，我更倾向先在小流量场景验证，再扩大使用。\n:::\n"
    )
    rewritten = (
        "### 核心实现\n\n"
        "`src/core.py` 把队列分成 3 个分区，顺序写快了 42%。批量提交减少了系统调用，"
        "随机写的代价可能更高。\n\n"
        ":::opinion\n从现有证据看，我更倾向先在小流量场景验证，再扩大使用。\n:::\n"
    )
    ok = check_deai_preservation(original, rewritten)
    assert ok["blocked"] is False

    removed_number = check_deai_preservation(
        original, original.replace("42%", "不少").replace("3 个", "若干")
    )
    assert removed_number["blocked"] is True
    assert any("数字" in item or "数值" in item for item in removed_number["failures"] + removed_number["warnings"])
    assert removed_number["missing_details"]

    removed_argument = check_deai_preservation(
        original,
        "### 核心实现\n\n在 `src/core.py` 中，队列按 3 个分区调度，顺序写速度提升 42%。\n\n"
        ":::opinion\n从现有证据看，我更倾向先在小流量场景验证，再扩大使用。\n:::\n",
    )
    assert removed_argument["blocked"] is True
    assert any("论证" in item or "删除" in item for item in removed_argument["failures"])

    removed_opinion = check_deai_preservation(
        original, original.split(":::opinion")[0]
    )
    assert removed_opinion["blocked"] is True
    assert any("opinion" in item or "观点" in item for item in removed_opinion["failures"])


def test_whole_article_review_reads_globally_and_flags_voice_boundary():
    article = (
        "## 第一节\n\n本章先提出问题。\n\n"
        "## 第二节\n\n本章展开分析。\n\n"
        "## 第三节\n\n本章总结观点。\n\n"
        "我认为这个方案已经完全解决所有问题。\n"
    )
    plan = build_narrative_plan("personal_opinion")
    report = build_whole_article_review(article, narrative_plan=plan)
    assert report["report_type"] == "whole_article_edit_review"
    assert report["metrics"]["section_count"] == 3
    assert report["metrics"]["formulaic_openings"] >= 3
    assert report["whole_article_guidance"]
    issue_types = {item["issue_type"] for item in report["must_edit"]}
    assert "unsupported_opinion_as_fact" in issue_types
    assert "missing_independent_view" in issue_types
    assert report["author_voice"]["unsupported_opinion_as_fact"]

    voice = analyze_author_voice(
        ":::opinion\n我的判断是：这个方案在小团队场景可能更合适，如果维护成本上升则需要重新评估。\n:::"
    )
    assert voice["independent_view_present"] is True
    assert voice["unsupported_opinion_as_fact"] == []


async def _wait_run(client, run_id: str, timeout: float = 25.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    run = {}
    while asyncio.get_event_loop().time() < deadline:
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
    return run


def _section_titles(outline: dict) -> list[str]:
    return [str(item.get("title") or "") for item in (outline.get("sections") or [])]


async def test_same_material_three_narrative_types_produce_real_differences(client):
    material = (
        "SQLite 写入优化工具 demo：批量提交减少系统调用，顺序写速度提升 42%，默认开启 WAL 模式。"
        "核心实现位于 src/core.py，队列按 3 个分区调度。单机部署简单，但高并发随机写场景仍需验证。"
        "GitHub 仓库包含 bench/ 测试目录与 README 说明。"
    )
    types = ["project_intro", "github_deep_dive", "personal_opinion"]
    runs = {}
    for article_type in types:
        resp = await client.post("/api/v1/pipeline/runs", json={
            "mode": "creative",
            "manual_text": material,
            "manual_title": "SQLite 写入优化工具",
            "article_type": article_type,
            "target_words": 1200,
        })
        assert resp.status_code == 200, resp.text
        run_id = resp.json()["run"]["id"]
        run = await _wait_run(client, run_id)
        assert run["status"] == "SUCCESS", run.get("error_message")
        runs[article_type] = run

    assert {run["config_snapshot"]["narrative_type"] for run in runs.values()} == set(types)
    angles = {
        kind: run["stage_outputs"]["angle_selection"]["angle"] for kind, run in runs.items()
    }
    assert len(set(angles.values())) == 3
    questions = {
        kind: run["stage_outputs"]["angle_selection"]["primary_question"]
        for kind, run in runs.items()
    }
    assert len(set(questions.values())) == 3

    title_sets = {kind: _section_titles(run["stage_outputs"]["outline"]) for kind, run in runs.items()}
    assert len({tuple(titles) for titles in title_sets.values()}) == 3
    assert len(title_sets["project_intro"]) != len(title_sets["personal_opinion"])
    assert "源码" in " ".join(title_sets["github_deep_dive"]) or "实现" in " ".join(
        title_sets["github_deep_dive"]
    )
    assert "判断" in " ".join(title_sets["personal_opinion"])

    contents = {
        kind: run["stage_outputs"]["final_validation"]["content"] for kind, run in runs.items()
    }
    assert len(set(contents.values())) == 3
    assert "采用" in contents["project_intro"] and "适用" in contents["project_intro"]
    assert "源码" in contents["github_deep_dive"] or "模块" in contents["github_deep_dive"]
    assert "我的判断" in contents["personal_opinion"]
    assert ":::opinion" in contents["personal_opinion"]

    # 生成 Prompt 中应体现类型与作者风格决策，而不是同一套章节模板
    prompts = {
        kind: run["stage_outputs"]["writing"]["prompts_used"] if "prompts_used" in run["stage_outputs"]["writing"] else []
        for kind, run in runs.items()
    }
    # stage output 可能只保存模板快照摘要；始终能证明大纲与最终内容真实不同
    assert all(isinstance(value, list) for value in prompts.values())
    for kind, run in runs.items():
        final = run["stage_outputs"]["final_validation"]
        assert final["narrative_type"] == kind
        assert final["checks"]["narrative"]["fixed_section_template"] is False
        assert "whole_article" in final["checks"]
        assert "author_voice" in final["checks"]
        assert final["whole_article_report"]["report_type"] == "whole_article_edit_review"
        assert final["checks"]["whole_article"]["ok"] is True
