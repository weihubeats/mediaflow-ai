"""离线 Mock Provider：未配置真实模型时跑通新生成 Pipeline。

仅识别新的 `[mediaflow-stage:gen_*]` 阶段标记；关键数字只从 Prompt 证据中回填，
不编造素材之外的数据。真实写作质量由配置真实 Provider 决定。
"""

from __future__ import annotations

import asyncio
import json
import re

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult

_STAGE_RE = re.compile(r"\[mediaflow-stage:([a-zA-Z0-9_]+)\]")
_EVIDENCE_RE = re.compile(r"^\[(ev-\d+)\] \(([a-z_]+)/([a-z_]+)\)", re.MULTILINE)
_NUM_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?\s*(?:%|％|倍|秒|毫秒|ms|s|MB|GB|KB|万|亿))(?![A-Za-z0-9])")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_FENCE_RE = re.compile(r"```[\s\S]*?```")


# 离线 Mock 大纲结构：与 generation/article_types.py 的推荐结构保持一致。
# (role, section_title, reader_question, key_message, writing_direction, weight)
_MOCK_OUTLINE_PLANS: dict[str, list[tuple[str, str, str, str, str, float]]] = {
    "project_recommendation": [
        (
            'pain_point',
            '痛点开场',
            '我每天的工作里，哪里最卡？',
            '从真实开发场景切入，说明现有工具的痛点与为什么值得继续读',
            '用具体场景开场，不写宏观背景，控制在较短篇幅',
            0.7,
        ),
        (
            'positioning',
            '项目定位',
            '它到底是什么、为谁做的？',
            '项目定位、目标用户以及与现有方案的核心差异',
            '一句话说清定位，突出它和现有方案的区别',
            0.8,
        ),
        (
            'core_highlight',
            '核心亮点',
            '它有哪些真正有用的亮点？',
            '2-4 个有证据支持的核心亮点及其对读者的价值',
            '每个亮点讲清对读者意味着什么，避免功能清单式罗列',
            1.2,
        ),
        (
            'data_comparison',
            '数据对比',
            '它比现有方案好在哪里、数据口径是什么？',
            '用素材中的数据说明性能或效率差异并注明来源口径',
            '有数据就对比，注明项目方声称或实测；不把口径审计变成全文主线',
            1.0,
        ),
        (
            'getting_started',
            '上手步骤',
            '我怎么快速体验？',
            '读者能马上执行的安装、启动或首次使用步骤',
            '只写素材支持的步骤，命令完整，突出最短体验路径',
            1.0,
        ),
        (
            'technical_explainer',
            '技术解释',
            '它为什么能做到这些？',
            '解释关键实现或技术原理，说明亮点背后的机制',
            '聚焦与亮点相关的机制，不展开无关源码细节',
            1.0,
        ),
        (
            'recommendation',
            '推荐结论',
            '它值不值得我尝试？',
            '明确推荐判断、适合人群与注意事项',
            '给出清晰结论，用一两句说明局限即可',
            0.6,
        ),
    ],
    "project_introduction": [
        (
            'overview',
            '项目概览',
            '这个项目是什么、解决什么问题？',
            '用几句话说清项目定位与核心用途',
            '先给整体印象，再展开细节',
            0.8,
        ),
        (
            'background',
            '背景与定位',
            '它为什么出现、面向谁？',
            '项目背景、目标用户与同类差异',
            '交代背景但不要写成行业综述',
            1.0,
        ),
        (
            'core_capability',
            '核心能力',
            '它能做什么、不能做什么？',
            '主要功能、能力边界与典型能力组合',
            '能力与边界并列说明，引用证据',
            1.2,
        ),
        (
            'architecture',
            '工作原理与架构',
            '它是如何运作的？',
            '整体架构、关键模块与运行机制',
            '基于源码或结构证据，区分官方声明',
            1.2,
        ),
        (
            'usage_example',
            '使用场景与示例',
            '实际怎么用？',
            '典型使用场景、示例或工作流',
            '给出具体场景，不空泛',
            1.0,
        ),
        (
            'maturity',
            '成熟度与局限',
            '它现在成熟吗、有哪些限制？',
            '当前状态、生态支持、限制与适用边界',
            '局限要具体，不要空泛唱衰',
            0.8,
        ),
        (
            'summary',
            '总结',
            '它适合谁？',
            '总结项目定位与适合的人群',
            '简洁收束，给出判断',
            0.5,
        ),
    ],
    "technical_tutorial": [
        (
            'prerequisites',
            '目标与前置条件',
            '开始前需要准备什么？',
            '完成教程后能做什么以及所需环境、版本与知识',
            '列出可核对的前置条件',
            0.8,
        ),
        (
            'install_setup',
            '环境与安装',
            '怎么安装和配置？',
            '安装、配置和初始化步骤',
            '命令完整，只写素材支持的步骤',
            1.1,
        ),
        (
            'workflow_steps',
            '核心操作步骤',
            '具体怎么一步步操作？',
            '按顺序给出可执行操作、命令或代码',
            '每步说明目的与操作，保持可复现',
            1.6,
        ),
        (
            'verification',
            '验证结果',
            '怎么确认操作成功？',
            '每一步或最终的验证方法与预期结果',
            '给出明确预期输出或检查方式',
            1.0,
        ),
        (
            'troubleshooting',
            '常见问题与排错',
            '失败了怎么办？',
            '素材中明确的常见失败点与处理方式',
            '只写有依据的排错项',
            0.8,
        ),
        (
            'next_steps',
            '进阶用法与总结',
            '接下来还能做什么？',
            '下一步可做的扩展与回顾',
            '简短收束',
            0.5,
        ),
    ],
    "deep_analysis": [
        (
            'problem_scope',
            '问题与范围',
            '这篇分析要解决什么问题、结论适用范围是什么？',
            '界定分析对象、核心问题与结论适用范围',
            '明确范围与证据边界，不泛泛而谈',
            0.7,
        ),
        (
            'architecture_overview',
            '总体架构',
            '系统由哪些模块组成、如何协作？',
            '基于源码或结构证据说明模块划分与协作关系',
            '引用真实模块与源码位置',
            1.1,
        ),
        (
            'implementation_mechanism',
            '核心机制与实现',
            '核心机制在源码中是如何实现的？',
            '拆解关键模块、类或函数与实现机制',
            '聚焦关键路径，引用源码位置',
            1.6,
        ),
        (
            'evidence_verification',
            '数据与调用链验证',
            '这些机制和行为如何被验证？',
            '用测试、基准或调用链证据检验机制与数据口径',
            '区分官方声称与独立证据，注明数据口径',
            1.2,
        ),
        (
            'tradeoffs_limitations',
            '设计取舍与局限',
            '设计上做了哪些取舍、代价和边界是什么？',
            '分析设计取舍、代价、边界与证据未覆盖之处',
            '有依据地讨论取舍，不臆测',
            1.0,
        ),
        (
            'conclusion',
            '结论与适用边界',
            '最终能得出什么有证据支撑的结论？',
            '回答核心问题并给出有证据支撑的适用边界',
            '结论强度与证据匹配',
            0.7,
        ),
    ],
    "news_commentary": [
        (
            'event_facts',
            '事件要点',
            '到底发生了什么？',
            '用简洁语言交代事件核心事实、涉及对象与时间',
            '事实优先，不夹杂评论',
            0.9,
        ),
        (
            'timeline',
            '背景与脉络',
            '这件事的来龙去脉是什么？',
            '事件背景、前因与此前进展',
            '只写有来源的时间线',
            1.0,
        ),
        (
            'fact_check',
            '关键细节核实',
            '哪些是已确认事实、哪些还是说法？',
            '区分已确认事实、项目方说法与待核实信息',
            '明确标注核实状态',
            0.9,
        ),
        (
            'impact',
            '影响分析',
            '它会影响谁、影响多大？',
            '对读者、行业或生态的具体影响',
            '影响要落到具体对象与场景',
            1.2,
        ),
        (
            'opinion',
            '观点与判断',
            '这件事应该怎么看？',
            '给出有论据的评论判断并回应可能的反方观点',
            '事实与观点分离，论据紧跟判断',
            1.0,
        ),
        (
            'follow_up',
            '后续关注',
            '接下来该关注什么？',
            '列出值得关注的信号、版本或问题',
            '给出可观察的具体信号',
            0.6,
        ),
    ],
    "comparison": [
        (
            'selection_problem',
            '选型问题与对比对象',
            '为什么比较、比较哪些方案？',
            '说明选型背景、对比对象与前提条件',
            '先定义问题，再列对象',
            0.7,
        ),
        (
            'comparison_dimensions',
            '对比维度与评价口径',
            '按什么维度、什么口径比较？',
            '定义统一对比维度、指标定义与数据口径',
            '维度与口径必须一致',
            0.9,
        ),
        (
            'capability_comparison',
            '核心能力对比',
            '各方案能力差异在哪里？',
            '按维度比较核心能力与限制',
            '逐维度对比，避免偏向',
            1.4,
        ),
        (
            'data_comparison',
            '性能、成本与生态对比',
            '性能和成本差异如何？',
            '对比性能、成本、生态与维护成本并注明来源',
            '数据口径清楚，不混用来源',
            1.2,
        ),
        (
            'scenario_fit',
            '各自适用场景',
            '每个方案分别适合谁？',
            '说明不同方案分别适合什么场景与团队',
            '把优缺点落到具体场景',
            1.0,
        ),
        (
            'selection_advice',
            '选型建议',
            '我该怎么选？',
            '给出有条件的选型结论与验证建议',
            '结论对应场景，列出需自行验证的指标',
            0.8,
        ),
    ],
    "summary": [
        (
            'one_line_overview',
            '一句话总览',
            '最重要的结论是什么？',
            '用一两句话给出最核心的结论',
            '结论前置',
            0.6,
        ),
        (
            'key_points',
            '核心要点',
            '有哪些关键要点？',
            '列出 3-6 个不重复的关键要点',
            '要点短而清晰，彼此不重复',
            1.4,
        ),
        (
            'key_facts',
            '关键事实与数据',
            '哪些事实和数字支撑这些要点？',
            '列出支撑要点的关键事实、数字与来源',
            '数字必须来自证据',
            1.1,
        ),
        (
            'changes',
            '变化与影响',
            '相比此前有什么变化？',
            '总结变化与影响对象',
            '只写素材中明确的变化',
            0.8,
        ),
        (
            'open_questions',
            '待确认问题',
            '还有哪些没确认？',
            '列出仍未确认或存在分歧的信息',
            '明确标注不确定',
            0.6,
        ),
        (
            'sources',
            '参考来源',
            '信息来源有哪些？',
            '列出素材与证据来源',
            '来源可追溯',
            0.4,
        ),
    ],
}

_MOCK_OUTLINE_TITLES: dict[str, str] = {
    "project_recommendation": "项目推荐",
    "project_introduction": "项目介绍",
    "technical_tutorial": "技术教程",
    "deep_analysis": "深度分析",
    "news_commentary": "新闻评论",
    "comparison": "产品技术对比",
    "summary": "信息总结",
}


def _line_value(prompt: str, label: str, default: str = "") -> str:
    match = re.search(rf"^{re.escape(label)}[：:]\s*(.+)$", prompt, re.MULTILINE)
    return match.group(1).strip() if match else default


def _int_value(prompt: str, label: str, default: int) -> int:
    value = _line_value(prompt, label)
    match = re.search(r"\d+", value)
    return int(match.group(0)) if match else default


def _field_value(prompt: str, label: str, default: str = "") -> str:
    """读取模板中的 `- 标签：值` / `标签：值` 字段。"""
    match = re.search(rf"{re.escape(label)}[：:]\s*(.+)$", prompt, re.MULTILINE)
    return match.group(1).strip() if match else default


def _evidence(prompt: str) -> list[dict[str, str]]:
    return [
        {"id": match.group(1), "type": match.group(2), "verification": match.group(3)}
        for match in _EVIDENCE_RE.finditer(prompt)
    ]


def _extract_json_block(prompt: str, start_marker: str, end_marker: str) -> dict:
    start = prompt.find(start_marker)
    if start < 0:
        return {}
    start += len(start_marker)
    end = prompt.find(end_marker, start)
    raw = prompt[start:end if end >= 0 else len(prompt)].strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", raw)
        if match:
            try:
                data = json.loads(match.group(0))
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                return {}
    return {}


class MockProvider(AIProvider):
    name = "mock"

    def __init__(self, *, model: str = "mock-1", delay_seconds: float = 0.01):
        self._model = model
        self._delay = delay_seconds

    @property
    def model(self) -> str:
        return self._model

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        await asyncio.sleep(self._delay)
        prompt = request.prompt
        match = _STAGE_RE.search(prompt)
        stage = match.group(1) if match else ""
        text = self._compose(stage, prompt)
        return GenerateResult(
            text=text,
            model=self._model,
            provider=self.name,
            input_tokens=len(prompt),
            output_tokens=len(text),
            finish_reason="stop",
        )

    async def health_check(self) -> dict:
        return {"ok": True, "message": "Mock provider 始终可用（离线演示模式）"}

    async def list_models(self) -> list[str]:
        return [self._model]

    def _compose(self, stage: str, prompt: str) -> str:
        handler = {
            "gen_research_analysis": self._research,
            "gen_angle_planning": self._angle,
            "gen_editorial_brief": self._brief,
            "gen_outline_generation": self._outline,
            "gen_title_planning": self._title_planning,
            "gen_title_finalization": self._title_finalization,
            "gen_article_drafting": self._draft,
            "gen_editorial_revision": self._revision,
            "gen_quick_take_rewrite": self._quick_take_rewrite,
            "gen_factual_validation": self._factual,
            "gen_editorial_quality": self._editorial_quality,
            "gen_platform_quality": self._platform_quality,
            "gen_quality_fix": self._quality_fix,
            "gen_paragraph_assist": self._paragraph_assist,
            "gen_trending_analyze": self._trending,
            "gen_trending_summary_zh": self._trending_summary_zh,
            "gen_titles": self._titles,
        }.get(stage)
        if handler is not None:
            return handler(prompt)
        return "OK"

    def _quick_take_rewrite(self, prompt: str) -> str:
        """轻量推荐重写：把初稿收回 4-6 个 H2 小节、约 1000 字。"""
        start = prompt.find("【初稿（需要重写，不是照抄）】")
        end = prompt.find("【可用事实清单", start + 1)
        draft = prompt[start:end] if start >= 0 and end > start else prompt
        sections = re.split(r"^##\s+", draft, flags=re.MULTILINE)[1:]
        parts: list[str] = []
        for raw in sections[:6]:
            lines = [line.strip() for line in raw.splitlines() if line.strip()]
            if not lines:
                continue
            title = lines[0][:40]
            body = "\n\n".join(lines[1:3]) or "这一节给出可核对的事实与判断。"
            parts.append(f"## {title}\n\n{body}")
        if not parts:
            parts = ["## 快速判断\n\n先给结论，再给可核对的事实与上手路径。"]
        content = "\n\n".join(parts)[:1400]
        for term in ("口径", "可核对", "验证清单", "项目方声称", "不能外推", "证据显示", "证据链"):
            content = content.replace(term, "")
        title = _field_value(prompt, "文章标题", "轻量推荐：值得试一次，但先验证")
        return json.dumps(
            {
                "title": title[:40],
                "content": content,
                "changes": [
                    {
                        "range": "全文",
                        "description": "重写为轻量推荐短文",
                        "reason": "压缩篇幅、合并小节、保留可核对事实",
                    }
                ],
            },
            ensure_ascii=False,
        )

    def _research(self, prompt: str) -> str:
        evidence = _evidence(prompt)
        source = [
            e
            for e in evidence
            if e["type"] in ("source_implementation", "test_evidence", "benchmark_evidence")
        ]
        official = [e for e in evidence if e["type"] == "official_claim"]
        areas = re.findall(r"^- ([a-z_]+)（", prompt, re.MULTILINE)
        preferred = next(
            (key for key in ("positioning", "overview", "problem_scope", "facts") if key in areas),
            areas[0] if areas else "positioning",
        )
        impl_area = next(
            (key for key in ("implementation", "architecture", "core_capabilities", "core_highlights") if key in areas),
            preferred,
        )
        findings: list[dict] = []
        if source:
            first = source[0]
            kind = {
                "source_implementation": "source_finding",
                "test_evidence": "test_finding",
                "benchmark_evidence": "benchmark_finding",
            }.get(first["type"], "source_finding")
            ids = [e["id"] for e in source[:2]]
            findings.append(
                {
                    "area": impl_area,
                    "claim": "采样源码显示项目包含可定位的实现文件，关键行为需结合对应模块阅读",
                    "evidence_ids": ids,
                    "confidence": 0.72,
                    "kind": kind,
                }
            )
        elif official:
            findings.append(
                {
                    "area": preferred,
                    "claim": "项目 README 对功能有明确自述，但当前素材缺少源码证据可核验",
                    "evidence_ids": [official[0]["id"]],
                    "confidence": 0.55,
                    "kind": "official_claim",
                }
            )
        if not evidence:
            return json.dumps({"findings": [], "unknowns": ["没有可用证据"]}, ensure_ascii=False)
        return json.dumps(
            {
                "findings": findings,
                "unknowns": [] if source else ["缺少源码实现证据"],
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _article_type_key(prompt: str) -> str:
        match = re.search(r"文章类型：[^\n]*（([a-z_]+)）", prompt)
        return match.group(1) if match else "project_recommendation"

    @staticmethod
    def _all_evidence_ids(prompt: str) -> list[str]:
        seen: list[str] = []
        for value in re.findall(r"\bev-\d+\b", prompt):
            if value not in seen:
                seen.append(value)
        return seen

    @staticmethod
    def _line_or_default(prompt: str, label: str, default: str) -> str:
        value = _line_value(prompt, label, default).strip()
        if not value or value.startswith("（"):
            return default
        return value

    def _angle(self, prompt: str) -> str:
        ids = self._all_evidence_ids(prompt)
        article_type = self._article_type_key(prompt)
        audience = self._line_or_default(prompt, "目标读者", "目标读者")
        content_goal = self._line_or_default(prompt, "发布目的", "帮助读者做出明确判断")
        if article_type == "deep_analysis":
            angle = "沿源码与证据拆解核心机制、设计取舍与代价"
            thesis = (
                "这篇文章聚焦一个明确的技术问题，沿架构、核心实现与验证证据展开，"
                "说明它为什么这样设计、代价是什么、在什么边界内适用。"
            )
            highlights = [
                "源码中可定位的关键模块与实现路径",
                "测试或基准证据可支撑的行为与相关口径",
            ]
            action = "判断该技术的设计取舍是否适用于自己的系统，并定位值得继续阅读的源码或证据"
            excluded = ["产品推荐语", "逐条功能清单", "未核实性能对比"]
        elif article_type == "project_recommendation":
            angle = "给正在选型的开发者一个明确判断：它解决什么问题、凭什么值得试、怎么快速上手"
            thesis = (
                "这篇文章从读者的真实场景出发，讲清它解决什么问题、核心亮点与证据、"
                "如何快速体验，并给出明确的推荐结论与适用边界。"
            )
            highlights = [
                "有证据支持的核心能力与使用价值",
                "素材中可追溯的对比或性能数据（含口径说明）",
            ]
            action = "判断是否值得尝试，并按上手步骤完成第一次体验"
            excluded = ["性能口径审计", "逐条功能清单", "以证据缺口审查为主线"]
        elif article_type == "technical_tutorial":
            angle = "按可复现的步骤带读者完成一次完整实践"
            thesis = "这篇文章给出前置条件、关键步骤、可执行命令与验证方法，让读者能够按步骤复现。"
            highlights = ["关键操作步骤与可运行命令", "每一步的验证方式与常见问题"]
            action = "按步骤完成一次可复现的实践"
            excluded = ["大段背景铺陈", "无法执行的伪命令"]
        elif article_type == "comparison":
            angle = "在统一口径下比较候选方案，帮读者按场景做选择"
            thesis = "这篇文章定义一致的评价维度与数据口径，比较各方案的能力与成本，并给出有条件的选型建议。"
            highlights = ["统一维度下的能力差异", "性能、成本与生态对比"]
            action = "根据自身场景确定首选方案并列出需要自行验证的指标"
            excluded = ["没有统一口径的数字对比", "偏袒式结论"]
        elif article_type == "news_commentary":
            angle = "讲清事件事实、背景与影响，并给出有依据的判断"
            thesis = "这篇文章先交代可核实的核心事实与脉络，再分析影响并给出有论据的评论。"
            highlights = ["事件核心事实与时间线", "对读者或生态的具体影响"]
            action = "快速理解事件影响，并知道接下来该关注什么"
            excluded = ["未经核实的传闻", "情绪化标题党"]
        elif article_type == "summary":
            angle = "用结构化要点帮读者快速掌握核心信息"
            thesis = "这篇文章把素材浓缩为一句话总览、核心要点与关键事实，并标明待确认问题。"
            highlights = ["核心要点与关键事实", "变化、影响与待确认问题"]
            action = "用最短时间掌握核心要点与待确认问题"
            excluded = ["素材外的推断", "过度展开论证"]
        else:
            angle = "系统介绍项目是什么、能做什么、如何运作与当前成熟度"
            thesis = "这篇文章帮助初次接触的读者建立项目整体认识，并说清能力边界与当前状态。"
            highlights = ["项目定位与核心能力", "架构、使用场景与成熟度"]
            action = "建立对项目的整体认识，并决定是否进一步了解"
            excluded = ["营销式推荐排名", "无证据功能罗列"]
        return json.dumps(
            {
                "angle": angle,
                "thesis": thesis,
                "target_reader": audience,
                "reader_pain": "信息很多但难以判断是否与自己有关、是否值得投入时间",
                "core_value": f"帮助读者围绕「{content_goal}」形成清晰判断",
                "evidence_highlights": highlights,
                "publishing_purpose": content_goal,
                "reader_payoff": "读完能判断是否值得尝试以及下一步怎么做",
                "desired_reader_action": action,
                "caveats": [
                    "部分数据或功能说明来自项目方材料，引用时需保留口径与来源",
                    "适用边界需要结合读者自身场景确认",
                ],
                "hook": "从一个读者熟悉的真实使用场景切入",
                "excluded_angles": excluded,
                "key_evidence_ids": ids[:6],
            },
            ensure_ascii=False,
        )

    def _brief(self, prompt: str) -> str:
        ids = self._all_evidence_ids(prompt)
        angle_json = _extract_json_block(prompt, "选题角度：", "研究发现与需标注声称")
        angle = str(angle_json.get("angle") or "围绕目标读者关心的问题展开")
        thesis = str(angle_json.get("thesis") or "讲清价值、依据与适用边界")
        reader = str(angle_json.get("target_reader") or "目标读者")
        def group(start: int) -> list[str]:
            return ids[start : start + 2] or ids[:1]

        points = [
            {"id": "kp-1", "point": "它面向什么具体问题、读者为什么值得读", "evidence_ids": group(0)},
            {"id": "kp-2", "point": "关键能力与有证据支持的核心亮点", "evidence_ids": group(1)},
            {"id": "kp-3", "point": "如何上手或验证，以及适用边界", "evidence_ids": group(2)},
        ]
        return json.dumps(
            {
                "working_title": f"一篇讲清：{angle}"[:50],
                "target_reader": reader,
                "reader_problem": str(angle_json.get("reader_pain") or "不知道是否适合自己"),
                "reader_payoff": str(angle_json.get("reader_payoff") or "获得清晰判断"),
                "core_message": thesis,
                "article_angle": angle,
                "hook": str(angle_json.get("hook") or "从一个日常真实使用场景切入"),
                "key_points": points,
                "evidence_mapping": [
                    {"point_id": item["id"], "point": item["point"], "evidence_ids": item["evidence_ids"]}
                    for item in points
                ],
                "caveats": angle_json.get("caveats") or ["数据口径与适用边界需结合素材说明"],
                "desired_reader_action": str(
                    angle_json.get("desired_reader_action") or "根据自身需求决定下一步"
                ),
                "claims_to_label": [],
                "must_avoid": ["空洞背景铺陈", "未核实的数据断言"],
            },
            ensure_ascii=False,
        )

    def _outline(self, prompt: str) -> str:
        ids = self._all_evidence_ids(prompt)
        # 自由写作模式（不限字数）没有固定目标，Mock 用一个适中总量保证离线链路可跑
        free_mode = "不限字数" in prompt
        target = _int_value(prompt, "目标篇幅", 0) or (600 if free_mode else 1500)
        article_type = self._article_type_key(prompt)
        plan = _MOCK_OUTLINE_PLANS.get(article_type, _MOCK_OUTLINE_PLANS["project_recommendation"])
        total_weight = sum(item[5] for item in plan) or 1.0
        sections = []
        for index, (role, title, question, message, direction, weight) in enumerate(plan, start=1):
            start = min(index - 1, max(0, len(ids) - 1))
            section_ids = ids[start : start + 2] or ids[:1]
            sections.append(
                {
                    "section_title": title,
                    "section_role": role,
                    "reader_question": question,
                    "key_message": message,
                    "evidence_ids": section_ids,
                    "writing_direction": direction,
                    "estimated_words": max(80, int(target * weight / total_weight)),
                }
            )
        label = _MOCK_OUTLINE_TITLES.get(article_type, "文章")
        working_title = f"{label}：一篇文章讲清核心价值与边界"
        return json.dumps(
            {"working_title": working_title, "title": working_title, "sections": sections},
            ensure_ascii=False,
        )

    def _draft(self, prompt: str) -> str:
        section_id = _field_value(prompt, "章节 ID", "sec-1")
        title = _field_value(prompt, "章节标题", "正文")
        index_text = _field_value(prompt, "章节序号", "1")
        try:
            index = max(1, int(re.search(r"\d+", index_text).group(0)))
        except (AttributeError, ValueError):
            index = 1
        budget_text = _field_value(prompt, "本章字数预算", "") or _field_value(
            prompt, "本章篇幅", ""
        )
        budget_match = re.search(r"\d+", budget_text)
        if budget_match:
            target_chars = int(budget_match.group(0))
        else:
            expected = re.search(r'"expected_word_budget"\s*:\s*(\d+)', prompt)
            target_chars = int(expected.group(1)) if expected else 300
        target_chars = max(60, int(target_chars * 0.85))
        evidence = _evidence(prompt)
        _ = evidence
        excerpt_lines = [
            line.strip()
            for line in prompt.splitlines()
            if (line.strip().startswith("摘录：") or line.strip().startswith("内容："))
            and len(line.strip()) > 12
        ]
        numbers: list[str] = []
        for line in excerpt_lines:
            for match in _NUM_RE.finditer(line):
                token = match.group(0).strip()
                if token not in numbers:
                    numbers.append(token)
        section_role = _field_value(prompt, "章节角色", "")
        reader_question = _field_value(prompt, "读者问题", "")
        core_message = _field_value(prompt, "本章核心观点", "")
        section_goal = _field_value(prompt, "本章写作目的", "")
        reader_value = _field_value(prompt, "本章读者价值", "")
        author_analysis = _field_value(prompt, "作者独立分析要求", "")
        content = self._mock_section_content(
            title,
            index,
            target_chars,
            excerpt_lines,
            numbers,
            1,
            section_role=section_role,
            reader_question=reader_question,
            core_message=core_message,
            section_goal=section_goal,
            reader_value=reader_value,
            author_analysis=author_analysis,
        )
        return json.dumps({"id": section_id, "content": content}, ensure_ascii=False)

    @staticmethod
    def _mock_section_content(
        title: str,
        index: int,
        target_chars: int,
        excerpt_lines: list[str],
        numbers: list[str],
        total_sections: int,
        *,
        section_role: str = "",
        reader_question: str = "",
        core_message: str = "",
        section_goal: str = "",
        reader_value: str = "",
        author_analysis: str = "",
    ) -> str:
        evidence_text = " ".join(excerpt_lines)

        def _sanitize(value: str) -> str:
            clean = re.sub(r"\s+", " ", value or "").strip()
            clean = re.sub(r"[；;]", "，", clean)

            def _replace_number(match: re.Match[str]) -> str:
                token = match.group(0)
                digits = re.findall(r"\d+(?:\.\d+)?", token)
                if digits and all(digit in evidence_text for digit in digits):
                    return token
                return "若干"

            clean = re.sub(
                r"\d+(?:\.\d+)?(?:\s*[-~]\s*\d+(?:\.\d+)?)?\s*"
                r"(?:%|％|倍|秒|毫秒|ms|MB|GB|KB|个|条|种|步|分钟|小时)",
                _replace_number,
                clean,
            )
            return clean

        def _clip(value: str, limit: int = 90) -> str:
            clean = _sanitize(value)
            if not clean:
                return ""
            return clean if len(clean) <= limit else clean[: limit - 1].rstrip() + "…"

        title_clean = _clip(title, 28) or "当前章节"
        question = _clip(reader_question, 55).rstrip("？?") or "这一节要解决什么"
        core = _clip(core_message, 70) or f"围绕「{title_clean}」给出清晰判断"
        goal = _clip(section_goal, 55) or "说明本章的独立价值与边界"
        value = _clip(reader_value, 70)
        author = re.sub(r"^作者分析[：:]\s*", "", (author_analysis or "").strip())
        author = re.sub(r"[；;]?必须标明推断性质.*$", "", author).strip("；;。 ")
        author = _clip(author or f"围绕「{title_clean}」说明判断依据、代价与适用边界", 60)
        paragraphs: list[str] = []
        if index == 1:
            paragraphs.append(
                "先看一个很具体的场景：你正准备开始手头的工作，却被一个看似不起眼的问题卡住。"
            )
        else:
            lead_patterns = [
                f"在「{title_clean}」这一节，先回答读者问题：{question}？",
                f"进入「{title_clean}」后，需要先弄清楚：{question}？",
                f"「{title_clean}」这一节的读者问题是：{question}？",
                f"围绕「{title_clean}」，核心要回答：{question}？",
                f"读「{title_clean}」之前，先带着这个问题：{question}？",
                f"从「{title_clean}」切入，首先要明确：{question}？",
                f"「{title_clean}」要解决的疑问是：{question}？",
                f"这一节围绕「{title_clean}」回答：{question}？",
                f"谈到「{title_clean}」，先看读者关心的问题：{question}？",
                f"对「{title_clean}」，本节重点回答：{question}？",
                f"在「{title_clean}」部分，读者需要知道：{question}？",
                f"「{title_clean}」这一部分先解决：{question}？",
            ]
            paragraphs.append(lead_patterns[(index - 2) % len(lead_patterns)])
        paragraphs.append(f"我的判断是：{core}，围绕「{title_clean}」的取舍在于{goal}。")
        author_patterns = [
            f"作者分析（{title_clean}）：{author}。",
            f"结合「{title_clean}」的读者问题「{question}」，我的判断依据是：{author}。",
            f"对「{title_clean}」来说，从取舍角度看，{author}。",
            f"围绕「{title_clean}」，作者分析认为：{author}。",
            f"「{title_clean}」这一节里，我更关注的代价与边界是：{author}。",
            f"从「{title_clean}」的读者问题出发，作者分析是：{author}。",
            f"作者对「{title_clean}」的判断依据在于：{author}。",
            f"关于「{title_clean}」，作者分析给出的取舍是：{author}。",
            f"就「{title_clean}」而言，作者分析强调的是：{author}。",
            f"在「{title_clean}」的讨论中，作者分析指出：{author}。",
            f"「{title_clean}」的作者分析可以概括为：{author}。",
            f"从取舍与边界看「{title_clean}」：{author}。",
        ]
        paragraphs.append(author_patterns[(index - 1) % len(author_patterns)])
        value_patterns = [
            f"读完「{title_clean}」后，你可以据此判断自己的场景是否适用。",
            f"「{title_clean}」这一节的结论，可以直接拿来对照你的实际流程。",
            f"看完「{title_clean}」，你应该能给出自己的取舍答案。",
            f"对「{title_clean}」读完后，可以把判断落到下一步行动里。",
            f"把「{title_clean}」的判断带回自己的项目，先检查边界是否匹配。",
            f"读「{title_clean}」这一节时，重点是把结论转成可验证的选择。",
            f"「{title_clean}」看完之后，适合用一个小场景验证自己的判断。",
            f"针对「{title_clean}」，读者最终需要带走的是清晰的取舍依据。",
            f"理解「{title_clean}」之后，你可以把它与现有方案逐项对照。",
            f"「{title_clean}」的价值不在结论本身，而在帮你确认适用条件。",
            f"读完「{title_clean}」，你应当能说出采用或不采用的依据。",
            f"把「{title_clean}」放回读者问题里，判断会落到具体行动上。",
        ]
        is_conclusion_section = section_role in {
            "recommendation",
            "summary",
            "conclusion",
            "verdict",
        } or any(marker in title for marker in ("结论", "总结", "推荐"))
        if index == 1 or is_conclusion_section:
            paragraphs.append(value_patterns[(index - 1) % len(value_patterns)])
        if index == 1 and excerpt_lines:
            excerpt = excerpt_lines[0]
            for prefix in ("摘录：", "内容："):
                if excerpt.startswith(prefix):
                    excerpt = excerpt[len(prefix):].strip()
                    break
            if len(excerpt) > 100:
                excerpt = excerpt[:100].rstrip() + "…"
            if excerpt:
                paragraphs.append(f"从素材能看到的具体线索是：{excerpt}")
        if numbers:
            token = numbers[(index - 1) % len(numbers)]
            number_patterns = [
                f"素材中明确提到的数字是 {token}，放到「{title_clean}」里要结合原始口径理解。",
                f"「{title_clean}」这一节引用的证据数字是 {token}，不能脱离条件单独解读。",
                f"回到证据，{token} 这个数字用于说明「{title_clean}」的关键判断。",
                f"证据给出的 {token} 是理解「{title_clean}」的重要依据，但仍要注意适用条件。",
                f"在「{title_clean}」这部分，素材数据 {token} 只能放在原始口径下理解。",
                f"「{title_clean}」涉及的数字线索是 {token}，它来自素材而不是额外推断。",
                f"把 {token} 与「{title_clean}」对照时，需要同时看清比较对象和测试条件。",
                f"素材中的 {token} 为「{title_clean}」提供了量化线索，但不能写成普遍结论。",
                f"围绕「{title_clean}」，可核验的数字是 {token}，其余判断仍需证据支持。",
                f"「{title_clean}」引用的 {token} 应保留来源口径，避免脱离上下文比较。",
                f"读到 {token} 时，可以把它当作「{title_clean}」的线索而不是绝对承诺。",
                f"对「{title_clean}」而言，{token} 这个证据数字需要和条件一起理解。",
            ]
            paragraphs.append(number_patterns[(index - 1) % len(number_patterns)])
        is_getting_started = section_role == "getting_started" or any(
            marker in title for marker in ("上手", "安装", "快速开始", "使用步骤")
        )
        if is_getting_started:
            evidence_commands = []
            for line in excerpt_lines:
                for match in re.finditer(
                    r"(?:brew\s+install|npm\s+(?:install|i)|pnpm\s+(?:install|add)|"
                    r"yarn\s+add|pip(?:3)?\s+install|cargo\s+install|go\s+install|"
                    r"git\s+clone)[^\n，。；;]*",
                    line,
                ):
                    command = match.group(0).strip()
                    if command and command not in evidence_commands:
                        evidence_commands.append(command)
            evidence_urls = re.findall(r"https?://[^\s)）>,，。；;]+", evidence_text)
            if evidence_commands:
                paragraphs.append(
                    "素材中可核验的命令是：" + "；".join(f"`{cmd}`" for cmd in evidence_commands[:2]) + "。"
                )
            elif evidence_urls:
                paragraphs.append(
                    f"素材提供的官方入口是：{evidence_urls[0]}，可从该页面按步骤尝试。"
                )
            else:
                paragraphs.append(
                    "尝试路径分三步：先确认自己属于目标读者并准备好所需环境，"
                    "再按素材说明完成首次体验，最后用自己的场景验证价值。"
                )
                paragraphs.append("素材没有提供可执行命令，因此这里不编造具体命令。")
        _ = total_sections, value
        fillers = [
            f"在「{title_clean}」这部分，我会先确认它能否解决前文提出的问题。",
            f"对「{title_clean}」保持谨慎乐观，但仍要核对适用边界与回退方式。",
            f"把「{title_clean}」放进现有工作流时，还要看迁移成本与维护负担。",
            f"检查「{title_clean}」的结论时，也要留意反例和证据尚未覆盖的区域。",
            f"「{title_clean}」是否成立，取决于输入条件、输出质量和失败后的处理。",
            f"回到「{title_clean}」本身，我更关心长期维护成本而不是一时便利。",
        ]
        cursor = 0
        while sum(len(m) for m in _CJK_RE.findall("\n".join(paragraphs))) < target_chars:
            if cursor < len(fillers):
                paragraphs.append(fillers[cursor])
            else:
                paragraphs.append(
                    f"围绕「{title_clean}」继续检查第 {cursor + 1} 个条件：输入、输出和失败边界是否匹配。"
                )
            cursor += 1
            if cursor > 120:
                break
        return "\n\n".join(paragraphs)

    @staticmethod
    def _split_revision_blocks(content: str) -> list[str]:
        return [part.strip() for part in re.split(r"\n\s*\n", content or "") if part.strip()]

    @staticmethod
    def _join_revision_blocks(blocks: list[str]) -> str:
        return "\n\n".join(block.strip() for block in blocks if block.strip())

    @staticmethod
    def _split_long_paragraph(block: str, limit: int = 180) -> list[str]:
        if len(block) <= limit or block.startswith("#") or block.startswith("```"):
            return [block]
        parts = re.split(r"(?<=[。！？!?；;])", block)
        sentences = [part.strip() for part in parts if part.strip()]
        if len(sentences) <= 1:
            return [block]
        midpoint = max(1, len(sentences) // 2)
        first = "".join(sentences[:midpoint]).strip()
        second = "".join(sentences[midpoint:]).strip()
        if not first or not second:
            return [block]
        return [first, second]

    def _revision(self, prompt: str) -> str:
        start = prompt.find("<<<ARTICLE>>>")
        end = prompt.find("<<<END_ARTICLE>>>", start)
        draft = ""
        if start >= 0 and end > start:
            draft = prompt[start + len("<<<ARTICLE>>>") : end].strip()
        task = _field_value(prompt, "任务 key", "language_polish")
        title_match = re.search(r"【当前文章标题】\s*\n([^\n]+)", prompt)
        title = title_match.group(1).strip() if title_match else ""
        blocks = self._split_revision_blocks(draft)
        changes: list[dict[str, str]] = []
        new_blocks = list(blocks)

        if task == "deduplication":
            seen_in_section: set[str] = set()
            kept: list[str] = []
            removed = 0
            for block in blocks:
                if block.startswith("#"):
                    seen_in_section = set()
                    kept.append(block)
                    continue
                key = re.sub(r"\s+", "", block)
                if key and key in seen_in_section:
                    removed += 1
                    continue
                if key:
                    seen_in_section.add(key)
                kept.append(block)
            if removed:
                new_blocks = kept
                changes.append(
                    {
                        "range": "章节内重复段落",
                        "location": "重复段落",
                        "description": f"合并/删除了 {removed} 个重复解释段落",
                        "reason": "避免重复解释同一个问题，提升信息密度",
                    }
                )
        elif task == "paragraph_splitting":
            split_blocks: list[str] = []
            split_count = 0
            for block in blocks:
                pieces = self._split_long_paragraph(block)
                if len(pieces) > 1:
                    split_count += 1
                split_blocks.extend(pieces)
            if split_count:
                new_blocks = split_blocks
                changes.append(
                    {
                        "range": "全文较长段落",
                        "location": "长段落",
                        "description": f"拆分了 {split_count} 个过长段落",
                        "reason": "改善公众号/移动端阅读体验",
                    }
                )
        elif task == "language_polish":
            replacements = {
                "真正值得关心的不是功能列表有多长，而是这些能力放在你的工作流里是否顺手。": (
                    "功能列表有多长并不是关键，关键是这些能力放进工作流后是否顺手。"
                ),
                "先看一个很具体的场景：": "先看一个具体场景：",
                "把问题说清楚之后，判断就简单很多：": "问题说清楚后，判断就简单了：",
                "最后回到选择本身：": "回到选择本身：",
            }
            updated = draft
            replaced = 0
            for old, new in replacements.items():
                if old in updated:
                    updated = updated.replace(old, new)
                    replaced += 1
            if replaced:
                new_blocks = self._split_revision_blocks(updated)
                changes.append(
                    {
                        "range": "全文语言表达",
                        "location": "正文段落",
                        "description": f"润色了 {replaced} 处模板化表达",
                        "reason": "减少套话与审稿式语言，让表达更自然",
                    }
                )
        elif task == "title_optimization":
            if title:
                changes.append(
                    {
                        "range": "文章标题",
                        "location": "文章标题",
                        "description": "检查标题信息量与阅读吸引力，保持原题",
                        "reason": "原标题已准确表达主题，避免无依据标题党",
                    }
                )
        elif task == "structure_optimization":
            changes.append(
                {
                    "range": "全文结构",
                    "location": "章节结构",
                    "description": "检查章节顺序与过渡，保留全部章节",
                    "reason": "现有结构清晰，无需调整章节顺序",
                }
            )
        elif task == "author_style_application":
            changes.append(
                {
                    "range": "全文表达",
                    "location": "正文表达",
                    "description": "检查作者语气与表达习惯，保持事实不变",
                    "reason": "当前表达已符合作者风格，平台与事实约束优先",
                }
            )
        else:
            changes.append(
                {
                    "range": "全文排版",
                    "location": "段落与标题层级",
                    "description": "检查平台排版规则，保持段落与标题层级",
                    "reason": "当前排版满足目标平台阅读要求",
                }
            )

        if not changes:
            changes.append(
                {
                    "range": "无改动",
                    "location": "全文",
                    "description": "本任务未修改正文",
                    "reason": "当前内容已满足任务要求",
                }
            )
        # 新协议：只返回 paragraph_id 级 Patch，不重复整篇正文
        edits: list[dict[str, str]] = []
        for index, block in enumerate(blocks):
            paragraph_id = f"p-{index + 1:03d}"
            if block not in new_blocks:
                edits.append(
                    {
                        "paragraph_id": paragraph_id,
                        "operation": "delete",
                        "reason": "删除重复解释段落",
                    }
                )
                continue
            updated_block = new_blocks[new_blocks.index(block)]
            if updated_block != block:
                edits.append(
                    {
                        "paragraph_id": paragraph_id,
                        "operation": "replace",
                        "after": updated_block,
                        "reason": "按任务改写该段落",
                    }
                )
            elif task == "paragraph_splitting":
                pieces = self._split_long_paragraph(block)
                if len(pieces) > 1:
                    edits.append(
                        {
                            "paragraph_id": paragraph_id,
                            "operation": "replace",
                            "after": "\n\n".join(pieces),
                            "reason": "拆分过长段落",
                        }
                    )
        if not edits:
            edits.append(
                {
                    "paragraph_id": "",
                    "operation": "no_change",
                    "reason": "当前内容已满足任务要求",
                }
            )
        payload: dict[str, object] = {
            "task": task,
            "edits": edits,
            "changes": changes,
            "notes": [],
        }
        if task == "title_optimization" and title:
            payload["title"] = title
        return json.dumps(payload, ensure_ascii=False)

    def _factual(self, prompt: str) -> str:
        ids = [e["id"] for e in _evidence(prompt)]
        if not ids:
            return json.dumps({"claims": []}, ensure_ascii=False)
        return json.dumps(
            {
                "claims": [
                    {
                        "text": "正文围绕提供的事实线索展开",
                        "status": "supported",
                        "evidence_ids": [ids[0]],
                        "note": "Mock 依据首条证据确认",
                    }
                ]
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _article_from_prompt(prompt: str) -> str:
        start = prompt.find("<<<ARTICLE>>>")
        end = prompt.find("<<<END_ARTICLE>>>", start)
        if start < 0 or end < 0:
            return ""
        return prompt[start + len("<<<ARTICLE>>>") : end].strip()

    @staticmethod
    def _quality_issue_list(prompt: str) -> list[dict]:
        match = re.search(
            r"【问题 JSON】\s*(\[[\s\S]*?\])\s*\n\s*【Fact Ledger",
            prompt,
        )
        if not match:
            return []
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            return []
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def _editorial_quality(self, prompt: str) -> str:
        content = self._article_from_prompt(prompt)
        issues: list[dict[str, str]] = []
        tone_markers = (
            "审稿意见",
            "修改建议：",
            "修改建议:",
            "评审意见",
            "本文存在以下问题",
            "待补充说明",
            "质检报告",
            "问题清单",
            "修改说明：",
            "修改说明:",
        )
        for line_no, line in enumerate(content.splitlines(), start=1):
            if not line.strip():
                continue
            matched = next((marker for marker in tone_markers if marker in line), "")
            if matched:
                issues.append(
                    {
                        "code": "review_tone",
                        "severity": "warning",
                        "location": f"第 {line_no} 行",
                        "message": f"正文出现审稿报告口吻「{matched}」，污染推荐文阅读体验",
                        "fix_suggestion": "移除审稿备注式表达，改为面向读者的判断与说明",
                        "excerpt": line.strip()[:160],
                    }
                )
        seen_in_section: set[str] = set()
        duplicate = ""
        for block in re.split(r"\n\s*\n", content):
            clean = block.strip()
            if not clean:
                continue
            if clean.startswith("#"):
                seen_in_section = set()
                continue
            key = re.sub(r"\s+", "", clean)
            if key in seen_in_section:
                duplicate = clean
                break
            seen_in_section.add(key)
        if duplicate:
            issues.append(
                {
                    "code": "repetition",
                    "severity": "warning",
                    "location": "章节内重复段落",
                    "message": "存在无意义重复段落，同一内容解释多遍",
                    "fix_suggestion": "删除重复段落，只保留信息增量最高的一处",
                    "excerpt": duplicate[:160],
                }
            )
        return json.dumps(
            {
                "summary": "Mock 编辑质量审查完成",
                "issues": issues[:8],
            },
            ensure_ascii=False,
        )

    def _platform_quality(self, prompt: str) -> str:
        _ = prompt
        return json.dumps(
            {"summary": "Mock 平台阅读体验审查完成", "issues": []},
            ensure_ascii=False,
        )

    def _quality_fix(self, prompt: str) -> str:
        content = self._article_from_prompt(prompt)
        issues = self._quality_issue_list(prompt)
        if not content or not issues:
            return json.dumps(
                {"content": content, "fixed_issue_ids": [], "changes": [], "notes": []},
                ensure_ascii=False,
            )
        tone_markers = (
            "审稿意见",
            "修改建议：",
            "修改建议:",
            "评审意见",
            "本文存在以下问题",
            "待补充说明",
            "质检报告",
            "问题清单",
            "修改说明：",
            "修改说明:",
        )
        new_content = content
        fixed_ids: list[str] = []
        changes: list[dict[str, str]] = []
        issue_codes = {str(item.get("code") or "") for item in issues}
        if "review_tone" in issue_codes:
            lines = []
            removed = 0
            for line in new_content.splitlines():
                if any(marker in line for marker in tone_markers):
                    removed += 1
                    continue
                lines.append(line)
            if removed:
                new_content = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
                fixed_ids.extend(
                    str(item.get("issue_id"))
                    for item in issues
                    if item.get("code") == "review_tone" and item.get("issue_id")
                )
                changes.append(
                    {
                        "range": "审稿口吻段落",
                        "description": f"移除了 {removed} 处审稿报告式表达",
                        "reason": "减少审稿报告口吻，保持推荐文面向读者",
                    }
                )
        if "repetition" in issue_codes:
            seen_in_section: set[str] = set()
            kept: list[str] = []
            removed = 0
            for block in re.split(r"\n\s*\n", new_content):
                clean = block.strip()
                if not clean:
                    continue
                if clean.startswith("#"):
                    seen_in_section = set()
                    kept.append(clean)
                    continue
                key = re.sub(r"\s+", "", clean)
                if key and key in seen_in_section:
                    removed += 1
                    continue
                if key:
                    seen_in_section.add(key)
                kept.append(clean)
            if removed:
                new_content = "\n\n".join(kept)
                fixed_ids.extend(
                    str(item.get("issue_id"))
                    for item in issues
                    if item.get("code") == "repetition" and item.get("issue_id")
                )
                changes.append(
                    {
                        "range": "重复段落",
                        "description": f"删除了 {removed} 个重复段落",
                        "reason": "避免无意义重复，提升信息密度",
                    }
                )
        return json.dumps(
            {
                "content": new_content,
                "fixed_issue_ids": fixed_ids,
                "changes": changes,
                "notes": [],
            },
            ensure_ascii=False,
        )

    def _paragraph_assist(self, prompt: str) -> str:
        start = prompt.find("<<<TEXT>>>")
        end = prompt.find("<<<END_TEXT>>>", start)
        if start >= 0 and end > start:
            return prompt[start + len("<<<TEXT>>>") : end].strip()
        return "（Mock 段落处理结果）"

    def _trending_summary_zh(self, prompt: str) -> str:
        title = _line_value(prompt, "素材标题", "热点素材")
        return json.dumps(
            {
                "summary_zh": (
                    f"「{title}」的中文简介：根据来源简介归纳，"
                    "保留原有项目名与数字，具体细节请核对来源原文。"
                )
            },
            ensure_ascii=False,
        )

    def _trending(self, prompt: str) -> str:
        title = _line_value(prompt, "素材标题", "热点素材")
        summary = (
            f"{title} 近期受到关注。素材介绍了它的核心信息与适用场景，"
            "建议结合原文核对关键细节后再决定是否深入了解或尝试。"
        )
        return json.dumps(
            {
                "summary_zh": summary,
                "background": f"围绕「{title}」的公开信息整理（Mock 推断）。",
                "core_event": f"素材提到「{title}」的核心变化（Mock 推断）。",
                "technical_value": "对目标读者有参考价值，需结合原文核实。",
                "potential_impact": "可能影响读者的工具选择与上手路径，需结合原文核实。",
                "article_angles": [
                    {"name": "从实际场景讲清价值", "reason": "贴近读者使用场景"},
                    {"name": "拆解关键机制与边界", "reason": "帮助读者判断是否适用"},
                ],
                "titles": [
                    f"{title}：一篇讲清价值与边界",
                    f"关于 {title}，读者最该先弄清什么",
                    f"{title} 值不值得试？先看这几点",
                ],
                "relevance_score": 0.72,
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _title_evidence_map(prompt: str) -> dict[str, list[str]]:
        """从标题 Prompt 的证据摘要/清单中提取每个证据行出现的数字 token。"""
        result: dict[str, list[str]] = {}
        current: str | None = None
        for line in prompt.splitlines():
            match = re.search(r"\[(ev-\d+)\]", line)
            if match:
                current = match.group(1)
                result.setdefault(current, [])
            if current is None:
                continue
            for token in _NUM_RE.findall(line):
                token = token.strip()
                if token and token not in result[current]:
                    result[current].append(token)
        return result

    @staticmethod
    def _title_subject(prompt: str) -> str:
        content_start = prompt.find("【最终正文】")
        candidate = prompt
        if content_start >= 0:
            rest = prompt[content_start + len("【最终正文】") :]
            end = rest.find("【")
            candidate = rest[:end] if end >= 0 else rest
        tokens = re.findall(r"\b[A-Z][A-Za-z0-9]{2,}\b", candidate)
        ignored = {"The", "This", "And", "For", "With", "IDEA", "IDE", "API", "README", "Rust"}
        for token in tokens:
            if token not in ignored:
                return token
        if tokens:
            return tokens[0]
        working = _line_value(prompt, "工作标题", "") or _field_value(prompt, "当前标题", "")
        return working.split("：")[0].strip() if working else "这篇文章"

    @staticmethod
    def _title_evidence_ids(prompt: str) -> list[str]:
        ids: list[str] = []
        for item in re.findall(r"\b(ev-\d+)\b", prompt):
            if item not in ids:
                ids.append(item)
        return ids

    @staticmethod
    def _title_breakdown(value: float, index: int) -> dict[str, float]:
        return {
            "attractiveness": round(max(0.0, min(10.0, value + 0.3 - (index % 3) * 0.2)), 1),
            "specificity": round(max(0.0, min(10.0, value - 0.2 + (index % 2) * 0.2)), 1),
            "pain_point_match": round(max(0.0, min(10.0, value - 0.5 + (index % 3) * 0.3)), 1),
            "core_point_match": round(max(0.0, min(10.0, value + 0.1)), 1),
            "factual_accuracy": 9.0,
            "length_fit": 9.0,
            "differentiation": round(max(1.0, 8.5 - (index % 3) * 0.5), 1),
        }

    def _title_candidates(self, prompt: str, *, source_stage: str) -> list[dict]:
        subject = self._title_subject(prompt)
        evidence_map = self._title_evidence_map(prompt)
        evidence_ids = self._title_evidence_ids(prompt)
        # 选取有单位数字的证据行，生成数字对比标题；没有则退化为无数字价值标题。
        numeric_ids = [eid for eid, nums in evidence_map.items() if nums]
        number_ev = numeric_ids[0] if numeric_ids else ""
        numbers = evidence_map.get(number_ev, []) if number_ev else []
        time_num = next(
            (token for token in numbers if any(unit in token for unit in ("秒", "毫秒", "ms", " s"))),
            "",
        )
        memory_num = next(
            (token for token in numbers if any(unit in token for unit in ("MB", "GB", "KB"))),
            "",
        )
        if not time_num and numbers:
            time_num = numbers[0]
        if not memory_num:
            memory_num = next(
                (token for token in numbers if token != time_num and ("%" in token or "％" in token)),
                "",
            )
        audience = _line_value(prompt, "目标读者", "") or "目标读者"
        detail_ids = [number_ev] if number_ev else (evidence_ids[:1] if evidence_ids else [])

        def candidate(
            idx: int,
            category: str,
            title: str,
            formula: str,
            explanation: str,
            score: float,
            ev_ids: list[str] | None = None,
        ) -> dict:
            return {
                "id": f"title-{idx:03d}",
                "title": title[:60],
                "category": category,
                "formula": formula,
                "explanation": explanation,
                "score": score,
                "score_breakdown": self._title_breakdown(score, idx),
                "target_audience": audience,
                "evidence_ids": ev_ids if ev_ids is not None else detail_ids,
                "risk_flags": [],
                "source_stage": source_stage,
            }

        items: list[dict] = []
        if time_num:
            if memory_num:
                number_title = f"启动 {time_num}、内存 {memory_num}：{subject} 的取舍"
            else:
                number_title = f"{time_num}：{subject} 的关键数据"
            items.append(
                candidate(
                    1,
                    "number_contrast",
                    number_title,
                    "数字差距 + 对比对象",
                    "用素材中的真实数字建立对比，读者能快速感知差异",
                    8.8,
                    ev_ids=[number_ev],
                )
            )
        if not items:
            items.append(
                candidate(
                    1,
                    "project_value",
                    f"{subject}：项目定位、核心价值与适用边界",
                    "项目价值 + 适用边界",
                    "直接说明项目价值与适用边界，适合作为稳妥候选",
                    8.6,
                )
            )
        items.extend(
            [
                candidate(
                    2,
                    "project_value",
                    f"{subject}：项目定位、核心价值与适用边界",
                    "项目价值 + 适用边界",
                    "直接说明项目价值与适用边界，适合作为稳妥候选",
                    8.6,
                ),
                candidate(
                    3,
                    "pain_point",
                    f"不想重学工作流？{subject} 的切入点",
                    "痛点场景 + 解决方案",
                    "从读者已有工作流切入，降低理解门槛",
                    8.4,
                ),
                candidate(
                    4,
                    "strong_opinion",
                    f"{subject} 值得关注，但要先看清适用边界",
                    "明确判断 + 风险边界",
                    "给出清晰判断，同时保留适用边界，不夸大结论",
                    8.5,
                ),
                candidate(
                    5,
                    "curiosity",
                    f"{subject} 到底解决什么问题",
                    "问题 + 悬念",
                    "用读者会追问的问题制造合理阅读预期",
                    8.2,
                ),
                candidate(
                    6,
                    "experience",
                    f"上手 {subject} 前需要知道的事",
                    "体验建议 + 决策信息",
                    "面向准备尝试的读者，强调上手前的判断信息",
                    8.3,
                ),
                candidate(
                    7,
                    "comparison",
                    f"{subject} 与其他方案怎么选",
                    "方案对比 + 选择建议",
                    "帮助读者在多个方案之间做选择",
                    8.1,
                ),
                candidate(
                    8,
                    "project_value",
                    f"给开发者的 {subject} 选型参考",
                    "目标读者 + 选型价值",
                    "面向开发者给出选型视角",
                    8.0,
                ),
            ]
        )
        # 同一批必须覆盖明显不同的标题类型：若数字候选缺失，仍保留其他 7 个不同候选。
        seen: set[str] = set()
        unique: list[dict] = []
        for item in items:
            key = item["title"].strip().lower()
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        for idx, item in enumerate(unique[:8], start=1):
            item["id"] = f"title-{idx:03d}"
        return unique[:8]

    def _title_planning(self, prompt: str) -> str:
        return json.dumps(
            {"candidates": self._title_candidates(prompt, source_stage="title_planning")},
            ensure_ascii=False,
        )

    def _title_finalization(self, prompt: str) -> str:
        return json.dumps(
            {"candidates": self._title_candidates(prompt, source_stage="title_finalization")},
            ensure_ascii=False,
        )

    def _titles(self, prompt: str) -> str:
        return json.dumps(
            {"candidates": self._title_candidates(prompt, source_stage="editor_regeneration")},
            ensure_ascii=False,
        )
