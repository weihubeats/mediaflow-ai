"""任务二：统一作者风格上下文测试。

覆盖：
- AuthorStyleContext 从 ctx 已有数据构建，9 个统一字段可独立渲染；
- 未配置作者时核心块为空（不污染老用户 Prompt）；
- 同一篇文章的 writing / style_polish / quality_revise / deai 完整 Prompt
  包含完全相同的「作者风格统一约束」核心块；
- deai Prompt 额外带五项作者风格保护（去机械化/不改事实/不删表达/不公文腔/不改立场）；
- final_validation 确定性报告携带同一份统一上下文（不参与评分）。
"""

from __future__ import annotations

import asyncio
import json

from mediaflow.branding.config import AUTHOR_BRAND_DEFAULTS
from mediaflow.pipeline.author_style_context import (
    AUTHOR_STYLE_CONTEXT_MARKER,
    DEAI_STYLE_PRESERVATION,
    AuthorStyleContext,
    build_author_style_context,
    build_author_style_text,
)
from mediaflow.pipeline.context import GenerationContext

MATERIAL = "这是一个性能优化工具的素材。顺序写速度提升 42%，默认开启 WAL 模式，适合读多写少的场景。"

BRAND = {
    **AUTHOR_BRAND_DEFAULTS,
    "author_name": "阿伟",
    "tone": "理性克制，先给结论",
    "opinion_style": "先判断再给依据",
    "technical_depth": "讲到实现细节与取舍",
    "judgment_tendency": "明确说适用与不适用",
    "opening_habit": "用具体问题切入",
    "ending_habit": "给明确判断，不写空泛展望",
    "title_preference": "具体克制",
    "colloquial_level": "high",
    "paragraph_length_preference": "short",
    "emoji_level": "low",
}


def _core_block(prompt: str) -> str:
    """从完整 Prompt 里抽出统一核心块（从 marker 到边界行结束）。"""
    start = prompt.index(AUTHOR_STYLE_CONTEXT_MARKER)
    end = prompt.index("【边界】", start)
    tail = prompt.index("\n", end)
    return prompt[start:tail].strip()


# ---- 单元测试：构建与渲染 ----


def test_author_style_context_fields_from_existing_sources():
    ctx = GenerationContext(
        run_id="test-unified-1",
        mode="creative",
        style_rules="不要使用「首先其次最后」",
        style_context="偏好直接给结论，少用铺垫",
        style_stable_habits=[
            {"trait": "常用短段落", "evidence_count": 4, "total_drafts": 5, "confidence": 0.8}
        ],
    )
    ctx.author_brand = dict(BRAND)
    ctx.writing_context = None  # 单测只用 author_brand + style_rules 通道

    unified = build_author_style_context(ctx)
    assert isinstance(unified, AuthorStyleContext)
    # 9 个字段中，配置来源的字段均有内容
    assert unified.colloquial_level
    assert "口语" in unified.colloquial_level
    assert unified.paragraph_length
    assert unified.emoji_level
    assert unified.opinion_expression
    assert unified.technical_explanation
    assert unified.expression_habits  # style_context + stable habits
    assert "历史风格画像" in unified.expression_habits
    assert "用户自定义禁止项" in unified.forbidden_expressions
    assert "不要使用" in unified.forbidden_expressions

    core = unified.render_core()
    for label in (
        "作者表达习惯", "口语化程度", "段落长度", "Emoji 使用程度", "标题习惯",
        "开头和结尾", "观点表达习惯", "技术解释方式", "禁止出现的表达方式",
    ):
        assert f"- {label}：" in core
    assert unified.render(stage="deai") == core + "\n\n" + DEAI_STYLE_PRESERVATION
    assert unified.render(stage="writing") == core


def test_author_style_context_empty_when_unconfigured():
    ctx = GenerationContext(run_id="test-unified-2", mode="creative")
    unified = build_author_style_context(ctx)
    # 无任何风格数据时核心块为空；注意 deep_analysis 类型基线可能非空，
    # 这里 ctx.article_type 为空、author_brand 为空，确保零影响。
    assert unified.render_core() == ""
    assert build_author_style_text(ctx) == ""


def test_deai_render_appends_five_preservation_rules():
    ctx = GenerationContext(run_id="test-unified-3", mode="creative", style_rules="不要写空话")
    ctx.author_brand = dict(BRAND)
    deai_text = build_author_style_text(ctx, stage="deai")
    assert AUTHOR_STYLE_CONTEXT_MARKER in deai_text
    assert "去 AI 味时的作者风格保护（五项必须同时满足）" in deai_text
    for phrase in (
        "去除机械化表达", "不改变事实和数据", "不删除作者个人表达习惯",
        "不把口语化改成公文风格", "不擅自改变文章立场",
    ):
        assert phrase in deai_text


# ---- 集成测试：同一篇文章的跨阶段 Prompt 对比 ----


async def test_render_injects_unified_block_when_db_template_lacks_placeholder(app, monkeypatch, tmp_path):
    """旧 DB 模板无占位符时，render 仍把统一约束注入（不改 DB、不重复注入）。"""
    from mediaflow.pipeline import prompts as prompts_mod
    from mediaflow.pipeline.prompts import PromptManager

    tmp = tmp_path / "prompts"
    tmp.mkdir()
    (tmp / "probe.j2").write_text("[mediaflow-stage:probe]\n旧模板无占位符", encoding="utf-8")
    monkeypatch.setattr(prompts_mod, "PROMPTS_DIR", tmp)

    manager = PromptManager(app.state.container.session_factory)
    block = "【作者风格统一约束（全流程一致；改写/润色/修订/去 AI 味时同样生效）】\n- 口语化程度：轻松口语"
    rendered, _ = await manager.render("probe", {"author_style_context": block})
    assert AUTHOR_STYLE_CONTEXT_MARKER in rendered
    assert "旧模板无占位符" in rendered
    assert rendered.index(AUTHOR_STYLE_CONTEXT_MARKER) < rendered.index("旧模板无占位符")
    # 幂等：模板已含标记时不重复注入
    (tmp / "probe.j2").write_text(
        "[mediaflow-stage:probe]\n{{ author_style_context }}\n正文", encoding="utf-8"
    )
    await manager.sync_from_file("probe")
    rendered2, _ = await manager.render("probe", {"author_style_context": block})
    assert rendered2.count(AUTHOR_STYLE_CONTEXT_MARKER) == 1
    assert "正文" in rendered2


async def _wait_run(client, run_id: str, timeout: float = 30.0) -> dict:
    for _ in range(int(timeout * 10)):
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
    return run


async def test_same_core_author_style_in_four_stage_prompts(client, scripted_provider):
    """writing / style_polish / quality_revise / deai 看到同一核心风格约束。"""
    # 作者显式风格 + 自定义规则，确保统一块非空
    resp = await client.put("/api/v1/branding", json=BRAND)
    assert resp.status_code == 200, resp.text
    resp = await client.put(
        "/api/v1/prompts/style-rules",
        json={"rules": "不要使用「首先其次最后」；不要写空泛展望"},
    )
    assert resp.status_code == 200, resp.text

    # 强制 quality_review 产出 issues → 触发 quality_revise
    scripted_provider.hooks["quality_review"] = lambda prompt: json.dumps(
        {"score": 6, "issues": ["请精简重复表达"], "suggestions": []}, ensure_ascii=False
    )

    def revise_hook(prompt: str) -> str:
        content = prompt.split("<<<ARTICLE>>>", 1)[1].split("<<<END_ARTICLE>>>", 1)[0].strip()
        return json.dumps(
            {"summary": "未改动", "revised_content": content, "applied_issue_ids": []},
            ensure_ascii=False,
        )

    scripted_provider.hooks["quality_revise"] = revise_hook

    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": MATERIAL,
            "manual_title": "性能优化工具实践",
            "target_words": 1200,
        },
    )
    assert resp.status_code == 200, resp.text
    run = await _wait_run(client, resp.json()["run"]["id"])
    assert run["status"] == "SUCCESS", run.get("error_message")

    prompts = scripted_provider.prompts
    assert prompts.get("writing"), "writing 阶段未产生 Prompt"
    assert prompts.get("style_polish"), "style_polish 阶段未产生 Prompt"
    assert prompts.get("quality_revise"), "quality_revise 阶段未产生 Prompt"
    assert prompts.get("deai"), "deai 阶段未产生 Prompt"

    # 每阶段的完整 Prompt 都带统一核心块，且逐字一致
    stages = ("writing", "style_polish", "quality_revise", "deai")
    cores = {stage: _core_block(prompts[stage][0]) for stage in stages}
    assert all(core for core in cores.values())
    assert len(set(cores.values())) == 1, "各阶段的作者风格核心约束不一致：" + json.dumps(
        {k: v[:120] for k, v in cores.items()}, ensure_ascii=False
    )

    # 关键字段在每个阶段都可见
    for stage in stages:
        prompt = prompts[stage][0]
        for label in (
            "作者表达习惯", "口语化程度", "段落长度", "Emoji 使用程度",
            "观点表达习惯", "技术解释方式", "禁止出现的表达方式",
        ):
            assert f"- {label}：" in prompt, f"{stage} 缺少作者风格字段 {label}"
        assert "轻松口语" in prompt, f"{stage} 未看到口语化程度约束"
        assert "用户自定义禁止项" in prompt, f"{stage} 未看到用户自定义禁止项"

    # deai 额外五项保护，其余阶段不必有
    deai_prompt = prompts["deai"][0]
    assert "去 AI 味时的作者风格保护（五项必须同时满足）" in deai_prompt
    for phrase in (
        "不改变事实和数据", "不删除作者个人表达习惯",
        "不把口语化改成公文风格", "不擅自改变文章立场",
    ):
        assert phrase in deai_prompt

    # final_validation 报告携带同一份统一上下文（确定性阶段，无 LLM Prompt）
    report = run["stage_outputs"]["final_validation"]["checks"]
    assert report["author_style_context"]["rendered"].startswith(AUTHOR_STYLE_CONTEXT_MARKER)
    assert set(report["author_style_context"]["fields"]) == {
        "expression_habits", "colloquial_level", "paragraph_length", "emoji_level",
        "title_habit", "opening_ending", "opinion_expression",
        "technical_explanation", "forbidden_expressions",
    }
