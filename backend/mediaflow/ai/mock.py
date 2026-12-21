"""Mock Provider：零依赖离线可用，测试与未配置 API Key 时的默认实现。

阶段感知：识别 Prompt 里的 [mediaflow-stage:xxx] 标记，按阶段返回结构合理的
产物（JSON/正文），使多阶段管线在离线状态下也能完整跑通；关键数值一律从
Prompt 里的素材原文提取回填，保证「不编造数据」的原则连 Mock 都遵守。
"""

from __future__ import annotations

import asyncio
import json
import re

from mediaflow.ai.base import AIProvider, GenerateRequest, GenerateResult

_STAGE_RE = re.compile(r"\[mediaflow-stage:(\w+)\]")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?(?:%|万|亿|GB|MB|ms|k|x)?")


def _extract_numbers(text: str, limit: int = 6) -> list[str]:
    seen: list[str] = []
    for token in _NUMBER_RE.findall(text or ""):
        if token not in seen:
            seen.append(token)
        if len(seen) >= limit:
            break
    return seen or ["1"]


def _extract_title(text: str) -> str:
    match = re.search(r"素材标题：(.+)", text)
    if match:
        return match.group(1).strip()
    match = re.search(r"(?:文章主题|标题/主题)：(.+)", text)
    return match.group(1).strip() if match else "素材主题"


def _extract_material(text: str) -> str:
    match = re.search(r"素材正文（前 \d+ 字）：\n([\s\S]*?)(?:\n\n请输出|\n\n要求|\Z)", text)
    if match:
        return match.group(1).strip()
    # 写作阶段使用「素材节选」，截到下一个 Prompt 区块，避免把整段大纲当素材
    match = re.search(
        r"素材节选(?:（[^）]*）)?[：:]\n([\s\S]*?)(?=\n\n(?:【|可用事实|事实清单|素材正文|素材节选|本章|请输出|要求)|\Z)",
        text,
    )
    if match:
        return match.group(1).strip()
    return text.strip()[:1500]


class MockProvider(AIProvider):
    name = "mock"

    def __init__(self, *, model: str = "mock-1", delay_seconds: float = 0.05):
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
        text = self._compose(stage, prompt) if stage else self._plain(prompt)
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

    # ---- 简单生成（ai_generate 等旧路径） ----

    def _plain(self, prompt: str) -> str:
        head = prompt.strip().splitlines()[0][:60] if prompt.strip() else "（无提示词）"
        return (
            f"# 模拟生成：{head}\n\n"
            "这是由 Mock Provider 生成的演示文稿，用于在未配置真实 AI 服务时"
            "跑通全流程。配置真实 Provider 后将输出模型生成的内容。"
        )

    # ---- 阶段感知 ----

    def _compose(self, stage: str, prompt: str) -> str:
        handler = {
            "understand": self._understand,
            "article_type_select": self._article_type_select,
            "source_research": self._source_research,
            "fact_extraction": self._facts,
            "angle_selection": self._angle,
            "editorial_brief": self._editorial_brief,
            "outline": self._outline,
            "outline_review": self._outline_review,
            "writing": self._writing,
            "style_polish": self._style_polish,
            "style_structure_plan": self._style_structure_plan,
            "title_generation": self._titles,
            "quality_review": self._quality,
            "deai": self._deai,
            "deai_analyze": self._deai_analyze,
            "deai_rewrite": self._deai_rewrite,
            "deai_validate": self._deai_validate,
            "style_extract": self._style_extract,
            "style_import": self._style_import,
            "style_test": self._style_test,
            "style_compare": self._style_compare,
            "paragraph_assist": self._paragraph_assist,
            "trending_analyze": self._trending_analyze,
            "quality_evaluate": self._quality_evaluate,
            "quality_revise": self._quality_revise,
        }.get(stage)
        if handler is None:
            return "OK"
        return handler(prompt)

    @staticmethod
    def _article_type(prompt: str) -> str:
        """从文章类型指引块提取类型 key（【文章类型】中文名（key））。"""
        match = re.search(r"【文章类型】[^\n（]*（([a-z_]+)）", prompt)
        return match.group(1) if match else ""

    def _article_type_select(self, prompt: str) -> str:
        """离线 Mock：只按用户意图判断类型，GitHub 素材本身不提升技术深度。"""
        pieces: list[str] = []
        for label in ("用户指令：", "用户指令/标题：", "用户要求："):
            match = re.search(rf"{label}([^\n]*)", prompt)
            if match:
                pieces.append(match.group(1))
        text = "\n".join(pieces)
        lowered = text.lower()
        if any(marker in text for marker in ("教程", "章节教程", "安装", "部署", "上手", "使用步骤")) or any(
            marker in lowered for marker in ("tutorial", "how to", "install", "setup", "get started")
        ):
            article_type, reason = "tutorial", "用户明确要求教程/安装/使用步骤"
        elif any(marker in lowered for marker in ("行业趋势", "热点解读", "趋势解读", "行业影响", "hot_take")):
            article_type, reason = "hot_take", "用户明确要求行业热点/趋势解读"
        elif (
            any(marker in text for marker in ("源码", "架构", "实现原理", "深度分析", "深入分析", "调用链", "性能机制"))
            or any(marker in lowered for marker in ("deep_analysis", "deep dive", "source code", "architecture"))
            or "为什么比" in text
        ):
            article_type, reason = "deep_analysis", "用户明确要求分析源码/架构/实现机制"
        else:
            article_type, reason = (
                "project_recommendation",
                "用户未给出深度分析/教程意图，GitHub 开源项目默认按项目推荐处理",
            )
        return json.dumps({
            "article_type": article_type,
            "confidence": 0.78,
            "rationale": f"Mock 判断：{reason}",
            "alternatives": [
                {"article_type": "project_recommendation", "reason": "素材信息不足以支撑更专门的类型"}
            ] if article_type != "project_recommendation" else [],
            "type_fit": {"warnings": []},
        }, ensure_ascii=False)

    def _style_polish(self, prompt: str) -> str:
        """离线 Mock：回显文章内容（去 Prompt 头部与尾部规则），不做虚构改写。"""
        tail = prompt.split("文章内容：", 1)[-1].strip()
        if tail.endswith("直接输出润色后的 Markdown。"):
            tail = tail[: -len("直接输出润色后的 Markdown。")].strip()
        return tail if tail else "### 兜底\n\n风格润色输出异常"

    def _style_structure_plan(self, prompt: str) -> str:
        """离线 Mock：项目推荐结构规划保持现有章节，不虚构新章节或新事实。"""
        indices: list[int] = []
        for match in re.finditer(r"^\s*(\d+)\.\s+#{1,4}\s+", prompt, re.MULTILINE):
            try:
                value = int(match.group(1))
            except ValueError:
                continue
            if value not in indices:
                indices.append(value)
        return json.dumps({
            "summary": "离线 Mock 保持现有章节结构，不做额外重组",
            "sections": [
                {"index": idx, "action": "keep", "new_title": "", "merge_into": None, "reason": ""}
                for idx in indices
            ],
            "order": indices,
            "opening_instruction": "保持原文开头信息，不新增事实",
            "ending_instruction": "保持原文推荐判断，不新增事实",
        }, ensure_ascii=False)

    def _understand(self, prompt: str) -> str:
        material = _extract_material(prompt)
        numbers = _extract_numbers(material)
        title = _extract_title(prompt)
        return json.dumps({
            "summary": f"{title}：素材围绕核心功能与关键数据展开，可用于多角度创作。",
            "key_points": ["核心能力与定位", "关键数据表现", "适用场景与人群"],
            "key_data": [
                {"value": token, "context": f"素材原文提到的数值 {token}"}
                for token in numbers[:4]
            ],
            "key_entities": [re.sub(r"[^\w\u4e00-\u9fff /-]", "", title) or "素材主题"],
            "technical_details": ["素材中提及的实现要点"],
            "architecture": "",
            "advantages": ["素材明确表达的优点"],
            "limitations": [],
            "recommended_angles": [
                {"name": "数据驱动解读", "reason": "素材包含具体数值"},
                {"name": "上手指南", "reason": "可操作性强"},
            ],
            "target_audience": "技术开发者",
            "category": "tech_share",
        }, ensure_ascii=False)

    def _source_research(self, prompt: str) -> str:
        """离线 Mock：不使用猜测填充研究回答，保留确定性源码解析结果与未知项。"""
        return json.dumps({
            "answers": [],
            "findings": [],
            "unknowns": ["离线 Mock 未配置模型，源码研究回答保持未知；仅使用确定性源码解析发现"],
            "readme_claim_mismatches": [],
        }, ensure_ascii=False)

    def _facts(self, prompt: str) -> str:
        material = _extract_material(prompt)
        numbers = _extract_numbers(material)
        sentences = [s.strip() for s in re.split(r"[。！？\n]", material) if len(s.strip()) >= 8][:6]
        facts = []
        for index, sentence in enumerate(sentences, start=1):
            fact_text = sentence[:60]
            facts.append({
                "fact_id": f"fact-{index}",
                "fact_text": fact_text,
                "fact": fact_text,
                "fact_type": "numeric" if re.search(r"\d", fact_text) else "claim",
                "source_ref": "素材正文",
                "evidence": {
                    "evidence_type": "MANUAL_INPUT",
                    "source_title": "素材正文",
                    "source_location": "素材正文",
                    "source_excerpt": sentence[:120],
                },
            })
        return json.dumps({
            "facts": facts,
            "commands": re.findall(r"(?:^|\n)\s*\$\s*(.+)$", material)[:3],
            "code_snippets": [],
            "numbers": numbers,
        }, ensure_ascii=False)

    @staticmethod
    def _narrative_type(prompt: str) -> str:
        match = re.search(r"【文章叙述类型】[^\n（]*（([a-z_]+)）", prompt)
        if match:
            return match.group(1)
        for key in (
            "project_intro", "github_deep_dive", "technical_explainer",
            "product_comparison", "industry_trend", "personal_opinion",
        ):
            if key in prompt:
                return key
        return "project_intro"

    def _angle(self, prompt: str) -> str:
        narrative = self._narrative_type(prompt)
        title = _extract_title(prompt)
        profiles = {
            "project_intro": (
                "从实际使用问题判断这个项目是否值得采用",
                f"{title} 能解决什么问题、适合什么场景，采用前需要验证什么",
                "从读者正在面对的具体问题切入，少写背景、多给适用边界",
                ["行业背景铺陈", "按 README 功能逐项罗列"],
            ),
            "github_deep_dive": (
                "从关键实现与设计代价判断这个开源项目",
                f"{title} 的关键实现如何运作，架构取舍的代价和边界是什么",
                "先看一个关键设计选择与源码证据，再解释代价",
                ["只看 README 就下结论", "功能清单式介绍"],
            ),
            "technical_explainer": (
                "从一个常见误解拆解核心机制",
                f"{title} 的机制如何运作，在什么条件下会失效",
                "从一个容易误解的现象或最小例子切入，再拆机制",
                ["写成产品宣传", "只堆术语不解释"],
            ),
            "product_comparison": (
                "按统一维度比较差异、成本与选择条件",
                f"{title} 与竞品相比在哪些维度不同，什么场景该选哪一个",
                "先明确比较对象与维度，再展开关键差异",
                ["无维度功能罗列", "用营销词替代事实"],
            ),
            "industry_trend": (
                "从可验证信号判断趋势与不确定性",
                f"{title} 反映的趋势信号是什么，哪些条件可能让它不成立",
                "先给出一个可核对的信号或变化，再讨论驱动因素",
                ["用一个案例推导全行业", "把预测写成已发生事实"],
            ),
            "personal_opinion": (
                "直接给出有边界的独立判断并回应反方",
                f"{title} 应该怎么做，我的判断依据是什么，什么情况下会改变看法",
                "先亮出核心判断，再用事实与推理支撑",
                ["写成资料综述", "用情绪代替论证"],
            ),
        }
        angle, question, hook, excluded = profiles[narrative]
        article_type = self._article_type(prompt)
        reader_value = "【项目推荐选题策略（angle 必须遵守）】" in prompt
        if reader_value:
            # 项目推荐：读者视角角度 + 积极推荐判断，性能数据来自事实清单、口径只作限定
            angle = f"{title} 值得关注：它解决的具体烦恼、最值得试的亮点和上手方式"
            question = f"{title} 能帮你解决什么烦恼，值不值得现在试一试？"
            hook = f"如果你正在为这类问题反复折腾，{title} 可能正好省下你不少时间"
            reader_payoff_text = "读完能判断这个项目适不适合自己、先试哪个亮点、上手前核对哪一点"
            target_reader_text = "正在被这类问题困扰、正在找更省事做法的开发者与团队负责人"
            strength = "positive"
            excluded = ["测量口径审计与证据缺口", "架构设计与未来挑战", "成熟度风险清单"]
        else:
            reader_payoff_text = "读完能判断项目的关键取舍与适用边界"
            target_reader_text = "正在评估是否采用该项目的开发者"
            strength = "neutral"
        type_focus = {
            "project_experience": "（产品体验：突出真实场景与使用代价，不虚构亲历）",
            "tutorial": "（技术教程：突出可执行步骤与验证方式）",
            "deep_analysis": "（深度分析：突出源码证据与设计代价）",
            "hot_take": "（热点解读：突出可验证信号与不确定性）",
            "opinion_commentary": "（观点评论：突出判断、推理与反方）",
            "technical_explainer": "（原理解释：突出机制步骤与失效条件）",
            "product_comparison": "（产品对比：突出统一维度与选择条件）",
        }
        if article_type in type_focus and not reader_value:
            angle = f"{angle}{type_focus[article_type]}"
        return json.dumps({
            "angle": angle,
            "primary_question": question,
            "rationale": f"按「{narrative}」叙述类型选择最能体现差异的切入方式，其他角度本次不展开",
            "hook": hook,
            "reader_payoff": reader_payoff_text,
            "target_reader": target_reader_text,
            "recommendation_strength": strength,
            "excluded_angles": excluded,
        }, ensure_ascii=False)

    def _editorial_brief(self, prompt: str) -> str:
        narrative = self._narrative_type(prompt)
        title = _extract_title(prompt)
        fact_ids = re.findall(r'"fact_id":\s*"(fact-\d+)"', prompt)
        evidence = [f"{fact_id}：素材可核验事实" for fact_id in fact_ids[:4]]
        if not evidence:
            evidence = ["素材正文提到的核心事实"]
        profiles = {
            "project_intro": (
                f"{title} 解决什么问题，是否值得在自己的场景中采用？",
                f"{title} 的价值取决于它是否匹配具体场景与使用成本，而不是功能清单的长度",
                "从实际采用角度出发，先核对项目能力与部署/维护成本，再判断适用边界",
                "数据驱动的务实解读：围绕适用场景、能力证据与采用边界",
            ),
            "github_deep_dive": (
                f"{title} 的关键实现如何支撑其能力，设计代价是什么？",
                f"{title} 的核心能力必须沿源码实现与测试证据核对，不能把 README 声称当成实测结论",
                "从模块边界、调用链和性能/测试原始数据出发，区分实现事实、项目自述与推断",
                "源码证据链：沿关键实现、性能数据与设计取舍展开",
            ),
            "technical_explainer": (
                f"{title} 的机制如何运作，什么条件下会失效？",
                f"理解 {title} 的关键是掌握机制步骤、最小例子与失效边界，而不是记住术语",
                "把机制拆成输入、状态变化和输出，再用反例说明边界",
                "从误解到机制：用最小例子解释原理、条件与边界",
            ),
            "product_comparison": (
                f"{title} 与竞品在哪些维度不同，不同场景该如何选择？",
                f"比较 {title} 不能只看功能数量，要按统一维度核对能力、成本与适用条件",
                "先固定比较对象、版本/场景与维度，再并列事实并说明取舍",
                "按维度对比：能力差异、成本与选择条件",
            ),
            "industry_trend": (
                f"{title} 反映了什么趋势信号，哪些条件会让判断不成立？",
                f"判断 {title} 的趋势需要区分已发生信号、驱动因素和情景推断，不能用单个事件代替全行业",
                "把时间线、驱动因素与反例分开，给出可观察指标",
                "从信号到情景：趋势驱动、反例与观察指标",
            ),
            "personal_opinion": (
                f"关于 {title}，我的核心判断是什么，依据和反方是什么？",
                f"我的判断是：{title} 值得关注的不是表面热度，而是它能否在具体约束下持续成立",
                "先亮出判断，再交代推理依据、反方观点和会改变看法的条件",
                "有边界的个人判断：论点、依据、反方与改变条件",
            ),
        }
        question, thesis, insight, angle = profiles[narrative]
        article_type = self._article_type(prompt)
        type_angle = {
            "project_recommendation": "项目推荐：围绕适用场景、采用代价与边界给出判断",
            "product_experience": "产品体验：围绕具体场景、体验细节与代价给出判断",
            "tutorial": "技术教程：围绕可执行步骤、验证方式与常见坑组织内容",
            "deep_analysis": "深度分析：沿源码证据与设计取舍展开",
            "hot_take": "热点解读：从可验证信号与不确定性切入",
            "opinion_commentary": "观点评论：亮出判断、推理依据与反方边界",
            "technical_explainer": "原理解释：用最小例子拆解机制与失效条件",
            "product_comparison": "产品对比：按统一维度并列差异与选择条件",
        }
        if article_type in type_angle:
            angle = type_angle[article_type]
        payload = {
            "core_question": question,
            "target_reader": "正在评估或学习该主题的技术开发者与内容创作者",
            "reader_pain": "信息很多，但难以判断哪些结论有证据、哪些只是介绍或推测",
            "central_thesis": thesis,
            "key_evidence": evidence,
            "competing_view": "另一种看法是：当前素材仍有限，过早下结论可能忽略使用成本、场景差异或反例",
            "author_insight": insight,
            "article_angle": angle,
            "excluded_topics": ["安装步骤与命令清单", "与核心问题无关的功能罗列", "赞助推广与社区活动"],
            "article_value": "读者能得到与本文叙述类型匹配的判断依据、证据边界或验证清单",
        }
        if article_type == "project_recommendation":
            payload.update({
                "target_reader": "正在被具体问题困扰、正在选工具的技术读者",
                "central_thesis": (
                    f"{title} 最适合被具体麻烦困扰、愿意先小范围验证的人试；"
                    "它的价值在于把核心流程变简单，但接入前提和适用边界要先看清"
                ),
                "reader_pain": "现有做法步骤多、信息散，想找一个能马上试的工具又怕踩坑",
                "competing_view": "继续用现有工具或手工流程也能解决，差别在效率提升是否值得付出接入成本",
                "author_insight": (
                    "从素材给出的能力与测试数据来看，它值得在匹配的场景里先试，"
                    "但素材没有覆盖的限制需要读者上手前自行核对"
                ),
                "excluded_topics": [
                    "源码实现细节与调用链", "性能评测方法与基准缺失讨论",
                    "源码采样数量与证据缺口", "安装步骤与命令清单", "赞助推广与社区活动",
                ],
                "type_extensions": {
                    "reader_hook": "如果你也在为这件事反复折腾，先看看有没有更省事的做法",
                    "highlight_points": "省步骤、上手快、在给定场景下效果可核对",
                    "verdict": "正在被这类问题困扰、愿意小范围验证的人值得试；只需要轻量方案的人先等等",
                },
            })
        return json.dumps(payload, ensure_ascii=False)

    def _outline(self, prompt: str) -> str:
        title = _extract_title(prompt)
        narrative = self._narrative_type(prompt)
        target_match = re.search(r"目标字数：(\d+) 字", prompt)
        target = int(target_match.group(1)) if target_match else 3000
        fact_ids = re.findall(r'"fact_id":\s*"(fact-\d+)"', prompt)
        article_type = self._article_type(prompt)
        if article_type == "project_recommendation":
            target_match = re.search(r'"target_reader":\s*"([^"]+)"', prompt)
            target_reader = (
                target_match.group(1)
                if target_match
                else "正在被具体问题困扰、正在选工具的技术读者"
            )
            # 六段读者价值流：痛点→定位→亮点→上手→技术拆解→推荐结论
            project_items = [
                ("你是否也在为这件事折腾", "opening",
                 "这跟我有什么关系？我现在为什么难受？",
                 "用读者熟悉的场景/烦恼让读者对号入座",
                 "如果这件事也让你反复折腾，这篇推荐可以先看结论",
                 "读者能立刻对号入座，愿意继续读",
                 "口语化场景开头+第二人称短句"),
                (f"{title} 是什么", "positioning",
                 "它到底是个什么东西、能帮我干什么？",
                 "用一句话说清项目是什么、解决什么问题",
                 f"{title} 是用来解决前面这个麻烦的工具，先看它和你的场景是否匹配",
                 "读者一句话说清它是不是自己要找的东西",
                 "一句话定位+一个具体使用画面"),
                ("这几个亮点值得看一眼", "capability_evidence",
                 "它凭什么值得我关注？",
                 "用 2-3 个亮点和关键事实证明它为什么值得试",
                 "它的价值不在功能数量，而在几个关键亮点能否对上你的问题",
                 "读者能记住 1-2 个最有冲击力的亮点",
                 "一个亮点+一个事实+适用条件"),
                ("怎么装来试一试", "onboarding",
                 "我现在能不能马上装来试？怎么试？",
                 "给出真实可验证的安装与上手步骤（素材没有则说明需查文档）",
                 "按素材给出的安装入口和启动方式走一遍，缺步骤时明确说明需查项目文档",
                 "读者知道下一步怎么亲手试起来",
                 "简短步骤+一句验证方式"),
                ("它为什么更轻更快", "mechanism",
                 "它为什么可能更快/更轻？",
                 "通俗解释它的优势来源，不堆源码路径",
                 "用一句人话解释它为什么能省时间或资源，读者能理解即可",
                 "读者理解优势背后的原因，而不是只看宣传语",
                 "类比+一个可核对数据"),
                ("现在值得试吗", "fit_boundary",
                 "它适合我吗？值不值得试？",
                 "给出谁适合试、谁先等等的明确判断",
                 "正在被这个问题困扰的人值得小范围试，只需要轻量方案的人先等等",
                 "读者能判断自己该不该试、下一步验证什么",
                 "明确判断+下一步小行动"),
            ]
            weights = [0.14, 0.14, 0.24, 0.16, 0.16, 0.16]
            per_section = max(1, len(fact_ids) // len(project_items)) if fact_ids else 0

            def _project_facts(index: int) -> list[str]:
                if not fact_ids:
                    return []
                start = min(index * per_section, len(fact_ids) - 1)
                chunk = fact_ids[start:start + 2]
                return chunk or [fact_ids[min(index, len(fact_ids) - 1)]]

            project_sections = []
            for index, (
                section_title, role, reader_question, purpose, core, reader_payoff, expression
            ) in enumerate(project_items):
                facts_for_section = _project_facts(index)
                project_sections.append({
                    "section_id": f"section-{index + 1}",
                    "title": section_title,
                    "section_role": role,
                    "section_role_type": role,
                    "reader_question": reader_question,
                    "key_message": core,
                    "evidence_required": facts_for_section or ["素材正文"],
                    "reader_payoff": reader_payoff,
                    "section_purpose": purpose,
                    "core_message": core,
                    "necessary_facts": facts_for_section or ["素材正文"],
                    "fact_ids": facts_for_section,
                    "recommended_expression": expression,
                    "key_points": [core],
                    "source_references": ["素材正文"],
                    "estimated_length": max(200, int(target * weights[index])),
                })
            return json.dumps(
                {"target_reader": target_reader, "sections": project_sections},
                ensure_ascii=False,
            )
        templates = {
            "project_intro": [
                ("project_intro_problem", f"{title}：它解决什么问题", "background",
                 "提出读者问题与采用判断标准", "它解决什么问题，适合谁", ["背景与定位"], "提出核心问题与适用边界"),
                ("project_intro_capability", "核心能力与关键数据", "implementation",
                 "给出可核对能力与关键数据", "核心能力是否有证据，关键数据口径是什么",
                 ["关键能力", "关键数据"], "核对能力与数据口径"),
                ("project_intro_tradeoff", "接入前提与使用代价", "comparison",
                 "说明接入条件、维护成本与限制", "采用需要什么前提，代价是什么", ["接入条件", "使用成本"], "判断采用代价"),
                ("project_intro_fit", "谁适合用，谁应该再等等", "evaluation",
                 "给出适用人群与采用前检查项", "谁适合采用，采用前要验证什么", ["适用人群", "验证清单"], "给出适用边界"),
            ],
            "github_deep_dive": [
                ("deep_dive_problem", "项目的问题与设计约束", "background",
                 "说明项目要解决什么问题与关键约束", "项目在什么约束下做设计", ["问题与约束"], "提出待验证的设计问题"),
                ("deep_dive_architecture", "核心模块与源码实现", "principle",
                 "拆解核心模块、边界与调用链", "关键实现如何组织，模块边界在哪里", ["模块", "调用链"], "沿源码核对实现"),
                ("deep_dive_evidence", "性能与测试证据", "implementation",
                 "对照性能/测试数据与证据强度", "性能数据如何测量，证据能支持什么", ["测试", "基准"], "核对测试与数据"),
                ("deep_dive_boundary", "架构代价与适用边界", "evaluation",
                 "评估设计代价、风险与适用边界", "这种架构取舍的代价和边界是什么", ["代价", "适用边界"], "判断架构取舍"),
            ],
            "technical_explainer": [
                ("explainer_concept", "先厘清概念与常见误解", "background",
                 "界定概念、问题与常见误解", "这个概念解决什么矛盾，常见误解是什么", ["概念边界"], "提出问题与误解"),
                ("explainer_mechanism", "机制如何运转", "principle",
                 "拆解关键步骤、状态变化与条件", "机制按什么步骤运作", ["机制步骤"], "解释机制过程"),
                ("explainer_edge", "例子、失效条件与误区", "evaluation",
                 "用例子说明输入输出与失效边界", "什么条件下会失效，容易踩什么坑", ["例子", "失效条件"], "给出边界与反例"),
            ],
            "product_comparison": [
                ("compare_basis", "比较前提与选择维度", "background",
                 "明确比较对象、版本场景与维度", "比较什么，按哪些维度判断", ["比较前提"], "固定比较维度"),
                ("compare_capability", "核心能力差异", "comparison",
                 "按统一维度并列能力事实与限制", "双方能力差异在哪里", ["能力差异"], "并列事实对照"),
                ("compare_cost", "成本、迁移与维护代价", "implementation",
                 "说明使用、迁移和维护成本", "选择不同产品的代价是什么", ["成本", "迁移"], "核对成本差异"),
                ("compare_choice", "不同场景的选择条件", "evaluation",
                 "给出场景化选择建议与反例", "什么场景选哪一个，什么情况下不选", ["选择条件"], "给出选择边界"),
            ],
            "industry_trend": [
                ("trend_signal", "先看可验证的趋势信号", "background",
                 "列出时间线、数据或关键变化信号", "有哪些可验证的变化信号", ["趋势信号"], "提出可核对信号"),
                ("trend_driver", "驱动因素与约束", "principle",
                 "解释技术、产业与 adoption 条件", "哪些因素推动或限制趋势", ["驱动因素"], "解释驱动与约束"),
                ("trend_scenario", "情景、反例与观察指标", "evaluation",
                 "区分情景推断、反例与观察指标", "什么情况会让趋势不成立，接下来看什么",
                 ["情景", "反例", "观察指标"], "给出情景与指标"),
            ],
            "personal_opinion": [
                ("opinion_thesis", "我的核心判断", "background",
                 "亮出有边界的核心判断", "我的判断是什么", ["核心判断"], "直接亮出判断"),
                ("opinion_reasoning", "判断依据与推理", "principle",
                 "交代事实依据、推理链与假设", "判断依据是什么，推理跳过了什么", ["依据", "推理"], "展开判断依据"),
                ("opinion_response", "反方、边界与改变条件", "evaluation",
                 "回应反方，说明边界与改变条件", "反方为什么可能成立，什么会改变我的看法", ["反方", "边界"], "回应反方与边界"),
            ],
        }
        narrative_labels = {
            "project_intro": "项目介绍", "github_deep_dive": "开源深挖",
            "technical_explainer": "原理解释", "product_comparison": "产品对比",
            "industry_trend": "趋势分析", "personal_opinion": "个人观点",
        }
        type_titles = {
            "project_recommendation": ["项目解决什么问题", "核心能力与关键数据", "接入前提与使用代价", "谁适合用，谁应该再等等"],
            "product_experience": ["使用场景与前提", "实际体验与关键细节", "体验中的代价与限制", "谁适合、谁不适合"],
            "deep_analysis": ["问题与设计约束", "核心模块与源码实现", "性能与测试证据", "架构代价与适用边界"],
            "tutorial": ["准备条件与最小步骤", "按步骤跑通主流程", "验证结果与排错"],
            "hot_take": ["先看可验证的信号", "驱动因素与约束", "情景、反例与观察指标"],
            "opinion_commentary": ["我的核心判断", "判断依据与推理", "反方、边界与改变条件"],
            "technical_explainer": ["先厘清概念与常见误解", "机制如何运转", "例子、失效条件与误区"],
            "product_comparison": ["比较前提与选择维度", "核心能力差异", "成本、迁移与维护代价", "不同场景的选择条件"],
        }
        type_labels = {
            "project_recommendation": "项目推荐", "product_experience": "产品体验",
            "deep_analysis": "深度分析", "tutorial": "技术教程", "hot_take": "热点解读",
            "opinion_commentary": "观点评论", "technical_explainer": "原理解释",
            "product_comparison": "产品对比",
        }
        type_label = type_labels.get(article_type, narrative_labels[narrative])
        items = list(templates[narrative])
        override_titles = type_titles.get(article_type)
        if override_titles and len(override_titles) == len(items):
            items = [
                (item[0], override_titles[index], *item[2:])
                for index, item in enumerate(items)
            ]
        weights = [0.25] * len(items)
        weights[-1] += 1.0 - sum(weights)
        type_role_sets = {
            "project_recommendation": ["opening", "capability_evidence", "tradeoff", "fit_boundary"],
            "product_experience": ["opening", "experience_details", "pros_cons", "fit_advice"],
            "tutorial": ["opening", "prerequisites", "steps", "verification"],
            "deep_analysis": ["opening", "implementation_evidence", "performance_test", "boundary_judgment"],
            "hot_take": ["signal", "drivers", "scenarios_counterpoints"],
            "opinion_commentary": ["thesis", "reasoning_evidence", "counterargument"],
            "technical_explainer": ["definition", "mechanism", "boundaries_pitfalls"],
            "product_comparison": ["comparison_premise", "dimension_facts", "tradeoffs_cost", "selection_conditions"],
        }
        type_roles = type_role_sets.get(article_type) or []
        if len(type_roles) < len(items):
            type_roles = [*type_roles, *([type_roles[-1]] if type_roles else []) * (len(items) - len(type_roles))]
        type_roles = type_roles[: len(items)] if type_roles else []
        per_section = max(1, len(fact_ids) // len(items)) if fact_ids else 0

        def _slice(index: int) -> list[str]:
            if not fact_ids:
                return []
            start = index * per_section
            end = start + per_section if index < len(items) - 1 else len(fact_ids)
            chunk = fact_ids[start:end]
            return chunk or [fact_ids[min(index, len(fact_ids) - 1)]]

        sections = []
        for index, (_, section_title, role, purpose, question, points, analysis) in enumerate(items):
            depends = [f"section-{index}"] if index > 0 else []
            previous = f"承接第 {index} 章提出的问题" if index > 0 else "无，开篇提出核心问题"
            sections.append({
                "section_id": f"section-{index + 1}",
                "title": section_title,
                "purpose": purpose,
                "key_points": points,
                "section_purpose": purpose,
                "section_role": type_roles[index] if type_roles else role,
                "research_question": question,
                "main_question": question,
                "key_claims": [f"{type_label}：{analysis}"],
                "required_evidence": ["素材正文与事实清单"],
                "must_study": ["素材正文与事实清单"],
                "allowed_evidence": ["素材正文与事实清单"],
                "new_information": f"第 {index + 1} 节补充（{type_label}）：{analysis}",
                "information_gain_target": f"第 {index + 1} 节完成（{type_label}）：{analysis}",
                "previous_section_dependency": previous,
                "depends_on": depends,
                "avoid_repeating": ["不重复前文已给出的结论"] if index > 0 else ["后续章节不要重复项目背景介绍"],
                "author_analysis": analysis,
                "fact_ids": _slice(index),
                "source_references": ["素材正文"],
                "estimated_length": max(80, int(target * weights[index])),
            })
        return json.dumps({"sections": sections}, ensure_ascii=False)

    def _outline_review(self, prompt: str) -> str:
        return json.dumps({"ok": True, "issues": [], "revised_outline": None}, ensure_ascii=False)

    def _writing(self, prompt: str) -> str:
        match = re.search(r"正在写：第 (\d+)/(\d+) 章 —— (.+)", prompt)
        if match:
            section_title = match.group(3).strip()
            index, total = int(match.group(1)), int(match.group(2))
        else:
            section_title, index, total = "本节", 1, 1
        # 忠实模式：块翻译（尽量保留原文内容）
        chunk_match = re.search(r"原文片段：\n([\s\S]*?)(?:\n\n规则|\Z)", prompt)
        if chunk_match and "忠实翻译" in prompt:
            return f"### 第 {index} 部分\n\n{chunk_match.group(1).strip()}"
        narrative = self._narrative_type(prompt)
        material = _extract_material(prompt)
        numbers = _extract_numbers(material)
        evidence = f"素材给出的关键数据是 {numbers[0]}" if numbers else "素材内容已完整覆盖要点"
        if narrative == "project_intro":
            body = (
                f"### {section_title}\n\n"
                f"如果你正在处理类似问题，先看这个项目是否匹配自己的场景。{evidence}，"
                "但它是否值得采用，还要看接入前提、适用边界与维护成本。"
            )
            if index == total:
                body += "\n\n采用前建议先核对部署条件、数据口径与团队维护能力，再决定是否小范围试用。"
        elif narrative == "github_deep_dive":
            body = (
                f"### {section_title}\n\n"
                f"从源码实现看，这一节要核对具体模块边界与调用链，避免只复述项目介绍。{evidence}。"
                "当前证据能支持实现方式，但不能自动推出性能或架构优势，仍需对照测试条件。"
            )
            if index == total:
                body += "\n\n架构取舍的代价需要回到真实负载验证；未明确的基准与失败模式仍是待确认问题。"
        elif narrative == "technical_explainer":
            body = (
                f"### {section_title}\n\n"
                f"先把机制拆成输入、状态变化与输出三步来理解。{evidence}，"
                "每一步都对应一个前提条件，忽略前提就容易把现象当成原因。"
            )
            if index == total:
                body += "\n\n可以用一个最小例子复述机制，并检查失效条件与常见误区是否被忽略。"
        elif narrative == "product_comparison":
            body = (
                f"### {section_title}\n\n"
                f"比较时先固定版本、场景与维度。{evidence}，"
                "能力差异需要和成本、迁移代价放在同一张表里看，才能得到有条件的选型判断。"
            )
            if index == total:
                body += "\n\n如果场景变化，选择条件也会变化；先验证关键前提，再决定采用哪一方。"
        elif narrative == "industry_trend":
            body = (
                f"### {section_title}\n\n"
                f"先看可验证的变化信号，而不是直接给出宏大预测。{evidence}，"
                "驱动因素和约束条件要分开讨论，单点案例只能作为线索。"
            )
            if index == total:
                body += "\n\n接下来应跟踪可观察指标；如果关键条件不成立，当前趋势判断需要下调。"
        else:  # personal_opinion
            body = (
                f"### {section_title}\n\n"
                f"我的判断是：这件事的关键要看它能否在具体约束下持续成立，表面热度不足以说明价值。{evidence}，"
                "这个判断建立在现有素材上，仍可能因使用成本或场景差异而调整。"
            )
            if index == total:
                body += (
                    "\n\n:::opinion\n"
                    "从现有素材看，我更倾向先小范围验证，再决定是否扩大使用；"
                    "如果后续出现维护成本或失败模式的反证，我会改变这个判断。\n:::"
                )
        article_type = self._article_type(prompt)
        type_tails = {
            "project_recommendation": "这一节给出采用条件与适用边界，避免只罗列功能。",
            "product_experience": "这一节从具体使用场景说明体验与代价，不虚构未提供的亲历细节。",
            "tutorial": "这一节给出可执行的步骤与验证方式，命令与参数以事实清单为准。",
            "deep_analysis": "这一节回到源码实现与设计取舍，区分实现事实与推断。",
            "hot_take": "这一节先核对事件信号，再讨论驱动因素与不确定性。",
            "opinion_commentary": "这一节给出有边界的判断，并回应可能的反方观点。",
            "technical_explainer": "这一节用最小例子说明机制步骤与失效边界。",
            "product_comparison": "这一节按统一维度并列差异，给出选择条件。",
        }
        tail = type_tails.get(article_type)
        if tail and tail not in body:
            body += f"\n\n{tail}"
        return body

    def _titles(self, prompt: str) -> str:
        numbers = _extract_numbers(prompt, limit=2)
        number = numbers[0] if numbers else "42%"
        types = ["tech_value", "experience", "opinion", "question", "news"]
        return json.dumps({
            "titles": [
                {"title": f"{number} 背后的工具哲学", "type": types[i % len(types)],
                 "formula": "数字结果型" if i % 2 == 0 else "悬念缺口型",
                 "explanation": "数字前置制造好奇缺口", "score": round(8.6 - i * 0.3, 1)}
                for i in range(6)
            ]
        }, ensure_ascii=False)

    def _quality(self, prompt: str) -> str:
        return json.dumps({
            "score": 7.5,
            "issues": [],
            "suggestions": ["Mock 建议：正式使用时配置真实模型获得真实质检"],
        }, ensure_ascii=False)

    def _deai(self, prompt: str) -> str:
        # 回显文章（去掉 Prompt 头部与尾部规则），并象征性压缩部分套话
        tail = prompt.split("文章全文：", 1)[-1].strip()
        if "\n规则：" in tail:
            tail = tail.split("\n规则：", 1)[0].strip()
        if tail.endswith("直接输出改写后的全文。"):
            tail = tail[: -len("直接输出改写后的全文。")].strip()
        return tail if tail else "### 兜底\n\n去 AI 味输出异常"

    def _deai_analyze(self, prompt: str) -> str:
        # 确定性检测：文章里真实出现的机械词都报出来（Mock 也不编位置）
        tail = prompt.split("【文章全文】\n", 1)[-1]
        article = tail.split("要求：", 1)[0]
        issues = []
        known = ["首先", "其次", "综上所述", "总而言之", "值得注意的是", "不难发现",
                 "由此可见", "在当今快速发展的时代", "不仅如此", "让我们一起来看看",
                 "不言而喻", "具有重要意义", "开启全新篇章", "赋能", "引领变革",
                 "颠覆式创新", "你怎么看", "欢迎评论区", "未来可期"]
        for index, line in enumerate(article.split("\n"), start=1):
            for word in known:
                if word in line:
                    issues.append({
                        "rule_key": f"mock_{word}", "category": "WORDING", "severity": 2,
                        "location": index, "excerpt": line.strip()[:40],
                        "message": f"机械表达：{word}", "suggestion": "删除或口语化", "confidence": 0.9,
                    })
        return json.dumps({"issues": issues[:20]}, ensure_ascii=False)

    def _deai_rewrite(self, prompt: str) -> str:
        # 回显文章，并把常见机械词简单替换（保持数字与结构不变）
        tail = prompt.split("【文章初稿】\n", 1)[-1].strip()
        text = tail
        for word, repl in (("首先，", "先说"), ("其次，", "再说"), ("综上所述，", "回头看，"),
                           ("总而言之，", "总的来说，"), ("值得注意的是，", ""), ("不难发现，", ""),
                           ("由此可见，", ""), ("在当今快速发展的时代，", ""), ("不仅如此，", ""),
                           ("让我们一起来看看。", ""), ("不言而喻，", "")):
            text = text.replace(word, repl)
        return text

    def _style_extract(self, prompt: str) -> str:
        """终稿偏好提取（Mock）：对 Prompt 里的修改片段做确定性分析。

        Mock 不引模型——它把 before/after 里真实出现的修改模式转成偏好提案。
        检测两类：机械词删除（词语偏好）+ 标题改为问句（结构偏好）。
        """
        pairs = re.findall(
            r"原：(.{1,120}?)\n\s*改：(.{1,120}?)(?:\n|$)", prompt, re.DOTALL
        )
        preferences = []
        seen_rules = set()

        for before, after in pairs:
            # 检测机械词删除（词语偏好）
            for word, label in (
                ("首先", "机械开场词"), ("其次", "机械连接词"), ("综上所述", "机械总结"),
                ("值得注意的是", "填充提示语"), ("不仅如此", "机械递进"), ("总而言之", "套话总结"),
            ):
                if word in before and word not in after:
                    rule = f"避免{label}「{word}」开场或过渡，直接进入正题"
                    if rule not in seen_rules:
                        seen_rules.add(rule)
                        preferences.append({
                            "rule": rule, "category": "LANGUAGE",
                            "evidence": f"原：{before.strip()[:40]} → 改：{after.strip()[:40]}",
                            "confidence": 0.72 if "值得注意的是" in before else 0.58,
                            "suggested_action": "后续写作直接删除该类开场词",
                        })

            # 检测标题改为问句（结构偏好）
            if before.strip().startswith("#") and "？" in after and "？" not in before:
                rule = "小标题用问题形式，直接抛出读者关心的问题"
                if rule not in seen_rules:
                    seen_rules.add(rule)
                    preferences.append({
                        "rule": rule, "category": "STRUCTURE",
                        "evidence": f"原：{before.strip()[:40]} → 改：{after.strip()[:40]}",
                        "confidence": 0.65,
                        "suggested_action": "章节标题优先用问句引导",
                    })

            # 检测空洞总结被替换为具体结论（结尾偏好）
            hollow_words = ("综上所述", "总而言之", "由此可见", "总的来说")
            if any(w in before for w in hollow_words) and not any(w in after for w in hollow_words):
                rule = "结尾用具体结论或行动建议收束，不写空洞总结"
                if rule not in seen_rules:
                    seen_rules.add(rule)
                    preferences.append({
                        "rule": rule, "category": "STRUCTURE",
                        "evidence": f"原：{before.strip()[:40]} → 改：{after.strip()[:40]}",
                        "confidence": 0.66,
                        "suggested_action": "结尾给出具体判断或下一步行动",
                    })

        # 兜底：如果 above 没产任何偏好但确实有修改片段 → 产出通用精简偏好
        if not preferences and pairs:
            preferences.append({
                "rule": "正文精简：删掉冗余过渡，保留核心信息",
                "category": "CONTENT",
                "evidence": f"共 {len(pairs)} 处修改片段",
                "confidence": 0.55,
                "suggested_action": "后续写作控制段落长度，避免冗余",
            })
            seen_rules.add("condense")

        return json.dumps({
            "language_preferences": preferences[:10],
            "avoid_patterns": list(seen_rules),
        }, ensure_ascii=False)

    def _style_import(self, prompt: str) -> str:
        titles = re.findall(r"范文 \d+：《(.+?)》", prompt)
        return json.dumps({
            "articles": [
                {"title": t, "style_summary": "Mock 提炼：短句为主、直接给结论"}
                for t in titles
            ],
            "category": "LANGUAGE",
            "style_rules": [
                "多用短句，一句话一个信息点",
                "开头直接抛出核心问题",
                "小标题口语化，不用对仗句式",
            ],
        }, ensure_ascii=False)

    def _style_test(self, prompt: str) -> str:
        topic = ""
        m = re.search(r"主题：(.+)", prompt)
        if m:
            topic = m.group(1).strip()
        has_style = "个人写作风格画像" in prompt
        style_echo = ""
        if has_style:
            m2 = re.search(r"【个人写作风格画像（必须遵循）】\n([\s\S]*?)(?:\n\n直接输出|$)", prompt)
            style_echo = (m2.group(1) if m2 else "")[:80]
        if has_style:
            body = f"先说结论：关于{topic}，最值得关注的是它的第一手体验。"
            if style_echo:
                body += f"（遵循风格画像：{style_echo[:40]}…）"
            return body
        return f"在当今技术快速发展的时代，{topic}成为备受关注的话题。首先，让我们一起来了解一下它的背景与意义。"


    # ---- 风格 A/B/C 对比（Prompt 05）：确定性区分三种注入模式 ----

    @staticmethod
    def _compare_snippet(material: str, limit: int = 70) -> str:
        """从素材中提取纯文本片段（只使用素材已有内容，不编造事实）。"""
        pieces: list[str] = []
        in_fence = False
        for raw in (material or "").splitlines():
            line = raw.strip()
            if line.startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence or not line:
                continue
            line = re.sub(r"^#{1,6}\s*", "", line)
            line = re.sub(r"^[-*+]\s+", "", line)
            line = re.sub(r"^\d+[.)、]\s*", "", line)
            line = re.sub(r"`([^`]*)`", r"\1", line)
            pieces.append(line)
            if len("".join(pieces)) >= limit:
                break
        text = "".join(pieces).strip().rstrip("。；;")
        if len(text) > limit:
            window = text[:limit]
            # 优先在标点处截断，避免把「27%」截成「2」这类假数值（事实核对会误判编造）
            boundary = max(window.rfind("。"), window.rfind("；"), window.rfind("，"))
            if boundary >= max(10, limit // 2):
                text = window[:boundary]
            elif (
                limit < len(text)
                and (text[limit - 1].isdigit() or text[limit - 1] == ".")
                and (text[limit].isdigit() or text[limit] in ".%")
            ):
                text = re.sub(r"\d+(?:\.\d*)?%?$", "", window).rstrip("，,、：:（(")
            else:
                text = window
        return text.strip() or "素材提供了核心信息"

    @staticmethod
    def _compare_line(pattern: str, prompt: str) -> str:
        match = re.search(pattern, prompt)
        return match.group(1).strip() if match else ""

    def _style_compare(self, prompt: str) -> str:
        variant_match = re.search(r"本次生成模式：([ABC])", prompt)
        variant = variant_match.group(1) if variant_match else "A"
        material_match = re.search(r"【素材正文】\n([\s\S]*?)(?:\n\n【|\Z)", prompt)
        material = material_match.group(1).strip() if material_match else prompt
        title_src = self._compare_line(r"素材标题：(.+)", prompt)
        instr = self._compare_line(r"创作要求：(.+)", prompt)
        topic = (instr or title_src or material.strip().splitlines()[0] if material.strip() else "素材主题")[:28]
        numbers = _extract_numbers(material, limit=4)
        nums_text = "、".join(numbers)
        snippet = self._compare_snippet(material)
        plain = self._compare_plain(topic, nums_text, snippet)

        has_writing = any(
            marker in prompt
            for marker in ("【作者身份", "【作者品牌", "【写作个性", "【文章习惯", "【表达偏好")
        )
        has_rules = "【作者规则" in prompt
        has_corpus = "【作者示例" in prompt or "你的历史终稿片段" in prompt
        has_visual = "结构化视觉习惯" in prompt
        faithful = "忠实模式约束" in prompt or "忠实模式红线" in prompt
        if variant == "A" or (variant == "B" and not has_writing) or (
            variant == "C" and not (has_writing or has_rules or has_corpus or has_visual)
        ):
            return plain

        opening = self._compare_line(r"- 固定开头[^：]*：(.+)", prompt)
        ending = self._compare_line(r"- 固定结尾[^：]*：(.+)", prompt)
        signature = self._compare_line(r"- 作者签名[^：]*：(.+)", prompt)

        if faithful:
            lines = [f"# {topic}", ""]
            if opening:
                lines += [opening, ""]
            lines += [
                f"素材原文的要点是：{snippet}。",
                "",
                f"其中可核验的数据包括：{nums_text}。",
                "",
                "以上内容均来自素材，不额外引申。",
            ]
            if ending:
                lines += ["", ending]
            return "\n".join(lines).strip()

        if variant == "B":
            lines = [f"# {topic}：我的实战判断", ""]
            if opening:
                lines += [opening, ""]
            lines += [
                f"素材给出的关键信息是：{snippet}。",
                "",
                f"我认为，理解 {topic} 不能只看概念，关键是这些可核验的细节：{nums_text}。",
                "",
                "## 先说结论",
                "",
                f"我的判断是：{topic} 的价值来自素材里已经出现的证据（{nums_text}），其余延伸结论都需要更多验证。",
                "",
                "## 关键细节",
                "",
                f"- 素材提到的数据：{nums_text}",
                f"- 需要结合原文语境理解：{snippet}",
                "",
                "## 写在最后",
                "",
            ]
            if ending:
                lines += [ending]
            else:
                lines += ["本文基于素材中的公开信息整理，结论仅代表个人判断。"]
            if signature:
                lines += ["", signature]
            return "\n".join(lines).strip()

        # C：品牌 + 作者规则 + 历史片段 + 结构化视觉习惯（确定性区别于 B）
        rules_match = re.search(r"【作者规则[^\n]*】\n([\s\S]*?)(?:\n\n【|\Z)", prompt)
        rules_text = rules_match.group(1) if rules_match else ""
        prefer_question = bool(
            has_rules and ("问句" in rules_text or "？" in rules_text or "问题" in rules_text)
        )
        if prefer_question:
            headings = [
                f"## 为什么 {topic} 值得重新看？",
                "## 哪些细节最关键？",
                "## 我的判断是什么？",
            ]
        else:
            headings = ["## 直接说结论", "## 关键证据", "## 我的判断"]
        lines = [f"# {topic}：先给结论", ""]
        if opening:
            lines += [opening, ""]
        lines += [f"先说结论：{snippet}。", ""]
        lines += [f"我的判断是，{topic} 的核心在于素材给出的几个事实。", ""]
        lines += [headings[0], "", f"关键是 {nums_text}。", ""]
        lines += [
            f"> {snippet}",
            "",
            headings[1],
            "",
            f"- **数据点**：{nums_text}",
            "- **适用前提**：以素材原文为准，不额外引申",
            "",
        ]
        if has_visual:
            lines += ["", "**视觉提示**：先看数据，再看结论。", ""]
        lines += [headings[2], "", "我更倾向于把结论建立在可核验的事实上，而不是堆砌形容词。", ""]
        lines += ["本质上，风格服务于信息表达；素材里的事实始终优先。", ""]
        if ending:
            lines += [ending, ""]
        if signature:
            lines += [signature]
        return "\n".join(lines).strip()

    def _compare_plain(self, topic: str, nums_text: str, snippet: str) -> str:
        return "\n".join([
            f"# {topic}",
            "",
            f"在当今技术快速发展的时代，{topic}成为备受关注的话题。{snippet}。相关数据包括 {nums_text}。",
            "",
            "## 背景",
            "",
            f"首先，从素材可以看到，{topic}涉及多个方面。素材中提到的关键信息包括：{snippet}。",
            "",
            "## 核心要点",
            "",
            f"其次，素材给出的数据（{nums_text}）说明了它的基本表现。综合来看，这些信息仍然需要结合具体场景判断。",
            "",
            "## 总结",
            "",
            f"综上所述，{topic}值得关注。未来可期，让我们一起持续观察。",
        ])

    def _deai_validate(self, prompt: str) -> str:
        return json.dumps({
            "naturalness": 7.2, "info_density": 7.0, "repetition_control": 7.5,
            "structure": 7.8, "style_match": 7.0,
            "comment": "Mock 评分：结构与信息密度中等，可配置真实模型获得有意义的评估",
        }, ensure_ascii=False)

    # ---- 质量评估与选择性修订（Prompt 02） ----

    _QUALITY_FILLERS = (
        "值得注意的是", "综上所述", "总而言之", "众所周知", "由此可见",
        "不难发现", "总的来说", "在当今", "随着", "换句话说",
    )

    @staticmethod
    def _quality_article(prompt: str) -> str:
        match = re.search(r"<<<ARTICLE>>>\n([\s\S]*?)\n<<<END_ARTICLE>>>", prompt)
        return (match.group(1) if match else "").strip()

    def _quality_evaluate(self, prompt: str) -> str:
        content = self._quality_article(prompt)
        paragraphs = [
            p.strip()
            for p in re.split(r"\n\s*\n", content)
            if p.strip() and not p.strip().startswith("#")
        ]
        body_lines = [
            line.strip()
            for line in content.split("\n")
            if line.strip() and not line.strip().startswith("#")
        ]
        sentences = [
            sentence.strip()
            for line in body_lines
            for sentence in re.split(r"(?<=[。！？])", line)
            if 8 <= len(sentence.strip()) <= 120
        ]
        issues: list[dict] = []
        for filler in self._QUALITY_FILLERS:
            hit = next((s for s in sentences if filler in s), None)
            if hit:
                issues.append({
                    "dimension": "readability",
                    "severity": "minor",
                    "excerpt": hit,
                    "message": f"出现套话/机械过渡词「{filler}」",
                    "why": "模板化过渡词会让行文显得空洞，降低可读性",
                    "suggestion": "删去该过渡词，直接陈述结论或事实",
                    "need_regenerate": False,
                })
                break
        long_para = next((p for p in paragraphs if len(re.sub(r"\s+", "", p)) > 300), None)
        if long_para:
            issues.append({
                "dimension": "readability",
                "severity": "minor",
                "excerpt": long_para[:60],
                "message": "段落过长，信息密度高但阅读负担重",
                "why": "长段缺少停顿，读者难以快速抓住重点",
                "suggestion": "按语义拆分为 2-3 个短段，每段聚焦一个观点",
                "need_regenerate": False,
            })
        char_count = len(re.sub(r"\s+", "", content))
        heading_count = len(re.findall(r"^#{1,6}\s+", content, re.MULTILINE))
        scores = {
            "factual_accuracy": 82,
            "source_coverage": 80,
            "technical_depth": 80 if char_count > 600 else 70,
            "information_density": 80,
            "readability": 78 if issues else 84,
            "logical_coherence": 80,
            "originality": 76,
            "style_consistency": 80,
            "structure_quality": 82 if heading_count >= 2 else 68,
            "completeness": 80 if char_count > 800 else 68,
        }
        feedback = {
            key: {
                "score": score,
                "evidence": [f"Mock 审阅：正文 {char_count} 字、{heading_count} 个标题"],
                "suggestions": [],
            }
            for key, score in scores.items()
        }
        if issues:
            feedback["readability"]["suggestions"] = ["删除套话过渡词，拆分过长段落"]
        return json.dumps({
            "summary": f"Mock 审阅：正文 {char_count} 字，结构基本完整，仍有可优化的表达问题。",
            "dimension_feedback": feedback,
            "issues": issues[:12],
        }, ensure_ascii=False)

    def _quality_revise(self, prompt: str) -> str:
        content = self._quality_article(prompt)
        issues_match = re.search(
            r"<<<ISSUES_JSON>>>\n([\s\S]*?)\n<<<END_ISSUES_JSON>>>", prompt
        )
        issues: list[dict] = []
        if issues_match:
            try:
                parsed = json.loads(issues_match.group(1))
                issues = [i for i in parsed if isinstance(i, dict)]
            except json.JSONDecodeError:
                issues = []
        revised = content
        applied: list[str] = []
        changes: list[dict] = []

        def strip_fillers(text: str) -> str:
            cleaned = text
            for filler in self._QUALITY_FILLERS:
                for variant in (f"{filler}，", f"{filler}、", f"{filler}：", filler):
                    cleaned = cleaned.replace(variant, "")
            return cleaned

        def para_key(para: str) -> str:
            return re.sub(r"\s+", "", strip_fillers(para))

        for issue in issues:
            issue_id = str(issue.get("issue_id") or "")
            issue_type = str(issue.get("issue_type") or "")
            message = str(issue.get("message") or "")
            excerpt = str(issue.get("excerpt") or "")
            before = revised

            if issue_type == "duplicate_paragraph" or ("重复" in message and "段" in message):
                paragraphs = revised.split("\n\n")
                seen: set[str] = set()
                kept: list[str] = []
                for para in paragraphs:
                    key = para_key(para)
                    if key and key in seen:
                        continue
                    if key:
                        seen.add(key)
                    kept.append(para)
                revised = "\n\n".join(kept)
            elif issue_type == "duplicate_sentence" or ("重复" in message and "句" in message):
                seen_sentences: set[str] = set()
                rebuilt_lines: list[str] = []
                for line in revised.split("\n"):
                    parts = re.split(r"(?<=[。！？])", line)
                    out_parts: list[str] = []
                    for part in parts:
                        key = re.sub(r"\s+", "", strip_fillers(part))
                        if len(key) >= 12 and key in seen_sentences:
                            continue
                        if len(key) >= 12:
                            seen_sentences.add(key)
                        out_parts.append(part)
                    rebuilt_lines.append("".join(out_parts))
                revised = "\n".join(rebuilt_lines)
            elif issue_type == "malformed_heading":
                revised = re.sub(
                    r"^(#{1,6})([^\s#].*)$", r"\1 \2", revised, flags=re.MULTILINE
                )
            elif issue_type == "unclosed_code_fence":
                if revised.count("```") % 2 == 1:
                    revised = revised.rstrip() + "\n```"
            elif issue_type == "empty_link":
                revised = re.sub(r"\[([^\]\n]*)\]\(\s*\)", r"\1", revised)
            elif issue_type == "empty_image_link":
                revised = re.sub(r"!\[[^\]\n]*\]\(\s*\)", "", revised)
            elif issue_type == "placeholder_leftover":
                revised = re.sub(
                    r"\bTODO\b|\bTBD\b|\bFIXME\b|待补充|待完善|此处省略|占位符|Lorem ipsum|PLACEHOLDER"
                    r"|\{\{[^{}\n]+\}\}",
                    "相关内容",
                    revised,
                    flags=re.IGNORECASE,
                )
            elif (
                issue_type == "hollow_phrasing"
                or "套话" in message
                or any(filler in excerpt for filler in self._QUALITY_FILLERS)
            ):
                revised = strip_fillers(revised)

            if revised != before:
                applied.append(issue_id)
                changes.append({
                    "issue_id": issue_id,
                    "change": f"按问题「{message[:40]}」完成修订",
                })

        revised = revised.strip()
        return json.dumps({
            "summary": f"Mock 修订：共处理 {len(applied)} 项问题。",
            "revised_content": revised,
            "applied_issue_ids": applied,
            "changes": changes,
        }, ensure_ascii=False)

    def _paragraph_assist(self, prompt: str) -> str:
        action_match = re.search(r"action=(\w+)", prompt)
        action = action_match.group(1) if action_match else "polish"
        sel_match = re.search(
            r"【选中段落（待处理原文）】\n([\s\S]*?)(?:\n\n【后文语境|\n\n【可靠素材|\n\n请输出|$)",
            prompt,
        )
        selection = (sel_match.group(1).strip() if sel_match else prompt[:200]).strip()
        mat_match = re.search(
            r"【可靠素材与事实依据[^\n]*】\n([\s\S]*?)(?:\n\n请输出|$)",
            prompt,
        )
        material = mat_match.group(1).strip() if mat_match else ""
        cleaned = selection
        for w, repl in (
            ("首先，", ""),
            ("其次，", ""),
            ("值得注意的是，", ""),
            ("综上所述，", "归根结底，"),
            ("在当今快速发展的时代，", ""),
        ):
            cleaned = cleaned.replace(w, repl)

        if action == "polish":
            revised = f"{cleaned.rstrip('。')}，表达更紧凑清晰。"
            explanation = "理顺句式衔接并去除冗余修饰，保留全部事实与数值"
        elif action == "deai":
            revised = cleaned if cleaned != selection else f"直接看结论：{selection.lstrip()}"
            explanation = "清理机械过渡词与套话表达，改为平实自然口吻"
        elif action == "expand":
            nums = _extract_numbers(material or selection, limit=2)
            revised = (
                f"{selection}\n\n进一步拆解其背后的机制：结合上下文中的关键指标（如 {nums[0]}），"
                "这种设计在实际工程落地时能够显著降低维护负担。"
            )
            explanation = "围绕原段核心论点补充推理链条与落地语境"
        elif action == "condense":
            first_part = re.split(r"[。；\n]", cleaned)[0].strip()
            revised = f"{first_part}。" if first_part else cleaned[: max(20, len(cleaned) // 2)]
            explanation = "提炼核心结论，删减次要铺垫与重复表述"
        elif action == "rewrite":
            revised = f"换个角度来看：{cleaned}"
            explanation = "重组段落切入角度，保持原有技术事实完全一致"
        elif action == "explain":
            revised = f"{selection}\n\n> 技术拆解：通俗来说，该机制通过职责隔离减少阻塞开销，从而稳定吞吐表现。"
            explanation = "补充面向读者的通俗工程原理说明"
        elif action == "add_case":
            fact_line = ""
            for line in material.splitlines():
                s = line.strip(" -•\t")
                if len(s) >= 6:
                    fact_line = s[:80]
                    break
            revised = f"{selection}\n\n以可靠素材中的实证为例：{fact_line or cleaned[:60]}。"
            explanation = "严格引用已采集素材与提取事实补充例证，未编造外部案例"
        elif action == "tone":
            tone_match = re.search(r"调整为「([^」]+)」", prompt)
            tone_label = tone_match.group(1) if tone_match else "务实克制"
            revised = f"（{tone_label}）{cleaned}"
            explanation = f"已按「{tone_label}」语气调整行文节奏"
        else:
            revised = cleaned
            explanation = "已完成段落优化"

        return json.dumps({"revised": revised, "explanation": explanation}, ensure_ascii=False)

    def _trending_analyze(self, prompt: str) -> str:
        title_match = re.search(r"标题：(.+)", prompt)
        title = (title_match.group(1).strip() if title_match else "这条热点")[:80]
        return json.dumps(
            {
                "summary_zh": f"{title}。摘要只转述来源标题和摘要里已经出现的信息。",
                "background": "推断：讨论来自开发者社区，具体起因需要回到原文核对。",
                "core_event": "来源确认了标题中的事件；社区后续反应尚未在原文中证实。",
                "technical_value": "推断：适合写成面向开发者的解读，但价值判断不是来源事实。",
                "potential_impact": "推断：可能影响工具选型，影响范围未被来源量化。",
                "article_angles": [
                    {"name": "核对原文后的技术解读", "reason": "先写来源能证实的事实，再单独标出推断"}
                ],
                "titles": [f"{title}：先核对来源"],
                "relevance_score": 0.72,
            },
            ensure_ascii=False,
        )
