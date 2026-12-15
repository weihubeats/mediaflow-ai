"""diff_service（第五节 / Prompt 04 第二节）：段落级 Diff 分析，不止全文相似度。

识别：
- 新增/删除/扩充/精简；
- 标题修改（heading_change）；
- 段落顺序变化（moved，段落重排）；
- 语气/机械表达调整（tone_adjustment）；
- 空洞结论删除（hollow_conclusion_deleted）；
- 句式调整（sentence_adjustment）/ 表达替换（expression_replaced）；
- 技术细节补充（technical_detail_added）；
- 事实修正（fact_correction，**与风格学习隔离**：不进入风格提取片段）。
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

# 空洞结论/套话线索（删除整段或替换掉时视为 hollow_conclusion_deleted）
_HOLLOW_PHRASES = (
    "综上所述", "总而言之", "由此可见", "总的来说", "不难发现", "值得注意的是",
    "让我们一起", "未来可期", "相信在不久的将来", "值得关注的是", "毋庸置疑",
    "众所周知", "不得不说",
)

# 事实类 token：数字 / 版本 / 日期 / 链接
_VERSION_RE = re.compile(r"\bv?\d+(?:\.\d+){1,}\b")
_DATE_RE = re.compile(r"\b\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?\b")
_URL_RE = re.compile(r"https?://[^\s)>\]\"']+")

# 技术细节线索：代码块 / 行内代码 / 命令 / 路径 / 缩写 / 文件扩展名 / 参数
_TECH_PATTERNS = (
    re.compile(r"```"),
    re.compile(r"`[^`\n]+`"),
    re.compile(r"(?:^|\s)(?:pip|npm|pnpm|yarn|cargo|go|docker|kubectl|git|curl|uv)\s+\w+"),
    re.compile(r"(?:^|\s)--[a-zA-Z][\w-]+"),
    re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\([^)]*\)"),
    re.compile(r"\b[\w-]+/[\w./-]+\.(?:py|ts|tsx|js|jsx|json|yaml|yml|toml|md|sql|go|rs|java|sh)\b"),
    re.compile(r"\b[\w-]+\.(?:py|ts|tsx|js|jsx|json|yaml|yml|toml|sql|go|rs)\b"),
    re.compile(r"\b[A-Z]{2,}[A-Z0-9_-]*\b"),
)

MIN_SUBSTANTIAL = 80  # 超过此长度的增删视为扩充/精简
MOVED_SIMILARITY = 0.8  # 删除段与新增段相似度达到该值视为段落移动

# 与风格学习隔离的操作类型（事实修正/纯技术细节补充不作为语言风格证据）
NON_STYLE_TYPES = frozenset({"fact_correction", "technical_detail_added", "noop"})


def _fact_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    tokens.update(_NUMBER_RE.findall(text or ""))
    tokens.update(_VERSION_RE.findall(text or ""))
    tokens.update(_DATE_RE.findall(text or ""))
    tokens.update(_URL_RE.findall(text or ""))
    return tokens


def _tech_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for pattern in _TECH_PATTERNS:
        tokens.update(match.group(0).strip() for match in pattern.finditer(text or ""))
    return tokens


def _has_technical_detail(text: str) -> bool:
    return bool(_tech_tokens(text))


def _has_hollow_phrase(text: str) -> bool:
    return any(phrase in (text or "") for phrase in _HOLLOW_PHRASES)


def _classify_replace(before: str, after: str) -> str:
    b, a = before.strip(), after.strip()
    if not b:
        return "added" if a else "noop"
    if not a:
        return "deleted"
    if re.match(r"^#{1,4}", b) or re.match(r"^#{1,4}", a):
        return "heading_change"
    # 事实类 token 变化：优先归类为事实修正（不参与风格学习）
    if _fact_tokens(b) != _fact_tokens(a):
        return "fact_correction"
    # 补充了代码/命令/路径等技术细节（after 出现 before 没有的技术 token）
    if _tech_tokens(a) - _tech_tokens(b):
        return "technical_detail_added"
    b_tone = any(w in b for w in _TONE_WORDS)
    a_tone = any(w in a for w in _TONE_WORDS)
    if b_tone and not a_tone:
        return "tone_adjustment"
    if _has_hollow_phrase(b) and not _has_hollow_phrase(a):
        return "hollow_conclusion_deleted"
    similarity = SequenceMatcher(None, b, a).ratio()
    if similarity >= 0.55:
        return "sentence_adjustment"
    return "expression_replaced"


def _pair_moved_ops(ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把「删除/精简」与「新增/扩充」中内容高度相似的段配对为 moved（段落重排）。"""
    removed = [i for i, op in enumerate(ops) if op["type"] in ("deleted", "condensed")]
    inserted = [i for i, op in enumerate(ops) if op["type"] in ("added", "expanded")]
    used: set[int] = set()
    moved_at: dict[int, dict[str, Any]] = {}

    for di in removed:
        if di in used:
            continue
        d = ops[di]
        best_idx: int | None = None
        best_ratio = 0.0
        for ai in inserted:
            if ai in used:
                continue
            ratio = SequenceMatcher(None, d["before"], ops[ai]["after"]).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_idx = ai
        if best_idx is not None and best_ratio >= MOVED_SIMILARITY:
            used.add(di)
            used.add(best_idx)
            a = ops[best_idx]
            moved_at[di] = {
                "type": "moved",
                "before": d["before"],
                "after": a["after"],
                "before_chars": d["before_chars"],
                "after_chars": a["after_chars"],
                "similarity": round(best_ratio, 2),
                "style_relevant": True,
            }

    result: list[dict[str, Any]] = []
    for i, op in enumerate(ops):
        if i in moved_at:
            result.append(moved_at[i])
        elif i not in used:
            result.append(op)
    return result


def analyze_paragraph_diff(before_text: str, after_text: str) -> dict[str, Any]:
    """段落级 Diff 分析：逐 opcode 分类 + 结构化摘要（供风格提取/终稿展示/A-B 对比）。"""
    before_text = before_text or ""
    after_text = after_text or ""
    before_lines = before_text.split("\n")
    after_lines = after_text.split("\n")
    matcher = SequenceMatcher(None, before_lines, after_lines)
    ops: list[dict[str, Any]] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        before_seg = "\n".join(before_lines[i1:i2]).strip()
        after_seg = "\n".join(after_lines[j1:j2]).strip()

        if tag == "equal":
            continue

        if tag == "delete":
            if _has_hollow_phrase(before_seg):
                op_type = "hollow_conclusion_deleted"
            elif len(before_seg) > MIN_SUBSTANTIAL:
                op_type = "condensed"
            else:
                op_type = "deleted"
        elif tag == "insert":
            if _has_technical_detail(after_seg):
                op_type = "technical_detail_added"
            elif len(after_seg) > MIN_SUBSTANTIAL:
                op_type = "expanded"
            else:
                op_type = "added"
        else:
            op_type = _classify_replace(before_seg, after_seg)
            if op_type == "added" and len(after_seg) > MIN_SUBSTANTIAL:
                op_type = "expanded"
            elif op_type == "deleted" and len(before_seg) > MIN_SUBSTANTIAL:
                op_type = "condensed"

        ops.append({
            "type": op_type,
            "before": before_seg[:400],
            "after": after_seg[:400],
            "before_chars": len(before_seg),
            "after_chars": len(after_seg),
            "style_relevant": op_type not in NON_STYLE_TYPES,
        })

    ops = _pair_moved_ops(ops)
    stats: Counter = Counter()
    for op in ops:
        stats[op["type"]] += 1

    similarity = round(matcher.ratio(), 3)

    def _pick(*types: str, limit: int = 8) -> list[dict[str, Any]]:
        return [op for op in ops if op["type"] in types][:limit]

    summary = {
        "deleted": _pick("deleted", "condensed"),
        "added": _pick("added", "expanded"),
        "replacements": _pick("sentence_adjustment", "expression_replaced", "tone_adjustment"),
        "moved": _pick("moved"),
        "heading_changes": _pick("heading_change"),
        "technical_additions": _pick("technical_detail_added"),
        "hollow_removals": _pick("hollow_conclusion_deleted"),
        "fact_corrections": _pick("fact_correction"),
        "fact_corrections_excluded": stats.get("fact_correction", 0),
        "style_relevant_ops": sum(1 for op in ops if op["style_relevant"]),
    }

    return {
        "similarity_ratio": similarity,
        "stats": dict(stats),
        "ops": ops[:60],
        "changed": similarity < 0.999,
        "summary": summary,
        "paragraph_moves": summary["moved"],
        "heading_changes": summary["heading_changes"],
        "technical_additions": summary["technical_additions"],
        "hollow_removals": summary["hollow_removals"],
        "fact_corrections": summary["fact_corrections"],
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


def extract_excerpts(
    diff_analysis: dict,
    *,
    max_ops: int = 8,
    include_non_style: bool = False,
) -> list[dict]:
    """从 Diff 分析里挑出有代表性的操作对（供 AI 提取偏好时引用）。

    默认排除事实修正（fact_correction）与纯技术细节补充（technical_detail_added），
    避免把修正事实误学成写作风格；这些操作仍保留在 diff 摘要中供展示/单独参考。
    """
    interesting = [
        op for op in diff_analysis.get("ops", [])
        if op["type"] not in ("noop",)
        and (op["before"] or op["after"])
        and (include_non_style or op.get("style_relevant", op["type"] not in NON_STYLE_TYPES))
    ]
    # 优先：标题修改/空洞结论删除/语气调整，其次句式与表达替换、重排，最后增删
    priority = (
        "heading_change", "hollow_conclusion_deleted", "tone_adjustment",
        "sentence_adjustment", "expression_replaced", "moved",
        "added", "deleted", "expanded", "condensed",
    )

    def _sort_key(op: dict) -> tuple[int, int]:
        return (
            priority.index(op["type"]) if op["type"] in priority else 99,
            -max(op["before_chars"], op["after_chars"]),
        )

    return sorted(interesting, key=_sort_key)[:max_ops]
