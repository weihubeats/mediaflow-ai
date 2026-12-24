"""文章类型注册表：定义「写什么、给谁写、按什么结构写、达到什么质量标准」。

职责边界：
- 文章类型只决定写作目标、目标读者、核心内容、推荐结构、必要章节、禁止内容、
  推荐字数与质量评价标准；
- 文章类型不决定表达风格（tone / 作者档案）或平台排版（平台规则）；
- 所有类型定义集中在本模块，Prompt、大纲校验与目录 API 共用同一来源。

第一阶段支持的 7 种文章类型：
project_recommendation / project_introduction / technical_tutorial /
deep_analysis / news_commentary / comparison / summary。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mediaflow.generation.schemas import ArticleType


@dataclass(frozen=True)
class SectionBlueprint:
    """推荐结构中的一个章节蓝图。"""

    role: str
    title: str
    purpose: str


@dataclass(frozen=True)
class ArticleTypeDefinition:
    key: ArticleType
    label: str
    writing_goal: str
    target_reader: str
    core_content: tuple[str, ...]
    recommended_structure: tuple[SectionBlueprint, ...]
    required_sections: tuple[str, ...]
    forbidden_content: tuple[str, ...]
    recommended_words: int
    word_range: tuple[int, int]
    quality_criteria: tuple[str, ...]

    def to_catalog(self) -> dict[str, Any]:
        return {
            "key": self.key.value,
            "label": self.label,
            "description": self.writing_goal,
            "writing_goal": self.writing_goal,
            "target_reader": self.target_reader,
            "core_content": list(self.core_content),
            "recommended_structure": [
                {
                    "role": item.role,
                    "title": item.title,
                    "purpose": item.purpose,
                }
                for item in self.recommended_structure
            ],
            "required_sections": list(self.required_sections),
            "forbidden_content": list(self.forbidden_content),
            "recommended_words": self.recommended_words,
            "word_range": [self.word_range[0], self.word_range[1]],
            "quality_criteria": list(self.quality_criteria),
        }


def _bp(role: str, title: str, purpose: str) -> SectionBlueprint:
    return SectionBlueprint(role=role, title=title, purpose=purpose)


ARTICLE_TYPE_DEFINITIONS: tuple[ArticleTypeDefinition, ...] = (
    ArticleTypeDefinition(
        key=ArticleType.PROJECT_RECOMMENDATION,
        label="项目推荐",
        writing_goal=(
            "帮目标读者判断一个项目是否值得尝试，并给出明确的推荐结论与快速体验路径。"
        ),
        target_reader="正在评估是否采用或尝试该项目的开发者与技术读者",
        core_content=(
            "读者痛点与使用场景",
            "项目定位与解决的现实问题",
            "有证据支持的核心亮点和技术亮点",
            "与现有方案的关键差异及数据对比",
            "可执行的上手与体验步骤",
            "必要的技术原理解释与推荐结论",
            "适用边界与需要注意的局限",
        ),
        recommended_structure=(
            _bp("pain_point", "痛点开场", "用目标读者熟悉的真实场景或问题开场，说明为什么值得继续读"),
            _bp("positioning", "项目定位", "一句话说清项目是什么、为谁做的、与现有方案的区别"),
            _bp("core_highlight", "核心亮点", "列出 2-4 个有证据支持的核心亮点，并说明对读者的价值"),
            _bp("data_comparison", "数据对比", "用素材中的实测或项目方公开数据与现有方案对比，注明口径与来源"),
            _bp("getting_started", "上手步骤", "给出读者能马上执行的安装或体验步骤，只写素材支持的步骤"),
            _bp("technical_explainer", "技术解释", "解释关键实现或技术原理，说明它为什么能带来前面的亮点"),
            _bp("recommendation", "推荐结论", "给出明确的推荐判断、适合人群与注意事项"),
        ),
        required_sections=(
            "pain_point",
            "positioning",
            "core_highlight",
            "getting_started",
            "recommendation",
        ),
        forbidden_content=(
            "把性能口径审计、证据缺口审查或风险清单做成文章主线",
            "按功能清单逐项罗列、没有读者判断",
            "没有证据支撑的「吊打」「颠覆」「最强」式夸大",
            "把项目方 README 声称写成独立实测事实",
            "编造素材中不存在的安装或上手步骤",
        ),
        recommended_words=1500,
        word_range=(1000, 2500),
        quality_criteria=(
            "读者读完后能回答：为什么值得读、解决什么问题、比现有方案好在哪、怎么体验、值不值得尝试",
            "推荐结论明确，且与证据支持的亮点一致",
            "核心亮点、数据和对比均能对应到证据或明确标注为项目方声称",
            "提供可执行的上手或体验路径，而不是只做概念介绍",
            "局限与口径差异有说明，但不抢文章主线",
        ),
    ),
    ArticleTypeDefinition(
        key=ArticleType.PROJECT_INTRODUCTION,
        label="项目介绍",
        writing_goal="系统介绍一个项目是什么、面向谁、能做什么、如何运作以及当前成熟度。",
        target_reader="第一次接触该项目、希望快速建立整体认识的开发者与技术读者",
        core_content=(
            "项目概览与定位",
            "核心功能与能力边界",
            "架构或工作原理",
            "典型使用场景与示例",
            "成熟度、生态与已知局限",
        ),
        recommended_structure=(
            _bp("overview", "项目概览", "用几句话说清项目是什么、解决什么问题"),
            _bp("background", "背景与定位", "说明项目出现的背景、目标用户与同类差异"),
            _bp("core_capability", "核心能力", "介绍主要功能、能力边界与典型能力组合"),
            _bp("architecture", "工作原理与架构", "说明整体架构、关键模块或运行机制"),
            _bp("usage_example", "使用场景与示例", "给出真实使用场景、示例或工作流"),
            _bp("maturity", "成熟度与局限", "说明当前状态、生态支持、限制与适用边界"),
            _bp("summary", "总结", "总结项目定位与适合的人群"),
        ),
        required_sections=("overview", "background", "core_capability", "summary"),
        forbidden_content=(
            "主观推荐式排名或强营销口号",
            "没有证据支撑的功能描述",
            "把 README 宣称写成已验证实现",
            "脱离项目整体定位去深挖无关实现细节",
        ),
        recommended_words=2000,
        word_range=(1200, 3500),
        quality_criteria=(
            "新读者读完后能说清项目是什么、为谁服务",
            "能力介绍与边界同样清楚",
            "架构或工作机制解释准确并区分官方声明与源码证据",
            "使用场景具体，不空泛",
            "成熟度与局限有事实依据",
        ),
    ),
    ArticleTypeDefinition(
        key=ArticleType.TECHNICAL_TUTORIAL,
        label="技术教程",
        writing_goal="带领读者按步骤完成安装、配置、使用或验证，读者可以跟着操作。",
        target_reader="准备动手上手的开发者与技术人员",
        core_content=(
            "目标与前置条件",
            "环境准备与安装配置",
            "核心操作步骤与可运行命令",
            "预期结果与验证方法",
            "常见问题与排错",
        ),
        recommended_structure=(
            _bp("prerequisites", "目标与前置条件", "说明完成教程后能做什么，以及需要的环境、版本和准备"),
            _bp("install_setup", "环境与安装", "给出安装、配置和初始化步骤"),
            _bp("workflow_steps", "核心操作步骤", "按顺序给出可执行操作、命令或代码"),
            _bp("verification", "验证结果", "说明每一步或最终如何验证成功"),
            _bp("troubleshooting", "常见问题与排错", "列出素材中明确的常见失败点与处理方式"),
            _bp("next_steps", "进阶用法与总结", "补充下一步可做的扩展与回顾"),
        ),
        required_sections=("prerequisites", "workflow_steps", "verification"),
        forbidden_content=(
            "跳过关键步骤直接给结论",
            "无法执行或凭空编造的命令与代码",
            "大段与操作无关的背景铺陈",
            "把未经验证的步骤写成已验证流程",
        ),
        recommended_words=2000,
        word_range=(1200, 4000),
        quality_criteria=(
            "读者可以按步骤复现并得到预期结果",
            "命令、配置与代码完整且可执行",
            "每一步都有明确的预期结果或验证方式",
            "排错覆盖关键失败点",
            "不引入素材之外的假设步骤",
        ),
    ),
    ArticleTypeDefinition(
        key=ArticleType.DEEP_ANALYSIS,
        label="深度分析",
        writing_goal="沿源码、架构、机制或数据严谨解释一项技术如何工作、为什么这样设计以及代价与边界。",
        target_reader="具备相关技术基础、希望理解原理与取舍的开发者与技术决策者",
        core_content=(
            "问题与讨论范围",
            "总体架构与模块划分",
            "核心实现、机制与调用链",
            "测试、基准或代码证据验证",
            "设计取舍、代价与局限",
            "有证据支撑的结论与适用边界",
        ),
        recommended_structure=(
            _bp("problem_scope", "问题与范围", "界定分析对象、核心问题与结论适用范围"),
            _bp("architecture_overview", "总体架构", "基于源码或结构证据说明模块划分与协作关系"),
            _bp("implementation_mechanism", "核心机制与实现", "拆解关键模块、类或函数与实现机制，引用源码位置"),
            _bp("evidence_verification", "数据与调用链验证", "用测试、基准或调用链证据检验机制与数据口径"),
            _bp("tradeoffs_limitations", "设计取舍与局限", "分析设计取舍、代价、边界与证据未覆盖之处"),
            _bp("conclusion", "结论与适用边界", "回答核心问题并给出有证据支撑的适用边界"),
        ),
        required_sections=(
            "architecture_overview",
            "implementation_mechanism",
            "tradeoffs_limitations",
            "conclusion",
        ),
        forbidden_content=(
            "只复述 README 或项目方宣传",
            "没有源码或测试证据支撑的架构与实现断言",
            "把项目方声称的性能数字写成独立实测",
            "营销式推荐语或情绪化判断",
            "未说明口径的跨项目性能比较",
        ),
        recommended_words=3000,
        word_range=(1800, 6000),
        quality_criteria=(
            "结论有源码、测试或基准证据支撑，且能追溯到具体位置",
            "机制解释准确，关键调用链或数据口径清楚",
            "明确区分官方声明与独立证据",
            "分析设计取舍、代价与边界，而不是只描述功能",
            "范围界定清楚，结论不与证据强度不匹配",
        ),
    ),
    ArticleTypeDefinition(
        key=ArticleType.NEWS_COMMENTARY,
        label="新闻评论",
        writing_goal="讲清一个近期事件的事实、背景、影响与值得关注的点，并给出有依据的评论判断。",
        target_reader="关注该领域动态、希望快速理解事件意义的从业者",
        core_content=(
            "事件核心事实与时间线",
            "背景与上下文",
            "关键细节核实",
            "影响对象与程度",
            "有依据的观点判断与后续观察点",
        ),
        recommended_structure=(
            _bp("event_facts", "事件要点", "用简洁语言交代发生了什么、涉及谁、关键时间"),
            _bp("timeline", "背景与脉络", "交代事件背景、前因和此前进展"),
            _bp("fact_check", "关键细节核实", "区分已确认事实、项目方说法与待核实信息"),
            _bp("impact", "影响分析", "说明对读者、行业或生态的具体影响"),
            _bp("opinion", "观点与判断", "给出有论据的评论与判断，回应可能的反方观点"),
            _bp("follow_up", "后续关注", "列出接下来值得关注的信号或问题"),
        ),
        required_sections=("event_facts", "timeline", "impact", "opinion"),
        forbidden_content=(
            "把未核实传闻或猜测写成事实",
            "没有来源的情绪化评论与标题党",
            "只有事件复述、没有影响与判断",
            "把评论区观点当官方信息",
        ),
        recommended_words=1500,
        word_range=(1000, 3000),
        quality_criteria=(
            "事实与评论清楚分离",
            "关键事实有来源或明确标注核实状态",
            "影响分析具体到对象和场景",
            "观点有论据并能回应反方",
            "时间线与背景足以让读者理解事件",
        ),
    ),
    ArticleTypeDefinition(
        key=ArticleType.COMPARISON,
        label="产品或技术对比",
        writing_goal="在统一口径下对比多个产品或技术方案，帮助读者根据场景做出选择。",
        target_reader="正在选型的开发者、团队负责人或技术决策者",
        core_content=(
            "对比对象与选型问题",
            "对比维度与评价口径",
            "核心能力、性能、成本与生态差异",
            "各方案适用场景",
            "有条件的选型建议",
        ),
        recommended_structure=(
            _bp("selection_problem", "选型问题与对比对象", "说明为什么比较、比较哪些对象以及前提条件"),
            _bp("comparison_dimensions", "对比维度与评价口径", "定义统一对比维度和数据口径"),
            _bp("capability_comparison", "核心能力对比", "按维度比较核心能力与限制"),
            _bp("data_comparison", "性能、成本与生态对比", "对比性能、成本、生态与维护成本，注明数据来源"),
            _bp("scenario_fit", "各自适用场景", "说明不同方案分别适合什么场景与团队"),
            _bp("selection_advice", "选型建议", "给出有条件的选型结论与验证建议"),
        ),
        required_sections=(
            "comparison_dimensions",
            "capability_comparison",
            "scenario_fit",
            "selection_advice",
        ),
        forbidden_content=(
            "没有统一口径的横向数字对比",
            "只列优缺点而不给适用场景",
            "明显偏袒某一方的结论",
            "编造竞品功能、价格或性能数据",
        ),
        recommended_words=2500,
        word_range=(1500, 5000),
        quality_criteria=(
            "对比维度一致，数据口径与来源清楚",
            "结论对应具体场景与团队条件",
            "各方案优劣都有证据或明确标注出处",
            "能帮助读者做出选择而不是增加信息负担",
            "说明不适用边界与需要自行验证的指标",
        ),
    ),
    ArticleTypeDefinition(
        key=ArticleType.SUMMARY,
        label="信息总结",
        writing_goal="把分散的素材、讨论或更新浓缩成读者可以快速掌握的结构化要点。",
        target_reader="希望快速了解全貌、进展或关键结论的读者",
        core_content=(
            "一句话总览",
            "核心要点与关键事实",
            "变化、差异或影响",
            "待确认问题与参考来源",
        ),
        recommended_structure=(
            _bp("one_line_overview", "一句话总览", "用一两句话给出最核心的结论"),
            _bp("key_points", "核心要点", "列出 3-6 个关键要点，彼此不重复"),
            _bp("key_facts", "关键事实与数据", "列出支撑要点的关键事实、数字与来源"),
            _bp("changes", "变化与影响", "总结相比此前的变化与影响对象"),
            _bp("open_questions", "待确认问题", "列出仍未确认或存在分歧的信息"),
            _bp("sources", "参考来源", "列出素材与证据来源"),
        ),
        required_sections=("one_line_overview", "key_points", "key_facts"),
        forbidden_content=(
            "引入素材之外的新信息或未经核实的推断",
            "过度展开论证导致总结失去可扫读性",
            "遗漏重要分歧或限制条件",
            "把未核实信息混入事实要点",
        ),
        recommended_words=1200,
        word_range=(600, 2500),
        quality_criteria=(
            "覆盖主要信息，要点清晰且不重复",
            "事实、观点与待确认信息分开标注",
            "简明可扫读，重点前置",
            "关键数字和结论可追溯到证据",
            "没有超出素材范围的补充",
        ),
    ),
)

ARTICLE_TYPE_BY_KEY: dict[ArticleType, ArticleTypeDefinition] = {
    definition.key: definition for definition in ARTICLE_TYPE_DEFINITIONS
}

DEFAULT_ARTICLE_TYPE = ArticleType.PROJECT_RECOMMENDATION

_ALIASES: dict[str, ArticleType] = {
    "project_recommendation": ArticleType.PROJECT_RECOMMENDATION,
    "recommendation": ArticleType.PROJECT_RECOMMENDATION,
    "project_introduction": ArticleType.PROJECT_INTRODUCTION,
    "project_intro": ArticleType.PROJECT_INTRODUCTION,
    "technical_tutorial": ArticleType.TECHNICAL_TUTORIAL,
    "tutorial": ArticleType.TECHNICAL_TUTORIAL,
    "howto": ArticleType.TECHNICAL_TUTORIAL,
    "deep_analysis": ArticleType.DEEP_ANALYSIS,
    "technical_deep_dive": ArticleType.DEEP_ANALYSIS,
    "deep_review": ArticleType.DEEP_ANALYSIS,
    "technical": ArticleType.DEEP_ANALYSIS,
    "news_commentary": ArticleType.NEWS_COMMENTARY,
    "news": ArticleType.NEWS_COMMENTARY,
    "news_brief": ArticleType.NEWS_COMMENTARY,
    "comparison": ArticleType.COMPARISON,
    "product_comparison": ArticleType.COMPARISON,
    "summary": ArticleType.SUMMARY,
    "digest": ArticleType.SUMMARY,
    # 中文展示名也允许作为输入
    "项目推荐": ArticleType.PROJECT_RECOMMENDATION,
    "项目介绍": ArticleType.PROJECT_INTRODUCTION,
    "技术教程": ArticleType.TECHNICAL_TUTORIAL,
    "深度分析": ArticleType.DEEP_ANALYSIS,
    "新闻评论": ArticleType.NEWS_COMMENTARY,
    "产品或技术对比": ArticleType.COMPARISON,
    "产品对比": ArticleType.COMPARISON,
    "对比": ArticleType.COMPARISON,
    "信息总结": ArticleType.SUMMARY,
}


def definition_for(article_type: ArticleType | str) -> ArticleTypeDefinition:
    if isinstance(article_type, ArticleType):
        return ARTICLE_TYPE_BY_KEY[article_type]
    resolved = resolve_article_type(article_type)
    return ARTICLE_TYPE_BY_KEY[resolved]


def normalize_article_type(value: str | None) -> ArticleType:
    """空值回退默认类型；未知值保持显式报错语义时用 resolve_article_type。"""
    text = (value or "").strip().lower()
    if not text:
        return DEFAULT_ARTICLE_TYPE
    if text in _ALIASES:
        return _ALIASES[text]
    raise ValueError(f"未知文章类型: {value}")


def resolve_article_type(value: str | None) -> ArticleType:
    try:
        return normalize_article_type(value)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc


def normalize_article_type_label(value: str | None) -> str:
    """文章管理/发布使用字符串 article_type：已知类型/别名归一化，未知值保留原值。"""
    text = (value or "").strip().lower()
    if not text:
        return ""
    if text in _ALIASES:
        return _ALIASES[text].value
    return text[:32]


def article_type_catalog() -> list[dict[str, Any]]:
    return [definition.to_catalog() for definition in ARTICLE_TYPE_DEFINITIONS]


def default_words_for(article_type: ArticleType | str) -> int:
    return definition_for(article_type).recommended_words


def render_article_type_guidance(
    article_type: ArticleType | str, *, word_policy: Any | None = None
) -> str:
    """类型指引；字数只在显式启用字数策略时给出，自由写作模式不传递固定字数。"""
    definition = definition_for(article_type)
    lines = [
        f"文章类型：{definition.label}（{definition.key.value}）",
        f"写作目标：{definition.writing_goal}",
        f"目标读者：{definition.target_reader}",
        "核心内容：" + "；".join(definition.core_content),
        "推荐结构：",
    ]
    for index, item in enumerate(definition.recommended_structure, start=1):
        lines.append(f"{index}. {item.role}｜{item.title}：{item.purpose}")
    lines.append(
        "必要章节："
        + "、".join(
            f"{role}（{_role_label(definition, role)}）" for role in definition.required_sections
        )
    )
    lines.append("禁止内容：" + "；".join(definition.forbidden_content))
    if word_policy is not None and getattr(word_policy, "enforced", False):
        lines.append(
            f"推荐字数：{definition.recommended_words}（建议范围 "
            f"{definition.word_range[0]}-{definition.word_range[1]} 字）"
        )
    elif word_policy is None:
        lines.append(
            f"推荐字数：{definition.recommended_words}（建议范围 "
            f"{definition.word_range[0]}-{definition.word_range[1]} 字）"
        )
    else:
        lines.append("篇幅：不限字数，按内容需要自然决定，不要为凑字数扩写或删减内容。")
    lines.append("质量评价标准：")
    for item in definition.quality_criteria:
        lines.append(f"- {item}")
    return "\n".join(lines)


def recommended_structure_text(article_type: ArticleType | str) -> str:
    definition = definition_for(article_type)
    return "\n".join(
        f"{index}. {item.role}（{item.title}）：{item.purpose}"
        for index, item in enumerate(definition.recommended_structure, start=1)
    )


def required_sections_text(article_type: ArticleType | str) -> str:
    definition = definition_for(article_type)
    return "、".join(
        f"{role}（{_role_label(definition, role)}）"
        for role in definition.required_sections
    )


def _role_label(definition: ArticleTypeDefinition, role: str) -> str:
    for item in definition.recommended_structure:
        if item.role == role:
            return item.title
    return role


def role_label(article_type: ArticleType | str, role: str) -> str:
    return _role_label(definition_for(article_type), role)
