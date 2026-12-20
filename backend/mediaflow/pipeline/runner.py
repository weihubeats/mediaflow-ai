"""PipelineRunner（第二节）：阶段编排、断点续跑、取消、恢复。

职责边界：
- 阶段实现见 stages.py；本模块只负责顺序、状态持久化、取消检查点、恢复语义；
- 长时间 AI 调用期间不持有数据库事务（全部短事务，见 recorder）；
- 失败时保留已成功阶段的输出，支持从失败阶段（或任意阶段）继续；
- 不重新抓取来源：素材一律从 Source 表读取（source_analysis 阶段）；
- Prompt 03：每次阶段尝试独立 StageRun（attempt/call_index）、失败分类、Token/费用/耗时
  从 StageRun 汇总；一次性的 start_stage/regen_section 载荷执行时消费，避免污染自然恢复。
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.factory import build_provider
from mediaflow.branding.writing_context import WritingContext
from mediaflow.models.pipeline import (
    RUN_CANCELLED,
    RUN_FAILED,
    RUN_SUCCESS,
    STAGE_CANCELLED,
    STAGE_FAILED,
    STAGE_SUCCESS,
    GenerationRun,
)
from mediaflow.pipeline.context import GenerationContext
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.recorder import StageRecorder
from mediaflow.pipeline.stages import (
    LOCAL_STAGE_KEYS,
    STAGE_FUNCTIONS,
    STAGE_SEQUENCE,
    PipelineCancelled,
    StageDeps,
)
from mediaflow.services.settings_service import (
    SETTING_AI,
    SETTING_PRICING,
    SettingsService,
)
from mediaflow.tasks.context import TaskCancelledError

logger = logging.getLogger(__name__)

WARNINGS_KEY = "_warnings"
WRITING_PARTIAL_KEY = "_writing_partial"


def _is_incomplete_stage_output(stage_key: str, output: object) -> bool:
    """阶段性进度缓存不是「阶段已完成」：恢复时该阶段必须重跑（可复用内部缓存）。"""
    if not isinstance(output, dict):
        return False
    if output.get("_incomplete") is True:
        return True
    # 兼容历史数据：fact_extraction 失败时写入的 `_layered` 缓存没有 facts/coverage
    return stage_key == "fact_extraction" and "_layered" in output and "facts" not in output


def _now_json(outputs: dict, warnings: list[str]) -> dict:
    return {**outputs, WARNINGS_KEY: warnings}


def _usage_kwargs(usage: dict) -> dict:
    return {
        "input_tokens": usage["input_tokens"],
        "output_tokens": usage["output_tokens"],
        "estimated_cost": usage["estimated_cost"],
        "currency": usage["currency"],
        "total_duration_ms": usage["total_duration_ms"],
        "retry_count": usage["retry_count"],
    }


class PipelineRunner:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        storage=None,  # StorageProvider；缺省时由 get_services() 解析，便于测试注入
        check_cancel=None,  # Callable[[], None]；由 TaskContext 注入（execute 可覆盖）
    ):
        self._factory = session_factory
        self._storage = storage
        self._check_cancel = check_cancel
        self._recorder = StageRecorder(session_factory)
        self._prompts = PromptManager(session_factory)
        self._settings = SettingsService(session_factory)

    # ---- 入口 ----

    async def execute(
        self,
        run_id: str,
        *,
        check_cancel=None,  # Callable[[], None]；由 TaskContext 注入
        progress_hook=None,  # (stage_key, message) -> None
    ) -> str:
        """执行/续跑一次生成，返回最终状态（SUCCESS/FAILED/CANCELLED）。"""
        cancel_check = check_cancel or self._check_cancel
        # 短事务 1：装载 run
        run = await self._load_run(run_id)
        if run is None:
            raise ValueError(f"生成运行不存在: {run_id}")
        if run.status == RUN_SUCCESS:
            # 幂等保护：若任务已完成但 Worker 崩溃在标记任务成功之前，恢复重跑时不得重复落文章/版本
            logger.info("生成运行已完成，跳过重复执行 run=%s", run_id)
            return RUN_SUCCESS

        # 消费一次性恢复载荷：start_stage 只在本次执行生效（失败后自然恢复从缺失阶段继续）
        raw_extra = dict(run.extra or {})
        raw_start = str(raw_extra.pop("start_stage", "") or "")
        if "start_stage" in (run.extra or {}):
            await self._recorder.clear_extra(run_id, ["start_stage"])
        run.extra = raw_extra

        # 素材装载（含来源图片本地化）同样受取消控制：取消发生在图片下载阶段时
        # 必须把 run 标记为 CANCELLED，不能把 TaskCancelledError 漏成普通失败。
        try:
            ctx = await self._build_context(
                run, check_cancel=cancel_check, progress_hook=progress_hook
            )
            # 文章级提交保护：读取本 run 的租约 fencing token，并在生成开始前记录文章
            # 版本基线。基线在每次 execute 开始时读取，因此 resume/单章重跑不会把上一轮
            # 自己提交的版本误判为冲突；而生成期间的人工编辑/其他 run 提交会被检出。
            ctx.lease_token = raw_extra.get("generation_lease_token")
            if ctx.article_id:
                from mediaflow.models.article import Article

                async with self._factory() as baseline_session:
                    baseline_article = await baseline_session.get(Article, ctx.article_id)
                    ctx.article_baseline_version = (
                        int(baseline_article.current_version_no)
                        if baseline_article is not None
                        else None
                    )
                    ctx.article_baseline_updated_at = (
                        baseline_article.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ")
                        if baseline_article is not None and baseline_article.updated_at is not None
                        else None
                    )
        except TaskCancelledError:
            await self._cancel_run(run_id, None, reason="任务取消")
            return RUN_CANCELLED
        except PipelineCancelled:
            await self._cancel_run(run_id, None, reason="阶段间取消")
            return RUN_CANCELLED
        except asyncio.CancelledError:
            await self._cancel_run(run_id, None, reason="任务硬中断")
            raise
        provider = await self._build_provider(ctx)
        # 以实际 Provider/模型为准（配置快照仅用于按同一模型重建）
        ctx.provider_name = getattr(provider, "name", "") or ctx.provider_name
        ctx.model = getattr(provider, "model", "") or ctx.model

        ai_cfg = await self._settings.get(SETTING_AI)
        pricing = await self._settings.get(SETTING_PRICING)
        call_timeout = ai_cfg.get("timeout_seconds", 120)

        # 上次进程崩溃/硬中断遗留的 RUNNING 阶段行：先收尾为 FAILED（本次重试会记录新 attempt）
        await self._recorder.fail_running_stages(
            run_id,
            error="上次执行中断（服务重启或进程异常退出），本阶段将重试",
            error_code="interrupted",
        )

        start_stage = raw_start if raw_start in STAGE_SEQUENCE else ""
        first_stage = start_stage or STAGE_SEQUENCE[0]
        # 显式指定起始阶段（用户重生成/单章重写）：从该阶段起强制重跑；
        # 自然恢复（中断恢复）：跳过已有输出的阶段
        resume_explicit = bool(start_stage)
        await self._recorder.start_run(run_id, first_stage)

        async def _combined_progress(stage_key: str, message: str) -> None:
            if progress_hook is not None:
                await progress_hook(stage_key, message)
            await self._recorder.set_progress(run_id, stage_key, message)

        deps = StageDeps(
            provider=provider,
            prompts=self._prompts,
            recorder=self._recorder,
            run_id=run_id,
            progress=_combined_progress,
            check_cancel=cancel_check,
            model=ctx.model,
            provider_name=ctx.provider_name,
            pricing=pricing,
            call_timeout_seconds=call_timeout,
        )

        from_index = STAGE_SEQUENCE.index(first_stage)
        # 单章重生成标记在 writing 成功后会被消费，提前捕获供标题阶段判断
        regen_section = str(ctx.extra.get("regen_section") or "")

        try:
            for index, stage_key in enumerate(STAGE_SEQUENCE):
                if index < from_index:
                    continue
                deps.check_cancel()

                # 断点续跑：自然恢复时跳过已成功的阶段（输出已在 ctx.outputs）
                if (
                    not resume_explicit
                    and stage_key in ctx.outputs
                    and not _is_incomplete_stage_output(stage_key, ctx.outputs.get(stage_key))
                ):
                    continue
                # 单章重生成只改正文：标题候选不依赖正文，复用已有候选，避免无谓模型调用
                if (
                    stage_key == "title_generation"
                    and regen_section
                    and "title_generation" in ctx.outputs
                ):
                    continue

                stage_fn = STAGE_FUNCTIONS.get(stage_key)
                if stage_fn is None:
                    raise ValueError(f"未知阶段: {stage_key}")

                await deps.prepare_stage(stage_key, ctx)
                # 本地确定性阶段同样记录 StageRun（耗时/重试/失败可观测，不计 Token/费用）
                local_stage_run_id: str | None = None
                if stage_key in LOCAL_STAGE_KEYS:
                    local_stage_run_id = await deps.begin_local_stage(stage_key)
                try:
                    output = await stage_fn(ctx, deps)
                except PipelineCancelled:
                    raise
                except TaskCancelledError:
                    raise
                except Exception as exc:
                    # 阶段失败：保留已成功阶段，run 标 FAILED（可从失败阶段继续）
                    error_text = f"阶段 {stage_key} 失败：{exc}"
                    if local_stage_run_id:
                        await deps.end_ai(
                            local_stage_run_id,
                            status=STAGE_FAILED,
                            error=error_text,
                            error_code="stage_error",
                        )
                    await self._recorder.fail_attempt_without_output(
                        run_id,
                        stage_key,
                        deps.current_attempt,
                        error=error_text,
                        error_code="stage_error",
                    )
                    usage = await self._recorder.aggregate_usage(run_id)
                    await self._recorder.finish_run(
                        run_id,
                        status=RUN_FAILED,
                        error=error_text,
                        outputs=_now_json(ctx.outputs, ctx.warnings),
                        completed=self._completed(ctx),
                        model=ctx.model,
                        provider_name=ctx.provider_name,
                        **_usage_kwargs(usage),
                    )
                    logger.warning("阶段 %s 失败（run=%s）：%s", stage_key, run_id, exc)
                    return RUN_FAILED

                if local_stage_run_id:
                    await deps.end_ai(
                        local_stage_run_id,
                        status=STAGE_SUCCESS,
                        output={"local": True},
                    )

                # 短事务 2：保存阶段输出 + 汇总 Token/费用/耗时/重试 + 聚合 Prompt 版本
                ctx.set_output(stage_key, output)
                if stage_key == "writing":
                    ctx.outputs.pop(WRITING_PARTIAL_KEY, None)
                    if regen_section:
                        ctx.extra.pop("regen_section", None)
                        await self._recorder.clear_extra(run_id, ["regen_section"])
                if stage_key == "fact_extraction":
                    await self._sync_fact_evidences(run_id, output.get("facts") or [])
                if stage_key == "article_type_selection":
                    # 类型结论回写快照：恢复/重生成/落库都以最终确定的类型为准
                    if ctx.article_type_source in ("auto", "default"):
                        # auto 运行时初始快照可能按素材预填了别的类型（例如 GitHub 预填
                        # deep_analysis）；最终类型确定后必须按最终类型重新解析作者品牌
                        # 与结构化风格，否则类型级作者配置/风格基线会注入错层。
                        await self._refresh_author_context_for_type(ctx)
                    await self._recorder.update_config_snapshot(
                        run_id,
                        {
                            "article_type": ctx.article_type,
                            "article_type_source": ctx.article_type_source,
                            "article_type_profile": ctx.article_type_profile,
                            "article_type_plan": ctx.article_type_plan,
                            "narrative_type": ctx.narrative_type,
                            "effective_style": ctx.effective_style,
                            "author_brand_snapshot": dict(ctx.author_brand or {}),
                            "writing_context": (
                                ctx.writing_context.to_dict() if ctx.writing_context else {}
                            ),
                            "target_words": ctx.target_words,
                            "target_words_explicit": ctx.target_words_explicit,
                        },
                    )
                prompt_versions = await self._collect_versions(run_id)
                usage = await self._recorder.aggregate_usage(run_id)
                await self._recorder.finish_run(
                    run_id,
                    status="RUNNING",
                    outputs=_now_json(ctx.outputs, ctx.warnings),
                    completed=self._completed(ctx),
                    model=ctx.model,
                    provider_name=ctx.provider_name,
                    prompt_versions=prompt_versions,
                    **_usage_kwargs(usage),
                )

            # ---- 全部阶段完成：原子落地文章（短事务 3） ----
            try:
                article_id = await self._persist_article(ctx)
            except Exception as exc:  # noqa: BLE001 落库失败可重试，不重复创建文章/版本
                error_text = f"文章落库失败：{exc}"
                usage = await self._recorder.aggregate_usage(run_id)
                await self._recorder.finish_run(
                    run_id,
                    status=RUN_FAILED,
                    error=error_text,
                    outputs=_now_json(ctx.outputs, ctx.warnings),
                    completed=self._completed(ctx),
                    model=ctx.model,
                    provider_name=ctx.provider_name,
                    **_usage_kwargs(usage),
                )
                logger.warning("文章落库失败（run=%s）：%s", run_id, exc)
                return RUN_FAILED

            final = ctx.output("final_validation")
            usage = await self._recorder.aggregate_usage(run_id)
            await self._recorder.finish_run(
                run_id,
                status=RUN_SUCCESS,
                outputs=_now_json(ctx.outputs, ctx.warnings),
                completed=self._completed(ctx),
                model=ctx.model,
                provider_name=ctx.provider_name,
                article_id=article_id,
                **_usage_kwargs(usage),
            )
            logger.info(
                "生成完成 run=%s article=%s（%d 字，tokens %d/%d）",
                run_id,
                article_id,
                final.get("word_count", 0),
                usage["input_tokens"],
                usage["output_tokens"],
            )
            return RUN_SUCCESS

        except PipelineCancelled:
            await self._cancel_run(run_id, ctx, reason="阶段间取消")
            return RUN_CANCELLED
        except TaskCancelledError:
            # 协作式取消（TaskContext.check_cancel）——同样保留进度
            await self._cancel_run(run_id, ctx, reason="任务取消")
            return RUN_CANCELLED
        except asyncio.CancelledError:
            # Worker 硬中断：标记 CANCELLED 后继续传播，让 TaskWorker 正常收尾
            await self._cancel_run(run_id, ctx, reason="任务硬中断")
            raise

    # ---- 内部 ----

    async def _load_run(self, run_id: str) -> GenerationRun | None:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is not None:
                session.expunge(run)
            return run

    @staticmethod
    def _referer_for_ref(
        ref: dict,
        referer_by_source: dict[str, str],
        default_referer: str,
    ) -> str:
        """按图片自身所属页面推导 Referer，不同来源之间不混用。

        优先级：图片记录的 source_path（页面 URL）→ 所属来源的 URL → 默认 Referer
        （手动素材 manual_referer / 主来源 URL）。
        """
        source_path = str(ref.get("source_path") or "").strip()
        if source_path.startswith(("http://", "https://")):
            return source_path
        source_id = str(ref.get("source_id") or "").strip()
        if source_id and source_id in referer_by_source:
            return referer_by_source[source_id]
        return default_referer

    @staticmethod
    def _localized_ref(
        ref: dict,
        local_url: str,
        original_url: str,
        image_meta: dict | None = None,
    ) -> dict:
        """本地化引用：保留原图结构，同时附带分类所需的图片元数据。"""
        new_ref = dict(ref)
        new_ref["url"] = local_url
        new_ref["source_url"] = original_url
        new_ref["local_asset_url"] = local_url
        for field in ("width", "height", "mime_type"):
            value = (image_meta or {}).get(field)
            if value is not None:
                new_ref[field] = value
        return new_ref

    async def _localize_source_images(
        self,
        refs: list[dict],
        *,
        source_row: dict | None = None,
        referer: str = "",
        source_referers: dict[str, str] | None = None,
        check_cancel=None,
        progress=None,  # async (message: str, stats: dict) -> None
        budget=None,
    ) -> tuple[list[dict], list[str], dict]:
        """把来源原图下载为本地 Asset 并替换 url 为 /files/...。

        约束：
        - 已是 /files/... 的直接保留（幂等，断点续跑不重复下载）；
        - 已下载过的原图（Asset.url 命中）直接复用本地路径；同一批次相同 URL 只下载一次；
        - URL 归一化去重；不同来源按各自页面推导 Referer，不混用；
        - 取消（TaskCancelledError / asyncio.CancelledError）原样传播，不吞成普通失败警告，
          取消后不再开始下一张图片，且清理未落库的文件；
        - 受资源预算约束（数量/单图字节/总字节/总耗时/并发）：预算耗尽时保留已成功图片、
          跳过剩余图片并记录具体原因，文章继续生成，绝不把原始 http URL 写回正文；
        - 网络下载不持有 DB 事务，落库走短事务（见 persist_asset）。
        """
        import asyncio
        import time

        from sqlalchemy import select

        from mediaflow.models.asset import Asset
        from mediaflow.pipeline.image_budget import (
            budget_to_dict,
            human_bytes,
            sanitize_image_budget,
        )
        from mediaflow.pipeline.images import normalize_image_url
        from mediaflow.services.asset_service import (
            ImageTooLargeError,
            discard_saved_image,
            download_and_save_image,
            persist_asset,
        )
        from mediaflow.tasks.context import TaskCancelledError
        from mediaflow.tasks.handlers.deps import get_services

        # 运行时再次收敛：旧运行快照 / 手工构造的预算对象也不能越过硬上限，
        # 单图、总量、数量、并发、耗时限制在下载阶段一律以这里的结果为依据。
        budget = sanitize_image_budget(budget)
        warnings: list[str] = []
        skip_reasons: list[dict] = []
        stats: dict = {
            "discovered": len(refs or []),
            "unique": 0,
            "downloaded": 0,
            "reused": 0,
            "failed": 0,
            "skipped": 0,
            "bytes_downloaded": 0,
            "processed": 0,
            "total": 0,
            "progress_percent": 0.0,
            "skip_reasons": skip_reasons,
            "warnings": warnings,
            "budget": budget_to_dict(budget),
        }
        if not refs:
            return [], warnings, stats
        if check_cancel:
            check_cancel()

        storage = self._storage or get_services().storage
        source_id = str((source_row or {}).get("id") or "") or None
        source_url = str((source_row or {}).get("url") or "")
        default_referer = referer or source_url
        referer_by_source = {
            str(k): str(v) for k, v in (source_referers or {}).items() if k and v
        }

        def _skip(code: str, url: str, detail: str) -> None:
            stats["skipped"] += 1
            skip_reasons.append({"reason": code, "url": url, "detail": detail})
            warnings.append(detail)

        def _progress_message() -> str:
            total = stats["total"]
            percent = stats["progress_percent"]
            return (
                f"图片本地化 {stats['processed']}/{total}（{percent:.0f}%）："
                f"已发现 {stats['discovered']}，已下载 {stats['downloaded']}，"
                f"复用 {stats['reused']}，失败 {stats['failed']}，跳过 {stats['skipped']}，"
                f"已下载 {human_bytes(stats['bytes_downloaded'])}"
            )

        async def _emit_progress() -> None:
            if progress is not None:
                await progress(_progress_message(), stats)

        # 1) 归一化 + 去重；/files/... 已本地化直接保留
        localized_by_index: dict[int, dict] = {}
        pending: list[dict] = []
        seen: set[str] = set()
        for index, ref in enumerate(refs):
            if not isinstance(ref, dict):
                continue
            url = str(ref.get("url") or "").strip()
            if url.startswith("/files/"):
                localized_by_index[index] = ref
                continue
            if not url.startswith(("http://", "https://")):
                _skip("invalid", url, f"跳过非法图片地址：{url[:120]}")
                continue
            normalized = normalize_image_url(url)
            if normalized in seen:
                _skip("duplicate", url, f"图片跳过（重复 URL，已去重）：{url[:120]}")
                continue
            seen.add(normalized)
            original = str(ref.get("source_url") or url).strip()
            pending.append({
                "index": index,
                "ref": ref,
                "url": url,
                "original": original,
                "normalized": normalized,
                "original_norm": normalize_image_url(original),
                "referer": self._referer_for_ref(ref, referer_by_source, default_referer),
            })
        stats["unique"] = len(pending)

        # 2) 一次性查出已下载过的 Asset（按归一化 URL 复用，不再重复下载）
        #    同时带出尺寸/MIME：图片语义分类需要宽高比识别 HERO，也供前端展示
        existing: dict[str, dict] = {}
        raw_urls: set[str] = set()
        for item in pending:
            raw_urls.update({item["url"], item["original"], item["normalized"], item["original_norm"]})
        if raw_urls:
            async with self._factory() as session:
                rows = (
                    await session.execute(select(Asset).where(Asset.url.in_(raw_urls)))
                ).scalars().all()
                for asset in rows:
                    if asset.relative_path:
                        existing[normalize_image_url(asset.url)] = {
                            "url": f"/files/{asset.relative_path}",
                            "width": asset.width,
                            "height": asset.height,
                            "mime_type": asset.mime,
                        }

        results: dict[int, dict] = dict(localized_by_index)
        to_download: list[dict] = []
        for item in pending:
            hit = existing.get(item["normalized"]) or existing.get(item["original_norm"])
            if hit:
                stats["reused"] += 1
                results[item["index"]] = self._localized_ref(
                    item["ref"], hit["url"], item["original"], hit
                )
            else:
                to_download.append(item)

        # 3) 预算与并发处理待下载图片
        started_at = time.monotonic()
        deadline = started_at + budget.max_duration_seconds
        downloads_started = 0
        bytes_downloaded = 0
        cursor = 0
        processed = stats["reused"]
        stats["total"] = len(pending)
        stats["processed"] = processed
        stats["progress_percent"] = (
            round(processed / stats["total"] * 100, 1) if stats["total"] else 100.0
        )
        if check_cancel:
            check_cancel()
        await _emit_progress()

        async def _process_one(item: dict) -> None:
            nonlocal downloads_started, bytes_downloaded, processed
            url = item["url"]
            saved = None
            persisted = False
            reserved_bytes = 0
            cancelled = False
            try:
                if check_cancel:
                    check_cancel()
                if downloads_started >= budget.max_images:
                    _skip(
                        "max_images",
                        url,
                        f"图片跳过（超出单次图片数量预算 {budget.max_images} 张）：{url[:120]}",
                    )
                elif time.monotonic() >= deadline:
                    _skip(
                        "duration",
                        url,
                        f"图片跳过（超出图片本地化耗时预算 {budget.max_duration_seconds:g}s）：{url[:120]}",
                    )
                elif bytes_downloaded >= budget.max_total_bytes:
                    _skip(
                        "total_bytes",
                        url,
                        f"图片跳过（超出图片总下载字节预算 {human_bytes(budget.max_total_bytes)}）：{url[:120]}",
                    )
                else:
                    remaining_total = max(0, budget.max_total_bytes - bytes_downloaded)
                    effective_max = min(budget.max_bytes_per_image, remaining_total)
                    remaining_duration = max(0.05, deadline - time.monotonic())
                    downloads_started += 1
                    try:
                        saved = await asyncio.wait_for(
                            download_and_save_image(
                                url,
                                storage=storage,
                                referer=item["referer"] or None,
                                max_bytes=effective_max,
                                timeout_seconds=remaining_duration,
                                check_cancel=check_cancel,
                            ),
                            timeout=remaining_duration,
                        )
                        # 下载完成后、落库前检查取消
                        if check_cancel:
                            check_cancel()
                        size = len(saved.image.data)
                        if bytes_downloaded + size > budget.max_total_bytes:
                            _skip(
                                "total_bytes",
                                url,
                                "图片跳过（超出图片总下载字节预算 "
                                f"{human_bytes(budget.max_total_bytes)}）：{url[:120]}",
                            )
                        elif time.monotonic() > deadline:
                            _skip(
                                "duration",
                                url,
                                "图片跳过（超出图片本地化耗时预算 "
                                f"{budget.max_duration_seconds:g}s）：{url[:120]}",
                            )
                        else:
                            # 先预占字节预算（同步区），避免并发下载同时通过检查后超总量
                            bytes_downloaded += size
                            reserved_bytes = size
                            stats["bytes_downloaded"] = bytes_downloaded
                            if check_cancel:
                                check_cancel()
                            await persist_asset(
                                saved,
                                self._factory,
                                source_id=source_id,
                                check_cancel=check_cancel,
                            )
                            persisted = True
                            stats["downloaded"] += 1
                            image_meta = {
                                "url": saved.file_url,
                                "width": saved.image.width,
                                "height": saved.image.height,
                                "mime_type": saved.image.mime,
                            }
                            existing[item["normalized"]] = image_meta
                            results[item["index"]] = self._localized_ref(
                                item["ref"], saved.file_url, item["original"], image_meta
                            )
                    except (TaskCancelledError, asyncio.CancelledError):
                        raise
                    except TimeoutError:
                        _skip(
                            "duration",
                            url,
                            "图片跳过（超出图片本地化耗时预算 "
                            f"{budget.max_duration_seconds:g}s）：{url[:120]}",
                        )
                    except ImageTooLargeError:
                        if effective_max < budget.max_bytes_per_image:
                            _skip(
                                "total_bytes",
                                url,
                                "图片跳过（超出图片总下载字节预算 "
                                f"{human_bytes(budget.max_total_bytes)}）：{url[:120]}",
                            )
                        else:
                            _skip(
                                "per_image_bytes",
                                url,
                                "图片跳过（超出单图大小预算 "
                                f"{human_bytes(budget.max_bytes_per_image)}）：{url[:120]}",
                            )
                    except Exception as exc:  # noqa: BLE001 - 单图失败不阻断整篇
                        if time.monotonic() > deadline:
                            _skip(
                                "duration",
                                url,
                                "图片跳过（超出图片本地化耗时预算 "
                                f"{budget.max_duration_seconds:g}s）：{url[:120]}",
                            )
                        else:
                            stats["failed"] += 1
                            warnings.append(f"图片本地化失败，已剔除：{url[:120]}（{exc}）")
            except (TaskCancelledError, asyncio.CancelledError):
                cancelled = True
                raise
            finally:
                if saved is not None and not persisted:
                    # 未落库（预算丢弃 / 取消 / 落库失败）：清理文件，避免留下未关联文件
                    await discard_saved_image(saved, storage)
                if reserved_bytes and not persisted:
                    bytes_downloaded -= reserved_bytes
                    stats["bytes_downloaded"] = bytes_downloaded
                if not cancelled:
                    processed += 1
                    stats["processed"] = processed
                    stats["progress_percent"] = (
                        round(processed / stats["total"] * 100, 1)
                        if stats["total"]
                        else 100.0
                    )
            # 每张图片处理完成后检查取消：取消后不再开始下一张图片
            if check_cancel:
                check_cancel()
            await _emit_progress()

        async def _worker() -> None:
            nonlocal cursor
            while True:
                if check_cancel:
                    check_cancel()
                if cursor >= len(to_download):
                    return
                item = to_download[cursor]
                cursor += 1
                await _process_one(item)

        if to_download:
            worker_count = max(1, min(budget.max_concurrency, len(to_download)))
            workers = [asyncio.create_task(_worker()) for _ in range(worker_count)]
            try:
                await asyncio.gather(*workers)
            except BaseException:
                for worker in workers:
                    if not worker.done():
                        worker.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
                raise

        if check_cancel:
            check_cancel()
        localized = [results[index] for index in sorted(results)]
        return localized, warnings, stats

    async def _build_context(
        self,
        run: GenerationRun,
        *,
        check_cancel=None,
        progress_hook=None,
    ) -> GenerationContext:
        from mediaflow.pipeline.image_budget import resolve_image_budget
        from mediaflow.pipeline.images import normalize_image_url
        config = dict(run.config_snapshot or {})
        extra_dict = dict(run.extra or {})
        # 短事务 1b：装载素材（不重新抓取——第八节要求；支持多来源合并）
        source_data: dict = {}
        loaded_sources: list[dict] = []
        extra_sids = list(extra_dict.get("source_ids") or [])
        if run.source_id and run.source_id not in extra_sids:
            extra_sids.insert(0, run.source_id)

        if extra_sids:
            for sid in extra_sids:
                s = await self._load_source(str(sid))
                if s:
                    loaded_sources.append(s)
            if len(loaded_sources) == 1 and not extra_dict.get("manual_text"):
                source_data = loaded_sources[0]
            elif loaded_sources:
                primary = loaded_sources[0]
                parts: list[str] = []
                for idx, s in enumerate(loaded_sources, start=1):
                    hdr = f"## 素材来源 {idx}：{s.get('title') or '未命名来源'}"
                    body = str(s.get("content") or s.get("markdown_content") or "").strip()
                    parts.append(f"{hdr}\n\n{body}")
                if extra_dict.get("manual_text"):
                    m_title = str(extra_dict.get("manual_title") or "补充手动素材")
                    parts.append(f"## 补充手动素材：{m_title}\n\n{extra_dict['manual_text']}")
                merged_content = "\n\n---\n\n".join(parts)
                source_data = {
                    **primary,
                    "content": merged_content,
                    "markdown_content": merged_content,
                }
        elif run.article_id:
            article_data = await self._load_article(run.article_id)
            if article_data:
                source_data = {
                    "content": article_data["content"],
                    "markdown_content": article_data["content"],
                    "title": article_data["title"],
                    "source_type": "article",
                }
                loaded_sources.append({
                    "id": "",
                    "url": "",
                    "title": article_data["title"],
                    "source_type": "article",
                    "content": article_data["content"],
                    "markdown_content": article_data["content"],
                    "metadata": {},
                    "analysis": None,
                })

        ctx = GenerationContext(
            run_id=run.id,
            mode=run.mode,
            source_id=run.source_id,
            article_id=run.article_id,
            instruction=run.instruction,
            target_words=run.target_words,
            target_words_explicit=bool(config.get("target_words_explicit", True)),
            style_rules=str(config.get("style_rules") or ""),
            style_context=str(config.get("style_context") or ""),
            style_stable_habits=[
                dict(item) for item in (config.get("style_stable_habits") or [])
                if isinstance(item, dict)
            ],
            style_recent_profiles=[
                dict(item) for item in (config.get("style_recent_profiles") or [])
                if isinstance(item, dict)
            ],
            writing_context=WritingContext.from_dict(config.get("writing_context")),
            author_brand=dict(config.get("author_brand_snapshot") or {}),
            platform=str(config.get("platform") or "generic"),
            article_type=str(config.get("article_type") or ""),
            article_type_source=str(config.get("article_type_source") or ""),
            article_type_profile=dict(config.get("article_type_profile") or {}),
            article_type_plan=dict(config.get("article_type_plan") or {}),
            effective_style=dict(config.get("effective_style") or {}),
            narrative_type=str(config.get("narrative_type") or ""),
            provider_name=str(config.get("provider_name") or ""),
            provider_id=str(config.get("provider_id") or ""),
            model=str(config.get("model") or ""),
            extra=extra_dict,
        )
        budgets = config.get("budgets")
        if isinstance(budgets, dict):
            ctx.budgets.update(budgets)
        ctx.material["source_row"] = source_data
        # 证据链核验所需的完整来源列表（多来源时保留每个来源的独立元数据/分析报告）
        ctx.material["sources"] = loaded_sources
        # 图片准入偏好：来源级为默认，单篇 run 级逐字段覆盖（用户可在单篇文章恢复被排除图片）
        from mediaflow.pipeline.image_semantics import merge_image_preferences

        source_filter = (source_data.get("metadata") or {}).get("material_filter") or {}
        source_image_prefs = source_filter.get("image_preferences") if isinstance(source_filter, dict) else None
        run_prefs = config.get("image_preferences") or extra_dict.get("image_preferences")
        ctx.material["image_preferences"] = merge_image_preferences(source_image_prefs, run_prefs)
        # 来源原图清单：正文配图只允许使用这些图片（已下载 Asset 优先，原图兜底）
        source_images: list[dict] = []
        seen_image_urls: set[str] = set()
        referer_by_source: dict[str, str] = {}
        for loaded in loaded_sources:
            sid = str(loaded.get("id") or "").strip()
            page_url = str(loaded.get("url") or "").strip()
            if sid and page_url.startswith(("http://", "https://")):
                referer_by_source[sid] = page_url
            for ref in loaded.get("images") or []:
                if not isinstance(ref, dict):
                    continue
                url = str(ref.get("url") or "").strip()
                key = normalize_image_url(url)
                if url and key not in seen_image_urls:
                    seen_image_urls.add(key)
                    source_images.append(ref)
        manual_text = str(extra_dict.get("manual_text") or "")
        if manual_text:
            from mediaflow.pipeline.images import IMAGE_MD_RE, is_allowed_image_url

            for match in IMAGE_MD_RE.finditer(manual_text):
                url = match.group(2).strip()
                key = normalize_image_url(url)
                if is_allowed_image_url(url) and key not in seen_image_urls:
                    seen_image_urls.add(key)
                    source_images.append({
                        "url": url,
                        "source_url": url,
                        "alt": (match.group(1).strip() or "素材配图")[:80],
                        "source_path": "manual_text",
                        "source_id": "",
                        "source_title": str(extra_dict.get("manual_title") or "手动素材"),
                    })
        # 图片本地化：来源原图先下载到本地 Asset 再写入正文，避免直链触发源站防盗链。
        # 受取消控制与资源预算约束：失败/超预算的图片剔除（只告警、不把原始 http URL
        # 写进正文），不阻断整条管线。
        # 旧版本快照可能含非法字段：这里容错解析，下载阶段再 sanitize 保证硬上限。
        image_budget = resolve_image_budget(config.get("image_budget"), strict=False)

        async def _image_progress(message: str, _stats: dict) -> None:
            if progress_hook is not None:
                await progress_hook("source_analysis", message)

        source_images, image_warnings, image_stats = await self._localize_source_images(
            source_images,
            source_row=source_data,
            referer=str(extra_dict.get("manual_referer") or ""),
            source_referers=referer_by_source,
            check_cancel=check_cancel,
            progress=_image_progress if progress_hook is not None else None,
            budget=image_budget,
        )
        ctx.material["source_images"] = source_images
        ctx.material["source_images_localize_warnings"] = image_warnings
        ctx.material["image_localization"] = image_stats
        ctx.material["manual_title"] = str(extra_dict.get("manual_title") or "")
        # 手动粘贴素材：source_analysis 阶段直接从 material 读取
        if extra_dict.get("manual_text") and not extra_sids:
            ctx.material["manual_text"] = extra_dict["manual_text"]
            ctx.material["material_text"] = extra_dict["manual_text"]
            ctx.material["title"] = extra_dict.get("manual_title") or "手动素材"
            ctx.material["source_type"] = "manual"
        elif source_data:
            # 断点续跑/从中间阶段重跑会跳过 source_analysis，这里提前恢复素材上下文，
            # 避免 understand 等下游阶段拿到空素材
            material_text = str(source_data.get("content") or "")
            title = str(source_data.get("title") or "")
            source_type = str(source_data.get("source_type") or "manual")
            analysis = source_data.get("analysis")
            github_analysis = analysis if isinstance(analysis, dict) else None
            if not material_text and github_analysis:
                # 不在这里硬截断：各阶段按自身预算安全截断并明确告警
                material_text = json.dumps(github_analysis, ensure_ascii=False)
                title = title or str(github_analysis.get("project") or "GitHub 项目")
            ctx.material["material_text"] = material_text
            ctx.material["title"] = title
            ctx.material["source_type"] = source_type
            ctx.material["github_analysis"] = github_analysis
        outputs = dict(run.stage_outputs or {})
        ctx.warnings = [str(w) for w in outputs.pop(WARNINGS_KEY, [])]
        ctx.warnings.extend([str(w) for w in image_warnings])
        ctx.outputs = outputs
        return ctx

    async def _sync_fact_evidences(self, run_id: str, facts: list[dict]) -> None:
        """把事实证据链同步到 fact_evidences 表（短事务，按 run 全量替换并保留人工标记）。"""
        from sqlalchemy import delete, select

        from mediaflow.models.pipeline import FactEvidence

        async with self._factory() as session:
            existing = (
                await session.execute(
                    select(FactEvidence).where(FactEvidence.run_id == run_id)
                )
            ).scalars().all()
            overrides = {row.fact_id: row.manual_override for row in existing if row.manual_override}
            await session.execute(delete(FactEvidence).where(FactEvidence.run_id == run_id))
            for fact in facts:
                if not isinstance(fact, dict):
                    continue
                fact_id = str(fact.get("fact_id") or "")
                if not fact_id:
                    continue
                override = str(fact.get("manual_override") or overrides.get(fact_id) or "")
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
                        manual_override=override,
                    )
                )
            await session.commit()

    async def _load_article(self, article_id: str) -> dict | None:
        from mediaflow.models.article import Article

        async with self._factory() as session:
            article = await session.get(Article, article_id)
            if article is None:
                return None
            return {"content": article.content, "title": article.title}

    async def _load_source(self, source_id: str) -> dict | None:
        from sqlalchemy import select

        from mediaflow.models.asset import Asset
        from mediaflow.pipeline.images import build_image_refs
        from mediaflow.repositories.sources import SqlAlchemySourceRepository

        async with self._factory() as session:
            source = await SqlAlchemySourceRepository(session).get(source_id)
            if source is None:
                return None
            document = source.document if isinstance(source.document, dict) else {}
            assets = (
                await session.execute(select(Asset).where(Asset.source_id == source.id))
            ).scalars().all()
            image_refs = build_image_refs(
                list(document.get("images") or []),
                [
                    {"url": a.url, "relative_path": a.relative_path, "filename": a.filename}
                    for a in assets
                ],
                source_id=source.id,
                source_title=source.title or "",
            )
            return {
                "id": source.id,
                "url": source.url,
                "content": source.content,
                "markdown_content": source.markdown_content,
                "title": source.title,
                "author": source.author,
                "source_type": source.source_type,
                "metadata": source.metadata_json or {},
                "analysis": source.analysis,
                "document": document,
                "images": image_refs,
            }

    async def _refresh_author_context_for_type(self, ctx: GenerationContext) -> None:
        """按最终文章类型重新解析作者品牌、写作上下文与结构化风格（auto 类型）。"""
        if not ctx.article_type:
            return
        try:
            from mediaflow.branding.service import load_effective_brand
            from mediaflow.branding.style_inheritance import resolve_effective_style
            from mediaflow.branding.writing_context import build_writing_context

            effective_brand = await load_effective_brand(
                self._settings,
                platform=ctx.platform or None,
                article_type=ctx.article_type,
                article_id=ctx.article_id,
            )
            ctx.author_brand = dict(effective_brand)
            ctx.writing_context = build_writing_context(
                effective_brand,
                mode=ctx.mode,
                platform=ctx.platform or "generic",
                article_type=ctx.article_type,
                narrative_type=ctx.narrative_type,
            )
            ctx.effective_style = resolve_effective_style(
                effective_brand,
                article_type=ctx.article_type,
                platform=ctx.platform or None,
                article_id=ctx.article_id,
                mode=ctx.mode,
            )
        except Exception as exc:  # noqa: BLE001 作者上下文刷新失败不阻断生成
            logger.warning("按最终文章类型刷新作者上下文失败（run=%s）：%s", ctx.run_id, exc)

    async def _build_provider(self, ctx: GenerationContext):
        from mediaflow.ai.config import pin_provider_config, resolve_provider_entry

        if ctx.provider_name and ctx.model:
            # 配置快照里已有 Provider 信息：按快照固定供应商条目与模型，保证同一 run 不漂移
            ai_config = await self._settings.get(SETTING_AI)
            pinned = pin_provider_config(
                ai_config,
                provider_id=ctx.provider_id,
                kind=ctx.provider_name,
                model=ctx.model,
            )
            return build_provider(pinned)
        # 新运行：读当前 AI 设置（当前生效的供应商条目）并写入快照
        ai_config = await self._settings.get(SETTING_AI)
        entry = resolve_provider_entry(ai_config)
        provider = build_provider(ai_config)
        ctx.provider_name = provider.name
        ctx.model = provider.model
        ctx.provider_id = str(entry.get("id") or "")
        return provider

    async def _persist_article(self, ctx: GenerationContext) -> str:
        """生成完成：原子创建/更新关联文章并存版本（短事务 3，幂等不重复落库）。"""
        from mediaflow.services.article_service import ArticleService

        final = ctx.output("final_validation")
        service = ArticleService(self._factory)
        # 短事务读取运行快照中的来源/类型/平台用于内容资产关联（读取后关闭会话再落库）
        source_ids: list[str] = []
        article_type = ""
        publish_platform = ""
        async with self._factory() as session:
            row = await session.get(GenerationRun, ctx.run_id)
            if row is not None:
                snapshot = dict(row.config_snapshot or {})
                extra = dict(row.extra or {})
                article_type = str(snapshot.get("article_type") or "")
                platform = str(snapshot.get("platform") or "")
                publish_platform = "" if platform == "generic" else platform
                for sid in extra.get("source_ids") or []:
                    value = str(sid or "").strip()
                    if value and value not in source_ids:
                        source_ids.append(value)
                if row.source_id and str(row.source_id) not in source_ids:
                    source_ids.insert(0, str(row.source_id))
        if ctx.source_id and str(ctx.source_id) not in source_ids:
            source_ids.insert(0, str(ctx.source_id))

        # 作者品牌已由阶段流程确定性应用（assembly → deai → final_validation）。
        # 这里只读取运行快照，不再重复应用；仅在旧运行缺少品牌报告时兜底补齐。
        body = str(final.get("content") or "")
        if ctx.mode != "faithful" and not isinstance(final.get("brand"), dict):
            brand_config = dict(ctx.author_brand or {})
            if not brand_config and ctx.writing_context is not None:
                brand_config = dict(ctx.writing_context.author_brand or {})
            if brand_config:
                try:
                    from mediaflow.branding.service import apply_brand_to_content_detailed

                    report = apply_brand_to_content_detailed(
                        body,
                        brand_config,
                        article_title=str(final.get("title") or ""),
                        article_category=str(ctx.article_type or ctx.mode or ""),
                    )
                    body = report["content"]
                    for warning in report["warnings"]:
                        logger.warning("作者品牌应用跳过（run=%s）：%s", ctx.run_id, warning)
                except Exception as exc:  # noqa: BLE001 品牌应用失败不得阻断文章落库
                    logger.warning("作者品牌自动应用失败，沿用原文（run=%s）：%s", ctx.run_id, exc)

        # 品牌模板可能以句号收尾：落库前统一去掉文章最末尾的句读标点
        from mediaflow.pipeline.validators import strip_trailing_punctuation

        body = strip_trailing_punctuation(body)

        result = await service.persist_ai_result(
            article_id=ctx.article_id,
            title=str(final.get("title") or ""),
            content=body,
            note=f"管线生成（{ctx.mode}）",
            bind_run_id=ctx.run_id,
            source_ids=source_ids,
            article_type=article_type,
            publish_platform=publish_platform,
            creation_source="pipeline",
            # 提交权/fencing token + 版本基线：由 article_service 在同一事务内校验，
            # 过期 run 或人工编辑冲突会抛 InvalidStateError，本 run 落 FAILED 而不覆盖内容。
            expected_lease_token=ctx.lease_token,
            expected_version_no=ctx.article_baseline_version,
            expected_updated_at=ctx.article_baseline_updated_at,
        )
        return str(result["article_id"])

    async def _cancel_run(
        self, run_id: str, ctx: GenerationContext | None, *, reason: str
    ) -> None:
        # 租约立即失效：即使旧 worker 因竞态继续执行（如迟到的 finish_run(RUNNING)），
        # 也会因租约 run_id/fencing token 失配而无法提交文章版本。
        from mediaflow.services.generation_lease import ArticleGenerationLeaseService

        canceled_run = await self._load_run(run_id)
        if canceled_run is not None and canceled_run.article_id:
            await ArticleGenerationLeaseService(self._factory).invalidate(
                canceled_run.article_id, run_id
            )
        if ctx is not None:
            outputs = _now_json(ctx.outputs, ctx.warnings)
            completed = self._completed(ctx)
            model = ctx.model
            provider_name = ctx.provider_name
        else:
            # 取消发生在素材装载/图片本地化阶段（ctx 尚未构建）：保留 DB 中已有阶段输出
            run = await self._load_run(run_id)
            snapshot = dict(run.config_snapshot or {}) if run else {}
            raw_outputs = dict(run.stage_outputs or {}) if run else {}
            warnings = [str(w) for w in raw_outputs.pop(WARNINGS_KEY, [])]
            outputs = _now_json(raw_outputs, warnings)
            completed = [
                key
                for key in STAGE_SEQUENCE
                if key in raw_outputs
                and not _is_incomplete_stage_output(key, raw_outputs.get(key))
            ]
            model = str(snapshot.get("model") or "")
            provider_name = str(snapshot.get("provider_name") or "")
        await self._recorder.fail_running_stages(
            run_id,
            error=f"{reason}（AI 调用中断）",
            error_code="cancelled",
            status=STAGE_CANCELLED,
        )
        usage = await self._recorder.aggregate_usage(run_id)
        await self._recorder.finish_run(
            run_id,
            status=RUN_CANCELLED,
            error=f"{reason}（已完成阶段保留，可恢复）",
            outputs=outputs,
            completed=completed,
            model=model,
            provider_name=provider_name,
            **_usage_kwargs(usage),
        )
        logger.info("生成取消 run=%s：%s", run_id, reason)

    @staticmethod
    def _completed(ctx: GenerationContext) -> list[str]:
        return [
            key
            for key in STAGE_SEQUENCE
            if key in ctx.outputs
            and not _is_incomplete_stage_output(key, ctx.outputs.get(key))
        ]

    async def _collect_versions(self, run_id: str) -> dict[str, dict]:
        """聚合 run 内各成功阶段实际使用的模板版本（第八节）。"""
        stages = await self._recorder.stage_history(run_id)
        versions: dict[str, dict] = {}
        for stage in stages:
            if stage.status == STAGE_SUCCESS and stage.template_key:
                entry = {
                    "template": stage.template_key,
                    "version": stage.template_version,
                }
                prompt_hash = getattr(stage, "prompt_hash", "") or ""
                prompt_meta = getattr(stage, "prompt_meta", None)
                model_params = getattr(stage, "model_params", None)
                if prompt_hash:
                    entry["prompt_hash"] = prompt_hash
                if isinstance(prompt_meta, dict) and prompt_meta:
                    entry["active_source"] = prompt_meta.get("active_source", "")
                    entry["db_version"] = prompt_meta.get("db_version")
                    entry["file_hash"] = prompt_meta.get("file_hash", "")
                    entry["db_content_hash"] = prompt_meta.get("db_content_hash", "")
                    entry["sync_status"] = prompt_meta.get("sync_status", "")
                if isinstance(model_params, dict) and model_params:
                    entry["model_params"] = model_params
                versions[stage.stage_key] = entry
        return versions

    # ---- 断点续跑 / 从指定阶段开始 ----

    async def prepare_resume(self, run_id: str, *, from_stage: str | None = None) -> None:
        """恢复运行：重置状态；from_stage 指定起始阶段时丢弃其之后的阶段输出。"""
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                from mediaflow.core.errors import NotFoundError

                raise NotFoundError(f"生成运行不存在: {run_id}")
            outputs = dict(run.stage_outputs or {})
            extra = dict(run.extra or {})
            # 恢复/重跑时刷新作者品牌快照：用户手动修改固定开头/关闭开关后，
            # 不会被旧快照覆盖；历史文章版本与旧运行记录仍各自保留。
            try:
                from mediaflow.branding.service import load_effective_brand
                from mediaflow.branding.writing_context import build_writing_context
                from mediaflow.pipeline.article_types import normalize_article_type

                snapshot = dict(run.config_snapshot or {})
                snapshot_article_type = normalize_article_type(
                    str(snapshot.get("article_type") or "")
                )
                if not snapshot_article_type:
                    selection = outputs.get("article_type_selection") or {}
                    if isinstance(selection, dict):
                        snapshot_article_type = normalize_article_type(
                            str(selection.get("article_type") or "")
                        )
                    if snapshot_article_type:
                        snapshot["article_type"] = snapshot_article_type
                effective = await load_effective_brand(
                    self._settings,
                    platform=snapshot.get("platform"),
                    article_type=snapshot_article_type or None,
                    article_id=run.article_id,
                )
                snapshot["author_brand_snapshot"] = effective
                snapshot["writing_context"] = build_writing_context(
                    effective,
                    mode=run.mode,
                    platform=str(snapshot.get("platform") or "generic"),
                    article_type=snapshot_article_type,
                ).to_dict()
                from mediaflow.branding.style_inheritance import resolve_effective_style

                snapshot["effective_style"] = resolve_effective_style(
                    effective,
                    article_type=snapshot_article_type,
                    platform=str(snapshot.get("platform") or "generic"),
                    mode=run.mode,
                )
                run.config_snapshot = snapshot
            except Exception as exc:  # noqa: BLE001 快照刷新失败沿用旧快照，不阻断恢复
                logger.warning("恢复时刷新作者品牌快照失败（run=%s）：%s", run_id, exc)

            if from_stage:
                if from_stage not in STAGE_SEQUENCE:
                    from mediaflow.core.errors import ValidationError

                    raise ValidationError(f"未知阶段: {from_stage}")
                index = STAGE_SEQUENCE.index(from_stage)
                keep = STAGE_SEQUENCE[:index]
                outputs = {
                    key: value
                    for key, value in outputs.items()
                    if key in keep or key == WARNINGS_KEY
                }
                extra["start_stage"] = from_stage
                extra.pop("regen_section", None)
            else:
                missing = next(
                    (
                        key
                        for key in STAGE_SEQUENCE
                        if key not in outputs
                        or _is_incomplete_stage_output(key, outputs.get(key))
                    ),
                    None,
                )
                if missing:
                    extra["start_stage"] = missing
                    # 丢弃该阶段之后的旧输出（保留该阶段自身的未完成缓存供复用）
                    index = STAGE_SEQUENCE.index(missing)
                    after = set(STAGE_SEQUENCE[index + 1 :])
                    outputs = {
                        key: value
                        for key, value in outputs.items()
                        if key not in after or key == WARNINGS_KEY
                    }
                elif extra.get("regen_section"):
                    # 单章重生成在 writing 阶段失败后恢复：旧 writing 输出仍在，
                    # 不能按「全部阶段已完成」跳过，必须从 writing 重跑目标章节
                    extra["start_stage"] = "writing"
                else:
                    extra.pop("start_stage", None)

            run.status = "PENDING"
            run.error_message = None
            run.stage_outputs = outputs
            run.extra = extra
            run.updated_at = _now_utc()
            await session.commit()


def _now_utc():
    from datetime import datetime

    return datetime.now(UTC).replace(tzinfo=None)
