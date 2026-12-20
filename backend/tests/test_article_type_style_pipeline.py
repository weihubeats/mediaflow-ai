"""文章类型驱动生成 + 结构化风格 + 新增三阶段端到端回归测试。

覆盖：
- 20 阶段顺序与目录 API（GET /api/v1/article-types）；
- 显式文章类型：零模型调用，按类型路由写作模板与章节角色；
- 自动文章类型：一次轻量模型判断，非法输出回退确定性推断；
- 同一份 OpenIDEA 素材在不同文章类型下产出可区分的 Prompt / 大纲 / 正文；
- style_polish：有有效风格时执行、faithful 模式跳过；
- regenerate_run 支持 article_type 覆盖与沿用。
"""

from __future__ import annotations

import asyncio
import re

import pytest

from mediaflow.ai.mock import MockProvider
from mediaflow.pipeline.article_types import (
    article_type_catalog,
    article_type_content_checks,
    normalize_article_type,
    writing_template_for_type,
)
from mediaflow.pipeline.stages import STAGE_FUNCTIONS, STAGE_LABELS, STAGE_SEQUENCE

OPENIDEA_MATERIAL = """OpenIDEA 是一个面向团队的知识库检索工具。
它支持多模态检索：同时搜索文本、图片与音频。
在 100 个节点的测试集上，查询延迟低于 80ms。
系统由采集层、索引层与服务层组成，索引层负责倒排索引与向量索引。
安装与启动：pip install openidea，然后运行 openidea serve。
"""


class RecordingMockProvider(MockProvider):
    """记录每次调用的阶段与 Prompt，便于断言阶段行为。"""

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
def mock_provider(monkeypatch):
    provider = RecordingMockProvider()
    import mediaflow.pipeline.runner as runner_mod

    monkeypatch.setattr(runner_mod, "build_provider", lambda config: provider)
    return provider


async def _wait_run(client, run_id: str, timeout: float = 40.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    run: dict = {}
    while asyncio.get_event_loop().time() < deadline:
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
        await asyncio.sleep(0.05)
    return run


async def _create_run(client, **overrides) -> str:
    body = {
        "mode": "creative",
        "manual_text": OPENIDEA_MATERIAL,
        "manual_title": "OpenIDEA 知识库检索",
        "target_words": 1500,
    }
    body.update(overrides)
    resp = await client.post("/api/v1/pipeline/runs", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["run"]["id"]


def test_stage_sequence_contains_three_new_stages():
    assert len(STAGE_SEQUENCE) == 20
    assert STAGE_SEQUENCE.index("article_type_selection") == 2
    assert STAGE_SEQUENCE.index("targeted_research") == STAGE_SEQUENCE.index("outline_review") + 1
    assert STAGE_SEQUENCE.index("style_polish") == STAGE_SEQUENCE.index("article_assembly") + 1
    assert set(STAGE_LABELS) == set(STAGE_SEQUENCE)
    assert set(STAGE_FUNCTIONS) == set(STAGE_SEQUENCE)
    assert STAGE_LABELS["article_type_selection"] == "确定文章类型"
    assert STAGE_LABELS["targeted_research"] == "按章节定向检索"
    assert STAGE_LABELS["style_polish"] == "作者风格润色"


async def test_article_types_catalog_api(client):
    resp = await client.get("/api/v1/article-types")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    keys = [item["key"] for item in data["types"]]
    assert keys == [
        "project_recommendation",
        "tutorial",
        "deep_analysis",
        "hot_take",
        "opinion_commentary",
        "product_experience",
        "technical_explainer",
        "product_comparison",
    ]
    assert data["default_type"] == "project_recommendation"
    for item in data["types"]:
        assert item["label"]
        assert item["description"]
        assert item["section_roles"]
        assert item["writing_template"]
        assert isinstance(item["is_primary"], bool)
    primary = {item["key"] for item in data["types"] if item["is_primary"]}
    assert primary == {
        "project_recommendation",
        "tutorial",
        "deep_analysis",
        "hot_take",
        "opinion_commentary",
        "product_experience",
    }
    tutorial = next(item for item in data["types"] if item["key"] == "tutorial")
    assert tutorial["writing_template"] == "article_tutorial"
    assert "steps" in tutorial["section_roles"]
    # 注册表与目录 API 口径一致
    assert [item["key"] for item in article_type_catalog()["types"]] == keys


def test_writing_template_routing_and_normalization():
    assert writing_template_for_type("project_recommendation") == "article_recommend"
    assert writing_template_for_type("product_experience") == "article_recommend"
    assert writing_template_for_type("tutorial") == "article_tutorial"
    assert writing_template_for_type("deep_analysis") == "technical"
    assert writing_template_for_type("hot_take") == "article"
    assert writing_template_for_type("") == "article"
    assert normalize_article_type("technical") == "deep_analysis"
    assert normalize_article_type("opinion") == "opinion_commentary"


async def test_explicit_type_skips_model_selection_and_routes_template(
    client, mock_provider
):
    run_id = await _create_run(client, article_type="tutorial")
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    # 显式指定已知类型：不调用模型选择类型
    assert "article_type_select" not in mock_provider.calls
    selection = run["stage_outputs"]["article_type_selection"]
    assert selection["article_type"] == "tutorial"
    assert selection["source"] == "explicit"
    assert run["config_snapshot"]["article_type"] == "tutorial"
    assert run["config_snapshot"]["article_type_source"] == "explicit"
    assert run["config_snapshot"]["article_type_profile"]["key"] == "tutorial"
    assert run["config_snapshot"]["article_type_plan"]["source"] == "explicit"
    assert run["config_snapshot"]["effective_style"]["article_type"] == "tutorial"

    # 写作模板按类型路由
    writing = run["stage_outputs"]["writing"]
    assert writing["template_key"] == "article_tutorial"
    writing_prompts = mock_provider.prompts.get("writing", [])
    assert writing_prompts
    assert all("技术教程类" in prompt for prompt in writing_prompts)

    # 大纲章节角色包含教程类型角色
    roles = {
        section.get("section_role_type")
        for section in run["stage_outputs"]["outline"]["sections"]
    }
    assert roles & {"opening", "prerequisites", "steps", "verification"}

    # 最终校验报告包含文章类型与类型内容检查
    final = run["stage_outputs"]["final_validation"]
    type_report = final["checks"]["article_type"]
    assert type_report["article_type"] == "tutorial"
    assert type_report["source"] == "explicit"
    assert isinstance(type_report["content_checks"], dict)
    assert type_report["content_checks"]["article_type"] == "tutorial"


async def test_auto_type_selection_uses_provider(client, mock_provider):
    # 用户明确要求教程才选 tutorial；素材里的 pip install 不能代替用户意图
    run_id = await _create_run(client, instruction="写一篇安装和使用教程")
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert "article_type_select" in mock_provider.calls
    selection = run["stage_outputs"]["article_type_selection"]
    assert selection["source"] == "auto"
    assert selection["article_type"] == "tutorial"
    assert selection["model_used"] is True
    assert selection["confidence"] > 0
    assert selection["alternatives"]
    assert run["config_snapshot"]["article_type"] == "tutorial"
    assert run["config_snapshot"]["article_type_source"] == "auto"
    assert run["stage_outputs"]["writing"]["template_key"] == "article_tutorial"


async def test_auto_type_selection_fallback_on_invalid_output(client, scripted_provider):
    run_id = await _create_run(client)
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    selection = run["stage_outputs"]["article_type_selection"]
    # ScriptedProvider 对未知阶段返回 "OK"：容错兜底为确定性推断
    assert selection["source"] == "default"
    assert selection.get("fallback") is True
    assert selection["article_type"]
    assert selection["confidence"] == 0.5


async def test_same_material_two_types_produce_different_outputs(client, mock_provider):
    recommend_id = await _create_run(client, article_type="project_recommendation")
    tutorial_id = await _create_run(client, article_type="tutorial")
    recommend_run = await _wait_run(client, recommend_id)
    tutorial_run = await _wait_run(client, tutorial_id)
    assert recommend_run["status"] == "SUCCESS", recommend_run.get("error_message")
    assert tutorial_run["status"] == "SUCCESS", tutorial_run.get("error_message")

    recommend_roles = {
        section.get("section_role_type")
        for section in recommend_run["stage_outputs"]["outline"]["sections"]
    }
    tutorial_roles = {
        section.get("section_role_type")
        for section in tutorial_run["stage_outputs"]["outline"]["sections"]
    }
    assert recommend_roles != tutorial_roles
    assert recommend_roles & {"capability_evidence", "tradeoff", "fit_boundary"}
    assert tutorial_roles & {"prerequisites", "steps", "verification"}

    writing_prompts = mock_provider.prompts.get("writing", [])
    recommend_prompts = [p for p in writing_prompts if "推荐 / 体验类" in p]
    tutorial_prompts = [p for p in writing_prompts if "技术教程类" in p]
    assert recommend_prompts
    assert tutorial_prompts
    assert all("技术教程类" not in p for p in recommend_prompts)
    assert all("推荐 / 体验类" not in p for p in tutorial_prompts)

    recommend_content = (
        recommend_run["stage_outputs"]["final_validation"].get("content")
        or recommend_run["stage_outputs"]["article_assembly"]["content"]
    )
    tutorial_content = (
        tutorial_run["stage_outputs"]["final_validation"].get("content")
        or tutorial_run["stage_outputs"]["article_assembly"]["content"]
    )
    assert recommend_content != tutorial_content
    assert "采用条件与适用边界" in recommend_content
    assert "可执行的步骤与验证方式" in tutorial_content

    # 类型内容检查：教程缺少代码块/步骤时给出提示（只提示不阻断）
    check = article_type_content_checks("这是一篇没有代码块的泛泛介绍。", "tutorial")
    assert check["article_type"] == "tutorial"
    assert check["ok"] is False
    assert check["warnings"]


async def test_style_polish_runs_with_effective_style_and_skips_faithful(
    client, mock_provider
):
    # 配置作者显式风格（emoji_level=none）→ 有效风格非空 → style_polish 执行
    resp = await client.put(
        "/api/v1/branding",
        json={"emoji_level": "none", "colloquial_level": "low"},
    )
    assert resp.status_code == 200, resp.text

    run_id = await _create_run(client, article_type="tutorial")
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    polish = run["stage_outputs"]["style_polish"]
    assert polish["skipped"] is False
    assert "emoji_level" in polish["style_fields"]
    assert polish["emoji_level"] == "none"
    assert run["config_snapshot"]["effective_style"]["effective_style"]["emoji_level"] == "none"
    assert run["config_snapshot"]["effective_style"]["sources"]["emoji_level"] == "author_explicit"
    assert "style_polish" in mock_provider.calls
    polish_prompts = mock_provider.prompts.get("style_polish", [])
    assert polish_prompts
    assert all("表达基线" in prompt for prompt in polish_prompts)
    # 最终校验报告包含结构化风格检查
    style_report = run["stage_outputs"]["final_validation"]["style"]
    assert style_report["article_type"] == "tutorial"
    assert "metrics" in style_report
    assert "issues" in style_report

    # faithful 模式：style_polish 直接跳过，不调用模型
    faithful_id = await _create_run(client, mode="faithful", article_type="tutorial")
    faithful_run = await _wait_run(client, faithful_id)
    assert faithful_run["status"] == "SUCCESS", faithful_run.get("error_message")
    assert faithful_run["stage_outputs"]["style_polish"]["skipped"] is True
    assert faithful_run["stage_outputs"]["style_polish"]["reason"] == "faithful"


async def test_regenerate_run_article_type_override_and_inherit(client, mock_provider):
    run_id = await _create_run(client, article_type="project_recommendation")
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")

    # 覆盖文章类型为 tutorial
    resp = await client.post(
        f"/api/v1/pipeline/runs/{run_id}/regenerate",
        json={"article_type": "tutorial"},
    )
    assert resp.status_code == 200, resp.text
    new_run_id = resp.json()["run"]["id"]
    new_run = await _wait_run(client, new_run_id)
    assert new_run["status"] == "SUCCESS", new_run.get("error_message")
    assert new_run["config_snapshot"]["article_type"] == "tutorial"
    assert new_run["config_snapshot"]["article_type_source"] == "explicit"
    assert new_run["stage_outputs"]["article_type_selection"]["source"] == "explicit"
    assert new_run["stage_outputs"]["writing"]["template_key"] == "article_tutorial"

    # 不传 article_type：沿用上一次（tutorial）
    resp2 = await client.post(
        f"/api/v1/pipeline/runs/{new_run_id}/regenerate", json={}
    )
    assert resp2.status_code == 200, resp2.text
    inherited = await _wait_run(client, resp2.json()["run"]["id"])
    assert inherited["status"] == "SUCCESS", inherited.get("error_message")
    assert inherited["config_snapshot"]["article_type"] == "tutorial"
    assert inherited["config_snapshot"]["article_type_source"] == "explicit"
