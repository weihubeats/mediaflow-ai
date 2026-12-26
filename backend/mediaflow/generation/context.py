"""Pipeline 上下文：阶段只读其声明的输入，只写自己负责的唯一产物槽位。"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticValidationError

from mediaflow.core.errors import ValidationError
from mediaflow.generation.schemas import STAGE_OUTPUT_MODELS, STAGE_SEQUENCE


class PipelineState(BaseModel):
    """持久化到 GenerationJob.artifacts 的完整状态。"""

    model_config = ConfigDict(extra="forbid")

    task_config: Any | None = None
    author_profile: Any | None = None
    platform_profile: Any | None = None
    style_resolution: Any | None = None
    source_collection: Any | None = None
    evidence_store: Any | None = None
    research_report: Any | None = None
    angle_plan: Any | None = None
    editorial_brief: Any | None = None
    article_outline: Any | None = None
    title_plan_set: Any | None = None
    draft_sections: Any | None = None
    revision_report: Any | None = None
    factual_validation: Any | None = None
    structural_validation: Any | None = None
    validation_report: Any | None = None
    image_plan: Any | None = None
    final_article: Any | None = None
    brand_report: dict[str, Any] | None = None
    title_set: Any | None = None
    publication_package: Any | None = None

    # 兼容 stage key -> artifact field
    @staticmethod
    def field_for_stage(stage_key: str) -> str:
        mapping = {
            "task_config": "task_config",
            "source_collection": "source_collection",
            "evidence_extraction": "evidence_store",
            "research_analysis": "research_report",
            "angle_planning": "angle_plan",
            "editorial_brief": "editorial_brief",
            "outline_generation": "article_outline",
            "title_planning": "title_plan_set",
            "article_drafting": "draft_sections",
            "editorial_revision": "revision_report",
            "factual_validation": "factual_validation",
            "image_planning": "image_plan",
            "structural_validation": "structural_validation",
            "final_quality_gate": "validation_report",
            "title_finalization": "title_set",
            "publishing": "publication_package",
        }
        return mapping[stage_key]

    def artifact(self, field: str) -> Any | None:
        value = getattr(self, field, None)
        if value is None:
            return None
        model = STAGE_OUTPUT_MODELS.get(field)
        if model is not None and not isinstance(value, model):
            return value
        return value

    def apply(self, stage_key: str, artifact: Any) -> None:
        field = self.field_for_stage(stage_key)
        setattr(self, field, artifact)

    def dump_artifacts(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for stage in STAGE_SEQUENCE:
            field = self.field_for_stage(stage)
            value = getattr(self, field, None)
            if value is not None:
                if hasattr(value, "model_dump"):
                    result[stage] = value.model_dump(mode="json")
                else:
                    result[stage] = value
        # TitleSet 独立可读取：同时保留阶段键与领域键，便于 API/审计直接定位。
        if self.title_plan_set is not None and hasattr(self.title_plan_set, "model_dump"):
            result["title_plan_set"] = self.title_plan_set.model_dump(mode="json")
        if self.title_set is not None and hasattr(self.title_set, "model_dump"):
            result["title_set"] = self.title_set.model_dump(mode="json")
        if self.brand_report:
            result["brand"] = dict(self.brand_report)
        return result

    @classmethod
    def from_artifacts(cls, raw: dict[str, Any] | None) -> PipelineState:
        state = cls()
        data = raw if isinstance(raw, dict) else {}
        for stage in STAGE_SEQUENCE:
            if stage not in data or data[stage] is None:
                continue
            model = STAGE_OUTPUT_MODELS[stage]
            try:
                artifact = model.model_validate(data[stage])
            except PydanticValidationError as exc:
                raise ValidationError(f"产物 {stage} 不符合 Schema：{exc}") from exc
            state.apply(stage, artifact)
        # final_article 不在独立 stage key 中，若持久化含之则恢复
        if data.get("final_article") is not None:
            from mediaflow.generation.schemas import FinalArticle

            state.final_article = FinalArticle.model_validate(data["final_article"])
        if isinstance(data.get("brand"), dict):
            state.brand_report = dict(data["brand"])
        if data.get("author_profile") is not None:
            from mediaflow.generation.schemas import AuthorProfile

            state.author_profile = AuthorProfile.model_validate(data["author_profile"])
        if data.get("platform_profile") is not None:
            from mediaflow.generation.schemas import PlatformProfile

            state.platform_profile = PlatformProfile.model_validate(data["platform_profile"])
        if data.get("style_resolution") is not None:
            from mediaflow.generation.schemas import StyleResolution

            state.style_resolution = StyleResolution.model_validate(data["style_resolution"])
        return state

    def model_dump_for_storage(self) -> dict[str, Any]:
        result = self.dump_artifacts()
        for key in ("author_profile", "platform_profile", "style_resolution", "final_article"):
            value = getattr(self, key, None)
            if value is not None:
                result[key] = value.model_dump(mode="json")
        return result


class StageInputView:
    """阶段输入快照：深拷贝隔离，阶段无法修改其他阶段产物。"""

    def __init__(self, artifacts: dict[str, Any]):
        self._artifacts = artifacts

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._artifacts:
            raise AttributeError(f"stage input 未声明读取 {name}")
        return self._artifacts[name]

    def get(self, name: str, default: Any = None) -> Any:
        return self._artifacts.get(name, default)

    def as_dict(self) -> dict[str, Any]:
        return self._artifacts

    def snapshot(self) -> dict[str, Any]:
        """用于持久化 stage input 摘要（保持 JSON 可序列化且不含原始源码正文）。"""
        out: dict[str, Any] = {}
        for key, value in self._artifacts.items():
            if key == "source_collection" and hasattr(value, "bundles"):
                out[key] = {
                    "manifest": [item.model_dump(mode="json") for item in getattr(value, "manifest", [])],
                    "bundles": [
                        {
                            "source_id": bundle.source_id,
                            "title": bundle.title,
                            "url": bundle.url,
                            "source_type": bundle.source_type,
                            "description": bundle.description,
                            "repository": bundle.repository,
                            "file_count": len(bundle.files),
                            "files": [
                                {
                                    "path": f.path,
                                    "category": f.category,
                                    "role": f.role,
                                    "module": f.module,
                                    "language": f.language,
                                }
                                for f in bundle.files[:80]
                            ],
                        }
                        for bundle in value.bundles
                    ],
                }
            elif hasattr(value, "model_dump"):
                out[key] = value.model_dump(mode="json")
            else:
                out[key] = value
        return out


def build_input_view(
    state: PipelineState,
    reads: tuple[str, ...],
    optional_reads: tuple[str, ...] = (),
) -> StageInputView:
    """按阶段声明的 reads 提取产物并深拷贝，缺失即明确报错；optional_reads 存在时增强。"""
    picked: dict[str, Any] = {}
    for field in reads:
        value = getattr(state, field, None)
        if value is None:
            raise ValidationError(f"阶段缺少必需输入产物：{field}")
        if hasattr(value, "model_copy"):
            picked[field] = value.model_copy(deep=True)
        else:
            picked[field] = deepcopy(value)
    for field in optional_reads:
        value = getattr(state, field, None)
        if value is None:
            continue
        if hasattr(value, "model_copy"):
            picked[field] = value.model_copy(deep=True)
        else:
            picked[field] = deepcopy(value)
    return StageInputView(picked)
