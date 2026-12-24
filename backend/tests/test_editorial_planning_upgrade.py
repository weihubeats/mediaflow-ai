"""Editorial Planning Engine 升级回归测试。

覆盖：
- OpenIDEA 项目推荐真实素材：章节计划字段、整篇递进检查、作者分析四类边界、无重复介绍/提前结论/结尾复述；
- 重复章节合并与重规划；
- 提前泄露结论与结尾复述检测及规划修复；
- 写作后的章节内容增量检查与局部修改任务；
- 写作/修订 Prompt 注入章节计划、作者分析与局部修改任务。
"""

from __future__ import annotations

from mediaflow.evidence import ResearchStatus
from mediaflow.generation.context import StageInputView
from mediaflow.generation.planning_engine import (
    PLANNING_STRATEGIES,
    build_section_increment_report,
    evaluate_outline_progression,
    plan_outline_progressively,
    planning_strategy_for,
)
from mediaflow.generation.schemas import (
    ArticleOutline,
    ArticleType,
    DraftSection,
    EditorialBrief,
    OutlineSection,
    ResearchReport,
    TaskConfig,
)
from mediaflow.generation.stages.planning import OutlineGenerationStage
from tests.test_editorial_refactor import (
    OPENIDEA_MANUAL_TEXT,
    RecordingRuntime,
    _insert_openidea_source,
    _openidea_store,
)


def _section(
    section_id: str,
    index: int,
    role: str,
    title: str,
    question: str,
    message: str,
    *,
    evidence_ids: list[str] | None = None,
) -> OutlineSection:
    return OutlineSection(
        id=section_id,
        section_id=section_id,
        index=index,
        section_title=title,
        section_role=role,
        reader_question=question,
        key_message=message,
        core_message=message,
        section_goal=f"完成章节《{title}》的独立任务",
        reader_value=f"读完能判断：{question}",
        evidence_ids=evidence_ids or ["ev-0001"],
        author_analysis=f"作者分析：围绕《{title}》说明依据、代价、反例与适用边界，标明推断性质",
        must_include=[message],
        must_avoid=["重复前文结论"],
        previous_section_dependency="无" if index == 1 else f"承接上一章，继续回答：{question}",
        writing_direction=f"完成章节《{title}》的独立任务",
        estimated_words=300,
        expected_word_budget=300,
    )


def _brief() -> EditorialBrief:
    return EditorialBrief(
        target_reader="正在评估是否迁移 IDE 的开发者",
        reader_problem="不知道 OpenIDEA 是否值得尝试",
        reader_payoff="判断是否尝试并知道如何开始",
        core_message="OpenIDEA 以 Rust 重做 IDE 工作流，启动与内存数据亮眼但插件生态仍是预览",
        article_angle="从迁移成本与工作流兼容性评估 OpenIDEA",
        hook="从一个日常开发场景切入",
        key_points=[],
        evidence_mapping=[],
        caveats=["Benchmark 为项目方口径"],
        must_avoid=["性能口径审计"],
    )


async def test_openidea_project_recommendation_regression_planning_quality(
    client, app, scripted_provider
):
    from tests.test_generation_pipeline import wait_job

    source_id = await _insert_openidea_source(app)
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "source_ids": [source_id],
            "platform": "wechat",
            "article_type": "project_recommendation",
            "target_audience": "正在评估是否迁移 IDE 的开发者",
            "content_goal": "让读者判断 OpenIDEA 是否值得尝试，并知道如何快速体验",
            "target_words": 1500,
            "word_mode": "target",
            "tone": "专业克制",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")

    brief = job["artifacts"]["editorial_brief"]
    for field in (
        "known_facts",
        "project_claims",
        "author_analysis",
        "author_conclusion",
        "section_strategy",
    ):
        assert brief[field], field
    brief_analysis = "；".join(brief["author_analysis"])
    for phrase in (
        "这个设计解决了什么实际问题",
        "它为什么值得关注",
        "它的代价是什么",
        "它和现有方案真正的区别在哪里",
        "我会在什么情况下选择它",
    ):
        assert phrase in brief_analysis, phrase
    assert brief["author_conclusion"]
    assert brief["must_avoid"]

    outline = job["artifacts"]["outline_generation"]
    sections = outline["sections"]
    assert len(sections) == 7
    assert [section["section_role"] for section in sections] == [
        "pain_point",
        "positioning",
        "core_highlight",
        "data_comparison",
        "getting_started",
        "technical_explainer",
        "recommendation",
    ]
    for section in sections:
        for field in (
            "section_id",
            "section_title",
            "reader_question",
            "section_goal",
            "core_message",
            "reader_value",
            "evidence_ids",
            "author_analysis",
            "must_include",
            "must_avoid",
            "previous_section_dependency",
            "expected_word_budget",
        ):
            assert field in section, field
        assert section["section_id"] == section["id"]
        assert section["core_message"] == section["key_message"]
        assert section["expected_word_budget"] == section["estimated_words"]
        assert section["section_goal"]
        assert section["reader_value"]
        assert "作者分析" in section["author_analysis"]
        assert section["must_include"]
        assert section["must_avoid"]
        assert section["expected_word_budget"] >= 80
        assert section["evidence_ids"]
    assert sum(section["expected_word_budget"] for section in sections) == 1500
    assert sections[0]["previous_section_dependency"]
    assert sections[0]["reader_question"].endswith("？") or "?" in sections[0]["reader_question"]

    combined_analysis = "；".join(section["author_analysis"] for section in sections)
    for phrase in (
        "这个设计解决了什么实际问题",
        "它为什么值得关注",
        "它的代价是什么",
        "它和现有方案真正的区别在哪里",
        "我会在什么情况下选择它",
    ):
        assert phrase in combined_analysis, phrase
    messages = [section["core_message"] for section in sections]
    assert len(set(messages)) == len(messages)
    assert messages[-1] != messages[0]

    progression = outline["progression_report"]
    assert progression["passed"] is True, progression
    assert all(progression["checks"].values()), progression["checks"]
    issue_codes = {issue["code"] for issue in progression["issues"]}
    assert not {"duplicate_section_task", "duplicate_feature_intro", "premature_conclusion"} & issue_codes
    issues = progression["issues"]
    assert not any("结尾" in issue["message"] for issue in issues)
    assert progression["merged_section_ids"] == []

    drafting = job["artifacts"]["article_drafting"]
    increment = drafting["increment_report"]
    assert increment["sections"]
    assert len(increment["sections"]) == len(sections)
    for check in increment["sections"]:
        assert check["section_id"]
        assert check["status"] in {"sufficient", "low_increment", "duplicate"}
        assert "goal_alignment" in check
        assert "semantic_similarity" in check
        assert check["reason"]
    revision = job["artifacts"]["editorial_revision"]
    assert revision["increment_report"] is not None
    assert len(revision["task_results"]) == 7

    # Prompt 确实注入了规划策略、作者分析合同与章节增量/局部任务
    brief_prompts = scripted_provider.prompts.get("gen_editorial_brief", [])
    outline_prompts = scripted_provider.prompts.get("gen_outline_generation", [])
    drafting_prompts = scripted_provider.prompts.get("gen_article_drafting", [])
    revision_prompts = scripted_provider.prompts.get("gen_editorial_revision", [])
    assert brief_prompts and "作者分析合同" in brief_prompts[-1]
    assert outline_prompts and "文章类型章节规划策略" in outline_prompts[-1]
    assert drafting_prompts and "作者分析与事实边界合同" in drafting_prompts[-1]
    assert revision_prompts and "章节内容增量检查" in revision_prompts[-1]
    assert "章节局部修改任务" in revision_prompts[-1]


async def test_outline_planning_merges_duplicate_sections_and_reports():
    store = _openidea_store()
    runtime = RecordingRuntime(
        {
            "working_title": "OpenIDEA 是否值得尝试",
            "sections": [
                {
                    "section_title": "痛点开场",
                    "section_role": "pain_point",
                    "reader_question": "迁移 IDE 时最怕什么问题？",
                    "key_message": "现有 IDE 启动慢且占用内存高",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "提出真实痛点",
                    "estimated_words": 200,
                },
                {
                    "section_title": "项目定位",
                    "section_role": "positioning",
                    "reader_question": "OpenIDEA 的定位是什么？",
                    "key_message": "用 Rust 重做兼容 IntelliJ 工作流的 IDE",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "讲清定位",
                    "estimated_words": 200,
                },
                {
                    "section_title": "核心亮点",
                    "section_role": "core_highlight",
                    "reader_question": "核心亮点是什么？",
                    "key_message": "兼容 IntelliJ 快捷键和工作流，同时启动更快",
                    "evidence_ids": ["ev-0001", "ev-0002"],
                    "writing_direction": "讲亮点",
                    "estimated_words": 200,
                },
                {
                    "section_title": "重复亮点",
                    "section_role": "core_highlight",
                    "reader_question": "它到底有什么核心亮点？",
                    "key_message": "兼容 IntelliJ 快捷键和工作流，同时启动更快",
                    "evidence_ids": ["ev-0002"],
                    "writing_direction": "再次讲亮点",
                    "estimated_words": 200,
                },
                {
                    "section_title": "上手步骤",
                    "section_role": "getting_started",
                    "reader_question": "如何快速体验？",
                    "key_message": "通过 Homebrew 安装并打开一个项目",
                    "evidence_ids": ["ev-0004"],
                    "writing_direction": "讲安装步骤",
                    "estimated_words": 200,
                },
                {
                    "section_title": "推荐结论",
                    "section_role": "recommendation",
                    "reader_question": "什么情况下值得选择？",
                    "key_message": "适合重视启动速度和内存的 IntelliJ 用户，但需接受插件 API 预览限制",
                    "evidence_ids": ["ev-0003", "ev-0005"],
                    "writing_direction": "给出有条件的建议",
                    "estimated_words": 200,
                },
            ],
        }
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text=OPENIDEA_MANUAL_TEXT,
                article_type=ArticleType.PROJECT_RECOMMENDATION,
                target_words=1200,
                word_mode="target",
            ),
            "evidence_store": store,
            "research_report": ResearchReport(
                status=ResearchStatus.PARTIAL, article_type="project_recommendation"
            ),
            "editorial_brief": _brief(),
        }
    )
    outline = await OutlineGenerationStage().run(inputs, runtime)
    roles = [section.section_role for section in outline.sections]
    assert len(roles) == len(set(roles))
    assert "pain_point" in roles and "recommendation" in roles
    assert len(outline.sections) == 5
    assert sum(section.expected_word_budget for section in outline.sections) == 1200
    report = outline.progression_report
    assert report is not None
    assert report.merged_section_ids
    assert report.checks["no_duplicate_section_tasks"] is True
    assert report.checks["no_duplicate_feature_intro"] is True
    assert all(section.section_goal for section in outline.sections)
    assert all(section.author_analysis for section in outline.sections)
    assert all(section.reader_value for section in outline.sections)
    assert all(section.must_include for section in outline.sections)
    assert all(section.must_avoid for section in outline.sections)


def test_outline_progression_detects_premature_conclusion_and_repeated_ending():
    brief = _brief()
    sections = [
        _section("sec-1", 1, "pain_point", "痛点", "迁移 IDE 最怕什么？", "现有 IDE 启动慢且内存高"),
        _section("sec-2", 2, "recommendation", "过早推荐", "现在给出最终推荐？", "推荐结论：适合所有开发者"),
        _section("sec-3", 3, "positioning", "定位", "OpenIDEA 定位是什么？", "兼容 IntelliJ 工作流"),
        _section("sec-4", 4, "getting_started", "上手", "如何开始使用？", "Homebrew 安装并打开项目"),
        _section("sec-5", 5, "core_highlight", "结尾", "还有什么亮点？", "现有 IDE 启动慢且内存高"),
    ]
    outline = ArticleOutline(
        working_title="OpenIDEA 是否值得尝试",
        title="OpenIDEA 是否值得尝试",
        sections=sections,
        total_target_words=1500,
    )
    report = evaluate_outline_progression(
        outline,
        brief,
        ArticleType.PROJECT_RECOMMENDATION,
        known_evidence_ids={"ev-0001", "ev-0002", "ev-0003", "ev-0004", "ev-0005"},
    )
    assert report.passed is False
    assert report.checks["no_premature_conclusion"] is False
    assert report.checks["ending_adds_new_synthesis"] is False
    codes = {issue.code for issue in report.issues}
    assert "premature_conclusion" in codes
    assert "ending_repeats_opening" in codes

    repaired = plan_outline_progressively(
        outline,
        brief,
        ArticleType.PROJECT_RECOMMENDATION,
        known_evidence_ids={"ev-0001", "ev-0002", "ev-0003", "ev-0004", "ev-0005"},
    )
    final_roles = [section.section_role for section in repaired.sections]
    assert final_roles[-1] == "recommendation"
    assert repaired.sections[-1].core_message != repaired.sections[0].core_message
    assert repaired.progression_report is not None
    assert repaired.progression_report.passed is True, repaired.progression_report
    assert repaired.progression_report.replanned_section_ids


def test_section_increment_checks_facets_and_returns_local_revision_task():
    outline_sections = [
        _section("sec-1", 1, "pain_point", "痛点", "现有 IDE 有什么问题？", "启动慢且内存高", evidence_ids=["ev-0001"]),
        _section("sec-2", 2, "core_highlight", "重复亮点", "它有什么亮点？", "打开项目很快", evidence_ids=["ev-0001"]),
        _section(
            "sec-3",
            3,
            "technical_explainer",
            "技术解释",
            "为什么能更快？",
            "Rust 与模块实现支撑速度",
            evidence_ids=["ev-0002"],
        ),
    ]
    outline = ArticleOutline(
        working_title="OpenIDEA",
        title="OpenIDEA",
        sections=outline_sections,
        total_target_words=900,
    )
    repeated_content = (
        "OpenIDEA 使用 Rust 编写，项目方 Benchmark 显示打开项目耗时 0.9 秒。"
        "作者分析：这说明原生实现可能在启动链路上有成本优势，但测试口径需要核实。"
    )
    sections = [
        DraftSection(
            id="sec-1",
            index=1,
            title="痛点",
            section_role="pain_point",
            content=repeated_content,
            evidence_ids=["ev-0001"],
            core_message="启动慢且内存高",
            section_goal="回答问题：现有 IDE 有什么问题？",
            reader_value="读完能判断痛点是否真实",
        ),
        DraftSection(
            id="sec-2",
            index=2,
            title="重复亮点",
            section_role="core_highlight",
            content=repeated_content,
            evidence_ids=["ev-0001"],
            core_message="打开项目很快",
            section_goal="回答问题：它有什么亮点？",
            reader_value="读完能判断亮点",
        ),
        DraftSection(
            id="sec-3",
            index=3,
            title="技术解释",
            section_role="technical_explainer",
            content=(
                "源码 crates/ide-workspace/src/lib.rs 中的 create_workspace_core 负责创建工作区。"
                "作者分析：这说明工作区创建被抽成独立模块，代价是需要维护额外的边界与调用约定。"
            ),
            evidence_ids=["ev-0002"],
            core_message="Rust 与模块实现支撑速度",
            section_goal="回答问题：为什么能更快？",
            reader_value="读完能判断实现与速度的关系",
        ),
    ]
    report = build_section_increment_report(sections, outline)
    assert report.has_low_increment_sections is True
    by_id = {check.section_id: check for check in report.sections}
    assert by_id["sec-2"].status in {"duplicate", "low_increment"}
    assert by_id["sec-2"].has_increment is False
    assert "sec-1" in by_id["sec-2"].repeated_of
    assert by_id["sec-2"].local_revision_task is not None
    task = by_id["sec-2"].local_revision_task
    assert task.section_id == "sec-2"
    assert task.task_type == "local_section_revision"
    assert task.must_avoid
    assert task.instruction.startswith("只修改章节 sec-2")
    assert by_id["sec-3"].status == "sufficient"
    assert by_id["sec-3"].has_increment is True
    assert by_id["sec-3"].new_evidence_ids == ["ev-0002"]
    assert by_id["sec-3"].has_author_analysis is True
    assert report.local_revision_tasks
    assert all(item.section_id != "sec-3" for item in report.local_revision_tasks)


def test_article_type_planning_strategies_are_distinct():
    keys = [
        "project_recommendation",
        "project_introduction",
        "technical_tutorial",
        "deep_analysis",
        "news_commentary",
        "comparison",
        "summary",
    ]
    assert set(keys) == set(PLANNING_STRATEGIES)
    patterns = {planning_strategy_for(key)["progression_pattern"] for key in keys}
    assert len(patterns) == len(keys)
    assert "反方" in planning_strategy_for("deep_analysis")["progression_pattern"]
    assert "步骤" in planning_strategy_for("technical_tutorial")["progression_pattern"]
    assert "争议" in planning_strategy_for("news_commentary")["progression_pattern"]
    assert "选择" in planning_strategy_for("comparison")["progression_pattern"]
    rec_questions = "".join(planning_strategy_for("project_recommendation")["author_questions"])
    for phrase in (
        "这个设计解决了什么实际问题",
        "它为什么值得关注",
        "它的代价是什么",
        "它和现有方案真正的区别在哪里",
        "我会在什么情况下选择它",
    ):
        assert phrase in rec_questions, phrase
