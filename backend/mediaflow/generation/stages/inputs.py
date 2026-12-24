"""阶段 1-3：任务配置 → 素材采集 → 证据提取。"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError as PydanticValidationError

from mediaflow.evidence import EvidenceStore, extract_evidence
from mediaflow.generation.context import StageInputView
from mediaflow.generation.contracts import Stage, StageFailure
from mediaflow.generation.schemas import TaskConfig
from mediaflow.materials import MaterialCollection


class TaskConfigStage(Stage):
    key = "task_config"
    label = "创作任务配置"
    reads: tuple[str, ...] = ()
    writes = "task_config"
    output_model = TaskConfig
    quality_conditions = (
        "TaskConfig 字段通过强类型校验",
        "source_ids / article_id / manual_text 至少提供一个素材",
    )
    accepted_warnings = ("作者档案为空时沿用设置页全局档案",)
    failure_conditions = ("配置字段非法或无法解析", "完全没有可用素材")
    failure_disposition = "manual_fix"

    async def run(self, inputs: StageInputView, runtime: Any) -> TaskConfig:
        payload = getattr(runtime, "config_payload", {}) or {}
        try:
            config = TaskConfig.model_validate(payload)
        except PydanticValidationError as exc:
            raise StageFailure("invalid_task_config", f"任务配置不合法：{exc}") from exc
        if not config.source_ids and config.article_id is None and not config.manual_text.strip():
            raise StageFailure(
                "missing_material",
                "必须提供 source_ids、article_id 或 manual_text 之一作为素材",
            )
        return config


class SourceCollectionStage(Stage):
    key = "source_collection"
    label = "素材采集"
    reads = ("task_config",)
    writes = "source_collection"
    output_model = MaterialCollection
    quality_conditions = (
        "产出的 MaterialCollection 至少含一个可用素材",
        "每个来源保留抓取状态与失败原因",
    )
    accepted_warnings = ("部分来源失败但仍有可用素材", "手动素材与来源素材混合")
    failure_conditions = ("素材装载异常", "没有任何可用素材")
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> MaterialCollection:
        config: TaskConfig = inputs.task_config
        try:
            collection = await runtime.collect_sources(config)
        except StageFailure:
            raise
        except Exception as exc:  # noqa: BLE001
            raise StageFailure("source_collection_failed", f"素材装载失败：{exc}") from exc
        if hasattr(collection, "model_dump"):
            payload = collection.model_dump(mode="json")
        else:
            payload = collection
        return MaterialCollection.model_validate(payload)


class EvidenceExtractionStage(Stage):
    key = "evidence_extraction"
    label = "证据提取"
    reads = ("task_config", "source_collection")
    writes = "evidence_store"
    output_model = EvidenceStore
    quality_conditions = (
        "证据条目带稳定 evidence_id 与来源引用",
        "覆盖率信息可被后续事实核查读取",
    )
    accepted_warnings = ("证据为空导致研究降级", "仅部分来源抽到证据")
    failure_conditions = ("证据产物不符合 EvidenceStore Schema",)
    failure_disposition = "retry_stage"

    async def run(self, inputs: StageInputView, runtime: Any) -> Any:
        collection: MaterialCollection = inputs.source_collection
        return extract_evidence(collection)
