"""统一风格继承解析（Phase 1）。

优先级（从高到低）：
1. 单篇文章显式配置（article_override 参数 / config.article_overrides[article_id]）；
2. 作者全局显式配置（含作者按平台/文章类型显式覆盖；仅取用户显式设置的非空值）；
3. 文章类型默认风格基线（来自 pipeline/article_types.py 的 default_style_baseline）。

关键约束：
- 只继承用户显式设置的值：系统默认值（空字符串）绝不进入 author_explicit_style；
- 类型默认基线可独立获取（type_default_style），与用户显式值、最终生效值分开返回；
- faithful 模式不强制应用类型表达基线：effective_style 只保留用户显式表达偏好；
- 固定开场白/结尾/签名仍沿用现有 branding 确定性注入，本模块不改变其行为；
- 本阶段只提供解析能力，不接入新的 Prompt/模板逻辑。
"""

from __future__ import annotations

from typing import Any

from mediaflow.branding.config import (
    SETTING_AUTHOR_BRAND,
    _type_override_patch,
    clean_author_brand,
)
from mediaflow.pipeline.article_types import (
    STYLE_FIELDS,
    default_style_baseline,
    extract_explicit_style,
    normalize_article_type,
    resolve_article_type,
)
from mediaflow.style.layered_config import (
    SETTING_STYLE_CONFIG,
    clean_style_config,
    resolve_layered_style,
)

__all__ = ["resolve_effective_style", "load_effective_style"]


def _article_override_patch(config: dict, article_id: str | None) -> dict:
    if not article_id:
        return {}
    bucket = config.get("article_overrides")
    if not isinstance(bucket, dict):
        return {}
    patch = bucket.get(article_id)
    return patch if isinstance(patch, dict) else {}


def resolve_effective_style(
    config: dict | None = None,
    *,
    article_type: str = "",
    platform: str | None = None,
    article_id: str | None = None,
    article_override: dict | None = None,
    mode: str = "creative",
    style_config: dict | None = None,
    reference_profile: dict | None = None,
) -> dict[str, Any]:
    """解析一次文章生成/预览的结构化风格继承结果（不读数据库、无副作用）。

    返回字段：
    - article_type：归一化后的文章类型（已知为 canonical；未知保留原值；空为 ""）；
    - type_default_style：文章类型默认风格基线（未知/未指定为空字典）；
    - author_explicit_style：作者显式设置的结构化风格（全局 + 平台/类型显式覆盖）；
    - article_override_style：单篇文章显式覆盖的结构化风格；
    - effective_style：最终生效风格（faithful 模式不含类型默认基线）；
    - mode：生成模式；
    - sources：每个字段最终来源（article_override/author_explicit/各分层/unset）；
    - layered_style：全局作者/平台/文章类型/组合/用户规则/范文学习的解析结果；
    - emoji_max：分层配置里的整篇 Emoji 上限（仍受 emoji_level 上限约束）；
    - faithful / type_baseline_applied：模式与基线应用标记。
    """
    raw_config = config if isinstance(config, dict) else {}
    normalized_mode = (mode or "creative").strip().lower() or "creative"
    faithful = normalized_mode == "faithful"

    resolution = resolve_article_type(article_type)
    canonical_type = resolution.canonical_key
    normalized_type = normalize_article_type(article_type)

    # 类型默认基线（仅已知类型；未知类型为空，绝不映射成不相关类型基线）
    type_default_style = default_style_baseline(canonical_type) if canonical_type else {}

    # 独立分层风格配置：全局作者 / 平台 / 文章类型 / 组合 / 用户规则 / 范文学习。
    # 未传 style_config 时仍读取内置默认配置；旧调用方（无平台）行为与类型基线一致。
    layered = resolve_layered_style(
        style_config if style_config is not None else clean_style_config(None),
        platform=platform,
        article_type=canonical_type or normalized_type,
        mode=normalized_mode,
        reference_profile=reference_profile,
    )

    # 作者层显式配置：全局 → 平台覆盖 → 文章类型覆盖（仅显式非空值）
    author_explicit: dict[str, str] = extract_explicit_style(raw_config)
    if platform:
        platform_patch = (raw_config.get("platform_overrides") or {}).get(platform)
        author_explicit.update(extract_explicit_style(platform_patch))
    if normalized_type:
        type_patch = _type_override_patch(raw_config, normalized_type)
        author_explicit.update(extract_explicit_style(type_patch))

    # 单篇显式覆盖：显式参数优先于配置里的 article_overrides
    if isinstance(article_override, dict):
        article_override_style = extract_explicit_style(article_override)
    else:
        article_override_style = extract_explicit_style(
            _article_override_patch(raw_config, article_id)
        )

    layered_fields = dict(layered.get("style_fields") or {})
    if faithful:
        effective: dict[str, str] = {**layered_fields, **author_explicit, **article_override_style}
        type_baseline_applied = False
    else:
        effective = {
            **layered_fields,
            **author_explicit,
            **article_override_style,
        }
        type_baseline_applied = bool(type_default_style)

    source_alias = {
        "article_type": "type_default",
        "platform": "platform_default",
        "combination": "combination_default",
        "global_author": "global_author",
        "user_rules": "user_rule",
        "learned_reference": "learned_reference",
    }
    layered_sources = layered.get("sources") or {}
    sources: dict[str, str] = {}
    for field in STYLE_FIELDS:
        if field in article_override_style:
            sources[field] = "article_override"
        elif field in author_explicit:
            sources[field] = "author_explicit"
        elif field in layered_sources:
            sources[field] = source_alias.get(layered_sources[field], layered_sources[field])
        else:
            sources[field] = "unset"

    return {
        "article_type": normalized_type,
        "type_default_style": type_default_style,
        "author_explicit_style": author_explicit,
        "article_override_style": article_override_style,
        "effective_style": effective,
        "mode": normalized_mode,
        "faithful": faithful,
        "type_baseline_applied": type_baseline_applied,
        "sources": sources,
        "layered_style": layered,
        "emoji_max": layered.get("emoji_max"),
    }


async def load_effective_style(
    settings_service,
    *,
    article_type: str = "",
    platform: str | None = None,
    article_id: str | None = None,
    article_override: dict | None = None,
    mode: str = "creative",
    style_config: dict | None = None,
    reference_profile: dict | None = None,
) -> dict[str, Any]:
    """从 settings.author_brand / settings.style_config 读取配置并解析风格继承结果。"""
    stored = await settings_service.get(SETTING_AUTHOR_BRAND)
    config = clean_author_brand(stored) if isinstance(stored, dict) else {}
    resolved_style_config = style_config
    if resolved_style_config is None:
        stored_style_config = await settings_service.get(SETTING_STYLE_CONFIG)
        resolved_style_config = (
            clean_style_config(stored_style_config)
            if isinstance(stored_style_config, dict)
            else clean_style_config(None)
        )
    return resolve_effective_style(
        config,
        article_type=article_type,
        platform=platform,
        article_id=article_id,
        article_override=article_override,
        mode=mode,
        style_config=resolved_style_config,
        reference_profile=reference_profile,
    )
