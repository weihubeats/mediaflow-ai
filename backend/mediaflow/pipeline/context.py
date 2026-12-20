"""管线运行上下文：阶段之间传递数据，全部在内存，落库由 recorder 负责。

Prompt 03：上下文预算 + 安全截断（不切断代码块/引用块/事实证据）+ 截断报告。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from mediaflow.branding.writing_context import WritingContext
from mediaflow.core.errors import ValidationError
from mediaflow.models.pipeline import MODE_CREATIVE, MODES


@dataclass
class GenerationContext:
    """一次生成运行的内存上下文。

    - config：生成配置快照（mode/instruction/target_words/style_rules/预算）；
    - outputs：{stage_key: output dict}，断点续跑时从 DB 恢复；
    - material：source_analysis 阶段装载的素材文本与结构化信息；
    - writing_context：作者身份 / 表达个性 / 文章习惯 / 品牌（Prompt 02，来自运行快照）；
    - context_report：本 run 内所有上下文截断/选取记录（明确告警，不假装完整）。
    """

    run_id: str
    mode: str = MODE_CREATIVE
    source_id: str | None = None
    article_id: str | None = None
    instruction: str = ""
    target_words: int = 3000
    target_words_explicit: bool = False
    style_rules: str = ""
    style_context: str = ""   # 风格画像（第九节：规则+语料片段，来自 StyleContextBuilder）
    style_stable_habits: list[dict[str, Any]] = field(default_factory=list)  # 多篇终稿稳定表达习惯
    style_recent_profiles: list[dict[str, Any]] = field(default_factory=list)  # 近期文章表达骨架（跨篇复用检测）
    writing_context: WritingContext | None = None  # 作者身份与表达习惯（运行快照，改动配置不影响历史）
    author_brand: dict[str, Any] = field(default_factory=dict)  # 作者品牌有效配置快照（确定性注入用）
    platform: str = "generic"
    article_type: str = ""
    article_type_source: str = ""  # explicit / auto / default
    article_type_profile: dict[str, Any] = field(default_factory=dict)
    article_type_plan: dict[str, Any] = field(default_factory=dict)
    effective_style: dict[str, Any] = field(default_factory=dict)  # 风格继承解析结果（resolve_effective_style）
    targeted_evidence: dict[str, Any] = field(default_factory=dict)  # targeted_research 输出（section_id -> evidence_bundle）
    narrative_type: str = ""
    provider_name: str = ""
    provider_id: str = ""
    model: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    # 文章级生成提交保护：租约 fencing token 与生成开始时的文章版本/更新时间基线
    lease_token: int | None = None
    article_baseline_version: int | None = None
    article_baseline_updated_at: str | None = None

    outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    material: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    context_report: list[dict[str, Any]] = field(default_factory=list)

    # 上下文预算（字符）；可被 config 覆盖
    budgets: dict[str, int] = field(default_factory=lambda: {
        "material_for_understand": 45000,
        "material_for_outline": 24000,
        "material_for_fact_extraction": 14000,
        "material_for_writing": 12000,
        "facts_for_writing": 30000,
        "facts_for_outline": 30000,
        "facts_for_review": 30000,
        "github_analysis_for_understand": 8000,
        "github_analysis_for_writing": 6000,
        "source_research_prompt": 16000,
        "section_source_evidence": 6000,
        "previous_context": 1500,
        "article_for_review": 30000,
        "article_for_deai": 30000,
        "article_for_style_polish": 24000,
        "targeted_evidence_per_section": 2400,
    })

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValidationError(f"未知生成模式: {self.mode}")

    # ---- 阶段输出 ----

    def output(self, stage_key: str) -> dict[str, Any]:
        output = self.outputs.get(stage_key)
        if output is None:
            raise ValidationError(f"阶段 {stage_key} 尚无输出（前置阶段未完成？）")
        return output

    def set_output(self, stage_key: str, output: dict[str, Any]) -> None:
        self.outputs[stage_key] = output

    def completed_stages(self) -> list[str]:
        return list(self.outputs.keys())

    # ---- 预算 ----

    def budget(self, name: str, default: int = 8000) -> int:
        value = self.budgets.get(name, default)
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def truncate_with_note(text: str, max_chars: int, label: str = "素材") -> str:
        """安全截断并附说明（兼容旧调用；截断报告由 stages 记录）。"""
        clipped, _info = safe_truncate(text, max_chars, label)
        return clipped


# ---------------------------------------------------------------------------
# 安全截断与 Markdown 块解析
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^(`{3,}|~{3,})")


def _line_protected_ranges(text: str) -> list[tuple[str, int, int]]:
    """找出代码块与引用块在原文中的区间（避免截断时切断它们）。"""
    lines = text.splitlines(keepends=True)
    ranges: list[tuple[str, int, int]] = []
    offset = 0
    in_fence = False
    fence_marker = ""
    fence_start = 0
    quote_start: int | None = None
    quote_end = 0
    for line in lines:
        stripped = line.lstrip()
        line_end = offset + len(line)
        if in_fence:
            bare = stripped.rstrip("\r\n").strip()
            if (
                bare.startswith(fence_marker)
                and len(bare) >= len(fence_marker)
                and set(bare) == {fence_marker[0]}
            ):
                ranges.append(("code", fence_start, line_end))
                in_fence = False
        else:
            match = _FENCE_RE.match(stripped)
            if match:
                if quote_start is not None:
                    ranges.append(("quote", quote_start, quote_end))
                    quote_start = None
                in_fence = True
                fence_marker = match.group(1)
                fence_start = offset
            elif stripped.startswith(">"):
                if quote_start is None:
                    quote_start = offset
                quote_end = line_end
            elif quote_start is not None:
                ranges.append(("quote", quote_start, quote_end))
                quote_start = None
        offset = line_end
    if in_fence:
        ranges.append(("code", fence_start, len(text)))
    if quote_start is not None:
        ranges.append(("quote", quote_start, quote_end))
    return ranges


def _inside_range(pos: int, ranges: list[tuple[str, int, int]]) -> tuple[str, int, int] | None:
    for item in ranges:
        if item[1] < pos < item[2]:
            return item
    return None


def safe_truncate(text: str, max_chars: int, label: str = "素材") -> tuple[str, dict[str, Any]]:
    """按预算安全截断：优先段落边界，绝不切断代码块/引用块；无法避免时明确告警。

    返回 (截断后文本, 报告 dict)。报告字段：
    truncated/original_chars/kept_chars/omitted_chars/skipped_code_blocks/skipped_quotes/protected_truncated
    """
    original = text or ""
    info: dict[str, Any] = {
        "truncated": False,
        "original_chars": len(original),
        "kept_chars": len(original),
        "omitted_chars": 0,
        "skipped_code_blocks": 0,
        "skipped_quotes": 0,
        "protected_truncated": False,
    }
    if max_chars <= 0:
        info.update(truncated=True, kept_chars=0, omitted_chars=len(original))
        return "", info
    if len(original) <= max_chars:
        return original, info

    ranges = _line_protected_ranges(original)
    cut = max_chars
    skipped: dict[str, int] = {"code": 0, "quote": 0}
    protected_truncated = False

    # 1) 若落点位于受保护块内部：优先退到块起点（整块省略），起点为 0 时整块保留或明确标记截断
    for _ in range(len(ranges) + 1):
        hit = _inside_range(cut, ranges)
        if hit is None:
            break
        kind, start, end = hit
        if start > 0:
            cut = start
            skipped[kind] += 1
            continue
        if end <= int(max_chars * 1.5):
            cut = end
            break
        protected_truncated = True
        break

    # 2) 回退到段落/换行边界（保持段落完整），仍不能落入受保护块
    if cut < len(original) and not protected_truncated:
        window = original[:cut]
        boundary = window.rfind("\n\n")
        if boundary >= int(cut * 0.5) and boundary > 0 and not _inside_range(boundary, ranges):
            cut = boundary
        else:
            newline = window.rfind("\n")
            if newline >= int(cut * 0.5) and newline > 0 and not _inside_range(newline, ranges):
                cut = newline
    cut = max(1, min(cut, len(original)))
    kept = original[:cut].rstrip()
    if not kept:
        kept = original[:cut]

    # 统计落点与原始预算之间被整块跳过的代码块/引用块
    skipped_code = sum(
        1 for kind, start, _end in ranges if kind == "code" and cut <= start < max_chars
    )
    skipped_quote = sum(
        1 for kind, start, _end in ranges if kind == "quote" and cut <= start < max_chars
    )
    if skipped_code == 0 and skipped["code"]:
        skipped_code = skipped["code"]
    if skipped_quote == 0 and skipped["quote"]:
        skipped_quote = skipped["quote"]

    omitted = len(original) - len(kept)
    skip_desc = ""
    if skipped_code or skipped_quote:
        parts = []
        if skipped_code:
            parts.append(f"{skipped_code} 个代码块")
        if skipped_quote:
            parts.append(f"{skipped_quote} 个引用块")
        skip_desc = f"（已跳过 {'、'.join(parts)}，避免在块内截断）"
    if protected_truncated:
        skip_desc += "（注意：含超出预算的代码块/引用块被截断，内容不完整）"
    note = (
        f"\n\n[系统提示：{label}因上下文预算被截断，原始长度 {len(original)} 字符，"
        f"保留前 {len(kept)} 字符，省略 {omitted} 字符{skip_desc}，"
        "请只基于以上内容工作，不要假设被截断部分的内容]"
    )
    info.update(
        truncated=True,
        kept_chars=len(kept),
        omitted_chars=omitted,
        skipped_code_blocks=skipped_code,
        skipped_quotes=skipped_quote,
        protected_truncated=protected_truncated,
    )
    return kept + note, info


def split_markdown_blocks(text: str) -> list[str]:
    """按空行切分 Markdown 块，代码块/引用块作为整体保留（用于按章节选素材）。"""
    lines = (text or "").splitlines()
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    fence_char = ""

    def flush() -> None:
        if current:
            block = "\n".join(current).strip()
            if block:
                blocks.append(block)
            current.clear()

    for line in lines:
        stripped = line.strip()
        if in_fence:
            current.append(line)
            if (
                stripped.startswith(fence_char)
                and len(stripped) >= 3
                and set(stripped) == {fence_char}
            ):
                in_fence = False
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush()
            in_fence = True
            fence_char = stripped[0]
            current.append(line)
            continue
        if not stripped:
            flush()
        else:
            current.append(line)
    flush()
    return blocks
