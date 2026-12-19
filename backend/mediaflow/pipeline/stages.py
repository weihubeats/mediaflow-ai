"""13 个生成阶段（第二节）。

每个阶段只负责「取上下文 → 渲染 prompt → 调 Provider → 校验/兜底 → 返回输出」；
编排、进度持久化、取消、恢复由 runner 负责。AI 调用期间不持有任何数据库事务。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

from mediaflow.ai.base import GenerateRequest, GenerateResult
from mediaflow.branding.service import (
    apply_brand_to_content_detailed,
    detach_brand_segments,
    validate_brand_application,
)
from mediaflow.core.errors import ValidationError
from mediaflow.models.pipeline import STAGE_CANCELLED, STAGE_FAILED, STAGE_SUCCESS
from mediaflow.pipeline.claims import build_claim_report, recheck_revision_claims
from mediaflow.pipeline.context import GenerationContext, safe_truncate, split_markdown_blocks
from mediaflow.pipeline.cost import compute_cost
from mediaflow.pipeline.editorial import (
    analyze_outline_quality,
    brief_quality_checks,
    detect_article_repetition,
)
from mediaflow.pipeline.fact_evidence import (
    build_fact_index,
    build_fact_references,
    build_global_summary,
    check_fact_coverage,
    compact_facts_for_prompt,
    dedupe_facts_global,
    detect_fact_conflicts,
    format_reference_line,
    normalize_sources,
    retrieve_facts_for_query,
    verify_facts,
)
from mediaflow.pipeline.image_semantics import build_image_metadata
from mediaflow.pipeline.images import (
    allowed_image_urls,
    filter_unknown_images,
    inject_semantic_images,
    match_images_to_sections,
)
from mediaflow.pipeline.layered_analysis import (
    build_coverage_report,
    chunk_cache_key,
    coverage_warning,
    detect_uncovered_sources,
    plan_chunks,
    summarize_chunk,
)
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.validators import (
    detect_experience_fabrication,
    filter_fabricated_data,
    final_checks,
    load_json_from_llm,
    normalize_article_punctuation,
    repeated_self_intro_warning,
    section_overlap_warning,
    soften_ai_cliches,
    strip_trailing_punctuation,
    validate_claims,
    validate_editorial_brief,
    validate_facts,
    validate_markdown_output,
    validate_outline,
    validate_understanding,
)
from mediaflow.sources.material_view import ArticleMaterialView, build_material_view
from mediaflow.tasks.context import TaskCancelledError

logger = logging.getLogger(__name__)

ProgressHook = Callable[[str, str], Awaitable[None]]  # (stage_key, message)

# 阶段序列（唯一事实来源；runner 按此执行/恢复）
STAGE_SEQUENCE: list[str] = [
    "source_analysis",
    "understand",
    "fact_extraction",
    "angle_selection",
    "editorial_brief",
    "outline",
    "outline_review",
    "writing",
    "article_assembly",
    "title_generation",
    "quality_review",
    "quality_revise",
    "deai",
    "final_validation",
]

STAGE_LABELS: dict[str, str] = {
    "source_analysis": "读取素材",
    "understand": "AI 理解素材",
    "fact_extraction": "提取关键事实",
    "angle_selection": "选择创作角度",
    "editorial_brief": "生成文章策划",
    "outline": "生成大纲",
    "outline_review": "大纲审查",
    "writing": "分章节写作",
    "article_assembly": "组装文章",
    "title_generation": "生成标题候选",
    "quality_review": "质量检查",
    "quality_revise": "按问题清单修订",
    "deai": "去 AI 味",
    "final_validation": "最终校验",
}

# 本地确定性阶段（无模型调用）：同样记录 StageRun（耗时/重试/失败观测），但不计入 Token/费用
LOCAL_STAGE_KEYS: frozenset[str] = frozenset(
    {"source_analysis", "article_assembly", "final_validation"}
)


class PipelineCancelled(Exception):
    """任务在阶段之间/章节之间被取消（runner 捕获后标记 CANCELLED）。"""


class StageTimeoutError(TimeoutError):
    """单次 AI 调用超过阶段级超时时间（可配置 ai.timeout_seconds）。"""


class StageDeps:
    """阶段共享依赖：Provider / PromptManager / Recorder / 进度与取消 / 费用与超时。"""

    def __init__(
        self,
        provider,  # AIProvider
        prompts: PromptManager,
        recorder,  # StageRecorder
        run_id: str,
        progress: ProgressHook | None = None,
        *,
        check_cancel: Callable[[], None] | None = None,
        model: str = "",
        provider_name: str = "",
        pricing: dict | None = None,
        call_timeout_seconds: float | None = 120.0,
        template_version_overrides: dict[str, str] | None = None,
    ):
        self.provider = provider
        self.prompts = prompts
        self.recorder = recorder
        self.run_id = run_id
        self.progress = progress or (lambda stage, message: _noop())
        self.check_cancel = check_cancel or (lambda: None)
        self.model = model or getattr(provider, "model", "") or ""
        self.provider_name = provider_name or getattr(provider, "name", "") or ""
        self.pricing = pricing or {}
        try:
            timeout = float(call_timeout_seconds) if call_timeout_seconds is not None else 0.0
        except (TypeError, ValueError):
            timeout = 0.0
        self.call_timeout_seconds = timeout if timeout > 0 else None
        self._overrides = template_version_overrides or {}
        self._stage_attempt = 1
        self._call_counts: dict[str, int] = {}

    @property
    def current_attempt(self) -> int:
        return self._stage_attempt

    async def prepare_stage(self, stage_key: str) -> int:
        """进入阶段：确定本次尝试序号（该阶段历史最大 attempt + 1），重置调用计数。"""
        self._stage_attempt = await self.recorder.next_stage_attempt(self.run_id, stage_key)
        self._call_counts[stage_key] = 0
        return self._stage_attempt

    async def begin_ai(
        self,
        stage_key: str,
        template_key: str,
        template_version: str,
        rendered_prompt: str,
        *,
        item_key: str = "",
    ) -> str:
        """记录 StageRun RUNNING（含渲染后的 prompt 快照、尝试序号与调用序号）。"""
        call_index = self._call_counts.get(stage_key, 0) + 1
        self._call_counts[stage_key] = call_index
        return await self.recorder.start_stage(
            self.run_id,
            stage_key,
            attempt=self._stage_attempt,
            call_index=call_index,
            item_key=item_key,
            template_key=template_key,
            template_version=template_version,
            model=self.model,
            provider_name=self.provider_name,
            rendered_prompt=rendered_prompt,
        )

    async def begin_local_stage(self, stage_key: str) -> str:
        """记录本地确定性阶段（无模型调用）的 StageRun，用于耗时/重试/失败观测。"""
        return await self.recorder.start_stage(
            self.run_id,
            stage_key,
            attempt=self._stage_attempt,
            call_index=1,
            item_key="",
            template_key="",
            template_version="local",
            model="",
            provider_name="",
            rendered_prompt=None,
        )

    async def call_provider(self, stage_run_id: str, request: GenerateRequest) -> GenerateResult:
        """带超时的 Provider 调用；超时类错误自动重试一次，仍失败再把 StageRun 标为终态并抛出。"""
        attempts = 2
        for attempt in range(1, attempts + 1):
            try:
                if self.call_timeout_seconds:
                    return await asyncio.wait_for(
                        self.provider.generate(request), timeout=self.call_timeout_seconds
                    )
                return await self.provider.generate(request)
            except asyncio.CancelledError:
                await self.end_ai(
                    stage_run_id,
                    status=STAGE_CANCELLED,
                    error="任务被取消（AI 调用中断）",
                    error_code="cancelled",
                )
                raise
            except TimeoutError as exc:
                error = StageTimeoutError(
                    f"AI 调用超时（超过 {self.call_timeout_seconds:g}s）"
                    if self.call_timeout_seconds
                    else "AI 调用超时"
                )
                if attempt < attempts:
                    logger.warning("AI 调用超时，重试第 %s 次（stage_run=%s）", attempt, stage_run_id)
                    await asyncio.sleep(0.5)
                    continue
                await self.end_ai(
                    stage_run_id, status=STAGE_FAILED, error=str(error), error_code="timeout"
                )
                raise error from exc
            except Exception as exc:
                message = str(exc) or exc.__class__.__name__
                is_timeout = "timed out" in message.lower() or "timeout" in message.lower()
                if is_timeout and attempt < attempts:
                    logger.warning("Provider 超时，重试第 %s 次（stage_run=%s）：%s", attempt, stage_run_id, message)
                    await asyncio.sleep(0.5)
                    continue
                error_code = "timeout" if is_timeout else "provider_error"
                await self.end_ai(
                    stage_run_id,
                    status=STAGE_FAILED,
                    error=f"Provider 调用失败：{message}",
                    error_code=error_code,
                )
                raise

    async def end_ai(
        self,
        stage_run_id: str,
        *,
        status: str,
        output: dict | None = None,
        error: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        error_code: str = "",
    ) -> None:
        cost: float | None = None
        currency = ""
        if input_tokens is not None or output_tokens is not None:
            cost, currency = compute_cost(
                self.pricing,
                self.provider_name,
                self.model,
                input_tokens or 0,
                output_tokens or 0,
            )
        await self.recorder.finish_stage(
            stage_run_id,
            status=status,
            output=output,
            error=error,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost=cost,
            currency=currency,
            error_code=error_code,
        )


async def _noop() -> None:
    return None


async def _generate_json(deps: StageDeps, stage_key: str, prompt: str,
                         template_key: str, template_version: str, *,
                         max_tokens: int = 4096,
                         temperature: float = 0.6) -> tuple[dict, int, int]:
    """调 Provider 解析 JSON，同时记录 StageRun；返回 (data, input_tokens, output_tokens)。

    失败分类：超时（timeout）、Provider 错误（provider_error）、空内容（empty_response）、
    非法 JSON（invalid_json）；已返回的 Token 在失败时也照常记账（真实消耗）。
    """
    stage_run_id = await deps.begin_ai(stage_key, template_key, template_version, prompt)
    result = await deps.call_provider(
        stage_run_id,
        GenerateRequest(
            prompt=prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=True,
        ),
    )
    input_tokens = int(result.input_tokens or 0)
    output_tokens = int(result.output_tokens or 0)
    raw_text = result.text or ""
    if not raw_text.strip():
        error = ValidationError(f"AI 返回空内容（阶段 {stage_key}）")
        await deps.end_ai(
            stage_run_id,
            status=STAGE_FAILED,
            error=str(error),
            error_code="empty_response",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        raise error
    try:
        data = load_json_from_llm(raw_text)
    except ValueError as exc:
        error = ValidationError(f"AI 返回非法 JSON：{exc}")
        await deps.end_ai(
            stage_run_id,
            status=STAGE_FAILED,
            error=str(error),
            error_code="invalid_json",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        raise error from exc
    await deps.end_ai(
        stage_run_id,
        status=STAGE_SUCCESS,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
    return data, input_tokens, output_tokens


# ---------------------------------------------------------------------------
# 事实证据链辅助
# ---------------------------------------------------------------------------


def _ctx_sources(ctx: GenerationContext) -> list[dict]:
    """当前运行可用的来源列表（多来源/单来源/手动素材兜底）。"""
    sources = ctx.material.get("sources")
    if isinstance(sources, list) and sources:
        return [item for item in sources if isinstance(item, dict)]
    source_row = ctx.material.get("source_row")
    if isinstance(source_row, dict) and source_row:
        return [source_row]
    return []


def _material_kwargs(ctx: GenerationContext) -> dict:
    return {
        "material_text": str(ctx.material.get("material_text") or ""),
        "manual_title": str(ctx.material.get("manual_title") or ctx.material.get("title") or ""),
    }


def _writing_material_text(ctx: GenerationContext) -> str:
    """写作阶段专用素材：优先使用筛选后的 ArticleMaterialView。

    完整原文仍保留在 ctx.material["material_text"]，供 fact_extraction 等核查阶段使用。
    """
    view_data = ctx.material.get("material_view")
    full_text = str(ctx.material.get("material_text") or "")
    if not isinstance(view_data, dict) or not view_data:
        return full_text
    view = ArticleMaterialView.from_dict(view_data)
    # 没有可识别章节且没有排除项：手动素材/非 GitHub 来源，退回完整原文，
    # 避免把筛选视图的空壳当成素材（历史行为保持兼容）。
    if not view.included_sections and not view.excluded_content:
        return full_text
    return view.to_prompt_text(max_chars=40000) or full_text


def _collect_source_sections(ctx: GenerationContext) -> list[dict]:
    """汇总所有来源的 README 章节语义标注（多来源合并时按 key 去重）。"""
    sections: list[dict] = []
    seen: set[str] = set()
    sources = ctx.material.get("sources")
    if not isinstance(sources, list) or not sources:
        meta = ctx.material.get("source_row") or {}
        sources = [meta] if isinstance(meta, dict) else []
    for source in sources:
        if not isinstance(source, dict):
            continue
        metadata = source.get("metadata") or {}
        if not isinstance(metadata, dict):
            continue
        for section in metadata.get("markdown_sections") or []:
            if not isinstance(section, dict):
                continue
            key = str(section.get("key") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            sections.append(dict(section))
    return sections


def _writing_facts(ctx: GenerationContext, facts: list[dict]) -> list[dict]:
    """写作阶段的事实过滤：排除落在被过滤章节（行号/推广链接）内的事实。

    事实核查阶段仍可用完整原文；这里只限制进入写作 Prompt 的事实清单。
    """
    view = ctx.material.get("material_view") or {}
    excluded = view.get("excluded_content") or []
    if not excluded or not isinstance(excluded, list):
        return facts
    ranges: list[tuple[int, int]] = []
    promo_urls: set[str] = set()
    for item in excluded:
        if not isinstance(item, dict):
            continue
        start, end = item.get("start_line"), item.get("end_line")
        if isinstance(start, int) and isinstance(end, int) and start > 0:
            ranges.append((start, end))
        for url in item.get("link_urls") or []:
            if len(str(url)) > 12:
                promo_urls.add(str(url).lower())
    if not ranges and not promo_urls:
        return facts

    def _as_int(value: Any) -> int | None:
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    result: list[dict] = []
    for fact in facts or []:
        if not isinstance(fact, dict):
            continue
        ref = str(fact.get("source_file_path") or fact.get("source_ref") or "")
        start = _as_int(fact.get("source_line_start"))
        end = _as_int(fact.get("source_line_end"))
        if (start is None or end is None) and ("README" in ref.upper() or not ref):
            match = re.search(r"第\s*(\d+)\s*[-–]\s*(\d+)\s*行", str(fact.get("source_location") or ""))
            if match:
                start, end = int(match.group(1)), int(match.group(2))
        if start is not None and end is not None and ("README" in ref.upper() or not ref):
            if any(start <= excluded_end and end >= excluded_start for excluded_start, excluded_end in ranges):
                continue
        blob = json.dumps(fact, ensure_ascii=False).lower()
        if any(url in blob for url in promo_urls):
            continue
        result.append(fact)
    return result


def _writing_identity(
    ctx: GenerationContext,
    *,
    section_index: int = 1,
    section_total: int = 1,
    include_brand: bool = True,
) -> str:
    """作者身份/表达习惯（Prompt 02）；无配置或未生成快照时返回空字符串。"""
    if ctx.writing_context is None:
        return ""
    return ctx.writing_context.render(
        article_title=str(ctx.material.get("title") or ""),
        article_category=ctx.article_type or ctx.mode,
        section_index=section_index,
        section_total=section_total,
        include_brand=include_brand,
    )


# ---------------------------------------------------------------------------
# 作者品牌确定性应用辅助（Program-controlled opening / ending / signature）
# ---------------------------------------------------------------------------


def _brand_config_for_ctx(ctx: GenerationContext) -> dict:
    """取本次运行固化的有效品牌配置；faithful 模式固定返回空（不注入品牌）。"""
    if ctx.mode == "faithful":
        return {}
    config = ctx.author_brand or {}
    if not config and ctx.writing_context is not None:
        config = dict(ctx.writing_context.author_brand or {})
    return dict(config) if isinstance(config, dict) else {}


def _brand_article_title(ctx: GenerationContext) -> str:
    return str(
        ctx.extra.get("selected_title")
        or ctx.material.get("manual_title")
        or ctx.material.get("title")
        or ""
    )


def _brand_article_category(ctx: GenerationContext) -> str:
    return str(ctx.article_type or ctx.mode or "")


def _add_warning_once(ctx: GenerationContext, message: str) -> None:
    if message and message not in ctx.warnings:
        ctx.warnings.append(message)


def _brand_report_summary(report: dict) -> dict:
    return {
        "enabled": report.get("enabled", {}),
        "applied": report.get("applied", {}),
        "present": report.get("present", {}),
        "duplicate_warnings": report.get("duplicate_warnings", []),
        "warnings": report.get("warnings", []),
        "template_errors": report.get("template_errors", {}),
    }


def _apply_author_brand(
    ctx: GenerationContext,
    content: str,
    *,
    article_title: str | None = None,
    article_category: str | None = None,
) -> dict:
    config = _brand_config_for_ctx(ctx)
    report = apply_brand_to_content_detailed(
        content,
        config,
        article_title=_brand_article_title(ctx) if article_title is None else article_title,
        article_category=(
            _brand_article_category(ctx) if article_category is None else article_category
        ),
    )
    for warning in report["warnings"]:
        _add_warning_once(ctx, f"作者品牌：{warning}")
    return report


def _sources_summary(ctx: GenerationContext) -> list[dict]:
    normalized = normalize_sources(_ctx_sources(ctx), **_material_kwargs(ctx))
    return [
        {
            "source_id": str(item.get("id") or ""),
            "source_title": str(item.get("title") or item.get("url") or "未命名来源"),
            "source_url": str(item.get("url") or ""),
            "source_type": str(item.get("source_type") or ""),
        }
        for item in normalized
    ]


def _github_source_files(ctx: GenerationContext) -> list[str]:
    analysis = ctx.material.get("github_analysis")
    if not isinstance(analysis, dict):
        return []
    paths: list[str] = []
    for item in ((analysis.get("sampling") or {}).get("files") or []):
        if isinstance(item, dict) and item.get("path"):
            paths.append(str(item["path"]))
    return paths[:30]


# ---------------------------------------------------------------------------
# 上下文管理辅助（Prompt 03：按阶段/章节选素材、选事实、截断告警）
# ---------------------------------------------------------------------------


def _record_context(
    ctx: GenerationContext,
    stage_key: str,
    label: str,
    info: dict[str, Any],
    *,
    kind: str = "truncation",
    warning: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    entry: dict[str, Any] = {"stage": stage_key, "label": label, "kind": kind}
    for key, value in (info or {}).items():
        if key in ("truncated", "original_chars", "kept_chars", "omitted_chars",
                   "skipped_code_blocks", "skipped_quotes", "protected_truncated"):
            entry[key] = value
    if extra:
        entry.update(extra)
    ctx.context_report.append(entry)
    if warning and warning not in ctx.warnings:
        ctx.warnings.append(warning)


def _ctx_truncate(
    ctx: GenerationContext, stage_key: str, text: str, budget: int, label: str
) -> str:
    """安全截断 + 明确告警（记录到 ctx.context_report 与 ctx.warnings）。"""
    clipped, info = safe_truncate(text, budget, label)
    if info.get("truncated"):
        warning = (
            f"上下文截断（{stage_key}·{label}）：保留前 {info['kept_chars']}/"
            f"{info['original_chars']} 字符，省略 {info['omitted_chars']} 字符"
        )
        skipped_code = int(info.get("skipped_code_blocks") or 0)
        skipped_quote = int(info.get("skipped_quotes") or 0)
        if skipped_code or skipped_quote:
            warning += f"，跳过 {skipped_code} 个代码块、{skipped_quote} 个引用块（避免块内截断）"
        if info.get("protected_truncated"):
            warning += "；含超出预算的代码块/引用被截断（内容不完整）"
        _record_context(ctx, stage_key, label, info, warning=warning)
    return clipped


def _select_compact_facts(
    ctx: GenerationContext,
    stage_key: str,
    facts: list[dict],
    budget: int,
    label: str,
) -> tuple[list[dict], int]:
    """按预算选择完整事实条目（绝不切半条事实/证据），超出时明确告警。"""
    compact = compact_facts_for_prompt(_writing_facts(ctx, facts), limit=60, excerpt_chars=160)
    if not compact:
        return [], 0
    selected: list[dict] = []
    used = 2
    for item in compact:
        size = len(json.dumps(item, ensure_ascii=False)) + 2
        if selected and used + size > budget:
            break
        selected.append(item)
        used += size
    omitted = len(compact) - len(selected)
    if omitted:
        warning = (
            f"上下文截断（{stage_key}·{label}）：保留 {len(selected)}/{len(compact)} "
            f"条完整事实，省略 {omitted} 条（不拆分事实条目与证据）"
        )
        _record_context(
            ctx,
            stage_key,
            label,
            {
                "truncated": True,
                "original_chars": len(json.dumps(compact, ensure_ascii=False)),
                "kept_chars": len(json.dumps(selected, ensure_ascii=False)),
                "omitted_chars": 0,
                "skipped_code_blocks": 0,
                "skipped_quotes": 0,
                "protected_truncated": False,
            },
            warning=warning,
            extra={
                "facts_total": len(compact),
                "facts_kept": len(selected),
                "facts_omitted": omitted,
                "budget": budget,
            },
        )
    return selected, len(compact)


# 长素材事实提取：按段落分块逐块提取，避免 head-only 截断丢掉素材后半部分
MAX_FACT_EXTRACTION_CHUNKS = 10
MAX_MERGED_FACTS = 60


def _split_material_chunks(
    text: str, chunk_chars: int, max_chunks: int = MAX_FACT_EXTRACTION_CHUNKS
) -> tuple[list[str], bool]:
    """把素材按 Markdown 段落边界切成不超过 chunk_chars 的块。

    返回 (chunks, truncated)：仅当块数超过 max_chunks 时截断并返回 truncated=True。
    块内不切断代码块/引用块；单个超长块按字符硬切兜底。
    """
    if chunk_chars <= 0 or len(text) <= chunk_chars:
        return ([text] if text else []), False
    blocks = split_markdown_blocks(text)
    if not blocks:
        return [text[:chunk_chars]], len(text) > chunk_chars
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for block in blocks:
        pieces = [block]
        if len(block) > chunk_chars:
            pieces = [
                block[i : i + chunk_chars] for i in range(0, len(block), chunk_chars)
            ]
        for piece in pieces:
            piece_size = len(piece) + 2
            if current and size + piece_size > chunk_chars:
                chunks.append("\n\n".join(current))
                current, size = [], 0
            current.append(piece)
            size += piece_size
    if current:
        chunks.append("\n\n".join(current))
    truncated = len(chunks) > max_chunks
    return chunks[:max_chunks], truncated


def _merge_chunk_facts(
    chunk_fact_lists: list[list[dict]], limit: int = MAX_MERGED_FACTS
) -> list[dict]:
    """合并各分块提取的事实：轮询交错保留各段覆盖度，按 fact_text 去重并重编 fact_id。"""
    seen: set[str] = set()
    merged: list[dict] = []
    max_len = max((len(items) for items in chunk_fact_lists), default=0)
    for position in range(max_len):
        for items in chunk_fact_lists:
            if position >= len(items):
                continue
            item = items[position]
            text = str(
                item.get("fact_text")
                or item.get("fact")
                or item.get("value")
                or ""
            )
            key = re.sub(r"\s+", "", text).lower()
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append(item)
            if len(merged) >= limit:
                break
        if len(merged) >= limit:
            break
    renumbered: list[dict] = []
    for index, item in enumerate(merged, start=1):
        clone = dict(item)
        clone["fact_id"] = f"fact-{index}"
        renumbered.append(clone)
    return renumbered


def _dedupe_strings(items: list[Any], limit: int) -> list[str]:
    out: list[str] = []
    for item in items:
        value = str(item).strip()
        if value and value not in out:
            out.append(value)
        if len(out) >= limit:
            break
    return out


def _keywords(texts: list[Any]) -> set[str]:
    tokens: set[str] = set()
    for text in texts:
        value = str(text or "")
        for match in re.findall(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]{1,}", value):
            tokens.add(match.lower())
        for run in re.findall(r"[\u4e00-\u9fff]{2,}", value):
            if len(run) <= 4:
                tokens.add(run)
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    return {token for token in tokens if len(token) >= 2}


def _compact_github_analysis(
    ctx: GenerationContext,
    stage_key: str,
    analysis: Any,
    budget: int,
    label: str = "GitHub 仓库分析",
) -> dict | None:
    """仓库分析报告按预算压缩（保留章节内容与采样文件定位，避免每章重复塞入完整报告）。"""
    if not isinstance(analysis, dict) or not analysis:
        return None
    sections_raw = analysis.get("sections") or []
    sections: list[dict] = []
    if isinstance(sections_raw, list):
        for sec in sections_raw:
            if not isinstance(sec, dict):
                continue
            item: dict[str, Any] = {}
            for key in ("key", "title", "content"):
                if sec.get(key) not in (None, ""):
                    item[key] = sec.get(key)
            evidence = sec.get("evidence")
            if isinstance(evidence, list) and evidence:
                item["evidence"] = evidence[:6]
            if item:
                sections.append(item)
    files_raw = ((analysis.get("sampling") or {}).get("files") or [])
    files: list[dict] = []
    if isinstance(files_raw, list):
        for f in files_raw:
            if not isinstance(f, dict):
                continue
            item = {}
            for key in ("path", "category", "chars", "line_start", "line_end", "evidence_type"):
                if f.get(key) not in (None, ""):
                    item[key] = f.get(key)
            if item:
                files.append(item)
    compact: dict[str, Any] = {}
    for key in ("project", "repo_url", "branch", "commit_sha", "note"):
        if analysis.get(key) not in (None, ""):
            compact[key] = analysis.get(key)
    compact["sections"] = sections
    if files:
        compact["sampling"] = {"files": files}
    original_sections = len(sections)
    original_files = len(files)

    def _size() -> int:
        return len(json.dumps(compact, ensure_ascii=False))

    if _size() > budget:
        while files and _size() > budget:
            files.pop()
        compact["sampling"] = {"files": files}
        if not files:
            compact.pop("sampling", None)
    dropped_sections = 0
    while len(compact.get("sections") or []) > 1 and _size() > budget:
        compact["sections"] = compact["sections"][:-1]
        dropped_sections += 1
    protected_note = False
    for _ in range(5):
        if _size() <= budget:
            break
        sections_now = compact.get("sections") or []
        if not sections_now:
            break
        target = max(sections_now, key=lambda s: len(str(s.get("content") or "")))
        content = str(target.get("content") or "")
        if not content:
            break
        overflow = _size() - budget
        clipped, info = safe_truncate(content, max(80, len(content) - overflow - 32), "仓库分析章节")
        if not info.get("truncated"):
            break
        target["content"] = clipped
        protected_note = protected_note or bool(info.get("protected_truncated"))

    kept_sections = len(compact.get("sections") or [])
    kept_files = len(files)
    if dropped_sections or kept_files < original_files or protected_note:
        warning = (
            f"上下文截断（{stage_key}·{label}）：保留 {kept_sections}/{original_sections} 个章节、"
            f"{kept_files}/{original_files} 个采样文件"
        )
        if protected_note:
            warning += "；含超出预算的代码块/引用被截断（内容不完整）"
        _record_context(
            ctx,
            stage_key,
            label,
            {
                "truncated": True,
                "original_chars": 0,
                "kept_chars": _size(),
                "omitted_chars": 0,
                "skipped_code_blocks": 0,
                "skipped_quotes": 0,
                "protected_truncated": protected_note,
            },
            warning=warning,
            extra={
                "sections_total": original_sections,
                "sections_kept": kept_sections,
                "files_total": original_files,
                "files_kept": kept_files,
                "budget": budget,
            },
        )
    return compact


def _select_material_for_section(
    ctx: GenerationContext,
    stage_key: str,
    section: dict,
    material: str,
    budget: int,
    *,
    index: int,
    total: int,
) -> str:
    """按章节主题从长素材中选取相关段落（代码块/引用块整块保留），避免每章重复塞入全文。"""
    text = material or ""
    if not text:
        return ""
    if len(text) <= budget:
        return text
    blocks = split_markdown_blocks(text)
    if not blocks:
        return _ctx_truncate(ctx, stage_key, text, budget, f"第{index}章素材")
    keywords = _keywords(
        [
            section.get("title"),
            section.get("purpose"),
            *(section.get("key_points") or []),
            *(section.get("source_references") or []),
        ]
    )
    scored: list[tuple[int, int, str]] = []
    for idx, block in enumerate(blocks):
        lowered = block.lower()
        score = sum(1 for kw in keywords if kw in lowered)
        if score > 0:
            scored.append((idx, score, block))

    chosen: list[tuple[int, str]] = []
    used = 0
    omitted_relevant = 0
    protected_clipped = False
    if scored:
        ranked = sorted(scored, key=lambda item: (-item[1], item[0]))
        for idx, _score, block in ranked:
            size = len(block) + 2
            if used + size <= budget:
                chosen.append((idx, block))
                used += size
            elif not chosen:
                clipped, info = safe_truncate(block, budget, f"第{index}章素材")
                chosen.append((idx, clipped))
                used = budget
                protected_clipped = bool(info.get("protected_truncated"))
                break
            else:
                omitted_relevant += 1
        chosen.sort(key=lambda item: item[0])
    else:
        for idx, block in enumerate(blocks):
            size = len(block) + 2
            if used + size <= budget:
                chosen.append((idx, block))
                used += size
            elif not chosen:
                clipped, info = safe_truncate(block, budget, f"第{index}章素材")
                chosen.append((idx, clipped))
                used = budget
                protected_clipped = bool(info.get("protected_truncated"))
                break
            else:
                break

    omitted_blocks = len(blocks) - len(chosen)
    selection_note = (
        f"\n\n[系统提示：以上素材为按本章主题从全部 {len(blocks)} 个段落中选取的 "
        f"{len(chosen)} 个相关段落节选（非全文），请勿假设未提供段落的内容]"
    )
    warning = None
    if omitted_relevant or protected_clipped:
        warning = (
            f"上下文截断（{stage_key}·第{index}章素材节选）：{len(blocks)} 个段落中选取 "
            f"{len(chosen)} 个，{omitted_relevant} 个相关段落因预算未纳入"
        )
        if protected_clipped:
            warning += "；含超出预算的代码块/引用被截断（内容不完整）"
    _record_context(
        ctx,
        stage_key,
        f"第{index}章素材节选",
        {
            "truncated": True,
            "original_chars": len(text),
            "kept_chars": sum(len(block) for _, block in chosen),
            "omitted_chars": len(text) - sum(len(block) for _, block in chosen),
            "skipped_code_blocks": 0,
            "skipped_quotes": 0,
            "protected_truncated": protected_clipped,
        },
        kind="selection",
        warning=warning,
        extra={
            "section_id": section.get("section_id"),
            "section_index": index,
            "section_total": total,
            "blocks_total": len(blocks),
            "blocks_selected": len(chosen),
            "blocks_omitted": omitted_blocks,
            "omitted_relevant_blocks": omitted_relevant,
            "budget": budget,
        },
    )
    return "\n\n".join(block for _, block in chosen) + selection_note


def _compact_outline(sections: list[dict]) -> list[dict]:
    """精简大纲视图：保留章节标题/目的/本章问题/预估字数（当前章节要点另行传递，避免每章重复）。"""
    compact: list[dict] = []
    for sec in sections or []:
        compact.append(
            {
                "section_id": sec.get("section_id"),
                "title": sec.get("title"),
                "purpose": sec.get("purpose") or sec.get("section_purpose"),
                "main_question": sec.get("main_question"),
                "estimated_length": sec.get("estimated_length"),
            }
        )
    return compact


def _select_section_facts(
    all_facts: list[dict], section: dict, *, fact_index: list[dict] | None = None
) -> tuple[list[dict], list[str]]:
    """按大纲 fact_ids 或章节关键词为本节挑选事实（复用分层重要事实索引，优先已验证）。

    fact_index 由分层分析的 build_fact_index 生成（关键词+证据权重），存在时用
    fact_evidence.retrieve_facts_for_query 统一检索，避免每个章节重写一套关键词打分。
    """
    requested = [str(fid) for fid in (section.get("fact_ids") or []) if str(fid)]
    if requested:
        wanted = set(requested)
        selected = [f for f in all_facts if str(f.get("fact_id") or "") in wanted]
        if selected:
            return selected, requested
    query = " ".join(
        str(part or "")
        for part in [
            section.get("title"),
            section.get("purpose"),
            *(section.get("key_points") or []),
            *(section.get("source_references") or []),
        ]
    )
    if fact_index is not None:
        selected = retrieve_facts_for_query(all_facts, query, index=fact_index, limit=12)
        if selected:
            return selected, requested
    # 兜底：无索引时沿用关键词逐条打分（兼容旧 run / 单章重生成的旧输出）
    verified = [
        f for f in all_facts if f.get("verification_status") in ("VERIFIED", "PARTIALLY_VERIFIED")
    ]
    pool = verified or all_facts
    keywords = _keywords([query])
    if keywords:
        scored: list[tuple[int, int, dict]] = []
        for idx, fact in enumerate(pool):
            text = " ".join(
                str(fact.get(key) or "")
                for key in ("fact_text", "fact", "source_excerpt", "source_title", "source_location")
            ).lower()
            score = sum(1 for kw in keywords if kw in text)
            if score > 0:
                scored.append((score, idx, fact))
        if scored:
            scored.sort(key=lambda item: (-item[0], item[1]))
            chosen = scored[:12]
            chosen.sort(key=lambda item: item[1])
            return [fact for _, _, fact in chosen], requested
    return pool[:12], requested


# ---------------------------------------------------------------------------
# 1. source_analysis：读取结构化素材（无 AI；第八节：不再重新抓取来源）
# ---------------------------------------------------------------------------

async def stage_source_analysis(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("source_analysis", "读取来源素材")
    material_text = ""
    title = ""
    source_type = "manual"
    github_analysis: dict | None = None
    source_meta: dict = {}

    if ctx.material.get("manual_text"):
        material_text = str(ctx.material["manual_text"])
        title = str(ctx.material.get("title") or "手动素材")
        source_type = "manual"
    else:
        # 由 runner 预加载的 Source 行数据（短事务读取，见 runner）
        source = ctx.material.get("source_row") or {}
        material_text = str(source.get("content") or "")
        title = str(source.get("title") or "")
        source_type = str(source.get("source_type") or "manual")
        source_meta = dict(source.get("metadata") or {})
        analysis = source.get("analysis")
        github_analysis = analysis if isinstance(analysis, dict) else None
        if not material_text and github_analysis:
            # 纯仓库来源：用分析报告作为素材（各阶段按自身预算安全截断并告警）
            material_text = json.dumps(github_analysis, ensure_ascii=False)
            title = title or str(github_analysis.get("project") or "GitHub 项目")

    if not material_text.strip():
        raise ValidationError("素材内容为空（来源未抓取成功或未粘贴正文）")

    if not title:
        title = material_text.split("\n", 1)[0][:60] or "未命名素材"

    # 生成筛选后的写作素材视图（原始 content/document 不改动，事实核查仍可用完整原文）
    preferences = source_meta.get("material_filter") or {}
    if not isinstance(preferences, dict):
        preferences = {}
    material_view = build_material_view(
        _collect_source_sections(ctx),
        images=ctx.material.get("source_images") or [],
        analysis=github_analysis,
        strategy=str(preferences.get("strategy") or "auto"),
        article_type=ctx.article_type,
        instruction=ctx.instruction,
        overrides=preferences.get("overrides") or [],
    )
    ctx.material["material_view"] = material_view.to_dict()
    ctx.material["material_filter_preferences"] = preferences

    # 图片语义元数据：原始图片清单不删改，只标注角色/准入/原因；run 级偏好可覆盖来源级
    source_sections = _collect_source_sections(ctx)
    image_meta = build_image_metadata(
        ctx.material.get("source_images") or [],
        source_sections,
        source_id=str((ctx.material.get("source_row") or {}).get("id") or ""),
        source_title=str((ctx.material.get("source_row") or {}).get("title") or title),
        strategy=str(preferences.get("strategy") or "auto"),
        article_type=ctx.article_type,
        instruction=ctx.instruction,
        preferences=ctx.material.get("image_preferences") or {},
    )
    ctx.material["image_metadata"] = [item.to_dict() for item in image_meta]

    budget = ctx.budget("material_for_understand")
    output = {
        "title": title,
        "source_type": source_type,
        "material_chars": len(material_text),
        "material_truncated": len(material_text) > budget,
        "has_github_analysis": github_analysis is not None,
        "source_meta_preview": {k: source_meta.get(k) for k in ("branch", "target_kind") if k in source_meta},
        "sources": _sources_summary(ctx),
        "sources_count": len(_sources_summary(ctx)),
        "source_images_count": len(ctx.material.get("source_images") or []),
        "image_localization": ctx.material.get("image_localization") or {},
        "image_semantics": {
            "total": len(image_meta),
            "allowed": sum(1 for item in image_meta if item.allowed),
            "excluded": sum(1 for item in image_meta if not item.allowed),
        },
        "material_view": {
            "strategy": material_view.strategy,
            "included_sections": len(material_view.included_sections),
            "excluded_sections": len(material_view.excluded_content),
            "excluded_images": len(material_view.excluded_images),
            "available_images": len(material_view.available_images),
            "warnings": material_view.warnings,
        },
    }
    # 素材本体放入 ctx（不落 stage_outputs 全文，run.stage_outputs 只存结构化摘要）
    ctx.material["material_text"] = material_text
    ctx.material["title"] = title
    ctx.material["source_type"] = source_type
    ctx.material["github_analysis"] = github_analysis
    if not ctx.material.get("manual_title"):
        ctx.material["manual_title"] = title
    return output


# ---------------------------------------------------------------------------
# 2. understand：AI 理解素材（第三节结构化输出）
# ---------------------------------------------------------------------------

async def stage_understand(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("understand", "AI 理解素材中")
    budget = ctx.budget("material_for_understand")
    github_analysis = ctx.material.get("github_analysis")
    compact_analysis = _compact_github_analysis(
        ctx,
        "understand",
        github_analysis,
        ctx.budget("github_analysis_for_understand"),
    )
    prompt, version = await deps.prompts.render(
        "understand",
        {
            "title": ctx.material.get("title", ""),
            "source_type": ctx.material.get("source_type", ""),
            "content": _ctx_truncate(
                ctx,
                "understand",
                _writing_material_text(ctx),
                budget,
                "素材",
            ),
            "budget": budget,
            "github_analysis": compact_analysis,
            "style_context": ctx.style_context or None,
            "user_requirements": ctx.instruction or "无特殊要求",
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "understand", prompt, "understand", version
    )
    understanding = validate_understanding(data)

    # 反编造过滤：key_data 数值必须出现在素材原文
    kept, dropped = filter_fabricated_data(understanding["key_data"], _writing_material_text(ctx))
    understanding["key_data"] = kept
    if dropped:
        ctx.warnings.append(f"理解阶段剔除 {len(dropped)} 条疑似编造数据")
        await deps.progress("understand", f"剔除 {len(dropped)} 条编造数据")

    output = {**understanding, "tokens": {"input": input_tokens, "output": output_tokens}}
    return output


# ---------------------------------------------------------------------------
# 3. fact_extraction：提取关键事实
# ---------------------------------------------------------------------------

def _sync_layered_progress(ctx: GenerationContext, prior: dict, done: dict, version: str) -> None:
    """把已完成的分块缓存实时写入 ctx.outputs，使失败/取消路径也能被 runner 落库。

    runner 在阶段失败/取消时用 ctx.outputs 写回 stage_outputs；这里把部分进度挂在
    fact_extraction 输出下，恢复时 stage_fact_extraction 从 _layered.done 读取并跳过
    已完成分块，实现「失败后从未完成分块恢复」。
    """
    output = dict(prior)
    output["_layered"] = {"prompt_version": version, "done": dict(done)}
    ctx.outputs["fact_extraction"] = output


async def stage_fact_extraction(ctx: GenerationContext, deps: StageDeps) -> dict:
    """分层事实提取：分块 → 逐块提取 → 逐块摘要 → 合并 → 去重 → 冲突 → 全局摘要 → 索引。

    九步中的确定性部分（分块规划/缓存/去重/冲突/摘要/索引/覆盖率）由
    layered_analysis + fact_evidence 承担；本阶段只做编排（渲染 prompt → 调 Provider）。
    - 分块数按上下文窗口 × Token 预算动态决定，不再写死 10 块；
    - 已成功分块缓存到输出，失败恢复只补未完成块；取消在每个分块边界检查；
    - 重复素材（相同指纹+提示词版本）复用缓存，不重复调用模型。
    """
    await deps.progress("fact_extraction", "分层提取可引用事实并核验证据链")
    understanding = ctx.output("understand")
    material_text = str(ctx.material.get("material_text", ""))
    sources = _ctx_sources(ctx)
    plan = plan_chunks(ctx, material_text, source_count=len(sources))

    # 恢复：读取已完成分块的缓存（阶段输出在 runner 失败时已落库）
    prior = dict(ctx.outputs.get("fact_extraction") or {})
    layered_cache = dict(prior.get("_layered") or {})
    done: dict[str, dict] = dict(layered_cache.get("done") or {})
    prompt_context = {
        "key_data": understanding.get("key_data", []),
        "sources": _sources_summary(ctx),
        "source_files": _github_source_files(ctx),
    }
    prompt_context_key = json.dumps(prompt_context, ensure_ascii=False, sort_keys=True, default=str)
    # 缓存键必须用「当前」Prompt 版本：上次运行留下的版本只能作参考，
    # 否则模板更新后 resume 仍用旧版本作 key，会错误复用旧分析结果。
    _, current_prompt_version = await deps.prompts.render(
        "fact_extraction",
        {
            "content": "",
            "budget": 0,
            "key_data": [],
            "sources": [],
            "source_files": [],
            "chunk_index": 0,
            "chunk_total": 1,
        },
    )

    total_chunks = max(1, plan.total_chunks or len(plan.chunks) or 1)
    if plan.truncated or total_chunks > 1:
        _record_context(
            ctx,
            "fact_extraction",
            "分层素材分块",
            {
                "truncated": bool(plan.truncated),
                "original_chars": plan.original_chars,
                "kept_chars": plan.processed_chars,
                "omitted_chars": plan.omitted_chars,
                "skipped_code_blocks": 0,
                "skipped_quotes": 0,
                "protected_truncated": bool(plan.budget_exhausted),
            },
            kind="chunking",
            extra={
                "chunks": total_chunks,
                "planned_chunks": plan.planned_chunks,
                "budget": plan.chunk_chars,
                "token_budget": plan.token_budget,
                "estimated_input_tokens": plan.estimated_input_tokens,
                "context_window": plan.context_window,
                "prompt_reserved": plan.prompt_reserved,
                "output_reserved": plan.output_reserved,
                "budget_fingerprint": plan.budget_fingerprint,
                "truncation_reasons": list(plan.truncation_reasons),
            },
        )

    chunk_fact_lists: list[list[dict]] = []
    chunk_summaries: list[str] = []
    commands: list[Any] = []
    code_snippets: list[Any] = []
    numbers: list[Any] = []
    tokens_in = tokens_out = 0
    cached_chunks = 0
    failed_chunks = 0
    chunks_to_process = plan.chunks or [""]

    for index, chunk in enumerate(chunks_to_process, start=1):
        deps.check_cancel()  # 取消在每个分块边界检查，绝不吞成普通失败
        cache_key = chunk_cache_key(
            chunk,
            current_prompt_version,
            prompt_context_key,
            config_key=plan.budget_fingerprint,
        )
        cached = done.get(cache_key)
        if cached is not None:
            chunk_facts = list(cached.get("facts") or [])
            chunk_fact_lists.append(chunk_facts)
            chunk_summaries.append(str(cached.get("summary") or ""))
            commands.extend(cached.get("commands") or [])
            code_snippets.extend(cached.get("code_snippets") or [])
            numbers.extend(cached.get("numbers") or [])
            tokens_in += int(cached.get("tokens_in") or 0)
            tokens_out += int(cached.get("tokens_out") or 0)
            cached_chunks += 1
            continue

        await deps.progress(
            "fact_extraction",
            f"分层分析第 {index}/{total_chunks} 段（已缓存 {cached_chunks} 段）",
        )
        version = str(layered_cache.get("prompt_version", ""))
        try:
            prompt, version = await deps.prompts.render(
                "fact_extraction",
                {
                    "content": chunk,
                    "budget": len(chunk),
                    "key_data": understanding.get("key_data", []),
                    "sources": _sources_summary(ctx),
                    "source_files": _github_source_files(ctx),
                    "chunk_index": index,
                    "chunk_total": total_chunks,
                },
            )
            data, input_tokens, output_tokens = await _generate_json(
                deps, "fact_extraction", prompt, "fact_extraction", version, max_tokens=8192
            )
        except (TaskCancelledError, PipelineCancelled, asyncio.CancelledError):
            # 取消不吞：让 runner 走取消路径；已完成的块缓存已实时写入 ctx.outputs
            raise
        except Exception as exc:  # noqa: BLE001 单块失败 → 整个阶段失败，可从已完成块恢复
            failed_chunks += 1
            # 先同步已完成块缓存到 ctx.outputs，确保失败路径 runner 落库后可恢复
            _sync_layered_progress(ctx, prior, done, version)
            logger.warning("分层事实提取第 %s/%s 块失败（可从已完成块恢复）：%s", index, total_chunks, exc)
            raise
        chunk_validated = validate_facts(data)
        chunk_facts = chunk_validated["facts"]
        chunk_fact_lists.append(chunk_facts)
        # 每块摘要：优先用模型在本块提取时顺带产出的 chunk_summary（不额外调用模型），
        # 缺失时确定性从本块事实/原文补齐（兼容旧模板 DB 覆盖层与测试 ScriptedProvider）。
        model_summary = str(
            data.get("chunk_summary")
            or data.get("summary")
            or ""
        ).strip()
        chunk_summaries.append(model_summary or summarize_chunk(chunk, chunk_facts))
        commands.extend(chunk_validated["commands"])
        code_snippets.extend(chunk_validated["code_snippets"])
        numbers.extend(chunk_validated["numbers"])
        tokens_in += input_tokens
        tokens_out += output_tokens
        # 缓存已成功分块（含真实 Token，恢复时统计口径不变）
        done[cache_key] = {
            "facts": chunk_facts,
            "summary": chunk_summaries[-1],
            "commands": chunk_validated["commands"],
            "code_snippets": chunk_validated["code_snippets"],
            "numbers": chunk_validated["numbers"],
            "tokens_in": input_tokens,
            "tokens_out": output_tokens,
        }
        _sync_layered_progress(ctx, prior, done, version)

    # 合并 → 全局去重（跨分块重复事实合并证据，不丢来源）
    merged = _merge_chunk_facts(
        chunk_fact_lists, limit=max(MAX_MERGED_FACTS, min(200, total_chunks * 8))
    )
    merged, duplicates = dedupe_facts_global(merged, limit=max(MAX_MERGED_FACTS, total_chunks * 6))

    # 确定性证据核验（唯一核验来源）：语义单位匹配 + 路径/行号 + 多来源冲突
    verified = verify_facts(merged, sources, **_material_kwargs(ctx))
    # 横向冲突检测（不同分块/来源对同一模板给出不同数值）
    conflicts = detect_fact_conflicts(verified)
    conflict_ids = {str(c["fact_id"]) for c in conflicts} | {
        str(c["conflict_with"]) for c in conflicts if c.get("conflict_with")
    }
    for item in verified:
        if str(item.get("fact_id")) in conflict_ids:
            item["verification_status"] = "CONFLICTED"
            item.setdefault("verification_note", "分层冲突检测：不同来源数值不一致")
    counts = Counter(str(item.get("verification_status") or "UNVERIFIED") for item in verified)
    verification_summary = {
        "total": len(verified),
        "verified": counts.get("VERIFIED", 0),
        "partially_verified": counts.get("PARTIALLY_VERIFIED", 0),
        "unverified": counts.get("UNVERIFIED", 0),
        "conflicted": counts.get("CONFLICTED", 0),
    }

    # 全局结构化摘要 + 重要事实索引 + 按章节检索函数所需索引
    global_summary = build_global_summary(
        verified, chunk_summaries, understanding=understanding
    )
    fact_index = build_fact_index(verified)

    # 覆盖率统计（含未覆盖来源）：一是分块截断导致整段未分析，二是无事实指向该来源
    covered_source_ids = {
        str(f.get("source_id") or "") for f in verified if f.get("source_id")
    }
    uncovered = detect_uncovered_sources(material_text, plan, sources)
    for source in sources:
        sid = str(source.get("id") or "")
        label = str(source.get("title") or source.get("url") or sid or "未命名来源")
        if (
            sid
            and sid not in covered_source_ids
            and label not in uncovered
            and plan.processed_chars >= plan.original_chars
        ):
            # 原文已全部处理但该来源无任何事实：提示（可能因无证据未提取，不假装覆盖）
            uncovered.append(label)
    coverage = build_coverage_report(
        plan,
        done_chunks=len(chunk_fact_lists),
        failed_chunks=failed_chunks,
        cached_chunks=cached_chunks,
        raw_fact_count=sum(len(items) for items in chunk_fact_lists),
        merged_fact_count=len(verified),
        uncovered_sources=uncovered,
    )
    warning = coverage_warning(coverage)
    if warning:
        _add_warning_once(ctx, warning)
    if duplicates:
        _add_warning_once(ctx, f"全局去重合并 {duplicates} 条重复事实（已并入证据链，未丢失来源）")
    if counts.get("UNVERIFIED") or counts.get("CONFLICTED"):
        _add_warning_once(
            ctx,
            f"事实核查：{counts.get('UNVERIFIED', 0)} 条未验证、"
            f"{counts.get('CONFLICTED', 0)} 条存在来源冲突（写作将标注不确定性）",
        )

    result = {
        "facts": verified,
        "commands": _dedupe_strings(commands, 20),
        "code_snippets": _dedupe_strings(code_snippets, 10),
        "numbers": _dedupe_strings(numbers, 30),
        "verification_summary": verification_summary,
        "conflicts": conflicts,
        "global_summary": global_summary,
        "chunk_summaries": chunk_summaries,
        "fact_index": fact_index,
        "coverage": coverage,
        "chunks": total_chunks,
        "duplicates_merged": duplicates,
        "tokens": {"input": tokens_in, "output": tokens_out},
        "_layered": {
            "prompt_version": current_prompt_version,
            "budget_fingerprint": plan.budget_fingerprint,
            "done": done,
        },
    }
    return result


# ---------------------------------------------------------------------------
# 4. angle_selection：选择创作角度
# ---------------------------------------------------------------------------

async def stage_angle_selection(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("angle_selection", "选择创作角度")
    understanding = ctx.output("understand")
    facts = ctx.output("fact_extraction")
    angle_facts, _ = _select_compact_facts(
        ctx, "angle_selection", facts.get("facts", []), ctx.budget("facts_for_outline"), "事实清单"
    )
    prompt, version = await deps.prompts.render(
        "angle",
        {
            "summary": understanding.get("summary", ""),
            "key_points": understanding.get("key_points", []),
            "recommended_angles": understanding.get("recommended_angles", []),
            "target_audience": understanding.get("target_audience", ""),
            "limitations": understanding.get("limitations", []),
            "facts": angle_facts,
            "mode": ctx.mode,
            "user_requirements": ctx.instruction or "无特殊要求",
        },
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "angle_selection", prompt, "angle", version
    )
    excluded_angles = [
        str(item).strip() for item in (data.get("excluded_angles") or []) if str(item).strip()
    ][:6]
    return {
        "angle": str(data.get("angle") or "技术解读"),
        "primary_question": str(data.get("primary_question") or ""),
        "rationale": str(data.get("rationale") or ""),
        "hook": str(data.get("hook") or ""),
        "excluded_angles": excluded_angles,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }


# ---------------------------------------------------------------------------
# 4b. editorial_brief：写作前的文章策划报告（EditorialBrief）
# ---------------------------------------------------------------------------

def _brief_from_ctx(ctx: GenerationContext) -> dict:
    """读取策划报告（stage 输出本身即 brief 字段 + quality/tokens 附加信息）。"""
    output = ctx.outputs.get("editorial_brief") or {}
    if not isinstance(output, dict):
        return {}
    return {
        key: value
        for key, value in output.items()
        if key not in ("quality", "tokens")
    }


async def stage_editorial_brief(ctx: GenerationContext, deps: StageDeps) -> dict:
    """生成 EditorialBrief：核心问题/核心判断/证据/反方观点/作者洞察/排除素材。"""
    await deps.progress("editorial_brief", "生成文章策划报告")
    understanding = ctx.output("understand")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    brief_facts, _ = _select_compact_facts(
        ctx, "editorial_brief", facts.get("facts", []), ctx.budget("facts_for_outline"), "事实清单"
    )
    prompt, version = await deps.prompts.render(
        "editorial_brief",
        {
            "title": ctx.material.get("title", ""),
            "angle": angle,
            "summary": understanding.get("summary", ""),
            "key_points": understanding.get("key_points", []),
            "advantages": understanding.get("advantages", []),
            "limitations": understanding.get("limitations", []),
            "target_audience": understanding.get("target_audience", ""),
            "facts": brief_facts,
            "target_words": ctx.target_words,
            "material": _ctx_truncate(
                ctx,
                "editorial_brief",
                _writing_material_text(ctx),
                ctx.budget("material_for_outline"),
                "素材",
            ),
            "user_requirements": ctx.instruction or "无特殊要求",
            "writing_context": _writing_identity(ctx, include_brand=False) or None,
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "editorial_brief", prompt, "editorial_brief", version
    )
    brief = validate_editorial_brief(data)
    quality = brief_quality_checks(
        brief,
        facts.get("facts", []),
        material_text=str(ctx.material.get("material_text", "")),
    )
    for warning in quality["warnings"]:
        _add_warning_once(ctx, f"文章策划：{warning}")
    return {
        **brief,
        "quality": quality,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }


# ---------------------------------------------------------------------------
# 5. outline：生成大纲（第四节字段 + 章节职责）
# ---------------------------------------------------------------------------

async def _generate_outline(
    ctx: GenerationContext,
    deps: StageDeps,
    *,
    review_issues: list[str] | None = None,
    record_stage_key: str = "outline",
) -> tuple[dict, int, int]:
    """渲染 outline Prompt → 调 Provider → 校验；可带审查问题清单重写。"""
    understanding = ctx.output("understand")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    budget = ctx.budget("material_for_outline")
    outline_facts, _ = _select_compact_facts(
        ctx, "outline", facts.get("facts", []), ctx.budget("facts_for_outline"), "事实清单"
    )
    prompt, version = await deps.prompts.render(
        "outline",
        {
            "title": ctx.material.get("title", ""),
            "angle": angle.get("angle", ""),
            "hook": angle.get("hook", ""),
            "brief": _brief_from_ctx(ctx),
            "summary": understanding.get("summary", ""),
            "key_points": understanding.get("key_points", []),
            "facts": outline_facts,
            "target_words": ctx.target_words,
            "material": _ctx_truncate(
                ctx,
                "outline",
                _writing_material_text(ctx),
                budget,
                "素材",
            ),
            "user_requirements": ctx.instruction or "无特殊要求",
            "writing_context": _writing_identity(ctx, include_brand=False) or None,
            "review_issues": review_issues or None,
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, record_stage_key, prompt, "outline", version
    )
    outline = validate_outline(data, ctx.target_words)
    outline["tokens"] = {"input": input_tokens, "output": output_tokens}
    return outline, input_tokens, output_tokens


async def stage_outline(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("outline", "生成文章大纲")
    outline, _input_tokens, _output_tokens = await _generate_outline(ctx, deps)
    if outline.get("drift_warning"):
        ctx.warnings.append(outline["drift_warning"])
    return outline


# ---------------------------------------------------------------------------
# 6. outline_review：检查大纲完整性（可自动修订 / 未通过时按审查意见自动重写）
# ---------------------------------------------------------------------------

async def stage_outline_review(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("outline_review", "审查大纲")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    outline = ctx.output("outline")
    brief = _brief_from_ctx(ctx)
    facts_list = facts.get("facts", [])
    material_text = str(ctx.material.get("material_text", ""))
    outline_quality = analyze_outline_quality(
        outline.get("sections", []), brief, facts_list, material_text
    )
    review_facts, _ = _select_compact_facts(
        ctx, "outline_review", facts_list, ctx.budget("facts_for_outline"), "事实清单"
    )
    prompt, version = await deps.prompts.render(
        "outline_review",
        {
            "angle": angle.get("angle", ""),
            "brief": brief,
            "outline": outline.get("sections", []),
            "facts": review_facts,
            "outline_quality": {
                "ok": outline_quality["ok"],
                "issues": outline_quality["issues"],
                "warnings": outline_quality["warnings"],
                "duplicate_pairs": outline_quality["duplicate_pairs"],
                "title_pattern_repeats": outline_quality["title_pattern_repeats"],
                "readme_paraphrase": outline_quality["readme_paraphrase"],
                "off_brief": outline_quality["off_brief"],
            },
            "target_words": ctx.target_words,
        },
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "outline_review", prompt, "outline_review", version
    )
    deterministic_issues = list(outline_quality.get("issues") or [])
    issues: list[str] = []
    for raw in deterministic_issues + [str(i) for i in (data.get("issues") or [])]:
        text = raw.strip()
        if text and text not in issues:
            issues.append(text)
    revised = data.get("revised_outline")
    result: dict[str, Any] = {
        "ok": bool(data.get("ok")) and not deterministic_issues,
        "issues": issues,
        "revised": False,
        "outline_quality": outline_quality,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }
    if revised:
        try:
            new_outline = validate_outline(revised, ctx.target_words)
            ctx.set_output("outline", new_outline)
            result["revised"] = True
            new_quality = analyze_outline_quality(
                new_outline.get("sections", []), brief, facts_list, material_text
            )
            result["outline_quality"] = new_quality
            if new_quality.get("issues"):
                result["issues"] = list(dict.fromkeys(issues + list(new_quality["issues"])))
            else:
                result["ok"] = bool(data.get("ok"))
        except ValueError as exc:
            result["issues"] = issues + [f"修订大纲无效（保留原大纲）：{exc}"]
    if not result["ok"] and not result["revised"] and issues:
        # 审查未通过且模型未给修订稿：带着问题清单自动重写一次大纲，
        # 避免带着重复/编造章节继续写作。
        await deps.progress("outline_review", "按审查意见自动重写大纲")
        try:
            repaired, in2, out2 = await _generate_outline(
                ctx, deps, review_issues=issues, record_stage_key="outline_review"
            )
        except Exception as exc:  # noqa: BLE001 自动重写失败不阻断（保留原大纲并告警）
            result["issues"] = issues + [f"自动重写大纲失败（保留原大纲）：{exc}"]
        else:
            ctx.set_output("outline", repaired)
            result["revised"] = True
            result["auto_revised"] = True
            input_tokens += in2
            output_tokens += out2
            result["tokens"] = {"input": input_tokens, "output": output_tokens}
            if repaired.get("drift_warning"):
                ctx.warnings.append(repaired["drift_warning"])
            ctx.warnings.append("大纲审查未通过，已按审查意见自动重写大纲")
    if not result["ok"] and not result["revised"]:
        # 结构性缺陷且无修订 → 记录问题但继续（人工可在前端编辑大纲后继续）
        ctx.warnings.append("大纲审查未通过且无自动修订：可人工编辑大纲后从 writing 继续")
    return result


# ---------------------------------------------------------------------------
# 7. writing：分章节生成正文（第五节：逐章 + 上下文衔接 + 防重复）
# ---------------------------------------------------------------------------

async def stage_writing(ctx: GenerationContext, deps: StageDeps) -> dict:
    outline = ctx.output("outline")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    understanding = ctx.output("understand")
    sections = outline["sections"]
    total = len(sections)

    template_key = await deps.prompts.writing_template_key(ctx.mode)
    regen_section = str(ctx.extra.get("regen_section") or "")
    existing_complete = (ctx.outputs.get("writing") or {}).get("sections", [])
    existing_partial = (ctx.outputs.get("_writing_partial") or {}).get("sections", [])
    written: dict[str, dict] = {}
    for item in (existing_complete or existing_partial or []):
        sid = item.get("section_id")
        if sid:
            written[str(sid)] = item
    material_budget = ctx.budget("material_for_writing")
    facts_budget = ctx.budget("facts_for_writing")
    prev_budget = ctx.budget("previous_context")
    github_analysis = _compact_github_analysis(
        ctx,
        "writing",
        ctx.material.get("github_analysis"),
        ctx.budget("github_analysis_for_writing"),
    )
    # 写作只用筛选后的素材视图；完整 README 原文仅供 fact_extraction 核查阶段使用
    material_text = _writing_material_text(ctx)

    tokens_in = tokens_out = 0
    prompts_used: list[str] = []
    outline_for_prompt = {"sections": _compact_outline(sections)}
    editorial_brief = _brief_from_ctx(ctx)
    all_facts = _writing_facts(ctx, facts.get("facts", []))
    fact_index = _writing_facts(ctx, facts.get("fact_index") or [])

    try:
        for index, section in enumerate(sections, start=1):
            section_id = section["section_id"]
            if section_id in written and (not regen_section or section_id != regen_section):
                continue  # 已写章节复用（单章重生成只重写目标章节；断点恢复只补缺失章节）
            deps.check_cancel()
            await deps.progress(
                "writing", f"写作 {index}/{total}：{section['title']}（模板 {template_key}）"
            )
            # 作者身份按章节定位：开头只在第一章、结尾/签名只在最后一章（Prompt 02）
            section_writing_context = _writing_identity(
                ctx, section_index=index, section_total=total
            )

            # 前文摘要：只取前一章结尾 + 之前章节标题（不含当前章节与后续章节）
            previous_sections = [
                written[str(s["section_id"])]
                for s in sections[: index - 1]
                if str(s["section_id"]) in written
            ]
            previous_contents = [
                str(s.get("content")) for s in previous_sections if s.get("content")
            ]
            previous_tail = previous_contents[-1][-prev_budget:] if previous_contents else ""
            written_titles = [
                s.get("title") for s in previous_sections if s.get("title")
            ]

            section_facts: list[dict] = []
            included_fact_ids: list[str] = []
            if ctx.mode == "faithful":
                chunk = _faithful_chunk_for(section, material_text)
                prompt, version = await deps.prompts.render(
                    template_key,
                    {
                        "chunk": _ctx_truncate(
                            ctx,
                            "writing",
                            chunk,
                            material_budget,
                            f"原文片段（第{index}章）",
                        ),
                        "style_context": ctx.style_context or None,
                        "writing_context": section_writing_context or None,
                    },
                )
            else:
                section_facts, requested_fact_ids = _select_section_facts(
                    all_facts, section, fact_index=fact_index
                )
                all_compact = compact_facts_for_prompt(section_facts, limit=60, excerpt_chars=160)
                compact_section_facts, _ = _select_compact_facts(
                    ctx,
                    "writing",
                    section_facts,
                    facts_budget,
                    f"第{index}章事实清单",
                )
                facts_text = json.dumps(compact_section_facts, ensure_ascii=False)
                if len(compact_section_facts) < len(all_compact):
                    facts_text += (
                        f"\n[系统提示：第{index}章事实清单因上下文预算被截断，已保留 "
                        f"{len(compact_section_facts)}/{len(all_compact)} 条完整事实，"
                        "请勿假设未提供事实的内容]"
                    )
                included_fact_ids = [
                    str(item.get("fact_id"))
                    for item in compact_section_facts
                    if item.get("fact_id")
                ]
                material_excerpt = _select_material_for_section(
                    ctx,
                    "writing",
                    section,
                    material_text,
                    material_budget,
                    index=index,
                    total=total,
                )
                common_vars = {
                    "title": ctx.material.get("title", ""),
                    "angle": angle.get("angle", ""),
                    "outline": outline_for_prompt,
                    "section_index": index,
                    "section_total": total,
                    "section_title": section["title"],
                    "section_length": section["estimated_length"],
                    "target_words": ctx.target_words,
                    "section_key_points": section["key_points"],
                    "editorial_brief": editorial_brief,
                    "section_purpose": section.get("section_purpose") or section.get("purpose") or "",
                    "main_question": section.get("main_question", ""),
                    "section_key_claims": section.get("key_claims", []),
                    "required_evidence": section.get("required_evidence", []),
                    "new_information": section.get("new_information", ""),
                    "previous_section_dependency": section.get("previous_section_dependency", ""),
                    "avoid_repeating": section.get("avoid_repeating", []),
                    "author_analysis": section.get("author_analysis", ""),
                    "section_fact_ids": requested_fact_ids,
                    "facts": facts_text,
                    "material": material_excerpt,
                    "previous_tail": previous_tail,
                    "written_titles": written_titles,
                    "style_context": ctx.style_context or None,
                    "writing_context": section_writing_context or None,
                    "user_requirements": ctx.instruction or "无特殊要求",
                    "github_analysis": github_analysis or {},
                    "summary": understanding.get("summary", ""),
                }
                prompt, version = await deps.prompts.render(
                    template_key, common_vars, style_rules=ctx.style_rules
                )

            section_stage_id = await deps.begin_ai(
                "writing", template_key, version, prompt, item_key=str(section_id)
            )
            result = await deps.call_provider(
                section_stage_id,
                GenerateRequest(prompt=prompt, max_tokens=8000, temperature=0.7),
            )
            inp = int(result.input_tokens or 0)
            outp = int(result.output_tokens or 0)
            tokens_in += inp
            tokens_out += outp
            prompts_used.append(version)

            content = (result.text or "").strip()
            if not content:
                error = ValidationError(f"章节 {section_id} 生成结果为空")
                await deps.end_ai(
                    section_stage_id,
                    status=STAGE_FAILED,
                    error=str(error),
                    error_code="empty_response",
                    input_tokens=inp,
                    output_tokens=outp,
                )
                raise error
            await deps.end_ai(
                section_stage_id,
                status=STAGE_SUCCESS,
                output={"section_id": section_id, "chars": len(content)},
                input_tokens=inp,
                output_tokens=outp,
            )
            overlap = section_overlap_warning(content, previous_contents)
            if overlap:
                ctx.warnings.append(f"章节 {section_id}：{overlap}")
            if index > 1:
                author_name = (
                    str(ctx.writing_context.author_profile.get("author_name") or "")
                    if ctx.writing_context
                    else ""
                )
                intro_warning = repeated_self_intro_warning(content, author_name)
                if intro_warning:
                    ctx.warnings.append(f"章节 {section_id}：{intro_warning}")

            written[str(section_id)] = {
                "section_id": section_id,
                "title": section["title"],
                "content": content,
                "template_version": version,
                "fact_ids": included_fact_ids if ctx.mode != "faithful" else [],
                "input_tokens": inp,
                "output_tokens": outp,
            }
            # 逐章落库已完成章节：进程在后续章节 AI 调用中被硬杀也能断点恢复，不重写已完成章节
            await deps.recorder.save_writing_partial(
                ctx.run_id,
                [written[str(s["section_id"])] for s in sections if str(s["section_id"]) in written],
            )
    except BaseException:
        # 章节写作中途失败/取消：保留已完成章节，恢复时只补写缺失章节，不重复调用模型
        partial_sections = [written[s["section_id"]] for s in sections if s["section_id"] in written]
        if partial_sections:
            ctx.outputs["_writing_partial"] = {"sections": partial_sections}
        raise

    ctx.outputs.pop("_writing_partial", None)
    return {
        "sections": [written[s["section_id"]] for s in sections if s["section_id"] in written],
        "template_key": template_key,
        "prompts_used": prompts_used,
        "tokens": {"input": tokens_in, "output": tokens_out},
        "regenerated_only": regen_section or None,
    }


def _faithful_chunk_for(section: dict, material_text: str) -> str:
    """faithful 模式：把原文按大纲章节数等分成块（保持段落完整），对号入座。"""
    text = (material_text or "").strip()
    try:
        index = int(section["section_id"].rsplit("-", 1)[-1])
    except (ValueError, AttributeError):
        index = 1
    # 大纲 section 数与分块数一致（faithful 大纲基于原文块生成）
    chunks = _split_chunks(text, max_chars=6000)
    if index <= len(chunks):
        return chunks[index - 1]
    return chunks[-1] if chunks else text


def _split_chunks(text: str, max_chars: int) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if not current:
            current = paragraph
        elif len(current) + len(paragraph) + 2 <= max_chars:
            current = f"{current}\n\n{paragraph}"
        else:
            chunks.append(current)
            current = paragraph
        while len(current) > max_chars:  # 单段超长兜底切分
            chunks.append(current[:max_chars])
            current = current[max_chars:]
    if current:
        chunks.append(current)
    return chunks or [text.strip()]


# ---------------------------------------------------------------------------
# 8. article_assembly：组装文章（确定性）
# ---------------------------------------------------------------------------

async def stage_article_assembly(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("article_assembly", "组装全文")
    writing = ctx.output("writing")
    written_sections = [dict(section) for section in writing["sections"] if isinstance(section, dict)]
    # 配图只用来源原图（优先已下载 Asset）；模型自行写入的未知图片地址一律移除
    source_images = list(ctx.material.get("source_images") or [])
    allowed = allowed_image_urls(source_images)
    for section in written_sections:
        section["content"] = filter_unknown_images(str(section.get("content") or "").strip(), allowed)

    # 语义配图：断点续跑可能跳过 source_analysis，此时按已加载素材重建元数据
    metadata = list(ctx.material.get("image_metadata") or [])
    if not metadata and source_images:
        metadata = [
            item.to_dict()
            for item in build_image_metadata(
                source_images,
                _collect_source_sections(ctx),
                source_id=str((ctx.material.get("source_row") or {}).get("id") or ""),
                source_title=str(ctx.material.get("title") or ""),
                strategy=str((ctx.material.get("material_filter_preferences") or {}).get("strategy") or "auto"),
                article_type=ctx.article_type,
                instruction=ctx.instruction,
                preferences=ctx.material.get("image_preferences") or {},
            )
        ]
    placements, match_skipped = match_images_to_sections(written_sections, metadata)
    sections, used_images, inject_skipped = inject_semantic_images(
        written_sections,
        placements,
        metadata,
        repo_title=str(ctx.material.get("title") or ""),
    )
    skipped_images = match_skipped + inject_skipped
    parts = [str(section.get("content") or "").strip() for section in sections if str(section.get("content") or "").strip()]
    assembled = "\n\n".join(parts)
    # 组装后由程序确定性应用固定开头/结尾/签名（不依赖 AI 遵守 Prompt；faithful 跳过）
    brand_report = _apply_author_brand(ctx, assembled)
    assembled = brand_report["content"]
    word_count = len(assembled.replace(" ", "").replace("\n", ""))
    return {
        "content": assembled,
        "word_count": word_count,
        "sections_count": len(writing["sections"]),
        "images": used_images,
        "images_skipped": skipped_images,
        "brand": _brand_report_summary(brand_report),
    }


# ---------------------------------------------------------------------------
# 9. title_generation：标题候选（第六节：5-8 个 + 类型 + 解释 + 评分）
# ---------------------------------------------------------------------------

async def stage_title_generation(ctx: GenerationContext, deps: StageDeps) -> dict:
    if ctx.extra.get("auto_title") is False:
        await deps.progress("title_generation", "按创作配置跳过自动生成标题")
        base_title = (ctx.material.get("title") or "未命名文章").strip()
        angle_name = str(ctx.outputs.get("angle_selection", {}).get("angle") or "")
        fallback_titles = [
            {
                "title": base_title[:60],
                "type": "tech_value",
                "formula": "素材原题",
                "explanation": "已关闭自动生成标题，默认保留素材标题（可随时手动重新生成）",
                "score": 7.5,
            }
        ]
        if angle_name and angle_name != base_title:
            fallback_titles.append(
                {
                    "title": f"{base_title[:36]}：{angle_name[:24]}",
                    "type": "experience",
                    "formula": "角度直述型",
                    "explanation": "基于当前创作角度生成备选",
                    "score": 7.2,
                }
            )
        return {"titles": fallback_titles, "skipped": True}

    await deps.progress("title_generation", "生成标题候选")
    understanding = ctx.output("understand")
    angle = ctx.output("angle_selection")
    prompt, version = await deps.prompts.render(
        "titles",
        {
            "title_count": 6,
            "summary": understanding.get("summary", ""),
            "angle": angle.get("angle", ""),
            "key_data": understanding.get("key_data", []),
            "user_requirements": ctx.instruction or "无特殊要求",
            "writing_context": _writing_identity(ctx, include_brand=False) or None,
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "title_generation", prompt, "titles", version
    )
    titles = []
    for item in (data.get("titles") or [])[:8]:
        if not isinstance(item, dict) or not str(item.get("title") or "").strip():
            continue
        titles.append({
            "title": str(item["title"]).strip(),
            "type": str(item.get("type") or "tech_value"),
            "formula": str(item.get("formula") or ""),
            "explanation": str(item.get("explanation") or ""),
            "score": float(item.get("score") or 6.0),
        })
    if len(titles) < 5:
        raise ValidationError(f"标题候选不足 5 个（收到 {len(titles)}）")
    return {
        "titles": titles,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }


# ---------------------------------------------------------------------------
# 10. quality_review：质量检查（非阻断，产出 issues/suggestions）
# ---------------------------------------------------------------------------

async def stage_quality_review(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("quality_review", "质量检查中")
    assembled = ctx.output("article_assembly")
    facts = ctx.output("fact_extraction")
    budget = ctx.budget("article_for_review")
    review_facts, _ = _select_compact_facts(
        ctx, "quality_review", facts.get("facts", []), ctx.budget("facts_for_review"), "事实清单"
    )
    prompt, version = await deps.prompts.render(
        "quality_review",
        {
            "article": _ctx_truncate(
                ctx, "quality_review", str(assembled["content"]), budget, "文章"
            ),
            "brief": _brief_from_ctx(ctx),
            "facts": review_facts,
            "target_words": ctx.target_words,
        },
    )
    try:
        data, input_tokens, output_tokens = await _generate_json(
            deps, "quality_review", prompt, "quality_review", version
        )
    except Exception as exc:  # noqa: BLE001 质量检查失败不阻断主流程
        ctx.warnings.append(f"质量检查阶段失败（保留原文）：{exc}")
        await deps.progress("quality_review", "质量检查失败，保留原文")
        return {
            "score": None, "issues": [], "suggestions": [], "failed": True,
            "claims": [], "claim_report": {}, "claim_coverage": {}, "repetition_report": {},
        }

    # Claim 检查：模型只给候选结论，类型/证据状态/冲突一律确定性重判。
    article_text = str(assembled["content"])
    repetition_report = detect_article_repetition(
        article_text,
        sections=(ctx.output("outline").get("sections") or []),
        brief=_brief_from_ctx(ctx),
    )
    for warning in repetition_report["issues"][:5]:
        _add_warning_once(ctx, f"重复检测：{warning}")
    claim_report = build_claim_report(
        article_text, validate_claims(data.get("claims")), facts.get("facts", []), _ctx_sources(ctx)
    )
    issues = [str(i).strip() for i in (data.get("issues") or []) if str(i).strip()]
    for item in claim_report["unverified_claims"]:
        issues.append(
            f"[claim:{item['claim_id']}] 重要结论缺少明确证据：{str(item['claim_text'])[:60]}"
            f"（{item['reason']}）"
        )
    for item in claim_report["conflicts"][:6]:
        issues.append(f"[claim-conflict:{item['kind']}] {item['message']}")
    for warning in claim_report["warnings"]:
        if warning not in ctx.warnings:
            ctx.warnings.append(warning)
    return {
        "score": data.get("score"),
        "issues": issues[:12],
        "suggestions": [str(s) for s in (data.get("suggestions") or [])][:5],
        "claims": claim_report["claims"],
        "claim_report": {k: v for k, v in claim_report.items() if k != "claims"},
        "claim_coverage": {
            "claims_total": claim_report["claims_total"],
            "important_claims": claim_report["important_claims"],
            "evidence_confirmed_claims": claim_report["evidence_confirmed_claims"],
            "evidence_coverage_ratio": claim_report["evidence_coverage_ratio"],
        },
        "repetition_report": repetition_report,
        "tokens": {"input": input_tokens, "output": output_tokens},
    }


# ---------------------------------------------------------------------------
# 10b. quality_revise：按质量检查问题清单修订正文（事实保护，失败保留原文）
# ---------------------------------------------------------------------------

async def stage_quality_revise(ctx: GenerationContext, deps: StageDeps) -> dict:
    """消费 quality_review 的问题清单做一轮修订；未通过事实保护则保留原文。"""
    assembled = ctx.output("article_assembly")
    original = str(assembled["content"])
    review = ctx.outputs.get("quality_review") or {}
    issues = [str(item).strip() for item in (review.get("issues") or []) if str(item).strip()]
    if ctx.mode == "faithful":
        return {"content": original, "skipped": True, "reason": "faithful"}
    if not issues:
        return {"content": original, "skipped": True, "reason": "no_issues"}

    await deps.progress("quality_revise", "按质量检查问题清单修订正文")
    facts = ctx.output("fact_extraction")
    review_facts, _ = _select_compact_facts(
        ctx, "quality_revise", facts.get("facts", []), ctx.budget("facts_for_review"), "事实清单"
    )
    issues_payload = [
        {
            "issue_id": f"qr-{index}",
            "issue_type": "quality_review",
            "message": text,
            "excerpt": "",
        }
        for index, text in enumerate(issues, start=1)
    ]
    prompt, version = await deps.prompts.render(
        "quality_revise",
        {
            "title": ctx.material.get("title", ""),
            "instructions": ctx.instruction or "（无）",
            "issues_json": json.dumps(issues_payload, ensure_ascii=False),
            "facts_json": json.dumps(review_facts, ensure_ascii=False),
            "claims_json": json.dumps(
                (review.get("claim_report") or {}).get("unverified_claims", [])
                + [
                    {"issue": "claim_conflict", "message": c.get("message", ""),
                     "suggestion": c.get("suggestion", "")}
                    for c in (review.get("claim_report") or {}).get("conflicts", [])
                ][:10],
                ensure_ascii=False,
            ),
            "content": _ctx_truncate(
                ctx, "quality_revise", original, ctx.budget("article_for_review"), "文章"
            ),
        },
        style_rules=ctx.style_rules,
    )
    try:
        data, input_tokens, output_tokens = await _generate_json(
            deps,
            "quality_revise",
            prompt,
            "quality_revise",
            version,
            max_tokens=8192,
            temperature=0.3,
        )
    except Exception as exc:  # noqa: BLE001 修订失败不阻断主流程
        ctx.warnings.append(f"质量修订失败（保留原文）：{exc}")
        return {
            "content": original,
            "skipped": True,
            "reason": "provider_error",
            "error": str(exc),
        }

    revised = str(data.get("revised_content") or "").strip()
    tokens = {"input": input_tokens, "output": output_tokens}
    if not revised or len(revised) < len(original) * 0.5:
        ctx.warnings.append("质量修订输出为空或明显过短，保留原文")
        return {
            "content": original,
            "skipped": True,
            "reason": "invalid_output",
            "tokens": tokens,
        }
    if revised == original.strip():
        return {
            "content": original,
            "skipped": True,
            "reason": "unchanged",
            "summary": str(data.get("summary") or ""),
            "tokens": tokens,
        }

    # 事实保护 + Claim 重检：允许删除/降调「证据不足」的结论，但禁止新增无来源事实，
    # 且修订后冲突/未验证结论不得回归。回归时保留原文，不让修订把问题变得更糟。
    claim_recheck = recheck_revision_claims(
        original_content=original,
        revised_content=revised,
        before_claims=review.get("claims") or [],
        revised_claims_raw=validate_claims(data.get("claims")),
        facts=facts.get("facts", []),
        sources=_ctx_sources(ctx),
        before_report=review.get("claim_report") or {},
    )
    if claim_recheck["blocked"]:
        # 兼容旧调用方：事实保护失败沿用既有 reason/告警文案，Claim 回归用新文案
        guard_only = bool(claim_recheck["fact_guard_failures"])
        prefix = "质量修订未通过事实保护检查" if guard_only else "质量修订未通过 Claim 重检"
        ctx.warnings.append(prefix + "（保留原文）：" + "；".join(claim_recheck["regressions"][:3]))
        reason = "fact_guard_failed" if guard_only else "claim_guard_failed"
        return {
            "content": original,
            "skipped": True,
            "reason": reason,
            "fact_failures": claim_recheck["fact_guard_failures"],
            "claim_recheck": claim_recheck,
            "tokens": tokens,
        }
    for item in claim_recheck["fact_guard_warnings"]:
        ctx.warnings.append(f"质量修订：{item}")
    return {
        "content": revised,
        "skipped": False,
        "summary": str(data.get("summary") or ""),
        "applied_issue_ids": [str(i) for i in (data.get("applied_issue_ids") or [])],
        "fact_guard_warnings": claim_recheck["fact_guard_warnings"],
        "claim_recheck": claim_recheck,
        "template_version": version,
        "tokens": tokens,
    }


# ---------------------------------------------------------------------------
# 11. deai：去 AI 味（faithful 模式跳过，保持忠实性——InkFlow 实证规则）
# ---------------------------------------------------------------------------

DEAI_CHUNK_CHARS = 1800


def _split_deai_chunks(content: str, max_chars: int = DEAI_CHUNK_CHARS) -> list[str]:
    """按 Markdown 块切分去 AI 味输入：优先段落边界，代码块/引用块保持完整。"""
    blocks = split_markdown_blocks(content)
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for block in blocks:
        block_size = len(block) + 2
        if current and size + block_size > max_chars:
            chunks.append("\n\n".join(current))
            current = []
            size = 0
        current.append(block)
        size += block_size
    if current:
        chunks.append("\n\n".join(current))
    return chunks or [content]


async def _call_deai_provider(
    deps: StageDeps, stage_run_id: str, request: GenerateRequest
) -> tuple[GenerateResult | None, str]:
    """去 AI 味单段调用：超时/失败降级为保留原文，不让整个生成任务失败。"""
    try:
        if deps.call_timeout_seconds:
            result = await asyncio.wait_for(
                deps.provider.generate(request), timeout=deps.call_timeout_seconds
            )
        else:
            result = await deps.provider.generate(request)
        return result, ""
    except asyncio.CancelledError:
        await deps.end_ai(
            stage_run_id,
            status=STAGE_CANCELLED,
            error="任务被取消（AI 调用中断）",
            error_code="cancelled",
        )
        raise
    except TimeoutError:
        message = (
            f"AI 调用超时（超过 {deps.call_timeout_seconds:g}s）"
            if deps.call_timeout_seconds
            else "AI 调用超时"
        )
        await deps.end_ai(
            stage_run_id,
            status=STAGE_SUCCESS,
            output={"kept_original": True, "degraded": "timeout"},
            error_code="timeout_degraded",
        )
        return None, message
    except Exception as exc:  # noqa: BLE001 去 AI 味失败不阻断落稿
        message = f"Provider 调用失败：{str(exc) or exc.__class__.__name__}"
        await deps.end_ai(
            stage_run_id,
            status=STAGE_SUCCESS,
            output={"kept_original": True, "degraded": "provider_error"},
            error_code="provider_degraded",
        )
        return None, message


async def stage_deai(ctx: GenerationContext, deps: StageDeps) -> dict:
    # 质量修订后的正文优先于组装原文（quality_revise 未改写时内容与组装原文一致）
    base_output = ctx.outputs.get("quality_revise") or ctx.output("article_assembly")
    original = str(base_output["content"])
    if ctx.mode == "faithful":
        await deps.progress("deai", "忠实模式跳过去 AI 味（保持忠实性）")
        return {"content": original, "skipped": True, "reason": "faithful"}
    if ctx.extra.get("auto_deai") is False:
        await deps.progress("deai", "按创作配置跳过自动去 AI 味（可在编辑器手动执行）")
        return {"content": original, "skipped": True, "reason": "disabled_by_user"}

    brand_config = _brand_config_for_ctx(ctx)
    brand_title = _brand_article_title(ctx)
    brand_category = _brand_article_category(ctx)

    # 去 AI 味不得改写/删除程序注入的固定开头、结尾、签名：
    # 先从正文剥离这些品牌块，只让模型处理剩余正文，结束后再由程序原样装回。
    detached = detach_brand_segments(
        original,
        brand_config,
        article_title=brand_title,
        article_category=brand_category,
    )
    for warning in detached["warnings"]:
        _add_warning_once(ctx, f"作者品牌：{warning}")
    body_for_deai = detached["content"]
    if not body_for_deai.strip():
        brand_report = _apply_author_brand(ctx, original)
        return {
            "content": brand_report["content"],
            "skipped": True,
            "reason": "brand_only",
            "brand": _brand_report_summary(brand_report),
        }

    budget = ctx.budget("article_for_deai")
    clipped = _ctx_truncate(ctx, "deai", body_for_deai, budget, "文章")
    chunks = _split_deai_chunks(clipped)
    total_chunks = len(chunks)
    await deps.progress(
        "deai",
        "对照清单去 AI 味" if total_chunks == 1 else f"对照清单分 {total_chunks} 段去 AI 味",
    )

    outputs: list[str] = []
    failed_chunks = 0
    tokens_in = tokens_out = 0
    version = ""
    for index, chunk in enumerate(chunks, start=1):
        prompt, version = await deps.prompts.render(
            "deai",
            {
                "article": chunk,
                "chunk_index": index,
                "chunk_total": total_chunks,
            },
        )
        stage_run_id = await deps.begin_ai(
            "deai",
            "deai",
            version,
            prompt,
            item_key=f"chunk-{index}" if total_chunks > 1 else "",
        )
        result, error = await _call_deai_provider(
            deps,
            stage_run_id,
            GenerateRequest(prompt=prompt, max_tokens=4000, temperature=0.5),
        )
        if result is None:
            failed_chunks += 1
            outputs.append(soften_ai_cliches(chunk))
            ctx.warnings.append(
                f"去 AI 味第 {index}/{total_chunks} 段降级为保留原文（{error}）"
            )
            continue
        inp = int(result.input_tokens or 0)
        outp = int(result.output_tokens or 0)
        tokens_in += inp
        tokens_out += outp
        revised = (result.text or "").strip()
        # 输出不可用时保底该段原文（InkFlow 实证规则），但仍记录真实 Token 与告警
        if not revised or len(revised) < len(chunk) * 0.5:
            failed_chunks += 1
            outputs.append(soften_ai_cliches(chunk))
            await deps.end_ai(
                stage_run_id,
                status=STAGE_SUCCESS,
                output={"kept_original": True, "empty_response": not bool(revised)},
                input_tokens=inp,
                output_tokens=outp,
            )
            ctx.warnings.append(
                f"去 AI 味第 {index}/{total_chunks} 段输出异常（空内容或明显过短），保留原文"
            )
            continue
        outputs.append(soften_ai_cliches(revised))
        await deps.end_ai(
            stage_run_id,
            status=STAGE_SUCCESS,
            output={"chunk_index": index, "chars": len(revised)},
            input_tokens=inp,
            output_tokens=outp,
        )

    all_failed = failed_chunks == total_chunks
    base_content = (
        soften_ai_cliches(body_for_deai)
        if all_failed
        else "\n\n".join(outputs)
    )
    # 再次由程序确定性装回固定开头/结尾/签名（幂等，避免模型遗漏或改写）
    brand_report = _apply_author_brand(ctx, base_content)
    final_content = brand_report["content"]
    brand_summary = _brand_report_summary(brand_report)
    if all_failed:
        return {
            "content": final_content,
            "skipped": True,
            "reason": "degraded_all_chunks",
            "template_version": version,
            "chunks": total_chunks,
            "failed_chunks": failed_chunks,
            "tokens": {"input": tokens_in, "output": tokens_out},
            "brand": brand_summary,
        }
    return {
        "content": final_content,
        "skipped": False,
        "template_version": version,
        "chunks": total_chunks,
        "failed_chunks": failed_chunks,
        "tokens": {"input": tokens_in, "output": tokens_out},
        "brand": brand_summary,
    }


# ---------------------------------------------------------------------------
# 12. final_validation：最终校验（确定性）+ 落终稿
# ---------------------------------------------------------------------------

async def stage_final_validation(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("final_validation", "最终校验")
    deai = ctx.output("deai")
    facts = ctx.output("fact_extraction")
    understanding = ctx.output("understand")
    titles = ctx.output("title_generation")
    review = ctx.outputs.get("quality_review", {})
    revise = ctx.outputs.get("quality_revise") or {}
    # 修订后已重跑 Claim 检查；优先展示修订后的口径，未修订则用质检口径
    claim_recheck = revise.get("claim_recheck") or {}
    claim_report = claim_recheck.get("report") or (review.get("claim_report") or {})
    if not claim_report.get("claims") and review.get("claims"):
        # 质检阶段把 claims 单独存，claim_report 只存统计；合并后再对外展示
        claim_report = {**claim_report, "claims": review["claims"]}

    brand_config = _brand_config_for_ctx(ctx)
    brand_title = _brand_article_title(ctx)
    brand_category = _brand_article_category(ctx)
    content = str(deai["content"])
    # 先剥离已应用的品牌块：参考来源与标点规范化只处理正文，末尾统一重排品牌块，
    # 保证签名/结尾位于全文最后且不因参考来源追加而错位。
    detached = detach_brand_segments(
        content,
        brand_config,
        article_title=brand_title,
        article_category=brand_category,
    )
    for warning in detached["warnings"]:
        _add_warning_once(ctx, f"作者品牌：{warning}")
    content = detached["content"]
    experience_hits = detect_experience_fabrication(content)
    if experience_hits:
        ctx.warnings.append(
            "最终校验：检测到疑似虚构个人经历表述（请确认有真实依据，或改为客观表述）："
            + "；".join(experience_hits)
        )
    sources = _ctx_sources(ctx)
    mat_kwargs = _material_kwargs(ctx)
    all_facts = facts.get("facts", [])
    # 事实覆盖率 + 无来源数字断言检测（在追加参考来源之前统计，避免行号被误判为正文数据）
    coverage = check_fact_coverage(content, all_facts, sources, **mat_kwargs)
    if coverage.get("unsupported_claims"):
        ctx.warnings.append(
            f"最终校验：发现 {len(coverage['unsupported_claims'])} 处缺少来源的数字断言，建议核对或改写为不确定性措辞"
        )
    for warning in claim_report.get("warnings") or []:
        _add_warning_once(ctx, f"最终校验：{warning}")
    fact_refs = build_fact_references(all_facts, sources)
    source_refs = _merge_references(_collect_source_references(ctx), fact_refs)
    if source_refs:
        # 引用来源：明确列出原始素材与证据链定位（文件/行号/commit），避免读者把生成内容当作无出处信息
        ref_lines = ["## 参考来源", ""]
        for ref in source_refs:
            ref_lines.append(format_reference_line(ref))
        if "## 参考来源" not in content:
            content = content.rstrip() + "\n\n" + "\n".join(ref_lines)
    # 文章末尾不要残留句读标点（包括参考来源之前的正文末句），标题行同步去尾标点
    content = normalize_article_punctuation(content)
    # Markdown 输出规范化 + 结构/图片校验：修复错误转义（\### / \[...\]\(...\) 等）、
    # 合并重复参考来源、压缩多余空行；代码块/行内代码/数学公式与普通文本原样保留。
    markdown_analysis = validate_markdown_output(content)
    content = markdown_analysis["normalized_markdown"]
    for message in markdown_analysis["warnings"]:
        _add_warning_once(ctx, message)
    for message in markdown_analysis["errors"]:
        _add_warning_once(ctx, f"最终校验：{message}")
    # 标题默认取评分最高者（用户选择可在前端改）；品牌模板里的 {{article_title}} 使用最终标题
    candidates = titles.get("titles", [])
    best_title = max(candidates, key=lambda t: t.get("score", 0), default=None)
    final_title = (
        ctx.extra.get("selected_title")
        or (best_title or {}).get("title")
        or ctx.material.get("title", "")
    )
    final_title = strip_trailing_punctuation(str(final_title))
    # 再次检查作者品牌：确定性补回固定开头/结尾/签名（幂等，不重复添加）
    brand_report = _apply_author_brand(
        ctx, content, article_title=final_title, article_category=brand_category
    )
    content = strip_trailing_punctuation(brand_report["content"])
    brand_validation = validate_brand_application(
        content,
        brand_config,
        article_title=final_title,
        article_category=brand_category,
    )
    if ctx.mode == "faithful":
        brand_validation["skipped"] = "faithful"
    for warning in brand_validation["warnings"]:
        _add_warning_once(ctx, f"作者品牌：{warning}")
    for issue in brand_validation["issues"]:
        message = f"作者品牌校验失败：{issue}"
        if message not in ctx.warnings:
            ctx.warnings.append(message)
    report = final_checks(content, all_facts, target_words=ctx.target_words)
    for issue in report.get("issues") or []:
        _add_warning_once(ctx, f"最终校验：{issue}")
    report["brand_ok"] = brand_validation["ok"]
    report["fact_coverage"] = {
        "facts_total": coverage["facts_total"],
        "facts_referenced": coverage["facts_referenced"],
        "coverage_ratio": coverage["coverage_ratio"],
        "unsupported_claims_count": len(coverage["unsupported_claims"]),
        "uncertain_claims_count": len(coverage["uncertain_claims"]),
        "unverified_facts_count": len(coverage["unverified_facts"]),
    }
    # 重要结论必须有证据：质量报告必须显式展示 Claim 覆盖率/未验证结论/冲突检测
    report["claim_coverage"] = {
        "claims_total": claim_report.get("claims_total", 0),
        "important_claims": claim_report.get("important_claims", 0),
        "evidence_confirmed_claims": claim_report.get("evidence_confirmed_claims", 0),
        "evidence_coverage_ratio": claim_report.get("evidence_coverage_ratio", 1.0),
        "unverified_claims_count": len(claim_report.get("unverified_claims") or []),
        "conflicts_count": len(claim_report.get("conflicts") or []),
        "certainty_violations_count": len(claim_report.get("certainty_violations") or []),
        "summary": claim_report.get("summary", ""),
    }
    # 重复检测：章节主题重复 / 语义重复 / 同一结论多次出现 / 段落无信息增量 / 标题句式重复
    brief = _brief_from_ctx(ctx)
    repetition_report = detect_article_repetition(
        content,
        sections=(ctx.output("outline").get("sections") or []),
        brief=brief,
    )
    report["repetition"] = {
        "ok": repetition_report["ok"],
        "issues_count": len(repetition_report["issues"]),
        "metrics": repetition_report["metrics"],
    }
    for issue in repetition_report["issues"][:5]:
        _add_warning_once(ctx, f"最终校验：{issue}")
    report["markdown"] = {
        "normalization": markdown_analysis["normalization"],
        "structure": markdown_analysis["structure"],
        "image_report": markdown_analysis["image_report"],
        "errors": markdown_analysis["errors"],
        "warnings": markdown_analysis["warnings"],
    }

    return {
        "content": content,
        "title": final_title,
        "word_count": report["word_count"],
        "checks": report,
        "markdown_validation": report["markdown"],
        "quality_review_score": review.get("score"),
        "quality_issues": review.get("issues", []),
        "warnings": list(ctx.warnings),
        "title_candidates": candidates,
        "understanding_summary": understanding.get("summary", ""),
        "source_references": source_refs,
        "fact_references": fact_refs,
        "fact_coverage": coverage,
        "claims": claim_report.get("claims", []),
        "claim_coverage": report["claim_coverage"],
        "claim_report": {k: v for k, v in claim_report.items() if k != "claims"},
        "editorial_brief": brief,
        "repetition_report": repetition_report,
        "claim_recheck": {
            "rerun": bool(claim_recheck.get("rerun")),
            "passed": claim_recheck.get("passed"),
            "regressions": claim_recheck.get("regressions", []),
            "introduced_numbers": claim_recheck.get("introduced_numbers", []),
        } if claim_recheck else {},
        "context_report": list(ctx.context_report),
        "material_source": {
            "source_id": ctx.source_id,
            "source_type": ctx.material.get("source_type", ""),
            "material_chars": len(ctx.material.get("material_text", "")),
        },
        "brand": {
            **_brand_report_summary(brand_report),
            "validation": brand_validation,
        },
    }


def _merge_references(primary: list[dict], extra: list[dict]) -> list[dict]:
    """合并原始来源与证据链参考来源：主来源在前（保持原有顺序），按 URL/文件/定位去重。"""
    merged: list[dict] = []
    seen: set[str] = set()
    for ref in [*(primary or []), *(extra or [])]:
        if not isinstance(ref, dict):
            continue
        key = "|".join(
            [
                str(ref.get("url") or ""),
                str(ref.get("file_path") or ""),
                str(ref.get("location") or ""),
                str(ref.get("title") or ""),
            ]
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(ref)
    return merged[:16]


def _collect_source_references(ctx: GenerationContext) -> list[dict]:
    """汇总可引用的原始来源（URL/标题/来源类型），手工素材不产生引用。"""
    refs: list[dict] = []
    seen: set[str] = set()
    source_row = ctx.material.get("source_row") or {}
    if isinstance(source_row, dict):
        url = str(source_row.get("url") or "").strip()
        title = str(source_row.get("title") or "").strip()
        if url and url not in seen:
            seen.add(url)
            refs.append({
                "title": title or url,
                "url": url,
                "source_id": str(source_row.get("id") or ctx.source_id or ""),
                "source_type": str(source_row.get("source_type") or ""),
            })
    # 合并多来源时 runner 会把 primary 的 url 保留在 source_row；补充 source_ids 文本里的标题线索
    for item in (ctx.output("fact_extraction").get("facts") or []):
        ref = str(item.get("source_ref") or "").strip()
        if ref.startswith(("http://", "https://")) and ref not in seen:
            seen.add(ref)
            refs.append({"title": ref, "url": ref, "source_id": "", "source_type": ""})
    return refs[:8]


# 阶段注册表：key -> 函数
STAGE_FUNCTIONS: dict[str, Callable[[GenerationContext, StageDeps], Awaitable[dict]]] = {
    "source_analysis": stage_source_analysis,
    "understand": stage_understand,
    "fact_extraction": stage_fact_extraction,
    "angle_selection": stage_angle_selection,
    "editorial_brief": stage_editorial_brief,
    "outline": stage_outline,
    "outline_review": stage_outline_review,
    "writing": stage_writing,
    "article_assembly": stage_article_assembly,
    "title_generation": stage_title_generation,
    "quality_review": stage_quality_review,
    "quality_revise": stage_quality_revise,
    "deai": stage_deai,
    "final_validation": stage_final_validation,
}
