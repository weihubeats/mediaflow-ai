"""字数策略：默认自由写作，只有明确要求时才启用柔性字数约束。

- free（默认）：不向模型传递固定目标字数，也不按预算均摊章节篇幅；字数在质量检查里
  只作为统计信息，绝不触发压缩/扩写或额外模型调用。
- target：用户明确指定目标字数，柔性参考（内容完整与信息密度优先）。
- range：用户明确指定字数范围，柔性范围（低于/超出都只提示，不机械截断）。
- platform_limit：发布平台存在硬性字数上限，超出会阻断发布（唯一可阻断的字数条件）。

旧配置里的 `target_words` 仍然保留（用于 UI/统计/预检提示），但在 free 模式下不再是约束。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

FREE = "free"
TARGET = "target"
RANGE = "range"
PLATFORM_LIMIT = "platform_limit"
WORD_MODES = (FREE, TARGET, RANGE, PLATFORM_LIMIT)

# 平台硬性上限（仅在显式选择 platform_limit 时生效；X 长文以线程发布，不在此强制）
PLATFORM_WORD_LIMITS: dict[str, int] = {
    "x": 280,
    "twitter": 280,
    "weibo": 2000,
}

FREE_GUIDANCE = (
    "篇幅：不限字数。根据素材丰富程度、主题复杂度与内容完整性自然决定篇幅；"
    "不要为凑字数扩写，也不要为压缩删减必要的事实、技术细节与作者观点。"
)


@dataclass(frozen=True)
class WordPolicy:
    mode: str = FREE
    target: int = 0
    minimum: int = 0
    maximum: int = 0
    source: str = "default"

    @property
    def enforced(self) -> bool:
        return self.mode in (TARGET, RANGE, PLATFORM_LIMIT)

    @property
    def hard_maximum(self) -> int:
        return self.maximum if self.mode == PLATFORM_LIMIT else 0

    def guidance(self) -> str:
        """给规划/写作/修订阶段的篇幅说明；free 模式不出现任何数字。"""
        if self.mode == TARGET and self.target > 0:
            return (
                f"目标篇幅：约 {self.target} 字（柔性参考，内容完整与信息密度优先；"
                "超出但没有冗余可保留，明显不足时只补确有缺失的论据）"
            )
        if self.mode == RANGE and self.maximum > 0:
            low = max(0, self.minimum)
            return (
                f"目标篇幅：约 {low}～{self.maximum} 字（柔性范围；低于下限但内容完整可保留，"
                "超出上限但没有重复解释也可保留）"
            )
        if self.mode == PLATFORM_LIMIT and self.maximum > 0:
            return (
                f"平台字数上限：{self.maximum} 字以内（硬性发布限制；超限时优先删除重复与冗余，"
                "不得删除必要事实、技术细节与作者观点）"
            )
        return FREE_GUIDANCE

    def section_guidance(self, budget: int) -> str:
        """单章篇幅说明：free 模式不设预算。"""
        if not self.enforced or budget <= 0:
            return "本章篇幅：按内容需要，不设固定字数"
        return f"本章篇幅：约 {budget} 字（柔性参考，按内容完整性取舍）"

    def section_budget(self, fallback: int) -> int:
        if not self.enforced:
            return 0
        return max(0, int(fallback))

    def allows(self, words: int) -> bool:
        """仅用于硬性平台上限判断；其余模式永远返回 True（不阻断）。"""
        if self.mode != PLATFORM_LIMIT or self.maximum <= 0:
            return True
        return words <= self.maximum

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "target": self.target,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "source": self.source,
            "enforced": self.enforced,
            "guidance": self.guidance(),
        }


def resolve_word_policy(config: Any, *, platform: str = "") -> WordPolicy:
    """从 TaskConfig 解析字数策略；默认 free，即使存在 target_words 也不强制。"""
    mode = str(getattr(config, "word_mode", "") or "").strip().lower()
    if mode not in WORD_MODES:
        mode = FREE
    target = int(getattr(config, "target_words", 0) or 0)
    word_min = int(getattr(config, "word_min", 0) or 0)
    word_max = int(getattr(config, "word_max", 0) or 0)
    platform_key = (platform or str(getattr(config, "platform", "") or "")).strip().lower()

    if mode == TARGET:
        if target > 0:
            return WordPolicy(mode=TARGET, target=target, source="user")
        return WordPolicy(mode=FREE, source="fallback")
    if mode == RANGE:
        low = word_min if word_min > 0 else max(0, int(target * 0.85))
        high = word_max if word_max > 0 else int(target * 1.15)
        if high <= 0 and low <= 0:
            return WordPolicy(mode=FREE, source="fallback")
        if high and low and high < low:
            low, high = high, low
        return WordPolicy(mode=RANGE, minimum=low, maximum=high, source="user")
    if mode == PLATFORM_LIMIT:
        limit = PLATFORM_WORD_LIMITS.get(platform_key) or word_max or 0
        if limit > 0:
            return WordPolicy(mode=PLATFORM_LIMIT, maximum=limit, source="platform")
        return WordPolicy(mode=FREE, source="fallback")
    return WordPolicy(mode=FREE, target=target, source="default")
