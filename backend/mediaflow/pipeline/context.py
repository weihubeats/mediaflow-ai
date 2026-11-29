"""管线运行上下文：阶段之间传递数据，全部在内存，落库由 recorder 负责。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mediaflow.core.errors import ValidationError
from mediaflow.models.pipeline import MODE_CREATIVE, MODES


@dataclass
class GenerationContext:
    """一次生成运行的内存上下文。

    - config：生成配置快照（mode/instruction/target_words/style_rules/预算）；
    - outputs：{stage_key: output dict}，断点续跑时从 DB 恢复；
    - material：source_analysis 阶段装载的素材文本与结构化信息。
    """

    run_id: str
    mode: str = MODE_CREATIVE
    source_id: str | None = None
    article_id: str | None = None
    instruction: str = ""
    target_words: int = 3000
    style_rules: str = ""
    style_context: str = ""   # 风格画像（第九节：规则+语料片段，来自 StyleContextBuilder）
    provider_name: str = ""
    model: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    outputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    material: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    # 上下文预算（字符）；可被 config 覆盖
    budgets: dict[str, int] = field(default_factory=lambda: {
        "material_for_understand": 20000,
        "material_for_outline": 12000,
        "material_for_writing": 12000,
        "facts_for_writing": 6000,
        "previous_context": 4000,
        "article_for_review": 30000,
        "article_for_deai": 30000,
    })

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValidationError(f"未知生成模式: {self.mode}")

    # ---- 阶段输出 ----

    def output(self, stage_key: str) -> dict[str, Any]:
        output = self.outputs.get(stage_key)
        if output is None:
            raise ValidationError(f"阶段 {stage_key} 尚无输出（前置阶段未完成？）")
        return output

    def set_output(self, stage_key: str, output: dict[str, Any]) -> None:
        self.outputs[stage_key] = output

    def completed_stages(self) -> list[str]:
        return list(self.outputs.keys())

    # ---- 预算 ----

    def budget(self, name: str) -> int:
        return self.budgets.get(name, 8000)

    @staticmethod
    def truncate_with_note(text: str, max_chars: int, label: str = "素材") -> str:
        """截断并附说明（模型需要知道内容被截断，避免臆造结尾）。"""
        if len(text) <= max_chars:
            return text
        return (
            text[:max_chars]
            + f"\n\n[系统提示：{label}因上下文预算被截断，原始长度 {len(text)} 字符，"
              "请只基于以上内容工作，不要假设被截断部分的内容]"
        )
