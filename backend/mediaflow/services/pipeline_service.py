"""PipelineService：生成运行的创建/查询/取消/恢复/标题选择/单章重生成（第九节 API 支撑）。"""

from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.models.pipeline import (
    MODES,
    RUN_CANCELLED,
    RUN_PENDING,
    RUN_RUNNING,
    RUN_SUCCESS,
    GenerationRun,
)
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.runner import PipelineRunner
from mediaflow.pipeline.stages import STAGE_SEQUENCE
from mediaflow.services.settings_service import SETTING_AI, SettingsService
from mediaflow.tasks.context import TaskContext
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

TASK_TYPE_PIPELINE = "pipeline_generate"

logger = logging.getLogger(__name__)

DEFAULT_TARGET_WORDS = 3000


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
        target_words: int = DEFAULT_TARGET_WORDS,
        manual_text: str | None = None,
        manual_title: str = "",
        style_rules: str = "",
        budgets: dict | None = None,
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
        if target_words < 300 or target_words > 20000:
            raise ValidationError("目标字数必须在 300-20000 之间")

        # 校验素材可用（短事务）
        source_row_id: str | None = normalized_source_ids[0] if normalized_source_ids else None
        if article_id:
            from mediaflow.services.article_service import ArticleService

            article = await ArticleService(self._factory).get(article_id)
            if not (article.content or "").strip():
                raise ValidationError("关联文章正文为空，不能作为素材")
            source_row_id = None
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

        enable_style = (body_style_context is not False) and (use_style is not False)

        # 个人风格规则：请求未传且启用个人风格时读设置表（第七节：注入个人风格规则）
        if enable_style and not style_rules:
            style_rules = await self._prompts.style_rules()
        elif not enable_style:
            style_rules = ""

        # 风格画像（Prompt 04 第九节）：规则 + 相关历史终稿片段，注入 AI Prompt
        style_context = ""
        if enable_style:
            try:
                from mediaflow.style.context_builder import StyleContextBuilder

                builder = StyleContextBuilder(self._factory)
                context = await builder.build(
                    platform=platform, article_type=article_type, keywords=instruction
                )
                style_context = context.render()
            except Exception as exc:  # noqa: BLE001 风格画像构建失败不阻断生成
                logger.warning("风格画像构建失败（继续无风格上下文生成）：%s", exc)

        # 生成配置快照（第八节：记录本次生成的完整配置）
        ai_settings = await self._ai_config()
        config_snapshot = {
            "mode": mode,
            "instruction": instruction,
            "target_words": target_words,
            "platform": platform,
            "article_type": article_type,
            "use_style": enable_style,
            "auto_deai": bool(auto_deai),
            "auto_title": bool(auto_title),
            "source_ids": normalized_source_ids,
            "style_rules": style_rules,
            "style_context": style_context,
            "budgets": budgets or {},
            "provider_name": ai_settings.get("provider_name", ""),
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

        task = await self._tasks.create(
            TASK_TYPE_PIPELINE,
            {"run_id": run_id},
            timeout_seconds=1800,
            max_attempts=1,  # 管线自带阶段级恢复，任务层不自动重试（避免阶段输出不一致）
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
            item["stage_runs"] = await self._stage_rows(session, run_id)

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
            result.append({
                "stage_key": row.stage_key,
                "attempt": row.attempt,
                "status": row.status,
                "template_key": row.template_key,
                "template_version": row.template_version,
                "model": row.model,
                "input_tokens": row.input_tokens,
                "output_tokens": row.output_tokens,
                "output": row.output,
                "error_message": row.error_message,
                "input_preview": (row.input_snapshot or {}).get("prompt", "")[:400],
                "started_at": row.started_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.started_at else None,
                "finished_at": row.finished_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.finished_at else None,
            })
        return result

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
            "instruction": run.instruction,
            "target_words": run.target_words,
            "selected_title": run.selected_title,
            "error_message": run.error_message,
            "task_id": run.task_id,
            "created_at": run.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if run.created_at else None,
            "updated_at": run.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ") if run.updated_at else None,
        }

    # ---- 操作 ----

    async def cancel_run(self, run_id: str) -> dict:
        run = await self._load(run_id)
        if run.task_id:
            await self._tasks.cancel(run.task_id)
        else:
            await self._mark(run_id, RUN_CANCELLED, error="无关联任务，直接取消")
        return await self.get_run(run_id)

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
        await self._runner.prepare_resume(run_id, from_stage=from_stage)
        task = await self._tasks.create(
            TASK_TYPE_PIPELINE,
            {"run_id": run_id},
            timeout_seconds=1800,
            max_attempts=1,
        )
        await self._bind_task(run_id, task.id)
        return {"run": await self.get_run(run_id), "task_id": task.id}

    async def edit_outline(self, run_id: str, outline: dict) -> dict:
        """人工编辑大纲：写回 outline 阶段输出，丢弃其后的阶段，等待从 writing 继续。"""
        from mediaflow.pipeline.validators import validate_outline

        run = await self._load(run_id)
        if run.status == RUN_RUNNING:
            raise InvalidStateError("运行进行中不能编辑大纲")
        validated = validate_outline(outline, run.target_words)
        async with self._factory() as session:
            row = await session.get(GenerationRun, run_id)
            if row is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            outputs = dict(row.stage_outputs or {})
            outputs["outline"] = validated
            # 丢弃 outline 之后的阶段产物
            index = STAGE_SEQUENCE.index("outline")
            keep = set(STAGE_SEQUENCE[: index + 1])
            outputs = {key: value for key, value in outputs.items() if key in keep or key.startswith("_")}
            row.stage_outputs = outputs
            row.extra = {**dict(row.extra or {}), "start_stage": "writing"}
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
            row.extra = {**dict(row.extra or {}),
                         "start_stage": "writing", "regen_section": section_id}
            row.status = RUN_PENDING
            row.error_message = None
            row.updated_at = utcnow()
            await session.commit()
        task = await self._tasks.create(
            TASK_TYPE_PIPELINE, {"run_id": run_id}, timeout_seconds=1800, max_attempts=1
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
        prompt, version = await self._prompts.render(
            "titles",
            {
                "title_count": 6,
                "summary": summary or "技术与内容创作",
                "angle": str(angle.get("angle") or "深度解读"),
                "key_data": understanding.get("key_data") or [],
                "user_requirements": user_req,
            },
            style_rules=style_rules,
        )

        # AI 调用期间不持有数据库会话
        ai_cfg = await SettingsService(self._factory).get(SETTING_AI)
        provider = build_provider(ai_cfg)
        result = await provider.generate(
            GenerateRequest(prompt=prompt, max_tokens=2048, temperature=0.7)
        )
        data = load_json_from_llm(result.text)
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

        async with self._factory() as session:
            row = await session.get(GenerationRun, run_id)
            if row is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            next_outputs = dict(row.stage_outputs or {})
            next_outputs["title_generation"] = {"titles": titles, "skipped": False}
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
            row.total_input_tokens = (row.total_input_tokens or 0) + int(result.input_tokens or 0)
            row.total_output_tokens = (row.total_output_tokens or 0) + int(result.output_tokens or 0)
            row.updated_at = utcnow()
            await session.commit()

        return await self.get_run(run_id)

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

    async def _mark(self, run_id: str, status: str, *, error: str | None = None) -> None:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is not None:
                run.status = status
                run.error_message = error
                run.updated_at = utcnow()
                await session.commit()

    async def _ai_config(self) -> dict:
        from mediaflow.ai.factory import build_provider

        settings = SettingsService(self._factory)
        config = await settings.get(SETTING_AI)
        try:
            provider = build_provider(config)
            return {"provider_name": provider.name, "model": provider.model}
        except Exception:  # noqa: BLE001
            return {"provider_name": "", "model": ""}


# ---- 任务 handler：runner 的 TaskWorker 适配层 ----

@task_handler(TASK_TYPE_PIPELINE)
async def pipeline_generate_handler(ctx: TaskContext) -> dict:
    from mediaflow.tasks.handlers.deps import get_services

    services = get_services()
    run_id = str(ctx.payload.get("run_id", ""))
    if not run_id:
        raise ValidationError("缺少 run_id")

    service = PipelineService(ctx.session_factory, task_service=services.task_service)
    runner = PipelineRunner(ctx.session_factory)

    async def progress(stage_key: str, message: str) -> None:
        await ctx.log(f"[{stage_key}] {message}")
        await ctx.set_progress(
            _stage_progress_pct(stage_key, message), message
        )

    def check_cancel() -> None:
        ctx.check_cancel()

    status = await runner.execute(run_id, check_cancel=check_cancel, progress_hook=progress)
    run = await service.get_run(run_id)
    if status == RUN_SUCCESS:
        return {
            "run_id": run_id,
            "article_id": run.get("article_id"),
            "word_count": (run.get("stage_outputs", {}).get("final_validation") or {}).get("word_count"),
            "total_tokens": run.get("total_input_tokens", 0) + run.get("total_output_tokens", 0),
        }
    return {"run_id": run_id, "status": status, "error": run.get("error_message")}


def _stage_progress_pct(stage_key: str, message: str) -> float:
    """阶段 → 总进度映射（writing 内部按章节细分）。"""
    from mediaflow.pipeline.stages import STAGE_SEQUENCE

    total = len(STAGE_SEQUENCE)
    if stage_key not in STAGE_SEQUENCE:
        return 5.0
    index = STAGE_SEQUENCE.index(stage_key)
    base = index / total * 95
    return min(95.0, base + 95 / total * 0.8)
