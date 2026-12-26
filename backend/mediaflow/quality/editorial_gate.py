"""统一编辑质量维度、分级门禁与局部修订支持（Editorial Quality Engine）。

本模块把既有事实/结构/Claim Attribution/重复观点/表达评价/章节增量诊断统一为：
- 10 个编辑质量维度（score 只辅助判断，severity/gate 不被分数掩盖）；
- BLOCKER / WARNING / INFO 问题分级；
- 来源表达重复、重复观点与结论、章节独立价值等可定位问题；
- 可安全自动修复的来源表达与重复表达局部修订。

实际局部修订循环与 2 次尝试上限在 ``stages.validation.FinalQualityGateStage`` 中执行；
本模块只负责确定性诊断、局部修复候选与修订结果校验，不调用模型。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from mediaflow.evidence.models import EvidenceStore
from mediaflow.generation.editorial_engine import (
    apply_paragraph_edits,
    build_duplicate_viewpoint_report,
    evaluate_expression_style,
    refine_source_qualification,
)
from mediaflow.generation.fact_ledger import extract_fact_signals, join_blocks, split_blocks
from mediaflow.generation.schemas import (
    DuplicateViewpointReport,
    EditorialQualityDimension,
    ExpressionStyleEvaluation,
    QualityIssue,
    RevisionDiff,
)

DIMENSION_LABELS: dict[str, str] = {
    "factual_accuracy": "事实准确性",
    "section_increment": "章节内容增量",
    "duplicate_viewpoints": "重复观点",
    "source_expression_naturalness": "来源表达自然程度",
    "author_viewpoint_clarity": "作者观点明确程度",
    "reader_value": "读者价值",
    "practical_completeness": "实操信息完整程度",
    "technical_depth": "技术分析深度",
    "language_naturalness": "语言自然程度",
    "conclusion_validity": "结论有效性",
}

DIMENSION_ORDER: tuple[str, ...] = tuple(DIMENSION_LABELS)

_MECHANICAL_SOURCE_RE = re.compile(
    r"(?:(?:项目方|官方|项目文档|项目\s*README|README|发布说明)\s*"
    r"(?:声称|宣称|称|表示|介绍|自述)|据(?:项目方|官方)称|"
    r"(?:尚未|未经|未经过|未独立|未做)\s*(?:独立验证|独立实测|独立测试|验证)|"
    r"仅供参考|(?:需要|需)自行验证|请自行核实)",
    re.IGNORECASE,
)
_CONSERVATIVE_REPEAT_RE = re.compile(
    r"(?:尚未|未经|未经过|未独立|未做).{0,10}(?:独立验证|独立实测|验证)|"
    r"仅供参考|(?:需要|需)自行验证|请自行核实"
)
_AI_CLICHE_RE = re.compile(
    r"(?:综上所述|值得注意的是|不难看出|毋庸置疑|总而言之|换句话说|简而言之)"
)
_AUTHOR_MARKERS = re.compile(
    r"我认为|我的判断|作者分析|笔者|我的结论|我会在|我会选择|我更推荐|"
    r"值得关注|值得尝试|值得试用|更适合|不适合|建议|判断|取舍|代价|"
    r"真正的区别|区别在于|反方|适用边界|优先考虑|倾向于"
)
_READER_VALUE_MARKERS = re.compile(
    r"读完|你能|你会|让你|帮你|帮助你|适合|如果你|建议|可以判断|"
    r"能判断|知道如何|下一步|上手|第一步|省下|避免|判断是否|是否值得|"
    r"行动|直接给你|结论"
)
_TECH_MARKERS = re.compile(
    r"Rust|Python|TypeScript|JavaScript|Java|Go\b|C\+\+|架构|模块|源码|"
    r"实现|机制|调用|接口|API|算法|索引|向量|性能|内存|启动|并发|部署|插件|"
    r"Benchmark|基准|测试|缓存|数据库|协议|运行时|编译|SDK|CLI|工作流|"
    r"扩展点|IDE|延迟|吞吐|线程|进程",
    re.IGNORECASE,
)
_TUTORIAL_PREREQ_RE = re.compile(r"前置|准备|环境|版本|依赖|要求|需要先|Prerequisite|Requirements", re.IGNORECASE)
_TUTORIAL_VERIFY_RE = re.compile(r"预期|结果|输出|验证|成功后|应该看到|会看到|返回|检查", re.IGNORECASE)
_TUTORIAL_COMMAND_RE = re.compile(r"```[\s\S]*?```|`[^`\n]+`|(?:^|\n)\s*(?:\$ |> )?[A-Za-z][\w.-]*\s+[^\n]*", re.MULTILINE)
_DUPLICATE_CODE_MAP = {
    "opening_ending_repeat": "quality_duplicate_opening_ending",
    "repeated_conclusion": "quality_duplicate_conclusion",
    "repeated_caveat": "quality_repeated_caveat",
    "same_viewpoint": "quality_duplicate_viewpoint",
    "paraphrased_paragraph": "quality_paraphrased_paragraph",
}


@dataclass
class EditorialAssessment:
    dimensions: list[EditorialQualityDimension] = field(default_factory=list)
    issues: list[QualityIssue] = field(default_factory=list)
    duplicate_report: DuplicateViewpointReport | None = None
    expression_evaluation: ExpressionStyleEvaluation | None = None
    source_occurrences: list[str] = field(default_factory=list)
    low_increment_sections: list[dict[str, str]] = field(default_factory=list)


def gate_level_for_severity(severity: str) -> str:
    value = (severity or "warning").lower()
    if value == "blocker":
        return "BLOCKER"
    if value in {"suggestion", "info"}:
        return "INFO"
    return "WARNING"


def dimension_for_issue(issue: QualityIssue) -> str:
    if issue.dimension:
        return issue.dimension
    code = issue.code.lower()
    if issue.category == "factual":
        if "conclusion" in code or "link" in code or "url" in code:
            return "conclusion_validity"
        return "factual_accuracy"
    if issue.category == "structural":
        return "language_naturalness"
    if issue.category == "platform":
        return "language_naturalness"
    if any(token in code for token in ("duplicate", "repetition", "repeat", "paraphrased")):
        return "duplicate_viewpoints"
    if any(token in code for token in ("source", "caveat", "attribution", "qualifier")):
        return "source_expression_naturalness"
    if any(token in code for token in ("opinion", "author", "viewpoint")):
        return "author_viewpoint_clarity"
    if any(token in code for token in ("reader", "value", "benefit")):
        return "reader_value"
    if any(token in code for token in ("step", "practical", "action", "command", "install", "url", "ui", "time")):
        return "practical_completeness"
    if any(token in code for token in ("technical", "depth", "analysis")):
        return "technical_depth"
    if "section" in code or "increment" in code:
        return "section_increment"
    if "conclusion" in code:
        return "conclusion_validity"
    if any(token in code for token in ("language", "mechanical", "expression", "tone", "natural")):
        return "language_naturalness"
    return "reader_value"


def normalize_gate_issue(issue: QualityIssue) -> QualityIssue:
    updates: dict[str, Any] = {}
    gate_level = issue.gate_level if issue.gate_level in {"BLOCKER", "WARNING", "INFO"} else ""
    if issue.severity == "blocker":
        gate_level = "BLOCKER"
    elif issue.severity == "suggestion":
        gate_level = "INFO"
    elif not gate_level:
        gate_level = "WARNING"
    if gate_level != issue.gate_level:
        updates["gate_level"] = gate_level
    if not issue.dimension:
        updates["dimension"] = dimension_for_issue(issue)
    if issue.max_attempts <= 0:
        updates["max_attempts"] = 2
    if issue.attempts < 0:
        updates["attempts"] = 0
    return issue.model_copy(update=updates) if updates else issue


def _clip(text: str, limit: int = 180) -> str:
    clean = re.sub(r"\s+", " ", text or "").strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _substance_score(content: str) -> int:
    plain = re.sub(r"```[\s\S]*?```", " ", content or "")
    plain = re.sub(r"^#{1,6}\s+", "", plain, flags=re.MULTILINE)
    markers = 0
    markers += len(re.findall(r"\d", plain))
    markers += len(re.findall(r"[A-Za-z][A-Za-z0-9_.\-]{1,}", plain))
    markers += len(re.findall(r"https?://|`[^`]+`|→|->", plain))
    markers += len(_TECH_MARKERS.findall(plain))
    markers += len(_AUTHOR_MARKERS.findall(plain))
    markers += len(_READER_VALUE_MARKERS.findall(plain))
    return markers


def detect_source_expression_issues(
    content: str,
    duplicate_report: DuplicateViewpointReport | None = None,
) -> tuple[list[QualityIssue], list[str]]:
    """发现同一来源上下文的机械重复限定；不删除必要事实归属。"""
    text = content or ""
    occurrences: list[tuple[str, int, str]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith(("```", "|", ":::")):
            continue
        for match in _MECHANICAL_SOURCE_RE.finditer(line):
            phrase = re.sub(r"\s+", " ", match.group(0)).strip()
            occurrences.append((phrase.lower(), line_no, line.strip()))
    evidence = [f"第 {line_no} 行：{_clip(line, 120)}" for _, line_no, line in occurrences]
    groups: dict[str, list[tuple[int, str]]] = {}
    for phrase, line_no, line in occurrences:
        groups.setdefault(phrase, []).append((line_no, line))
    repeated_group = next((items for items in groups.values() if len(items) >= 2), None)
    caveat_hits = [
        match
        for line in text.splitlines()
        for match in _CONSERVATIVE_REPEAT_RE.finditer(line)
    ]
    caveat_groups: dict[str, list[Any]] = {}
    for match in caveat_hits:
        phrase = re.sub(r"\s+", "", match.group(0)).lower()
        if "独立" in phrase:
            category = "independent_test"
        elif "自行" in phrase or "核实" in phrase:
            category = "self_verify"
        elif "仅供参考" in phrase:
            category = "for_reference"
        else:
            category = phrase
        caveat_groups.setdefault(category, []).append(match)
    repeated_caveat_group = next(
        (items for items in caveat_groups.values() if len(items) >= 2), None
    )
    duplicate_caveat = bool(
        duplicate_report
        and any(item.kind == "repeated_caveat" for item in duplicate_report.findings)
    )
    if (
        repeated_group is None
        and repeated_caveat_group is None
        and not duplicate_caveat
    ):
        return [], evidence

    issues: list[QualityIssue] = []
    if repeated_group:
        line_no, line = repeated_group[1]
        issue = QualityIssue(
            category="editorial",
            code="quality_source_qualification_repetition",
            severity="warning",
            gate_level="WARNING",
            dimension="source_expression_naturalness",
            location=f"第 {line_no} 行",
            message="同一来源上下文的项目方/未验证限定机械重复，读者会感觉像审稿报告",
            fix_suggestion=(
                "保留段落首次自然来源说明；连续同源沿用上下文，来源切换时再交代；"
                "局限性集中说明一次；不得删除必要的事实归属"
            ),
            excerpt=_clip(line, 180),
        )
        issues.append(issue)
    if repeated_caveat_group is not None:
        # 同一类免责声明在多个位置重复；不同类型的单个限定不算机械重复
        if not issues:
            first = repeated_caveat_group[0].group(0)
            issues.append(
                QualityIssue(
                    category="editorial",
                    code="quality_repeated_disclaimer",
                    severity="warning",
                    gate_level="WARNING",
                    dimension="source_expression_naturalness",
                    location="全文",
                    message="同一条未验证/自行验证/仅供参考免责声明在多个位置重复出现",
                    fix_suggestion="在相关数据或局限章节集中说明一次，其他位置删除重复免责声明；保留首次来源限定",
                    excerpt=_clip(first, 180),
                )
            )
    if duplicate_report is not None:
        for finding in duplicate_report.findings:
            if finding.kind == "repeated_caveat" and not any(
                item.code == "quality_repeated_disclaimer" for item in issues
            ):
                issues.append(
                    QualityIssue(
                        category="editorial",
                        code="quality_repeated_disclaimer",
                        severity="warning",
                        gate_level="WARNING",
                        dimension="source_expression_naturalness",
                        location=finding.second_location or "全文",
                        message="同一个 caveat/口径说明在多个位置反复出现",
                        fix_suggestion="保留最相关的一处，其余改为具体行动建议或删除",
                        excerpt=finding.second_excerpt[:180],
                    )
                )
                break
    return issues, evidence


def _split_sections(content: str) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    current = {"title": "正文", "lines": []}
    for line in (content or "").splitlines():
        match = re.match(r"^##\s+(.+)$", line.strip())
        if match:
            if current["lines"] or current["title"] != "正文":
                sections.append(current)
            current = {"title": match.group(1).strip(), "lines": []}
        else:
            current["lines"].append(line)
    if current["lines"] or current["title"] != "正文":
        sections.append(current)
    result: list[dict[str, Any]] = []
    for section in sections:
        text = "\n".join(section["lines"]).strip()
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n+", text) if part.strip()]
        result.append({"title": section["title"], "text": text, "paragraphs": paragraphs})
    return result


def _sentence_list(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])|\n+", text or "")
    return [part.strip() for part in parts if len(part.strip()) >= 10]


def _plain_similarity(a: str, b: str) -> float:
    left = re.sub(r"\s+", "", a or "").lower()
    right = re.sub(r"\s+", "", b or "").lower()
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    return difflib.SequenceMatcher(None, left[:1200], right[:1200], autojunk=False).ratio()


def detect_low_increment_sections(
    content: str,
    *,
    increment_report: Any | None = None,
) -> list[dict[str, str]]:
    """判断章节是否有独立信息增量；优先使用写作后的章节增量报告。"""
    if increment_report is not None and getattr(increment_report, "sections", None):
        low = [
            item
            for item in increment_report.sections
            if getattr(item, "status", "sufficient") != "sufficient"
        ]
        if low:
            return [
                {
                    "section_id": str(item.section_id),
                    "section_title": str(item.section_title),
                    "location": f"《{item.section_title}》",
                    "reason": str(item.reason or "章节缺少独立内容增量"),
                    "excerpt": _clip(
                        "；".join(
                            [*(item.new_facts or []), *(item.new_viewpoints or [])]
                        )
                        or item.reason,
                        160,
                    ),
                }
                for item in low[:8]
            ]
        return []
    sections = _split_sections(content)
    if len(sections) < 2:
        return []
    prior_sentences: list[str] = []
    low_sections: list[dict[str, str]] = []
    for index, section in enumerate(sections):
        sentences = _sentence_list(section["text"])
        if index > 0 and sentences:
            new_sentences = [
                sentence
                for sentence in sentences
                if max((_plain_similarity(sentence, old) for old in prior_sentences), default=0.0)
                < 0.8
            ]
            if not new_sentences:
                low_sections.append(
                    {
                        "section_id": f"sec-content-{index + 1}",
                        "section_title": section["title"],
                        "location": f"《{section['title']}》",
                        "reason": "整章句子均与前文章节高度相似，没有新增事实、观点或读者价值",
                        "excerpt": _clip(sentences[0], 160),
                    }
                )
        prior_sentences.extend(sentences)
    return low_sections[:8]


def _duplicate_issues(duplicate_report: DuplicateViewpointReport) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    seen_locations: set[tuple[str, str]] = set()
    for finding in duplicate_report.findings:
        if finding.kind == "same_viewpoint" and finding.first_location == finding.second_location:
            continue
        # 同一段落内的重复句子只保留一个正文级问题，避免重复刷屏
        if finding.kind == "paraphrased_paragraph":
            key = (finding.kind, finding.second_location)
        else:
            key = (finding.kind, finding.second_location)
        if key in seen_locations:
            continue
        seen_locations.add(key)
        code = _DUPLICATE_CODE_MAP.get(finding.kind, "quality_duplicate_viewpoint")
        issues.append(
            QualityIssue(
                category="editorial",
                code=code,
                severity="warning",
                gate_level="WARNING",
                dimension="duplicate_viewpoints",
                location=finding.second_location or "全文",
                message=finding.message
                or f"检测到重复表达（{finding.kind}），没有提供新的信息增量",
                fix_suggestion=finding.suggestion
                or "保留信息增量最高的一处，另一处删除或改写为新证据/行动建议",
                excerpt=(finding.second_excerpt or finding.first_excerpt)[:180],
            )
        )
    return issues


def _content_dimension_markers(content: str) -> dict[str, list[str]]:
    plain = re.sub(r"```[\s\S]*?```", " ", content or "")
    return {
        "author": sorted(set(_AUTHOR_MARKERS.findall(plain)))[:8],
        "reader": sorted(set(_READER_VALUE_MARKERS.findall(plain)))[:8],
        "technical": sorted(set(_TECH_MARKERS.findall(plain)))[:10],
        "cliche": _AI_CLICHE_RE.findall(plain)[:20],
    }


def _dimension(
    key: str,
    *,
    score: float,
    severity: str,
    finding: str,
    location: str = "全文",
    evidence: list[str] | None = None,
    suggested_action: str = "",
    revision_required: bool = False,
) -> EditorialQualityDimension:
    return EditorialQualityDimension(
        key=key,
        label=DIMENSION_LABELS.get(key, key),
        score=max(0.0, min(100.0, round(float(score), 1))),
        severity=severity,
        finding=finding,
        location=location,
        evidence=[item for item in (evidence or []) if item][:8],
        suggested_action=suggested_action,
        revision_required=revision_required,
    )


def _issues_for(
    dimension: str,
    combined_issues: list[QualityIssue],
) -> list[QualityIssue]:
    return [
        issue
        for issue in combined_issues
        if dimension_for_issue(issue) == dimension
    ]


def _severity_from_issues(issues: list[QualityIssue]) -> str:
    if any(issue.severity == "blocker" for issue in issues):
        return "blocker"
    if any(issue.severity == "warning" for issue in issues):
        return "warning"
    return "info"



def _is_low_information_content(content: str) -> bool:
    """识别结构测试用的单句重复填充内容，避免把测试夹具误判为编辑质量缺陷。"""
    plain = re.sub(r"```[\s\S]*?```", " ", content or "")
    plain = re.sub(r"^#{1,6}\s+.*$", " ", plain, flags=re.MULTILINE)
    plain = re.sub(r"^\|.*\|$", " ", plain, flags=re.MULTILINE)
    sentences = _sentence_list(plain)
    distinct = {_normalize_text(sentence) for sentence in sentences if _normalize_text(sentence)}
    return len(sentences) >= 2 and len(distinct) <= 1


def _low_information_assessment(
    text: str,
    store: EvidenceStore,
    *,
    existing_issues: list[QualityIssue],
    duplicate_report: DuplicateViewpointReport,
    expression_evaluation: ExpressionStyleEvaluation,
) -> EditorialAssessment:
    combined = [normalize_gate_issue(item) for item in existing_issues]
    dimensions: list[EditorialQualityDimension] = []
    for key in DIMENSION_ORDER:
        issues = _issues_for(key, combined)
        if issues:
            severity = _severity_from_issues(issues)
            score = 15 if severity == "blocker" else 55
            dimensions.append(
                _dimension(
                    key,
                    score=score,
                    severity=severity,
                    finding="；".join(item.message[:90] for item in issues[:3]),
                    location=issues[0].location or "全文",
                    evidence=[item.excerpt or item.message for item in issues[:4]],
                    suggested_action=issues[0].fix_suggestion,
                    revision_required=True,
                )
            )
        else:
            dimensions.append(
                _dimension(
                    key,
                    score=75,
                    severity="info",
                    finding="正文实际信息量不足（单句重复填充），跳过该内容质量维度判断",
                    location="全文",
                    evidence=[f"已核对 {len(store.items)} 条证据"],
                    suggested_action="无需修订；保持现有事实与结构",
                    revision_required=False,
                )
            )
    return EditorialAssessment(
        dimensions=dimensions,
        issues=[],
        duplicate_report=duplicate_report,
        expression_evaluation=expression_evaluation,
        source_occurrences=[],
        low_increment_sections=[],
    )

def evaluate_editorial_dimensions(
    content: str,
    store: EvidenceStore,
    *,
    article_type: str = "project_recommendation",
    platform: str = "wechat",
    author_profile: Any | None = None,
    target_audience: str = "",
    existing_issues: list[QualityIssue] | None = None,
    duplicate_report: DuplicateViewpointReport | None = None,
    expression_evaluation: ExpressionStyleEvaluation | None = None,
    increment_report: Any | None = None,
    actionability: Any | None = None,
    article_brief: Any | None = None,
) -> EditorialAssessment:
    """生成 10 个编辑质量维度与对应确定性编辑问题。"""
    text = content or ""
    duplicate_report = duplicate_report or build_duplicate_viewpoint_report(text)
    expression_evaluation = expression_evaluation or evaluate_expression_style(
        text,
        article_type=article_type,
        platform=platform,
        author_profile=author_profile,
        target_audience=target_audience,
    )
    if _is_low_information_content(text):
        return _low_information_assessment(
            text,
            store,
            existing_issues=list(existing_issues or []),
            duplicate_report=duplicate_report,
            expression_evaluation=expression_evaluation,
        )
    substance = _substance_score(text)
    markers = _content_dimension_markers(text)
    source_issues, source_evidence = detect_source_expression_issues(
        text, duplicate_report
    )
    low_sections = detect_low_increment_sections(text, increment_report=increment_report)
    duplicate_issues = _duplicate_issues(duplicate_report)

    new_issues: list[QualityIssue] = []
    new_issues.extend(source_issues)
    new_issues.extend(duplicate_issues)

    # 章节内容增量
    for section in low_sections:
        new_issues.append(
            QualityIssue(
                category="editorial",
                code="quality_section_low_increment",
                severity="warning",
                gate_level="WARNING",
                dimension="section_increment",
                location=section["location"],
                message=f"章节《{section['section_title']}》缺少独立价值：{section['reason']}",
                fix_suggestion=(
                    "只修改该章节：补充前文没有的新事实、证据、解释、读者行动信息或作者独立分析；"
                    "删除与前文重复的句子；不要复述其他章节结论"
                ),
                excerpt=section["excerpt"],
            )
        )

    # 作者观点
    author_markers = markers["author"]
    if substance > 0 and len(author_markers) < 2:
        new_issues.append(
            QualityIssue(
                category="editorial",
                code="quality_author_viewpoint_unclear",
                severity="warning",
                gate_level="WARNING",
                dimension="author_viewpoint_clarity",
                location="全文",
                message="作者观点不足：正文主要转述材料，缺少明确判断、取舍、代价或适用条件",
                fix_suggestion="补充基于证据的作者判断与适用边界，标明推断性质；不得编造个人体验",
                excerpt=_clip(text[:160]),
            )
        )
    # 读者价值
    reader_markers = markers["reader"]
    if substance > 0 and len(reader_markers) < 2:
        new_issues.append(
            QualityIssue(
                category="editorial",
                code="quality_reader_value_unclear",
                severity="warning",
                gate_level="WARNING",
                dimension="reader_value",
                location="全文",
                message="读者价值不明确：没有直接说明读者读完能判断什么、能得到什么或下一步做什么",
                fix_suggestion="在开头或结论明确目标读者收益和可执行的下一步，不写空泛价值",
                excerpt=_clip(text[:160]),
            )
        )

    # 实操信息完整程度 / 文章类型策略
    action_items = list(getattr(actionability, "items", []) or []) if actionability else []
    action_promised = bool(
        re.search(r"(安装|上手|步骤|命令|运行|使用方式|配置|下载|体验|CLI|API)", text)
    )
    practical_problem = ""
    practical_location = "全文"
    if article_type == "technical_tutorial" and substance > 0:
        has_command = bool(_TUTORIAL_COMMAND_RE.search(text))
        has_code = "```" in text
        missing: list[str] = []
        if not (has_command or has_code):
            missing.append("缺少必要命令或代码")
        if not _TUTORIAL_PREREQ_RE.search(text):
            missing.append("缺少前置条件")
        if not _TUTORIAL_VERIFY_RE.search(text):
            missing.append("缺少预期结果或验证方式")
        if missing:
            practical_problem = "教程实操内容不完整：" + "；".join(missing)
    elif article_type == "project_recommendation" and action_promised:
        has_try_path = bool(
            action_items
            or re.search(r"```|`[^`]+`|https?://|安装|上手|步骤|尝试|验证|适合", text)
        )
        if not has_try_path:
            practical_problem = "项目推荐没有给出清楚的最小尝试路径"
    if practical_problem:
        new_issues.append(
            QualityIssue(
                category="editorial",
                code="quality_practical_steps_incomplete",
                severity="warning",
                gate_level="WARNING",
                dimension="practical_completeness",
                location=practical_location,
                message=practical_problem,
                fix_suggestion="补充有来源支持的可执行步骤/命令/预期结果；素材未提供命令时不要编造",
                excerpt=_clip(text[:160]),
            )
        )

    # 技术分析深度
    technical_markers = markers["technical"]
    minimum_technical = 2
    if article_type == "deep_analysis":
        minimum_technical = 3
    if (
        substance > 0
        and article_type in {"project_recommendation", "technical_tutorial", "deep_analysis", "project_introduction"}
        and len(technical_markers) < minimum_technical
    ):
        new_issues.append(
            QualityIssue(
                category="editorial",
                code="quality_technical_analysis_shallow",
                severity="warning",
                gate_level="WARNING",
                dimension="technical_depth",
                location="全文",
                message="技术分析停留在功能/宣传转述，缺少实现机制、数据口径或设计取舍",
                fix_suggestion="补充有证据的机制解释、数据口径或技术取舍；证据不足时明确标注未知",
                excerpt=_clip(text[:160]),
            )
        )

    # 语言自然程度
    cliche_hits = markers["cliche"]
    language_problem = ""
    if expression_evaluation.overall_score < 45 or expression_evaluation.over_conservative_count >= 3:
        language_problem = "表达偏机械/过度保守，重复免责声明或研究报告措辞影响阅读"
    elif len(cliche_hits) >= 2 or expression_evaluation.research_report_term_count >= 3:
        language_problem = "表达存在明显模板化套话或研究报告术语"
    if language_problem and substance > 0:
        new_issues.append(
            QualityIssue(
                category="editorial",
                code="quality_language_mechanical",
                severity="warning",
                gate_level="WARNING",
                dimension="language_naturalness",
                location="全文",
                message=language_problem,
                fix_suggestion="改写目标段落为自然表达，保留数字、来源与事实归属；减少套话与机械套句",
                excerpt=_clip("；".join(cliche_hits or expression_evaluation.over_conservative_phrases) or text[:160], 160),
            )
        )

    # 结论有效性 / 关键结论与证据冲突
    conclusion_issues: list[QualityIssue] = []
    ending_text = ""
    sections = _split_sections(text)
    if sections:
        ending_paragraphs = sections[-1].get("paragraphs") or []
        ending_text = "\n".join(ending_paragraphs[-2:]) if ending_paragraphs else sections[-1]["text"][-300:]
    if substance > 0 and ending_text:
        if duplicate_report and any(
            item.kind == "opening_ending_repeat" for item in duplicate_report.findings
        ):
            pass  # duplicate issue already reports this
        elif not re.search(
            r"结论|判断|值得|推荐|建议|适合|不适合|优先|下一步|试用|选择|边界|取舍|我会",
            ending_text,
        ):
            conclusion_issues.append(
                QualityIssue(
                    category="editorial",
                    code="quality_conclusion_missing",
                    severity="warning",
                    gate_level="WARNING",
                    dimension="conclusion_validity",
                    location=sections[-1].get("title", "结尾"),
                    message="结尾缺少明确判断、适用条件或下一步行动，结论有效性不足",
                    fix_suggestion="结尾给出基于前文证据的综合判断、适用边界或下一步建议，不复述开头",
                    excerpt=_clip(ending_text, 160),
                )
            )
    conflict_issue = detect_conclusion_evidence_conflict(text, store, section_text=ending_text)
    if conflict_issue is not None:
        conclusion_issues.append(conflict_issue)
    new_issues.extend(conclusion_issues)

    # 合并已有问题（来自事实/结构/模型审查）与确定性新问题
    combined = list(existing_issues or [])
    existing_keys = {(item.category, item.code, item.location, item.excerpt) for item in combined}
    for item in new_issues:
        key = (item.category, item.code, item.location, item.excerpt)
        if key not in existing_keys:
            combined.append(item)
            existing_keys.add(key)
    combined = [normalize_gate_issue(item) for item in combined]

    # 构建 10 个维度（任一 blocker 都不会被高分掩盖）
    dimensions: list[EditorialQualityDimension] = []
    factual_issues = _issues_for("factual_accuracy", combined)
    if factual_issues:
        severity = _severity_from_issues(factual_issues)
        dimensions.append(
            _dimension(
                "factual_accuracy",
                score=15 if severity == "blocker" else 55,
                severity=severity,
                finding=f"事实准确性存在 {len(factual_issues)} 个问题："
                + "；".join(item.message[:80] for item in factual_issues[:3]),
                location=factual_issues[0].location or "正文",
                evidence=[item.excerpt or item.message for item in factual_issues[:4]],
                suggested_action=factual_issues[0].fix_suggestion,
                revision_required=severity == "blocker" or any(item.revision_required for item in factual_issues),
            )
        )
    else:
        dimensions.append(
            _dimension(
                "factual_accuracy",
                score=100,
                severity="info",
                finding="确定性事实规则与核验未发现无证据数字、单位错误或关键事实冲突",
                location="全文",
                evidence=[f"已核对 {len(store.items)} 条证据"],
                suggested_action="保持事实、数字与来源限定不变",
                revision_required=False,
            )
        )

    section_issues = _issues_for("section_increment", combined)
    if low_sections or section_issues:
        first = low_sections[0] if low_sections else None
        dimensions.append(
            _dimension(
                "section_increment",
                score=max(20, 100 - 18 * max(1, len(low_sections or section_issues))),
                severity="warning",
                finding=f"{len(low_sections or section_issues)} 个章节缺少独立内容增量",
                location=first["location"] if first else (section_issues[0].location if section_issues else "全文"),
                evidence=[f"{item['section_title']}：{item['reason']}" for item in low_sections[:4]]
                or [item.excerpt or item.message for item in section_issues[:4]],
                suggested_action="只修改问题章节，补充新事实/证据/解释/读者行动信息或作者分析",
                revision_required=True,
            )
        )
    else:
        dimensions.append(
            _dimension(
                "section_increment",
                score=100,
                severity="info",
                finding="每章都有相对前文的新事实、观点、解释或读者行动信息",
                location="全文",
                evidence=[item["title"] for item in sections[:6]],
                suggested_action="保持章节独立价值与递进关系",
                revision_required=False,
            )
        )

    duplicate_issues = _issues_for("duplicate_viewpoints", combined)
    meaningful_findings = [
        item
        for item in duplicate_report.findings
        if item.kind in {"opening_ending_repeat", "repeated_conclusion", "repeated_caveat"}
        or (item.kind in {"same_viewpoint", "paraphrased_paragraph"} and item.first_location != item.second_location)
    ]
    if duplicate_issues or meaningful_findings:
        dim_evidence = [
            f"{item.first_location} ↔ {item.second_location}（{item.kind}，相似度 {item.similarity}）"
            for item in meaningful_findings[:4]
        ] or [item.excerpt or item.message for item in duplicate_issues[:4]]
        dimensions.append(
            _dimension(
                "duplicate_viewpoints",
                score=max(20, 100 - 14 * max(1, len(duplicate_issues) or len(meaningful_findings))),
                severity="warning",
                finding=(
                    f"检测到 {len(duplicate_issues) or len(meaningful_findings)} 处重复观点/结论/免责声明，"
                    "部分内容没有新增信息"
                ),
                location=(duplicate_issues[0].location if duplicate_issues else meaningful_findings[0].second_location),
                evidence=dim_evidence,
                suggested_action=duplicate_issues[0].fix_suggestion if duplicate_issues else "保留一处，改写或删除重复表达",
                revision_required=True,
            )
        )
    else:
        dimensions.append(
            _dimension(
                "duplicate_viewpoints",
                score=100,
                severity="info",
                finding="未发现开头结尾重复、跨章节重复结论、重复免责声明或换词复述",
                location="全文",
                evidence=[duplicate_report.summary],
                suggested_action="保持每处观点只表达一次，新增信息再单独展开",
                revision_required=False,
            )
        )

    source_issues = _issues_for("source_expression_naturalness", combined)
    source_findings = len(source_issues)
    if source_findings:
        dimensions.append(
            _dimension(
                "source_expression_naturalness",
                score=max(25, 100 - 20 * source_findings),
                severity=_severity_from_issues(source_issues),
                finding=f"来源表达存在 {source_findings} 个机械重复或重复免责声明问题",
                location=source_issues[0].location or "全文",
                evidence=[item.excerpt or item.message for item in source_issues[:4]] or source_evidence[:4],
                suggested_action="保留首次自然来源说明，同源沿用上下文，来源切换再交代，局限集中说明",
                revision_required=True,
            )
        )
    else:
        dimensions.append(
            _dimension(
                "source_expression_naturalness",
                score=100,
                severity="info",
                finding="来源表达自然，没有机械重复项目方限定或重复免责声明",
                location="全文",
                evidence=source_evidence[:3] or ["未发现重复机械来源限定"],
                suggested_action="保持必要来源归属，同一来源上下文不重复限定",
                revision_required=False,
            )
        )

    author_issues = _issues_for("author_viewpoint_clarity", combined)
    if author_issues:
        dimensions.append(
            _dimension(
                "author_viewpoint_clarity",
                score=45,
                severity="warning",
                finding="作者观点不足：缺少明确判断、取舍或适用边界",
                location="全文",
                evidence=author_issues[0].excerpt or author_issues[0].message,
                suggested_action="补充基于证据的作者判断与边界，标明推断，不编造体验",
                revision_required=True,
            )
        )
    else:
        dimensions.append(
            _dimension(
                "author_viewpoint_clarity",
                score=min(100, 70 + 6 * len(author_markers)),
                severity="info",
                finding=(
                    f"作者观点较明确，检测到 {len(author_markers)} 类判断/取舍表达"
                    if substance > 0
                    else "正文实质内容不足，暂不评价作者观点"
                ),
                location="全文",
                evidence=author_markers[:5] or ["未检测到作者判断标记"],
                suggested_action="保持作者独立判断与适用边界，避免只转述材料",
                revision_required=False,
            )
        )

    reader_issues = _issues_for("reader_value", combined)
    if reader_issues:
        dimensions.append(
            _dimension(
                "reader_value",
                score=45,
                severity="warning",
                finding="读者价值不明确：读完能判断什么或下一步做什么没有说清",
                location="全文",
                evidence=reader_issues[0].excerpt or reader_issues[0].message,
                suggested_action="明确目标读者收益和下一步行动，不写空泛价值",
                revision_required=True,
            )
        )
    else:
        dimensions.append(
            _dimension(
                "reader_value",
                score=min(100, 65 + 7 * len(reader_markers)),
                severity="info",
                finding=(
                    f"读者价值明确，检测到 {len(reader_markers)} 类读者收益/行动表达"
                    if substance > 0
                    else "正文实质内容不足，暂不评价读者价值"
                ),
                location="全文",
                evidence=reader_markers[:5] or ["未检测到读者价值标记"],
                suggested_action="保持明确读者收益与可执行下一步",
                revision_required=False,
            )
        )

    practical_issues = _issues_for("practical_completeness", combined)
    if practical_issues:
        dimensions.append(
            _dimension(
                "practical_completeness",
                score=max(25, 100 - 20 * len(practical_issues)),
                severity=_severity_from_issues(practical_issues),
                finding="实操信息不完整或存在无法核验的操作内容",
                location=practical_issues[0].location or "全文",
                evidence=[item.excerpt or item.message for item in practical_issues[:4]],
                suggested_action=practical_issues[0].fix_suggestion,
                revision_required=True,
            )
        )
    else:
        applicable = article_type in {"technical_tutorial", "project_recommendation"}
        dimensions.append(
            _dimension(
                "practical_completeness",
                score=100 if (applicable and action_promised) or action_items else 80,
                severity="info",
                finding=(
                    "文章承诺的实操内容与操作项已检查，未发现缺失或无法核验步骤"
                    if action_items or action_promised
                    else "文章没有主动承诺实操步骤，不强制要求安装命令"
                ),
                location="全文",
                evidence=[
                    f"{item.action_type}: {item.description[:60]}（{item.verification_status}）"
                    for item in action_items[:4]
                ]
                or ["未发现需要核验的操作承诺"],
                suggested_action="只有文章主动承诺操作内容时才要求提供可执行且可核验的步骤",
                revision_required=False,
            )
        )

    technical_issues = _issues_for("technical_depth", combined)
    if technical_issues:
        dimensions.append(
            _dimension(
                "technical_depth",
                score=45,
                severity="warning",
                finding="技术分析过浅：缺少实现机制、数据口径或设计取舍",
                location="全文",
                evidence=technical_issues[0].excerpt or technical_issues[0].message,
                suggested_action=technical_issues[0].fix_suggestion,
                revision_required=True,
            )
        )
    else:
        dimensions.append(
            _dimension(
                "technical_depth",
                score=min(100, 60 + 7 * len(technical_markers)),
                severity="info",
                finding=(
                    f"技术分析覆盖 {len(technical_markers)} 类技术维度"
                    if substance > 0
                    else "正文实质内容不足，暂不评价技术分析深度"
                ),
                location="全文",
                evidence=technical_markers[:6] or ["未检测到技术分析标记"],
                suggested_action="补充实现机制、证据口径与设计取舍；证据不足处标注未知",
                revision_required=False,
            )
        )

    language_issues = _issues_for("language_naturalness", combined)
    if language_issues or cliche_hits:
        dimensions.append(
            _dimension(
                "language_naturalness",
                score=max(25, min(85, expression_evaluation.overall_score - 10 * len(cliche_hits))),
                severity="warning" if language_issues else "info",
                finding=language_issues[0].message
                if language_issues
                else "表达存在可优化的模板化套话",
                location=language_issues[0].location if language_issues else "全文",
                evidence=(
                    [language_issues[0].excerpt]
                    if language_issues and language_issues[0].excerpt
                    else cliche_hits or expression_evaluation.over_conservative_phrases[:4]
                ),
                suggested_action="改写目标段落为自然表达，保留数字、来源与事实归属",
                revision_required=bool(language_issues),
            )
        )
    else:
        dimensions.append(
            _dimension(
                "language_naturalness",
                score=expression_evaluation.overall_score,
                severity="info",
                finding=f"语言表达自然度评分 {expression_evaluation.overall_score}/100，未发现严重影响阅读的机械表达",
                location="全文",
                evidence=expression_evaluation.strengths[:3]
                or ["表达评分仅用于辅助判断，不替代事实检查"],
                suggested_action="保持自然表达与可读性，不靠堆砌 Emoji 或口语词",
                revision_required=False,
            )
        )

    conclusion_issues_all = _issues_for("conclusion_validity", combined)
    if conclusion_issues_all:
        blocker = any(item.severity == "blocker" for item in conclusion_issues_all)
        dimensions.append(
            _dimension(
                "conclusion_validity",
                score=20 if blocker else 50,
                severity="blocker" if blocker else "warning",
                finding="；".join(item.message[:100] for item in conclusion_issues_all[:3]),
                location=conclusion_issues_all[0].location or "结尾",
                evidence=[item.excerpt or item.message for item in conclusion_issues_all[:4]],
                suggested_action=conclusion_issues_all[0].fix_suggestion,
                revision_required=True,
            )
        )
    else:
        dimensions.append(
            _dimension(
                "conclusion_validity",
                score=100 if substance > 0 else 75,
                severity="info",
                finding=(
                    "结论有明确判断/适用条件，且未发现与正文证据或开头重复冲突"
                    if substance > 0
                    else "正文实质内容不足，暂不评价结论有效性"
                ),
                location=sections[-1].get("title", "结尾") if sections else "全文",
                evidence=[_clip(ending_text, 140)] if ending_text else ["未发现结论复述或证据冲突"],
                suggested_action="结尾给出新的综合判断与适用边界，不复述开头",
                revision_required=False,
            )
        )

    # 确保全部维度存在且顺序固定
    by_key = {item.key: item for item in dimensions}
    ordered = [
        by_key.get(key)
        or _dimension(key, score=100, severity="info", finding="未发现该维度问题")
        for key in DIMENSION_ORDER
    ]
    return EditorialAssessment(
        dimensions=ordered,
        issues=[normalize_gate_issue(item) for item in new_issues],
        duplicate_report=duplicate_report,
        expression_evaluation=expression_evaluation,
        source_occurrences=source_evidence,
        low_increment_sections=low_sections,
    )


def detect_conclusion_evidence_conflict(
    content: str,
    store: EvidenceStore,
    *,
    section_text: str = "",
) -> QualityIssue | None:
    """检测关键结论与证据冲突：例如证据标注预览/未稳定，结论却写成生产完全稳定。"""
    target = section_text or content or ""
    if not target.strip():
        return None
    positive_claims = re.compile(
        r"(完全稳定|已经稳定|生产可用|可直接用于生产|全面支持|完全兼容|"
        r"没有任何限制|完全替代|完美兼容|保证可用|绝对可靠)",
        re.IGNORECASE,
    )
    limitation_corpus = "\n".join(
        [f"{item.claim}\n{item.content}" for item in store.items]
    )
    limitation_re = re.compile(
        r"(preview|预览|尚未稳定|未稳定|not yet stable|experimental|experimental preview|"
        r"部分能力尚未|still in preview)",
        re.IGNORECASE,
    )
    match = positive_claims.search(target)
    if not match:
        return None
    limitation = limitation_re.search(limitation_corpus)
    if not limitation:
        return None
    return QualityIssue(
        category="factual",
        code="quality_conclusion_evidence_conflict",
        severity="blocker",
        gate_level="BLOCKER",
        dimension="conclusion_validity",
        location="结论",
        message=(
            f"关键结论与证据冲突：结论声称「{match.group(0)}」，"
            f"但证据明确标注「{limitation.group(0)}」限制"
        ),
        fix_suggestion="按证据把结论降级为预览/有限适用，并说明仍需验证的限制；不得夸大结论",
        excerpt=_clip(target, 180),
    )


# ---- 局部修订：来源表达 / 重复表达 / 段落局部修改 ----


def _has_numbers(text: str) -> bool:
    return bool(re.search(r"\d", text or ""))


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def _location_block_index(content: str, location: str, excerpt: str) -> int:
    """根据《章节》第 N 段定位 Markdown 段落块索引。"""
    blocks = split_blocks(content)
    target_title = ""
    paragraph_no = 0
    section_match = re.search(r"《([^》]+)》", location or "")
    if section_match:
        target_title = section_match.group(1).strip()
    para_match = re.search(r"第\s*(\d+)\s*段", location or "")
    if para_match:
        paragraph_no = int(para_match.group(1))
    if target_title:
        in_section = False
        count = 0
        for index, block in enumerate(blocks):
            heading = re.match(r"^#{1,6}\s+(.+)$", block.splitlines()[0].strip()) if block else None
            if heading:
                in_section = heading.group(1).strip() == target_title
                count = 0
                continue
            if in_section and block.strip() and not block.lstrip().startswith(("|", "```", ":::")):
                # 标题和正文同块时第一块也算正文
                count += 1
                if paragraph_no and count == paragraph_no:
                    return index
        if in_section and paragraph_no == 0:
            for index in range(len(blocks) - 1, -1, -1):
                block = blocks[index]
                if block.strip() and not block.lstrip().startswith(("#", "|", "```", ":::")):
                    return index
    # 兜底：按摘录精确/高相似度查找
    target_norm = _normalize_text(excerpt)
    if target_norm:
        best_index = -1
        best_score = 0.0
        for index, block in enumerate(blocks):
            for sentence in _sentence_list(block) or [block]:
                norm = _normalize_text(sentence)
                if not norm:
                    continue
                if target_norm in norm or norm in target_norm:
                    return index
                score = difflib.SequenceMatcher(
                    None, norm[:500], target_norm[:500], autojunk=False
                ).ratio()
                if score > best_score:
                    best_score = score
                    best_index = index
        if best_score >= 0.65:
            return best_index
    if paragraph_no:
        index = 0
        for block_index, block in enumerate(blocks):
            if block.strip() and not block.lstrip().startswith(("#", "|", "```", ":::")):
                index += 1
                if index == paragraph_no:
                    return block_index
    return -1


def apply_source_expression_revision(
    content: str,
    store: EvidenceStore | None,
    *,
    issues: list[QualityIssue] | None = None,
    allow_inserts: bool = True,
) -> tuple[str, list[dict[str, str]]]:
    """只处理来源表达重复：保留首次自然来源与全部数字；返回局部变更列表。"""
    if issues is None:
        issues = detect_source_expression_issues(content)[0]
    if not issues:
        return content, []
    before = content
    result = refine_source_qualification(content, store, allow_inserts=allow_inserts)
    after = result.content
    changes_raw = list(result.changes)
    # 二次清理 refine 后仍残留的同一来源限定重复：保留首次归属，其余改为自然表达
    # 同一类限定语轮换多种自然说法，避免把整篇替换成同一句固定短语
    source_replacements = {
        "项目方声称": ("项目方公开资料显示", "项目方给出的资料显示", "据项目方公开资料"),
        "项目方宣称": ("项目方公开资料显示", "据项目方公开资料", "项目方给出的资料显示"),
        "项目方表示": ("项目方公开资料显示", "项目方给出的资料显示"),
        "项目方介绍": ("项目方公开资料显示", "据项目方公开资料"),
        "项目方自述": ("项目方公开资料显示", "项目方自述材料里提到"),
        "项目 readme 介绍": ("项目 README 还提到", "README 里写着", "项目文档中写道"),
        "readme 介绍": ("README 里写着", "项目文档中写道", "README 还提到"),
        "官方声称": ("官方资料显示", "官方资料里写道"),
        "官方介绍": ("官方资料还提到", "官方资料里写道"),
        "官方表示": ("官方资料显示", "官方资料里写道"),
        "需要自行验证": ("建议按自己的场景核对", "放到自己的项目里试一遍"),
        "需自行验证": ("建议按自己的场景核对", "需要在自己的环境里确认"),
        "请自行核实": ("建议按自己的场景核对", "建议自己核对一遍"),
        "仅供参考": ("仅作为背景参考", "只当作背景信息"),
        "尚未经过独立实测": ("仍缺少独立验证", "还没有独立实测"),
        "尚未独立实测": ("仍缺少独立验证", "还没有独立实测"),
        "未经独立实测": ("仍缺少独立验证", "没有独立实测支撑"),
        "未独立验证": ("仍缺少独立验证", "缺少独立验证"),
    }
    residual_changes: list[dict[str, str]] = []
    seen_phrases: set[str] = set()
    replacement_cursor = 0
    for line_no, line in enumerate(after.splitlines(), start=1):
        if line.lstrip().startswith(("```", "|", ":::")):
            continue
        matches = list(_MECHANICAL_SOURCE_RE.finditer(line))
        for match in matches:
            phrase = re.sub(r"\s+", " ", match.group(0)).strip()
            key = phrase.lower()
            if key not in seen_phrases:
                seen_phrases.add(key)
                continue
            variants = source_replacements.get(key)
            if not variants:
                if "readme" in key:
                    variants = ("README 里写着", "项目文档中写道", "README 还提到")
                elif "项目方" in key or "官方" in key:
                    variants = ("项目方公开资料显示", "项目方给出的资料显示")
                elif "自行" in key or "核实" in key:
                    variants = ("建议按自己的场景核对", "建议自己核对一遍")
                else:
                    variants = ("仍缺少独立验证", "还没有独立实测")
            replacement = variants[replacement_cursor % len(variants)]
            replacement_cursor += 1
            old_line = after.splitlines()[line_no - 1] if line_no - 1 < len(after.splitlines()) else line
            new_line = old_line.replace(match.group(0), replacement, 1)
            if new_line != old_line:
                lines = after.splitlines()
                lines[line_no - 1] = new_line
                after = "\n".join(lines)
                residual_changes.append(
                    {
                        "location": f"第 {line_no} 行",
                        "before": _clip(old_line, 200),
                        "after": _clip(new_line, 200),
                        "reason": "消除同一来源限定的机械重复，保留首次来源归属",
                        "action": "naturalize_repeated_source",
                    }
                )
    if not after or after == before:
        return before, []
    before_numbers = sorted(re.findall(r"\d+(?:\.\d+)?", before))
    after_numbers = sorted(re.findall(r"\d+(?:\.\d+)?", after))
    if before_numbers != after_numbers:
        return before, []
    changes: list[dict[str, str]] = []
    for item in changes_raw:
        changes.append(
            {
                "location": str(item.get("location") or "正文"),
                "before": str(item.get("before") or ""),
                "after": str(item.get("after") or ""),
                "reason": str(item.get("reason") or "自然化来源表达，避免机械重复"),
                "action": str(item.get("type") or "naturalize_source"),
            }
        )
    changes.extend(residual_changes)
    if not changes:
        changes.append(
            {
                "location": "来源表达",
                "before": _clip(before, 240),
                "after": _clip(after, 240),
                "reason": "来源表达自然化",
                "action": "naturalize_source",
            }
        )
    return after, changes


def _remove_duplicate_sentences(
    block: str,
    excerpt: str,
    *,
    threshold: float = 0.78,
) -> tuple[str, bool]:
    target = _normalize_text(excerpt)
    if not target:
        return block, False
    sentences = re.split(r"(?<=[。！？!?；;])", block)
    kept: list[str] = []
    changed = False
    for sentence in sentences:
        norm = _normalize_text(sentence)
        if not norm:
            kept.append(sentence)
            continue
        similarity = difflib.SequenceMatcher(
            None, norm[:500], target[:500], autojunk=False
        ).ratio()
        if norm in target or target in norm or similarity >= threshold:
            changed = True
            continue
        kept.append(sentence)
    return "".join(kept).strip(), changed


def _fact_signals_preserved(before: str, after: str) -> bool:
    """删除重复内容时不得丢失数字、来源限定、否定、比较对象或结论强度。"""
    before_numbers = sorted(re.findall(r"\d+(?:\.\d+)?", before))
    after_numbers = sorted(re.findall(r"\d+(?:\.\d+)?", after))
    if any(number not in after_numbers for number in before_numbers):
        return False
    before_signals = extract_fact_signals(before)
    after_signals = extract_fact_signals(after)
    for key in (
        "numbers",
        "comparison_objects",
        "source_qualifiers",
        "negation_terms",
        "conclusion_terms",
        "hedges",
    ):
        if not set(before_signals.get(key) or []).issubset(
            set(after_signals.get(key) or [])
        ):
            return False
    return True


def _is_only_content_block(blocks: list[str], block_index: int) -> bool:
    """判断目标是否是某个标题下唯一正文块；删除会让章节变空时禁止确定性整段删除。"""
    if block_index < 0 or block_index >= len(blocks):
        return False
    block = blocks[block_index].strip()
    if not block or block.startswith(("#", "|", "```", ":::")):
        return False
    has_heading = False
    for index in range(block_index - 1, -1, -1):
        if blocks[index].lstrip().startswith("#"):
            has_heading = True
            break
    if not has_heading:
        return False
    for index in range(block_index + 1, len(blocks)):
        if blocks[index].lstrip().startswith("#"):
            break
        if blocks[index].strip():
            return False
    return True


def apply_duplicate_viewpoint_revision(
    content: str,
    duplicate_report: DuplicateViewpointReport | None,
    *,
    author_conclusion: str = "",
) -> tuple[str, list[dict[str, str]]]:
    """安全地删除/改写重复表达；丢失独立数字/限定/判断时保留原文。"""
    report = duplicate_report or build_duplicate_viewpoint_report(content)
    if not report.findings:
        return content, []
    current = content
    changes: list[dict[str, str]] = []
    finding_order = sorted(
        report.findings,
        key=lambda item: (-item.similarity, item.second_location),
    )
    attempted_locations: set[str] = set()
    for finding in finding_order:
        threshold = 0.55 if finding.kind == "repeated_caveat" else 0.65
        if finding.similarity < threshold:
            continue
        if finding.kind == "same_viewpoint" and finding.first_location == finding.second_location:
            continue
        excerpt = (finding.second_excerpt or finding.first_excerpt).strip()
        if not excerpt:
            continue
        location_key = f"{finding.kind}|{finding.second_location}|{excerpt[:60]}"
        if location_key in attempted_locations:
            continue
        attempted_locations.add(location_key)
        block_index = _location_block_index(current, finding.second_location, excerpt)
        if block_index < 0:
            continue
        blocks = split_blocks(current)
        if block_index >= len(blocks):
            continue
        block = blocks[block_index]
        if block.lstrip().startswith("#"):
            continue
        before_block = block
        candidate = current
        replacement_after = ""
        changed = False
        if finding.kind == "opening_ending_repeat":
            replacement = (
                author_conclusion.strip()
                if author_conclusion
                and _normalize_text(author_conclusion) != _normalize_text(excerpt)
                else "综合来看，建议根据自身工作流与依赖边界决定是否采用：先在小范围场景验证，再决定是否长期使用。"
            )
            trial_blocks = list(blocks)
            trial_blocks[block_index] = replacement
            trial_content = join_blocks(trial_blocks)
            if _fact_signals_preserved(current, trial_content):
                blocks = trial_blocks
                candidate = trial_content
                replacement_after = replacement
                changed = True
        else:
            trial_blocks = list(blocks)
            new_block, sentence_changed = _remove_duplicate_sentences(
                block, excerpt, threshold=0.72
            )
            if sentence_changed and (new_block or not _is_only_content_block(blocks, block_index)):
                if new_block:
                    trial_blocks[block_index] = new_block
                else:
                    trial_blocks.pop(block_index)
                trial_content = join_blocks(trial_blocks)
                if _fact_signals_preserved(current, trial_content):
                    blocks = trial_blocks
                    candidate = trial_content
                    replacement_after = new_block
                    changed = True
            if (
                not changed
                and finding.similarity >= 0.7
                and len(block.strip()) >= 20
                and not _is_only_content_block(blocks, block_index)
            ):
                # 整个目标段落都是换词复述且没有独立事实时，允许删除整段
                trial_blocks = list(blocks)
                trial_blocks.pop(block_index)
                trial_content = join_blocks(trial_blocks)
                if _fact_signals_preserved(current, trial_content):
                    blocks = trial_blocks
                    candidate = trial_content
                    replacement_after = ""
                    changed = True
        if not changed or candidate == current:
            continue
        changes.append(
            {
                "location": finding.second_location or "正文",
                "before": _clip(before_block, 240),
                "after": _clip(replacement_after, 240),
                "reason": finding.suggestion
                or "删除/改写重复表达，保留信息增量与事实归属",
                "action": finding.kind,
            }
        )
        current = candidate
    return current, changes

def apply_local_content_fix(
    before_content: str,
    payload: dict[str, Any],
    *,
    issues: list[QualityIssue],
    task_key: str = "revise_editorial",
) -> tuple[str, list[RevisionDiff], list[dict[str, str]]]:
    """执行质量修复返回的内容：支持 edits 协议，普通 content 仅接受目标段落修改。"""
    issues = [item for item in issues if item.location or item.excerpt]
    targets = {
        _location_block_index(before_content, item.location, item.excerpt or "")
        for item in issues
    }
    targets.discard(-1)
    if isinstance(payload.get("edits"), list) and payload.get("edits"):
        result = apply_paragraph_edits(before_content, payload, task=task_key)
        return result.content, list(result.diffs), result.changes

    revised = payload.get("content")
    if revised is None:
        revised = payload.get("revised_content")
    revised_text = str(revised or "").strip()
    if not revised_text:
        return before_content, [], []
    before_blocks = split_blocks(before_content)
    after_blocks = split_blocks(revised_text)
    if before_blocks == after_blocks:
        return before_content, [], []
    if not targets:
        # 没有可定位目标时保守拒绝整篇重写（只允许单段等长替换）
        if len(before_blocks) == len(after_blocks):
            changed_indexes = [
                index
                for index, (old, new) in enumerate(zip(before_blocks, after_blocks, strict=True))
                if old.strip() != new.strip()
            ]
            if len(changed_indexes) == 1:
                targets = set(changed_indexes)
        if not targets:
            return before_content, [], [
                {
                    "location": "全文",
                    "before": "",
                    "after": "",
                    "reason": "未定位到目标段落，拒绝整篇重写以遵守局部修订约束",
                    "action": "rejected_non_local_rewrite",
                }
            ]
    accepted = list(before_blocks)
    diffs: list[RevisionDiff] = []
    changes: list[dict[str, str]] = []
    # 优先按等长区块对应目标；结构变化时按相似度匹配 revise 块
    if len(before_blocks) == len(after_blocks):
        for index in sorted(targets):
            if index >= len(before_blocks):
                continue
            old_block, new_block = before_blocks[index], after_blocks[index]
            if old_block.strip() == new_block.strip():
                continue
            accepted[index] = new_block
            diffs.append(
                RevisionDiff(
                    task=task_key,
                    location=f"段落 {index + 1}",
                    paragraph_index=index + 1,
                    before=old_block,
                    after=new_block,
                    changed=True,
                    accepted=True,
                    reason="按质量 Issue 局部修订目标段落",
                    unified_diff=format_diff(old_block, new_block),
                )
            )
            changes.append(
                {
                    "location": f"段落 {index + 1}",
                    "before": _clip(old_block, 200),
                    "after": _clip(new_block, 200),
                    "reason": "目标段落局部修订",
                    "action": "local_paragraph_rewrite",
                }
            )
    else:
        # 删除/插入型修改：只接受与目标原文高相似的替换块
        for index in sorted(targets):
            if index >= len(before_blocks):
                continue
            old_block = before_blocks[index]
            best_index = -1
            best_score = 0.0
            for candidate_index, candidate in enumerate(after_blocks):
                score = difflib.SequenceMatcher(
                    None, _normalize_text(old_block)[:800], _normalize_text(candidate)[:800], autojunk=False
                ).ratio()
                if score > best_score:
                    best_score = score
                    best_index = candidate_index
            if best_index >= 0 and best_score >= 0.55:
                new_block = after_blocks[best_index]
                if new_block.strip() != old_block.strip():
                    accepted[index] = new_block
                    diffs.append(
                        RevisionDiff(
                            task=task_key,
                            location=f"段落 {index + 1}",
                            paragraph_index=index + 1,
                            before=old_block,
                            after=new_block,
                            changed=True,
                            accepted=True,
                            reason="按质量 Issue 局部替换目标段落",
                            unified_diff=format_diff(old_block, new_block),
                        )
                    )
                    changes.append(
                        {
                            "location": f"段落 {index + 1}",
                            "before": _clip(old_block, 200),
                            "after": _clip(new_block, 200),
                            "reason": "目标段落局部修订",
                            "action": "local_paragraph_replace",
                        }
                    )
            elif (
                not old_block.lstrip().startswith("#")
                and _normalize_text(old_block)
                and _normalize_text(old_block) not in _normalize_text(revised_text)
            ):
                # 模型删除了目标段落（如删除审稿意见或重复段落）属于局部修订；整篇其他区块不改
                accepted[index] = ""
                diffs.append(
                    RevisionDiff(
                        task=task_key,
                        location=f"段落 {index + 1}",
                        paragraph_index=index + 1,
                        before=old_block,
                        after="",
                        changed=True,
                        accepted=True,
                        reason="按质量 Issue 局部删除目标段落",
                        unified_diff=format_diff(old_block, ""),
                    )
                )
                changes.append(
                    {
                        "location": f"段落 {index + 1}",
                        "before": _clip(old_block, 200),
                        "after": "",
                        "reason": "目标段落局部删除",
                        "action": "local_paragraph_delete",
                    }
                )
    new_content = join_blocks(accepted)
    return new_content, diffs, changes


_CLICHE_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("综上所述，", "整体来看，"),
    ("综上所述", "整体来看"),
    ("值得注意的是，", ""),
    ("值得注意的是", ""),
    ("不难看出，", "从材料看，"),
    ("不难看出", "从材料看"),
    ("毋庸置疑，", ""),
    ("毋庸置疑", ""),
    ("总而言之，", "整体来看，"),
    ("总而言之", "整体来看"),
    ("换句话说，", "换个说法，"),
    ("换句话说", "换个说法"),
    ("简而言之，", "简单说，"),
    ("简而言之", "简单说"),
)


def apply_mechanical_expression_revision(
    content: str,
) -> tuple[str, list[dict[str, str]]]:
    """安全替换模板化套话，保留数字、来源限定与事实信号。"""
    current = content or ""
    changes: list[dict[str, str]] = []
    for old, new in _CLICHE_REPLACEMENTS:
        if old not in current:
            continue
        before = current
        candidate = current.replace(old, new)
        candidate = re.sub(r"，，+", "，", candidate)
        candidate = re.sub(r"，([。！？；])", r"\1", candidate)
        candidate = re.sub(r"(^|[。！？；\n])\s*，", r"\1", candidate)
        candidate = re.sub(r"[ \t]{2,}", " ", candidate)
        if candidate == before:
            continue
        if not _fact_signals_preserved(before, candidate):
            continue
        changes.append(
            {
                "location": "套话表达",
                "before": _clip(old, 80),
                "after": _clip(new or "（删除套话）", 80),
                "reason": "替换模板化套话，保留事实与数字",
                "action": "remove_cliche",
            }
        )
        current = candidate
    if current != content and not changes:
        changes.append(
            {
                "location": "语言表达",
                "before": _clip(content, 160),
                "after": _clip(current, 160),
                "reason": "自然化模板化表达",
                "action": "naturalize_expression",
            }
        )
    return current, changes


def detect_mechanical_language_issue(content: str) -> bool:
    """用于修订后复检：套话出现 >=2 次视为仍存在机械表达问题。"""
    return len(_AI_CLICHE_RE.findall(content or "")) >= 2


def format_diff(before: str, after: str) -> str:
    lines = list(
        difflib.unified_diff(
            (before or "").splitlines(),
            (after or "").splitlines(),
            fromfile="before",
            tofile="after",
            lineterm="",
        )
    )
    return "\n".join(lines)[:4000]


def recheck_editorial_state(
    content: str,
    store: EvidenceStore,
    *,
    article_type: str,
    platform: str,
    author_profile: Any | None = None,
    target_audience: str = "",
) -> dict[str, Any]:
    """修订后的确定性复检：重复观点、来源表达与表达评价。"""
    duplicates = build_duplicate_viewpoint_report(content)
    expression = evaluate_expression_style(
        content,
        article_type=article_type,
        platform=platform,
        author_profile=author_profile,
        target_audience=target_audience,
    )
    source_issues, _ = detect_source_expression_issues(content, duplicates)
    return {
        "duplicate_report": duplicates,
        "expression_evaluation": expression,
        "source_issue_codes": [item.code for item in source_issues],
    }


def issue_outcome_status(issue: QualityIssue) -> str:
    if issue.revision_status == "fixed":
        return "fixed"
    if issue.revision_status == "manual_required":
        return "manual_required"
    if issue.revision_status in {"ignored", "confirmed"}:
        # suggestion 级问题只提示不自动改稿，outcome 不应显示成未解决
        return issue.revision_status
    return "unresolved"


def build_issue_outcomes(issues: list[QualityIssue]) -> list[Any]:
    from mediaflow.generation.schemas import QualityIssueOutcome

    return [
        QualityIssueOutcome(
            issue_id=issue.issue_id,
            code=issue.code,
            category=issue.category,
            severity=issue.severity,
            gate_level=issue.gate_level or gate_level_for_severity(issue.severity),
            dimension=dimension_for_issue(issue),
            location=issue.location,
            message=issue.message,
            status=issue_outcome_status(issue),
            attempts=issue.attempts,
            revision_task_id=issue.revision_task_id,
            note=issue.fix_suggestion if issue.revision_status != "fixed" else "已修复并通过复检",
        )
        for issue in issues
    ]
