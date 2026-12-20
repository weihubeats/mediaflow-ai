"""Phase 1：文章类型注册表、结构化作者风格与统一风格继承测试。

覆盖：
- 文章类型注册表：6 主类型 + 2 扩展类型、15 项元数据、旧 key/中文别名归一化、
  未知类型明确兜底（不静默映射到不相关类型）；
- 结构化风格字段：枚举/中文别名规范化、旧自由文本 heading_style 兼容、
  不把系统默认值误判为用户显式配置；
- 风格继承：类型默认基线 / 作者全局显式 / 作者类型或平台覆盖 / 单篇覆盖 /
  faithful 不强制类型基线 / 未知类型无基线；
- 历史兼容：旧 author_brand 配置、旧 config_snapshot、旧 Article / StyleRule /
  FinalDraft 行、旧 FTS 索引与旧 article_type_overrides key；
- 新写入数据统一保存 canonical key。
"""

from __future__ import annotations

import asyncio

from sqlalchemy import text

from mediaflow.branding.config import (
    ARTICLE_TYPES,
    AUTHOR_BRAND_DEFAULTS,
    _type_override_patch,
    clean_author_brand,
    resolve_author_brand,
)
from mediaflow.branding.style_inheritance import load_effective_style, resolve_effective_style
from mediaflow.branding.writing_context import WritingContext
from mediaflow.models.article import Article
from mediaflow.pipeline import narrative as narrative_mod
from mediaflow.pipeline.article_types import (
    ARTICLE_TYPE_KEYS,
    EXTENSION_ARTICLE_TYPES,
    MAIN_ARTICLE_TYPES,
    STYLE_FIELD_ENUMS,
    STYLE_FIELDS,
    article_type_choices,
    article_type_label,
    article_type_query_values,
    default_style_baseline,
    extract_explicit_style,
    get_article_type,
    list_article_types,
    narrative_type_for_article_type,
    normalize_article_type,
    normalize_style_value,
    resolve_article_type,
)
from mediaflow.style.common import rule_fingerprint
from mediaflow.style.corpus_service import CorpusService
from mediaflow.style.models import FinalDraft, StyleRule

METADATA_FIELDS = (
    "canonical_key",
    "display_name",
    "target_audience",
    "writing_goal",
    "narrative_structure",
    "opening_strategy",
    "body_organization",
    "technical_depth",
    "language_characteristics",
    "ending_strategy",
    "section_roles",
    "research_focus",
    "review_checklist",
    "default_style_baseline",
    "writing_template",
)


# ---- 一、文章类型注册表 ----


def test_registry_contains_six_main_and_two_extension_types():
    assert len(MAIN_ARTICLE_TYPES) == 6
    assert len(EXTENSION_ARTICLE_TYPES) == 2
    assert len(ARTICLE_TYPE_KEYS) == 8
    assert set(MAIN_ARTICLE_TYPES) == {
        "project_recommendation",
        "tutorial",
        "deep_analysis",
        "hot_take",
        "opinion_commentary",
        "product_experience",
    }
    assert set(EXTENSION_ARTICLE_TYPES) == {"technical_explainer", "product_comparison"}
    assert tuple(ARTICLE_TYPES) == ARTICLE_TYPE_KEYS
    assert len(list_article_types(include_extensions=False)) == 6
    assert len(list_article_types()) == 8
    assert len(article_type_choices()) == 8


def test_registry_metadata_has_fifteen_fields_and_valid_baseline():
    for meta in list_article_types():
        assert meta is not None
        for field in METADATA_FIELDS:
            assert field in meta, f"{meta['canonical_key']} 缺少元数据字段 {field}"
            assert meta[field], f"{meta['canonical_key']}.{field} 不能为空"
        assert meta["canonical_key"] in ARTICLE_TYPE_KEYS
        assert meta["is_extension"] is (meta["canonical_key"] in EXTENSION_ARTICLE_TYPES)
        baseline = meta["default_style_baseline"]
        assert set(baseline) == set(STYLE_FIELDS)
        for field, value in baseline.items():
            assert value in STYLE_FIELD_ENUMS[field], f"{meta['canonical_key']}.{field}={value} 非法"


def test_get_article_type_returns_copy_and_unknown_returns_none():
    meta = get_article_type("deep_analysis")
    assert meta is not None
    meta["display_name"] = "被修改"
    meta["narrative_structure"].append("被修改")
    fresh = get_article_type("deep_analysis")
    assert fresh is not None
    assert fresh["display_name"] == "技术深度分析"
    assert "被修改" not in fresh["narrative_structure"]
    assert get_article_type("") is None
    assert get_article_type("tech_share") is None
    assert article_type_label("technical") == "技术深度分析"
    assert article_type_label("tech_share") == "tech_share"


# ---- 二、归一化与别名 ----


def test_normalize_article_type_aliases_and_unknown_fallback():
    # canonical 自身
    for key in ARTICLE_TYPE_KEYS:
        assert normalize_article_type(key) == key
    # 旧 key / 中文别名 / 大小写与连字符变体
    assert normalize_article_type("project_intro") == "project_recommendation"
    assert normalize_article_type("项目介绍") == "project_recommendation"
    assert normalize_article_type("技术项目推荐") == "project_recommendation"
    assert normalize_article_type("github_deep_dive") == "deep_analysis"
    assert normalize_article_type("technical") == "deep_analysis"
    assert normalize_article_type("deep_review") == "deep_analysis"
    assert normalize_article_type("tech_analysis") == "deep_analysis"
    assert normalize_article_type("技术文章") == "deep_analysis"
    assert normalize_article_type("industry_trend") == "hot_take"
    assert normalize_article_type("news_brief") == "hot_take"
    assert normalize_article_type("opinion") == "opinion_commentary"
    assert normalize_article_type("personal_opinion") == "opinion_commentary"
    assert normalize_article_type("观点文章") == "opinion_commentary"
    assert normalize_article_type("tutorial") == "tutorial"
    assert normalize_article_type("教程") == "tutorial"
    assert normalize_article_type("technical_explainer") == "technical_explainer"
    assert normalize_article_type("product_comparison") == "product_comparison"
    assert normalize_article_type("Deep Analysis") == "deep_analysis"
    assert normalize_article_type("PROJECT-INTRO") == "project_recommendation"
    # 通用/未指定
    for raw in ("", "  ", None, "generic", "all", "通用", "全部", "未指定", "unspecified"):
        assert normalize_article_type(raw) == ""
    # 未知类型保留清理后的原值，不静默映射
    assert normalize_article_type("tech_share") == "tech_share"
    assert normalize_article_type("  商业模式分析  ") == "商业模式分析"
    assert len(normalize_article_type("x" * 80)) == 32

    resolution = resolve_article_type("tech_share")
    assert resolution.known is False
    assert resolution.unknown is True
    assert resolution.canonical_key == ""
    assert resolution.key == "tech_share"
    assert default_style_baseline("tech_share") == {}
    empty = resolve_article_type("")
    assert empty.known is False and empty.unknown is False and empty.key == ""
    assert default_style_baseline("") == {}


def test_article_type_query_values_and_narrative_mapping():
    deep_values = article_type_query_values("deep_analysis")
    assert "deep_analysis" in deep_values
    assert "technical" in deep_values
    assert "技术文章" in deep_values
    assert article_type_query_values("technical") == deep_values
    assert "project_intro" in article_type_query_values("project_recommendation")
    assert "opinion" in article_type_query_values("opinion_commentary")
    assert article_type_query_values("tech_share") == ("tech_share",)
    assert article_type_query_values("") == ()

    assert narrative_type_for_article_type("technical") == "github_deep_dive"
    assert narrative_type_for_article_type("deep_analysis") == "github_deep_dive"
    assert narrative_type_for_article_type("project_intro") == "project_intro"
    assert narrative_type_for_article_type("project_recommendation") == "project_intro"
    assert narrative_type_for_article_type("product_experience") == "project_intro"
    assert narrative_type_for_article_type("tutorial") == "technical_explainer"
    assert narrative_type_for_article_type("hot_take") == "industry_trend"
    assert narrative_type_for_article_type("opinion_commentary") == "personal_opinion"
    assert narrative_type_for_article_type("product_comparison") == "product_comparison"
    assert narrative_type_for_article_type("tech_share") == ""


def test_narrative_module_derives_from_registry():
    assert tuple(narrative_mod.NARRATIVE_TYPES) == (
        "project_intro",
        "github_deep_dive",
        "technical_explainer",
        "product_comparison",
        "industry_trend",
        "personal_opinion",
    )
    assert narrative_mod.normalize_narrative_type("technical") == "github_deep_dive"
    assert narrative_mod.normalize_narrative_type("deep_analysis") == "github_deep_dive"
    assert narrative_mod.normalize_narrative_type("tutorial") == "technical_explainer"
    assert narrative_mod.normalize_narrative_type("tech_share") == ""
    assert narrative_mod.NARRATIVE_LABELS["project_intro"] == "技术项目介绍"
    assert narrative_mod.NARRATIVE_LABELS["github_deep_dive"] == "GitHub 开源项目深度分析"


# ---- 三、结构化风格字段规范化 ----


def test_normalize_style_value_enums_aliases_and_legacy_heading():
    assert normalize_style_value("colloquial_level", "high") == "high"
    assert normalize_style_value("colloquial_level", "口语化") == "high"
    assert normalize_style_value("colloquial_level", "书面") == "low"
    assert normalize_style_value("paragraph_length_preference", "短段") == "short"
    assert normalize_style_value("paragraph_length_preference", "long") == "long"
    assert normalize_style_value("emoji_level", "不用") == "none"
    assert normalize_style_value("emoji_level", "少量") == "low"
    assert normalize_style_value("heading_style", "问题句") == "question"
    assert normalize_style_value("heading_style", "编号") == "numbered"
    assert normalize_style_value("metaphor_tendency", "克制") == "low"
    assert normalize_style_value("rhetorical_question_tendency", "频繁") == "high"
    assert normalize_style_value("opinion_strength", "鲜明") == "strong"
    assert normalize_style_value("technical_simplification", "通俗") == "accessible"
    assert normalize_style_value("title_style_preference", "判断") == "judgment"
    # 空值 / 非 heading 的非法值 → 未设置
    assert normalize_style_value("colloquial_level", "") == ""
    assert normalize_style_value("colloquial_level", None) == ""
    assert normalize_style_value("colloquial_level", "乱填") == ""
    assert normalize_style_value("unknown_field", "high") == ""
    # 旧自由文本 heading_style 保留，避免破坏既有配置
    assert normalize_style_value("heading_style", "问题句小标题") == "问题句小标题"
    assert len(normalize_style_value("heading_style", "长" * 100)) == 64


def test_extract_explicit_style_ignores_defaults():
    assert extract_explicit_style(AUTHOR_BRAND_DEFAULTS) == {}
    assert extract_explicit_style(None) == {}
    explicit = extract_explicit_style(
        {
            **AUTHOR_BRAND_DEFAULTS,
            "colloquial_level": "口语化",
            "emoji_level": "none",
            "heading_style": "问题句小标题",
            "opinion_strength": "",
            "paragraph_length": "短",
            "title_preference": "具体",
            "technical_depth": "深入",
            "allow_colloquial": True,
        }
    )
    assert explicit == {
        "colloquial_level": "high",
        "emoji_level": "none",
        "heading_style": "问题句小标题",
    }


# ---- 四、作者品牌配置与旧配置兼容 ----


def test_author_brand_defaults_keep_legacy_fields_and_new_defaults_empty():
    for field in (
        "paragraph_length",
        "title_preference",
        "technical_depth",
        "allow_colloquial",
        "heading_style",
    ):
        assert field in AUTHOR_BRAND_DEFAULTS
    for field in STYLE_FIELDS:
        assert AUTHOR_BRAND_DEFAULTS[field] == ""
    assert AUTHOR_BRAND_DEFAULTS["default_article_type"] == "deep_analysis"


def test_clean_author_brand_old_config_without_new_fields():
    old_config = {
        "author_name": "老作者",
        "tone": "克制",
        "heading_style": "问题句小标题",
        "paragraph_length": "每段 3-5 句",
        "title_preference": "具体克制",
        "technical_depth": "讲到实现细节",
        "allow_colloquial": True,
    }
    cleaned = clean_author_brand(old_config)
    assert cleaned["author_name"] == "老作者"
    assert cleaned["heading_style"] == "问题句小标题"
    assert cleaned["paragraph_length"] == "每段 3-5 句"
    assert cleaned["title_preference"] == "具体克制"
    assert cleaned["technical_depth"] == "讲到实现细节"
    assert cleaned["allow_colloquial"] is True
    for field in STYLE_FIELDS:
        if field != "heading_style":
            assert field not in cleaned or cleaned[field] == ""


def test_clean_author_brand_normalizes_new_fields_and_type_override_keys():
    cleaned = clean_author_brand(
        {
            "colloquial_level": "口语化",
            "paragraph_length_preference": "短段",
            "emoji_level": "不用",
            "heading_style": "问题句",
            "metaphor_tendency": "低",
            "rhetorical_question_tendency": "适中",
            "opinion_strength": "鲜明",
            "technical_simplification": "通俗",
            "title_style_preference": "判断",
            "default_article_type": "技术文章",
            "article_type_overrides": {
                "technical": {"emoji_level": "少量", "paragraph_length_preference": "长"},
                "opinion": {"opinion_strength": "强"},
                "tech_share": {"emoji_level": "少"},
            },
        }
    )
    assert cleaned["colloquial_level"] == "high"
    assert cleaned["paragraph_length_preference"] == "short"
    assert cleaned["emoji_level"] == "none"
    assert cleaned["heading_style"] == "question"
    assert cleaned["metaphor_tendency"] == "low"
    assert cleaned["rhetorical_question_tendency"] == "medium"
    assert cleaned["opinion_strength"] == "strong"
    assert cleaned["technical_simplification"] == "accessible"
    assert cleaned["title_style_preference"] == "judgment"
    assert cleaned["default_article_type"] == "deep_analysis"
    overrides = cleaned["article_type_overrides"]
    assert set(overrides) == {"deep_analysis", "opinion_commentary", "tech_share"}
    assert overrides["deep_analysis"] == {
        "emoji_level": "low",
        "paragraph_length_preference": "long",
    }
    assert overrides["opinion_commentary"] == {"opinion_strength": "strong"}
    assert overrides["tech_share"] == {"emoji_level": "low"}


def test_resolve_author_brand_old_type_key_compat():
    config = {
        **AUTHOR_BRAND_DEFAULTS,
        "author_name": "全局名",
        "article_type_overrides": {"technical": {"author_name": "旧类型名"}},
    }
    # 旧配置 key + 新 canonical 请求 / 旧请求 都能命中
    assert resolve_author_brand(config, article_type="deep_analysis")["author_name"] == "旧类型名"
    assert resolve_author_brand(config, article_type="technical")["author_name"] == "旧类型名"
    assert _type_override_patch(config, "deep_analysis")["author_name"] == "旧类型名"
    # 新 canonical 配置 key + 旧请求也能命中
    canonical_config = {
        **AUTHOR_BRAND_DEFAULTS,
        "article_type_overrides": {"deep_analysis": {"author_name": "新类型名"}},
    }
    assert resolve_author_brand(canonical_config, article_type="technical")["author_name"] == "新类型名"


# ---- 五、统一风格继承解析 ----


def test_style_inheritance_type_default_only():
    result = resolve_effective_style({}, article_type="project_recommendation", mode="creative")
    baseline = default_style_baseline("project_recommendation")
    assert result["article_type"] == "project_recommendation"
    assert result["type_default_style"] == baseline
    assert result["author_explicit_style"] == {}
    assert result["article_override_style"] == {}
    assert result["effective_style"] == baseline
    assert result["mode"] == "creative"
    assert result["faithful"] is False
    assert result["type_baseline_applied"] is True
    assert all(source == "type_default" for source in result["sources"].values())
    assert set(result["sources"]) == set(STYLE_FIELDS)


def test_style_inheritance_author_global_overrides_type_default():
    config = {"colloquial_level": "low", "emoji_level": "high"}
    result = resolve_effective_style(config, article_type="project_recommendation")
    assert result["author_explicit_style"] == {"colloquial_level": "low", "emoji_level": "high"}
    # 作者显式值覆盖类型基线，未显式字段仍来自类型基线
    assert result["effective_style"]["colloquial_level"] == "low"
    assert result["effective_style"]["emoji_level"] == "high"
    assert result["effective_style"]["heading_style"] == default_style_baseline(
        "project_recommendation"
    )["heading_style"]
    assert result["sources"]["colloquial_level"] == "author_explicit"
    assert result["sources"]["emoji_level"] == "author_explicit"
    assert result["sources"]["heading_style"] == "type_default"


def test_style_inheritance_author_type_override_beats_global_and_supports_old_key():
    config = {
        "colloquial_level": "low",
        "platform_overrides": {"wechat": {"colloquial_level": "medium", "emoji_level": "low"}},
        "article_type_overrides": {
            "technical": {"colloquial_level": "high", "opinion_strength": "strong"},
            "opinion": {"opinion_strength": "light"},
        },
    }
    result = resolve_effective_style(
        config, article_type="deep_analysis", platform="wechat"
    )
    assert result["article_type"] == "deep_analysis"
    # 平台覆盖全局，类型覆盖（旧 key technical）再覆盖平台
    assert result["author_explicit_style"]["colloquial_level"] == "high"
    assert result["author_explicit_style"]["emoji_level"] == "low"
    assert result["author_explicit_style"]["opinion_strength"] == "strong"
    assert result["effective_style"]["colloquial_level"] == "high"
    assert result["effective_style"]["emoji_level"] == "low"
    assert result["sources"]["colloquial_level"] == "author_explicit"
    assert result["sources"]["opinion_strength"] == "author_explicit"
    assert result["sources"]["technical_simplification"] == "type_default"


def test_style_inheritance_article_override_beats_author():
    config = {
        "emoji_level": "low",
        "article_type_overrides": {"deep_analysis": {"emoji_level": "medium"}},
        "article_overrides": {"art-1": {"emoji_level": "high", "opinion_strength": "strong"}},
    }
    by_id = resolve_effective_style(config, article_type="deep_analysis", article_id="art-1")
    assert by_id["article_override_style"] == {
        "emoji_level": "high",
        "opinion_strength": "strong",
    }
    assert by_id["effective_style"]["emoji_level"] == "high"
    assert by_id["effective_style"]["opinion_strength"] == "strong"
    assert by_id["sources"]["emoji_level"] == "article_override"
    assert by_id["sources"]["opinion_strength"] == "article_override"

    # 显式传入 article_override 优先于配置里的 article_overrides
    explicit = resolve_effective_style(
        config,
        article_type="deep_analysis",
        article_id="art-1",
        article_override={"emoji_level": "none"},
    )
    assert explicit["article_override_style"] == {"emoji_level": "none"}
    assert explicit["effective_style"]["emoji_level"] == "none"
    assert explicit["effective_style"]["opinion_strength"] == "moderate"
    assert explicit["sources"]["emoji_level"] == "article_override"


def test_style_inheritance_faithful_does_not_apply_type_baseline():
    config = {
        "colloquial_level": "low",
        "article_type_overrides": {"deep_analysis": {"emoji_level": "low"}},
        "article_overrides": {"art-1": {"paragraph_length_preference": "short"}},
    }
    result = resolve_effective_style(
        config, article_type="deep_analysis", article_id="art-1", mode="faithful"
    )
    assert result["faithful"] is True
    assert result["type_baseline_applied"] is False
    # 类型默认基线仍可独立获取，但不会进入 faithful 生效风格
    assert result["type_default_style"] == default_style_baseline("deep_analysis")
    assert result["effective_style"] == {
        "colloquial_level": "low",
        "emoji_level": "low",
        "paragraph_length_preference": "short",
    }
    assert result["sources"]["heading_style"] == "unset"
    assert result["sources"]["emoji_level"] == "author_explicit"
    assert result["sources"]["paragraph_length_preference"] == "article_override"


def test_style_inheritance_unknown_type_has_no_baseline():
    result = resolve_effective_style({"emoji_level": "low"}, article_type="tech_share")
    assert result["article_type"] == "tech_share"
    assert result["type_default_style"] == {}
    assert result["type_baseline_applied"] is False
    assert result["effective_style"] == {"emoji_level": "low"}
    assert result["sources"]["emoji_level"] == "author_explicit"
    assert result["sources"]["colloquial_level"] == "unset"


def test_style_inheritance_accepts_legacy_article_type_alias():
    result = resolve_effective_style({}, article_type="technical")
    assert result["article_type"] == "deep_analysis"
    assert result["type_default_style"] == default_style_baseline("deep_analysis")


# ---- 六、WritingContext 快照兼容 ----


def test_writing_context_from_dict_old_snapshot_compat():
    old_snapshot = {
        "version": 1,
        "author_profile": {"author_name": "老作者"},
        "writing_personality": {"tone": "克制"},
        "article_preferences": {"heading_style": "问题句小标题"},
        "author_brand": {"author_name": "老作者"},
        "mode": "creative",
        "platform": "wechat",
        "article_type": "technical",
        "narrative_type": "github_deep_dive",
        "allow_colloquial": True,
    }
    ctx = WritingContext.from_dict(old_snapshot)
    assert ctx is not None
    assert ctx.structured_style == {}
    assert ctx.article_type == "deep_analysis"
    assert ctx.narrative_type == "github_deep_dive"
    assert ctx.author_profile["author_name"] == "老作者"
    assert WritingContext.from_dict(None) is None
    assert WritingContext.from_dict({}) is None

    new_snapshot = {
        **old_snapshot,
        "article_type": "deep_analysis",
        "structured_style": {
            "colloquial_level": "low",
            "emoji_level": "",
            "unknown_field": "high",
        },
    }
    restored = WritingContext.from_dict(new_snapshot)
    assert restored is not None
    assert restored.structured_style == {"colloquial_level": "low"}


# ---- 七、API / 持久化：canonical 保存与旧数据读取 ----


async def test_branding_api_saves_and_reads_structured_style_and_meta(client):
    initial = (await client.get("/api/v1/branding")).json()
    assert initial["_meta"]["article_types"] == list(ARTICLE_TYPE_KEYS)
    style_fields = initial["_meta"]["style_fields"]
    assert [item["key"] for item in style_fields] == list(STYLE_FIELDS)
    assert all(item["label"] and item["options"] for item in style_fields)

    resp = await client.put(
        "/api/v1/branding",
        json={
            "colloquial_level": "口语化",
            "paragraph_length_preference": "短段",
            "emoji_level": "少",
            "heading_style": "问题句",
            "metaphor_tendency": "适中",
            "rhetorical_question_tendency": "多",
            "opinion_strength": "鲜明",
            "technical_simplification": "通俗",
            "title_style_preference": "判断",
            "paragraph_length": "每段 3-5 句",
            "title_preference": "具体克制",
            "technical_depth": "讲到实现细节",
            "allow_colloquial": True,
            "article_type_overrides": {"technical": {"emoji_level": "少量"}},
        },
    )
    assert resp.status_code == 200, resp.text
    saved = resp.json()
    assert saved["colloquial_level"] == "high"
    assert saved["paragraph_length_preference"] == "short"
    assert saved["emoji_level"] == "low"
    assert saved["heading_style"] == "question"
    assert saved["metaphor_tendency"] == "medium"
    assert saved["rhetorical_question_tendency"] == "high"
    assert saved["opinion_strength"] == "strong"
    assert saved["technical_simplification"] == "accessible"
    assert saved["title_style_preference"] == "judgment"
    assert saved["paragraph_length"] == "每段 3-5 句"
    assert saved["title_preference"] == "具体克制"
    assert saved["technical_depth"] == "讲到实现细节"
    assert saved["allow_colloquial"] is True
    assert "deep_analysis" in saved["article_type_overrides"]
    assert saved["article_type_overrides"]["deep_analysis"]["emoji_level"] == "low"
    assert "technical" not in saved["article_type_overrides"]

    reloaded = (await client.get("/api/v1/branding")).json()
    assert reloaded["colloquial_level"] == "high"
    assert reloaded["title_style_preference"] == "judgment"
    assert reloaded["article_type_overrides"]["deep_analysis"]["emoji_level"] == "low"
    assert reloaded["article_type_overrides"]["deep_analysis"]["emoji_level"] == "low"


async def test_branding_api_reads_legacy_stored_config(client, app):
    container = app.state.container
    old_config = {
        "author_name": "老作者",
        "tone": "克制",
        "heading_style": "问题句小标题",
        "paragraph_length": "每段 3-5 句",
        "title_preference": "具体克制",
        "technical_depth": "讲到实现细节",
        "allow_colloquial": True,
        "article_type_overrides": {"technical": {"emoji_level": "少量"}},
    }
    await container.settings_service.mutate("author_brand", lambda _: old_config)

    resp = await client.get("/api/v1/branding")
    assert resp.status_code == 200, resp.text
    config = resp.json()
    assert config["author_name"] == "老作者"
    assert config["heading_style"] == "问题句小标题"
    assert config["paragraph_length"] == "每段 3-5 句"
    assert config["title_preference"] == "具体克制"
    assert config["technical_depth"] == "讲到实现细节"
    assert config["allow_colloquial"] is True
    for field in STYLE_FIELDS:
        if field != "heading_style":
            assert config[field] == ""
    assert config["article_type_overrides"]["deep_analysis"]["emoji_level"] == "low"
    assert "technical" not in config["article_type_overrides"]

    # 只读旧配置不会把系统默认值误判为作者显式设置
    effective = await load_effective_style(
        container.settings_service, article_type="deep_analysis", platform="wechat"
    )
    assert effective["author_explicit_style"] == {"heading_style": "问题句小标题", "emoji_level": "low"}
    assert effective["effective_style"]["colloquial_level"] == default_style_baseline(
        "deep_analysis"
    )["colloquial_level"]
    assert effective["sources"]["colloquial_level"] == "type_default"


async def test_load_effective_style_from_settings(client, app):
    resp = await client.put(
        "/api/v1/branding",
        json={
            "colloquial_level": "书面",
            "article_type_overrides": {"deep_analysis": {"emoji_level": "少"}},
            "article_overrides": {"art-9": {"paragraph_length_preference": "短"}},
        },
    )
    assert resp.status_code == 200, resp.text
    container = app.state.container

    creative = await load_effective_style(
        container.settings_service,
        article_type="deep_analysis",
        platform="wechat",
        article_id="art-9",
    )
    assert creative["article_type"] == "deep_analysis"
    assert creative["author_explicit_style"] == {
        "colloquial_level": "low",
        "emoji_level": "low",
    }
    assert creative["article_override_style"] == {"paragraph_length_preference": "short"}
    assert creative["effective_style"]["colloquial_level"] == "low"
    assert creative["effective_style"]["emoji_level"] == "low"
    assert creative["effective_style"]["paragraph_length_preference"] == "short"
    assert creative["effective_style"]["heading_style"] == default_style_baseline(
        "deep_analysis"
    )["heading_style"]
    assert creative["type_baseline_applied"] is True

    faithful = await load_effective_style(
        container.settings_service,
        article_type="deep_analysis",
        platform="wechat",
        article_id="art-9",
        mode="faithful",
    )
    assert faithful["faithful"] is True
    assert faithful["type_baseline_applied"] is False
    assert "heading_style" not in faithful["effective_style"]
    assert faithful["effective_style"] == {
        "colloquial_level": "low",
        "emoji_level": "low",
        "paragraph_length_preference": "short",
    }


async def test_article_canonical_save_and_legacy_read_normalization(client, app):
    created = await client.post(
        "/api/v1/articles",
        json={"title": "类型保存测试", "content": "正文", "article_type": "deep_review"},
    )
    assert created.status_code == 200, created.text
    assert created.json()["article_type"] == "deep_analysis"

    updated = await client.patch(
        f"/api/v1/articles/{created.json()['id']}",
        json={"article_type": "项目介绍"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["article_type"] == "project_recommendation"

    # 历史行（旧 key / 未知类型）读取时自动归一化，未知值保留原值
    session_factory = app.state.container.session_factory
    legacy = Article(title="历史旧类型文章", content="历史正文", article_type="project_intro")
    unknown = Article(title="历史未知类型文章", content="历史正文", article_type="tech_share")
    async with session_factory() as session:
        session.add_all([legacy, unknown])
        await session.commit()
        legacy_id, unknown_id = legacy.id, unknown.id

    legacy_detail = (await client.get(f"/api/v1/articles/{legacy_id}")).json()
    assert legacy_detail["article_type"] == "project_recommendation"
    unknown_detail = (await client.get(f"/api/v1/articles/{unknown_id}")).json()
    assert unknown_detail["article_type"] == "tech_share"


async def test_rule_service_canonical_save_and_legacy_rule_hits(client, app):
    session_factory = app.state.container.session_factory
    old_rule_text = "旧规则：正文以短句为主"
    legacy_rule = StyleRule(
        category="LANGUAGE",
        rule=old_rule_text,
        fingerprint=rule_fingerprint(old_rule_text, platform="wechat", article_type="technical"),
        source="manual",
        confidence=0.9,
        weight=1.0,
        evidence_count=1,
        platform="wechat",
        article_type="technical",
        enabled=True,
    )
    async with session_factory() as session:
        session.add(legacy_rule)
        await session.commit()
        legacy_rule_id = legacy_rule.id

    for query_type in ("deep_analysis", "technical", "技术文章"):
        rules = (
            await client.get(
                "/api/v1/style/rules", params={"platform": "wechat", "article_type": query_type}
            )
        ).json()
        assert any(item["id"] == legacy_rule_id for item in rules), query_type
        target = next(item for item in rules if item["id"] == legacy_rule_id)
        assert target["article_type"] == "deep_analysis"

    unrelated = (
        await client.get(
            "/api/v1/style/rules",
            params={"platform": "wechat", "article_type": "opinion_commentary"},
        )
    ).json()
    assert all(item["id"] != legacy_rule_id for item in unrelated)

    added = await client.post(
        "/api/v1/style/rules",
        json={
            "category": "LANGUAGE",
            "rule": "新规则：小标题使用问句",
            "platform": "wechat",
            "article_type": "技术文章",
        },
    )
    assert added.status_code == 200, added.text
    body = added.json()
    assert body["created"] is True
    assert body["rule"]["article_type"] == "deep_analysis"


async def test_final_draft_legacy_rows_compatible_in_corpus_and_feedback(client, app):
    container = app.state.container
    session_factory = container.session_factory

    # 新确认终稿：旧 key 写入 canonical
    created = await client.post(
        "/api/v1/articles",
        json={
            "title": "新终稿旧类型输入",
            "content": "先说结论：SQLite 的短句表达让观点更清楚。\n\n第二段正文。\n\n结尾段落。",
        },
    )
    assert created.status_code == 200, created.text
    article_id = created.json()["id"]
    confirmed = await client.post(
        "/api/v1/style/final-drafts",
        json={
            "article_id": article_id,
            "platform": "wechat",
            "article_type": "opinion",
            "auto_evolve": False,
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    draft = confirmed.json()["draft"]
    assert draft["article_type"] == "opinion_commentary"

    # 历史 FinalDraft 行（旧 key）+ 旧 FTS 行（旧 key）
    async with session_factory() as session:
        legacy_draft = FinalDraft(
            article_id=article_id,
            version_no=99,
            title="历史旧类型终稿",
            content="SQLite 短句旧终稿开头。\n\n中间正文段落。\n\n旧终稿结尾。",
            platform="wechat",
            article_type="technical",
        )
        session.add(legacy_draft)
        await session.commit()
        legacy_draft_id = legacy_draft.id

    from mediaflow.db.fts import normalize_for_storage

    async with session_factory() as session:
        await session.execute(
            text(
                "INSERT INTO final_drafts_fts(draft_id, title, content, platform, article_type) "
                "VALUES (:did, :title, :content, :platform, :atype)"
            ),
            {
                "did": legacy_draft_id,
                "title": normalize_for_storage("历史旧类型终稿"),
                "content": normalize_for_storage("SQLite 短句旧终稿开头。中间正文段落。旧终稿结尾。"),
                "platform": "wechat",
                "atype": "technical",
            },
        )
        await session.commit()

    corpus = CorpusService(session_factory)
    for query_type in ("deep_analysis", "technical"):
        hits = await corpus.search("SQLite 短句", platform="wechat", article_type=query_type)
        assert any(hit.draft_id == legacy_draft_id for hit in hits), query_type
        target = next(hit for hit in hits if hit.draft_id == legacy_draft_id)
        assert target.article_type == "deep_analysis"
        excerpts = await corpus.latest_excerpts(
            platform="wechat", article_type=query_type, limit=5
        )
        assert any(hit.draft_id == legacy_draft_id for hit in excerpts), query_type
        examples = await corpus.representative_examples(
            platform="wechat", article_type=query_type
        )
        assert any(
            hit.draft_id == legacy_draft_id
            for section in examples.values()
            for hit in section
        ), query_type

    drafts = (await client.get("/api/v1/style/final-drafts")).json()
    legacy_item = next(item for item in drafts if item["id"] == legacy_draft_id)
    assert legacy_item["article_type"] == "deep_analysis"


async def test_pipeline_snapshot_saves_canonical_type_and_explicit_style(
    client, scripted_provider
):
    await client.put(
        "/api/v1/branding",
        json={"colloquial_level": "书面", "emoji_level": "少"},
    )
    resp = await client.post(
        "/api/v1/pipeline/runs",
        json={
            "mode": "creative",
            "manual_text": "这是一个性能优化工具的素材。顺序写速度提升 42%，默认开启 WAL 模式。",
            "manual_title": "性能优化工具",
            "target_words": 800,
            "platform": "wechat",
            "article_type": "technical",
        },
    )
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run"]["id"]
    run: dict = {}
    for _ in range(150):
        await asyncio.sleep(0.1)
        run = (await client.get(f"/api/v1/pipeline/runs/{run_id}")).json()
        if run["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            break
    assert run["status"] == "SUCCESS", run.get("error_message")
    snapshot = run["config_snapshot"]
    assert snapshot["article_type"] == "deep_analysis"
    assert snapshot["narrative_type"] == "github_deep_dive"
    writing = snapshot["writing_context"]
    assert writing["article_type"] == "deep_analysis"
    assert writing["structured_style"] == {"colloquial_level": "low", "emoji_level": "low"}
