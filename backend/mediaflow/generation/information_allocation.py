"""全文信息分配表：写作前明确每个信息点的主解释章节与复用边界。

逐章节生成时，模型容易重复解释同一概念或提前讲完后续章节内容。
本模块从 EditorialBrief 与 ArticleOutline 动态派生信息点（不含任何题材硬编码），
产出可审计的分配表，并在章节写作上下文中注入「本章只允许贡献的新信息」。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mediaflow.generation.schemas import ArticleOutline, EditorialBrief, OutlineSection

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{2,}|\d+(?:\.\d+)?")
_STOP = {
    "一个", "这个", "那个", "可以", "需要", "如何", "什么", "为什么", "是否", "以及",
    "并且", "但是", "因为", "所以", "通过", "对于", "我们", "读者", "文章", "本章",
    "项目", "工具", "方案", "能力", "问题", "场景", "使用", "实现", "介绍",
    # 跨题材通用编辑措辞，不作为「信息点命中」的证据
    "代价", "证据", "分析", "推断", "判断", "性质", "体验", "编造", "结合", "标明",
    "说明", "模块", "源码", "结构", "结论", "取舍", "反方", "覆盖", "依据", "回答",
    "哪些", "基于", "围绕", "同时", "指出", "给出", "具体", "主要是", "方面", "内容",
}


def _tokens(text: str) -> set[str]:
    """中文按 bigram 切分，避免整段中文被当成单个 token 造成误命中。"""
    out: set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text or ""):
        for index in range(len(run) - 1):
            bigram = run[index : index + 2]
            if bigram not in _STOP:
                out.add(bigram)
    for token in _TOKEN_RE.findall(text or ""):
        lowered = token.lower()
        if lowered not in _STOP and len(lowered) >= 2:
            out.add(lowered)
    return out


def _similarity(a: str, b: str) -> float:
    left, right = _tokens(a), _tokens(b)
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


@dataclass(frozen=True)
class InformationItem:
    item_id: str
    content: str
    primary_section_id: str
    primary_section_title: str
    reuse_policy: str = "no_repeat"  # no_repeat | short_recap | reference_only
    allowed_reuse_sections: tuple[str, ...] = ()
    used: bool = False
    occurred_sections: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "item_id": self.item_id,
            "content": self.content,
            "primary_section_id": self.primary_section_id,
            "primary_section_title": self.primary_section_title,
            "reuse_policy": self.reuse_policy,
            "allowed_reuse_sections": list(self.allowed_reuse_sections),
            "used": self.used,
            "occurred_sections": list(self.occurred_sections),
        }


@dataclass(frozen=True)
class InformationAllocationPlan:
    topic: str
    items: tuple[InformationItem, ...] = ()
    section_allowance: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def for_section(self, section_id: str) -> tuple[InformationItem, ...]:
        return tuple(item for item in self.items if item.primary_section_id == section_id)

    def reused_elsewhere(self, section_id: str) -> tuple[InformationItem, ...]:
        return tuple(
            item
            for item in self.items
            if item.primary_section_id != section_id
            and section_id in item.allowed_reuse_sections
        )

    def render(self) -> str:
        lines = [
            f"【全文信息分配表】文章主题：{self.topic or '未命名'}",
            "规则：主解释章节完整展开；其它章节只允许简短引用结论，不重复解释同一概念或观点。",
        ]
        for item in self.items:
            lines.append(
                f"- {item.item_id} {item.content[:110]}｜主解释：{item.primary_section_id} "
                f"({item.primary_section_title})｜复用策略：{item.reuse_policy}"
                + (
                    f"｜可引用章节：{','.join(item.allowed_reuse_sections)}"
                    if item.allowed_reuse_sections
                    else ""
                )
            )
        return "\n".join(lines)

    def render_for_section(self, section_id: str) -> str:
        primary = self.for_section(section_id)
        reused = self.reused_elsewhere(section_id)
        lines = [f"【本章信息分配（{section_id}）】"]
        if primary:
            for item in primary:
                lines.append(
                    f"- 本章主解释：{item.content[:120]}（{item.reuse_policy}；"
                    f"后续章节{'仅可引用结论' if item.reuse_policy != 'no_repeat' else '不得重复'}）"
                )
        else:
            lines.append("- 本章无需引入全新信息点，请围绕本章研究问题连接已有结论")
        if reused:
            for item in reused:
                lines.append(
                    f"- 可简短回顾（禁止重新解释）：{item.content[:90]}（主解释在 {item.primary_section_id}）"
                )
        return "\n".join(lines)

    def to_dict(self) -> dict[str, object]:
        return {
            "topic": self.topic,
            "items": [item.to_dict() for item in self.items],
            "section_allowance": {k: list(v) for k, v in self.section_allowance.items()},
        }


def _assign_reuse_policy(
    content: str, section: OutlineSection, later_sections: list[OutlineSection]
) -> tuple[str, tuple[str, ...]]:
    """与后续章节信息高度重叠时，只允许后续章节引用本节点论。"""
    overlapping: list[str] = []
    for later in later_sections:
        combined = " ".join(
            [later.core_message or later.key_message, *later.must_include, later.section_title]
        )
        if _similarity(content, combined) >= 0.45:
            overlapping.append(later.section_id or later.id)
    if overlapping:
        return "short_recap", tuple(overlapping[:2])
    return "no_repeat", ()


def build_information_allocation(
    outline: ArticleOutline, brief: EditorialBrief
) -> InformationAllocationPlan:
    """从大纲与 Brief 动态构建信息分配表（不依赖任何题材词表）。"""
    sections = list(outline.sections)
    items: list[InformationItem] = []
    counter = 0

    def add(content: str, section: OutlineSection, later: list[OutlineSection]) -> None:
        nonlocal counter
        clean = (content or "").strip()
        if not clean or len(clean) < 4:
            return
        if any(_similarity(clean, existing.content) >= 0.85 for existing in items):
            return
        counter += 1
        sid = section.section_id or section.id
        policy, allowed = _assign_reuse_policy(clean, section, later)
        items.append(
            InformationItem(
                item_id=f"info-{counter:02d}",
                content=clean,
                primary_section_id=sid,
                primary_section_title=section.section_title,
                reuse_policy=policy,
                allowed_reuse_sections=allowed,
            )
        )

    for idx, section in enumerate(sections):
        later = sections[idx + 1 :]
        add(section.core_message or section.key_message, section, later)
        for must in section.must_include[:4]:
            add(must, section, later)
        if section.author_analysis:
            add(f"作者分析：{section.author_analysis}", section, later)

    # Brief 中的事实/项目方观点/作者判断按重叠度分配到主解释章节
    for group in (brief.known_facts[:6], brief.project_claims[:4], brief.author_analysis[:3]):
        for statement in group:
            best = max(
                sections,
                key=lambda s: _similarity(
                    statement, f"{s.core_message} {s.section_title} {' '.join(s.must_include)}"
                ),
                default=None,
            )
            if best is not None:
                best_idx = next(
                    (idx for idx, section in enumerate(sections) if section is best),
                    len(sections),
                )
                add(statement, best, sections[best_idx:])

    allowance: dict[str, tuple[str, ...]] = {}
    for section in sections:
        sid = section.section_id or section.id
        allowance[sid] = tuple(
            item.content for item in items if item.primary_section_id == sid
        )
    return InformationAllocationPlan(
        topic=outline.working_title or brief.article_angle,
        items=tuple(items),
        section_allowance=allowance,
    )


def mark_information_used(
    plan: InformationAllocationPlan, section_contents: dict[str, str]
) -> InformationAllocationPlan:
    """根据已生成正文标记信息点是否出现及出现章节（确定性 token 检查）。"""
    updated: list[InformationItem] = []
    for item in plan.items:
        key_tokens = sorted(_tokens(item.content), key=len, reverse=True)[:6]
        occurred: list[str] = []
        for sid, content in section_contents.items():
            if key_tokens and _overlap(item.content, content) >= 0.55 and sum(
                1 for token in key_tokens if token in (content or "").lower()
            ) >= max(2, len(key_tokens) // 2):
                occurred.append(sid)
        updated.append(
            InformationItem(
                **{
                    **item.__dict__,
                    "used": bool(occurred),
                    "occurred_sections": tuple(occurred),
                }
            )
        )
    return InformationAllocationPlan(
        topic=plan.topic, items=tuple(updated), section_allowance=plan.section_allowance
    )


def detect_information_allocation_violations(
    plan: InformationAllocationPlan, section_contents: dict[str, str]
) -> list[dict[str, str]]:
    """找出信息点被非授权章节提前展开/重复解释的情况。"""
    violations: list[dict[str, str]] = []
    used = mark_information_used(plan, section_contents)
    for item in used.items:
        for sid in item.occurred_sections:
            if sid == item.primary_section_id or sid in item.allowed_reuse_sections:
                continue
            violations.append(
                {
                    "item_id": item.item_id,
                    "primary_section_id": item.primary_section_id,
                    "occurred_section_id": sid,
                    "content": item.content[:120],
                    "reason": "非主解释章节重复展开该信息点",
                    "severity": "warning",
                }
            )
    return violations


_HOLLOW_RE = re.compile(
    r"值得|重要|意义|总之|总而言之|显而易见|毫无疑问|不可或缺|总的来说|综上所述"
)
_HARD_CONTENT_RE = re.compile(r"\d|[A-Za-z_]{2,}|`|https?://|^\s*[-*>|#]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？])")


def _sentences(content: str) -> list[str]:
    out: list[str] = []
    for block in re.split(r"\n\s*\n+", content or ""):
        stripped = block.strip()
        if not stripped or stripped.startswith(("#", "```", "|", ">", "![")):
            continue
        for sentence in _SENTENCE_SPLIT_RE.split(stripped):
            clean = sentence.strip()
            if len(clean) >= 12:
                out.append(clean)
    return out


def _token_set(text: str) -> set[str]:
    return _tokens(text)


def _overlap(a: str, b: str) -> float:
    left, right = _token_set(a), _token_set(b)
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def check_section_information_increment(
    section: OutlineSection,
    content: str,
    *,
    allocation: InformationAllocationPlan,
    previous_contents: dict[str, str],
    later_sections: list[OutlineSection] | None = None,
) -> dict[str, object]:
    """单章完成后的信息增量检查：新信息、重复观点、提前展开、空洞总结、问题回答与事实支撑。"""
    sid = section.section_id or section.id
    primary = allocation.for_section(sid)
    later_ids = {s.section_id or s.id for s in (later_sections or [])}
    sentences = _sentences(content)
    prior_sentences = [
        sentence for text in previous_contents.values() for sentence in _sentences(text)
    ]
    prior_text = "\n".join(previous_contents.values())

    checks: dict[str, bool] = {}
    issues: list[dict[str, str]] = []

    # 1) 是否提供新信息（主解释信息点命中或相对前文出现新事实/解释）
    matched_primary = sum(
        1 for item in primary if _overlap(item.content, content) >= 0.25
    )
    new_tokens = _token_set(content) - _token_set(prior_text)
    checks["has_new_information"] = bool(primary) and matched_primary > 0 or (
        not primary and len(new_tokens) >= 3
    )
    if not checks["has_new_information"]:
        issues.append(
            {
                "code": "no_new_information",
                "severity": "warning",
                "message": f"章节 {sid} 未提供相对前文的新信息或主解释信息点",
            }
        )

    # 2) 是否重复上一章节核心观点/句子
    repeated = [
        sentence
        for sentence in sentences
        if any(_overlap(sentence, prior) >= 0.75 for prior in prior_sentences)
    ]
    checks["no_repeated_viewpoint"] = not repeated
    if repeated:
        issues.append(
            {
                "code": "repeated_viewpoint",
                "severity": "warning",
                "message": f"章节 {sid} 复述了前文观点：{repeated[0][:80]}",
            }
        )

    # 3) 是否提前展开后续章节主解释内容
    premature: list[dict[str, str]] = detect_information_allocation_violations(
        allocation, {sid: content}
    )
    premature = [
        item
        for item in premature
        if item["primary_section_id"] in later_ids
    ]
    checks["no_premature_later_content"] = not premature
    if premature:
        issues.append(
            {
                "code": "premature_later_content",
                "severity": "warning",
                "message": (
                    f"章节 {sid} 提前展开后续章节 {premature[0]['primary_section_id']} "
                    f"的信息点：{premature[0]['content'][:70]}"
                ),
            }
        )

    # 4) 是否出现无意义总结
    hollow = [
        block.strip()[:100]
        for block in re.split(r"\n\s*\n+", content or "")
        if block.strip()
        and not block.strip().startswith(("#", "```", "|", ">", "-", "*"))
        and len(block.strip()) <= 90
        and _HOLLOW_RE.search(block)
        and not _HARD_CONTENT_RE.search(block)
    ]
    checks["no_hollow_summary"] = not hollow
    if hollow:
        issues.append(
            {
                "code": "hollow_summary",
                "severity": "warning",
                "message": f"章节 {sid} 出现无事实支撑的空洞总结：{hollow[0][:70]}",
            }
        )

    # 5) 是否回答本章研究问题（剔除疑问句通用词，只比较与内容相关的术语）
    question = section.research_question or section.reader_question
    question_generic = {
        "回答", "哪些", "是否", "什么", "怎么", "为什么", "如何", "问题",
        "章节", "本章", "读者", "说明", "给出", "能够", "可以", "需要",
    }
    question_tokens = _token_set(question) - question_generic
    checks["answers_research_question"] = (
        not question_tokens
        or len(question_tokens & _token_set(content)) >= max(1, len(question_tokens) // 4)
    )
    if not checks["answers_research_question"]:
        issues.append(
            {
                "code": "research_question_untouched",
                "severity": "warning",
                "message": f"章节 {sid} 未明显回应本章研究问题：{question[:80]}",
            }
        )

    # 6) 是否有事实与分析支撑（证据 ID 或可核对的标识符/数字/结构）
    checks["has_factual_support"] = (
        bool(section.evidence_ids)
        or bool(_HARD_CONTENT_RE.search(content or ""))
        or bool(re.search(r"\d|[A-Za-z_]{2,}", content or ""))
    )
    if not checks["has_factual_support"]:
        issues.append(
            {
                "code": "unsupported_section",
                "severity": "warning",
                "message": f"章节 {sid} 缺少可核对的事实、标识符或证据引用",
            }
        )

    return {
        "section_id": sid,
        "passed": not issues,
        "checks": checks,
        "issues": issues,
        "summary": (
            f"章节 {sid} 信息增量检查通过"
            if not issues
            else f"章节 {sid} 信息增量检查发现 {len(issues)} 项："
            + "；".join(item["code"] for item in issues)
        ),
    }


def render_increment_reminder(findings: list[dict[str, object]]) -> str:
    """把上一章增量检查结果转成下一章写作预算内的简短提醒。"""
    relevant = [item for item in findings if isinstance(item, dict) and item.get("issues")]
    if not relevant:
        return ""
    lines = ["【前文章节增量检查提醒（下一章必须避免）】"]
    for finding in relevant[:2]:
        for issue in list(finding.get("issues") or [])[:3]:
            lines.append(f"- {issue['message']}")
    lines.append("只补充本章尚未提供的新信息，简短引用已有结论即可，不要重新解释。")
    return "\n".join(lines)
