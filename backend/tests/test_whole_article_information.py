"""任务 5：全文信息分配、章节增量检查、全文重组审查与真实文章回归样本。"""

from __future__ import annotations

import asyncio

from mediaflow.generation.context import StageInputView
from mediaflow.generation.editorial_engine import build_duplicate_viewpoint_report
from mediaflow.generation.information_allocation import (
    build_information_allocation,
    check_section_information_increment,
    detect_information_allocation_violations,
    render_increment_reminder,
)
from mediaflow.generation.schemas import (
    ArticleOutline,
    AuthorProfile,
    DraftSections,
    EditorialBrief,
    OutlineSection,
    QualityReport,
    ResearchReport,
    RevisionReport,
    TaskConfig,
)
from mediaflow.generation.stages.writing import ArticleDraftingStage
from mediaflow.generation.whole_article_review import (
    analyze_structure_patterns,
    build_whole_article_review,
)
from mediaflow.quality.deterministic import analyze_structure_quality, check_factual_rules
from tests.test_quality_engine_publishing import QualityRuntime, _brief, _fixture_store, _load_fixture

# ---- 真实文章回归样本（仅用于测试 fixture，生产代码不含任何项目名） ----

SAMPLES: dict[str, dict[str, object]] = {
    "TypeChat": {
        "angle": "用类型约束把自然语言变成结构化输出",
        "sections": [
            ("它解决什么问题", "自然语言输出难以直接接入程序"),
            ("类型定义如何形成约束", "用目标类型描述期望输出结构"),
            ("响应校验与失败修复", "模型输出不符合类型时给出可读反馈"),
            ("是否值得使用", "已有类型体系的项目更值得尝试"),
        ],
        "before": (
            "## 它解决什么问题\n\n"
            "首先，TypeChat 的价值在于让自然语言输出变得可用。其次，它降低了结构化输出的门槛。"
            "最后，这意味着开发者可以少写解析代码。\n\n"
            "## 类型定义如何形成约束\n\n"
            "首先，TypeChat 的价值在于让自然语言输出变得可用。其次，类型定义提供了约束。"
            "最后，这意味着开发者可以少写解析代码。\n\n"
            "## 响应校验与失败修复\n\n"
            "首先，类型定义提供了约束。其次，校验失败时会给出反馈。最后，总的来说，值得关注。\n\n"
            "## 是否值得使用\n\n"
            "总而言之，TypeChat 是一个值得关注的项目，未来会有更多场景。\n"
        ),
        "after": (
            "## 它解决什么问题\n\n"
            "TypeChat 面向的是自然语言到程序输入的断层：模型返回自由文本，业务代码却需要可校验的数据结构。"
            "核心做法是把输出形状交给类型系统描述，而不是靠正则反复修补。\n\n"
            "## 类型定义如何形成约束\n\n"
            "开发者先定义目标类型，再把用户输入与类型一起交给模型。"
            "类型不仅说明字段名，还限定了枚举与嵌套关系，使生成结果能直接进入后续校验。\n\n"
            "## 响应校验与失败修复\n\n"
            "当响应无法通过类型检查时，校验器把具体错误反馈给模型，让它在下一轮修正。"
            "这条路径把「格式不对」从偶发故障变成可恢复流程。\n\n"
            "## 是否值得使用\n\n"
            "如果项目本身已经有清晰的类型边界，TypeChat 能减少手写解析与容错代码；"
            "若输出结构本就松散，引入类型定义的成本未必划算。\n\n"
            "## 参考来源\n\n- 项目 README\n"
        ),
    },
    "OpenIDEA": {
        "angle": "启动、内存与插件生态的取舍",
        "sections": [
            ("先给结论", "适合想保留熟悉工作流又看重启动速度的开发者"),
            ("项目方公布的数据", "启动 0.9 秒、内存 169 MB 来自项目方材料"),
            ("上手路径", "安装命令与插件 CLI"),
            ("适用边界", "插件 API 仍在预览阶段"),
        ],
        "before": (
            "## 先给结论\n\n"
            "首先，OpenIDEA 值得试用。其次，它启动很快。最后，这意味着内存压力更小。\n\n"
            "## 项目方公布的数据\n\n"
            "首先，OpenIDEA 值得试用。其次，项目方给出 0.9 秒与 169 MB。最后，这意味着内存压力更小。\n\n"
            "## 上手路径\n\n"
            "首先，它启动很快。其次，安装命令是 `brew install --cask`。最后，这意味着部署简单。\n\n"
            "## 适用边界\n\n"
            "总的来说，这是一个值得关注的项目，未来值得继续观察。\n"
        ),
        "after": (
            "## 先给结论\n\n"
            "OpenIDEA 面向保留 IDEA 工作流、又希望减轻启动与内存成本的开发者；"
            "是否长期替换主力 IDE，还要看插件 API 的成熟度。\n\n"
            "## 项目方公布的数据\n\n"
            "按项目方公开 Benchmark，打开项目为 0.9 秒、内存占用 169 MB，对照产品分别为 3.1 秒与 2011 MB。"
            "这些是项目方数据，不是独立实测结论。\n\n"
            "## 上手路径\n\n"
            "安装命令为 `brew install --cask`，插件开发使用 `openidea-plugin new`，"
            "可先在独立环境验证常用插件是否齐备。\n\n"
            "## 适用边界\n\n"
            "插件 API 仍标记为预览，重度依赖稳定插件生态的团队不宜直接迁移。\n\n"
            "## 参考来源\n\n- 项目 README\n"
        ),
    },
    "apksim": {
        "angle": "用轻量脚本批量处理安装包",
        "sections": [
            ("使用场景", "批量重命名与整理安装包"),
            ("核心命令", "命令行参数与执行方式"),
            ("限制与注意事项", "仅处理本地文件，不修改系统设置"),
        ],
        "before": (
            "## 使用场景\n\n"
            "首先，apksim 适合批量处理。其次，它能减少手工操作。最后，这意味着效率更高。\n\n"
            "## 核心命令\n\n"
            "首先，它适合批量处理。其次，命令行可以直接调用。最后，这意味着效率更高。\n\n"
            "## 限制与注意事项\n\n"
            "总而言之，apksim 值得关注，未来可以继续优化。\n"
        ),
        "after": (
            "## 使用场景\n\n"
            "apksim 解决的是本地安装包批量重命名、归类与信息提取的重复劳动，"
            "适合一次面对几十个文件的测试与归档流程。\n\n"
            "## 核心命令\n\n"
            "通过命令行传入目录与规则即可批量执行，脚本只读写指定目录内的文件，"
            "不依赖图形界面，便于接入既有自动化流程。\n\n"
            "## 限制与注意事项\n\n"
            "它不修改系统设置，也不负责安装过程；涉及签名校验或设备分发时仍需专门工具。\n\n"
            "## 参考来源\n\n- 项目 README\n"
        ),
    },
    "Kafka": {
        "angle": "分区、副本与消费组如何共同决定吞吐",
        "sections": [
            ("分区与并行度", "分区数决定消费者并行上限"),
            ("副本与可用性", "副本因子影响故障切换与写入确认"),
            ("消费组与位点", "位点提交口径决定重复与丢失边界"),
        ],
        "before": (
            "## 分区与并行度\n\n"
            "首先，Kafka 通过分区提升吞吐。其次，分区数影响并行度。最后，这意味着需要考虑扩容。\n\n"
            "## 副本与可用性\n\n"
            "首先，Kafka 通过分区提升吞吐。其次，副本提供冗余。最后，这意味着需要考虑扩容。\n\n"
            "## 消费组与位点\n\n"
            "总的来说，Kafka 的架构值得深入学习，未来仍会被广泛使用。\n"
        ),
        "after": (
            "## 分区与并行度\n\n"
            "Kafka 的单个分区同一时刻只由一个消费者处理，分区数因此决定了消费组内的并行上限。"
            "分区过少会成为吞吐瓶颈，过多则会增加元数据与文件开销。\n\n"
            "## 副本与可用性\n\n"
            "副本因子决定节点故障后是否仍有可用副本，写入确认级别与 `min.insync.replicas`"
            "共同约束 durability 与延迟，不能只看副本数量判断可靠性。\n\n"
            "## 消费组与位点\n\n"
            "位点提交时机决定故障恢复后的重复消费范围：先处理再提交可能重复，先提交再处理可能丢失。"
            "业务侧需要按幂等要求选择口径。\n\n"
            "## 参考来源\n\n- 官方文档\n"
        ),
    },
    "AI 行业热点解读": {
        "angle": "从一次模型发布看推理成本的迁移",
        "sections": [
            ("事件本身", "发布信息与公开口径"),
            ("事实与推测的边界", "哪些是已确认事实，哪些仍是推断"),
            ("对开发者的实际影响", "接口成本与部署选择"),
        ],
        "before": (
            "## 事件本身\n\n"
            "首先，这次发布引发关注。其次，价格被反复讨论。最后，这意味着行业正在变化。\n\n"
            "## 事实与推测的边界\n\n"
            "首先，这次发布引发关注。其次，公开信息有限。最后，这意味着行业正在变化。\n\n"
            "## 对开发者的实际影响\n\n"
            "总而言之，这标志着一个重要转折，未来值得持续关注。\n"
        ),
        "after": (
            "## 事件本身\n\n"
            "本次发布公开了新模型的定价与上下文窗口，但未给出独立复现的推理成本对比。"
            "讨论应区分 announcement 中的口径与真实调用账单。\n\n"
            "## 事实与推测的边界\n\n"
            "已确认的是定价与接口变更；至于是否会带动整体推理价格下探，目前仍属于推断，"
            "需要等待更多第三方实测与季度数据。\n\n"
            "## 对开发者的实际影响\n\n"
            "调用量大的应用应重新测算单请求成本与缓存命中率；"
            "对延迟敏感的链路则优先比较首 token 时间与限流策略，而不是只看单价。\n\n"
            "## 参考来源\n\n- 官方发布页\n"
        ),
    },
}


def _brief_for(name: str, angle: str) -> EditorialBrief:
    return EditorialBrief(
        target_reader="开发者",
        reader_problem=f"围绕 {name} 的判断依据",
        reader_payoff="获得可核对的结论",
        core_message=angle,
        article_angle=angle,
        hook=f"从 {name} 的实际边界切入",
        known_facts=[angle],
        author_conclusion="按证据边界给出取舍判断",
    )


def _outline_for(name: str, sections: list[tuple[str, str]]) -> ArticleOutline:
    return ArticleOutline(
        working_title=f"{name}：{sections[0][0]}",
        sections=[
            OutlineSection(
                id=f"sec-{idx}",
                section_id=f"sec-{idx}",
                index=idx,
                section_title=title,
                section_role="opening" if idx == 0 else "body",
                reader_question=f"{title}：{message}",
                core_message=message,
                key_message=message,
                evidence_ids=["ev-0001"],
                must_include=[message],
                previous_section_dependency=(
                    f"承接 {sections[idx - 1][0]}" if idx > 0 else ""
                ),
            )
            for idx, (title, message) in enumerate(sections, start=1)
        ],
    )


def test_information_allocation_is_dynamically_derived_for_all_samples() -> None:
    for name, sample in SAMPLES.items():
        outline = _outline_for(name, sample["sections"])  # type: ignore[arg-type]
        brief = _brief_for(name, str(sample["angle"]))
        plan = build_information_allocation(outline, brief)
        assert plan.items, name
        assert {item.primary_section_id for item in plan.items} <= {
            section.section_id for section in outline.sections
        }
        assert set(plan.section_allowance) == {
            section.section_id for section in outline.sections
        }
        rendered = plan.render()
        assert name in rendered or str(sample["angle"]) in rendered
        for section in outline.sections:
            section_text = plan.render_for_section(section.section_id)
            assert section.section_id in section_text
            assert "本章" in section_text


def test_section_increment_check_detects_repetition_premature_and_hollow() -> None:
    outline = _outline_for("示例主题", SAMPLES["TypeChat"]["sections"])  # type: ignore[arg-type]
    brief = _brief_for("示例主题", str(SAMPLES["TypeChat"]["angle"]))
    plan = build_information_allocation(outline, brief)
    first = outline.sections[0]
    second = outline.sections[1]

    good = check_section_information_increment(
        first,
        "自然语言输出难以直接接入程序，类型定义把期望的字段和枚举固定下来，减少解析分支。",
        allocation=plan,
        previous_contents={},
        later_sections=outline.sections[1:],
    )
    assert good["passed"] is True, good

    repeated = check_section_information_increment(
        second,
        "自然语言输出难以直接接入程序，类型定义把期望的字段和枚举固定下来，减少解析分支。\n\n"
        "类型定义如何形成约束？开发者先定义目标类型，再把用户输入与类型一起交给模型。"
        "校验器检查字段与枚举，返回一个可重试的错误列表。\n\n"
        "总而言之，这是值得关注的重要方向，未来意义重大。",
        allocation=plan,
        previous_contents={
            first.section_id: "自然语言输出难以直接接入程序，类型定义把期望的字段和枚举固定下来，减少解析分支。"
        },
        later_sections=outline.sections[2:],
    )
    assert repeated["checks"]["has_new_information"] is True
    assert repeated["checks"]["no_repeated_viewpoint"] is False
    assert repeated["checks"]["no_hollow_summary"] is False
    assert any(item["code"] == "repeated_viewpoint" for item in repeated["issues"])  # type: ignore[union-attr]
    reminder = render_increment_reminder([repeated])
    assert "前文章节增量检查提醒" in reminder


def test_allocation_violations_only_flag_unauthorized_sections() -> None:
    outline = _outline_for("示例主题", SAMPLES["TypeChat"]["sections"])  # type: ignore[arg-type]
    brief = _brief_for("示例主题", str(SAMPLES["TypeChat"]["angle"]))
    plan = build_information_allocation(outline, brief)
    first = plan.items[0]
    violations = detect_information_allocation_violations(
        plan,
        {
            first.primary_section_id: first.content,
            "sec-4": first.content,
        },
    )
    assert any(item["occurred_section_id"] == "sec-4" for item in violations)


def test_whole_article_review_metrics_improve_on_real_samples() -> None:
    for name, sample in SAMPLES.items():
        outline = _outline_for(name, sample["sections"])  # type: ignore[arg-type]
        brief = _brief_for(name, str(sample["angle"]))
        before_report = build_whole_article_review(str(sample["before"]), outline, brief)
        after_report = build_whole_article_review(str(sample["after"]), outline, brief)
        before_dupes = len(build_duplicate_viewpoint_report(str(sample["before"])).findings)
        after_dupes = len(build_duplicate_viewpoint_report(str(sample["after"])).findings)
        assert after_dupes <= before_dupes, name
        assert after_report.metrics["fixed_phrase_density"] <= before_report.metrics["fixed_phrase_density"], name
        assert after_report.metrics["hollow_summary_count"] <= before_report.metrics["hollow_summary_count"], name
        assert after_report.checks["headings_unique"] is True
        assert after_report.metrics["references_present"] is True
        assert after_report.checks["no_duplicate_viewpoints"] is True
        patterns = analyze_structure_patterns(str(sample["after"]))
        assert patterns["repeated_phrases"] == {}


def test_whole_article_review_reports_structure_and_reorder() -> None:
    outline = _outline_for("示例主题", SAMPLES["apksim"]["sections"])  # type: ignore[arg-type]
    brief = _brief_for("示例主题", str(SAMPLES["apksim"]["angle"]))
    outline = outline.model_copy(
        update={
            "sections": [
                outline.sections[0].model_copy(
                    update={"previous_section_dependency": "承接 核心命令"}
                ),
                *outline.sections[1:],
            ]
        }
    )
    content = (
        "## 使用场景\n\n场景说明 `apksim` 的管理路径。\n\n"
        "## 使用场景\n\n重复标题。\n\n"
        "## 参考来源\n\n- 项目 README\n"
    )
    report = build_whole_article_review(content, outline, brief)
    assert report.passed is False
    assert report.checks["headings_unique"] is False
    assert report.checks["section_order_aligned"] is False
    assert report.reorder_suggestion[0] == "sec-2"
    assert "建议章节顺序" in report.render()


class _DraftingRuntime:
    def __init__(self, contents: dict[str, str]) -> None:
        self.contents = contents
        self.variables: list[dict[str, object]] = []

    async def complete_json(self, prompt_key: str, variables: dict[str, object]):
        assert prompt_key == "gen_article_drafting"
        self.variables.append(dict(variables))
        sid = str(variables["section_id"])
        return {"id": sid, "content": self.contents[sid]}, None


def test_drafting_stage_injects_allocation_and_runs_increment_checks() -> None:
    from mediaflow.generation.profiles import platform_profile_for

    store = _fixture_store(_load_fixture())
    outline = _outline_for("示例主题", SAMPLES["TypeChat"]["sections"])  # type: ignore[arg-type]
    brief = _brief_for("示例主题", str(SAMPLES["TypeChat"]["angle"]))
    runtime = _DraftingRuntime(
        {
            "sec-1": "自然语言输出难以直接接入程序，类型系统描述期望字段与枚举，减少解析分支。",
            "sec-2": (
                "自然语言输出难以直接接入程序，类型系统描述期望字段与枚举，减少解析分支。\n\n"
                "开发者先定义目标类型，再把用户输入与类型一起交给模型，校验器检查字段与枚举。"
            ),
            "sec-3": "响应无法通过类型检查时，校验器把具体错误反馈给模型，让它在下一轮修正字段与枚举。",
            "sec-4": "项目已有清晰类型边界时值得采用，输出结构松散时引入类型定义的成本未必划算。",
        }
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(manual_text="素材", platform="markdown_blog"),
            "author_profile": AuthorProfile(),
            "platform_profile": platform_profile_for("markdown_blog", None),
            "style_resolution": None,
            "evidence_store": store,
            "research_report": ResearchReport(),
            "editorial_brief": brief,
            "article_outline": outline,
        }
    )
    draft = asyncio.run(ArticleDraftingStage().run(inputs, runtime))
    assert isinstance(draft, DraftSections)
    assert draft.information_allocation is not None
    assert len(draft.information_increment_findings) == 4
    assert runtime.variables[0]["information_allocation_text"]
    assert "本章主解释" in str(runtime.variables[0]["section_information_allocation_text"])
    assert "前文章节增量检查提醒" in str(runtime.variables[2]["section_increment_reminder"])


def test_final_quality_gate_attaches_whole_article_review() -> None:
    from mediaflow.generation.stages.validation import FinalQualityGateStage

    data = _load_fixture()
    store = _fixture_store(data)
    content = data["content"]
    outline = _outline_for(
        "OpenIDEA",
        [("先给结论", "结论"), ("项目方公布的数据", "数据"), ("上手路径", "安装"), ("适用边界", "边界")],
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(manual_text="素材", target_words=data["target_words"]),
            "author_profile": AuthorProfile(),
            "platform_profile": None,
            "editorial_brief": _brief(),
            "article_outline": outline,
            "title_plan_set": None,
            "evidence_store": store,
            "factual_validation": check_factual_rules(content, store),
            "structural_validation": analyze_structure_quality(content),
            "revision_report": RevisionReport(
                content=content, title="OpenIDEA", word_count=len(content)
            ),
        }
    )
    report = asyncio.run(FinalQualityGateStage().run(inputs, QualityRuntime()))
    assert isinstance(report, QualityReport)
    assert report.whole_article_review is not None
    assert isinstance(report.whole_article_review["checks"], dict)


def test_task5_production_code_has_no_project_specific_markers() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "mediaflow" / "generation"
    files = [
        root / "information_allocation.py",
        root / "whole_article_review.py",
        root / "stages" / "writing.py",
        root / "stages" / "validation.py",
        root / "prompts" / "gen_article_drafting.j2",
    ]
    for name in SAMPLES:
        if name in {"AI 行业热点解读"}:
            continue
        for path in files:
            assert name.lower() not in path.read_text(encoding="utf-8").lower(), (
                f"{path.name} 出现具体项目名：{name}"
            )
