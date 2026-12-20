"""跨模型质量评测服务：读取已落库的 run 数据，产出统一评测与并排对比。

只读服务——不调用模型、不写文章。所有质量判断由 quality.model_eval 的确定性组件完成。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.models.pipeline import GenerationRun, StageRun
from mediaflow.quality.model_eval import (
    build_model_profile,
    compare_runs,
    evaluate_article,
)


class ModelEvalService:
    def __init__(self, session_factory: async_sessionmaker):
        self._factory = session_factory

    async def evaluate_run(self, run_id: str) -> dict[str, Any]:
        """对单个 run 的最终文章做统一 10 维度评测，并附模型画像。"""
        run, stage_rows = await self._load(run_id)
        outputs = dict(run.stage_outputs or {})
        final = outputs.get("final_validation") or {}
        content = str(final.get("content") or "")
        if not content.strip():
            raise ValidationError("该 run 尚无最终文章（final_validation.content 为空）")

        facts_output = outputs.get("fact_extraction") or {}
        fact_evidences = await self._load_fact_evidences(run_id)
        facts = fact_evidences or [
            f for f in (facts_output.get("facts") or []) if isinstance(f, dict)
        ]
        sources = await self._load_sources(run)

        snap = dict(run.config_snapshot or {})
        evaluation = evaluate_article(
            content,
            title=str((outputs.get("title_generation") or {}).get("selected_title") or snap.get("title") or ""),
            article_type=str(snap.get("article_type") or ""),
            target_words=int(run.target_words or 0),
            facts=facts,
            sources=sources,
            material_text=str(snap.get("material_text") or ""),
            effective_style=dict(snap.get("effective_style") or {}),
            quality_report=final.get("quality_report") or final.get("quality") or None,
            technical_review=outputs.get("technical_review") or None,
        )
        return {
            "run_id": run_id,
            "profile": build_model_profile(run, stage_rows),
            "evaluation": evaluation,
        }

    async def compare(self, run_ids: list[str]) -> dict[str, Any]:
        """按给定顺序比较多个 run 的统一评测结果。"""
        if not isinstance(run_ids, list) or len(run_ids) < 2:
            raise ValidationError("至少需要两个 run_id 才能比较")
        if len(run_ids) > 8:
            raise ValidationError("一次最多比较 8 个 run")
        seen: set[str] = set()
        items: list[dict[str, Any]] = []
        for rid in run_ids:
            key = str(rid)
            if not key or key in seen:
                continue
            seen.add(key)
            items.append(await self.evaluate_run(key))
        return compare_runs(items)

    async def _load(self, run_id: str) -> tuple[GenerationRun, list[StageRun]]:
        async with self._factory() as session:
            run = await session.get(GenerationRun, run_id)
            if run is None:
                raise NotFoundError(f"生成运行不存在: {run_id}")
            session.expunge(run)
            rows = (
                await session.execute(
                    select(StageRun).where(StageRun.run_id == run_id).order_by(StageRun.started_at.asc())
                )
            ).scalars().all()
            for row in rows:
                session.expunge(row)
            return run, list(rows)

    async def _load_fact_evidences(self, run_id: str) -> list[dict[str, Any]]:
        from mediaflow.models.pipeline import FactEvidence

        async with self._factory() as session:
            rows = (
                await session.execute(select(FactEvidence).where(FactEvidence.run_id == run_id))
            ).scalars().all()
            return [
                {
                    "fact_id": r.fact_id,
                    "fact_text": r.fact_text,
                    "fact_type": r.fact_type,
                    "source_title": r.source_title,
                    "source_url": r.source_url,
                    "source_file_path": r.source_file_path,
                    "source_excerpt": r.source_excerpt,
                    "verification_status": r.verification_status,
                    "confidence": r.confidence,
                }
                for r in rows
            ]

    async def _load_sources(self, run: GenerationRun) -> list[dict[str, Any]]:
        from mediaflow.models.source import Source

        ids: list[str] = []
        extra = dict(run.extra or {})
        ids.extend(str(s) for s in (extra.get("source_ids") or []) if s)
        if run.source_id and run.source_id not in ids:
            ids.insert(0, run.source_id)
        if not ids:
            return []
        async with self._factory() as session:
            rows = (
                await session.execute(select(Source).where(Source.id.in_(ids)))
            ).scalars().all()
            return [
                {
                    "id": r.id,
                    "title": r.title,
                    "url": r.url,
                    "source_type": r.source_type,
                    "content": r.content,
                    "source_excerpt": (r.content or "")[:400],
                }
                for r in rows
            ]
