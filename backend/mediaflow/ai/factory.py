"""Provider 工厂：按设置里的 ai 配置构建对应 Provider。"""

from __future__ import annotations

from mediaflow.ai.anthropic_provider import AnthropicProvider
from mediaflow.ai.base import AIProvider
from mediaflow.ai.config import PROVIDER_KINDS, resolve_provider_entry
from mediaflow.ai.mock import MockProvider
from mediaflow.ai.openai_provider import OpenAICompatibleProvider, OpenAIProvider
from mediaflow.core.errors import ValidationError

PROVIDER_NAMES = ("mock", "openai", "anthropic", "openai_compatible")

PROVIDER_INFO = [
    {"name": "mock", "label": "Mock（离线演示）",
     "requires_key": False, "requires_base_url": False, "default_model": "mock-1"},
    {"name": "openai", "label": "OpenAI",
     "requires_key": True, "requires_base_url": False, "default_model": "gpt-4o-mini"},
    {"name": "anthropic", "label": "Anthropic",
     "requires_key": True, "requires_base_url": False, "default_model": "claude-sonnet-4-20250514"},
    {"name": "openai_compatible", "label": "OpenAI-Compatible（自定义接口）",
     "requires_key": True, "requires_base_url": True, "default_model": ""},
]


def provider_registry_info() -> list[dict]:
    return PROVIDER_INFO


def _resolve_model(section: dict, default: str = "") -> str:
    """当前生效模型：优先 section.model，缺失时回退到 models 列表第一个，最后用默认值。

    兼容「一个 API 配置多个模型」的新数据结构：model 是当前选中项，models 是
    该接口下已配置的候选模型列表。
    """
    model = str(section.get("model") or "").strip()
    if model:
        return model
    models = section.get("models")
    if isinstance(models, list):
        for item in models:
            if isinstance(item, str) and item.strip():
                return item.strip()
    return default


def _assert_known_kind(cfg: dict) -> None:
    """未知类型明确报错：不能因为兼容规范化而悄悄变成 openai_compatible。"""
    providers = cfg.get("providers")
    if isinstance(providers, list):
        entries = [p for p in providers if isinstance(p, dict)]
        active = str(cfg.get("active_provider_id") or "")
        legacy = str(cfg.get("provider") or "")
        target = next((p for p in entries if str(p.get("id")) == active), None)
        if target is None:
            target = next(
                (p for p in entries if str(p.get("id")) == legacy or str(p.get("kind")) == legacy),
                None,
            )
        if target is None:
            target = entries[0] if entries else None
        if target is not None:
            kind = str(target.get("kind") or target.get("id") or "")
            if kind not in PROVIDER_KINDS:
                raise ValidationError(
                    f"不支持的供应商类型: {kind or '(空)'}（可选 {' / '.join(PROVIDER_KINDS)}）"
                )
            return
    kind = str(cfg.get("provider") or "")
    if kind and kind not in PROVIDER_KINDS:
        raise ValidationError(f"不支持的供应商类型: {kind}")


def build_provider(ai_config: dict) -> AIProvider:
    """从业务设置（settings:ai）构建 Provider；支持多供应商列表与旧固定槽位结构。"""
    cfg = ai_config or {}
    _assert_known_kind(cfg)
    entry = resolve_provider_entry(cfg)
    kind = str(entry.get("kind") or entry.get("id") or "mock")
    raw_timeout = cfg.get("timeout_seconds", 120)
    try:
        timeout = float(raw_timeout) if raw_timeout else 120.0
    except (TypeError, ValueError):
        timeout = 120.0

    if kind == "mock":
        return MockProvider(model=_resolve_model(entry, "mock-1"))
    if kind == "openai":
        return OpenAIProvider(
            api_key=str(entry.get("api_key") or ""),
            model=_resolve_model(entry, "gpt-4o-mini"),
            base_url=str(entry.get("base_url") or "https://api.openai.com/v1"),
            timeout_seconds=timeout,
        )
    if kind == "anthropic":
        return AnthropicProvider(
            api_key=str(entry.get("api_key") or ""),
            model=_resolve_model(entry, "claude-sonnet-4-20250514"),
            base_url=str(entry.get("base_url") or "https://api.anthropic.com"),
            timeout_seconds=timeout,
        )
    if kind == "openai_compatible":
        base_url = str(entry.get("base_url") or "")
        if not base_url:
            label = str(entry.get("name") or entry.get("id") or "OpenAI-Compatible")
            raise ValidationError(f"供应商「{label}」必须配置 base_url")
        return OpenAICompatibleProvider(
            api_key=str(entry.get("api_key") or ""),
            model=_resolve_model(entry, ""),
            base_url=base_url,
            timeout_seconds=timeout,
        )
    raise ValidationError(f"未知 AI Provider: {kind}")
