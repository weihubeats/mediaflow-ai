"""Task 5：文章体裁与发布平台风格解耦的确定性验收测试。

覆盖：
1. 平台表达风格与文章体裁正交（wechat 只约束阅读体验，不改变 deep_analysis 技术深度/证据标准）；
2. angle 必须输出 reader_payoff 与 hook；editorial_brief / outline 的公众号约束；
3. 大纲确定性检查：第一章不得以测量口径/素材边界开篇；同一限制不得多章反复论述；
4. 固定开头必须位于正文最前、所有章节标题之前（含历史正文自动迁移）；
5. style_polish：wechat 对 deep_analysis 开放结构性调整，但事实/数字/证据边界受保护；
6. 质量审查：公众号阅读体验进入 must_fix，不只是 warning；
7. 验收：同一份 OpenIDEA 素材在三种组合下的确定性指标对比（非模型主观评分）。
"""

from __future__ import annotations

from pathlib import Path

from mediaflow.branding.config import AUTHOR_BRAND_DEFAULTS
from mediaflow.branding.service import (
    apply_brand_to_content_detailed,
    validate_brand_application,
)
from mediaflow.pipeline.article_types import (
    article_type_content_checks,
    brief_strategy_for_type,
    outline_strategy_for_type,
    quality_review_profile_for,
)
from mediaflow.pipeline.editorial import analyze_outline_quality
from mediaflow.pipeline.editorial_quality import build_editorial_quality_review
from mediaflow.pipeline.platform_style import (
    analyze_platform_reading_experience,
    normalize_platform,
    platform_style_profile_for,
    render_platform_quality_checks,
    render_platform_style_guidance,
)
from mediaflow.pipeline.style_polish_policy import (
    render_style_polish_guidance,
    style_polish_profile_for,
)

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "mediaflow" / "prompts"


def _brand(**overrides) -> dict:
    config = {
        **AUTHOR_BRAND_DEFAULTS,
        "author_name": "小奏",
        "author_signature": "小奏技术",
        "opening_enabled": True,
        "opening_template": "大家好，这里是小奏技术，觉得文章不错可以点个赞和关注",
        "ending_enabled": False,
        "signature_enabled": False,
    }
    config.update(overrides)
    return config


OPENING = "大家好，这里是小奏技术，觉得文章不错可以点个赞和关注"

OPENIDEA_MATERIAL = (
    "OpenIDEA 是一个面向开发者的开源 AI 编程助手，支持本地模型与云端模型切换。"
    "README 声称在 16GB 笔记本上冷启动 1.2 秒，热缓存命中率 78%，但未说明测试数据集与测量口径。"
    "源码包含 backend/engine/scheduler.py、backend/core/cache.py 与插件加载器 plugin_loader.py。"
)


# ---------------------------------------------------------------------------
# 1. 平台风格与文章体裁正交
# ---------------------------------------------------------------------------


def test_wechat_style_guidance_is_orthogonal_to_article_type():
    profile = platform_style_profile_for("wechat")
    assert profile["key"] == "wechat"
    assert profile["applies_to_prompt"] is True
    assert profile["paragraph"]["max_chars"] == 120
    assert profile["opening"]["hook_paragraphs"] == 3
    assert any("开头" in item for item in profile["must_fix_checks"])
    assert any("结尾" in item for item in profile["must_fix_checks"])

    deep_guidance = render_platform_style_guidance("wechat", article_type="deep_analysis")
    assert "短段落" in deep_guidance
    assert "自然口语" in deep_guidance
    assert "Emoji" in deep_guidance
    assert "术语" in deep_guidance
    assert "开头" in deep_guidance and "结尾" in deep_guidance
    # 平台风格不得覆盖深度分析体裁：必须明确保留源码证据、数据口径与技术推理
    assert "保留源码证据" in deep_guidance or "不得删除源码路径" in deep_guidance
    assert "不得删除源码路径" in deep_guidance
    assert "证据边界" in deep_guidance
    assert "项目推荐" in deep_guidance  # 明确不得把深度分析改写成项目推荐

    project_guidance = render_platform_style_guidance("wechat", article_type="project_recommendation")
    assert "项目推荐" in project_guidance
    assert "不堆砌源码细节" in project_guidance

    # 通用平台不注入任何平台风格，避免影响既有行为
    assert render_platform_style_guidance("generic") == ""
    assert render_platform_style_guidance("") == ""
    assert platform_style_profile_for("generic")["applies_to_prompt"] is False
    assert normalize_platform("") == "generic"
    assert normalize_platform("公众号") == "wechat"


def test_article_type_profiles_are_not_changed_by_platform():
    # 平台与体裁解耦：deep_analysis 的证据标准由体裁决定，不因 wechat 降低
    deep = quality_review_profile_for("deep_analysis")
    assert deep["requires_source_paths"] is True
    assert deep["requires_benchmark"] is True
    assert deep["requires_technical_reasoning"] is True

    project = quality_review_profile_for("project_recommendation")
    assert project["requires_source_paths"] is False
    assert project["requires_benchmark"] is False
    assert brief_strategy_for_type("deep_analysis")["mode"] == "research"
    assert brief_strategy_for_type("project_recommendation")["mode"] == "reader_value"
    assert outline_strategy_for_type("deep_analysis")["research_fields_required"] is True
    assert outline_strategy_for_type("project_recommendation")["mode"] == "reader_value"


def test_platform_quality_checks_require_must_fix_for_wechat():
    checks = render_platform_quality_checks("wechat")
    assert "must_fix_issues" in checks
    for keyword in ("开头", "超长段落", "源码路径", "素材不足", "重复", "读者收益", "判断", "结尾"):
        assert keyword in checks
    assert render_platform_quality_checks("generic") == ""


def test_type_style_vars_inject_platform_guidance_and_keep_author_style():
    from mediaflow.pipeline.context import GenerationContext
    from mediaflow.pipeline.stages import _type_style_vars

    ctx = GenerationContext(
        run_id="r-platform",
        platform="wechat",
        article_type="deep_analysis",
        target_words=2000,
    )
    values = _type_style_vars(ctx)
    assert values["platform"] == "wechat"
    assert "微信公众号" in values["platform_style_guidance"]
    assert values["platform_quality_checks"]
    assert values["article_type"] == "deep_analysis"
    # 作者风格仍独立存在，平台风格不覆盖作者显式配置
    assert values["author_style_guidance"]
    assert "保留用户显式设置的表达习惯" in values["platform_style_guidance"]

    generic_ctx = GenerationContext(
        run_id="r-generic",
        platform="generic",
        article_type="deep_analysis",
        target_words=2000,
    )
    generic_values = _type_style_vars(generic_ctx)
    assert generic_values["platform_style_guidance"] == ""
    assert generic_values["platform_quality_checks"] == ""


# ---------------------------------------------------------------------------
# 2. 选题与大纲 Prompt 约束
# ---------------------------------------------------------------------------


def test_angle_prompt_requires_reader_payoff_and_hook():
    source = (PROMPTS_DIR / "angle.j2").read_text(encoding="utf-8")
    assert '"reader_payoff"' in source
    assert '"hook"' in source
    assert "reader_payoff 与 hook 必须填写且具体" in source
    assert "platform_style_guidance" in source


def test_editorial_brief_and_outline_prompts_include_wechat_constraints():
    brief = (PROMPTS_DIR / "editorial_brief.j2").read_text(encoding="utf-8")
    assert "platform_style_guidance" in brief
    assert "core_question 必须面向读者" in brief
    assert "禁止写成「X 的测量口径/素材边界/证据缺口/源码采样范围是什么」" in brief

    outline = (PROMPTS_DIR / "outline.j2").read_text(encoding="utf-8")
    assert "platform_style_guidance" in outline
    assert "第一章禁止以测量口径" in outline
    assert "不要在多个章节反复论述同一个限制" in outline
    assert "重要技术限制/风险必须保留" in outline

    review = (PROMPTS_DIR / "quality_review.j2").read_text(encoding="utf-8")
    assert "platform_quality_checks" in review
    assert "must_fix_issues" in review


# ---------------------------------------------------------------------------
# 3. 大纲确定性检查
# ---------------------------------------------------------------------------


def test_wechat_outline_rejects_scope_first_section_and_repeated_limitation():
    sections = [
        {
            "section_id": "section-1",
            "title": "测量口径与素材边界说明",
            "section_purpose": "说明数据测量口径与素材边界",
            "core_message": "先交代测量口径和素材边界",
            "necessary_facts": ["README 声称冷启动 1.2 秒"],
            "recommended_expression": "克制说明",
        },
        {
            "section_id": "section-2",
            "title": "它到底解决什么问题",
            "section_purpose": "让读者判断与自己是否相关",
            "core_message": "用具体场景说明项目定位",
            "necessary_facts": ["支持本地与云端模型切换"],
            "recommended_expression": "场景化开头",
        },
        {
            "section_id": "section-3",
            "title": "先别急着上：这些限制要看清",
            "section_purpose": "说明使用限制与门槛",
            "core_message": "目前只支持桌面端，移动端不支持，部署门槛较高，性能数据缺少测量口径",
            "necessary_facts": ["仅支持 macOS 与 Windows"],
            "recommended_expression": "明确边界",
        },
        {
            "section_id": "section-4",
            "title": "边界再提醒一次",
            "section_purpose": "再次强调限制",
            "core_message": "目前只支持桌面端，移动端不支持，部署门槛较高，性能数据缺少测量口径",
            "necessary_facts": ["仅支持 macOS 与 Windows"],
            "recommended_expression": "明确边界",
        },
    ]
    wechat = analyze_outline_quality(sections, article_type="deep_analysis", platform="wechat")
    assert wechat["ok"] is False
    assert any("第一章" in issue and "测量口径" in issue for issue in wechat["issues"])
    assert any("多章反复论述同一技术限制" in issue for issue in wechat["issues"])
    kinds = {item["kind"] for item in wechat["platform_issues"]}
    assert "outline_first_section_scope" in kinds
    assert "outline_repeated_limitation" in kinds

    # 非微信平台保持原有行为，不追加平台结构约束
    generic = analyze_outline_quality(sections, article_type="deep_analysis")
    assert generic["platform_issues"] == []
    assert not any("第一章" in issue for issue in generic["issues"])


def test_wechat_outline_accepts_reader_first_and_single_limitation():
    sections = [
        {
            "section_id": "section-1",
            "title": "为什么你的 AI 文章总像模板？",
            "section_purpose": "用读者痛点场景切入",
            "core_message": "从写作者的烦恼引出项目定位",
            "necessary_facts": ["支持本地与云端模型切换"],
            "recommended_expression": "场景化问句开头",
        },
        {
            "section_id": "section-2",
            "title": "1.2 秒冷启动可信吗",
            "section_purpose": "说明性能数字与测试条件",
            "core_message": "保留 README 声称并说明缺少测量口径",
            "necessary_facts": ["README 声称冷启动 1.2 秒"],
            "recommended_expression": "先给结论再解释口径",
        },
        {
            "section_id": "section-3",
            "title": "谁适合现在试",
            "section_purpose": "给出采用判断与行动建议",
            "core_message": "建议先在个人项目试用，不适合团队生产环境",
            "necessary_facts": ["仅支持桌面端"],
            "recommended_expression": "明确观点与下一步",
        },
    ]
    quality = analyze_outline_quality(
        sections, article_type="project_recommendation", platform="wechat"
    )
    assert quality["platform_issues"] == []
    assert quality["ok"] is True, quality["issues"]


# ---------------------------------------------------------------------------
# 4. 固定开头必须位于正文最前
# ---------------------------------------------------------------------------


def test_fixed_opening_is_placed_before_all_headings():
    content = "### 第一节\n\n正文第一段。\n\n### 第二节\n\n正文第二段。"
    report = apply_brand_to_content_detailed(content, _brand())
    result = report["content"]
    assert report["applied"]["opening"] is True
    assert result.startswith(OPENING)
    assert result.index(OPENING) < result.index("### 第一节") < result.index("正文第一段")
    assert result.count(OPENING) == 1
    validation = validate_brand_application(result, _brand())
    assert validation["ok"] is True, validation["issues"]
    assert validation["checks"]["opening"]["passed"] is True
    assert validation["checks"]["opening"]["at_top"] is True


def test_legacy_opening_after_heading_is_moved_to_top():
    legacy = f"### 第一节\n\n{OPENING}\n\n正文第一段。"
    report = apply_brand_to_content_detailed(legacy, _brand())
    result = report["content"]
    assert result.startswith(OPENING)
    assert result.index(OPENING) < result.index("### 第一节")
    assert result.count(OPENING) == 1
    assert any("不在正文最前" in warning for warning in report["warnings"])
    assert validate_brand_application(result, _brand())["ok"] is True


# ---------------------------------------------------------------------------
# 5. style_polish 平台权限
# ---------------------------------------------------------------------------


def test_wechat_style_polish_allows_structure_for_deep_analysis():
    deep_generic = style_polish_profile_for("deep_analysis")
    assert deep_generic["restructure_allowed"] is False
    assert deep_generic["structure_policy"] == "preserve"

    deep_wechat = style_polish_profile_for("deep_analysis", platform="wechat")
    assert deep_wechat["restructure_allowed"] is True
    assert deep_wechat["structure_policy"] == "restructure"
    assert deep_wechat["platform"] == "wechat"
    actions = " ".join(deep_wechat["allowed_actions"])
    for keyword in ("合并重复章节", "拆分长段落", "调整章节顺序", "修改小标题", "自然过渡", "开头与结尾"):
        assert keyword in actions, keyword
    protected = " ".join(deep_wechat["protected"])
    assert "不得修改事实" in protected
    assert "证据边界" in protected
    assert "不得把推断写成确定事实" in protected

    guidance = render_style_polish_guidance("deep_analysis", platform="wechat")
    assert "发布平台：wechat" in guidance
    assert "允许重组章节" in guidance
    assert "不得修改任何事实" in guidance

    project = style_polish_profile_for("project_recommendation")
    assert project["restructure_allowed"] is True


# ---------------------------------------------------------------------------
# 6. 质量审查：公众号阅读体验进入 must_fix
# ---------------------------------------------------------------------------

_BAD_WECHAT_ARTICLE = (
    "## 测量口径与源码采样\n\n"
    + (
        "这是一段非常长的说明文字用来模拟公众号文章里连续堆叠的大段文字内容它没有具体场景"
        "也没有问句和核心结论读者读起来会非常吃力而且没有停顿并且继续延伸很多内容让段落长度"
        "远远超过两百个字符的限制直到我们确认它确实是一个超长段落为止这里再补充一些文字确保"
        "长度足够超过阈值以便触发确定性检查逻辑继续补充更多文字确保长度超过二百二十个字符"
        "并且还要更多一些的内容让它稳稳超过阈值。"
    )
    + "\n\n"
    + (
        "源码位于 backend/mediaflow/pipeline/stages.py L120-140，"
        "backend/mediaflow/pipeline/editorial.py L20，backend/mediaflow/pipeline/context.py L30，"
        "backend/mediaflow/pipeline/platform_style.py L10，"
        "backend/mediaflow/pipeline/style_polish_policy.py L20，"
        "backend/mediaflow/pipeline/editorial_quality.py L40，"
        "backend/mediaflow/pipeline/validators.py L50，"
        "backend/mediaflow/pipeline/context_diagnostics.py L60，"
        "backend/mediaflow/pipeline/section_evidence.py L70，"
        "backend/mediaflow/pipeline/whole_article.py L80。"
    )
    + "\n\n"
    + "由于素材不足，无法根据现有素材确认结论。\n\n"
    + "## 更多说明\n\n"
    + (
        "这个功能设计合理实现清晰性能良好使用方便扩展性强文档完整社区活跃版本稳定可以长期关注"
        "也可以短期试用并且可以团队协作也可以个人使用总之是一个可以关注的方案也可以深入了解"
        "也可以持续观察也可以推荐给朋友也可以收藏也可以学习也可以参考也可以借鉴也可以思考这里"
        "继续补充一些没有观点的内容让整段仍然保持中性复述的状态不出现作者观点也不给出后续动作"
        "同时保持段落长度超过限制。"
    )
    + "\n\n"
    + "文章写到这里就结束了，后面没有更多内容。"
)

_GOOD_WECHAT_ARTICLE = (
    "## 为什么你的 AI 文章总像模板？\n\n"
    "你是不是也遇到过：素材很扎实，发到公众号却没人读完？\n\n"
    "今天聊聊 OpenIDEA 这个开源项目，它想解决的就是「写作者改稿比写稿还累」的问题。\n\n"
    "## 1.2 秒冷启动，可信吗？\n\n"
    "README 声称在 16GB 笔记本上冷启动 1.2 秒，但没有说明测试数据集。\n\n"
    "我的判断是：这个数字只能当作项目自述，不能当作实测结论。\n\n"
    "## 谁适合现在试？\n\n"
    "如果你正在做个人项目，建议先在自己的仓库试用一轮，核对插件加载与缓存命中是否稳定。\n\n"
    "如果你是团队生产环境，先等等，等官方补上测量口径再决定。\n\n"
    "下一步，先跑一遍自己的真实仓库，再决定要不要长期使用。"
)


def test_wechat_reading_experience_issues_enter_must_fix():
    report = build_editorial_quality_review(
        _BAD_WECHAT_ARTICLE,
        article_type="deep_analysis",
        platform="wechat",
    )
    platform_report = report["platform_reading_experience"]
    assert platform_report["applicable"] is True
    assert platform_report["ok"] is False
    issue_types = {item["issue_type"] for item in platform_report["issues"]}
    assert "wechat_opening_hook_missing" in issue_types
    assert "wechat_long_paragraph" in issue_types
    assert "wechat_source_path_overuse" in issue_types
    assert "wechat_material_gap_phrase" in issue_types
    assert "wechat_reader_payoff_missing" in issue_types
    assert "wechat_author_judgment_missing" in issue_types
    assert "wechat_ending_weak" in issue_types
    # 所有平台阅读体验问题都是 must_fix，而不是 warning
    assert all(item["must_fix"] is True for item in platform_report["issues"])
    assert all(item["dimension"] == "platform_reading_experience" for item in platform_report["issues"])
    must_fix_dimensions = {item.get("dimension") for item in report["must_fix_paragraphs"]}
    assert "platform_reading_experience" in must_fix_dimensions
    assert report["ok"] is False

    # generic 平台不追加公众号阅读体验检查
    generic = build_editorial_quality_review(
        _BAD_WECHAT_ARTICLE,
        article_type="deep_analysis",
        platform="generic",
    )
    assert generic["platform_reading_experience"]["applicable"] is False
    assert generic["platform_reading_experience"]["issues"] == []
    assert not any(
        item.get("dimension") == "platform_reading_experience"
        for item in generic["issues"]
    )


def test_good_wechat_article_passes_platform_reading_checks():
    review, issues = analyze_platform_reading_experience(
        _GOOD_WECHAT_ARTICLE,
        platform="wechat",
        article_type="deep_analysis",
    )
    assert review["applicable"] is True
    assert review["ok"] is True, [item["message"] for item in issues]
    assert issues == []
    assert review["metrics"]["hook_present"] is True
    assert review["metrics"]["payoff_present"] is True
    assert review["metrics"]["judgment_present"] is True
    assert review["metrics"]["ending_ok"] is True


# ---------------------------------------------------------------------------
# 7. 验收：同一份 OpenIDEA 素材在三种组合下的确定性对比
# ---------------------------------------------------------------------------


def test_three_combinations_same_material_deterministic_comparison():
    """同一份 OpenIDEA 素材：deep_analysis+generic / deep_analysis+wechat /
    project_recommendation+wechat 的技术准确性标准与阅读体验指标对比（非模型主观评分）。"""
    configs = [
        ("deep_generic", "deep_analysis", "generic"),
        ("deep_wechat", "deep_analysis", "wechat"),
        ("project_wechat", "project_recommendation", "wechat"),
    ]
    results: dict[str, dict] = {}
    for name, article_type, platform in configs:
        type_profile = quality_review_profile_for(article_type)
        brief = brief_strategy_for_type(article_type)
        outline = outline_strategy_for_type(article_type)
        polish = style_polish_profile_for(article_type, platform=platform)
        guidance = render_platform_style_guidance(platform, article_type=article_type)
        content_checks = article_type_content_checks(
            "OpenIDEA 的 README 声称冷启动 1.2 秒，但没有给出测量口径；"
            "源码 backend/engine/scheduler.py 使用单线程调度。",
            article_type,
        )
        results[name] = {
            "article_type": article_type,
            "platform": platform,
            "requires_source_paths": type_profile["requires_source_paths"],
            "requires_benchmark": type_profile["requires_benchmark"],
            "requires_technical_reasoning": type_profile["requires_technical_reasoning"],
            "brief_mode": brief["mode"],
            "outline_mode": outline["mode"],
            "restructure_allowed": polish["restructure_allowed"],
            "platform_guidance_len": len(guidance),
            "platform_guidance": guidance,
            "type_check_metrics": content_checks.get("metrics") or {},
        }

    # 1) 技术准确性标准由体裁决定：两种 deep_analysis 组合完全一致，不因平台降低
    assert results["deep_generic"]["requires_source_paths"] is True
    assert results["deep_wechat"]["requires_source_paths"] is True
    assert results["deep_wechat"]["requires_benchmark"] is True
    assert results["deep_wechat"]["requires_technical_reasoning"] is True
    assert results["deep_generic"]["requires_source_paths"] == results["deep_wechat"]["requires_source_paths"]
    assert results["deep_generic"]["requires_benchmark"] == results["deep_wechat"]["requires_benchmark"]

    # 2) 项目推荐体裁保持 reader_value 策划与轻量事实标准，不被 wechat 改成深度分析
    assert results["project_wechat"]["requires_source_paths"] is False
    assert results["project_wechat"]["brief_mode"] == "reader_value"
    assert results["project_wechat"]["outline_mode"] == "reader_value"
    assert results["deep_wechat"]["brief_mode"] == "research"
    assert results["deep_wechat"]["outline_mode"] == "research"

    # 3) 平台阅读体验由平台决定：wechat 组合都有平台指导，generic 没有
    assert results["deep_generic"]["platform_guidance_len"] == 0
    assert results["deep_wechat"]["platform_guidance_len"] > 0
    assert results["project_wechat"]["platform_guidance_len"] > 0
    assert "短段落" in results["deep_wechat"]["platform_guidance"]
    assert "不得删除源码路径" in results["deep_wechat"]["platform_guidance"]

    # 4) 修订权限：wechat 允许结构优化；generic 深度分析只做语言润色
    assert results["deep_generic"]["restructure_allowed"] is False
    assert results["deep_wechat"]["restructure_allowed"] is True
    assert results["project_wechat"]["restructure_allowed"] is True

    # 5) 同一份素材的阅读体验确定性检查：deep_analysis+wechat 用同一正文也能得到可比较指标
    deep_review, _ = analyze_platform_reading_experience(
        _GOOD_WECHAT_ARTICLE,
        platform="wechat",
        article_type="deep_analysis",
    )
    project_review, _ = analyze_platform_reading_experience(
        _GOOD_WECHAT_ARTICLE,
        platform="wechat",
        article_type="project_recommendation",
    )
    generic_review, _ = analyze_platform_reading_experience(
        _GOOD_WECHAT_ARTICLE,
        platform="generic",
        article_type="deep_analysis",
    )
    assert deep_review["applicable"] is True
    assert project_review["applicable"] is True
    assert generic_review["applicable"] is False
    # 阅读体验指标来自同一套确定性规则，不依赖模型主观评分
    assert deep_review["metrics"] == project_review["metrics"]
    assert set(deep_review["metrics"]) >= {
        "hook_present",
        "payoff_present",
        "judgment_present",
        "ending_ok",
        "source_path_mentions",
        "long_paragraph_count",
    }
