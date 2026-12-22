"""按文章类型决定研究深度、研究任务与源码模块预算。

设计约束：
- 研究维度仍复用现有 ``ARTICLE_TYPE_RESEARCH_AREAS`` 的 key，避免破坏既有研究与大纲链路；
- 研究任务比「维度标签」更具体：不同文章类型提出不同问题、证据策略与模块预算；
- 不强制所有文章采集相同数量的源码文件：推荐/新闻/总结少而精，深度分析按需扩大；
- 明确区分官方声明（documentation）、源码事实（source）、测试事实与作者推断（mixed）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 按文章类型定义研究维度：(key, 中文标签, 该维度要回答的问题)
ARTICLE_TYPE_RESEARCH_AREAS: dict[str, list[tuple[str, str, str]]] = {
    "project_recommendation": [
        ("positioning", "项目定位", "项目是什么、面向谁、与替代方案的区别；官方定位必须标注为项目方说法"),
        ("pain_points", "解决痛点", "解决什么真实问题；区分源码/测试证据与官方声称"),
        ("core_highlights", "核心亮点", "有证据支持的核心功能、技术亮点与读者价值"),
        (
            "comparison_data",
            "对比与性能数据",
            "与现有方案的对比数据或性能亮点；官方 benchmark 标为项目方声称，基准代码属基准证据",
        ),
        ("getting_started", "安装与上手", "如何安装、启动、快速体验；官方步骤需标注为项目方说明"),
        ("limitations", "限制与边界", "证据中明确写出的限制、预览状态或未完成项，不要臆测"),
    ],
    "project_introduction": [
        ("overview", "项目概览", "项目一句话定位、面向人群与核心用途"),
        ("background", "背景与定位", "项目出现的背景、目标用户与同类差异"),
        ("core_capabilities", "核心能力", "主要功能、能力边界与典型能力组合"),
        ("architecture", "架构与工作原理", "模块划分、关键组件与运行机制（基于源码/结构证据）"),
        ("usage", "使用场景与示例", "典型使用流程、示例与工作流"),
        ("maturity", "成熟度与生态", "当前状态、社区、生态与维护情况"),
        ("limitations", "局限与边界", "证据中明确写出的限制或未完成项"),
    ],
    "technical_tutorial": [
        ("prerequisites", "前置条件", "完成教程需要的前置环境、版本与知识"),
        ("install_setup", "环境与安装", "安装、环境与配置方式（官方步骤需标注为项目方说明）"),
        ("workflow_steps", "核心操作步骤", "关键操作流程、命令与代码；源码/文档能验证的部分"),
        ("implementation", "核心实现原理", "核心功能如何实现、关键模块/函数源码位置；没有源码就明确未知"),
        ("call_chains", "关键模块调用关系", "关键入口到核心模块的真实调用关系（仅限采样范围内出现的符号）"),
        ("examples", "可复现示例", "官方或源码中真实存在的示例与运行方式"),
        ("verification", "验证方法", "如何验证步骤成功，以及预期结果"),
        ("pitfalls", "常见问题", "证据中明确提到的注意事项、失败点或限制"),
    ],
    "deep_analysis": [
        ("architecture", "架构设计", "模块划分、分层与关键组件（必须基于采样源码/结构证据）"),
        ("implementation", "核心实现", "关键类/函数/机制及其源码位置"),
        ("call_chains", "关键调用链", "入口到核心模块的调用关系（仅限采样范围内真实出现的符号调用）"),
        ("tests", "测试覆盖", "测试文件/用例能证明什么；没有测试证据就写未知"),
        ("performance", "性能数据", "基准/性能证据必须可追溯；README 自述性能只能标为项目方声称"),
        ("limitations", "技术局限", "证据中明确写出的限制/预览/未完成项，不要臆测"),
    ],
    "news_commentary": [
        ("facts", "事件事实", "发布/更新/事件的可核验事实"),
        ("timeline", "时间线", "事件的先后顺序、前因与进展"),
        ("background", "背景", "相关项目或技术背景"),
        ("impact", "影响", "对读者或生态的影响，只基于证据"),
        ("reactions", "各方反应", "项目方、社区或第三方的公开表态与反应"),
        ("follow_up", "后续关注", "接下来值得关注的信号、版本或问题"),
    ],
    "comparison": [
        ("selection_context", "选型背景", "为什么需要比较、比较对象与前提条件"),
        ("dimensions", "对比维度与口径", "用于比较的维度、指标定义与数据口径"),
        ("capabilities", "核心能力", "各方案的功能、能力边界与限制"),
        ("performance_cost", "性能与成本", "性能、资源消耗、价格或维护成本数据及来源"),
        ("ecosystem", "生态与成熟度", "社区、文档、集成生态与维护状态"),
        ("scenario_fit", "适用场景", "各方案分别适合什么场景与团队"),
    ],
    "summary": [
        ("key_facts", "关键事实", "素材中明确给出的核心事实与数据"),
        ("key_points", "核心要点", "可以提炼出的主要结论与要点"),
        ("changes", "变化与影响", "相比此前的变化、差异或影响"),
        ("open_questions", "待确认问题", "仍未确认、存在分歧或缺少来源的信息"),
        ("sources", "参考来源", "素材与证据来源索引"),
    ],
}

# 兼容旧导出名
GOAL_RESEARCH_AREAS = ARTICLE_TYPE_RESEARCH_AREAS


@dataclass(frozen=True)
class ResearchTaskTemplate:
    area: str
    area_label: str
    question: str
    why_it_matters: str
    evidence_policy: str = "mixed"  # source | documentation | mixed
    subquestions: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResearchStrategy:
    article_type: str
    label: str
    mode: str
    depth: str
    module_budget: int
    tasks: tuple[ResearchTaskTemplate, ...]
    must_not_publish_rules: tuple[str, ...] = field(default_factory=tuple)

    def task_for(self, area: str) -> ResearchTaskTemplate | None:
        return next((task for task in self.tasks if task.area == area), None)


_REQUIRED_EVIDENCE = {
    "source": "源码文件路径 + 代码行号/范围 + 实际采样源码摘录；README/官方声明不能替代源码证据",
    "documentation": "README/官方文档/Release 的原始 URL、文件路径与行号 + 原文摘录；不得写成源码已验证",
    "mixed": "文档原文或源码/测试路径与行号；必须逐条标明官方声明、源码事实或测试事实，不得互相升级",
}
REQUIRED_EVIDENCE_BY_POLICY = _REQUIRED_EVIDENCE

_ALIASES = {
    "project_recommendation": "project_recommendation",
    "recommendation": "project_recommendation",
    "项目推荐": "project_recommendation",
    "project_introduction": "project_introduction",
    "project_intro": "project_introduction",
    "项目介绍": "project_introduction",
    "technical_tutorial": "technical_tutorial",
    "tutorial": "technical_tutorial",
    "howto": "technical_tutorial",
    "技术教程": "technical_tutorial",
    "deep_analysis": "deep_analysis",
    "technical": "deep_analysis",
    "deep_review": "deep_analysis",
    "深度分析": "deep_analysis",
    "news_commentary": "news_commentary",
    "news": "news_commentary",
    "news_brief": "news_commentary",
    "新闻评论": "news_commentary",
    "comparison": "comparison",
    "product_comparison": "comparison",
    "对比": "comparison",
    "产品或技术对比": "comparison",
    "summary": "summary",
    "digest": "summary",
    "信息总结": "summary",
}

_STRATEGY_META: dict[str, dict[str, Any]] = {
    "project_recommendation": {
        "label": "项目推荐",
        "mode": "decision_mixed",
        "depth": "standard",
        "module_budget": 2,
        "why": "推荐判断必须建立在项目定位、核心卖点与真实使用门槛上，同时避免把 README 自述当成已验证事实。",
        "must_not_publish": (
            "没有源码、测试或基准证据的性能数字不能写成独立实测结论",
            "README 声称的核心功能不能直接写成源码已实现",
            "替代方案差异缺少同口径证据时不能写成确定结论",
        ),
    },
    "project_introduction": {
        "label": "项目介绍",
        "mode": "architecture_mixed",
        "depth": "standard",
        "module_budget": 3,
        "why": "项目介绍需要快速建立整体认识，同时让架构、能力边界和成熟度都有可追溯证据。",
        "must_not_publish": (
            "没有证据的功能、架构或成熟度判断不能写成确定事实",
            "官方路线图不能写成已实现能力",
        ),
    },
    "technical_tutorial": {
        "label": "技术教程",
        "mode": "practical_mixed",
        "depth": "practical",
        "module_budget": 3,
        "why": "教程必须可复现：既要读文档里的配置/运行步骤，也要在关键处核对真实源码实现与调用关系。",
        "must_not_publish": (
            "文档没有给出的命令、参数或运行结果不能编造",
            "核心实现原理没有源码证据时不能写成确定性结论",
            "未实际验证的步骤不能写成已验证流程",
        ),
    },
    "deep_analysis": {
        "label": "深度分析",
        "mode": "source_deep",
        "depth": "deep",
        "module_budget": 6,
        "why": "深度分析需要直接阅读关键模块源码，区分源码事实、测试事实、官方声明与作者推断。",
        "must_not_publish": (
            "没有源码证据的架构、实现与调用链断言不能写成确定结论",
            "README 性能数字不能写成独立实测",
            "没有测试/基准证据的结论不能伪装成已验证结果",
        ),
    },
    "news_commentary": {
        "label": "新闻评论",
        "mode": "event_documentation",
        "depth": "brief",
        "module_budget": 1,
        "why": "新闻评论以可核验事件事实与来源为主，不需要把源码阅读做成主线。",
        "must_not_publish": (
            "未核实传闻、预测或路线图不能写成已发生事实",
            "缺少出处的数字与判断不能写成确定结论",
        ),
    },
    "comparison": {
        "label": "产品或技术对比",
        "mode": "comparison_mixed",
        "depth": "structured",
        "module_budget": 4,
        "why": "对比必须先统一维度与口径，再检查双方证据是否对等，避免把不可直接比较的数据强行横比。",
        "must_not_publish": (
            "不同测试条件或统计口径的数据不能直接写成谁更快/更强",
            "只覆盖一方的功能、性能或成本数据不能推导出确定结论",
            "不可直接比较的项目必须明确标注",
        ),
    },
    "summary": {
        "label": "信息总结",
        "mode": "documentation_first",
        "depth": "brief",
        "module_budget": 1,
        "why": "信息总结只压缩可核对事实与明确观点，不需要展开全部源码模块。",
        "must_not_publish": (
            "素材中没有的关键事实与数字不能补造",
            "未确认分歧不能写成统一结论",
        ),
    },
}

_TASK_DETAILS: dict[str, dict[str, tuple[str, str, str, tuple[str, ...]]]] = {
    "project_recommendation": {
        "positioning": (
            "这个项目解决什么问题、面向哪些用户？与现有替代方案的核心区别是什么？",
            "决定读者是否需要继续了解，以及推荐判断是否对准真实使用场景。",
            "mixed",
            ("目标用户是谁", "与替代方案的区别是什么", "官方定位中哪些只是项目方说法"),
        ),
        "pain_points": (
            "项目试图解决的真实痛点是什么？这些痛点有使用场景或源码/测试证据支撑吗？",
            "避免把项目宣传语当作真实需求，确保推荐价值建立在可核对的问题上。",
            "mixed",
            ("痛点在什么场景出现", "现有方案为什么不够", "证据来自文档还是实现"),
        ),
        "core_highlights": (
            "核心功能是否有源码或官方文档支撑？哪些亮点只有 README/官方声明？",
            "推荐文的核心卖点必须区分源码已验证、测试验证与项目方自述。",
            "mixed",
            ("哪些功能有实际采样源码", "哪些功能只有官方说明", "读者能获得什么具体价值"),
        ),
        "comparison_data": (
            "与替代方案相比有哪些可核对差异或性能数据？数据口径、测试条件和来源是否一致？",
            "对比是推荐判断的重要依据，但官方 benchmark 不能直接当独立实测。",
            "mixed",
            ("比较对象是谁", "数据来源与测试口径", "哪些项目不可直接比较"),
        ),
        "getting_started": (
            "实际使用门槛、安装配置与最小运行步骤是什么？文档是否给出可复现入口？",
            "推荐需要告诉读者如何低成本体验，避免只给概念不给路径。",
            "documentation",
            ("前置条件与依赖", "安装/启动步骤", "首次体验的最低成本"),
        ),
        "limitations": (
            "主要限制、未完成项、适用与不适用人群是什么？是否有明确证据支持这些边界？",
            "可信的推荐必须说明限制，但不能臆测项目没有实现的能力。",
            "mixed",
            ("已知限制与预览能力", "使用门槛与依赖", "哪些人群暂时不适合"),
        ),
    },
    "technical_tutorial": {
        "prerequisites": (
            "完成教程需要哪些前置环境、版本、依赖与知识？文档是否有明确说明？",
            "前置条件缺失会直接导致读者无法复现教程。",
            "documentation",
            ("版本要求", "系统与权限要求", "必须提前配置的依赖"),
        ),
        "install_setup": (
            "安装、环境变量与配置方式是什么？配置项在源码/文档中如何定义？",
            "教程需要可执行的安装配置步骤，并区分文档说明与已验证配置。",
            "mixed",
            ("安装命令", "必需与可选配置", "配置在源码中的位置"),
        ),
        "workflow_steps": (
            "从初始化到跑通核心流程的可复现步骤、命令与代码是什么？关键步骤如何验证？",
            "教程主体必须可复现，不能依赖模型猜测不存在的命令。",
            "mixed",
            ("最小可运行流程", "每步预期结果", "命令与参数出处"),
        ),
        "implementation": (
            "核心实现原理是什么？关键功能对应哪些实际采样源码文件、函数或类？",
            "让读者理解步骤为什么有效，同时禁止在没有源码证据时断言实现原理。",
            "source",
            ("核心实现原理", "关键源码文件与函数", "哪些实现尚未核实"),
        ),
        "call_chains": (
            "关键模块之间的调用关系是什么？入口如何经过核心模块完成工作？",
            "教程中的机制解释需要真实调用链，而不是想象的架构图。",
            "source",
            ("入口函数", "关键模块调用边", "调用链是否出现在采样源码中"),
        ),
        "examples": (
            "源码或官方文档中有哪些真实可复现的示例？示例的输入、输出与运行方式是什么？",
            "示例是教程可复现性的核心，不能编造仓库中不存在的示例。",
            "mixed",
            ("示例文件位置", "运行命令", "预期输出"),
        ),
        "verification": (
            "如何验证每一步或最终结果成功？测试、日志或源码中的断言能证明什么？",
            "没有验证方法的教程无法判断读者是否真正完成。",
            "mixed",
            ("验证命令/断言", "预期结果", "测试证据还是官方说明"),
        ),
        "pitfalls": (
            "证据中明确提到的常见问题、失败点、版本限制与排错方式是什么？",
            "排错信息能降低复现失败率，但只能来自可定位素材。",
            "mixed",
            ("常见失败原因", "版本/平台限制", "明确的排错步骤"),
        ),
    },
    "deep_analysis": {
        "architecture": (
            "技术架构、模块分层与关键组件是什么？采样源码能证明哪些模块真实存在与协作？",
            "深度分析必须从真实代码结构出发，而不是复述 README 架构图。",
            "source",
            ("模块划分与边界", "入口与核心组件", "架构证据来自哪些文件"),
        ),
        "implementation": (
            "关键实现原理、核心类/函数与代码位置是什么？具体如何完成核心工作？",
            "把功能描述落到可核对的实现细节、控制流与源码位置。",
            "source",
            ("核心类/函数", "关键实现流程", "源码路径与行号"),
        ),
        "call_chains": (
            "关键模块之间的调用链是什么？仅限采样源码中真实出现的符号调用。",
            "调用链能验证架构描述是否与实际执行路径一致。",
            "source",
            ("入口到核心模块的调用边", "跨文件调用关系", "未在采样范围出现的调用不能编造"),
        ),
        "tests": (
            "有哪些测试文件/用例/基准？它们能证明什么、不能证明什么？",
            "测试事实与源码事实分开，不能把测试存在等同于覆盖完整。",
            "mixed",
            ("测试覆盖的行为", "断言与测试结果", "测试缺失的部分"),
        ),
        "performance": (
            "性能与资源消耗数据有哪些？是否有可追溯的基准代码、测试条件与测量口径？",
            "性能结论必须区分官方数字、基准代码与独立实测。",
            "mixed",
            ("性能/内存/CPU 数据", "基准文件与测量方法", "资源消耗与适用负载"),
        ),
        "limitations": (
            "设计取舍、代价、竞争方案差异、技术局限与未来风险是什么？哪些只有官方声明？",
            "深度分析要说明为什么这样设计、付出什么代价，以及证据未覆盖的风险。",
            "mixed",
            ("设计取舍与代价", "竞争方案差异", "已知限制与未来风险"),
        ),
    },
    "comparison": {
        "selection_context": (
            "为什么需要比较、比较对象是谁、前提条件与选型问题是什么？",
            "没有明确选型背景的对比容易变成无维度功能罗列。",
            "mixed",
            ("比较对象清单", "选型前提", "比较要回答的决策问题"),
        ),
        "dimensions": (
            "用于比较的统一维度、指标定义、测量口径与数据来源是什么？",
            "只有先统一维度与口径，后续能力与性能对比才有意义。",
            "mixed",
            ("统一对比维度", "指标定义与口径", "哪些项目不可直接比较"),
        ),
        "capabilities": (
            "各比较方的核心能力、能力边界与限制分别有什么证据？双方证据是否对等？",
            "能力对比必须逐项对应双方证据，不能用一方 README 对比另一方源码。",
            "mixed",
            ("逐维度能力证据", "双方证据对等性", "能力边界与缺失项"),
        ),
        "performance_cost": (
            "性能、资源消耗、价格或维护成本有哪些数据？测量条件是否一致，哪些不可直接横比？",
            "性能与成本是最容易被错误比较的部分，必须保留口径与不可比说明。",
            "mixed",
            ("性能数字与测试条件", "成本/维护负担", "不可直接比较项"),
        ),
        "ecosystem": (
            "各方社区、文档、集成生态与维护状态有哪些可核对证据？",
            "生态与维护成本影响长期选型，但需要区分项目自述与外部证据。",
            "mixed",
            ("文档与社区活跃度", "集成生态", "维护健康度"),
        ),
        "scenario_fit": (
            "各方案分别适合什么场景、团队与约束条件？哪些场景有反例？",
            "对比最终要落到有条件的场景选择，而不是抽象排名。",
            "mixed",
            ("适用场景", "不适合场景", "会改变选择的条件"),
        ),
    },
    "project_introduction": {
        "overview": (
            "项目一句话定位、面向人群与核心用途是什么？",
            "先建立整体认识，再展开能力与架构。",
            "mixed",
        ),
        "background": (
            "项目出现的背景、目标用户与同类差异是什么？",
            "背景帮助读者理解项目为什么存在。",
            "mixed",
        ),
        "core_capabilities": (
            "主要功能、能力边界与典型能力组合是什么？哪些有源码/文档支撑？",
            "能力介绍需要与边界同时清楚。",
            "mixed",
        ),
        "architecture": (
            "项目架构、模块划分与关键运行机制是什么？",
            "架构解释必须基于实际采样源码或结构证据。",
            "source",
        ),
        "usage": (
            "典型使用场景、示例与工作流是什么？",
            "使用示例让读者知道如何把项目放进自己的工作流。",
            "mixed",
        ),
        "maturity": (
            "当前成熟度、社区、生态与维护情况如何？",
            "成熟度判断必须来自可核对发布、文档或仓库信息。",
            "mixed",
        ),
        "limitations": (
            "证据中明确写出的限制、预览状态与未完成项是什么？",
            "介绍项目也要说明边界，避免把路线图当现状。",
            "mixed",
        ),
    },
    "news_commentary": {
        "facts": (
            "发生了什么、涉及谁、关键时间与版本是什么？有哪些可核对来源？",
            "新闻评论从可核验事件事实出发。",
            "documentation",
        ),
        "timeline": (
            "事件的先后顺序、前因与进展是什么？",
            "时间线帮助读者区分已发生事实与计划。",
            "documentation",
        ),
        "background": (
            "相关项目或技术背景是什么？",
            "背景只补充理解事件所必需的信息。",
            "documentation",
        ),
        "impact": (
            "事件可能影响哪些对象、范围与条件？哪些只是有依据的判断？",
            "影响分析必须明确证据边界，不能把推断写成事实。",
            "mixed",
        ),
        "reactions": (
            "项目方、社区或第三方有哪些公开表态与反应？",
            "区分官方声明、第三方报道与社区观点。",
            "documentation",
        ),
        "follow_up": (
            "接下来值得关注哪些信号、版本或问题？",
            "后续观察点应该是可验证信号，而不是空泛预测。",
            "documentation",
        ),
    },
    "summary": {
        "key_facts": (
            "素材中明确给出的核心事实、数字与版本是什么？",
            "总结的事实必须可追溯到来源。",
            "documentation",
        ),
        "key_points": (
            "可以提炼出的主要结论与要点是什么？",
            "压缩信息但不丢失关键限定。",
            "mixed",
        ),
        "changes": (
            "相比此前有哪些变化、差异或影响？",
            "变化需要来自可核对素材。",
            "documentation",
        ),
        "open_questions": (
            "哪些信息仍未确认、存在分歧或缺少来源？",
            "未确认内容必须保留为待确认项。",
            "mixed",
        ),
        "sources": (
            "素材与证据来源索引是什么？",
            "保留原始 URL，确保读者可追溯。",
            "documentation",
        ),
    },
}


def _normalize_type(value: Any) -> str:
    raw = getattr(value, "value", value)
    key = str(raw or "").strip().lower()
    return _ALIASES.get(key, "project_recommendation")


def area_specs_for(article_type: Any) -> list[tuple[str, str, str]]:
    key = _normalize_type(article_type)
    return list(ARTICLE_TYPE_RESEARCH_AREAS.get(key, ARTICLE_TYPE_RESEARCH_AREAS["project_recommendation"]))


def strategy_for_article_type(article_type: Any) -> ResearchStrategy:
    """返回文章类型对应的研究策略；未知类型退化为项目推荐策略。"""
    key = _normalize_type(article_type)
    meta = _STRATEGY_META[key]
    details = _TASK_DETAILS.get(key, {})
    tasks: list[ResearchTaskTemplate] = []
    for area, label, focus in ARTICLE_TYPE_RESEARCH_AREAS[key]:
        detail = details.get(area)
        if detail is None:
            question, why, policy, subquestions = focus, str(meta["why"]), "mixed", ()
        elif len(detail) == 3:
            question, why, policy = detail
            subquestions = ()
        else:
            question, why, policy, subquestions = detail[:4]
        if policy not in REQUIRED_EVIDENCE_BY_POLICY:
            policy = "mixed"
        tasks.append(
            ResearchTaskTemplate(
                area=area,
                area_label=label,
                question=question,
                why_it_matters=why,
                evidence_policy=policy,
                subquestions=tuple(subquestions),
            )
        )
    return ResearchStrategy(
        article_type=key,
        label=str(meta["label"]),
        mode=str(meta["mode"]),
        depth=str(meta["depth"]),
        module_budget=max(1, int(meta["module_budget"])),
        tasks=tuple(tasks),
        must_not_publish_rules=tuple(meta.get("must_not_publish") or ()),
    )


# 兼容简短导出名
research_strategy_for = strategy_for_article_type


def repository_research_inputs(article_type: Any) -> dict[str, Any]:
    """把文章类型策略转换成 sources.github.research.build_repository_research 参数。"""
    strategy = strategy_for_article_type(article_type)
    areas = [
        {"key": task.area, "label": task.area_label, "focus": task.question}
        for task in strategy.tasks
    ]
    templates = {
        task.area: (task.question, task.why_it_matters, task.evidence_policy)
        for task in strategy.tasks
    }
    return {
        "article_type": strategy.article_type,
        "areas": areas,
        "task_templates": templates,
        "dimension_keys": [task.area for task in strategy.tasks],
        "module_limit": strategy.module_budget,
        "strategy": strategy,
    }
