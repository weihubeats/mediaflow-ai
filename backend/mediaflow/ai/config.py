"""AI 配置（settings:ai）规范化：多供应商列表 + 当前生效切换 + 旧结构兼容。

结构（规范形态）：
{
  "active_provider_id": "mock" | "<provider id>",
  "provider": "mock" | "openai" | "anthropic" | "openai_compatible",  # 兼容旧读取方
  "timeout_seconds": 120,
  "providers": [
    {"id": "deepseek", "name": "DeepSeek", "kind": "openai_compatible",
     "api_key": "...", "base_url": "...", "model": "...", "models": ["..."]},
  ],
  # 兼容旧结构（由 providers 镜像得到，旧脚本/测试仍可读写 openai/anthropic/openai_compatible）
  "openai": {...}, "anthropic": {...}, "openai_compatible": {...}
}

旧结构（只有 provider + 三个固定 section）读取时自动派生为 providers 列表，
因此升级无需数据迁移；写回时统一保存为规范形态。
"""

from __future__ import annotations

from copy import deepcopy

from mediaflow.core.errors import ValidationError

PROVIDER_KINDS = ("mock", "openai", "anthropic", "openai_compatible")
LEGACY_KINDS = ("openai", "anthropic", "openai_compatible")

DEFAULT_PROVIDER_NAMES = {
    "mock": "Mock 离线演示",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "openai_compatible": "OpenAI 兼容接口",
}
DEFAULT_PROVIDER_MODELS = {
    "mock": "mock-1",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-4-20250514",
    "openai_compatible": "",
}
MOCK_ENTRY = {
    "id": "mock",
    "name": "Mock 离线演示",
    "kind": "mock",
    "api_key": "",
    "base_url": "",
    "model": "mock-1",
    "models": [],
}

_OMIT = object()


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}****{value[-4:]}"


def _clean_models(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if text and text not in out:
            out.append(text)
    return out


def normalize_entry(raw: dict, *, default_id: str = "") -> dict:
    """规范化单条供应商配置：补齐 id/name/kind，model 必须包含在 models 列表内。"""
    kind = str(raw.get("kind") or raw.get("provider") or "").strip()
    if kind not in PROVIDER_KINDS:
        kind = "openai_compatible"
    if kind == "mock":
        return dict(MOCK_ENTRY)
    entry_id = str(raw.get("id") or "").strip() or default_id or kind
    name = str(raw.get("name") or "").strip() or DEFAULT_PROVIDER_NAMES.get(kind, kind)
    models = _clean_models(raw.get("models"))
    model = str(raw.get("model") or "").strip()
    if not model:
        model = models[0] if models else DEFAULT_PROVIDER_MODELS.get(kind, "")
    if model and model not in models:
        models.insert(0, model)
    return {
        "id": entry_id,
        "name": name,
        "kind": kind,
        "api_key": str(raw.get("api_key") or ""),
        "base_url": str(raw.get("base_url") or ""),
        "model": model,
        "models": models,
    }


def _legacy_entries(raw: dict) -> list[dict]:
    """从旧结构三个固定 section 派生供应商列表（id 与 kind 同名，保证旧脚本可继续编辑）。"""
    entries: list[dict] = []
    for kind in LEGACY_KINDS:
        section = raw.get(kind)
        section = section if isinstance(section, dict) else {}
        if kind == "openai_compatible" and not any(
            section.get(field) for field in ("api_key", "base_url", "model", "models")
        ):
            # 旧结构里完全没配置过的 openai_compatible 空槽位不派生成条目，
            # 避免前端校验「兼容接口必须填 Base URL」被空条目永久拦住
            continue
        entries.append(
            normalize_entry(
                {
                    "id": kind,
                    "name": DEFAULT_PROVIDER_NAMES[kind],
                    "kind": kind,
                    "api_key": section.get("api_key", ""),
                    "base_url": section.get("base_url", ""),
                    "model": section.get("model", ""),
                    "models": section.get("models", []),
                },
                default_id=kind,
            )
        )
    return entries


def _dedupe_ids(entries: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for entry in entries:
        base = str(entry.get("id") or entry.get("kind") or "provider")
        if base == "mock":
            base = "provider"
        entry_id = base
        suffix = 2
        while entry_id in seen:
            entry_id = f"{base}-{suffix}"
            suffix += 1
        seen.add(entry_id)
        clone = dict(entry)
        clone["id"] = entry_id
        out.append(clone)
    return out


def _build_canonical(providers: list[dict], active_id: str, timeout: object) -> dict:
    entries = _dedupe_ids([normalize_entry(p) for p in providers if isinstance(p, dict)])
    active_entry = None
    if active_id != "mock":
        active_entry = next((p for p in entries if p["id"] == active_id), None)
        if active_entry is None:
            active_id = entries[0]["id"] if entries else "mock"
            active_entry = entries[0] if entries else None
    legacy: dict[str, dict] = {}
    for kind in LEGACY_KINDS:
        target = next((p for p in entries if p["id"] == kind), None)
        if target is None and active_entry is not None and active_entry["kind"] == kind:
            target = active_entry
        if target is None:
            target = next((p for p in entries if p["kind"] == kind), None)
        if target is None:
            target = normalize_entry({"id": kind, "kind": kind})
        legacy[kind] = {
            "api_key": target["api_key"],
            "base_url": target["base_url"],
            "model": target["model"],
            "models": list(target["models"]),
        }
    provider_kind = (
        "mock" if active_id == "mock" or active_entry is None else active_entry["kind"]
    )
    return {
        "active_provider_id": active_id,
        "provider": provider_kind,
        "timeout_seconds": timeout,
        "providers": entries,
        **legacy,
    }


def normalize_ai_config(raw: dict | None) -> dict:
    """把存储/临时配置规范化为多供应商结构（兼容旧结构，幂等）。"""
    cfg = raw if isinstance(raw, dict) else {}
    timeout = cfg.get("timeout_seconds", 120)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
        timeout = 120

    has_providers = isinstance(cfg.get("providers"), list)
    if has_providers:
        raw_entries = [p for p in cfg["providers"] if isinstance(p, dict)]
        # 过滤掉 mock 伪条目（Mock 是内置选项，不进入用户供应商列表）
        entries = [
            normalize_entry(p)
            for p in raw_entries
            if str(p.get("kind") or p.get("id") or "") != "mock"
        ]
        active = str(cfg.get("active_provider_id") or "").strip()
        if active == "mock":
            pass
        elif not active:
            legacy = str(cfg.get("provider") or "").strip()
            if legacy == "mock":
                active = "mock"
            else:
                match = next(
                    (
                        p["id"]
                        for p in entries
                        if p["id"] == legacy or p["kind"] == legacy
                    ),
                    None,
                )
                active = match or (entries[0]["id"] if entries else "mock")
        else:
            # active_provider_id 可能失效（供应商被删除）：回退到 provider 匹配或第一条
            ids = {p["id"] for p in entries}
            if active not in ids:
                legacy = str(cfg.get("provider") or "").strip()
                match = next(
                    (
                        p["id"]
                        for p in entries
                        if p["id"] == legacy or p["kind"] == legacy
                    ),
                    None,
                )
                active = match or (entries[0]["id"] if entries else "mock")
    else:
        entries = _legacy_entries(cfg)
        legacy_provider = str(cfg.get("provider") or "mock").strip() or "mock"
        if legacy_provider == "mock":
            active = "mock"
        else:
            match = next(
                (
                    p["id"]
                    for p in entries
                    if p["id"] == legacy_provider or p["kind"] == legacy_provider
                ),
                None,
            )
            active = match or (entries[0]["id"] if entries else "mock")
    return _build_canonical(entries, active, timeout)


def resolve_provider_entry(ai_config: dict | None) -> dict:
    """返回当前生效的供应商条目（含 mock 内置条目），用于构建 Provider 与展示。"""
    cfg = ai_config if isinstance(ai_config, dict) else {}
    active_id = str(cfg.get("active_provider_id") or "").strip()
    if active_id == "mock":
        return dict(MOCK_ENTRY)
    providers = cfg.get("providers")
    if isinstance(providers, list) and providers:
        entries = [p for p in providers if isinstance(p, dict)]
        if active_id:
            for entry in entries:
                if str(entry.get("id")) == active_id:
                    return normalize_entry(entry)
        legacy = str(cfg.get("provider") or "").strip()
        if legacy == "mock":
            return dict(MOCK_ENTRY)
        for entry in entries:
            if str(entry.get("id")) == legacy or str(entry.get("kind")) == legacy:
                return normalize_entry(entry)
        if entries:
            return normalize_entry(entries[0])
    # 纯旧结构（没有 providers 列表）
    name = str(cfg.get("provider") or "mock").strip() or "mock"
    if name == "mock":
        return dict(MOCK_ENTRY)
    section = cfg.get(name)
    section = section if isinstance(section, dict) else {}
    return normalize_entry({"id": name, "kind": name, **section}, default_id=name)


def resolve_ai_config_secrets(patch: dict | None, saved: dict | None) -> dict:
    """临时配置（测试连通/拉取模型）里的脱敏密钥还原为已保存真实密钥。

    按供应商 id 匹配已保存条目；旧结构临时配置自动派生为同 id 条目，仍可命中。
    """
    saved_norm = normalize_ai_config(saved)
    if not patch:
        return saved_norm
    patch_norm = normalize_ai_config(patch)
    saved_by_id = {p["id"]: p for p in saved_norm["providers"]}
    entries: list[dict] = []
    for entry in patch_norm["providers"]:
        clone = dict(entry)
        saved_entry = saved_by_id.get(entry["id"])
        if saved_entry is None:
            # 兼容旧临时配置（id 为 kind）与已保存自定义 id 同 kind 的情况
            saved_entry = next(
                (
                    p
                    for p in saved_norm["providers"]
                    if p["kind"] == entry["kind"]
                    and p.get("base_url") == entry.get("base_url")
                ),
                None,
            )
        if saved_entry is not None:
            saved_key = str(saved_entry.get("api_key") or "")
            if saved_key and clone.get("api_key") == mask_secret(saved_key):
                clone["api_key"] = saved_key
        entries.append(clone)
    active = patch_norm["active_provider_id"]
    if active != "mock" and active not in {p["id"] for p in entries}:
        # 旧临时配置 active 为 kind：映射到同 kind 条目
        match = next((p["id"] for p in entries if p["kind"] == active), None)
        active = match or (entries[0]["id"] if entries else "mock")
    return _build_canonical(entries, active, patch_norm["timeout_seconds"])


def pin_provider_config(
    ai_config: dict | None,
    *,
    provider_id: str = "",
    kind: str = "",
    model: str = "",
) -> dict:
    """按运行快照固定 Provider 条目与模型（断点续跑/单章重写不因切换供应商而漂移）。"""
    config = normalize_ai_config(ai_config)
    if kind == "mock":
        return _build_canonical(config["providers"], "mock", config["timeout_seconds"])
    entries = [dict(p) for p in config["providers"]]
    target = None
    if provider_id:
        target = next((p for p in entries if p["id"] == provider_id), None)
    elif kind:
        target = next((p for p in entries if p["kind"] == kind), None)
    if target is None:
        # 原供应商已被删除：退回到当前生效条目（仍固定模型），避免中断恢复直接失败
        active = config["active_provider_id"]
        if active == "mock":
            return _build_canonical(entries, "mock", config["timeout_seconds"])
        target = next((p for p in entries if p["id"] == active), None)
    if target is None:
        return _build_canonical(entries, config["active_provider_id"], config["timeout_seconds"])
    if model:
        target["model"] = model
        if model not in target["models"]:
            target["models"].insert(0, model)
    return _build_canonical(entries, target["id"], config["timeout_seconds"])


def apply_ai_update(current_raw: dict | None, patch: dict | None) -> dict:
    """应用设置更新（兼容新旧两种写法的增量更新），返回规范形态。"""
    current = normalize_ai_config(current_raw)
    if not isinstance(patch, dict):
        raise ValidationError("设置更新必须是对象")
    providers: list[dict] = [dict(p) for p in current["providers"]]
    active = current["active_provider_id"]
    timeout = current["timeout_seconds"]

    # 1) providers 列表整体替换（新前端保存：支持增删/改名/多模型/切换当前模型）
    if "providers" in patch:
        raw_list = patch.get("providers")
        if not isinstance(raw_list, list):
            raise ValidationError("providers 必须是供应商数组")
        by_id = {p["id"]: p for p in providers}
        next_entries: list[dict] = []
        for raw in raw_list:
            if not isinstance(raw, dict):
                continue
            kind = str(raw.get("kind") or "openai_compatible").strip()
            if kind not in PROVIDER_KINDS:
                raise ValidationError(f"不支持的供应商类型: {kind}")
            if kind == "mock":
                continue
            entry_id = str(raw.get("id") or "").strip()
            if not entry_id or entry_id == "mock":
                entry_id = kind
            prev = by_id.get(entry_id) or {}
            api_key_raw = raw.get("api_key", _OMIT)
            if api_key_raw is _OMIT:
                api_key = str(prev.get("api_key") or "")
            elif api_key_raw is None:
                api_key = ""
            else:
                value = str(api_key_raw)
                prev_key = str(prev.get("api_key") or "")
                api_key = prev_key if (prev_key and value == mask_secret(prev_key)) else value
            next_entries.append(
                normalize_entry(
                    {
                        "id": entry_id,
                        "name": raw.get("name") or prev.get("name") or "",
                        "kind": kind,
                        "api_key": api_key,
                        "base_url": raw.get("base_url", prev.get("base_url", "")),
                        "model": raw.get("model", prev.get("model", "")),
                        "models": raw.get("models", prev.get("models", [])),
                    }
                )
            )
        providers = _dedupe_ids(next_entries)

    # 2) 旧结构 section 更新（旧前端/脚本仍可 PUT {"openai": {...}}）
    # 新前端保存时会把旧结构镜像（openai/anthropic/openai_compatible）一并回传，
    # 它们只是 providers 的派生副本，此时以 providers 列表为准，忽略这些 section，
    # 否则旧镜像会覆盖刚清空的密钥/追加幽灵条目。
    legacy_sections = () if "providers" in patch else LEGACY_KINDS
    for kind in legacy_sections:
        sec = patch.get(kind)
        if not isinstance(sec, dict):
            continue
        target = next((p for p in providers if p["id"] == kind), None)
        if target is None:
            target = next((p for p in providers if p["kind"] == kind), None)
        if target is None:
            target = normalize_entry({"id": kind, "kind": kind})
            providers.append(target)
        if sec.get("name") not in (None, ""):
            target["name"] = str(sec["name"])
        if "base_url" in sec and sec["base_url"] is not None:
            target["base_url"] = str(sec["base_url"])
        if "model" in sec and sec["model"] is not None:
            target["model"] = str(sec["model"])
        if isinstance(sec.get("models"), list):
            target["models"] = _clean_models(sec["models"])
        if "api_key" in sec:
            raw_key = sec["api_key"]
            if raw_key is None:
                target["api_key"] = ""
            else:
                value = str(raw_key)
                prev_key = str(target.get("api_key") or "")
                if not (prev_key and value == mask_secret(prev_key)):
                    target["api_key"] = value
        if target["model"] and target["model"] not in target["models"]:
            target["models"].insert(0, target["model"])

    # 3) 当前生效供应商切换
    if "active_provider_id" in patch and patch["active_provider_id"] is not None:
        active = str(patch["active_provider_id"]).strip() or "mock"
    elif "provider" in patch and patch["provider"] is not None:
        legacy_provider = str(patch["provider"]).strip() or "mock"
        if legacy_provider == "mock":
            active = "mock"
        else:
            match = next(
                (
                    p["id"]
                    for p in providers
                    if p["id"] == legacy_provider or p["kind"] == legacy_provider
                ),
                None,
            )
            active = match or active

    # 4) 超时（保留小数：测试/高级用户可配 0.15 秒）
    if "timeout_seconds" in patch and patch["timeout_seconds"] is not None:
        value = patch["timeout_seconds"]
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            numeric = 0
        if numeric > 0:
            timeout = numeric if isinstance(value, float) else int(numeric)

    # 校验 active 合法性
    ids = {p["id"] for p in providers}
    if active != "mock" and active not in ids:
        active = providers[0]["id"] if providers else "mock"

    return _build_canonical(providers, active, timeout)


def copy_ai_config(raw: dict | None) -> dict:
    return deepcopy(normalize_ai_config(raw))
