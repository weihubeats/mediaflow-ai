"""确定性质量检查（Prompt 02）：不依赖模型、可重复、每个问题都带原文摘录与行号。

检查项：
- 空文章 / 空章节 / 过短章节 / 章节缺失或过多 / 章节长度失衡 / 标题层级跳跃
- 重复段落 / 重复句子 / 重复标题 / 机械章节（总结·前言·结语等模板化标题）
- 占位符残留（TODO/待补充/模板变量等）
- 无法解析的 Markdown：未闭合代码围栏、空链接、空图片、坏链接、
  未闭合强调/行内代码、表格缺分隔行/列数不一致、标题缺少空格
- 关键事实无来源 / 事实未验证或冲突 / 无来源数字断言 / 带不确定性措辞断言
- 字数与目标严重偏离 / 缺失结尾 / 段落或句子过长 / 空洞套话密度

输出：十个维度的 0-100 分 + 问题列表 + 指标明细。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from mediaflow.branding.style_profile import style_compliance_checks
from mediaflow.pipeline.article_types import article_type_content_checks
from mediaflow.pipeline.claims import build_claim_report
from mediaflow.pipeline.editorial import (
    build_section_increment_report,
    detect_article_repetition,
)
from mediaflow.pipeline.editorial_quality import build_editorial_quality_review
from mediaflow.pipeline.fact_evidence import check_fact_coverage
from mediaflow.quality.final_audit import (
    build_quality_report_sections,
    run_final_audit,
    summarize_quality_sections,
)
from mediaflow.quality.report import (
    DIMENSIONS,
    DISCLAIMER,
    SEVERITIES,
    SEVERITY_DEDUCTION,
    build_issue,
    compute_overall,
    severity_counts,
)

_NUM_RE = re.compile(r"\d+(?:\.\d+)*")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_MALFORMED_HEADING_RE = re.compile(r"^(#{1,6})([^\s#].*)$")
_PLACEHOLDER_RE = re.compile(
    r"(?:\bTODO\b|\bTBD\b|\bFIXME\b|待补充|待完善|此处省略|占位符|Lorem ipsum|PLACEHOLDER"
    r"|\{\{[^{}\n]+\}\}|\[待[^\]\n]*\]|（待[^）\n]*）|\(待[^)\n]*\)|(?<![A-Za-z])X{3,}(?![A-Za-z]))",
    re.IGNORECASE,
)
_EMPTY_LINK_RE = re.compile(r"\[[^\]\n]*\]\(\s*(?:#\s*)?\)")
_EMPTY_IMAGE_RE = re.compile(r"!\[[^\]\n]*\]\(\s*\)")
_BROKEN_LINK_RE = re.compile(r"\[[^\]\n]*\]\([^)\n]*$")
_TABLE_SEP_RE = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")

FILLER_PHRASES = (
    "值得注意的是", "总的来说", "综上所述", "总而言之", "不难发现", "由此可见",
    "众所周知", "显而易见", "换句话说", "换言之", "不可否认", "毋庸置疑",
    "赋能", "助力", "深度融合", "全方位", "多维度", "打造", "闭环", "抓手",
    "未来可期", "让我们", "在当今", "随着", "在这个", "众所周知的是",
)

MECHANICAL_HEADING_RE = re.compile(
    r"^(总结|结语|小结|写在最后|写在前面|结尾|前言|引言|背景|背景介绍|概述|结论|展望|"
    r"总结与展望|写在前面的话|什么是.+|为什么.+|如何.+|怎么.+)"
)

TECH_HEADING_KEYWORDS = (
    "架构", "实现", "原理", "机制", "代码", "部署", "配置", "性能", "测试", "数据",
    "算法", "接口", "设计", "源码", "核心", "实践", "步骤", "方案", "安装", "使用",
    "优化", "模型", "数据库", "缓存", "并发", "网络", "安全", "监控", "运维",
)


def _normalize_para(text: str) -> str:
    value = re.sub(r"[`*_>#\-|]", "", text or "").lower()
    return re.sub(r"\s+", "", value)


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return set()
    return {text[i : i + 2] for i in range(len(text) - 1)}


def _similarity(left: str, right: str) -> float:
    a, b = _bigrams(left), _bigrams(right)
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _line_of_offset(text: str, pos: int) -> int:
    return text.count("\n", 0, max(0, pos)) + 1


def _code_mask(lines: list[str]) -> tuple[list[bool], list[dict], bool]:
    """标记每行是否处于代码围栏内，返回 (mask, 代码块列表, 是否未闭合)。"""
    mask = [False] * len(lines)
    blocks: list[dict] = []
    in_code = False
    open_line = 0
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            if not in_code:
                in_code = True
                open_line = idx + 1
                mask[idx] = True
            else:
                in_code = False
                mask[idx] = True
                blocks.append({"start_line": open_line, "end_line": idx + 1})
            continue
        mask[idx] = in_code
    unclosed = in_code
    if in_code:
        blocks.append({"start_line": open_line, "end_line": len(lines), "unclosed": True})
    return mask, blocks, unclosed


def _extract_sections(lines: list[str], mask: list[bool]) -> tuple[list[dict], list[dict]]:
    headings: list[dict] = []
    malformed: list[dict] = []
    for idx, line in enumerate(lines):
        if mask[idx]:
            continue
        stripped = line.strip()
        match = _HEADING_RE.match(stripped)
        if match:
            headings.append({
                "level": len(match.group(1)),
                "title": match.group(2).strip(),
                "line": idx + 1,
                "text": stripped,
            })
            continue
        bad = _MALFORMED_HEADING_RE.match(stripped)
        if bad:
            malformed.append({"line": idx + 1, "text": stripped, "title": bad.group(2).strip()})

    sections: list[dict] = []
    for index, heading in enumerate(headings):
        start_idx = heading["line"]  # 0-based index of next line
        end_idx = headings[index + 1]["line"] - 1 if index + 1 < len(headings) else len(lines)
        body_lines = [
            lines[i] for i in range(start_idx, end_idx) if not mask[i] and lines[i].strip()
        ]
        body = "\n".join(body_lines).strip()
        sections.append({
            **heading,
            "body": body,
            "chars": len(re.sub(r"\s+", "", body)),
        })
    return sections, malformed


def _extract_blocks(lines: list[str], mask: list[bool]) -> list[dict]:
    """抽取正文段落（排除标题、代码块、表格、图片行）。"""
    blocks: list[dict] = []
    buffer: list[str] = []
    start_line = 0

    def flush() -> None:
        nonlocal buffer, start_line
        if buffer:
            text = "\n".join(buffer).strip()
            if text:
                blocks.append({"line": start_line, "text": text})
        buffer = []
        start_line = 0

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if mask[idx] or stripped.startswith("```"):
            flush()
            continue
        if not stripped:
            flush()
            continue
        if stripped.startswith("#") or stripped.startswith("|") or stripped.startswith("!["):
            flush()
            continue
        if not buffer:
            start_line = idx + 1
        buffer.append(line)
    flush()
    return blocks


def _extract_sentences(blocks: list[dict]) -> list[dict]:
    sentences: list[dict] = []
    for block in blocks:
        for match in re.finditer(r"[^。！？!?；;\n]{12,}[。！？!?；;]", block["text"]):
            text = match.group(0).strip()
            if text:
                sentences.append({"line": block["line"], "text": text})
    return sentences


def _longest_common_excerpt(text: str, limit: int = 80) -> str:
    compact = text.strip().replace("\n", " ")
    return compact[:limit]


def run_deterministic_checks(
    content: str,
    *,
    title: str = "",
    target_words: int = 0,
    facts: list[dict] | None = None,
    sources: list[dict] | None = None,
    material_text: str = "",
    manual_title: str = "",
    style_rules: str = "",
    article_type: str = "",
    platform: str = "",
    effective_style: dict | None = None,
    max_issues: int = 80,
) -> dict[str, Any]:
    """执行全部确定性检查，返回质量报告骨架（dimensions/issues/metrics）。"""
    content = content or ""
    lines = content.split("\n")
    mask, code_blocks_meta, unclosed_fence = _code_mask(lines)
    non_code_text = "\n".join(
        line for idx, line in enumerate(lines) if not mask[idx] and not line.strip().startswith("```")
    )
    word_count = len(re.sub(r"\s+", "", content))
    issues: list[dict] = []
    counters: Counter = Counter()

    def add_issue(
        rule: str,
        *,
        dimension: str,
        severity: str,
        message: str,
        excerpt: str = "",
        line: int | None = None,
        why: str = "",
        suggestion: str = "",
        need_regenerate: bool = False,
        evidence: dict | None = None,
        fixable: bool = True,
    ) -> None:
        counters[rule] += 1
        issues.append(
            build_issue(
                f"det-{rule}-{counters[rule]}",
                dimension=dimension,
                severity=severity,
                issue_type=rule,
                message=message,
                excerpt=excerpt,
                line=line,
                why=why,
                suggestion=suggestion,
                need_regenerate=need_regenerate,
                source="deterministic",
                evidence=evidence,
                fixable=fixable,
            )
        )

    # ---- 1. 空文章 ----
    if not content.strip():
        add_issue(
            "empty_article",
            dimension="completeness",
            severity="critical",
            message="文章正文为空，无法进行质量评估",
            suggestion="先完成正文写作或粘贴内容后再评估",
            need_regenerate=True,
            fixable=False,
        )
        return _finalize_report(
            issues=issues,
            metrics=_empty_metrics(),
            base_scores={key: 0.0 for key in (d["key"] for d in DIMENSIONS)},
            checks_run=["empty_article"],
        )

    # ---- 2. 标题/章节结构 ----
    sections, malformed_headings = _extract_sections(lines, mask)
    heading_titles = [section["title"] for section in sections]
    empty_sections = [s for s in sections if s["chars"] == 0]
    thin_sections = [s for s in sections if 0 < s["chars"] < 60]
    for section in empty_sections:
        add_issue(
            "empty_section",
            dimension="structure_quality",
            severity="major",
            message=f"章节「{section['title']}」只有标题没有正文",
            excerpt=section["text"],
            line=section["line"],
            why="空章节会打断阅读节奏，也说明大纲未落地",
            suggestion="补充该章节正文，或删除该标题",
            need_regenerate=True,
        )
    for section in thin_sections[:5]:
        add_issue(
            "thin_section",
            dimension="completeness",
            severity="minor",
            message=f"章节「{section['title']}」正文仅 {section['chars']} 字，内容过短",
            excerpt=section["text"],
            line=section["line"],
            why="过短章节通常没有展开核心观点",
            suggestion="补充论据、案例或实现细节，或与其他章节合并",
        )
    for heading in malformed_headings[:5]:
        add_issue(
            "malformed_heading",
            dimension="readability",
            severity="minor",
            message="Markdown 标题缺少空格（应为 `## 标题`）",
            excerpt=heading["text"],
            line=heading["line"],
            why="部分 Markdown 渲染器无法识别缺少空格的标题",
            suggestion="在 # 与标题文字之间补一个空格",
            fixable=False,
        )

    title_counter = Counter(re.sub(r"[\s\W_]+", "", t.lower()) for t in heading_titles if t.strip())
    duplicate_titles = [t for t, count in title_counter.items() if count > 1]
    for dup in duplicate_titles:
        second = next(
            (s for s in sections if re.sub(r"[\s\W_]+", "", s["title"].lower()) == dup),
            None,
        )
        if second:
            add_issue(
                "duplicate_heading",
                dimension="structure_quality",
                severity="major",
                message=f"存在重复章节标题「{second['title']}」",
                excerpt=second["text"],
                line=second["line"],
                why="重复标题会让读者混淆章节层次",
                suggestion="合并重复章节或改写其中一个标题",
            )
    mechanical_headings = [
        s for s in sections if MECHANICAL_HEADING_RE.match(s["title"].strip())
    ]
    if len(mechanical_headings) >= 3:
        first_mech = mechanical_headings[0]
        add_issue(
            "mechanical_sections",
            dimension="originality",
            severity="minor",
            message=f"有 {len(mechanical_headings)} 个模板化章节标题（如 前言/总结/结语）",
            excerpt=first_mech["text"],
            line=first_mech["line"],
            why="机械套用固定章节名会让文章显得像模板",
            suggestion="按内容天然结构改写章节标题，突出每章具体价值",
        )

    heading_skips = 0
    previous_level = 0
    for section in sections:
        if previous_level and section["level"] > previous_level + 1:
            heading_skips += 1
            add_issue(
                "heading_level_skip",
                dimension="structure_quality",
                severity="minor",
                message=f"标题层级跳跃（从 {'#' * previous_level} 直接到 {'#' * section['level']}）",
                excerpt=section["text"],
                line=section["line"],
                why="层级跳跃会破坏文档目录与阅读层次",
                suggestion="补齐中间层级或调整为连续层级",
            )
        previous_level = section["level"]

    if sections and len(sections) < 3 and word_count > 600:
        add_issue(
            "few_sections",
            dimension="structure_quality",
            severity="major",
            message=f"正文 {word_count} 字但只有 {len(sections)} 个章节",
            excerpt=sections[0]["text"],
            line=sections[0]["line"],
            why="长文缺少章节划分会降低可扫读性",
            suggestion="按内容逻辑拆分为 3-8 个章节",
        )
    if len(sections) > 10:
        add_issue(
            "too_many_sections",
            dimension="structure_quality",
            severity="minor",
            message=f"章节数量过多（{len(sections)} 个），结构偏碎",
            excerpt=sections[10]["text"],
            line=sections[10]["line"],
            suggestion="合并相关性强的章节，控制在 4-8 个",
        )
    section_chars = [s["chars"] for s in sections if s["chars"] > 0]
    section_balance_cv = 0.0
    if len(section_chars) >= 3:
        mean = sum(section_chars) / len(section_chars)
        variance = sum((c - mean) ** 2 for c in section_chars) / len(section_chars)
        section_balance_cv = (variance**0.5) / mean if mean else 0.0
        if section_balance_cv > 0.85:
            longest = max(sections, key=lambda s: s["chars"])
            add_issue(
                "unbalanced_sections",
                dimension="structure_quality",
                severity="minor",
                message="各章节篇幅差异过大，结构失衡",
                excerpt=longest["text"],
                line=longest["line"],
                suggestion="调整章节篇幅，避免某章过长或过短",
            )

    # ---- 3. 占位符残留 ----
    placeholder_hits = []
    for idx, line in enumerate(lines):
        if mask[idx]:
            continue
        for match in _PLACEHOLDER_RE.finditer(line):
            placeholder_hits.append({
                "line": idx + 1,
                "text": line.strip()[:200],
                "token": match.group(0),
            })
            break
    for hit in placeholder_hits[:6]:
        add_issue(
            "placeholder_leftover",
            dimension="completeness",
            severity="major",
            message=f"检测到占位符/未完成标记「{hit['token']}」",
            excerpt=hit["text"],
            line=hit["line"],
            why="占位符残留说明内容未完成，不应发布",
            suggestion="补全该处内容或删除占位符",
            need_regenerate=True,
        )

    # ---- 4. Markdown 可解析性 ----
    if unclosed_fence:
        fence_line = next(
            (i + 1 for i, line in enumerate(lines) if line.strip().startswith("```")),
            1,
        )
        last_fence_idx = max(i for i, line in enumerate(lines) if line.strip().startswith("```"))
        add_issue(
            "unclosed_code_fence",
            dimension="readability",
            severity="critical",
            message="代码块围栏（```）未闭合，后续正文会被渲染为代码",
            excerpt=lines[last_fence_idx].strip()[:200],
            line=last_fence_idx + 1,
            why="未闭合代码块会导致页面排版错乱",
            suggestion="在代码块结束处补上 ``` 围栏",
            evidence={"first_fence_line": fence_line},
        )
    for idx, line in enumerate(lines):
        if mask[idx]:
            continue
        for match in _EMPTY_LINK_RE.finditer(line):
            add_issue(
                "empty_link",
                dimension="readability",
                severity="major",
                message="存在空链接（链接地址为空或仅为 #）",
                excerpt=match.group(0)[:200],
                line=idx + 1,
                why="空链接点击无效果，影响可信度",
                suggestion="补充真实链接或改为普通文字",
                fixable=False,
            )
        for match in _EMPTY_IMAGE_RE.finditer(line):
            add_issue(
                "empty_image_link",
                dimension="readability",
                severity="minor",
                message="存在空图片地址（![alt]()）",
                excerpt=match.group(0)[:200],
                line=idx + 1,
                suggestion="补充图片地址或删除该图片语法",
                fixable=False,
            )
        if not _EMPTY_LINK_RE.search(line) and _BROKEN_LINK_RE.search(line):
            add_issue(
                "broken_link",
                dimension="readability",
                severity="minor",
                message="Markdown 链接缺少右括号",
                excerpt=line.strip()[:200],
                line=idx + 1,
                suggestion="补全链接语法 `[文本](地址)`",
                fixable=False,
            )

    unbalanced_emphasis = 0
    unbalanced_inline_code = 0
    for idx, line in enumerate(lines):
        if mask[idx] or not line.strip():
            continue
        stripped = line.strip()
        if not stripped.startswith("|") and stripped.count("**") % 2 == 1:
            unbalanced_emphasis += 1
            if unbalanced_emphasis <= 2:
                add_issue(
                    "unbalanced_emphasis",
                    dimension="style_consistency",
                    severity="minor",
                    message="加粗标记 ** 未成对闭合",
                    excerpt=stripped[:200],
                    line=idx + 1,
                    suggestion="检查并补齐 ** 标记",
                    fixable=False,
                )
        if stripped.count("`") % 2 == 1:
            unbalanced_inline_code += 1
            if unbalanced_inline_code <= 2:
                add_issue(
                    "unbalanced_inline_code",
                    dimension="style_consistency",
                    severity="minor",
                    message="行内代码反引号 ` 未成对闭合",
                    excerpt=stripped[:200],
                    line=idx + 1,
                    suggestion="检查并补齐反引号",
                    fixable=False,
                )

    table_count = 0
    idx = 0
    malformed_tables = 0
    while idx < len(lines):
        if not mask[idx] and lines[idx].strip().startswith("|"):
            block = []
            start = idx
            while idx < len(lines) and not mask[idx] and lines[idx].strip().startswith("|"):
                block.append(lines[idx].strip())
                idx += 1
            table_count += 1
            if len(block) >= 2 and not _TABLE_SEP_RE.match(block[1]):
                malformed_tables += 1
                add_issue(
                    "malformed_table",
                    dimension="readability",
                    severity="minor",
                    message="Markdown 表格缺少表头分隔行（| --- | --- |）",
                    excerpt=block[0][:200],
                    line=start + 1,
                    suggestion="在表头下方补充分隔行",
                    fixable=False,
                )
            else:
                widths = {
                    len([cell for cell in row.strip("|").split("|")]) for row in block
                }
                if len(widths) > 1:
                    add_issue(
                        "table_column_mismatch",
                        dimension="style_consistency",
                        severity="minor",
                        message="表格各行列数不一致",
                        excerpt=block[0][:200],
                        line=start + 1,
                        suggestion="统一每行的列数",
                        fixable=False,
                    )
        else:
            idx += 1

    # ---- 5. 段落 / 重复 / 可读性 ----
    blocks = _extract_blocks(lines, mask)
    duplicate_paragraphs: list[dict] = []
    seen_paras: list[tuple[str, int]] = []
    total_para_chars = 0
    duplicate_chars = 0
    for block in blocks:
        text = block["text"]
        norm = _normalize_para(text)
        total_para_chars += len(norm)
        if len(norm) < 30:
            continue
        duplicate = False
        for prev_norm, prev_line in seen_paras:
            if norm == prev_norm or _similarity(norm, prev_norm) >= 0.85:
                duplicate_paragraphs.append({
                    "line": block["line"],
                    "text": text,
                    "first_line": prev_line,
                })
                duplicate_chars += len(norm)
                duplicate = True
                break
        if not duplicate:
            seen_paras.append((norm, block["line"]))
    for dup in duplicate_paragraphs[:5]:
        add_issue(
            "duplicate_paragraph",
            dimension="information_density",
            severity="major",
            message=f"段落与第 {dup['first_line']} 行内容重复",
            excerpt=_longest_common_excerpt(dup["text"], 120),
            line=dup["line"],
            why="重复段落浪费读者时间，降低信息密度",
            suggestion="删除重复段落或改写为补充信息",
            evidence={"first_line": dup["first_line"]},
        )

    sentences = _extract_sentences(blocks)
    sentence_norms: dict[str, dict] = {}
    duplicate_sentences: list[dict] = []
    for item in sentences:
        norm = _normalize_para(item["text"])
        if len(norm) < 18:
            continue
        if norm in sentence_norms:
            duplicate_sentences.append(item)
        else:
            sentence_norms[norm] = item
    for dup in duplicate_sentences[:3]:
        add_issue(
            "duplicate_sentence",
            dimension="information_density",
            severity="minor",
            message="存在重复句子",
            excerpt=dup["text"][:200],
            line=dup["line"],
            suggestion="删除重复句子或改写表达",
        )

    long_paragraphs = [b for b in blocks if len(re.sub(r"\s+", "", b["text"])) > 420]
    for para in long_paragraphs[:3]:
        add_issue(
            "long_paragraph",
            dimension="readability",
            severity="minor",
            message=f"段落过长（约 {len(re.sub(r'\\s+', '', para['text']))} 字），影响可读性",
            excerpt=_longest_common_excerpt(para["text"], 100),
            line=para["line"],
            suggestion="按语义拆分为多个短段落",
        )
    long_sentences = [
        s for s in sentences if len(re.sub(r"\s+", "", s["text"])) > 110
    ]
    for sentence in long_sentences[:3]:
        add_issue(
            "long_sentence",
            dimension="readability",
            severity="minor",
            message="单句过长（超过 110 字）",
            excerpt=sentence["text"][:200],
            line=sentence["line"],
            suggestion="拆分为多个短句，降低阅读负担",
        )

    # ---- 6. 套话/模板化表达（原创性/信息密度） ----
    filler_counter = Counter()
    for phrase in FILLER_PHRASES:
        count = non_code_text.count(phrase)
        if count:
            filler_counter[phrase] = count
    filler_count = sum(filler_counter.values())
    filler_per_1000 = round(filler_count / max(1, word_count) * 1000, 2)
    if filler_count >= 3:
        first_phrase = next(
            (p for p in FILLER_PHRASES if p in non_code_text),
            next(iter(filler_counter)),
        )
        pos = non_code_text.find(first_phrase)
        add_issue(
            "hollow_phrasing",
            dimension="originality",
            severity="minor",
            message=f"检测到 {filler_count} 处套话/模板化表达（如「{first_phrase}」）",
            excerpt=first_phrase,
            line=_line_of_offset(non_code_text, max(0, pos)),
            why="高频套话会削弱文章的个人判断与信息密度",
            suggestion="用具体事实、数据或判断替换空洞表达",
            evidence={"phrases": dict(filler_counter.most_common(5))},
        )
    mechanical_openings = sum(
        1 for block in blocks if re.match(r"^(首先|其次|最后|第一|第二|第三)", block["text"].strip())
    )
    if mechanical_openings >= 3:
        first_open = next(
            b for b in blocks if re.match(r"^(首先|其次|最后|第一|第二|第三)", b["text"].strip())
        )
        add_issue(
            "mechanical_sequence",
            dimension="originality",
            severity="minor",
            message=f"有 {mechanical_openings} 个段落使用「首先/其次/最后」式机械顺序词",
            excerpt=_longest_common_excerpt(first_open["text"], 100),
            line=first_open["line"],
            suggestion="改用内容本身的逻辑衔接，不必机械编号",
        )

    # ---- 7. 事实与来源 ----
    fact_list = [f for f in (facts or []) if isinstance(f, dict)]
    source_list = [s for s in (sources or []) if isinstance(s, dict)]
    has_context = bool(fact_list or source_list or (material_text or "").strip())
    coverage: dict | None = None
    if has_context:
        coverage = check_fact_coverage(
            content,
            fact_list,
            source_list,
            material_text=material_text or "",
            manual_title=manual_title or "",
        )
    numbers_count = len(_NUM_RE.findall(non_code_text))

    facts_verified = 0
    facts_partial = 0
    facts_unverified = 0
    facts_conflicted = 0
    facts_without_source = 0
    for fact in fact_list:
        status = str(fact.get("verification_status") or "UNVERIFIED")
        if status == "VERIFIED":
            facts_verified += 1
        elif status == "PARTIALLY_VERIFIED":
            facts_partial += 1
        elif status == "CONFLICTED":
            facts_conflicted += 1
        else:
            facts_unverified += 1
        has_source = bool(
            fact.get("source_title")
            or fact.get("source_url")
            or fact.get("source_file_path")
            or fact.get("source_excerpt")
        )
        fact_text = str(fact.get("fact_text") or fact.get("fact") or "")
        located_line = None
        if fact_text:
            probe = fact_text[:24]
            pos = content.find(probe)
            if pos >= 0:
                located_line = _line_of_offset(content, pos)
        if not has_source:
            facts_without_source += 1
            add_issue(
                "fact_without_source",
                dimension="factual_accuracy",
                severity="major",
                message="关键事实缺少来源证据（无出处/摘录/文件定位）",
                excerpt=fact_text[:200] or str(fact.get("source_excerpt") or "")[:200],
                line=located_line,
                why="无法追溯到来源的事实无法核实，存在编造风险",
                suggestion="补充来源链接、文件路径/行号或原文摘录，或删除该事实",
                need_regenerate=True,
                evidence={"fact_id": fact.get("fact_id"), "verification_status": status},
                fixable=False,
            )
        elif status in ("UNVERIFIED", "CONFLICTED"):
            conflict_note = ""
            conflicts = fact.get("conflicts") or []
            if conflicts:
                first_conflict = conflicts[0]
                conflict_note = (
                    f"（{first_conflict.get('source_title') or '其他来源'} 给出不同数据："
                    f"{first_conflict.get('value') or '—'}）"
                )
            add_issue(
                "fact_conflicted" if status == "CONFLICTED" else "fact_unverified",
                dimension="factual_accuracy",
                severity="major",
                message=(
                    f"事实未通过来源核验（{status}）{conflict_note}"
                ),
                excerpt=fact_text[:200] or str(fact.get("source_excerpt") or "")[:200],
                line=located_line,
                why="未核实或互相冲突的数据不能作为确定事实陈述",
                suggestion="核对来源后修正数据，或改写为「据称/尚未证实」等不确定性措辞",
                need_regenerate=status == "CONFLICTED",
                evidence={
                    "fact_id": fact.get("fact_id"),
                    "verification_status": status,
                    "verification_note": fact.get("verification_note") or "",
                },
            )

    unsupported_count = 0
    if coverage:
        for claim in (coverage.get("unsupported_claims") or [])[:8]:
            unsupported_count += 1
            add_issue(
                "unsupported_number",
                dimension="factual_accuracy",
                severity="major" if fact_list or source_list else "minor",
                message=f"数字断言缺少来源支持：{'、'.join(claim.get('numbers') or [])}",
                excerpt=claim.get("sentence") or "",
                line=claim.get("line"),
                why="来源或已核实事实中找不到这些数字，存在编造/误写风险",
                suggestion="补充来源依据，或改写为不确定性措辞/删除具体数字",
                need_regenerate=True,
                evidence={"numbers": claim.get("numbers") or []},
            )
        for claim in (coverage.get("uncertain_claims") or [])[:3]:
            add_issue(
                "uncertain_claim",
                dimension="factual_accuracy",
                severity="info",
                message="带不确定性措辞的断言，建议核对来源",
                excerpt=claim.get("sentence") or "",
                line=claim.get("line"),
                suggestion="如能找到来源可改为确定陈述，否则保留不确定性措辞",
                evidence={"numbers": claim.get("numbers") or []},
                fixable=False,
            )
    elif not fact_list and not source_list and numbers_count > 0:
        add_issue(
            "no_source_context",
            dimension="source_coverage",
            severity="minor",
            message="文章包含具体数值，但未关联事实清单或来源素材，无法核实",
            excerpt="",
            line=None,
            why="没有来源依据时，数值无法被验证",
            suggestion="为文章关联素材来源或重新生成事实清单后再评估",
            fixable=False,
        )

    # ---- 7b. Claim 证据链：事实/推断分离、前后冲突、未验证重要结论 ----
    claim_report = build_claim_report(
        content, [], fact_list, source_list, derived=True
    )
    for item in claim_report["unverified_claims"][:5]:
        add_issue(
            "claim_without_evidence",
            dimension="factual_accuracy",
            severity="major",
            message=f"重要结论缺少明确证据：{str(item.get('claim_text') or '')[:60]}",
            excerpt=str(item.get("claim_text") or "")[:120],
            why=item.get("reason") or "DIRECT_FACT/MEASURED_RESULT 必须有可定位证据，关键词命中不等于证明",
            suggestion="删除无依据结论、降低确定性，或明确标注为项目作者声称/AI 推断",
        )
    for item in claim_report["conflicts"][:5]:
        add_issue(
            f"claim_conflict_{item['kind']}",
            dimension="logical_coherence",
            severity="major",
            message=item["message"],
            excerpt=item.get("excerpt") or "",
            why="同一对象前后结论冲突会让读者无法判断项目真实能力",
            suggestion=item["suggestion"],
        )
    for item in claim_report["certainty_violations"][:3]:
        add_issue(
            "claim_certainty_violation",
            dimension="logical_coherence",
            severity="minor",
            message=f"推断/观点缺少不确定性措辞：{str(item.get('claim_text') or '')[:50]}",
            excerpt=str(item.get("claim_text") or "")[:120],
            suggestion="使用「从现有实现来看」「这可能意味着」「仍待验证」等措辞",
        )

    # ---- 8. 字数与目标 ----
    word_ratio = round(word_count / target_words, 3) if target_words > 0 else 0.0
    if target_words > 0:
        if word_ratio < 0.6:
            first_line = next((ln for ln in lines if ln.strip()), "")
            add_issue(
                "word_count_low",
                dimension="completeness",
                severity="major" if word_ratio < 0.4 else "minor",
                message=f"正文 {word_count} 字，明显低于目标 {target_words} 字（{word_ratio:.0%}）",
                excerpt=first_line.strip()[:120],
                line=1,
                why="字数不足通常意味着章节未展开或内容缺失",
                suggestion="按大纲补充论据、案例与实现细节",
                need_regenerate=word_ratio < 0.4,
            )
        elif word_ratio > 1.8:
            add_issue(
                "word_count_high",
                dimension="completeness",
                severity="minor",
                message=f"正文 {word_count} 字，明显超出目标 {target_words} 字（{word_ratio:.0%}）",
                excerpt="",
                line=None,
                suggestion="精简冗余段落，使篇幅贴近目标",
            )
    elif word_count < 200:
        add_issue(
            "thin_article",
            dimension="completeness",
            severity="major",
            message=f"正文仅 {word_count} 字，内容过于单薄",
            excerpt=content.strip()[:120],
            line=1,
            suggestion="补充核心观点与论据",
        )

    last_non_empty = next(
        (line for line in reversed(lines) if line.strip()), ""
    )
    missing_ending = bool(last_non_empty.strip().startswith("#"))
    if missing_ending:
        add_issue(
            "missing_ending",
            dimension="completeness",
            severity="minor",
            message="文章以标题结尾，缺少收束内容",
            excerpt=last_non_empty.strip()[:120],
            line=len(lines),
            suggestion="补充结尾段或删除多余标题",
        )

    # ---- 9. 指标与基础分 ----
    inline_codes = re.findall(r"`([^`\n]+)`", non_code_text)
    code_block_count = len([b for b in code_blocks_meta if not b.get("unclosed")])
    code_chars = sum(
        len(re.sub(r"\s+", "", "\n".join(lines[b["start_line"] : b["end_line"]])))
        for b in code_blocks_meta
        if not b.get("unclosed")
    )
    code_chars_ratio = round(code_chars / max(1, len(re.sub(r"\s+", "", content))), 3)
    link_count = len(re.findall(r"(?<!!)\[[^\]\n]+\]\([^)\n]+\)", non_code_text))
    image_count = len(re.findall(r"!\[[^\]\n]*\]\([^)\n]+\)", non_code_text))
    command_count = len(
        [line for line in lines if not mask[0] and line.strip().startswith("$ ")]
    )
    tech_heading_hits = sum(
        1 for s in sections if any(k in s["title"] for k in TECH_HEADING_KEYWORDS)
    )
    param_tokens = len(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}\s*[=:]", non_code_text))
    tech_term_hits = tech_heading_hits * 2 + param_tokens + command_count
    duplicate_ratio = round(duplicate_chars / max(1, total_para_chars), 3)
    paragraph_count = len(blocks)
    paragraph_lengths = [len(re.sub(r"\s+", "", b["text"])) for b in blocks]
    avg_paragraph_len = round(
        sum(paragraph_lengths) / len(paragraph_lengths), 1
    ) if paragraph_lengths else 0.0
    verified_ratio = round((facts_verified + facts_partial) / len(fact_list), 3) if fact_list else 0.0
    coverage_ratio = float(coverage.get("coverage_ratio") or 0.0) if coverage else 0.0
    repetition_report = detect_article_repetition(content)
    increment_report = build_section_increment_report(
        content, sections=None, brief=None, facts=fact_list, claims=claim_report["claims"]
    )
    editorial_quality = build_editorial_quality_review(
        content,
        facts=fact_list,
        claims=claim_report["claims"],
        target_words=target_words,
        title=title,
        article_type=article_type,
        platform=platform,
    )
    type_checks = (
        article_type_content_checks(content, article_type) if article_type else None
    )
    if type_checks:
        for warning in type_checks.get("warnings") or []:
            add_issue(
                "article_type_fit_gap",
                dimension="style_consistency",
                severity="minor",
                message=(
                    f"文章类型（{type_checks.get('label') or article_type}）：{warning}"
                ),
                why="正文缺少该文章类型的典型特征，可能与读者预期不符",
                suggestion="按文章类型的特征补齐对应内容（可参考类型审查清单）",
                fixable=False,
            )
    for item in increment_report["repeated_conclusions"][:5]:
        add_issue(
            "increment_repeated_conclusion",
            dimension="logical_coherence",
            severity="major",
            message=f"章节「{item['section']}」重复表达前文结论：{item['text'][:44]}",
            excerpt=item["text"][:120],
            why="同一结论被多个章节换一种说法重复解释，属于信息增量不足",
            suggestion="优先合并或删除重复段落，不要只替换同义词",
        )
    for item in increment_report["logic_jumps"][:3]:
        add_issue(
            "increment_logic_jump",
            dimension="factual_accuracy",
            severity="major",
            message=f"章节「{item['section']}」从技术常识直接跳到项目实测结论：{item['text'][:44]}",
            excerpt=item["text"][:120],
            why="通用技术常识与本项目实测结论混写，缺少本项目测量数据",
            suggestion="技术常识只能作背景解释；项目实测结论需可定位的测量数据支撑",
        )
    for item in increment_report["repeated_endings"][:3]:
        add_issue(
            "increment_repeated_ending",
            dimension="logical_coherence",
            severity="minor",
            message=f"章节结尾反复出现相似总结/过渡句：「{item['left'][:24]}」",
            excerpt=item["left"][:100],
            why="每章结尾套用同一种总结/过渡句会显得模板化",
            suggestion="删除多余过渡句，让章节靠信息增量衔接",
        )
    for item in increment_report["fixed_expression_overuse"][:3]:
        add_issue(
            "increment_fixed_expression",
            dimension="logical_coherence",
            severity="minor",
            message=f"固定表达「{item['expression']}」过度使用（{item['count']} 次）",
            excerpt="",
            why="「我的判断是」「这意味着」「真正的问题是」等固定表达反复出现会削弱观点密度",
            suggestion="用直接陈述替换固定表达，避免反复使用同一句式",
        )
    for item in increment_report["merge_delete"][:5]:
        add_issue(
            "increment_merge_delete",
            dimension="logical_coherence",
            severity="major",
            message=f"建议{'删除' if item['action'] == 'delete' else '合并'}章节「{item['title']}」：{item['reason']}",
            excerpt="",
            why="重复内容优先合并或删除，而不是替换同义词",
            suggestion="优先合并或删除冗余章节",
        )

    metrics = {
        "word_count": word_count,
        "char_count": len(content),
        "target_words": target_words,
        "word_ratio": word_ratio,
        "paragraph_count": paragraph_count,
        "avg_paragraph_length": avg_paragraph_len,
        "sentence_count": len(sentences),
        "section_count": len(sections),
        "heading_count": len(sections) + len(malformed_headings),
        "code_block_count": code_block_count,
        "code_chars_ratio": code_chars_ratio,
        "inline_code_count": len(inline_codes),
        "table_count": table_count,
        "link_count": link_count,
        "image_count": image_count,
        "command_count": command_count,
        "numbers_count": numbers_count,
        "duplicate_paragraphs": len(duplicate_paragraphs),
        "duplicate_ratio": duplicate_ratio,
        "duplicate_sentences": len(duplicate_sentences),
        "filler_count": filler_count,
        "filler_per_1000": filler_per_1000,
        "placeholder_count": len(placeholder_hits),
        "empty_sections": len(empty_sections),
        "thin_sections": len(thin_sections),
        "long_paragraphs": len(long_paragraphs),
        "long_sentences": len(long_sentences),
        "heading_skips": heading_skips,
        "mechanical_headings": len(mechanical_headings),
        "malformed_tables": malformed_tables,
        "section_balance_cv": round(section_balance_cv, 3),
        "facts_total": len(fact_list),
        "facts_verified": facts_verified,
        "facts_partially_verified": facts_partial,
        "facts_unverified": facts_unverified,
        "facts_conflicted": facts_conflicted,
        "facts_without_source": facts_without_source,
        "facts_referenced": coverage.get("facts_referenced", 0) if coverage else 0,
        "coverage_ratio": coverage_ratio,
        "unsupported_claims": unsupported_count,
        "claims_total": claim_report["claims_total"],
        "claim_evidence_coverage": claim_report["evidence_coverage_ratio"],
        "claim_unverified_count": len(claim_report["unverified_claims"]),
        "claim_conflicts_count": len(claim_report["conflicts"]),
        "claim_summary": claim_report["summary"],
        "repetition_issues_count": len(repetition_report["issues"]),
        "repetition_section_topic_duplicates": repetition_report["metrics"]["section_topic_duplicates"],
        "repetition_semantic_duplicates": repetition_report["metrics"]["semantic_duplicates"],
        "repetition_repeated_conclusions": repetition_report["metrics"]["repeated_conclusions"],
        "repetition_low_increment_paragraphs": repetition_report["metrics"]["low_increment_paragraphs"],
        "repetition_title_pattern_repeats": repetition_report["metrics"]["title_pattern_repeats"],
        "increment_repeated_conclusions": increment_report["metrics"]["repeated_conclusions"],
        "increment_repeated_facts": increment_report["metrics"]["repeated_facts"],
        "increment_missing_evidence_conclusions": increment_report["metrics"]["missing_evidence_conclusions"],
        "increment_logic_jumps": increment_report["metrics"]["logic_jumps"],
        "increment_repeated_endings": increment_report["metrics"]["repeated_endings"],
        "increment_fixed_expression_overuse": increment_report["metrics"]["fixed_expression_overuse"],
        "increment_merge_delete": increment_report["metrics"]["merge_delete"],
        "increment_total_new_facts": increment_report["metrics"]["total_new_facts"],
        "increment_total_new_evidence": increment_report["metrics"]["total_new_evidence"],
        "increment_total_new_analysis": increment_report["metrics"]["total_new_analysis"],
        "editorial_chapter_repetition_degree": editorial_quality["chapter_repetition_degree"],
        "editorial_information_increment_score": editorial_quality["information_increment_score"],
        "editorial_argumentation_score": editorial_quality["argumentation"]["score"],
        "editorial_template_score": editorial_quality["ai_template_expressions"]["score"],
        "editorial_completeness_ok": editorial_quality["completeness"]["ok"],
        "editorial_must_fix_count": len(editorial_quality["must_fix_paragraphs"]),
        "editorial_project_applicable": bool(
            (editorial_quality.get("project_editorial") or {}).get("applicable")
        ),
        "editorial_project_score": (
            (editorial_quality.get("project_editorial") or {}).get("score")
            if (editorial_quality.get("project_editorial") or {}).get("applicable")
            else None
        ),
        "editorial_project_issue_count": len(
            (editorial_quality.get("project_editorial") or {}).get("issues") or []
        ),
        "article_type_fit_warnings": len((type_checks or {}).get("warnings") or []),
        "sources_count": len(source_list),
        "tech_term_hits": tech_term_hits,
        "style_rules_provided": bool((style_rules or "").strip()),
        "has_context": has_context,
    }

    # 基础分：先由正向指标计算，再按问题严重度扣分（避免同一问题重复重罚）
    if not has_context:
        base_factual = 62.0 if numbers_count else 78.0
    else:
        base_factual = 96.0
        base_factual -= unsupported_count * 12
        base_factual -= facts_unverified * 8
        base_factual -= facts_conflicted * 10
        base_factual -= facts_without_source * 8
    base_source = (
        38 + coverage_ratio * 42 + verified_ratio * 15 + min(5, len(source_list) * 2.5)
        if fact_list
        else (60.0 if source_list else 35.0)
    )
    base_technical = (
        34
        + min(18, code_block_count * 9)
        + min(10, len(inline_codes) * 2)
        + min(8, table_count * 4)
        + min(12, tech_term_hits * 2)
        + min(8, int(code_chars_ratio * 100))
        + (6 if len(sections) >= 4 else 0)
    )
    base_density = 94 - duplicate_ratio * 60 - min(35, filler_per_1000 * 12) - min(15, len(duplicate_sentences) * 6)
    base_readability = (
        90
        - min(30, len(long_paragraphs) * 8)
        - min(20, len(long_sentences) * 5)
        - (8 if not sections else 0)
    )
    base_coherence = (
        90
        - heading_skips * 8
        - (25 if len(sections) < 2 and word_count > 300 else 0)
        - (15 if duplicate_titles else 0)
        - min(15, len(empty_sections) * 8)
    )
    base_originality = (
        92
        - duplicate_ratio * 55
        - min(20, len(duplicate_sentences) * 8)
        - min(25, filler_per_1000 * 15)
        - min(15, mechanical_openings * 4)
    )
    formatting_issue_count = (
        len(malformed_headings) + unbalanced_emphasis + unbalanced_inline_code + malformed_tables
    )
    base_style = 92 - min(20, formatting_issue_count * 5) - (6 if not sections else 0) - heading_skips * 4
    base_structure = (
        90
        - (18 if len(sections) < 3 and word_count > 500 else 0)
        - (12 if len(sections) > 10 else 0)
        - (10 if section_balance_cv > 0.85 and len(sections) >= 3 else 0)
        - heading_skips * 6
    )
    drift_penalty = 0.0
    if target_words > 0:
        if word_ratio < 0.6:
            drift_penalty = min(40.0, (0.6 - word_ratio) * 90)
        elif word_ratio > 1.8:
            drift_penalty = min(25.0, (word_ratio - 1.8) * 15)
    base_completeness = (
        92
        - drift_penalty
        - (18 if word_count < 200 else 0)
        - (4 if missing_ending else 0)
    )
    base_scores = {
        "factual_accuracy": base_factual,
        "source_coverage": base_source,
        "technical_depth": base_technical,
        "information_density": base_density,
        "readability": base_readability,
        "logical_coherence": base_coherence,
        "originality": base_originality,
        "style_consistency": base_style,
        "structure_quality": base_structure,
        "completeness": base_completeness,
    }
    # 最终确定性审计（不改变十个维度评分，只作为独立审计与 8 项分项报告输出）：
    # 内部 fact ID、标题层级、错误转义、表格、admonition、参考来源、行号范围。
    final_audit = run_final_audit(
        content,
        facts=fact_list,
        sources=source_list,
        platform=platform,
        article_type=article_type,
    )
    from mediaflow.publishers.markdown_validation import analyze_markdown

    markdown_analysis = analyze_markdown(content)
    style_checks: dict[str, Any] = {}
    if effective_style:
        style_checks = style_compliance_checks(
            content, effective_style, article_type=article_type
        )
    checks_run = sorted({issue["issue_type"] for issue in issues})
    report = _finalize_report(
        issues=issues[:max_issues],
        metrics=metrics,
        base_scores=base_scores,
        checks_run=checks_run,
    )
    # 独立编辑质量报告与事实/来源维度分开呈现，不把事实审查等同于文章质量审查
    report["editorial_quality"] = editorial_quality
    report["final_audit"] = {
        "ok": final_audit["ok"],
        "summary": final_audit["summary"],
        "counts": final_audit["counts"],
        "checks": {
            key: {"ok": value.get("ok"), "issue_count": value.get("issue_count")}
            for key, value in final_audit["checks"].items()
        },
        "issues": final_audit["issues"],
    }
    quality_sections = build_quality_report_sections(
        content,
        audit=final_audit,
        claims=claim_report,
        fact_coverage=coverage or {},
        editorial_quality=editorial_quality,
        style_checks=style_checks,
        markdown_analysis=markdown_analysis,
        image_report=markdown_analysis.get("image_report"),
        article_type=article_type,
        platform=platform,
    )
    report["quality_sections"] = quality_sections
    report["quality_summary"] = summarize_quality_sections(quality_sections)
    return report


def _empty_metrics() -> dict:
    return {
        "word_count": 0,
        "char_count": 0,
        "target_words": 0,
        "word_ratio": 0.0,
        "paragraph_count": 0,
        "avg_paragraph_length": 0.0,
        "sentence_count": 0,
        "section_count": 0,
        "heading_count": 0,
        "code_block_count": 0,
        "code_chars_ratio": 0.0,
        "inline_code_count": 0,
        "table_count": 0,
        "link_count": 0,
        "image_count": 0,
        "command_count": 0,
        "numbers_count": 0,
        "duplicate_paragraphs": 0,
        "duplicate_ratio": 0.0,
        "duplicate_sentences": 0,
        "filler_count": 0,
        "filler_per_1000": 0.0,
        "placeholder_count": 0,
        "empty_sections": 0,
        "thin_sections": 0,
        "long_paragraphs": 0,
        "long_sentences": 0,
        "heading_skips": 0,
        "mechanical_headings": 0,
        "malformed_tables": 0,
        "section_balance_cv": 0.0,
        "facts_total": 0,
        "facts_verified": 0,
        "facts_partially_verified": 0,
        "facts_unverified": 0,
        "facts_conflicted": 0,
        "facts_without_source": 0,
        "facts_referenced": 0,
        "coverage_ratio": 0.0,
        "unsupported_claims": 0,
        "claims_total": 0,
        "claim_evidence_coverage": 1.0,
        "claim_unverified_count": 0,
        "claim_conflicts_count": 0,
        "claim_summary": "",
        "repetition_issues_count": 0,
        "repetition_section_topic_duplicates": 0,
        "repetition_semantic_duplicates": 0,
        "repetition_repeated_conclusions": 0,
        "repetition_low_increment_paragraphs": 0,
        "repetition_title_pattern_repeats": 0,
        "editorial_chapter_repetition_degree": 0.0,
        "editorial_information_increment_score": 0.0,
        "editorial_argumentation_score": 0.0,
        "editorial_template_score": 0.0,
        "editorial_completeness_ok": False,
        "editorial_must_fix_count": 0,
        "sources_count": 0,
        "tech_term_hits": 0,
        "style_rules_provided": False,
        "has_context": False,
    }


def _finalize_report(
    *,
    issues: list[dict],
    metrics: dict,
    base_scores: dict[str, float],
    checks_run: list[str],
) -> dict[str, Any]:
    """把问题按维度归集并扣分，生成完整报告骨架。"""
    issues_by_dimension: dict[str, list[dict]] = {d["key"]: [] for d in DIMENSIONS}
    deduction_by_dimension: dict[str, float] = {d["key"]: 0.0 for d in DIMENSIONS}
    for issue in issues:
        dim = issue["dimension"]
        if dim not in issues_by_dimension:
            dim = "readability"
        issues_by_dimension[dim].append(issue)
        deduction_by_dimension[dim] += SEVERITY_DEDUCTION.get(issue["severity"], 4)

    dimensions: dict[str, dict] = {}
    for item in DIMENSIONS:
        key = item["key"]
        score = max(0.0, min(100.0, float(base_scores.get(key, 0)) - deduction_by_dimension[key]))
        dim_issues = issues_by_dimension[key]
        suggestions: list[str] = []
        for issue in dim_issues:
            if issue.get("suggestion") and issue["suggestion"] not in suggestions:
                suggestions.append(issue["suggestion"])
        evidence = _dimension_evidence(key, metrics, dim_issues)
        dimensions[key] = {
            "dimension": key,
            "label": item["label"],
            "weight": item["weight"],
            "score": round(score, 1),
            "issues": dim_issues,
            "issue_count": len(dim_issues),
            "evidence": evidence,
            "suggestions": suggestions[:5],
        }

    overall, grade = compute_overall(dimensions)
    ordered_issues = sorted(
        issues,
        key=lambda i: (SEVERITIES.index(i["severity"]) if i["severity"] in SEVERITIES else 9, i["dimension"]),
    )
    return {
        "overall_score": overall,
        "grade": grade,
        "dimensions": dimensions,
        "issues": ordered_issues,
        "severity_counts": severity_counts(ordered_issues),
        "metrics": metrics,
        "deterministic": {
            "checks_run": checks_run,
            "issue_count": len(issues),
            "metrics": metrics,
        },
        "ai_review": {"available": False, "skipped": True},
        "disclaimer": DISCLAIMER,
    }


def _dimension_evidence(key: str, metrics: dict, issues: list[dict]) -> list[str]:
    evidence: list[str] = []
    if key == "factual_accuracy":
        if metrics.get("has_context"):
            evidence.append(
                f"事实清单 {metrics.get('facts_total', 0)} 条，已验证 {metrics.get('facts_verified', 0)} 条，"
                f"部分验证 {metrics.get('facts_partially_verified', 0)} 条，"
                f"未验证 {metrics.get('facts_unverified', 0)} 条，冲突 {metrics.get('facts_conflicted', 0)} 条"
            )
            evidence.append(f"无来源数字断言 {metrics.get('unsupported_claims', 0)} 处")
            evidence.append(
                f"Claim 证据覆盖 {metrics.get('claim_evidence_coverage', 1.0)}，"
                f"未验证重要结论 {metrics.get('claim_unverified_count', 0)} 条"
            )
        else:
            evidence.append("未提供事实清单/来源素材，无法核验数值")
    elif key == "source_coverage":
        evidence.append(
            f"来源 {metrics.get('sources_count', 0)} 个，事实引用覆盖率 "
            f"{round(float(metrics.get('coverage_ratio', 0)) * 100)}%"
        )
    elif key == "technical_depth":
        evidence.append(
            f"代码块 {metrics.get('code_block_count', 0)} 个，行内代码 {metrics.get('inline_code_count', 0)} 处，"
            f"表格 {metrics.get('table_count', 0)} 个，技术参数/命令 {metrics.get('tech_term_hits', 0)} 处"
        )
    elif key == "information_density":
        evidence.append(
            f"段落 {metrics.get('paragraph_count', 0)} 个，重复段落 {metrics.get('duplicate_paragraphs', 0)} 个，"
            f"重复句子 {metrics.get('duplicate_sentences', 0)} 句，套话 {metrics.get('filler_count', 0)} 处"
        )
        evidence.append(
            f"重复检测：同一结论重复 {metrics.get('repetition_repeated_conclusions', 0)} 处，"
            f"语义重复 {metrics.get('repetition_semantic_duplicates', 0)} 处，"
            f"无信息增量段落 {metrics.get('repetition_low_increment_paragraphs', 0)} 个"
        )
    elif key == "readability":
        evidence.append(
            f"平均段落 {metrics.get('avg_paragraph_length', 0)} 字，过长段落 "
            f"{metrics.get('long_paragraphs', 0)} 个，过长句子 {metrics.get('long_sentences', 0)} 句"
        )
    elif key == "logical_coherence":
        evidence.append(
            f"章节 {metrics.get('section_count', 0)} 个，空章节 {metrics.get('empty_sections', 0)} 个，"
            f"标题层级跳跃 {metrics.get('heading_skips', 0)} 处"
        )
    elif key == "originality":
        evidence.append(
            f"重复内容占比 {round(float(metrics.get('duplicate_ratio', 0)) * 100)}%，"
            f"套话密度 {metrics.get('filler_per_1000', 0)} 处/千字，"
            f"模板化标题 {metrics.get('mechanical_headings', 0)} 个"
        )
        evidence.append(
            f"章节主题重复 {metrics.get('repetition_section_topic_duplicates', 0)} 对，"
            f"标题句式重复 {metrics.get('repetition_title_pattern_repeats', 0)} 组"
        )
    elif key == "style_consistency":
        format_issue_count = len(
            [
                i
                for i in issues
                if i["issue_type"]
                in (
                    "unbalanced_emphasis",
                    "unbalanced_inline_code",
                    "malformed_heading",
                    "table_column_mismatch",
                )
            ]
        )
        evidence.append(
            f"标题 {metrics.get('heading_count', 0)} 个，代码块 {metrics.get('code_block_count', 0)} 个，"
            f"格式问题 {format_issue_count} 处"
        )
    elif key == "structure_quality":
        evidence.append(
            f"章节 {metrics.get('section_count', 0)} 个，章节长度变异系数 {metrics.get('section_balance_cv', 0)}，"
            f"空章节 {metrics.get('empty_sections', 0)} 个"
        )
    elif key == "completeness":
        evidence.append(
            f"正文 {metrics.get('word_count', 0)} 字"
            + (f" / 目标 {metrics.get('target_words')} 字" if metrics.get("target_words") else "")
            + f"，占位符 {metrics.get('placeholder_count', 0)} 处，过短章节 {metrics.get('thin_sections', 0)} 个"
        )
    if not evidence and issues:
        evidence.append(f"检出 {len(issues)} 个问题")
    return evidence
