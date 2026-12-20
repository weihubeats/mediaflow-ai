"""GitHub 素材的文章类型识别：用户意图优先，来源丰富度不得提升技术深度。

覆盖 OpenIDEA（https://github.com/l0ng-ai/openidea）在以下输入下的类型识别：
- 仅 GitHub URL / 介绍亮点和使用价值 → project_recommendation；
- 深入分析 Rust 架构 → deep_analysis；
- 安装和使用教程 → tutorial；
- 为什么比 IDEA 快（机制解读）/ 行业趋势解读 → 按用户意图区分；
并覆盖模型异常、超时、JSON 解析失败、显式类型与旧别名兼容。
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest

from mediaflow.pipeline.article_types import infer_article_type
from tests.test_pipeline import ScriptedProvider

OPENIDEA_URL = "https://github.com/l0ng-ai/openidea"
OPENIDEA_MATERIAL = f"""来源：{OPENIDEA_URL}
README：OpenIDEA 是团队知识库检索工具，支持文本/图片/音频多模态检索。
在 100 个节点测试集上查询延迟低于 80ms；核心模块位于 src/index、src/search。
系统采用 Rust 编写，包含采集层、索引层与服务层，索引层实现倒排索引与向量索引。
安装方式：cargo install openidea；启动方式：openidea serve。
仓库包含 120 个源码文件，README 有 6000 字，源码研究证据非常充分。
"""


def _selection_hook(article_type: str):
    """模拟模型读取 Prompt 后按用户意图输出类型；同时校验 Prompt 未把 GitHub 当深度信号。"""

    def hook(prompt: str) -> str:
        assert OPENIDEA_URL in prompt
        assert "GitHub 只是素材来源" in prompt
        assert "用户指令：" in prompt
        instruction = re.search(r"用户指令：([^\n]*)", prompt)
        assert instruction is not None
        return json.dumps(
            {
                "article_type": article_type,
                "confidence": 0.9,
                "rationale": "按用户意图选择",
                "alternatives": [],
                "type_fit": {"warnings": []},
            },
            ensure_ascii=False,
        )

    return hook


@pytest.fixture()
def provider_factory(monkeypatch):
    """按需替换 runner 的 Provider，并记录调用。"""
    created: list[ScriptedProvider] = []

    def factory(*, hooks=None, fail_stages=None) -> ScriptedProvider:
        provider = ScriptedProvider(hooks=hooks or {}, fail_stages=fail_stages or set())
        import mediaflow.pipeline.runner as runner_mod

        monkeypatch.setattr(runner_mod, "build_provider", lambda _config: provider)
        created.append(provider)
        return provider

    return factory


async def _wait_run(client, run_id: str, timeout: float = 40.0) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    run: dict = {}
    while asyncio.get_running_loop().time() < deadline:
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
        await asyncio.sleep(0.05)
    return run


async def _create_run(client, *, instruction: str = "", **overrides) -> str:
    body = {
        "mode": "creative",
        "instruction": instruction,
        "manual_text": OPENIDEA_MATERIAL,
        "manual_title": "OpenIDEA 知识库检索",
        "target_words": 800,
    }
    body.update(overrides)
    resp = await client.post("/api/v1/pipeline/runs", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["run"]["id"]


async def _run_selection(
    client, provider_factory, *, instruction: str, expected: str, **overrides
) -> dict:
    provider = provider_factory(hooks={"article_type_select": _selection_hook(expected)})
    run_id = await _create_run(client, instruction=instruction, **overrides)
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert provider.prompts.get("article_type_select"), "类型选择阶段应调用模型"
    return run


# ---- 一、确定性兜底（infer_article_type）----


def test_infer_article_type_uses_intent_not_github_source_richness():
    github_kwargs = {
        "has_github": True,
        "source_type": "github",
        "material_text": OPENIDEA_MATERIAL,
    }
    # 仅 GitHub URL / 介绍亮点与价值：无深度意图 → 项目推荐
    assert infer_article_type("creative", instruction=OPENIDEA_URL, **github_kwargs) == (
        "project_recommendation"
    )
    assert infer_article_type(
        "creative",
        instruction=f"{OPENIDEA_URL}，介绍项目亮点和使用价值",
        **github_kwargs,
    ) == "project_recommendation"
    assert infer_article_type("creative", **github_kwargs) == "project_recommendation"

    # 明确意图优先
    assert infer_article_type(
        "creative", instruction=f"{OPENIDEA_URL}，深入分析 Rust 架构", **github_kwargs
    ) == "deep_analysis"
    assert infer_article_type(
        "creative", instruction=f"{OPENIDEA_URL}，写一篇安装和使用教程", **github_kwargs
    ) == "tutorial"
    assert infer_article_type(
        "creative", instruction=f"{OPENIDEA_URL}，分析它为什么比 IDEA 快", **github_kwargs
    ) == "deep_analysis"
    assert infer_article_type(
        "creative",
        instruction=f"{OPENIDEA_URL}，从行业趋势解读它比 IDEA 快意味着什么",
        **github_kwargs,
    ) == "hot_take"

    # 用户显式选择的 creative/technical 模式仍按旧语义兜底（技术解析 → deep）
    assert infer_article_type("technical", **github_kwargs) == "deep_analysis"


# ---- 二、实际执行路径：同一素材按用户意图得到不同类型 ----


@pytest.mark.parametrize(
    ("instruction", "expected", "narrative"),
    [
        (OPENIDEA_URL, "project_recommendation", "project_intro"),
        (f"{OPENIDEA_URL}，介绍项目亮点和使用价值", "project_recommendation", "project_intro"),
        (f"{OPENIDEA_URL}，深入分析 Rust 架构", "deep_analysis", "github_deep_dive"),
        (f"{OPENIDEA_URL}，写一篇安装和使用教程", "tutorial", "technical_explainer"),
        (f"{OPENIDEA_URL}，分析它为什么比 IDEA 快", "deep_analysis", "github_deep_dive"),
        (
            f"{OPENIDEA_URL}，从行业趋势解读它比 IDEA 快意味着什么",
            "hot_take",
            "industry_trend",
        ),
    ],
)
async def test_openidea_intent_selection_through_pipeline(
    client, provider_factory, instruction, expected, narrative
):
    run = await _run_selection(
        client, provider_factory, instruction=instruction, expected=expected
    )
    selection = run["stage_outputs"]["article_type_selection"]
    assert selection["article_type"] == expected
    assert selection["source"] == "auto"
    assert selection["model_used"] is True

    snapshot = run["config_snapshot"]
    assert snapshot["article_type"] == expected
    # 关键：叙述执行维度也必须跟随最终类型，不能停留在创建时按 GitHub 素材推断的 deep dive
    assert snapshot["narrative_type"] == narrative
    assert selection["article_type"] == expected


# ---- 三、模型失败 / 超时 / 非法 JSON 的确定性兜底 ----


async def test_provider_exception_falls_back_to_intent(client, provider_factory):
    def boom(_prompt: str) -> str:
        raise RuntimeError("模拟模型调用失败")

    provider = provider_factory(hooks={"article_type_select": boom})
    run_id = await _create_run(
        client, instruction=f"{OPENIDEA_URL}，深入分析 Rust 架构"
    )
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert "article_type_select" in provider.calls

    selection = run["stage_outputs"]["article_type_selection"]
    assert selection["source"] == "default"
    assert selection["fallback"] is True
    assert "模型调用失败" in selection["fallback_reason"]
    assert selection["article_type"] == "deep_analysis"


async def test_json_parse_failure_falls_back_to_intent(client, provider_factory):
    provider_factory(hooks={"article_type_select": lambda _prompt: "{not-valid-json"})
    run_id = await _create_run(client, instruction=f"{OPENIDEA_URL}，写安装教程")
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    selection = run["stage_outputs"]["article_type_selection"]
    assert selection["source"] == "default"
    assert selection["fallback"] is True
    assert "JSON" in selection["fallback_reason"]
    assert selection["article_type"] == "tutorial"


async def test_timeout_falls_back_to_project_recommendation(client, provider_factory):
    def timeout(_prompt: str) -> str:
        raise TimeoutError("模拟模型超时")

    provider = provider_factory(hooks={"article_type_select": timeout})
    run_id = await _create_run(client, instruction=OPENIDEA_URL)
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    selection = run["stage_outputs"]["article_type_selection"]
    assert selection["source"] == "default"
    assert selection["fallback"] is True
    assert selection["article_type"] == "project_recommendation"
    assert provider.calls.count("article_type_select") >= 1


# ---- 四、显式类型与旧别名最高优先级 ----


@pytest.mark.parametrize(
    ("alias", "instruction", "expected", "narrative"),
    [
        ("technical", "深入分析 Rust 架构", "deep_analysis", "github_deep_dive"),
        ("project_intro", "深入分析 Rust 架构", "project_recommendation", "project_intro"),
        ("教程", "深入分析 Rust 架构", "tutorial", "technical_explainer"),
    ],
)
async def test_explicit_type_and_legacy_alias_override_intent(
    client, provider_factory, alias, instruction, expected, narrative
):
    provider = provider_factory()
    run_id = await _create_run(
        client, instruction=instruction, article_type=alias
    )
    run = await _wait_run(client, run_id)
    assert run["status"] == "SUCCESS", run.get("error_message")
    assert "article_type_select" not in provider.calls

    selection = run["stage_outputs"]["article_type_selection"]
    assert selection["article_type"] == expected
    assert selection["source"] == "explicit"
    assert selection["model_used"] is False
    snapshot = run["config_snapshot"]
    assert snapshot["article_type"] == expected
    assert snapshot["article_type_source"] == "explicit"
    assert snapshot["narrative_type"] == narrative
