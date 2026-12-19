"""技术文章策划与独立观点生成优化测试（OpenIDEA 项目素材回归）。

覆盖：EditorialBrief 校验与质量检查、章节职责字段与大纲质量分析、
全文重复检测（章节主题/语义/同一结论/段落增量/标题句式）、
管线新增 editorial_brief 阶段与质量报告输出。
"""

from __future__ import annotations

import json
import re

from mediaflow.pipeline.editorial import (
    BRIEF_FIELDS,
    SECTION_RESPONSIBILITY_FIELDS,
    analyze_outline_quality,
    brief_quality_checks,
    build_section_increment_report,
    detect_article_repetition,
    validate_editorial_brief,
)
from mediaflow.pipeline.stages import STAGE_FUNCTIONS, STAGE_LABELS, STAGE_SEQUENCE
from mediaflow.pipeline.validators import validate_outline
from tests.test_github_markdown_sections import OPENIDEA_README
from tests.test_pipeline import _wait_run_status

# ---------------------------------------------------------------------------
# OpenIDEA 回归夹具：EditorialBrief / 大纲 / 正文
# ---------------------------------------------------------------------------

OPENIDEA_FACTS = [
    {
        "fact_id": "fact-1",
        "fact_text": "在 100 个节点的测试集上，查询延迟低于 80ms",
        "fact_type": "numeric",
        "source_ref": "性能指标",
    },
    {
        "fact_id": "fact-2",
        "fact_text": "多模态检索：同时搜索文本、图片与音频",
        "fact_type": "claim",
        "source_ref": "核心功能",
    },
    {
        "fact_id": "fact-3",
        "fact_text": "系统由采集层、索引层与服务层组成",
        "fact_type": "claim",
        "source_ref": "架构设计",
    },
]


def _openidea_brief() -> dict:
    return {
        "core_question": "OpenIDEA 的 80ms 查询延迟在真实团队场景下可信吗？",
        "target_reader": "正在为团队挑选知识库工具的平台工程师",
        "reader_pain": "演示数据看起来很快，但不确定自己的资料规模下是否还能保持延迟",
        "central_thesis": (
            "OpenIDEA 的 80ms 延迟承诺只在 100 个节点测试集成立，"
            "真正的风险在索引层扩展与实时协作之间的取舍"
        ),
        "key_evidence": [
            "查询延迟低于 80ms（100 个节点测试集）",
            "多模态检索同时搜索文本、图片与音频",
            "系统由采集层、索引层与服务层组成",
        ],
        "competing_view": (
            "另一种看法是：如果团队资料规模远小于 100 个节点，这些架构收益并不明显，"
            "直接用现成笔记工具成本更低"
        ),
        "author_insight": (
            "从现有实现来看，采集层、索引层与服务层的拆分决定了扩展方式；"
            "如果协作编辑的实时同步走同一索引，延迟会随并发上升，因此 80ms 必须标注测试条件"
        ),
        "article_angle": "延迟数据可信度分析：拆解测试条件、索引层代价与适用边界",
        "excluded_topics": [
            "Sponsors 与商业服务推广",
            "安装步骤 pip install openidea",
            "社区与 Discord 入口",
            "Badges 徽章",
        ],
        "article_value": "读者能判断 OpenIDEA 的延迟承诺是否适用于自己的资料规模，并知道要核对哪些测试条件",
    }


def _openidea_outline() -> dict:
    return {
        "sections": [
            {
                "section_id": "section-1",
                "title": "80ms 延迟承诺可信吗",
                "purpose": "提出核心问题与判断标准",
                "key_points": ["查询延迟低于 80ms", "100 个节点的测试集"],
                "fact_ids": ["fact-1"],
                "source_references": ["性能指标"],
                "estimated_length": 450,
                "section_purpose": "把 80ms 这个数字还原成可验证的测试条件",
                "main_question": "80ms 延迟是在什么测试条件下测得的，能说明什么",
                "key_claims": ["80ms 只在 100 个节点测试集成立，不能直接外推到真实团队"],
                "required_evidence": ["在 100 个节点的测试集上，查询延迟低于 80ms"],
                "new_information": "给出判断延迟数据可信度的三个测试条件",
                "previous_section_dependency": "无，开篇提出核心问题",
                "avoid_repeating": ["后续章节不重复延迟数字本身"],
                "author_analysis": "说明单点延迟指标与团队真实负载之间的差距",
            },
            {
                "section_id": "section-2",
                "title": "索引层的代价",
                "purpose": "拆解架构取舍",
                "key_points": ["采集层", "索引层", "服务层"],
                "fact_ids": ["fact-3"],
                "source_references": ["架构设计"],
                "estimated_length": 550,
                "section_purpose": "解释三层架构在扩展时的瓶颈位置",
                "main_question": "采集层、索引层与服务层的拆分在扩展时会先卡在哪里",
                "key_claims": ["索引层是延迟随规模上升的主要瓶颈"],
                "required_evidence": ["系统由采集层、索引层与服务层组成"],
                "new_information": "指出索引层向量化的成本与扩展边界",
                "previous_section_dependency": "基于第一章的测试条件分析瓶颈",
                "avoid_repeating": ["不重复 80ms 数字与测试条件"],
                "author_analysis": "判断三层拆分带来的运维复杂度与收益",
            },
            {
                "section_id": "section-3",
                "title": "多模态检索的边界",
                "purpose": "分析多模态能力",
                "key_points": ["同时搜索文本、图片与音频"],
                "fact_ids": ["fact-2"],
                "source_references": ["核心功能"],
                "estimated_length": 550,
                "section_purpose": "分析多模态检索对索引与延迟的额外要求",
                "main_question": "同时搜索文本、图片与音频会怎样影响索引成本与延迟",
                "key_claims": ["多模态检索扩大了索引体积，是延迟承诺的隐性成本"],
                "required_evidence": ["多模态检索：同时搜索文本、图片与音频"],
                "new_information": "给出多模态索引的成本结构",
                "previous_section_dependency": "承接第二章的索引层瓶颈分析",
                "avoid_repeating": ["不重复三层架构职责与延迟数字"],
                "author_analysis": "判断多模态检索在什么资料结构下收益最大",
            },
            {
                "section_id": "section-4",
                "title": "什么场景不该选 OpenIDEA",
                "purpose": "给出适用边界",
                "key_points": ["团队资料规模", "协作实时性"],
                "fact_ids": [],
                "source_references": ["性能指标"],
                "estimated_length": 450,
                "section_purpose": "给出不适用场景与上线前检查项",
                "main_question": "哪些团队现在不适合采用 OpenIDEA",
                "key_claims": ["资料规模小或只需要轻量笔记的团队引入成本高于收益"],
                "required_evidence": ["在 100 个节点的测试集上，查询延迟低于 80ms"],
                "new_information": "给出上线前需要核对的三项检查",
                "previous_section_dependency": "收束前三章分析，不再引入新事实",
                "avoid_repeating": ["不重复前文论据，只给判断清单"],
                "author_analysis": "把前面的取舍翻译成读者可执行的决策依据",
            },
        ]
    }


def _clean_openidea_article() -> str:
    return (
        "### 80ms 延迟承诺可信吗\n\n"
        "OpenIDEA 的性能指标写着在 100 个节点的测试集上查询延迟低于 80ms。"
        "这个数字只描述了特定规模下的表现，要判断它是否适用于真实团队，需要先核对测试集规模、"
        "查询类型与并发条件。把单点延迟当成通用承诺，容易在资料量上升后出现预期落差。\n\n"
        "### 索引层的代价\n\n"
        "系统由采集层、索引层与服务层组成，索引层负责向量化。"
        "当资料规模扩大时，索引构建与更新会先成为瓶颈，延迟也会随向量数量上升。"
        "三层拆分的收益是职责清晰，代价是运维链路更长，需要单独监控索引任务。\n\n"
        "### 多模态检索的边界\n\n"
        "多模态检索可以同时搜索文本、图片与音频，这扩大了索引体积，也提高了存储与计算成本。"
        "如果团队资料以纯文本为主，多模态索引带来的额外开销可能大于收益；"
        "只有当图片与音频本身就是主要知识载体时，这项能力才值得付出成本。\n\n"
        "### 什么场景不该选 OpenIDEA\n\n"
        "资料规模远小于 100 个节点、只需要轻量笔记的团队，引入三层架构的维护成本高于收益。"
        "上线前应核对三项：自己的查询类型是否与测试集一致、索引更新频率是否可接受、"
        "以及协作实时性是否会与索引任务争抢资源。"
    )


# ---------------------------------------------------------------------------
# EditorialBrief 校验与质量检查
# ---------------------------------------------------------------------------


def test_validate_editorial_brief_normalizes_all_fields():
    brief = validate_editorial_brief(_openidea_brief())
    assert set(BRIEF_FIELDS) <= set(brief)
    assert brief["primary_question"] == brief["core_question"]
    assert isinstance(brief["key_evidence"], list) and brief["key_evidence"]
    assert isinstance(brief["excluded_topics"], list)
    assert brief["article_value"]


def test_validate_editorial_brief_rejects_missing_required_fields():
    data = _openidea_brief()
    data["core_question"] = ""
    data["author_insight"] = ""
    try:
        validate_editorial_brief(data)
    except ValueError as exc:
        message = str(exc)
        assert "core_question" in message
        assert "author_insight" in message
    else:  # pragma: no cover
        raise AssertionError("缺少必填字段必须报错")


def test_brief_quality_checks_flags_readme_thesis_and_wrapped_insight():
    brief = _openidea_brief()
    brief["central_thesis"] = "OpenIDEA 是一个开源的多模态知识库项目，主要功能是知识检索"
    brief["author_insight"] = "我认为它很好用"
    quality = brief_quality_checks(brief, OPENIDEA_FACTS, OPENIDEA_README)
    assert quality["ok"] is False
    assert quality["readme_like"] is True
    assert quality["insight_ok"] is False
    assert any("README" in w for w in quality["warnings"])
    assert any("author_insight" in w for w in quality["warnings"])


def test_brief_quality_checks_flags_multi_question_and_unmatched_evidence():
    brief = _openidea_brief()
    brief["core_question"] = "OpenIDEA 是什么？它的延迟可信吗？"
    brief["key_evidence"] = ["支持 Kubernetes 一键部署"]
    brief["excluded_topics"] = []
    brief["competing_view"] = ""
    quality = brief_quality_checks(brief, OPENIDEA_FACTS, OPENIDEA_README)
    assert quality["single_focus"] is False
    assert quality["unmatched_evidence"] == ["支持 Kubernetes 一键部署"]
    assert any("多个问题" in w for w in quality["warnings"])
    assert any("excluded_topics" in w for w in quality["warnings"])
    assert any("competing_view" in w for w in quality["warnings"])
    assert any("找不到依据" in w for w in quality["warnings"])


def test_brief_quality_checks_accepts_openidea_brief():
    quality = brief_quality_checks(_openidea_brief(), OPENIDEA_FACTS, OPENIDEA_README)
    assert quality["ok"] is True, quality["warnings"]
    assert quality["readme_like"] is False
    assert quality["insight_ok"] is True
    assert quality["single_focus"] is True
    assert quality["evidence_matched"] == 3
    assert quality["excluded_topics_count"] == 4


# ---------------------------------------------------------------------------
# 章节职责字段与大纲质量分析
# ---------------------------------------------------------------------------


def test_validate_outline_keeps_responsibility_fields_and_does_not_pad():
    outline = validate_outline(_openidea_outline(), target_words=2000)
    sections = outline["sections"]
    for section in sections:
        for field in SECTION_RESPONSIBILITY_FIELDS:
            assert field in section, field
        assert section["section_purpose"] == section["purpose"]
    # 目标字数 5000 而估算仅 2000：不强制扩写凑字数，只给出 drift_warning
    padded = validate_outline(_openidea_outline(), target_words=5000)
    assert padded["estimated_total"] == 2000
    assert padded["drift_warning"]
    assert "不强制扩写" in padded["drift_warning"]


def test_outline_quality_accepts_distinct_responsibilities():
    quality = analyze_outline_quality(
        _openidea_outline()["sections"], _openidea_brief(), OPENIDEA_FACTS, OPENIDEA_README
    )
    assert quality["ok"] is True, quality["issues"]
    assert quality["duplicate_pairs"] == []
    assert quality["readme_paraphrase"] is False
    assert quality["off_brief"] is False
    assert quality["missing_fields"] == []
    assert quality["unique_responsibilities"] == 4


def test_outline_quality_detects_duplicate_responsibility_and_no_gain():
    outline = _openidea_outline()
    sections = outline["sections"]
    sections[1]["title"] = "80ms 延迟承诺可信吗（续）"
    sections[1]["main_question"] = sections[0]["main_question"]
    sections[1]["section_purpose"] = sections[0]["section_purpose"]
    sections[1]["key_claims"] = list(sections[0]["key_claims"])
    quality = analyze_outline_quality(sections, _openidea_brief(), OPENIDEA_FACTS, OPENIDEA_README)
    assert quality["ok"] is False
    kinds = {pair["kind"] for pair in quality["duplicate_pairs"]}
    assert "responsibility_duplicate" in kinds
    assert "no_information_gain" in kinds
    assert any("职责/主题重复" in issue for issue in quality["issues"])
    assert any("没有新增信息" in issue for issue in quality["issues"])
    assert quality["unique_responsibilities"] < 4


def test_outline_quality_detects_readme_directory_paraphrase():
    readme_titles = ["✨ 核心功能", "架构设计", "Demo 演示", "安装说明"]
    sections = []
    for index, title in enumerate(readme_titles, start=1):
        sections.append(
            {
                "section_id": f"section-{index}",
                "title": title,
                "section_purpose": f"介绍 {title}",
                "main_question": f"{title} 包含什么",
                "key_claims": [f"{title} 的功能列表"],
                "required_evidence": ["README"],
                "new_information": f"列出 {title}",
                "previous_section_dependency": "无",
                "avoid_repeating": [],
                "author_analysis": f"说明 {title}",
                "key_points": [title],
                "estimated_length": 500,
            }
        )
    quality = analyze_outline_quality(sections, _openidea_brief(), OPENIDEA_FACTS, OPENIDEA_README)
    assert quality["readme_paraphrase"] is True
    assert any("README 目录" in issue for issue in quality["issues"])
    assert len(quality["readme_matched"]) >= 2


def test_outline_quality_detects_title_pattern_repetition_and_off_brief():
    sections = [
        {
            "section_id": "section-1",
            "title": "为什么 OpenIDEA 值得关注",
            "section_purpose": "提出问题",
            "main_question": "问题一",
            "key_claims": ["结论一"],
            "required_evidence": ["证据一"],
            "new_information": "信息一",
            "previous_section_dependency": "无",
            "avoid_repeating": [],
            "author_analysis": "分析一",
            "key_points": [],
            "estimated_length": 500,
        },
        {
            "section_id": "section-2",
            "title": "为什么延迟指标不可信",
            "section_purpose": "拆解数据",
            "main_question": "问题二",
            "key_claims": ["结论二"],
            "required_evidence": ["证据二"],
            "new_information": "信息二",
            "previous_section_dependency": "问题一",
            "avoid_repeating": [],
            "author_analysis": "分析二",
            "key_points": [],
            "estimated_length": 500,
        },
    ]
    unrelated_brief = {
        "core_question": "Rust 异步运行时的调度开销如何影响尾部延迟？",
        "central_thesis": "调度器实现决定了高并发下的尾部延迟表现",
        "article_angle": "运行时调度机制分析",
        "author_insight": "从现有调度器实现来看，任务窃取策略会改变尾部延迟",
    }
    quality = analyze_outline_quality(sections, unrelated_brief, [], "")
    assert quality["title_pattern_repeats"]
    assert quality["title_pattern_repeats"][0]["pattern"] == "为什么式"
    assert quality["off_brief"] is True
    assert any("偏离主线" in issue for issue in quality["issues"])


# ---------------------------------------------------------------------------
# 全文重复检测
# ---------------------------------------------------------------------------


def test_repetition_detection_passes_clean_openidea_article():
    report = detect_article_repetition(
        _clean_openidea_article(),
        sections=_openidea_outline()["sections"],
        brief=_openidea_brief(),
    )
    assert report["ok"] is True, report["issues"]
    assert report["metrics"]["section_topic_duplicates"] == 0
    assert report["metrics"]["repeated_conclusions"] == 0
    assert report["metrics"]["low_increment_paragraphs"] == 0


def test_repetition_detection_finds_semantic_and_conclusion_duplicates():
    article = (
        "### 延迟承诺\n\n"
        "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，这个数字不能直接外推到真实团队。"
        "选择知识库工具时需要先核对测试条件与资料规模。\n\n"
        "### 测试条件\n\n"
        "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，这个数字不能直接外推到真实团队。"
        "选择知识库工具时需要先核对测试条件与资料规模。\n\n"
        "### 选型建议\n\n"
        "资料规模小的团队不必引入三层架构，维护成本会高于收益。"
    )
    report = detect_article_repetition(article)
    assert report["ok"] is False
    assert report["metrics"]["section_topic_duplicates"] >= 1
    assert report["metrics"]["repeated_conclusions"] >= 1
    assert report["repeated_conclusions"][0]["count"] >= 2
    assert any("同一结论重复出现" in issue for issue in report["issues"])
    assert any("章节主题重复" in issue for issue in report["issues"])


def test_repetition_detection_finds_low_increment_paragraphs_and_title_patterns():
    article = (
        "### 为什么先看延迟\n\n"
        "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，这个指标只覆盖特定规模。\n\n"
        "### 为什么再看索引\n\n"
        "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，这个指标只覆盖特定规模。\n\n"
        "索引层负责向量化，资料量上升后构建任务会先成为瓶颈，需要单独监控索引队列。\n\n"
        "### 为什么最后看边界\n\n"
        "资料规模小的团队不必引入三层架构，维护成本会高于收益。\n"
    )
    report = detect_article_repetition(article)
    assert report["metrics"]["low_increment_paragraphs"] >= 1
    assert report["title_pattern_repeats"]
    assert report["title_pattern_repeats"][0]["pattern"] == "为什么式"
    assert any("缺少信息增量" in issue for issue in report["issues"])
    assert any("标题句式重复" in issue for issue in report["issues"])


# ---------------------------------------------------------------------------
# 管线集成：OpenIDEA 素材回归
# ---------------------------------------------------------------------------


def _install_openidea_hooks(scripted_provider, *, outline_payload: dict | None = None) -> None:
    def facts_hook(prompt: str) -> str:
        return json.dumps(
            {"facts": OPENIDEA_FACTS, "commands": [], "code_snippets": [], "numbers": ["80ms", "100"]},
            ensure_ascii=False,
        )

    def brief_hook(prompt: str) -> str:
        return json.dumps(_openidea_brief(), ensure_ascii=False)

    outline_data = outline_payload or _openidea_outline()

    def outline_hook(prompt: str) -> str:
        return json.dumps(outline_data, ensure_ascii=False)

    def writing_hook(prompt: str) -> str:
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        title = match.group(3).strip() if match else "章节"
        bodies = {
            "80ms 延迟承诺可信吗": (
                "OpenIDEA 的性能指标写着在 100 个节点的测试集上查询延迟低于 80ms。"
                "这个数字只描述了特定规模下的表现，要判断它是否适用于真实团队，"
                "需要先核对测试集规模、查询类型与并发条件。"
            ),
            "索引层的代价": (
                "系统由采集层、索引层与服务层组成，索引层负责向量化。"
                "当资料规模扩大时，索引构建与更新会先成为瓶颈，延迟也会随向量数量上升。"
                "三层拆分的收益是职责清晰，代价是运维链路更长。"
            ),
            "多模态检索的边界": (
                "多模态检索可以同时搜索文本、图片与音频，这扩大了索引体积，也提高了存储与计算成本。"
                "如果团队资料以纯文本为主，多模态索引带来的额外开销可能大于收益。"
            ),
            "什么场景不该选 OpenIDEA": (
                "资料规模远小于 100 个节点、只需要轻量笔记的团队，引入三层架构的维护成本高于收益。"
                "上线前应核对查询类型是否与测试集一致、索引更新频率是否可接受。"
            ),
        }
        return f"### {title}\n\n{bodies.get(title, '本节给出独立分析。')}"

    scripted_provider.hooks["fact_extraction"] = facts_hook
    scripted_provider.hooks["editorial_brief"] = brief_hook
    scripted_provider.hooks["outline"] = outline_hook
    scripted_provider.hooks["writing"] = writing_hook


def test_stage_registry_includes_editorial_brief_between_angle_and_outline():
    assert "editorial_brief" in STAGE_SEQUENCE
    assert STAGE_SEQUENCE.index("angle_selection") < STAGE_SEQUENCE.index(
        "editorial_brief"
    ) < STAGE_SEQUENCE.index("outline")
    assert "editorial_brief" in STAGE_FUNCTIONS
    assert STAGE_LABELS["editorial_brief"] == "生成文章策划"


async def test_openidea_pipeline_generates_brief_outline_and_quality_report(
    client, scripted_provider
):
    _install_openidea_hooks(scripted_provider)
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": OPENIDEA_README,
            "manual_title": "OpenIDEA",
            "target_words": 2000,
        },
    )
    assert resp.status_code == 200
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert "editorial_brief" in run["completed_stages"]

    # 1) EditorialBrief：10 个字段 + 质量检查通过
    brief = run["stage_outputs"]["editorial_brief"]
    for field in BRIEF_FIELDS:
        assert field in brief, field
    assert brief["core_question"] == _openidea_brief()["core_question"]
    assert brief["quality"]["ok"] is True, brief["quality"]["warnings"]
    assert brief["quality"]["readme_like"] is False
    assert brief["quality"]["single_focus"] is True
    assert brief["quality"]["evidence_matched"] >= 1
    assert brief["quality"]["excluded_topics_count"] >= 1

    # 2) 大纲审查：确定性质量检查通过且无职责重复/README 翻译
    review = run["stage_outputs"]["outline_review"]
    assert review["ok"] is True
    quality = review["outline_quality"]
    assert quality["ok"] is True, quality["issues"]
    assert quality["duplicate_pairs"] == []
    assert quality["readme_paraphrase"] is False
    assert quality["off_brief"] is False
    assert quality["unique_responsibilities"] == 4
    outline_sections = run["stage_outputs"]["outline"]["sections"]
    for section in outline_sections:
        for field in SECTION_RESPONSIBILITY_FIELDS:
            assert field in section, field

    # 3) 写作 Prompt 注入 EditorialBrief 与章节职责
    writing_prompts = scripted_provider.prompts.get("writing", [])
    assert len(writing_prompts) == 4
    first_prompt = writing_prompts[0]
    assert "文章策划报告 EditorialBrief" in first_prompt
    assert "本章职责" in first_prompt
    assert "把 80ms 这个数字还原成可验证的测试条件" in first_prompt
    assert "给出判断延迟数据可信度的三个测试条件" in first_prompt
    # 后续章节的 prompt 带上已写章节标题，防重复
    assert "已写章节标题" in writing_prompts[1]
    assert "80ms 延迟承诺可信吗" in writing_prompts[1]

    # 4) 质量报告：最终校验携带 EditorialBrief 与重复检测结果
    final = run["stage_outputs"]["final_validation"]
    assert final["editorial_brief"]["core_question"] == _openidea_brief()["core_question"]
    repetition = final["repetition_report"]
    assert repetition["ok"] is True, repetition["issues"]
    assert final["checks"]["repetition"]["ok"] is True
    assert final["checks"]["repetition"]["metrics"]["section_topic_duplicates"] == 0
    assert final["checks"]["repetition"]["metrics"]["repeated_conclusions"] == 0
    quality_review = run["stage_outputs"]["quality_review"]
    assert quality_review["repetition_report"]["ok"] is True


async def test_openidea_pipeline_flags_readme_paraphrase_outline(
    client, scripted_provider
):
    """大纲照搬 README 目录 → 确定性检查识别并触发按审查意见重写。"""
    bad_outline = {
        "sections": [
            {
                "section_id": f"section-{index}",
                "title": title,
                "section_purpose": f"介绍 {title}",
                "main_question": f"{title} 包含什么",
                "key_claims": [f"{title} 的功能列表"],
                "required_evidence": ["README"],
                "new_information": f"列出 {title}",
                "previous_section_dependency": "无",
                "avoid_repeating": [],
                "author_analysis": f"说明 {title}",
                "key_points": [title],
                "source_references": ["README"],
                "estimated_length": 500,
            }
            for index, title in enumerate(
                ["✨ 核心功能", "架构设计", "Demo 演示", "安装说明"], start=1
            )
        ]
    }
    _install_openidea_hooks(scripted_provider, outline_payload=bad_outline)
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": OPENIDEA_README,
            "manual_title": "OpenIDEA",
            "target_words": 2000,
        },
    )
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")
    review = run["stage_outputs"]["outline_review"]
    assert review["outline_quality"]["readme_paraphrase"] is True
    assert any("README 目录" in issue for issue in review["issues"])
    assert review["revised"] is True
    assert review["auto_revised"] is True
    warnings = run["stage_outputs"].get("_warnings") or []
    assert any("已按审查意见自动重写大纲" in w for w in warnings)


async def test_pipeline_reports_repeated_conclusions_in_quality_report(
    client, scripted_provider
):
    _install_openidea_hooks(scripted_provider)
    repeated = (
        "### {title}\n\n"
        "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，这个数字不能直接外推到真实团队。"
    )
    scripted_provider.hooks["writing"] = lambda prompt: repeated.format(
        title=(re.search(r"正在写：第 \d+/\d+ 章 —— (.+)", prompt) or [None, "章节"])[1].strip()
    )
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": OPENIDEA_README,
            "manual_title": "OpenIDEA",
            "target_words": 2000,
        },
    )
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")
    final = run["stage_outputs"]["final_validation"]
    repetition = final["repetition_report"]
    assert repetition["ok"] is False
    assert repetition["repeated_conclusions"]
    assert repetition["repeated_conclusions"][0]["count"] >= 2
    assert final["checks"]["repetition"]["issues_count"] >= 1
    warnings = run["stage_outputs"].get("_warnings") or []
    assert any("重复检测" in w or "最终校验：同一结论重复出现" in w for w in warnings)


# ---------------------------------------------------------------------------
# 章节信息增量报告：独立核心问题 / 新增事实·证据·分析 / 重复结论 / 逻辑跳跃
# ---------------------------------------------------------------------------


def test_section_increment_report_passes_clean_openidea_article():
    report = build_section_increment_report(
        _clean_openidea_article(),
        sections=_openidea_outline()["sections"],
        brief=_openidea_brief(),
        facts=OPENIDEA_FACTS,
        claims=[],
    )
    assert report["ok"] is True, report["issues"]
    assert report["metrics"]["repeated_conclusions"] == 0
    assert report["metrics"]["logic_jumps"] == 0
    assert report["metrics"]["merge_delete"] == 0
    # 每章都有独立核心问题
    assert all(sec["has_core_question"] for sec in report["sections"])
    # 前 3 章各引入一个事实/证据；最后一章不再引入新事实，但仍有新增分析
    assert [sec["new_facts"] for sec in report["sections"]] == [1, 1, 1, 0]
    assert [sec["new_evidence"] for sec in report["sections"]] == [1, 1, 1, 0]
    assert report["sections"][3]["new_analysis"] >= 1
    assert report["metrics"]["total_new_facts"] == 3
    assert report["metrics"]["total_new_evidence"] == 3


def test_section_increment_report_finds_repeated_conclusions_and_merge_delete():
    article = "\n\n".join(
        f"### {title}\n\n"
        "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，这个数字不能直接外推到真实团队。"
        for title in [
            "80ms 延迟承诺可信吗",
            "索引层的代价",
            "多模态检索的边界",
            "什么场景不该选 OpenIDEA",
        ]
    )
    report = build_section_increment_report(
        article,
        sections=_openidea_outline()["sections"],
        brief=_openidea_brief(),
        facts=OPENIDEA_FACTS,
        claims=[],
    )
    assert report["ok"] is False
    assert report["metrics"]["repeated_conclusions"] >= 2
    assert report["repeated_conclusions"][0]["source_section"] == "80ms 延迟承诺可信吗"
    # 重复且无增量的章节被建议删除
    delete_ids = [item["section_id"] for item in report["merge_delete"] if item["action"] == "delete"]
    assert "section-2" in delete_ids
    assert any("重复表达前文结论" in issue for issue in report["issues"])


def test_section_increment_report_detects_logic_jump_common_knowledge_to_measured():
    article = (
        "### 性能\n\n"
        "通常来说 Rust 比 Python 更快，本项目实测性能提升 40%。"
    )
    report = build_section_increment_report(article, sections=[], brief=None, facts=[], claims=[])
    assert report["metrics"]["logic_jumps"] >= 1
    assert report["logic_jumps"][0]["text"]
    assert any("技术常识" in issue for issue in report["issues"])


def test_section_increment_report_detects_fixed_expression_overuse():
    article = (
        "### A\n\n我的判断是这是对的。\n\n"
        "### B\n\n我的判断是这也有道理。\n\n"
        "### C\n\n我的判断是总之如此。"
    )
    report = build_section_increment_report(article, sections=[], brief=None, facts=[], claims=[])
    overuse = {item["expression"] for item in report["fixed_expression_overuse"]}
    assert "我的判断是" in overuse
    assert any("固定表达" in issue for issue in report["issues"])


def test_section_increment_report_detects_repeated_section_endings():
    article = (
        "### A\n\n先说明一个事实，这是基础。总的来说，需要权衡。\n\n"
        "### B\n\n再说另一个事实，这是补充。总的来说，需要权衡。"
    )
    report = build_section_increment_report(article, sections=[], brief=None, facts=[], claims=[])
    assert report["metrics"]["repeated_endings"] >= 1
    assert any("总结" in issue or "过渡" in issue for issue in report["issues"])


def test_section_increment_report_flags_missing_core_question_and_no_increment():
    article = (
        "### 背景\n\n这一段只是泛泛介绍项目背景，没有给出可验证的结论。\n\n"
        "### 重复\n\n这一段只是泛泛介绍项目背景，没有给出可验证的结论。"
    )
    report = build_section_increment_report(
        article,
        sections=[
            {"section_id": "s1", "title": "背景", "main_question": "", "key_claims": [], "author_analysis": ""},
            {"section_id": "s2", "title": "重复", "main_question": "", "key_claims": [], "author_analysis": ""},
        ],
        brief=None,
        facts=[],
        claims=[],
    )
    assert report["metrics"]["no_core_question"] >= 1
    assert report["metrics"]["repeated_conclusions"] >= 1
    assert report["merge_delete"]


def test_section_increment_report_records_missing_evidence_conclusions():
    # 关键结论落到正文但没有事实支撑 → 报告为「缺少证据的核心结论」
    article = (
        "### 索引层的代价\n\n"
        "系统由采集层、索引层与服务层组成，索引层是延迟随规模上升的主要瓶颈。"
    )
    report = build_section_increment_report(
        article,
        sections=[
            {
                "section_id": "s1",
                "title": "索引层的代价",
                "main_question": "索引层会先卡在哪里",
                "key_claims": ["索引层是延迟随规模上升的主要瓶颈"],
                "author_analysis": "判断扩展瓶颈",
            }
        ],
        brief=None,
        facts=[OPENIDEA_FACTS[2]],
        claims=[],
    )
    assert any(
        "索引层是延迟随规模上升的主要瓶颈" in item["conclusion"]
        for item in report["missing_evidence_conclusions"]
    )


async def test_pipeline_increment_report_flags_repeated_conclusions(
    client, scripted_provider
):
    """OpenIDEA 回归：章节信息增量报告进入质检与最终校验，并发现重复结论。"""
    _install_openidea_hooks(scripted_provider)

    def repeated_writing(prompt: str) -> str:
        title = (re.search(r"正在写：第 \d+/\d+ 章 —— (.+)", prompt) or [None, "章节"])[1].strip()
        return (
            f"### {title}\n\n"
            "OpenIDEA 在 100 个节点的测试集上查询延迟低于 80ms，这个数字不能直接外推到真实团队。"
        )

    scripted_provider.hooks["writing"] = repeated_writing
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": OPENIDEA_README,
            "manual_title": "OpenIDEA",
            "target_words": 2000,
        },
    )
    run = await _wait_run_status(client, resp.json()["run"]["id"], timeout=30.0)
    assert run["status"] == "SUCCESS", run.get("error_message")

    # 质检阶段：信息增量报告进入输出并发现重复结论
    review = run["stage_outputs"]["quality_review"]
    assert "increment_report" in review
    assert review["increment_report"]["ok"] is False
    assert review["increment_report"]["metrics"]["repeated_conclusions"] >= 2

    # 最终校验：增量报告与指标进入 checks，问题以 warning 呈现
    final = run["stage_outputs"]["final_validation"]
    assert "increment_report" in final
    assert final["checks"]["increment"]["metrics"]["repeated_conclusions"] >= 2
    assert final["checks"]["increment"]["ok"] is False
    assert any("章节信息增量" in warning for warning in final["warnings"])


def test_section_increment_report_detects_same_fact_reexplained_across_sections():
    # 同一事实（80ms/100 节点）在多个章节被重新解释
    article = (
        "### 延迟\n\n在 100 个节点的测试集上，查询延迟低于 80ms。\n\n"
        "### 规模\n\n当节点数达到 100 时，查询延迟仍然低于 80 毫秒。"
    )
    report = build_section_increment_report(
        article,
        sections=[
            {"section_id": "s1", "title": "延迟", "main_question": "延迟是多少", "key_claims": [], "author_analysis": ""},
            {"section_id": "s2", "title": "规模", "main_question": "规模如何影响延迟", "key_claims": [], "author_analysis": ""},
        ],
        brief=None,
        facts=[OPENIDEA_FACTS[0]],
        claims=[],
    )
    assert report["metrics"]["repeated_facts"] >= 1
    assert any("重复解释" in warning for warning in report["warnings"])
