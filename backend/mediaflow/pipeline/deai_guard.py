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
) -> dict[str, Any]:
    """检查去 AI 味改写是否保留了技术细节、数据、代码与关键论证。"""
    before = extract_snapshot(original or "")
    after = extract_snapshot(revised or "")
    passed, failures, warnings = compare_snapshots(before, after)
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

    # 保护作者观点块（:::opinion 等）：改表达不能把作者独立判断整块删掉
    before_blocks = _BLOCK_MARKER_RE.findall(original or "")
    after_blocks = _BLOCK_MARKER_RE.findall(revised or "")
    if len(after_blocks) < len(before_blocks):
        failures.append(
            f"作者观点/结构化块缺失: 原有 {len(before_blocks)} 个，改写后 {len(after_blocks)} 个"
        )
    elif len(_BLOCK_END_RE.findall(revised or "")) < len(_BLOCK_END_RE.findall(original or "")):
        failures.append("结构化块闭合标记减少（可能存在未闭合或删除）")
    if before_blocks.count("opinion") > after_blocks.count("opinion"):
        failures.append("作者 :::opinion 观点块被删除")

    removed_arguments: list[dict[str, Any]] = []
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
        # 去 AI 味只能改表达：任何关键论证句被整句删除都回退原文
        for item in removed_arguments[:4]:
            failures.append(f"关键论证/技术细节疑似被删除：{item['sentence'][:70]}")

    # 可选：传入 Claim 文本时检查重要结论是否整体消失（允许改写和降调）
    removed_claims: list[dict[str, Any]] = []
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

    # 长度骤降也是技术内容被删除的强信号（去除空白后 < 60%）
    before_len = len(_clean_text(original))
    after_len = len(_clean_text(revised))
    if before_len >= 60 and after_len < before_len * 0.6:
        failures.append(f"改写后正文长度骤降（{before_len} -> {after_len} 字），疑似丢失内容")

    return {
        "blocked": bool(failures),
        "passed": not failures,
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


__all__ = ["check_deai_preservation"]
