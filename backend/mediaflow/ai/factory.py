"""Provider 工厂：按设置里的 ai 配置构建对应 Provider。"""

from __future__ import annotations

from mediaflow.ai.anthropic_provider import AnthropicProvider
from mediaflow.ai.base import AIProvider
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


def build_provider(ai_config: dict) -> AIProvider:
    """从业务设置（settings:ai）构建 Provider；未知/缺字段抛 ValidationError。"""
    name = (ai_config or {}).get("provider", "mock")
    section = (ai_config or {}).get(name, {}) or {}
    timeout = int((ai_config or {}).get("timeout_seconds", 120))

    if name == "mock":
        return MockProvider()
    if name == "openai":
        return OpenAIProvider(
            api_key=str(section.get("api_key") or ""),
            model=str(section.get("model") or "gpt-4o-mini"),
            base_url=str(section.get("base_url") or "https://api.openai.com/v1"),
            timeout_seconds=timeout,
        )
    if name == "anthropic":
        return AnthropicProvider(
            api_key=str(section.get("api_key") or ""),
            model=str(section.get("model") or "claude-sonnet-4-20250514"),
            base_url=str(section.get("base_url") or "https://api.anthropic.com"),
            timeout_seconds=timeout,
        )
    if name == "openai_compatible":
        base_url = str(section.get("base_url") or "")
        if not base_url:
            raise ValidationError("OpenAI-Compatible Provider 必须配置 base_url")
        return OpenAICompatibleProvider(
            api_key=str(section.get("api_key") or ""),
            model=str(section.get("model") or ""),
            base_url=base_url,
            timeout_seconds=timeout,
        )
    raise ValidationError(f"未知 AI Provider: {name}")
