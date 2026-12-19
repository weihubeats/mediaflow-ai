"""动态文章叙述规划（Narrative Plan）。

不同文章类型不应套用同一个「开头 → 论证 → opinion 总结」模板。本模块提供：
- 六种叙述类型的别名解析与确定性选择（可由 article_type、mode、用户要求推断）；
- 每种类型的叙述流向、开头/结尾策略、关注技术细节、论证与观点形成方式；
- 按大纲章节职责生成可选的章节叙述动作（只是建议，不强制每章固定结构）；
- 渲染给 Angle/EditorialBrief/Outline/Writing/Quality 各阶段的 Prompt 指引。

全部为确定性规则，不依赖模型；输出不包含事实或数字，不改变事实审查口径。
"""

from __future__ import annotations

from typing import Any

NARRATIVE_PROJECT_INTRO = "project_intro"
NARRATIVE_GITHUB_DEEP_DIVE = "github_deep_dive"
NARRATIVE_TECHNICAL_EXPLAINER = "technical_explainer"
NARRATIVE_PRODUCT_COMPARISON = "product_comparison"
NARRATIVE_INDUSTRY_TREND = "industry_trend"
NARRATIVE_PERSONAL_OPINION = "personal_opinion"

NARRATIVE_TYPES: tuple[str, ...] = (
    NARRATIVE_PROJECT_INTRO,
    NARRATIVE_GITHUB_DEEP_DIVE,
    NARRATIVE_TECHNICAL_EXPLAINER,
    NARRATIVE_PRODUCT_COMPARISON,
    NARRATIVE_INDUSTRY_TREND,
    NARRATIVE_PERSONAL_OPINION,
)

NARRATIVE_LABELS: dict[str, str] = {
    NARRATIVE_PROJECT_INTRO: "技术项目介绍",
    NARRATIVE_GITHUB_DEEP_DIVE: "GitHub 开源项目深度分析",
    NARRATIVE_TECHNICAL_EXPLAINER: "技术原理解释",
    NARRATIVE_PRODUCT_COMPARISON: "产品和竞品对比",
    NARRATIVE_INDUSTRY_TREND: "行业趋势分析",
    NARRATIVE_PERSONAL_OPINION: "个人观点文章",
}

NARRATIVE_SHORT_LABELS: dict[str, str] = {
    NARRATIVE_PROJECT_INTRO: "项目介绍",
    NARRATIVE_GITHUB_DEEP_DIVE: "开源项目深挖",
    NARRATIVE_TECHNICAL_EXPLAINER: "原理拆解",
    NARRATIVE_PRODUCT_COMPARISON: "产品对比",
    NARRATIVE_INDUSTRY_TREND: "趋势观察",
    NARRATIVE_PERSONAL_OPINION: "个人观点",
}

# article_type（含前端历史取值）与常见中英文名称 → 六种叙述类型
NARRATIVE_ALIASES: dict[str, str] = {
    "project_intro": NARRATIVE_PROJECT_INTRO,
    "project-introduction": NARRATIVE_PROJECT_INTRO,
    "project": NARRATIVE_PROJECT_INTRO,
    "intro": NARRATIVE_PROJECT_INTRO,
    "overview": NARRATIVE_PROJECT_INTRO,
    "项目介绍": NARRATIVE_PROJECT_INTRO,
    "技术项目介绍": NARRATIVE_PROJECT_INTRO,
    "产品介绍": NARRATIVE_PROJECT_INTRO,
    "github_deep_dive": NARRATIVE_GITHUB_DEEP_DIVE,
    "github-deep-dive": NARRATIVE_GITHUB_DEEP_DIVE,
    "github_analysis": NARRATIVE_GITHUB_DEEP_DIVE,
    "deep_dive": NARRATIVE_GITHUB_DEEP_DIVE,
    "deep_dive_analysis": NARRATIVE_GITHUB_DEEP_DIVE,
    "tech_analysis": NARRATIVE_GITHUB_DEEP_DIVE,
    "technical": NARRATIVE_GITHUB_DEEP_DIVE,
    "technical_analysis": NARRATIVE_GITHUB_DEEP_DIVE,
    "deep_review": NARRATIVE_GITHUB_DEEP_DIVE,
    "github 开源项目深度分析": NARRATIVE_GITHUB_DEEP_DIVE,
    "github开源项目深度分析": NARRATIVE_GITHUB_DEEP_DIVE,
    "技术深度分析": NARRATIVE_GITHUB_DEEP_DIVE,
    "开源项目深度分析": NARRATIVE_GITHUB_DEEP_DIVE,
    "technical_explainer": NARRATIVE_TECHNICAL_EXPLAINER,
    "technical-explainer": NARRATIVE_TECHNICAL_EXPLAINER,
    "explainer": NARRATIVE_TECHNICAL_EXPLAINER,
    "tutorial": NARRATIVE_TECHNICAL_EXPLAINER,
    "how_it_works": NARRATIVE_TECHNICAL_EXPLAINER,
    "技术原理解释": NARRATIVE_TECHNICAL_EXPLAINER,
    "技术原理": NARRATIVE_TECHNICAL_EXPLAINER,
    "原理解释": NARRATIVE_TECHNICAL_EXPLAINER,
    "product_comparison": NARRATIVE_PRODUCT_COMPARISON,
    "product-comparison": NARRATIVE_PRODUCT_COMPARISON,
    "comparison": NARRATIVE_PRODUCT_COMPARISON,
    "compare": NARRATIVE_PRODUCT_COMPARISON,
    "versus": NARRATIVE_PRODUCT_COMPARISON,
    "vs": NARRATIVE_PRODUCT_COMPARISON,
    "产品和竞品对比": NARRATIVE_PRODUCT_COMPARISON,
    "产品对比": NARRATIVE_PRODUCT_COMPARISON,
    "竞品对比": NARRATIVE_PRODUCT_COMPARISON,
    "选型对比": NARRATIVE_PRODUCT_COMPARISON,
    "industry_trend": NARRATIVE_INDUSTRY_TREND,
    "industry-trend": NARRATIVE_INDUSTRY_TREND,
    "trend": NARRATIVE_INDUSTRY_TREND,
    "trend_analysis": NARRATIVE_INDUSTRY_TREND,
    "industry": NARRATIVE_INDUSTRY_TREND,
    "news_brief": NARRATIVE_INDUSTRY_TREND,
    "news": NARRATIVE_INDUSTRY_TREND,
    "行业趋势分析": NARRATIVE_INDUSTRY_TREND,
    "行业趋势": NARRATIVE_INDUSTRY_TREND,
    "趋势分析": NARRATIVE_INDUSTRY_TREND,
    "personal_opinion": NARRATIVE_PERSONAL_OPINION,
    "personal-opinion": NARRATIVE_PERSONAL_OPINION,
    "opinion": NARRATIVE_PERSONAL_OPINION,
    "personal": NARRATIVE_PERSONAL_OPINION,
    "commentary": NARRATIVE_PERSONAL_OPINION,
    "story": NARRATIVE_PERSONAL_OPINION,
    "个人观点文章": NARRATIVE_PERSONAL_OPINION,
    "个人观点": NARRATIVE_PERSONAL_OPINION,
    "观点文章": NARRATIVE_PERSONAL_OPINION,
    "观点评论": NARRATIVE_PERSONAL_OPINION,
}

# 每种叙述类型的差异化策略。structure_flow 是可选叙述流向，不是强制章节模板。
_PROFILES: dict[str, dict[str, Any]] = {
    NARRATIVE_PROJECT_INTRO: {
        "reader_goal": "让读者快速判断这个项目是什么、解决什么问题、核心能力是否有证据、是否值得进一步了解或采用。",
        "structure_flow": [
            "用具体问题、使用场景或一句克制定位切入（不必先铺陈行业背景）",
            "交代项目核心能力与可核对事实",
            "说明关键设计取舍、使用成本与局限",
            "给出适合与不适合的人群，以及采用前要验证的条件",
        ],
        "opening_strategies": [
            "从读者正在面对的具体问题切入",
            "直接说明项目定位与它不解决的问题",
            "用一个可核对的差异点或约束条件切入",
        ],
        "closing_strategies": [
            "给出谁适合、谁不适合的明确边界",
            "列出采用前需要验证的条件",
            "保留一个仍待确认的问题，不强行升华",
        ],
        "argument_strategy": (
            "先给可观察事实和场景，再给出克制判断；不要求每章都从背景讲起或完成完整论证链，"
            "也不要求每章都写 opinion 总结。"
        ),
        "opinion_policy": (
            "在适用人群、取舍和边界处给出作者判断；只有确实形成独立判断时才使用 "
            ":::opinion 或明确判断句，不强制每章出现。"
        ),
        "technical_focus": ["核心能力与输入输出", "关键数字及其口径", "部署/接入前提", "维护成本与限制"],
        "content_priorities": ["项目定位", "关键能力证据", "适用边界", "采用前验证清单"],
        "avoid": ["按 README 功能清单逐项翻译", "每章都先背景后总结", "为显得专业堆砌内部实现细节"],
        "style_adaptation": "表达可以简洁、面向决策；不要把所有文章都写成作者个人评论，个人判断集中在取舍与边界处。",
    },
    NARRATIVE_GITHUB_DEEP_DIVE: {
        "reader_goal": "让读者看懂项目的关键设计、源码实现和证据链，理解架构取舍、性能数据可信度与适用边界。",
        "structure_flow": [
            "从项目要解决的问题或一个关键设计选择切入",
            "沿模块/调用链/关键实现拆解机制，并绑定源码路径与证据",
            "对照性能/测试数据与设计代价，区分事实、推断与项目自述",
            "收束到适用边界、风险与作者独立判断",
        ],
        "opening_strategies": [
            "从关键设计选择或实现约束切入",
            "从一个可核对的性能/测试数据及其测量口径切入",
            "从一个容易被 README 掩盖的实现问题切入",
        ],
        "closing_strategies": [
            "给出架构/实现的适用边界与不适用场景",
            "指出最值得继续验证的源码或测试证据",
            "区分已经确认的能力与仍待验证的假设",
        ],
        "argument_strategy": (
            "结论尽量绑定文件路径、函数/类、调用链或测试数据；先证据后推断再判断，"
            "不把模块拆分或 README 声称直接推导成性能/架构优势。"
        ),
        "opinion_policy": (
            "作者判断可以出现，但必须与源码事实分开：:::opinion 或明确判断句用于评价取舍、"
            "风险与适用性，不强制每章出现。"
        ),
        "technical_focus": [
            "源码路径与关键符号", "模块边界与调用链", "实现细节与配置",
            "基准/测试原始数据与测量条件", "设计取舍与失败模式",
        ],
        "content_priorities": ["问题与设计选择", "关键实现证据", "性能/测试可信度", "边界与独立判断"],
        "avoid": ["只复述 README 功能", "未看源码就推断性能提升", "每节结尾固定写总结或 opinion 块"],
        "style_adaptation": (
            "允许作者风格在证据密度、术语深度和判断语气上更强；"
            "不同文章类型可调整技术展开比例，但不要牺牲源码证据。"
        ),
    },
    NARRATIVE_TECHNICAL_EXPLAINER: {
        "reader_goal": "让读者理解一个技术概念/机制为什么存在、如何运作、在什么条件下失效，并能用一个例子复述。",
        "structure_flow": [
            "从一个问题、常见误解或最小场景引出概念",
            "解释核心机制与关键步骤（必要时画流程或给伪代码）",
            "用具体例子走通输入、状态变化与输出",
            "指出边界条件、常见误区与和相邻概念的区别",
        ],
        "opening_strategies": [
            "从常见误解或一个反直觉问题切入",
            "从一个最小可运行的例子切入",
            "从机制要解决的核心矛盾切入",
        ],
        "closing_strategies": [
            "总结判断原则或检查清单",
            "给出一组边界条件与失效场景",
            "留下一个可继续验证的问题",
        ],
        "argument_strategy": "以定义、机制、例子和边界递进为主；可以不做项目评价；不要求每章都表达作者立场或写 opinion 块。",
        "opinion_policy": "观点服务于解释：只有当作者对机制取舍或常见误区有独立判断时才明确表达，不强制每章固定 opinion 总结。",
        "technical_focus": ["概念边界与术语", "机制步骤与状态变化", "最小示例/代码片段", "失效条件与反例"],
        "content_priorities": ["概念定义", "机制流程", "具体例子", "边界与误区"],
        "avoid": ["写成产品广告", "堆叠术语不解释", "把项目实现当成通用原理"],
        "style_adaptation": "作者风格主要影响解释顺序、举例密度和术语深度；不要为了个人风格扭曲概念或加入无依据的评价。",
    },
    NARRATIVE_PRODUCT_COMPARISON: {
        "reader_goal": "让读者按明确维度理解多个产品或方案的差异、代价与适用条件，并知道如何做选择。",
        "structure_flow": [
            "先明确比较对象、版本/场景和比较维度",
            "按维度给出双方可核对事实与限制",
            "并列分析差异背后的取舍与成本",
            "给出选择条件、反例和不适用场景",
        ],
        "opening_strategies": [
            "从一个真实选型决策切入",
            "先给出比较维度与前提",
            "从一个双方差异最大的维度切入",
        ],
        "closing_strategies": [
            "按场景给出选择建议与前置条件",
            "列出会改变选择的变量",
            "指出双方共同的局限或待验证点",
        ],
        "argument_strategy": "围绕比较维度组织事实，先并列后判断；避免在证据不一致时下绝对结论，比较对象和测量口径必须清楚。",
        "opinion_policy": "允许作者给出明确选型判断，但需说明依据与适用场景；opinion 不必每章出现，不得把偏好写成产品事实。",
        "technical_focus": ["比较维度与权重", "版本/配置/测量口径", "能力差异与限制", "迁移/使用成本", "适用与反例场景"],
        "content_priorities": ["比较前提", "多维度事实", "取舍与成本", "选择条件"],
        "avoid": ["无维度罗列功能", "用营销形容词替代证据", "只捧一方或稻草人对比"],
        "style_adaptation": (
            "作者风格可以体现在维度选择、判断力度和结论表达上；"
            "不同文章类型允许更克制或更直接，但比较口径必须统一。"
        ),
    },
    NARRATIVE_INDUSTRY_TREND: {
        "reader_goal": "让读者区分趋势信号、驱动因素、不确定性与真正值得跟踪的指标，而不是只看热闹。",
        "structure_flow": [
            "从可验证的变化/数据/事件信号切入",
            "解释驱动因素、参与者与技术条件",
            "给出不同情景、反例与不确定性",
            "列出接下来值得观察的指标与判断节点",
        ],
        "opening_strategies": [
            "从一个具体变化或数据信号切入",
            "从一个常见趋势判断的反例切入",
            "从一条时间线或关键事件切入",
        ],
        "closing_strategies": [
            "列出未来可验证的观察指标",
            "给出不同情景下的判断条件",
            "指出当前证据最薄弱的环节",
        ],
        "argument_strategy": (
            "把事实信号、因果解释和情景推断分开；趋势判断必须有证据和时间维度，"
            "不能把相关性或单点事件写成必然趋势。"
        ),
        "opinion_policy": "允许作者提出趋势判断和怀疑，但必须标注为判断/推断并说明反方或不确定性；不强制每章写 opinion。",
        "technical_focus": ["时间线与信号", "驱动因素与约束", "案例/数据口径", "反例与不确定性", "可观察指标"],
        "content_priorities": ["趋势信号", "驱动因素", "情景与反例", "观察指标"],
        "avoid": ["用单个案例推导全行业", "宏大叙事无数据", "把预测写成已发生事实"],
        "style_adaptation": (
            "作者风格影响叙事视角、判断力度和案例选择；不同文章类型可调整宏观/微观比例，"
            "但必须保持证据与推断分层。"
        ),
    },
    NARRATIVE_PERSONAL_OPINION: {
        "reader_goal": "让读者清楚作者的独立判断、判断依据、反方观点以及什么情况下会改变看法。",
        "structure_flow": [
            "直接亮出核心判断或一个具体观察（不必先写背景）",
            "交代判断依据、个人推理过程与证据边界",
            "正面回应反方或竞争性解释",
            "说明判断的适用边界与什么新证据会改变看法",
        ],
        "opening_strategies": [
            "直接给出一个有边界的判断句",
            "从一个具体观察或反常识现象切入",
            "从一个被忽略的代价或前提切入",
        ],
        "closing_strategies": [
            "说明什么条件下会改变判断",
            "给出读者可以自行验证的检查项",
            "收束到一个具体判断，不写空洞号召",
        ],
        "argument_strategy": (
            "观点是文章核心，但必须写出推理链：依据哪些事实、跳过了什么假设、反方为什么可能成立；"
            "个人判断与事实分开标注。"
        ),
        "opinion_policy": (
            "独立观点优先，可用第一人称与 :::opinion，但不得虚构个人经历；"
            "观点不得包装成无证据事实，证据不足时明确标注推断/待验证。"
        ),
        "technical_focus": ["作者关注的关键变量", "支持判断的事实", "反方论据", "判断边界与可验证条件"],
        "content_priorities": ["清晰论点", "推理依据", "反方回应", "边界与改变条件"],
        "avoid": ["每段都强硬断言", "用个人感受替代证据", "把观点写成项目介绍"],
        "style_adaptation": (
            "个人观点文章可以更充分地展开作者语气、第一人称和判断方式；"
            "同一作者的其他文章类型仍可更克制，不被这一篇的语气绑死。"
        ),
    },
}

_ROLE_SECTION_HINTS: dict[str, dict[str, str]] = {
    NARRATIVE_PROJECT_INTRO: {
        "background": "提出读者问题或直接定位项目，不必铺陈完整背景",
        "principle": "解释核心能力如何工作，只讲读者决策需要理解的部分",
        "implementation": "交代关键实现或接入前提，避免堆叠内部细节",
        "comparison": "说明与替代方案/传统做法的差异和代价",
        "evaluation": "给出适用人群、采用成本与边界判断",
        "conclusion": "给出采用前检查项或明确适用判断",
    },
    NARRATIVE_GITHUB_DEEP_DIVE: {
        "background": "给出项目问题、设计约束或一个关键实现选择，不写泛泛背景",
        "principle": "拆解模块边界、调用链或核心机制，并绑定源码证据",
        "implementation": "聚焦关键文件/函数/配置与实现取舍，引用真实路径",
        "comparison": "对照其他方案或项目自述，区分源码事实与 README 声称",
        "evaluation": "评估性能/测试数据可信度、代价、风险与适用边界",
        "conclusion": "收束源码证据支持的判断与仍待验证的假设",
    },
    NARRATIVE_TECHNICAL_EXPLAINER: {
        "background": "界定概念或指出常见误解，避免先写冗长行业背景",
        "principle": "按步骤解释机制、输入输出与状态变化",
        "implementation": "给出最小例子、伪代码或真实代码片段帮助理解",
        "comparison": "区分相邻概念/方案，说明适用条件",
        "evaluation": "说明失效条件、边界与常见误区",
        "conclusion": "给出判断原则或简短检查清单",
    },
    NARRATIVE_PRODUCT_COMPARISON: {
        "background": "明确比较对象、版本/场景和选择问题",
        "principle": "解释差异背后的设计或能力来源",
        "implementation": "按配置/使用流程给出可核对的实现或操作差异",
        "comparison": "按统一维度并列事实、代价与限制，避免稻草人",
        "evaluation": "给出不同场景下的选择条件与反例",
        "conclusion": "收束为选型建议与前置验证项",
    },
    NARRATIVE_INDUSTRY_TREND: {
        "background": "给出可验证的趋势信号、时间线或关键事件",
        "principle": "解释驱动因素与技术/产业条件，区分事实与推断",
        "implementation": "用具体案例/数据说明趋势如何落地或被限制",
        "comparison": "对照不同情景、地区/参与者或反例",
        "evaluation": "评估趋势的确定性、反方观点与观察指标",
        "conclusion": "列出接下来值得跟踪的指标与判断条件",
    },
    NARRATIVE_PERSONAL_OPINION: {
        "background": "直接亮出判断或具体观察，不写空泛背景",
        "principle": "展开判断依据与推理链，区分事实、推断和观点",
        "implementation": "用具体事实/机制/案例支撑论点与判断依据，避免只喊口号",
        "comparison": "正面回应反方或竞争性解释",
        "evaluation": "说明判断边界、适用条件、反方观点与什么会改变观点",
        "conclusion": "收束到明确判断或可验证条件，不写空洞号召",
    },
}
_DEFAULT_ROLE_HINT = "按本章研究问题选择最有效的叙述方式，不必每章都从背景开始或以总结结尾"


def normalize_narrative_type(value: str | None) -> str:
    """把 article_type / 中文名称 / 别名归一化为六种叙述类型之一；未知返回空。"""
    raw_key = str(value or "").strip().lower()
    if raw_key in NARRATIVE_ALIASES:
        return NARRATIVE_ALIASES[raw_key]
    key = raw_key.replace(" ", "_")
    if key in NARRATIVE_ALIASES:
        return NARRATIVE_ALIASES[key]
    # 允许 "product-comparison" 等连字符形式
    key_dash = key.replace("_", "-")
    if key_dash in NARRATIVE_ALIASES:
        return NARRATIVE_ALIASES[key_dash]
    return ""


def resolve_narrative_type(
    *,
    article_type: str = "",
    mode: str = "creative",
    instruction: str = "",
    material_text: str = "",
    has_github: bool = False,
    source_type: str = "",
) -> str:
    """确定性选择叙述类型。

    优先级：显式 article_type 别名 > 用户要求中的类型关键词 > mode/素材来源。
    article_type 为空白时，GitHub 素材/technical 模式默认走开源项目深度分析；
    creative 默认走技术项目介绍；summary 默认走技术原理解释。
    """
    explicit = normalize_narrative_type(article_type)
    if explicit:
        return explicit

    # 文章类型首先由显式配置与用户要求决定；素材文本只用于识别 GitHub/开源项目信号，
    # 避免素材中偶然出现的「对比」「趋势」等词把普通介绍误判为其他文章类型。
    text = (instruction or "").lower()
    material_lower = str(material_text or "")[:2000].lower()
    # 先匹配更具体的类型，避免「项目介绍 + 观点」被较弱的观点词提前截获
    keyword_rules: tuple[tuple[str, tuple[str, ...]], ...] = (
        (NARRATIVE_PRODUCT_COMPARISON, ("竞品", "对比", "比较", "选型", "versus", " vs ", "compare")),
        (NARRATIVE_INDUSTRY_TREND, ("行业趋势", "趋势", "未来几年", "行业观察", "trend", "industry")),
        (NARRATIVE_PERSONAL_OPINION, ("个人观点", "观点文章", "评论", "opinion", "我的看法", "我认为")),
        (NARRATIVE_GITHUB_DEEP_DIVE, ("源码", "架构", "深度分析", "deep dive", "github", "技术解析")),
        (NARRATIVE_TECHNICAL_EXPLAINER, ("原理", "机制", "如何工作", "explainer", "tutorial", "教程")),
        (NARRATIVE_PROJECT_INTRO, ("项目介绍", "介绍这个项目", "工具介绍", "产品介绍", "overview", "introduction")),
    )
    for narrative_type, keywords in keyword_rules:
        if any(keyword in text for keyword in keywords):
            return narrative_type

    if (
        has_github
        or (source_type or "").lower() in ("github", "github_repo", "github_repository")
        or "github" in material_lower
        or ("开源项目" in material_lower and mode == "technical")
    ):
        return NARRATIVE_GITHUB_DEEP_DIVE
    normalized_mode = (mode or "creative").strip().lower()
    if normalized_mode == "technical":
        return NARRATIVE_GITHUB_DEEP_DIVE
    if normalized_mode == "faithful":
        return NARRATIVE_PROJECT_INTRO
    if normalized_mode == "summary":
        return NARRATIVE_TECHNICAL_EXPLAINER
    return NARRATIVE_PROJECT_INTRO


def _section_strategy(
    narrative_type: str,
    section: dict[str, Any],
    index: int,
    total: int,
) -> dict[str, Any]:
    role = str(section.get("section_role") or section.get("role") or "").strip().lower()
    if not role:
        if index == 1:
            role = "background"
        elif index == total:
            role = "conclusion"
        else:
            role = "implementation"
    profile = _PROFILES[narrative_type]
    role_map = _ROLE_SECTION_HINTS.get(narrative_type) or {}
    function = role_map.get(role) or _DEFAULT_ROLE_HINT
    # 每章给两个可选动作，强调按需选择；不强制开头-论证-opinion 总结全套
    optional_modes = {
        NARRATIVE_PROJECT_INTRO: ["问题/定位切入", "能力与证据", "取舍或适用判断"],
        NARRATIVE_GITHUB_DEEP_DIVE: ["问题或设计选择", "源码证据链", "取舍/风险判断"],
        NARRATIVE_TECHNICAL_EXPLAINER: ["概念/问题", "机制步骤", "例子/边界"],
        NARRATIVE_PRODUCT_COMPARISON: ["比较前提", "维度事实", "选择条件"],
        NARRATIVE_INDUSTRY_TREND: ["信号/事件", "驱动/机制", "情景/观察指标"],
        NARRATIVE_PERSONAL_OPINION: ["明确判断", "推理与依据", "反方/边界"],
    }[narrative_type]
    return {
        "section_id": str(section.get("section_id") or f"section-{index}"),
        "title": str(section.get("title") or ""),
        "section_index": index,
        "section_role": role,
        "function": function,
        "optional_modes": optional_modes,
        "focus": list(profile["technical_focus"][:3]),
        "must_not_force": "本章不强制使用固定的开头→论证→opinion 总结结构；按本章职责与现有信息选择最有效的推进方式",
        "opinion_rule": profile["opinion_policy"],
    }


def build_narrative_plan(
    narrative_type: str | None,
    *,
    sections: list[dict[str, Any]] | None = None,
    brief: dict | Any | None = None,
    author_brand: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构建可注入各阶段的叙述规划；sections 可为空（规划阶段）。"""
    resolved = normalize_narrative_type(narrative_type) or NARRATIVE_PROJECT_INTRO
    profile = _PROFILES[resolved]
    normalized_sections = [s for s in (sections or []) if isinstance(s, dict)]
    section_strategies = [
        _section_strategy(resolved, section, index, len(normalized_sections))
        for index, section in enumerate(normalized_sections, start=1)
    ]
    return {
        "narrative_type": resolved,
        "label": NARRATIVE_LABELS[resolved],
        "short_label": NARRATIVE_SHORT_LABELS[resolved],
        "reader_goal": profile["reader_goal"],
        "structure_flow": list(profile["structure_flow"]),
        "opening_strategies": list(profile["opening_strategies"]),
        "closing_strategies": list(profile["closing_strategies"]),
        "argument_strategy": profile["argument_strategy"],
        "opinion_policy": profile["opinion_policy"],
        "technical_focus": list(profile["technical_focus"]),
        "content_priorities": list(profile["content_priorities"]),
        "avoid": list(profile["avoid"]),
        "style_adaptation": profile["style_adaptation"],
        "section_narratives": section_strategies,
        "fixed_section_template": False,
        "author_brand_present": bool(author_brand),
    }


def render_narrative_guidance(
    plan: dict[str, Any] | None,
    *,
    section_id: str | None = None,
) -> str:
    """把叙述规划渲染成 Prompt 文本；强调不同文章类型使用不同叙述方式。"""
    if not isinstance(plan, dict) or not plan.get("narrative_type"):
        return ""
    label = str(plan.get("label") or "")
    ntype = str(plan.get("narrative_type") or "")
    lines = [
        f"【文章叙述类型】{label}（{ntype}）",
        f"【读者目标】{plan.get('reader_goal', '')}",
        "【整体叙述流向（可按内容取舍，不是固定章节模板）】",
    ]
    lines.extend(f"- {item}" for item in (plan.get("structure_flow") or []))
    lines.extend([
        "【开头可选策略】" + "；".join(str(x) for x in (plan.get("opening_strategies") or [])),
        "【结尾可选策略】" + "；".join(str(x) for x in (plan.get("closing_strategies") or [])),
        "【论证方式】" + str(plan.get("argument_strategy") or ""),
        "【观点表达】" + str(plan.get("opinion_policy") or ""),
        "【关注的技术细节】" + "；".join(str(x) for x in (plan.get("technical_focus") or [])),
        "【本类型避免】" + "；".join(str(x) for x in (plan.get("avoid") or [])),
        "【作者风格适配】" + str(plan.get("style_adaptation") or ""),
        (
            "【章节结构自由度】不强制每一章都使用固定的「开头 → 论证 → opinion 总结」结构；"
            "不要为了格式在每章末尾写总结、升华或 :::opinion 块。作者独立判断只在确实形成判断时出现，"
            "并明确标注为观点/推断，不能包装成无证据事实。"
        ),
    ])
    if section_id:
        for item in plan.get("section_narratives") or []:
            if str(item.get("section_id")) == str(section_id):
                lines.extend([
                    f"【本章建议（{item.get('title') or section_id}）】{item.get('function', '')}",
                    "可选动作：" + " / ".join(str(x) for x in (item.get("optional_modes") or []))
                    + "（按需选 1-2 种，不必全用）",
                    "本章约束：" + str(item.get("must_not_force") or ""),
                    "本章观点规则：" + str(item.get("opinion_rule") or ""),
                ])
                break
    return "\n".join(line for line in lines if line.strip())


__all__ = [
    "NARRATIVE_TYPES",
    "NARRATIVE_LABELS",
    "NARRATIVE_SHORT_LABELS",
    "NARRATIVE_PROJECT_INTRO",
    "NARRATIVE_GITHUB_DEEP_DIVE",
    "NARRATIVE_TECHNICAL_EXPLAINER",
    "NARRATIVE_PRODUCT_COMPARISON",
    "NARRATIVE_INDUSTRY_TREND",
    "NARRATIVE_PERSONAL_OPINION",
    "normalize_narrative_type",
    "resolve_narrative_type",
    "build_narrative_plan",
    "render_narrative_guidance",
]
