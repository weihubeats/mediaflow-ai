"""PipelineService：生成运行的创建/查询/取消/恢复/标题选择/单章重生成（第九节 API 支撑）。"""

from __future__ import annotations

import asyncio
import hashlib
import logging

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.models.pipeline import (
    MODES,
    RUN_CANCELLED,
    RUN_FAILED,
    RUN_PENDING,
    RUN_RUNNING,
    RUN_SUCCESS,
    STAGE_CANCELLED,
    STAGE_FAILED,
    STAGE_PENDING,
    STAGE_RUNNING,
    GenerationRun,
    StageRun,
)
from mediaflow.models.task import (
    TASK_CANCELLED,
    TASK_FAILED,
    TASK_PENDING,
    TASK_RUNNING,
    TaskRecord,
)
from mediaflow.pipeline.context_diagnostics import build_run_context_diagnostics
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.runner import PipelineRunner
from mediaflow.pipeline.stage_trace import build_run_stage_trace
from mediaflow.pipeline.stages import STAGE_SEQUENCE
from mediaflow.services.generation_lease import ArticleGenerationLeaseService
from mediaflow.services.settings_service import SETTING_AI, SETTING_PRICING, SettingsService
from mediaflow.tasks.context import TaskContext
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

TASK_TYPE_PIPELINE = "pipeline_generate"

logger = logging.getLogger(__name__)

DEFAULT_TARGET_WORDS = 3000


def _summarize_facts(facts: list[dict]) -> dict:
    counts = {"VERIFIED": 0, "PARTIALLY_VERIFIED": 0, "UNVERIFIED": 0, "CONFLICTED": 0}
    for fact in facts or []:
        status = str(fact.get("verification_status") or "UNVERIFIED")
        counts[status] = counts.get(status, 0) + 1
    return {
        "total": len(facts or []),
        "verified": counts.get("VERIFIED", 0),
        "partially_verified": counts.get("PARTIALLY_VERIFIED", 0),
        "unverified": counts.get("UNVERIFIED", 0),
        "conflicted": counts.get("CONFLICTED", 0),
    }


class PipelineService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], *,
                 task_service: TaskService, storage=None):
        self._factory = session_factory
        self._tasks = task_service
        self._prompts = PromptManager(session_factory)
        self._runner = PipelineRunner(session_factory)

    def _repo(self, session: AsyncSession):  # noqa: ANN202
        return session

    # ---- 创建 ----

    async def create_run(
        self,
        *,
        mode: str,
        body_style_context: bool | None = None,
        source_id: str | None = None,
        source_ids: list[str] | None = None,
        article_id: str | None = None,
        instruction: str = "",
        target_words: int | None = None,
        manual_text: str | None = None,
        manual_title: str = "",
        style_rules: str = "",
        budgets: dict | None = None,
        image_budget: dict | None = None,
        image_preferences: dict | None = None,
        platform: str = "generic",
        article_type: str = "",
        use_style: bool | None = None,
        auto_deai: bool = True,
        auto_title: bool = True,
    ) -> dict:
        """创建生成运行并入队任务。素材支持单/多 source_ids、article_id、manual_text 组合。

        body_style_context=False 或 use_style=False 显式关闭风格画像注入。
        """
        if mode not in MODES:
            raise ValidationError(f"未知生成模式: {mode}（可选 {'/'.join(MODES)}）")

        normalized_source_ids: list[str] = []
        if source_ids:
            for sid in source_ids:
                s = str(sid or "").strip()
                if s and s not in normalized_source_ids:
                    normalized_source_ids.append(s)
        if source_id and source_id not in normalized_source_ids:
            normalized_source_ids.insert(0, source_id)

        if not normalized_source_ids and not article_id and not (manual_text or "").strip():
            raise ValidationError("必须提供 source_id(s)、article_id 或手动粘贴素材之一")
        target_words_explicit = target_words is not None
        if target_words_explicit:
            try:
                target_words = int(target_words)
            except (TypeError, ValueError) as exc:
                raise ValidationError("目标字数必须是 300-20000 之间的整数") from exc
            if target_words < 300 or target_words > 20000:
                raise ValidationError("目标字数必须在 300-20000 之间")

        # 图片预算严格校验：非法配置返回 422，不创建任务、不静默使用不合理预算
        from mediaflow.pipeline.image_budget import budget_to_dict, resolve_image_budget
        from mediaflow.pipeline.image_semantics import normalize_image_preferences

        effective_image_budget = resolve_image_budget(image_budget)
        # 单篇图片准入偏好（角色/启用/插入章节）只保留合法字段，非法值忽略而非污染快照
        effective_image_preferences = normalize_image_preferences(image_preferences)

        # 文章类型统一归一化为 canonical key（旧别名自动映射；未知值保留原值）
        from mediaflow.pipeline.article_types import (
            article_type_profile_snapshot,
            build_article_type_plan,
            default_target_words_for_type,
            is_known_article_type,
            normalize_article_type,
            type_fit_warnings,
        )

        resolved_article_type = normalize_article_type(article_type) if article_type else ""
        article_type_known = bool(resolved_article_type) and is_known_article_type(
            resolved_article_type
        )
        if target_words is None:
            # 未显式指定字数时按类型取默认篇幅（项目推荐 1500 字，其余沿用 3000）
            target_words = default_target_words_for_type(
                resolved_article_type if article_type_known else "",
                fallback=DEFAULT_TARGET_WORDS,
            )
        # 显式指定已知类型 → explicit（阶段零模型调用）；未指定/未知 → auto（由阶段判定）
        article_type_source = "explicit" if article_type_known else "auto"

        # 校验素材可用（短事务）
        source_row_id: str | None = normalized_source_ids[0] if normalized_source_ids else None
        source_type_hint = ""
        if article_id:
            from mediaflow.services.article_service import ArticleService

            article = await ArticleService(self._factory).get(article_id)
            if not (article.content or "").strip():
                raise ValidationError("关联文章正文为空，不能作为素材")
            source_row_id = None
            if not article_type:
                source_type_hint = normalize_article_type(article.article_type)
        elif normalized_source_ids:
            async with self._factory() as session:
                from mediaflow.models.source import SOURCE_FETCHED
                from mediaflow.repositories.sources import SqlAlchemySourceRepository

                repo = SqlAlchemySourceRepository(session)
                for sid in normalized_source_ids:
                    source = await repo.get(sid)
                    if source is None:
                        raise NotFoundError(f"来源不存在: {sid}")
                    has_body = bool((source.content or "").strip()) or source.analysis is not None
                    if source.fetch_status != SOURCE_FETCHED or not has_body:
                        raise ValidationError(
                            f"来源素材未抓取成功（{source.title or source.url or sid}），请先完成抓取或粘贴正文"
                        )
                    source_type_hint = source_type_hint or str(source.source_type or "")

        # 动态叙述类型：六种文章类型使用不同叙述方式（可由 article_type/素材/用户要求推断）
        from mediaflow.pipeline.narrative import resolve_narrative_type

        narrative_type = resolve_narrative_type(
            article_type=resolved_article_type or source_type_hint,
            mode=mode,
            instruction=instruction,
            material_text=manual_text or "",
            has_github="github" in source_type_hint.lower(),
            source_type=source_type_hint,
        )

        enable_style = (body_style_context is not False) and (use_style is not False)

        # 个人风格规则：请求未传且启用个人风格时读设置表（第七节：注入个人风格规则）
        if enable_style and not style_rules:
            style_rules = await self._prompts.style_rules()
        elif not enable_style:
            style_rules = ""

        # 风格画像（Prompt 04 第九节）：规则 + 相关历史终稿片段，注入 AI Prompt
        style_context = ""
        style_rule_ids: list[str] = []
        style_rule_snapshots: list[dict] = []
        style_context_sources: list[str] = []
        style_corpus_samples: list[dict] = []
        style_stable_habits: list[dict] = []
        style_recent_patterns: dict = {}
        style_recent_profiles: list[dict] = []
        if enable_style:
            try:
                from mediaflow.style.context_builder import StyleContextBuilder

                builder = StyleContextBuilder(self._factory)
                context = await builder.build(
                    platform=platform,
                    article_type=resolved_article_type or narrative_type,
                    keywords=instruction,
                    exclude_article_id=article_id or "",
                )
                style_context = context.render()
                style_rule_ids = list(context.rule_ids)
                style_rule_snapshots = list(context.rule_snapshots)
                style_context_sources = list(context.sources)
                style_corpus_samples = list(context.corpus_samples)
                style_stable_habits = list(context.stable_habits)
                style_recent_patterns = dict(context.recent_patterns or {})
                style_recent_profiles = list(context.recent_profiles or [])
            except Exception as exc:  # noqa: BLE001 风格画像构建失败不阻断生成
                logger.warning("风格画像构建失败（继续无风格上下文生成）：%s", exc)

        # 作者身份与表达习惯（Prompt 02）：在创建运行时固化快照，
        # 之后修改作者品牌配置不会反向改变这篇历史文章的生成记录。
        author_brand_snapshot: dict = {}
        writing_context_snapshot: dict = {}
        effective_style: dict = {}
        style_config: dict = {}
        try:
            from mediaflow.branding.service import load_effective_brand
            from mediaflow.branding.style_inheritance import load_effective_style
            from mediaflow.branding.writing_context import build_writing_context
            from mediaflow.style.layered_config import (
                SETTING_STYLE_CONFIG,
                clean_style_config,
            )

            settings_service = SettingsService(self._factory)
            stored_style_config = await settings_service.get(SETTING_STYLE_CONFIG)
            style_config = clean_style_config(
                stored_style_config if isinstance(stored_style_config, dict) else None
            )
            effective_brand = await load_effective_brand(
                settings_service,
                platform=platform,
                article_type=resolved_article_type or narrative_type,
                article_id=article_id,
            )
            author_brand_snapshot = effective_brand
            writing_context_snapshot = build_writing_context(
                effective_brand,
                mode=mode,
                platform=platform,
                article_type=resolved_article_type,
                narrative_type=narrative_type,
            ).to_dict()
            effective_style = await load_effective_style(
                settings_service,
                article_type=resolved_article_type,
                platform=platform,
                article_id=article_id,
                mode=mode,
                style_config=style_config,
            )
        except Exception as exc:  # noqa: BLE001 作者配置失败不阻断生成（沿用无作者上下文）
            logger.warning("作者写作上下文构建失败（继续无作者上下文生成）：%s", exc)

        # 文章类型计划：显式指定时直接固化；auto 由 article_type_selection 阶段确定后回写
        article_type_plan: dict = {}
        article_type_profile: dict = {}
        if article_type_known:
            fit = type_fit_warnings(
                resolved_article_type,
                material_text=manual_text or "",
                has_github="github" in source_type_hint.lower(),
                source_type=source_type_hint,
                instruction=instruction,
            )
            article_type_plan = build_article_type_plan(
                resolved_article_type,
                source="explicit",
                mode=mode,
                confidence=1.0,
                rationale="用户显式指定文章类型",
                type_fit={"ok": not fit, "warnings": fit},
            )
            article_type_profile = article_type_profile_snapshot(resolved_article_type)

        # 生成配置快照（第八节：记录本次生成的完整配置）
        ai_settings = await self._ai_config()
        config_snapshot = {
            "mode": mode,
            "instruction": instruction,
            "target_words": target_words,
            "target_words_explicit": target_words_explicit,
            "platform": platform,
            "article_type": resolved_article_type,
            "article_type_source": article_type_source,
            "article_type_profile": article_type_profile,
            "article_type_plan": article_type_plan,
            "effective_style": effective_style,
            "style_config": style_config,
            "narrative_type": narrative_type,
            "use_style": enable_style,
            "auto_deai": bool(auto_deai),
            "auto_title": bool(auto_title),
            "source_ids": normalized_source_ids,
            "style_rules": style_rules,
            "style_context": style_context,
            "style_rule_ids": style_rule_ids,
            "style_rule_snapshots": style_rule_snapshots,
            "style_context_sources": style_context_sources,
            "style_corpus_samples": style_corpus_samples,
            "style_stable_habits": style_stable_habits,
            "style_recent_patterns": style_recent_patterns,
            "style_recent_profiles": style_recent_profiles,
            "author_brand_snapshot": author_brand_snapshot,
            "writing_context": writing_context_snapshot,
            "budgets": budgets or {},
            "image_budget": budget_to_dict(effective_image_budget),
            "image_preferences": effective_image_preferences,
            "provider_name": ai_settings.get("provider_name", ""),
            "provider_id": ai_settings.get("provider_id", ""),
            "provider_label": ai_settings.get("provider_label", ""),
            "model": ai_settings.get("model", ""),
        }

        extra: dict = {
            "auto_deai": bool(auto_deai),
            "auto_title": bool(auto_title),
        }
        if len(normalized_source_ids) > 0:
            extra["source_ids"] = normalized_source_ids
        if manual_text:
            extra["manual_text"] = manual_text
            extra["manual_title"] = manual_title

        async with self._factory() as session:
            run = GenerationRun(
                article_id=article_id,
                source_id=source_row_id,
                mode=mode,
                status=RUN_PENDING,
                instruction=instruction,
                target_words=target_words,
                config_snapshot=config_snapshot,
                extra=extra,
            )
            session.add(run)
            await session.commit()
            run_id = run.id

        # 文章级提交权：同一 article_id 同时只允许一个有权提交最终版本的 run。
        # 抢占租约（SQLite 原子 CAS）：已有活跃 run 时拒绝创建，避免连点重新生成产生重复 run。
        # 无 article_id（新文章）不参与租约——每次产出的是不同文章，不存在相互覆盖。
        if article_id:
            token = await ArticleGenerationLeaseService(self._factory).acquire(article_id, run_id)
            if token is None:
                # 抢占失败：清理刚创建的占位 run，避免留下可恢复的僵尸 run
                async with self._factory() as session:
                    stray = await session.get(GenerationRun, run_id)
                    if stray is not None:
                        await session.delete(stray)
                        await session.commit()
                raise InvalidStateError(
                    "该文章已有正在生成或排队中的任务，请等待完成或先中断后再重新生成",
                    code="generation_in_progress",
                )
            await self._set_lease_token(run_id, token)

        task = await self._tasks.create(
            TASK_TYPE_PIPELINE,
            {"run_id": run_id},
            timeout_seconds=1800,
            max_attempts=3,  # 允许服务重启恢复重跑；阶段级恢复保证不重复已完成阶段
        )
        await self._bind_task(run_id, task.id)
        run = await self.get_run(run_id)
        return {"run": run, "task_id": task.id}

    # ---- 查询 ----

    async def get_run(self, run_id: str) -> dict:
        from mediaflow.models.source import Source
        from mediaflow.services.source_service import parse_warnings

        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            item = self._serialize(run)
            stage_rows = await self._stage_rows(session, run_id)
            item["stage_runs"] = stage_rows
            item["stage_summaries"] = self._stage_summaries(stage_rows)
            item["observability"] = self._observability(run, stage_rows)
            item["cost"] = await self._cost_summary(session, run)

            extra_sids = list((run.extra or {}).get("source_ids") or [])
            if run.source_id and run.source_id not in extra_sids:
                extra_sids.insert(0, run.source_id)
            sources_info: list[dict] = []
            for sid in extra_sids:
                src = await session.get(Source, str(sid))
                if src is not None:
                    sources_info.append(
                        {
                            "id": src.id,
                            "url": src.url,
                            "source_type": src.source_type,
                            "target_kind": src.target_kind,
                            "fetch_status": src.fetch_status,
                            "title": src.title,
                            "author": src.author,
                            "description": src.description,
                            "content": src.content,
                            "markdown_content": src.markdown_content,
                            "metadata": src.metadata_json or {},
                            "warnings": parse_warnings(src.warnings),
                            "has_analysis": src.analysis is not None,
                        }
                    )
            item["sources"] = sources_info
            item["manual_source"] = (
                {
                    "title": str((run.extra or {}).get("manual_title") or "手动粘贴素材"),
                    "content": str((run.extra or {}).get("manual_text") or ""),
                }
                if (run.extra or {}).get("manual_text")
                else None
            )
            item["context_diagnostics"] = build_run_context_diagnostics(
                item, stage_rows, sources_info
            )
            item["stage_trace"] = build_run_stage_trace(item, stage_rows)
            return item

    async def list_runs(self, *, status: str | None = None, limit: int = 50, offset: int = 0) -> dict:
        async with self._factory() as session:
            stmt = select(GenerationRun)
            count_stmt = select(func.count()).select_from(GenerationRun)
            if status:
                stmt = stmt.where(GenerationRun.status == status)
                count_stmt = count_stmt.where(GenerationRun.status == status)
            total = int((await session.execute(count_stmt)).scalar_one())
            rows = (
                await session.execute(
                    stmt.order_by(GenerationRun.created_at.desc()).limit(limit).offset(offset)
                )
            ).scalars().all()
            return {
                "items": [self._serialize(r) for r in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    async def _stage_rows(self, session: AsyncSession, run_id: str) -> list[dict]:
        from mediaflow.models.pipeline import StageRun

        rows = (
            await session.execute(
                select(StageRun).where(StageRun.run_id == run_id).order_by(StageRun.started_at.asc())
            )
        ).scalars().all()
        result = []
        for row in rows:
            snapshot = row.input_snapshot or {}
            legacy_prompt = str(snapshot.get("prompt") or "")
            prompt_hash = str(getattr(row, "prompt_hash", "") or "")
            prompt_meta = dict(getattr(row, "prompt_meta", None) or {})
            if not prompt_hash and legacy_prompt:
                # 历史 StageRun 只有截断 input_snapshot：给出可追溯的 legacy 哈希，
                # 但明确标记它不能等同于完整渲染 Prompt 的哈希。
                prompt_hash = hashlib.sha256(legacy_prompt.encode()).hexdigest()
            if not prompt_meta:
                prompt_meta = {
                    "template_key": row.template_key,
                    "template_version": row.template_version,
                    "prompt_hash": prompt_hash,
                    "legacy": True,
                    "active_source": "unknown",
                    "prompt_snapshot_truncated": bool(legacy_prompt),
                }
            else:
                prompt_meta.setdefault("legacy", False)
                prompt_meta.setdefault("prompt_hash", prompt_hash)
            result.append({
                "stage_key": row.stage_key,
                "attempt": row.attempt,
                "call_index": row.call_index or 1,
                "item_key": row.item_key or "",
                "status": row.status,
                "template_key": row.template_key,
                "template_version": row.template_version,
                "model": row.model,
                "provider_name": row.provider_name or "",
                "input_tokens": row.input_tokens,
                "output_tokens": row.output_tokens,
                "duration_ms": row.duration_ms,
                "estimated_cost": row.estimated_cost,
                "currency": row.currency or "",
                "error_code": row.error_code or "",
                "output": row.output,
                "error_message": row.error_message,
                # 实际使用的完整 Prompt、哈希与模板生效版本（文件 vs 数据库）
                "prompt_content": getattr(row, "prompt_content", None) or legacy_prompt,
                "prompt_hash": prompt_hash,
                "prompt_meta": prompt_meta,
                "model_params": getattr(row, "model_params", None) or {},
                # AI 调试可追溯字段：空值表示未记录，读取端不得伪造内容
                "raw_output": getattr(row, "raw_output", None),
                "input_hash": getattr(row, "input_hash", "") or "",
                "output_hash": getattr(row, "output_hash", "") or "",
                "input_chars": getattr(row, "input_chars", None),
                "output_chars": getattr(row, "output_chars", None),
                "token_usage": getattr(row, "token_usage", None),
                "input_preview": legacy_prompt[:400],
                "input_snapshot": row.input_snapshot,
                "started_at": row.started_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.started_at else None,
                "finished_at": row.finished_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.finished_at else None,
            })
        return result

    @staticmethod
    def _stage_summaries(stage_rows: list[dict]) -> list[dict]:
        """按阶段聚合：尝试次数/重试次数/耗时/Token/费用/失败原因。"""
        grouped: dict[str, list[dict]] = {}
        for row in stage_rows:
            grouped.setdefault(str(row["stage_key"]), []).append(row)
        summaries: list[dict] = []
        for stage_key, rows in grouped.items():
            latest = rows[-1]
            max_attempt = max(int(r.get("attempt") or 1) for r in rows)
            token_rows = [
                r for r in rows if r.get("input_tokens") is not None or r.get("output_tokens") is not None
            ]
            priced_rows = [r for r in rows if r.get("estimated_cost") is not None]
            priced_currencies = {
                str(r.get("currency") or "") for r in priced_rows if r.get("currency")
            }
            all_priced = bool(token_rows) and all(
                r.get("estimated_cost") is not None for r in token_rows
            )
            mixed_currency = bool(all_priced and len(priced_currencies) > 1)
            cost_complete = all_priced and not mixed_currency
            estimated_cost = (
                round(sum(float(r.get("estimated_cost") or 0) for r in priced_rows), 8)
                if cost_complete
                else None
            )
            if len(priced_currencies) == 1:
                summary_currency = next(iter(priced_currencies))
            elif not priced_currencies:
                summary_currency = latest.get("currency") or ""
            else:
                summary_currency = ""
            failed_rows = [r for r in rows if r.get("status") in ("FAILED", "CANCELLED")]
            summaries.append({
                "stage_key": stage_key,
                "status": latest.get("status"),
                "attempts": max_attempt,
                "retry_count": max(0, max_attempt - 1),
                "calls": len(rows),
                "has_ai": bool(token_rows) or bool(latest.get("provider_name")),
                "provider_name": latest.get("provider_name") or "",
                "model": latest.get("model") or "",
                "duration_ms": sum(int(r.get("duration_ms") or 0) for r in rows),
                "input_tokens": sum(int(r.get("input_tokens") or 0) for r in rows),
                "output_tokens": sum(int(r.get("output_tokens") or 0) for r in rows),
                "estimated_cost": estimated_cost,
                "currency": summary_currency,
                "mixed_currency": mixed_currency,
                "failed_calls": len(failed_rows),
                "error_message": (failed_rows[-1].get("error_message") if failed_rows else None),
                "error_code": (failed_rows[-1].get("error_code") if failed_rows else ""),
            })
        return summaries

    @staticmethod
    def _observability(run: GenerationRun, stage_rows: list[dict]) -> dict:
        """运行可观测性汇总：阶段/剩余阶段/重试次数/耗时/失败原因（不提供虚假 ETA/百分比）。"""
        import json as _json

        try:
            completed = _json.loads(run.completed_stages or "[]")
        except _json.JSONDecodeError:
            completed = []
        if not isinstance(completed, list):
            completed = []
        remaining = [key for key in STAGE_SEQUENCE if key not in completed]
        current_stage = run.current_stage or ""
        current_rows = [r for r in stage_rows if r.get("stage_key") == current_stage]
        current_attempt = max((int(r.get("attempt") or 1) for r in current_rows), default=0)
        failure = None
        failed_rows = [
            r for r in stage_rows if r.get("status") in ("FAILED", "CANCELLED")
        ]
        if failed_rows:
            last_failed = failed_rows[-1]
            failure = {
                "stage_key": last_failed.get("stage_key"),
                "attempt": last_failed.get("attempt"),
                "status": last_failed.get("status"),
                "error_code": last_failed.get("error_code") or "",
                "error_message": last_failed.get("error_message") or run.error_message,
            }
        elif run.status in ("FAILED", "CANCELLED") and run.error_message:
            failure = {
                "stage_key": current_stage,
                "attempt": current_attempt or None,
                "status": run.status,
                "error_code": "",
                "error_message": run.error_message,
            }
        return {
            "current_stage": current_stage,
            "completed_stages": completed,
            "remaining_stages": remaining,
            "completed_count": len(completed),
            "total_stages": len(STAGE_SEQUENCE),
            "current_retry_count": max(0, current_attempt - 1) if current_rows else 0,
            "retry_count": int(run.retry_count or 0),
            "total_duration_ms": int(run.total_duration_ms or 0),
            "total_input_tokens": int(run.total_input_tokens or 0),
            "total_output_tokens": int(run.total_output_tokens or 0),
            "estimated_cost": run.estimated_cost,
            "currency": run.currency or "",
            "failure": failure,
        }

    async def _cost_summary(self, session: AsyncSession, run: GenerationRun) -> dict:
        article_cost = None
        if run.article_id:
            article_cost = await self._article_cost(session, run.article_id)
        run_mixed = False
        if run.estimated_cost is None:
            from mediaflow.models.pipeline import StageRun

            stage_rows = (
                await session.execute(
                    select(
                        StageRun.input_tokens,
                        StageRun.output_tokens,
                        StageRun.estimated_cost,
                        StageRun.currency,
                    ).where(StageRun.run_id == run.id)
                )
            ).all()
            token_rows = [
                r for r in stage_rows if r.input_tokens is not None or r.output_tokens is not None
            ]
            all_priced = bool(token_rows) and all(
                r.estimated_cost is not None for r in token_rows
            )
            currencies = {
                str(r.currency or "")
                for r in stage_rows
                if r.estimated_cost is not None and r.currency
            }
            run_mixed = bool(all_priced and len(currencies) > 1)
        return {
            "run": {
                "input_tokens": int(run.total_input_tokens or 0),
                "output_tokens": int(run.total_output_tokens or 0),
                "estimated_cost": run.estimated_cost,
                "currency": run.currency or "",
                "priced": run.estimated_cost is not None,
                "mixed_currency": run_mixed,
                "provider_name": run.provider_name or "",
                "model": run.model or "",
            },
            "article": article_cost,
        }

    @staticmethod
    async def _article_cost(session: AsyncSession, article_id: str) -> dict:
        """单篇文章累计 Token 与费用（跨所有关联 run；按 StageRun 判断未定价/混合币种）。"""
        from mediaflow.models.pipeline import StageRun

        runs = (
            await session.execute(
                select(GenerationRun).where(GenerationRun.article_id == article_id)
            )
        ).scalars().all()
        total_in = sum(int(r.total_input_tokens or 0) for r in runs)
        total_out = sum(int(r.total_output_tokens or 0) for r in runs)

        stage_rows: list = []
        if runs:
            stage_rows = (
                await session.execute(
                    select(
                        StageRun.run_id,
                        StageRun.input_tokens,
                        StageRun.output_tokens,
                        StageRun.estimated_cost,
                        StageRun.currency,
                    ).where(StageRun.run_id.in_([r.id for r in runs]))
                )
            ).all()
        by_run: dict[str, list] = {}
        for row in stage_rows:
            by_run.setdefault(str(row.run_id), []).append(row)

        unpriced_runs = 0
        mixed_currency = False
        priced_total = 0.0
        has_priced = False
        currencies: set[str] = set()
        for run in runs:
            srows = by_run.get(run.id, [])
            token_rows = [
                r for r in srows if r.input_tokens is not None or r.output_tokens is not None
            ]
            if token_rows:
                if any(r.estimated_cost is None for r in token_rows):
                    unpriced_runs += 1
                    continue
                run_currencies = {
                    str(r.currency or "") for r in token_rows if r.currency
                }
                if len(run_currencies) > 1:
                    mixed_currency = True
                    continue
                priced_total += sum(float(r.estimated_cost or 0) for r in token_rows)
                has_priced = True
                currencies.update(run_currencies)
            elif run.estimated_cost is not None:
                priced_total += float(run.estimated_cost)
                has_priced = True
                if run.currency:
                    currencies.add(str(run.currency))
            elif (run.total_input_tokens or 0) + (run.total_output_tokens or 0) > 0:
                # 历史数据（无 StageRun 行）且未定价
                unpriced_runs += 1

        estimated_cost = (
            round(priced_total, 8)
            if has_priced and not unpriced_runs and not mixed_currency
            else None
        )
        currency = (
            next(iter(currencies))
            if estimated_cost is not None and len(currencies) == 1
            else ""
        )
        return {
            "article_id": article_id,
            "runs_count": len(runs),
            "total_input_tokens": total_in,
            "total_output_tokens": total_out,
            "estimated_cost": estimated_cost,
            "currency": currency,
            "priced": estimated_cost is not None,
            "mixed_currency": mixed_currency,
            "unpriced_runs": unpriced_runs,
        }

    async def article_cost(self, article_id: str) -> dict:
        """单篇文章累计 Token 与估算费用（跨该文章所有生成 run）。"""
        async with self._factory() as session:
            return await self._article_cost(session, article_id)

    @staticmethod
    def _serialize(run: GenerationRun) -> dict:
        import json as _json

        try:
            completed = _json.loads(run.completed_stages)
        except _json.JSONDecodeError:
            completed = []
        return {
            "id": run.id,
            "article_id": run.article_id,
            "source_id": run.source_id,
            "mode": run.mode,
            "status": run.status,
            "current_stage": run.current_stage,
            "stage_progress": run.stage_progress,
            "stage_outputs": run.stage_outputs or {},
            "completed_stages": completed if isinstance(completed, list) else [],
            "config_snapshot": run.config_snapshot or {},
            "prompt_versions": run.prompt_versions or {},
            "model": run.model,
            "provider_name": run.provider_name,
            "total_input_tokens": run.total_input_tokens,
            "total_output_tokens": run.total_output_tokens,
            "estimated_cost": run.estimated_cost,
            "currency": run.currency or "",
            "total_duration_ms": int(run.total_duration_ms or 0),
            "retry_count": int(run.retry_count or 0),
            "instruction": run.instruction,
            "target_words": run.target_words,
            "selected_title": run.selected_title,
            "error_message": run.error_message,
            "task_id": run.task_id,
            "extra": run.extra or {},
            "created_at": run.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if run.created_at else None,
            "updated_at": run.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ") if run.updated_at else None,
        }

    # ---- 操作 ----

    async def _refresh_brand_snapshot(self, snapshot: dict, *, mode: str, platform: str,
                                      article_type: str, article_id: str | None) -> dict:
        """重跑/从中间阶段继续时刷新作者品牌快照（手动配置优先于旧快照）。"""
        try:
            from mediaflow.branding.service import load_effective_brand
            from mediaflow.branding.style_inheritance import load_effective_style
            from mediaflow.branding.writing_context import build_writing_context
            from mediaflow.pipeline.article_types import (
                article_type_profile_snapshot,
                is_known_article_type,
                normalize_article_type,
            )
            from mediaflow.pipeline.narrative import resolve_narrative_type
            from mediaflow.style.layered_config import (
                SETTING_STYLE_CONFIG,
                clean_style_config,
            )

            # 兼容历史配置快照：旧 article_type（别名/中文）读取时自动归一化为 canonical
            article_type = normalize_article_type(article_type)
            narrative_type = str(snapshot.get("narrative_type") or "") or resolve_narrative_type(
                article_type=article_type or "",
                mode=mode,
            )
            settings_service = SettingsService(self._factory)
            stored_style_config = await settings_service.get(SETTING_STYLE_CONFIG)
            style_config = clean_style_config(
                stored_style_config if isinstance(stored_style_config, dict) else None
            )
            effective = await load_effective_brand(
                settings_service,
                platform=platform or None,
                article_type=article_type or narrative_type or None,
                article_id=article_id,
            )
            updated = dict(snapshot or {})
            updated["narrative_type"] = narrative_type
            if article_type or "article_type" in updated:
                updated["article_type"] = article_type
            if article_type and is_known_article_type(article_type):
                updated["article_type_profile"] = article_type_profile_snapshot(article_type)
                if not updated.get("article_type_plan"):
                    from mediaflow.pipeline.article_types import build_article_type_plan

                    updated["article_type_plan"] = build_article_type_plan(
                        article_type,
                        source="explicit",
                        mode=mode,
                        confidence=1.0,
                        rationale="用户显式指定文章类型",
                    )
            updated["author_brand_snapshot"] = effective
            updated["writing_context"] = build_writing_context(
                effective,
                mode=mode,
                platform=platform or "generic",
                article_type=article_type or "",
                narrative_type=narrative_type,
            ).to_dict()
            updated["effective_style"] = await load_effective_style(
                settings_service,
                article_type=article_type,
                platform=platform or "generic",
                article_id=article_id,
                mode=mode,
                style_config=style_config,
            )
            updated["style_config"] = style_config
            return updated
        except Exception as exc:  # noqa: BLE001 刷新失败沿用旧快照
            logger.warning("刷新作者品牌快照失败（沿用旧快照）：%s", exc)
            return dict(snapshot or {})

    async def _task_or_none(self, task_id: str | None):
        """按 task_id 取任务记录；任务不存在时返回 None（历史遗留 run 可能指向已清理任务）。"""
        if not task_id:
            return None
        try:
            return await self._tasks.get(task_id)
        except NotFoundError:
            return None

    def _task_alive(self, task) -> bool:
        """任务是否仍存活：PENDING 排队中，或 RUNNING 且确有 Worker 在执行。"""
        if task is None:
            return False
        if task.status == TASK_PENDING:
            return True
        if task.status == TASK_RUNNING:
            return self._tasks.is_active(task.id)
        return False

    async def _force_finalize_task(self, task_id: str, *, status: str, error: str) -> None:
        """收尾没有活跃执行的遗留任务行（仅 RUNNING/PENDING），避免永远停在 RUNNING。"""
        async with self._factory() as session:
            await session.execute(
                update(TaskRecord)
                .where(
                    TaskRecord.id == task_id,
                    TaskRecord.status.in_([TASK_PENDING, TASK_RUNNING]),
                )
                .values(
                    status=status,
                    last_error=error,
                    finished_at=utcnow(),
                    updated_at=utcnow(),
                )
            )
            await session.commit()

    async def _force_finalize_run(
        self,
        run_id: str,
        *,
        status: str,
        error: str,
        stage_status: str = STAGE_CANCELLED,
        stage_error_code: str = "interrupted",
    ) -> None:
        """强制收尾遗留的 RUNNING/PENDING run 及未完成阶段（仅在确认无存活任务时调用）。"""
        now = utcnow()
        article_id: str | None = None
        changed = False
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is not None:
                article_id = str(run.article_id or "") or None
            result = await session.execute(
                update(GenerationRun)
                .where(
                    GenerationRun.id == run_id,
                    GenerationRun.status.in_([RUN_RUNNING, RUN_PENDING]),
                )
                .values(status=status, error_message=error, updated_at=now)
            )
            changed = result.rowcount > 0
            await session.execute(
                update(StageRun)
                .where(
                    StageRun.run_id == run_id,
                    StageRun.status.in_([STAGE_PENDING, STAGE_RUNNING]),
                )
                .values(
                    status=stage_status,
                    error_code=stage_error_code,
                    error_message=error,
                    finished_at=now,
                )
            )
            await session.commit()
        # 取消/失败收尾后租约立即失效：即使旧 worker 迟到完成，也因租约/版本校验无法提交。
        if changed and article_id:
            await ArticleGenerationLeaseService(self._factory).invalidate(article_id, run_id)

    async def cancel_run(self, run_id: str) -> dict:
        """中断任务（幂等）：运行中协作取消；任务已终态/不存在但 run 仍 RUNNING 时强制收尾。"""
        run = await self._load(run_id)
        if run.status in (RUN_SUCCESS, RUN_FAILED, RUN_CANCELLED):
            return await self.get_run(run_id)
        task = await self._task_or_none(run.task_id)
        if self._task_alive(task):
            await self._tasks.cancel(task.id)
            refreshed = await self._task_or_none(task.id)
            if refreshed is not None and refreshed.status == TASK_CANCELLED:
                # PENDING 任务取消是同步的：Worker 不会执行，需由服务端收尾 run
                await self._force_finalize_run(
                    run_id,
                    status=RUN_CANCELLED,
                    error="任务已取消（已完成阶段保留，可恢复）",
                    stage_error_code="cancelled",
                )
            return await self.get_run(run_id)
        if task is not None and task.status == TASK_RUNNING:
            # DB 里是 RUNNING 但没有 Worker 在执行（僵尸任务）：一并收尾任务行与 run
            await self._force_finalize_task(
                task.id, status=TASK_FAILED, error="任务执行已中断（无活跃执行进程）"
            )
            await self._force_finalize_run(
                run_id,
                status=RUN_FAILED,
                error="任务执行已中断（无活跃执行进程）",
                stage_status=STAGE_FAILED,
            )
        elif task is not None and task.status == TASK_FAILED:
            # 任务已失败（重试耗尽/进程中断）但 run 遗留 RUNNING：按失败收尾，解除重新生成阻塞
            error = str(task.last_error or "任务执行失败")
            await self._force_finalize_run(
                run_id,
                status=RUN_FAILED,
                error=error,
                stage_status=STAGE_FAILED,
            )
        elif task is not None and task.status == TASK_CANCELLED:
            await self._force_finalize_run(
                run_id,
                status=RUN_CANCELLED,
                error="任务已取消（已完成阶段保留，可恢复）",
                stage_error_code="cancelled",
            )
        else:
            await self._force_finalize_run(
                run_id,
                status=RUN_CANCELLED,
                error="无存活任务，已中断运行（已完成阶段保留，可恢复）",
            )
        return await self.get_run(run_id)

    async def reconcile_orphan_runs(self) -> int:
        """启动时收尾僵尸运行：run 仍 RUNNING/PENDING，但关联任务已终态或不存在。"""
        async with self._factory() as session:
            rows = list(
                (
                    await session.execute(
                        select(GenerationRun).where(
                            GenerationRun.status.in_([RUN_RUNNING, RUN_PENDING])
                        )
                    )
                )
                .scalars()
                .all()
            )
        reconciled = 0
        for row in rows:
            task = await self._task_or_none(row.task_id)
            if self._task_alive(task):
                continue  # 任务仍在队列/执行中：交给 Worker 恢复或继续执行
            if task is not None and task.status == TASK_RUNNING:
                await self._force_finalize_task(
                    task.id, status=TASK_FAILED, error="任务执行已中断（无活跃执行进程）"
                )
                task = await self._task_or_none(task.id)
            failed = task is not None and task.status == TASK_FAILED
            error = str(
                (task.last_error if task is not None else "")
                or ("任务执行失败" if failed else "运行已中断（原执行任务已终止）")
            )
            await self._force_finalize_run(
                row.id,
                status=RUN_FAILED if failed else RUN_CANCELLED,
                error=error,
                stage_status=STAGE_FAILED if failed else STAGE_CANCELLED,
            )
            reconciled += 1
        if reconciled:
            logger.warning("生成运行恢复：%d 个僵尸运行已收尾", reconciled)
        return reconciled

    async def regenerate_run(
        self,
        run_id: str,
        *,
        instruction: str | None = None,
        target_words: int | None = None,
        interrupt: bool = False,
        article_type: str | None = None,
    ) -> dict:
        """重新生产：以原 run 的素材与配置为模板创建一个全新 run。

        与 resume/regenerate_section 的差别：这里从 source_analysis 起全链路重跑，
        产出写回同一篇文章（新版本可对比/回退），并读取**当前** AI 配置——因此
        用户先在设置里换模型再点重新生产即可换模型重产。原 run 只读不改，历史完整保留。
        instruction/target_words/article_type 可覆盖，未传则沿用原 run。
        interrupt=True 时若原 run 仍在运行，先中断其任务再重产；无存活任务的僵尸 run
        自动收尾后直接重产。
        """
        run = await self._load(run_id)
        if run.status in (RUN_RUNNING, RUN_PENDING):
            task = await self._task_or_none(run.task_id)
            alive = self._task_alive(task)
            if alive:
                if not interrupt:
                    raise InvalidStateError("运行进行中，不能重新生产（可先中断当前任务）")
                await self._tasks.cancel(task.id)
                deadline = asyncio.get_running_loop().time() + 6.0
                while asyncio.get_running_loop().time() < deadline:
                    current = await self._task_or_none(task.id)
                    if current is None or not self._task_alive(current):
                        break
                    await asyncio.sleep(0.1)
                current = await self._task_or_none(task.id)
                if current is not None and self._task_alive(current):
                    raise InvalidStateError("已请求中断当前任务，请稍候片刻后再试")
                run = await self._load(run_id)
                if run.status in (RUN_RUNNING, RUN_PENDING):
                    await self._force_finalize_run(
                        run_id,
                        status=RUN_CANCELLED,
                        error="已中断任务并重新生成（已完成阶段保留，可恢复）",
                        stage_error_code="cancelled",
                    )
            else:
                # 僵尸运行：任务已终态或不存在但 run 停在 RUNNING/PENDING → 自动收尾后重产
                if task is not None and task.status == TASK_RUNNING:
                    await self._force_finalize_task(
                        task.id, status=TASK_FAILED, error="任务执行已中断（无活跃执行进程）"
                    )
                    task = await self._task_or_none(task.id)
                failed = task is not None and task.status == TASK_FAILED
                await self._force_finalize_run(
                    run_id,
                    status=RUN_FAILED if failed else RUN_CANCELLED,
                    error=str(
                        (task.last_error if task is not None else "")
                        or ("任务执行失败" if failed else "运行已中断（原执行任务已终止）")
                    ),
                    stage_status=STAGE_FAILED if failed else STAGE_CANCELLED,
                )
            run = await self._load(run_id)
        snapshot = dict(run.config_snapshot or {})
        extra = dict(run.extra or {})

        new_instruction = (
            str(instruction).strip()
            if instruction is not None
            else str(snapshot.get("instruction") or run.instruction or "")
        )
        new_target_words = int(target_words) if target_words is not None else int(run.target_words)
        if not 300 <= new_target_words <= 20000:
            raise ValidationError("目标字数必须在 300-20000 之间")

        # 素材标识：source_ids/source_id 优先，manual_text 与 article_id 作为补充
        source_ids = [str(s) for s in (extra.get("source_ids") or []) if s]
        source_id = str(run.source_id or "") or None
        manual_text = extra.get("manual_text")
        manual_title = str(extra.get("manual_title") or "")
        # article_id 作为更新目标复用（产出写回同一篇）；原 run 若以文章为素材也会继续用它
        article_id = str(run.article_id or "") or None
        # 旧运行快照里的预算可能含废弃字段/非法值：容错解析后再交给严格校验的 create_run
        from mediaflow.pipeline.image_budget import budget_to_dict, sanitize_image_budget

        safe_image_budget = (
            budget_to_dict(sanitize_image_budget(snapshot.get("image_budget")))
            if isinstance(snapshot.get("image_budget"), dict)
            else None
        )

        result = await self.create_run(
            mode=run.mode,
            source_id=source_id,
            source_ids=source_ids,
            article_id=article_id,
            instruction=new_instruction,
            target_words=new_target_words,
            manual_text=manual_text,
            manual_title=manual_title,
            style_rules=str(snapshot.get("style_rules") or ""),
            budgets=snapshot.get("budgets") if isinstance(snapshot.get("budgets"), dict) else None,
            image_budget=safe_image_budget,
            platform=str(snapshot.get("platform") or "generic"),
            article_type=(
                str(article_type).strip()
                if article_type is not None and str(article_type).strip()
                else str(snapshot.get("article_type") or "")
            ),
            body_style_context=snapshot.get("use_style"),
            use_style=snapshot.get("use_style"),
            auto_deai=bool(extra.get("auto_deai", snapshot.get("auto_deai", True))),
            auto_title=bool(extra.get("auto_title", snapshot.get("auto_title", True))),
        )
        new_run_id = result["run"]["id"]
        # 在父 run 上记录派生关系（只读父 run 不改其产出，便于追溯）
        async with self._factory() as session:
            row = await session.get(GenerationRun, run_id)
            if row is not None:
                parent_extra = dict(row.extra or {})
                regenerations = list(parent_extra.get("regenerations") or [])
                regenerations.append(new_run_id)
                parent_extra["regenerations"] = regenerations
                row.extra = parent_extra
                await session.commit()
        return {"run": result["run"], "task_id": result["task_id"], "from_run_id": run_id}

    async def resume_run(self, run_id: str, *, from_stage: str | None = None) -> dict:
        """从失败/取消/指定阶段继续（复用已成功阶段输出，不重新抓取来源）。"""
        run = await self._load(run_id)
        if run.status == RUN_RUNNING:
            raise InvalidStateError("运行正在进行中，不能恢复")
        if run.status == RUN_PENDING:
            # 编辑大纲等操作会把运行置回 PENDING：无存活任务时允许继续
            if run.task_id:
                task = await self._tasks.get(run.task_id)
                if task.status in ("PENDING", "RUNNING"):
                    raise InvalidStateError("已有排队/执行中的生成任务")
        if run.status == RUN_SUCCESS and not from_stage:
            raise InvalidStateError("已完成的运行需指定起始阶段才能重新生成")
        # 恢复同一篇：先续租（可能已被取消失效或被其它 run 接管），确保恢复后仍有提交权
        await self._renew_lease(run_id, run.article_id)
        await self._runner.prepare_resume(run_id, from_stage=from_stage)
        task = await self._tasks.create(
            TASK_TYPE_PIPELINE,
            {"run_id": run_id},
            timeout_seconds=1800,
            max_attempts=3,
        )
        await self._bind_task(run_id, task.id)
        return {"run": await self.get_run(run_id), "task_id": task.id}

    async def edit_outline(self, run_id: str, outline: dict) -> dict:
        """人工编辑大纲：写回 outline 阶段输出，丢弃其后的阶段，等待从 writing 继续。"""
        from mediaflow.pipeline.validators import validate_outline

        run = await self._load(run_id)
        if run.status == RUN_RUNNING:
            raise InvalidStateError("运行进行中不能编辑大纲")
        validated = validate_outline(
            outline,
            run.target_words,
            article_type=str((run.config_snapshot or {}).get("article_type") or ""),
        )
        async with self._factory() as session:
            row = await session.get(GenerationRun, run_id)
            if row is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            outputs = dict(row.stage_outputs or {})
            outputs["outline"] = validated
            # 丢弃 outline 之后的阶段产物（含未完成的章节草稿）
            index = STAGE_SEQUENCE.index("outline")
            keep = set(STAGE_SEQUENCE[: index + 1])
            outputs = {
                key: value
                for key, value in outputs.items()
                if key in keep or key == "_warnings"
            }
            row.stage_outputs = outputs
            row.config_snapshot = await self._refresh_brand_snapshot(
                dict(row.config_snapshot or {}),
                mode=row.mode,
                platform=str((row.config_snapshot or {}).get("platform") or ""),
                article_type=str((row.config_snapshot or {}).get("article_type") or ""),
                article_id=row.article_id,
            )
            next_extra = {k: v for k, v in dict(row.extra or {}).items() if k != "regen_section"}
            next_extra["start_stage"] = "writing"
            row.extra = next_extra
            row.status = RUN_PENDING
            row.error_message = None
            row.updated_at = utcnow()
            await session.commit()
        return await self.get_run(run_id)

    async def regenerate_section(self, run_id: str, section_id: str) -> dict:
        """单独重新生成某章节：从 writing 阶段恢复并只重写该章（第五节）。"""
        run = await self._load(run_id)
        if run.status == RUN_RUNNING:
            raise InvalidStateError("运行进行中不能重生成章节")
        writing = (run.stage_outputs or {}).get("writing") or {}
        section_ids = [s.get("section_id") for s in writing.get("sections", [])]
        if section_id not in section_ids:
            raise ValidationError(f"章节不存在: {section_id}")
        async with self._factory() as session:
            row = await session.get(GenerationRun, run_id)
            if row is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            snapshot = dict(row.config_snapshot or {})
            row.config_snapshot = await self._refresh_brand_snapshot(
                snapshot,
                mode=row.mode,
                platform=str(snapshot.get("platform") or ""),
                article_type=str(snapshot.get("article_type") or ""),
                article_id=row.article_id,
            )
            row.extra = {**dict(row.extra or {}),
                         "start_stage": "writing", "regen_section": section_id}
            row.status = RUN_PENDING
            row.error_message = None
            row.updated_at = utcnow()
            await session.commit()
        # 单章重生成同样写回文章，需先确认仍持有该文章的提交租约
        await self._renew_lease(run_id, run.article_id)
        task = await self._tasks.create(
            TASK_TYPE_PIPELINE, {"run_id": run_id}, timeout_seconds=1800, max_attempts=3
        )
        await self._bind_task(run_id, task.id)
        return {"run": await self.get_run(run_id), "task_id": task.id}

    async def select_title(self, run_id: str, title: str) -> dict:
        """用户选择标题：写回 run + 同步文章标题（第六节：支持用户选择标题）。"""
        title = (title or "").strip()
        if not title:
            raise ValidationError("标题不能为空")
        async with self._factory() as session:
            row = await session.get(GenerationRun, run_id)
            if row is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            row.selected_title = title[:255]
            row.updated_at = utcnow()
            article_id = row.article_id if row.status == RUN_SUCCESS else None
            await session.commit()
        if article_id:
            from mediaflow.services.article_service import ArticleService

            await ArticleService(self._factory).update(article_id, title=title)
        return await self.get_run(run_id)

    async def regenerate_titles(self, run_id: str, *, instruction: str = "") -> dict:
        """仅重新生成标题候选，不重跑写作/去 AI 味，绝不覆盖用户已编辑的正文。"""
        from mediaflow.ai.base import GenerateRequest
        from mediaflow.ai.factory import build_provider
        from mediaflow.pipeline.validators import load_json_from_llm

        run = await self._load(run_id)
        if run.status == RUN_RUNNING:
            raise InvalidStateError("运行正在进行中，请等待当前阶段完成")

        outputs = dict(run.stage_outputs or {})
        understanding = dict(outputs.get("understand") or {})
        angle = dict(outputs.get("angle_selection") or {})
        snap = dict(run.config_snapshot or {})
        style_rules = str(snap.get("style_rules") or "")

        summary = str(understanding.get("summary") or "")
        if not summary and run.article_id:
            from mediaflow.services.article_service import ArticleService

            article = await ArticleService(self._factory).get(run.article_id)
            summary = (article.content or article.title or "")[:1000]

        user_req = (instruction or run.instruction or "").strip() or "无特殊要求"
        from mediaflow.branding.style_profile import render_style_guidance
        from mediaflow.branding.writing_context import WritingContext
        from mediaflow.pipeline.article_types import (
            normalize_article_type,
            render_article_type_guidance,
            review_checklist_for,
        )
        from mediaflow.pipeline.author_style_context import build_author_style_text
        from mediaflow.pipeline.context import GenerationContext

        title_article_type = normalize_article_type(str(snap.get("article_type") or ""))
        title_style_guidance = render_style_guidance(
            snap.get("effective_style") if isinstance(snap.get("effective_style"), dict) else {}
        )
        title_mode = str(snap.get("mode") or "creative")
        title_ctx = GenerationContext(
            run_id=run_id,
            mode=title_mode,
            instruction=str(snap.get("instruction") or ""),
            style_rules=style_rules,
            style_context=str(snap.get("style_context") or ""),
            style_stable_habits=list(snap.get("style_stable_habits") or []),
            style_recent_profiles=list(snap.get("style_recent_profiles") or []),
            writing_context=WritingContext.from_dict(snap.get("writing_context")),
            author_brand=dict(snap.get("author_brand_snapshot") or {}),
            platform=str(snap.get("platform") or "generic"),
            article_type=title_article_type,
            effective_style=(
                snap.get("effective_style") if isinstance(snap.get("effective_style"), dict) else {}
            ),
        )
        prompt, version = await self._prompts.render(
            "titles",
            {
                "title_count": 6,
                "summary": summary or "技术与内容创作",
                "angle": str(angle.get("angle") or "深度解读"),
                "key_data": understanding.get("key_data") or [],
                "user_requirements": user_req,
                "article_type": title_article_type,
                "article_type_guidance": render_article_type_guidance(title_article_type)
                if title_article_type
                else "",
                "author_style_guidance": title_style_guidance,
                "author_style_context": build_author_style_text(title_ctx),
                "review_checklist": "\n".join(
                    f"- {item}" for item in review_checklist_for(title_article_type)
                ),
            },
            style_rules=style_rules,
        )

        # AI 调用期间不持有数据库会话
        from mediaflow.pipeline.cost import compute_cost
        from mediaflow.pipeline.recorder import StageRecorder

        settings_service = SettingsService(self._factory)
        ai_cfg = await settings_service.get(SETTING_AI)
        pricing = await settings_service.get(SETTING_PRICING)
        provider = build_provider(ai_cfg)
        recorder = StageRecorder(self._factory)
        attempt = await recorder.next_stage_attempt(run_id, "title_generation")
        provenance = await self._prompts.provenance("titles")
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
        prompt_meta = {
            **provenance,
            "template_key": "titles",
            "template_version": version,
            "prompt_hash": prompt_hash,
            "rendered_prompt_hash": prompt_hash,
            "rendered_chars": len(prompt),
            "model": getattr(provider, "model", "") or "",
            "provider": getattr(provider, "name", "") or "",
        }
        stage_run_id = await recorder.start_stage(
            run_id,
            "title_generation",
            attempt=attempt,
            call_index=1,
            item_key="titles",
            template_key="titles",
            template_version=version,
            model=getattr(provider, "model", "") or "",
            provider_name=getattr(provider, "name", "") or "",
            rendered_prompt=prompt,
            prompt_hash=prompt_hash,
            prompt_content=prompt,
            prompt_meta=prompt_meta,
        )
        timeout = 0.0
        try:
            timeout = float(ai_cfg.get("timeout_seconds", 120) or 0)
        except (TypeError, ValueError):
            timeout = 0.0
        model_name = getattr(provider, "model", "") or ""
        provider_name = getattr(provider, "name", "") or ""
        import asyncio

        async def _refresh_run_usage() -> None:
            usage = await recorder.aggregate_usage(run_id)
            async with self._factory() as session:
                row = await session.get(GenerationRun, run_id)
                if row is None:
                    return
                row.total_input_tokens = usage["input_tokens"]
                row.total_output_tokens = usage["output_tokens"]
                row.estimated_cost = usage["estimated_cost"]
                row.currency = usage["currency"]
                row.total_duration_ms = usage["total_duration_ms"]
                row.retry_count = usage["retry_count"]
                row.updated_at = utcnow()
                await session.commit()

        try:
            request = GenerateRequest(prompt=prompt, max_tokens=2048, temperature=0.7)
            if timeout > 0:
                result = await asyncio.wait_for(provider.generate(request), timeout=timeout)
            else:
                result = await provider.generate(request)
        except asyncio.CancelledError:
            await recorder.finish_stage(
                stage_run_id,
                status="CANCELLED",
                error="任务被取消（AI 调用中断）",
                error_code="cancelled",
            )
            raise
        except TimeoutError as exc:
            message = f"AI 调用超时（超过 {timeout:g}s）" if timeout > 0 else "AI 调用超时"
            await recorder.finish_stage(
                stage_run_id,
                status="FAILED",
                error=f"重新生成标题失败：{message}",
                error_code="timeout",
            )
            await _refresh_run_usage()
            raise ValidationError(message) from exc
        except Exception as exc:  # noqa: BLE001
            await recorder.finish_stage(
                stage_run_id,
                status="FAILED",
                error=f"重新生成标题失败：{exc}",
                error_code="provider_error",
            )
            await _refresh_run_usage()
            raise
        inp = int(result.input_tokens or 0)
        outp = int(result.output_tokens or 0)
        cost, currency = compute_cost(pricing, provider_name, model_name, inp, outp)
        raw_text = result.text or ""
        if not raw_text.strip():
            error = ValidationError("AI 返回空内容（重新生成标题）")
            await recorder.finish_stage(
                stage_run_id,
                status="FAILED",
                error=str(error),
                error_code="empty_response",
                input_tokens=inp,
                output_tokens=outp,
                estimated_cost=cost,
                currency=currency,
                raw_output=raw_text,
            )
            await _refresh_run_usage()
            raise error
        try:
            data = load_json_from_llm(raw_text)
        except ValueError as exc:
            error = ValidationError(f"AI 返回非法 JSON：{exc}")
            await recorder.finish_stage(
                stage_run_id,
                status="FAILED",
                error=str(error),
                error_code="invalid_json",
                input_tokens=inp,
                output_tokens=outp,
                estimated_cost=cost,
                currency=currency,
                raw_output=raw_text,
            )
            await _refresh_run_usage()
            raise error from exc
        await recorder.finish_stage(
            stage_run_id,
            status="SUCCESS",
            input_tokens=inp,
            output_tokens=outp,
            estimated_cost=cost,
            currency=currency,
            raw_output=raw_text,
        )
        titles = []
        for item in (data.get("titles") or [])[:8]:
            if not isinstance(item, dict) or not str(item.get("title") or "").strip():
                continue
            titles.append(
                {
                    "title": str(item["title"]).strip(),
                    "type": str(item.get("type") or "tech_value"),
                    "formula": str(item.get("formula") or ""),
                    "explanation": str(item.get("explanation") or ""),
                    "score": float(item.get("score") or 7.0),
                }
            )
        if not titles:
            raise ValidationError("模型未返回有效标题候选")

        usage = await recorder.aggregate_usage(run_id)
        async with self._factory() as session:
            row = await session.get(GenerationRun, run_id)
            if row is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            next_outputs = dict(row.stage_outputs or {})
            next_outputs["title_generation"] = {
                "titles": titles,
                "skipped": False,
                "tokens": {"input": inp, "output": outp},
            }
            if "final_validation" in next_outputs and isinstance(
                next_outputs["final_validation"], dict
            ):
                next_outputs["final_validation"] = {
                    **next_outputs["final_validation"],
                    "title_candidates": titles,
                }
            row.stage_outputs = next_outputs
            pv = dict(row.prompt_versions or {})
            pv["title_generation"] = {"template": "titles", "version": version}
            row.prompt_versions = pv
            row.total_input_tokens = usage["input_tokens"]
            row.total_output_tokens = usage["output_tokens"]
            # 汇总口径与 aggregate_usage 保持一致：未配置价格/混合币种时清空估算费用
            row.estimated_cost = usage["estimated_cost"]
            row.currency = usage["currency"]
            row.total_duration_ms = usage["total_duration_ms"]
            row.retry_count = usage["retry_count"]
            row.updated_at = utcnow()
            await session.commit()

        return await self.get_run(run_id)

    # ---- 事实核查（Prompt 01：事实列表 / 重新核查 / 人工确认或标记推测） ----

    async def list_facts(self, run_id: str) -> dict:
        """返回运行的事实证据链（stage_outputs 为准，表中人工标记优先）。"""
        from sqlalchemy import select as _select

        from mediaflow.models.pipeline import FactEvidence

        run = await self._load(run_id)
        outputs = dict(run.stage_outputs or {})
        extraction = outputs.get("fact_extraction") or {}
        facts = [dict(f) for f in (extraction.get("facts") or []) if isinstance(f, dict)]
        async with self._factory() as session:
            rows = (
                await session.execute(
                    _select(FactEvidence).where(FactEvidence.run_id == run_id)
                )
            ).scalars().all()
        overrides = {row.fact_id: row.manual_override for row in rows if row.manual_override}
        for fact in facts:
            fid = str(fact.get("fact_id") or "")
            if fid in overrides and not fact.get("manual_override"):
                fact["manual_override"] = overrides[fid]
        final = outputs.get("final_validation") or {}
        coverage = final.get("fact_coverage") or {}
        review = outputs.get("quality_review") or {}
        claim_report = final.get("claim_report") or review.get("claim_report") or {}
        if not claim_report.get("claims") and review.get("claims"):
            claim_report = {**claim_report, "claims": review["claims"]}
        return {
            "run_id": run_id,
            "facts": facts,
            "summary": extraction.get("verification_summary") or _summarize_facts(facts),
            "coverage": coverage,
            "claims": final.get("claims") or claim_report.get("claims") or [],
            "claim_coverage": final.get("claim_coverage")
            or (final.get("checks") or {}).get("claim_coverage") or {},
            "unverified_claims": claim_report.get("unverified_claims") or [],
            "claim_conflicts": claim_report.get("conflicts") or [],
            "unsupported_claims": coverage.get("unsupported_claims") or [],
            "uncertain_claims": coverage.get("uncertain_claims") or [],
            "unverified_facts": coverage.get("unverified_facts") or [],
        }

    async def recheck_facts(self, run_id: str) -> dict:
        """重新执行确定性证据核查（保留 fact_id 与人工确认/推测标记）。"""
        from mediaflow.pipeline.fact_evidence import reverify_facts

        run = await self._load(run_id)
        outputs = dict(run.stage_outputs or {})
        extraction = dict(outputs.get("fact_extraction") or {})
        facts = [f for f in (extraction.get("facts") or []) if isinstance(f, dict)]
        if not facts:
            raise ValidationError("该运行尚未提取事实，无法重新核查")
        sources, manual_text, manual_title = await self._run_sources(run)
        verified = reverify_facts(
            facts, sources, material_text=manual_text, manual_title=manual_title
        )
        extraction["facts"] = verified
        extraction["verification_summary"] = _summarize_facts(verified)
        outputs["fact_extraction"] = extraction
        async with self._factory() as session:
            row = await session.get(GenerationRun, run_id)
            if row is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            row.stage_outputs = outputs
            row.updated_at = utcnow()
            await self._sync_fact_rows(session, run_id, verified)
            await session.commit()
        return await self.get_run(run_id)

    async def update_fact(
        self, run_id: str, fact_id: str, *, manual_override: str
    ) -> dict:
        """人工确认事实（confirmed）或标记为推测（speculation）；传空字符串撤销标记。"""
        from mediaflow.pipeline.fact_evidence import reverify_facts

        override = (manual_override or "").strip().lower()
        if override not in ("", "confirmed", "speculation"):
            raise ValidationError("manual_override 只能是 confirmed / speculation / 空字符串")
        run = await self._load(run_id)
        outputs = dict(run.stage_outputs or {})
        extraction = dict(outputs.get("fact_extraction") or {})
        facts = [dict(f) for f in (extraction.get("facts") or []) if isinstance(f, dict)]
        target = next((f for f in facts if str(f.get("fact_id") or "") == fact_id), None)
        if target is None:
            raise NotFoundError(f"事实不存在: {fact_id}")

        sources, manual_text, manual_title = await self._run_sources(run)
        # 先按确定性规则重新核验该条（清除旧的人工覆盖），再应用本次标记
        probe = dict(target)
        probe["manual_override"] = ""
        refreshed = reverify_facts(
            [probe], sources, material_text=manual_text, manual_title=manual_title
        )[0]
        refreshed["manual_override"] = override
        if override == "confirmed":
            refreshed["verification_status"] = "VERIFIED"
            refreshed["confidence"] = max(float(refreshed.get("confidence") or 0), 0.8)
            refreshed["verification_note"] = "人工确认属实"
        elif override == "speculation":
            refreshed["verification_status"] = "UNVERIFIED"
            refreshed["confidence"] = min(float(refreshed.get("confidence") or 0), 0.3)
            refreshed["verification_note"] = "人工标记为推测内容"

        facts = [refreshed if str(f.get("fact_id") or "") == fact_id else f for f in facts]
        extraction["facts"] = facts
        extraction["verification_summary"] = _summarize_facts(facts)
        outputs["fact_extraction"] = extraction
        async with self._factory() as session:
            row = await session.get(GenerationRun, run_id)
            if row is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            row.stage_outputs = outputs
            row.updated_at = utcnow()
            await self._sync_fact_rows(session, run_id, facts)
            await session.commit()
        return await self.get_run(run_id)

    async def _run_sources(self, run: GenerationRun) -> tuple[list[dict], str, str]:
        """装载运行关联的来源（含 analysis 报告）与手动素材，用于证据链核验。"""
        from mediaflow.models.article import Article
        from mediaflow.models.source import Source

        extra = dict(run.extra or {})
        sids = list(extra.get("source_ids") or [])
        if run.source_id and run.source_id not in sids:
            sids.insert(0, run.source_id)
        sources: list[dict] = []
        article_data: dict | None = None
        async with self._factory() as session:
            for sid in sids:
                src = await session.get(Source, str(sid))
                if src is None:
                    continue
                sources.append({
                    "id": src.id,
                    "url": src.url,
                    "content": src.content,
                    "markdown_content": src.markdown_content,
                    "title": src.title,
                    "author": src.author,
                    "source_type": src.source_type,
                    "metadata": src.metadata_json or {},
                    "analysis": src.analysis,
                })
            if not sources and run.article_id and not extra.get("manual_text"):
                article = await session.get(Article, run.article_id)
                if article is not None:
                    article_data = {"title": article.title, "content": article.content}
        if not sources and article_data:
            sources.append({
                "id": "",
                "url": "",
                "title": article_data["title"],
                "source_type": "article",
                "content": article_data["content"],
                "markdown_content": article_data["content"],
                "metadata": {},
                "analysis": None,
            })
        return (
            sources,
            str(extra.get("manual_text") or ""),
            str(extra.get("manual_title") or ""),
        )

    @staticmethod
    async def _sync_fact_rows(session: AsyncSession, run_id: str, facts: list[dict]) -> None:
        """在当前事务内同步 fact_evidences 表（按 run 全量替换）。"""
        from sqlalchemy import delete

        from mediaflow.models.pipeline import FactEvidence

        await session.execute(delete(FactEvidence).where(FactEvidence.run_id == run_id))
        for fact in facts:
            if not isinstance(fact, dict):
                continue
            fact_id = str(fact.get("fact_id") or "")
            if not fact_id:
                continue
            session.add(
                FactEvidence(
                    run_id=run_id,
                    fact_id=fact_id,
                    fact_text=str(fact.get("fact_text") or fact.get("fact") or ""),
                    fact_type=str(fact.get("fact_type") or "claim"),
                    source_id=str(fact.get("source_id") or ""),
                    source_url=str(fact.get("source_url") or ""),
                    source_title=str(fact.get("source_title") or ""),
                    source_location=str(fact.get("source_location") or ""),
                    source_excerpt=str(fact.get("source_excerpt") or ""),
                    source_file_path=str(fact.get("source_file_path") or ""),
                    source_line_start=fact.get("source_line_start"),
                    source_line_end=fact.get("source_line_end"),
                    evidence_type=str(fact.get("evidence_type") or "MANUAL_INPUT"),
                    commit_sha=str(fact.get("commit_sha") or ""),
                    confidence=float(fact.get("confidence") or 0.0),
                    verification_status=str(fact.get("verification_status") or "UNVERIFIED"),
                    verification_note=str(fact.get("verification_note") or ""),
                    supporting_sources=list(fact.get("supporting_sources") or []),
                    conflicts=list(fact.get("conflicts") or []),
                    manual_override=str(fact.get("manual_override") or ""),
                )
            )

    # ---- 内部 ----

    async def _load(self, run_id: str) -> GenerationRun:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            session.expunge(run)
            return run

    async def _bind_task(self, run_id: str, task_id: str) -> None:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is not None:
                run.task_id = task_id
                await session.commit()

    async def _set_lease_token(self, run_id: str, token: int) -> None:
        """把租约 fencing token 写入 run.extra，供 runner 落库时做提交权校验。"""
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is not None:
                extra = dict(run.extra or {})
                extra["generation_lease_token"] = int(token)
                run.extra = extra
                run.updated_at = utcnow()
                await session.commit()

    async def _renew_lease(self, run_id: str, article_id: str | None) -> None:
        """resume/regenerate_section 续租：文章已被其它活跃 run 接管时拒绝恢复。"""
        if not article_id:
            return
        token = await ArticleGenerationLeaseService(self._factory).acquire(article_id, run_id)
        if token is None:
            raise InvalidStateError(
                "该文章已被其它生成任务接管，当前运行无法恢复（请重新生产）",
                code="generation_in_progress",
            )
        await self._set_lease_token(run_id, token)

    async def _mark(self, run_id: str, status: str, *, error: str | None = None) -> None:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is not None:
                run.status = status
                run.error_message = error
                run.updated_at = utcnow()
                await session.commit()

    async def _ai_config(self) -> dict:
        from mediaflow.ai.config import resolve_provider_entry
        from mediaflow.ai.factory import build_provider

        settings = SettingsService(self._factory)
        config = await settings.get(SETTING_AI)
        entry = resolve_provider_entry(config)
        try:
            provider = build_provider(config)
            return {
                "provider_name": provider.name,
                "model": provider.model,
                "provider_id": str(entry.get("id") or ""),
                "provider_label": str(entry.get("name") or ""),
            }
        except Exception:  # noqa: BLE001
            return {
                "provider_name": "",
                "model": "",
                "provider_id": str(entry.get("id") or ""),
                "provider_label": str(entry.get("name") or ""),
            }


# ---- 任务 handler：runner 的 TaskWorker 适配层 ----

@task_handler(TASK_TYPE_PIPELINE)
async def pipeline_generate_handler(ctx: TaskContext) -> dict:
    from mediaflow.tasks.handlers.deps import get_services

    services = get_services()
    run_id = str(ctx.payload.get("run_id", ""))
    if not run_id:
        raise ValidationError("缺少 run_id")

    service = PipelineService(ctx.session_factory, task_service=services.task_service)
    # 把 TaskContext 的取消检查能力传给 PipelineRunner（含图片本地化阶段）
    runner = PipelineRunner(ctx.session_factory, check_cancel=ctx.check_cancel)

    async def progress(stage_key: str, message: str) -> None:
        await ctx.log(f"[{stage_key}] {message}")
        # 管线阶段耗时不可准确预估：只写当前步骤文字，不写虚假百分比 / ETA
        await ctx.set_progress_message(f"[{stage_key}] {message}")

    def check_cancel() -> None:
        ctx.check_cancel()

    status = await runner.execute(
        run_id, check_cancel=check_cancel, progress_hook=progress
    )
    run = await service.get_run(run_id)
    if status == RUN_SUCCESS:
        return {
            "run_id": run_id,
            "article_id": run.get("article_id"),
            "word_count": (run.get("stage_outputs", {}).get("final_validation") or {}).get("word_count"),
            "total_tokens": run.get("total_input_tokens", 0) + run.get("total_output_tokens", 0),
            "estimated_cost": run.get("estimated_cost"),
            "currency": run.get("currency", ""),
        }
    return {
        "run_id": run_id,
        "status": status,
        "error": run.get("error_message"),
        "retry_count": run.get("retry_count", 0),
    }
