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
    match = re.search(r"文章主题：(.+)", text)
    return match.group(1).strip() if match else "素材主题"


def _extract_material(text: str) -> str:
    match = re.search(r"素材正文（前 \d+ 字）：\n([\s\S]*?)(?:\n\n请输出|\n\n要求|\Z)", text)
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
            "source_research": self._source_research,
            "fact_extraction": self._facts,
            "angle_selection": self._angle,
            "editorial_brief": self._editorial_brief,
            "outline": self._outline,
            "outline_review": self._outline_review,
            "writing": self._writing,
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

    def _angle(self, prompt: str) -> str:
        title = _extract_title(prompt)
        return json.dumps({
            "angle": "数据驱动的务实解读",
            "primary_question": f"{title} 的核心设计取舍是什么，适合什么场景",
            "rationale": "素材包含具体数据，从数据切入最有说服力",
            "hook": "从素材中最突出的数字说起",
            "excluded_angles": ["全面功能罗列", "安装步骤教程"],
        }, ensure_ascii=False)

    def _editorial_brief(self, prompt: str) -> str:
        title = _extract_title(prompt)
        fact_ids = re.findall(r'"fact_id":\s*"(fact-\d+)"', prompt)
        evidence = [f"{fact_id}：素材可核验事实" for fact_id in fact_ids[:4]]
        if not evidence:
            evidence = ["素材正文提到的核心事实"]
        return json.dumps({
            "core_question": f"{title} 的核心设计取舍是什么，适合在什么场景下采用？",
            "target_reader": "正在评估是否引入该方案的后端与平台开发者",
            "reader_pain": "同类方案很多，难以判断该项目的适用边界与真实代价",
            "central_thesis": (
                f"{title} 的价值取决于它解决问题的边界，而不是功能清单的长度；"
                "真正需要判断的是关键设计取舍带来的代价"
            ),
            "key_evidence": evidence,
            "competing_view": (
                "另一种看法是：团队规模小、需求简单时，引入该方案的维护成本可能高于收益，"
                "现成的轻量方案更合适"
            ),
            "author_insight": (
                "从现有实现来看，关键不在功能数量，而在于这些设计取舍带来的代价；"
                "如果实际场景与设计前提不匹配，优势会变成负担，因此需要先验证自己的瓶颈"
            ),
            "article_angle": "数据驱动的务实解读：围绕核心问题拆解设计取舍与适用边界",
            "excluded_topics": ["安装步骤与命令清单", "与核心问题无关的功能罗列", "赞助推广与社区活动"],
            "article_value": "读者能判断该项目是否匹配自己的场景，并知道需要验证哪些前提",
        }, ensure_ascii=False)

    def _outline(self, prompt: str) -> str:
        title = _extract_title(prompt)
        target_match = re.search(r"目标字数：(\d+) 字", prompt)
        target = int(target_match.group(1)) if target_match else 3000
        section_lengths = [int(target * w) for w in (0.2, 0.3, 0.3, 0.2)]
        fact_ids = re.findall(r'"fact_id":\s*"(fact-\d+)"', prompt)
        per_section = max(1, len(fact_ids) // 4) if fact_ids else 0
        def _slice(index: int) -> list[str]:
            if not fact_ids:
                return []
            start = index * per_section
            end = start + per_section if index < 3 else len(fact_ids)
            chunk = fact_ids[start:end]
            return chunk or [fact_ids[min(index, len(fact_ids) - 1)]]
        return json.dumps({
            "sections": [
                {"section_id": "section-1", "title": f"{title}：它解决什么问题",
                 "purpose": "建立认知", "key_points": ["背景与定位"],
                 "section_purpose": "提出核心问题与判断标准，说明为什么值得验证",
                 "section_role": "background",
                 "research_question": f"{title} 试图解决什么问题，前提是什么",
                 "main_question": f"{title} 试图解决什么问题，前提是什么",
                 "key_claims": ["核心价值取决于问题边界而非功能数量"],
                 "required_evidence": ["素材正文的问题描述"],
                 "must_study": ["素材正文的问题描述"],
                 "allowed_evidence": ["素材正文的问题描述"],
                 "new_information": "给出全文要验证的核心问题与判断标准",
                 "information_gain_target": "给出全文要验证的核心问题与判断标准",
                 "previous_section_dependency": "无，开篇提出核心问题",
                 "depends_on": [],
                 "avoid_repeating": ["后续章节不要重复项目背景介绍"],
                 "author_analysis": "结合素材判断该问题在什么前提下成立",
                 "fact_ids": _slice(0), "source_references": ["素材正文"],
                 "estimated_length": section_lengths[0]},
                {"section_id": "section-2", "title": "核心机制拆解",
                 "purpose": "讲清原理", "key_points": ["关键数据", "实现要点"],
                 "section_purpose": "拆解核心机制与关键数据，解释设计取舍",
                 "section_role": "principle",
                 "research_question": "核心机制如何运作，关键数据说明了什么",
                 "main_question": "核心机制如何运作，关键数据说明了什么",
                 "key_claims": ["关键机制决定了性能与适用边界"],
                 "required_evidence": ["素材正文的关键数据"],
                 "must_study": ["素材正文的关键数据"],
                 "allowed_evidence": ["素材正文的关键数据"],
                 "new_information": "给出机制层面的实现要点与数据解释",
                 "information_gain_target": "给出机制层面的实现要点与数据解释",
                 "previous_section_dependency": "承接第一章提出的核心问题",
                 "depends_on": ["section-1"],
                 "avoid_repeating": ["不重复第一章的问题背景"],
                 "author_analysis": "从实现机制推导代价与边界条件",
                 "fact_ids": _slice(1), "source_references": ["素材正文"],
                 "estimated_length": section_lengths[1]},
                {"section_id": "section-3", "title": "实际使用体验",
                 "purpose": "落地演示", "key_points": ["上手路径"],
                 "section_purpose": "说明真实使用路径与落地条件",
                 "section_role": "implementation",
                 "research_question": "在什么条件下使用最有效，落地需要哪些前提",
                 "main_question": "在什么条件下使用最有效，落地需要哪些前提",
                 "key_claims": ["落地效果取决于场景与前提匹配度"],
                 "required_evidence": ["素材正文的使用场景描述"],
                 "must_study": ["素材正文的使用场景描述"],
                 "allowed_evidence": ["素材正文的使用场景描述"],
                 "new_information": "给出落地路径与适用前提",
                 "information_gain_target": "给出落地路径与适用前提",
                 "previous_section_dependency": "基于第二章的机制解释落地方式",
                 "depends_on": ["section-2"],
                 "avoid_repeating": ["不重复机制原理与数据"],
                 "author_analysis": "判断哪些团队适合采用，哪些场景会踩坑",
                 "fact_ids": _slice(2), "source_references": ["素材正文"],
                 "estimated_length": section_lengths[2]},
                {"section_id": "section-4", "title": "总结与建议",
                 "purpose": "收束", "key_points": ["适合谁用"],
                 "section_purpose": "给出适用边界与待验证问题",
                 "section_role": "conclusion",
                 "research_question": "谁应该采用，谁应该观望",
                 "main_question": "谁应该采用，谁应该观望",
                 "key_claims": ["采用前需要验证自身瓶颈与维护成本"],
                 "required_evidence": ["素材正文的局限性说明"],
                 "must_study": ["素材正文的局限性说明"],
                 "allowed_evidence": ["素材正文的局限性说明"],
                 "new_information": "给出明确的适用与不适用清单",
                 "information_gain_target": "给出明确的适用与不适用清单",
                 "previous_section_dependency": "收束前三章的分析结论",
                 "depends_on": ["section-1", "section-2", "section-3"],
                 "avoid_repeating": ["不重复前文论据，只给判断"],
                 "author_analysis": "给出读者可以执行的判断依据",
                 "fact_ids": _slice(3), "source_references": ["素材正文"],
                 "estimated_length": section_lengths[3]},
            ]
        }, ensure_ascii=False)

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
        material = _extract_material(prompt)
        numbers = _extract_numbers(material)
        body = (
            f"### {section_title}\n\n"
            f"本节围绕「{section_title}」展开。"
            + (f"素材给出的关键数据是 {numbers[0]}" if numbers else "素材内容已完整覆盖要点。")
            + "这里展开该要点的背景与实际含义，结合上下文补充说明。"
            * (2 if index % 2 == 0 else 1)
        )
        if index < total:
            body += "\n\n下一节将继续拆解其余要点。"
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
