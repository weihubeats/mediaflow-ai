"""16 阶段实现注册表（顺序固定，Schema 显式绑定）。"""

from __future__ import annotations

from mediaflow.generation.contracts import Stage
from mediaflow.generation.stages.images import ImagePlanningStage
from mediaflow.generation.stages.inputs import (
    EvidenceExtractionStage,
    SourceCollectionStage,
    TaskConfigStage,
)
from mediaflow.generation.stages.planning import (
    AnglePlanningStage,
    EditorialBriefStage,
    OutlineGenerationStage,
    ResearchAnalysisStage,
    TitleFinalizationStage,
    TitlePlanningStage,
)
from mediaflow.generation.stages.validation import (
    FactualValidationStage,
    FinalQualityGateStage,
    PublishingStage,
    StructuralValidationStage,
)
from mediaflow.generation.stages.writing import (
    ArticleDraftingStage,
    EditorialRevisionStage,
)

STAGE_CLASSES: tuple[type[Stage], ...] = (
    TaskConfigStage,
    SourceCollectionStage,
    EvidenceExtractionStage,
    ResearchAnalysisStage,
    AnglePlanningStage,
    EditorialBriefStage,
    OutlineGenerationStage,
    TitlePlanningStage,
    ArticleDraftingStage,
    EditorialRevisionStage,
    ImagePlanningStage,
    FactualValidationStage,
    StructuralValidationStage,
    FinalQualityGateStage,
    TitleFinalizationStage,
    PublishingStage,
)


def build_stages() -> list[Stage]:
    return [stage_cls() for stage_cls in STAGE_CLASSES]


def stage_catalog() -> list[dict[str, object]]:
    return [
        {
            "key": stage.key,
            "label": stage.label,
            "reads": list(stage.reads),
            "writes": stage.writes,
            "output_schema": stage.output_model.__name__,
            "quality_contract": stage.contract().to_dict(),
        }
        for stage in build_stages()
    ]
