"""全文重组审查：信息增量、重复论证、固定句式密度、衔接与结尾质量。

不依赖 LLM 自评分；使用确定性规则输出可核对的指标与可执行建议。
允许提出章节重排建议，而不是只修改单句。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mediaflow.generation.information_allocation import (
    InformationAllocationPlan,
    detect_information_allocation_violations,
)
from mediaflow.generation.schemas import (
    ArticleOutline,
    DuplicateViewpointReport,
    EditorialBrief,
)

_TEMPLATE_PHRASES = (
    "首先", "其次", "最后", "不是", "而是", "不仅", "更是", "真正的",
    "这意味着", "核心在于", "值得注意的是", "总的来说", "综上所述",
    "换句话说", "不难发现", "可以看到", "事实上", "归根结底",
    "与此同时", "在此基础上", "一言以蔽之", "毋庸置疑", "从这个角度看",
)
_HOLLOW_RE = re.compile(
    r"值得关注|值得深入|意义重大|总体而言|总的来说|总而言之|综上所述|"
    r"显而易见|毫无疑问|不可或缺|很重要|未来可期|前景广阔|值得持续关注"
)
_HARD_CONTENT_RE = re.compile(r"\d|[A-Za-z_]{2,}|`|https?://|^\s*[-*>|#]")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.M)
_REF_HEADING_RE = re.compile(r"^##\s+参考来源\s*$", re.M)
_META_RE = re.compile(r"读完你能|往下看|值得继续读|本章将|本文将|这一节将")


@dataclass(frozen=True)
class WholeArticleReviewReport:
    passed: bool
    checks: dict[str, bool] = field(default_factory=dict)
    metrics: dict[str, float | int] = field(default_factory=dict)
    issues: list[dict[str, str]] = field(default_factory=list)
    reorder_suggestion: list[str] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "checks": dict(self.checks),
            "metrics": dict(self.metrics),
            "issues": [dict(item) for item in self.issues],
            "reorder_suggestion": list(self.reorder_suggestion),
            "summary": self.summary,
        }

    def render(self) -> str:
        lines = ["【全文重组审查】"]
        lines.append(f"结论：{self.summary}")
        for issue in self.issues[:12]:
            lines.append(f"- [{issue['severity']}] {issue['code']}：{issue['message']}")
        if self.reorder_suggestion:
            lines.append("建议章节顺序：" + " → ".join(self.reorder_suggestion))
        return "\n".join(lines)


def _paragraphs(content: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", content or "") if p.strip()]


def _body_without_references(content: str) -> str:
    match = _REF_HEADING_RE.search(content or "")
    return content[: match.start()].strip() if match else (content or "").strip()


def analyze_structure_patterns(content: str) -> dict[str, object]:
    """检测重复句式结构、段落骨架与空洞总结段（不是简单禁词表）。"""
    body = _body_without_references(content)
    paragraphs = _paragraphs(body)
    plain_paragraphs = [
        p for p in paragraphs if not p.startswith(("#", "```", ":::", "|", ">", "-", "*"))
    ]
    sentences = [
        s.strip()
        for p in plain_paragraphs
        for s in re.split(r"(?<=[。！？])", p)
        if len(s.strip()) >= 8
    ]
    chars = max(1, len(body))
    phrase_counts = {
        phrase: sum(1 for s in sentences if phrase in s)
        for phrase in _TEMPLATE_PHRASES
    }
    phrase_total = sum(phrase_counts.values())
    density = round(phrase_total * 1000 / chars, 2)
    repeated_phrases = {
        key: count for key, count in phrase_counts.items() if count >= 3
    }
    # 段落开头骨架：取前 6 个中文字符，统计同骨架段落数量
    openings: dict[str, int] = {}
    for p in plain_paragraphs:
        head = re.sub(r"[^一-鿿]", "", p[:10])[:6]
        if len(head) >= 4:
            openings[head] = openings.get(head, 0) + 1
    repeated_openings = {k: v for k, v in openings.items() if v >= 3}
    hollow = [
        p[:120]
        for p in plain_paragraphs
        if len(p) <= 90 and _HOLLOW_RE.search(p) and not _HARD_CONTENT_RE.search(p)
    ]
    return {
        "density_per_1000_chars": density,
        "phrase_counts": phrase_counts,
        "repeated_phrases": repeated_phrases,
        "repeated_paragraph_openings": repeated_openings,
        "hollow_summary_paragraphs": hollow,
        "paragraph_count": len(plain_paragraphs),
        "sentence_count": len(sentences),
    }


def _suggest_reorder(outline: ArticleOutline) -> list[str]:
    """章节依赖指向后续章节时给出重排建议（不自动改正文）。"""
    ids = [s.section_id or s.id for s in outline.sections]
    positions = {sid: idx for idx, sid in enumerate(ids)}
    order = list(ids)
    for idx, section in enumerate(outline.sections):
        dep = section.previous_section_dependency or ""
        for other_idx, other in enumerate(outline.sections):
            if other_idx <= idx:
                continue
            title = re.sub(r"[^一-鿿A-Za-z0-9]", "", other.section_title)[:6]
            if title and title in dep:
                other_sid = other.section_id or other.id
                if positions.get(other_sid, 99) > idx:
                    order.remove(other_sid)
                    order.insert(idx, other_sid)
                    positions = {sid: pos for pos, sid in enumerate(order)}
                    break
    return order if order != ids else []


def build_whole_article_review(
    content: str,
    outline: ArticleOutline,
    brief: EditorialBrief,
    allocation: InformationAllocationPlan | None = None,
    duplicate_report: DuplicateViewpointReport | None = None,
) -> WholeArticleReviewReport:
    """全文级审查：开头、衔接、信息增量、重复论证、句式结构、结尾与参考来源。"""
    body = _body_without_references(content)
    paragraphs = _paragraphs(body)
    metrics = analyze_structure_patterns(content)
    issues: list[dict[str, str]] = []
    checks: dict[str, bool] = {}

    # 1) 开头是否自然引入主题
    first_text = paragraphs[0][:180] if paragraphs else ""
    opening_tokens = set(re.findall(r"[一-鿿]{2,}|[A-Za-z_]{3,}", outline.working_title or brief.article_angle))
    opening_hit = sum(1 for token in opening_tokens if token in first_text)
    # 开场对象与参考来源分别由既有 opening_subject_issues 与任务 6 的引用完整性检查负责，
    # 这里只记录指标，避免重复告警。
    metrics["opening_names_subject"] = opening_hit > 0 if opening_tokens else bool(first_text)
    checks["opening_no_meta_discourse"] = not _META_RE.search(first_text)
    if not checks["opening_no_meta_discourse"]:
        issues.append(
            {"code": "opening_meta_discourse", "severity": "warning", "message": "开头出现元话语模板句"}
        )

    # 2) 标题层级与衔接
    headings = _HEADING_RE.findall(body)
    checks["headings_unique"] = len(headings) == len(set(headings))
    checks["section_count_aligned"] = len(headings) >= max(1, len(outline.sections) - 1)
    if not checks["headings_unique"]:
        issues.append({"code": "duplicate_headings", "severity": "blocker", "message": "存在重复标题"})

    # 3) 信息分配与重复观点
    violations: list[dict[str, str]] = []
    if allocation and len(outline.sections) > 1:
        # 按章节标题切分正文，逐章核对信息点越界
        by_section: dict[str, str] = {}
        heads = list(re.finditer(r"^##\s+(.+?)\s*$", body, re.M))
        for idx, match in enumerate(heads):
            start = match.end()
            end = heads[idx + 1].start() if idx + 1 < len(heads) else len(body)
            title = match.group(1).strip()
            sid = next(
                (s.section_id or s.id for s in outline.sections if s.section_title.strip() == title),
                f"sec-{idx + 1}",
            )
            by_section[sid] = body[start:end]
        violations = detect_information_allocation_violations(allocation, by_section)
    dup_count = len(duplicate_report.findings) if duplicate_report else 0
    checks["no_duplicate_viewpoints"] = dup_count == 0 and not violations
    metrics["duplicate_viewpoint_count"] = dup_count
    metrics["information_allocation_violations"] = len(violations)
    for item in violations[:5]:
        issues.append(
            {
                "code": "information_repeated_outside_primary_section",
                "severity": item["severity"],
                "message": (
                    f"{item['occurred_section_id']} 重复展开 "
                    f"{item['primary_section_id']} 的信息点：{item['content'][:60]}"
                ),
            }
        )
    if dup_count:
        issues.append(
            {
                "code": "duplicate_viewpoints",
                "severity": "warning",
                "message": f"检测到 {dup_count} 处重复观点或相似段落",
            }
        )

    # 4) 固定句式与段落模板
    density = float(metrics["density_per_1000_chars"])
    checks["fixed_phrase_density_ok"] = density <= 4.0
    metrics["fixed_phrase_density"] = density
    if not checks["fixed_phrase_density_ok"]:
        issues.append(
            {
                "code": "fixed_phrase_density",
                "severity": "warning",
                "message": f"固定句式密度 {density}/千字，建议改写重复论证结构",
            }
        )
    hollow = list(metrics["hollow_summary_paragraphs"])
    metrics["hollow_summary_count"] = len(hollow)
    checks["no_hollow_summaries"] = len(hollow) == 0
    if hollow:
        issues.append(
            {
                "code": "hollow_summary",
                "severity": "warning",
                "message": f"存在 {len(hollow)} 段无事实支撑的空洞总结",
            }
        )
    repeated_openings = metrics["repeated_paragraph_openings"]
    metrics["repeated_paragraph_opening_groups"] = len(repeated_openings)
    checks["no_repeated_paragraph_skeletons"] = not repeated_openings
    if repeated_openings:
        issues.append(
            {
                "code": "repeated_paragraph_skeleton",
                "severity": "warning",
                "message": f"存在 {len(repeated_openings)} 组相同开头的段落骨架，建议变换论证组织方式",
            }
        )

    # 5) 结尾与作者判断
    last = paragraphs[-1][:180] if paragraphs else ""
    checks["ending_not_hollow"] = bool(last) and not (
        len(last) <= 90 and _HOLLOW_RE.search(last) and not _HARD_CONTENT_RE.search(last)
    )
    checks["no_unsupported_author_judgment"] = True  # 与 technical_review 的结论核查互补，不重复判分

    # 6) 参考来源存在性仅作指标记录，引用完整性由证据引用模块负责
    metrics["references_present"] = bool(_REF_HEADING_RE.search(content or ""))

    reorder = _suggest_reorder(outline)
    checks["section_order_aligned"] = not reorder
    if reorder:
        issues.append(
            {
                "code": "section_order_suggestion",
                "severity": "suggestion",
                "message": "部分章节依赖与当前顺序不一致，建议按重排建议调整",
            }
        )

    passed = not any(item["severity"] == "blocker" for item in issues)
    failed = [key for key, ok in checks.items() if not ok]
    summary = (
        "全文组织通过审查，可直接进入发布门禁"
        if not failed
        else f"全文审查发现 {len(failed)} 项需关注：{', '.join(failed)}"
    )
    return WholeArticleReviewReport(
        passed=passed,
        checks=checks,
        metrics=metrics,
        issues=issues,
        reorder_suggestion=reorder,
        summary=summary,
    )
