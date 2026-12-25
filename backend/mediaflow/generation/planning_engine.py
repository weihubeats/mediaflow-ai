"""Editorial Planning Engine：章节编辑计划、整篇递进检查、作者分析与内容增量检查。

本模块的检查与修复均为确定性规则，不依赖额外模型调用：
- 按文章类型定义不同的章节规划策略与作者分析重点；
- 规划阶段检查开篇问题、章节递进、重复任务、提前泄露结论与结尾复述，并自动合并/重排重复章节；
- 写作完成后逐章对比前文章节，检查新事实、新证据、新观点、新解释和新的读者行动信息；
- 对低增量或重复章节返回局部修改任务，交给编辑修订阶段处理，而不是整篇返工。
"""

from __future__ import annotations

import difflib
import re
from typing import Any

from mediaflow.generation.article_types import definition_for
from mediaflow.generation.schemas import (
    ArticleOutline,
    ArticleType,
    DraftSection,
    EditorialBrief,
    FactLedgerEntry,
    OutlineProgressionIssue,
    OutlineProgressionReport,
    OutlineSection,
    SectionIncrementCheck,
    SectionIncrementReport,
    SectionRevisionTask,
)

# ---- 文章类型化的章节规划策略 ----

PLANNING_STRATEGIES: dict[str, dict[str, Any]] = {
    "project_recommendation": {
        "label": "项目推荐",
        "opening_goal": "开头提出目标读者真实工作场景中的具体问题，不先写行业历史或功能清单",
        "progression_pattern": (
            "真实痛点 → 项目定位与差异 → 有证据的核心亮点 → 数据/代价与口径 → "
            "上手路径 → 技术解释 → 适用边界与选择判断"
        ),
        "ending_goal": "给出新的综合选择判断：适合谁、不适合谁、在什么条件下选择，不复述开头",
        "author_questions": (
            "这个设计解决了什么实际问题",
            "它为什么值得关注",
            "它的代价是什么",
            "它和现有方案真正的区别在哪里",
            "我会在什么情况下选择它",
        ),
        "conclusion_roles": ("recommendation",),
        "opening_roles": ("pain_point",),
        "role_author_analysis": {
            "pain_point": (
                "这个设计解决了什么实际问题，为什么现有方案没有解决；结合工作流和证据分析，"
                "不要编造个人使用体验"
            ),
            "positioning": (
                "它为什么值得关注、它和现有方案真正的区别在哪里，以及这种定位的代价是什么、适用边界在哪里"
            ),
            "core_highlight": (
                "这些亮点对读者的实际价值；它的代价是什么，哪些只是项目方声称，哪些有源码/测试证据"
            ),
            "data_comparison": (
                "数据口径和测试条件意味着什么、它的代价是什么，项目方数据与独立证据的差别，"
                "以及读者应如何理解这些数字"
            ),
            "getting_started": (
                "上手成本、最容易卡住的步骤，以及我会在什么情况下选择花时间尝试、什么情况下不选"
            ),
            "technical_explainer": (
                "这个实现为什么能支撑前面的亮点，设计取舍和代价是什么，它和现有方案真正的区别在哪里"
            ),
            "recommendation": (
                "我会在什么情况下选择它、什么情况下不选；给出综合判断而不是复述前文功能"
            ),
        },
    },
    "technical_tutorial": {
        "label": "技术教程",
        "opening_goal": "开头说明读者要完成的问题或目标，以及完成后的可验证结果",
        "progression_pattern": "问题与目标 → 前置条件 → 实现原理 → 操作步骤与代码 → 结果验证 → 排错与下一步",
        "ending_goal": "总结可复现的验证结果、关键失败点与下一步扩展，不复述安装清单",
        "author_questions": (
            "为什么需要这些前置条件和步骤",
            "关键实现依据是什么",
            "每一步的失败点是什么",
            "如何判断步骤真的成功",
        ),
        "conclusion_roles": ("next_steps",),
        "opening_roles": ("prerequisites",),
        "role_author_analysis": {
            "prerequisites": "为什么这些前置条件不可省略，缺少时会出现什么问题；不要编造实际操作体验",
            "install_setup": "解释安装/配置选择的依据、常见环境差异与失败点",
            "workflow_steps": "解释每一步为什么这样做、对应源码或文档依据、出错时如何定位",
            "implementation": "说明关键实现原理、源码位置与调用关系，限制在已采样源码范围内",
            "call_chains": "说明关键模块调用关系与边界，不把局部调用扩展为整个项目架构",
            "examples": "说明示例为什么有代表性、如何修改为自己的场景、验证标准是什么",
            "verification": "说明验证为什么能证明步骤成功、结果口径和失败时的排查方向",
            "pitfalls": "解释常见失败点的原因与规避代价，不编造未提供的报错",
        },
    },
    "deep_analysis": {
        "label": "深度分析",
        "opening_goal": "开篇提出明确技术问题、论点与讨论范围，不先给泛泛结论",
        "progression_pattern": "论点与范围 → 架构/实现证据 → 推理与验证 → 反方观点与代价 → 综合结论",
        "ending_goal": "形成综合判断，明确适用边界、反方成立条件和仍需验证的假设，不复述开头",
        "author_questions": (
            "核心论点是什么",
            "证据支持什么推理",
            "反方观点或替代解释是什么",
            "设计取舍和代价是什么",
            "结论的适用边界在哪里",
        ),
        "conclusion_roles": ("conclusion",),
        "opening_roles": ("problem_scope",),
        "role_author_analysis": {
            "problem_scope": "界定核心论点、分析范围和可证伪问题，说明哪些结论不在本文证据范围内",
            "architecture_overview": "从结构证据推导设计取舍，同时指出反方解释和未覆盖模块",
            "implementation_mechanism": "把关键实现与论点连接起来，解释因果机制、假设和证据边界",
            "evidence_verification": "判断测试/基准/调用链证据能支持多强结论，指出反方证据或口径限制",
            "tradeoffs_limitations": "呈现反方观点、替代方案和设计代价，说明在什么条件下结论不成立",
            "conclusion": "综合证据与反方观点给出有边界的判断，指出仍需验证的假设",
        },
    },
    "news_commentary": {
        "label": "新闻评论",
        "opening_goal": "开头提出事件的争议点或读者最关心的核心问题，先区分事实与声称",
        "progression_pattern": "事件事实 → 争议与未确认点 → 背景与利益关系 → 影响 → 作者立场 → 后续观察",
        "ending_goal": "给出有依据的作者立场和后续观察信号，不复述事件经过",
        "author_questions": (
            "哪些是已确认事实",
            "争议点在哪里",
            "各方利益关系是什么",
            "对读者的影响是什么",
            "作者立场和反方理由是什么",
        ),
        "conclusion_roles": ("opinion",),
        "opening_roles": ("event_facts",),
        "role_author_analysis": {
            "event_facts": "区分已确认事实、项目方声称和未知信息，指出事实边界",
            "timeline": "解释背景中的因果关系与时间线中仍未确认的环节",
            "fact_check": "分析不同来源可信度和口径差异，指出传闻或单方说法",
            "impact": "判断影响对象、利益关系和可能的反方影响",
            "opinion": "明确作者立场、依据和反方成立条件，避免情绪化判断",
            "follow_up": "指出真正能改变判断的后续信号，而不是重复事件摘要",
        },
    },
    "comparison": {
        "label": "产品或技术对比",
        "opening_goal": "开头提出读者真实选型问题、比较对象与前提条件",
        "progression_pattern": "选型问题 → 统一维度与口径 → 能力/成本事实 → 场景适配与取舍 → 有条件的选择建议",
        "ending_goal": "按场景给出选择条件和需要自行验证的指标，不重复优缺点清单",
        "author_questions": (
            "评价维度和口径是否统一",
            "哪些差异真正影响场景",
            "各方案的代价是什么",
            "什么条件下选择哪一方",
        ),
        "conclusion_roles": ("selection_advice",),
        "opening_roles": ("selection_problem",),
        "role_author_analysis": {
            "selection_problem": "说明为什么比较、选择这个比较对象的理由以及结论的适用前提",
            "comparison_dimensions": "解释维度为什么重要、口径如何统一、哪些数据不可直接比较",
            "capability_comparison": "分析能力差异背后的取舍和适用场景，避免只列功能表",
            "data_comparison": "分析性能/成本数据的条件、代价和可迁移性，指出不可比项",
            "scenario_fit": "把差异映射到具体团队/场景，说明什么条件下优势会反转",
            "selection_advice": "给出有条件的首选判断和需自行验证的指标，承认反方选择",
        },
    },
    "project_introduction": {
        "label": "项目介绍",
        "opening_goal": "开头提出读者第一次接触项目时最想知道的问题：它是什么、为谁服务",
        "progression_pattern": "项目定位 → 背景与差异 → 核心能力与边界 → 工作原理 → 使用场景 → 成熟度与局限 → 总结",
        "ending_goal": "总结项目适合的人群与进一步了解方向，不复述功能清单",
        "author_questions": (
            "它真正解决的问题是什么",
            "与同类项目的主要差别是什么",
            "哪些能力有证据支持",
            "当前成熟度和边界如何",
        ),
        "conclusion_roles": ("summary",),
        "opening_roles": ("overview",),
        "role_author_analysis": {
            "overview": "解释项目定位与读者关系，指出官方介绍之外仍待确认的部分",
            "background": "分析项目出现背景与同类差异，区分宣传和可核对事实",
            "core_capability": "分析能力边界与代价，不只复述功能名称",
            "architecture": "从源码/结构证据解释工作原理与限制",
            "usage_example": "说明示例适合什么场景、需要哪些前提条件",
            "maturity": "判断成熟度信号和风险边界，不把预览功能写成稳定能力",
            "summary": "给出适合人群、采用门槛与进一步确认建议",
        },
    },
    "summary": {
        "label": "信息总结",
        "opening_goal": "开头用核心问题或一句话总览告诉读者读完能确认什么",
        "progression_pattern": "总览 → 核心要点 → 关键事实 → 变化与影响 → 待确认问题 → 来源",
        "ending_goal": "指出仍需确认的问题和后续关注信号，不复述总览",
        "author_questions": (
            "哪些信息已经确认",
            "哪些只是观点或待确认",
            "变化对读者意味着什么",
            "读者下一步需要核实什么",
        ),
        "conclusion_roles": (),
        "opening_roles": ("one_line_overview",),
        "role_author_analysis": {
            "one_line_overview": "区分总览中的已确认事实与仍需确认的部分",
            "key_points": "解释要点之间的优先级和读者相关性，不重复事实清单",
            "key_facts": "标注事实来源与口径，指出证据强度",
            "changes": "判断变化对哪些读者有实际影响",
            "open_questions": "说明待确认问题为什么影响判断，以及如何继续核实",
            "sources": "说明来源覆盖范围和引用边界",
        },
    },
}


def planning_strategy_for(article_type: ArticleType | str) -> dict[str, Any]:
    key = getattr(article_type, "value", str(article_type))
    return PLANNING_STRATEGIES.get(key, PLANNING_STRATEGIES["project_recommendation"])


def render_planning_strategy(article_type: ArticleType | str) -> str:
    strategy = planning_strategy_for(article_type)
    lines = [
        f"文章类型章节规划策略：{strategy['label']}",
        f"开篇要求：{strategy['opening_goal']}",
        f"章节递进：{strategy['progression_pattern']}",
        f"结尾要求：{strategy['ending_goal']}",
        "作者分析必须回答：",
    ]
    lines.extend(f"- {question}" for question in strategy["author_questions"])
    lines.append(
        "每章要交付独立读者价值并承接上一章；不要让多个章节重复解释同一功能或提前泄露最终结论。"
    )
    return "\n".join(lines)


def render_author_analysis_contract(article_type: ArticleType | str) -> str:
    strategy = planning_strategy_for(article_type)
    lines = [
        "作者分析合同（必须在规划与写作中执行）：",
        "1. 已知事实：有证据 ID、源码/测试/基准或文档原文支撑，写成事实或按证据口径限定；",
        "2. 项目方观点：README/官方文档/Release 的声明，必须写为项目方说法，不能升级为已验证事实；",
        "3. 作者分析：基于源码、数据、行业背景和已知事实的推导，必须标明推断性质，不能编造个人体验；",
        "4. 作者结论：在证据和边界之上给出明确判断、适用条件和反方理由，不能只列功能。",
        f"本类型作者分析重点：{'；'.join(strategy['author_questions'])}。",
    ]
    return "\n".join(lines)


# ---- 文本与语义工具 ----


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{1,}")
_STOP_TOKENS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "can", "not",
    "一个", "这个", "那个", "我们", "你们", "他们", "项目", "文章", "读者",
    "可以", "需要", "进行", "通过", "对于", "关于", "其中", "使用", "支持",
    "提供", "实现", "内容", "就是", "不是", "没有", "这些", "那些", "一种",
    "更加", "能够", "可能", "应该", "已经", "如果", "因为", "所以", "但是",
    "以及", "或者", "什么", "为什么", "怎么", "如何", "是否", "这一", "本章",
    "前文", "后文", "正文", "结论", "观点", "信息", "真正", "值得",
}
_QUESTION_RE = re.compile(r"[?？]|为什么|什么|怎么|如何|哪|是否|值不值得|能不能|有没有")
_CONCLUSION_MARK_RE = re.compile(
    r"结论|总之|最终|我会选择|我会在|推荐|不值得|值得选择|明确判断|适合谁|不适合"
)
_OPINION_MARK_RE = re.compile(
    r"我认为|我的判断|作者分析|笔者|这说明|意味着|关键在于|本质|取舍|代价|"
    r"真正区别|区别在于|更适合|不适合|应该|建议|判断|倾向|反方|反过来|风险|边界"
)
_EXPLAIN_MARK_RE = re.compile(
    r"因为|所以|因此|原因|机制|原理|依赖|导致|从而|背后|相当于|通过|调用|"
    r"源码显示|测试显示|基准显示|函数|模块|类\b|接口|路径|流程"
)
_ACTION_MARK_RE = re.compile(
    r"```|`[^`]+`|步骤|第一步|第二步|安装|运行|启动|配置|命令|执行|打开|"
    r"下载|检查|验证|复现|尝试|先.{0,8}再|然后|最后|brew\s+install|npm\s+install|"
    r"pip\s+install|git\s+clone|https?://"
)
_FACT_MARK_RE = re.compile(
    r"源码|测试|基准|README|项目方|文档|数据|报告|发布|版本|\d+(?:\.\d+)?\s*(?:%|％|倍|秒|s\b|ms|MB|GB|KB|行|个)"
)
_AUTHOR_MARK_RE = re.compile(
    r"我认为|我的判断|作者分析|笔者|我的结论|我会在|我会选择|值得关注|代价|取舍|"
    r"真正的区别|区别在于|适合.{0,8}不|不适合|建议.{0,12}(选择|尝试|先)|"
    r"这说明|这意味着|反方|值得注意"
)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|倍|秒|s\b|ms|MB|GB|KB|行|个)")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])|\n+")


def _tokens(text: str) -> set[str]:
    text = (text or "").lower()
    tokens = {word for word in _WORD_RE.findall(text) if len(word) >= 2}
    cjk = _CJK_RE.findall(text)
    tokens.update(cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1))
    return {token for token in tokens if token not in _STOP_TOKENS}


def _text_similarity(a: str, b: str) -> float:
    left, right = _tokens(a), _tokens(b)
    if not left or not right:
        return 0.0
    overlap = len(left & right)
    if not overlap:
        return 0.0
    jaccard = overlap / len(left | right)
    containment = overlap / min(len(left), len(right))
    return round(0.65 * jaccard + 0.35 * containment, 4)


def _is_real_question(text: str) -> bool:
    value = (text or "").strip()
    return len(value) >= 6 and bool(_QUESTION_RE.search(value))


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for raw in _SENT_SPLIT_RE.split(text or ""):
        cleaned = re.sub(r"^[\s>*\-#|]+", "", raw or "").strip(" \t-")
        cleaned = re.sub(r"\s+", " ", cleaned)
        if len(cleaned) >= 6:
            out.append(cleaned[:240])
    return out


def _sig_similarity(a: str, b: str) -> float:
    left, right = _tokens(a), _tokens(b)
    if not left or not right:
        return 0.0
    overlap = len(left & right)
    containment = overlap / min(len(left), len(right)) if overlap else 0.0
    clean_a = re.sub(r"[\s，。；：、！？!?,.\-_/]+", "", (a or "").lower())
    clean_b = re.sub(r"[\s，。；：、！？!?,.\-_/]+", "", (b or "").lower())
    if not clean_a or not clean_b:
        return round(containment, 4)
    ratio = difflib.SequenceMatcher(None, clean_a, clean_b, autojunk=False).ratio()
    return round(max(containment, ratio * 0.9), 4)


def _is_repeated_sentence(sentence: str, prior: list[str], threshold: float = 0.78) -> bool:
    for old in prior:
        if _sig_similarity(sentence, old) >= threshold:
            return True
    return False


# ---- 章节编辑计划填充 ----


def default_author_analysis(
    article_type: ArticleType | str,
    role: str,
    section_title: str = "",
    brief: EditorialBrief | None = None,
) -> str:
    strategy = planning_strategy_for(article_type)
    role_map = strategy.get("role_author_analysis") or {}
    focus = role_map.get(role) or (
        f"围绕「{section_title}」说明证据能支持什么判断、代价与适用边界"
    )
    return f"作者分析：{focus}；必须标明推断性质，不能编造个人体验。"


def _default_section_goal(
    article_type: ArticleType | str,
    role: str,
    title: str,
    reader_question: str,
) -> str:
    definition = definition_for(article_type)
    blueprint = next((item for item in definition.recommended_structure if item.role == role), None)
    purpose = blueprint.purpose if blueprint else f"回答读者问题：{reader_question}"
    return f"{purpose}（本章聚焦「{title}」的独立任务）"


def _default_reader_value(
    reader_question: str,
    brief: EditorialBrief,
    position: int,
) -> str:
    question = (reader_question or "").strip().rstrip("？?")
    payoff = (brief.reader_payoff or brief.desired_reader_action or "形成可执行判断").strip()
    if question:
        return f"读完能回答「{question}」，并{payoff}"
    return f"读完获得第 {position} 个独立判断：{payoff}"


def _default_must_include(core_message: str, reader_question: str) -> list[str]:
    values = [core_message.strip()] if core_message.strip() else []
    if reader_question.strip():
        values.append(f"直接回答读者问题：{reader_question.strip()}")
    return list(dict.fromkeys(values))[:3]


def _default_must_avoid(brief: EditorialBrief, article_type: ArticleType | str) -> list[str]:
    values = list(brief.must_avoid[:4])
    forbidden = list(definition_for(article_type).forbidden_content[:3])
    values.extend(forbidden)
    values.extend(["重复前文已讲过的同一结论或功能", "编造个人体验或证据之外的事实"])
    return list(dict.fromkeys(item for item in values if item))[:8]


def fill_section_editorial_plan(
    raw: OutlineSection | dict[str, Any],
    *,
    article_type: ArticleType | str,
    brief: EditorialBrief,
    position: int,
    total: int,
    previous: OutlineSection | None = None,
    known_evidence_ids: set[str] | None = None,
    default_budget: bool = True,
) -> dict[str, Any]:
    """把模型章节补齐为完整结构化章节编辑计划；已有值优先保留。

    default_budget=False（未指定字数）时不注入 80/1500 之类的默认字数预算。
    """
    data = raw.model_dump(mode="json") if isinstance(raw, OutlineSection) else dict(raw)
    title = str(data.get("section_title") or data.get("title") or "").strip()[:80]
    if not title:
        title = f"章节 {position}"
    role = str(data.get("section_role") or "custom").strip()[:40]
    reader_question = str(data.get("reader_question") or "").strip()
    if not reader_question:
        reader_question = f"关于「{title}」，读者最想知道什么？"
    core_message = str(
        data.get("core_message") or data.get("key_message") or data.get("purpose") or title
    ).strip()
    section_goal = str(
        data.get("section_goal") or data.get("writing_direction") or ""
    ).strip() or _default_section_goal(article_type, role, title, reader_question)
    reader_value = str(data.get("reader_value") or "").strip() or _default_reader_value(
        reader_question, brief, position
    )
    author_analysis = str(data.get("author_analysis") or "").strip() or default_author_analysis(
        article_type, role, title, brief
    )
    must_include = data.get("must_include")
    if not isinstance(must_include, list):
        must_include = _default_must_include(core_message, reader_question)
    must_include = [str(item).strip()[:200] for item in must_include if str(item).strip()][:6]
    if not must_include:
        must_include = _default_must_include(core_message, reader_question)
    must_avoid = data.get("must_avoid")
    if not isinstance(must_avoid, list):
        must_avoid = _default_must_avoid(brief, article_type)
    else:
        must_avoid = [str(item).strip()[:200] for item in must_avoid if str(item).strip()]
    if not must_avoid:
        must_avoid = _default_must_avoid(brief, article_type)
    if previous is not None:
        dependency = str(data.get("previous_section_dependency") or "").strip()
        if not dependency or dependency in ("无", "（无）"):
            dependency = (
                f"承接上一章《{previous.section_title}》的结论「{previous.core_message[:80]}」，"
                f"继续回答「{reader_question[:80]}」"
            )
    else:
        dependency = str(data.get("previous_section_dependency") or "").strip() or (
            "无（开篇提出全文核心问题，不提前泄露最终结论）"
        )
    evidence_ids = data.get("evidence_ids")
    if not isinstance(evidence_ids, list):
        evidence_ids = []
    evidence_ids = [str(item) for item in evidence_ids if str(item).strip()]
    if known_evidence_ids is not None:
        evidence_ids = [item for item in evidence_ids if item in known_evidence_ids][:6]
    else:
        evidence_ids = evidence_ids[:6]
    estimated = data.get("expected_word_budget") or data.get("estimated_words") or 0
    try:
        expected_words = max(0, int(estimated or 0))
    except (TypeError, ValueError):
        expected_words = 0
    if expected_words <= 0 and default_budget:
        expected_words = max(80, 1500 // max(1, total))
    return {
        "id": str(data.get("id") or data.get("section_id") or f"sec-{position}"),
        "section_id": str(data.get("section_id") or data.get("id") or f"sec-{position}"),
        "index": position,
        "section_title": title,
        "section_role": role,
        "reader_question": reader_question[:240],
        "key_message": core_message[:360],
        "core_message": core_message[:360],
        "section_goal": section_goal[:360],
        "reader_value": reader_value[:360],
        "evidence_ids": evidence_ids,
        "author_analysis": author_analysis[:600],
        "must_include": must_include,
        "must_avoid": must_avoid,
        "previous_section_dependency": dependency[:360],
        "writing_direction": str(
            data.get("writing_direction") or section_goal
        ).strip()[:360],
        "estimated_words": expected_words,
        "expected_word_budget": expected_words,
    }


def enrich_editorial_brief(
    brief: EditorialBrief,
    *,
    article_type: ArticleType | str,
    angle: Any = None,
    report: Any = None,
    payload: dict[str, Any] | None = None,
) -> EditorialBrief:
    """补齐 Brief 的四类知识与作者分析合同，确保规划阶段显式区分事实/观点/分析/结论。"""
    payload = payload or {}
    strategy = planning_strategy_for(article_type)
    known_facts = payload.get("known_facts")
    if not isinstance(known_facts, list) or not known_facts:
        known_facts = [point.point for point in brief.key_points][:6]
        if report is not None:
            for finding in getattr(report, "findings", []) or []:
                if finding.kind in ("source_finding", "test_finding", "benchmark_finding"):
                    known_facts.append(finding.claim)
        if not known_facts and angle is not None:
            known_facts = list(getattr(angle, "evidence_highlights", []) or [])[:4]
    known_facts = [str(item).strip()[:240] for item in known_facts if str(item).strip()][:8]

    project_claims = payload.get("project_claims")
    if not isinstance(project_claims, list) or not project_claims:
        project_claims = list(brief.claims_to_label or [])
        if report is not None:
            project_claims.extend(
                claim.claim for claim in getattr(report, "readme_claims", []) or []
            )
    project_claims = [str(item).strip()[:240] for item in project_claims if str(item).strip()][:8]

    author_analysis = payload.get("author_analysis")
    if not isinstance(author_analysis, list) or not author_analysis:
        author_analysis = [
            f"{question}：结合证据分析并标明推断性质，不编造体验"
            for question in strategy["author_questions"]
        ]
    author_analysis = [str(item).strip()[:260] for item in author_analysis if str(item).strip()][:8]

    author_conclusion = str(payload.get("author_conclusion") or "").strip()
    if not author_conclusion:
        angle_thesis = str(getattr(angle, "thesis", "") or "").strip()
        author_conclusion = (
            f"综合证据与适用边界，作者判断：{angle_thesis}"
            if angle_thesis
            else f"综合证据与适用边界，作者给出明确判断：{brief.core_message}"
        )
    section_strategy = str(payload.get("section_strategy") or "").strip()
    if not section_strategy:
        section_strategy = (
            f"{strategy['opening_goal']}；{strategy['progression_pattern']}；{strategy['ending_goal']}"
        )
    claims = list(dict.fromkeys([*brief.claims_to_label, *project_claims]))[:8]
    must_avoid = list(dict.fromkeys([*brief.must_avoid, "编造作者个人体验或未提供的使用经历", "把作者推断写成已验证事实"]))[:10]
    return brief.model_copy(
        update={
            "known_facts": known_facts,
            "project_claims": project_claims,
            "author_analysis": author_analysis,
            "author_conclusion": author_conclusion[:400],
            "section_strategy": section_strategy[:800],
            "claims_to_label": claims,
            "must_avoid": must_avoid,
        }
    )


# ---- 整篇章节递进检查与规划修复 ----


def _duplicate_pair_score(left: OutlineSection, right: OutlineSection) -> float:
    question = _text_similarity(left.reader_question, right.reader_question)
    message = _text_similarity(left.core_message, right.core_message)
    goal = _text_similarity(left.section_goal, right.section_goal)
    value = _text_similarity(left.reader_value, right.reader_value)
    score = round(0.35 * question + 0.35 * message + 0.2 * goal + 0.1 * value, 4)
    if question >= 0.86 and message >= 0.78:
        score = max(score, 0.9)
    elif message >= 0.84:
        score = max(score, 0.86)
    elif question >= 0.84 and max(message, goal) >= 0.62:
        score = max(score, 0.82)
    elif left.section_role == right.section_role and message >= 0.7:
        score = max(score, 0.78)
    return score


def _section_from_dict(data: dict[str, Any]) -> OutlineSection:
    return OutlineSection(
        id=str(data.get("id") or data.get("section_id") or ""),
        section_id=str(data.get("section_id") or data.get("id") or ""),
        index=int(data.get("index") or 1),
        section_title=str(data.get("section_title") or ""),
        section_role=str(data.get("section_role") or "custom"),
        reader_question=str(data.get("reader_question") or ""),
        key_message=str(data.get("key_message") or data.get("core_message") or ""),
        core_message=str(data.get("core_message") or data.get("key_message") or ""),
        section_goal=str(data.get("section_goal") or ""),
        reader_value=str(data.get("reader_value") or ""),
        evidence_ids=list(data.get("evidence_ids") or []),
        author_analysis=str(data.get("author_analysis") or ""),
        must_include=list(data.get("must_include") or []),
        must_avoid=list(data.get("must_avoid") or []),
        previous_section_dependency=str(data.get("previous_section_dependency") or ""),
        writing_direction=str(data.get("writing_direction") or ""),
        estimated_words=int(data.get("estimated_words") or 0),
        expected_word_budget=int(data.get("expected_word_budget") or 0),
    )


def _merge_sections(first: OutlineSection, second: OutlineSection) -> OutlineSection:
    def _longer(a: str, b: str) -> str:
        return a if len(a) >= len(b) else b

    must_include = list(dict.fromkeys([*first.must_include, *second.must_include]))[:8]
    must_avoid = list(dict.fromkeys([*first.must_avoid, *second.must_avoid]))[:10]
    evidence_ids = list(dict.fromkeys([*first.evidence_ids, *second.evidence_ids]))[:8]
    return first.model_copy(
        update={
            "reader_question": _longer(first.reader_question, second.reader_question),
            "key_message": _longer(first.core_message, second.core_message),
            "core_message": _longer(first.core_message, second.core_message),
            "section_goal": _longer(first.section_goal, second.section_goal),
            "reader_value": "；".join(
                item for item in (first.reader_value, second.reader_value) if item
            )[:400],
            "author_analysis": "；".join(
                dict.fromkeys(
                    item for item in (first.author_analysis, second.author_analysis) if item
                )
            )[:800],
            "must_include": must_include,
            "must_avoid": must_avoid,
            "evidence_ids": evidence_ids,
            "estimated_words": first.expected_word_budget + second.expected_word_budget,
            "expected_word_budget": first.expected_word_budget + second.expected_word_budget,
        }
    )


def _replan_section_role(
    section: OutlineSection,
    *,
    article_type: ArticleType | str,
    brief: EditorialBrief,
    position: int,
    total: int,
    default_budget: bool = True,
) -> OutlineSection:
    definition = definition_for(article_type)
    blueprint = next(
        (item for item in definition.recommended_structure if item.role == section.section_role),
        None,
    )
    focus = blueprint.purpose if blueprint else f"完成 {section.section_role} 章节的独立任务"
    question = f"围绕「{section.section_title}」，{focus}？"
    message = f"本章独立回答：{focus}"
    data = fill_section_editorial_plan(
        {
            "section_title": section.section_title,
            "section_role": section.section_role,
            "reader_question": question,
            "core_message": message,
            "section_goal": focus,
            "reader_value": f"读完能判断 {focus}",
            "evidence_ids": section.evidence_ids,
            "must_include": [message],
            "must_avoid": section.must_avoid,
            "author_analysis": section.author_analysis,
            "estimated_words": section.expected_word_budget
            or (max(80, 1500 // max(1, total)) if default_budget else 0),
        },
        article_type=article_type,
        brief=brief,
        position=position,
        total=total,
        previous=None,
        default_budget=default_budget,
    )
    return _section_from_dict(data)


def _normalize_budgets(sections: list[OutlineSection], total_target: int) -> list[OutlineSection]:
    if not sections:
        return sections
    total_target = max(80 * len(sections), int(total_target or 0) or 1500)
    budgets = [max(80, section.expected_word_budget or section.estimated_words or 80) for section in sections]
    diff = total_target - sum(budgets)
    budgets[-1] = max(80, budgets[-1] + diff)
    if sum(budgets) != total_target:
        # 极端情况下把差额均摊到最后一章之外，仍保证章节预算 >= 80
        overflow = sum(budgets) - total_target
        for index in range(len(budgets) - 1, -1, -1):
            reducible = max(0, budgets[index] - 80)
            take = min(overflow, reducible)
            budgets[index] -= take
            overflow -= take
            if overflow <= 0:
                break
    return [
        section.model_copy(
            update={
                "estimated_words": budgets[index],
                "expected_word_budget": budgets[index],
            }
        )
        for index, section in enumerate(sections)
    ]


def _repair_dependencies(
    sections: list[OutlineSection],
    article_type: ArticleType | str,
    brief: EditorialBrief,
    *,
    default_budget: bool = True,
) -> list[OutlineSection]:
    repaired: list[OutlineSection] = []
    for index, section in enumerate(sections):
        previous = repaired[-1] if repaired else None
        data = fill_section_editorial_plan(
            section,
            article_type=article_type,
            brief=brief,
            position=index + 1,
            total=len(sections),
            previous=previous,
            default_budget=default_budget,
        )
        if previous is not None:
            dependency = data["previous_section_dependency"]
            # 若依赖只是泛化默认文本，确保它指向真实上一章而不是抽象模板
            if previous.section_title not in dependency and previous.core_message[:20] not in dependency:
                dependency = (
                    f"承接上一章《{previous.section_title}》的结论「{previous.core_message[:80]}」，"
                    f"继续回答「{data['reader_question'][:80]}」"
                )
                data["previous_section_dependency"] = dependency[:360]
        repaired.append(_section_from_dict(data))
    return repaired


def _reindex(sections: list[OutlineSection]) -> list[OutlineSection]:
    return [
        section.model_copy(
            update={
                "id": f"sec-{index}",
                "section_id": f"sec-{index}",
                "index": index,
            }
        )
        for index, section in enumerate(sections, start=1)
    ]


def evaluate_outline_progression(
    outline: ArticleOutline,
    brief: EditorialBrief,
    article_type: ArticleType | str,
    *,
    known_evidence_ids: set[str] | None = None,
) -> OutlineProgressionReport:
    """检查整篇文章的章节问题递进、重复任务、提前结论与结尾综合价值。"""
    strategy = planning_strategy_for(article_type)
    sections = list(outline.sections)
    issues: list[OutlineProgressionIssue] = []

    def add_issue(
        code: str,
        message: str,
        section_ids: list[str] | None = None,
        *,
        severity: str = "warning",
        suggestion: str = "",
        action: str = "",
    ) -> None:
        issues.append(
            OutlineProgressionIssue(
                issue_id=f"op-{len(issues) + 1}",
                code=code,
                severity=severity,
                section_ids=list(section_ids or []),
                message=message[:300],
                suggestion=suggestion[:300],
                action=action[:120],
            )
        )

    checks: dict[str, bool] = {
        "opening_has_real_question": bool(sections),
        "sections_progress": bool(sections),
        "no_duplicate_section_tasks": True,
        "no_duplicate_feature_intro": True,
        "no_premature_conclusion": True,
        "ending_adds_new_synthesis": bool(sections),
        "every_section_has_section_goal": True,
        "every_section_has_reader_value": True,
        "every_section_has_author_analysis": True,
        "evidence_allocated": True,
    }

    if not sections:
        add_issue("opening_missing_real_question", "大纲没有章节", [], severity="blocker")
        checks["opening_has_real_question"] = False
        checks["sections_progress"] = False
        checks["ending_adds_new_synthesis"] = False
        return OutlineProgressionReport(
            passed=False, checks=checks, issues=issues, summary="大纲为空，无法进行章节递进检查"
        )

    first = sections[0]
    if not _is_real_question(first.reader_question):
        checks["opening_has_real_question"] = False
        add_issue(
            "opening_missing_real_question",
            f"开篇章节《{first.section_title}》没有提出读者能识别的真实问题",
            [first.id],
            suggestion="把开篇 reader_question 改成目标读者在具体场景中会问的问题，不先给结论",
            action="replan_opening",
        )

    for index, section in enumerate(sections):
        if not section.section_goal.strip():
            checks["every_section_has_section_goal"] = False
            add_issue(
                "missing_section_goal",
                f"章节《{section.section_title}》缺少独立写作目的 section_goal",
                [section.id],
                suggestion="为本章写明要完成的唯一任务，避免与前文职责重叠",
                action="replan_section",
            )
        if not section.reader_value.strip():
            checks["every_section_has_reader_value"] = False
            add_issue(
                "missing_reader_value",
                f"章节《{section.section_title}》没有说明读者读完获得什么",
                [section.id],
                suggestion="补充具体读者收益，不能只重复核心观点",
                action="replan_section",
            )
        if len(section.author_analysis.strip()) < 8:
            checks["every_section_has_author_analysis"] = False
            add_issue(
                "missing_author_analysis",
                f"章节《{section.section_title}》缺少作者独立分析要求",
                [section.id],
                suggestion="写明本章作者要提供的取舍、代价、反方或适用条件分析",
                action="replan_section",
            )
        if known_evidence_ids is not None:
            invalid = [eid for eid in section.evidence_ids if eid not in known_evidence_ids]
            if invalid:
                checks["evidence_allocated"] = False
                add_issue(
                    "invalid_evidence",
                    f"章节《{section.section_title}》引用了不存在的证据 ID：{', '.join(invalid[:3])}",
                    [section.id],
                    severity="blocker",
                    suggestion="只保留实际存在的 Evidence ID，并重新分配章节证据",
                    action="fix_evidence",
                )
        if index > 0:
            dependency = section.previous_section_dependency.strip()
            if not dependency or dependency in ("无", "（无）") or len(dependency) < 4:
                checks["sections_progress"] = False
                add_issue(
                    "weak_section_progression",
                    f"章节《{section.section_title}》没有说明与上一章的递进关系",
                    [sections[index - 1].id, section.id],
                    suggestion="写明本章承接上一章哪个结论、补充哪一类新信息",
                    action="replan_dependency",
                )

    for left_index, left in enumerate(sections):
        for right in sections[left_index + 1 :]:
            question_sim = _text_similarity(left.reader_question, right.reader_question)
            message_sim = _text_similarity(left.core_message, right.core_message)
            goal_sim = _text_similarity(left.section_goal, right.section_goal)
            duplicate_score = _duplicate_pair_score(left, right)
            same_role = left.section_role == right.section_role
            threshold = 0.72 if same_role else 0.82
            if duplicate_score >= threshold and (
                question_sim >= 0.62 or message_sim >= 0.62 or same_role and goal_sim >= 0.62
            ):
                checks["no_duplicate_section_tasks"] = False
                checks["sections_progress"] = False
                code = "duplicate_feature_intro" if same_role else "duplicate_section_task"
                if same_role:
                    checks["no_duplicate_feature_intro"] = False
                add_issue(
                    code,
                    (
                        f"章节《{left.section_title}》与《{right.section_title}》"
                        f"的读者问题/核心观点高度相似（相似度 {duplicate_score:.2f}）"
                    ),
                    [left.id, right.id],
                    suggestion="合并重复章节，或让后一章承担不同读者问题与独立读者价值",
                    action="merge_or_replan",
                )
            if same_role and left.section_role != "custom" and message_sim >= 0.66:
                checks["no_duplicate_feature_intro"] = False
                add_issue(
                    "duplicate_feature_intro",
                    f"同一角色章节《{left.section_title}》与《{right.section_title}》重复介绍相同功能",
                    [left.id, right.id],
                    suggestion="保留一个章节解释该功能，另一个章节改为新的证据、代价或读者行动",
                    action="merge_or_replan",
                )

    conclusion_roles = set(strategy.get("conclusion_roles") or ())
    final_section = sections[-1]
    opening_message = first.core_message
    for index, section in enumerate(sections):
        if (
            index <= max(0, len(sections) - 3)
            and section.section_role in conclusion_roles
        ):
            checks["no_premature_conclusion"] = False
            add_issue(
                "premature_conclusion",
                f"结论性章节《{section.section_title}》出现过早，后文没有新的递进空间",
                [section.id],
                suggestion="把结论角色移到结尾，或把本章改为提出证据与判断条件",
                action="reorder_or_replan",
            )
        if index < len(sections) - 1:
            similarity = _text_similarity(section.core_message, final_section.core_message)
            if similarity >= 0.76 and (
                _CONCLUSION_MARK_RE.search(section.core_message)
                or section.section_role in conclusion_roles
                or final_section.section_role in conclusion_roles
            ):
                checks["no_premature_conclusion"] = False
                add_issue(
                    "premature_conclusion",
                    f"章节《{section.section_title}》提前给出与结尾相同的结论",
                    [section.id, final_section.id],
                    suggestion="把最终判断留给结尾，本章只提供支撑结论的事实或分析",
                    action="replan_section",
                )

    ending_opening_sim = _text_similarity(final_section.core_message, opening_message)
    ending_any_sim = max(
        (
            _text_similarity(final_section.core_message, section.core_message)
            for section in sections[:-1]
        ),
        default=0.0,
    )
    if (
        ending_opening_sim >= 0.68
        or ending_any_sim >= 0.78
        or _text_similarity(final_section.reader_question, first.reader_question) >= 0.82
    ):
        checks["ending_adds_new_synthesis"] = False
        add_issue(
            "ending_repeats_opening",
            f"结尾章节《{final_section.section_title}》复述了前文/开头的结论，没有新增综合判断",
            [first.id, final_section.id],
            suggestion="结尾给出新的综合判断、适用条件或后续观察，不复述开头",
            action="replan_ending",
        )
    elif not final_section.reader_value.strip() or not final_section.author_analysis.strip():
        checks["ending_adds_new_synthesis"] = False
        add_issue(
            "ending_repeats_opening",
            f"结尾章节《{final_section.section_title}》缺少独立读者价值或综合判断",
            [final_section.id],
            suggestion="补充新的综合判断和适用边界，而非重复前文",
            action="replan_ending",
        )

    all_evidence = [eid for section in sections for eid in section.evidence_ids]
    if known_evidence_ids and not all_evidence:
        checks["evidence_allocated"] = False
        add_issue(
            "invalid_evidence",
            "全文没有任何章节分配证据 ID，章节内容无法追溯",
            [section.id for section in sections],
            suggestion="为每个章节分配至少一个与本章读者问题相关的真实证据 ID",
            action="assign_evidence",
        )

    passed = all(checks.values())
    summary = (
        "章节递进检查通过：开篇问题、独立章节任务、无提前结论、结尾综合判断与作者分析均已具备"
        if passed
        else f"章节递进检查发现 {len(issues)} 个问题，需合并/重排或重规划"
    )
    return OutlineProgressionReport(
        passed=passed,
        checks=checks,
        issues=issues,
        summary=summary,
    )


def plan_outline_progressively(
    outline: ArticleOutline,
    brief: EditorialBrief,
    article_type: ArticleType | str,
    *,
    known_evidence_ids: set[str] | None = None,
    normalize_budget: bool = True,
) -> ArticleOutline:
    """规划阶段确定性补齐章节计划、合并重复章节、重规划缺失独立任务的章节并返回递进报告。

    `normalize_budget=False`（自由写作模式）时不把章节预算强行归一到目标字数，
    estimated_words 只保留模型的自然估计，避免为了凑总字数分配篇幅。
    """
    strategy = planning_strategy_for(article_type)
    total_target = (
        int(
            outline.total_target_words
            or sum(
                section.estimated_words or section.expected_word_budget
                for section in outline.sections
            )
            or 1500
        )
        if normalize_budget
        else 0
    )
    sections: list[OutlineSection] = []
    for index, section in enumerate(outline.sections):
        data = fill_section_editorial_plan(
            section,
            article_type=article_type,
            brief=brief,
            position=index + 1,
            total=len(outline.sections),
            previous=sections[-1] if sections else None,
            known_evidence_ids=known_evidence_ids,
            default_budget=normalize_budget,
        )
        sections.append(_section_from_dict(data))

    merged_ids: list[str] = []
    replanned_ids: list[str] = []
    # 1) 合并同一角色/非必要角色的重复章节；必要角色冲突时把后一章重新规划为独立任务
    required_roles = set(definition_for(article_type).required_sections)
    changed = True
    guard = 0
    while changed and guard < 20:
        changed = False
        guard += 1
        for left_index in range(len(sections)):
            for right_index in range(left_index + 1, len(sections)):
                left, right = sections[left_index], sections[right_index]
                score = _duplicate_pair_score(left, right)
                same_role = left.section_role == right.section_role
                threshold = 0.72 if same_role else 0.82
                question_sim = _text_similarity(left.reader_question, right.reader_question)
                message_sim = _text_similarity(left.core_message, right.core_message)
                if score < threshold or not (
                    question_sim >= 0.62
                    or message_sim >= 0.62
                    or same_role and _text_similarity(left.section_goal, right.section_goal) >= 0.62
                ):
                    continue
                can_merge = same_role or right.section_role not in required_roles
                if can_merge:
                    merged = _merge_sections(left, right)
                    sections[left_index] = merged
                    merged_ids.append(right.id or right.section_id)
                    sections.pop(right_index)
                else:
                    sections[right_index] = _replan_section_role(
                        right,
                        article_type=article_type,
                        brief=brief,
                        position=right_index + 1,
                        total=len(sections),
                        default_budget=normalize_budget,
                    )
                    replanned_ids.append(right.id or right.section_id)
                changed = True
                break
            if changed:
                break

    # 2) 结论角色过早出现时，将结论角色重排到最后；如果存在多个结论角色，保留最后一个
    conclusion_roles = set(strategy.get("conclusion_roles") or ())
    if conclusion_roles:
        early_conclusions = [
            (index, section)
            for index, section in enumerate(sections)
            if (
                section.section_role in conclusion_roles
                and index <= max(0, len(sections) - 3)
            )
        ]
        for _, section in early_conclusions:
            # 只重排仍会提前泄露结论的章节（其核心观点与后文结论相近或位于前 2/3）
            remaining = [item for item in sections if item.id != section.id]
            sections = [*remaining, section]
            replanned_ids.append(section.id or section.section_id)

    # 3) 结尾复述开头/前文时，重规划结尾为新的综合判断
    if len(sections) >= 2:
        first, last = sections[0], sections[-1]
        ending_sim = max(
            _text_similarity(last.core_message, first.core_message),
            _text_similarity(last.reader_question, first.reader_question),
            max(
                (
                    _text_similarity(last.core_message, section.core_message)
                    for section in sections[:-1]
                ),
                default=0.0,
            ),
        )
        if ending_sim >= 0.68:
            data = fill_section_editorial_plan(
                {
                    "id": last.id,
                    "section_id": last.section_id,
                    "index": last.index,
                    "section_title": last.section_title,
                    "section_role": last.section_role,
                    "reader_question": "综合前文证据，读者应如何判断并在什么条件下行动？",
                    "core_message": (
                        f"综合判断：{brief.author_conclusion or brief.desired_reader_action or brief.reader_payoff}"
                    ),
                    "section_goal": planning_strategy_for(article_type)["ending_goal"],
                    "reader_value": (
                        "读完能形成新的综合判断："
                        f"{(brief.author_conclusion or brief.desired_reader_action or brief.reader_payoff)[:120]}"
                    ),
                    "author_analysis": last.author_analysis,
                    "evidence_ids": last.evidence_ids,
                    "must_include": [f"给出综合判断：{brief.author_conclusion or brief.reader_payoff}"],
                    "must_avoid": last.must_avoid,
                    "previous_section_dependency": last.previous_section_dependency,
                    "estimated_words": last.expected_word_budget,
                },
                article_type=article_type,
                brief=brief,
                position=len(sections),
                total=len(sections),
                previous=sections[-2] if len(sections) > 1 else None,
                known_evidence_ids=known_evidence_ids,
                default_budget=normalize_budget,
            )
            sections[-1] = _section_from_dict(data)
            replanned_ids.append(last.id or last.section_id)

    sections = _reindex(sections)
    sections = _repair_dependencies(
        sections, article_type, brief, default_budget=normalize_budget
    )
    if normalize_budget:
        sections = _normalize_budgets(sections, total_target)
    updated = outline.model_copy(
        update={
            "sections": sections,
            "total_target_words": (
                sum(section.expected_word_budget for section in sections)
                if normalize_budget
                else 0
            ),
        }
    )
    report = evaluate_outline_progression(
        updated,
        brief,
        article_type,
        known_evidence_ids=known_evidence_ids,
    )
    report = report.model_copy(
        update={
            "merged_section_ids": list(dict.fromkeys(merged_ids)),
            "replanned_section_ids": list(dict.fromkeys(replanned_ids)),
        }
    )
    return updated.model_copy(update={"progression_report": report})


# ---- 写作后的章节内容增量检查 ----


def _content_facets(
    sentences: list[str],
    prior_sentences: list[str],
) -> dict[str, list[str]]:
    new_facts: list[str] = []
    new_viewpoints: list[str] = []
    new_explanations: list[str] = []
    new_actions: list[str] = []
    seen: set[str] = set()
    for sentence in sentences:
        key = re.sub(r"\s+", "", sentence)[:80]
        if key in seen:
            continue
        seen.add(key)
        if _is_repeated_sentence(sentence, prior_sentences):
            continue
        if _FACT_MARK_RE.search(sentence) or _NUMBER_RE.search(sentence):
            new_facts.append(sentence[:200])
        if _OPINION_MARK_RE.search(sentence) or _AUTHOR_MARK_RE.search(sentence):
            new_viewpoints.append(sentence[:200])
        if _EXPLAIN_MARK_RE.search(sentence):
            new_explanations.append(sentence[:200])
        if _ACTION_MARK_RE.search(sentence):
            new_actions.append(sentence[:200])
    return {
        "new_facts": new_facts,
        "new_viewpoints": new_viewpoints,
        "new_explanations": new_explanations,
        "new_reader_actions": new_actions,
    }


def _has_author_analysis_sentence(sentences: list[str], prior_sentences: list[str]) -> bool:
    for sentence in sentences:
        if not _AUTHOR_MARK_RE.search(sentence):
            continue
        if not _is_repeated_sentence(sentence, prior_sentences):
            return True
    return False


def _section_similarity(
    section: DraftSection,
    prior: list[DraftSection],
) -> tuple[float, list[str], list[str]]:
    if not prior:
        return 0.0, [], []
    current_sentences = _sentences(section.content)
    best = 0.0
    repeated_of: list[str] = []
    prior_sentences: list[str] = []
    for old in prior:
        prior_sentences.extend(_sentences(old.content))
    if current_sentences and prior_sentences:
        best_sentence = max(
            _sig_similarity(sentence, old)
            for sentence in current_sentences
            for old in prior_sentences
        )
        best = max(best, best_sentence * 0.9)
    current_content = re.sub(r"\s+", "", section.content or "")
    prior_content = re.sub(r"\s+", "", "".join(old.content or "" for old in prior))
    if current_content and prior_content:
        whole_ratio = difflib.SequenceMatcher(
            None, current_content[:1500], prior_content[:1500], autojunk=False
        ).ratio()
        whole_tokens_current, whole_tokens_prior = _tokens(section.content), _tokens(
            "".join(old.content or "" for old in prior)
        )
        whole_jaccard = 0.0
        if whole_tokens_current and whole_tokens_prior:
            whole_jaccard = len(whole_tokens_current & whole_tokens_prior) / max(
                1, len(whole_tokens_current | whole_tokens_prior)
            )
        best = max(best, whole_ratio * 0.72, whole_jaccard * 0.78)
    for old in prior:
        summary_sim = max(
            _text_similarity(
                section.core_message or section.key_message or section.title,
                old.core_message or old.key_message or old.title,
            ),
            _text_similarity(
                section.section_goal or section.writing_goal,
                old.section_goal or old.writing_goal,
            ),
            _text_similarity(
                section.reader_value or section.writing_goal,
                old.reader_value or old.writing_goal,
            ),
        )
        content_sim = 0.0
        old_sentences = _sentences(old.content)
        if current_sentences and old_sentences:
            content_sim = max(
                _sig_similarity(sentence, old_sentence)
                for sentence in current_sentences
                for old_sentence in old_sentences
            )
        combined = max(summary_sim * 0.75 + content_sim * 0.25, content_sim * 0.9)
        best = max(best, combined)
        if combined >= 0.62 or content_sim >= 0.78 or summary_sim >= 0.72:
            repeated_of.append(old.id)
    return round(min(1.0, best), 2), repeated_of, prior_sentences


def _goal_alignment(section: DraftSection, outline_section: OutlineSection) -> float:
    goal_tokens = _tokens(
        f"{outline_section.section_goal} {outline_section.reader_question} "
        f"{outline_section.core_message} {outline_section.reader_value}"
    )
    content_tokens = _tokens(section.content)
    if not goal_tokens or not content_tokens:
        return 0.0
    return round(len(goal_tokens & content_tokens) / max(1, len(goal_tokens)), 2)


def evaluate_section_increment(
    section: DraftSection,
    prior_sections: list[DraftSection],
    outline_section: OutlineSection,
    *,
    evidence_ids_used_before: set[str] | None = None,
    ledger: list[FactLedgerEntry] | None = None,
) -> SectionIncrementCheck:
    """结合章节目标、语义单元、证据与新增信息类别判断章节是否有独立内容增量。"""
    sentences = _sentences(section.content)
    similarity, repeated_of, prior_sentences = _section_similarity(section, prior_sections)
    facets = _content_facets(sentences, prior_sentences)
    prior_evidence = set(evidence_ids_used_before or set())
    for old in prior_sections:
        prior_evidence.update(old.evidence_ids)
    new_evidence = [eid for eid in section.evidence_ids if eid not in prior_evidence]
    if ledger:
        for entry in ledger:
            if entry.section_id == section.id:
                for eid in entry.evidence_ids:
                    if eid not in prior_evidence and eid not in new_evidence:
                        new_evidence.append(eid)
    has_author_analysis = _has_author_analysis_sentence(sentences, prior_sentences)
    new_count = sum(
        len(facets[key])
        for key in ("new_facts", "new_viewpoints", "new_explanations", "new_reader_actions")
    ) + len(new_evidence)
    if new_count == 0:
        status = "duplicate"
        has_increment = False
        reason = "未检测到新事实、新证据、新观点、新解释或新的读者行动信息，内容只是在复述前文"
    elif (
        similarity >= 0.8
        and not new_evidence
        and not facets["new_facts"]
        and not facets["new_reader_actions"]
        and len(facets["new_viewpoints"]) + len(facets["new_explanations"]) <= 1
    ):
        status = "low_increment"
        has_increment = False
        reason = (
            f"语义相似度 {similarity:.2f} 偏高，仅有少量换词复述，未提供足够独立读者价值"
        )
    else:
        status = "sufficient"
        has_increment = True
        reason = "检测到相对前文的新信息增量"
    goal_alignment = _goal_alignment(section, outline_section)
    if (
        status == "sufficient"
        and goal_alignment < 0.2
        and not new_evidence
        and not facets["new_facts"]
        and len(facets["new_viewpoints"]) <= 1
    ):
        status = "low_increment"
        has_increment = False
        reason = (
            f"内容与本章读者问题/写作目的对齐度仅 {goal_alignment:.2f}，"
            "虽有少量新句子但没有完成本章独立任务"
        )
    if status == "sufficient" and not has_author_analysis:
        reason = f"{reason}，但缺少作者独立分析（推断/取舍/代价/适用条件）"

    local_task: SectionRevisionTask | None = None
    if status != "sufficient" or not has_author_analysis:
        must_include = list(outline_section.must_include or [outline_section.core_message])
        if not has_author_analysis:
            must_include.append(f"作者分析：{outline_section.author_analysis[:160]}")
        repeated_excerpts = [
            sentence[:120]
            for sentence in sentences
            if _is_repeated_sentence(sentence, prior_sentences)
        ][:3]
        must_avoid = list(outline_section.must_avoid or [])
        must_avoid.extend(
            f"删除或改写与前文重复的句子：{excerpt}" for excerpt in repeated_excerpts
        )
        if repeated_of:
            must_avoid.append(f"不要复用章节 {', '.join(repeated_of)} 的同一观点/结论")
        instruction = (
            f"只修改章节 {section.id}《{section.title}》："
            f"{'重写为有独立增量的内容' if status != 'sufficient' else '补充作者独立分析'}。"
            f"必须回答读者问题「{outline_section.reader_question}」，交付读者价值「{outline_section.reader_value}」；"
            "优先补充前文没有的新事实/证据/解释或读者行动信息，作者分析必须标明推断性质，"
            "不能编造体验或证据之外的事实。"
        )
        local_task = SectionRevisionTask(
            task_id=f"lrt-{section.id}",
            section_id=section.id,
            section_title=section.title,
            task_type="local_section_revision",
            issue=(
                "low_increment"
                if status != "sufficient"
                else "missing_author_analysis"
            ),
            instruction=instruction[:600],
            must_include=list(dict.fromkeys(must_include))[:5],
            must_avoid=list(dict.fromkeys(item for item in must_avoid if item))[:8],
            evidence_ids=list(section.evidence_ids)[:6],
            author_analysis=outline_section.author_analysis[:400],
            priority="high" if status != "sufficient" else "normal",
        )
    return SectionIncrementCheck(
        section_id=section.id,
        section_title=section.title,
        status=status,
        has_increment=has_increment,
        new_facts=facets["new_facts"][:4],
        new_evidence_ids=list(dict.fromkeys(new_evidence))[:6],
        new_viewpoints=facets["new_viewpoints"][:4],
        new_explanations=facets["new_explanations"][:4],
        new_reader_actions=facets["new_reader_actions"][:4],
        repeated_of=repeated_of[:4],
        semantic_similarity=similarity,
        goal_alignment=goal_alignment,
        has_author_analysis=has_author_analysis,
        reason=reason,
        local_revision_task=local_task,
    )


def build_section_increment_report(
    sections: list[DraftSection],
    outline: ArticleOutline,
    *,
    ledger: list[FactLedgerEntry] | None = None,
) -> SectionIncrementReport:
    outline_by_id = {section.id: section for section in outline.sections}
    checks: list[SectionIncrementCheck] = []
    tasks: list[SectionRevisionTask] = []
    prior: list[DraftSection] = []
    prior_evidence: set[str] = set()
    for index, section in enumerate(sections):
        outline_section = outline_by_id.get(section.id)
        if outline_section is None and index < len(outline.sections):
            outline_section = outline.sections[index]
        if outline_section is None:
            outline_section = OutlineSection(
                id=section.id,
                section_id=section.id,
                index=section.index,
                section_title=section.title,
                section_role=section.section_role,
                reader_question="本章回答读者什么问题？",
                key_message=section.key_message or section.title,
                section_goal=section.writing_goal or section.title,
                reader_value="获得独立判断",
                evidence_ids=list(section.evidence_ids),
                author_analysis="作者分析：说明本章判断的依据、代价与边界",
                must_include=[section.key_message or section.title],
                must_avoid=["重复前文"],
            )
        check = evaluate_section_increment(
            section,
            prior,
            outline_section,
            evidence_ids_used_before=prior_evidence,
            ledger=ledger,
        )
        checks.append(check)
        if check.local_revision_task is not None:
            tasks.append(check.local_revision_task)
        prior.append(section)
        prior_evidence.update(section.evidence_ids)
    low_increment = any(check.status != "sufficient" for check in checks)
    summary = (
        f"章节增量检查：{len(checks)} 章，"
        f"{sum(1 for check in checks if check.status != 'sufficient')} 章需要局部修改，"
        f"返回 {len(tasks)} 个局部修改任务"
    )
    return SectionIncrementReport(
        sections=checks,
        local_revision_tasks=tasks,
        has_low_increment_sections=low_increment,
        summary=summary,
    )


def render_section_increment_report(report: SectionIncrementReport | None) -> str:
    if report is None:
        return "（本章节增量检查尚未运行）"
    lines = [report.summary]
    for check in report.sections:
        lines.append(
            f"- {check.section_id}《{check.section_title}》：{check.status}；"
            f"新事实 {len(check.new_facts)}，新证据 {len(check.new_evidence_ids)}，"
            f"新观点 {len(check.new_viewpoints)}，新解释 {len(check.new_explanations)}，"
            f"新读者行动 {len(check.new_reader_actions)}，相似度 {check.semantic_similarity:.2f}，"
            f"目标对齐 {check.goal_alignment:.2f}；{check.reason}"
        )
        if check.repeated_of:
            lines.append(f"  重复来源：{', '.join(check.repeated_of)}")
    return "\n".join(lines)


def render_local_revision_tasks(tasks: list[SectionRevisionTask]) -> str:
    if not tasks:
        return "（当前没有章节局部修改任务）"
    lines: list[str] = []
    for task in tasks:
        lines.append(
            f"- [{task.task_id}] 目标章节 {task.section_id}《{task.section_title}》"
            f"（{task.priority}）：{task.instruction}"
        )
        if task.must_include:
            lines.append(f"  必须包含：{'；'.join(task.must_include[:4])}")
        if task.must_avoid:
            lines.append(f"  必须避免：{'；'.join(task.must_avoid[:4])}")
        if task.evidence_ids:
            lines.append(f"  可用证据：{'、'.join(task.evidence_ids[:5])}")
        if task.author_analysis:
            lines.append(f"  作者分析：{task.author_analysis[:180]}")
    return "\n".join(lines)
