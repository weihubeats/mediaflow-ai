"""DeAI 事实保护：改写不得删除技术细节、数据、代码或关键论证。

与 `detect_risky_deai_introductions`（禁止新增无来源数字/因果结论）互补：
- `compare_snapshots` 保护数字、版本号、日期、URL、代码、行内代码、命令、引用、表格与标题层级；
- 额外观测关键论证句、代码/路径标识符与 :::opinion 作者观点块，防止去 AI 味时被删掉；
- 失败时调用方回退该段原文，而不是把缺失技术细节的「更像人写的」文本写回文章。
"""

from __future__ import annotations

import difflib
import re
from typing import Any

from mediaflow.deai.snapshot import compare_snapshots, extract_snapshot

_SENTENCE_RE = re.compile(r"(?<=[。！？!?；;])|\n+")
_PROVENANCE_MARKERS = (
    "README", "readme", "项目自述", "项目自述", "项目声称", "作者声称", "自述", "声称",
    "项目文档", "官方说明", "文档说明", "文档提到",
)
_VERIFICATION_UPGRADE_MARKERS = (
    "源码已验证", "源码验证", "源码确认", "代码已验证", "代码验证", "源码级验证",
    "实测验证", "实测确认", "经过实测", "实际测试", "已验证", "验证通过", "已确认可用",
    "源码已经确认",
)
_HEDGE_MARKERS = (
    "可能", "也许", "或许", "大约", "大概", "推测", "推断", "估计", "似乎", "看起来",
    "尚未核实", "未核实", "尚未确认", "待验证", "仍需验证", "无法确认", "不确定",
    "不一定", "仅供参考", "从现有信息看", "从现有实现看",
)
_CERTAINTY_UPGRADE_MARKERS = (
    "一定", "必然", "确实", "已经", "能够", "可以", "证明", "说明", "支持", "适合",
    "实现", "完全", "保证", "显著", "稳定", "已实现", "已支持", "实测",
    # 事实分层：把推断/观点升级为安全保证、成熟产品、跨项目稀有性结论
    "安全保证", "让用户放心", "安全可靠", "成熟产品", "成熟可靠", "生产可用",
    "产品能力", "并不多见", "同类项目少见", "第二次打开", "实现原理是",
)
_NUMBER_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?(?:%|万|亿|GB|MB|KB|ms|s|倍|元)?")


def _numbers_set(text: str) -> set[str]:
    return {match.group(0) for match in _NUMBER_TOKEN_RE.finditer(text or "")}


def _best_sentence_match(sentence: str, candidates: list[str]) -> str:
    if not candidates:
        return ""
    sentence_numbers = _numbers_set(sentence)
    best = ""
    best_score = 0.0
    for candidate in candidates:
        shared = sentence_numbers & _numbers_set(candidate)
        score = _containment(sentence, candidate)
        if shared:
            score = max(score, 0.65)
        if score > best_score:
            best_score = score
            best = candidate
    return best if best_score >= 0.24 else ""


def detect_provenance_or_certainty_upgrade(original: str, revised: str) -> dict[str, Any]:
    """检查润色是否删除事实限定、把 README 声称升级为源码/实测验证，或把推断写成确定事实。"""
    original_sentences = _split_sentences(original or "")
    revised_sentences = _split_sentences(revised or "")
    revised_joined = revised or ""
    failures: list[str] = []
    qualifier_losses: list[dict[str, Any]] = []
    certainty_upgrades: list[dict[str, Any]] = []
    new_verification_markers: list[str] = []
    for marker in _VERIFICATION_UPGRADE_MARKERS:
        if marker in revised_joined and marker not in (original or ""):
            if marker not in new_verification_markers:
                new_verification_markers.append(marker)
    if new_verification_markers:
        failures.append(
            "润色新增源码/实测验证声明：" + "、".join(new_verification_markers[:4])
            + "（README/项目自述不能改写成源码已验证或实测确认）"
        )
    # 事实分层：安全保证 / 成熟度 / 稀有性 / 机制细节属于强确定性升级，不依赖句子匹配。
    # 只要原文没有、改写新增，就把 INFERENCE/OPINION 升级为确定事实的嫌疑拦截。
    _LAYER_UPGRADE_MARKERS = (
        "安全保证", "让用户放心", "安全可靠", "成熟可靠", "成熟产品", "生产可用",
        "产品能力", "并不多见", "同类项目少见", "实现原理是", "第二次打开",
    )
    new_layer_markers = [
        marker for marker in _LAYER_UPGRADE_MARKERS
        if marker in revised_joined and marker not in (original or "")
    ]
    if new_layer_markers:
        failures.append(
            "润色把推断/观点升级为确定结论：" + "、".join(new_layer_markers[:5])
            + "（安全保证/成熟度/稀有性/具体机制细节需保留措辞，不能写成确定事实）"
        )
    for sentence in original_sentences:
        matched = _best_sentence_match(sentence, revised_sentences)
        if not matched:
            # 整句删除不属于“升级”，交给 FactSnapshot / 事实复核处理
            continue
        had_provenance = any(marker in sentence for marker in _PROVENANCE_MARKERS)
        still_provenance = any(marker in matched for marker in _PROVENANCE_MARKERS)
        if had_provenance and not still_provenance:
            # 同义来源限定（README -> 项目文档/官方说明）视作保留；上面 markers 已覆盖。
            qualifier_losses.append({
                "original": sentence[:160],
                "revised": matched[:160],
            })
        had_hedge = any(marker in sentence for marker in _HEDGE_MARKERS)
        still_hedge = any(marker in matched for marker in _HEDGE_MARKERS)
        if had_hedge and not still_hedge and any(
            marker in matched for marker in _CERTAINTY_UPGRADE_MARKERS
        ):
            certainty_upgrades.append({
                "original": sentence[:160],
                "revised": matched[:160],
            })
    if qualifier_losses:
        failures.extend(
            f"事实来源限定被删除或弱化：{item['original'][:70]}"
            for item in qualifier_losses[:4]
        )
    if certainty_upgrades:
        failures.extend(
            f"推断/不确定措辞被改写成确定结论：{item['original'][:70]}"
            for item in certainty_upgrades[:4]
        )
    return {
        "blocked": bool(failures),
        "failures": list(dict.fromkeys(failures)),
        "qualifier_losses": qualifier_losses[:8],
        "certainty_upgrades": certainty_upgrades[:8],
        "new_verification_markers": new_verification_markers,
    }
_ARGUMENT_MARKERS = (
    "因此", "因为", "所以", "但是", "然而", "不过", "代价", "风险", "取舍", "权衡",
    "问题在于", "关键在于", "意味着", "说明", "取决于", "而非", "并不是", "而不是",
    "证据", "限制", "边界", "前提", "导致", "原因",
)
_TECH_MARKER_RE = re.compile(
    r"`[^`\n]+`|[A-Za-z0-9_]+(?:/[A-Za-z0-9_./-]+)+|\b\d[\d,]*(?:\.\d+)?(?:%|ms|MB|GB|KB|万|亿)?\b"
)
_TECH_DETAIL_RE = re.compile(
    r"支持|实现|接口|模块|数据库|缓存|兼容|配置|并发|异步|队列|索引|事务|协议|架构|"
    r"延迟|吞吐|内存|CPU|线程|调用|函数|源码|测试|基准|部署|调度|分区|写入|读取|"
    r"存储|查询|编译|运行|初始化|连接|认证|加密|压缩|流式|批处理"
)
# 防止去 AI 味误删技术说明（没有数字/代码但包含技术细节的句子同样属于保护区）
_BLOCK_MARKER_RE = re.compile(r"^\s*:::\s*(callout|opinion|info|warning|takeaway)\b", re.MULTILINE)
_BLOCK_END_RE = re.compile(r"^\s*:::\s*$", re.MULTILINE)


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def _bigrams(text: str) -> set[str]:
    clean = _clean_text(text)
    return {clean[i : i + 2] for i in range(len(clean) - 1)}


def _containment(needle: str, haystack: str) -> float:
    """原句 bi-gram 在改写文本中的覆盖率（容忍改写，但能发现整句被删）。"""
    left = _bigrams(needle)
    if not left:
        return 1.0
    right = _bigrams(haystack)
    if not right:
        return 0.0
    return len(left & right) / len(left)


def _split_sentences(text: str) -> list[str]:
    result: list[str] = []
    for part in _SENTENCE_RE.split(text or ""):
        clean = part.strip()
        if clean and not clean.startswith(("#", ":::", "```")):
            result.append(clean)
    return result


def _is_key_argument(sentence: str) -> bool:
    if len(_clean_text(sentence)) < 12:
        return False
    return (
        any(marker in sentence for marker in _ARGUMENT_MARKERS)
        or bool(_TECH_MARKER_RE.search(sentence))
        or bool(_TECH_DETAIL_RE.search(sentence))
    )


def check_deai_preservation(
    original: str,
    revised: str,
    *,
    key_claims: list[dict[str, Any]] | None = None,
    structure_policy: str = "preserve",
) -> dict[str, Any]:
    """检查改写是否保留了技术细节、数据、代码与关键论证。

    `structure_policy="restructure"` 仅用于项目推荐的整体重构：允许章节标题/顺序/
    合并/删除，但仍严格核对数字、版本、许可证、链接、代码、命令与作者观点块。
    """
    restructure = structure_policy == "restructure"
    before = extract_snapshot(original or "")
    after = extract_snapshot(revised or "")
    passed, failures, warnings = compare_snapshots(
        before,
        after,
        allow_structure=restructure,
        allow_tables=restructure,
        allow_blockquotes=restructure,
    )
    missing_details: list[dict[str, Any]] = []
    if before.numbers != after.numbers:
        # compare_snapshots 已写入数字丢失，这里补充结构化清单便于前端/测试定位
        after_numbers = set(after.numbers)
        missing_details.extend(
            {"kind": "number", "value": value}
            for value in before.numbers if value not in after_numbers
        )
    if before.inline_code != after.inline_code:
        after_codes = set(after.inline_code)
        missing_details.extend(
            {"kind": "inline_code", "value": value}
            for value in before.inline_code if value not in after_codes
        )
    if before.code_blocks != after.code_blocks:
        missing_details.extend(
            {"kind": "code_block", "value": value[:120]}
            for value in before.code_blocks if value not in after.code_blocks
        )
    after_licenses = {item.lower() for item in after.licenses}
    missing_details.extend(
        {"kind": "license", "value": value}
        for value in before.licenses if value.lower() not in after_licenses
    )
    for label, before_list, after_list in (
        ("url", before.urls, after.urls),
        ("command", before.commands, after.commands),
        ("version", before.versions, after.versions),
        ("date", before.dates, after.dates),
    ):
        after_set = set(after_list)
        missing_details.extend(
            {"kind": label, "value": value}
            for value in before_list if value not in after_set
        )

    # 保护作者观点块（:::opinion 等）：改表达不能把作者独立判断整块删掉；
    # 项目推荐结构重组允许删除/合并普通 callout，但作者 opinion 仍必须保留。
    before_blocks = _BLOCK_MARKER_RE.findall(original or "")
    after_blocks = _BLOCK_MARKER_RE.findall(revised or "")
    if restructure:
        if before_blocks.count("opinion") > after_blocks.count("opinion"):
            failures.append("作者 :::opinion 观点块被删除")
    else:
        if len(after_blocks) < len(before_blocks):
            failures.append(
                f"作者观点/结构化块缺失: 原有 {len(before_blocks)} 个，改写后 {len(after_blocks)} 个"
            )
        elif len(_BLOCK_END_RE.findall(revised or "")) < len(_BLOCK_END_RE.findall(original or "")):
            failures.append("结构化块闭合标记减少（可能存在未闭合或删除）")
        if before_blocks.count("opinion") > after_blocks.count("opinion"):
            failures.append("作者 :::opinion 观点块被删除")

    removed_arguments: list[dict[str, Any]] = []
    removed_claims: list[dict[str, Any]] = []
    if not restructure:
        original_sentences = _split_sentences(original or "")
        for sentence in original_sentences:
            if not _is_key_argument(sentence):
                continue
            overlap = _containment(sentence, revised or "")
            has_tech = bool(_TECH_MARKER_RE.search(sentence))
            # 保留技术细节或关键论证：改写可重排/精简，但整句核心信息不能消失
            threshold = 0.30 if has_tech else 0.24
            if overlap < threshold:
                removed_arguments.append({
                    "sentence": sentence[:160],
                    "overlap": round(overlap, 3),
                    "technical": has_tech,
                })
        if removed_arguments:
            # 去 AI 味/保留模式只能改表达：任何关键论证句被整句删除都回退原文
            for item in removed_arguments[:4]:
                failures.append(f"关键论证/技术细节疑似被删除：{item['sentence'][:70]}")

        # 可选：传入 Claim 文本时检查重要结论是否整体消失（允许改写和降调）
        for claim in key_claims or []:
            if not isinstance(claim, dict):
                continue
            text = str(claim.get("claim_text") or claim.get("text") or "").strip()
            if len(_clean_text(text)) < 12:
                continue
            # 只检查确实出现在当前改写段落里的 Claim，避免跨分块误报
            if _containment(text, original or "") < 0.45:
                continue
            overlap = _containment(text, revised or "")
            if overlap < 0.22:
                removed_claims.append({"claim_text": text[:160], "overlap": round(overlap, 3)})
        if removed_claims:
            # 去 AI 味阶段只改表达，不负责删除结论；任何传入的重要 Claim 整句消失都回退原文
            failures.extend(f"重要结论疑似被删除：{item['claim_text'][:70]}" for item in removed_claims[:2])

    # 长度骤降也是技术内容被删除的强信号（去除空白后 < 60%）；重组模式允许删章
    before_len = len(_clean_text(original))
    after_len = len(_clean_text(revised))
    if not restructure and before_len >= 60 and after_len < before_len * 0.6:
        failures.append(f"改写后正文长度骤降（{before_len} -> {after_len} 字），疑似丢失内容")

    return {
        "blocked": bool(failures),
        "passed": not failures,
        "structure_policy": "restructure" if restructure else "preserve",
        "failures": list(dict.fromkeys(failures)),
        "warnings": list(dict.fromkeys(warnings)),
        "missing_details": missing_details[:20],
        "removed_arguments": removed_arguments[:8],
        "removed_claims": removed_claims[:6],
        "before_chars": before_len,
        "after_chars": after_len,
        "similarity": round(
            difflib.SequenceMatcher(a=original or "", b=revised or "", autojunk=False).ratio(), 3
        ),
    }


def _snapshot_categories(snapshot) -> dict[str, list[str]]:
    return {
        "numbers": list(snapshot.numbers),
        "versions": list(snapshot.versions),
        "dates": list(snapshot.dates),
        "urls": list(snapshot.urls),
        "images": list(snapshot.images),
        "code_blocks": list(snapshot.code_blocks),
        "inline_code": list(snapshot.inline_code),
        "commands": list(snapshot.commands),
        "licenses": list(snapshot.licenses),
    }


def _snapshot_delta(before, after) -> dict[str, Any]:
    before_map = _snapshot_categories(before)
    after_map = _snapshot_categories(after)
    missing: dict[str, list[str]] = {}
    added: dict[str, list[str]] = {}
    for category, before_values in before_map.items():
        if category == "licenses":
            after_set = {item.lower() for item in after_map[category]}
            before_set = {item.lower() for item in before_values}
            missing_values = [item for item in before_values if item.lower() not in after_set]
            added_values = [item for item in after_map[category] if item.lower() not in before_set]
        else:
            after_set = set(after_map[category])
            before_set = set(before_values)
            missing_values = [item for item in before_values if item not in after_set]
            added_values = [item for item in after_map[category] if item not in before_set]
        if missing_values:
            missing[category] = missing_values[:20]
        if added_values:
            added[category] = added_values[:20]
    return {
        "before_counts": {key: len(value) for key, value in before_map.items()},
        "after_counts": {key: len(value) for key, value in after_map.items()},
        "missing": missing,
        "added": added,
    }


def check_semantic_preservation(
    original: str,
    revised: str,
    facts: list[dict[str, Any]] | None = None,
    *,
    claims: list[dict[str, Any]] | None = None,
    stage: str = "",
) -> dict[str, Any]:
    """事实语义保护守卫：委托 semantic_protection，保持 deai_guard 的统一入口。"""
    from mediaflow.pipeline.semantic_protection import detect_semantic_regressions

    return detect_semantic_regressions(
        original, revised, facts, claims=claims, stage=stage
    )


def check_style_polish_preservation(
    original: str,
    revised: str,
    *,
    facts: list[dict[str, Any]] | None = None,
    article_type: str = "",
    structure_policy: str | None = None,
    check_fact_snapshot: bool = True,
) -> dict[str, Any]:
    """style_polish 统一守卫：事实快照/风险新增/来源限定/推断降调/个人体验。

    项目推荐分块润色时，允许某一块删除与其它块重复的数值（`check_fact_snapshot=False`），
    整篇最终仍必须再调用 `validate_polished_facts` 做完整 FactSnapshot 复核。
    """
    from mediaflow.pipeline.claims import detect_risky_deai_introductions
    from mediaflow.pipeline.validators import detect_experience_fabrication

    if structure_policy is None:
        from mediaflow.pipeline.style_polish_policy import style_polish_profile_for

        restructure = bool(style_polish_profile_for(article_type).get("restructure_allowed"))
    else:
        restructure = structure_policy == "restructure"
    policy = "restructure" if restructure else "preserve"
    if check_fact_snapshot:
        preservation = check_deai_preservation(
            original, revised, structure_policy=policy
        )
    else:
        preservation = {
            "blocked": False,
            "passed": True,
            "structure_policy": policy,
            "failures": [],
            "warnings": [],
        }
    risky = detect_risky_deai_introductions(original, revised, facts)
    provenance = detect_provenance_or_certainty_upgrade(original, revised)
    semantic = check_semantic_preservation(
        original, revised, facts, stage="style_polish"
    )
    before_experience = detect_experience_fabrication(original or "")
    after_experience = detect_experience_fabrication(revised or "")
    introduced_experience = (
        after_experience if len(after_experience) > len(before_experience) else []
    )
    failures: list[str] = list(preservation.get("failures") or [])
    failures.extend(provenance.get("failures") or [])
    for regression in semantic.get("regressions") or []:
        reason = str(regression.get("reason") or regression.get("rule") or "")
        if reason:
            failures.append(f"语义保护：{reason}")
    if risky.get("introduced_numbers"):
        failures.append(
            "润色引入新数字：" + "、".join(str(x) for x in risky["introduced_numbers"][:8])
        )
    for item in risky.get("introduced_risky") or []:
        failures.append(f"润色引入未经核实的性能/因果结论：{str(item.get('sentence') or '')[:70]}")
    for item in risky.get("introduced_causal") or []:
        failures.append(f"润色引入新的因果/性能推断：{str(item.get('sentence') or '')[:70]}")
    for hit in introduced_experience[:4]:
        failures.append(f"润色新增疑似虚构个人体验：{hit[:70]}")
    warnings: list[str] = list(preservation.get("warnings") or []) + list(
        risky.get("warnings") or []
    )
    if failure_list := list(dict.fromkeys(failures)):
        return {
            "blocked": True,
            "passed": False,
            "structure_policy": policy,
            "failures": failure_list,
            "warnings": list(dict.fromkeys(warnings)),
            "preservation": preservation,
            "risky": risky,
            "provenance": provenance,
            "semantic": semantic,
            "experience": {
                "before": before_experience,
                "after": after_experience,
                "introduced": introduced_experience,
            },
        }
    return {
        "blocked": False,
        "passed": True,
        "structure_policy": policy,
        "failures": [],
        "warnings": list(dict.fromkeys(warnings)),
        "preservation": preservation,
        "risky": risky,
        "provenance": provenance,
        "semantic": semantic,
        "experience": {
            "before": before_experience,
            "after": after_experience,
            "introduced": [],
        },
    }


def validate_polished_facts(
    original: str,
    revised: str,
    facts: list[dict[str, Any]] | None = None,
    *,
    article_type: str = "",
    structure_policy: str | None = None,
) -> dict[str, Any]:
    """整体润色后的最终事实复核：不跳过 FactSnapshot，并重新核对已核实事实与 Claim。"""
    from mediaflow.deai.snapshot import compare_snapshots
    from mediaflow.pipeline.article_types import normalize_article_type
    from mediaflow.pipeline.claims import build_claim_report
    from mediaflow.pipeline.fact_evidence import claim_supported_by_text
    from mediaflow.pipeline.style_polish_policy import style_polish_profile_for

    fact_list = [fact for fact in (facts or []) if isinstance(fact, dict)]
    if structure_policy is None:
        restructure = bool(style_polish_profile_for(article_type).get("restructure_allowed"))
    else:
        restructure = structure_policy == "restructure"
    policy = "restructure" if restructure else "preserve"
    before = extract_snapshot(original or "")
    after = extract_snapshot(revised or "")
    snap_passed, snap_failures, snap_warnings = compare_snapshots(
        before,
        after,
        allow_structure=restructure,
        allow_tables=restructure,
        allow_blockquotes=restructure,
    )
    guard = check_style_polish_preservation(
        original,
        revised,
        facts=fact_list,
        article_type=article_type,
        structure_policy=policy,
        check_fact_snapshot=True,
    )
    failures: list[str] = list(guard.get("failures") or [])
    if not snap_passed:
        failures.extend(f"FactSnapshot 校验失败：{item}" for item in snap_failures[:6])

    verified_total = 0
    lost_verified: list[dict[str, Any]] = []
    source_claims_missing: list[dict[str, Any]] = []
    for fact in fact_list:
        fact_text = str(fact.get("fact_text") or fact.get("fact") or "").strip()
        if len(_clean_text(fact_text)) < 8:
            continue
        supported, ratio = claim_supported_by_text(fact_text, revised or "")
        before_supported, before_ratio = claim_supported_by_text(
            fact_text, original or ""
        )
        status = str(fact.get("verification_status") or "").upper()
        if status == "VERIFIED":
            verified_total += 1
            if not supported and ratio < 0.5:
                lost_verified.append({
                    "fact_id": fact.get("fact_id") or "",
                    "fact_text": fact_text[:120],
                    "match_ratio": round(ratio, 3),
                })
        elif str(fact.get("evidence_type") or "") in (
            "README", "DOCUMENTATION", "BLOG", "MANUAL_INPUT"
        ):
            # 只保护原文实际承载过的 README/文档自述，避免把未进入正文的素材事实当成丢失。
            was_present = before_supported or before_ratio >= 0.35
            if was_present and not supported and ratio < 0.35:
                source_claims_missing.append({
                    "fact_id": fact.get("fact_id") or "",
                    "fact_text": fact_text[:120],
                    "match_ratio": round(ratio, 3),
                })
    if lost_verified:
        failures.extend(
            f"已核实事实在润色后无法对应：{item['fact_text'][:70]}"
            for item in lost_verified[:4]
        )
    if source_claims_missing and restructure:
        # 项目推荐允许删重复/低价值细节，但不得删掉唯一承载事实的段落。
        failures.extend(
            f"唯一承载事实/来源限定的段落在润色后丢失：{item['fact_text'][:70]}"
            for item in source_claims_missing[:4]
        )

    try:
        before_claims = build_claim_report(original or "", None, fact_list, derived=True)
        after_claims = build_claim_report(revised or "", None, fact_list, derived=True)
    except Exception:  # noqa: BLE001 Claim 复核是补充报告，不应让润色阶段异常
        before_claims = {}
        after_claims = {}
    before_conflict_keys = {
        (str(item.get("kind") or ""), str(item.get("message") or ""))
        for item in (before_claims.get("conflicts") or [])
    }
    new_conflicts = [
        item for item in (after_claims.get("conflicts") or [])
        if (str(item.get("kind") or ""), str(item.get("message") or "")) not in before_conflict_keys
    ]
    warnings: list[str] = list(guard.get("warnings") or []) + list(snap_warnings or [])
    if new_conflicts:
        warnings.append(f"事实复核：润色后出现 {len(new_conflicts)} 处待确认的 Claim 冲突")
    if source_claims_missing:
        warnings.append(
            f"事实复核：{len(source_claims_missing)} 条 README/文档自述在润色后不再逐条对应"
            + ("（重组模式按唯一事实丢失拦截）" if restructure else "（不阻断）")
        )
    unique_failures = list(dict.fromkeys(failures))
    return {
        "revalidated": True,
        "article_type": normalize_article_type(article_type or "") if article_type else "",
        "structure_policy": policy,
        "blocked": bool(unique_failures),
        "passed": not unique_failures,
        "failures": unique_failures,
        "warnings": list(dict.fromkeys(warnings)),
        "snapshot": {
            "ok": snap_passed,
            "failures": snap_failures,
            "warnings": snap_warnings,
            **_snapshot_delta(before, after),
        },
        "verified_facts": {
            "total": verified_total,
            "lost": lost_verified[:10],
            "source_claims_missing": source_claims_missing[:10],
        },
        "semantic": guard.get("semantic") or {},
        "claim_revalidation": {
            "summary": after_claims.get("summary") or "",
            "claims_total": after_claims.get("claims_total", 0),
            "unverified_claims": len(after_claims.get("unverified_claims") or []),
            "conflicts": len(after_claims.get("conflicts") or []),
            "new_conflicts": new_conflicts[:10],
            "certainty_violations": len(after_claims.get("certainty_violations") or []),
        },
        "guard": guard,
    }


__all__ = [
    "check_deai_preservation",
    "check_style_polish_preservation",
    "detect_provenance_or_certainty_upgrade",
    "validate_polished_facts",
]
