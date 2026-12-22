"""图片本地化资源预算：集中定义默认值、硬上限与解析逻辑。

预算用于单次 Pipeline 运行中的来源原图本地化：
- max_images：单次最多下载/本地化的图片数量；
- max_bytes_per_image：单张图片允许的最大字节数；
- max_total_bytes：全部图片累计允许的最大下载字节数；
- max_duration_seconds：图片本地化阶段的总耗时上限；
- max_concurrency：单任务同时下载图片的最大并发数。

DEFAULT_* 是保守默认值；MAX_* 是系统级硬上限（唯一定义处，禁止其它文件重复定义）。
用户只能调低或在硬上限内适度调整；超过硬上限、非法类型的配置在 API 入口抛
ValidationError（422），运行时（旧运行快照 / 手工构造对象）一律 sanitize 到硬上限内，
保证单图/总量/数量/并发/耗时五道限制在下载阶段不可绕过。

小数规则：计数与字节字段向零取整（如 3.9 -> 3、2048.9 -> 2048）；耗时保留浮点。
预算耗尽时保留已成功本地化的图片，跳过剩余图片并记录原因，文章继续生成；
任何情况下都不会把远程 http(s) 图片 URL 回退写进正文。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from typing import Any

from mediaflow.core.errors import ValidationError

# 保守默认值（用户未配置时生效）
DEFAULT_MAX_IMAGES = 8
DEFAULT_MAX_BYTES_PER_IMAGE = 5 * 1024 * 1024  # 5MB
DEFAULT_MAX_TOTAL_BYTES = 20 * 1024 * 1024  # 20MB
DEFAULT_MAX_DURATION_SECONDS = 45.0
DEFAULT_MAX_CONCURRENCY = 3

# 硬上限：结合项目运行方式确定，全工程只在此处定义
# - 图片数：正文最多插入 6 张（MAX_ARTICLE_IMAGES），留出 4 倍以上素材余量；
# - 单图字节：与 asset_service.DEFAULT_MAX_DOWNLOAD_BYTES（25MB）对齐，避免底层先拒绝；
# - 总字节：默认 20MB 的 5 倍，单任务内存/磁盘占用有界；
# - 耗时：默认 45s 的约 6 倍（300s），仍受任务系统超时约束；
# - 并发：默认 3 的约 2.6 倍，避免对来源站点并发打满。
MAX_IMAGES = 32
MAX_BYTES_PER_IMAGE = 25 * 1024 * 1024  # 25MB
MAX_TOTAL_BYTES = 100 * 1024 * 1024  # 100MB
MAX_DURATION_SECONDS = 300.0
MAX_CONCURRENCY = 8


@dataclass(frozen=True)
class ImageLocalizationBudget:
    max_images: int = DEFAULT_MAX_IMAGES
    max_bytes_per_image: int = DEFAULT_MAX_BYTES_PER_IMAGE
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES
    max_duration_seconds: float = DEFAULT_MAX_DURATION_SECONDS
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY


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


@dataclass(frozen=True)
class _FieldSpec:
    minimum: int | float
    maximum: int | float
    integer: bool
    default: int | float

    @property
    def min_decimal(self) -> Decimal:
        return Decimal(str(self.minimum))

    @property
    def max_decimal(self) -> Decimal:
        return Decimal(str(self.maximum))


_FIELD_SPECS: dict[str, _FieldSpec] = {
    "max_images": _FieldSpec(1, MAX_IMAGES, True, DEFAULT_MAX_IMAGES),
    "max_bytes_per_image": _FieldSpec(1, MAX_BYTES_PER_IMAGE, True, DEFAULT_MAX_BYTES_PER_IMAGE),
    "max_total_bytes": _FieldSpec(1, MAX_TOTAL_BYTES, True, DEFAULT_MAX_TOTAL_BYTES),
    "max_duration_seconds": _FieldSpec(0.01, MAX_DURATION_SECONDS, False, DEFAULT_MAX_DURATION_SECONDS),
    "max_concurrency": _FieldSpec(1, MAX_CONCURRENCY, True, DEFAULT_MAX_CONCURRENCY),
}


def _safe_repr(value: Any) -> str:
    """错误信息里截断用户输入，避免超长/超大对象撑爆日志与响应。"""
    try:
        return repr(value)[:80]
    except Exception:  # noqa: BLE001 - 只用于错误展示
        return "<unrepresentable>"


def _parse_number(value: Any) -> Decimal | None:
    """把合法数字输入转成 Decimal；bool / NaN / Infinity / 非数字一律返回 None。

    Decimal(str(...)) 避免 float(10**1000) 之类的 OverflowError，也避免先转 float
    造成精度丢失；范围检查在 Decimal 上完成，转成 int/float 时已确定落在硬上限内。
    """
    if isinstance(value, bool) or value is None:
        return None
    if not isinstance(value, (int, float, Decimal, str)):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _coerce(field: str, value: Any, *, strict: bool) -> int | float:
    """按字段规格校验单个值；strict 抛 ValidationError，非 strict 回退/钳制。"""
    spec = _FIELD_SPECS[field]
    number = _parse_number(value)
    if number is None:
        if strict:
            raise ValidationError(f"image_budget.{field} 必须是有限数字（收到 {_safe_repr(value)}）")
        return spec.default
    if number < 0:
        if strict:
            raise ValidationError(f"image_budget.{field} 不能为负数（收到 {_safe_repr(value)}）")
        return spec.default
    if number < spec.min_decimal:
        if strict:
            raise ValidationError(f"image_budget.{field} 必须至少为 {spec.minimum}")
        return spec.default
    if number > spec.max_decimal:
        if strict:
            raise ValidationError(f"image_budget.{field} 超出硬上限 {spec.maximum}（收到 {_safe_repr(value)}）")
        return spec.maximum
    if spec.integer:
        # 已确认非负且在硬上限内，int() 对 Decimal 向零取整，不会溢出
        return int(number)
    return float(number)


def _pick_alias_values(raw: dict, *, strict: bool) -> dict[str, Any]:
    """把别名字段归并到规范字段；冲突时规范名优先，严格模式直接报错。

    排序后比较，保证处理结果与 dict 的插入顺序无关（确定性）。
    """
    grouped: dict[str, dict[str, Any]] = {field: {} for field in _FIELD_SPECS}
    for key, value in raw.items():
        field = _FIELD_ALIASES.get(str(key))
        if field is not None:
            grouped[field][str(key)] = value

    picked: dict[str, Any] = {}
    for field, entries in grouped.items():
        if not entries:
            continue
        ordered = sorted(entries.items())  # 按字段名排序，结果与插入顺序无关
        normalized = [_coerce(field, value, strict=False) for _, value in ordered]
        conflict = any(left != right for left, right in pairwise(normalized))
        canonical = field in entries
        if conflict and strict:
            names = "、".join(name for name, _ in ordered)
            raise ValidationError(
                f"image_budget 别名字段冲突：{names} 都指向 {field}，请只保留一个（规范字段名 {field} 优先）"
            )
        picked[field] = entries[field] if canonical else ordered[0][1]
    return picked


def resolve_image_budget(raw: dict | None = None, *, strict: bool = True) -> ImageLocalizationBudget:
    """把运行配置里的 image_budget 解析为预算对象。

    strict=True（API 入口）：非法值抛 ValidationError（422），不静默使用不合理预算；
    strict=False（旧快照 / 运行时）：非法值回退默认、超硬上限钳制，绝不抛异常。
    未知字段一律忽略，不影响预算；别名冲突按规范字段名优先并在严格模式报错。
    """
    if raw is None:
        return DEFAULT_IMAGE_BUDGET
    if not isinstance(raw, dict):
        if strict:
            raise ValidationError(f"image_budget 必须是对象（收到 {_safe_repr(raw)}）")
        return DEFAULT_IMAGE_BUDGET

    picked = _pick_alias_values(raw, strict=strict)
    values = {
        field: _coerce(field, picked[field], strict=strict) if field in picked else spec.default
        for field, spec in _FIELD_SPECS.items()
    }
    return ImageLocalizationBudget(**values)  # type: ignore[arg-type]


def sanitize_image_budget(value: Any) -> ImageLocalizationBudget:
    """运行时兜底：dict、旧快照、手工构造的预算对象都收敛到硬上限内，永不抛异常。"""
    if isinstance(value, ImageLocalizationBudget):
        raw: Any = asdict(value)
    elif isinstance(value, dict):
        raw = value
    else:
        return DEFAULT_IMAGE_BUDGET
    try:
        return resolve_image_budget(raw, strict=False)
    except Exception:  # noqa: BLE001 - 损坏的旧快照不能让运行中的任务 500
        return DEFAULT_IMAGE_BUDGET


def budget_to_dict(budget: ImageLocalizationBudget | None = None) -> dict:
    """对外快照/统计一律输出经过硬上限收敛的预算。"""
    return asdict(sanitize_image_budget(budget))


def human_bytes(value: int | float) -> str:
    """把字节数格式化为可读文本（进度/告警用）。"""
    size = float(value or 0)
    if size < 1024:
        return f"{int(size)}B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f}KB"
    return f"{size / (1024 * 1024):.1f}MB"
