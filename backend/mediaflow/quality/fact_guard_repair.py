"""fact_guard_failed 的段落级定向回退。

质量修订触发事实保护时，不再整篇跳过：先定位「有问题」的段落块（新增无来源数字、
丢失原文数字、引入未核实的高风险结论等），只把这些块回退到修订前原文（新增块则
删除），保留同一轮里其它合格的表达/结构修订。调用方必须在回退后重新执行事实与
语义检查，未通过才回退整篇。
"""

from __future__ import annotations

import difflib
import re
from typing import Any

_LOST_RE = re.compile(r"(?:数字|版本号|日期|链接|图片|行内代码|代码块|命令|引用内容)丢失[:：]\s*(.+)$")
_ADDED_RE = re.compile(r"修订新增无来源事实（数字）[:：]\s*(.+)$")
_LICENSE_RE = re.compile(r"(?:许可证丢失或变化|新增或改变许可证)[:：]\s*(.+)$")


def _split_blocks(text: str) -> list[str]:
    return [block.strip() for block in re.split(r"\n\s*\n", str(text or "").strip()) if block.strip()]


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _contains_token(block: str, token: str) -> bool:
    token = str(token or "").strip()
    if not token:
        return False
    if re.fullmatch(r"[\d.,]+", token):
        return re.search(rf"(?<![\d.,]){re.escape(token)}(?![\d.,])", block) is not None
    return token in block


def _violation_tokens(report: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    """返回 (新增数字, 丢失数字/事实 token, 新增高风险结论文本)。"""
    introduced: list[str] = []
    for token in report.get("introduced_numbers") or []:
        text = str(token).strip()
        if text and text not in introduced:
            introduced.append(text)
    lost: list[str] = []
    for failure in report.get("fact_guard_failures") or []:
        text = str(failure or "").strip()
        match = _ADDED_RE.search(text)
        if match:
            for token in re.split(r"[、,，]\s*", match.group(1)):
                token = token.strip()
                if token and token not in introduced:
                    introduced.append(token)
            continue
        match = _LOST_RE.search(text)
        if match:
            token = match.group(1).strip()
            if token and token not in lost:
                lost.append(token)
            continue
        match = _LICENSE_RE.search(text)
        if match:
            token = match.group(1).strip()
            if token and token not in lost:
                lost.append(token)
    risky_texts = [
        _norm(str(item.get("claim_text") or ""))
        for item in report.get("introduced_risky_claims") or []
        if isinstance(item, dict) and str(item.get("claim_text") or "").strip()
    ]
    return introduced, lost, risky_texts


def repair_fact_guard_violations(
    original: str,
    revised: str,
    report: dict[str, Any],
    *,
    stage: str = "quality_revise",
) -> dict[str, Any]:
    """按段落块回退事实保护违规内容；返回可审计的修复记录。"""
    original = str(original or "")
    revised = str(revised or "")
    report = report or {}
    introduced, lost, risky_texts = _violation_tokens(report)
    if not (introduced or lost or risky_texts):
        return {
            "content": revised,
            "changed": False,
            "repairs": [],
            "unresolved": [],
            "stage": stage,
        }

    orig_blocks = _split_blocks(original)
    rev_blocks = _split_blocks(revised)
    matcher = difflib.SequenceMatcher(
        a=[_norm(b) for b in orig_blocks],
        b=[_norm(b) for b in rev_blocks],
        autojunk=False,
    )
    repairs: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    new_blocks: list[str] = []

    def _guilty_reason(block: str) -> str:
        for token in introduced:
            if _contains_token(block, token):
                return f"修订新增无来源数字：{token}"
        norm_block = _norm(block)
        for risky in risky_texts:
            if risky and risky in norm_block:
                return "改写引入未经核实的高风险结论"
        return ""

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            new_blocks.extend(rev_blocks[j1:j2])
            continue
        orig_slice = orig_blocks[i1:i2]
        rev_slice = rev_blocks[j1:j2]
        reason = ""
        if tag == "replace":
            m, n = len(orig_slice), len(rev_slice)
            guilty: set[int] = set()
            reasons: dict[int, str] = {}
            for idx, block in enumerate(rev_slice):
                reason = _guilty_reason(block)
                if reason:
                    guilty.add(idx)
                    reasons[idx] = reason
            if lost and orig_slice:
                orig_norms = {_norm(b) for b in orig_slice}
                for idx, block in enumerate(rev_slice):
                    if idx in guilty or _norm(block) in orig_norms:
                        continue
                    for token in lost:
                        if _contains_token(block, token):
                            continue
                        best_orig, ratio = max(
                            (
                                (
                                    b,
                                    difflib.SequenceMatcher(
                                        None, _norm(b), _norm(block)
                                    ).ratio(),
                                )
                                for b in orig_slice
                            ),
                            key=lambda pair: pair[1],
                        )
                        if ratio >= 0.35 and _contains_token(best_orig, token):
                            guilty.add(idx)
                            reasons[idx] = f"修订丢失原文数字/事实：{token}"
                            break
            if guilty:
                rebuilt: list[str] = []
                for i in range(max(m, n)):
                    if i < m and i < n:
                        rebuilt.append(orig_slice[i] if i in guilty else rev_slice[i])
                    elif i < m:
                        rebuilt.append(orig_slice[i])
                    elif i not in guilty:
                        rebuilt.append(rev_slice[i])
                new_blocks.extend(rebuilt)
                for idx in sorted(guilty):
                    orig_idx = idx if idx < m else 0
                    repairs.append({
                        "stage": stage,
                        "action": "revert_block_to_original",
                        "reason": reasons[idx],
                        "original_text": orig_slice[orig_idx][:400],
                        "modified_text": rev_slice[idx][:400],
                        "repaired_text": orig_slice[orig_idx][:400],
                    })
            else:
                new_blocks.extend(rev_slice)
        elif tag == "insert":
            kept: list[str] = []
            for block in rev_slice:
                reason = _guilty_reason(block)
                if reason:
                    repairs.append({
                        "stage": stage,
                        "action": "remove_inserted_block",
                        "reason": reason,
                        "original_text": "",
                        "modified_text": block[:400],
                        "repaired_text": "",
                    })
                else:
                    kept.append(block)
            new_blocks.extend(kept)
        elif tag == "delete":
            restore = False
            for token in lost:
                if any(_contains_token(b, token) for b in orig_slice):
                    restore = True
                    reason = f"修订删除了承载原文数字/事实的段落：{token}"
                    break
            if restore:
                new_blocks.extend(orig_slice)
                repairs.append({
                    "stage": stage,
                    "action": "restore_deleted_block",
                    "reason": reason,
                    "original_text": "\n\n".join(orig_slice)[:400],
                    "modified_text": "",
                    "repaired_text": "\n\n".join(orig_slice)[:400],
                })
            else:
                for block in orig_slice:
                    if not any(_norm(block) in _norm(b) for b in rev_slice):
                        unresolved.append({
                            "stage": stage,
                            "reason": "整段被删除",
                            "original_text": block[:200],
                        })

    repaired = "\n\n".join(new_blocks)
    repaired = re.sub(r"\n{3,}", "\n\n", repaired).strip()
    if revised.endswith("\n") and repaired:
        repaired += "\n"
    return {
        "content": repaired,
        "changed": _norm(repaired) != _norm(revised),
        "repairs": repairs,
        "unresolved": unresolved,
        "stage": stage,
    }
