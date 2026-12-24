"""Editorial Planning 与 Article Type 重构验收测试。

覆盖：
- 7 种文章类型定义（写作目标/读者/核心内容/推荐结构/必要章节/禁止内容/字数/质量标准）；
- 创作配置 8 字段与文章类型-表达风格解耦；
- Angle Planning 同时考虑读者痛点、核心价值、证据亮点、发布目的、读者行动与局限；
- Editorial Brief 结构化字段且每个关键观点绑定真实 Evidence ID；
- Outline 章节字段与 project_recommendation / deep_analysis 的结构差异；
- OpenIDEA 素材下 project_recommendation + 微信公众号 + 1500 字的读者导向大纲验收。
"""

from __future__ import annotations

import hashlib
import uuid

import pytest

from mediaflow.evidence.models import (
    EvidenceCoverage,
    EvidenceItem,
    EvidenceStore,
    EvidenceType,
    ResearchStatus,
    VerificationStatus,
)
from mediaflow.generation.article_types import (
    ARTICLE_TYPE_DEFINITIONS,
    article_type_catalog,
    definition_for,
)
from mediaflow.generation.context import StageInputView
from mediaflow.generation.prompt_store import PromptStore
from mediaflow.generation.schemas import (
    ArticleType,
    EditorialBrief,
    ResearchReport,
    TaskConfig,
)
from mediaflow.generation.service import build_task_config
from mediaflow.generation.stages.planning import (
    AnglePlanningStage,
    EditorialBriefStage,
    OutlineGenerationStage,
)
from mediaflow.models.source import SOURCE_FETCHED, Source

OPENIDEA_MANUAL_TEXT = (
    "OpenIDEA 是一个用 Rust 编写的开源 IDE，兼容 IntelliJ IDEA 的快捷键、工具窗口与工作流，"
    "支持 60 多种语言。项目方 Benchmark 显示：打开项目 OpenIDEA 0.9 秒、IntelliJ IDEA 3.1 秒；"
    "内存占用 OpenIDEA 169 MB、IntelliJ IDEA 2011 MB。安装方式为 brew install --cask "
    "l0ng-ai/tap/openidea，官网 https://openidea.sh 提供下载。项目提供插件开发 CLI："
    "openidea-plugin new，当前插件 API 仍标记为预览。"
)


def _evidence_item(
    evidence_id: str,
    *,
    claim: str,
    content: str,
    evidence_type: EvidenceType = EvidenceType.OFFICIAL_CLAIM,
    verification: VerificationStatus = VerificationStatus.UNVERIFIED,
    file_path: str = "README.md",
    metadata: dict | None = None,
) -> EvidenceItem:
    return EvidenceItem(
        evidence_id=evidence_id,
        source_id="src-openidea",
        source_type="github",
        source_url="https://github.com/l0ng-ai/openidea",
        file_path=file_path,
        commit_sha="abc123",
        content=content,
        claim=claim,
        evidence_type=evidence_type,
        confidence=0.8,
        verification_status=verification,
        line_range=(1, 2),
        collected_at="2026-12-22T00:00:00Z",
        metadata=metadata or {},
    )


def _openidea_store() -> EvidenceStore:
    items = [
        _evidence_item(
            "ev-0001",
            claim=(
                "项目方声称：OpenIDEA brings the IntelliJ IDEA way of working — "
                "keymap, tool windows and workflow — in a native Rust app."
            ),
            content=(
                "OpenIDEA brings the IntelliJ IDEA way of working — its keymap, "
                "its tool windows, its workflow — in a native app built with Rust and Tauri."
            ),
            metadata={"module": "README"},
        ),
        _evidence_item(
            "ev-0002",
            claim="源码实现：function create_workspace_core（crates/ide-workspace/src/lib.rs:1-2）",
            content="pub fn create_workspace_core() -> Workspace { Workspace::new() }",
            evidence_type=EvidenceType.SOURCE_IMPLEMENTATION,
            verification=VerificationStatus.VERIFIED,
            file_path="crates/ide-workspace/src/lib.rs",
            metadata={"module": "crates/ide-workspace"},
        ),
        _evidence_item(
            "ev-0003",
            claim="项目方声称：Benchmark：打开项目 OpenIDEA 0.9 s；IntelliJ IDEA 3.1 s；内存 169 MB vs 2011 MB",
            content="| Window with the project | OpenIDEA 0.9 s | IntelliJ IDEA 3.1 s |\n| Memory | 169 MB | 2011 MB |",
            metadata={"has_metrics": True},
        ),
        _evidence_item(
            "ev-0004",
            claim="项目方声称：brew install --cask l0ng-ai/tap/openidea 即可安装",
            content="brew install --cask l0ng-ai/tap/openidea\nDownload from https://openidea.sh",
        ),
        _evidence_item(
            "ev-0005",
            claim="项目方声称：插件 API 仍处于预览阶段，部分能力尚未稳定",
            content="The plugin API is currently a preview; some extension points are not yet stable.",
            metadata={"module": "README"},
        ),
    ]
    return EvidenceStore(
        items=items,
        coverage=EvidenceCoverage(
            source_count=1,
            evidence_count=len(items),
            by_type={
                EvidenceType.OFFICIAL_CLAIM.value: 4,
                EvidenceType.SOURCE_IMPLEMENTATION.value: 1,
            },
            by_verification={
                VerificationStatus.UNVERIFIED.value: 4,
                VerificationStatus.VERIFIED.value: 1,
            },
            code_file_count=1,
            sampled_source_file_count=1,
            module_count=1,
            official_claim_count=4,
            verified_count=1,
            unverified_count=4,
            has_source_code=True,
            sampling={
                "total_source_files": 10,
                "sampled_source_files": 1,
                "entry_files": 1,
            },
        ),
    )


class RecordingRuntime:
    """记录阶段传入的变量并返回固定 JSON 输出。"""

    def __init__(self, payload: dict):
        self.payload = payload
        self.calls: list[tuple[str, dict]] = []

    async def complete_json(self, prompt_key: str, variables: dict):
        self.calls.append((prompt_key, variables))
        return self.payload, None


# ---- 文章类型定义与创作配置 ----


def test_article_type_catalog_defines_seven_complete_types():
    assert len(ARTICLE_TYPE_DEFINITIONS) == 7
    keys = [item.key.value for item in ARTICLE_TYPE_DEFINITIONS]
    assert keys == [
        "project_recommendation",
        "project_introduction",
        "technical_tutorial",
        "deep_analysis",
        "news_commentary",
        "comparison",
        "summary",
    ]
    for entry in article_type_catalog():
        for field in (
            "writing_goal",
            "target_reader",
            "core_content",
            "recommended_structure",
            "required_sections",
            "forbidden_content",
            "recommended_words",
            "quality_criteria",
        ):
            assert field in entry, field
        assert entry["writing_goal"]
        assert entry["target_reader"]
        assert entry["core_content"]
        assert entry["recommended_structure"]
        assert entry["required_sections"]
        assert entry["forbidden_content"]
        assert entry["recommended_words"] > 0
        assert entry["quality_criteria"]
    # 类型定义不包含表达风格字段（表达由 tone / 作者档案 / 平台规则决定）
    for entry in article_type_catalog():
        for style_field in ("tone", "author_profile", "emoji_level", "paragraph_length"):
            assert style_field not in entry

    recommendation = definition_for(ArticleType.PROJECT_RECOMMENDATION)
    assert [item.role for item in recommendation.recommended_structure] == [
        "pain_point",
        "positioning",
        "core_highlight",
        "data_comparison",
        "getting_started",
        "technical_explainer",
        "recommendation",
    ]
    assert [item.title for item in recommendation.recommended_structure] == [
        "痛点开场",
        "项目定位",
        "核心亮点",
        "数据对比",
        "上手步骤",
        "技术解释",
        "推荐结论",
    ]
    deep = definition_for(ArticleType.DEEP_ANALYSIS)
    assert [item.role for item in deep.recommended_structure] == [
        "problem_scope",
        "architecture_overview",
        "implementation_mechanism",
        "evidence_verification",
        "tradeoffs_limitations",
        "conclusion",
    ]


def test_task_config_contains_eight_creation_fields_and_decouples_type_from_style():
    config = build_task_config(
        {
            "manual_text": "素材",
            "platform": "wechat",
            "article_type": "project_recommendation",
            "target_audience": "正在选型的后端工程师",
            "content_goal": "让读者判断是否值得尝试并完成第一次体验",
            "target_words": 1500,
            "word_mode": "target",
            "tone": "专业克制",
            "author_profile": {"enabled": True, "self_reference": "笔者", "fixed_ending": "欢迎留言讨论"},
            "custom_instruction": "开头直接给结论",
        }
    )
    assert config.platform == "wechat"
    assert config.article_type == ArticleType.PROJECT_RECOMMENDATION
    assert config.target_audience == "正在选型的后端工程师"
    assert config.content_goal == "让读者判断是否值得尝试并完成第一次体验"
    assert config.target_words == 1500
    assert config.tone == "专业克制"
    assert config.author_profile is not None
    assert config.author_profile.self_reference == "笔者"
    assert config.author_profile.fixed_ending == "欢迎留言讨论"
    assert config.custom_instruction == "开头直接给结论"
    stored = config.model_dump(mode="json")
    for key in (
        "platform",
        "article_type",
        "target_audience",
        "content_goal",
        "target_words",
        "tone",
        "author_profile",
        "custom_instruction",
    ):
        assert key in stored

    # 默认字数来自文章类型定义；文章类型不隐式决定 tone
    deep = build_task_config({"manual_text": "素材", "article_type": "deep_analysis"})
    assert deep.target_words == 3000
    assert deep.tone == ""

    from mediaflow.core.errors import ValidationError

    with pytest.raises(ValidationError):
        build_task_config({"manual_text": "素材", "article_type": "不存在的类型"})


# ---- Angle Planning / Editorial Brief / Outline ----


async def test_angle_planning_considers_reader_value_and_treats_caveats_as_caveats():
    store = _openidea_store()
    runtime = RecordingRuntime(
        {
            "angle": "给正在选型的开发者一个明确判断：OpenIDEA 解决什么问题、凭什么值得试、怎么快速上手",
            "thesis": "OpenIDEA 用 Rust 重做 IDE 工作流，在启动与内存占用上更有吸引力，适合希望尝试新 IDE 的开发者。",
            "target_reader": "正在评估是否迁移 IDE 的开发者",
            "reader_pain": "现有 IDE 启动慢、内存占用高",
            "core_value": "保留熟悉的 IDEA 工作流，同时降低启动与内存成本",
            "evidence_highlights": [
                "项目方 Benchmark 显示启动与内存占用更低（需标注为项目方数据）",
                "提供 brew 一键安装与插件开发 CLI",
            ],
            "publishing_purpose": "让读者判断是否值得尝试并知道如何快速体验",
            "reader_payoff": "能判断是否适合自己，并知道最短体验路径",
            "desired_reader_action": "用 brew 安装并在自己的项目中完成第一次打开",
            "caveats": ["Benchmark 为项目方公布数据，口径需说明", "插件 API 仍为预览"],
            "hook": "你每天打开 IDE 要等多久？",
            "excluded_angles": ["性能口径审计", "逐条功能清单"],
            "key_evidence_ids": ["ev-0003", "ev-0004", "ev-0005"],
        }
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材",
                platform="wechat",
                article_type=ArticleType.PROJECT_RECOMMENDATION,
                target_audience="正在评估 IDE 的开发者",
                content_goal="让读者判断是否值得尝试",
                target_words=1500,
                word_mode="target",
                tone="专业克制",
                custom_instruction="突出快速体验",
            ),
            "evidence_store": store,
            "research_report": ResearchReport(
                status=ResearchStatus.PARTIAL,
                article_type="project_recommendation",
                status_reasons=["部分采样文件被截断"],
                unknowns=["没有独立基准源码验证"],
            ),
        }
    )
    plan = await AnglePlanningStage().run(inputs, runtime)
    prompt_key, variables = runtime.calls[0]
    assert prompt_key == "gen_angle_planning"
    assert variables["article_type_key"] == "project_recommendation"
    assert variables["target_audience"] == "正在评估 IDE 的开发者"
    assert variables["content_goal"] == "让读者判断是否值得尝试"
    assert variables["tone"] == "专业克制"
    assert variables["custom_instruction"] == "突出快速体验"

    assert plan.reader_pain == "现有 IDE 启动慢、内存占用高"
    assert plan.core_value
    assert len(plan.evidence_highlights) >= 2
    assert plan.publishing_purpose == "让读者判断是否值得尝试并知道如何快速体验"
    assert plan.desired_reader_action.startswith("用 brew 安装")
    assert plan.caveats and any("预览" in item for item in plan.caveats)
    assert plan.key_evidence_ids == ["ev-0003", "ev-0004", "ev-0005"]


async def test_editorial_brief_binds_every_key_point_to_real_evidence():
    store = _openidea_store()
    angle = {
        "angle": "给正在选型的开发者一个明确判断",
        "thesis": "OpenIDEA 在启动与内存上更有吸引力",
        "target_reader": "正在评估 IDE 的开发者",
        "reader_pain": "现有 IDE 慢",
        "core_value": "保留 IDEA 工作流同时降低资源占用",
        "evidence_highlights": ["更低的内存占用"],
        "publishing_purpose": "帮助读者判断是否值得尝试",
        "reader_payoff": "知道是否适合自己",
        "desired_reader_action": "用 brew 安装体验",
        "caveats": ["Benchmark 为项目方数据"],
        "hook": "你每天打开 IDE 要等多久？",
        "excluded_angles": ["性能口径审计"],
        "key_evidence_ids": ["ev-0003", "ev-0004"],
    }
    from mediaflow.generation.schemas import AnglePlan

    runtime = RecordingRuntime(
        {
            "working_title": "OpenIDEA 值不值得试？",
            "target_reader": "正在评估 IDE 的开发者",
            "reader_problem": "现有 IDE 启动慢、内存占用高",
            "reader_payoff": "判断是否值得迁移并知道如何快速体验",
            "core_message": "OpenIDEA 保留熟悉的 IDEA 工作流，同时降低启动与内存成本",
            "article_angle": "给正在选型的开发者一个明确判断",
            "hook": "你每天打开 IDE 要等多久？",
            "key_points": [
                {"id": "kp-1", "point": "启动与内存数据更有吸引力", "evidence_ids": ["ev-0003"]},
                # 伪造证据 ID：必须被过滤，观点不得进入 Brief
                {"id": "kp-2", "point": "无依据的夸大数据", "evidence_ids": ["ev-9999"]},
                {"id": "kp-3", "point": "brew 一键安装快速体验", "evidence_ids": ["ev-0004"]},
            ],
            "evidence_mapping": [
                {"point_id": "kp-1", "point": "启动与内存数据更有吸引力", "evidence_ids": ["ev-0003"]},
                {"point_id": "kp-3", "point": "brew 一键安装快速体验", "evidence_ids": ["ev-0004"]},
            ],
            "caveats": ["Benchmark 为项目方公布数据，需说明口径", "插件 API 仍为预览"],
            "desired_reader_action": "用 brew 安装并在自己的项目中完成第一次打开",
            "claims_to_label": ["Benchmark 数字"],
            "must_avoid": ["写成性能口径审计"],
        }
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材",
                article_type=ArticleType.PROJECT_RECOMMENDATION,
                target_words=1500,
                word_mode="target",
            ),
            "evidence_store": store,
            "research_report": ResearchReport(
                status=ResearchStatus.PARTIAL,
                article_type="project_recommendation",
                findings=[],
            ),
            "angle_plan": AnglePlan(**angle),
        }
    )
    brief = await EditorialBriefStage().run(inputs, runtime)
    assert isinstance(brief, EditorialBrief)
    for field in (
        "target_reader",
        "reader_problem",
        "reader_payoff",
        "core_message",
        "article_angle",
        "hook",
        "key_points",
        "evidence_mapping",
        "caveats",
        "desired_reader_action",
    ):
        assert hasattr(brief, field)
    assert len(brief.key_points) == 2
    assert all(point.evidence_ids for point in brief.key_points)
    assert all(
        evidence_id in {item.evidence_id for item in store.items}
        for point in brief.key_points
        for evidence_id in point.evidence_ids
    )
    assert "无依据的夸大数据" not in [point.point for point in brief.key_points]
    mapping = {item.point_id: item.evidence_ids for item in brief.evidence_mapping}
    for point in brief.key_points:
        assert mapping[point.id] == point.evidence_ids
    assert brief.caveats
    assert brief.desired_reader_action
    assert brief.article_angle


async def test_outline_requires_reader_facing_section_fields():
    store = _openidea_store()

    brief = EditorialBrief(
        target_reader="开发者",
        reader_problem="问题",
        reader_payoff="收益",
        core_message="核心信息",
        article_angle="角度",
        hook="钩子",
        desired_reader_action="行动",
    )
    runtime = RecordingRuntime(
        {
            "title": "OpenIDEA 值不值得试？",
            "sections": [
                {
                    "section_title": "痛点开场",
                    "section_role": "pain_point",
                    "reader_question": "为什么值得读？",
                    "key_message": "现有 IDE 打开慢",
                    "evidence_ids": ["ev-0003"],
                    "writing_direction": "从日常打开项目的场景切入",
                    "estimated_words": 250,
                },
                {
                    "section_title": "项目定位",
                    "section_role": "positioning",
                    "reader_question": "它是什么？",
                    "key_message": "Rust 编写的开源 IDE",
                    "evidence_ids": ["ev-0001"],
                    "writing_direction": "一句话说清定位",
                    "estimated_words": 250,
                },
                {
                    "section_title": "核心亮点",
                    "section_role": "core_highlight",
                    "reader_question": "它好在哪里？",
                    "key_message": "熟悉的工作流与更低资源占用",
                    "evidence_ids": ["ev-0003"],
                    "writing_direction": "讲清对读者的价值",
                    "estimated_words": 300,
                },
                {
                    "section_title": "上手步骤",
                    "section_role": "getting_started",
                    "reader_question": "怎么快速体验？",
                    "key_message": "brew 一键安装",
                    "evidence_ids": ["ev-0004"],
                    "writing_direction": "给出最短安装路径",
                    "estimated_words": 300,
                },
                {
                    "section_title": "推荐结论",
                    "section_role": "recommendation",
                    "reader_question": "值不值得尝试？",
                    "key_message": "适合想尝试新 IDE 的开发者",
                    "evidence_ids": ["ev-0003", "ev-0005"],
                    "writing_direction": "给出明确推荐与注意事项",
                    "estimated_words": 400,
                },
            ],
        }
    )
    inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材",
                article_type=ArticleType.PROJECT_RECOMMENDATION,
                target_words=1500,
                word_mode="target",
                platform="wechat",
            ),
            "evidence_store": store,
            "research_report": ResearchReport(
                status=ResearchStatus.PARTIAL, article_type="project_recommendation"
            ),
            "editorial_brief": brief,
        }
    )
    outline = await OutlineGenerationStage().run(inputs, runtime)
    assert [section.id for section in outline.sections] == [
        "sec-1",
        "sec-2",
        "sec-3",
        "sec-4",
        "sec-5",
    ]
    assert [
        section.section_role for section in outline.sections
    ] == ["pain_point", "positioning", "core_highlight", "getting_started", "recommendation"]
    for section in outline.sections:
        assert section.section_title
        assert section.section_role
        assert section.reader_question
        assert section.key_message
        assert section.writing_direction
        assert section.estimated_words > 0
        for evidence_id in section.evidence_ids:
            assert evidence_id in {item.evidence_id for item in store.items}
    assert sum(section.estimated_words for section in outline.sections) == 1500


async def test_project_recommendation_prompt_answers_six_reader_questions(app):
    store = PromptStore(app.state.container.session_factory)
    rendered = await store.render(
        "gen_angle_planning",
        {
            "article_type_text": "文章类型：项目推荐（project_recommendation）",
            "article_type_key": "project_recommendation",
            "target_audience": "开发者",
            "content_goal": "让读者判断是否值得尝试",
            "tone": "专业克制",
            "custom_instruction": "无",
            "target_words": 1500,
            "word_mode": "target",
            "platform": "wechat",
            "research_findings": "无",
            "evidence_digest": "无",
        },
    )
    for question in (
        "为什么值得读",
        "它解决什么问题",
        "为什么比现有方案更有吸引力",
        "有什么值得关注的技术亮点",
        "怎么快速体验",
        "值不值得尝试",
    ):
        assert question in rendered.text
    assert "不要把「证据不够完整」" in rendered.text
    assert "caveats" in rendered.text


# ---- 端到端验收：OpenIDEA + project_recommendation + 微信公众号 + 1500 字 ----


async def _insert_openidea_source(app) -> str:
    url = "https://github.com/l0ng-ai/openidea"
    content = OPENIDEA_MANUAL_TEXT
    markdown = f"# OpenIDEA\n\n{OPENIDEA_MANUAL_TEXT}\n"
    container = app.state.container
    async with container.session_factory() as session:
        row = Source(
            url=url,
            url_hash=hashlib.sha256(f"{url}-{uuid.uuid4().hex}".encode()).hexdigest(),
            source_type="github",
            fetch_status=SOURCE_FETCHED,
            title="l0ng-ai/openidea",
            author="l0ng-ai",
            description="Open-Source IDE Built in Rust",
            content=content,
            markdown_content=markdown,
            document={},
            analysis={
                "sampling": {
                    "files": [
                        {
                            "path": "crates/ide-workspace/src/lib.rs",
                            "content": "pub fn create_workspace_core() -> Workspace { Workspace::new() }\n",
                            "category": "source",
                            "module": "crates/ide-workspace",
                            "line_start": 1,
                            "line_end": 1,
                        },
                        {
                            "path": "crates/ide-core/src/main.rs",
                            "content": "fn main() { let app = openidea_app(); }\n",
                            "category": "source",
                            "module": "crates/ide-core",
                            "line_start": 1,
                            "line_end": 1,
                        },
                    ]
                }
            },
            metadata_json={},
        )
        session.add(row)
        await session.commit()
        return row.id


async def test_openidea_project_recommendation_generates_reader_oriented_outline(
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
            "author_profile": {"enabled": True},
            "custom_instruction": "开头用一个真实使用场景切入，推荐结论要明确",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")

    config = job["config"]
    for key in (
        "platform",
        "article_type",
        "target_audience",
        "content_goal",
        "target_words",
        "tone",
        "author_profile",
        "custom_instruction",
    ):
        assert key in config
    assert config["article_type"] == "project_recommendation"
    assert config["target_audience"] == "正在评估是否迁移 IDE 的开发者"
    assert config["content_goal"].startswith("让读者判断 OpenIDEA")
    assert config["tone"] == "专业克制"
    assert config["author_profile"]["enabled"] is True
    assert config["custom_instruction"].startswith("开头用一个真实使用场景切入")

    angle = job["artifacts"]["angle_planning"]
    assert angle["reader_pain"]
    assert angle["core_value"]
    assert angle["evidence_highlights"]
    assert angle["publishing_purpose"]
    assert angle["desired_reader_action"]
    assert angle["caveats"]
    assert "性能口径审计" in angle["excluded_angles"]

    brief = job["artifacts"]["editorial_brief"]
    for field in (
        "target_reader",
        "reader_problem",
        "reader_payoff",
        "core_message",
        "article_angle",
        "hook",
        "key_points",
        "evidence_mapping",
        "caveats",
        "desired_reader_action",
    ):
        assert field in brief
    known_ids = {
        item["evidence_id"] for item in job["artifacts"]["evidence_extraction"]["items"]
    }
    assert brief["key_points"]
    for point in brief["key_points"]:
        assert point["evidence_ids"]
        assert set(point["evidence_ids"]) <= known_ids
    assert brief["evidence_mapping"]

    outline = job["artifacts"]["outline_generation"]
    assert [section["section_role"] for section in outline["sections"]] == [
        "pain_point",
        "positioning",
        "core_highlight",
        "data_comparison",
        "getting_started",
        "technical_explainer",
        "recommendation",
    ]
    assert [section["section_title"] for section in outline["sections"]] == [
        "痛点开场",
        "项目定位",
        "核心亮点",
        "数据对比",
        "上手步骤",
        "技术解释",
        "推荐结论",
    ]
    for section in outline["sections"]:
        assert section["reader_question"]
        assert section["key_message"]
        assert section["writing_direction"]
        assert section["estimated_words"] >= 80
    assert sum(section["estimated_words"] for section in outline["sections"]) == 1500
    # 不是性能口径审计大纲
    titles = " ".join(section["section_title"] for section in outline["sections"])
    assert "审计" not in titles
    assert "口径审查" not in titles
    angles = " ".join(angle["excluded_angles"])
    assert "审计" in angles


async def test_openidea_deep_analysis_keeps_rigorous_technical_structure(
    client, app, scripted_provider
):
    from tests.test_generation_pipeline import wait_job

    source_id = await _insert_openidea_source(app)
    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "source_ids": [source_id],
            "platform": "wechat",
            "article_type": "deep_analysis",
            "target_audience": "具备 Rust/Tauri 基础的开发者",
            "content_goal": "解释 OpenIDEA 的架构、实现机制与设计取舍",
            "target_words": 3000,
            "word_mode": "target",
            "tone": "严谨客观",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    outline = job["artifacts"]["outline_generation"]
    roles = [section["section_role"] for section in outline["sections"]]
    assert roles == [
        "problem_scope",
        "architecture_overview",
        "implementation_mechanism",
        "evidence_verification",
        "tradeoffs_limitations",
        "conclusion",
    ]
    assert [section["section_title"] for section in outline["sections"]] == [
        "问题与范围",
        "总体架构",
        "核心机制与实现",
        "数据与调用链验证",
        "设计取舍与局限",
        "结论与适用边界",
    ]
    assert sum(section["estimated_words"] for section in outline["sections"]) == 3000
    for section in outline["sections"]:
        assert section["reader_question"]
        assert section["key_message"]
        assert section["writing_direction"]
    # 结构不同于项目推荐
    assert "pain_point" not in roles
    assert "recommendation" not in roles


async def test_outline_rejects_missing_required_sections_for_article_type():
    store = _openidea_store()
    runtime = RecordingRuntime(
        {
            "title": "性能口径审计",
            "sections": [
                {
                    "section_title": "打开速度",
                    "section_role": "pain_point",
                    "reader_question": "快多少？",
                    "key_message": "0.9 秒",
                    "evidence_ids": ["ev-0003"],
                    "writing_direction": "对比数字",
                    "estimated_words": 500,
                },
                {
                    "section_title": "内存占用",
                    "section_role": "data_comparison",
                    "reader_question": "省多少？",
                    "key_message": "169 MB",
                    "evidence_ids": ["ev-0003"],
                    "writing_direction": "对比数字",
                    "estimated_words": 500,
                },
            ],
        }
    )
    from mediaflow.generation.contracts import StageFailure

    inputs = StageInputView(
        {
            "task_config": TaskConfig(
                manual_text="素材",
                article_type=ArticleType.PROJECT_RECOMMENDATION,
                target_words=1000,
                word_mode="target",
            ),
            "evidence_store": store,
            "research_report": ResearchReport(
                status=ResearchStatus.PARTIAL, article_type="project_recommendation"
            ),
            "editorial_brief": EditorialBrief(
                target_reader="r",
                reader_problem="p",
                reader_payoff="v",
                core_message="m",
                article_angle="a",
                hook="h",
            ),
        }
    )
    with pytest.raises(StageFailure) as exc:
        await OutlineGenerationStage().run(inputs, runtime)
    assert exc.value.code == "invalid_outline"
    assert "缺少必要章节" in exc.value.message


@pytest.mark.parametrize(
    "article_type",
    [
        "project_recommendation",
        "project_introduction",
        "technical_tutorial",
        "deep_analysis",
        "news_commentary",
        "comparison",
        "summary",
    ],
)
async def test_all_seven_article_types_generate_valid_outline(
    client, scripted_provider, article_type
):
    from tests.test_generation_pipeline import wait_job

    created = await client.post(
        "/api/v1/generation/jobs",
        json={
            "manual_text": OPENIDEA_MANUAL_TEXT,
            "platform": "wechat",
            "article_type": article_type,
            # 本用例验证"启用目标字数时"各类型的章节预算归一到目标字数
            "word_mode": "target",
        },
    )
    assert created.status_code == 200, created.text
    job = await wait_job(client, created.json()["job"]["id"])
    assert job["status"] == "SUCCEEDED", job.get("error_message")
    assert job["article_type"] == article_type
    assert job["config"]["article_type"] == article_type
    outline = job["artifacts"]["outline_generation"]
    roles = [section["section_role"] for section in outline["sections"]]
    definition = definition_for(ArticleType(article_type))
    for required in definition.required_sections:
        assert required in roles, f"{article_type} 缺少必要章节 {required}: {roles}"
    assert len(set(roles)) == len(roles)
    assert all(section["reader_question"] for section in outline["sections"])
    assert all(section["writing_direction"] for section in outline["sections"])
    assert sum(section["estimated_words"] for section in outline["sections"]) == job["target_words"]
