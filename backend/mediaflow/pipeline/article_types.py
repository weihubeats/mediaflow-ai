"""文章类型注册表（唯一事实来源）。

Phase 1：集中定义文章类型元数据、别名归一化、类型默认风格基线，供
style / branding / narrative / articles / pipeline 等模块统一查询，
不再各自维护独立的类型常量或别名表。

设计约定：
- 6 个主类型：技术项目推荐、技术教程、技术深度分析、行业热点解读、
  个人观点评论、产品体验分享；
- 2 个扩展类型：技术原理解释、产品/竞品对比；
- 旧 key（project_intro / github_deep_dive / technical / opinion / ...）
  统一通过别名映射到 canonical key；
- 未知类型不静默映射到不相关类型：归一化返回清理后的原字符串（最长 32 字符），
  并由 resolve_article_type 标记 known=False / unknown=True，风格基线为空；
- 本模块只提供数据与确定性解析，不依赖数据库、不修改任何 Prompt 行为。

注意：`narrative_type` 字段是现有叙述规划层（pipeline/narrative.py）使用的
历史执行维度 key，保留它是为了让 Phase 1 不改变既有生成 Prompt 与 Mock 行为。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# 结构化作者风格字段（Phase 1 扩展；值为空字符串表示用户未显式设置）
# ---------------------------------------------------------------------------

STYLE_FIELDS: tuple[str, ...] = (
    "colloquial_level",
    "paragraph_length_preference",
    "emoji_level",
    "heading_style",
    "metaphor_tendency",
    "rhetorical_question_tendency",
    "opinion_strength",
    "technical_simplification",
    "title_style_preference",
)

STYLE_FIELD_LABELS: dict[str, str] = {
    "colloquial_level": "口语化程度",
    "paragraph_length_preference": "段落长度偏好",
    "emoji_level": "Emoji 使用程度",
    "heading_style": "标题层级/小标题风格",
    "metaphor_tendency": "比喻使用倾向",
    "rhetorical_question_tendency": "反问使用倾向",
    "opinion_strength": "观点表达强度",
    "technical_simplification": "技术解释通俗程度",
    "title_style_preference": "标题风格偏好",
}

# 受约束的枚举取值；空字符串统一表示「未显式设置」
STYLE_FIELD_ENUMS: dict[str, tuple[str, ...]] = {
    "colloquial_level": ("low", "medium", "high"),
    "paragraph_length_preference": ("short", "medium", "long"),
    "emoji_level": ("none", "low", "medium", "high"),
    "heading_style": ("statement", "question", "numbered", "mixed", "minimal"),
    "metaphor_tendency": ("low", "medium", "high"),
    "rhetorical_question_tendency": ("low", "medium", "high"),
    "opinion_strength": ("light", "moderate", "strong"),
    "technical_simplification": ("technical", "balanced", "accessible"),
    "title_style_preference": (
        "concrete",
        "analytical",
        "benefit",
        "hook",
        "judgment",
        "scene",
        "concept",
        "comparison",
    ),
}

# 常见中文/旧配置写法 → canonical 枚举值
STYLE_FIELD_ALIASES: dict[str, dict[str, str]] = {
    "colloquial_level": {
        "书面": "low", "克制": "low", "低": "low", "较少": "low", "less": "low",
        "适中": "medium", "中": "medium", "适度": "medium", "平衡": "medium",
        "口语": "high", "口语化": "high", "高": "high", "较多": "high",
    },
    "paragraph_length_preference": {
        "短": "short", "短段": "short", "简短": "short", "短段落": "short",
        "中": "medium", "适中": "medium", "中等": "medium", "中段": "medium",
        "长": "long", "长段": "long", "长段落": "long", "详细": "long",
    },
    "emoji_level": {
        "不用": "none", "无": "none", "不使用": "none", "禁用": "none", "zero": "none",
        "少": "low", "少量": "low", "偶尔": "low", "低": "low",
        "中": "medium", "适中": "medium", "适度": "medium",
        "多": "high", "较多": "high", "高": "high", "大量": "high",
    },
    "heading_style": {
        "陈述句": "statement", "判断句": "statement", "结论式": "statement",
        "问题句": "question", "疑问句": "question", "提问式": "question",
        "编号": "numbered", "数字": "numbered", "序号": "numbered", "编号式": "numbered",
        "混合": "mixed", "混用": "mixed",
        "少用": "minimal", "简洁": "minimal", "无小标题": "minimal", "极简": "minimal",
    },
    "metaphor_tendency": {
        "少": "low", "低": "low", "不用": "low", "克制": "low",
        "中": "medium", "适中": "medium", "适度": "medium",
        "多": "high", "高": "high", "较多": "high", "喜欢": "high",
    },
    "rhetorical_question_tendency": {
        "少": "low", "低": "low", "不用": "low", "克制": "low",
        "中": "medium", "适中": "medium", "适度": "medium",
        "多": "high", "高": "high", "较多": "high", "频繁": "high",
    },
    "opinion_strength": {
        "轻": "light", "克制": "light", "弱": "light", "低": "light", "少": "light",
        "中": "moderate", "适中": "moderate", "平衡": "moderate", "中等": "moderate",
        "强": "strong", "鲜明": "strong", "高": "strong", "强烈": "strong", "直接": "strong",
    },
    "technical_simplification": {
        "专业": "technical", "技术": "technical", "深入": "technical", "硬核": "technical",
        "平衡": "balanced", "适中": "balanced", "中": "balanced",
        "通俗": "accessible", "易懂": "accessible", "入门": "accessible", "科普": "accessible",
    },
    "title_style_preference": {
        "具体": "concrete", "具象": "concrete", "务实": "concrete",
        "分析": "analytical", "分析型": "analytical", "深度": "analytical", "理性": "analytical",
        "收益": "benefit", "价值": "benefit", "利益": "benefit", "实用": "benefit",
        "吸睛": "hook", "悬念": "hook", "钩子": "hook", "抓眼球": "hook",
        "判断": "judgment", "观点": "judgment", "结论": "judgment", "立场": "judgment",
        "场景": "scene", "故事": "scene", "体验": "scene",
        "概念": "concept", "原理": "concept", "解释": "concept",
        "对比": "comparison", "比较": "comparison", "选型": "comparison",
    },
}


def normalize_style_value(field: str, raw: Any) -> str:
    """把结构化风格字段值归一化为受约束枚举值。

    - 空值 → ""（未设置）；
    - 合法枚举/常见中文别名 → canonical 枚举值；
    - `heading_style` 额外兼容旧自由文本字段（旧配置值原样保留，最长 64 字符），
      避免破坏已有作者品牌配置与既有测试；其它字段的非法值按未设置处理。
    """
    if field not in STYLE_FIELDS:
        return ""
    value = "" if raw is None else str(raw).strip()
    if not value:
        return ""
    lowered = value.lower()
    key = lowered.replace("-", "_").replace(" ", "_")
    enum = STYLE_FIELD_ENUMS[field]
    if key in enum:
        return key
    if lowered in enum:
        return lowered
    alias = STYLE_FIELD_ALIASES.get(field) or {}
    if lowered in alias:
        return alias[lowered]
    if key in alias:
        return alias[key]
    if value in alias:
        return alias[value]
    if field == "heading_style":
        # 兼容历史自由文本（如「问题句小标题」），不丢弃用户原有表达
        return value[:64]
    return ""


def extract_explicit_style(config: dict | None) -> dict[str, str]:
    """只提取用户显式设置（非空）的结构化风格字段，不包含任何系统默认值。"""
    if not isinstance(config, dict):
        return {}
    explicit: dict[str, str] = {}
    for field in STYLE_FIELDS:
        if field not in config:
            continue
        value = normalize_style_value(field, config.get(field))
        if value:
            explicit[field] = value
    return explicit


# ---------------------------------------------------------------------------
# 文章类型常量与元数据
# ---------------------------------------------------------------------------

PROJECT_RECOMMENDATION = "project_recommendation"
TUTORIAL = "tutorial"
DEEP_ANALYSIS = "deep_analysis"
HOT_TAKE = "hot_take"
OPINION_COMMENTARY = "opinion_commentary"
PRODUCT_EXPERIENCE = "product_experience"
TECHNICAL_EXPLAINER = "technical_explainer"
PRODUCT_COMPARISON = "product_comparison"

MAIN_ARTICLE_TYPES: tuple[str, ...] = (
    PROJECT_RECOMMENDATION,
    TUTORIAL,
    DEEP_ANALYSIS,
    HOT_TAKE,
    OPINION_COMMENTARY,
    PRODUCT_EXPERIENCE,
)
EXTENSION_ARTICLE_TYPES: tuple[str, ...] = (
    TECHNICAL_EXPLAINER,
    PRODUCT_COMPARISON,
)
ARTICLE_TYPE_KEYS: tuple[str, ...] = MAIN_ARTICLE_TYPES + EXTENSION_ARTICLE_TYPES

# 历史执行维度：现有 pipeline/narrative.py 的六种叙述规划 key。
# Phase 1 仅做映射，不改变既有生成 Prompt 与 MockProvider 行为。
NARRATIVE_PROJECT_INTRO = "project_intro"
NARRATIVE_GITHUB_DEEP_DIVE = "github_deep_dive"
NARRATIVE_TECHNICAL_EXPLAINER = "technical_explainer"
NARRATIVE_PRODUCT_COMPARISON = "product_comparison"
NARRATIVE_INDUSTRY_TREND = "industry_trend"
NARRATIVE_PERSONAL_OPINION = "personal_opinion"

NARRATIVE_EXECUTION_KEYS: tuple[str, ...] = (
    NARRATIVE_PROJECT_INTRO,
    NARRATIVE_GITHUB_DEEP_DIVE,
    NARRATIVE_TECHNICAL_EXPLAINER,
    NARRATIVE_PRODUCT_COMPARISON,
    NARRATIVE_INDUSTRY_TREND,
    NARRATIVE_PERSONAL_OPINION,
)

# 每个类型的元数据至少包含以下 15 个字段；另附 narrative_type / 标签等内部字段。
_ARTICLE_TYPES: dict[str, dict[str, Any]] = {
    PROJECT_RECOMMENDATION: {
        "canonical_key": PROJECT_RECOMMENDATION,
        "display_name": "技术项目推荐",
        "target_audience": "想快速判断一个开源项目/技术工具是否值得了解、采用或推荐的开发者与技术人员。",
        "writing_goal": "用可核对的事实和真实取舍，帮助读者快速判断项目定位、核心能力、适用人群与采用前需要验证的条件。",
        "narrative_structure": [
            "从读者问题、使用场景或一句克制定位切入",
            "交代项目核心能力与可核对事实",
            "说明关键设计取舍、使用成本与局限",
            "给出适合与不适合的人群，以及采用前要验证的条件",
        ],
        "opening_strategy": "从具体问题、使用场景或可核对差异点切入，不先铺陈宏大行业背景。",
        "body_organization": (
            "按「问题/定位 → 能力与证据 → 取舍与成本 → 适用边界」组织；"
            "章节围绕读者决策推进，而非逐条翻译 README。"
        ),
        "technical_depth": "中等：解释读者决策需要理解的机制与接入前提，保留关键数字口径，避免堆砌内部实现细节。",
        "language_characteristics": "简洁、面向决策、克制；判断集中在取舍与边界处，不把推荐写成软文。",
        "ending_strategy": "给出谁适合/谁不适合的明确边界与采用前检查项，可保留一个待验证问题，不强行升华。",
        "section_roles": [
            "opening", "problem", "positioning", "capability_evidence", "onboarding",
            "mechanism", "tradeoff", "fit_boundary", "checklist",
        ],
        "research_focus": [
            "项目定位与目标用户", "核心能力与输入输出", "关键数字及其口径",
            "部署/接入前提", "维护成本与限制", "竞品/替代方案差异",
        ],
        "review_checklist": [
            "项目定位是否清楚：解决什么问题、不解决什么问题、面向谁",
            "核心卖点是否突出，是否聚焦而不是功能清单堆砌",
            "是否回到读者实际问题或使用场景，而不是罗列参数",
            "是否存在事实错误：数字、版本、功能、部署前提与素材/事实清单不一致",
            "是否存在夸大宣传或绝对化表述，是否保留 README 自述与条件限定",
            "使用方式是否准确：安装、启动、配置、导入步骤没有编造或省略关键前提",
            "适用人群与不适用场景是否明确，是否说明采用前要验证什么",
            "是否具有公众号阅读感：短段落、自然承接、有场景或比喻，不像研究报告",
            "是否有重复段落、无意义扩写或为凑字数重复同一个卖点",
            "是否符合作者风格与作者判断边界，且不虚构亲历或实测",
        ],
        "default_style_baseline": {
            "colloquial_level": "high",
            "paragraph_length_preference": "short",
            "emoji_level": "low",
            "heading_style": "mixed",
            "metaphor_tendency": "medium",
            "rhetorical_question_tendency": "medium",
            "opinion_strength": "moderate",
            "technical_simplification": "accessible",
            "title_style_preference": "concrete",
        },
        "writing_template": "article_type/project_recommendation",
        "narrative_type": NARRATIVE_PROJECT_INTRO,
        "narrative_label": "技术项目介绍",
        "narrative_short_label": "项目介绍",
        "is_extension": False,
    },
    TUTORIAL: {
        "canonical_key": TUTORIAL,
        "display_name": "技术教程",
        "target_audience": "希望按步骤完成某项技术实践、需要可复现路径与排错提示的开发者。",
        "writing_goal": "让读者理解目标、按可执行步骤完成实践，并知道关键前提、验证方式与常见失败点。",
        "narrative_structure": [
            "说明目标、适用场景与完成后的结果",
            "列出前置条件、环境与版本",
            "按步骤推进，每步给出操作、原因与验证方式",
            "给出常见问题、边界条件与下一步延伸",
        ],
        "opening_strategy": "从读者要完成的任务或完成后的具体结果切入，快速交代前提与版本。",
        "body_organization": "按操作顺序分步组织；每步包含「做什么 → 为什么 → 如何验证」，关键配置/代码与排错提示就近放置。",
        "technical_depth": "实用且可复现：给出必要命令/配置/代码，解释关键参数，不假设读者已掌握所有背景。",
        "language_characteristics": "清晰、直接、指令式但不生硬；步骤之间衔接明确，避免空泛背景与多余抒情。",
        "ending_strategy": "回顾完成结果与验证方式，列出常见坑/边界，给出可继续深入的方向或检查清单。",
        "section_roles": ["opening", "prerequisites", "steps", "verification", "troubleshooting", "next_steps"],
        "research_focus": ["前置条件与版本", "操作步骤与命令", "配置/代码示例", "验证方式", "常见错误与排错", "边界条件与限制"],
        "review_checklist": [
            "目标与完成标准是否明确",
            "前置条件、版本和环境是否交代",
            "步骤是否可执行且顺序合理",
            "是否给出验证方式与常见失败点",
            "代码/命令是否与素材一致，不编造参数",
        ],
        "default_style_baseline": {
            "colloquial_level": "medium",
            "paragraph_length_preference": "medium",
            "emoji_level": "low",
            "heading_style": "numbered",
            "metaphor_tendency": "low",
            "rhetorical_question_tendency": "low",
            "opinion_strength": "light",
            "technical_simplification": "accessible",
            "title_style_preference": "benefit",
        },
        "writing_template": "article_type/tutorial",
        "narrative_type": NARRATIVE_TECHNICAL_EXPLAINER,
        "narrative_label": "技术原理解释",
        "narrative_short_label": "原理拆解",
        "is_extension": False,
    },
    DEEP_ANALYSIS: {
        "canonical_key": DEEP_ANALYSIS,
        "display_name": "技术深度分析",
        "target_audience": "希望看懂关键设计、源码实现、证据链与架构取舍的进阶开发者与技术决策者。",
        "writing_goal": (
            "沿模块/调用链/关键实现拆解机制，绑定源码与测试证据，"
            "区分事实、推断与项目自述，并给出适用边界与独立判断。"
        ),
        "narrative_structure": [
            "从项目要解决的问题或关键设计选择切入",
            "沿模块/调用链/关键实现拆解机制，绑定源码路径与证据",
            "对照性能/测试数据与设计代价，区分事实、推断与项目自述",
            "收束到适用边界、风险与作者独立判断",
        ],
        "opening_strategy": "从关键设计选择、实现约束、可核对的性能/测试数据或容易被 README 掩盖的问题切入。",
        "body_organization": (
            "按「问题与设计选择 → 关键实现证据 → 性能/测试可信度 → 边界与判断」推进；"
            "结论尽量绑定文件路径、函数/类、调用链或测试数据。"
        ),
        "technical_depth": "高：深入源码实现、模块边界、配置与失败模式，明确数据口径与测量条件，不把 README 声称直接当事实。",
        "language_characteristics": "精确、克制、证据密度高；术语使用准确，允许作者判断但必须与源码事实分开标注。",
        "ending_strategy": "收束源码证据支持的判断、适用边界与仍待验证的假设，不写空泛展望。",
        "section_roles": [
            "opening", "problem_design_choice", "implementation_evidence",
            "performance_test", "tradeoff_risk", "boundary_judgment",
        ],
        "research_focus": [
            "源码路径与关键符号", "模块边界与调用链", "实现细节与配置",
            "基准/测试原始数据与测量条件", "设计取舍与失败模式", "README 声称与源码证据差异",
        ],
        "review_checklist": [
            "关键结论是否有可核对证据，是否区分源码事实、README 声称、推断与作者观点",
            "源码路径、函数/类/模块与调用链描述是否准确，能否在素材/源码证据中定位",
            "技术推理是否完整：问题→机制/实现→结果→边界，是否跳过关键推导",
            "性能/测试数据是否可比：条件、口径、基准、样本与环境是否说明，是否把 README 声称当实测",
            "事实与推断是否明确区分，推断/观点是否使用不确定性措辞",
            "是否存在源码堆砌：堆叠路径/符号/代码却缺少解释与取舍",
            "是否存在逻辑漏洞：无证据因果、相关性当因果、前后矛盾、范围越界",
        ],
        # 职责边界：文章类型只决定内容深度/专业程度（technical_simplification=technical、
        # opinion_strength=moderate、heading/title=analytical 保持不变），表达层字段只做
        # 作者未设置时的温和兜底（medium / low），避免深度分析默认长段落+零口语+无 Emoji
        # 把文章写成研究报告。medium 是「按主题自然使用」的上限，不是每段必须套用。
        "default_style_baseline": {
            "colloquial_level": "medium",
            "paragraph_length_preference": "medium",
            "emoji_level": "low",
            "heading_style": "statement",
            "metaphor_tendency": "medium",
            "rhetorical_question_tendency": "medium",
            "opinion_strength": "moderate",
            "technical_simplification": "technical",
            "title_style_preference": "analytical",
        },
        "writing_template": "article_type/deep_analysis",
        "narrative_type": NARRATIVE_GITHUB_DEEP_DIVE,
        "narrative_label": "GitHub 开源项目深度分析",
        "narrative_short_label": "开源项目深挖",
        "is_extension": False,
    },
    HOT_TAKE: {
        "canonical_key": HOT_TAKE,
        "display_name": "行业热点解读",
        "target_audience": "关注行业变化、希望快速分辨趋势信号与噪音的技术从业者与内容读者。",
        "writing_goal": "把事件/数据信号、驱动因素、不确定性与可观察指标分开，帮助读者判断趋势是否成立以及接下来看什么。",
        "narrative_structure": [
            "从可验证的变化/数据/事件信号切入",
            "解释驱动因素、参与者与技术条件",
            "给出不同情景、反例与不确定性",
            "列出接下来值得观察的指标与判断节点",
        ],
        "opening_strategy": "从具体变化、数据信号、反例或关键时间线切入，避免宏大叙事开场。",
        "body_organization": "按「信号 → 驱动机制 → 情景与反例 → 观察指标」组织；事实、因果解释与情景推断分层呈现。",
        "technical_depth": "中低到中等：解释趋势背后的技术条件与约束，但不堆砌无关实现细节。",
        "language_characteristics": "有节奏、面向判断；允许鲜明观点与反问，但预测必须标注为判断/推断并说明不确定性。",
        "ending_strategy": "列出未来可验证的观察指标、不同情景的判断条件或当前证据最薄弱环节，不把预测写成事实。",
        "section_roles": ["opening", "signal", "drivers", "scenarios_counterpoints", "indicators", "judgment"],
        "research_focus": [
            "时间线与关键事件", "可验证数据与口径", "驱动因素与约束",
            "参与者与案例", "反例与不确定性", "可观察指标",
        ],
        "review_checklist": [
            "趋势判断是否有证据与时间维度",
            "是否区分事实信号、因果解释与情景推断",
            "是否给出反例或不确定性",
            "是否避免用单个案例推导全行业",
            "是否列出可观察的后续指标",
        ],
        "default_style_baseline": {
            "colloquial_level": "medium",
            "paragraph_length_preference": "medium",
            "emoji_level": "low",
            "heading_style": "statement",
            "metaphor_tendency": "medium",
            "rhetorical_question_tendency": "medium",
            "opinion_strength": "strong",
            "technical_simplification": "accessible",
            "title_style_preference": "hook",
        },
        "writing_template": "article_type/hot_take",
        "narrative_type": NARRATIVE_INDUSTRY_TREND,
        "narrative_label": "行业趋势分析",
        "narrative_short_label": "趋势观察",
        "is_extension": False,
    },
    OPINION_COMMENTARY: {
        "canonical_key": OPINION_COMMENTARY,
        "display_name": "个人观点评论",
        "target_audience": "希望听到作者独立判断、推理依据、反方回应与判断边界的读者。",
        "writing_goal": "清楚表达作者的独立判断、依据、反方观点以及什么条件下会改变看法，并区分事实、推断与观点。",
        "narrative_structure": [
            "直接亮出核心判断或一个具体观察",
            "交代判断依据、个人推理过程与证据边界",
            "正面回应反方或竞争性解释",
            "说明判断的适用边界与什么新证据会改变看法",
        ],
        "opening_strategy": "直接给出有边界的判断句，或从具体观察、反常识现象、被忽略的代价切入。",
        "body_organization": "按「明确判断 → 推理与依据 → 反方/边界 → 改变条件」组织；观点必须写出推理链，事实与判断分开标注。",
        "technical_depth": "中等：只保留支撑判断所需的技术事实与机制，不把评论写成项目介绍。",
        "language_characteristics": "允许第一人称与明确判断，语气可以更直接；但不得虚构个人经历，观点不得包装成无证据事实。",
        "ending_strategy": "说明什么条件下会改变判断，给出读者可自行验证的检查项，收束到具体判断而非空洞号召。",
        "section_roles": ["opening", "thesis", "reasoning_evidence", "counterargument", "boundary", "change_conditions"],
        "research_focus": ["作者关注的关键变量", "支持判断的事实", "推理链与隐含假设", "反方论据", "判断边界与可验证条件"],
        "review_checklist": [
            "核心判断是否清晰且有边界",
            "是否写出依据与推理链而非只下结论",
            "是否回应反方或竞争性解释",
            "事实、推断与观点是否分开标注",
            "是否避免虚构个人经历或把观点当事实",
        ],
        "default_style_baseline": {
            "colloquial_level": "medium",
            "paragraph_length_preference": "medium",
            "emoji_level": "low",
            "heading_style": "statement",
            "metaphor_tendency": "medium",
            "rhetorical_question_tendency": "high",
            "opinion_strength": "strong",
            "technical_simplification": "balanced",
            "title_style_preference": "judgment",
        },
        "writing_template": "article_type/opinion_commentary",
        "narrative_type": NARRATIVE_PERSONAL_OPINION,
        "narrative_label": "个人观点文章",
        "narrative_short_label": "个人观点",
        "is_extension": False,
    },
    PRODUCT_EXPERIENCE: {
        "canonical_key": PRODUCT_EXPERIENCE,
        "display_name": "产品体验分享",
        "target_audience": "想了解某个产品/工具真实使用场景、体验细节、优缺点与适用人群的读者。",
        "writing_goal": "围绕具体使用场景分享可核对的体验与取舍，说明产品适合谁、不适合谁以及使用前要注意什么。",
        "narrative_structure": [
            "从具体使用场景或一个直观体验切入",
            "按使用流程/关键场景展开体验与细节",
            "说明优点背后的条件、缺点与使用代价",
            "给出适合人群、替代选择与使用建议",
        ],
        "opening_strategy": "从具体使用场景、一个直观体验或一个常见期待与现实落差切入。",
        "body_organization": "按「场景 → 体验细节 → 优缺点与条件 → 适用建议」组织；体验必须基于素材可核对事实，不虚构亲历细节。",
        "technical_depth": "中低：解释影响体验的关键机制/配置即可，避免写成源码分析。",
        "language_characteristics": "偏口语、具体、有场景感；可以适度使用比喻与反问，但不夸张、不写成广告。",
        "ending_strategy": "给出适合/不适合人群、替代方案与使用前检查项，避免空泛推荐。",
        "section_roles": ["opening", "scene", "experience_details", "pros_cons", "fit_advice", "alternatives"],
        "research_focus": [
            "使用场景与目标用户", "关键体验细节与事实", "配置/版本/前提",
            "优点背后的条件", "缺点与使用代价", "替代方案与适用建议",
        ],
        "review_checklist": [
            "体验是否基于素材事实而非虚构经历",
            "是否说明具体场景与前提条件",
            "是否同时写出优点条件与缺点代价",
            "是否给出适合人群与使用建议",
            "是否避免写成软文或广告",
        ],
        "default_style_baseline": {
            "colloquial_level": "high",
            "paragraph_length_preference": "short",
            "emoji_level": "medium",
            "heading_style": "question",
            "metaphor_tendency": "medium",
            "rhetorical_question_tendency": "medium",
            "opinion_strength": "moderate",
            "technical_simplification": "accessible",
            "title_style_preference": "scene",
        },
        "writing_template": "article_type/product_experience",
        "narrative_type": NARRATIVE_PROJECT_INTRO,
        "narrative_label": "技术项目介绍",
        "narrative_short_label": "项目介绍",
        "is_extension": False,
    },
    TECHNICAL_EXPLAINER: {
        "canonical_key": TECHNICAL_EXPLAINER,
        "display_name": "技术原理解释",
        "target_audience": "希望理解某个技术概念/机制为什么存在、如何运作以及何时失效的读者。",
        "writing_goal": "让读者理解技术概念/机制的核心原理、运行步骤、具体例子与边界条件，并能用自己的话复述。",
        "narrative_structure": [
            "从问题、常见误解或最小场景引出概念",
            "解释核心机制与关键步骤",
            "用具体例子走通输入、状态变化与输出",
            "指出边界条件、常见误区与相邻概念区别",
        ],
        "opening_strategy": "从常见误解、反直觉问题、最小可运行例子或机制要解决的核心矛盾切入。",
        "body_organization": "按「概念定义 → 机制步骤 → 具体例子 → 边界与误区」递进；必要时使用流程/伪代码/代码片段辅助理解。",
        "technical_depth": "中高：讲清机制与状态变化，但不堆叠术语；不把项目实现当成通用原理。",
        "language_characteristics": "清晰、解释性强、术语与例子平衡；观点服务于解释，不强行表达立场。",
        "ending_strategy": "总结判断原则/检查清单，给出边界条件与失效场景，或留下可继续验证的问题。",
        "section_roles": ["opening", "definition", "mechanism", "example", "boundaries_pitfalls", "summary"],
        "research_focus": ["概念边界与术语", "机制步骤与状态变化", "最小示例/代码片段", "失效条件与反例", "相邻概念区别"],
        "review_checklist": [
            "概念定义与边界是否清楚",
            "机制步骤是否准确且可复述",
            "是否给出具体例子或最小代码片段",
            "是否说明失效条件与常见误区",
            "是否避免把项目实现当成通用原理",
        ],
        "default_style_baseline": {
            "colloquial_level": "low",
            "paragraph_length_preference": "medium",
            "emoji_level": "none",
            "heading_style": "question",
            "metaphor_tendency": "medium",
            "rhetorical_question_tendency": "high",
            "opinion_strength": "light",
            "technical_simplification": "technical",
            "title_style_preference": "concept",
        },
        "writing_template": "article_type/technical_explainer",
        "narrative_type": NARRATIVE_TECHNICAL_EXPLAINER,
        "narrative_label": "技术原理解释",
        "narrative_short_label": "原理拆解",
        "is_extension": True,
    },
    PRODUCT_COMPARISON: {
        "canonical_key": PRODUCT_COMPARISON,
        "display_name": "产品/竞品对比",
        "target_audience": "正在做选型决策、需要按明确维度比较多个产品或方案的读者。",
        "writing_goal": "按明确比较维度呈现多个对象的差异、代价与适用条件，帮助读者知道在什么场景下如何选择。",
        "narrative_structure": [
            "明确比较对象、版本/场景与比较维度",
            "按维度给出双方可核对事实与限制",
            "并列分析差异背后的取舍与成本",
            "给出选择条件、反例与不适用场景",
        ],
        "opening_strategy": "从真实选型决策、比较维度与前提或双方差异最大的维度切入。",
        "body_organization": "围绕统一比较维度组织事实，先并列后判断；比较对象、版本与测量口径必须清楚。",
        "technical_depth": "中等：给出影响选型的机制/配置差异，避免无维度罗列功能或营销形容词。",
        "language_characteristics": "客观、对照清晰、克制；允许明确选型判断，但必须说明依据与适用场景，不把偏好写成产品事实。",
        "ending_strategy": "按场景给出选择建议与前置条件，列出会改变选择的变量或双方共同局限。",
        "section_roles": [
            "opening", "comparison_premise", "dimension_facts",
            "tradeoffs_cost", "selection_conditions", "counterexamples",
        ],
        "research_focus": ["比较维度与权重", "版本/配置/测量口径", "能力差异与限制", "迁移/使用成本", "适用与反例场景"],
        "review_checklist": [
            "比较对象、版本与维度是否明确",
            "各维度事实是否可核对且口径一致",
            "是否分析差异背后的取舍与成本",
            "是否给出选择条件与反例场景",
            "是否避免只捧一方或稻草人对比",
        ],
        "default_style_baseline": {
            "colloquial_level": "low",
            "paragraph_length_preference": "medium",
            "emoji_level": "none",
            "heading_style": "statement",
            "metaphor_tendency": "low",
            "rhetorical_question_tendency": "low",
            "opinion_strength": "moderate",
            "technical_simplification": "balanced",
            "title_style_preference": "comparison",
        },
        "writing_template": "article_type/product_comparison",
        "narrative_type": NARRATIVE_PRODUCT_COMPARISON,
        "narrative_label": "产品和竞品对比",
        "narrative_short_label": "产品对比",
        "is_extension": True,
    },
}


ARTICLE_TYPE_REGISTRY_VERSION = "2026-12-20"

ALL_RESEARCH_DIMENSIONS: tuple[str, ...] = (
    "positioning_features",
    "stack_architecture",
    "core_modules",
    "key_design",
    "performance_tests",
    "extension_mechanism",
    "maturity_limitations",
)

# 写作模板 key（按类型选择；creative 模式下生效）
_TEMPLATE_BY_TYPE: dict[str, str] = {
    PROJECT_RECOMMENDATION: "article_recommend",
    PRODUCT_EXPERIENCE: "article_recommend",
    TUTORIAL: "article_tutorial",
    DEEP_ANALYSIS: "technical",
}
DEFAULT_WRITING_TEMPLATE = "article"

# ---------------------------------------------------------------------------
# 内容目标（content goal）：文章「主要讨论什么」的第一性分层
# ---------------------------------------------------------------------------
# 背景：OpenIDEA 案例中 article_type 已正确为 project_recommendation，但正文仍写成
# 技术审计（口径/边界/风险）。根因是「内容目标」没有被显式建模：写作深度配置
# （deep_analysis 的 source/technical 深度）与内容目标混在一起。这里把四种内容目标
# 显式区分，并声明 article_type 决定内容目标、写作深度只决定解释颗粒度，两者正交。

CONTENT_GOAL_PROJECT_RECOMMENDATION = "project_recommendation"
CONTENT_GOAL_TECHNICAL_ANALYSIS = "technical_analysis"
CONTENT_GOAL_TECHNICAL_AUDIT = "technical_audit"
CONTENT_GOAL_PROJECT_REVIEW = "project_review"

CONTENT_GOALS: tuple[str, ...] = (
    CONTENT_GOAL_PROJECT_RECOMMENDATION,
    CONTENT_GOAL_TECHNICAL_ANALYSIS,
    CONTENT_GOAL_TECHNICAL_AUDIT,
    CONTENT_GOAL_PROJECT_REVIEW,
)

# article_type → 内容目标。未列出的类型沿用其最接近的目标；未知/未指定返回空。
_CONTENT_GOAL_BY_TYPE: dict[str, str] = {
    PROJECT_RECOMMENDATION: CONTENT_GOAL_PROJECT_RECOMMENDATION,
    DEEP_ANALYSIS: CONTENT_GOAL_TECHNICAL_ANALYSIS,
    TUTORIAL: CONTENT_GOAL_TECHNICAL_ANALYSIS,
    TECHNICAL_EXPLAINER: CONTENT_GOAL_TECHNICAL_ANALYSIS,
    HOT_TAKE: CONTENT_GOAL_TECHNICAL_ANALYSIS,
    OPINION_COMMENTARY: CONTENT_GOAL_TECHNICAL_ANALYSIS,
    PRODUCT_EXPERIENCE: CONTENT_GOAL_PROJECT_REVIEW,
    PRODUCT_COMPARISON: CONTENT_GOAL_PROJECT_REVIEW,
}

_CONTENT_GOAL_META: dict[str, dict[str, Any]] = {
    CONTENT_GOAL_PROJECT_RECOMMENDATION: {
        "label": "项目推荐",
        "discusses": "项目价值、它解决的问题、核心亮点、上手方式、推荐理由与适用人群。",
        "does_not_discuss": (
            "不以证据边界、测量口径、风险清单、迁移建议作为全文主线；"
            "这些只在必要时作为一句限定或放至适用边界处。"
        ),
        "evidence_policy": (
            "性能/规模数据只在来源明确时作为亮点使用，且附一句口径限定；"
            "禁止把 README 自述或项目宣传语写成独立验证结果，禁止无证据夸大。"
        ),
        "recommendation_strength_default": "positive",
    },
    CONTENT_GOAL_TECHNICAL_ANALYSIS: {
        "label": "技术分析",
        "discusses": "技术原理、关键设计、实现机制与设计取舍，结论尽量绑定源码/测试证据。",
        "does_not_discuss": "不以读者采用决策或营销式推荐为主线。",
        "evidence_policy": "区分源码事实、README 声称与推断；关键结论需可核对证据。",
        "recommendation_strength_default": "neutral",
    },
    CONTENT_GOAL_TECHNICAL_AUDIT: {
        "label": "技术审计",
        "discusses": "证据强度、测量口径、适用边界、风险与尚未验证的部分。",
        "does_not_discuss": "不以营销式推荐或上手体验为主线。",
        "evidence_policy": "数据必须写明口径与可比条件，推断必须标注不确定性。",
        "recommendation_strength_default": "cautious",
    },
    CONTENT_GOAL_PROJECT_REVIEW: {
        "label": "项目评测",
        "discusses": "实际使用场景、优缺点、体验细节与适用人群。",
        "does_not_discuss": "不以源码实现审计或纯原理推演为主线。",
        "evidence_policy": "体验必须基于素材事实，禁止虚构亲历；优缺点需带条件。",
        "recommendation_strength_default": "balanced",
    },
}


def content_goal_for_type(raw: str | None) -> str:
    """把文章类型解析为内容目标；未知/未指定返回空字符串。"""
    resolution = resolve_article_type(raw)
    if not resolution.known:
        return ""
    return _CONTENT_GOAL_BY_TYPE.get(resolution.canonical_key, CONTENT_GOAL_TECHNICAL_ANALYSIS)


def render_content_goal_guidance(raw: str | None) -> str:
    """渲染内容目标指引：明确 article_type 决定内容目标，写作深度不改变它。

    项目推荐类型返回强约束块（防止退化成审计/技术分析）；其他类型只返回简短说明，
    不改变既有行为。
    """
    goal = content_goal_for_type(raw)
    if not goal:
        return ""
    meta = _CONTENT_GOAL_META[goal]
    lines = [
        f"【内容目标】{meta['label']}（内容目标由文章类型唯一决定，写作深度/技术解释颗粒度不改变它）",
        f"- 本文主要讨论：{meta['discusses']}",
        f"- 本文不应把以下内容作为主线：{meta['does_not_discuss']}",
        f"- 证据与推荐口径：{meta['evidence_policy']}",
    ]
    if goal == CONTENT_GOAL_PROJECT_RECOMMENDATION:
        lines.extend([
            "- 目标错位警告：不要把「测量口径差异 / 插件 API 预览 / 适用边界 / 迁移建议」"
            "升级为全文核心论点或开篇主题；性能数据明显且有来源时应允许积极推荐判断。",
            "- 阅读体验优先：正文不要出现内部事实编号（fact-x）、README 行号或源码路径清单。",
        ])
    return "\n".join(lines)


def is_project_recommendation_content(raw: str | None) -> bool:
    """内容目标是否为项目推荐（供 angle/brief/outline 分流，不只看 mode 字段）。"""
    return content_goal_for_type(raw) == CONTENT_GOAL_PROJECT_RECOMMENDATION

# Phase 2：类型 profile 扩展字段（目标读者/写作目的/开头结尾策略/语言特征/避免项/
# 章节角色映射/定向研究维度/大纲建议/brief 扩展/写作模板）。与 Phase 1 已有字段合并，
# 保持 15 项元数据字段全部存在。
_PROFILE_EXTRAS: dict[str, dict[str, Any]] = {
    PROJECT_RECOMMENDATION: {
        "short_label": "项目推荐",
        "description": "3 分钟讲清项目解决什么烦恼、2-3 个亮点、值不值得试的公众号推荐文。",
        "opening_strategies": [
            "第一段从读者熟悉的日常场景/工作痛点切入（「你有没有遇到过…」），前三段内说清项目解决什么问题",
            "从一个反常识现象或具体工作画面切入",
            "直接抛出项目解决的那个具体麻烦",
        ],
        "closing_strategies": [
            "明确判断：如果你正在…值得试；如果你…先等等",
            "给一个可执行的下一步（看 demo / 跑最小示例 / 核对某个限制）",
            "素材提供了项目地址时在结尾自然给出；没有提供则不编造",
        ],
        "language_features": [
            "口语化、第二人称「你」、短句为主",
            "适度反问与生活化比喻",
            "少量 Emoji 点缀小标题/要点",
            "少用书面连接词",
        ],
        "avoid": [
            "论文式摘要与行业背景铺陈",
            "按 README 功能清单逐项翻译",
            "堆砌源码路径/架构术语",
            "每节结尾强行总结",
            "夸大「颠覆/革命性/吊打」",
            "虚构作者亲历",
        ],
        "technical_depth_guidance": (
            "通俗（plain）：术语首次出现用一句人话或类比解释；不贴源码路径/调用链；"
            "需要证据时给数字或结果而不是实现细节；最多 1-2 处轻量命令/代码。"
        ),
        "section_role_labels": {
            "opening": "场景/痛点钩子",
            "problem": "要解决的烦恼",
            "positioning": "项目定位（一句话讲清是什么）",
            "capability_evidence": "核心亮点与证据",
            "onboarding": "快速上手（安装与体验）",
            "mechanism": "技术拆解（为什么更快更轻）",
            "tradeoff": "上手门槛与限制",
            "fit_boundary": "适合谁试",
            "checklist": "明确判断与下一步",
        },
        "role_to_legacy": {
            "opening": "background",
            "problem": "background",
            "positioning": "background",
            "capability_evidence": "implementation",
            "onboarding": "implementation",
            "mechanism": "principle",
            "tradeoff": "evaluation",
            "fit_boundary": "evaluation",
            "checklist": "conclusion",
        },
        "research_dimensions": [
            "positioning_features", "adoption_usage", "performance_tests", "maturity_limitations",
        ],
        "outline_guidance": (
            "建议六段读者价值流（全文建议 1200-1800 字，可按素材增删/合并/调序，内容少时 2-4 章即可）："
            "痛点 → 定位 → 核心亮点 → 快速上手 → 技术拆解 → 推荐结论；每章 300-600 字，小标题口语化，"
            "不写论文式摘要，不为凑章节数重复同一卖点；每章明确 reader_question / key_message / "
            "evidence_required / reader_payoff。"
        ),
        "brief_extensions": ["reader_hook", "highlight_points", "onboarding", "verdict"],
    },
    TUTORIAL: {
        "short_label": "技术教程",
        "description": "让读者照着步骤做成，并知道哪里会踩坑的实操教程。",
        "opening_strategies": [
            "从读者要完成的任务或完成后的具体结果切入",
            "先交代版本、环境与最终会得到什么",
        ],
        "closing_strategies": [
            "回顾完成结果与验证方式",
            "列出常见坑与下一步延伸",
        ],
        "language_features": [
            "清晰、直接、指令式但不生硬",
            "步骤之间衔接明确",
            "避免空泛背景与多余抒情",
        ],
        "avoid": [
            "大段原理铺陈",
            "跳步或省略验证",
            "编造命令/参数",
            "只贴代码不解释关键配置",
        ],
        "technical_depth_guidance": (
            "实操级（practical）：给出必要命令/配置/代码，解释关键参数，"
            "不假设读者已掌握所有背景；原理点到为止。"
        ),
        "section_role_labels": {
            "opening": "目标与结果",
            "prerequisites": "前置条件与版本",
            "steps": "操作步骤",
            "verification": "验证方式",
            "troubleshooting": "常见坑与排错",
            "next_steps": "下一步延伸",
        },
        "role_to_legacy": {
            "opening": "background",
            "prerequisites": "background",
            "steps": "implementation",
            "verification": "implementation",
            "troubleshooting": "evaluation",
            "next_steps": "conclusion",
        },
        "research_dimensions": [
            "setup_prerequisites", "usage_steps", "troubleshooting_examples", "positioning_features",
        ],
        "outline_guidance": (
            "4-6 章：目标与前置条件 → 分步操作（每步可验证）→ 常见坑 → 下一步；每章 300-800 字。"
        ),
        "brief_extensions": ["reader_outcome", "prerequisites", "key_steps", "pitfalls"],
    },
    DEEP_ANALYSIS: {
        "short_label": "深度分析",
        "description": "沿源码/调用链/测试证据拆解关键设计与代价的技术深度分析。",
        "opening_strategies": [
            "从关键设计选择、实现约束或可核对的性能/测试数据切入",
            "从容易被 README 掩盖的实现问题切入",
        ],
        "closing_strategies": [
            "收束源码证据支持的判断、适用边界与待验证假设",
        ],
        "language_features": [
            "精确、克制、证据密度高",
            "术语使用准确",
            "作者判断与源码事实分开标注",
        ],
        "avoid": [
            "只复述 README",
            "未看源码就推断性能",
            "把项目自述当实测结论",
            "空泛展望",
        ],
        "technical_depth_guidance": (
            "深入（source）：给出源码路径/函数/调用链/测试数据；明确数据口径与测量条件；"
            "区分事实、推断与项目自述。"
        ),
        "section_role_labels": {
            "opening": "问题与设计选择",
            "problem_design_choice": "设计约束与选择",
            "implementation_evidence": "关键实现与源码证据",
            "performance_test": "性能与测试证据",
            "tradeoff_risk": "设计代价与风险",
            "boundary_judgment": "适用边界与判断",
        },
        "role_to_legacy": {
            "opening": "background",
            "problem_design_choice": "background",
            "implementation_evidence": "implementation",
            "performance_test": "implementation",
            "tradeoff_risk": "evaluation",
            "boundary_judgment": "conclusion",
        },
        "research_dimensions": list(ALL_RESEARCH_DIMENSIONS),
        "outline_guidance": (
            "4-6 章：问题与设计选择 → 关键实现/架构证据（架构解释集中本章）→ "
            "性能与测试口径（所有性能和内存数据集中同一章，写明测试条件与边界）→ "
            "插件机制与生态（集中一章）→ 最后一章只负责采用判断（谁适合、谁先等等、"
            "采用前核对什么，不复述前文数据）；同一组 Benchmark 数字/口径不得跨章重复完整解释，"
            "不列无关 crate 清单；每章 600-1200 字。"
        ),
        "brief_extensions": [],
    },
    HOT_TAKE: {
        "short_label": "热点解读",
        "description": "看懂发生了什么、为什么现在发生、跟我什么关系、接下来看什么的行业热点解读。",
        "opening_strategies": [
            "从可验证的变化/数据/事件信号切入",
            "从时间线或反常识信号切入",
        ],
        "closing_strategies": [
            "列出未来可验证的观察指标与判断条件",
            "指出当前证据最薄弱环节",
        ],
        "language_features": [
            "有节奏、面向判断",
            "允许鲜明观点与反问",
            "预测必须标注为判断/推断",
        ],
        "avoid": [
            "宏大叙事开场",
            "用单个案例推导全行业",
            "把预测写成已发生事实",
            "堆砌无关实现细节",
        ],
        "technical_depth_guidance": "适中：解释趋势背后的技术条件与约束，够理解即可，不堆源码。",
        "section_role_labels": {
            "opening": "变化/信号切入",
            "signal": "可验证信号",
            "drivers": "驱动因素",
            "scenarios_counterpoints": "情景与反例",
            "indicators": "观察指标",
            "judgment": "判断与不确定性",
        },
        "role_to_legacy": {
            "opening": "background",
            "signal": "background",
            "drivers": "principle",
            "scenarios_counterpoints": "comparison",
            "indicators": "evaluation",
            "judgment": "conclusion",
        },
        "research_dimensions": ["positioning_features", "maturity_limitations"],
        "outline_guidance": (
            "3-5 章：信号 → 驱动 → 情景与反例 → 观察指标/判断；每章 400-800 字。"
        ),
        "brief_extensions": ["signals", "drivers", "watchlist"],
    },
    OPINION_COMMENTARY: {
        "short_label": "观点评论",
        "description": "亮明有边界的判断、给出推理并回应反方的个人观点评论。",
        "opening_strategies": [
            "直接给出有边界的判断句",
            "从具体观察、反常识现象或被忽略的代价切入",
        ],
        "closing_strategies": [
            "说明什么条件下会改变判断",
            "给出读者可自行验证的检查项",
        ],
        "language_features": [
            "允许第一人称与明确判断",
            "语气可以更直接",
            "观点必须写出推理链",
            "不得虚构个人经历",
        ],
        "avoid": [
            "资料综述",
            "情绪代替论证",
            "把观点包装成无证据事实",
            "虚构亲历",
        ],
        "technical_depth_guidance": "视选题适中：只保留支撑判断所需的技术事实与机制。",
        "section_role_labels": {
            "opening": "核心判断",
            "thesis": "判断亮明",
            "reasoning_evidence": "依据与推理",
            "counterargument": "反方回应",
            "boundary": "适用边界",
            "change_conditions": "改变判断的条件",
        },
        "role_to_legacy": {
            "opening": "background",
            "thesis": "background",
            "reasoning_evidence": "principle",
            "counterargument": "comparison",
            "boundary": "evaluation",
            "change_conditions": "conclusion",
        },
        "research_dimensions": ["positioning_features", "maturity_limitations"],
        "outline_guidance": (
            "3-5 章：判断 → 依据与推理 → 反方/边界 → 改变条件；每章 400-800 字。"
        ),
        "brief_extensions": ["thesis", "counterargument", "change_conditions"],
    },
    PRODUCT_EXPERIENCE: {
        "short_label": "体验分享",
        "description": "用具体任务场景讲清用它做了什么、爽在哪、坑在哪、适合谁的产品体验分享。",
        "opening_strategies": [
            "从具体使用场景或一个直观体验切入",
            "从常见期待与现实落差切入",
        ],
        "closing_strategies": [
            "给出适合/不适合人群与使用前检查项",
        ],
        "language_features": [
            "偏口语、具体、有场景感",
            "可适度使用比喻与反问",
            "不夸张、不写成广告",
        ],
        "avoid": [
            "虚构亲历细节",
            "写成软文或广告",
            "只夸不写代价",
            "源码级分析",
        ],
        "technical_depth_guidance": "通俗偏实用：解释影响体验的关键机制/配置即可，避免源码分析。",
        "section_role_labels": {
            "opening": "使用场景切入",
            "scene": "场景与任务",
            "experience_details": "体验细节",
            "pros_cons": "优点条件与缺点代价",
            "fit_advice": "适合人群与建议",
            "alternatives": "替代选择",
        },
        "role_to_legacy": {
            "opening": "background",
            "scene": "background",
            "experience_details": "implementation",
            "pros_cons": "evaluation",
            "fit_advice": "evaluation",
            "alternatives": "comparison",
        },
        "research_dimensions": [
            "positioning_features",
            "core_modules",
            "maturity_limitations",
        ],
        "outline_guidance": (
            "3-5 章：场景 → 体验细节 → 优缺点与条件 → 适用建议；每章 300-700 字。"
        ),
        "brief_extensions": ["scenario", "highlights", "drawbacks", "verdict"],
    },
    TECHNICAL_EXPLAINER: {
        "short_label": "原理解释",
        "description": "讲清概念/机制为什么存在、如何运作、何时失效的技术原理解释。",
        "opening_strategies": [
            "从常见误解、反直觉问题或最小例子切入",
        ],
        "closing_strategies": [
            "总结判断原则/检查清单，给出边界条件与失效场景",
        ],
        "language_features": [
            "清晰、解释性强",
            "术语与例子平衡",
            "观点服务于解释",
        ],
        "avoid": [
            "把项目实现当通用原理",
            "只堆术语不解释",
            "写成产品宣传",
        ],
        "technical_depth_guidance": "中高：讲清机制与状态变化，不堆叠术语。",
        "section_role_labels": {
            "opening": "概念/误解引入",
            "definition": "概念定义与边界",
            "mechanism": "机制步骤",
            "example": "具体例子",
            "boundaries_pitfalls": "失效条件与误区",
            "summary": "判断原则与总结",
        },
        "role_to_legacy": {
            "opening": "background",
            "definition": "background",
            "mechanism": "principle",
            "example": "implementation",
            "boundaries_pitfalls": "evaluation",
            "summary": "conclusion",
        },
        "research_dimensions": ["positioning_features", "core_modules"],
        "outline_guidance": (
            "3-4 章：概念/误解 → 机制步骤 → 例子与边界；每章 500-900 字。"
        ),
        "brief_extensions": ["concept", "mechanism", "example", "pitfalls"],
    },
    PRODUCT_COMPARISON: {
        "short_label": "产品对比",
        "description": "按明确维度比较差异、代价与选择条件的产品/竞品对比。",
        "opening_strategies": [
            "从真实选型决策、比较维度或差异最大的维度切入",
        ],
        "closing_strategies": [
            "按场景给出选择建议与前置条件，列出会改变选择的变量",
        ],
        "language_features": [
            "客观、对照清晰、克制",
            "允许明确选型判断但必须说明依据与场景",
        ],
        "avoid": [
            "无维度功能罗列",
            "营销形容词",
            "只捧一方或稻草人对比",
        ],
        "technical_depth_guidance": "中等：给出影响选型的机制/配置差异，避免无维度罗列。",
        "section_role_labels": {
            "opening": "选型场景与维度",
            "comparison_premise": "比较前提",
            "dimension_facts": "维度事实",
            "tradeoffs_cost": "取舍与成本",
            "selection_conditions": "选择条件",
            "counterexamples": "反例场景",
        },
        "role_to_legacy": {
            "opening": "background",
            "comparison_premise": "background",
            "dimension_facts": "implementation",
            "tradeoffs_cost": "evaluation",
            "selection_conditions": "evaluation",
            "counterexamples": "comparison",
        },
        "research_dimensions": [
            "positioning_features",
            "stack_architecture",
            "performance_tests",
            "maturity_limitations",
        ],
        "outline_guidance": (
            "4-5 章：比较前提 → 维度事实 → 取舍成本 → 选择条件；每章 500-900 字。"
        ),
        "brief_extensions": ["comparison_objects", "dimensions", "selection_conditions"],
    },
}

# 合并 Phase 2 扩展字段 + 统一写作模板 key（保持 Phase 1 的 15 个元数据字段全部存在）
for _key, _meta in _ARTICLE_TYPES.items():
    _extra = _PROFILE_EXTRAS.get(_key, {})
    for _field, _value in _extra.items():
        _meta[_field] = list(_value) if isinstance(_value, list) else (
            dict(_value) if isinstance(_value, dict) else _value
        )
    _meta["target_reader"] = _meta["target_audience"]
    _meta["writing_purpose"] = _meta["writing_goal"]
    _meta["body_organization"] = _meta["body_organization"]
    _meta.setdefault("opening_strategies", [_meta["opening_strategy"]])
    _meta.setdefault("closing_strategies", [_meta["ending_strategy"]])
    _meta.setdefault("language_features", [_meta["language_characteristics"]])
    _meta.setdefault("technical_depth_guidance", _meta["technical_depth"])
    _meta.setdefault("section_role_labels", {})
    _meta.setdefault("role_to_legacy", {})
    _meta.setdefault("research_dimensions", list(ALL_RESEARCH_DIMENSIONS))
    _meta.setdefault("outline_guidance", _meta["body_organization"])
    _meta.setdefault("brief_extensions", [])
    _meta.setdefault("short_label", _meta["display_name"])
    _meta.setdefault("description", _meta["writing_goal"])
    _meta["writing_template"] = _TEMPLATE_BY_TYPE.get(_key, DEFAULT_WRITING_TEMPLATE)
    _meta["fixed_section_template"] = False
    _meta["is_primary"] = not bool(_meta.get("is_extension"))
    _meta["version"] = ARTICLE_TYPE_REGISTRY_VERSION


# ---------------------------------------------------------------------------
# 别名映射（旧 key / 中文名称 / 常见写法 → canonical key）
# ---------------------------------------------------------------------------

_RAW_ALIASES: dict[str, tuple[str, ...]] = {
    PROJECT_RECOMMENDATION: (
        "project_recommendation", "project-recommendation",
        "project_intro", "project-intro", "project-introduction", "project",
        "intro", "overview", "product_intro",
        "项目介绍", "技术项目介绍", "技术项目推荐", "项目推荐", "产品介绍",
    ),
    TUTORIAL: (
        "tutorial", "how_to", "howto", "guide", "tutorial_article",
        "教程", "技术教程", "操作指南", "实战教程", "入门教程",
    ),
    DEEP_ANALYSIS: (
        "deep_analysis", "deep-analysis",
        "github_deep_dive", "github-deep-dive", "github_analysis",
        "deep_dive", "deep_dive_analysis", "deep-dive",
        "tech_analysis", "technical", "tech", "technical_analysis",
        "deep_review", "architecture_analysis",
        "技术文章", "技术", "技术深度分析", "技术解析", "源码分析",
        "github 开源项目深度分析", "github开源项目深度分析", "开源项目深度分析",
    ),
    HOT_TAKE: (
        "hot_take", "hot-take", "industry_trend", "industry-trend",
        "trend", "trend_analysis", "industry", "news_brief", "news",
        "行业热点解读", "行业热点", "热点解读", "行业趋势分析",
        "行业趋势", "趋势分析", "行业观察",
    ),
    OPINION_COMMENTARY: (
        "opinion_commentary", "opinion-commentary",
        "personal_opinion", "personal-opinion", "opinion", "personal",
        "commentary", "story", "opinion_piece",
        "观点文章", "观点评论", "观点", "个人观点文章", "个人观点",
        "个人观点评论", "评论",
    ),
    PRODUCT_EXPERIENCE: (
        "product_experience", "product-experience", "experience",
        "product_review", "product_review_experience", "hands_on",
        "产品体验分享", "产品体验", "体验分享", "产品评测", "试用体验", "使用体验",
    ),
    TECHNICAL_EXPLAINER: (
        "technical_explainer", "technical-explainer", "explainer",
        "how_it_works", "technical_principle",
        "技术原理解释", "技术原理", "原理解释", "原理拆解",
    ),
    PRODUCT_COMPARISON: (
        "product_comparison", "product-comparison", "comparison", "compare",
        "versus", "vs",
        "产品和竞品对比", "产品对比", "竞品对比", "选型对比", "对比评测",
    ),
}


def _normalize_lookup_key(value: str) -> str:
    raw = (value or "").strip().lower()
    key = raw.replace("-", "_").replace(" ", "_")
    while "__" in key:
        key = key.replace("__", "_")
    return key


ARTICLE_TYPE_ALIASES: dict[str, str] = {}
for _canonical, _aliases in _RAW_ALIASES.items():
    for _alias in _aliases:
        ARTICLE_TYPE_ALIASES[_normalize_lookup_key(_alias)] = _canonical
        # 中文别名同时保留原文（去除首尾空白）映射
        ARTICLE_TYPE_ALIASES.setdefault(_alias.strip().lower(), _canonical)


# 反向索引：canonical → 所有别名（含 canonical 自身），用于兼容旧库查询
_ALIASES_BY_CANONICAL: dict[str, tuple[str, ...]] = {}
for _canonical in ARTICLE_TYPE_KEYS:
    _seen: list[str] = []
    for _alias, _target in ARTICLE_TYPE_ALIASES.items():
        if _target == _canonical and _alias not in _seen:
            _seen.append(_alias)
    _ALIASES_BY_CANONICAL[_canonical] = tuple(_seen)


def normalize_article_type(raw: str | None) -> str:
    """统一文章类型归一化。

    - 空 / generic / all / 通用 / 全部 → ""（未指定/通用）；
    - 已知 canonical key 或旧别名 / 中文名称 → canonical key；
    - 未知类型不静默映射到不相关类型：返回清理后的原字符串（最长 32 字符）。
    """
    value = "" if raw is None else str(raw).strip()
    if not value:
        return ""
    lowered = value.lower()
    if lowered in ("", "generic", "all", "通用", "全部", "未指定", "unspecified"):
        return ""
    key = _normalize_lookup_key(value)
    if key in ARTICLE_TYPE_ALIASES:
        return ARTICLE_TYPE_ALIASES[key]
    if lowered in ARTICLE_TYPE_ALIASES:
        return ARTICLE_TYPE_ALIASES[lowered]
    return value[:32]


@dataclass(frozen=True)
class ArticleTypeResolution:
    """文章类型解析结果：显式区分已知 canonical、未指定与未知兜底。"""

    key: str
    canonical_key: str
    known: bool
    unknown: bool
    is_extension: bool
    display_name: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "canonical_key": self.canonical_key,
            "known": self.known,
            "unknown": self.unknown,
            "is_extension": self.is_extension,
            "display_name": self.display_name,
        }


def resolve_article_type(raw: str | None) -> ArticleTypeResolution:
    """解析文章类型：已知返回 canonical 元数据标记；未知保留原值并明确标记。"""
    value = "" if raw is None else str(raw).strip()
    normalized = normalize_article_type(value)
    if not normalized:
        return ArticleTypeResolution(
            key="", canonical_key="", known=False, unknown=False,
            is_extension=False, display_name="",
        )
    meta = _ARTICLE_TYPES.get(normalized)
    if meta is None:
        return ArticleTypeResolution(
            key=normalized, canonical_key="", known=False, unknown=True,
            is_extension=False, display_name=normalized,
        )
    return ArticleTypeResolution(
        key=normalized,
        canonical_key=normalized,
        known=True,
        unknown=False,
        is_extension=bool(meta.get("is_extension")),
        display_name=str(meta.get("display_name") or normalized),
    )


def is_known_article_type(raw: str | None) -> bool:
    return resolve_article_type(raw).known


def get_article_type(raw: str | None) -> dict[str, Any] | None:
    """返回文章类型元数据副本（未知/未指定返回 None）。"""
    resolution = resolve_article_type(raw)
    if not resolution.known:
        return None
    meta = _ARTICLE_TYPES[resolution.canonical_key]
    result: dict[str, Any] = {}
    for key, value in meta.items():
        if isinstance(value, list):
            result[key] = list(value)
        elif isinstance(value, dict):
            result[key] = dict(value)
        else:
            result[key] = value
    return result


def list_article_types(*, include_extensions: bool = True) -> list[dict[str, Any]]:
    """列出注册表类型元数据（主类型在前，扩展类型在后）。"""
    keys = ARTICLE_TYPE_KEYS if include_extensions else MAIN_ARTICLE_TYPES
    return [get_article_type(key) for key in keys if key in _ARTICLE_TYPES]


def article_type_choices(*, include_extensions: bool = True) -> list[tuple[str, str]]:
    """(canonical_key, display_name) 列表，供配置下拉与文档使用。"""
    keys = ARTICLE_TYPE_KEYS if include_extensions else MAIN_ARTICLE_TYPES
    return [(key, str(_ARTICLE_TYPES[key]["display_name"])) for key in keys]


def article_type_label(raw: str | None) -> str:
    resolution = resolve_article_type(raw)
    if resolution.known:
        return resolution.display_name
    return resolution.key


def default_style_baseline(raw: str | None) -> dict[str, str]:
    """类型默认风格基线（仅已知类型；未知/未指定返回空，不强制套用无关基线）。"""
    resolution = resolve_article_type(raw)
    if not resolution.known:
        return {}
    return dict(_ARTICLE_TYPES[resolution.canonical_key].get("default_style_baseline") or {})


def article_type_query_values(raw: str | None) -> tuple[str, ...]:
    """查询历史数据（StyleRule / FinalDraft 等）时应匹配的存储值集合。

    - 已知类型：canonical key + 所有旧别名（覆盖旧库中保存的旧 key 与中文值）；
    - 未知类型：保留原清理值本身（兼容历史自定义值，不误匹配其他类型）；
    - 空/未指定：返回空元组（调用方自行决定是否包含 ""）。
    """
    value = "" if raw is None else str(raw).strip()
    if not value:
        return ()
    normalized = normalize_article_type(value)
    if not normalized:
        return ()
    if normalized in _ARTICLE_TYPES:
        aliases = list(_ALIASES_BY_CANONICAL.get(normalized) or ())
        for extra in (normalized, value):
            if extra and extra not in aliases:
                aliases.append(extra)
        return tuple(aliases)
    return (normalized,)


def narrative_type_for_article_type(raw: str | None) -> str:
    """把文章类型（canonical 或旧 key/中文别名）映射到现有叙述执行维度 key。

    未知类型返回空字符串，由 narrative.resolve_narrative_type 继续按
    mode/instruction/素材来源推断，保持既有生成行为不变。
    """
    resolution = resolve_article_type(raw)
    if not resolution.known:
        return ""
    return str(_ARTICLE_TYPES[resolution.canonical_key].get("narrative_type") or "")


def narrative_aliases_map() -> dict[str, str]:
    """旧 narrative 别名表：alias → narrative 执行维度 key（由注册表派生）。"""
    mapping: dict[str, str] = {}
    for alias, canonical in ARTICLE_TYPE_ALIASES.items():
        narrative = narrative_type_for_article_type(canonical)
        if narrative:
            mapping[alias] = narrative
    for canonical in ARTICLE_TYPE_KEYS:
        narrative = narrative_type_for_article_type(canonical)
        if narrative:
            mapping[canonical] = narrative
            mapping[canonical.replace("_", "-")] = narrative
    return mapping


# ---------------------------------------------------------------------------
# Phase 2：类型 profile 指引、快照、角色词表、模板选择与确定性兜底
# ---------------------------------------------------------------------------

_LEGACY_SECTION_ROLES: tuple[str, ...] = (
    "background", "principle", "implementation", "comparison", "evaluation", "conclusion",
)


def writing_template_for_type(raw: str | None) -> str:
    """按文章类型返回写作模板 key；未知/未指定返回默认 article。"""
    meta = get_article_type(raw)
    if not meta:
        return DEFAULT_WRITING_TEMPLATE
    return str(meta.get("writing_template") or DEFAULT_WRITING_TEMPLATE)


def article_type_profile_snapshot(raw: str | None) -> dict[str, Any]:
    """精简 profile 快照（随 run 落库，保证历史可追溯）。"""
    meta = get_article_type(raw)
    if not meta:
        return {}
    return {
        "key": meta["canonical_key"],
        "label": meta["display_name"],
        "short_label": meta.get("short_label") or meta["display_name"],
        "version": meta.get("version") or ARTICLE_TYPE_REGISTRY_VERSION,
        "writing_template": meta.get("writing_template") or DEFAULT_WRITING_TEMPLATE,
        "technical_depth": meta.get("technical_depth", ""),
        "section_roles": list(meta.get("section_roles") or []),
        "fixed_section_template": False,
    }


def allowed_section_roles(raw: str | None) -> tuple[str, ...]:
    """大纲允许的章节角色：类型词表 ∪ 旧六角色（不要求齐全）。"""
    meta = get_article_type(raw)
    roles: list[str] = []
    if meta:
        for role in meta.get("section_roles") or []:
            if role and role not in roles:
                roles.append(str(role))
    for role in _LEGACY_SECTION_ROLES:
        if role not in roles:
            roles.append(role)
    return tuple(roles)


def section_roles_catalog(raw: str | None) -> dict[str, str]:
    """角色 key → 中文说明（类型词表 + 旧六角色标签）。"""
    meta = get_article_type(raw)
    catalog: dict[str, str] = {
        "background": "背景",
        "principle": "原理",
        "implementation": "实现",
        "comparison": "对比",
        "evaluation": "评价",
        "conclusion": "结论",
    }
    if meta:
        labels = meta.get("section_role_labels") or {}
        for role in meta.get("section_roles") or []:
            catalog[str(role)] = str(labels.get(role) or role)
    return catalog


def role_legacy_map(raw: str | None) -> dict[str, str]:
    """类型角色 → 旧六角色（供确定性分析器归桶）。"""
    meta = get_article_type(raw)
    if not meta:
        return {}
    mapping = {str(k): str(v) for k, v in (meta.get("role_to_legacy") or {}).items()}
    for role in _LEGACY_SECTION_ROLES:
        mapping.setdefault(role, role)
    return mapping


def review_checklist_for(raw: str | None) -> list[str]:
    """类型专属审查清单；未知类型返回空列表。"""
    meta = get_article_type(raw)
    if not meta:
        return []
    return [str(item) for item in (meta.get("review_checklist") or []) if str(item).strip()]


# ---------------------------------------------------------------------------
# 文章类型专属质量审查标准（quality_review / quality_revise / editorial_quality）
# ---------------------------------------------------------------------------
# 事实准确性是所有类型的共同红线；但「源码路径 / 调用链 / Benchmark 实现 /
# 大量 Claim 与 Evidence ID / 复杂技术推理」只属于深度分析的必需项，不能作为
# 项目推荐等其他类型的通用标准。

_REVIEW_PROFILE_EXTRAS: dict[str, dict[str, Any]] = {
    PROJECT_RECOMMENDATION: {
        "claim_policy": "brief",
        "max_claims": 6,
        "requires_source_paths": False,
        "requires_benchmark": False,
        "requires_technical_reasoning": False,
        "allow_section_reorganization": True,
        "do_not_require": [
            "源码路径",
            "函数调用链",
            "Benchmark 实现细节",
            "大量 Claim 和 Evidence ID",
            "复杂技术推理过程",
        ],
        "quality_guidance": (
            "- 项目推荐的审查目标是帮助读者判断「这是什么、解决什么问题、值不值得试、适合谁」，"
            "不是做源码或性能审计。\n"
            "- 不要要求补充源码路径、函数调用链、Benchmark 实现细节、大量 Claim/Evidence ID "
            "或复杂技术推理过程；缺少这些不是项目推荐的质量问题，不得因此降低评分。\n"
            "- 事实准确性是所有类型共同红线；不得为了口语化删除必要事实限定"
            "（如 README 自述、热缓存/开窗时间不等于索引就绪、部署方式与限制、规划中能力），"
            "也不得为了压缩篇幅删除这些限定或唯一承载事实的段落。\n"
            "- 开头优先从开发者/读者真实痛点切入，尽早交代项目定位，只选一个证据充分的数据；"
            "不要在开头堆叠功能清单。章节只承担一个主要任务：性能章节讲性能与测试口径，"
            "插件章节讲插件能力与生态，结尾给出采用判断；不要跨章节反复解释同一个结论。\n"
            "- 压缩只删除重复结论、无信息量过渡段和重复推荐判断；作者风格保留短段落与自然口语，"
            "允许适量比喻、反问、Emoji 和明确个人判断，但不得改成营销软文、机械套用固定开头/"
            "转折/结尾，也不强制每节写总结；标题要具体有信息量。\n"
            "- 若正文明显写成深度分析、源码拆解、研究报告或功能清单，必须明确写出 "
            "article_type_mismatch，并建议重新组织章节（增删、合并、调序、改标题或重写章节职责），"
            "不能只建议句子级修补。\n"
            "- 项目推荐的 Claim 从简：最多 0-6 条关键事实或核心判断，只关注事实错误、夸大宣传、"
            "无依据数字/性能数据、使用方式错误；作者推荐判断和适用人群标为 OPINION，"
            "无需强行填写 evidence_ids；README/项目自述标为 SOURCE_CLAIM。"
        ),
    },
    DEEP_ANALYSIS: {
        "claim_policy": "strict",
        "max_claims": 15,
        "requires_source_paths": True,
        "requires_benchmark": True,
        "requires_technical_reasoning": True,
        "allow_section_reorganization": True,
        "do_not_require": [],
        "quality_guidance": (
            "- 深度分析继续严格执行：关键结论必须有证据；源码路径、函数/类、模块与调用链描述"
            "必须准确；技术推理要完整；性能数据必须说明口径与可比条件；事实与推断必须区分；"
            "同时检查源码堆砌与逻辑漏洞。\n"
            "- 事实准确性是所有类型共同红线；允许适度口语化或比喻帮助理解，但不得因口语化删除"
            "源码路径、技术推理、数据口径、事实限定或把推断写成事实。\n"
            "- 结构与集中度：性能/基准数据、内存数据、架构解释、插件机制与生态各自集中在一个章节"
            "完整展开；不在多个章节重复完整解释同一组 Benchmark 数字、口径或因果；最后一章只负责"
            "采用判断（谁适合、谁先等等、采用前核对什么），不混入安装/许可/社区清单，不复述前文数据。\n"
            "- 删除无依据推演：只凭 crate/目录名或 GitHub Topics 推导架构/职责、没有测试依据的"
            "多开/低配设备内存推演、未经验证的性能因果都要删除或降为明确推断；不得把理论机制"
            "（无 GC、沙箱隔离、JIT 开销等）包装成已实现产品能力或性能差距的直接原因；"
            "保留有源码/测试/文档证据的路径、模块与实现。\n"
            "- 压缩与节奏：优先删除重复段落与无证据推演（默认压缩约 15%-25%，不是硬性字数），"
            "不得删掉唯一承载事实的段落，不为追求深度增加无关 crate 清单；适当使用短段落，保留"
            "清晰个人判断与适量比喻/反问；不要每章都使用 :::info/:::warning/:::takeaway/:::opinion "
            "结构块，不要每章末尾写总结段，避免研究报告式过度分层。\n"
            "- 若正文过度口语化导致技术严谨性丢失，或只剩功能罗列/项目推荐式介绍而缺少证据链、"
            "源码实现与逻辑推导，必须明确指出 article_type_mismatch（或 technical_rigor_gap），"
            "并允许重新组织章节补回证据、推理与边界，而不是只做句子级修补。\n"
            "- Claim 最多 15 条：DIRECT_FACT、MEASURED_RESULT 必须有可定位证据；"
            "源码实现不能冒充实测结果，性能归因/资源消耗必须有 Benchmark 原始出处或明确推导过程；"
            "推断/观点使用不确定性措辞并写入 uncertainty_note。"
        ),
    },
}


def quality_review_profile_for(raw: str | None) -> dict[str, Any]:
    """返回文章类型专属质量审查 profile（含清单、边界与 Claim 策略）。

    未知类型返回通用 profile：保留原有通用检查行为，不强行套用深度分析或项目推荐标准。
    """
    meta = get_article_type(raw)
    if not meta:
        return {
            "key": normalize_article_type(raw) if raw else "",
            "label": "",
            "claim_policy": "standard",
            "max_claims": 15,
            "requires_source_paths": False,
            "requires_benchmark": False,
            "requires_technical_reasoning": False,
            "allow_section_reorganization": True,
            "do_not_require": [],
            "review_checklist": [],
            "quality_guidance": (
                "- 按上方通用检查项审查；事实准确性是共同红线。\n"
                "- 不要把深度分析专属的源码路径、调用链或 Benchmark 要求套用到所有文章类型；"
                "若发现正文与当前文章类型不匹配，明确指出 article_type_mismatch 并建议重新组织章节。"
            ),
        }
    key = meta["canonical_key"]
    extra = dict(_REVIEW_PROFILE_EXTRAS.get(key) or {})
    return {
        "key": key,
        "label": meta["display_name"],
        "claim_policy": extra.get("claim_policy", "standard"),
        "max_claims": int(extra.get("max_claims", 15)),
        "requires_source_paths": bool(extra.get("requires_source_paths", False)),
        "requires_benchmark": bool(extra.get("requires_benchmark", False)),
        "requires_technical_reasoning": bool(extra.get("requires_technical_reasoning", False)),
        "allow_section_reorganization": bool(extra.get("allow_section_reorganization", True)),
        "do_not_require": list(extra.get("do_not_require") or []),
        "review_checklist": review_checklist_for(key),
        "quality_guidance": str(extra.get("quality_guidance") or (
            "- 按本类型审查清单检查；事实准确性是共同红线，不得为了表达风格删除必要事实限定。\n"
            "- 不要把深度分析专属的源码路径、调用链、Benchmark 或大量 Claim 要求套用到本类型。\n"
            "- 若正文明显写成另一文章类型的结构或内容，明确指出 article_type_mismatch，"
            "并建议重新组织章节，而不是只做句子级修补。"
        )),
    }


def quality_claim_policy_for(raw: str | None) -> dict[str, Any]:
    """质量审查的 Claim 策略：项目推荐从简、深度分析从严、其他类型标准。"""
    profile = quality_review_profile_for(raw)
    return {
        "mode": profile["claim_policy"],
        "max_claims": profile["max_claims"],
        "requires_source_paths": profile["requires_source_paths"],
        "requires_benchmark": profile["requires_benchmark"],
        "requires_technical_reasoning": profile["requires_technical_reasoning"],
        "do_not_require": list(profile["do_not_require"]),
    }


def render_quality_review_guidance(raw: str | None) -> str:
    """渲染质量审查 Prompt 的类型专属标准块；未知类型返回通用说明。"""
    profile = quality_review_profile_for(raw)
    lines = ["【本文章类型的质量审查清单】"]
    lines.extend(f"- {item}" for item in profile["review_checklist"])
    if profile["do_not_require"]:
        lines.append("【本类型不要求】" + "、".join(profile["do_not_require"]))
    lines.append("【本类型审查边界】")
    lines.append(profile["quality_guidance"])
    return "\n".join(lines)


PROJECT_EDITORIAL_GUIDANCE = (
    "【项目推荐最终编辑质量标准】\n"
    "- 开头：优先从开发者/团队正在经历的真实痛点切入；前三段内交代项目定位；"
    "只选一个最有吸引力且证据充分的数据，不在开头堆叠功能清单。\n"
    "- 章节职责：每章只承担一个主要任务；性能章节讲清性能数据与测试口径；"
    "插件章节讲清插件能力与生态；结尾给出采用判断；不要在其他章节重复同一结论。\n"
    "- 内容压缩：删除重复结论、没有信息增量的过渡段和重复的推荐判断；"
    "不得删除唯一承载事实的段落，不得为压缩字数丢失 README/测试条件/适用边界等技术限定。\n"
    "- 作者风格：保留短段落和自然口语；允许适量比喻、反问和 Emoji；"
    "允许明确表达个人判断；不要机械套用固定开头、转折和结尾句式，"
    "不要把文章改成营销软文，不要强制每节都写总结。\n"
    "- 标题与结尾：标题具体、有信息量；结尾给出有价值的采用判断"
    "（谁适合试、谁先等等、下一步核对什么），避免连续重复相同结论。"
)


def render_project_editorial_guidance(raw: str | None = None) -> str:
    """项目推荐的最终编辑质量标准；未指定类型时返回通用项目推荐标准。

    显式传入空串或非项目推荐类型时返回空串，避免把项目推荐标准注入其他类型。
    """
    if raw is None:
        return PROJECT_EDITORIAL_GUIDANCE
    if not str(raw).strip():
        return ""
    if normalize_article_type(raw) != PROJECT_RECOMMENDATION:
        return ""
    return PROJECT_EDITORIAL_GUIDANCE


# ---------------------------------------------------------------------------
# 按文章类型配置研究策略与预算（Phase 2 研究阶段）
# ---------------------------------------------------------------------------
# 说明：抓取时的源码采样仍由 GitHub Provider 的 DEFAULT_LIMITS 决定（发生在文章类型
# 之前）；这里的预算控制「进入 source_research 任务、模型 Prompt、章节证据包和正文
# 注入」的规模。deep_analysis 保持原有 7 维/5 模块/16 事实的完整能力。

FULL_RESEARCH_PROFILE: dict[str, Any] = {
    "mode": "source_deep",
    "research_areas": None,  # None = sources/github/research.RESEARCH_AREAS 七维
    "task_templates": {},
    "area_labels": {},
    "dimension_limit": 7,
    "source_module_limit": 5,
    "module_char_limit": 1600,
    "evidence_per_task": 8,
    "evidence_per_finding": 4,
    "readme_claim_limit": 12,
    "finding_limit": 12,
    "fact_limit": 16,
    "finding_chars": 1800,
    "section_evidence_chars": 2400,
    "section_evidence_per_item_chars": 2400,
    "section_evidence_max_items": 4,
    "evidence_type_priority": ("SOURCE_CODE", "DOCUMENTATION", "README"),
    "finding_origin_priority": ("model_research", "deterministic_source_analysis"),
    "finding_area_priority": (),
    # 文档优先策略专用的研究文档预算；deep_analysis 保持 0（不向源码研究 Prompt 注入文档摘录）
    "documentation_limit": 0,
    "documentation_char_limit": 0,
    "documentation_per_file_chars": 0,
}

# 非源码深度分析类型的通用文档优先预算：研究围绕 README/官方文档/Release/Demo/使用说明展开，
# 只在解释核心卖点确有必要时补充少量已采样源码。
DOCUMENTATION_FIRST_DEFAULTS: dict[str, Any] = {
    "mode": "documentation_first",
    "dimension_limit": 4,
    "source_module_limit": 2,
    "module_char_limit": 1000,
    "evidence_per_task": 2,
    "evidence_per_finding": 2,
    "readme_claim_limit": 14,
    "finding_limit": 4,
    "fact_limit": 4,
    "finding_chars": 1200,
    "section_evidence_chars": 1100,
    "section_evidence_per_item_chars": 850,
    "section_evidence_max_items": 2,
    "evidence_type_priority": ("DOCUMENTATION", "README", "SOURCE_CODE"),
    "finding_origin_priority": ("model_research", "deterministic_source_analysis"),
    "documentation_limit": 4,
    "documentation_char_limit": 2200,
    "documentation_per_file_chars": 850,
}

RESEARCH_PROFILES: dict[str, dict[str, Any]] = {
    PROJECT_RECOMMENDATION: {
        "mode": "documentation_first",
        "dimension_limit": 4,
        "source_module_limit": 1,  # 只在解释核心卖点确有必要采样时研究源码
        "module_char_limit": 900,
        "evidence_per_task": 2,
        "evidence_per_finding": 2,
        "readme_claim_limit": 16,
        "finding_limit": 4,
        "fact_limit": 3,
        "finding_chars": 1200,
        "section_evidence_chars": 900,
        "section_evidence_per_item_chars": 700,
        "section_evidence_max_items": 2,
        "evidence_type_priority": ("README", "DOCUMENTATION", "SOURCE_CODE"),
        "finding_origin_priority": ("model_research", "deterministic_source_analysis"),
        "finding_area_priority": (
            "positioning_features", "adoption_usage", "performance_tests", "maturity_limitations",
        ),
        "documentation_limit": 5,
        "documentation_char_limit": 2600,
        "documentation_per_file_chars": 900,
        "research_areas": [
            {"key": "positioning_features", "label": "项目定位与核心亮点", "focus": "定位、目标用户、核心功能与最有吸引力亮点"},
            {"key": "adoption_usage", "label": "安装与使用入口", "focus": "前置条件、安装命令、最小使用示例与文档入口"},
            {"key": "performance_tests", "label": "代表性性能数据", "focus": "README/Release/Demo 中的代表数字与测量口径"},
            {"key": "maturity_limitations", "label": "许可维护与限制", "focus": "许可证、维护情况、已知限制与使用门槛"},
        ],
        "area_labels": {
            "positioning_features": "项目定位与核心亮点",
            "adoption_usage": "安装与使用入口",
            "performance_tests": "代表性性能数据",
            "maturity_limitations": "许可维护与限制",
        },
        "task_templates": {
            "positioning_features": (
                "这个项目解决什么问题、面向谁、最值得推荐的 2-3 个亮点是什么？"
                "优先 README/官方文档/Release/Demo，给出可定位的文档出处；不要展开源码实现。",
                "让推荐判断建立在可核对的项目自述与使用价值上，而不是源码路径堆砌。",
                "documentation",
            ),
            "adoption_usage": (
                "安装前置条件、环境要求、安装/配置/最小使用步骤是什么？"
                "只记录文档明确给出的命令与入口，缺失项标注未知。",
                "推荐文要告诉读者能否快速上手，以及下一步去哪里试。",
                "documentation",
            ),
            "performance_tests": (
                "README/Release/Demo 中有哪些代表性性能数字？测量方法或出处是否明确？"
                "没有测试/基准证据时必须写成项目自述或未知，不得写成实测结论。",
                "保留有吸引力的数字，同时不把宣传数据伪装成验证结果。",
                "documentation",
            ),
            "maturity_limitations": (
                "许可证、最近维护情况、已知限制与使用门槛有哪些可定位证据？",
                "推荐判断必须包含读者 adoption 成本与适用边界。",
                "documentation",
            ),
        },
    },
    TUTORIAL: {
        "mode": "practical_documentation_first",
        "dimension_limit": 4,
        "source_module_limit": 2,
        "module_char_limit": 1100,
        "evidence_per_task": 3,
        "evidence_per_finding": 2,
        "readme_claim_limit": 14,
        "finding_limit": 6,
        "fact_limit": 5,
        "finding_chars": 1400,
        "section_evidence_chars": 1400,
        "section_evidence_per_item_chars": 1100,
        "section_evidence_max_items": 3,
        "evidence_type_priority": ("DOCUMENTATION", "README", "SOURCE_CODE"),
        "finding_origin_priority": ("model_research", "deterministic_source_analysis"),
        "finding_area_priority": (
            "setup_prerequisites", "usage_steps", "troubleshooting_examples", "positioning_features",
        ),
        "documentation_limit": 5,
        "documentation_char_limit": 2800,
        "documentation_per_file_chars": 1000,
        "research_areas": [
            {"key": "setup_prerequisites", "label": "前置条件与环境要求", "focus": "版本、依赖、系统与权限要求"},
            {"key": "usage_steps", "label": "安装配置与使用步骤", "focus": "可复现命令、配置参数与验证方式"},
            {"key": "troubleshooting_examples", "label": "常见错误与示例", "focus": "文档记录的报错、限制与最小示例"},
            {"key": "positioning_features", "label": "教程目标与结果", "focus": "读者完成教程后能得到什么"},
        ],
        "area_labels": {
            "setup_prerequisites": "前置条件与环境要求",
            "usage_steps": "安装配置与使用步骤",
            "troubleshooting_examples": "常见错误与示例",
            "positioning_features": "教程目标与结果",
        },
        "task_templates": {
            "setup_prerequisites": (
                "按 README/官方文档，安装前需要哪些版本、依赖、系统环境和权限？"
                "逐条标注文档出处，文档未写就标注未知，不得猜测命令。",
                "教程第一步必须可复现，前置条件缺失会直接导致读者失败。",
                "documentation",
            ),
            "usage_steps": (
                "从安装、配置到跑通最小示例的完整步骤和验证方式是什么？"
                "保留文档中的命令/参数原文，并区分必需步骤与可选配置。",
                "教程研究要服务章节操作步骤，而不是展开项目架构。",
                "documentation",
            ),
            "troubleshooting_examples": (
                "文档/issue/测试中记录了哪些常见错误、限制和可复现示例？"
                "没有明确出处的排障建议必须写未知。",
                "常见错误能显著降低读者放弃率，但必须来自可定位素材。",
                "mixed",
            ),
            "positioning_features": (
                "这篇教程完成后读者会得到什么可验证的结果？适用边界是什么？",
                "教程需要明确目标与结果，避免无方向的功能罗列。",
                "documentation",
            ),
        },
    },
    DEEP_ANALYSIS: {
        "mode": "source_deep",
        # 不覆盖 research_areas/task_templates：保留 7 维源码研究原能力。
    },
    HOT_TAKE: {
        **DOCUMENTATION_FIRST_DEFAULTS,
        "dimension_limit": 2,
        "source_module_limit": 1,
        "finding_limit": 3,
        "fact_limit": 2,
        "finding_area_priority": ("positioning_features", "maturity_limitations"),
        "research_areas": [
            {
                "key": "positioning_features",
                "label": "变化信号与项目定位",
                "focus": "可核对的事件/发布/数据信号、项目定位与影响对象",
            },
            {"key": "maturity_limitations", "label": "限制与不确定性", "focus": "已知限制、适用边界与证据薄弱环节"},
        ],
        "area_labels": {
            "positioning_features": "变化信号与项目定位",
            "maturity_limitations": "限制与不确定性",
        },
        "task_templates": {
            "positioning_features": (
                "有哪些可核对的变化/发布/项目定位信号？涉及谁、发生在什么时间或版本？"
                "优先 Release/官方公告/README/文档，没有明确出处只能写未知。",
                "热点解读必须从可验证信号出发，而不是功能罗列。",
                "documentation",
            ),
            "maturity_limitations": (
                "已知限制、风险、适用边界和证据缺口有哪些可定位说法？"
                "预测或路线图必须标注为判断/计划，不得写成已发生事实。",
                "让趋势判断同时说明反例与不确定性。",
                "documentation",
            ),
        },
    },
    OPINION_COMMENTARY: {
        **DOCUMENTATION_FIRST_DEFAULTS,
        "dimension_limit": 2,
        "source_module_limit": 1,
        "finding_limit": 3,
        "fact_limit": 2,
        "finding_area_priority": ("positioning_features", "maturity_limitations"),
        "research_areas": [
            {"key": "positioning_features", "label": "论点相关事实", "focus": "支撑/反驳判断的项目事实、定位与使用场景"},
            {"key": "maturity_limitations", "label": "反方依据与限制", "focus": "限制、代价、失败条件与尚不确定的部分"},
        ],
        "area_labels": {
            "positioning_features": "论点相关事实",
            "maturity_limitations": "反方依据与限制",
        },
        "task_templates": {
            "positioning_features": (
                "哪些项目事实/定位/使用场景可支撑或反驳本文判断？"
                "优先 README/官方文档/Release/Demo，区分项目自述与源码事实。",
                "观点评论的依据必须可核对，不能只堆立场。",
                "documentation",
            ),
            "maturity_limitations": (
                "有哪些限制、代价、失败条件或反对意见的证据？"
                "证据不足的部分应明确写成待验证假设。",
                "回应反方与说明边界能让观点判断更可信。",
                "documentation",
            ),
        },
    },
    PRODUCT_EXPERIENCE: {
        **DOCUMENTATION_FIRST_DEFAULTS,
        "dimension_limit": 3,
        "source_module_limit": 1,
        "finding_area_priority": ("positioning_features", "maturity_limitations"),
        "research_areas": [
            {"key": "positioning_features", "label": "使用场景与亮点", "focus": "目标用户、核心功能、使用场景与上手入口"},
            {"key": "core_modules", "label": "影响体验的关键机制", "focus": "只在文档不足以解释体验差异时补充已采样实现证据"},
            {"key": "maturity_limitations", "label": "门槛、坑与限制", "focus": "已知限制、配置门槛、常见失败与替代选择"},
        ],
        "area_labels": {
            "positioning_features": "使用场景与亮点",
            "core_modules": "影响体验的关键机制",
            "maturity_limitations": "门槛、坑与限制",
        },
        "task_templates": {
            "positioning_features": (
                "这个项目面向谁、在什么场景用、亮点和上手入口是什么？"
                "优先 README/官方文档/Demo/使用说明，不展开源码分析。",
                "体验分享要落到具体场景与可核对能力，而不是软文式夸赞。",
                "documentation",
            ),
            "core_modules": (
                "文档没有解释清楚、但会影响使用体验的关键机制/配置是什么？"
                "只在已采样源码能直接说明问题时引用源码路径与行号，否则写未知。",
                "适量技术细节帮助读者理解体验差异，不把体验文写成源码分析。",
                "mixed",
            ),
            "maturity_limitations": (
                "有哪些已知限制、配置门槛、常见失败和替代选择？",
                "体验分享必须同时说明代价、坑与不适合谁。",
                "documentation",
            ),
        },
    },
    TECHNICAL_EXPLAINER: {
        **DOCUMENTATION_FIRST_DEFAULTS,
        "dimension_limit": 2,
        "source_module_limit": 2,
        "finding_area_priority": ("positioning_features", "core_modules"),
        "research_areas": [
            {"key": "positioning_features", "label": "概念与适用边界", "focus": "核心概念、解决的问题、适用与失效边界"},
            {"key": "core_modules", "label": "机制实现证据", "focus": "支撑机制讲解的关键实现、配置或官方示例"},
        ],
        "area_labels": {
            "positioning_features": "概念与适用边界",
            "core_modules": "机制实现证据",
        },
        "task_templates": {
            "positioning_features": (
                "这个项目/技术要解释的核心概念是什么、解决什么问题、适用边界在哪？"
                "优先官方文档/README/示例，区分普遍原理与该项目实现。",
                "原理解释要有清晰边界，不能把项目实现当成通用原理。",
                "documentation",
            ),
            "core_modules": (
                "支撑核心机制的关键实现、配置或官方示例有哪些？"
                "引用已采样源码时必须给出真实路径、行号与逐字摘录；未采样写未知。",
                "机制讲解需要可核对的最小证据而不是术语堆叠。",
                "mixed",
            ),
        },
    },
    PRODUCT_COMPARISON: {
        **DOCUMENTATION_FIRST_DEFAULTS,
        "dimension_limit": 4,
        "source_module_limit": 2,
        "finding_area_priority": (
            "positioning_features", "performance_tests", "maturity_limitations",
        ),
        "research_areas": [
            {"key": "positioning_features", "label": "比较前提与定位", "focus": "比较对象、目标用户、核心功能与定位差异"},
            {"key": "stack_architecture", "label": "技术与部署条件", "focus": "语言、依赖、部署/集成条件等选型事实"},
            {"key": "performance_tests", "label": "性能与测量口径", "focus": "性能数字、测试条件与出处，区分自述与实测"},
            {"key": "maturity_limitations", "label": "成本、限制与反例", "focus": "迁移/使用成本、已知限制与不适合场景"},
        ],
        "area_labels": {
            "positioning_features": "比较前提与定位",
            "stack_architecture": "技术与部署条件",
            "performance_tests": "性能与测量口径",
            "maturity_limitations": "成本、限制与反例",
        },
        "task_templates": {
            "positioning_features": (
                "各比较对象的目标用户、核心功能与定位差异是什么？"
                "优先 README/官方文档/Release，保持双方口径一致。",
                "对比必须先明确对象与维度，避免无维度功能罗列。",
                "documentation",
            ),
            "stack_architecture": (
                "各对象的技术栈、依赖、部署与集成条件有哪些可核对事实？",
                "技术与部署条件直接影响选型成本和迁移难度。",
                "documentation",
            ),
            "performance_tests": (
                "有哪些性能数字、测量条件与出处？哪些只是项目自述、哪些有测试/基准证据？",
                "对比性能必须对齐口径，不能把不同测试条件的数字直接比较。",
                "mixed",
            ),
            "maturity_limitations": (
                "各对象的维护情况、许可证、迁移成本、已知限制与反例场景是什么？",
                "给出选择条件与双方共同局限，避免只捧一方。",
                "documentation",
            ),
        },
    },
}


def research_dimensions_for_type(raw: str | None) -> tuple[str, ...]:
    """类型需要的研究维度；某些类型用面向文档/实操的维度替代纯源码七维。"""
    resolution = resolve_article_type(raw)
    canonical = resolution.canonical_key
    profile = RESEARCH_PROFILES.get(canonical) or {}
    custom = profile.get("research_areas")
    if custom:
        return tuple(str(item.get("key")) for item in custom if isinstance(item, dict))
    if not resolution.known:
        return ALL_RESEARCH_DIMENSIONS
    meta = get_article_type(canonical)
    dims = [str(item) for item in (meta.get("research_dimensions") or []) if str(item)]
    return tuple(dims)


def research_profile_for_type(raw: str | None) -> dict[str, Any]:
    """返回合并后的研究策略/预算；未知类型退化为 deep_analysis 旧行为。"""
    canonical = get_article_type(raw)["canonical_key"] if get_article_type(raw) else ""
    profile = {
        **FULL_RESEARCH_PROFILE,
        **RESEARCH_PROFILES.get(canonical, {}),
    }
    profile["article_type"] = canonical
    profile["research_dimensions"] = list(research_dimensions_for_type(canonical))
    profile["dimension_limit"] = min(
        int(profile["dimension_limit"] or 0), len(profile["research_dimensions"])
    )
    return profile


def research_budget_for_type(raw: str | None) -> dict[str, Any]:
    """仅返回预算字段，便于阶段输出/审计，不暴露任务模板。"""
    profile = research_profile_for_type(raw)
    return {
        key: profile[key]
        for key in (
            "article_type", "mode", "research_dimensions", "dimension_limit",
            "source_module_limit", "module_char_limit", "evidence_per_task",
            "evidence_per_finding", "readme_claim_limit", "finding_limit",
            "fact_limit", "finding_chars", "section_evidence_chars",
            "section_evidence_per_item_chars", "section_evidence_max_items",
            "evidence_type_priority", "finding_origin_priority", "finding_area_priority",
            "documentation_limit", "documentation_char_limit", "documentation_per_file_chars",
        )
    }


def brief_extensions_for_type(raw: str | None) -> tuple[str, ...]:
    meta = get_article_type(raw)
    if not meta:
        return ()
    return tuple(str(item) for item in (meta.get("brief_extensions") or []) if str(item))


# ---------------------------------------------------------------------------
# 按文章类型分流的 EditorialBrief / Outline 策略
# ---------------------------------------------------------------------------

PROJECT_RECOMMENDATION_TARGET_WORDS = 1500
PROJECT_RECOMMENDATION_TARGET_RANGE: tuple[int, int] = (1200, 1800)
DEFAULT_TARGET_WORDS_BY_TYPE: dict[str, int] = {
    PROJECT_RECOMMENDATION: PROJECT_RECOMMENDATION_TARGET_WORDS,
}

# ---------------------------------------------------------------------------
# Angle 策略：项目推荐用「读者问题/卖点/证据/能不能上手」分流，深度分析沿用诊断式角度族
# ---------------------------------------------------------------------------

_PROJECT_ANGLE_STRATEGY: dict[str, Any] = {
    "mode": "reader_value",
    "article_type": PROJECT_RECOMMENDATION,
    # 项目推荐优先识别的问题（顺序即优先级）。性能优势明显且来源明确时允许积极推荐角度。
    "priority_questions": [
        "项目解决了什么真实问题（读者正在为什么烦恼）",
        "最有吸引力的核心卖点是什么（只选 1-2 个）",
        "哪些数据能证明这个卖点（来自事实清单，附口径限定）",
        "读者为什么应该关注（和读者正在做的决定有什么关系）",
        "读者能否快速下载和体验（安装/上手是否可核对）",
    ],
    "recommendation_strength_default": "positive",
    "angle_family": [
        "项目为谁解决了什么麻烦",
        "最值得试的 1-2 个亮点是什么",
        "一个具体场景/反常识画面把读者带进来",
        "读者现在能不能快速上手体验",
    ],
    # 以下角度族属于技术审计/技术分析，不作为项目推荐的主问题（可作 excluded_angles）
    "deemphasized_angle_family": [
        "性能数据是否可信（口径审计）",
        "哪些能力还不成熟",
        "项目未来面临什么挑战",
        "架构设计有什么特别之处",
    ],
    "rules": [
        "优先从读者问题、核心卖点、可核对数据与上手体验中选主问题；"
        "性能优势明显且有来源时，angle 必须允许积极推荐判断，不要自动退写成「先别急着换」。",
        "README/官方基准的口径说明只能作为必要限定附在卖点之后，不得升级为全文核心论点或开篇钩子。",
        "hook 从具体场景/痛点/反常识切入，reader_payoff 写读者读完能做的判断或下一步；两者都必填且具体。",
        "禁止无证据夸大性能、禁止把项目宣传语或 README 自述写成第三方独立验证结果。",
        "不虚构个人使用体验；适用边界只保留一句自然限定，不在 angle 里堆砌风险清单。",
    ],
}


def angle_strategy_for_type(raw: str | None) -> dict[str, Any]:
    """Angle 的类型策略；项目推荐用读者价值角度族，其他类型沿用诊断式角度族。"""
    resolution = resolve_article_type(raw)
    if resolution.known and resolution.canonical_key == PROJECT_RECOMMENDATION:
        return {
            **_PROJECT_ANGLE_STRATEGY,
            "priority_questions": list(_PROJECT_ANGLE_STRATEGY["priority_questions"]),
            "angle_family": list(_PROJECT_ANGLE_STRATEGY["angle_family"]),
            "deemphasized_angle_family": list(_PROJECT_ANGLE_STRATEGY["deemphasized_angle_family"]),
            "rules": list(_PROJECT_ANGLE_STRATEGY["rules"]),
        }
    return {
        "mode": "diagnostic",
        "article_type": resolution.canonical_key if resolution.known else "",
        "recommendation_strength_default": (
            _CONTENT_GOAL_META[content_goal_for_type(raw)]["recommendation_strength_default"]
            if content_goal_for_type(raw)
            else "neutral"
        ),
        "priority_questions": [],
        "angle_family": [],
        "deemphasized_angle_family": [],
        "rules": [],
    }


def render_angle_strategy_guidance(raw: str | None) -> str:
    """Angle 类型策略的中文 Prompt 文本；项目推荐之外返回空。"""
    strategy = angle_strategy_for_type(raw)
    if strategy.get("mode") != "reader_value":
        return ""
    lines = ["【项目推荐选题策略（angle 必须遵守）】"]
    lines.append("- 优先识别顺序：" + " → ".join(strategy["priority_questions"]))
    lines.append("- 推荐角度族：" + "；".join(strategy["angle_family"]))
    lines.append("- 不作为主问题（可列入 excluded_angles）：" + "；".join(strategy["deemphasized_angle_family"]))
    lines.append(f"- 推荐强度默认：{strategy['recommendation_strength_default']}（性能优势明显且来源明确时可积极推荐）")
    lines.append("【规则】")
    lines.extend(f"- {rule}" for rule in strategy["rules"])
    return "\n".join(lines)


_PROJECT_BRIEF_STRATEGY: dict[str, Any] = {
    "mode": "reader_value",
    "role": "你是公众号项目推荐主编，擅长用 3 分钟让读者判断一个项目和自己有没有关系、值不值得试。",
    "core_question": (
        "文章只回答一个读者问题：这个项目解决什么烦恼、为什么值得试（或不值得）、"
        "适合谁？写成读者能直接判断的问题，不要写成「全面介绍 X」。"
    ),
    "target_reader": "具体到正在被某个问题困扰、正在选工具的人（岗位/场景/当前做法），不要写泛泛的开发者。",
    "reader_pain": "读者现在遇到的具体麻烦或旧做法的成本；用场景写，不要写行业背景。",
    "central_thesis": (
        "明确推荐判断：它替谁解决了什么问题、最值得试的 1-2 个理由、什么情况下别急着上；"
        "可以是「适合谁、为什么值得试、边界在哪」，不必强行写成可争论的架构观点，也禁止 README 复述。"
    ),
    "competing_view": "替代方案或现有做法是什么、与它相比差在哪（不是硬造学术反方；没有对比就写使用门槛与代价）。",
    "author_insight": (
        "推荐理由与边界背后的依据：哪些能力/事实支持「值得试」，哪些事实说明「先等等」；"
        "写成从事实到判断的简短推理，不需要源码架构取舍。"
    ),
    "key_evidence": ["2-3 条能支撑亮点的关键事实（来自事实清单或素材，尽量带 fact_id）"],
    "article_angle": "面向读者的推荐角度（从哪个烦恼/场景切入、重点讲哪 2-3 个亮点）。",
    "excluded_topics": [
        "不值得写给读者看的技术细节（源码模块、调用链、基准方法、采样数量、冗长的安装命令清单堆砌等；至少列 1 项）。"
        "注意：简短、真实可验证的安装与上手步骤属于读者价值，不要排除；只排除整段命令清单式罗列。"
    ],
    "article_value": "读者读完能拿到的具体判断：适不适合自己、先试什么、上手前看哪一点（不要写「了解项目」）。",
    "extensions": {
        "reader_hook": "开头钩子：一个具体场景/烦恼或反常识画面（一句话）。",
        "highlight_points": "2-3 个核心亮点（每个一句话，尽量绑定事实）。",
        "onboarding": "真实可验证的安装与上手步骤摘要（来自素材；素材没有就留空，不要编造）。",
        "verdict": "明确的推荐判断：谁值得试、谁先等等。",
    },
    "rules": [
        "全文只服务一个读者问题；目标是帮读者做「要不要试」的决定，不是做技术评测。",
        "central_thesis 写推荐判断与适用边界，不要写成项目简介或架构取舍分析。",
        "author_insight 不必讨论源码架构，重点写「为什么值得试/为什么先等等」的依据。",
        "competing_view 写替代做法或使用门槛，不要求学术反方。",
        "excluded_topics 至少列出 1 项，特别要排除源码实现细节、性能评测方法、基准缺失、采样统计等无读者价值内容。",
        "优先填写 type_extensions.reader_hook / highlight_points / verdict；不确定的字段可留空，不要编造。",
    ],
}

_PROJECT_OUTLINE_STRATEGY: dict[str, Any] = {
    "article_type": PROJECT_RECOMMENDATION,
    "mode": "reader_value",
    "research_fields_required": False,
    "required_section_fields": [
        "title",
        "section_role",
        "reader_question",
        "key_message",
        "evidence_required",
        "reader_payoff",
        "section_purpose",
        "core_message",
        "necessary_facts",
        "recommended_expression",
        "estimated_length",
    ],
    "optional_research_fields": [
        "research_question", "main_question", "key_claims", "required_evidence",
        "must_study", "allowed_evidence", "new_information", "information_gain_target",
        "previous_section_dependency", "depends_on", "avoid_repeating", "author_analysis",
        "source_references",
    ],
    # 项目推荐建议的六段读者价值流（痛点→定位→亮点→上手→技术拆解→推荐结论）。
    # 不是固定模板：可按素材增删、合并、调序，内容少时 2-4 章即可，禁止为凑章节数拆同一卖点。
    "reader_section_blueprint": [
        {
            "role": "opening",
            "reader_question": "这跟我有什么关系？我现在为什么难受？",
            "focus": "读者痛点：用熟悉的场景/烦恼切入",
        },
        {
            "role": "positioning",
            "reader_question": "它到底是个什么东西、能帮我干什么？",
            "focus": "项目定位：一句话讲清它是什么、解决什么问题",
        },
        {
            "role": "capability_evidence",
            "reader_question": "它凭什么值得我关注？",
            "focus": "核心亮点：用最有冲击力的数据或功能说明价值（1-2 个事实支撑）",
        },
        {
            "role": "onboarding",
            "reader_question": "我现在能不能马上装来试？怎么试？",
            "focus": "快速上手：真实可验证的安装和体验步骤（素材没有就不要编造）",
        },
        {
            "role": "mechanism",
            "reader_question": "它为什么可能更快/更轻？",
            "focus": "技术拆解：通俗解释它为什么有这些优势，读者能理解即可，不堆源码路径",
        },
        {
            "role": "fit_boundary",
            "reader_question": "它适合我吗？值不值得试？",
            "focus": "推荐结论：给出明确判断——适合谁、谁先等等、下一步验证什么",
        },
    ],
    "target_reader_required": True,
    "max_facts_per_section": 2,
    "target_words_range": list(PROJECT_RECOMMENDATION_TARGET_RANGE),
    "default_target_words": PROJECT_RECOMMENDATION_TARGET_WORDS,
    "reader_flow": [
        "读者痛点（熟悉场景/烦恼切入）",
        "项目定位（一句话讲清它是什么、解决什么）",
        "核心亮点（最有冲击力的数据/功能，1-2 个事实支撑）",
        "快速上手（真实可验证的安装与体验步骤；素材缺失则不编造）",
        "技术拆解（通俗解释为什么更快/更轻，不堆源码路径）",
        "推荐结论（适合谁、谁先等等、下一步验证什么）",
    ],
    "expression_guidance": (
        "口语化、第二人称「你」、短段、场景化小标题；可少量 Emoji；"
        "开头从真实痛点切入并尽早交代定位，只选一个证据充分的数据；"
        "每章只承担一个主要任务，标题具体有信息量，不写论文式摘要。"
    ),
    "avoid": [
        "连续章节讲性能评测方法、缺失基准、源码采样数量、证据缺口",
        "按 README 目录逐项翻译",
        "每章堆砌源码路径/架构术语",
        "为凑章节数拆分同一卖点或重复扩写",
    ],
}

_DEEP_OUTLINE_STRATEGY: dict[str, Any] = {
    "article_type": DEEP_ANALYSIS,
    "mode": "research",
    "research_fields_required": True,
    "required_section_fields": [
        "title", "section_purpose", "research_question", "key_claims", "required_evidence",
        "must_study", "allowed_evidence", "new_information", "information_gain_target",
        "depends_on", "avoid_repeating", "author_analysis", "estimated_length",
    ],
    "optional_research_fields": [],
    "target_reader_required": False,
    "max_facts_per_section": 0,
    "target_words_range": [],
    "default_target_words": 3000,
    "reader_flow": [],
    "expression_guidance": "精确、克制、证据密度高；作者判断与源码事实分开标注。",
    "avoid": ["只复述 README 功能", "未看源码就推断性能提升", "每节结尾固定写总结或 opinion 块"],
}


def default_target_words_for_type(raw: str | None, *, fallback: int = 3000) -> int:
    """未显式指定 target_words 时按文章类型取默认篇幅；项目推荐默认 1500 字。"""
    resolution = resolve_article_type(raw)
    if resolution.known:
        return int(DEFAULT_TARGET_WORDS_BY_TYPE.get(resolution.canonical_key, fallback))
    return fallback


def target_words_guidance_for_type(raw: str | None, target_words: int = 0) -> str:
    """给 Prompt 的篇幅提示；仅项目推荐有明确默认区间，其余类型保持空白。"""
    resolution = resolve_article_type(raw)
    if not resolution.known or resolution.canonical_key != PROJECT_RECOMMENDATION:
        return ""
    low, high = PROJECT_RECOMMENDATION_TARGET_RANGE
    current = int(target_words or 0)
    text = (
        f"建议篇幅 {low}-{high} 字（公众号 3 分钟项目推荐）；不要为凑章节数注水，"
        "同一个卖点只讲一次；用户显式指定长度时以用户要求为准。"
    )
    if current:
        text = f"当前目标字数：{current} 字（由用户指定时优先按用户要求；未指定时默认 {low}-{high} 字）。" + text
    return text


def brief_strategy_for_type(raw: str | None) -> dict[str, Any]:
    """EditorialBrief 的类型策略；项目推荐用读者问题/亮点/推荐判断，深度分析沿用研究式策划。"""
    resolution = resolve_article_type(raw)
    if resolution.known and resolution.canonical_key == PROJECT_RECOMMENDATION:
        return {
            **_PROJECT_BRIEF_STRATEGY,
            "article_type": PROJECT_RECOMMENDATION,
            "target_words_range": list(PROJECT_RECOMMENDATION_TARGET_RANGE),
            "default_target_words": PROJECT_RECOMMENDATION_TARGET_WORDS,
            "extensions": dict(_PROJECT_BRIEF_STRATEGY["extensions"]),
            "rules": list(_PROJECT_BRIEF_STRATEGY["rules"]),
        }
    return {
        "mode": "research",
        "article_type": resolution.canonical_key if resolution.known else "",
        "target_words_range": [],
        "default_target_words": default_target_words_for_type(raw),
    }


def outline_strategy_for_type(raw: str | None) -> dict[str, Any]:
    """Outline 的类型策略：决定必需/可选章节字段与是否保留研究契约。"""
    resolution = resolve_article_type(raw)
    key = resolution.canonical_key if resolution.known else ""
    if key == PROJECT_RECOMMENDATION:
        return dict(_PROJECT_OUTLINE_STRATEGY)
    if key == DEEP_ANALYSIS:
        return dict(_DEEP_OUTLINE_STRATEGY)
    return {
        "article_type": key,
        "mode": "research",
        "research_fields_required": True,
        "required_section_fields": list(_DEEP_OUTLINE_STRATEGY["required_section_fields"]),
        "optional_research_fields": [],
        "target_reader_required": False,
        "max_facts_per_section": 0,
        "target_words_range": [],
        "default_target_words": default_target_words_for_type(raw),
        "reader_flow": [],
        "expression_guidance": "",
        "avoid": [],
    }


def render_brief_strategy_guidance(raw: str | None) -> str:
    """EditorialBrief 类型策略的中文 Prompt 文本；项目推荐单独说明，其他类型返回空。"""
    strategy = brief_strategy_for_type(raw)
    if strategy.get("mode") != "reader_value":
        return ""
    lines = [
        f"【项目推荐 EditorialBrief 策略】{strategy['role']}",
        f"- core_question：{strategy['core_question']}",
        f"- target_reader：{strategy['target_reader']}",
        f"- reader_pain：{strategy['reader_pain']}",
        f"- central_thesis：{strategy['central_thesis']}",
        f"- competing_view：{strategy['competing_view']}",
        f"- author_insight：{strategy['author_insight']}",
        f"- key_evidence：{'；'.join(strategy['key_evidence'])}",
        f"- article_angle：{strategy['article_angle']}",
        f"- excluded_topics：{'；'.join(strategy['excluded_topics'])}",
        f"- article_value：{strategy['article_value']}",
        "- type_extensions（建议填写）：" + "；".join(
            f"{key}={value}" for key, value in strategy["extensions"].items()
        ),
        "【规则】",
    ]
    lines.extend(f"- {rule}" for rule in strategy["rules"])
    return "\n".join(lines)


def render_outline_strategy_guidance(raw: str | None) -> str:
    """Outline 类型策略的中文 Prompt 文本，明确研究字段是否必填与结构自由度。"""
    strategy = outline_strategy_for_type(raw)
    if strategy.get("mode") == "reader_value":
        low, high = strategy["target_words_range"]
        lines = [
            "【项目推荐大纲策略】",
            "- 建议的六段读者价值流（可按素材增删/合并/调序，不是固定模板；内容少时 2-4 章即可）："
            + " → ".join(strategy["reader_flow"]),
            "- 六段职责参考：痛点(用熟悉场景切入) / 定位(一句话讲清是什么) / 亮点(最有冲击力的数据或功能) / "
            "上手(真实可验证的安装与体验步骤，素材缺失则不编造) / 技术拆解(通俗解释为什么更快更轻，不堆源码) / "
            "推荐结论(适合谁、谁先等等、下一步验证什么)。",
            "- 每章围绕一个读者问题/亮点/价值，允许一章只由 1-2 个事实支撑；不要把同一卖点拆成多章，也不要为了章节数注水。",
            "- 每章必须明确五个读者字段：section_role（章节角色）、reader_question（本章回答的读者问题）、"
            "key_message（读者要记住的核心信息）、evidence_required（本章必要事实/依据，可写 fact_id）、"
            "reader_payoff（读者读完本章拿到什么）；同时保留 section_purpose/core_message/"
            "necessary_facts/recommended_expression/estimated_length；全文顶层填写 target_reader。",
            "- 研究字段为可选字段，不必每章填写：" + "、".join(strategy["optional_research_fields"]),
            "- 允许合并相关内容，删除对读者无价值的技术细节；源码路径、调用链、基准方法、采样数量不要单独成章。",
            "- 禁止出现连续章节讲性能评测方法、缺失基准、源码采样数量、证据缺口等研究内容；"
            "有数字时只在亮点章用一两句话说明测试条件与边界。",
            f"- 建议 {low}-{high} 字，通常 3-5 章（内容少时 2-4 章即可）；用户显式指定长度时以用户为准。",
            f"- 表达方式：{strategy['expression_guidance']}",
            "- 本类型避免：" + "；".join(strategy["avoid"]),
        ]
        return "\n".join(lines)
    if strategy.get("article_type") == DEEP_ANALYSIS:
        return (
            "【深度分析大纲策略】\n"
            "- 保留研究问题、证据与技术论证结构：每章需有 research_question、"
            "required_evidence、must_study、allowed_evidence、new_information/information_gain_target、"
            "depends_on、avoid_repeating、author_analysis；可保留源码实现、性能测试方法、"
            "证据边界与适用性判断章节。\n"
            "- 章节按问题/设计选择 → 关键实现证据 → 性能/测试可信度 → 边界与判断推进，"
            "不要把源码路径、调用链、基准条件删成营销文案。\n"
            "- 章节职责集中：性能/基准数据集中在一章（内存数据可单列一章但只在一个章节展开），"
            "架构解释集中在一章，插件机制与生态集中在一章；同一组 Benchmark 数字/口径不得在两个"
            "章节重复完整解释；最后一章只承担采用判断，不写安装/许可/社区清单，不复述前文数据。\n"
            "- 删除只有 crate/目录名或 GitHub Topics 支撑的架构推测，不为显得深入增加无关 crate 清单章节。"
        )
    return ""


# 用户意图关键词（只匹配 instruction，不从素材丰富度推断技术深度）。
# 注意：这里刻意不包含「性能数据多」「源码文件多」「README 详细」等素材信号。
_INTENT_TUTORIAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:教程|指南|安装|部署|上手|入门|使用步骤|操作步骤|怎么用|如何使用|如何安装|如何部署|实操|step[- ]?by[- ]?step)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:\btutorial\b|\bhow\s+to\b|\binstall(?:ation)?\b|\bsetup\b|\bget\s+started\b|\bquickstart\b|\busage\s+guide\b)",
        re.IGNORECASE,
    ),
)
_INTENT_HOT_TAKE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:行业热点|热点解读|趋势解读|行业趋势|行业变化|行业影响|意味着什么|对行业"
        r"|news\s+brief|industry\s+trend|hot[_ -]?take)",
        re.IGNORECASE,
    ),
)
_INTENT_DEEP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:源码|源代码|架构|实现原理|底层实现|内核|调用链|实现细节|源码级|设计取舍|性能机制|深度分析|深入分析|深挖|技术解析)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:为什么(?:比|能|会)|.{0,8}(?:快|慢).{0,6}(?:原因|机制)|(?:原因|机制).{0,8}(?:快|慢))",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:\bdeep[_ -]?analysis\b|\bdeep[_ -]?dive\b|\bsource\s+code\b"
        r"|\barchitecture\b|\bimplementation\b|\binternals\b|\bunder\s+the\s+hood\b)",
        re.IGNORECASE,
    ),
)


def _matches_any(patterns: tuple[re.Pattern[str], ...], text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def infer_article_type(
    mode: str = "creative",
    *,
    has_github: bool = False,
    source_type: str = "",
    instruction: str = "",
    material_text: str = "",
) -> str:
    """确定性默认类型（LLM 不可用/输出非法/超时时的兜底）。

    优先级：用户显式意图 > mode > 默认项目推荐。

    - 只看 `instruction` 判断用户想要什么；GitHub 来源、README 丰富度、源码数量、
      研究证据充分都只是素材属性，不能把类型提升为 deep_analysis；
    - `has_github` / `source_type` / `material_text` 保留在签名中兼容既有调用方，
      不参与类型判定。
    """
    del has_github, source_type, material_text  # 明确不参与判定，避免将来误用

    intent = " ".join(str(instruction or "").split())
    if intent:
        if _matches_any(_INTENT_TUTORIAL_PATTERNS, intent):
            return TUTORIAL
        if _matches_any(_INTENT_HOT_TAKE_PATTERNS, intent):
            return HOT_TAKE
        if _matches_any(_INTENT_DEEP_PATTERNS, intent):
            return DEEP_ANALYSIS

    normalized_mode = (mode or "creative").strip().lower()
    if normalized_mode == "technical":
        return DEEP_ANALYSIS
    if normalized_mode == "summary":
        return TECHNICAL_EXPLAINER
    return PROJECT_RECOMMENDATION


def type_fit_warnings(
    raw: str | None,
    *,
    material_text: str = "",
    has_github: bool = False,
    source_type: str = "",
    instruction: str = "",
) -> list[str]:
    """类型与素材匹配度的确定性提示（只告警，不阻断）。"""
    resolution = resolve_article_type(raw)
    if not resolution.known:
        return []
    key = resolution.canonical_key
    text = f"{material_text or ''}\n{instruction or ''}"
    lowered = text.lower()
    warnings: list[str] = []
    if key == TUTORIAL:
        has_command = bool(
            "```" in text
            or re.search(r"(?:^|\n)\s*(?:\$|pip|npm|pnpm|yarn|brew|apt|docker|git|curl|python|node|go|cargo)\s", lowered)
            or any(marker in text for marker in ("安装", "步骤", "命令", "配置", "运行", "教程"))
        )
        if not has_command:
            warnings.append("文章类型为技术教程，但素材中未发现命令/配置/步骤线索，需补充可执行步骤证据")
    elif key == DEEP_ANALYSIS:
        has_source = bool(
            has_github
            or "github" in str(source_type or "").lower()
            or "src/" in text
            or ".py" in text
            or any(marker in text for marker in ("源码", "函数", "调用链", "实现", "架构"))
        )
        if not has_source:
            warnings.append("文章类型为技术深度分析，但素材中未发现源码/实现线索，深度分析可能缺少源码级证据")
    elif key == HOT_TAKE:
        has_signal = any(
            marker in text
            for marker in ("发布", "宣布", "融资", "增长", "下降", "数据", "趋势", "事件", "2025", "2026")
        )
        if not has_signal:
            warnings.append("文章类型为行业热点解读，但素材中未发现事件/数据/时间线信号")
    return warnings


def render_article_type_guidance(raw: str | None, *, max_chars: int = 1100) -> str:
    """把文章类型 profile 渲染为 Prompt 指引（默认 ≤ 1100 字，避免截断末尾章节建议）。"""
    meta = get_article_type(raw)
    if not meta:
        return ""
    label = meta["display_name"]
    lines = [
        f"【文章类型】{label}（{meta['canonical_key']}）",
        f"【类型简介】{meta.get('description') or meta.get('writing_goal') or ''}",
        f"【目标读者】{meta.get('target_reader') or meta.get('target_audience') or ''}",
        f"【写作目的】{meta.get('writing_purpose') or meta.get('writing_goal') or ''}",
        "【推荐叙事流向（可按素材增删/调序，不是固定章节模板）】",
    ]
    lines.extend(f"- {item}" for item in (meta.get("narrative_structure") or []))
    lines.append("【开头策略】" + "；".join(str(x) for x in (meta.get("opening_strategies") or [])))
    lines.append(f"【正文组织】{meta.get('body_organization') or ''}")
    lines.append(
        "【技术深度】" + str(meta.get("technical_depth_guidance") or meta.get("technical_depth") or "")
    )
    lines.append("【语言特征】" + "；".join(str(x) for x in (meta.get("language_features") or [])))
    lines.append("【结尾策略】" + "；".join(str(x) for x in (meta.get("closing_strategies") or [])))
    lines.append("【本类型避免】" + "；".join(str(x) for x in (meta.get("avoid") or [])))
    catalog = section_roles_catalog(meta["canonical_key"])
    type_roles = meta.get("section_roles") or []
    role_text = "；".join(f"{role}={catalog.get(role, role)}" for role in type_roles)
    lines.append(f"【章节角色词表（可选，不要求齐全）】{role_text}")
    lines.append(f"【章节组织建议】{meta.get('outline_guidance') or ''}")
    lines.append("【结构自由度】fixed_section_template=false：结构服务内容，不强制使用固定章节模板。")
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 1].rstrip() + "…"
    return text


def article_type_content_checks(content: str, raw: str | None) -> dict[str, Any]:
    """正文是否符合文章类型特征的确定性检查（只提示，不阻断）。

    项目推荐不因缺少源码路径/调用链/Benchmark 被判质量差；深度分析则继续检查源码证据、
    测量口径、源码堆砌与口语化导致的严谨性风险。
    """
    meta = get_article_type(raw)
    if not meta:
        return {
            "article_type": normalize_article_type(raw),
            "label": "",
            "ok": True,
            "warnings": [],
            "fit_gaps": [],
            "mismatch": False,
            "metrics": {},
        }
    key = meta["canonical_key"]
    text = content or ""
    warnings: list[str] = []
    fit_gaps: list[dict[str, Any]] = []

    def add_gap(
        kind: str,
        message: str,
        severity: str = "minor",
        *,
        mismatch: bool = False,
        suggestion: str = "",
    ) -> None:
        if message not in warnings:
            warnings.append(message)
        fit_gaps.append({
            "kind": kind,
            "message": message,
            "severity": severity,
            "mismatch": mismatch,
            "suggestion": suggestion,
        })

    headings = re.findall(r"^#{1,6}\s+(.+?)\s*$", text, flags=re.MULTILINE)
    code_blocks = text.count("```") // 2
    source_paths = re.findall(
        r"[\w./-]+\.(?:py|js|ts|tsx|go|rs|java|kt|c|cc|cpp|h|rb|php|cs|swift|md|json|ya?ml|toml|sh)\b",
        text,
    )
    unique_paths = list(dict.fromkeys(source_paths))
    paragraphs = [
        re.sub(r"\s+", "", part)
        for part in re.split(r"\n\s*\n", text)
        if part.strip() and not part.strip().startswith(("#", "```", ":::", "|"))
    ]
    avg_paragraph_chars = (
        round(sum(len(part) for part in paragraphs) / len(paragraphs), 1)
        if paragraphs
        else 0.0
    )
    colloquial_markers = (
        "说白了", "用人话", "咱们", "别急", "真香", "神器", "吊打", "碾压", "秒杀",
        "绝了", "哈哈", "老铁", "翻半天", "挺香", "踩坑", "这玩意儿", "搞不定",
    )
    colloquial_count = sum(text.count(marker) for marker in colloquial_markers)
    technical_markers = (
        "源码", "实现", "函数", "调用链", "模块", "架构", "机制", "线程", "内存",
        "算法", "接口", "配置", "基准", "benchmark", "测试", "并发", "协议",
    )
    technical_hits = [marker for marker in technical_markers if marker.lower() in text.lower()]
    metrics = {
        "chars": len(re.sub(r"\s+", "", text)),
        "heading_count": len(headings),
        "question_heading_count": sum(1 for h in headings if "？" in h or "?" in h),
        "code_block_count": code_blocks,
        "source_path_mentions": len(source_paths),
        "unique_source_paths": len(unique_paths),
        "avg_paragraph_chars": avg_paragraph_chars,
        "colloquial_marker_count": colloquial_count,
        "technical_marker_count": len(technical_hits),
    }

    if key == PROJECT_RECOMMENDATION:
        has_positioning = any(
            marker in text
            for marker in ("项目定位", "定位", "解决", "面向", "目标用户", "帮你", "想收", "收拢")
        )
        has_selling_point = any(
            marker in text
            for marker in ("亮点", "核心能力", "核心卖点", "卖点", "特点", "优势", "功能", "能力")
        )
        has_reader_problem = any(
            marker in text
            for marker in ("痛点", "麻烦", "问题", "场景", "需求", "翻半天", "找不到", "搜不到", "存过")
        )
        has_usage = any(
            marker in text
            for marker in ("使用", "安装", "上手", "pip install", "命令", "部署", "启动", "运行")
        )
        has_audience = any(
            marker in text
            for marker in ("适合", "不适合", "适用", "先等等", "推荐给", "值得试", "该不该")
        )
        if not has_positioning:
            add_gap(
                "missing_positioning",
                "项目推荐缺少清晰的项目定位（解决什么问题、不解决什么问题、面向谁）",
                suggestion="用一两段交代项目定位与目标读者，不要直接进入功能清单",
            )
        if not has_selling_point:
            add_gap(
                "missing_selling_point",
                "项目推荐缺少突出的核心卖点，读者难以快速记住项目价值",
                suggestion="提炼 1-3 个核心卖点，一章只讲一个，不要逐项罗列功能",
            )
        if not has_reader_problem:
            add_gap(
                "missing_reader_problem",
                "项目推荐没有回到读者实际问题或使用场景，容易变成功能介绍",
                suggestion="开头和卖点段落先讲读者会遇到的麻烦，再引出项目能力",
            )
        if not has_usage:
            add_gap(
                "missing_usage",
                "项目推荐缺少准确的使用方式或上手前提",
                suggestion="按素材说明安装、启动、配置或使用前提，不编造命令",
            )
        if not has_audience:
            add_gap(
                "missing_audience",
                "项目推荐缺少适用人群或不适用场景说明",
                suggestion="结尾明确谁适合试、谁先等等，以及采用前要验证什么",
            )
        marketing_terms = (
            "革命性", "颠覆", "秒杀", "吊打", "碾压", "最强", "神器", "完美",
            "绝对", "100%", "彻底解决", "无敌", "封神", "天花板",
        )
        marketing_hits = [term for term in marketing_terms if term in text]
        if marketing_hits:
            add_gap(
                "exaggeration",
                "可能存在夸大宣传或绝对化表述（" + "、".join(marketing_hits[:4]) + "），需要核对依据并补回条件限定",
                severity="major",
                suggestion="改为素材可核对的表述，并补上适用条件、来源（如 README 自述）或限定范围",
            )
        deep_markers = (
            "调用链", "函数调用", "benchmark", "基准测试", "源码实现", "源码路径",
            "实现原理", "模块初始化", "类图", "测试方法", "采样方法", "性能归因",
        )
        deep_signal_count = sum(1 for marker in deep_markers if marker.lower() in text.lower())
        if (len(source_paths) >= 3 or deep_signal_count >= 3) and not (
            has_positioning and has_reader_problem and has_audience
        ):
            add_gap(
                "type_mismatch",
                "正文偏重源码/性能实现分析，与项目推荐类型不匹配：建议重新组织章节，"
                "回到项目定位、读者问题、核心卖点与适用边界",
                severity="major",
                mismatch=True,
                suggestion="重新组织章节：减少源码路径/调用链/基准细节，先讲读者问题与项目价值，"
                "保留支撑卖点的必要证据和事实限定",
            )
        number_tokens = re.findall(
            r"\d+(?:\.\d+)?\s*(?:秒|ms|毫秒|倍|%|MB|GB|条|人)",
            text,
            flags=re.IGNORECASE,
        )
        qualifier_markers = (
            "readme", "自述", "口径", "条件", "限制", "规划", "取决于",
            "不等于", "没有给出", "未给出", "实测", "样本", "来源",
        )
        if number_tokens and not any(
            marker in text.lower() for marker in qualifier_markers
        ):
            add_gap(
                "missing_fact_qualifiers",
                "项目推荐使用数字/性能数据时缺少来源、测量条件或限制说明，容易把局部数据写成普遍结论",
                severity="major",
                suggestion="明确标注 README/项目自述来源、测量条件、限制或适用范围，不得为了口语化删除必要事实限定",
            )
        if avg_paragraph_chars > 140 and len(paragraphs) >= 2:
            add_gap(
                "long_paragraphs",
                "项目推荐段落偏长，公众号阅读节奏可能不足",
                suggestion="把长段拆成 1-3 句的短段，一段只说一个意思",
            )
    elif key == TUTORIAL and code_blocks == 0:
        add_gap(
            "missing_code",
            "技术教程正文未包含代码块/命令示例，读者难以照做",
            suggestion="补充可执行代码或命令示例，并与素材保持一致",
        )
    elif key == DEEP_ANALYSIS:
        deep_tech_tokens = (
            "源码", "实现", "函数", "调用", "模块", "架构", "机制", "线程",
            "算法", "接口", "设计", "原理",
        )
        if not source_paths:
            add_gap(
                "missing_source_evidence",
                "技术深度分析正文未引用源码文件路径，缺少源码级证据",
                severity="major",
                suggestion="补充真实源码路径、函数/类与调用链证据；不要用未定位的推断代替实现证据",
            )
        if not any(marker in text for marker in deep_tech_tokens):
            add_gap(
                "missing_technical_reasoning",
                "技术深度分析缺少技术推理或实现分析，接近功能/项目介绍",
                severity="major",
                suggestion="补充问题→机制/实现→结果→边界的推理链，并给出对应源码或测试证据",
            )
        perf_numbers = re.findall(
            r"\d+(?:\.\d+)?\s*(?:ms|毫秒|s|秒|倍|%|QPS|TPS|MB|GB)",
            text,
            flags=re.IGNORECASE,
        )
        condition_markers = (
            "基准", "benchmark", "测试环境", "测试条件", "热缓存", "冷启动",
            "口径", "条件下", "对比", "样本", "多次", "平均", "测量", "实测",
        )
        if perf_numbers and not any(marker.lower() in text.lower() for marker in condition_markers):
            add_gap(
                "missing_measurement_context",
                "深度分析中的性能/资源数据缺少测量条件、口径或基准说明，数据不可比",
                severity="major",
                suggestion="补充测量环境、输入规模、对比对象与口径；无法补充时降为 README 自述或推断",
            )
        if len(source_paths) >= 8 or (
            len(source_paths) >= 5
            and metrics["chars"] > 0
            and len(source_paths) / max(1.0, metrics["chars"] / 1000) > 4
        ):
            add_gap(
                "source_stacking",
                "源码路径/符号密集，可能存在源码堆砌，影响可读性与证据解释",
                severity="major" if len(source_paths) >= 10 else "minor",
                suggestion="只保留支撑结论的关键路径与符号，并解释其作用、调用关系与设计取舍",
            )
        if colloquial_count >= 4 and (len(technical_hits) < 3 or not source_paths):
            add_gap(
                "technical_rigor_loss",
                "深度分析口语化表达过多且技术细节/源码证据不足，可能削弱技术严谨性",
                severity="major",
                mismatch=True,
                suggestion="保留必要术语、源码证据、推理链与数据口径；口语化只作辅助表达，不能替代技术论证",
            )
    elif key == PRODUCT_COMPARISON and not any(
        marker in text for marker in ("对比", "相比", "维度", "vs", "VS", "比较")
    ):
        add_gap(
            "missing_comparison_dimension",
            "产品对比正文缺少明确的对比对象或比较维度表述",
        )
    elif key == HOT_TAKE and not re.search(
        r"(?:发布|宣布|更新|融资|增长|下降|%|亿|万|\d{4}\s*年)", text
    ):
        add_gap(
            "missing_event_signal",
            "行业热点解读正文缺少可核对的事件/数据/时间信号",
        )
    elif key == OPINION_COMMENTARY and not any(
        marker in text for marker in ("我认为", "我的判断", "判断", "观点", "反方", "我倾向")
    ):
        add_gap(
            "missing_judgment",
            "个人观点评论正文缺少明确判断或反方回应",
        )
    elif key == TECHNICAL_EXPLAINER and not any(
        marker in text for marker in ("例如", "比如", "举个例子", "例子", "假设")
    ):
        add_gap(
            "missing_example",
            "技术原理解释正文缺少例子说明",
        )
    elif key == PRODUCT_EXPERIENCE and not any(
        marker in text for marker in ("场景", "体验", "使用", "上手")
    ):
        add_gap(
            "missing_scene",
            "产品体验分享正文缺少具体使用场景描述",
        )
    return {
        "article_type": key,
        "label": meta["display_name"],
        "ok": not warnings,
        "warnings": warnings,
        "fit_gaps": fit_gaps,
        "mismatch": any(bool(gap.get("mismatch")) for gap in fit_gaps),
        "metrics": metrics,
    }

def build_article_type_plan(
    article_type: str | None,
    *,
    source: str = "explicit",
    mode: str = "creative",
    confidence: float = 1.0,
    rationale: str = "",
    alternatives: list[Any] | None = None,
    type_fit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造 article_type_plan（阶段输出 / 上下文 / 快照共用结构）。"""
    resolution = resolve_article_type(article_type)
    canonical = resolution.canonical_key if resolution.known else ""
    if not canonical:
        canonical = infer_article_type(mode)
        source = source if source in ("auto", "default") else "default"
    meta = get_article_type(canonical) or {}
    snapshot = article_type_profile_snapshot(canonical)
    return {
        "article_type": canonical,
        "label": meta.get("display_name", canonical),
        "short_label": meta.get("short_label", meta.get("display_name", canonical)),
        "source": source,
        "confidence": round(float(confidence), 2) if confidence is not None else 1.0,
        "rationale": str(rationale or ""),
        "alternatives": list(alternatives or []),
        "profile_snapshot": snapshot,
        "type_fit": type_fit or {"ok": True, "warnings": []},
        "guidance": render_article_type_guidance(canonical),
        "registry_version": ARTICLE_TYPE_REGISTRY_VERSION,
        "mode": mode,
    }


def article_type_catalog() -> dict[str, Any]:
    """GET /api/v1/article-types 目录数据。"""
    types: list[dict[str, Any]] = []
    for meta in list_article_types():
        key = meta["canonical_key"]
        legacy_keys = [
            alias
            for alias, target in ARTICLE_TYPE_ALIASES.items()
            if target == key and alias != key
        ]
        types.append({
            "key": key,
            "label": meta["display_name"],
            "short_label": meta.get("short_label") or meta["display_name"],
            "description": meta.get("description") or meta.get("writing_goal", ""),
            "target_reader": meta.get("target_reader") or meta.get("target_audience", ""),
            "writing_purpose": meta.get("writing_purpose") or meta.get("writing_goal", ""),
            "technical_depth": meta.get("technical_depth", ""),
            "writing_template": meta.get("writing_template") or DEFAULT_WRITING_TEMPLATE,
            "section_roles": list(meta.get("section_roles") or []),
            "legacy_keys": legacy_keys[:12],
            "is_primary": bool(meta.get("is_primary", not meta.get("is_extension"))),
        })
    return {"types": types, "default_type": PROJECT_RECOMMENDATION}


__all__ = [
    "STYLE_FIELDS",
    "STYLE_FIELD_LABELS",
    "STYLE_FIELD_ENUMS",
    "STYLE_FIELD_ALIASES",
    "normalize_style_value",
    "extract_explicit_style",
    "ARTICLE_TYPE_REGISTRY_VERSION",
    "ALL_RESEARCH_DIMENSIONS",
    "DEFAULT_WRITING_TEMPLATE",
    "PROJECT_RECOMMENDATION",
    "TUTORIAL",
    "DEEP_ANALYSIS",
    "HOT_TAKE",
    "OPINION_COMMENTARY",
    "PRODUCT_EXPERIENCE",
    "TECHNICAL_EXPLAINER",
    "PRODUCT_COMPARISON",
    "MAIN_ARTICLE_TYPES",
    "EXTENSION_ARTICLE_TYPES",
    "ARTICLE_TYPE_KEYS",
    "NARRATIVE_PROJECT_INTRO",
    "NARRATIVE_GITHUB_DEEP_DIVE",
    "NARRATIVE_TECHNICAL_EXPLAINER",
    "NARRATIVE_PRODUCT_COMPARISON",
    "NARRATIVE_INDUSTRY_TREND",
    "NARRATIVE_PERSONAL_OPINION",
    "NARRATIVE_EXECUTION_KEYS",
    "ARTICLE_TYPE_ALIASES",
    "ArticleTypeResolution",
    "normalize_article_type",
    "resolve_article_type",
    "is_known_article_type",
    "get_article_type",
    "list_article_types",
    "article_type_choices",
    "article_type_label",
    "default_style_baseline",
    "article_type_query_values",
    "narrative_type_for_article_type",
    "narrative_aliases_map",
    "writing_template_for_type",
    "article_type_profile_snapshot",
    "allowed_section_roles",
    "section_roles_catalog",
    "role_legacy_map",
    "review_checklist_for",
    "quality_review_profile_for",
    "quality_claim_policy_for",
    "render_quality_review_guidance",
    "PROJECT_EDITORIAL_GUIDANCE",
    "render_project_editorial_guidance",
    "research_dimensions_for_type",
    "research_profile_for_type",
    "research_budget_for_type",
    "FULL_RESEARCH_PROFILE",
    "DOCUMENTATION_FIRST_DEFAULTS",
    "RESEARCH_PROFILES",
    "brief_extensions_for_type",
    "angle_strategy_for_type",
    "render_angle_strategy_guidance",
    "brief_strategy_for_type",
    "outline_strategy_for_type",
    "default_target_words_for_type",
    "target_words_guidance_for_type",
    "render_brief_strategy_guidance",
    "render_outline_strategy_guidance",
    "PROJECT_RECOMMENDATION_TARGET_WORDS",
    "PROJECT_RECOMMENDATION_TARGET_RANGE",
    "CONTENT_GOALS",
    "CONTENT_GOAL_PROJECT_RECOMMENDATION",
    "CONTENT_GOAL_TECHNICAL_ANALYSIS",
    "CONTENT_GOAL_TECHNICAL_AUDIT",
    "CONTENT_GOAL_PROJECT_REVIEW",
    "content_goal_for_type",
    "render_content_goal_guidance",
    "is_project_recommendation_content",
    "infer_article_type",
    "type_fit_warnings",
    "render_article_type_guidance",
    "article_type_content_checks",
    "build_article_type_plan",
    "article_type_catalog",
]
