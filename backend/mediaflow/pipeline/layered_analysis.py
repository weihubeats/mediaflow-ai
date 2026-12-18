"""超长素材分层分析（layered analysis）的确定性核心。

把「素材分块 → 逐块提取 → 逐块摘要 → 合并 → 全局去重 → 冲突检测 → 全局摘要
→ 重要事实索引 → 按章节检索」九步中**不依赖模型**的部分集中在此，避免把
stages.py 变成巨型函数（与 sources/ Provider 分治同一原则）。

职责边界：
- 本模块只做确定性的分块规划、Token 估算、缓存键、覆盖率统计、合并与索引；
- 逐块事实提取/摘要由 stages.stage_fact_extraction 调 Provider 完成（每块一次调用，
  摘要由同一块的事实确定性生成，不额外增加模型调用）；
- 证据核验仍复用 fact_evidence.verify_facts（唯一确定性事实核验来源）。

设计要点：
- 分块数按「模型上下文窗口 × 单次预留 Token × 任务总预算」动态计算，10 不再是硬上限；
- 每层结果以 (素材指纹 + 分块指纹 + 提示词版本) 为缓存键，重复素材不重复处理；
- 已成功分块写入 stage_outputs["fact_extraction"]["_layered"]["done"]，失败后恢复只补未
  完成的分块；取消在每个分块边界检查，绝不吞成普通失败。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# 默认预算：单次分块调用可安全放入的 Token（上下文窗口 128k 的保守预留）
DEFAULT_CONTEXT_WINDOW = 128000
DEFAULT_TOKEN_BUDGET = 400000      # 事实提取阶段总 Token 预算（输入+输出估算），支持 >10 分块
DEFAULT_RESERVED_PER_CALL = 2500   # 每块 Prompt 模板/指令预留 Token
DEFAULT_MAX_CHUNKS = 48            # 绝对安全上限（防止异常素材无限拆分）
MIN_CHUNK_CHARS = 400


def estimate_tokens(text: str) -> int:
    """粗略 Token 估算：CJK≈1 token/字，其它≈4 字符/token（事前提示用，不虚构精确值）。"""
    raw = text or ""
    cjk = len(_CJK_RE.findall(raw))
    other = len(_CJK_RE.sub("", raw))
    return max(1, int(round(cjk + other / 4.0)))


def fingerprint(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


@dataclass
class ChunkPlan:
    """分块计划：动态分块数 + 覆盖率统计 + 预算诊断。"""

    chunks: list[str] = field(default_factory=list)
    original_chars: int = 0
    processed_chars: int = 0
    omitted_chars: int = 0
    total_chunks: int = 0          # 按预算应切出的总块数
    planned_chunks: int = 0        # 实际计划处理块数
    chunk_chars: int = 0
    max_chunks: int = 0
    truncated: bool = False
    estimated_input_tokens: int = 0
    token_budget: int = DEFAULT_TOKEN_BUDGET
    budget_exhausted: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("chunks", None)  # chunk 正文不写报告（避免 stage_outputs 爆炸）
        return data


def _resolve_budget(ctx, *, source_count: int = 1) -> dict[str, int]:
    """从 GenerationContext.budgets 读取分层配置（可被 config_snapshot.budgets 覆盖）。"""
    budgets = getattr(ctx, "budgets", {}) or {}

    def _int(name: str, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(budgets.get(name, default))))
        except (TypeError, ValueError):
            return default

    return {
        "context_window": _int("fact_context_window", DEFAULT_CONTEXT_WINDOW, 2000, 2_000_000),
        "token_budget": _int("fact_token_budget", DEFAULT_TOKEN_BUDGET, 2000, 2_000_000),
        "reserved_per_call": _int("fact_reserved_per_call", DEFAULT_RESERVED_PER_CALL, 200, 20000),
        "max_chunks": _int("fact_max_chunks", DEFAULT_MAX_CHUNKS, 2, 200),
        "chunk_chars": _int(
            "material_for_fact_extraction",
            14000,
            MIN_CHUNK_CHARS,
            100000,
        ),
    }


def plan_chunks(ctx, text: str, *, source_count: int = 1) -> ChunkPlan:
    """按上下文窗口与 Token 预算动态决定分块数（替代写死的 10 块上限）。

    分块数 = min(按字符预算需要, 上下文窗口可容纳, Token 预算可承担, 绝对安全上限)。
    超长代码块在段内按字符硬切，避免单块撑爆上下文窗口。
    """
    text = text or ""
    cfg = _resolve_budget(ctx, source_count=source_count)
    original = len(text)
    plan = ChunkPlan(
        original_chars=original,
        chunk_chars=cfg["chunk_chars"],
        token_budget=cfg["token_budget"],
        max_chunks=cfg["max_chunks"],
    )
    if original == 0:
        return plan

    # 单块最多可承载的输入 Token：上下文窗口 - 输出与指令预留
    per_chunk_budget = max(500, cfg["context_window"] - cfg["reserved_per_call"] * 3)
    if original <= cfg["chunk_chars"]:
        plan.chunks = [text]
        plan.processed_chars = original
        plan.total_chunks = plan.planned_chunks = 1
        plan.estimated_input_tokens = estimate_tokens(text) + cfg["reserved_per_call"]
        return plan

    # 基础块大小由 chunk_chars（聚焦度）决定；上下文窗口收敛单块上限，
    # 保证极长代码块被硬切、单块不撑爆窗口。
    chars_per_chunk = min(cfg["chunk_chars"], max(MIN_CHUNK_CHARS, per_chunk_budget))

    # 按 Markdown 段落边界切分（复用与 context.safe_truncate 相同的块切分语义）
    from mediaflow.pipeline.context import split_markdown_blocks

    blocks = split_markdown_blocks(text) or [text]
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for block in blocks:
        pieces = [block]
        if len(block) > chars_per_chunk:
            pieces = [block[i : i + chars_per_chunk] for i in range(0, len(block), chars_per_chunk)]
        for piece in pieces:
            piece_size = len(piece) + 2
            if current and size + piece_size > chars_per_chunk:
                chunks.append("\n\n".join(current))
                current, size = [], 0
            current.append(piece)
            size += piece_size
    if current:
        chunks.append("\n\n".join(current))

    needed = len(chunks)
    # Token 预算允许的块数：用实际首块估算每块 Token
    est_tokens_per_chunk = max(1, int(estimate_tokens(chunks[0]) + cfg["reserved_per_call"]))
    by_budget = max(1, cfg["token_budget"] // est_tokens_per_chunk)
    max_chunks = max(1, min(cfg["max_chunks"], by_budget))
    plan.max_chunks = max_chunks
    plan.total_chunks = needed
    plan.planned_chunks = min(needed, max_chunks)
    plan.budget_exhausted = needed > max_chunks

    if needed > max_chunks:
        # 预算耗尽：保留前 max_chunks 块，后续明确标记未覆盖
        kept = chunks[:max_chunks]
        dropped = chunks[max_chunks:]
        plan.truncated = True
        # 按被丢弃块的长度（含块间 \n\n）计省略字符，保证覆盖率口径与原文一致
        plan.omitted_chars = sum(len(chunk) for chunk in dropped) + 2 * len(dropped)
        plan.processed_chars = max(0, original - plan.omitted_chars)
    else:
        kept = chunks
        plan.processed_chars = original
        plan.omitted_chars = 0
    plan.chunks = kept
    plan.estimated_input_tokens = sum(estimate_tokens(chunk) + cfg["reserved_per_call"] for chunk in kept)
    return plan


def detect_uncovered_sources(
    text: str,
    plan: ChunkPlan,
    sources: list[dict] | None = None,
) -> list[str]:
    """检测因分块截断而完全未进入分析来源。

    多来源素材在 runner 合并时会给每段加「## 素材来源 N：标题」标记；若某来源的标记
    落在被省略的尾部（plan.processed_chars 之后），该来源整段未被分析，必须明确告警。
    单来源/手动素材无标记时返回空列表（由事实 source_id 层面的检测兜底）。
    """
    sources = sources or []
    if not plan.truncated or plan.omitted_chars <= 0:
        return []
    processed = text[: plan.processed_chars]
    omitted = text[plan.processed_chars :]
    uncovered: list[str] = []
    for source in sources:
        title = str(source.get("title") or source.get("url") or "").strip()
        sid = str(source.get("id") or "").strip()
        label = title or sid or "未命名来源"
        if not title:
            continue
        # 来源标题若在省略部分出现、且未在处理部分出现 → 整段未覆盖
        marker = title[:12]
        if marker and marker in omitted and marker not in processed:
            if label not in uncovered:
                uncovered.append(label)
    return uncovered[:20]


def chunk_cache_key(chunk: str, prompt_version: str, extra: str = "") -> str:
    """分块缓存键：相同素材+相同提示词版本+相同关键上下文 → 复用分析，不重复调用。"""
    return fingerprint("|".join([fingerprint(chunk), str(prompt_version), extra]))


def summarize_chunk(chunk: str, facts: list[dict], *, max_points: int = 3) -> str:
    """逐块摘要：从该块事实与原文确定性生成短摘要（不额外调用模型，控制成本）。

    优先取已核验事实文本；不足时用原文首句补齐。摘要标注为启发式，不假装模型判断。
    """
    points: list[str] = []
    for fact in facts or []:
        text = str(
            fact.get("fact_text") or fact.get("fact") or fact.get("value") or ""
        ).strip()
        if text and text not in points:
            points.append(text[:120])
        if len(points) >= max_points:
            break
    if len(points) < max_points:
        for line in (chunk or "").splitlines():
            stripped = re.sub(r"^[#>\s*-]+", "", line).strip()
            if len(stripped) >= 12 and stripped not in points:
                points.append(stripped[:120])
            if len(points) >= max_points:
                break
    return "；".join(points[:max_points])


def build_coverage_report(
    plan: ChunkPlan,
    *,
    done_chunks: int,
    failed_chunks: int,
    cached_chunks: int,
    raw_fact_count: int,
    merged_fact_count: int,
    uncovered_sources: list[str] | None = None,
) -> dict[str, Any]:
    """覆盖率与截断告警：原始/实际处理长度、分块数、成功/失败/截断数、事实数、未覆盖来源。"""
    ratio = round(plan.processed_chars / plan.original_chars, 4) if plan.original_chars else 1.0
    report: dict[str, Any] = {
        "original_chars": plan.original_chars,
        "processed_chars": plan.processed_chars,
        "omitted_chars": plan.omitted_chars,
        "coverage_ratio": ratio,
        "total_chunks": plan.total_chunks,
        "planned_chunks": plan.planned_chunks,
        "done_chunks": done_chunks,
        "failed_chunks": failed_chunks,
        "cached_chunks": cached_chunks,
        "truncated_chunks": max(0, plan.total_chunks - done_chunks),
        "fact_count_raw": raw_fact_count,
        "fact_count_merged": merged_fact_count,
        "uncovered_sources": uncovered_sources or [],
        "token_budget": plan.token_budget,
        "estimated_input_tokens": plan.estimated_input_tokens,
        "budget_exhausted": bool(plan.budget_exhausted or plan.truncated),
    }
    return report


def coverage_warning(report: dict[str, Any]) -> str | None:
    """把覆盖率报告转成用户可见的明确告警（没有未覆盖部分时返回 None）。"""
    parts: list[str] = []
    if report.get("truncated_chunks", 0) > 0:
        parts.append(
            f"素材分块 {report.get('total_chunks', 0)} 段，因 Token 预算/上限仅分析 "
            f"{report.get('done_chunks', 0)} 段（约覆盖 {report.get('coverage_ratio', 0):.0%} 原文）"
        )
    if report.get("failed_chunks", 0) > 0:
        parts.append(f"{report['failed_chunks']} 个分块分析失败（可恢复后重试）")
    uncovered = report.get("uncovered_sources") or []
    if uncovered:
        parts.append(f"未覆盖来源：{'、'.join(uncovered[:5])}")
    if not parts:
        return None
    return "素材覆盖不完整：" + "；".join(parts) + "。未分析部分的技术细节可能未纳入事实清单。"
