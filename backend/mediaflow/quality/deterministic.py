"""Article Quality Engine 确定性规则：只做正则/AST/Markdown 解析能判断的检查。

模型只负责阅读体验、逻辑连贯、表达风格、观点质量与内容重复；本模块不调用模型。
"""

from __future__ import annotations

import re

from mediaflow.evidence.models import EvidenceItem, EvidenceStore, EvidenceType
from mediaflow.generation.schemas import (
    FactualQualityReport,
    QualityIssue,
    StructuralQualityReport,
)
from mediaflow.generation.text import count_words, evidence_corpus
from mediaflow.publishers.markdown_validation import (
    validate_markdown_references,
    validate_markdown_structure,
)

_NUMBER_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*"
    r"((?:ms|MS|s|S|MB|GB|KB|kb)(?![A-Za-z])|%|％|倍|毫秒|秒|万|亿|个文件|行|核|线程|种语言|种|次|个)"
)
_INTERNAL_ID_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:fact|evidence|ev|src)[-_]\d+(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_MEASURED_RE = re.compile(
    r"(实测|亲测|我测|我们测|测试证明|测试显示|实测数据|性能测试|跑分|benchmark)",
    re.IGNORECASE,
)
_OFFICIAL_QUALIFIER_RE = re.compile(
    r"(项目方|官方|README|readme|文档|release|宣称|声称|公布|介绍|自述|未验证|待验证)"
)
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_DIRECTIVE_OPEN_RE = re.compile(r"^ {0,3}:::\s*([A-Za-z][\w-]*)?\s*(.*)$")
_DIRECTIVE_CLOSE_RE = re.compile(r"^ {0,3}:::\s*$")
_IMAGE_ONLY_RE = re.compile(r"^\s*!\[[^\]]*\]\([^)]+\)\s*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+")


def _issue(
    category: str,
    code: str,
    severity: str,
    message: str,
    *,
    location: str = "",
    fix_suggestion: str = "",
    excerpt: str = "",
) -> QualityIssue:
    return QualityIssue(
        category=category,
        code=code,
        severity=severity,
        location=location,
        message=message,
        fix_suggestion=fix_suggestion,
        excerpt=excerpt[:240],
    )


def _strip_code_blocks(content: str) -> str:
    return re.sub(r"```[\s\S]*?```", "", content or "")


def _unit_variants(unit: str) -> tuple[str, ...]:
    raw = unit.strip()
    low = raw.lower()
    if raw in ("%", "％") or low == "%":
        return ("%", "％")
    if low == "s":
        return ("s", "秒", "sec", "second", "seconds")
    if low == "ms":
        return ("ms", "毫秒")
    if low in ("mb", "gb", "kb"):
        return (low, low.upper(), "兆" if low == "mb" else low)
    if raw == "倍":
        return ("倍", "x", "×")
    return (raw,)


def _number_re(number: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\d.]){re.escape(number)}(?![\d.])")


def _number_unit_supported(number: str, unit: str, corpus: str) -> tuple[bool, bool]:
    """返回 (数字存在, 数字+单位匹配)。"""
    if not corpus:
        return False, False
    if _number_re(number).search(corpus) is None:
        return False, False
    variants = _unit_variants(unit)
    unit_part = "|".join(re.escape(item) for item in variants)
    pattern = re.compile(
        rf"(?<![\d.]){re.escape(number)}\s*(?:{unit_part})(?![A-Za-z])",
        re.IGNORECASE,
    )
    return True, pattern.search(corpus) is not None



def _measured_claim(sentence: str) -> bool:
    """判断句子是否把官方材料写成独立实测；排除“尚未经过独立实测”和“项目方 Benchmark 公布”。"""
    for match in _MEASURED_RE.finditer(sentence):
        context = sentence[max(0, match.start() - 18) : min(len(sentence), match.end() + 8)]
        if re.search(
            r"(项目方|官方|README|readme).{0,24}(benchmark|基准|测试|公布|声称)",
            context,
            re.IGNORECASE,
        ):
            continue
        if re.search(
            r"(尚未|未经|未经过|没有经过|并未|并非|不是|未做|未进行).{0,10}"
            r"(实测|亲测|测试|跑分|benchmark)",
            context,
            re.IGNORECASE,
        ):
            continue
        return True
    return False

def _sentence_spans(text: str) -> list[tuple[int, str]]:
    """按句子切分并保留 1-based 行号。"""
    rows: list[tuple[int, str]] = []
    for line_no, line in enumerate((text or "").splitlines(), start=1):
        for part in re.split(r"(?<=[。！？!?；;])", line):
            clean = part.strip()
            if clean:
                rows.append((line_no, clean))
    return rows


def _evidence_has_type(store: EvidenceStore, types: set[str]) -> bool:
    return any(item.evidence_type.value in types for item in store.items)


def _item_numbers(item: EvidenceItem) -> set[str]:
    return {
        match.group(1)
        for match in _NUMBER_UNIT_RE.finditer(f"{item.content}\n{item.claim}")
    }


def check_factual_rules(
    content: str,
    store: EvidenceStore,
    *,
    fact_ledger: list | None = None,
) -> FactualQualityReport:
    """确定性事实质量检查：数字、单位、官方声明口径、内部 ID 泄漏。"""
    _ = fact_ledger
    text = content or ""
    issues: list[QualityIssue] = []
    corpus = evidence_corpus(store) if store.items else ""
    numbers_checked = 0

    if not store.items:
        issues.append(
            _issue(
                "factual",
                "no_evidence",
                "blocker",
                "没有可引用证据，无法验证文章中的事实陈述",
                location="全文",
                fix_suggestion="补充可追溯证据后重新生成或人工核验",
            )
        )
    else:
        body = _strip_code_blocks(text)
        # 内部 ID 泄漏：文章正文绝不能出现 fact-001 / ev-0001 等内部引用
        for match in _INTERNAL_ID_RE.finditer(text):
            line_no = text[: match.start()].count("\n") + 1
            snippet = text[max(0, match.start() - 20) : match.end() + 20].replace("\n", " ")
            issues.append(
                _issue(
                    "factual",
                    "internal_id_leak",
                    "blocker",
                    f"正文出现内部 ID「{match.group(0)}」，读者不应看到事实/证据编号",
                    location=f"第 {line_no} 行",
                    fix_suggestion="删除内部 fact ID/evidence ID，保留面向读者的来源说明",
                    excerpt=snippet,
                )
            )

        seen_numbers: set[tuple[str, str]] = set()
        for match in _NUMBER_UNIT_RE.finditer(body):
            number, unit = match.group(1), match.group(2)
            key = (number, unit.lower())
            if key in seen_numbers:
                continue
            seen_numbers.add(key)
            numbers_checked += 1
            exists, unit_ok = _number_unit_supported(number, unit, corpus)
            if not exists:
                issues.append(
                    _issue(
                        "factual",
                        "unverified_number",
                        "blocker",
                        f"数字「{match.group(0).strip()}」未在证据中出现，属于错误或编造数字",
                        location="正文",
                        fix_suggestion="删除该数字，或补充对应证据并核对单位/口径",
                        excerpt=match.group(0).strip(),
                    )
                )
            elif not unit_ok:
                issues.append(
                    _issue(
                        "factual",
                        "number_unit_mismatch",
                        "blocker",
                        f"数字「{match.group(0).strip()}」与证据中的数字/单位不匹配",
                        location="正文",
                        fix_suggestion="按证据统一数字与单位；不要混用秒/毫秒、MB/GB 或倍/%",
                        excerpt=match.group(0).strip(),
                    )
                )

        # 官方声明写成独立实测：没有 test/benchmark 证据时，文章不能声称“实测/亲测/测试证明”
        has_test_evidence = _evidence_has_type(
            store, {"test_evidence", "benchmark_evidence"}
        )
        official_items = [
            item
            for item in store.items
            if item.evidence_type == EvidenceType.OFFICIAL_CLAIM
            or (item.evidence_type == EvidenceType.EXTERNAL_EVIDENCE and item.verification_status.value != "verified")
        ]
        for line_no, sentence in _sentence_spans(body):
            if not _measured_claim(sentence):
                continue
            measured_bad = not has_test_evidence
            if not measured_bad and official_items:
                # 有测试证据时，仍禁止把只存在于官方声明里的数字写成“实测”
                measured_bad = any(
                    number
                    and _number_unit_supported(number, unit, corpus)[1]
                    and not _number_unit_supported(
                        number,
                        unit,
                        "\n".join(
                            f"{item.claim}\n{item.content}"
                            for item in store.items
                            if item.evidence_type.value
                            in {"test_evidence", "benchmark_evidence", "source_implementation"}
                        ),
                    )[1]
                    for number, unit in (
                        (m.group(1), m.group(2)) for m in _NUMBER_UNIT_RE.finditer(sentence)
                    )
                )
            if measured_bad:
                issues.append(
                    _issue(
                        "factual",
                        "official_claim_as_measured",
                        "blocker",
                        "证据只有官方声明/用户素材，没有测试或基准证据，不能写成“实测/测试证明”",
                        location=f"第 {line_no} 行",
                        fix_suggestion="改为「项目方公布/官方声称」，并说明尚未独立验证；或补充测试证据",
                        excerpt=sentence[:180],
                    )
                )

        # 官方声明的数字至少出现一次来源交代；只是提醒，不阻断项目推荐文章
        if official_items and corpus:
            official_numbers = set()
            for item in official_items:
                official_numbers.update(_item_numbers(item))
            article_numbers = {
                match.group(1) for match in _NUMBER_UNIT_RE.finditer(body)
            }
            if official_numbers & article_numbers and not _OFFICIAL_QUALIFIER_RE.search(text):
                issues.append(
                    _issue(
                        "factual",
                        "official_claim_unattributed",
                        "warning",
                        "文章引用了项目方/官方声明中的数字，但没有在段落或数据说明中交代来源口径",
                        location="全文",
                        fix_suggestion="在首次引用处或数据说明中统一写「据项目方公布/官方 README 介绍」",
                    )
                )

    deduped = _dedupe_issues(issues)
    passed = not any(item.severity == "blocker" for item in deduped)
    return FactualQualityReport(
        issues=deduped,
        passed=passed,
        numbers_checked=numbers_checked,
        deterministic_checks=numbers_checked + len(deduped),
    )


def _dedupe_issues(issues: list[QualityIssue]) -> list[QualityIssue]:
    result: list[QualityIssue] = []
    seen: set[tuple[str, str, str]] = set()
    for item in issues:
        key = (item.category, item.code, item.location + "|" + item.message)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _map_structure_issue(code: str, severity: str, message: str, line_no: int) -> QualityIssue:
    category = "structural"
    location = f"第 {line_no} 行" if line_no else "全文"
    if code in {"unclosed_code_fence"}:
        return _issue(
            category,
            "unclosed_code_block",
            "blocker",
            message,
            location=location,
            fix_suggestion="补齐代码块结束围栏 ```；不要把未闭合块发布到平台",
        )
    if code in {"unclosed_directive"}:
        return _issue(
            category,
            "unclosed_extension_block",
            "blocker",
            message,
            location=location,
            fix_suggestion="补齐扩展块结束行 :::；无法确认时改为普通段落",
        )
    if code in {"unclosed_math_block"}:
        return _issue(
            category,
            "unclosed_math_block",
            "blocker",
            message,
            location=location,
            fix_suggestion="补齐数学公式块结束标记；不要发布渲染不完整的公式",
        )
    if code in {"table_column_mismatch", "broken_table"}:
        return _issue(
            category,
            "broken_table",
            "blocker",
            message,
            location=location,
            fix_suggestion="修复表格：表头、分隔行、每行列数必须一致且首尾有 |",
        )
    if code in {
        "malformed_image",
        "malformed_link",
        "empty_heading",
        "empty_article",
    }:
        return _issue(
            category,
            "malformed_markdown",
            "blocker",
            message,
            location=location,
            fix_suggestion="修复 Markdown 语法，确保标题、图片、链接可被正常渲染",
        )
    if code in {
        "heading_level_jump",
        "heading_h1",
        "heading_missing_space",
        "duplicate_heading",
    }:
        return _issue(
            category,
            "heading_hierarchy",
            "warning",
            message,
            location=location,
            fix_suggestion="按 H2 → H3 组织标题，正文不要使用 H1，标题不要重复",
        )
    if code in {"duplicate_reference", "reference_empty", "reference_format"}:
        return _issue(
            category,
            "citation_format",
            "blocker" if severity == "error" else "warning",
            message,
            location=location,
            fix_suggestion="参考来源使用 `- 标题（来源 URL）` 格式，正文引用与条目一一对应",
        )
    if code in {"opening_image", "ending_heading", "ending_hr", "ending_incomplete", "opening_hr"}:
        if code == "opening_image":
            return _issue(
                category,
                "image_position",
                "warning",
                message,
                location=location,
                fix_suggestion="图片放在相关段落后方，开头先给标题或引导段落",
            )
        return _issue(
            category,
            "ending_quality",
            "warning",
            message,
            location=location,
            fix_suggestion="补一个完整结尾，给出清晰价值判断或下一步行动",
        )
    if code in {"unsupported_directive", "stray_directive_close"}:
        return _issue(
            category,
            "unsupported_directive",
            "warning",
            message,
            location=location,
            fix_suggestion="只使用白名单扩展块 callout/opinion/info/warning/takeaway，且确保成对闭合",
        )
    return _issue(
        category,
        code or "structurally_invalid",
        "blocker" if severity == "error" else "warning",
        message,
        location=location,
        fix_suggestion="按 Markdown 结构规范修复后再发布",
    )


def _scan_directives(text: str) -> list[tuple[str, int]]:
    issues: list[tuple[str, int]] = []
    stack: list[tuple[str, int]] = []
    in_fence = False
    fence_char = ""
    for line_no, line in enumerate((text or "").splitlines(), start=1):
        fence = re.match(r"^\s*(```+|~~~+)", line)
        if fence:
            char = fence.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = char
            elif char == fence_char:
                in_fence = False
            continue
        if in_fence:
            continue
        if _DIRECTIVE_CLOSE_RE.match(line):
            if stack:
                stack.pop()
            else:
                issues.append(("stray", line_no))
            continue
        match = _DIRECTIVE_OPEN_RE.match(line)
        if match:
            name = (match.group(1) or "").strip().lower()
            if name:
                stack.append((name, line_no))
    for _, line_no in stack:
        issues.append(("unclosed", line_no))
    return issues


def _table_blocks(text: str) -> list[tuple[int, list[str]]]:
    blocks: list[tuple[int, list[str]]] = []
    current: list[str] = []
    start_line = 0
    in_fence = False
    for line_no, line in enumerate((text or "").splitlines(), start=1):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            if current:
                blocks.append((start_line, current))
                current = []
            continue
        if in_fence:
            continue
        stripped = line.strip()
        if stripped.startswith("|"):
            if not current:
                start_line = line_no
            current.append(stripped)
        elif current:
            blocks.append((start_line, current))
            current = []
    if current:
        blocks.append((start_line, current))
    return blocks


def _is_separator(row: str) -> bool:
    cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell or "") for cell in cells)


def analyze_structure_quality(
    content: str,
    *,
    target_words: int = 0,
    platform_profile=None,
) -> StructuralQualityReport:
    """确定性 Structural Quality：标题、表格、扩展块、Markdown、段落与图片位置。"""
    text = content or ""
    issues: list[QualityIssue] = []
    word_count = count_words(text)
    h2 = re.findall(r"^##\s+(.+)$", text, re.MULTILINE)
    h1 = re.findall(r"^#\s+(.+)$", text, re.MULTILINE)

    if not text.strip():
        issues.append(
            _issue(
                "structural",
                "empty_content",
                "blocker",
                "文章正文为空",
                location="全文",
                fix_suggestion="生成或补充文章正文后再进入发布",
            )
        )

    if text.strip():
        if not h2:
            issues.append(
                _issue(
                    "structural",
                    "missing_sections",
                    "warning",
                    "正文缺少 ## 小标题分节",
                    location="全文",
                    fix_suggestion="补充清晰的小标题，帮助移动端快速浏览",
                )
            )
        if h1:
            issues.append(
                _issue(
                    "structural",
                    "h1_in_body",
                    "warning",
                    "正文包含 H1 标题，应改用 ## 作为章节标题",
                    location="正文",
                    fix_suggestion="把 H1 改为 H2 或删除重复标题",
                )
            )

        try:
            structure = validate_markdown_structure(text)
            skip_codes = {
                "table_column_mismatch",
                "duplicate_reference",
                "reference_empty",
                "reference_format",
                "unclosed_directive",
                "stray_directive_close",
                "heading_h1",
                "empty_article",
            }
            for raw in structure.get("issues") or []:
                if str(raw.get("code") or "") in skip_codes:
                    continue
                mapped = _map_structure_issue(
                    str(raw.get("code") or ""),
                    str(raw.get("severity") or "warning"),
                    str(raw.get("message") or "Markdown 结构异常"),
                    int(raw.get("line") or 0),
                )
                issues.append(mapped)
        except Exception:  # noqa: BLE001 - 解析器异常不应吞掉空/结构阻断
            issues.append(
                _issue(
                    "structural",
                    "malformed_markdown",
                    "blocker",
                    "Markdown 结构无法被解析器正常解析",
                    location="全文",
                    fix_suggestion="检查标题、代码围栏、扩展块和表格语法",
                )
            )

        for kind, line_no in _scan_directives(text):
            if kind == "unclosed":
                issues.append(
                    _issue(
                        "structural",
                        "unclosed_extension_block",
                        "blocker",
                        "扩展块 ::: 未闭合，后续正文可能被错误吞入块内",
                        location=f"第 {line_no} 行",
                        fix_suggestion="补齐结束行 :::，或删除扩展块标记改为普通段落",
                    )
                )
            else:
                issues.append(
                    _issue(
                        "structural",
                        "unsupported_directive",
                        "warning",
                        "出现没有对应起始行的 ::: 关闭行",
                        location=f"第 {line_no} 行",
                        fix_suggestion="删除多余的 ::: 关闭行",
                    )
                )

        for start_line, block in _table_blocks(text):
            bad = False
            if len(block) < 2:
                bad = True
            elif not _is_separator(block[1]):
                bad = True
            else:
                pipes = block[0].count("|")
                bad = any(
                    not (row.startswith("|") and row.endswith("|")) or row.count("|") != pipes
                    for row in block
                )
            if bad:
                issues.append(
                    _issue(
                        "structural",
                        "broken_table",
                        "blocker",
                        "表格只有一行、缺少合法分隔行，或行列数不一致",
                        location=f"第 {start_line} 行",
                        fix_suggestion="修复表格：表头/分隔行/数据行列数一致，每行首尾都有 |；否则改为普通列表",
                    )
                )

        try:
            references = validate_markdown_references(text)
        except Exception:  # noqa: BLE001
            references = {"issues": []}
        for raw in references.get("issues") or []:
            severity = "blocker" if str(raw.get("severity")) == "error" else "warning"
            line_no = int(raw.get("line") or 0)
            issues.append(
                _issue(
                    "structural",
                    "citation_format" if severity != "blocker" else "invalid_reference",
                    severity,
                    str(raw.get("message") or "参考来源格式异常"),
                    location=f"第 {line_no} 行" if line_no else "参考来源",
                    fix_suggestion="参考来源使用合法 URL 与 `- 标题（来源）` 格式，正文引用与条目对应",
                )
            )

        # 空白章节
        if h2:
            parts = re.split(r"^##\s+.+$", text, flags=re.MULTILINE)
            for part in parts[1:]:
                if not part.strip():
                    issues.append(
                        _issue(
                            "structural",
                            "empty_section",
                            "blocker",
                            "存在没有正文的空章节",
                            location="章节",
                            fix_suggestion="为空章节补充正文，或合并/删除该章节",
                        )
                    )

        # 段落长度
        max_chars = int(getattr(platform_profile, "paragraph_max_chars", 0) or 0) or 500
        for index, paragraph in enumerate(re.split(r"\n\s*\n+", text), start=1):
            clean = paragraph.strip()
            if not clean or clean.startswith(("#", "|", "```", ":::")):
                continue
            if len(clean) > max_chars:
                issues.append(
                    _issue(
                        "structural",
                        "long_paragraph",
                        "warning",
                        f"段落长度 {len(clean)} 字符，超过移动端建议的 {max_chars} 字符",
                        location=f"第 {index} 段",
                        fix_suggestion="按语义拆成 2-3 个短段落，避免手机端一屏文字过密",
                    )
                )

        # 图片位置：开头、连续相邻、结尾
        paragraph_blocks = [part.strip() for part in re.split(r"\n\s*\n+", text) if part.strip()]
        image_flags = [bool(_IMAGE_ONLY_RE.match(block)) for block in paragraph_blocks]
        if image_flags and image_flags[0]:
            issues.append(
                _issue(
                    "structural",
                    "image_position",
                    "warning",
                    "文章以图片开头，建议先有标题或引导段落",
                    location="开头",
                    fix_suggestion="把首图移到相关说明段落后方",
                )
            )
        for index in range(1, len(image_flags)):
            if image_flags[index] and image_flags[index - 1]:
                issues.append(
                    _issue(
                        "structural",
                        "image_position",
                        "warning",
                        "两张图片直接相邻，缺少正文说明",
                        location=f"第 {index + 1} 个内容块",
                        fix_suggestion="在图片之间补充说明文字，或只保留最相关的一张",
                    )
                )
        if image_flags and image_flags[-1]:
            issues.append(
                _issue(
                    "structural",
                    "image_position",
                    "warning",
                    "文章以图片结尾，缺少收束说明",
                    location="结尾",
                    fix_suggestion="在图片后补充结论或行动建议",
                )
            )

    if target_words and word_count:
        ratio = word_count / target_words
        if ratio < 0.5:
            issues.append(
                _issue(
                    "structural",
                    "too_short",
                    "blocker",
                    f"正文 {word_count} 字，明显低于目标 {target_words} 字（不足 50%）",
                    location="全文",
                    fix_suggestion="补充正文或调整目标字数后重新生成",
                )
            )
        elif ratio < 0.75:
            issues.append(
                _issue(
                    "structural",
                    "below_target",
                    "warning",
                    f"正文 {word_count} 字，低于目标 {target_words} 字",
                    location="全文",
                    fix_suggestion="补充关键论据或适度精简目标",
                )
            )
        elif ratio > 2.0:
            issues.append(
                _issue(
                    "structural",
                    "too_long",
                    "warning",
                    f"正文 {word_count} 字，超过目标 {target_words} 字两倍",
                    location="全文",
                    fix_suggestion="拆分不必要的重复解释，保留核心信息",
                )
            )

    if platform_profile is not None:
        forbidden = " ".join(getattr(platform_profile, "forbidden", []) or []).lower()
        if "html" in forbidden and re.search(
            r"</?(?:p|div|span|img|picture|source|table|tr|td|script|style|align)\b[^>]*>",
            text,
            re.IGNORECASE,
        ):
            issues.append(
                _issue(
                    "structural",
                    "platform_forbidden_html",
                    "blocker",
                    f"{getattr(platform_profile, 'label', '目标平台')} 规则禁止 HTML 标签",
                    location="正文",
                    fix_suggestion="把原始 HTML 改为 Markdown 语法",
                )
            )

    deduped = _dedupe_issues(issues)
    passed = not any(item.severity == "blocker" for item in deduped)
    table_count = len(_table_blocks(text))
    image_count = len(re.findall(r"!\[[^\]]*\]\([^)]+\)", text))
    checks = {
        "blank_content": bool(text.strip()),
        "heading_hierarchy": not any(i.code in {"heading_hierarchy", "h1_in_body", "missing_sections"} for i in deduped),
        "tables": not any(i.code == "broken_table" for i in deduped),
        "extension_blocks": not any(i.code == "unclosed_extension_block" for i in deduped),
        "markdown": not any(i.code == "malformed_markdown" for i in deduped),
        "paragraphs": not any(i.code == "long_paragraph" for i in deduped),
        "images": not any(i.code == "image_position" for i in deduped),
        "citations": not any(i.code in {"citation_format", "invalid_reference"} for i in deduped),
    }
    return StructuralQualityReport(
        issues=deduped,
        passed=passed,
        word_count=word_count,
        heading_count=len(h2),
        table_count=table_count,
        image_count=image_count,
        checks=checks,
    )


# 兼容旧调用名：返回新 StructuralQualityReport
analyze_structure = analyze_structure_quality
