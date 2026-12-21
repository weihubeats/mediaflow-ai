"""事实语义保护：防止润色、修订、去 AI 味改变原始事实含义与限定条件。

本模块建立在 claims / fact_evidence 的 Claim 语义限定之上，提供：
- `detect_semantic_regressions`：比较原文与改写稿，定位「READMC 自述升级为事实、
  推断升级为已验证、测试条件/未验证限制丢失、技术概念过度简化、时间口径混同、
  机制细节越界、稀有性/普遍性推导」等语义回归；
- `repair_semantic_regressions`：优先回退有问题的句子/段落，保留其它无问题改写，
  并记录原始文本、修改文本、对应 Claim 与触发阶段；
- `apply_semantic_protection`：检测 + 段落修复 + 复核的一站式入口。

它不依赖关键词大黑名单：五类风险由 Claim 的语义限定（README/实测/推断/测试条件/
未验证限制）、结论领域与事实证据边界共同判定。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from mediaflow.pipeline.claims import (
    _conclusion_domains,
    _has_explicit_negative_status,
    _has_hedge,
    _subject_keywords,
    attach_semantic_qualification,
    build_claim_report,
    coerce_claim,
    detect_risky_deai_introductions,
    verify_claim,
)
from mediaflow.pipeline.fact_evidence import fact_has_benchmark_provenance
from mediaflow.pipeline.technical_fact_rules import (
    TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS,
    detect_technical_fact_violations,
)

_SENTENCE_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_ASCII_TECH_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.+/#-]{2,}")
_CODE_SPAN_RE = re.compile(r"`[^`\n]+`")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?(?:%|％|ms|s|秒|个|次|倍|MB|GB|KB)?", re.IGNORECASE)

RISKY_SEMANTIC_DOMAINS = {
    "performance", "architecture", "resource", "causality", "derivation",
    "security", "maturity", "rarity", "mechanism_detail", "time_scope",
    "verification", "universality",
}
_DOMAIN_RULES = {
    "mechanism_detail": (
        "mechanism_detail_overreach",
        "把原文未确认的机制细节补写成具体实现（如暖缓存=第二次启动）",
    ),
    "security": (
        "security_design_to_verification",
        "把沙箱/隔离设计写成安全性已经验证或安全保证",
    ),
    "time_scope": (
        "window_to_index_completion",
        "把项目窗口出现/启动时间写成项目索引完成或可检索",
    ),
    "rarity": (
        "benchmark_to_generalization",
        "从复现入口/单项目方案推导性能结论的稀有性或普遍性",
    ),
    "universality": (
        "benchmark_to_generalization",
        "从复现入口/单项目方案推导性能结论的普遍性",
    ),
    "maturity": (
        "readme_to_maturity_upgrade",
        "把 README 声称/项目自述升级为成熟产品能力",
    ),
    "verification": (
        "readme_to_verification_upgrade",
        "把 README 声称支持改写为用户侧验证通过或已验证事实",
    ),
    "performance": (
        "unsupported_performance_generalization",
        "缺少 Benchmark 出处却新增性能结论",
    ),
}
_SOURCE_MARKERS = (
    "README", "readme", "项目文档", "项目自述", "项目声称", "作者声称", "官方说明",
    "文档提到", "据项目文档",
)
_LIMITATION_MARKERS = (
    "未给出", "没有给出", "未说明", "没有说明", "未提供", "尚未", "待验证", "待核实",
    "未验证", "未核实", "不足以确认", "不能确定", "取决于", "限制", "仅支持", "暂不支持",
    "尚未支持", "未实现", "只是项目自述", "仅为", "不能把", "不能将", "不等同于",
    "若", "如果", "可能", "推测", "推断", "据称", "尚未验证",
)
_GENERIC_ANCHORS = {
    "readme", "benchmark", "the", "and", "for", "with", "this", "that",
    "api", "url", "http", "https", "json", "html", "markdown",
}


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _bigrams(text: str) -> set[str]:
    compact = _normalize(text)
    return {compact[i : i + 2] for i in range(len(compact) - 1)} if len(compact) >= 2 else set()


def _sentence_similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    a, b = _normalize(left), _normalize(right)
    if a == b:
        return 1.0
    left_bigrams, right_bigrams = _bigrams(a), _bigrams(b)
    if not left_bigrams or not right_bigrams:
        return 0.0
    inter = len(left_bigrams & right_bigrams)
    containment = inter / min(len(left_bigrams), len(right_bigrams))
    shared_terms = _subject_keywords(left) & _subject_keywords(right)
    shared_numbers = set(_NUMBER_RE.findall(left)) & set(_NUMBER_RE.findall(right))
    score = containment
    if shared_numbers:
        score = max(score, 0.65)
    if shared_terms:
        score = max(score, min(0.85, 0.25 + 0.12 * len(shared_terms)))
    if not shared_terms and not shared_numbers and containment < 0.5:
        score = min(score, 0.25)
    return round(score, 3)


def _best_sentence_match(
    sentence: str,
    candidates: list[str],
    *,
    preferred_index: int | None = None,
) -> str:
    scored: list[tuple[float, int, str]] = []
    for index, candidate in enumerate(candidates):
        score = _sentence_similarity(sentence, candidate)
        if score >= 0.32:
            scored.append((score, index, candidate))
    if not scored:
        return ""
    best_score = max(score for score, _, _ in scored)
    if preferred_index is not None and len(scored) > 1:
        # 同分/近分时优先同位置句子，避免把某段新增坏句错误替换成其它段的事实句。
        near = [
            item for item in scored
            if item[0] >= max(0.32, best_score - 0.08)
        ]
        near.sort(key=lambda item: (abs(item[1] - preferred_index), -item[0], item[1]))
        return near[0][2]
    best = max(scored, key=lambda item: (item[0], -item[1]))
    return best[2]


def split_semantic_sentences(text: str) -> list[str]:
    """按句切分正文，跳过代码围栏、标题、结构化块标记与空行。"""
    sentences: list[str] = []
    in_fence = False
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped or stripped.startswith(("#", ":::", "|")):
            continue
        for match in _SENTENCE_RE.finditer(stripped):
            sentence = match.group(0).strip()
            if sentence and len(_normalize(sentence)) >= 6:
                sentences.append(sentence)
    return sentences


def _has_certainty(text: str) -> bool:
    from mediaflow.pipeline.claims import CERTAINTY_MARKERS

    return any(marker in str(text or "") for marker in CERTAINTY_MARKERS)


def _has_source_marker(text: str) -> bool:
    return any(marker in str(text or "") for marker in _SOURCE_MARKERS)


def _has_limitation(text: str) -> bool:
    value = str(text or "")
    return (
        _has_hedge(value)
        or _has_explicit_negative_status(value)
        or any(marker in value for marker in _LIMITATION_MARKERS)
    )


def _conditions_retained(conditions: list[str], revised_sentence: str) -> bool:
    text = _normalize(revised_sentence)
    for condition in conditions or []:
        cond = str(condition or "").strip()
        if not cond:
            continue
        # 条件短语通常较长，按二元组覆盖率判断是否被保留；不再要求逐字相同。
        grams = _bigrams(cond)
        if grams and len(grams & _bigrams(text)) / len(grams) >= 0.5:
            continue
        return False
    return True


def _technical_anchors(text: str) -> set[str]:
    anchors: set[str] = set()
    for match in _CODE_SPAN_RE.finditer(str(text or "")):
        anchor = match.group(0).strip("`").lower()
        if anchor:
            anchors.add(anchor)
    for match in _ASCII_TECH_RE.finditer(str(text or "")):
        token = match.group(0).lower()
        if token not in _GENERIC_ANCHORS and len(token) >= 3:
            anchors.add(token)
    return anchors


def _concept_lost(before_sentence: str, original_fact: str, revised_sentence: str) -> bool:
    before_anchors = _technical_anchors(before_sentence)
    if not before_anchors:
        # 原句没有代码/标识符时，用原始事实中的技术锚点兜底；但只在改写丢失全部锚点时判定。
        before_anchors = _technical_anchors(original_fact)
    if not before_anchors:
        return False
    after_anchors = _technical_anchors(revised_sentence)
    if not after_anchors:
        return True
    return len(before_anchors & after_anchors) / len(before_anchors) < 0.34


def _claim_for_sentence(sentence: str, reference_claim: dict, facts: list[dict]) -> dict:
    claim = dict(reference_claim)
    claim["claim_text"] = sentence
    claim["excerpt"] = sentence[:160]
    claim["position"] = -1
    claim["reasoning"] = ""
    claim["uncertainty_note"] = ""
    claim["evidence_gaps"] = []
    claim["hedging_required"] = False
    claim["semantic_qualification"] = {}
    claim["original_fact"] = ""
    claim["fact_source"] = ""
    claim["is_readme_claim"] = False
    claim["is_measured_result"] = False
    claim["is_inference"] = False
    claim["test_conditions"] = []
    claim["has_test_conditions"] = False
    claim["unverified_limitations"] = []
    claim = coerce_claim(claim, 1, sentence)
    claim["declared_claim_type"] = str(
        reference_claim.get("declared_claim_type")
        or reference_claim.get("claim_type")
        or "UNKNOWN"
    )
    return verify_claim(claim, facts)


def _record(
    rule: str,
    *,
    original_text: str,
    modified_text: str,
    claim: dict | None,
    stage: str,
    domain: str = "",
    reason: str = "",
) -> dict[str, Any]:
    claim = dict(claim or {})
    evidence_seed = str(claim.get("claim_text") or original_text or modified_text or "")
    if not claim.get("claim_id"):
        digest = hashlib.sha1(evidence_seed.encode("utf-8")).hexdigest()[:10]
        claim["claim_id"] = f"claim-semantic-{digest}"
    if not claim.get("claim_text"):
        claim["claim_text"] = original_text or modified_text
    qualification = claim.get("semantic_qualification") or {}
    return {
        "rule": rule,
        "domain": domain,
        "severity": "high",
        "original_text": str(original_text or "").strip()[:400],
        "modified_text": str(modified_text or "").strip()[:400],
        "revised_text": str(modified_text or "").strip()[:400],
        "claim_id": str(claim.get("claim_id") or ""),
        "claim_text": str(claim.get("claim_text") or "")[:240],
        "claim": {
            "claim_id": str(claim.get("claim_id") or ""),
            "claim_text": str(claim.get("claim_text") or "")[:240],
            "claim_type": str(claim.get("claim_type") or "UNKNOWN"),
            "verification_status": str(claim.get("verification_status") or "UNVERIFIED"),
            "conclusion_domain": str(claim.get("conclusion_domain") or ""),
            "semantic_qualification": qualification,
            "fact_source": str(claim.get("fact_source") or ""),
            "is_readme_claim": bool(claim.get("is_readme_claim")),
            "is_measured_result": bool(claim.get("is_measured_result")),
            "is_inference": bool(claim.get("is_inference")),
            "test_conditions": list(claim.get("test_conditions") or []),
            "unverified_limitations": list(claim.get("unverified_limitations") or []),
        },
        "trigger_stage": stage,
        "stage": stage,
        "reason": reason,
        "semantic_qualification": qualification,
    }


def detect_semantic_regressions(
    original: str,
    revised: str,
    facts: list[dict] | None = None,
    *,
    claims: list[dict] | None = None,
    stage: str = "",
) -> dict[str, Any]:
    """比较原文与改写稿的 Claim 语义限定，返回可定位到句子的回归记录。"""
    original = str(original or "")
    revised = str(revised or "")
    facts_list = [f for f in (facts or []) if isinstance(f, dict)]
    if not original.strip() or not revised.strip():
        return {"blocked": False, "regressions": [], "stage": stage}
    original_sentences = split_semantic_sentences(original)
    revised_sentences = split_semantic_sentences(revised)
    original_sentence_set = {_normalize(s) for s in original_sentences}

    regressions: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(
        rule: str,
        *,
        original_text: str = "",
        modified_text: str = "",
        claim: dict | None = None,
        domain: str = "",
        reason: str = "",
    ) -> None:
        key = (
            rule,
            str((claim or {}).get("claim_id") or ""),
            _normalize(modified_text or original_text)[:120],
        )
        if key in seen:
            return
        seen.add(key)
        regressions.append(
            _record(
                rule,
                original_text=original_text,
                modified_text=modified_text,
                claim=claim,
                stage=stage,
                domain=domain,
                reason=reason,
            )
        )

    # 1) 词法/来源限定保护（复用 deai_guard 的成熟守卫；它只做限定丢失与措辞升级检测）。
    try:
        from mediaflow.pipeline.deai_guard import detect_provenance_or_certainty_upgrade

        lexical = detect_provenance_or_certainty_upgrade(original, revised)
    except Exception:  # noqa: BLE001 守卫失败不能阻断语义保护主流程
        lexical = {"qualifier_losses": [], "certainty_upgrades": [], "new_verification_markers": []}
    for item in lexical.get("qualifier_losses") or []:
        add(
            "source_qualification_lost",
            original_text=str(item.get("original") or ""),
            modified_text=str(item.get("revised") or ""),
            domain="provenance",
            reason="事实来源限定（README/项目自述等）被删除或弱化",
        )
    for item in lexical.get("certainty_upgrades") or []:
        add(
            "inference_certainty_upgraded",
            original_text=str(item.get("original") or ""),
            modified_text=str(item.get("revised") or ""),
            reason="推断/不确定措辞被改写成确定结论",
        )
    for marker in lexical.get("new_verification_markers") or []:
        sentence = next(
            (s for s in revised_sentences if marker in s),
            str(marker),
        )
        add(
            "verification_upgrade",
            modified_text=sentence,
            domain="verification",
            reason=f"新增源码/实测/用户侧验证声明：{marker}",
        )

    # 2) Claim 级限定比较：原始事实、来源、README/实测/推断、测试条件与未验证限制。
    raw_claims = [c for c in (claims or []) if isinstance(c, dict) and c.get("claim_text")]
    if not raw_claims:
        raw_claims = build_claim_report(original, [], facts_list, derived=True)["claims"]
    # derived claims 补充长文本中未被模型 Claim 覆盖的关键句。
    covered_text = " ".join(str(c.get("claim_text") or "") for c in raw_claims)
    for derived_claim in build_claim_report(original, [], facts_list, derived=True)["claims"]:
        text = str(derived_claim.get("claim_text") or "")
        if text and _normalize(text) not in _normalize(covered_text):
            raw_claims.append(derived_claim)

    for raw_claim in raw_claims:
        before_claim = attach_semantic_qualification(raw_claim, facts_list)
        before_text = str(before_claim.get("claim_text") or "").strip()
        if not before_text:
            continue
        original_match = _best_sentence_match(before_text, original_sentences)
        preferred_index = (
            original_sentences.index(original_match)
            if original_match and original_match in original_sentences
            else None
        )
        matched_text = _best_sentence_match(
            before_text, revised_sentences, preferred_index=preferred_index
        )
        if not matched_text:
            continue
        if _normalize(matched_text) == _normalize(before_text):
            continue
        after_claim = _claim_for_sentence(matched_text, before_claim, facts_list)
        before_q = before_claim.get("semantic_qualification") or {}
        domains_before = _conclusion_domains(before_text)
        domains_after = _conclusion_domains(matched_text)
        added_domains = domains_after - domains_before
        before_hedge = _has_hedge(before_text) or _has_limitation(before_text)
        after_hedge = _has_hedge(matched_text) or _has_limitation(matched_text)
        certainty_after = _has_certainty(matched_text)

        # 2.1 README/项目自述不能升级成客观事实或用户侧验证。
        if before_q.get("is_readme_claim"):
            upgraded = (
                after_claim.get("claim_type") in ("DIRECT_FACT", "MEASURED_RESULT")
                or after_claim.get("verification_status") == "VERIFIED"
                or "verification" in added_domains
                or "maturity" in added_domains
                or (
                    _has_source_marker(before_text)
                    and not _has_source_marker(matched_text)
                    and certainty_after
                )
            )
            if upgraded:
                rule = (
                    "readme_to_verification_upgrade"
                    if "verification" in added_domains
                    or any(m in matched_text for m in ("用户侧", "用户验证", "用户实测", "验证通过", "已验证"))
                    else "readme_claim_upgraded_to_fact"
                )
                add(
                    rule,
                    original_text=before_text,
                    modified_text=matched_text,
                    claim=before_claim,
                    domain="verification|maturity" if "verification" in domains_after else "maturity",
                    reason="README/项目自述被改写成客观事实或用户侧验证通过",
                )

        # 2.2 推断/观点不能升级为已验证结论。
        if before_q.get("is_inference") or before_claim.get("claim_type") in (
            "INFERENCE", "OPINION", "UNKNOWN"
        ):
            upgraded = (
                after_claim.get("claim_type") in ("DIRECT_FACT", "MEASURED_RESULT")
                or after_claim.get("verification_status") == "VERIFIED"
                or (
                    before_hedge
                    and not after_hedge
                    and (certainty_after or bool(added_domains))
                )
                or (before_hedge and not after_hedge and _has_certainty(matched_text))
            )
            if upgraded and not (after_claim.get("hedging_required") and _has_hedge(matched_text)):
                add(
                    "inference_upgraded_to_fact",
                    original_text=before_text,
                    modified_text=matched_text,
                    claim=before_claim,
                    domain="causality|uncertainty",
                    reason="推断/待验证结论被改写成确定事实，删除了不确定性限定",
                )

        # 2.3 必要的测试条件与未验证限制不能丢失。
        before_conditions = list(before_q.get("test_conditions") or [])
        if before_conditions and not _conditions_retained(before_conditions, matched_text):
            add(
                "test_condition_lost",
                original_text=before_text,
                modified_text=matched_text,
                claim=before_claim,
                domain="test_conditions",
                reason="原文的必要测试条件/测量口径在改写后丢失：" + "；".join(before_conditions[:2]),
            )
        if before_hedge and not after_hedge and certainty_after:
            add(
                "unverified_limitation_lost",
                original_text=before_text,
                modified_text=matched_text,
                claim=before_claim,
                domain="limitation",
                reason="原文的未验证限制/不确定性限定被删除并改成确定结论",
            )

        # 2.4 语义领域升级：机制细节/沙箱安全/窗口与索引/复现入口与普遍性。
        for domain in sorted(added_domains & RISKY_SEMANTIC_DOMAINS):
            rule, reason = _DOMAIN_RULES.get(
                domain, ("semantic_domain_upgraded", "改写新增了原文没有的高风险结论领域")
            )
            if domain == "performance" and any(
                fact_has_benchmark_provenance(f) for f in facts_list
            ):
                # 事实清单里有 benchmark 时，也不能仅凭「原文没有」就断定新增；交给 Claim 核查。
                pass
            add(
                rule,
                original_text=before_text,
                modified_text=matched_text,
                claim=before_claim,
                domain=domain,
                reason=reason,
            )
        # 2.5 技术概念不能被过度简化（技术锚点全部消失且结论绝对化）。
        if (
            _concept_lost(before_text, str(before_q.get("original_fact") or ""), matched_text)
            and (added_domains or (certainty_after and not _has_hedge(matched_text)))
        ):
            add(
                "technical_concept_over_simplified",
                original_text=before_text,
                modified_text=matched_text,
                claim=before_claim,
                domain="|".join(sorted(added_domains)) or "concept",
                reason="改写删除了原文关键技术概念/标识符，并把结论简化为绝对化表述",
            )

    # 3) 句子级兜底：即使没有模型 Claim / 数字 / 确定词，也要捕获新增风险语义。
    for sentence_index, sentence in enumerate(revised_sentences):
        normalized = _normalize(sentence)
        if normalized in original_sentence_set:
            continue
        domains = _conclusion_domains(sentence)
        if not (domains & RISKY_SEMANTIC_DOMAINS):
            continue
        original_sentence = _best_sentence_match(
            sentence, original_sentences, preferred_index=sentence_index
        )
        original_domains = _conclusion_domains(original_sentence) if original_sentence else set()
        added = domains - original_domains
        # 同一结论领域内也可能发生「限定丢失」：如窗口出现→索引完成、方案→安全已验证。
        limitation_lost = (
            bool(original_sentence)
            and _has_limitation(original_sentence)
            and not _has_limitation(sentence)
            and _has_certainty(sentence)
        )
        if not added and not limitation_lost:
            continue
        # 已有同句回归记录时不重复。
        if any(_normalize(item.get("modified_text")) == normalized for item in regressions):
            continue
        if limitation_lost and not added:
            domain = sorted(domains & RISKY_SEMANTIC_DOMAINS)[0] if domains else "limitation"
            specific_rule = (
                "window_to_index_completion"
                if "time_scope" in domains
                else "security_design_to_verification"
                if "security" in domains
                else "unverified_limitation_lost"
            )
            add(
                specific_rule,
                original_text=original_sentence,
                modified_text=sentence,
                domain=domain,
                reason="原文的未验证限制/时间口径被删除，改写把同一领域结论写成确定结果",
            )
        for domain in sorted(added & RISKY_SEMANTIC_DOMAINS):
            rule, reason = _DOMAIN_RULES.get(
                domain, ("semantic_domain_upgraded", "改写新增了原文没有的高风险结论领域")
            )
            matching_claim = next(
                (
                    c for c in raw_claims
                    if _normalize(str(c.get("claim_text") or "")) == normalized
                    or _sentence_similarity(str(c.get("claim_text") or ""), sentence) >= 0.6
                ),
                None,
            )
            if matching_claim:
                claim_for_record = attach_semantic_qualification(
                    matching_claim, facts_list
                )
            else:
                reference = {
                    "claim_text": original_sentence or sentence,
                    "claim_type": "UNKNOWN",
                    "evidence_ids": [],
                }
                claim_for_record = _claim_for_sentence(
                    original_sentence or sentence, reference, facts_list
                )
            add(
                rule,
                original_text=original_sentence,
                modified_text=sentence,
                claim=claim_for_record,
                domain=domain,
                reason=reason,
            )

    # 4) 既有 risk guard 的新数字/因果/风险句补充到回归记录。
    risky = detect_risky_deai_introductions(original, revised, facts_list)
    for item in (risky.get("introduced_risky") or []) + (risky.get("introduced_causal") or []):
        sentence = str(item.get("sentence") or "")
        if not sentence:
            continue
        if any(_normalize(entry.get("modified_text")) == _normalize(sentence) for entry in regressions):
            continue
        domains = item.get("domains") or []
        domain = sorted(domains)[0] if domains else "causality"
        rule, reason = _DOMAIN_RULES.get(
            domain, ("introduced_unsupported_conclusion", "改写引入原文未支持的结论")
        )
        add(
            rule,
            modified_text=sentence,
            domain="|".join(str(d) for d in domains),
            reason=reason,
        )
    for number in risky.get("introduced_numbers") or []:
        sentence = next((s for s in revised_sentences if str(number) in s), "")
        if sentence:
            add(
                "introduced_new_number",
                modified_text=sentence,
                domain="number",
                reason=f"改写引入原文和事实清单之外的新数字：{number}",
            )

    # 5) 跨文章类型公共技术事实规则：改写新引入的技术事实违规也必须回退。
    # 只检查改写稿中「原文没有」的句子，带证据边界的分析由规则模块自动放行。
    technical_violations = detect_technical_fact_violations(revised, facts_list)
    for violation in technical_violations:
        modified = str(violation.get("excerpt") or "")
        if not modified or _normalize(modified) in original_sentence_set:
            continue
        ctype = str(violation.get("technical_claim_type") or "")
        req = TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS.get(ctype, {})
        add(
            violation["rule"],
            modified_text=modified,
            domain=ctype.lower(),
            reason=(
                f"改写引入跨文章类型技术事实违规（{ctype}）："
                + str(violation.get("message") or req.get("message") or "")
            ),
        )

    # 按句中位置稳定排序，便于最终校验展示。
    order = {sentence: idx for idx, sentence in enumerate(revised_sentences)}
    regressions.sort(
        key=lambda item: (
            order.get(str(item.get("modified_text") or ""), 9999),
            str(item.get("rule") or ""),
        )
    )
    return {
        "blocked": bool(regressions),
        "regressions": regressions,
        "stage": stage,
        "checked_sentences": len(revised_sentences),
    }


def _find_sentence_span(content: str, sentence: str) -> tuple[int, int] | None:
    sentence = str(sentence or "").strip()
    if not sentence:
        return None
    index = content.find(sentence)
    if index >= 0:
        return index, index + len(sentence)
    parts = [part for part in re.split(r"\s+", sentence) if part]
    if not parts:
        return None
    pattern = re.compile(r"\s*".join(re.escape(part) for part in parts))
    match = pattern.search(content)
    if match:
        return match.start(), match.end()
    return None


def _cleanup_repaired_content(content: str) -> str:
    lines = [line.rstrip() for line in str(content or "").splitlines()]
    cleaned: list[str] = []
    for line in lines:
        if not line.strip():
            if cleaned and cleaned[-1] == "":
                continue
            cleaned.append("")
        else:
            cleaned.append(line)
    return "\n".join(cleaned).strip()


def repair_semantic_regressions(
    original: str,
    revised: str,
    regressions: list[dict[str, Any]],
    *,
    stage: str = "",
) -> dict[str, Any]:
    """优先回退有问题的句子/段落，保留其它无问题改写；返回可审计日志。"""
    original = str(original or "")
    repaired = str(revised or "")
    repairs: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    processed: set[str] = set()
    for item in regressions or []:
        if not isinstance(item, dict):
            continue
        modified_text = str(item.get("modified_text") or item.get("revised_text") or "").strip()
        if not modified_text or modified_text in processed:
            continue
        processed.add(modified_text)
        original_text = str(item.get("original_text") or "").strip()
        replacement = original_text
        # 原文没有对应句（新增坏结论）：直接删除该句，而不是回退整篇。
        span = _find_sentence_span(repaired, modified_text)
        if span is None:
            unresolved.append(
                {
                    **item,
                    "stage": str(item.get("stage") or stage),
                    "trigger_stage": str(item.get("trigger_stage") or stage),
                    "reason": str(item.get("reason") or "未找到待修复句"),
                }
            )
            continue
        start, end = span
        if replacement:
            # 替换为原始事实/限定句；保留原句尾部换行。
            repaired = repaired[:start] + replacement + repaired[end:]
            repaired_text = replacement
            action = "revert_to_original_sentence"
        else:
            repaired = repaired[:start] + repaired[end:]
            repaired_text = ""
            action = "remove_new_sentence"
        repairs.append({
            **item,
            "stage": str(item.get("stage") or stage),
            "trigger_stage": str(item.get("trigger_stage") or stage),
            "original_text": original_text,
            "modified_text": modified_text,
            "repaired_text": repaired_text,
            "action": action,
        })
    repaired = _cleanup_repaired_content(repaired)
    # 清理因删除新句产生的空列表项/空段落。
    repaired = re.sub(r"(?m)^\s*[-*]\s*$\n?", "", repaired)
    repaired = _cleanup_repaired_content(repaired)
    return {
        "content": repaired,
        "changed": _normalize(repaired) != _normalize(revised),
        "repairs": repairs,
        "unresolved": unresolved,
        "attempted_content": revised,
        "stage": stage,
    }


def apply_semantic_protection(
    original: str,
    revised: str,
    facts: list[dict] | None = None,
    *,
    claims: list[dict] | None = None,
    stage: str = "",
) -> dict[str, Any]:
    """检测语义回归并优先做句子/段落级回退；返回最终正文与完整审计记录。"""
    report = detect_semantic_regressions(
        original, revised, facts, claims=claims, stage=stage
    )
    if not report["regressions"]:
        return {
            "blocked": False,
            "repaired": False,
            "content": revised,
            "attempted_content": revised,
            "report": report,
            "repair": {
                "content": revised,
                "changed": False,
                "repairs": [],
                "unresolved": [],
                "stage": stage,
            },
            "recheck": {"blocked": False, "regressions": []},
        }
    repair = repair_semantic_regressions(
        original, revised, report["regressions"], stage=stage
    )
    recheck_report = detect_semantic_regressions(
        original, repair["content"], facts, claims=claims, stage=stage
    )
    return {
        "blocked": bool(recheck_report["regressions"]),
        "repaired": bool(repair["changed"]) and not recheck_report["regressions"],
        "content": repair["content"],
        "attempted_content": revised,
        "report": report,
        "repair": repair,
        "recheck": recheck_report,
    }
