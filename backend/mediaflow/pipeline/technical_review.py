"""技术文章 Final Technical Review：最终技术事实审查（确定性，无模型调用）。

在 writing / quality_review / quality_revise / deai 之后，对最终文章逐条结论给出
三档审查结果：

- VERIFIED     ：有直接证据支持（源码/文档/Benchmark/Release 可定位出处）。
- INFERENCE    ：合理推断，但证据不足以证实，必须使用明确的推断措辞。
- UNSUPPORTED  ：没有足够证据支持，重要结论默认要求修改或删除。

每条结论保留对应证据：文件路径、行号、commit SHA、证据摘录与审查结果；不返回
整体分数，而是定位到具体问题（代码路径缺失 / 行号内容不匹配 / 架构无实现证据 /
性能无 Benchmark / 数值计算不一致 / 推断写成事实 / 技术常识当实测 / 无来源因果 /
参考来源不支撑 / 事实遗漏与过度归因 / 前后矛盾）。

全部规则确定性计算，复用 claims.py 与 fact_evidence.py 的核查结果，可离线单测。
"""

from __future__ import annotations

import re

from mediaflow.pipeline.claims import (
    CAUSAL_MARKERS,
    HEDGE_MARKERS,
    PROJECT_MEASURED_MARKERS,
    attach_semantic_qualification,
    build_claim_report,
    detect_claim_conflicts,
)
from mediaflow.pipeline.fact_evidence import (
    build_documents,
    build_fact_references,
    check_fact_coverage,
    fact_evidence_provenance,
    fact_evidence_strength,
    fact_has_benchmark_provenance,
    normalize_sources,
)
from mediaflow.pipeline.technical_fact_rules import (
    TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS,
    TECHNICAL_CLAIM_TYPES,
    check_technical_evidence_requirements,
    classify_technical_claim,
    detect_technical_fact_violations,
)

VERDICTS = ("VERIFIED", "INFERENCE", "UNSUPPORTED")

_NUM_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?(?:%|％|倍|ms|QPS|TPS|GB|MB|KB|s)?")
_PCT_CHANGE_RE = re.compile(
    r"(提升|提高|增加|加速|提速|降低|减少|下降|节省|缩减|快了|慢了|优于|劣于|高|低)"
    r"\s*(\d+(?:\.\d+)?)\s*(%|％|倍)"
)
_DIRECTION_UP = {"提升", "提高", "增加", "加速", "提速", "快了", "优于", "高"}
_DIRECTION_DOWN = {"降低", "减少", "下降", "节省", "缩减", "慢了", "劣于", "低"}

_CODE_EXT_RE = re.compile(
    r"\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|c|cpp|h|cs|swift|vue|svelte|sh|rb|php)$",
    re.IGNORECASE,
)

# 由公共技术规则模块（7e）统一输出的证据缺口前缀，避免与 evidence_gaps 重复计数
_COMMON_TECHNICAL_GAP_PREFIXES = (
    "technical_", "architecture_evidence", "benchmark_context", "benchmark_metric",
    "benchmark_environment", "benchmark_conditions", "source_code_locator",
    "documentation_claim", "performance_causality", "security_claim",
    "resource_extrapolation", "author_opinion",
)


def _is_common_technical_gap(gap: str) -> bool:
    return str(gap or "").startswith(_COMMON_TECHNICAL_GAP_PREFIXES)


def _compact(text: str) -> str:
    value = str(text or "").lower()
    value = re.sub(r"[`*_>#]+", " ", value)
    value = re.sub(r"\s+", "", value)
    return value


def _has_hedge(text: str) -> bool:
    return any(marker in (text or "") for marker in HEDGE_MARKERS)


def _verdict(claim: dict) -> str:
    """把 Claim 核查结果映射为三档审查结果。

    - VERIFIED   ：DIRECT_FACT / MEASURED_RESULT 且 verification_status=VERIFIED。
    - INFERENCE  ：有部分证据但不足以证实（SOURCE_CLAIM/INFERENCE/OPINION 或
                   PARTIALLY_VERIFIED），属于合理推断。
    - UNSUPPORTED：没有任何可定位证据（UNKNOWN/CONFLICT/UNVERIFIED 且无证据）。
    """
    ctype = str(claim.get("claim_type") or "UNKNOWN")
    status = str(claim.get("verification_status") or "UNVERIFIED")
    has_evidence = bool(claim.get("evidence_ids") or claim.get("source_paths"))
    if status == "VERIFIED" and ctype in ("DIRECT_FACT", "MEASURED_RESULT"):
        return "VERIFIED"
    if ctype in ("INFERENCE", "OPINION", "SOURCE_CLAIM"):
        return "INFERENCE" if has_evidence else "UNSUPPORTED"
    if status == "PARTIALLY_VERIFIED":
        return "INFERENCE"
    return "UNSUPPORTED"


def _fact_evidence_entry(fact: dict) -> dict:
    prov = fact_evidence_provenance(fact)
    return {
        "fact_id": str(fact.get("fact_id") or ""),
        "fact_text": str(fact.get("fact_text") or "")[:160],
        "evidence_type": prov["evidence_type"],
        "file_path": str(fact.get("source_file_path") or ""),
        "line_start": fact.get("source_line_start"),
        "line_end": fact.get("source_line_end"),
        "commit_sha": prov["commit_sha"],
        "url": str(fact.get("source_url") or ""),
        "excerpt": str(fact.get("source_excerpt") or "")[:200],
        "location": prov["location"],
    }


def _claim_evidence(claim: dict, facts: list[dict]) -> list[dict]:
    by_id = {str(f.get("fact_id") or ""): f for f in facts}
    matched: list[dict] = []
    for eid in claim.get("evidence_ids") or []:
        fact = by_id.get(str(eid))
        if fact is not None and fact not in matched:
            matched.append(fact)
    for path in claim.get("source_paths") or []:
        for fact in facts:
            if str(fact.get("source_file_path") or "") == path and fact not in matched:
                matched.append(fact)
    return matched


def _check_path_line(fact: dict, docs: list, known_paths: set[str]) -> list[dict]:
    """检查 1/2：代码路径是否真实存在、路径+行号是否对应真实内容。"""
    problems: list[dict] = []
    path = str(fact.get("source_file_path") or "")
    if not path:
        return problems
    evidence_type = str(fact.get("evidence_type") or "")
    if evidence_type != "SOURCE_CODE":
        return problems
    if known_paths and path not in known_paths:
        problems.append({
            "rule": "code_path_missing",
            "message": f"代码路径 {path} 不在已采样文件/分析报告中",
            "file_path": path,
            "commit_sha": str(fact.get("commit_sha") or ""),
        })
        return problems
    path_docs = [d for d in docs if str(d.file_path) == path]
    if not path_docs:
        problems.append({
            "rule": "code_path_unverified",
            "message": f"代码路径 {path} 无对应源码摘录，无法核对行号",
            "file_path": path,
            "commit_sha": str(fact.get("commit_sha") or ""),
        })
        return problems
    excerpt = str(fact.get("source_excerpt") or "")
    line_start = fact.get("source_line_start")
    if excerpt and len(_compact(excerpt)) >= 6:
        hit = any(_compact(excerpt) in _compact(d.text) for d in path_docs)
        if not hit:
            problems.append({
                "rule": "line_content_mismatch",
                "message": f"{path} 路径存在，但 {excerpt[:40]} 与声明行号处内容不一致",
                "file_path": path,
                "line_start": line_start,
                "commit_sha": str(fact.get("commit_sha") or ""),
            })
    elif line_start is not None:
        covered = any(
            d.line_start is not None
            and int(d.line_start) <= int(line_start) <= int(d.line_end or d.line_start)
            for d in path_docs
        )
        if not covered:
            problems.append({
                "rule": "line_out_of_range",
                "message": f"{path} 行号 {line_start} 不在源码摘录行范围内",
                "file_path": path,
                "line_start": line_start,
                "commit_sha": str(fact.get("commit_sha") or ""),
            })
    return problems


def _analyze_numeric_derivation(claim: dict, evidence: list[dict]) -> dict:
    """检查 5：数值计算是否正确（提升/降低百分比能否由证据中的两个数值复现）。"""
    claim_text = str(claim.get("claim_text") or "")
    changes = _PCT_CHANGE_RE.findall(claim_text)
    if not changes:
        return {"status": "n/a", "detail": ""}

    numbers: list[float] = []
    for fact in evidence:
        corpus = f"{fact.get('fact_text') or ''} {fact.get('source_excerpt') or ''}"
        for token in _NUM_TOKEN_RE.findall(corpus):
            match = re.match(r"\d+(?:\.\d+)?", token)
            if not match:
                continue
            try:
                value = float(match.group(0).replace(",", ""))
            except ValueError:
                continue
            if value > 0 and value not in numbers:
                numbers.append(value)

    findings: list[dict] = []
    for direction, pct_raw, unit in changes:
        try:
            claimed = float(pct_raw)
        except ValueError:
            continue
        if unit in ("倍",):
            claimed = (claimed - 1) * 100 if claimed >= 1 else claimed
        reproduced = False
        for before in numbers:
            for after in numbers:
                if before == after:
                    continue
                if direction in _DIRECTION_UP and after > before:
                    computed = (after - before) / before * 100
                elif direction in _DIRECTION_DOWN and before > after:
                    computed = (before - after) / before * 100
                else:
                    continue
                if abs(computed - claimed) <= 1.0:
                    reproduced = True
                    break
            if reproduced:
                break
        if reproduced:
            findings.append({
                "claimed": f"{pct_raw}{unit}",
                "status": "derivation_ok",
                "message": f"「{direction} {pct_raw}{unit}」可由证据数值复现",
            })
        elif len(numbers) >= 2:
            findings.append({
                "claimed": f"{pct_raw}{unit}",
                "status": "derivation_mismatch",
                "message": (
                    f"「{direction} {pct_raw}{unit}」与证据中的数值（{', '.join(str(int(n)) for n in numbers[:6])}）"
                    "计算不一致"
                ),
            })
        else:
            findings.append({
                "claimed": f"{pct_raw}{unit}",
                "status": "derivation_unverified",
                "message": f"「{direction} {pct_raw}{unit}」缺少可用于复核的原始数值",
            })
    if not findings:
        return {"status": "n/a", "detail": ""}
    if any(f["status"] == "derivation_mismatch" for f in findings):
        return {"status": "mismatch", "detail": findings, "numbers": numbers}
    if all(f["status"] == "derivation_ok" for f in findings):
        return {"status": "ok", "detail": findings, "numbers": numbers}
    return {"status": "unverified", "detail": findings, "numbers": numbers}


def _reference_support(
    claims: list[dict], facts: list[dict], sources: list[dict]
) -> list[dict]:
    """检查 9：参考来源是否真正支撑正文对应结论。

    结论引用的源码路径必须出现在参考来源清单里；每条结论的证据路径都能在参考
    来源中定位，否则说明「正文结论」与「末尾参考来源」脱节。
    """
    problems: list[dict] = []
    refs = build_fact_references(facts, sources)
    ref_paths = {str(r.get("file_path") or "") for r in refs if r.get("file_path")}
    ref_urls = {str(r.get("url") or "") for r in refs if r.get("url")}
    for claim in claims:
        evidence = _claim_evidence(claim, facts)
        for fact in evidence:
            path = str(fact.get("source_file_path") or "")
            url = str(fact.get("source_url") or "")
            if path and path not in ref_paths:
                problems.append({
                    "rule": "reference_missing_path",
                    "claim_id": str(claim.get("claim_id") or ""),
                    "message": f"结论引用源码 {path}，但未出现在文章参考来源清单",
                    "file_path": path,
                    "commit_sha": str(fact.get("commit_sha") or ""),
                })
            if not path and url and url not in ref_urls:
                problems.append({
                    "rule": "reference_missing_url",
                    "claim_id": str(claim.get("claim_id") or ""),
                    "message": f"结论引用来源 {url}，但未出现在文章参考来源清单",
                    "url": url,
                })
    return problems


def build_technical_review(
    content: str,
    facts: list[dict] | None,
    sources: list[dict] | None,
    claims: list[dict] | None = None,
    *,
    material_text: str = "",
    manual_title: str = "",
) -> dict:
    """执行最终技术事实审查，返回可定位到具体结论/文件/行号/commit 的报告。"""
    facts = [f for f in (facts or []) if isinstance(f, dict)]
    normalized_sources = normalize_sources(
        sources, material_text=material_text, manual_title=manual_title
    )
    docs, known_paths, _ = build_documents(normalized_sources, material_text=material_text)

    claim_list = [c for c in (claims or []) if isinstance(c, dict)]
    if not claim_list:
        claim_list = build_claim_report(
            content, [], facts, normalized_sources, derived=True
        )["claims"]

    review_claims: list[dict] = []
    problems: list[dict] = []
    required_actions: list[dict] = []
    inference_hedging: list[dict] = []
    verdict_counter = {"VERIFIED": 0, "INFERENCE": 0, "UNSUPPORTED": 0}

    for raw_claim in claim_list:
        claim = attach_semantic_qualification(raw_claim, facts, sources=normalized_sources)
        verdict = _verdict(claim)
        verdict_counter[verdict] += 1
        evidence_facts = _claim_evidence(claim, facts)
        evidence = [_fact_evidence_entry(f) for f in evidence_facts]
        claim_problems: list[dict] = []
        domain = str(claim.get("conclusion_domain") or "")
        claim_text = str(claim.get("claim_text") or "")
        excerpt = str(claim.get("excerpt") or claim_text)

        # 检查 1/2：代码路径与行号（对关联事实逐一核对）
        for fact in evidence_facts:
            for problem in _check_path_line(fact, docs, known_paths):
                problem = dict(problem)
                problem["claim_id"] = str(claim.get("claim_id") or "")
                problems.append(problem)
                claim_problems.append(problem["rule"])

        # 检查 3：架构结论需要实现级证据
        strengths = [fact_evidence_strength(f) for f in evidence_facts]
        if "architecture" in domain and "implementation" not in strengths:
            problems.append({
                "rule": "architecture_no_implementation",
                "claim_id": str(claim.get("claim_id") or ""),
                "message": f"架构结论缺少源码实现证据：{claim_text[:44]}",
                "excerpt": excerpt[:120],
            })
            claim_problems.append("architecture_no_implementation")

        # 检查 4：性能结论需要 Benchmark 原始出处
        has_benchmark = any(fact_has_benchmark_provenance(f) for f in evidence_facts)
        if "performance" in domain and not has_benchmark:
            problems.append({
                "rule": "performance_no_benchmark",
                "claim_id": str(claim.get("claim_id") or ""),
                "message": f"性能结论缺少 Benchmark 原始出处：{claim_text[:44]}",
                "excerpt": excerpt[:120],
            })
            claim_problems.append("performance_no_benchmark")

        # 检查 5：数值计算是否可复现
        derivation = _analyze_numeric_derivation(claim, evidence_facts)
        if derivation.get("status") == "mismatch":
            for item in derivation.get("detail") or []:
                problems.append({
                    "rule": "calculation_error",
                    "claim_id": str(claim.get("claim_id") or ""),
                    "message": item["message"],
                    "excerpt": excerpt[:120],
                })
            claim_problems.append("calculation_error")
        elif derivation.get("status") == "unverified":
            problems.append({
                "rule": "calculation_unverified",
                "claim_id": str(claim.get("claim_id") or ""),
                "message": f"数值结论无法用证据复核：{claim_text[:44]}",
                "excerpt": excerpt[:120],
            })
            claim_problems.append("calculation_unverified")

        # 检查 6：推断写成事实
        if verdict == "INFERENCE" and claim.get("hedging_required") and not _has_hedge(excerpt):
            inference_hedging.append({
                "claim_id": str(claim.get("claim_id") or ""),
                "claim_text": claim_text[:120],
                "excerpt": excerpt[:120],
            })
            problems.append({
                "rule": "inference_as_fact",
                "claim_id": str(claim.get("claim_id") or ""),
                "message": f"推断/观点缺少不确定性措辞：{claim_text[:44]}",
                "excerpt": excerpt[:120],
            })
            claim_problems.append("inference_as_fact")

        # 检查 7：技术常识当作项目实测
        if claim.get("background_knowledge") and any(
            marker in claim_text for marker in PROJECT_MEASURED_MARKERS
        ):
            problems.append({
                "rule": "common_knowledge_as_measured",
                "claim_id": str(claim.get("claim_id") or ""),
                "message": f"技术常识与项目实测框架混写：{claim_text[:44]}",
                "excerpt": excerpt[:120],
            })
            claim_problems.append("common_knowledge_as_measured")

        # 检查 7b：语义限定——README/项目自述不得写成客观事实或已验证产品能力
        if claim.get("is_readme_claim") and (
            claim.get("claim_type") in ("DIRECT_FACT", "MEASURED_RESULT")
            or "verification" in domain
            or "maturity" in domain
        ):
            problems.append({
                "rule": "readme_claim_as_fact",
                "claim_id": str(claim.get("claim_id") or ""),
                "message": f"README/项目自述被写成已验证事实或成熟能力：{claim_text[:44]}",
                "excerpt": excerpt[:120],
            })
            claim_problems.append("readme_claim_as_fact")

        # 检查 7c：实测结论缺少测试条件/口径
        if claim.get("is_measured_result") and not claim.get("test_conditions"):
            problems.append({
                "rule": "measurement_conditions_missing",
                "claim_id": str(claim.get("claim_id") or ""),
                "message": f"实测结论缺少测试环境/数据规模等条件：{claim_text[:44]}",
                "excerpt": excerpt[:120],
            })
            claim_problems.append("measurement_conditions_missing")

        # 检查 7d：推断/设计结论必须保留未验证限制（安全、时间口径、稀有性/普遍性）
        limitations = list(claim.get("unverified_limitations") or [])
        qualified_risk = bool(
            (claim.get("is_inference") and not _has_hedge(excerpt))
            or (
                set(domain.split("|"))
                & {"security", "maturity", "rarity", "time_scope", "universality", "verification"}
                and not _has_hedge(excerpt)
                and not claim.get("verification_status") == "VERIFIED"
            )
        )
        if qualified_risk and limitations:
            problems.append({
                "rule": "semantic_limitation_missing",
                "claim_id": str(claim.get("claim_id") or ""),
                "message": f"结论缺少未验证限制：{limitations[0][:80]}",
                "excerpt": excerpt[:120],
            })
            claim_problems.append("semantic_limitation_missing")

        # 检查 7e：跨文章类型公共技术事实规则——统一技术 Claim 分类 + 按类型证据要求。
        # 所有文章类型共用同一套边界；带 hedge/否定/来源限定的分析会被 classify 与
        # check_evidence 内部放行，不会被判为错误。
        technical_type = str(claim.get("technical_claim_type") or "")
        if technical_type not in TECHNICAL_CLAIM_TYPES:
            technical_type = classify_technical_claim(
                claim, declared="", facts=evidence_facts
            )
        if technical_type in TECHNICAL_CLAIM_TYPES:
            tech_gaps = check_technical_evidence_requirements(
                claim, evidence_facts, technical_claim_type=technical_type
            )
            for gap in tech_gaps:
                req = TECHNICAL_CLAIM_EVIDENCE_REQUIREMENTS[technical_type]
                problems.append({
                    "rule": f"technical_{technical_type.lower()}_{gap}",
                    "rule_code": gap,
                    "claim_id": str(claim.get("claim_id") or ""),
                    "technical_claim_type": technical_type,
                    "message": f"[{technical_type}] {req['message']}：{claim_text[:44]}",
                    "excerpt": excerpt[:120],
                })
                claim_problems.append(gap)

        # 检查 8：没有来源的因果关系
        if any(marker in claim_text for marker in CAUSAL_MARKERS) and not has_benchmark:
            problems.append({
                "rule": "unsourced_causality",
                "claim_id": str(claim.get("claim_id") or ""),
                "message": f"因果关系缺少来源/测量证据：{claim_text[:44]}",
                "excerpt": excerpt[:120],
            })
            claim_problems.append("unsourced_causality")

        # 过度归因（证据范围越界）已在 verify_claim 落 evidence_gaps，这里显式列出
        for gap in claim.get("evidence_gaps") or []:
            if _is_common_technical_gap(gap):
                # 公共技术规则缺口已由 7e 统一输出，避免重复计数
                continue
            if "范围超出证据" in str(gap):
                problems.append({
                    "rule": "over_attribution",
                    "claim_id": str(claim.get("claim_id") or ""),
                    "message": str(gap)[:160],
                    "excerpt": excerpt[:120],
                })
                claim_problems.append("over_attribution")

        # UNSUPPORTED 的重要结论 → 要求修改或删除
        action = ""
        if verdict == "UNSUPPORTED":
            if claim.get("declared_claim_type") in ("DIRECT_FACT", "MEASURED_RESULT"):
                action = "delete"
            elif claim.get("conclusion_domain"):
                action = "delete"
            else:
                action = "modify"
            required_actions.append({
                "claim_id": str(claim.get("claim_id") or ""),
                "claim_text": claim_text[:160],
                "verdict": verdict,
                "action": action,
                "reason": "；".join(claim.get("evidence_gaps") or ["证据不足"])[:200],
            })
        elif verdict == "INFERENCE" and claim.get("hedging_required") and not _has_hedge(excerpt):
            action = "hedge"

        review_claims.append({
            "claim_id": str(claim.get("claim_id") or ""),
            "claim_text": claim_text[:200],
            "excerpt": excerpt[:160],
            "verdict": verdict,
            "claim_type": claim.get("claim_type"),
            "technical_claim_type": claim.get("technical_claim_type") or technical_type,
            "verification_status": claim.get("verification_status"),
            "conclusion_domain": domain,
            "evidence": evidence,
            "problems": claim_problems,
            "required_action": action,
            "hedging_required": bool(claim.get("hedging_required")),
            "background_knowledge": bool(claim.get("background_knowledge")),
            "original_fact": claim.get("original_fact") or "",
            "fact_source": claim.get("fact_source") or "",
            "is_readme_claim": bool(claim.get("is_readme_claim")),
            "is_measured_result": bool(claim.get("is_measured_result")),
            "is_inference": bool(claim.get("is_inference")),
            "test_conditions": list(claim.get("test_conditions") or []),
            "has_test_conditions": bool(claim.get("has_test_conditions")),
            "unverified_limitations": list(claim.get("unverified_limitations") or []),
            "semantic_qualification": claim.get("semantic_qualification") or {},
            "derivation": derivation.get("detail") or [],
        })

    # 检查 9：参考来源支撑
    reference_problems = _reference_support(claim_list, facts, normalized_sources)
    problems.extend(reference_problems)

    # 检查 9b：跨文章类型公共技术事实规则——全文句子级违规检测（10 条规则）。
    # 对没有进入 Claim 的典型错误（如「CPU Ready 代表全部初始化完成」「Rust 没有 GC
    # 所以内存分配都在编译期确定」）也能定位；带证据边界的分析自动放行。
    technical_violations = detect_technical_fact_violations(
        content, facts, claims=review_claims
    )
    for violation in technical_violations:
        problems.append({
            "rule": violation["rule"],
            "rule_code": violation["rule"],
            "technical_claim_type": violation["technical_claim_type"],
            "message": violation["message"],
            "excerpt": violation["excerpt"][:120],
            "position": violation["position"],
        })

    # 检查 10a：重要事实遗漏（已核实事实从未进入正文）
    coverage = check_fact_coverage(
        content,
        facts,
        normalized_sources,
        material_text=material_text,
        manual_title=manual_title,
    )
    omitted = [
        item
        for item in coverage.get("unreferenced_facts") or []
        if item.get("verification_status") in ("VERIFIED", "PARTIALLY_VERIFIED")
    ]
    for item in omitted:
        problems.append({
            "rule": "important_fact_omitted",
            "message": f"重要事实未在正文中出现：{item['fact_text'][:60]}",
            "fact_id": item["fact_id"],
        })

    # 检查 10b：前后矛盾
    contradictions = detect_claim_conflicts(claim_list, content, facts=facts)

    unsupported_important = [a for a in required_actions if a["action"] in ("delete", "modify")]
    blocking = any(
        p["rule"] in ("code_path_missing", "line_content_mismatch", "line_out_of_range",
                       "calculation_error", "inference_as_fact", "unsourced_causality",
                       "reference_missing_path", "reference_missing_url")
        for p in problems
    ) or bool(technical_violations)

    return {
        "ok": not (unsupported_important or blocking),
        "verdicts": verdict_counter,
        "claims": review_claims,
        "problems": problems[:60],
        "required_actions": required_actions[:20],
        "inference_hedging_required": inference_hedging[:20],
        "omitted_facts": omitted[:20],
        "contradictions": contradictions[:20],
        "reference_problems": reference_problems[:20],
        "technical_violations": technical_violations[:20],
        "technical_claim_type_counts": {
            ctype: sum(
                1 for c in review_claims if c.get("technical_claim_type") == ctype
            )
            for ctype in TECHNICAL_CLAIM_TYPES
        },
        "metrics": {
            "claims_total": len(review_claims),
            "verified": verdict_counter["VERIFIED"],
            "inference": verdict_counter["INFERENCE"],
            "unsupported": verdict_counter["UNSUPPORTED"],
            "problems": len(problems),
            "required_actions": len(required_actions),
            "omitted_facts": len(omitted),
            "contradictions": len(contradictions),
            "technical_violations": len(technical_violations),
        },
        "summary": (
            f"技术审查：{verdict_counter['VERIFIED']} 条已验证 / "
            f"{verdict_counter['INFERENCE']} 条推断 / "
            f"{verdict_counter['UNSUPPORTED']} 条无证据，"
            f"问题 {len(problems)} 处，要求处理 {len(required_actions)} 条结论"
        ),
    }
