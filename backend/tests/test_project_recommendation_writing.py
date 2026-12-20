"""项目推荐正文模板与作者风格注入回归测试。

验证：
- 项目推荐模板使用公众号推荐写法（场景/痛点、价值先行、短段落、事实口径），
  不把研究报告式规则塞进项目推荐正文 Prompt；
- 全局叙述指引与章节叙述建议不重复注入；
- 项目推荐默认表达基线贴近口语化/通俗/短段落/混合小标题；
- auto 选择为 project_recommendation 后，按最终类型刷新作者品牌与结构化风格。
"""

from __future__ import annotations

import asyncio
import re

import pytest

from mediaflow.ai.mock import MockProvider
from mediaflow.branding.style_inheritance import resolve_effective_style
from mediaflow.branding.style_profile import render_style_guidance
from mediaflow.pipeline.article_types import default_style_baseline
from mediaflow.pipeline.narrative import build_narrative_plan, render_narrative_guidance

OPENIDEA_MATERIAL = """OpenIDEA 是一个开源的多模态知识库项目，项目地址：https://github.com/openidea/openidea。
它支持同时搜索文本、图片与音频，README 给出的热缓存窗口启动耗时为 0.9 秒。
README 没有给出索引就绪时间；首次启动需要构建索引，时间取决于资料规模。
"""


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
        "manual_title": "OpenIDEA",
        "article_type": "project_recommendation",
        "target_words": 1500,
    }
    body.update(overrides)
    resp = await client.post("/api/v1/pipeline/runs", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["run"]["id"]


def test_project_style_baseline_matches_public_account_voice():
    baseline = default_style_baseline("project_recommendation")
    assert baseline["colloquial_level"] == "high"
    assert baseline["paragraph_length_preference"] == "short"
    assert baseline["technical_simplification"] == "accessible"
    assert baseline["metaphor_tendency"] == "medium"
    assert baseline["heading_style"] == "mixed"

    guidance = render_style_guidance(
        resolve_effective_style({}, article_type="project_recommendation")
    )
    assert "轻松口语" in guidance
    assert "短段落：每段 1-3 句" in guidance
    assert "术语首次出现用一句人话或类比解释" in guidance
    assert "小标题可混合陈述句与问句" in guidance


def test_section_narrative_guidance_can_omit_repeated_overview():
    plan = build_narrative_plan(
        "project_intro",
        sections=[{"section_id": "section-1", "title": "先看场景", "section_role": "opening"}],
    )
    full = render_narrative_guidance(plan)
    section_only = render_narrative_guidance(
        plan, section_id="section-1", include_overview=False
    )
    assert "【文章叙述类型】" in full
    assert "【文章叙述类型】" not in section_only
    assert "【本章建议" in section_only
    assert "【读者目标】" not in section_only


async def test_project_writing_prompt_uses_public_account_style_without_research_stack(
    client, recording_mock
):
    run_id = await _create_run(client)
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    writing_prompts = [
        prompt for prompt in recording_mock.prompts.get("writing", [])
        if "本章核心信息" in prompt
    ]
    assert writing_prompts
    prompt = writing_prompts[0]

    # 项目推荐专属写法：场景开头、价值先行、一章一卖点、短段落、事实口径、项目地址
    assert "公众号项目推荐写法" in prompt
    assert "开头与前三段" in prompt
    assert "先讲价值，再补实现" in prompt
    assert "一章只讲一个卖点" in prompt
    assert "手机阅读节奏" in prompt
    assert "1-2 处用 **加粗**" in prompt
    assert "不把开窗时间这类局部数据推成「快了十几倍」" in prompt
    assert "https://github.com/openidea/openidea" in prompt
    assert "## 章节小标题" in prompt

    # 不再把研究报告的字段/源码路径作为项目推荐必填要求
    assert "观点质量要求" not in prompt
    assert "引用 GitHub 源码事实时写明文件路径" not in prompt

    # 表达基线已按项目推荐类型注入
    assert "轻松口语" in prompt
    assert "术语首次出现用一句人话或类比解释" in prompt
    assert "小标题可混合陈述句与问句" in prompt

    # 全局叙述指引只出现一次（章节级不再整段重复）
    assert prompt.count("【文章叙述类型】") == 1
    assert prompt.count("【读者目标】") == 1


async def test_auto_project_type_refreshes_author_brand_and_style(client, recording_mock):
    resp = await client.put(
        "/api/v1/branding",
        json={
            "author_name": "小奏技术",
            "opening_enabled": True,
            "auto_apply_opening": True,
            "opening_template": "全局开头",
            "emoji_level": "medium",
            "article_type_overrides": {
                "project_recommendation": {
                    "opening_template": "项目推荐专属开头",
                    "emoji_level": "none",
                }
            },
        },
    )
    assert resp.status_code == 200, resp.text

    # 素材包含 github 链接：创建 run 时初始叙述可能预填 deep dive；
    # Mock 类型选择应判为 project_recommendation，并刷新为项目推荐的作者配置。
    run_id = await _create_run(client, article_type=None)
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert run["config_snapshot"]["article_type"] == "project_recommendation"
    assert run["config_snapshot"]["article_type_source"] == "auto"
    assert run["config_snapshot"]["author_brand_snapshot"]["opening_template"] == "项目推荐专属开头"
    assert run["config_snapshot"]["writing_context"]["author_brand"]["opening_template"] == "项目推荐专属开头"
    assert run["config_snapshot"]["effective_style"]["effective_style"]["emoji_level"] == "none"

    writing_prompts = [
        prompt for prompt in recording_mock.prompts.get("writing", [])
        if "本章核心信息" in prompt
    ]
    assert writing_prompts
    assert "项目推荐专属开头" in writing_prompts[0]
    assert "全局开头" not in writing_prompts[0]
