"""结构化 Fact Ledger 与编辑修订的事实保护校验。

编辑修订保护的是关键事实信号，而不是整篇文字相似度：
- 数字、单位、比较对象、结论强度、来源限定、否定语义必须保持；
- 允许模型自由调整事实周围的表达、句式、段落组织与语言风格；
- 某个段落修改破坏事实时只回退该段落，保留其他成功修改。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from mediaflow.evidence.models import EvidenceStore, EvidenceType
from mediaflow.generation.schemas import FactLedgerEntry

_NUMBER_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*"
    r"(%|％|倍|毫秒|秒|ms\b|s\b|MB\b|GB\b|KB\b|万|亿|个文件|行|字符|字)?",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+")
_CODE_FENCE_RE = re.compile(r"(```[\s\S]*?```)", re.MULTILINE)
_SOURCE_QUALIFIERS = (
    "项目方声称",
    "项目方宣称",
    "项目方公布",
    "项目方介绍",
    "项目方表示",
    "项目方自述",
    "项目方数据",
    "项目方提供",
    "项目方公开",
    "官方声称",
    "官方宣称",
    "官方公布",
    "官方介绍",
    "官方文档",
    "项目文档",
    "项目 README",
    "README",
    "项目发布说明",
    "项目公开资料",
    "公开材料",
    "Benchmark 公布",
    "未独立验证",
    "未验证",
    "待验证",
    "尚未独立实测",
    "尚未经过独立实测",
    "未经独立实测",
    "据官方",
    "据项目方",
    "据第三方来源",
    "第三方来源",
    "源码显示",
    "采样源码",
    "测试结果显示",
    "基准测试结果显示",
    "根据实际体验",
    "实际体验",
)
_CAVEAT_NEGATIONS = ("尚未", "未经", "未经过", "未独立", "未验证", "待验证", "不能保证", "不保证")
_NEGATION_TERMS = (
    "不是",
    "并非",
    "没有",
    "尚未",
    "无法",
    "不能",
    "不会",
    "禁止",
    "避免",
    "不再",
    "缺少",
    "未",
    "无",
)
_ABSOLUTE_TERMS = (
    "必须",
    "一定",
    "必然",
    "所有",
    "全部",
    "任何",
    "彻底",
    "完全",
    "绝对",
    "唯一",
    "完美",
    "最强",
    "第一",
    "永远",
    "保证",
    "确保",
)
_HEDGE_TERMS = (
    "可能",
    "或许",
    "也许",
    "通常",
    "一般",
    "部分",
    "某些",
    "取决于",
    "视情况",
    "约",
    "左右",
    "大约",
    "预计",
    "倾向于",
    "据称",
)
_COMPARISON_RE = re.compile(
    r"(?:比|相比(?:于)?|对比|相较(?:于)?|较|高于|低于|优于|快于|慢于|多于|少于|超过|不如)"
    r"\s*([A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff ._/\-]{0,24}?)"
    r"(?=\s*(?:快|慢|高|低|多|少|强|弱|好|差|省|提升|降低|减少|增加|更|大约|约|\d|"
    r"[，。；,.;!?！？\n]|$))"
)
_COMPARISON_TAIL_RE = re.compile(r"(快|慢|高|低|多|少|强|弱|好|差|省|提升|降低|更|的)+$")
_SENTENCE_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{1,}|[\u4e00-\u9fff]{2,}")
_STOP_TOKENS = {
    "一个",
    "这个",
    "那个",
    "我们",
    "你们",
    "他们",
    "以及",
    "或者",
    "因为",
    "所以",
    "但是",
    "如果",
    "可以",
    "需要",
    "进行",
    "通过",
    "对于",
    "关于",
    "其中",
    "使用",
    "支持",
    "提供",
    "实现",
}


def _normalize_unit(unit: str) -> str:
    value = (unit or "").strip().lower()
    if value in ("％", "%"):
        return "%"
    if value in ("毫秒", "ms"):
        return "ms"
    if value in ("秒", "s"):
        return "s"
    if value == "mb":
        return "mb"
    if value == "gb":
        return "gb"
    if value == "kb":
        return "kb"
    return value


def _number_pairs(text: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for match in _NUMBER_UNIT_RE.finditer(text or ""):
        number = match.group(1)
        unit = _normalize_unit(match.group(2) or "")
        if number:
            pairs.append((number, unit))
    return pairs


def _numbers(text: str) -> list[str]:
    return [number for number, _ in _number_pairs(text)]


def _units(text: str) -> list[str]:
    return [unit for _, unit in _number_pairs(text) if unit]


def _comparison_objects(text: str) -> list[str]:
    objects: list[str] = []
    for match in _COMPARISON_RE.finditer(text or ""):
        value = match.group(1).strip(" ，。；,.;")
        value = _COMPARISON_TAIL_RE.sub("", value).strip()
        if value:
            objects.append(value)
    return objects


def _source_qualifiers(text: str) -> list[str]:
    return [item for item in _SOURCE_QUALIFIERS if item in (text or "")]


def _negation_terms(text: str) -> list[str]:
    return [item for item in _NEGATION_TERMS if item in (text or "")]


def _absolute_terms(text: str) -> list[str]:
    return [item for item in _ABSOLUTE_TERMS if item in (text or "")]


def _hedge_terms(text: str) -> list[str]:
    return [item for item in _HEDGE_TERMS if item in (text or "")]


def _known_tokens(text: str) -> set[str]:
    return {
        token.lower()
        for token in _TOKEN_RE.findall(text or "")
        if token.lower() not in _STOP_TOKENS
    }


def _token_overlap(a: str, b: str) -> int:
    return len(_known_tokens(a) & _known_tokens(b))


def split_blocks(content: str) -> list[str]:
    """按空行切分 Markdown 段落/标题块，代码块内部不切分。"""
    raw = (content or "").replace("\r\n", "\n")
    placeholders: list[str] = []

    def _stash(match: re.Match[str]) -> str:
        placeholders.append(match.group(1))
        return f"\x00CODEBLOCK{len(placeholders) - 1}\x00"

    protected = _CODE_FENCE_RE.sub(_stash, raw)
    blocks = [part.strip() for part in re.split(r"\n\s*\n", protected) if part.strip()]
    restored: list[str] = []
    for block in blocks:
        for index, code in enumerate(placeholders):
            block = block.replace(f"\x00CODEBLOCK{index}\x00", code)
        restored.append(block)
    return restored


def join_blocks(blocks: list[str]) -> str:
    return "\n\n".join(block.strip() for block in blocks if block.strip())


def _is_non_factual_block(block: str) -> bool:
    text = (block or "").strip()
    if not text:
        return True
    if _HEADING_RE.match(text):
        return True
    if text.startswith("```"):
        return True
    if text.startswith(":::"):
        return True
    return False


def extract_fact_signals(text: str) -> dict[str, Any]:
    pairs = _number_pairs(text)
    return {
        "numbers": [number for number, _ in pairs],
        "units": [unit for _, unit in pairs if unit],
        "comparison_objects": _comparison_objects(text),
        "source_qualifiers": _source_qualifiers(text),
        "negation_terms": _negation_terms(text),
        "conclusion_terms": _absolute_terms(text),
        "hedges": _hedge_terms(text),
    }


def _match_evidence(
    sentence: str,
    section_evidence_ids: list[str],
    evidence_by_id: dict[str, Any],
) -> list[str]:
    candidates = (
        [evidence_by_id[eid] for eid in section_evidence_ids if eid in evidence_by_id]
        if section_evidence_ids
        else list(evidence_by_id.values())
    )
    sentence_numbers = set(_numbers(sentence))
    scored: list[tuple[int, str]] = []
    for item in candidates:
        haystack = f"{item.claim}\n{item.content}"
        score = 0
        if sentence_numbers & set(_numbers(haystack)):
            score += 4
        score += _token_overlap(sentence, haystack)
        if item.evidence_type == EvidenceType.OFFICIAL_CLAIM and any(
            qualifier in sentence for qualifier in _SOURCE_QUALIFIERS
        ):
            score += 1
        if score > 0:
            scored.append((score, item.evidence_id))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [eid for _, eid in scored[:3]]


def _allowed_rewrites(evidence_items: list[Any], criticality: str) -> list[str]:
    rules = [
        "允许自由调整事实周围的句式、连接词、段落结构与表达风格，不要求整篇文字相似",
        "不得改变数字、单位、比较对象、结论强度、来源限定或否定语义",
    ]
    types = {item.evidence_type for item in evidence_items}
    if EvidenceType.OFFICIAL_CLAIM in types:
        rules.append(
            "项目推荐文章可概括为项目方说法，不必每句插入“README 声称”；"
            "可在段落或数据说明中统一交代来源，但不得写成独立实测事实"
        )
    if EvidenceType.INFERENCE in types:
        rules.append("推断必须保留推断/可能等限定，不得写成已验证事实")
    if EvidenceType.TEST_EVIDENCE in types or EvidenceType.BENCHMARK_EVIDENCE in types:
        rules.append("测试/基准结果必须保留测试条件与口径，不得扩大适用范围")
    if criticality == "critical":
        rules.append("关键事实段落只允许改写表达，不允许删除或弱化来源限定")
    return rules


def build_fact_ledger(
    sections: list[Any], store: EvidenceStore
) -> list[FactLedgerEntry]:
    """从分章节初稿与 Evidence Store 构建结构化 Fact Ledger。"""
    evidence_by_id = store.by_id()
    entries: list[FactLedgerEntry] = []
    seq = 0
    for section in sections:
        section_id = str(getattr(section, "id", "") or "")
        section_evidence_ids = list(getattr(section, "evidence_ids", []) or [])
        blocks = split_blocks(getattr(section, "content", "") or "")
        per_block_added = 0
        for block_index, block in enumerate(blocks, start=1):
            if _is_non_factual_block(block):
                continue
            sentences = [
                item.group(0).strip()
                for item in _SENTENCE_RE.finditer(block)
                if item.group(0).strip()
            ] or [block]
            for sentence in sentences:
                if len(sentence) < 8:
                    continue
                signals = extract_fact_signals(sentence)
                matched_ids = _match_evidence(sentence, section_evidence_ids, evidence_by_id)
                factual_signal = bool(
                    signals["numbers"]
                    or signals["comparison_objects"]
                    or signals["source_qualifiers"]
                    or matched_ids
                )
                if not factual_signal:
                    continue
                # 没有匹配到具体证据时，使用章节证据 ID（若有）；仍不伪造事实来源。
                evidence_ids = matched_ids or section_evidence_ids[:2]
                items = [evidence_by_id[eid] for eid in evidence_ids if eid in evidence_by_id]
                is_official = any(
                    item.evidence_type == EvidenceType.OFFICIAL_CLAIM for item in items
                )
                is_inference = any(
                    item.evidence_type == EvidenceType.INFERENCE for item in items
                )
                criticality = "important"
                if (
                    signals["numbers"]
                    or signals["units"]
                    or signals["comparison_objects"]
                    or (is_official and signals["source_qualifiers"])
                ):
                    criticality = "critical"
                elif is_inference or not evidence_ids:
                    criticality = "normal"
                seq += 1
                entries.append(
                    FactLedgerEntry(
                        fact_id=f"fact-{seq:03d}",
                        original_claim=sentence[:600],
                        evidence_ids=evidence_ids,
                        criticality=criticality,
                        allowed_rewrites=_allowed_rewrites(items, criticality),
                        section_id=section_id,
                        paragraph_index=block_index,
                        numbers=signals["numbers"],
                        units=signals["units"],
                        comparison_objects=signals["comparison_objects"],
                        source_qualifiers=signals["source_qualifiers"],
                        negation_terms=signals["negation_terms"],
                        conclusion_terms=signals["conclusion_terms"],
                        hedges=signals["hedges"],
                    )
                )
                per_block_added += 1
                if per_block_added >= 4:
                    break
            if per_block_added >= 4:
                break
    return entries


@dataclass
class FactProtectionResult:
    content: str
    changed: bool = False
    reverted_count: int = 0
    violations: list[dict[str, Any]] = field(default_factory=list)


def _excerpt(text: str, limit: int = 180) -> str:
    clean = re.sub(r"\s+", " ", text or "").strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _fact_for_block(facts: list[FactLedgerEntry], block: str) -> FactLedgerEntry | None:
    if not facts:
        return None
    scored = sorted(
        facts,
        key=lambda fact: (
            len(set(fact.numbers) & set(_numbers(block))),
            _token_overlap(fact.original_claim, block),
        ),
        reverse=True,
    )
    return scored[0]


def _compare_block(
    original: str,
    revised: str,
    facts: list[FactLedgerEntry],
    *,
    full_revised: str,
    paragraph_index: int,
    task: str,
) -> list[dict[str, Any]]:
    """比较一个段落的事实信号；只针对事实变化，不比较整段文字相似度。"""
    violations: list[dict[str, Any]] = []
    fact = _fact_for_block(facts, original)
    fact_id = fact.fact_id if fact else ""
    original_claim = fact.original_claim if fact else original[:600]

    def add(kind: str, reason: str) -> None:
        violations.append(
            {
                "task": task,
                "fact_id": fact_id,
                "paragraph_index": paragraph_index,
                "kind": kind,
                "original_claim": original_claim,
                "revised_excerpt": _excerpt(revised),
                "reason": reason,
                "reverted": True,
            }
        )

    full_pairs = _number_pairs(full_revised)
    full_numbers = {number for number, _ in full_pairs}
    original_pairs = _number_pairs(original)
    revised_pairs = _number_pairs(revised)
    original_numbers = [number for number, _ in original_pairs]
    revised_numbers = [number for number, _ in revised_pairs]
    missing_numbers = [number for number in original_numbers if number not in revised_numbers]
    # 同一事实已在文章其他段落保留时，允许局部删去重复段落里的重复数字
    missing_numbers = [number for number in missing_numbers if number not in full_numbers]
    extra_numbers = [number for number in revised_numbers if number not in original_numbers]
    if missing_numbers or extra_numbers:
        parts: list[str] = []
        if missing_numbers:
            parts.append("原数字缺失：" + "、".join(dict.fromkeys(missing_numbers)))
        if extra_numbers:
            parts.append("新增/替换数字：" + "、".join(dict.fromkeys(extra_numbers)))
        add("number_changed", "；".join(parts))

    missing_units = []
    for number, unit in original_pairs:
        if not unit:
            continue
        if any(r_num == number and r_unit == unit for r_num, r_unit in revised_pairs):
            continue
        if any(f_num == number and f_unit == unit for f_num, f_unit in full_pairs):
            continue
        missing_units.append(f"{number} {unit}")
    if missing_units:
        add("unit_changed", "单位或数字-单位搭配发生变化：" + "、".join(dict.fromkeys(missing_units)))

    original_comparisons = _comparison_objects(original)
    revised_comparisons = _comparison_objects(revised)
    if original_comparisons:
        missing_comparisons = [
            item
            for item in original_comparisons
            if not any(item in revised_item or revised_item in item for revised_item in revised_comparisons)
            and item not in full_revised
        ]
        if missing_comparisons:
            add(
                "comparison_changed",
                "比较对象发生变化或缺失：" + "、".join(missing_comparisons),
            )

    original_absolutes = set(_absolute_terms(original))
    revised_absolutes = set(_absolute_terms(revised))
    new_absolutes = revised_absolutes - original_absolutes
    original_hedges = set(_hedge_terms(original))
    revised_hedges = set(_hedge_terms(revised))
    lost_hedges = {
        hedge for hedge in (original_hedges - revised_hedges) if hedge not in full_revised
    }
    if new_absolutes or lost_hedges:
        parts = []
        if new_absolutes:
            parts.append("新增绝对化表达：" + "、".join(sorted(new_absolutes)))
        if lost_hedges:
            parts.append("丢失限定/谨慎表达：" + "、".join(sorted(lost_hedges)))
        add("conclusion_expanded", "；".join(parts))

    original_negations = set(_negation_terms(original))
    revised_negations = set(_negation_terms(revised))
    lost_negations = original_negations - revised_negations
    # 新增谨慎限定（如补充“尚未稳定”）不应被当作事实破坏；丢失原有否定语义必须拦截
    if lost_negations:
        allow_duplicate_caveat_removal = False
        if original_negations:
            # 重复 caveat/否定在其他段落已有保留时，允许删除本段重复表达；
            # 原有事实数字/单位保持不变是前提。
            caveat_terms_in_original = [
                term for term in _CAVEAT_NEGATIONS if term in (original or "")
            ]
            caveat_preserved = bool(caveat_terms_in_original) and all(
                term in full_revised for term in caveat_terms_in_original
            )
            lost_preserved = all(term in full_revised for term in lost_negations)
            allow_duplicate_caveat_removal = (
                (caveat_preserved or lost_preserved) and original_pairs == revised_pairs
            )
        if not allow_duplicate_caveat_removal:
            add(
                "negation_changed",
                "否定语义发生变化：原文否定限定在修订后丢失："
                + "、".join(sorted(lost_negations)),
            )

    original_qualifiers = _source_qualifiers(original)
    if original_qualifiers and not _source_qualifiers(full_revised):
        add(
            "source_qualifier_lost",
            "来源限定丢失：" + "、".join(original_qualifiers),
        )

    return violations



def _fact_preserved_in_blocks(fact: FactLedgerEntry, blocks: list[str]) -> bool:
    if not blocks:
        return False
    for block in blocks:
        if _is_non_factual_block(block):
            continue
        if fact.numbers and set(fact.numbers).issubset(set(_numbers(block))):
            return True
        if _token_overlap(fact.original_claim, block) >= max(3, int(len(_known_tokens(fact.original_claim)) * 0.6)):
            return True
    return False

def _locate_facts(
    ledger: list[FactLedgerEntry], blocks: list[str]
) -> dict[int, list[FactLedgerEntry]]:
    mapping: dict[int, list[FactLedgerEntry]] = {}
    for fact in ledger:
        best_index = -1
        best_score = -1
        for index, block in enumerate(blocks):
            if _is_non_factual_block(block):
                continue
            score = 0
            if fact.section_id and fact.original_claim:
                score += _token_overlap(fact.original_claim, block)
            score += len(set(fact.numbers) & set(_numbers(block))) * 4
            if fact.original_claim and fact.original_claim[:20] in block:
                score += 5
            if score > best_score:
                best_score = score
                best_index = index
        if best_index >= 0 and best_score > 0:
            mapping.setdefault(best_index, []).append(fact)
    return mapping


def apply_fact_protected_revision(
    before_content: str,
    after_content: str,
    ledger: list[FactLedgerEntry],
    *,
    task: str = "",
) -> FactProtectionResult:
    """对单个编辑任务应用段落级事实保护；只回退破坏事实的段落。"""
    before = (before_content or "").replace("\r\n", "\n")
    after = (after_content or "").replace("\r\n", "\n")
    if before == after:
        return FactProtectionResult(content=before)

    before_blocks = split_blocks(before)
    after_blocks = split_blocks(after)
    fact_map = _locate_facts(ledger, before_blocks)
    known_numbers = {
        number for fact in ledger for number in fact.numbers
    } | set(_numbers(before))
    violations: list[dict[str, Any]] = []
    reverted_count = 0

    import difflib

    matcher = difflib.SequenceMatcher(a=before_blocks, b=after_blocks, autojunk=False)
    output: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        original_group = before_blocks[i1:i2]
        revised_group = after_blocks[j1:j2]
        if tag == "equal":
            output.extend(original_group)
            continue
        if tag == "insert":
            for offset, block in enumerate(revised_group):
                new_numbers = [number for number in _numbers(block) if number not in known_numbers]
                if new_numbers:
                    violations.append(
                        {
                            "task": task,
                            "fact_id": "",
                            "paragraph_index": i1 + offset + 1,
                            "kind": "unsupported_new_number",
                            "original_claim": "",
                            "revised_excerpt": _excerpt(block),
                            "reason": "新增段落包含 Fact Ledger/原文中不存在的数字："
                            + "、".join(dict.fromkeys(new_numbers)),
                            "reverted": True,
                        }
                    )
                    reverted_count += 1
                    continue
                output.append(block)
            continue
        if tag == "delete":
            for offset, block in enumerate(original_group):
                facts = fact_map.get(i1 + offset, [])
                retained_candidates = list(after_blocks) + output
                unstored = [
                    fact
                    for fact in facts
                    if not _fact_preserved_in_blocks(fact, retained_candidates)
                ]
                if unstored:
                    output.append(block)
                    reverted_count += 1
                    violations.append(
                        {
                            "task": task,
                            "fact_id": unstored[0].fact_id,
                            "paragraph_index": i1 + offset + 1,
                            "kind": "fact_removed",
                            "original_claim": unstored[0].original_claim,
                            "revised_excerpt": "",
                            "reason": "段落包含关键事实，禁止在编辑任务中删除，已回退该段落",
                            "reverted": True,
                        }
                    )
                # 若相同事实已保留在其他段落（例如重复段落清理），允许删除该重复段落。
                continue
            continue
        # replace
        if len(original_group) == len(revised_group):
            for offset, (orig_block, new_block) in enumerate(
                zip(original_group, revised_group, strict=True)
            ):
                facts = fact_map.get(i1 + offset, [])
                block_violations = _compare_block(
                    orig_block,
                    new_block,
                    facts,
                    full_revised=after,
                    paragraph_index=i1 + offset + 1,
                    task=task,
                )
                if block_violations:
                    output.append(orig_block)
                    reverted_count += 1
                    violations.extend(block_violations)
                else:
                    output.append(new_block)
        else:
            original_text = "\n\n".join(original_group)
            revised_text = "\n\n".join(revised_group)
            facts = [
                fact
                for offset in range(len(original_group))
                for fact in fact_map.get(i1 + offset, [])
            ]
            block_violations = _compare_block(
                original_text,
                revised_text,
                facts,
                full_revised=after,
                paragraph_index=i1 + 1,
                task=task,
            )
            if block_violations:
                output.extend(original_group)
                reverted_count += 1
                violations.extend(block_violations)
            else:
                output.extend(revised_group)

    checked_content = join_blocks(output)
    return FactProtectionResult(
        content=checked_content,
        changed=checked_content != before,
        reverted_count=reverted_count,
        violations=violations,
    )
