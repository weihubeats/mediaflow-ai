"""StyleCompareService（Prompt 05）：A/B/C 作者风格生成效果对比。

职责：
- estimate：估算调用次数（A/B/C 各一次）与 Token/费用（仅配置价格时计算），不调用模型；
- create_run：同一素材/同一模型/相同参数下创建三版本任务；相同配置的进行中任务拒绝重复创建；
- execute：逐版本调用模型并持久化，单版本成功记录后恢复时跳过（不重复消耗 Token）；
- cancel / resume：支持取消与失败恢复；
- comparison：确定性指标 + 人工终稿接近度 + 事实数值核对（不依赖模型自评分）；
- feedback：人工反馈入库；转学习建议只能生成 PENDING 提案，不直接覆盖全局规则。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.base import GenerateRequest
from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.models.pipeline import MODES
from mediaflow.models.task import TASK_CANCELLED, TASK_FAILED
from mediaflow.pipeline.cost import compute_cost, lookup_price
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.services.settings_service import (
    SETTING_AI,
    SETTING_PRICING,
    SettingsService,
)
from mediaflow.style.common import (
    normalize_article_type,
    normalize_platform,
    rule_fingerprint,
)
from mediaflow.style.compare_context import (
    ARTICLE_TYPE_LABELS,
    MODE_LABELS,
    PLATFORM_LABELS,
    VARIANT_DESCRIPTIONS,
    VARIANT_LABELS,
    build_compare_contexts,
    extract_material_facts,
    variant_extra_style_text,
    variant_style_context_text,
    variant_visual_text,
)
from mediaflow.style.compare_metrics import (
    METHOD_NOTE,
    build_comparison,
    extract_title_and_body,
)
from mediaflow.style.models import (
    COMPARE_CANCELLED,
    COMPARE_FAILED,
    COMPARE_PARTIAL,
    COMPARE_PENDING,
    COMPARE_RUNNING,
    COMPARE_SUCCESS,
    COMPARE_VARIANTS,
    SOURCE_COMPARE_FEEDBACK,
    VARIANT_CANCELLED,
    VARIANT_FAILED,
    VARIANT_PENDING,
    VARIANT_RUNNING,
    VARIANT_SUCCESS,
    StyleCompareFeedback,
    StyleCompareRun,
    StyleCompareVariant,
    StyleProposal,
)
from mediaflow.tasks.context import TaskCancelledError
from mediaflow.tasks.registry import task_handler

logger = logging.getLogger(__name__)

TASK_TYPE_STYLE_COMPARE = "style_compare"

DEFAULT_TEMPERATURE = 0.7
DEFAULT_TARGET_WORDS = 1000
MIN_TARGET_WORDS = 300
MAX_TARGET_WORDS = 8000
MATERIAL_MAX_CHARS = 6000
REFERENCE_MAX_CHARS = 60000
DEFAULT_CALL_TIMEOUT_SECONDS = 180.0

DISCLAIMER = (
    "A/B/C 由同一素材、同一模型、相同参数生成，仅注入内容不同；对比指标为确定性文本分析，"
    "不代表「更像作者」的最终结论，请结合人工终稿与人工反馈判断。"
)

# 结构类不喜欢反馈 → (风格类别, 中文标签)
DISLIKED_STRUCTURE_ASPECTS: dict[str, tuple[str, str]] = {
    "heading": ("STRUCTURE", "小标题结构"),
    "section": ("STRUCTURE", "章节组织"),
    "paragraph": ("STRUCTURE", "段落节奏"),
    "ending": ("STRUCTURE", "结尾方式"),
    "title": ("TITLE", "标题写法"),
    "visual": ("FORMATTING", "视觉排版"),
    "other": ("STRUCTURE", "整体结构"),
}

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _iso(value) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _hash_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def estimate_tokens(text: str) -> int:
    """粗略 Token 估算（透明启发式：CJK 约 1 token/字，其他约 4 字符/token），仅用于事前提示。"""
    raw = text or ""
    cjk = len(_CJK_RE.findall(raw))
    other = len(_CJK_RE.sub("", raw))
    return max(1, int(round(cjk * 1.0 + other / 4.0)))


def _json_key(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


class StyleCompareService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        task_service=None,
        settings_service: SettingsService | None = None,
    ):
        self._factory = session_factory
        self._tasks = task_service
        self._settings = settings_service or SettingsService(session_factory)
        self._prompts = PromptManager(session_factory)

    # ------------------------------------------------------------------
    # 基础配置 / 素材 / 参照
    # ------------------------------------------------------------------

    async def _ai(self) -> tuple[Any, str, str, int]:
        ai_conf = await self._settings.get(SETTING_AI)
        provider = build_provider(ai_conf)
        provider_name = str(getattr(provider, "name", "") or ai_conf.get("provider") or "")
        model = str(getattr(provider, "model", "") or "")
        timeout = int(ai_conf.get("timeout_seconds", 120) or DEFAULT_CALL_TIMEOUT_SECONDS)
        return provider, provider_name, model, timeout

    async def _pricing(self) -> dict:
        return await self._settings.get(SETTING_PRICING)

    async def _load_material(self, payload: dict[str, Any]) -> dict[str, Any]:
        from mediaflow.models.article import Article
        from mediaflow.models.source import SOURCE_FETCHED, Source

        manual = str(payload.get("material_text") or payload.get("manual_text") or "").strip()
        material_title = str(payload.get("material_title") or payload.get("topic") or "").strip()[:255]
        source_type = "manual"
        source_id: str | None = None
        article_id: str | None = None
        text = ""

        if manual:
            text = manual
        elif payload.get("article_id"):
            article_id = str(payload["article_id"])
            async with self._factory() as session:
                article = await session.get(Article, article_id)
                if article is None:
                    raise NotFoundError(f"文章不存在: {article_id}")
                text = str(article.content or "").strip()
                material_title = material_title or str(article.title or "")
            if not text:
                raise ValidationError("关联文章正文为空，不能作为对比素材")
            source_type = "article"
        elif payload.get("source_id"):
            source_id = str(payload["source_id"])
            async with self._factory() as session:
                source = await session.get(Source, source_id)
                if source is None:
                    raise NotFoundError(f"来源不存在: {source_id}")
                body = str(source.content or source.markdown_content or "").strip()
                if not body and source.analysis:
                    body = json.dumps(source.analysis, ensure_ascii=False)
                if source.fetch_status != SOURCE_FETCHED or not body:
                    raise ValidationError(
                        f"来源素材未抓取成功（{source.title or source.url or source_id}），请先完成抓取或粘贴正文"
                    )
                text = body
                material_title = material_title or str(source.title or "")
            source_type = "source"
        else:
            raise ValidationError("必须提供素材：material_text / article_id / source_id 之一")

        truncated = len(text) > MATERIAL_MAX_CHARS
        if truncated:
            text = text[:MATERIAL_MAX_CHARS].rstrip()
        first_line = next((line.strip("# ").strip() for line in text.splitlines() if line.strip()), "")
        topic = (material_title or first_line or "未命名素材")[:120]
        material_title = material_title or topic
        return {
            "topic": topic,
            "material_title": material_title,
            "material_text": text,
            "material_hash": _hash_text(text),
            "source_type": source_type,
            "source_id": source_id,
            "article_id": article_id,
            "truncated": truncated,
        }

    async def _load_reference(self, payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("final_draft_id"):
            from mediaflow.style.models import FinalDraft

            draft_id = str(payload["final_draft_id"])
            async with self._factory() as session:
                row = await session.get(FinalDraft, draft_id)
                if row is None:
                    raise NotFoundError(f"人工终稿不存在: {draft_id}")
                return {
                    "reference_source": "final_draft",
                    "reference_draft_id": draft_id,
                    "reference_title": str(payload.get("reference_title") or row.title or "")[:255],
                    "reference_text": str(row.content or "")[:REFERENCE_MAX_CHARS],
                }
        reference_text = str(payload.get("reference_text") or "").strip()
        if reference_text:
            return {
                "reference_source": "manual",
                "reference_draft_id": None,
                "reference_title": str(payload.get("reference_title") or "人工终稿参照")[:255],
                "reference_text": reference_text[:REFERENCE_MAX_CHARS],
            }
        return {
            "reference_source": "",
            "reference_draft_id": None,
            "reference_title": "",
            "reference_text": "",
        }

    # ------------------------------------------------------------------
    # 估算 / 准备
    # ------------------------------------------------------------------

    def _build_estimate(
        self,
        prompts: dict[str, str],
        contexts: dict[str, Any],
        *,
        provider_name: str,
        model: str,
        pricing: dict,
        temperature: float,
        max_tokens: int,
        target_words: int,
    ) -> dict[str, Any]:
        variants: list[dict[str, Any]] = []
        total_in = 0
        total_out = 0
        priced_all = True
        currency = ""
        for variant in COMPARE_VARIANTS:
            estimate_in = estimate_tokens(prompts[variant])
            estimate_out = max(60, int(target_words * 1.3))
            cost, row_currency = compute_cost(
                pricing, provider_name, model, estimate_in, estimate_out
            )
            if cost is None:
                priced_all = False
            else:
                currency = row_currency or currency
            total_in += estimate_in
            total_out += estimate_out
            variants.append({
                "variant": variant,
                "label": VARIANT_LABELS[variant],
                "estimated_input_tokens": estimate_in,
                "estimated_output_tokens": estimate_out,
                "estimated_cost": cost,
                "currency": row_currency,
                "injections": contexts["injections"][variant],
                "context_chars": len(prompts[variant]),
            })
        pricing_configured = lookup_price(pricing, provider_name, model) is not None
        return {
            "expected_calls": len(COMPARE_VARIANTS),
            "calls": len(COMPARE_VARIANTS),
            "variants": variants,
            "total_estimated_input_tokens": total_in,
            "total_estimated_output_tokens": total_out,
            "total_estimated_tokens": total_in + total_out,
            "estimated_cost": round(
                sum(float(item["estimated_cost"]) for item in variants), 8
            ) if priced_all else None,
            "currency": currency,
            "priced": priced_all,
            "pricing_configured": pricing_configured,
            "provider_name": provider_name,
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "target_words": target_words,
            "tokens_note": "Token 为事前估算（CJK 约 1 token/字，其他约 4 字符/token），实际以模型返回为准",
            "cost_note": (
                "已按设置中的模型价格表估算费用"
                if pricing_configured
                else "未配置该 provider/model 的价格，无法估算费用（只统计 Token）"
            ),
        }

    async def _prepare(self, payload: dict[str, Any]) -> dict[str, Any]:
        material = await self._load_material(payload)
        mode = str(payload.get("mode") or "creative").strip().lower()
        if mode not in MODES:
            raise ValidationError(f"未知生成模式: {mode}（可选 {'/'.join(MODES)}）")
        platform = normalize_platform(str(payload.get("platform") or "generic"))
        article_type = normalize_article_type(str(payload.get("article_type") or ""))
        instruction = str(payload.get("instruction") or "").strip()[:2000]
        try:
            target_words = int(payload.get("target_words") or DEFAULT_TARGET_WORDS)
        except (TypeError, ValueError) as exc:
            raise ValidationError("目标字数必须是整数") from exc
        if target_words < MIN_TARGET_WORDS or target_words > MAX_TARGET_WORDS:
            raise ValidationError(f"目标字数必须在 {MIN_TARGET_WORDS}-{MAX_TARGET_WORDS} 之间")
        try:
            temperature = float(
                payload.get("temperature")
                if payload.get("temperature") is not None
                else DEFAULT_TEMPERATURE
            )
        except (TypeError, ValueError) as exc:
            raise ValidationError("温度必须是数字") from exc
        if temperature < 0 or temperature > 1.5:
            raise ValidationError("温度必须在 0-1.5 之间")
        default_max_tokens = max(1200, min(8192, int(target_words * 1.8)))
        try:
            max_tokens = int(payload.get("max_tokens") or default_max_tokens)
        except (TypeError, ValueError) as exc:
            raise ValidationError("max_tokens 必须是整数") from exc
        if max_tokens < 256 or max_tokens > 16384:
            raise ValidationError("max_tokens 必须在 256-16384 之间")

        reference = await self._load_reference(payload)
        provider, provider_name, model, timeout_seconds = await self._ai()
        pricing = await self._pricing()

        scope_article_id = payload.get("article_id") or material.get("article_id")
        contexts = await build_compare_contexts(
            self._factory,
            self._settings,
            platform=platform,
            article_type=article_type,
            mode=mode,
            article_id=str(scope_article_id) if scope_article_id else None,
            material_title=material["material_title"],
            keywords=instruction,
        )
        facts = extract_material_facts(material["material_text"])
        facts_block = "\n".join(f"- {item}" for item in facts)

        prompts: dict[str, str] = {}
        prompt_versions: dict[str, str] = {}
        for variant in COMPARE_VARIANTS:
            variables = {
                "variant": variant,
                "variant_label": VARIANT_LABELS[variant],
                "platform_label": PLATFORM_LABELS.get(platform, platform),
                "article_type_label": ARTICLE_TYPE_LABELS.get(article_type, article_type or "通用"),
                "material_title": material["material_title"],
                "material": material["material_text"],
                "facts_block": facts_block,
                "instruction": instruction,
                "target_words": target_words,
                "writing_context": variant_style_context_text(contexts, variant) or None,
                "style_context": variant_extra_style_text(contexts, variant) or None,
                "visual_habits": variant_visual_text(contexts, variant) or None,
                "faithful_guarded": bool(contexts.get("faithful_guarded")) and variant in ("B", "C"),
            }
            rendered, version = await self._prompts.render("style_compare", variables)
            prompts[variant] = rendered
            prompt_versions[variant] = version

        estimate = self._build_estimate(
            prompts,
            contexts,
            provider_name=provider_name,
            model=model,
            pricing=pricing,
            temperature=temperature,
            max_tokens=max_tokens,
            target_words=target_words,
        )
        estimate["provider"] = provider_name  # 对外字段兼容

        dedupe_key = _json_key({
            "material_hash": material["material_hash"],
            "platform": platform,
            "article_type": article_type,
            "mode": mode,
            "instruction": instruction,
            "target_words": target_words,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "provider_name": provider_name,
            "model": model,
            "injections": contexts["injections"],
            "writing_context": contexts["writing_context_text"],
            "style_context": contexts["style_context_text"],
            "visual_habits": contexts["visual_habits_text"],
            "reference_hash": _hash_text(reference["reference_text"]),
        })

        return {
            "material": material,
            "reference": reference,
            "mode": mode,
            "platform": platform,
            "article_type": article_type,
            "instruction": instruction,
            "target_words": target_words,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "provider_name": provider_name,
            "model": model,
            "timeout_seconds": timeout_seconds,
            "contexts": contexts,
            "facts": facts,
            "prompts": prompts,
            "prompt_versions": prompt_versions,
            "estimate": estimate,
            "dedupe_key": dedupe_key,
            "pricing": pricing,
        }

    async def estimate(self, payload: dict[str, Any]) -> dict[str, Any]:
        prepared = await self._prepare(payload or {})
        estimate = dict(prepared["estimate"])
        estimate.update({
            "topic": prepared["material"]["topic"],
            "platform": prepared["platform"],
            "article_type": prepared["article_type"],
            "mode": prepared["mode"],
            "warnings": list(prepared["contexts"].get("warnings") or []),
            "disclaimer": DISCLAIMER,
        })
        if prepared["material"]["truncated"]:
            estimate["warnings"].append(
                f"素材超过 {MATERIAL_MAX_CHARS} 字，对比将使用前 {MATERIAL_MAX_CHARS} 字"
            )
        return estimate

    async def options(self) -> dict[str, Any]:
        try:
            _, provider_name, model, _timeout = await self._ai()
        except Exception:  # noqa: BLE001 配置异常时仍返回可选项
            provider_name, model = "", ""
        return {
            "variants": [
                {
                    "key": key,
                    "label": VARIANT_LABELS[key],
                    "description": VARIANT_DESCRIPTIONS[key],
                }
                for key in COMPARE_VARIANTS
            ],
            "modes": [{"key": key, "label": value} for key, value in MODE_LABELS.items()],
            "platforms": [{"key": key, "label": value} for key, value in PLATFORM_LABELS.items()],
            "article_types": [
                {"key": key, "label": value} for key, value in ARTICLE_TYPE_LABELS.items()
            ],
            "defaults": {
                "temperature": DEFAULT_TEMPERATURE,
                "target_words": DEFAULT_TARGET_WORDS,
                "provider_name": provider_name,
                "model": model,
                "expected_calls": len(COMPARE_VARIANTS),
            },
            "structure_aspects": [
                {"key": key, "label": label}
                for key, (_category, label) in DISLIKED_STRUCTURE_ASPECTS.items()
            ],
            "disclaimer": DISCLAIMER,
            "method_note": METHOD_NOTE,
        }

    # ------------------------------------------------------------------
    # 创建 / 防重复
    # ------------------------------------------------------------------

    async def create_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        prepared = await self._prepare(payload or {})
        if self._tasks is None:
            raise ValidationError("对比任务服务未初始化")
        dedupe_key = prepared["dedupe_key"]
        async with self._factory() as session:
            active = (await session.execute(
                select(StyleCompareRun)
                .where(
                    StyleCompareRun.dedupe_key == dedupe_key,
                    StyleCompareRun.status.in_((COMPARE_PENDING, COMPARE_RUNNING)),
                )
                .order_by(StyleCompareRun.created_at.desc())
            )).scalars().first()
        if active is not None:
            raise InvalidStateError(
                f"相同素材与配置的对比任务正在运行（run_id={active.id}），"
                "请等待完成或先取消，避免重复消耗 Token"
            )

        material = prepared["material"]
        reference = prepared["reference"]
        contexts = prepared["contexts"]
        context_snapshot = {
            "platform": contexts["platform"],
            "article_type": contexts["article_type"],
            "mode": contexts["mode"],
            "faithful_guarded": contexts["faithful_guarded"],
            "injections": contexts["injections"],
            "writing_context": contexts["writing_context"],
            "writing_context_text": contexts["writing_context_text"],
            "style_context": contexts["style_context"],
            "style_context_text": contexts["style_context_text"],
            "style_rule_snapshots": contexts["style_rule_snapshots"],
            "style_rule_ids": contexts["style_rule_ids"],
            "corpus_sources": contexts["corpus_sources"],
            "corpus_samples": contexts["corpus_samples"],
            "visual_habits": contexts["visual_habits"],
            "visual_habits_text": contexts["visual_habits_text"],
            "brand_segments": contexts["brand_segments"],
            "effective_brand": contexts["effective_brand"],
            "facts": prepared["facts"],
            "warnings": contexts["warnings"],
        }
        params = {
            "temperature": prepared["temperature"],
            "max_tokens": prepared["max_tokens"],
            "target_words": prepared["target_words"],
            "top_p": None,
            "timeout_seconds": prepared["timeout_seconds"],
            "provider_name": prepared["provider_name"],
            "model": prepared["model"],
        }
        async with self._factory() as session:
            run = StyleCompareRun(
                topic=material["topic"],
                platform=prepared["platform"],
                article_type=prepared["article_type"],
                mode=prepared["mode"],
                source_type=material["source_type"],
                source_id=material["source_id"],
                article_id=material["article_id"],
                material_title=material["material_title"],
                material_text=material["material_text"],
                material_hash=material["material_hash"],
                instruction=prepared["instruction"],
                target_words=prepared["target_words"],
                reference_source=reference["reference_source"],
                reference_draft_id=reference["reference_draft_id"],
                reference_title=reference["reference_title"],
                reference_text=reference["reference_text"],
                provider_name=prepared["provider_name"],
                model=prepared["model"],
                temperature=prepared["temperature"],
                max_tokens=prepared["max_tokens"],
                params=params,
                status=COMPARE_PENDING,
                context_snapshot=context_snapshot,
                comparison={},
                prompt_versions=prepared["prompt_versions"],
                estimate=prepared["estimate"],
                estimated_calls=len(COMPARE_VARIANTS),
                dedupe_key=dedupe_key,
                extra={"material_truncated": material["truncated"]},
            )
            session.add(run)
            await session.flush()
            for variant in COMPARE_VARIANTS:
                session.add(
                    StyleCompareVariant(
                        run_id=run.id,
                        variant=variant,
                        label=VARIANT_LABELS[variant],
                        injections=contexts["injections"][variant],
                        prompt_snapshot=prepared["prompts"][variant],
                        prompt_version=prepared["prompt_versions"][variant],
                        status=VARIANT_PENDING,
                    )
                )
            await session.commit()
            run_id = run.id

        task = await self._tasks.create(
            TASK_TYPE_STYLE_COMPARE,
            {"run_id": run_id},
            timeout_seconds=1800,
            max_attempts=1,  # 不自动重复调用模型；失败由用户显式恢复（跳过已成功版本）
            dedup=True,
        )
        async with self._factory() as session:
            row = await session.get(StyleCompareRun, run_id)
            if row is not None:
                row.task_id = task.id
                await session.commit()
        detail = await self.get_run(run_id)
        detail["deduped"] = False
        return detail

    # ------------------------------------------------------------------
    # 执行（逐版本持久化；恢复跳过 SUCCESS）
    # ------------------------------------------------------------------

    async def _mark_variant(
        self,
        run_id: str,
        variant: str,
        status: str,
        **fields: Any,
    ) -> None:
        async with self._factory() as session:
            row = (await session.execute(
                select(StyleCompareVariant).where(
                    StyleCompareVariant.run_id == run_id,
                    StyleCompareVariant.variant == variant,
                )
            )).scalar_one_or_none()
            if row is None:
                return
            row.status = status
            for key, value in fields.items():
                setattr(row, key, value)
            row.updated_at = utcnow()
            await session.commit()

    async def _mark_run_cancelled(self, run_id: str) -> None:
        now = utcnow()
        async with self._factory() as session:
            run = await session.get(StyleCompareRun, run_id)
            if run is None:
                return
            run.status = COMPARE_CANCELLED
            run.finished_at = now
            run.updated_at = now
            if not run.error_message:
                run.error_message = "任务已取消"
            variants = (await session.execute(
                select(StyleCompareVariant).where(StyleCompareVariant.run_id == run_id)
            )).scalars().all()
            for row in variants:
                if row.status != VARIANT_SUCCESS:
                    row.status = VARIANT_CANCELLED
                    row.finished_at = now
                    row.updated_at = now
            await session.commit()

    async def _sync_totals(self, session: AsyncSession, run: StyleCompareRun) -> None:
        variants = (await session.execute(
            select(StyleCompareVariant).where(StyleCompareVariant.run_id == run.id)
        )).scalars().all()
        success = [row for row in variants if row.status == VARIANT_SUCCESS]
        run.total_input_tokens = sum(int(row.input_tokens or 0) for row in success)
        run.total_output_tokens = sum(int(row.output_tokens or 0) for row in success)
        costs = [row.estimated_cost for row in success]
        priced = bool(success) and all(cost is not None for cost in costs)
        run.priced = priced
        run.estimated_cost = round(sum(float(cost) for cost in costs), 8) if priced else None
        currencies = {str(row.currency) for row in success if row.currency}
        run.currency = currencies.pop() if priced and len(currencies) == 1 else ""

    async def _compute_comparison_for_run(
        self, run: StyleCompareRun, variants: list[StyleCompareVariant]
    ) -> dict[str, Any]:
        snapshot = dict(run.context_snapshot or {})
        variants_data = {
            row.variant: {"title": row.title, "content": row.content}
            for row in variants
            if row.status == VARIANT_SUCCESS
        }
        if not variants_data:
            return {}
        return build_comparison(
            variants_data,
            rules=list(snapshot.get("style_rule_snapshots") or []),
            material_text=run.material_text,
            facts=list(snapshot.get("facts") or []),
            brand_segments=dict(snapshot.get("brand_segments") or {}),
            reference_text=run.reference_text,
            reference_title=run.reference_title,
        )

    async def execute(
        self,
        run_id: str,
        *,
        progress=None,
        check_cancel=None,
    ) -> dict[str, Any]:
        """执行对比：逐个版本调用模型；已 SUCCESS 的版本不重复调用。"""
        async with self._factory() as session:
            run = await session.get(StyleCompareRun, run_id)
            if run is None:
                raise NotFoundError(f"对比记录不存在: {run_id}")
            if run.status == COMPARE_CANCELLED:
                return {"run_id": run_id, "status": COMPARE_CANCELLED}
            variants = (await session.execute(
                select(StyleCompareVariant)
                .where(StyleCompareVariant.run_id == run_id)
                .order_by(StyleCompareVariant.variant)
            )).scalars().all()
            targets = [
                {
                    "variant": row.variant,
                    "status": row.status,
                    "prompt": row.prompt_snapshot or "",
                }
                for row in variants
            ]
            run_material = {
                "provider_name": run.provider_name,
                "model": run.model,
                "temperature": run.temperature,
                "max_tokens": run.max_tokens,
                "params": dict(run.params or {}),
            }
            cancelled = run.status == COMPARE_CANCELLED

        if cancelled:
            return {"run_id": run_id, "status": COMPARE_CANCELLED}

        now = utcnow()
        async with self._factory() as session:
            row = await session.get(StyleCompareRun, run_id)
            if row is not None:
                if row.status in (COMPARE_PENDING, COMPARE_FAILED, COMPARE_PARTIAL):
                    row.status = COMPARE_RUNNING
                    row.error_message = ""
                    row.finished_at = None
                if row.started_at is None:
                    row.started_at = now
                await session.commit()

        provider = None
        pricing: dict = {}
        timeout_seconds = float(
            run_material["params"].get("timeout_seconds") or DEFAULT_CALL_TIMEOUT_SECONDS
        )

        def _check_cancel() -> None:
            if check_cancel is not None:
                check_cancel()

        for target in targets:
            variant = target["variant"]
            if target["status"] == VARIANT_SUCCESS:
                continue  # 不自动重复执行已成功的模型调用
            try:
                _check_cancel()
            except (asyncio.CancelledError, TaskCancelledError):
                await self._mark_run_cancelled(run_id)
                raise
            # 取消端点可能已把 run 置为 CANCELLED（任务尚未感知）——执行前再确认
            async with self._factory() as session:
                current = await session.get(StyleCompareRun, run_id)
                if current is not None and current.status == COMPARE_CANCELLED:
                    return {"run_id": run_id, "status": COMPARE_CANCELLED}

            if provider is None:
                provider, _pname, _model, _timeout = await self._ai()
                pricing = await self._pricing()

            async with self._factory() as session:
                run_row = await session.get(StyleCompareRun, run_id)
                variant_row = (await session.execute(
                    select(StyleCompareVariant).where(
                        StyleCompareVariant.run_id == run_id,
                        StyleCompareVariant.variant == variant,
                    )
                )).scalar_one_or_none()
                if run_row is None or variant_row is None:
                    continue
                variant_row.status = VARIANT_RUNNING
                variant_row.attempt = int(variant_row.attempt or 0) + 1
                variant_row.error_message = ""
                variant_row.started_at = utcnow()
                variant_row.updated_at = utcnow()
                run_row.total_calls = int(run_row.total_calls or 0) + 1
                await session.commit()

            started = time.monotonic()
            if progress is not None:
                await progress(f"正在生成版本 {variant}（{VARIANT_LABELS[variant]}）")
            request = GenerateRequest(
                prompt=target["prompt"],
                max_tokens=run_material["max_tokens"],
                temperature=run_material["temperature"],
            )
            try:
                if timeout_seconds and timeout_seconds > 0:
                    result = await asyncio.wait_for(
                        provider.generate(request), timeout=timeout_seconds
                    )
                else:
                    result = await provider.generate(request)
            except (asyncio.CancelledError, TaskCancelledError):
                await self._mark_variant(
                    run_id, variant, VARIANT_CANCELLED,
                    finished_at=utcnow(),
                    duration_ms=int((time.monotonic() - started) * 1000),
                    error_message="任务已取消",
                )
                await self._mark_run_cancelled(run_id)
                raise
            except Exception as exc:  # noqa: BLE001 单版本失败不影响其他版本
                message = f"版本 {variant} 调用失败：{str(exc) or exc.__class__.__name__}"
                logger.warning(message)
                await self._mark_variant(
                    run_id, variant, VARIANT_FAILED,
                    finished_at=utcnow(),
                    duration_ms=int((time.monotonic() - started) * 1000),
                    error_message=str(exc)[:2000] or exc.__class__.__name__,
                )
                if progress is not None:
                    await progress(message)
                continue

            duration_ms = int((time.monotonic() - started) * 1000)
            text = (result.text or "").strip()
            if not text:
                await self._mark_variant(
                    run_id, variant, VARIANT_FAILED,
                    finished_at=utcnow(),
                    duration_ms=duration_ms,
                    error_message="模型返回空内容",
                )
                continue
            title, body = extract_title_and_body(text)
            content = body if title else text
            input_tokens = int(result.input_tokens or 0)
            output_tokens = int(result.output_tokens or 0)
            provider_name = str(
                getattr(result, "provider", "")
                or getattr(provider, "name", "")
                or run_material["provider_name"]
            )
            model = str(
                getattr(result, "model", "")
                or getattr(provider, "model", "")
                or run_material["model"]
            )
            cost, currency = compute_cost(
                pricing, provider_name, model, input_tokens, output_tokens
            )
            async with self._factory() as session:
                variant_row = (await session.execute(
                    select(StyleCompareVariant).where(
                        StyleCompareVariant.run_id == run_id,
                        StyleCompareVariant.variant == variant,
                    )
                )).scalar_one_or_none()
                run_row = await session.get(StyleCompareRun, run_id)
                if variant_row is None or run_row is None:
                    continue
                variant_row.status = VARIANT_SUCCESS
                variant_row.title = title[:255]
                variant_row.content = content
                variant_row.input_tokens = input_tokens
                variant_row.output_tokens = output_tokens
                variant_row.estimated_cost = cost
                variant_row.currency = currency
                variant_row.duration_ms = duration_ms
                variant_row.finish_reason = str(getattr(result, "finish_reason", "") or "")[:32]
                variant_row.model = model[:100]
                variant_row.provider_name = provider_name[:32]
                variant_row.error_message = ""
                variant_row.finished_at = utcnow()
                variant_row.updated_at = utcnow()
                await self._sync_totals(session, run_row)
                await session.commit()
            if progress is not None:
                await progress(
                    f"版本 {variant} 完成：{input_tokens + output_tokens} tokens，{duration_ms}ms"
                )

        # 收尾：计算对比结果、状态与错误信息
        async with self._factory() as session:
            run_row = await session.get(StyleCompareRun, run_id)
            if run_row is None:
                raise NotFoundError(f"对比记录不存在: {run_id}")
            variants = (await session.execute(
                select(StyleCompareVariant)
                .where(StyleCompareVariant.run_id == run_id)
                .order_by(StyleCompareVariant.variant)
            )).scalars().all()
            if run_row.status == COMPARE_CANCELLED:
                return {"run_id": run_id, "status": COMPARE_CANCELLED}
            rows_copy = list(variants)
            for row in rows_copy:
                session.expunge(row)
            run_copy = run_row

        comparison = await self._compute_comparison_for_run(run_copy, rows_copy)
        statuses = {row.variant: row.status for row in rows_copy}
        success_count = len([s for s in statuses.values() if s == VARIANT_SUCCESS])
        failed = [key for key, status in statuses.items() if status != VARIANT_SUCCESS]
        now = utcnow()
        async with self._factory() as session:
            run_row = await session.get(StyleCompareRun, run_id)
            if run_row is None:
                raise NotFoundError(f"对比记录不存在: {run_id}")
            if run_row.status == COMPARE_CANCELLED:
                return {"run_id": run_id, "status": COMPARE_CANCELLED}
            run_row.comparison = comparison
            await self._sync_totals(session, run_row)
            if not failed:
                run_row.status = COMPARE_SUCCESS
                run_row.error_message = ""
                run_row.finished_at = now
            elif success_count > 0:
                run_row.status = COMPARE_PARTIAL
                run_row.error_message = f"版本 {'/'.join(failed)} 生成失败，可恢复重试（已成功版本不会重复调用）"
                run_row.finished_at = now
            else:
                run_row.status = COMPARE_FAILED
                run_row.error_message = f"版本 {'/'.join(failed)} 生成失败"
                run_row.finished_at = now
            run_row.updated_at = now
            await session.commit()
            final_status = run_row.status
            error_message = run_row.error_message
            totals = {
                "total_input_tokens": run_row.total_input_tokens,
                "total_output_tokens": run_row.total_output_tokens,
                "total_calls": run_row.total_calls,
                "estimated_cost": run_row.estimated_cost,
                "currency": run_row.currency,
                "priced": run_row.priced,
            }

        if final_status != COMPARE_SUCCESS:
            raise RuntimeError(error_message or f"对比未完成：{final_status}")
        return {
            "run_id": run_id,
            "status": final_status,
            "successful_variants": [key for key, status in statuses.items() if status == VARIANT_SUCCESS],
            **totals,
            "reference_closer": ((comparison.get("reference") or {}).get("closer") if comparison else None),
        }

    # ------------------------------------------------------------------
    # 查询 / 取消 / 恢复
    # ------------------------------------------------------------------

    async def get_run(self, run_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            run = await session.get(StyleCompareRun, run_id)
            if run is None:
                raise NotFoundError(f"对比记录不存在: {run_id}")
            variants = (await session.execute(
                select(StyleCompareVariant)
                .where(StyleCompareVariant.run_id == run_id)
            )).scalars().all()
            variants = sorted(
                variants,
                key=lambda row: (
                    COMPARE_VARIANTS.index(row.variant) if row.variant in COMPARE_VARIANTS else 9
                ),
            )
            feedback = (await session.execute(
                select(StyleCompareFeedback).where(StyleCompareFeedback.run_id == run_id)
            )).scalar_one_or_none()
            data = self._serialize_run(
                run,
                detail=True,
                variants=[self._serialize_variant(row) for row in variants],
                feedback=self._serialize_feedback(feedback) if feedback else None,
            )
        data["disclaimer"] = DISCLAIMER
        data["method_note"] = METHOD_NOTE
        data["learning_hint"] = "反馈只作为学习证据；加入待学习建议仅生成 PENDING 提案，需人工审核采纳后才会更新规则"
        return data

    async def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        async with self._factory() as session:
            rows = (await session.execute(
                select(StyleCompareRun)
                .order_by(StyleCompareRun.created_at.desc())
                .limit(max(1, min(int(limit or 30), 100)))
            )).scalars().all()
            feedback_rows = (await session.execute(
                select(StyleCompareFeedback).where(
                    StyleCompareFeedback.run_id.in_([row.id for row in rows])
                )
            )).scalars().all() if rows else []
            feedback_map = {row.run_id: row for row in feedback_rows}
            return [
                self._serialize_run(
                    row,
                    detail=False,
                    feedback=(
                        self._serialize_feedback(feedback_map[row.id])
                        if row.id in feedback_map
                        else None
                    ),
                )
                for row in rows
            ]

    async def cancel(self, run_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            run = await session.get(StyleCompareRun, run_id)
            if run is None:
                raise NotFoundError(f"对比记录不存在: {run_id}")
            status = run.status
            task_id = run.task_id
        if status not in (COMPARE_PENDING, COMPARE_RUNNING):
            raise InvalidStateError(f"对比任务已是终态 {status}，不能取消")
        if task_id and self._tasks is not None:
            try:
                await self._tasks.cancel(task_id)
            except InvalidStateError:
                pass  # 任务可能刚好已终态，下面统一以对比状态为准
        await self._mark_run_cancelled(run_id)
        detail = await self.get_run(run_id)
        detail["cancelled"] = True
        return detail

    async def resume(self, run_id: str) -> dict[str, Any]:
        if self._tasks is None:
            raise ValidationError("对比任务服务未初始化")
        async with self._factory() as session:
            run = await session.get(StyleCompareRun, run_id)
            if run is None:
                raise NotFoundError(f"对比记录不存在: {run_id}")
            status = run.status
            task_id = run.task_id
        if status not in (COMPARE_FAILED, COMPARE_PARTIAL, COMPARE_CANCELLED):
            raise InvalidStateError(
                f"只有失败/部分成功/已取消的对比任务可恢复，当前状态 {status}（已完成或进行中的任务不会重复执行）"
            )
        now = utcnow()
        skipped: list[str] = []
        async with self._factory() as session:
            run = await session.get(StyleCompareRun, run_id)
            if run is None:
                raise NotFoundError(f"对比记录不存在: {run_id}")
            variants = (await session.execute(
                select(StyleCompareVariant).where(StyleCompareVariant.run_id == run_id)
            )).scalars().all()
            for row in variants:
                if row.status == VARIANT_SUCCESS:
                    skipped.append(row.variant)
                    continue
                row.status = VARIANT_PENDING
                row.error_message = ""
                row.started_at = None
                row.finished_at = None
                row.updated_at = now
            run.status = COMPARE_PENDING
            run.error_message = ""
            run.finished_at = None
            run.updated_at = now
            await session.commit()

        retried = False
        if task_id:
            try:
                task = await self._tasks.get(task_id)
                if task.status in (TASK_FAILED, TASK_CANCELLED):
                    await self._tasks.retry(task_id)
                    retried = True
            except NotFoundError:
                retried = False
        if not retried:
            task = await self._tasks.create(
                TASK_TYPE_STYLE_COMPARE,
                {"run_id": run_id},
                timeout_seconds=1800,
                max_attempts=1,
                dedup=True,
            )
            async with self._factory() as session:
                row = await session.get(StyleCompareRun, run_id)
                if row is not None:
                    row.task_id = task.id
                    await session.commit()
        detail = await self.get_run(run_id)
        detail["resumed"] = True
        detail["skipped_variants"] = sorted(
            skipped, key=lambda key: COMPARE_VARIANTS.index(key) if key in COMPARE_VARIANTS else 9
        )
        return detail

    # ------------------------------------------------------------------
    # 人工反馈 → 待学习建议（只能生成 PENDING 提案）
    # ------------------------------------------------------------------

    @staticmethod
    def _clean_feedback(body: dict[str, Any]) -> dict[str, Any]:
        body = body if isinstance(body, dict) else {}
        favorite = str(body.get("favorite_variant") or "").strip().upper()
        if favorite not in ("", "A", "B", "C", "EQUAL"):
            raise ValidationError("favorite_variant 只能是 A/B/C/EQUAL 或留空")
        most_raw = body.get("most_like_me") or []
        if not isinstance(most_raw, list):
            raise ValidationError("most_like_me 必须是数组")
        most: list[str] = []
        for item in most_raw:
            key = str(item or "").strip().upper()
            if key not in COMPARE_VARIANTS:
                raise ValidationError("most_like_me 只能包含 A/B/C")
            if key not in most:
                most.append(key)

        sentences_raw = body.get("disliked_sentences") or []
        if not isinstance(sentences_raw, list):
            raise ValidationError("disliked_sentences 必须是数组")
        if len(sentences_raw) > 30:
            raise ValidationError("不喜欢的句子最多标记 30 条")
        sentences: list[dict[str, str]] = []
        for item in sentences_raw:
            if isinstance(item, str):
                item = {"text": item}
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()[:500]
            if not text:
                continue
            variant = str(item.get("variant") or "").strip().upper()
            if variant and variant not in COMPARE_VARIANTS:
                raise ValidationError("disliked_sentences.variant 只能是 A/B/C")
            sentences.append({
                "variant": variant,
                "text": text,
                "reason": str(item.get("reason") or "").strip()[:300],
            })

        structures_raw = body.get("disliked_structures") or []
        if not isinstance(structures_raw, list):
            raise ValidationError("disliked_structures 必须是数组")
        if len(structures_raw) > 20:
            raise ValidationError("不喜欢的结构最多标记 20 条")
        structures: list[dict[str, str]] = []
        for item in structures_raw:
            if not isinstance(item, dict):
                continue
            aspect = str(item.get("aspect") or "other").strip().lower()
            if aspect not in DISLIKED_STRUCTURE_ASPECTS:
                aspect = "other"
            note = str(item.get("note") or item.get("comment") or "").strip()[:300]
            variant = str(item.get("variant") or "").strip().upper()
            if variant and variant not in COMPARE_VARIANTS:
                raise ValidationError("disliked_structures.variant 只能是 A/B/C")
            if not note and aspect == "other":
                continue
            structures.append({
                "variant": variant,
                "aspect": aspect,
                "note": note,
            })
        return {
            "favorite_variant": favorite,
            "most_like_me": most,
            "disliked_sentences": sentences,
            "disliked_structures": structures,
            "notes": str(body.get("notes") or "").strip()[:2000],
        }

    async def save_feedback(
        self, run_id: str, body: dict[str, Any], *, add_to_learning: bool = False
    ) -> dict[str, Any]:
        cleaned = self._clean_feedback(body)
        add_flag = bool(add_to_learning or (isinstance(body, dict) and body.get("add_to_learning")))
        now = utcnow()
        async with self._factory() as session:
            run = await session.get(StyleCompareRun, run_id)
            if run is None:
                raise NotFoundError(f"对比记录不存在: {run_id}")
            row = (await session.execute(
                select(StyleCompareFeedback).where(StyleCompareFeedback.run_id == run_id)
            )).scalar_one_or_none()
            if row is None:
                row = StyleCompareFeedback(
                    run_id=run_id,
                    favorite_variant=cleaned["favorite_variant"],
                    most_like_me=cleaned["most_like_me"],
                    disliked_sentences=cleaned["disliked_sentences"],
                    disliked_structures=cleaned["disliked_structures"],
                    notes=cleaned["notes"],
                    learning_status="NONE",
                    proposal_ids=[],
                    submitted_at=now,
                )
                session.add(row)
            else:
                row.favorite_variant = cleaned["favorite_variant"]
                row.most_like_me = cleaned["most_like_me"]
                row.disliked_sentences = cleaned["disliked_sentences"]
                row.disliked_structures = cleaned["disliked_structures"]
                row.notes = cleaned["notes"]
                row.submitted_at = now
                row.updated_at = now
            await session.commit()
            feedback_id = row.id

        result: dict[str, Any] = {
            "feedback": None,
            "proposals": [],
            "learning": None,
        }
        if add_flag:
            result["learning"] = await self.feedback_to_learning(run_id)
            result["proposals"] = result["learning"].get("proposals") or []
        async with self._factory() as session:
            row = await session.get(StyleCompareFeedback, feedback_id)
            result["feedback"] = self._serialize_feedback(row) if row else None
        return result

    async def feedback_to_learning(self, run_id: str) -> dict[str, Any]:
        """把人工反馈转为待审核建议（PENDING）；绝不修改现有规则/作者品牌的置信度或字段。"""
        async with self._factory() as session:
            run = await session.get(StyleCompareRun, run_id)
            if run is None:
                raise NotFoundError(f"对比记录不存在: {run_id}")
            feedback = (await session.execute(
                select(StyleCompareFeedback).where(StyleCompareFeedback.run_id == run_id)
            )).scalar_one_or_none()
            if feedback is None:
                raise ValidationError("请先提交人工反馈，再加入待学习建议")
            run_snapshot = {
                "id": run.id,
                "topic": run.topic,
                "platform": run.platform,
                "article_type": normalize_article_type(run.article_type),
                "mode": run.mode,
            }
            sentences = list(feedback.disliked_sentences or [])
            structures = list(feedback.disliked_structures or [])
            existing_ids = list(feedback.proposal_ids or [])

        candidates: list[dict[str, Any]] = []
        for item in sentences:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            snippet = re.sub(r"\s+", " ", text)[:40]
            rule_text = f"避免使用「{snippet}」这类表达"
            reason = str(item.get("reason") or "").strip()
            variant = str(item.get("variant") or "").strip().upper()
            candidates.append({
                "category": "LANGUAGE",
                "rule": rule_text,
                "suggested_action": "人工审核后可启用为个人语言表达规则",
                "evidence": {
                    "source": SOURCE_COMPARE_FEEDBACK,
                    "topic": run_snapshot["topic"],
                    "platform": run_snapshot["platform"],
                    "article_type": run_snapshot["article_type"],
                    "excerpt": text[:300],
                    "note": (
                        f"对比 {variant or '未知版本'} 标记为不喜欢的句子"
                        + (f"：{reason}" if reason else "")
                    ),
                },
            })
        for item in structures:
            aspect = str(item.get("aspect") or "other").strip().lower()
            category, label = DISLIKED_STRUCTURE_ASPECTS.get(aspect, ("STRUCTURE", "整体结构"))
            note = str(item.get("note") or "").strip()
            rule_text = (
                f"避免{label}：{note[:80]}"
                if note
                else f"避免{label}不符合预期的写法（采纳前请补充具体规则）"
            )
            variant = str(item.get("variant") or "").strip().upper()
            candidates.append({
                "category": category,
                "rule": rule_text,
                "suggested_action": "人工审核后可启用为对应类别的风格规则",
                "evidence": {
                    "source": SOURCE_COMPARE_FEEDBACK,
                    "topic": run_snapshot["topic"],
                    "platform": run_snapshot["platform"],
                    "article_type": run_snapshot["article_type"],
                    "excerpt": note[:300] or label,
                    "note": f"对比 {variant or '未知版本'} 标记为不喜欢的结构：{label}",
                },
            })

        created_proposals: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        platform = str(run_snapshot["platform"] or "")
        proposal_platform = "" if platform in ("", "generic") else platform
        article_type = str(run_snapshot["article_type"] or "")
        seen_fingerprints: set[str] = set()
        for candidate in candidates:
            rule_text = candidate["rule"].strip()
            if not rule_text:
                continue
            fingerprint = rule_fingerprint(rule_text)
            if fingerprint in seen_fingerprints:
                skipped.append({"rule": rule_text, "reason": "本次反馈内重复"})
                continue
            seen_fingerprints.add(fingerprint)
            async with self._factory() as session:
                existing_pending = (await session.execute(
                    select(StyleProposal).where(
                        StyleProposal.fingerprint == fingerprint,
                        StyleProposal.status == "PENDING",
                    )
                )).scalars().first()
                existing_pending_id = existing_pending.id if existing_pending is not None else ""
            if existing_pending_id:
                skipped.append({
                    "rule": rule_text,
                    "reason": "已有相同待审核建议",
                    "proposal_id": existing_pending_id,
                })
                continue
            async with self._factory() as session:
                proposal = StyleProposal(
                    category=candidate["category"],
                    rule=rule_text,
                    fingerprint=fingerprint,
                    confidence=0.45,  # 低于自动注入阈值 0.6：未确认前不会进入 Prompt
                    evidence=[candidate["evidence"]],
                    suggested_action=candidate["suggested_action"],
                    source=SOURCE_COMPARE_FEEDBACK,
                    platform=proposal_platform,
                    article_type=article_type,
                    article_id=None,
                )
                session.add(proposal)
                await session.commit()
                await session.refresh(proposal)
                created_proposals.append({
                    "id": proposal.id,
                    "category": proposal.category,
                    "rule": proposal.rule,
                    "fingerprint": proposal.fingerprint,
                    "status": proposal.status,
                    "confidence": proposal.confidence,
                    "source": proposal.source,
                    "platform": proposal.platform or "generic",
                    "article_type": normalize_article_type(proposal.article_type),
                    "evidence": proposal.evidence,
                    "suggested_action": proposal.suggested_action,
                })
                existing_ids.append(proposal.id)

        now = utcnow()
        learning_status = "PENDING_PROPOSALS" if created_proposals else "EVIDENCE_ONLY"
        async with self._factory() as session:
            row = (await session.execute(
                select(StyleCompareFeedback).where(StyleCompareFeedback.run_id == run_id)
            )).scalar_one_or_none()
            if row is not None:
                row.learning_status = learning_status
                row.proposal_ids = list(dict.fromkeys(existing_ids))
                row.updated_at = now
                await session.commit()

        message = (
            f"已生成 {len(created_proposals)} 条待审核建议（PENDING），未修改任何现有规则或全局配置；"
            "请到「待审核」中确认采纳或拒绝"
            if created_proposals
            else (
                "反馈已保存为学习证据；未生成新建议（标记不喜欢的句子或结构可生成待审核建议，"
                "或相同建议已在待审核列表中）"
            )
        )
        return {
            "run_id": run_id,
            "created": len(created_proposals),
            "skipped": skipped,
            "proposals": created_proposals,
            "learning_status": learning_status,
            "message": message,
            "rules_modified": False,
        }

    # ------------------------------------------------------------------
    # 序列化
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_variant(row: StyleCompareVariant) -> dict[str, Any]:
        return {
            "id": row.id,
            "run_id": row.run_id,
            "variant": row.variant,
            "label": row.label,
            "status": row.status,
            "title": row.title,
            "content": row.content,
            "injections": row.injections,
            "prompt_snapshot": row.prompt_snapshot,
            "prompt_version": row.prompt_version,
            "input_tokens": row.input_tokens,
            "output_tokens": row.output_tokens,
            "estimated_cost": row.estimated_cost,
            "currency": row.currency,
            "duration_ms": row.duration_ms,
            "finish_reason": row.finish_reason,
            "model": row.model,
            "provider_name": row.provider_name,
            "attempt": row.attempt,
            "error_message": row.error_message,
            "started_at": _iso(row.started_at),
            "finished_at": _iso(row.finished_at),
            "updated_at": _iso(row.updated_at),
        }

    @staticmethod
    def _serialize_feedback(row: StyleCompareFeedback) -> dict[str, Any]:
        return {
            "id": row.id,
            "run_id": row.run_id,
            "favorite_variant": row.favorite_variant,
            "most_like_me": list(row.most_like_me or []),
            "disliked_sentences": list(row.disliked_sentences or []),
            "disliked_structures": list(row.disliked_structures or []),
            "notes": row.notes,
            "learning_status": row.learning_status,
            "proposal_ids": list(row.proposal_ids or []),
            "submitted_at": _iso(row.submitted_at),
            "updated_at": _iso(row.updated_at),
        }

    def _serialize_run(
        self,
        run: StyleCompareRun,
        *,
        detail: bool,
        variants: list[dict[str, Any]] | None = None,
        feedback: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        comparison = dict(run.comparison or {})
        estimate = dict(run.estimate or {})
        success_variants = [v for v in (variants or []) if v.get("status") == VARIANT_SUCCESS]
        payload: dict[str, Any] = {
            "id": run.id,
            "run_id": run.id,
            "topic": run.topic,
            "platform": run.platform,
            "article_type": normalize_article_type(run.article_type),
            "mode": run.mode,
            "source_type": run.source_type,
            "source_id": run.source_id,
            "article_id": run.article_id,
            "material_title": run.material_title,
            "instruction": run.instruction,
            "target_words": run.target_words,
            "reference_source": run.reference_source,
            "reference_draft_id": run.reference_draft_id,
            "reference_title": run.reference_title,
            "has_reference": bool((run.reference_text or "").strip()),
            "provider_name": run.provider_name,
            "provider": run.provider_name,
            "model": run.model,
            "temperature": run.temperature,
            "max_tokens": run.max_tokens,
            "params": run.params or {},
            "status": run.status,
            "task_id": run.task_id,
            "estimated_calls": run.estimated_calls,
            "expected_calls": run.estimated_calls,
            "estimate": estimate,
            "total_input_tokens": run.total_input_tokens,
            "total_output_tokens": run.total_output_tokens,
            "total_tokens": int(run.total_input_tokens or 0) + int(run.total_output_tokens or 0),
            "total_calls": run.total_calls,
            "successful_calls": len(success_variants) if variants is not None else None,
            "estimated_cost": run.estimated_cost,
            "currency": run.currency,
            "priced": run.priced,
            "error_message": run.error_message,
            "prompt_versions": run.prompt_versions or {},
            "created_at": _iso(run.created_at),
            "started_at": _iso(run.started_at),
            "finished_at": _iso(run.finished_at),
            "updated_at": _iso(run.updated_at),
            "reference_closer": ((comparison.get("reference") or {}).get("closer") if comparison else None),
            "favorite_variant": (feedback or {}).get("favorite_variant", ""),
            "has_feedback": bool(feedback),
        }
        if detail:
            payload.update({
                "material_text": run.material_text,
                "material_hash": run.material_hash,
                "material_truncated": bool((run.extra or {}).get("material_truncated")),
                "reference_text": run.reference_text,
                "context_snapshot": run.context_snapshot or {},
                "comparison": comparison,
                "variants": variants or [],
                "feedback": feedback,
            })
        return payload


# ---------------------------------------------------------------------------
# 任务 handler
# ---------------------------------------------------------------------------

@task_handler(TASK_TYPE_STYLE_COMPARE)
async def style_compare_handler(ctx) -> dict[str, Any]:
    from mediaflow.tasks.handlers.deps import get_services

    services = get_services()
    run_id = str(ctx.payload.get("run_id") or "")
    if not run_id:
        raise ValidationError("缺少 run_id")
    service = StyleCompareService(
        ctx.session_factory,
        task_service=services.task_service,
        settings_service=services.settings_service,
    )

    async def progress(message: str) -> None:
        await ctx.log(message)
        await ctx.set_progress_message(message)

    def check_cancel() -> None:
        ctx.check_cancel()

    result = await service.execute(run_id, progress=progress, check_cancel=check_cancel)
    if result.get("status") != COMPARE_SUCCESS:
        raise RuntimeError(result.get("error") or f"对比未完成：{result.get('status')}")
    return result


__all__ = [
    "DISCLAIMER",
    "DISLIKED_STRUCTURE_ASPECTS",
    "StyleCompareService",
    "TASK_TYPE_STYLE_COMPARE",
    "estimate_tokens",
    "style_compare_handler",
]
