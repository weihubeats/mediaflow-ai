"""DeAIAnalyzer（第三节）：检测与修订分离的「检测」半边。

两层检测：
1. 规则扫描（确定性）：规则目录的正则与结构检查器，给出位置/类型/严重程度/建议；
2. AI 扫描（辅助）：deai_analyze.j2 让模型补盲区，输出同构 Issue，置信度标明。

规则只是检测线索——Analyzer 不删任何内容，只报告问题。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass

from mediaflow.deai.rules import (
    CAT_SENTENCE,
    DEFAULT_CATALOG,
    DeAIRule,
    RuleCatalog,
)

# AI Issue 的合法类别（超出视为模型越权，丢弃）
_VALID_CATEGORIES = {"WORDING", "SENTENCE", "STRUCTURE", "TONE", "CONTENT", "FORMATTING", "CLOSING"}


@dataclass
class DeAIIssue:
    rule_key: str
    category: str
    severity: int              # 1 提示 / 2 建议 / 3 强烈建议
    location: int              # 行号（1-based）
    excerpt: str               # 命中文本片段
    message: str
    suggestion: str
    confidence: float          # 0-1；规则扫描 = 1.0
    source: str = "rule"       # rule | ai

    def to_dict(self) -> dict:
        return asdict(self)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _excerpt(text: str, pos: int, width: int = 40) -> str:
    start = max(0, pos - 10)
    return text[start : pos + width].replace("\n", " ").strip()


# ---- 结构检查器（正则表达不了的结构性模式） ----


def _check_parallel_triple(text: str) -> list[tuple[int, str, str]]:
    """排比三连：连续三行以相同结构开头（或同段内「不仅…而且…更…」）。"""
    hits: list[tuple[int, str, str]] = []
    if re.search(r"不仅.{1,30}而且.{1,30}(更|还)", text):
        pos = text.find("不仅")
        hits.append((_line_of(text, pos), _excerpt(text, pos), "「不仅…而且…更…」三连结构"))
    lines = [line.strip() for line in text.split("\n") if len(line.strip()) >= 8]
    openings = Counter(line[:6] for line in lines)
    for opening, count in openings.items():
        if count >= 3 and not re.match(r"^[#>\-\d\s]", opening):
            pos = text.find(opening)
            hits.append((_line_of(text, pos), opening, f"{count} 个段落/行以「{opening}」开头"))
            break
    return hits


def _check_uniform_paragraph_openings(text: str) -> list[tuple[int, str, str]]:
    """段落开头句式重复：>=4 个段落的前三字相同。"""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if len(p.strip()) >= 20]
    openings = Counter(p[:4] for p in paragraphs)
    hits: list[tuple[int, str, str]] = []
    for opening, count in openings.items():
        if count >= 4:
            pos = text.find(opening)
            hits.append((_line_of(text, pos), opening, f"{count} 个段落以「{opening}」开头"))
            break
    return hits


def _check_dense_headings(text: str) -> list[tuple[int, str, str]]:
    """过度密集的小标题：连续 3 个小标题之间正文不足 100 字。"""
    heading_positions = [
        (match.start(), match.group(0))
        for match in re.finditer(r"^#{2,4}\s+\S.*$", text, re.MULTILINE)
    ]
    hits: list[tuple[int, str, str]] = []
    for (pos1, head1), (pos2, head2) in zip(heading_positions, heading_positions[1:], strict=False):
        between = text[pos1 + len(head1) : pos2].strip()
        if len(between) < 100:
            hits.append((_line_of(text, pos2), head2, f"小节正文仅 {len(between)} 字"))
            if len(hits) >= 2:
                break
    return hits


def _check_uniform_section_closing(text: str) -> list[tuple[int, str, str]]:
    """每章都以总结段结束：>=3 个小节以「总之/小结/以上就是/本节」开头收尾。"""
    sections = re.split(r"^#{2,3}\s+.*$", text, flags=re.MULTILINE)
    closing_count = 0
    total = 0
    for section in sections:
        stripped = section.strip()
        if len(stripped) < 100:
            continue
        total += 1
        tail = stripped[-120:]
        if re.search(r"(总之|小结|以上就是|本节我们|综上)", tail):
            closing_count += 1
    if total >= 3 and closing_count / total >= 0.6:
        return [(_line_of(text, len(text) - 100), text[-100:].strip()[:40], f"{closing_count}/{total} 个小节同款总结收尾")]
    return []


def _check_formulaic_headings(text: str) -> list[tuple[int, str, str]]:
    """对仗过整的小标题：>=3 个同级标题字数完全相同。"""
    heading_lengths = Counter(
        len(line.strip().lstrip("#").strip())
        for line in text.split("\n")
        if re.match(r"^#{2,3}\s+\S", line.strip())
    )
    for length, count in heading_lengths.items():
        if count >= 3 and length >= 4:
            pos = text.find("#")
            return [(_line_of(text, pos), "", f"{count} 个标题都是 {length} 字（对仗过整）")]
    return []


def _check_excessive_exclamation(text: str) -> list[tuple[int, str, str]]:
    count = text.count("！") + text.count("!") - text.count("```")
    if count >= 4:
        return [(_line_of(text, text.find("！") if "！" in text else 0), "", f"全文 {count} 个感叹号")]
    return []


def _check_bold_overuse(text: str) -> list[tuple[int, str, str]]:
    remaining = re.sub(r"```[\s\S]*?```", "", text)
    count = len(re.findall(r"\*\*[^*\n]+\*\*", remaining))
    if count >= 8:
        return [(_line_of(text, remaining.find("**")), "", f"全文 {count} 处加粗（>8）")]
    return []


def _check_pointless_emoji(text: str) -> list[tuple[int, str, str]]:
    remaining = re.sub(r"```[\s\S]*?```", "", text)
    emoji = re.findall(r"[\U0001F300-\U0001FAFF\u2705\u274C\u2728\u2764]", remaining)
    if len(emoji) >= 5:
        return [(_line_of(text, 0), "", f"全文 {len(emoji)} 个装饰性 emoji")]
    return []


def _check_hollow_ending(text: str) -> list[tuple[int, str, str]]:
    tail = text.strip()[-200:]
    if not tail:
        return []
    if re.search(r"(未来可期|拭目以待|让我们|期待|综上所述|总而言之)", tail) and len(tail) < 160:
        return [(_line_of(text, len(text.strip()) - 200), tail[:40], "结尾段只有套话没有信息量")]
    return []


def _check_transition_with_substance(text: str) -> list[tuple[int, str, str]]:
    hits: list[tuple[int, str, str]] = []
    for match in re.finditer(r"^接下来[，,]?(.{0,50})$", text, re.MULTILINE):
        rest = match.group(1).strip()
        if len(rest) < 12:
            hits.append((_line_of(text, match.start()), match.group(0).strip(), "过渡句无信息量"))
            break
    return hits


# ---- 模板复用 / 重复句式 / 热词夸张（依赖 style.template_reuse 的统一报告） ----

_REPORT_CHECKERS = {
    "template_expression_reuse",
    "repeated_sentence_patterns",
    "cross_article_voice_reuse",
    "slang_exaggeration",
}


def _style_guard_report(
    text: str,
    *,
    recent_profiles: list[dict] | None = None,
    recent_contents: list[str] | None = None,
) -> dict:
    from mediaflow.style.template_reuse import build_style_guard_report

    return build_style_guard_report(
        text, recent_profiles=recent_profiles, recent_contents=recent_contents
    )


def _report_issues_to_hits(
    issues: list[dict],
) -> list[tuple[int, str, str]]:
    hits: list[tuple[int, str, str]] = []
    for issue in issues or []:
        lines = issue.get("lines") or []
        excerpts = issue.get("excerpts") or []
        line = int(lines[0]) if lines and isinstance(lines[0], int) else 1
        excerpt = str(excerpts[0]) if excerpts else str(issue.get("frame") or "")
        message = str(issue.get("message") or "")
        hits.append((line, excerpt[:60], message[:120]))
    return hits


def _context_report(text: str, context: dict) -> dict:
    report = context.get("report")
    if report:
        return report
    return _style_guard_report(
        text,
        recent_profiles=context.get("recent_profiles"),
        recent_contents=context.get("recent_contents"),
    )


def _check_template_expression_reuse(text: str, **context) -> list[tuple[int, str, str]]:
    report = _context_report(text, context)
    return _report_issues_to_hits((report.get("template_expressions") or {}).get("issues") or [])


def _check_repeated_sentence_patterns(text: str, **context) -> list[tuple[int, str, str]]:
    report = _context_report(text, context)
    return _report_issues_to_hits(
        (report.get("repeated_sentence_patterns") or {}).get("issues") or []
    )


def _check_cross_article_voice_reuse(text: str, **context) -> list[tuple[int, str, str]]:
    report = _context_report(text, context)
    return _report_issues_to_hits((report.get("cross_article_reuse") or {}).get("issues") or [])


def _check_slang_exaggeration(text: str, **context) -> list[tuple[int, str, str]]:
    report = _context_report(text, context)
    return _report_issues_to_hits((report.get("slang_exaggeration") or {}).get("issues") or [])


CHECKERS = {
    "parallel_triple": _check_parallel_triple,
    "uniform_paragraph_openings": _check_uniform_paragraph_openings,
    "dense_headings": _check_dense_headings,
    "uniform_section_closing": _check_uniform_section_closing,
    "formulaic_headings": _check_formulaic_headings,
    "excessive_exclamation": _check_excessive_exclamation,
    "bold_overuse": _check_bold_overuse,
    "pointless_emoji": _check_pointless_emoji,
    "hollow_ending": _check_hollow_ending,
    "transition_with_substance": _check_transition_with_substance,
    "template_expression_reuse": _check_template_expression_reuse,
    "repeated_sentence_patterns": _check_repeated_sentence_patterns,
    "cross_article_voice_reuse": _check_cross_article_voice_reuse,
    "slang_exaggeration": _check_slang_exaggeration,
}


def rule_scan(
    text: str,
    catalog: RuleCatalog = DEFAULT_CATALOG,
    *,
    disabled_keys: set[str] | None = None,
    custom_rules: list[dict] | None = None,
    recent_profiles: list[dict] | None = None,
    recent_contents: list[str] | None = None,
) -> list[DeAIIssue]:
    """规则扫描：目录规则 + 用户自定义规则（在线配置）。

    `recent_profiles` / `recent_contents` 为可选的近期文章表达骨架/正文，
    用于检测跨篇开头、过渡句、结尾与句式框架复用；不传时只做篇内检查。
    """
    disabled = disabled_keys or set()
    issues: list[DeAIIssue] = []

    all_rules: list[DeAIRule] = list(catalog.rules)
    for custom in custom_rules or []:
        try:
            all_rules.append(
                DeAIRule(
                    key=str(custom.get("key") or "custom"),
                    category=str(custom.get("category") or CAT_SENTENCE),
                    severity=int(custom.get("severity") or 2),
                    message=str(custom.get("message") or "自定义规则命中"),
                    suggestion=str(custom.get("suggestion") or "结合上下文修改"),
                    pattern=str(custom.get("pattern") or ""),
                )
            )
        except (TypeError, ValueError, re.error):
            continue

    guard_report: dict | None = None
    for rule in all_rules:
        if rule.key in disabled:
            continue
        if rule.pattern:
            try:
                matches = list(re.finditer(rule.pattern, text))[: rule.max_hits_per_scan]
            except re.error:
                continue
            for match in matches:
                issues.append(
                    DeAIIssue(
                        rule_key=rule.key,
                        category=rule.category,
                        severity=rule.severity,
                        location=_line_of(text, match.start()),
                        excerpt=_excerpt(text, match.start()),
                        message=rule.message,
                        suggestion=rule.suggestion,
                        confidence=1.0,
                    )
                )
        elif rule.checker and rule.checker in CHECKERS:
            if rule.checker in _REPORT_CHECKERS:
                if guard_report is None:
                    guard_report = _style_guard_report(
                        text,
                        recent_profiles=recent_profiles,
                        recent_contents=recent_contents,
                    )
                raw_hits = CHECKERS[rule.checker](text, report=guard_report)
            else:
                raw_hits = CHECKERS[rule.checker](text)
            for location, excerpt, detail in raw_hits[: rule.max_hits_per_scan]:
                issues.append(
                    DeAIIssue(
                        rule_key=rule.key,
                        category=rule.category,
                        severity=rule.severity,
                        location=location,
                        excerpt=excerpt[:60],
                        message=f"{rule.message}（{detail}）",
                        suggestion=rule.suggestion,
                        confidence=1.0,
                    )
                )
    return issues


def merge_ai_issues(
    text: str,
    raw_issues: list,
    disabled_keys: set[str] | None = None,
) -> list[DeAIIssue]:
    """把 AI 扫描的原始输出归一化为 DeAIIssue（去重、过滤越权类别）。"""
    disabled = disabled_keys or set()
    seen_excerpts: set[str] = set()
    result: list[DeAIIssue] = []
    for item in raw_issues or []:
        if not isinstance(item, dict):
            continue
        category = str(item.get("category") or "").upper()
        if category not in _VALID_CATEGORIES:
            continue
        excerpt = str(item.get("excerpt") or "").strip()[:60]
        if not excerpt or excerpt not in text:
            continue  # AI 给的 excerpt 必须能在原文找到（防位置幻觉）
        if excerpt in seen_excerpts:
            continue
        seen_excerpts.add(excerpt)
        rule_key = f"ai_{str(item.get('rule_key') or category).strip()[:40]}"
        if rule_key in disabled:
            continue
        result.append(
            DeAIIssue(
                rule_key=rule_key,
                category=category,
                severity=max(1, min(3, int(item.get("severity") or 2))),
                location=max(1, int(item.get("location") or 1)),
                excerpt=excerpt,
                message=str(item.get("message") or "")[:200],
                suggestion=str(item.get("suggestion") or "")[:200],
                confidence=max(0.0, min(1.0, float(item.get("confidence") or 0.7))),
                source="ai",
            )
        )
    return result


def rule_hit_count(issues: list[DeAIIssue]) -> int:
    return len([issue for issue in issues if issue.source == "rule"])


def flavor_density(issues: list[DeAIIssue], text: str) -> float:
    """AI 味密度：每千字问题数（确定性对比指标）。"""
    chars = max(1, len(re.sub(r"\s+", "", text)))
    return round(len(issues) / chars * 1000, 2)
