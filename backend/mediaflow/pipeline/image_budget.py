"""图片本地化资源预算：集中定义默认值与解析逻辑（禁止魔法数字散落各处）。

预算用于单次 Pipeline 运行中的来源原图本地化：
- max_images：单次最多下载/本地化的图片数量；
- max_bytes_per_image：单张图片允许的最大字节数；
- max_total_bytes：全部图片累计允许的最大下载字节数；
- max_duration_seconds：图片本地化阶段的总耗时上限；
- max_concurrency：单任务同时下载图片的最大并发数。

预算耗尽时保留已成功本地化的图片，跳过剩余图片并记录原因，文章继续生成；
任何情况下都不会把远程 http(s) 图片 URL 回退写进正文。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ImageLocalizationBudget:
    max_images: int = 8
    max_bytes_per_image: int = 5 * 1024 * 1024  # 5MB
    max_total_bytes: int = 20 * 1024 * 1024  # 20MB
    max_duration_seconds: float = 45.0
    max_concurrency: int = 3


DEFAULT_IMAGE_BUDGET = ImageLocalizationBudget()

# 配置字段别名：兼容 API / 运行快照里更直观的命名
_FIELD_ALIASES: dict[str, str] = {
    "max_images": "max_images",
    "max_image_count": "max_images",
    "max_bytes_per_image": "max_bytes_per_image",
    "max_image_bytes": "max_bytes_per_image",
    "max_total_bytes": "max_total_bytes",
    "max_total_download_bytes": "max_total_bytes",
    "max_duration_seconds": "max_duration_seconds",
    "max_seconds": "max_duration_seconds",
    "max_concurrency": "max_concurrency",
    "max_concurrent_downloads": "max_concurrency",
}

_FIELDS = (
    "max_images",
    "max_bytes_per_image",
    "max_total_bytes",
    "max_duration_seconds",
    "max_concurrency",
)


def resolve_image_budget(raw: dict | None = None) -> ImageLocalizationBudget:
    """把运行配置里的 image_budget 解析为预算对象：非法值忽略、越界值钳制。"""
    if not isinstance(raw, dict):
        return DEFAULT_IMAGE_BUDGET
    values: dict[str, float | int] = {field: getattr(DEFAULT_IMAGE_BUDGET, field) for field in _FIELDS}
    for key, value in raw.items():
        field = _FIELD_ALIASES.get(str(key))
        if field is None or isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number != number or number < 0:  # NaN / 负数忽略
            continue
        if field == "max_duration_seconds":
            if number > 0:
                values[field] = float(number)
        elif field == "max_concurrency":
            values[field] = max(1, int(number))
        else:
            values[field] = int(number)
    return ImageLocalizationBudget(**values)  # type: ignore[arg-type]


def budget_to_dict(budget: ImageLocalizationBudget | None = None) -> dict:
    return asdict(budget or DEFAULT_IMAGE_BUDGET)


def human_bytes(value: int | float) -> str:
    """把字节数格式化为可读文本（进度/告警用）。"""
    size = float(value or 0)
    if size < 1024:
        return f"{int(size)}B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f}KB"
    return f"{size / (1024 * 1024):.1f}MB"
