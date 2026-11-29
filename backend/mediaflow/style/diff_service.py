"""diff_service（第五节）：段落级 Diff 分析，不止全文相似度。

识别：新增/删除/句式调整/章节重组/标题修改/语气调整/内容扩充/内容精简/事实修正。
"""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Any

from mediaflow.deai.snapshot import _NUMBER_RE  # 复用数值 token 正则

# 语气词/机械连接词线索（语气调整的判定依据）
_TONE_WORDS = (
    "首先", "其次", "综上所述", "总而言之", "值得注意的是", "不难发现", "由此可见",
    "不仅如此", "在当今", "赋能", "引领变革", "让我们一起", "欢迎大家", "你怎么看",
)

MIN_SUBSTANTIAL = 80  # 超过此长度的增删视为扩充/精简


def _classify_replace(before: str, after: str) -> str:
    b, a = before.strip(), after.strip()
    if not b:
        return "added" if a else "noop"
    if not a:
        return "deleted"
    if re.match(r"^#{1,4}", b) or re.match(r"^#{1,4}", a):
        return "heading_change"
    b_nums = set(_NUMBER_RE.findall(b))
    a_nums = set(_NUMBER_RE.findall(a))
    if b_nums != a_nums:
        return "fact_correction"
    b_tone = any(w in b for w in _TONE_WORDS)
    a_tone = any(w in a for w in _TONE_WORDS)
    if b_tone and not a_tone:
        return "tone_adjustment"
    similarity = SequenceMatcher(None, b, a).ratio()
    if similarity >= 0.55:
        return "sentence_adjustment"
    return "sentence_adjustment"


def analyze_paragraph_diff(before_text: str, after_text: str) -> dict[str, Any]:
    """段落级 Diff 分析：逐 opcode 分类 + 统计。

    返回结构化报告，供风格提取（第五节）与终稿展示使用。
    """
    before_text = before_text or ""
    after_text = after_text or ""
    matcher = SequenceMatcher(None, before_text.split("\n"), after_text.split("\n"))
    ops: list[dict[str, Any]] = []
    stats: Counter = Counter()

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        before_seg = "\n".join(before_text.split("\n")[i1:i2]).strip()
        after_seg = "\n".join(after_text.split("\n")[j1:j2]).strip()

        if tag == "equal":
            continue

        if tag == "delete":
            op_type = "deleted"
        elif tag == "insert":
            op_type = "added"
        else:
            op_type = _classify_replace(before_seg, after_seg)
            if op_type == "added" and len(after_seg) > MIN_SUBSTANTIAL:
                op_type = "expanded"
            elif op_type == "deleted" and len(before_seg) > MIN_SUBSTANTIAL:
                op_type = "condensed"

        stats[op_type] += 1
        ops.append({
            "type": op_type,
            "before": before_seg[:400],
            "after": after_seg[:400],
            "before_chars": len(before_seg),
            "after_chars": len(after_seg),
        })

    similarity = round(matcher.ratio(), 3)
    return {
        "similarity_ratio": similarity,
        "stats": dict(stats),
        "ops": ops[:60],
        "changed": similarity < 0.999,
    }


def chapter_reorg_detected(before_text: str, after_text: str) -> bool:
    """章节重组：标题序列（去重后）顺序明显改变。"""
    before_headings = [
        line.strip() for line in before_text.split("\n") if re.match(r"^#{2,3}\s+\S", line.strip())
    ]
    after_headings = [
        line.strip() for line in after_text.split("\n") if re.match(r"^#{2,3}\s+\S", line.strip())
    ]
    if not before_headings or not after_headings:
        return False
    common = set(before_headings) & set(after_headings)
    before_common = [h for h in before_headings if h in common]
    after_common = [h for h in after_headings if h in common]
    return before_common != after_common  # 顺序不同 = 章节重组


def extract_excerpts(diff_analysis: dict, *, max_ops: int = 8) -> list[dict]:
    """从 Diff 分析里挑出有代表性的操作对（供 AI 提取偏好时引用）。"""
    interesting = [
        op for op in diff_analysis.get("ops", [])
        if op["type"] not in ("noop",) and (op["before"] or op["after"])
    ]
    # 优先：标题修改/语气调整/事实修正，其次最大的替换
    priority = (
        "heading_change", "tone_adjustment", "fact_correction",
        "sentence_adjustment", "added", "deleted", "expanded", "condensed",
    )

    def _sort_key(op: dict) -> tuple[int, int]:
        return (priority.index(op["type"]) if op["type"] in priority else 99, -max(op["before_chars"], op["after_chars"]))

    return sorted(interesting, key=_sort_key)[:max_ops]

