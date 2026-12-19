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
import math
import re
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# 默认预算：单次分块调用可安全放入的 Token（上下文窗口 128k 的保守预留）
DEFAULT_CONTEXT_WINDOW = 128000
DEFAULT_TOKEN_BUDGET = 400000      # 事实提取阶段总 Token 预算（输入+输出估算），支持 >10 分块
DEFAULT_RESERVED_PER_CALL = 2500   # 每块 Prompt 模板/指令预留 Token
DEFAULT_OUTPUT_RESERVED = 2048     # 每块输出预留 Token（按单块 JSON 提取的典型量保守估算）
DEFAULT_MAX_CHUNKS = 48            # 绝对安全上限（防止异常素材无限拆分）
MIN_CHUNK_CHARS = 400
# 估算器不保证精确：所有输入 Token 一律加 20% 保守余量后再参与预算判定。
TOKEN_ESTIMATE_MARGIN = 0.2

# 截断原因（写入覆盖率报告，禁止静默截断）
TRUNCATE_CONTEXT = "context_window"       # 单块即使拆到最小仍超上下文
TRUNCATE_BUDGET = "token_budget"          # 全局 Token 预算耗尽
TRUNCATE_MAX_CHUNKS = "max_chunks"        # 达到分块数硬上限


def estimate_tokens(text: str) -> int:
    """粗略 Token 估算：CJK≈1 token/字，其它≈4 字符/token（事前提示用，不虚构精确值）。"""
    raw = text or ""
    cjk = len(_CJK_RE.findall(raw))
    other = len(_CJK_RE.sub("", raw))
    return max(1, int(round(cjk + other / 4.0)))


def estimate_tokens_conservative(text: str, margin: float = TOKEN_ESTIMATE_MARGIN) -> int:
    """带保守余量的输入 Token 估算，预算判定只使用本函数的结果。"""
    return max(1, math.ceil(estimate_tokens(text) * (1.0 + max(0.0, margin))))


def chunk_token_cost(chunk: str, cfg: dict[str, int]) -> int:
    """单块完整成本 = 保守输入 Token + Prompt 指令预留 + 输出预留。"""
    return (
        estimate_tokens_conservative(chunk)
        + int(cfg["prompt_reserved"])
        + int(cfg["output_reserved"])
    )


def chunk_input_tokens(chunk: str) -> int:
    """单块输入 Token（保守估算，不含预留），用于覆盖率中的「实际处理 Token」。"""
    return estimate_tokens_conservative(chunk)


def fingerprint(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def budget_fingerprint(cfg: dict[str, int]) -> str:
    """影响分析结果的配置指纹：缓存键必须包含它，避免预算/上下文变化后错误复用。"""
    keys = (
        "context_window", "token_budget", "prompt_reserved",
        "output_reserved", "max_chunks", "chunk_chars",
    )
    payload = "|".join(f"{key}={int(cfg.get(key, 0))}" for key in keys)
    payload += f"|margin={TOKEN_ESTIMATE_MARGIN}"
    return fingerprint(payload)


@dataclass
class ChunkPlan:
    """分块计划：逐块 Token 校验 + 覆盖率统计 + 预算诊断。"""

    chunks: list[str] = field(default_factory=list)
    original_chars: int = 0
    original_estimated_tokens: int = 0   # 原始素材保守估算 Token
    processed_chars: int = 0
    processed_tokens: int = 0            # 已处理块的输入 Token（保守估算）
    omitted_chars: int = 0
    total_chunks: int = 0                # 计划切出的总块数（含未处理）
    planned_chunks: int = 0              # 预算内实际处理块数
    unprocessed_chunks: int = 0          # 因预算/上下文/上限未处理的块数
    chunk_chars: int = 0
    max_chunks: int = 0
    context_window: int = DEFAULT_CONTEXT_WINDOW
    prompt_reserved: int = DEFAULT_RESERVED_PER_CALL
    output_reserved: int = DEFAULT_OUTPUT_RESERVED
    budget_fingerprint: str = ""
    truncated: bool = False
    truncation_reasons: list[str] = field(default_factory=list)
    estimated_input_tokens: int = 0      # 预算消耗（输入+预留），兼容旧字段名
    budget_consumed_tokens: int = 0      # 预算消耗（输入+预留）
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

    # 兼容旧键 fact_reserved_per_call：它现在只表示 Prompt 指令预留，输出预留独立配置。
    prompt_default = _int("fact_reserved_per_call", DEFAULT_RESERVED_PER_CALL, 200, 20000)
    return {
        "context_window": _int("fact_context_window", DEFAULT_CONTEXT_WINDOW, 2000, 2_000_000),
        "token_budget": _int("fact_token_budget", DEFAULT_TOKEN_BUDGET, 2000, 2_000_000),
        "prompt_reserved": _int("fact_prompt_reserved", prompt_default, 200, 20000),
        "output_reserved": _int("fact_output_reserved", DEFAULT_OUTPUT_RESERVED, 200, 20000),
        "max_chunks": _int("fact_max_chunks", DEFAULT_MAX_CHUNKS, 2, 200),
        "chunk_chars": _int(
            "material_for_fact_extraction",
            14000,
            MIN_CHUNK_CHARS,
            100000,
        ),
    }


def _hard_split(text: str, limit: int) -> list[str]:
    """按字符硬切，优先落在换行边界以尽量保留代码/列表结构。

    切片区间首尾相接，不增删任何字符，因此覆盖率口径仍与原文严格一致。
    """
    limit = max(1, int(limit))
    if len(text) <= limit:
        return [text]
    pieces: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            newline = text.rfind("\n", start + max(1, int(limit * 0.7)), end)
            if newline > start:
                end = newline + 1
        piece = text[start:end]
        if piece:
            pieces.append(piece)
        start = end
    return pieces or [text]


def _pack_blocks(blocks: list[str], limit: int) -> list[str]:
    """按段落边界打包，超长块（典型如极长代码块）在段内按 _hard_split 硬切。"""
    pieces: list[str] = []
    current: list[str] = []
    size = 0
    for block in blocks:
        if len(block) > limit:
            if current:
                pieces.append("\n\n".join(current))
                current, size = [], 0
            pieces.extend(_hard_split(block, limit))
            continue
        added = len(block) + (2 if current else 0)
        # 标题/短行不单独占一块：允许与紧随的正文小幅溢出合并（后续逐块 Token 校验兜底）。
        effective_limit = limit + 64 if current and size <= 80 else limit
        if current and size + added > effective_limit:
            pieces.append("\n\n".join(current))
            current, size = [], 0
            added = len(block)
        current.append(block)
        size += added
    if current:
        pieces.append("\n\n".join(current))
    return pieces


def _chars_for_tokens(text: str, tokens: int) -> int:
    """按文本密度把 Token 预算换算为字符数（CJK≈1 token/字，其它≈4 字符/token）。"""
    if not text or tokens <= 0:
        return max(1, tokens)
    cjk = len(_CJK_RE.findall(text))
    density = (cjk + (len(text) - cjk) / 4.0) / len(text)
    if density <= 0:
        return max(1, tokens)
    return max(1, int(tokens / density))


def _split_piece(text: str, target_tokens: int, cfg: dict[str, int]) -> list[str]:
    """继续拆分一个块：优先段落边界，其次换行，最后硬切；每个子块都必须更短。"""
    if len(text) <= 1 or target_tokens <= 0:
        return []
    # 换算时把保守余量折进去，避免子块估算后仍超目标。
    effective = max(1, int(target_tokens / (1.0 + TOKEN_ESTIMATE_MARGIN)))
    target_chars = min(len(text) - 1, _chars_for_tokens(text, effective))
    target_chars = max(1, target_chars)

    from mediaflow.pipeline.context import split_markdown_blocks

    blocks = split_markdown_blocks(text) or [text]
    pieces = _pack_blocks(blocks, target_chars)
    if len(pieces) < 2 or any(len(piece) >= len(text) for piece in pieces):
        pieces = _hard_split(text, target_chars)
    return [piece for piece in pieces if piece and len(piece) < len(text)]


def plan_chunks(ctx, text: str, *, source_count: int = 1) -> ChunkPlan:
    """按「逐块 Token 校验 + 全局预算」规划分块（不存在字符数快速路径）。

    每个块都必须同时满足：
      chunk_input_tokens + prompt_reserved + output_reserved <= context_window
      累计 (chunk_input_tokens + prompt_reserved + output_reserved) <= token_budget
    预算不足时优先按段落边界再拆，超长代码块允许硬切但尽量退到换行边界；
    无法继续拆分的块明确记入未处理块与截断原因，绝不静默截断。
    """
    text = text or ""
    cfg = _resolve_budget(ctx, source_count=source_count)
    original = len(text)
    reserved = cfg["prompt_reserved"] + cfg["output_reserved"]
    plan = ChunkPlan(
        original_chars=original,
        original_estimated_tokens=estimate_tokens_conservative(text) if original else 0,
        chunk_chars=cfg["chunk_chars"],
        max_chunks=cfg["max_chunks"],
        context_window=cfg["context_window"],
        prompt_reserved=cfg["prompt_reserved"],
        output_reserved=cfg["output_reserved"],
        budget_fingerprint=budget_fingerprint(cfg),
        token_budget=cfg["token_budget"],
    )
    if original == 0:
        return plan

    usable_context = cfg["context_window"] - reserved
    if usable_context <= 0:
        # 预留本身已吃掉整个上下文：任何块都无法进入模型，明确标记，不伪造分析结果。
        plan.truncated = True
        plan.budget_exhausted = True
        plan.total_chunks = plan.unprocessed_chunks = 1
        plan.omitted_chars = original
        plan.truncation_reasons = [TRUNCATE_CONTEXT]
        return plan

    # 基础块：段落聚合，块长同时受聚焦度(chunk_chars)与上下文可容纳字符约束。
    # 字符→Token 用 CJK 密度保守换算，保证 ASCII 代码不会被过度拆分。
    context_chars = min(original, _chars_for_tokens(text, usable_context))
    char_cap = min(cfg["chunk_chars"], max(MIN_CHUNK_CHARS, context_chars))
    from mediaflow.pipeline.context import split_markdown_blocks

    atomic: list[str] = []
    for piece in _pack_blocks(split_markdown_blocks(text) or [text], char_cap):
        queue: list[str] = [piece]
        while queue:
            candidate = queue.pop(0)
            if chunk_token_cost(candidate, cfg) <= cfg["context_window"]:
                atomic.append(candidate)
                continue
            subs = _split_piece(candidate, usable_context, cfg)
            if subs and len(subs) >= 2:
                queue = subs + queue
            else:
                # 最小单元仍超窗口：保留为不可处理块，后续阶段明确告警。
                atomic.append(candidate)

    # 全局预算分配：逐块独立估算，不用首块成本代替所有块。
    accepted: list[str] = []
    pending: deque[str] = deque(atomic)
    total_chunks = len(atomic)
    remaining = cfg["token_budget"]
    stop_reason = ""
    while pending:
        candidate = pending.popleft()
        cost = chunk_token_cost(candidate, cfg)
        if (
            cost <= cfg["context_window"]
            and cost <= remaining
            and len(accepted) < cfg["max_chunks"]
        ):
            accepted.append(candidate)
            remaining -= cost
            continue

        if len(accepted) >= cfg["max_chunks"]:
            stop_reason = TRUNCATE_MAX_CHUNKS
            break
        if cost > cfg["context_window"]:
            stop_reason = TRUNCATE_CONTEXT
            break
        # 预算不足：优先段落边界继续拆，让较小的块仍有机会进入本轮预算。
        if remaining > reserved:
            subs = _split_piece(candidate, remaining - reserved, cfg)
            if subs and len(subs) >= 2:
                pending.extendleft(reversed(subs))
                total_chunks += len(subs) - 1
                continue
        stop_reason = TRUNCATE_BUDGET
        break

    # 未处理块 = 当前失败块 + 队列中剩余块，全部属于原文尾部（前缀式覆盖）。
    unprocessed = [candidate] + list(pending) if stop_reason else []
    plan.chunks = accepted
    plan.total_chunks = total_chunks
    plan.planned_chunks = len(accepted)
    plan.unprocessed_chunks = len(unprocessed)
    plan.processed_tokens = sum(chunk_input_tokens(chunk) for chunk in accepted)
    plan.budget_consumed_tokens = sum(chunk_token_cost(chunk, cfg) for chunk in accepted)
    plan.estimated_input_tokens = plan.budget_consumed_tokens
    # 每个被丢弃块额外计 2 字符的 \n\n 分隔；全部丢弃时原文内并无分隔符，故用 original 封顶。
    plan.omitted_chars = min(original, sum(len(chunk) for chunk in unprocessed) + 2 * len(unprocessed))
    plan.processed_chars = max(0, original - plan.omitted_chars)
    plan.truncated = bool(unprocessed)
    plan.budget_exhausted = plan.truncated
    if stop_reason:
        plan.truncation_reasons = [stop_reason]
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


def chunk_cache_key(chunk: str, prompt_version: str, extra: str = "", *, config_key: str = "") -> str:
    """分块缓存键：素材指纹 + Prompt 版本 + 关键上下文 + 预算/上下文配置指纹。

    config_key 来自 budget_fingerprint()：改预算或模型上下文后缓存必然失效，
    避免用旧预算下的分析结果冒充新预算结果。空 config_key 保持旧签名兼容。
    """
    parts = [fingerprint(chunk), str(prompt_version), extra]
    if config_key:
        parts.append(str(config_key))
    return fingerprint("|".join(parts))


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
    """覆盖率与截断告警：原始/实际处理字符与 Token、分块数、预算消耗、截断原因。"""
    ratio = round(plan.processed_chars / plan.original_chars, 4) if plan.original_chars else 1.0
    report: dict[str, Any] = {
        "original_chars": plan.original_chars,
        "original_estimated_tokens": plan.original_estimated_tokens,
        "processed_chars": plan.processed_chars,
        "processed_tokens": plan.processed_tokens,
        "omitted_chars": plan.omitted_chars,
        "coverage_ratio": ratio,
        "total_chunks": plan.total_chunks,
        "planned_chunks": plan.planned_chunks,
        "done_chunks": done_chunks,
        "failed_chunks": failed_chunks,
        "cached_chunks": cached_chunks,
        "unprocessed_chunks": plan.unprocessed_chunks,
        "truncated_chunks": max(0, plan.total_chunks - done_chunks),
        "fact_count_raw": raw_fact_count,
        "fact_count_merged": merged_fact_count,
        "uncovered_sources": uncovered_sources or [],
        "token_budget": plan.token_budget,
        "context_window": plan.context_window,
        "prompt_reserved": plan.prompt_reserved,
        "output_reserved": plan.output_reserved,
        "budget_fingerprint": plan.budget_fingerprint,
        "budget_consumed_tokens": plan.budget_consumed_tokens,
        "estimated_input_tokens": plan.estimated_input_tokens,
        "truncation_reasons": list(plan.truncation_reasons),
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
    elif report.get("omitted_chars", 0) > 0:
        parts.append(f"因预算/上下文限制省略原文 {report['omitted_chars']} 字符")
    if report.get("unprocessed_chunks", 0) > 0:
        parts.append(f"{report['unprocessed_chunks']} 个分块未处理（非静默截断）")
    reasons = report.get("truncation_reasons") or []
    if reasons:
        parts.append("截断原因：" + "、".join(str(reason) for reason in reasons))
    if report.get("failed_chunks", 0) > 0:
        parts.append(f"{report['failed_chunks']} 个分块分析失败（可恢复后重试）")
    uncovered = report.get("uncovered_sources") or []
    if uncovered:
        parts.append(f"未覆盖来源：{'、'.join(uncovered[:5])}")
    if not parts:
        return None
    return "素材覆盖不完整：" + "；".join(parts) + "。未分析部分的技术细节可能未纳入事实清单。"
