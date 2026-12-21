"""Prompt 在线调试与变量注入检查测试（Task 2）。

覆盖：
- 测试渲染纯本地执行：不调用模型、不写数据库、版本标识与生效模板一致；
- 变量类型/说明/实际值/字符长度/模板引用/传入/为空/截断/未使用/缺失检查；
- 调用点契约来自真实调用代码（writing / deai / quality_review / quality_revise / titles）；
- 语法错误与运行期错误与正常渲染明确区分；
- 示例变量可渲染全部内置模板。
"""

from __future__ import annotations

import jinja2
import jinja2.meta
import pytest

from mediaflow.pipeline import prompts as prompts_mod
from mediaflow.pipeline.prompt_variables import (
    TEMPLATE_VARIABLES,
    sample_variables,
)

_JINJA_BUILTINS = {
    "range",
    "dict",
    "lipsum",
    "cycler",
    "joiner",
    "namespace",
    "loop",
    "self",
    "super",
}


@pytest.fixture()
def debug_prompts_dir(tmp_path, monkeypatch):
    directory = tmp_path / "prompts"
    directory.mkdir()
    (directory / "probe.j2").write_text(
        "[mediaflow-stage:probe]\n值:{{ value }}\n", encoding="utf-8"
    )
    monkeypatch.setattr(prompts_mod, "PROMPTS_DIR", directory)
    return directory


def _row(payload: dict, name: str) -> dict:
    for row in payload["variable_rows"]:
        if row["name"] == name:
            return row
    raise AssertionError(f"变量行不存在: {name}")


async def test_debug_render_deai_is_local_only_and_reports_variables(client, scripted_provider):
    response = await client.post("/api/v1/prompts/deai/debug-render", json={})
    assert response.status_code == 200
    data = response.json()

    # 明确标注测试渲染，不伪装成模型调用
    assert data["test_render"] is True
    assert data["model_called"] is False
    assert "不会调用任何模型" in data["disclaimer"]
    assert scripted_provider.calls == []

    # 原始模板 / 版本 / 最终渲染结果彼此独立可辨
    assert data["template_content"].startswith("[mediaflow-stage:deai]")
    assert data["template_version"].startswith("deai@")
    assert data["render_error"] is None
    assert data["rendered"]
    assert "本地优先让内容资产可控" in data["rendered"]
    assert data["rendered_chars"] == len(data["rendered"])

    # 变量类型 / 实际值 / 字符长度 / 是否引用 / 是否传入
    article = _row(data, "article")
    assert article["type"] == "markdown"
    assert article["type_label"] == "Markdown 文本"
    assert article["referenced"] is True
    assert article["passed"] is True
    assert article["input_source"] == "test_input"
    assert article["empty"] is False
    assert article["value_chars"] > 0
    assert article["value_type"] == "str"
    assert "本地优先" in article["value_preview"]
    assert article["unused"] is False
    assert article["missing"] is False

    # deai 阶段实际调用点检查通过（模板引用变量全部由调用方传入）
    assert data["checks"]["missing"] == []
    assert data["checks"]["caller_missing"] == []
    assert data["checks"]["caller_unused"] == []
    assert len(data["call_sites"]) == 1
    site = data["call_sites"][0]
    assert site["id"] == "stages.py::stage_deai"
    assert site["ok"] is True
    assert data["catalog_known"] is True


async def test_debug_render_checks_missing_empty_unused_and_truncated(client):
    response = await client.post(
        "/api/v1/prompts/deai/debug-render",
        json={
            "variables": {
                "article": "字" * 30001,
                "chunk_index": "",
                "extra_unused": "hello",
            }
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["used_sample_defaults"] is False
    assert data["rendered"] is not None

    checks = data["checks"]
    # 模板需要但未传入的变量（style_rules / style_context 由 PromptManager 自动注入，不算缺失）
    for name in (
        "chunk_total",
        "author_style_guidance",
        "style_guard_guidance",
        "style_habits_guidance",
        "author_style_context",
    ):
        assert name in checks["missing"]
    assert "style_rules" not in checks["missing"]
    assert "style_context" not in checks["missing"]

    # 传入但为空
    assert "chunk_index" in checks["empty"]
    chunk_index = _row(data, "chunk_index")
    assert chunk_index["passed"] is True
    assert chunk_index["empty"] is True
    assert chunk_index["value_chars"] == 0

    # 传入但模板未引用
    assert "extra_unused" in checks["unused"]
    extra = _row(data, "extra_unused")
    assert extra["in_catalog"] is False
    assert extra["referenced"] is False
    assert extra["unused"] is True
    assert extra["description"]

    # 超过调用点截断上限
    assert "article" in checks["truncated"]
    article = _row(data, "article")
    assert article["truncated"] is True
    assert article["truncation_limit"] == 30000
    assert "30000" in article["truncation_note"]
    assert article["value_chars"] == 30001

    # 缺失变量行同时标出 missing 与未传入
    missing_row = _row(data, "chunk_total")
    assert missing_row["passed"] is False
    assert missing_row["missing"] is True
    assert missing_row["input_source"] == "missing"
    assert missing_row["value_chars"] == 0

    # 模板未引用且未传入的自动注入变量不刷屏
    names = {row["name"] for row in data["variable_rows"]}
    assert "style_rules" not in names
    assert any("未传入的变量" in warning for warning in data["warnings"])


async def test_debug_render_writing_contract_comes_from_actual_call_sites(client):
    response = await client.post("/api/v1/prompts/article/debug-render", json={})
    assert response.status_code == 200
    data = response.json()

    names = {row["name"] for row in data["variable_rows"]}
    # 用户点名的写作变量 + 实际调用点变量
    for name in (
        "style_context",
        "style_rules",
        "author_style_context",
        "writing_context",
        "article_type",
        "outline",
        "facts",
        "material",
        "targeted_evidence",
    ):
        assert name in names, name
    assert "article_type_plan" not in names  # 不是实际调用点变量，不得按名称猜测

    # 实际调用点：stage_writing(article)
    assert data["call_sites"][0]["id"] == "stages.py::stage_writing(article)"
    assert data["checks"]["missing"] == []
    assert data["checks"]["caller_missing"] == []
    # 调用方传了但 article 模板未引用的变量会被明确报出
    assert "narrative_plan" in data["checks"]["caller_unused"]
    assert _row(data, "narrative_plan")["unused"] is True
    assert _row(data, "narrative_plan")["referenced"] is False
    # 模板引用且调用方传入
    assert _row(data, "material")["referenced"] is True
    assert _row(data, "material")["truncation_limit"] == 12000
    assert _row(data, "facts")["type"] == "json_string"


async def test_debug_render_quality_review_and_revise_call_site_gaps(client):
    review = (
        await client.post("/api/v1/prompts/quality_review/debug-render", json={})
    ).json()
    assert review["checks"]["missing"] == []
    assert review["checks"]["caller_missing"] == []
    assert "whole_article_review" in review["checks"]["caller_unused"]
    assert _row(review, "whole_article_review")["referenced"] is False
    assert review["call_sites"][0]["id"] == "stages.py::stage_quality_review"

    revise = (
        await client.post("/api/v1/prompts/quality_revise/debug-render", json={})
    ).json()
    sites = {site["id"]: site for site in revise["call_sites"]}
    stage_site = sites["stages.py::stage_quality_revise"]
    service_site = sites["quality/service.py::QualityService.revise"]
    assert stage_site["missing"] == []
    assert stage_site["ok"] is False  # 有调用方传入但模板未引用的变量
    # 服务调用点缺少模板需要的变量（真实调用缺口）
    for name in (
        "editorial_revisions",
        "fulltext_edit_plan",
        "narrative_guidance",
        "whole_article_prompt",
        "project_editorial_guidance",
        "author_voice",
    ):
        assert name in service_site["missing"]
    assert "editorial_revisions" in revise["checks"]["caller_missing"]

    # 按服务调用点实际传入的变量渲染：不报错，但缺失变量明确列出
    only_service_vars = {
        "title": "示例标题",
        "instructions": "（无）",
        "issues_json": "[]",
        "facts_json": "[]",
        "claims_json": "[]",
        "content": "正文内容",
    }
    partial = (
        await client.post(
            "/api/v1/prompts/quality_revise/debug-render",
            json={"variables": only_service_vars},
        )
    ).json()
    assert partial["render_error"] is None
    assert "正文内容" in partial["rendered"]
    assert "editorial_revisions" in partial["checks"]["missing"]
    assert "author_style_context" in partial["checks"]["missing"]


async def test_debug_render_titles_reports_service_call_site_gaps(client):
    data = (await client.post("/api/v1/prompts/titles/debug-render", json={})).json()
    sites = {site["id"]: site for site in data["call_sites"]}
    assert sites["stages.py::stage_title_generation"]["missing"] == []
    assert "project_editorial_guidance" in sites["ai_service.py::generate_titles_for_article"]["missing"]
    assert "writing_context" in sites["ai_service.py::generate_titles_for_article"]["missing"]
    assert "writing_context" in sites["pipeline_service.py::regenerate_titles"]["missing"]
    assert "project_editorial_guidance" in data["checks"]["caller_missing"]


async def test_debug_render_does_not_write_db_and_uses_saved_version(
    client, debug_prompts_dir
):
    versions_before = (await client.get("/api/v1/prompts/probe/versions")).json()
    assert versions_before == []

    first = (
        await client.post(
            "/api/v1/prompts/probe/debug-render",
            json={"variables": {"value": "hello"}},
        )
    ).json()
    assert first["rendered"] == "[mediaflow-stage:probe]\n值:hello"
    assert first["db_version"] == 0
    assert ":dbv" not in first["template_version"]
    # 调试渲染不写库：没有版本记录，也没有 seed 模板行
    assert (await client.get("/api/v1/prompts/probe/versions")).json() == []

    saved = await client.put(
        "/api/v1/prompts/probe", json={"content": "[mediaflow-stage:probe]\n用户版:{{ value }}"}
    )
    assert saved.status_code == 200
    second = (
        await client.post(
            "/api/v1/prompts/probe/debug-render",
            json={"variables": {"value": "world"}},
        )
    ).json()
    assert second["rendered"] == "[mediaflow-stage:probe]\n用户版:world"
    assert second["db_version"] == 1
    assert second["template_version"].endswith(":dbv1")
    assert "用户版" in second["template_content"]
    # 调试渲染没有新增版本记录
    versions_after = (await client.get("/api/v1/prompts/probe/versions")).json()
    assert [item["version"] for item in versions_after] == [1]


async def test_debug_render_syntax_and_runtime_errors_are_explicit(
    client, debug_prompts_dir
):
    (debug_prompts_dir / "bad.j2").write_text("{% if broken %}", encoding="utf-8")
    bad = (await client.post("/api/v1/prompts/bad/debug-render", json={})).json()
    assert bad["rendered"] is None
    assert bad["render_error"]["type"] == "syntax_error"
    assert "语法" in bad["render_error"]["message"]
    assert bad["template_content"] == "{% if broken %}"

    (debug_prompts_dir / "runtime.j2").write_text(
        "{% for item in count %}{{ item }}{% endfor %}", encoding="utf-8"
    )
    runtime = (
        await client.post(
            "/api/v1/prompts/runtime/debug-render",
            json={"variables": {"count": 5}},
        )
    ).json()
    assert runtime["rendered"] is None
    assert runtime["render_error"]["type"] == "runtime_error"
    assert "TypeError" in runtime["render_error"]["message"]
    assert "count" in runtime["template_variables"]
    assert _row(runtime, "count")["value_type"] == "int"

    missing_template = await client.post("/api/v1/prompts/not-exist/debug-render", json={})
    assert missing_template.status_code == 404
    bad_body = await client.post(
        "/api/v1/prompts/probe/debug-render", json={"variables": ["not", "a", "dict"]}
    )
    assert bad_body.status_code == 422


async def test_debug_render_auto_injected_vars_and_author_style_fallback(
    client, debug_prompts_dir
):
    (debug_prompts_dir / "auto.j2").write_text(
        "[mediaflow-stage:auto]\n值:{{ value }}|规则:{{ style_rules }}|上下文:{{ style_context }}",
        encoding="utf-8",
    )
    data = (
        await client.post(
            "/api/v1/prompts/auto/debug-render",
            json={
                "variables": {
                    "value": "V",
                    "style_rules": "RULE",
                    "author_style_context": "【作者风格统一约束】统一规则ABC",
                },
                "style_context": "CTX",
            },
        )
    ).json()
    assert data["render_error"] is None
    assert data["style_rules_effective"] == "RULE"
    assert data["style_context_effective"] == "CTX"
    # 模板无 author_style_context 占位符时与 render() 一样兜底注入
    assert data["author_style_fallback_injected"] is True
    assert "值:V|规则:RULE|上下文:CTX" in data["rendered"]
    assert "【作者风格统一约束】统一规则ABC" in data["rendered"]
    assert data["rendered"].split("\n")[0] == "[mediaflow-stage:auto]"

    style_rules_row = _row(data, "style_rules")
    assert style_rules_row["input_source"] == "test_input"
    assert style_rules_row["referenced"] is True
    style_context_row = _row(data, "style_context")
    assert style_context_row["input_source"] == "prompt_manager"
    assert style_context_row["auto_injected"] is True
    assert style_context_row["value_chars"] == 3
    fallback_row = _row(data, "author_style_context")
    assert fallback_row["fallback_injected"] is True
    assert "author_style_context" not in data["checks"]["unused"]


async def test_prompt_variable_contracts_cover_all_templates_and_samples_render():
    prompts_dir = prompts_mod.PROMPTS_DIR
    files = {path.stem: path.read_text(encoding="utf-8") for path in prompts_dir.glob("*.j2")}
    assert files, "未找到内置 Prompt 模板"
    assert sorted(files) == sorted(TEMPLATE_VARIABLES), "变量契约与模板文件必须一一对应"

    env = jinja2.Environment(undefined=jinja2.ChainableUndefined)
    for key, source in files.items():
        contract = TEMPLATE_VARIABLES[key]
        specs = contract["variables"]
        refs = sorted(
            jinja2.meta.find_undeclared_variables(env.parse(source)) - _JINJA_BUILTINS
        )
        missing_specs = [name for name in refs if name not in specs]
        assert not missing_specs, f"{key} 模板变量缺少契约说明: {missing_specs}"
        for site in contract["call_sites"]:
            unknown = [name for name in site["variables"] if name not in specs]
            assert not unknown, f"{key} 调用点 {site['id']} 变量未登记: {unknown}"
        sample = sample_variables(key)
        missing_sample = [name for name in refs if name not in sample]
        assert not missing_sample, f"{key} 示例变量缺少模板引用变量: {missing_sample}"
        # 示例变量必须能独立完成渲染（不能伪装成需要模型调用）
        env.from_string(source).render(**sample)

    # 重点阶段必须有真实调用点记录
    for key in ("deai", "quality_review", "quality_revise", "article"):
        assert TEMPLATE_VARIABLES[key]["call_sites"], key
    # 历史模板 style_import 无现役调用方
    assert TEMPLATE_VARIABLES["style_import"]["call_sites"] == []


async def test_debug_run_calls_model_and_returns_usage_without_writing(client):
    """Prompt 单阶段调试：真实调用模型（当前配置），返回输出与 Token，不写库。"""
    payload = (
        await client.post(
            "/api/v1/prompts/quality_review/debug-render", json={}
        )
    ).json()
    assert payload["model_called"] is False

    resp = await client.post(
        "/api/v1/prompts/quality_review/debug-run",
        json={"model": "debug-model-x", "max_tokens": 512},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["model_called"] is True
    assert data["model_output"]
    assert data["rendered"] == payload["rendered"]
    assert data["model_params"]["max_tokens"] == 512
    assert data["model_params"]["model_override"] == "debug-model-x"
    assert data["input_tokens"] is not None and data["output_tokens"] is not None
    assert data["latency_ms"] >= 0
    # 不写库：生效版本与 Hash 不变
    after = (
        await client.post("/api/v1/prompts/quality_review/debug-render", json={})
    ).json()
    assert after["content_hash"] == payload["content_hash"]
    assert after["db_version"] == payload["db_version"]
