"""PipelineRunner（第二节）：阶段编排、断点续跑、取消、恢复。

职责边界：
- 阶段实现见 stages.py；本模块只负责顺序、状态持久化、取消检查点、恢复语义；
- 长时间 AI 调用期间不持有数据库事务（全部短事务，见 recorder）；
- 失败时保留已成功阶段的输出，支持从失败阶段（或任意阶段）继续；
- 不重新抓取来源：素材一律从 Source 表读取（source_analysis 阶段）。
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.factory import build_provider
from mediaflow.models.article import VERSION_SOURCE_AI
from mediaflow.models.pipeline import (
    RUN_CANCELLED,
    RUN_FAILED,
    RUN_SUCCESS,
    STAGE_SUCCESS,
    GenerationRun,
)
from mediaflow.pipeline.context import GenerationContext
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.recorder import StageRecorder
from mediaflow.pipeline.stages import (
    STAGE_FUNCTIONS,
    STAGE_SEQUENCE,
    PipelineCancelled,
    StageDeps,
)
from mediaflow.services.article_service import ArticleService
from mediaflow.services.settings_service import SETTING_AI, SettingsService
from mediaflow.tasks.context import TaskCancelledError

logger = logging.getLogger(__name__)

WARNINGS_KEY = "_warnings"


def _now_json(outputs: dict, warnings: list[str]) -> dict:
    return {**outputs, WARNINGS_KEY: warnings}


class PipelineRunner:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory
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
        # 短事务 1：装载 run
        run = await self._load_run(run_id)
        if run is None:
            raise ValueError(f"生成运行不存在: {run_id}")
        if run.status == RUN_SUCCESS:
            # 幂等保护：若任务已完成但 Worker 崩溃在标记任务成功之前，恢复重跑时不得重复落文章/版本
            logger.info("生成运行已完成，跳过重复执行 run=%s", run_id)
            return RUN_SUCCESS

        ctx = await self._build_context(run)
        provider = await self._build_provider(ctx)

        start_stage = str(ctx.extra.get("start_stage") or "")
        first_stage = start_stage if start_stage in STAGE_SEQUENCE else STAGE_SEQUENCE[0]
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
            check_cancel=check_cancel,
            model=ctx.model,
        )

        from_index = STAGE_SEQUENCE.index(first_stage)
        tokens_in = 0
        tokens_out = 0

        try:
            for index, stage_key in enumerate(STAGE_SEQUENCE):
                if index < from_index:
                    continue
                deps.check_cancel()

                # 断点续跑：自然恢复时跳过已成功的阶段（输出已在 ctx.outputs）
                if not resume_explicit and stage_key in ctx.outputs:
                    continue

                stage_fn = STAGE_FUNCTIONS.get(stage_key)
                if stage_fn is None:
                    raise ValueError(f"未知阶段: {stage_key}")

                try:
                    output = await stage_fn(ctx, deps)
                except PipelineCancelled:
                    raise
                except Exception as exc:
                    # 阶段失败：保留已成功阶段，run 标 FAILED（可从失败阶段继续）
                    await self._recorder.finish_run(
                        run_id,
                        status=RUN_FAILED,
                        error=f"阶段 {stage_key} 失败：{exc}",
                        outputs=_now_json(ctx.outputs, ctx.warnings),
                        completed=self._completed(ctx),
                        model=ctx.model,
                        provider_name=ctx.provider_name,
                        input_tokens=tokens_in,
                        output_tokens=tokens_out,
                    )
                    logger.warning("阶段 %s 失败（run=%s）：%s", stage_key, run_id, exc)
                    return RUN_FAILED

                # 短事务 2：保存阶段输出 + 累计 Token + 聚合 Prompt 版本
                ctx.set_output(stage_key, output)
                tokens_in += self._stage_tokens_in(output)
                tokens_out += self._stage_tokens_out(output)
                prompt_versions = await self._collect_versions(run_id)
                await self._recorder.finish_run(
                    run_id,
                    status="RUNNING",
                    outputs=_now_json(ctx.outputs, ctx.warnings),
                    completed=self._completed(ctx),
                    model=ctx.model,
                    provider_name=ctx.provider_name,
                    input_tokens=tokens_in,
                    output_tokens=tokens_out,
                    prompt_versions=prompt_versions,
                )

            # ---- 全部阶段完成：落地文章（短事务 3） ----
            article_id = await self._persist_article(ctx)
            final = ctx.output("final_validation")
            await self._recorder.finish_run(
                run_id,
                status=RUN_SUCCESS,
                outputs=_now_json(ctx.outputs, ctx.warnings),
                completed=self._completed(ctx),
                model=ctx.model,
                provider_name=ctx.provider_name,
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                article_id=article_id,
            )
            logger.info(
                "生成完成 run=%s article=%s（%d 字，tokens %d/%d）",
                run_id, article_id, final.get("word_count", 0), tokens_in, tokens_out,
            )
            return RUN_SUCCESS

        except PipelineCancelled:
            await self._cancel_run(run_id, ctx, tokens_in, tokens_out, reason="阶段间取消")
            return RUN_CANCELLED
        except TaskCancelledError:
            # 协作式取消（TaskContext.check_cancel）——同样保留进度
            await self._cancel_run(run_id, ctx, tokens_in, tokens_out, reason="任务取消")
            return RUN_CANCELLED
        except asyncio.CancelledError:
            # Worker 硬中断：标记 CANCELLED 后继续传播，让 TaskWorker 正常收尾
            await self._cancel_run(run_id, ctx, tokens_in, tokens_out, reason="任务硬中断")
            raise

    # ---- 内部 ----

    async def _load_run(self, run_id: str) -> GenerationRun | None:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is not None:
                session.expunge(run)
            return run

    async def _build_context(self, run: GenerationRun) -> GenerationContext:
        config = dict(run.config_snapshot or {})
        extra_dict = dict(run.extra or {})
        # 短事务 1b：装载素材（不重新抓取——第八节要求；支持多来源合并）
        source_data: dict = {}
        extra_sids = list(extra_dict.get("source_ids") or [])
        if run.source_id and run.source_id not in extra_sids:
            extra_sids.insert(0, run.source_id)

        if extra_sids:
            loaded_sources = []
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

        ctx = GenerationContext(
            run_id=run.id,
            mode=run.mode,
            source_id=run.source_id,
            article_id=run.article_id,
            instruction=run.instruction,
            target_words=run.target_words,
            style_rules=str(config.get("style_rules") or ""),
            style_context=str(config.get("style_context") or ""),
            provider_name=str(config.get("provider_name") or ""),
            model=str(config.get("model") or ""),
            extra=extra_dict,
        )
        budgets = config.get("budgets")
        if isinstance(budgets, dict):
            ctx.budgets.update(budgets)
        ctx.material["source_row"] = source_data
        # 手动粘贴素材：source_analysis 阶段直接从 material 读取
        if extra_dict.get("manual_text") and not extra_sids:
            ctx.material["manual_text"] = extra_dict["manual_text"]
            ctx.material["material_text"] = extra_dict["manual_text"]
            ctx.material["title"] = extra_dict.get("manual_title") or ""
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
                material_text = json.dumps(github_analysis, ensure_ascii=False)[:20000]
                title = title or str(github_analysis.get("project") or "GitHub 项目")
            ctx.material["material_text"] = material_text
            ctx.material["title"] = title
            ctx.material["source_type"] = source_type
            ctx.material["github_analysis"] = github_analysis
        outputs = dict(run.stage_outputs or {})
        ctx.warnings = [str(w) for w in outputs.pop(WARNINGS_KEY, [])]
        ctx.outputs = outputs
        return ctx

    async def _load_article(self, article_id: str) -> dict | None:
        from mediaflow.models.article import Article

        async with self._factory() as session:
            article = await session.get(Article, article_id)
            if article is None:
                return None
            return {"content": article.content, "title": article.title}

    async def _load_source(self, source_id: str) -> dict | None:
        from mediaflow.repositories.sources import SqlAlchemySourceRepository

        async with self._factory() as session:
            source = await SqlAlchemySourceRepository(session).get(source_id)
            if source is None:
                return None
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
            }

    async def _build_provider(self, ctx: GenerationContext):
        if ctx.provider_name and ctx.model:
            # 配置快照里已有 Provider 信息：按快照重建，保证同一 run 模型一致
            ai_config = await self._settings.get(SETTING_AI)
            ai_config = {**ai_config, "provider": ctx.provider_name}
            section_key = ctx.provider_name
            if section_key in ("openai", "anthropic", "openai_compatible") and isinstance(
                ai_config.get(section_key), dict
            ):
                ai_config[section_key] = {**ai_config[section_key], "model": ctx.model}
            return build_provider(ai_config)
        # 新运行：读当前 AI 设置并写入快照
        ai_config = await self._settings.get(SETTING_AI)
        provider = build_provider(ai_config)
        ctx.provider_name = provider.name
        ctx.model = provider.model
        return provider

    async def _persist_article(self, ctx: GenerationContext) -> str:
        """生成完成：创建或更新关联文章并存版本（短事务 3）。

        若关联文章在管线运行期间被人工修改过（与最新快照不一致），先自动存为 manual 备份版本，
        确保人工修改历史绝不丢失。
        """
        from mediaflow.models.article import VERSION_SOURCE_MANUAL

        final = ctx.output("final_validation")
        service = ArticleService(self._factory)
        if ctx.article_id:
            current = await service.get(ctx.article_id)
            versions = await service.list_versions(ctx.article_id)
            latest_ver_content = None
            if versions:
                latest_detail = await service.get_version(ctx.article_id, versions[0].version_no)
                latest_ver_content = latest_detail.content
            if (current.content or "").strip() and latest_ver_content != current.content:
                await service.save_version(
                    ctx.article_id,
                    note="AI 更新前自动备份编辑内容",
                    source=VERSION_SOURCE_MANUAL,
                )
            article = await service.update(
                ctx.article_id,
                title=final.get("title") or None,
                content=final.get("content") or None,
            )
            article_id = article.id
        else:
            article = await service.create(
                title=final.get("title") or "未命名生成",
                content=final.get("content") or "",
                tags=["AI 生成"],
            )
            article_id = article.id
        # 先把 article_id 绑定回 run（崩溃恢复时据此更新同一篇文章，不创建重复文章）
        async with self._factory() as session:
            from mediaflow.models.pipeline import GenerationRun

            run_row = await session.get(GenerationRun, ctx.run_id)
            if run_row is not None:
                run_row.article_id = article_id
                await session.commit()
        latest_versions = await service.list_versions(article_id)
        if latest_versions:
            latest = await service.get_version(article_id, latest_versions[0].version_no)
            if (
                latest.source == VERSION_SOURCE_AI
                and latest.title == article.title
                and latest.content == article.content
            ):
                return article_id  # 崩溃恢复：版本已落库，不重复保存
        await service.save_version(article_id, note=f"管线生成（{ctx.mode}）", source=VERSION_SOURCE_AI)
        return article_id

    async def _cancel_run(self, run_id: str, ctx: GenerationContext,
                          tokens_in: int, tokens_out: int, *, reason: str) -> None:
        await self._recorder.finish_run(
            run_id,
            status=RUN_CANCELLED,
            error=f"{reason}（已完成阶段保留，可恢复）",
            outputs=_now_json(ctx.outputs, ctx.warnings),
            completed=self._completed(ctx),
            input_tokens=tokens_in,
            output_tokens=tokens_out,
        )
        logger.info("生成取消 run=%s：%s", run_id, reason)

    @staticmethod
    def _completed(ctx: GenerationContext) -> list[str]:
        return [key for key in STAGE_SEQUENCE if key in ctx.outputs]

    @staticmethod
    def _stage_tokens_in(output: dict) -> int:
        tokens = output.get("tokens") if isinstance(output, dict) else None
        return int(tokens.get("input") or 0) if isinstance(tokens, dict) else 0

    @staticmethod
    def _stage_tokens_out(output: dict) -> int:
        tokens = output.get("tokens") if isinstance(output, dict) else None
        return int(tokens.get("output") or 0) if isinstance(tokens, dict) else 0

    async def _collect_versions(self, run_id: str) -> dict[str, dict]:
        """聚合 run 内各成功阶段实际使用的模板版本（第八节）。"""
        stages = await self._recorder.stage_history(run_id)
        versions: dict[str, dict] = {}
        for stage in stages:
            if stage.status == STAGE_SUCCESS and stage.template_key:
                versions[stage.stage_key] = {
                    "template": stage.template_key,
                    "version": stage.template_version,
                }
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

            if from_stage:
                if from_stage not in STAGE_SEQUENCE:
                    from mediaflow.core.errors import ValidationError

                    raise ValidationError(f"未知阶段: {from_stage}")
                index = STAGE_SEQUENCE.index(from_stage)
                keep = STAGE_SEQUENCE[:index]
                outputs = {key: value for key, value in outputs.items() if key in keep}
                extra["start_stage"] = from_stage
            else:
                extra["start_stage"] = next(
                    (key for key in STAGE_SEQUENCE if key not in outputs),
                    STAGE_SEQUENCE[0],
                )

            run.status = "PENDING"
            run.error_message = None
            run.stage_outputs = outputs
            run.extra = extra
            run.updated_at = _now_utc()
            await session.commit()


def _now_utc():
    from datetime import datetime

    return datetime.now(UTC).replace(tzinfo=None)
