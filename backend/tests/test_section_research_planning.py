"""章节研究规划测试：独立研究问题、信息依赖、信息增量、合并与证据不足降级。

重点验证：同一主题的四个章节必须真正回答不同研究问题；研究问题高度相似时
在生成前合并，而不是让模型分别扩写同一观点。
"""

from __future__ import annotations

import json
import re

from mediaflow.pipeline.editorial import (
    analyze_outline_quality,
    build_section_research_plan,
    merge_similar_outline_sections,
    question_similarity,
)
from mediaflow.pipeline.validators import validate_outline
from tests.test_pipeline import _wait_run_status

FACTS = [
    {
        "fact_id": "fact-1",
        "fact_text": "OpenIDEA 在热缓存条件下窗口启动耗时为 0.9 秒",
        "fact_type": "numeric",
        "verification_status": "VERIFIED",
        "source_ref": "README 性能基准",
    },
    {
        "fact_id": "fact-2",
        "fact_text": "OpenIDEA 索引层负责向量化，资料规模扩大时索引构建与更新先成为瓶颈",
        "fact_type": "claim",
        "verification_status": "VERIFIED",
        "source_ref": "README 架构设计",
    },
    {
        "fact_id": "fact-3",
        "fact_text": "多模态检索同时搜索文本、图片与音频，扩大了索引体积与存储成本",
        "fact_type": "claim",
        "verification_status": "VERIFIED",
        "source_ref": "README 核心功能",
    },
    {
        "fact_id": "fact-4",
        "fact_text": "IntelliJ IDEA 在相同热缓存条件下的窗口启动耗时为 3.1 秒",
        "fact_type": "numeric",
        "verification_status": "VERIFIED",
        "source_ref": "README 性能基准",
    },
]


def _brief() -> dict:
    return {
        "core_question": "OpenIDEA 的启动性能与索引代价是否值得团队采用？",
        "target_reader": "正在评估知识库工具的平台工程师",
        "reader_pain": "启动数据看起来很快，但不清楚长期索引成本与适用边界",
        "central_thesis": (
            "OpenIDEA 的启动优势来自界面与索引分层，但多模态索引会带来成本，"
            "团队需要核对测试条件与资料规模"
        ),
        "key_evidence": [
            "OpenIDEA 在热缓存条件下窗口启动耗时为 0.9 秒",
            "索引层负责向量化，资料规模扩大时索引构建与更新先成为瓶颈",
            "多模态检索同时搜索文本、图片与音频，扩大了索引体积与存储成本",
        ],
        "competing_view": "另一种看法是：资料规模小、只用纯文本的团队引入索引层维护成本更高",
        "author_insight": (
            "从现有指标和架构看，启动快不等于长期成本低，索引层与多模态资料决定适用边界"
        ),
        "article_angle": "围绕 OpenIDEA 启动性能、索引层瓶颈、多模态成本和适用边界做技术评估",
        "excluded_topics": ["安装步骤", "赞助推广"],
        "article_value": "读者能判断 OpenIDEA 是否匹配自己的资料规模与启动要求",
    }


def _section(
    section_id: str,
    title: str,
    question: str,
    *,
    role: str = "principle",
    claim: str = "",
    evidence: str = "",
    fact_ids: list[str] | None = None,
    new_information: str = "",
    depends_on: list[str] | None = None,
    dependency: str = "",
    estimated_length: int = 500,
) -> dict:
    return {
        "section_id": section_id,
        "title": title,
        "section_role": role,
        "section_purpose": f"承担{role}角色，回答独立研究问题",
        "research_question": question,
        "main_question": question,
        "key_claims": [claim] if claim else [f"{title}的独立结论"],
        "required_evidence": [evidence] if evidence else [],
        "must_study": [evidence] if evidence else [],
        "allowed_evidence": [evidence] if evidence else (fact_ids or []),
        "new_information": new_information or f"{title}带来的新信息",
        "information_gain_target": new_information or f"{title}带来的新信息",
        "previous_section_dependency": dependency or ("无" if not depends_on else "依赖前文结论"),
        "depends_on": depends_on or [],
        "avoid_repeating": [f"不重复前文关于{title}的结论"] if depends_on else [],
        "author_analysis": f"分析{title}的取舍、代价与边界",
        "key_points": [title],
        "fact_ids": fact_ids if fact_ids is not None else ["fact-1"],
        "source_references": ["README"],
        "estimated_length": estimated_length,
    }


def _duplicate_outline() -> list[dict]:
    questions = [
        "OpenIDEA 的启动性能承诺可信吗",
        "OpenIDEA 启动性能承诺是否可信",
        "OpenIDEA 的启动性能承诺有多可信",
        "如何判断 OpenIDEA 启动性能承诺是否可信",
    ]
    titles = ["启动性能有多快", "启动性能可信吗", "启动性能为何重要", "启动性能如何验证"]
    return [
        _section(
            f"section-{index}",
            title,
            question,
            role="evaluation" if index == 4 else "background",
            claim="0.9 秒启动耗时只在 README 热缓存基准条件下成立",
            evidence="OpenIDEA 在热缓存条件下窗口启动耗时为 0.9 秒",
            fact_ids=["fact-1"],
            new_information="重复说明 0.9 秒启动基准的可信度",
            depends_on=[f"section-{index - 1}"] if index > 1 else [],
            estimated_length=500,
        )
        for index, (title, question) in enumerate(zip(titles, questions, strict=True), start=1)
    ]


def _distinct_outline() -> list[dict]:
    return [
        _section(
            "section-1",
            "0.9 秒启动基准",
            "OpenIDEA 的 0.9 秒启动耗时是在什么条件下测得的",
            role="background",
            claim="0.9 秒启动耗时只在 README 热缓存基准条件下成立",
            evidence="OpenIDEA 在热缓存条件下窗口启动耗时为 0.9 秒",
            fact_ids=["fact-1"],
            new_information="明确启动基准的测试条件与不能外推的范围",
            dependency="无，开篇交代基准条件",
            estimated_length=500,
        ),
        _section(
            "section-2",
            "索引层瓶颈",
            "索引层在资料规模扩大时为什么先成为瓶颈",
            role="principle",
            claim="索引构建与更新是资料规模扩大后的首个瓶颈",
            evidence="OpenIDEA 索引层负责向量化，资料规模扩大时索引构建与更新先成为瓶颈",
            fact_ids=["fact-2"],
            new_information="给出索引层构建与更新成为瓶颈的机制解释",
            depends_on=["section-1"],
            dependency="基于第一章的启动基准条件继续拆解索引层",
            estimated_length=550,
        ),
        _section(
            "section-3",
            "多模态索引成本",
            "多模态检索相比纯文本检索增加了哪些索引成本",
            role="comparison",
            claim="多模态检索扩大索引体积，额外成本主要落在存储与计算",
            evidence="多模态检索同时搜索文本、图片与音频，扩大了索引体积与存储成本",
            fact_ids=["fact-3"],
            new_information="对比纯文本与多模态索引的成本差异",
            depends_on=["section-2"],
            dependency="承接第二章的索引层瓶颈做多模态成本对比",
            estimated_length=550,
        ),
        _section(
            "section-4",
            "团队适用边界",
            "哪些团队现在不适合采用 OpenIDEA",
            role="evaluation",
            claim="资料以纯文本为主且规模较小的团队不适合引入多模态索引维护成本",
            evidence="IntelliJ IDEA 在相同热缓存条件下的窗口启动耗时为 3.1 秒",
            fact_ids=["fact-4"],
            new_information="给出按资料类型与规模划分的适用边界清单",
            depends_on=["section-1", "section-2", "section-3"],
            dependency="综合前三章的启动基准、索引瓶颈与多模态成本给出评价",
            estimated_length=450,
        ),
    ]


# ---------------------------------------------------------------------------
# 单元测试
# ---------------------------------------------------------------------------


def test_four_same_topic_chapters_are_merged_before_generation():
    sections = _duplicate_outline()
    assert len(sections) == 4
    quality = analyze_outline_quality(sections, _brief(), FACTS, "README 性能基准")
    assert quality["ok"] is False
    assert quality["similar_question_pairs"], "同一主题四章必须被识别为研究问题高度相似"
    assert any("核心研究问题高度相似" in issue for issue in quality["issues"])

    merged = merge_similar_outline_sections(sections)
    assert merged["merge_count"] == 3
    assert len(merged["sections"]) == 1
    result = merged["sections"][0]
    assert set(result["merged_section_ids"]) == {
        "section-1", "section-2", "section-3", "section-4"
    }
    assert result["estimated_length"] == 2000
    assert "0.9 秒启动耗时只在 README 热缓存基准条件下成立" in result["key_claims"]
    assert len(result["merged_titles"]) == 4
    validation = validate_outline({"sections": merged["sections"]}, target_words=2000)
    assert len(validation["sections"]) == 1
    assert validation["sections"][0]["research_question"]
    assert validation["sections"][0]["section_role"]


def test_four_distinct_research_questions_have_independent_contracts():
    sections = _distinct_outline()
    # 先确认四个研究问题两两不相似，不会被误合并
    for left_index, left in enumerate(sections):
        for right in sections[left_index + 1 :]:
            assert question_similarity(
                left["research_question"], right["research_question"]
            ) < 0.75
    assert merge_similar_outline_sections(sections)["merge_count"] == 0

    plan = build_section_research_plan(
        sections, brief=_brief(), facts=FACTS, material_text="README 性能基准"
    )
    assert plan["ok"] is True, plan["issues"]
    assert plan["dependency_issues"] == []
    assert len(plan["sections"]) == 4
    questions = [item["research_question"] for item in plan["sections"]]
    assert len(set(questions)) == 4
    roles = [item["section_role"] for item in plan["sections"]]
    assert roles == ["background", "principle", "comparison", "evaluation"]
    assert [item["section_role_label"] for item in plan["sections"]] == [
        "背景", "原理", "对比", "评价"
    ]
    for item in plan["sections"]:
        assert item["must_study"]
        assert item["allowed_evidence"]
        assert item["allowed_fact_ids"]
        assert item["information_gain_target"]
        assert item["author_analysis"]
        assert item["evidence_status"] == "supported", item
        assert item["increment_ok"] is True
    # 后续章节必须继承前文核心观点作为禁止重复清单
    assert plan["sections"][0]["previous_core_conclusions"] == []
    assert "0.9 秒启动耗时只在 README 热缓存基准条件下成立" in plan["sections"][1][
        "forbidden_repeats"
    ]
    assert "索引构建与更新是资料规模扩大后的首个瓶颈" in plan["sections"][2][
        "previous_core_conclusions"
    ]
    edges = {(edge["from"], edge["to"]) for edge in plan["dependencies"]["edges"]}
    assert {
        ("section-1", "section-2"),
        ("section-2", "section-3"),
        ("section-1", "section-4"),
        ("section-2", "section-4"),
        ("section-3", "section-4"),
    } <= edges


def test_information_gain_paraphrase_is_not_counted_as_new():
    sections = _distinct_outline()[:2]
    sections[0]["key_claims"] = ["索引层是资料扩大后的主要瓶颈"]
    sections[0]["new_information"] = "解释索引层扩展边界与维护成本"
    sections[0]["information_gain_target"] = "解释索引层扩展边界与维护成本"
    sections[1]["key_claims"] = ["索引层是资料扩大后的主要瓶颈"]
    sections[1]["new_information"] = "说明索引层扩展边界与维护成本"
    sections[1]["information_gain_target"] = "说明索引层扩展边界与维护成本"
    sections[1]["research_question"] = "索引层维护成本来自哪里"
    plan = build_section_research_plan(
        sections, brief=_brief(), facts=FACTS, material_text="README 性能基准"
    )
    assert plan["sections"][1]["increment_ok"] is False
    assert plan["information_gain_issues"]
    reasons = " ".join(item["reason"] for item in plan["information_gain_issues"])
    assert "换一种说法" in reasons
    quality = analyze_outline_quality(sections, _brief(), FACTS, "README 性能基准")
    assert quality["ok"] is False
    assert quality["information_gain_issues"]


def test_section_contract_requires_question_material_evidence_and_increment():
    sections = [
        {
            "section_id": "section-1",
            "title": "只给标题和写作主题",
            "section_purpose": "泛泛介绍项目",
            "estimated_length": 500,
        }
    ]
    plan = build_section_research_plan(
        sections, brief=_brief(), facts=FACTS, material_text="README 性能基准"
    )
    assert plan["ok"] is False
    joined = " ".join(plan["issues"])
    assert "独立研究问题" in joined
    assert "必须研究的素材" in joined
    assert "允许使用的事实与证据" in joined
    assert "信息增量目标" in joined


def test_insufficient_material_marks_gap_and_scope_instruction():
    section = _section(
        "section-1",
        "插件内存影响",
        "插件对启动和内存的实际影响是否抵消 OpenIDEA 的优势",
        role="evaluation",
        claim="插件是否会抵消启动优势仍待验证",
        evidence="插件对启动和内存的实测数据",
        fact_ids=[],
        new_information="量化插件对启动和内存的净影响",
        estimated_length=600,
    )
    plan = build_section_research_plan(
        [section],
        brief=_brief(),
        facts=FACTS,
        material_text="OpenIDEA README 只介绍启动基准与索引架构",
    )
    item = plan["sections"][0]
    assert item["evidence_status"] == "insufficient"
    assert "当前素材不足以确认" in item["scope_instruction"]
    assert "禁止猜测" in item["scope_instruction"]
    assert item["suggested_length"] <= 320
    assert plan["evidence_gaps"]
    quality = analyze_outline_quality(
        [section], _brief(), FACTS, "OpenIDEA README 只介绍启动基准与索引架构"
    )
    assert quality["evidence_gaps"]
    assert any("当前素材不足以确认" in warning for warning in quality["warnings"])


def test_forward_dependency_is_rejected():
    sections = _distinct_outline()
    sections[0]["depends_on"] = ["section-4"]
    sections[0]["previous_section_dependency"] = "错误地依赖后续章节"
    quality = analyze_outline_quality(sections, _brief(), FACTS, "README 性能基准")
    assert quality["ok"] is False
    assert quality["dependency_issues"]
    assert any("依赖了当前或后续章节" in issue["reason"] for issue in quality["dependency_issues"])


# ---------------------------------------------------------------------------
# 管线集成测试
# ---------------------------------------------------------------------------


def _install_research_hooks(scripted_provider, outline_sections: list[dict]) -> None:
    def facts_hook(prompt: str) -> str:
        return json.dumps(
            {"facts": FACTS, "commands": [], "code_snippets": [], "numbers": ["0.9 秒", "3.1 秒"]},
            ensure_ascii=False,
        )

    def brief_hook(prompt: str) -> str:
        return json.dumps(_brief(), ensure_ascii=False)

    def outline_hook(prompt: str) -> str:
        return json.dumps({"sections": outline_sections}, ensure_ascii=False)

    def writing_hook(prompt: str) -> str:
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        question_match = re.search(r"本章要回答的独立研究问题：(.+)", prompt)
        question = question_match.group(1).strip() if question_match else title
        return (
            f"### {title}\n\n"
            f"本章回答：{question}。\n\n"
            f"围绕「{title}」给出独立分析：启动基准与索引成本需要分开核对，"
            "证据只能覆盖当前测试条件，超出范围的结论明确标注为待验证。"
        )

    scripted_provider.hooks["fact_extraction"] = facts_hook
    scripted_provider.hooks["editorial_brief"] = brief_hook
    scripted_provider.hooks["outline"] = outline_hook
    scripted_provider.hooks["writing"] = writing_hook


_MATERIAL = (
    "OpenIDEA README 性能基准：热缓存条件下窗口启动耗时 0.9 秒，IntelliJ IDEA 3.1 秒。\n\n"
    "架构设计：索引层负责向量化，资料规模扩大时索引构建与更新先成为瓶颈。\n\n"
    "核心功能：多模态检索同时搜索文本、图片与音频，扩大索引体积与存储成本。"
)


async def test_pipeline_merges_similar_chapters_before_writing(client, scripted_provider):
    _install_research_hooks(scripted_provider, _duplicate_outline())
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": _MATERIAL,
            "manual_title": "OpenIDEA",
            "target_words": 2000,
        },
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    outline = run["stage_outputs"]["outline"]
    assert len(outline["sections"]) == 1
    assert outline["merged_sections"], "同题四章必须在生成前合并"
    assert len(outline["merged_sections"]) == 3
    warnings = run["stage_outputs"].get("_warnings") or []
    assert any("章节研究问题高度相似，已合并" in warning for warning in warnings)
    # 只对合并后的真实研究问题调用一次写作，避免四个近似章节分别扩写
    writing_prompts = scripted_provider.prompts.get("writing", [])
    assert len(writing_prompts) == 1
    assert "本章要回答的独立研究问题" in writing_prompts[0]
    assert "本章信息增量目标" in writing_prompts[0]
    assert "本章必须研究的素材" in writing_prompts[0]
    review = run["stage_outputs"]["outline_review"]
    assert review["outline_quality"]["similar_question_pairs"] == []
    assert review["section_research_plan"]["sections"][0]["evidence_status"] == "supported"


async def test_pipeline_four_distinct_questions_get_distinct_contracts(client, scripted_provider):
    _install_research_hooks(scripted_provider, _distinct_outline())
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": _MATERIAL,
            "manual_title": "OpenIDEA",
            "target_words": 2000,
        },
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    outline = run["stage_outputs"]["outline"]
    assert len(outline["sections"]) == 4
    assert outline["merged_sections"] == []
    outline_prompt = scripted_provider.prompts.get("outline", [])[0]
    assert "research_question" in outline_prompt
    assert "section_role" in outline_prompt
    assert "禁止为凑章节数拆内容" in outline_prompt

    outline_plan = outline["research_plan"]
    assert outline_plan["ok"] is True, outline_plan["issues"]
    assert len(outline_plan["dependencies"]["edges"]) == 5
    assert outline_plan["dependencies"]["nodes"][0]["section_role_label"] == "背景"

    writing_prompts = scripted_provider.prompts.get("writing", [])
    assert len(writing_prompts) == 4
    sections = _distinct_outline()
    for index, section in enumerate(sections):
        prompt = writing_prompts[index]
        # 每章 prompt 注入自己的独立研究问题、研究素材、允许证据与信息增量目标
        assert f"本章要回答的独立研究问题：{section['research_question']}" in prompt
        assert "本章必须研究的素材" in prompt
        assert "本章允许使用的事实与证据" in prompt
        assert "本章信息增量目标" in prompt
        assert "前文已经表达的核心观点" in prompt
        assert "素材充分性：supported" in prompt
        if index == 0:
            assert "前文已经表达的核心观点（写作前先对照，禁止重复论证）：[]" in prompt
        else:
            first_claim = sections[0]["key_claims"][0]
            assert first_claim in prompt or json.dumps(first_claim) in prompt

    writing = run["stage_outputs"]["writing"]
    plan_sections = writing["section_research_plan"]["sections"]
    assert len(plan_sections) == 4
    assert len({item["research_question"] for item in plan_sections}) == 4
    assert all(item["increment_ok"] for item in plan_sections)
    assert all(
        sections[index]["key_claims"][0] in plan_sections[index + 1]["forbidden_repeats"]
        for index in range(3)
    )
    review = run["stage_outputs"]["outline_review"]
    assert review["section_research_plan"]["dependencies"]["edges"]
    assert review["outline_quality"]["similar_question_pairs"] == []


async def test_pipeline_marks_insufficient_material_and_shrinks_scope(client, scripted_provider):
    sections = _distinct_outline()[:2]
    sections[1]["required_evidence"] = ["插件对启动和内存的实测数据"]
    sections[1]["must_study"] = ["插件对启动和内存的实测数据"]
    sections[1]["allowed_evidence"] = ["插件对启动和内存的实测数据"]
    sections[1]["fact_ids"] = []
    _install_research_hooks(scripted_provider, sections)
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": _MATERIAL,
            "manual_title": "OpenIDEA",
            "target_words": 1200,
        },
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    plan = run["stage_outputs"]["writing"]["section_research_plan"]["sections"]
    assert plan[0]["evidence_status"] == "supported"
    assert plan[1]["evidence_status"] == "insufficient"
    assert "当前素材不足以确认" in plan[1]["scope_instruction"]
    assert plan[1]["suggested_length"] <= 320
    prompt = scripted_provider.prompts["writing"][1]
    assert "素材充分性：insufficient" in prompt
    assert "当前素材不足以确认" in prompt
    assert "禁止猜测" in prompt
    assert "本章参考篇幅：320 字" in prompt
