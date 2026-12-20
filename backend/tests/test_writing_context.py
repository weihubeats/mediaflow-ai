"""Prompt 02：作者身份与个人表达风格注入测试。

覆盖：
- WritingContext 构建 / 渲染 / 章节定位（开头只在第一章，结尾与签名只在最后一章）；
- 未配置时不产生任何强制开头；
- faithful 模式保持忠实原文，不注入身份/品牌；
- technical / summary 的模式边界；
- 类型/平台覆盖优先，不同文章类型使用不同配置；
- 生成记录快照：修改配置后新文章用新配置，旧文章记录不被覆盖；
- 风格示例优先同平台/同类型，并区分开头/观点/结尾；
- 虚构个人经历与重复自我介绍的确定性检测。
"""

from __future__ import annotations

import asyncio
import json

from mediaflow.branding.config import AUTHOR_BRAND_DEFAULTS, resolve_author_brand
from mediaflow.branding.writing_context import (
    WritingContext,
    build_writing_context,
)
from mediaflow.pipeline.validators import (
    detect_experience_fabrication,
    repeated_self_intro_warning,
)

BRAND_ON = {
    **AUTHOR_BRAND_DEFAULTS,
    "author_name": "阿伟",
    "author_bio": "写后端与数据库实践",
    "author_positioning": "一线后端工程师",
    "author_domains": "后端架构、数据库、AI 工程",
    "target_readers": "1-3 年后端开发者",
    "tone": "理性克制，先给结论",
    "first_person_style": "少用我，必要时用我倾向于",
    "opinion_style": "先判断再给依据",
    "technical_depth": "讲到实现细节与取舍",
    "judgment_tendency": "明确说适用与不适用",
    "allow_colloquial": True,
    "opening_habit": "用具体问题切入",
    "body_organization": "问题 → 方案比较 → 结论",
    "ending_habit": "给明确判断，不写空泛展望",
    "title_preference": "具体克制",
    "paragraph_length": "每段 3-5 句",
    "heading_style": "问题句小标题",
    "emphasis_style": "短句与并列对比",
    "opening_enabled": True,
    "opening_template": "大家好，我是 {{author_name}}。",
    "auto_apply_opening": True,
    "ending_enabled": True,
    "ending_template": "我是 {{author_name}}，我们下篇见。",
    "auto_apply_ending": True,
    "signature_enabled": True,
    "signature_template": "—— {{author_signature}}",
    "author_signature": "阿伟 · 写代码也写复盘",
}


def _ctx(**overrides) -> WritingContext:
    config = {**BRAND_ON, **overrides}
    return build_writing_context(
        config,
        mode=config.pop("_mode", "creative"),
        platform=config.pop("_platform", "wechat"),
        article_type=config.pop("_article_type", "technical"),
    )


# ---- WritingContext：身份 / 个性 / 习惯 / 品牌 ----


def test_unconfigured_writing_context_renders_nothing():
    ctx = build_writing_context({}, mode="creative", platform="generic")
    assert ctx.render(article_title="x", section_index=1, section_total=3) == ""


def test_configured_context_contains_identity_personality_preferences():
    rendered = _ctx().render(article_title="SQLite 实践", section_index=1, section_total=3)
    assert "【作者身份" in rendered
    assert "作者名称：阿伟" in rendered
    assert "作者定位：一线后端工程师" in rendered
    assert "目标读者：1-3 年后端开发者" in rendered
    assert "表达语气：理性克制" in rendered
    assert "技术解释深度：讲到实现细节与取舍" in rendered
    assert "允许适度口语化" in rendered
    assert "正文组织习惯：问题 → 方案比较 → 结论" in rendered
    assert "小标题风格：问题句小标题" in rendered


def test_opening_only_in_first_section_ending_and_signature_only_in_last():
    ctx = _ctx()
    first = ctx.render(article_title="t", section_index=1, section_total=4)
    middle = ctx.render(article_title="t", section_index=2, section_total=4)
    last = ctx.render(article_title="t", section_index=4, section_total=4)

    assert "固定开头（必须原样作为正文第一段" in first
    assert "大家好，我是 阿伟。" in first
    assert "固定结尾（" not in first
    assert "阿伟 · 写代码也写复盘" not in first
    assert "作者签名（只在全文最末尾出现一次" not in first

    assert "固定开头（" not in middle
    assert "固定结尾（" not in middle
    assert "作者签名（" not in middle
    assert "本章不是第一章" in middle
    assert "禁止再次自我介绍" in middle

    assert "固定开头（" not in last
    assert "固定结尾（必须原样作为本章最后一段）" in last
    assert "我是 阿伟，我们下篇见。" in last
    assert "作者签名（只在全文最末尾出现一次）" in last
    assert "阿伟 · 写代码也写复盘" in last


def test_no_forced_greeting_when_opening_disabled():
    ctx = _ctx(opening_enabled=False)
    rendered = ctx.render(article_title="t", section_index=1, section_total=2)
    assert "固定开头（" not in rendered
    assert "大家好，我是 阿伟。" not in rendered
    assert "不要机械套用" in rendered  # 明确要求自然开场


def test_no_fixed_opening_when_auto_apply_is_off():
    ctx = _ctx(auto_apply_opening=False)
    rendered = ctx.render(article_title="t", section_index=1, section_total=2)
    assert "固定开头（" not in rendered


def test_faithful_mode_never_injects_identity_or_brand():
    ctx = _ctx(_mode="faithful")
    rendered = ctx.render(article_title="t", section_index=1, section_total=4)
    assert "阿伟" not in rendered
    assert "固定开头（" not in rendered
    assert "固定结尾（" not in rendered
    assert "作者签名（" not in rendered
    assert "忠实模式红线" in rendered
    assert "不得改变原文技术含义" in rendered


def test_faithful_mode_with_only_brand_config_renders_nothing():
    config = {
        **AUTHOR_BRAND_DEFAULTS,
        "author_name": "阿伟",
        "opening_enabled": True,
        "auto_apply_opening": True,
    }
    ctx = build_writing_context(config, mode="faithful")
    assert ctx.render(article_title="t", section_index=1, section_total=3) == ""


def test_mode_boundaries_for_technical_and_summary():
    technical = _ctx(_mode="technical").render(article_title="t", section_index=2, section_total=3)
    assert "技术解析模式" in technical
    assert "方案比较" in technical
    summary = _ctx(_mode="summary").render(article_title="t", section_index=2, section_total=3)
    assert "摘要模式" in summary
    assert "解读部分" in summary


def test_article_type_override_changes_style():
    config = {
        **BRAND_ON,
        "article_type_overrides": {
            "opinion": {"tone": "更直接，先亮观点", "opening_template": "先说结论：{{article_title}}"},
        },
    }
    technical = resolve_author_brand(config, platform="wechat", article_type="technical")
    opinion = resolve_author_brand(config, platform="wechat", article_type="opinion")
    assert technical["tone"] == "理性克制，先给结论"
    assert opinion["tone"] == "更直接，先亮观点"
    tech_text = build_writing_context(technical, mode="creative").render(
        article_title="SQLite", section_index=1, section_total=2
    )
    opinion_text = build_writing_context(opinion, mode="creative").render(
        article_title="SQLite", section_index=1, section_total=2
    )
    assert "理性克制" in tech_text
    assert "更直接，先亮观点" in opinion_text
    assert "先说结论：SQLite" in opinion_text


# ---- 快照与记录不可变 ----


def test_snapshot_roundtrip_ignores_later_config_changes():
    ctx = _ctx()
    snapshot = ctx.to_dict()
    restored = WritingContext.from_dict(snapshot)
    assert restored is not None
    assert restored.author_profile["author_name"] == "阿伟"
    # 修改「配置」不影响已保存的快照
    changed = _ctx(author_name="新名字")
    assert changed.author_profile["author_name"] == "新名字"
    assert snapshot["author_profile"]["author_name"] == "阿伟"
    assert restored.render(article_title="t", section_index=1, section_total=2) == ctx.render(
        article_title="t", section_index=1, section_total=2
    )


# ---- 确定性检测：虚构经历 / 重复自我介绍 ----


def test_detect_fabricated_personal_experience():
    text = "我最近在生产环境用了这个方案，我测试了三天，我们团队上线后很稳定。"
    hits = detect_experience_fabrication(text)
    assert hits
    assert any("我最近" in hit or "我测试了" in hit for hit in hits)
    assert detect_experience_fabrication("这个方案适合读多写少的场景。") == []


def test_repeated_self_intro_detection():
    assert repeated_self_intro_warning("### 第二章\n\n大家好，我是阿伟。", "阿伟")
    assert repeated_self_intro_warning("### 第二章\n\n继续讨论 WAL 模式。", "阿伟") is None


# ---- 管线集成：Prompt 实际注入与快照记录 ----


async def _wait_run(client, run_id: str, timeout: float = 15.0) -> dict:
    run: dict = {}
    for _ in range(int(timeout * 10)):
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            return run
    return run


async def _save_brand(client, patch: dict) -> dict:
    resp = await client.put("/api/v1/branding", json=patch)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _run_generation(client, **payload) -> dict:
    body = {
        "mode": "creative",
        "manual_text": "这是一个性能优化工具的素材。顺序写速度提升 42%，默认开启 WAL 模式。",
        "manual_title": "性能优化工具",
        "target_words": 1500,
    }
    body.update(payload)
    resp = await client.post("/api/v1/pipeline/runs", json=body)
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    return await _wait_run(client, run_id)


async def test_writing_prompts_apply_brand_and_avoid_mid_article_intro(client, scripted_provider):
    await _save_brand(client, BRAND_ON)
    run = await _run_generation(client, platform="wechat", article_type="technical")
    assert run["status"] == "SUCCESS", run.get("error_message")

    prompts = scripted_provider.prompts["writing"]
    assert len(prompts) == 4
    # 第一章：固定开头
    assert "固定开头（必须原样作为正文第一段" in prompts[0] and "大家好，我是 阿伟。" in prompts[0]
    # 中间章节：没有固定开头/签名，并明确禁止重复自我介绍
    for middle in prompts[1:-1]:
        assert "固定开头（" not in middle
        assert "作者签名（" not in middle
        assert "本章不是第一章" in middle
    # 最后一章：固定结尾 + 签名
    assert "固定结尾（必须原样作为本章最后一段）" in prompts[-1] and "我是 阿伟，我们下篇见。" in prompts[-1]
    assert "作者签名（只在全文最末尾出现一次）" in prompts[-1] and "阿伟 · 写代码也写复盘" in prompts[-1]
    # 所有章节都带反虚构约束
    assert all("禁止虚构个人经历" in prompt for prompt in prompts)

    snapshot = run["config_snapshot"]
    assert snapshot["author_brand_snapshot"]["author_name"] == "阿伟"
    assert snapshot["writing_context"]["author_profile"]["author_name"] == "阿伟"
    assert snapshot["writing_context"]["mode"] == "creative"
    assert snapshot["platform"] == "wechat"
    assert snapshot["article_type"] == "deep_analysis"

    # 修改配置后旧运行记录不变
    await _save_brand(client, {**BRAND_ON, "author_name": "新名字", "tone": "更直接"})
    old = (await client.get(f"/api/v1/pipeline/runs/{run['id']}")).json()
    assert old["config_snapshot"]["author_brand_snapshot"]["author_name"] == "阿伟"
    assert old["config_snapshot"]["author_brand_snapshot"]["tone"] == "理性克制，先给结论"


async def test_new_runs_use_new_config_after_update(client, scripted_provider):
    await _save_brand(client, BRAND_ON)
    first = await _run_generation(client)
    assert first["status"] == "SUCCESS"

    await _save_brand(client, {**BRAND_ON, "author_name": "新名字"})
    scripted_provider.prompts.clear()
    second = await _run_generation(client)
    assert second["status"] == "SUCCESS"
    assert second["config_snapshot"]["author_brand_snapshot"]["author_name"] == "新名字"
    assert "新名字" in scripted_provider.prompts["writing"][0]
    assert first["config_snapshot"]["author_brand_snapshot"]["author_name"] == "阿伟"


async def test_faithful_prompts_exclude_identity_and_keep_original_text(client, scripted_provider):
    await _save_brand(client, BRAND_ON)
    run = await _run_generation(
        client,
        mode="faithful",
        manual_text="SQLite uses WAL mode by default. WAL improves concurrency for readers.",
    )
    assert run["status"] == "SUCCESS", run.get("error_message")
    prompts = scripted_provider.prompts["writing"]
    joined = "\n".join(prompts)
    assert "固定开头（" not in joined
    assert "固定结尾（" not in joined
    assert "作者签名（" not in joined
    assert "大家好，我是 阿伟" not in joined
    assert "阿伟 · 写代码也写复盘" not in joined
    assert "忠实模式红线" in joined
    assert "不得改变原文技术含义" in joined


async def test_style_examples_prefer_same_platform_and_type(client):
    blog_article = (await client.post("/api/v1/articles", json={
        "title": "博客终稿",
        "content": (
            "## 先看问题\n\n问题不是写入速度，而是并发读的一致性。\n\n"
            "## 我的判断\n\n我认为这个方案更适合读多写少的场景。\n\n"
            "## 结论\n\n适合中小团队，不建议强一致场景直接套用。"
        ),
    })).json()
    await client.post("/api/v1/style/final-drafts", json={
        "article_id": blog_article["id"], "platform": "blog", "article_type": "tech_share",
    })
    wechat_article = (await client.post("/api/v1/articles", json={
        "title": "公众号终稿",
        "content": "## 微信开头\n\n微信专属的写作方式。\n\n## 微信结尾\n\n欢迎关注。",
    })).json()
    await client.post("/api/v1/style/final-drafts", json={
        "article_id": wechat_article["id"], "platform": "wechat", "article_type": "opinion",
    })

    context = (await client.get("/api/v1/style/context-preview", params={
        "platform": "blog", "article_type": "tech_share",
    })).json()
    sections = {sample["section"] for sample in context["corpus_samples"]}
    assert "opening" in sections
    assert "opinion" in sections
    assert "ending" in sections
    assert all(sample["title"] == "博客终稿" for sample in context["corpus_samples"])
    rendered = context["rendered"]
    assert "开头示例" in rendered and "观点表达示例" in rendered and "结尾示例" in rendered
    assert "微信专属" not in rendered


async def test_article_usage_records_author_snapshot_and_template_versions(client, scripted_provider):
    await _save_brand(client, BRAND_ON)
    run = await _run_generation(client)
    assert run["status"] == "SUCCESS"
    article_id = run["article_id"]
    assert article_id

    usage = (await client.get(f"/api/v1/style/articles/{article_id}/rules")).json()
    assert usage["author_brand"]["author_name"] == "阿伟"
    assert usage["writing_context"]["author_profile"]["author_name"] == "阿伟"
    assert usage["platform"] == "generic"
    assert usage["prompt_versions"], "应记录实际使用的模板版本"
    assert "writing" in usage["prompt_versions"]

    # 修改配置后，历史文章的使用记录不变
    await _save_brand(client, {**BRAND_ON, "author_name": "新名字"})
    again = (await client.get(f"/api/v1/style/articles/{article_id}/rules")).json()
    assert again["author_brand"]["author_name"] == "阿伟"


async def test_templates_render_expected_sections(client):
    pm = client._transport.app.state.container.prompt_manager  # type: ignore[attr-defined]
    from mediaflow.branding.writing_context import build_writing_context

    technical_ctx = build_writing_context(
        {**BRAND_ON, "opening_enabled": False, "ending_enabled": False},
        mode="technical",
        platform="blog",
        article_type="technical",
    ).render(article_title="T", section_index=2, section_total=3)
    text, _ = await pm.render("technical", {
        "title": "T",
        "angle": "性能",
        "outline": {"sections": []},
        "section_index": 2,
        "section_total": 3,
        "section_title": "核心设计",
        "section_length": 600,
        "section_key_points": [],
        "github_analysis": {},
        "facts": json.dumps([]),
        "material": "",
        "writing_context": technical_ctx,
        "user_requirements": "无特殊要求",
    })
    assert "作者身份与表达习惯" in text
    assert "技术解析模式" in text
    assert "禁止虚构个人经历" in text

    faithful_ctx = build_writing_context(BRAND_ON, mode="faithful").render(
        article_title="T", section_index=1, section_total=1
    )
    faithful_text, _ = await pm.render("faithful", {
        "chunk": "original text",
        "writing_context": faithful_ctx or None,
    })
    assert "忠实原文优先" in faithful_text
    assert "不得添加作者介绍" in faithful_text
