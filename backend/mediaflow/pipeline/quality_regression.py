"""阶段级质量回归定位：真实文章问题检测、Claim 前后变化与首次引入阶段。

该模块是确定性审计层，不调用模型：
- 检测五类真实文章质量风险（暖缓存=第二次打开、WASM 沙箱=安全保证、
  README 声称=实际验证、窗口打开时间=项目就绪时间、Benchmark 复现入口=同类少见）；
- 每次阶段执行保存 before/after 质量快照、Claim 变化、问题新增/修复；
- final_validation 聚合所有阶段 trace，定位问题首次出现与重新引入的阶段，
  并关联当时实际生效的 Prompt 版本（文件 vs 数据库）。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from mediaflow.pipeline.benchmark_research import (
    detect_architecture_overreach,
    detect_metric_confusion,
)
from mediaflow.pipeline.claims import (
    HEDGE_MARKERS,
    RARITY_MARKERS,
    SECURITY_GUARANTEE_MARKERS,
    build_claim_report,
)
from mediaflow.pipeline.fact_evidence import claim_supported_by_text, fact_claim_type_hint
from mediaflow.pipeline.technical_fact_rules import detect_technical_fact_violations

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;\n])")
_SPACE_RE = re.compile(r"\s+")
_TIME_EXPR_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:毫秒|ms|秒|s|分钟)\b", re.IGNORECASE)

WARM_CACHE_MARKERS = ("暖缓存", "热缓存", "warm cache", "warm-cache")
WARM_MECHANISM_MARKERS = (
    "第二次打开", "第二次启动", "二次打开", "二次启动", "再次打开", "再次启动",
    "second open", "second launch", "后续打开", "下一次打开",
)
SANDBOX_MARKERS = ("WebAssembly", "WASM", "wasm", "沙箱", "sandbox")
READINESS_MARKERS = (
    "就绪时间", "项目就绪", "索引就绪", "可检索时间", "启动完成", "可用时间",
    "即可就绪", "即可使用", "即可检索", "可以检索", "开始检索", "可检索",
    "ready time", "index ready", "ready to search",
)
WINDOW_OPEN_MARKERS = (
    "窗口启动", "窗口打开", "开窗时间", "开窗耗时", "窗口耗时", "打开窗口",
    "窗口打开耗时", "窗口启动耗时", "window launch", "window open",
)
BENCHMARK_REPRO_MARKERS = (
    "复现入口", "复现脚本", "复现示例", "可复现", "benchmark", "Benchmark",
    "基准测试", "性能测试", "基准数据", "复现步骤",
)
RARITY_EXTENDED = tuple(dict.fromkeys((*RARITY_MARKERS, "很少见", "罕有", "少见")))

_VERIFICATION_CLAIM_MARKERS = (
    "已经过实际验证", "实际验证", "已验证", "验证通过", "源码验证", "源码已验证",
    "实测确认", "实际测试", "已经验证", "已经测试", "成熟产品", "成熟可用",
    "生产可用", "产品能力", "可用产品能力", "稳定可用", "正式可用",
)
_SECURITY_EVIDENCE_MARKERS = (
    "安全审计", "渗透测试", "security audit", "penetration test", "沙箱逃逸",
    "sandbox escape", "安全测试", "security test", "威胁模型", "threat model",
    "cve-", "漏洞修复", "安全认证", "security review",
)
_COMPARATIVE_EVIDENCE_MARKERS = (
    "横向对比", "同类项目对比", "竞品对比", "对比了", "调研了", "市场调研",
    "survey", "comparison of similar", "compared with",
)
_NEGATION_MARKERS = (
    "不能把", "不能将", "不应把", "不可把", "别把", "不等于", "并非", "不是",
    "不代表", "未给出", "没有给出", "未说明", "没有说明", "未提供", "无法确认",
    "无法据此", "不能据此", "并不能", "尚未", "未验证", "不能证明", "区分",
    "不能保证", "无法保证", "不能确保", "不足以", "没有同类项目对比", "缺少横向",
    "没有对比", "无法判断", "不能判断", "未经", "未经过", "没有安全审计",
)

ISSUE_DEFINITIONS: dict[str, dict[str, str]] = {
    "warm_cache_as_second_open": {
        "category": "mechanism_detail",
        "severity": "high",
        "message": "把暖缓存/热缓存直接解释为第二次打开，超出素材可确认的机制范围",
    },
    "wasm_sandbox_as_security_guarantee": {
        "category": "security",
        "severity": "high",
        "message": "把 WebAssembly/沙箱描述为安全保证，缺少安全审计或测试证据",
    },
    "readme_claim_as_verified": {
        "category": "maturity",
        "severity": "high",
        "message": "把 README/项目自述的能力写成已实际验证或成熟产品能力",
    },
    "window_open_as_ready_time": {
        "category": "time_scope",
        "severity": "high",
        "message": "把窗口打开/启动时间混同为项目就绪或可检索时间",
    },
    "benchmark_entry_as_rarity": {
        "category": "rarity",
        "severity": "high",
        "message": "从存在 Benchmark 复现入口推导同类项目很少见，缺少横向对比证据",
    },
    "unsupported_security_claim": {
        "category": "security",
        "severity": "high",
        "message": "安全/隔离保证结论缺少安全审计或测试证据",
    },
    "unsupported_maturity_claim": {
        "category": "maturity",
        "severity": "high",
        "message": "成熟度/生产可用结论缺少独立验证证据",
    },
    "unsupported_rarity_claim": {
        "category": "rarity",
        "severity": "high",
        "message": "跨项目稀有性/领先性结论缺少同类项目对比证据",
    },
    "unsupported_mechanism_claim": {
        "category": "mechanism_detail",
        "severity": "high",
        "message": "具体机制细节缺少素材证据，不能写成确定实现",
    },
    "technical_unsupported_claim": {
        "category": "technical_review",
        "severity": "high",
        "message": "技术审查判定为 UNSUPPORTED 的重要结论",
    },
    "technical_inference_unhedged": {
        "category": "technical_review",
        "severity": "medium",
        "message": "技术审查要求推断结论使用明确的不确定措辞",
    },
    "cross_type_technical_fact_violation": {
        "category": "technical_fact",
        "severity": "high",
        "message": "违反跨文章类型公共技术事实规则（所有文章类型适用）",
    },
    "benchmark_metric_confusion": {
        "category": "benchmark",
        "severity": "high",
        "message": "把不同 Benchmark 指标等同/互换（窗口/Ready/CPU 时间/USS/空闲 CPU/退出时间口径不同）",
    },
    "architecture_evidence_overreach": {
        "category": "architecture",
        "severity": "high",
        "message": "把 README/Cargo manifest/Topics 当成实现证据或架构证明",
    },
}

CRITICAL_ISSUE_CODES = frozenset(ISSUE_DEFINITIONS)


def _compact(text: str) -> str:
    return _SPACE_RE.sub("", str(text or "")).lower()


def _sentence_list(content: str) -> list[str]:
    result: list[str] = []
    for part in _SENTENCE_SPLIT_RE.split(content or ""):
        sentence = part.strip().strip("#*- ").strip()
        if len(sentence) >= 8:
            result.append(sentence)
    return result


def _fact_corpus(facts: list[dict] | None) -> str:
    chunks: list[str] = []
    for fact in facts or []:
        if not isinstance(fact, dict):
            continue
        chunks.append(
            " ".join(
                str(fact.get(key) or "")
                for key in ("fact_text", "source_excerpt", "source_title", "verification_note")
            )
        )
    return " ".join(chunks).lower()


def _has_any(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in (text or "") for marker in markers)


def _has_hedge(text: str) -> bool:
    return _has_any(text, HEDGE_MARKERS)


def _documentation_fact(fact: dict) -> bool:
    evidence_type = str(fact.get("evidence_type") or "").upper()
    return evidence_type in ("README", "DOCUMENTATION", "BLOG", "MANUAL_INPUT") or (
        fact_claim_type_hint(fact) == "SOURCE_CLAIM"
    )


def _supporting_facts(sentence: str, facts: list[dict]) -> list[dict]:
    matched: list[dict] = []
    for fact in facts:
        fact_text = str(fact.get("fact_text") or "")
        if not fact_text:
            continue
        supported, ratio = claim_supported_by_text(fact_text, sentence)
        if supported or ratio >= 0.3:
            matched.append(fact)
    return matched


def _negated(text: str) -> bool:
    return _has_any(text, _NEGATION_MARKERS)


def _define_issue(code: str, sentence: str, index: int, **extra: Any) -> dict[str, Any]:
    definition = ISSUE_DEFINITIONS[code]
    excerpt = sentence.strip()[:240]
    issue_id = f"{code}:{hashlib.sha1(_compact(excerpt).encode()).hexdigest()[:10]}"
    return {
        "issue_id": issue_id,
        "code": code,
        "issue_type": code,
        "category": definition["category"],
        "severity": definition["severity"],
        "message": definition["message"],
        "excerpt": excerpt,
        "position": index,
        "source": extra.pop("source", "deterministic_quality_scan"),
        **extra,
    }


def detect_quality_issues(
    content: str,
    facts: list[dict] | None = None,
    sources: list[dict] | None = None,
    *,
    claims: list[dict] | None = None,
    claim_report: dict | None = None,
) -> list[dict[str, Any]]:
    """扫描文章中的五类真实质量风险，并补充通用风险领域结论。"""
    facts = [f for f in (facts or []) if isinstance(f, dict)]
    corpus = _fact_corpus(facts)
    issues: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(code: str, sentence: str, index: int, **extra: Any) -> None:
        issue = _define_issue(code, sentence, index, **extra)
        if issue["issue_id"] in seen:
            return
        seen.add(issue["issue_id"])
        issues.append(issue)

    for index, sentence in enumerate(_sentence_list(content)):
        lowered = sentence.lower()
        # 1) 暖缓存 = 第二次打开：只有素材明确给出该机制时才算有依据。
        if _has_any(lowered, WARM_CACHE_MARKERS) and _has_any(lowered, WARM_MECHANISM_MARKERS):
            supported = _has_any(corpus, WARM_MECHANISM_MARKERS) and _has_any(corpus, WARM_CACHE_MARKERS)
            if not _negated(sentence) and not supported:
                add("warm_cache_as_second_open", sentence, index)
        # 2) WebAssembly/沙箱 = 安全保证：需要安全审计/测试证据，而非仅有实现或方案。
        if _has_any(lowered, SANDBOX_MARKERS) and _has_any(sentence, SECURITY_GUARANTEE_MARKERS):
            supported = _has_any(corpus, _SECURITY_EVIDENCE_MARKERS)
            if not _negated(sentence) and not supported:
                add("wasm_sandbox_as_security_guarantee", sentence, index)
        # 3) README/项目自述 = 已实际验证：README 自身不是源码/实测验证。
        if _has_any(sentence, _VERIFICATION_CLAIM_MARKERS) and not _negated(sentence):
            supporting = _supporting_facts(sentence, facts)
            doc_only = bool(supporting) and all(_documentation_fact(f) for f in supporting)
            if (
                _has_any(sentence, ("README", "readme", "项目文档", "项目自述", "项目声称", "官方说明"))
                or doc_only
            ):
                add("readme_claim_as_verified", sentence, index)
        # 4) 窗口打开时间 = 项目就绪时间。
        if _has_any(sentence, WINDOW_OPEN_MARKERS) and _has_any(sentence, READINESS_MARKERS):
            if not _negated(sentence) and not _has_any(corpus, _COMPARATIVE_EVIDENCE_MARKERS):
                add("window_open_as_ready_time", sentence, index)
        elif (
            _has_any(sentence, READINESS_MARKERS)
            and _TIME_EXPR_RE.search(sentence)
            and (
                re.search(r"(未给出|没有给出|未说明|没有说明|未提供|缺少)[^。；]{0,16}就绪", corpus)
                or (
                    _has_any(corpus, WINDOW_OPEN_MARKERS)
                    and not re.search(r"(就绪|可检索|可用)[^。；]{0,12}\d+(?:\.\d+)?\s*(?:秒|ms)", corpus)
                )
            )
        ):
            if not _negated(sentence):
                add("window_open_as_ready_time", sentence, index)
        # 5) Benchmark 复现入口 = 同类项目很少见：需要横向比较证据。
        if _has_any(sentence, RARITY_EXTENDED) and (
            _has_any(sentence, BENCHMARK_REPRO_MARKERS)
            or _has_any(sentence, ("同类项目", "开源项目", "市面上", "同类产品"))
        ):
            comparative = _has_any(corpus, _COMPARATIVE_EVIDENCE_MARKERS)
            if not _negated(sentence) and not comparative:
                add("benchmark_entry_as_rarity", sentence, index)

    # 通用 Claim 风险：模型给出的候选结论若仍在正文中表现为确定语气，补充对应风险。
    report = claim_report
    if report is None:
        report = build_claim_report(content, claims or [], facts, sources, derived=not claims)
    # 跨文章类型公共技术事实规则：所有文章类型共用同一批技术事实边界检测，
    # 结果作为 quality_scan 问题进入 quality_review issue_records，再传给 quality_revise。
    for violation in detect_technical_fact_violations(content, facts, claims=claims):
        code = "cross_type_technical_fact_violation"
        detail = _define_issue(
            code,
            str(violation.get("excerpt") or ""),
            int(violation.get("position") or 0),
            source="technical_fact_rules",
        )
        detail["code"] = str(violation.get("rule") or code)
        detail["issue_type"] = detail["code"]
        detail["technical_claim_type"] = violation.get("technical_claim_type") or ""
        detail["message"] = str(violation.get("message") or detail["message"])
        detail["issue_id"] = f"{detail['code']}:{hashlib.sha1(_compact(detail['excerpt']).encode()).hexdigest()[:10]}"
        if detail["issue_id"] in seen:
            continue
        seen.add(detail["issue_id"])
        issues.append(detail)

    # Benchmark 指标口径与架构证据边界：确定性检测指标互换/等同与 README/manifest 过度推断。
    for detector, base_code in (
        (detect_metric_confusion, "benchmark_metric_confusion"),
        (detect_architecture_overreach, "architecture_evidence_overreach"),
    ):
        for violation in detector(content):
            detail = _define_issue(
                base_code,
                str(violation.get("excerpt") or ""),
                int(violation.get("position") or 0),
                source="benchmark_research",
            )
            detail["code"] = str(violation.get("rule") or base_code)
            detail["issue_type"] = detail["code"]
            detail["message"] = str(violation.get("message") or detail["message"])
            if violation.get("metric_name"):
                detail["metric_name"] = violation["metric_name"]
            detail["issue_id"] = f"{detail['code']}:{hashlib.sha1(_compact(detail['excerpt']).encode()).hexdigest()[:10]}"
            if detail["issue_id"] in seen:
                continue
            seen.add(detail["issue_id"])
            issues.append(detail)

    for claim in report.get("claims") or []:
        text = str(claim.get("claim_text") or "")
        domains = str(claim.get("conclusion_domain") or "").split("|")
        if not text or not any(domains):
            continue
        if _has_hedge(text) or claim.get("verification_status") == "VERIFIED":
            continue
        declared = str(claim.get("declared_claim_type") or claim.get("claim_type") or "")
        if declared not in ("DIRECT_FACT", "MEASURED_RESULT", "SOURCE_CLAIM"):
            continue
        index = int(claim.get("position") or 0)
        if "security" in domains:
            add("unsupported_security_claim", text, index, claim_id=claim.get("claim_id") or "")
        if "maturity" in domains:
            add("unsupported_maturity_claim", text, index, claim_id=claim.get("claim_id") or "")
        if "rarity" in domains:
            add("unsupported_rarity_claim", text, index, claim_id=claim.get("claim_id") or "")
        if "mechanism_detail" in domains:
            add("unsupported_mechanism_claim", text, index, claim_id=claim.get("claim_id") or "")
    return issues


def _claim_summary(claim: dict) -> dict[str, Any]:
    return {
        "claim_id": str(claim.get("claim_id") or ""),
        "claim_text": str(claim.get("claim_text") or "")[:200],
        "claim_type": str(claim.get("claim_type") or ""),
        "declared_claim_type": str(claim.get("declared_claim_type") or ""),
        "verification_status": str(claim.get("verification_status") or ""),
        "conclusion_domain": str(claim.get("conclusion_domain") or ""),
        "evidence_ids": list(claim.get("evidence_ids") or []),
        "hedging_required": bool(claim.get("hedging_required")),
        "evidence_gaps": [str(gap) for gap in (claim.get("evidence_gaps") or [])[:5]],
    }


def build_quality_snapshot(
    content: str,
    facts: list[dict] | None = None,
    sources: list[dict] | None = None,
    *,
    stage: str = "",
    claims: list[dict] | None = None,
    claim_report: dict | None = None,
) -> dict[str, Any]:
    """确定性质量快照：派生 Claim + 风险问题，供阶段前后对比。"""
    facts = [f for f in (facts or []) if isinstance(f, dict)]
    report = claim_report or build_claim_report(
        content, claims or [], facts, sources, derived=not bool(claims)
    )
    raw_claims = report.get("claims") or []
    issues = detect_quality_issues(
        content, facts, sources, claims=raw_claims, claim_report=report
    )
    return {
        "stage": stage,
        "content_hash": hashlib.sha256((content or "").encode()).hexdigest(),
        "content_chars": len(content or ""),
        "claims": [_claim_summary(item) for item in raw_claims[:40]],
        "claim_counts": {
            "total": len(raw_claims),
            "important": int(report.get("important_claims") or 0),
            "unverified": len(report.get("unverified_claims") or []),
            "conflicts": len(report.get("conflicts") or []),
            "certainty_violations": len(report.get("certainty_violations") or []),
        },
        "issues": issues,
        "issue_codes": sorted({item["code"] for item in issues}),
    }


def _claim_key(item: dict) -> str:
    return _compact(str(item.get("claim_text") or ""))


def _diff_claims(before: list[dict], after: list[dict]) -> dict[str, Any]:
    before_by_key = {_claim_key(item): item for item in before}
    after_by_key = {_claim_key(item): item for item in after}
    added = [after_by_key[key] for key in after_by_key if key not in before_by_key]
    removed = [before_by_key[key] for key in before_by_key if key not in after_by_key]
    changed: list[dict[str, Any]] = []
    for key in before_by_key.keys() & after_by_key.keys():
        old = before_by_key[key]
        new = after_by_key[key]
        if (
            old.get("claim_type") != new.get("claim_type")
            or old.get("verification_status") != new.get("verification_status")
            or old.get("conclusion_domain") != new.get("conclusion_domain")
        ):
            changed.append({"before": old, "after": new})
    return {
        "added": added[:20],
        "removed": removed[:20],
        "changed": changed[:20],
        "counts": {
            "before": len(before),
            "after": len(after),
            "added": len(added),
            "removed": len(removed),
            "changed": len(changed),
        },
    }


def build_stage_quality_trace(
    stage_key: str,
    before_content: str,
    after_content: str,
    facts: list[dict] | None = None,
    sources: list[dict] | None = None,
    *,
    prompt_meta: dict[str, Any] | None = None,
    extra_after_issues: list[dict[str, Any]] | None = None,
    extra_after_snapshot: dict[str, Any] | None = None,
    attempted_after_content: str | None = None,
    reverted: bool = False,
) -> dict[str, Any]:
    """记录单个阶段前后的 Claim/问题变化；before/after 都是确定性快照。"""
    before = build_quality_snapshot(before_content, facts, sources, stage=f"{stage_key}:before")
    after = build_quality_snapshot(after_content, facts, sources, stage=f"{stage_key}:after")
    if extra_after_issues:
        existing = {item["issue_id"] for item in after["issues"]}
        for item in extra_after_issues:
            if isinstance(item, dict) and item.get("issue_id") not in existing:
                after["issues"].append(item)
                existing.add(item.get("issue_id"))
        after["issue_codes"] = sorted({item["code"] for item in after["issues"]})
    if extra_after_snapshot:
        after["extra"] = extra_after_snapshot
    before_by_id = {item["issue_id"]: item for item in before["issues"]}
    after_by_id = {item["issue_id"]: item for item in after["issues"]}
    introduced = [after_by_id[i] for i in after_by_id if i not in before_by_id]
    fixed = [before_by_id[i] for i in before_by_id if i not in after_by_id]
    persisting = [after_by_id[i] for i in after_by_id if i in before_by_id]
    claim_changes = _diff_claims(before["claims"], after["claims"])
    claim_changes["issues"] = {
        "introduced": [item["code"] for item in introduced],
        "fixed": [item["code"] for item in fixed],
        "persisting": [item["code"] for item in persisting],
        "before_codes": list(before["issue_codes"]),
        "after_codes": list(after["issue_codes"]),
    }
    trace: dict[str, Any] = {
        "stage": stage_key,
        "content_changed": _compact(before_content) != _compact(after_content),
        "reverted": bool(reverted),
        "before": before,
        "after": after,
        "introduced_issues": introduced,
        "fixed_issues": fixed,
        "persisting_issues": persisting,
        "claim_changes": claim_changes,
        "prompt": dict(prompt_meta or {}),
    }
    if attempted_after_content is not None:
        attempted = build_quality_snapshot(
            attempted_after_content, facts, sources, stage=f"{stage_key}:attempted_after"
        )
        trace["attempted_after"] = attempted
        trace["attempted_introduced_codes"] = sorted(
            set(attempted["issue_codes"]) - set(before["issue_codes"])
        )
    return trace


def summarize_quality_regression(traces: list[dict[str, Any]]) -> dict[str, Any]:
    """聚合阶段 trace：每个问题首次出现/重新引入阶段 + 每阶段 Claim 变化。"""
    ordered = [trace for trace in traces or [] if isinstance(trace, dict) and trace.get("stage")]
    records: dict[str, dict[str, Any]] = {}
    stage_summaries: list[dict[str, Any]] = []
    previous_codes: set[str] = set()
    for trace in ordered:
        stage = str(trace.get("stage") or "")
        before_codes = set((trace.get("before") or {}).get("issue_codes") or [])
        after_codes = set((trace.get("after") or {}).get("issue_codes") or [])
        attempted_codes = set((trace.get("attempted_after") or {}).get("issue_codes") or [])
        after_issues = {
            item["code"]: item for item in ((trace.get("after") or {}).get("issues") or [])
            if isinstance(item, dict) and item.get("code")
        }
        attempted_issues = {
            item["code"]: item for item in ((trace.get("attempted_after") or {}).get("issues") or [])
            if isinstance(item, dict) and item.get("code")
        }
        prompt = trace.get("prompt") or {}
        for code in sorted(after_codes | attempted_codes):
            issue = after_issues.get(code) or attempted_issues.get(code) or {}
            existed = code in records
            rec = records.get(code)
            if rec is None:
                rec = {
                    "code": code,
                    "issue_type": code,
                    "category": issue.get("category") or "",
                    "severity": issue.get("severity") or "medium",
                    "message": issue.get("message") or "",
                    "excerpt": issue.get("excerpt") or "",
                    "first_seen_stage": stage,
                    "introduced_stages": [],
                    "reintroduced_stages": [],
                    "attempted_introduced_stages": [],
                    "attempted_reintroduced_stages": [],
                    "guard_reverted_stages": [],
                    "fixed_stage": "",
                    "stages_present": [],
                    "status": "open",
                    "prompt_at_first_seen": prompt,
                }
                records[code] = rec
            if code not in rec["stages_present"] and code in after_codes:
                rec["stages_present"].append(stage)
            if code in attempted_codes and code not in after_codes:
                # 阶段尝试改写引入了该问题，但被本阶段守卫回退
                if stage not in rec["attempted_introduced_stages"]:
                    rec["attempted_introduced_stages"].append(stage)
                if stage not in rec["guard_reverted_stages"]:
                    rec["guard_reverted_stages"].append(stage)
                if existed and (
                    code not in previous_codes
                    or rec.get("fixed_stage")
                    or rec.get("status") == "fixed"
                ):
                    if stage not in rec["attempted_reintroduced_stages"]:
                        rec["attempted_reintroduced_stages"].append(stage)
            if code in after_codes:
                if code not in before_codes and stage not in rec["introduced_stages"]:
                    rec["introduced_stages"].append(stage)
                    if existed and (code not in previous_codes or rec["fixed_stage"]):
                        if stage not in rec["reintroduced_stages"]:
                            rec["reintroduced_stages"].append(stage)
                rec["last_seen_stage"] = stage
                rec["excerpt"] = issue.get("excerpt") or rec["excerpt"]
                rec["message"] = issue.get("message") or rec["message"]
                rec["status"] = "reintroduced" if rec["reintroduced_stages"] else "open"
        for code in sorted(previous_codes - after_codes):
            rec = records.get(code)
            if rec is not None:
                rec["status"] = "fixed"
                rec["fixed_stage"] = stage
                rec["last_seen_stage"] = stage
        previous_codes = after_codes
        claim_changes = trace.get("claim_changes") or {}
        stage_summaries.append({
            "stage": stage,
            "content_changed": bool(trace.get("content_changed")),
            "reverted": bool(trace.get("reverted")),
            "before_issue_codes": sorted(before_codes),
            "after_issue_codes": sorted(after_codes),
            "attempted_issue_codes": sorted(attempted_codes),
            "introduced_codes": sorted(after_codes - before_codes),
            "fixed_codes": sorted(before_codes - after_codes),
            "claim_changes": claim_changes,
            "prompt": {
                key: prompt.get(key)
                for key in (
                    "template_key", "template_version", "prompt_hash", "active_source",
                    "db_version", "db_hash", "db_content_hash", "file_hash",
                    "file_content_hash", "sync_status", "database_overrides_file",
                )
                if key in prompt and prompt.get(key) not in (None, "")
            },
        })
    # 最终仍存在但只被尝试引入又回退的问题，不标为 open。
    if ordered:
        final_codes = set((ordered[-1].get("after") or {}).get("issue_codes") or [])
        for code, rec in records.items():
            if rec.get("status") == "fixed" and not rec.get("attempted_introduced_stages"):
                continue
            if code in final_codes:
                rec["status"] = "reintroduced" if rec["reintroduced_stages"] else "open"
            elif rec["attempted_introduced_stages"]:
                rec["status"] = "blocked_reverted"
            elif rec.get("status") != "fixed":
                rec["status"] = "fixed"
    issues = sorted(records.values(), key=lambda item: (item["first_seen_stage"], item["code"]))
    prompt_provenance = {
        item["stage"]: item["prompt"] for item in stage_summaries if item.get("prompt")
    }
    return {
        "issues": issues,
        "open_issues": [
            item for item in issues if item.get("status") in ("open", "reintroduced")
        ],
        "blocked_reverted_issues": [
            item for item in issues if item.get("status") == "blocked_reverted"
        ],
        "stages": stage_summaries,
        "claim_changes": [
            {"stage": item["stage"], "claim_changes": item["claim_changes"]}
            for item in stage_summaries
        ],
        "prompt_provenance": prompt_provenance,
        "summary": (
            f"阶段 {len(stage_summaries)} 个，问题 {len(issues)} 个，"
            f"未关闭 {len([i for i in issues if i.get('status') in ('open', 'reintroduced')])} 个，"
            f"被守卫回退 {len([i for i in issues if i.get('status') == 'blocked_reverted'])} 个"
        ),
    }


def technical_review_issues(report: dict[str, Any]) -> list[dict[str, Any]]:
    """把技术审查的 required_actions / hedging 要求转成阶段 trace 问题记录。"""
    issues: list[dict[str, Any]] = []
    for index, action in enumerate((report or {}).get("required_actions") or []):
        if not isinstance(action, dict):
            continue
        text = str(action.get("claim_text") or "")
        if not text:
            continue
        issue = _define_issue("technical_unsupported_claim", text, index, **{})
        issue["claim_id"] = action.get("claim_id") or ""
        issue["verdict"] = action.get("verdict") or "UNSUPPORTED"
        issue["reason"] = action.get("reason") or ""
        issues.append(issue)
    for index, item in enumerate((report or {}).get("inference_hedging_required") or []):
        if not isinstance(item, dict):
            continue
        text = str(item.get("claim_text") or "")
        if not text:
            continue
        issue = _define_issue("technical_inference_unhedged", text, index, **{})
        issue["claim_id"] = item.get("claim_id") or ""
        issues.append(issue)
    return issues
