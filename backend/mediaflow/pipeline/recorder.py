"""StageRecorder：阶段进度与输出持久化（第八节）。

全部短事务：不跨 AI 调用持有任何数据库事务。
Prompt 03：阶段尝试次数、耗时、Token、费用、错误分类与 run 级汇总都在这里落库。
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.db.base import utcnow
from mediaflow.models.pipeline import (
    STAGE_FAILED,
    STAGE_RUNNING,
    STAGE_SUCCESS,
    GenerationRun,
    StageRun,
)

logger = logging.getLogger(__name__)

_MAX_INPUT_SNAPSHOT = 20_000  # 渲染后 prompt 存档截断


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _duration_ms(started_at: datetime | None, finished_at: datetime) -> int | None:
    if started_at is None:
        return None
    return max(0, int((finished_at - started_at).total_seconds() * 1000))


def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _token_usage(input_tokens: int | None, output_tokens: int | None) -> dict | None:
    if input_tokens is None and output_tokens is None:
        return None
    inp = int(input_tokens or 0)
    outp = int(output_tokens or 0)
    return {"input": inp, "output": outp, "total": inp + outp}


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

    async def clear_extra(self, run_id: str, keys: list[str]) -> None:
        """消费一次性恢复载荷（如 start_stage / regen_section），避免影响后续自然恢复。"""
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                return
            extra = dict(run.extra or {})
            changed = False
            for key in keys:
                if key in extra:
                    extra.pop(key, None)
                    changed = True
            if changed:
                run.extra = extra
                run.updated_at = utcnow()
                await session.commit()

    async def update_config_snapshot(self, run_id: str, patch: dict) -> None:
        """合并更新 config_snapshot（如 article_type_selection 确定的类型与风格快照）。"""
        if not patch:
            return
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                return
            snapshot = dict(run.config_snapshot or {})
            snapshot.update(patch)
            run.config_snapshot = snapshot
            if "target_words" in patch:
                # 未显式指定字数时类型阶段可能调整默认篇幅；run 行与快照保持一致
                try:
                    run.target_words = int(patch["target_words"])
                except (TypeError, ValueError):
                    pass
            run.updated_at = utcnow()
            await session.commit()

    async def save_writing_partial(self, run_id: str, sections: list[dict]) -> None:
        """章节写作逐章落库已完成章节（进程被硬杀后可恢复，不重复调用已完成章节）。"""
        if not sections:
            return
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                return
            outputs = dict(run.stage_outputs or {})
            outputs["_writing_partial"] = {"sections": sections}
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
        estimated_cost: float | None = None,
        currency: str | None = None,
        total_duration_ms: int | None = None,
        retry_count: int | None = None,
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
            if estimated_cost is not None or status != "RUNNING":
                run.estimated_cost = estimated_cost
            if currency is not None:
                run.currency = currency
            if total_duration_ms is not None:
                run.total_duration_ms = total_duration_ms
            if retry_count is not None:
                run.retry_count = retry_count
            if prompt_versions is not None:
                run.prompt_versions = prompt_versions
            if article_id is not None:
                run.article_id = article_id
            run.updated_at = utcnow()
            await session.commit()

    # ---- Stage 级 ----

    async def next_stage_attempt(self, run_id: str, stage_key: str) -> int:
        """该阶段在本次 run 中的下一次尝试序号（无历史记录则为 1）。"""
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(StageRun.attempt).where(
                        StageRun.run_id == run_id, StageRun.stage_key == stage_key
                    )
                )
            ).scalars().all()
        return (max(rows) if rows else 0) + 1

    async def start_stage(
        self,
        run_id: str,
        stage_key: str,
        *,
        attempt: int,
        template_key: str,
        template_version: str,
        model: str,
        provider_name: str = "",
        call_index: int = 1,
        item_key: str = "",
        rendered_prompt: str | None = None,
        prompt_hash: str = "",
        prompt_content: str | None = None,
        prompt_meta: dict | None = None,
        model_params: dict | None = None,
    ) -> str:
        async with self._factory() as session:
            prompt_text = (
                prompt_content if prompt_content is not None else rendered_prompt
            )
            resolved_input_hash = prompt_hash or (
                _sha256_text(prompt_text) if prompt_text is not None else ""
            )
            stage = StageRun(
                run_id=run_id,
                stage_key=stage_key,
                attempt=attempt,
                call_index=call_index,
                item_key=item_key,
                status=STAGE_RUNNING,
                template_key=template_key,
                template_version=template_version,
                model=model,
                provider_name=provider_name,
                prompt_content=prompt_text,
                prompt_hash=resolved_input_hash,
                prompt_meta=prompt_meta or None,
                model_params=model_params or None,
                input_hash=resolved_input_hash,
                input_chars=len(prompt_text) if prompt_text is not None else None,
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
        estimated_cost: float | None = None,
        currency: str = "",
        error_code: str = "",
        model_params: dict | None = None,
        raw_output: str | None = None,
    ) -> None:
        async with self._factory() as session:
            stage = await session.get(StageRun, stage_run_id)
            if stage is None:
                return
            finished_at = _now()
            stage.status = status
            stage.output = output
            stage.error_message = (error[:4000] if error else None)
            stage.error_code = error_code[:32]
            stage.input_tokens = input_tokens
            stage.output_tokens = output_tokens
            stage.estimated_cost = estimated_cost
            stage.currency = currency or ""
            if model_params is not None:
                stage.model_params = model_params
            # 原始模型输出与指纹：None 表示未记录，"" 表示模型确实返回空文本；
            # 输出指纹/字符数只基于真实模型原始输出，不用解析结果或审计 JSON 冒充。
            if raw_output is not None:
                stage.raw_output = raw_output
                stage.output_hash = _sha256_text(raw_output)
                stage.output_chars = len(raw_output)
            stage.token_usage = _token_usage(input_tokens, output_tokens)
            stage.duration_ms = _duration_ms(stage.started_at, finished_at)
            stage.finished_at = finished_at
            await session.commit()

    async def fail_running_stages(
        self,
        run_id: str,
        *,
        error: str,
        error_code: str = "interrupted",
        status: str = STAGE_FAILED,
    ) -> int:
        """把残留的 RUNNING 阶段行收尾（取消/服务重启中断），避免永远停在 RUNNING。"""
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(StageRun).where(
                        StageRun.run_id == run_id, StageRun.status == STAGE_RUNNING
                    )
                )
            ).scalars().all()
            finished_at = _now()
            for stage in rows:
                stage.status = status
                stage.error_message = error[:4000]
                stage.error_code = error_code[:32]
                stage.finished_at = finished_at
                stage.duration_ms = _duration_ms(stage.started_at, finished_at)
            if rows:
                await session.commit()
            return len(rows)

    async def fail_attempt_without_output(
        self, run_id: str, stage_key: str, attempt: int, *, error: str, error_code: str = "stage_error"
    ) -> None:
        """AI 调用已返回但阶段校验失败：把该次无产出的成功调用行标为失败，保持尝试语义一致。"""
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(StageRun).where(
                        StageRun.run_id == run_id,
                        StageRun.stage_key == stage_key,
                        StageRun.attempt == attempt,
                        StageRun.status == STAGE_SUCCESS,
                        StageRun.output.is_(None),
                    )
                )
            ).scalars().all()
            for stage in rows:
                stage.status = STAGE_FAILED
                stage.error_message = error[:4000]
                stage.error_code = error_code[:32]
            if rows:
                await session.commit()

    async def aggregate_usage(self, run_id: str) -> dict:
        """按 StageRun 汇总 run 的 Token / 费用 / 耗时 / 重试次数（含失败尝试的真实消耗）。"""
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(StageRun).where(StageRun.run_id == run_id)
                )
            ).scalars().all()
        total_in = sum(int(r.input_tokens or 0) for r in rows)
        total_out = sum(int(r.output_tokens or 0) for r in rows)
        token_rows = [
            r for r in rows if r.input_tokens is not None or r.output_tokens is not None
        ]
        unpriced = any(r.estimated_cost is None for r in token_rows)
        priced = [r for r in rows if r.estimated_cost is not None]
        priced_currencies = {str(r.currency or "") for r in priced if r.currency}
        # 不同币种不可直接相加：混合币种时返回 None（不虚构一个合并后的金额）
        single_currency = len(priced_currencies) <= 1
        estimated_cost = (
            round(sum(float(r.estimated_cost or 0) for r in priced), 8)
            if token_rows and not unpriced and single_currency
            else None
        )
        currency = next(iter(priced_currencies)) if len(priced_currencies) == 1 else ""
        total_duration_ms = sum(int(r.duration_ms or 0) for r in rows)
        max_attempt: dict[str, int] = {}
        for row in rows:
            attempt = int(row.attempt or 1)
            if attempt > max_attempt.get(row.stage_key, 0):
                max_attempt[row.stage_key] = attempt
        retry_count = sum(max(0, value - 1) for value in max_attempt.values())
        return {
            "input_tokens": total_in,
            "output_tokens": total_out,
            "estimated_cost": estimated_cost,
            "currency": currency,
            "total_duration_ms": total_duration_ms,
            "retry_count": retry_count,
            "unpriced": bool(unpriced),
            "mixed_currency": bool(token_rows and not unpriced and not single_currency),
            "stage_attempts": max_attempt,
        }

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
