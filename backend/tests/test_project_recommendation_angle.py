"""任务三：项目推荐 Angle/Brief/Outline 读者导向策略回归测试。

验证：
- 内容目标（content_goal）显式分层：四种目标可区分，deep_analysis 写作深度不覆盖
  project_recommendation 的内容目标；
- angle 策略分流：项目推荐走 reader_value（读者问题/卖点/证据/上手），深度分析走 diagnostic；
- 真实 run 的 angle 输出含 reader_payoff / target_reader / recommendation_strength /
  content_goal，且项目推荐默认积极推荐、hook 从读者场景切入；
- 项目推荐 outline 每章含 section_role / reader_question / key_message /
  evidence_required / reader_payoff 五字段，并按六段读者价值流组织；
- 同一份 OpenIDEA 素材三版本（deep_analysis / project_recommendation /
  project_recommendation+wechat）的 angle/brief/outline 明显不同，且平台不改变体裁结构。
"""

from __future__ import annotations

import asyncio
import re

import pytest

from mediaflow.ai.mock import MockProvider
from mediaflow.pipeline.article_types import (
    CONTENT_GOAL_PROJECT_RECOMMENDATION,
    CONTENT_GOAL_PROJECT_REVIEW,
    CONTENT_GOAL_TECHNICAL_ANALYSIS,
    angle_strategy_for_type,
    content_goal_for_type,
    is_project_recommendation_content,
    render_angle_strategy_guidance,
    render_content_goal_guidance,
)
from mediaflow.pipeline.validators import validate_outline

OPENIDEA_MATERIAL = """OpenIDEA 是一个用 Rust 编写的跨平台 IDE，兼容 IntelliJ 风格键位与插件生态。
官方基准：同一 Python 项目窗口打开 0.9 秒对 IntelliJ IDEA 2026.2 的 3.1 秒，内存 169MB 对 2011MB。
README 说明：这些数字来自官方基准，就绪口径两边不同，插件 API 仍为预览。
安装方式：从官网下载安装包即可体验。
"""


# ---------------------------------------------------------------------------
# 1. 内容目标分层
# ---------------------------------------------------------------------------

def test_content_goal_layer_is_explicit_and_not_overridden_by_depth():
    assert content_goal_for_type("project_recommendation") == CONTENT_GOAL_PROJECT_RECOMMENDATION
    assert content_goal_for_type("deep_analysis") == CONTENT_GOAL_TECHNICAL_ANALYSIS
    assert content_goal_for_type("product_experience") == CONTENT_GOAL_PROJECT_REVIEW
    # 别名与中文名归一到同一内容目标
    assert content_goal_for_type("项目推荐") == CONTENT_GOAL_PROJECT_RECOMMENDATION
    assert content_goal_for_type("源码分析") == CONTENT_GOAL_TECHNICAL_ANALYSIS
    assert content_goal_for_type("") == ""
    assert content_goal_for_type("unknown_custom_type") == ""

    # 关键：内容目标由类型决定，写作深度配置（mode/technical_simplification）不改变它
    assert is_project_recommendation_content("project_recommendation") is True
    assert is_project_recommendation_content("deep_analysis") is False


def test_content_goal_guidance_warns_project_recommendation_only():
    guidance = render_content_goal_guidance("project_recommendation")
    assert "内容目标由文章类型唯一决定" in guidance
    assert "目标错位警告" in guidance
    assert "迁移建议" in guidance
    assert "fact-x" in guidance
    # 其他类型只给简短说明，不注入项目推荐专属警告
    deep = render_content_goal_guidance("deep_analysis")
    assert "目标错位警告" not in deep
    assert "技术分析" in deep
    assert render_content_goal_guidance("") == ""


# ---------------------------------------------------------------------------
# 2. Angle 策略分流
# ---------------------------------------------------------------------------

def test_angle_strategy_diverges_by_content_goal():
    project = angle_strategy_for_type("project_recommendation")
    deep = angle_strategy_for_type("deep_analysis")
    assert project["mode"] == "reader_value"
    assert deep["mode"] == "diagnostic"
    assert project["recommendation_strength_default"] == "positive"
    assert deep["recommendation_strength_default"] == "neutral"
    # 项目推荐优先识别读者问题/卖点/证据/上手
    joined = " ".join(project["priority_questions"])
    assert "真实问题" in joined and "卖点" in joined and "上手" in joined
    # 审计角度被降为不作为主问题
    deemph = " ".join(project["deemphasized_angle_family"])
    assert "口径" in deemph and "不成熟" in deemph and "挑战" in deemph

    guidance = render_angle_strategy_guidance("project_recommendation")
    assert "项目推荐选题策略" in guidance
    assert "性能优势明显" in guidance
    assert "不得升级为全文核心论点" in guidance
    assert render_angle_strategy_guidance("deep_analysis") == ""


# ---------------------------------------------------------------------------
# 3. Outline 读者字段透传校验
# ---------------------------------------------------------------------------

def test_outline_reader_fields_flow_through_validation():
    sections = [
        {
            "section_id": "section-1",
            "title": "快速上手",
            "section_role": "onboarding",
            "reader_question": "我现在能不能马上装来试？",
            "key_message": "从官网下载安装包即可体验",
            "evidence_required": ["fact-1"],
            "reader_payoff": "读者知道下一步怎么亲手试起来",
            "estimated_length": 300,
        }
    ]
    outline = validate_outline(
        {"target_reader": "想换 IDE 的开发者", "sections": sections},
        target_words=1500,
        article_type="project_recommendation",
    )
    section = outline["sections"][0]
    assert section["reader_question"] == "我现在能不能马上装来试？"
    assert section["key_message"] == "从官网下载安装包即可体验"
    assert section["reader_payoff"] == "读者知道下一步怎么亲手试起来"
    assert "fact-1" in section["evidence_required"]
    # 兼容字段由新字段兜底填充；reader_question 与研究字段正交，不污染 research_question
    assert section["core_message"] == "从官网下载安装包即可体验"
    assert section["research_question"] == ""


# ---------------------------------------------------------------------------
# 4. 三版本端到端对比
# ---------------------------------------------------------------------------

class RecordingMockProvider(MockProvider):
    def __init__(self) -> None:
        super().__init__(delay_seconds=0.001)
        self.prompts: dict[str, list[str]] = {}

    async def generate(self, request):
        match = re.search(r"\[mediaflow-stage:(\w+)\]", request.prompt)
        stage = match.group(1) if match else "unknown"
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
        "manual_title": "OpenIDEA Rust IDE",
    }
    body.update(overrides)
    resp = await client.post("/api/v1/pipeline/runs", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["run"]["id"]


async def test_angle_structured_fields_and_reader_value_branch(client, recording_mock):
    run_id = await _create_run(client, article_type="project_recommendation")
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    angle = run["stage_outputs"]["angle_selection"]
    # 结构化字段齐全，不再是空 reader_payoff / 缺字段
    assert angle["reader_payoff"]
    assert angle["target_reader"]
    assert angle["recommendation_strength"] in {"positive", "balanced", "cautious", "neutral"}
    assert angle["recommendation_strength"] == "positive"  # 项目推荐默认积极
    assert angle["content_goal"] == CONTENT_GOAL_PROJECT_RECOMMENDATION
    # 角度是读者视角，不是「迁移试验田」式审计结论
    assert "值得" in angle["angle"] or "亮点" in angle["angle"]

    # Prompt 确实注入了内容目标 + angle 策略（不是只改几句话）
    angle_prompt = recording_mock.prompts["angle_selection"][0]
    assert "【内容目标】项目推荐" in angle_prompt
    assert "项目推荐选题策略" in angle_prompt
    assert "reader_payoff" in angle_prompt
    assert "recommendation_strength" in angle_prompt
    assert "目标错位警告" in angle_prompt


async def test_three_versions_produce_distinct_reader_oriented_structures(client, recording_mock):
    # 顺序执行保证 recording_mock 记录顺序稳定
    deep_id = await _create_run(client, article_type="deep_analysis")
    deep_run = await _wait_run(client, deep_id)
    proj_id = await _create_run(client, article_type="project_recommendation")
    proj_run = await _wait_run(client, proj_id)
    wechat_id = await _create_run(client, article_type="project_recommendation", platform="wechat")
    wechat_run = await _wait_run(client, wechat_id)
    for run in (deep_run, proj_run, wechat_run):
        assert run["status"] == "SUCCESS", run.get("error_message")

    deep_angle = deep_run["stage_outputs"]["angle_selection"]
    proj_angle = proj_run["stage_outputs"]["angle_selection"]
    wechat_angle = wechat_run["stage_outputs"]["angle_selection"]

    # angle 分流：deep_analysis 是 neutral/diagnostic，项目推荐是 positive/reader_value
    assert deep_angle["recommendation_strength"] == "neutral"
    assert deep_angle["content_goal"] == CONTENT_GOAL_TECHNICAL_ANALYSIS
    assert proj_angle["recommendation_strength"] == "positive"
    assert wechat_angle["recommendation_strength"] == "positive"
    assert deep_angle["angle"] != proj_angle["angle"]

    # outline 结构分流：项目推荐含五读者字段 + 六段价值流角色
    proj_sections = proj_run["stage_outputs"]["outline"]["sections"]
    assert proj_sections
    for section in proj_sections:
        assert section["reader_question"], section
        assert section["key_message"]
        assert section["reader_payoff"]
        assert section["evidence_required"] or section["necessary_facts"]
    # section_role_type 保留类型专属角色（六段价值流），section_role 是 legacy 信息角色桶
    proj_type_roles = [s["section_role_type"] for s in proj_sections]
    assert "onboarding" in proj_type_roles and "mechanism" in proj_type_roles

    # wechat 平台不改变体裁结构（章节角色与纯 project_recommendation 一致）
    wechat_sections = wechat_run["stage_outputs"]["outline"]["sections"]
    assert [s["section_role_type"] for s in wechat_sections] == proj_type_roles

    # deep_analysis outline 保留研究契约，不套项目推荐六段
    deep_sections = deep_run["stage_outputs"]["outline"]["sections"]
    assert deep_sections
    assert [s["section_role_type"] for s in deep_sections] != proj_type_roles

    # Prompt 分流证据：项目推荐版注入策略，深度分析版不注入
    deep_angle_prompt = recording_mock.prompts["angle_selection"][0]
    proj_angle_prompt = recording_mock.prompts["angle_selection"][1]
    assert "项目推荐选题策略" not in deep_angle_prompt
    assert "项目推荐选题策略" in proj_angle_prompt
    assert "可选角度族" in deep_angle_prompt
