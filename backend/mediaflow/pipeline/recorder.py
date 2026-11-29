"""StageRecorder：阶段进度与输出持久化（第八节）。

全部短事务：不跨 AI 调用持有任何数据库事务。
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.db.base import utcnow
from mediaflow.models.pipeline import (
    STAGE_RUNNING,
    STAGE_SUCCESS,
    GenerationRun,
    StageRun,
)

logger = logging.getLogger(__name__)

_MAX_INPUT_SNAPSHOT = 20_000  # 渲染后 prompt 存档截断


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class StageRecorder:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    # ---- Run 级 ----

    async def start_run(self, run_id: str, stage_key: str) -> None:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is not None:
                run.status = "RUNNING"
                run.current_stage = stage_key
                run.stage_progress = ""
                run.updated_at = utcnow()
                await session.commit()

    async def set_progress(self, run_id: str, stage_key: str, message: str) -> None:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is not None:
                run.current_stage = stage_key
                run.stage_progress = message[:255]
                run.updated_at = utcnow()
                await session.commit()

    async def add_warning(self, run_id: str, warning: str) -> None:
        """阶段降级/校验告警：存 stage_outputs["_warnings"]，随运行详情展示。"""
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                return
            outputs = dict(run.stage_outputs or {})
            warn_list = list(outputs.get("_warnings") or [])
            if warning not in warn_list:
                warn_list.append(warning)
                outputs["_warnings"] = warn_list
                run.stage_outputs = outputs
                run.updated_at = utcnow()
                await session.commit()

    async def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        error: str | None = None,
        outputs: dict | None = None,
        completed: list[str] | None = None,
        model: str | None = None,
        provider_name: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        prompt_versions: dict | None = None,
        article_id: str | None = None,
    ) -> None:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                return
            run.status = status
            run.error_message = (error[:4000] if error else None)
            if outputs is not None:
                run.stage_outputs = outputs
            if completed is not None:
                run.completed_stages = json.dumps(completed, ensure_ascii=False)
            if model is not None:
                run.model = model
            if provider_name is not None:
                run.provider_name = provider_name
            if input_tokens is not None:
                run.total_input_tokens = input_tokens
            if output_tokens is not None:
                run.total_output_tokens = output_tokens
            if prompt_versions is not None:
                run.prompt_versions = prompt_versions
            if article_id is not None:
                run.article_id = article_id
            run.updated_at = utcnow()
            await session.commit()

    # ---- Stage 级 ----

    async def start_stage(
        self,
        run_id: str,
        stage_key: str,
        *,
        attempt: int,
        template_key: str,
        template_version: str,
        model: str,
        rendered_prompt: str | None = None,
    ) -> str:
        async with self._factory() as session:
            stage = StageRun(
                run_id=run_id,
                stage_key=stage_key,
                attempt=attempt,
                status=STAGE_RUNNING,
                template_key=template_key,
                template_version=template_version,
                model=model,
                input_snapshot={"prompt": rendered_prompt[:_MAX_INPUT_SNAPSHOT]} if rendered_prompt else None,
                started_at=_now(),
            )
            session.add(stage)
            await session.commit()
            return stage.id

    async def finish_stage(
        self,
        stage_run_id: str,
        *,
        status: str,
        output: dict | None = None,
        error: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        async with self._factory() as session:
            stage = await session.get(StageRun, stage_run_id)
            if stage is None:
                return
            stage.status = status
            stage.output = output
            stage.error_message = (error[:4000] if error else None)
            stage.input_tokens = input_tokens
            stage.output_tokens = output_tokens
            stage.finished_at = _now()
            await session.commit()

    async def latest_stage(self, run_id: str, stage_key: str) -> StageRun | None:
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(StageRun)
                    .where(StageRun.run_id == run_id, StageRun.stage_key == stage_key)
                    .order_by(StageRun.started_at.desc())
                )
            ).scalars().all()
            for row in rows:
                if row.status == STAGE_SUCCESS:
                    return row
            return rows[0] if rows else None

    async def stage_history(self, run_id: str) -> list[StageRun]:
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(StageRun)
                    .where(StageRun.run_id == run_id)
                    .order_by(StageRun.started_at.asc())
                )
            ).scalars().all()
            # detach 防 lazy load
            for row in rows:
                session.expunge(row)
            return list(rows)
