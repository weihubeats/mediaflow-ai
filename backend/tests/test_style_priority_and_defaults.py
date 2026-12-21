"""任务三：文章类型默认风格优先级与职责边界测试。

覆盖：
- DEEP_ANALYSIS 默认表达风格（medium/medium/low/medium/medium）与内容型字段不降级；
- 不同文章类型 effective_style 对比（不强行统一表达方式）；
- article_override > author_explicit > type_default 优先级；
- 类型默认只作为作者未设置字段的兜底（逐字段独立）；
- 字段缺失 / 旧配置迁移（别名、旧 key、自由文本 heading）/ 显式关闭（none）；
- faithful 模式不受类型表达基线影响；
- medium 文案明确「按主题自然使用、非每段必须、禁止机械套用」，不改变事实/深度。
"""

from __future__ import annotations

from mediaflow.branding.config import clean_author_brand
from mediaflow.branding.style_inheritance import resolve_effective_style
from mediaflow.branding.style_profile import STYLE_FIELD_GUIDANCE, render_style_guidance
from mediaflow.pipeline.article_types import (
    DEEP_ANALYSIS,
    STYLE_FIELDS,
    default_style_baseline,
    normalize_style_value,
)

# ---- 一、DEEP_ANALYSIS 默认值与职责边界 ----


def test_deep_analysis_baseline_expression_fields_updated():
    baseline = default_style_baseline(DEEP_ANALYSIS)
    assert baseline["colloquial_level"] == "medium"
    assert baseline["paragraph_length_preference"] == "medium"
    assert baseline["emoji_level"] == "low"
    assert baseline["metaphor_tendency"] == "medium"
    assert baseline["rhetorical_question_tendency"] == "medium"


def test_deep_analysis_content_fields_not_lowered():
    """表达层放宽，但技术深度/专业度/结构字段保持不变。"""
    baseline = default_style_baseline(DEEP_ANALYSIS)
    assert baseline["technical_simplification"] == "technical"  # 面向同行、保留源码细节
    assert baseline["opinion_strength"] == "moderate"            # 有边界的判断，不弱化
    assert baseline["heading_style"] == "statement"
    assert baseline["title_style_preference"] == "analytical"
    assert set(baseline) == set(STYLE_FIELDS)


# ---- 二、不同文章类型对比：不统一成同一种表达方式 ----


def test_type_baselines_are_not_uniform():
    keys = (
        "project_recommendation", "tutorial", DEEP_ANALYSIS, "hot_take",
        "opinion_commentary", "product_experience", "technical_explainer",
        "product_comparison",
    )
    baselines = {key: default_style_baseline(key) for key in keys}
    assert all(baselines.values())
    # 至少在口语化 / 段落长度 / Emoji / 标题上彼此有差异，禁止一套表达打天下
    for field in ("colloquial_level", "paragraph_length_preference", "emoji_level", "title_style_preference"):
        assert len({baseline[field] for baseline in baselines.values()}) > 1, field
    # 深度分析仍保持技术型解释，与项目推荐的通俗解释区分
    assert baselines[DEEP_ANALYSIS]["technical_simplification"] == "technical"
    assert baselines["project_recommendation"]["technical_simplification"] == "accessible"


def test_effective_style_differs_between_types_without_author_config():
    deep = resolve_effective_style({}, article_type=DEEP_ANALYSIS)
    recommend = resolve_effective_style({}, article_type="project_recommendation")
    tutorial = resolve_effective_style({}, article_type="tutorial")
    assert deep["effective_style"] == default_style_baseline(DEEP_ANALYSIS)
    assert recommend["effective_style"] == default_style_baseline("project_recommendation")
    assert tutorial["effective_style"] == default_style_baseline("tutorial")
    assert deep["effective_style"]["colloquial_level"] != recommend["effective_style"]["colloquial_level"]
    # 表达层基线仍需因类型而异：深度分析与教程在比喻/反问倾向上不同，
    # 证明调整 DEEP_ANALYSIS 默认值并未把所有类型强行统一成同一种表达方式。
    assert deep["effective_style"]["metaphor_tendency"] != tutorial["effective_style"]["metaphor_tendency"]
    assert deep["effective_style"]["rhetorical_question_tendency"] != tutorial["effective_style"]["rhetorical_question_tendency"]
    # 三个类型的完整 effective_style 互不相同
    assert len({
        tuple(sorted(d["effective_style"].items()))
        for d in (deep, recommend, tutorial)
    }) == 3
    assert all(s == "type_default" for s in deep["sources"].values())


# ---- 三、优先级：article_override > author_explicit > type_default ----


def test_priority_article_override_beats_author_and_type():
    config = {
        "colloquial_level": "high",           # 作者全局
        "emoji_level": "low",                 # 作者全局，与单篇冲突
        "article_type_overrides": {DEEP_ANALYSIS: {"colloquial_level": "low"}},  # 作者按类型
        "article_overrides": {"art-1": {"emoji_level": "high", "opinion_strength": "strong"}},
    }
    result = resolve_effective_style(
        config, article_type=DEEP_ANALYSIS, article_id="art-1"
    )
    # 单篇最高：emoji 从类型 low / 作者 low 变为 high
    assert result["effective_style"]["emoji_level"] == "high"
    assert result["sources"]["emoji_level"] == "article_override"
    assert result["effective_style"]["opinion_strength"] == "strong"
    assert result["sources"]["opinion_strength"] == "article_override"
    # 作者按类型覆盖 > 作者全局 > 类型默认
    assert result["effective_style"]["colloquial_level"] == "low"
    assert result["sources"]["colloquial_level"] == "author_explicit"
    # 未配置字段仍来自类型默认
    assert result["effective_style"]["technical_simplification"] == "technical"
    assert result["sources"]["technical_simplification"] == "type_default"


def test_explicit_article_override_argument_beats_config():
    result = resolve_effective_style(
        {"emoji_level": "low"},
        article_type=DEEP_ANALYSIS,
        article_id="art-1",
        article_override={"emoji_level": "none", "colloquial_level": "high"},
    )
    assert result["effective_style"]["emoji_level"] == "none"
    assert result["sources"]["emoji_level"] == "article_override"
    assert result["effective_style"]["colloquial_level"] == "high"


def test_type_default_only_fills_fields_author_left_unset():
    """逐字段兜底：作者只设置 1 个字段，其余 8 个仍来自类型默认。"""
    result = resolve_effective_style(
        {"colloquial_level": "high"}, article_type=DEEP_ANALYSIS
    )
    assert result["effective_style"]["colloquial_level"] == "high"
    assert result["sources"]["colloquial_level"] == "author_explicit"
    for field in STYLE_FIELDS:
        if field == "colloquial_level":
            continue
        assert result["effective_style"][field] == default_style_baseline(DEEP_ANALYSIS)[field]
        assert result["sources"][field] == "type_default"


# ---- 四、字段缺失 / 旧配置迁移 / 显式关闭 ----


def test_missing_fields_and_unknown_type_fall_back_to_empty():
    result = resolve_effective_style({}, article_type="unknown_type")
    assert result["type_default_style"] == {}
    assert result["effective_style"] == {}
    assert result["type_baseline_applied"] is False
    assert all(source == "unset" for source in result["sources"].values())


def test_legacy_config_aliases_and_old_keys_migrate():
    """旧配置别名（书面/不用）与旧文章类型 key（technical）按既有规则归一化。"""
    raw = {
        "colloquial_level": "书面",          # → low
        "emoji_level": "不用",                # → none
        "heading_style": "问题句小标题",       # 旧自由文本保留
        "article_type_overrides": {"technical": {"colloquial_level": "口语化"}},  # 旧 key → deep_analysis
    }
    config = clean_author_brand(raw)
    assert normalize_style_value("colloquial_level", "书面") == "low"
    assert normalize_style_value("emoji_level", "不用") == "none"
    result = resolve_effective_style(config, article_type="technical")
    assert result["article_type"] == DEEP_ANALYSIS
    assert result["author_explicit_style"]["colloquial_level"] == "high"
    assert result["author_explicit_style"]["emoji_level"] == "none"
    assert result["author_explicit_style"]["heading_style"] == "问题句小标题"
    # 类型基线未覆盖的字段仍兜底
    assert result["effective_style"]["technical_simplification"] == "technical"
    assert result["sources"]["technical_simplification"] == "type_default"


def test_explicit_disable_none_overrides_type_default_low():
    """显式关闭（emoji_level=none）必须压过类型默认 low，不被当作未设置。"""
    result = resolve_effective_style({"emoji_level": "none"}, article_type=DEEP_ANALYSIS)
    assert result["effective_style"]["emoji_level"] == "none"
    assert result["sources"]["emoji_level"] == "author_explicit"
    assert result["author_explicit_style"]["emoji_level"] == "none"
    # 显式 low 与类型默认 low 同为 low，但来源区分
    low = resolve_effective_style({"emoji_level": "low"}, article_type=DEEP_ANALYSIS)
    assert low["effective_style"]["emoji_level"] == "low"
    assert low["sources"]["emoji_level"] == "author_explicit"


def test_empty_string_is_unset_not_disable():
    """空字符串表示未设置，仍由类型默认兜底；none 才是显式关闭。"""
    config = clean_author_brand({"emoji_level": "", "colloquial_level": None})
    result = resolve_effective_style(config, article_type=DEEP_ANALYSIS)
    assert "emoji_level" not in result["author_explicit_style"]
    assert result["effective_style"]["emoji_level"] == "low"
    assert result["sources"]["emoji_level"] == "type_default"


def test_faithful_mode_ignores_type_expression_baseline():
    """faithful 不套用类型表达基线，仅保留显式值；类型内容字段不被注入。"""
    result = resolve_effective_style(
        {"colloquial_level": "low"}, article_type=DEEP_ANALYSIS, mode="faithful"
    )
    assert result["faithful"] is True
    assert result["type_baseline_applied"] is False
    assert result["type_default_style"] == default_style_baseline(DEEP_ANALYSIS)
    assert result["effective_style"] == {"colloquial_level": "low"}
    assert result["sources"]["emoji_level"] == "unset"


# ---- 五、medium 非机械化文案 + 不降低事实/深度 ----


def test_medium_guidance_is_natural_and_non_mechanical():
    for field in ("metaphor_tendency", "rhetorical_question_tendency", "emoji_level"):
        text = STYLE_FIELD_GUIDANCE[field]["medium"]
        assert "不是每段" in text or "非每段" in text or "按主题自然使用" in text, field
        assert "机械" in text or "不堆砌" in text or "不要连续追问" in text, field


def test_low_emoji_guidance_allows_skip_for_serious_topics():
    text = STYLE_FIELD_GUIDANCE["emoji_level"]["low"]
    assert "0-4" in text
    assert "可不用" in text
    assert "不放在正文句中" in text


def test_rendered_guidance_keeps_fact_boundary_with_medium_style():
    """深度分析在 medium 表达下仍保留「不改变事实/数字/代码」的边界。"""
    result = resolve_effective_style({}, article_type=DEEP_ANALYSIS)
    guidance = render_style_guidance(result)
    assert "边界" in guidance
    assert "不得改变事实" in guidance
    assert "medium" not in guidance  # 渲染的是可执行文案，不暴露枚举值
    assert "自然使用" in guidance
