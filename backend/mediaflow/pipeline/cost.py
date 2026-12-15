"""模型价格表与费用估算（Prompt 03）。

价格表由用户在设置中配置（settings:pricing），结构：
{
  "default_currency": "USD",
  "models": {
    "openai": {"gpt-4o-mini": {"input_per_million": 0.15, "output_per_million": 0.6}},
    "anthropic": {"claude-sonnet-4-20250514": {"input_per_million": 3, "output_per_million": 15, "currency": "USD"}}
  }
}

没有配置对应 provider/model 的价格时返回 (None, "")——绝不使用统一默认价格虚构成本。
"""

from __future__ import annotations

from typing import Any

PRICE_UNIT = 1_000_000


def _clean_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if number >= 0 else None
    if isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
        return number if number >= 0 else None
    return None


def normalize_price_entry(raw: Any) -> dict | None:
    """校验单条模型价格；缺少输入或输出单价则视为未配置。"""
    if not isinstance(raw, dict):
        return None
    input_price = _clean_number(raw.get("input_per_million"))
    output_price = _clean_number(raw.get("output_per_million"))
    if input_price is None or output_price is None:
        return None
    currency = str(raw.get("currency") or "").strip().upper()[:8]
    return {
        "input_per_million": input_price,
        "output_per_million": output_price,
        "currency": currency,
    }


def normalize_pricing(raw: Any) -> dict:
    """归一化整份价格表（丢弃非法条目，保留可识别结构）。"""
    if not isinstance(raw, dict):
        return {"default_currency": "USD", "models": {}}
    default_currency = str(raw.get("default_currency") or "USD").strip().upper()[:8] or "USD"
    models_raw = raw.get("models")
    models: dict[str, dict[str, dict]] = {}
    if isinstance(models_raw, dict):
        for provider, model_map in models_raw.items():
            if not isinstance(model_map, dict):
                continue
            provider_key = str(provider or "").strip()
            if not provider_key:
                continue
            cleaned_models: dict[str, dict] = {}
            for model, entry in model_map.items():
                model_key = str(model or "").strip()
                normalized = normalize_price_entry(entry)
                if model_key and normalized:
                    cleaned_models[model_key] = normalized
            if cleaned_models:
                models[provider_key] = cleaned_models
    return {"default_currency": default_currency, "models": models}


def validate_pricing(raw: Any) -> dict:
    """设置更新时的严格校验：非法条目直接报错（避免用户以为价格已生效）。"""
    if not isinstance(raw, dict):
        raise ValueError("价格表必须是对象")
    models_raw = raw.get("models", {})
    if not isinstance(models_raw, dict):
        raise ValueError("pricing.models 必须是 {provider: {model: {input_per_million, output_per_million}}}")
    cleaned: dict[str, dict[str, dict]] = {}
    for provider, model_map in models_raw.items():
        provider_key = str(provider or "").strip()
        if not provider_key:
            continue
        if not isinstance(model_map, dict):
            raise ValueError(f"provider {provider_key} 的价格配置必须是对象")
        cleaned_models: dict[str, dict] = {}
        for model, entry in model_map.items():
            model_key = str(model or "").strip()
            if not model_key:
                continue
            if not isinstance(entry, dict):
                raise ValueError(f"{provider_key}/{model_key} 的价格条目必须是对象")
            input_price = _clean_number(entry.get("input_per_million"))
            output_price = _clean_number(entry.get("output_per_million"))
            if input_price is None or output_price is None:
                raise ValueError(
                    f"{provider_key}/{model_key} 需要填写非负的 input_per_million 与 output_per_million"
                )
            currency = str(entry.get("currency") or "").strip().upper()[:8]
            cleaned_models[model_key] = {
                "input_per_million": input_price,
                "output_per_million": output_price,
                "currency": currency,
            }
        if cleaned_models:
            cleaned[provider_key] = cleaned_models
    default_currency = str(raw.get("default_currency") or "USD").strip().upper()[:8] or "USD"
    return {"default_currency": default_currency, "models": cleaned}


def lookup_price(pricing: Any, provider: str, model: str) -> dict | None:
    """按 provider + model 查价格；未配置返回 None。"""
    normalized = normalize_pricing(pricing)
    provider_key = str(provider or "").strip()
    model_key = str(model or "").strip()
    if not provider_key or not model_key:
        return None
    entry = (normalized["models"].get(provider_key) or {}).get(model_key)
    if not entry:
        return None
    currency = entry.get("currency") or normalized.get("default_currency") or "USD"
    return {
        "input_per_million": entry["input_per_million"],
        "output_per_million": entry["output_per_million"],
        "currency": currency,
    }


def compute_cost(
    pricing: Any,
    provider: str,
    model: str,
    input_tokens: int | None,
    output_tokens: int | None,
) -> tuple[float | None, str]:
    """计算单次调用费用；未配置价格返回 (None, "")。"""
    price = lookup_price(pricing, provider, model)
    if price is None:
        return None, ""
    tokens_in = int(input_tokens or 0)
    tokens_out = int(output_tokens or 0)
    cost = (
        tokens_in / PRICE_UNIT * price["input_per_million"]
        + tokens_out / PRICE_UNIT * price["output_per_million"]
    )
    return round(cost, 8), str(price["currency"] or "")
