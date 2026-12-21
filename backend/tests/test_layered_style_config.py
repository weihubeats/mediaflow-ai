"""任务二：分层风格配置与注入机制验收测试。

覆盖：
- 无范文时 wechat + project_recommendation 默认风格仍然生效；
- 全局作者品牌、用户手动规则、Emoji 数量可配置并进入统一风格上下文；
- 文章类型切换后风格正确变化，deep_analysis 技术深度不被公众号风格覆盖；
- 显式规则独立生效，不依赖三篇范文；
- 范文画像区分长期风格与单篇偶然写法。
"""

from __future__ import annotations

from mediaflow.branding.style_inheritance import resolve_effective_style
from mediaflow.branding.style_profile import count_emoji, normalize_emoji, style_compliance_checks
from mediaflow.pipeline.author_style_context import build_author_style_text
from mediaflow.pipeline.context import GenerationContext
from mediaflow.style.layered_config import (
    clean_style_config,
    merge_style_config,
    render_layered_style_guidance,
)
from mediaflow.style.reference_analyzer import aggregate_reference_profile


def _wechat_project(**overrides) -> dict:
    config = clean_style_config(None)
    patch = {"combinations": {"wechat|project_recommendation": overrides}}
    return merge_style_config(config, patch)


def test_wechat_project_recommendation_defaults_work_without_reference():
    resolved = resolve_effective_style(
        {}, platform="wechat", article_type="project_recommendation"
    )
    effective = resolved["effective_style"]
    assert effective["title_style_preference"] == "judgment"
    assert effective["emoji_level"] == "medium"
    assert effective["paragraph_length_preference"] == "short"
    assert effective["technical_simplification"] == "accessible"
    assert resolved["emoji_max"] == 6

    guidance = render_layered_style_guidance(resolved["layered_style"])
    for phrase in (
        "数字冲击", "真实痛点", "口号式小标题", "每段 1-3 句",
        "读者为什么需要", "安装和使用步骤", "是否值得尝试", "不写 fact-x",
    ):
        assert phrase in guidance, phrase


def test_author_brand_opening_ending_and_user_rules_enter_unified_context():
    style_config = clean_style_config({
        "global": {
            "tone": "老周式冷静判断",
            "opening_habit": "用一个读者熟悉的踩坑场景开场",
            "ending_habit": "最后明确说值不值得试",
        },
        "user_rules": {
            "enabled": True,
            "rules": ["小标题不超过 12 个字", "不要使用首先其次最后"],
        },
    })
    resolved = resolve_effective_style(
        {},
        platform="wechat",
        article_type="project_recommendation",
        style_config=style_config,
    )
    ctx = GenerationContext(
        run_id="layered-brand",
        platform="wechat",
        article_type="project_recommendation",
        effective_style=resolved,
    )
    text = build_author_style_text(ctx)
    assert "用一个读者熟悉的踩坑场景开场" in text
    assert "最后明确说值不值得试" in text
    assert "老周式冷静判断" in text
    assert "小标题不超过 12 个字" in text
    assert "不要使用首先其次最后" in text


def test_emoji_max_is_configurable_and_enforced():
    style_config = _wechat_project(emoji={"level": "medium", "max": 2})
    resolved = resolve_effective_style(
        {},
        platform="wechat",
        article_type="project_recommendation",
        style_config=style_config,
    )
    assert resolved["emoji_max"] == 2
    text = "## 你有没有遇到过 😄\n\n太卡了 🚀 真的 😅 还有 🔥 更多 😃"
    normalized = normalize_emoji(
        text,
        resolved["effective_style"]["emoji_level"],
        emoji_max=resolved["emoji_max"],
    )
    assert count_emoji(normalized) <= 2

    report = style_compliance_checks(text, resolved)
    assert report["metrics"]["emoji_count"] > 2
    assert any("Emoji" in issue for issue in report["issues"])


def test_article_type_change_changes_style_without_lowering_deep_analysis():
    project = resolve_effective_style(
        {}, platform="wechat", article_type="project_recommendation"
    )
    deep = resolve_effective_style({}, platform="wechat", article_type="deep_analysis")

    assert project["effective_style"]["title_style_preference"] == "judgment"
    assert deep["effective_style"]["title_style_preference"] == "analytical"
    assert project["effective_style"]["technical_simplification"] == "accessible"
    assert deep["effective_style"]["technical_simplification"] == "technical"
    assert "源码证据" in render_layered_style_guidance(deep["layered_style"])


def test_partial_config_update_preserves_other_layers():
    base = clean_style_config({
        "platforms": {"wechat": {"tone": "原有语气"}},
        "user_rules": {"rules": ["规则一"]},
    })
    merged = merge_style_config(base, {"user_rules": {"rules": ["规则二"]}})
    assert merged["platforms"]["wechat"]["tone"] == "原有语气"
    assert merged["user_rules"]["rules"] == ["规则二"]


async def test_style_config_api_and_explicit_rule_independent(client):
    resp = await client.put(
        "/api/v1/style/config",
        json={
            "user_rules": {"rules": ["小标题控制在 10 字以内"]},
            "combinations": {
                "wechat|project_recommendation": {"emoji": {"level": "medium", "max": 3}}
            },
        },
    )
    assert resp.status_code == 200, resp.text
    saved = (await client.get("/api/v1/style/config")).json()
    assert saved["user_rules"]["rules"] == ["小标题控制在 10 字以内"]
    # 平台默认不被局部 PUT 清空
    assert "真实痛点" in saved["platforms"]["wechat"]["opening"]

    resolved = (
        await client.get(
            "/api/v1/style/config/resolve",
            params={"platform": "wechat", "article_type": "project_recommendation"},
        )
    ).json()
    assert resolved["emoji_max"] == 3
    assert "小标题控制在 10 字以内" in resolved["rendered_guidance"]

    rule = (await client.post("/api/v1/style/rules", json={
        "category": "LANGUAGE",
        "rule": "显式规则：每个小标题都带动词",
        "platform": "wechat",
        "article_type": "project_recommendation",
        "confidence": 0.9,
    })).json()["rule"]
    assert rule["layer"] == "用户显式规则"
    assert rule["injectable"] is True

    preview = (
        await client.get(
            "/api/v1/style/context-preview",
            params={"platform": "wechat", "article_type": "project_recommendation"},
        )
    ).json()
    assert "用户显式规则" in preview["rendered"]
    assert "显式规则：每个小标题都带动词" in preview["rendered"]


def test_reference_profile_distinguishes_long_term_and_single_article_traits():
    def _article(article_id: str, fingerprint: str, rule: str) -> dict:
        return {
            "id": article_id,
            "title": f"范文 {article_id}",
            "platform": "wechat",
            "article_type": "project_recommendation",
            "analysis": {
                "dimensions": {
                    "opening": {
                        "traits": [{
                            "trait": fingerprint,
                            "category": "STRUCTURE",
                            "rule": rule,
                            "summary": rule,
                        }],
                        "evidence": [],
                    }
                },
                "rule_proposals": [{
                    "fingerprint": fingerprint,
                    "category": "STRUCTURE",
                    "dimension": "opening",
                    "trait": fingerprint,
                    "rule": rule,
                    "apply_eligible": True,
                    "evidence": [],
                }],
            },
        }

    single = aggregate_reference_profile(
        [_article("a1", "shared", "开头用真实场景")],
        platform="wechat",
        article_type="project_recommendation",
    )
    shared_rule = next(r for r in single["rules"] if r["fingerprint"] == "shared")
    assert shared_rule["style_stability"] == "single_article"
    assert shared_rule["needs_manual_approval"] is True
    assert any(r["fingerprint"] == "shared" for r in single["single_article_traits"])

    multi = aggregate_reference_profile(
        [
            _article("a1", "shared", "开头用真实场景"),
            _article("a2", "shared", "开头用真实场景"),
        ],
        platform="wechat",
        article_type="project_recommendation",
    )
    shared_rule = next(r for r in multi["rules"] if r["fingerprint"] == "shared")
    assert shared_rule["style_stability"] == "long_term"
    assert shared_rule["auto_apply"] is True
    assert any(r["fingerprint"] == "shared" for r in multi["long_term_style"])
