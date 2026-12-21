"""固定回归实验服务：把已落库 run 写成回归记录、持久化历史并支持版本对比。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.models.pipeline import GenerationRun, StageRun
from mediaflow.models.source import Source
from mediaflow.quality.regression_experiment import (
    RegressionHistoryStore,
    answer_acceptance_questions,
    build_regression_record,
    compare_regression_records,
)
from mediaflow.services.model_eval_service import ModelEvalService


class RegressionService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        store: RegressionHistoryStore | None = None,
    ):
        self._factory = session_factory
        self._store = store or RegressionHistoryStore()
        self._model_eval = ModelEvalService(session_factory)

    async def record_run(
        self,
        run_id: str,
        *,
        fixture: dict[str, Any] | None = None,
        manual_evaluation: dict[str, Any] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """为指定 run 生成一条回归记录并写入历史（同一素材可重复回归）。"""
        evaluation_item = await self._model_eval.evaluate_run(run_id)
        run, stage_rows = await self._load_run(run_id)
        sources = await self._load_sources(run)
        final_validation = dict((run.stage_outputs or {}).get("final_validation") or {})
        stage_prompts = [
            {
                "stage_key": getattr(row, "stage_key", ""),
                "template_key": getattr(row, "template_key", ""),
                "template_version": getattr(row, "template_version", ""),
                "prompt_hash": getattr(row, "prompt_hash", ""),
                "model": getattr(row, "model", ""),
                "attempt": getattr(row, "attempt", 1),
            }
            for row in stage_rows
        ]
        record = build_regression_record(
            run_id=run_id,
            profile=evaluation_item.get("profile") or {},
            evaluation=evaluation_item.get("evaluation") or {},
            final_validation=final_validation,
            config_snapshot=dict(run.config_snapshot or {}),
            stage_prompts=stage_prompts,
            sources=sources,
            fixture=fixture,
            manual_evaluation=manual_evaluation,
            notes=notes,
        )
        return self._store.append(record)

    def list_records(self, fixture_id: str | None = "openidea") -> list[dict[str, Any]]:
        return self._store.list_records(fixture_id=fixture_id)

    def get_record(self, record_id: str) -> dict[str, Any]:
        record = self._store.get(record_id)
        if record is None:
            raise NotFoundError(f"回归记录不存在: {record_id}")
        return record

    def compare(
        self,
        *,
        before_id: str | None = None,
        after_id: str | None = None,
        fixture_id: str | None = "openidea",
    ) -> dict[str, Any]:
        try:
            return self._store.compare(
                before_id=before_id, after_id=after_id, fixture_id=fixture_id
            )
        except KeyError as exc:
            raise NotFoundError(str(exc)) from exc
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    def update_manual_evaluation(
        self, record_id: str, manual_evaluation: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            return self._store.update_manual_evaluation(record_id, manual_evaluation)
        except KeyError as exc:
            raise NotFoundError(str(exc)) from exc

    def explain_record(
        self, record_id: str, *, previous_id: str | None = None
    ) -> dict[str, Any]:
        record = self.get_record(record_id)
        previous: dict[str, Any] | None = None
        if previous_id:
            previous = self.get_record(previous_id)
        else:
            records = self._store.list_records(
                fixture_id=str((record.get("fixture") or {}).get("fixture_id") or "openidea")
            )
            for index, item in enumerate(records):
                if str(item.get("record_id")) == str(record_id) and index > 0:
                    previous = records[index - 1]
                    break
        return {
            "record_id": record_id,
            "run_id": record.get("run_id"),
            "answers": answer_acceptance_questions(record, previous),
            "record": record,
            "previous_record_id": (previous or {}).get("record_id"),
        }

    async def explain_run(
        self, run_id: str, *, fixture: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """不落库地为 run 生成临时记录并回答验收问题（用于快速诊断）。"""
        evaluation_item = await self._model_eval.evaluate_run(run_id)
        run, stage_rows = await self._load_run(run_id)
        sources = await self._load_sources(run)
        final_validation = dict((run.stage_outputs or {}).get("final_validation") or {})
        record = build_regression_record(
            run_id=run_id,
            profile=evaluation_item.get("profile") or {},
            evaluation=evaluation_item.get("evaluation") or {},
            final_validation=final_validation,
            config_snapshot=dict(run.config_snapshot or {}),
            stage_prompts=[
                {
                    "stage_key": getattr(row, "stage_key", ""),
                    "template_key": getattr(row, "template_key", ""),
                    "template_version": getattr(row, "template_version", ""),
                    "prompt_hash": getattr(row, "prompt_hash", ""),
                    "model": getattr(row, "model", ""),
                    "attempt": getattr(row, "attempt", 1),
                }
                for row in stage_rows
            ],
            sources=sources,
            fixture=fixture,
        )
        records = self._store.list_records(
            fixture_id=str((record.get("fixture") or {}).get("fixture_id") or "openidea")
        )
        previous = records[-1] if records else None
        comparison = compare_regression_records(previous, record) if previous else None
        return {
            "run_id": run_id,
            "record": record,
            "answers": answer_acceptance_questions(record, previous),
            "comparison_with_latest": comparison,
        }

    async def _load_run(
        self, run_id: str
    ) -> tuple[GenerationRun, list[StageRun]]:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            session.expunge(run)
            rows = (
                await session.execute(
                    select(StageRun)
                    .where(StageRun.run_id == run_id)
                    .order_by(StageRun.started_at.asc())
                )
            ).scalars().all()
            for row in rows:
                session.expunge(row)
            return run, list(rows)

    async def _load_sources(self, run: GenerationRun) -> list[dict[str, Any]]:
        ids: list[str] = []
        extra = dict(run.extra or {})
        ids.extend(str(s) for s in (extra.get("source_ids") or []) if s)
        if run.source_id and run.source_id not in ids:
            ids.insert(0, run.source_id)
        snapshot_ids = [
            str(s)
            for s in ((run.config_snapshot or {}).get("source_ids") or [])
            if s
        ]
        for sid in snapshot_ids:
            if sid not in ids:
                ids.append(sid)
        if not ids:
            return []
        async with self._factory() as session:
            rows = (
                await session.execute(select(Source).where(Source.id.in_(ids)))
            ).scalars().all()
            return [
                {
                    "id": row.id,
                    "title": row.title,
                    "url": row.url,
                    "source_type": row.source_type,
                    "content": row.content,
                    "markdown_content": row.markdown_content,
                    "metadata": dict(row.metadata_json or {}),
                    "analysis": dict(row.analysis or {}),
                }
                for row in rows
            ]
