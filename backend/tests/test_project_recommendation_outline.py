"""项目推荐文 EditorialBrief / Outline 与 deep_analysis 的差异化回归测试。

验证：
- 项目推荐按读者问题/场景/亮点/价值组织，研究字段可选；
- 项目推荐大纲允许一章 1-2 个事实、允许合并重复卖点，并检查目标读者/章节目的/核心信息/必要事实/推荐表达方式；
- 同一份 OpenIDEA 素材生成 project_recommendation 与 deep_analysis 大纲明显不同；
- deep_analysis 保留研究问题、证据链与技术论证字段；
- 未显式指定字数时项目推荐默认 1500 字（1200-1800），deep_analysis 仍为 3000 字，显式字数优先。
"""

from __future__ import annotations

import asyncio
import re

import pytest

from mediaflow.ai.mock import MockProvider
from mediaflow.pipeline.article_types import (
    default_target_words_for_type,
    outline_strategy_for_type,
)
from mediaflow.pipeline.editorial import (
    analyze_outline_quality,
    brief_quality_checks,
    merge_similar_outline_sections,
    validate_editorial_brief,
)
from mediaflow.pipeline.validators import validate_outline

OPENIDEA_MATERIAL = """OpenIDEA 是一个面向团队的知识库检索工具。
它支持多模态检索：同时搜索文本、图片与音频。
在 100 个节点的测试集上，查询延迟低于 80ms。
系统由采集层、索引层与服务层组成，索引层负责倒排索引与向量索引。
安装与启动：pip install openidea，然后运行 openidea serve。
"""

OPENIDEA_FACTS = [
    {
        "fact_id": "fact-1",
        "fact_text": "多模态检索：同时搜索文本、图片与音频",
        "fact_type": "claim",
        "source_ref": "核心功能",
    },
    {
        "fact_id": "fact-2",
        "fact_text": "在 100 个节点的测试集上，查询延迟低于 80ms",
        "fact_type": "numeric",
        "source_ref": "性能指标",
    },
    {
        "fact_id": "fact-3",
        "fact_text": "系统由采集层、索引层与服务层组成，索引层负责倒排索引与向量索引",
        "fact_type": "claim",
        "source_ref": "架构设计",
    },
]


def _project_brief() -> dict:
    return {
        "core_question": "资料太散、找东西太慢的团队，值得试试 OpenIDEA 吗？",
        "target_reader": "团队资料分散、每次找文档都要切换多个工具的研发和小团队负责人",
        "reader_pain": "文本、图片和音频资料散在不同工具里，想找一份资料要来回切换和手工整理",
        "central_thesis": (
            "OpenIDEA 最适合资料类型混杂、需要统一检索的团队小范围试："
            "多模态检索能省去来回切换，但延迟数据和接入前提要先看清"
        ),
        "key_evidence": ["fact-1：多模态检索", "fact-2：100 个节点延迟低于 80ms"],
        "competing_view": "继续用现有文档工具加手工整理也能凑合，差别在节省的时间是否值得接入成本",
        "author_insight": "从素材给出的多模态检索和延迟数据来看值得先试，但限制需要自己上手核对",
        "article_angle": "从资料分散的烦恼切入，讲清 2 个亮点和上手门槛",
        "excluded_topics": ["源码实现细节与调用链", "性能评测方法与基准缺失", "源码采样数量", "安装命令清单"],
        "article_value": "读者能判断自己的团队是否适合小范围试用，并知道先核对什么限制",
        "type_extensions": {
            "reader_hook": "资料散在三个工具里，找一份文件要切半天？",
            "highlight_points": "多模态统一搜索；给定测试集下延迟低于 80ms",
            "verdict": "资料类型混杂的团队值得试；只需要纯文本笔记的团队先等等",
        },
    }


def _project_outline_sections() -> list[dict]:
    return [
        {
            "section_id": "section-1",
            "title": "资料东一块西一块？",
            "section_role": "opening",
            "section_purpose": "用熟悉场景让读者对号入座",
            "core_message": "资料分散导致每次找东西都要切换多个工具",
            "necessary_facts": ["fact-1"],
            "recommended_expression": "口语化场景开头+第二人称短句",
            "estimated_length": 300,
        },
        {
            "section_id": "section-2",
            "title": "一个搜索框找齐资料",
            "section_role": "capability_evidence",
            "section_purpose": "用 1 个核心能力证明它能解决前面的烦恼",
            "core_message": "多模态检索可以同时搜索文本、图片和音频，省去来回切换",
            "necessary_facts": ["fact-1"],
            "recommended_expression": "一个亮点+一句事实+适用条件",
            "estimated_length": 450,
        },
        {
            "section_id": "section-3",
            "title": "速度快不快，先看条件",
            "section_role": "tradeoff",
            "section_purpose": "交代性能数据成立的条件和上手限制",
            "core_message": "100 个节点测试集下延迟低于 80ms，但真实资料规模要自己核对",
            "necessary_facts": ["fact-2"],
            "recommended_expression": "先给数字再补一句条件提醒",
            "estimated_length": 400,
        },
        {
            "section_id": "section-4",
            "title": "现在值得试吗",
            "section_role": "fit_boundary",
            "section_purpose": "给出适合谁试、谁先等等的明确判断",
            "core_message": "资料类型混杂的团队值得小范围试，只需要纯文本笔记的团队先等等",
            "necessary_facts": ["fact-1", "fact-2"],
            "recommended_expression": "明确判断+一个下一步小行动",
            "estimated_length": 350,
        },
    ]


def _deep_sections() -> list[dict]:
    return [
        {
            "section_id": "section-1",
            "title": "80ms 延迟怎么测的",
            "section_purpose": "还原 80ms 数字的测试条件与边界",
            "research_question": "80ms 查询延迟是在什么测试条件下测得的",
            "main_question": "80ms 查询延迟是在什么测试条件下测得的",
            "section_role": "implementation",
            "key_claims": ["80ms 只在 100 个节点测试集下成立，不能直接外推到真实负载"],
            "required_evidence": ["在 100 个节点的测试集上，查询延迟低于 80ms"],
            "must_study": ["fact-2"],
            "allowed_evidence": ["fact-2"],
            "new_information": "列出 80ms 数字的测试集规模与成立条件",
            "information_gain_target": "明确 80ms 指标的测试条件与不可外推边界",
            "depends_on": [],
            "avoid_repeating": ["后续章节不重复 80ms 数字本身"],
            "author_analysis": "区分测试集指标与真实负载表现的差距",
            "key_points": ["80ms", "100 个节点测试集"],
            "fact_ids": ["fact-2"],
            "source_references": ["性能指标"],
            "estimated_length": 500,
        },
        {
            "section_id": "section-2",
            "title": "索引层先卡在哪里",
            "section_purpose": "拆解三层架构的扩展瓶颈",
            "research_question": "采集层、索引层与服务层的拆分在扩展时会先卡在哪里",
            "main_question": "采集层、索引层与服务层的拆分在扩展时会先卡在哪里",
            "section_role": "principle",
            "key_claims": ["索引层负责倒排与向量索引，资料规模上升时最先成为瓶颈"],
            "required_evidence": ["系统由采集层、索引层与服务层组成，索引层负责倒排索引与向量索引"],
            "must_study": ["fact-3"],
            "allowed_evidence": ["fact-3"],
            "new_information": "指出索引层在扩展时的瓶颈位置与运维代价",
            "information_gain_target": "明确索引层是扩展瓶颈并给出依据",
            "depends_on": [],
            "avoid_repeating": ["不重复 80ms 数字与测试条件"],
            "author_analysis": "判断三层拆分带来的扩展收益与运维复杂度",
            "key_points": ["采集层", "索引层", "服务层"],
            "fact_ids": ["fact-3"],
            "source_references": ["架构设计"],
            "estimated_length": 550,
        },
        {
            "section_id": "section-3",
            "title": "多模态检索的成本",
            "section_purpose": "分析多模态检索对索引成本的影响",
            "research_question": "同时搜索文本、图片与音频会怎样影响索引成本",
            "main_question": "同时搜索文本、图片与音频会怎样影响索引成本",
            "section_role": "comparison",
            "key_claims": ["多模态检索扩大了索引体积，是延迟承诺的隐性成本"],
            "required_evidence": ["多模态检索：同时搜索文本、图片与音频"],
            "must_study": ["fact-1"],
            "allowed_evidence": ["fact-1"],
            "new_information": "给出多模态索引的存储与计算成本结构",
            "information_gain_target": "说明多模态检索的索引成本来源",
            "depends_on": ["section-2"],
            "avoid_repeating": ["不重复三层架构职责与 80ms 数字"],
            "author_analysis": "判断多模态检索在什么资料结构下收益最大",
            "key_points": ["文本", "图片", "音频"],
            "fact_ids": ["fact-1"],
            "source_references": ["核心功能"],
            "estimated_length": 550,
        },
        {
            "section_id": "section-4",
            "title": "什么场景不该选",
            "section_purpose": "收束适用边界与上线前检查项",
            "research_question": "哪些团队现在不适合采用 OpenIDEA",
            "main_question": "哪些团队现在不适合采用 OpenIDEA",
            "section_role": "conclusion",
            "key_claims": ["资料规模小、只需要轻量笔记的团队引入成本高于收益"],
            "required_evidence": ["在 100 个节点的测试集上，查询延迟低于 80ms"],
            "must_study": ["fact-2"],
            "allowed_evidence": ["fact-2"],
            "new_information": "给出上线前需要核对的三项检查",
            "information_gain_target": "把前面取舍翻译成读者可执行的检查清单",
            "depends_on": ["section-1", "section-2", "section-3"],
            "avoid_repeating": ["不重复前文论据，只给判断清单"],
            "author_analysis": "把前面分析收束成可执行的采用边界",
            "key_points": ["团队资料规模", "维护成本"],
            "fact_ids": [],
            "source_references": ["性能指标"],
            "estimated_length": 400,
        },
    ]


def test_type_strategies_and_default_target_words():
    project_strategy = outline_strategy_for_type("project_recommendation")
    deep_strategy = outline_strategy_for_type("deep_analysis")
    assert project_strategy["mode"] == "reader_value"
    assert project_strategy["research_fields_required"] is False
    assert project_strategy["target_reader_required"] is True
    assert project_strategy["target_words_range"] == [1200, 1800]
    assert deep_strategy["mode"] == "research"
    assert deep_strategy["research_fields_required"] is True
    assert default_target_words_for_type("project_recommendation") == 1500
    assert default_target_words_for_type("deep_analysis") == 3000
    assert default_target_words_for_type("") == 3000


def test_project_brief_can_use_recommendation_fields_without_research_insight():
    data = _project_brief()
    data.pop("author_insight")
    brief = validate_editorial_brief(data, article_type="project_recommendation")
    assert brief["article_type"] == "project_recommendation"
    quality = brief_quality_checks(
        brief, OPENIDEA_FACTS, OPENIDEA_MATERIAL, article_type="project_recommendation"
    )
    assert quality["ok"] is True, quality["warnings"]
    assert quality["readme_like"] is False
    assert quality["extension_missing"] == []
    assert quality["type_extensions"]["highlight_points"]

    deep_data = _project_brief()
    deep_data.pop("author_insight")
    with pytest.raises(ValueError, match="author_insight"):
        validate_editorial_brief(deep_data, article_type="deep_analysis")


def test_project_outline_accepts_optional_research_fields_and_single_fact_sections():
    sections = _project_outline_sections()
    outline = validate_outline(
        {"target_reader": "资料分散的研发团队", "sections": sections},
        target_words=1500,
        article_type="project_recommendation",
    )
    assert outline["target_reader"] == "资料分散的研发团队"
    for section in outline["sections"]:
        assert section["section_purpose"]
        assert section["core_message"]
        assert 1 <= len(section["necessary_facts"]) <= 2
        assert section["recommended_expression"]
        # 原始输入没有研究字段，不能因此校验失败
        assert section["research_question"] == ""
        assert section["author_analysis"] == ""

    quality = analyze_outline_quality(
        outline["sections"],
        _project_brief(),
        OPENIDEA_FACTS,
        OPENIDEA_MATERIAL,
        article_type="project_recommendation",
    )
    assert quality["ok"] is True, quality["issues"]
    assert quality["missing_fields"] == []
    assert quality["section_research_plan"]["issues"] == []
    assert quality["research_report_consecutive"] == []
    # 章节证据规划不应因缺研究字段要求每章补证据链
    assert all(
        section["evidence_status"] == "supported"
        for section in quality["section_research_plan"]["sections"]
    )
    assert not any(
        "没有定义独立研究问题" in warning
        for warning in quality["section_research_plan"]["warnings"]
    )


def test_deep_analysis_outline_still_requires_research_contract():
    sections = [
        {
            "section_id": f"section-{index}",
            "title": f"读者向章节 {index}",
            "section_purpose": "讲一个读者价值点",
            "core_message": "核心信息",
            "necessary_facts": ["fact-1"],
            "recommended_expression": "口语化",
            "estimated_length": 400,
        }
        for index in range(1, 4)
    ]
    quality = analyze_outline_quality(
        sections,
        {"core_question": "OpenIDEA 的关键实现如何支撑能力？"},
        OPENIDEA_FACTS,
        OPENIDEA_MATERIAL,
        article_type="deep_analysis",
    )
    assert quality["ok"] is False
    missing = [field for item in quality["missing_fields"] for field in item["fields"]]
    assert "research_question" in missing
    assert "required_evidence" in missing
    assert "author_analysis" in missing
    assert any("没有定义独立研究问题" in issue for issue in quality["issues"])
    assert quality["research_report_consecutive"] == []


def test_project_outline_flags_consecutive_research_report_chapters():
    sections = [
        {
            "section_id": "section-1",
            "title": "先看数字再看口径",
            "section_purpose": "核查性能评测方法和测量口径",
            "core_message": "80ms 性能指标的测试口径与测量条件",
            "necessary_facts": ["fact-2"],
            "recommended_expression": "分析式",
            "estimated_length": 350,
        },
        {
            "section_id": "section-2",
            "title": "基准代码在源码里缺席",
            "section_purpose": "说明缺失基准与源码采样数量",
            "core_message": "源码采样文件和缺失基准导致证据缺口",
            "necessary_facts": ["fact-3"],
            "recommended_expression": "分析式",
            "estimated_length": 350,
        },
        {
            "section_id": "section-3",
            "title": "现在值得试吗",
            "section_purpose": "给出适合谁试的判断",
            "core_message": "资料混杂的团队值得小范围试",
            "necessary_facts": ["fact-1"],
            "recommended_expression": "明确判断",
            "estimated_length": 350,
        },
    ]
    quality = analyze_outline_quality(
        sections,
        _project_brief(),
        OPENIDEA_FACTS,
        OPENIDEA_MATERIAL,
        article_type="project_recommendation",
    )
    assert quality["ok"] is False
    assert quality["research_report_consecutive"]
    assert any("连续研究型章节" in issue for issue in quality["issues"])

    # 同样的大纲在 deep_analysis 中属于合理技术章节，不应触发项目推荐专属限制
    deep_quality = analyze_outline_quality(
        _deep_sections(),
        {"core_question": "OpenIDEA 的延迟实现与测试条件是什么？"},
        OPENIDEA_FACTS,
        OPENIDEA_MATERIAL,
        article_type="deep_analysis",
    )
    assert deep_quality["research_report_consecutive"] == []
    assert not any("连续研究型章节" in issue for issue in deep_quality["issues"])
    assert not any("项目推荐大纲" in issue for issue in deep_quality["issues"])


def test_merge_similar_project_selling_points_uses_core_message():
    sections = [
        {
            "section_id": "section-1",
            "title": "省掉来回切换",
            "section_purpose": "讲多模态搜索的第一个亮点",
            "core_message": "多模态检索把文本、图片和音频放在一个搜索框里",
            "necessary_facts": ["fact-1"],
            "recommended_expression": "场景化短句",
            "estimated_length": 300,
        },
        {
            "section_id": "section-2",
            "title": "一个搜索框找齐资料",
            "section_purpose": "重复讲多模态搜索这个卖点",
            "core_message": "多模态检索把文本、图片和音频放在一个搜索框里",
            "necessary_facts": ["fact-1", "fact-2"],
            "recommended_expression": "一个亮点+事实",
            "estimated_length": 300,
        },
        {
            "section_id": "section-3",
            "title": "上手前看门槛",
            "section_purpose": "说明接入前提与限制",
            "core_message": "接入前要确认资料规模与维护成本",
            "necessary_facts": ["fact-3"],
            "recommended_expression": "直接列门槛",
            "estimated_length": 300,
        },
    ]
    merged = merge_similar_outline_sections(sections, article_type="project_recommendation")
    assert merged["merge_count"] == 1
    assert len(merged["sections"]) == 2
    kept = merged["sections"][0]
    assert kept["core_message"]
    assert set(kept["necessary_facts"]) == {"fact-1", "fact-2"}
    assert kept["recommended_expression"]
    assert kept["merged_titles"] == ["省掉来回切换", "一个搜索框找齐资料"]


class RecordingMockProvider(MockProvider):
    def __init__(self) -> None:
        super().__init__(delay_seconds=0.001)
        self.calls: list[str] = []
        self.prompts: dict[str, list[str]] = {}

    async def generate(self, request):
        match = re.search(r"\[mediaflow-stage:(\w+)\]", request.prompt)
        stage = match.group(1) if match else "unknown"
        self.calls.append(stage)
        self.prompts.setdefault(stage, []).append(request.prompt)
        return await super().generate(request)


@pytest.fixture()
def recording_mock(monkeypatch):
    provider = RecordingMockProvider()
    import mediaflow.pipeline.runner as runner_mod

    monkeypatch.setattr(runner_mod, "build_provider", lambda config: provider)
    return provider


async def _wait_run(client, run_id: str, timeout: float = 40.0) -> dict:
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    run: dict = {}
    while loop.time() < deadline:
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
        await asyncio.sleep(0.05)
    return run


async def _create_run(client, **overrides) -> str:
    body = {
        "mode": "creative",
        "manual_text": OPENIDEA_MATERIAL,
        "manual_title": "OpenIDEA 资料检索",
    }
    body.update(overrides)
    resp = await client.post("/api/v1/pipeline/runs", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["run"]["id"]


async def test_same_material_project_and_deep_outlines_differ(client, recording_mock):
    # 顺序等待，保证 recording_mock.prompts 的记录顺序稳定（worker 并发执行不保证创建顺序）
    project_id = await _create_run(client, article_type="project_recommendation")
    project_run = await _wait_run(client, project_id)
    deep_id = await _create_run(client, article_type="deep_analysis")
    deep_run = await _wait_run(client, deep_id)
    assert project_run["status"] == "SUCCESS", project_run.get("error_message")
    assert deep_run["status"] == "SUCCESS", deep_run.get("error_message")

    # 未显式指定字数：项目推荐默认 1500，深度分析默认 3000
    assert project_run["target_words"] == 1500
    assert project_run["config_snapshot"]["target_words"] == 1500
    assert project_run["config_snapshot"]["target_words_explicit"] is False
    assert deep_run["target_words"] == 3000
    assert deep_run["config_snapshot"]["target_words_explicit"] is False

    project_outline = project_run["stage_outputs"]["outline"]
    deep_outline = deep_run["stage_outputs"]["outline"]
    project_sections = project_outline["sections"]
    deep_sections = deep_outline["sections"]
    assert project_outline["target_reader"]
    assert len(project_sections) != len(deep_sections) or [
        s["title"] for s in project_sections
    ] != [s["title"] for s in deep_sections]

    # 项目推荐：读者价值字段齐全，不要求研究字段；无连续研究/评测方法章节
    for section in project_sections:
        assert section["core_message"]
        assert section["recommended_expression"]
        assert section["necessary_facts"]
        assert section["research_question"] == ""
        assert section["author_analysis"] == ""
    project_titles = " / ".join(s["title"] for s in project_sections)
    for forbidden in ("性能评测", "基准", "采样", "口径", "证据缺口", "源码"):
        assert forbidden not in project_titles
    project_quality = project_run["stage_outputs"]["outline_review"]["outline_quality"]
    assert project_quality["ok"] is True, project_quality["issues"]
    assert project_quality["research_report_consecutive"] == []
    assert project_quality["missing_fields"] == []

    # deep_analysis：保留研究契约、源码/性能证据章节
    for section in deep_sections:
        assert section["research_question"]
        assert section["required_evidence"]
        assert section["author_analysis"]
    deep_titles = " / ".join(s["title"] for s in deep_sections)
    assert "源码" in deep_titles or "性能" in deep_titles
    assert [s["title"] for s in project_sections] != [s["title"] for s in deep_sections]

    # Prompt 明显分流：项目推荐不要求研究字段，深度分析保留完整研究任务
    project_outline_prompt = recording_mock.prompts["outline"][0]
    deep_outline_prompt = recording_mock.prompts["outline"][1]
    assert "项目推荐文大纲要求" in project_outline_prompt
    assert "研究字段不是必填" in project_outline_prompt
    assert "每章是一个独立研究任务" not in project_outline_prompt
    assert "每章必须给出 fact_ids" not in project_outline_prompt
    assert "每章是一个独立研究任务" in deep_outline_prompt
    assert "每章必须给出 fact_ids" in deep_outline_prompt
    assert "研究字段不是必填" not in deep_outline_prompt

    project_brief_prompt = recording_mock.prompts["editorial_brief"][0]
    deep_brief_prompt = recording_mock.prompts["editorial_brief"][1]
    assert "项目推荐策划单" in project_brief_prompt
    assert "项目推荐 EditorialBrief 策略" in project_brief_prompt
    assert "作者能提供的独立分析" not in project_brief_prompt
    assert "文章策划报告" in deep_brief_prompt
    assert "作者能提供的独立分析" in deep_brief_prompt

    # 项目推荐的写作 Prompt 不把研究问题/证据链作为必填职责
    project_writing = recording_mock.prompts.get("writing", [])
    project_writing_prompts = [
        p for p in project_writing if "本章核心信息" in p
    ]
    assert project_writing_prompts
    for prompt in project_writing_prompts:
        assert "本章要回答的独立研究问题" not in prompt


async def test_project_recommendation_explicit_target_words_override(client, recording_mock):
    run_id = await _create_run(
        client,
        article_type="project_recommendation",
        target_words=2000,
    )
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert run["target_words"] == 2000
    assert run["config_snapshot"]["target_words"] == 2000
    assert run["config_snapshot"]["target_words_explicit"] is True


async def test_auto_project_recommendation_uses_default_target_words(client, recording_mock):
    run_id = await _create_run(client)  # auto 选择类型、未传 target_words
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert run["config_snapshot"]["article_type"] == "project_recommendation"
    assert run["target_words"] == 1500
    assert run["config_snapshot"]["target_words"] == 1500
    assert run["config_snapshot"]["target_words_explicit"] is False
