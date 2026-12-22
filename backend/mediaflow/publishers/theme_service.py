"""自定义排版主题服务：安全 JSON Token 持久化、管理、作用域解析与快照还原。

设计约束：
- 自定义主题存 settings 表（key=custom_themes），不新建数据库表、不改历史迁移；
- 内置主题是只读常量（THEMES），任何更新/删除操作直接拒绝，只能基于内置创建副本；
- 所有写入都经 `clean_theme_tokens` 严格校验（颜色/字号/行高/字体白名单），
  渲染层只消费 `Theme` 对象，绝不接触未经校验的 CSS 文本；
- 作用域复用作者品牌配置：全局 default_theme、platform_overrides、
  article_type_overrides、article_overrides（单篇），优先级保持
  单篇 > 文章类型 > 平台 > 全局；
- 删除自定义主题时清理所有指向它的作用域引用，回退到内置 default。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.generation.profiles import (
    DEFAULT_PLATFORM_PROFILES,
    normalize_article_type_label,
)
from mediaflow.publishers.themes import (
    DEFAULT_THEME,
    THEME_KEYS,
    THEMES,
    Theme,
    ThemeTokenError,
    builtin_theme_tokens,
    clean_theme_tokens,
    custom_theme_from_tokens,
    is_builtin_theme,
    normal_theme_description,
    normal_theme_name,
    theme_catalog,
    theme_design_spec,
    theme_snapshot,
)
from mediaflow.services.settings_service import (
    SETTING_THEME_ASSIGNMENTS,
    SETTING_THEMES,
    SettingsService,
)

SCOPES = ("global", "platform", "article_type", "article")
PLATFORM_KEYS = tuple(DEFAULT_PLATFORM_PROFILES.keys()) + ("wordpress",)


def _clean_assignments(raw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "default_theme": DEFAULT_THEME,
        "platform_overrides": {},
        "article_type_overrides": {},
        "article_overrides": {},
    }
    if not isinstance(raw, dict):
        return base
    default_theme = str(raw.get("default_theme") or DEFAULT_THEME).strip() or DEFAULT_THEME
    base["default_theme"] = default_theme
    for name in ("platform_overrides", "article_type_overrides", "article_overrides"):
        bucket = raw.get(name)
        if not isinstance(bucket, dict):
            continue
        clean: dict[str, str] = {}
        for target, value in bucket.items():
            key = str(target or "").strip()
            theme = (
                str(value.get("default_theme") or "").strip()
                if isinstance(value, dict)
                else str(value or "").strip()
            )
            if key and theme:
                clean[key] = theme
        base[name] = clean
    return base


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _custom_key() -> str:
    return f"custom_{uuid.uuid4().hex[:10]}"


class ThemeService:
    def __init__(self, settings_service: SettingsService):
        self._settings = settings_service

    # ---- 读取与规范化 ----

    async def _records(self) -> list[dict[str, Any]]:
        stored = await self._settings.get(SETTING_THEMES)
        raw = stored.get("themes") if isinstance(stored, dict) else []
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or "").strip()
            if not key or key in seen or is_builtin_theme(key):
                continue
            tokens = item.get("tokens")
            if not isinstance(tokens, dict):
                continue
            try:
                clean = clean_theme_tokens(tokens)
                label = normal_theme_name(item.get("label") or item.get("name") or "自定义主题")
            except ThemeTokenError:
                # 损坏记录直接跳过，不因单条脏数据让主题列表整体不可用
                continue
            seen.add(key)
            base_theme = str(item.get("base_theme") or DEFAULT_THEME)
            if base_theme not in THEMES:
                base_theme = DEFAULT_THEME
            out.append(
                {
                    "key": key,
                    "label": label,
                    "description": str(item.get("description") or ""),
                    "base_theme": base_theme,
                    "tokens": clean,
                    "created_at": str(item.get("created_at") or ""),
                    "updated_at": str(item.get("updated_at") or ""),
                }
            )
        return out

    async def _find(self, key: str) -> dict[str, Any] | None:
        target = (key or "").strip()
        for item in await self._records():
            if item["key"] == target:
                return item
        return None

    @staticmethod
    def _builtin_detail(key: str) -> dict[str, Any]:
        theme = THEMES[key]
        tokens = builtin_theme_tokens(key)
        return {
            "key": theme.key,
            "label": theme.label,
            "description": theme.description,
            "builtin": True,
            "base_theme": theme.key,
            "tokens": tokens,
            "snapshot": theme_snapshot(theme),
            "created_at": "",
            "updated_at": "",
        }

    @staticmethod
    def _custom_detail(record: dict[str, Any]) -> dict[str, Any]:
        theme = custom_theme_from_tokens(
            record["key"],
            record["tokens"],
            base_theme=record["base_theme"],
            label=record["label"],
            description=record.get("description") or "",
        )
        return {
            "key": record["key"],
            "label": record["label"],
            "description": record.get("description") or "",
            "builtin": False,
            "base_theme": record["base_theme"],
            "tokens": dict(record["tokens"]),
            "snapshot": theme_snapshot(theme),
            "created_at": record.get("created_at") or "",
            "updated_at": record.get("updated_at") or "",
        }

    async def list_themes(self) -> dict[str, Any]:
        """主题目录（内置 + 自定义）、编辑器字段规范、当前默认与作用域。"""
        records = await self._records()
        custom_details = [self._custom_detail(item) for item in records]
        catalog = theme_catalog(
            [
                {
                    "key": item["key"],
                    "label": item["label"],
                    "description": item.get("description") or "",
                    "base_theme": item["base_theme"],
                }
                for item in records
            ]
        )
        tokens_by_key: dict[str, dict[str, str]] = {
            key: builtin_theme_tokens(key) for key in THEME_KEYS
        }
        tokens_by_key.update({item["key"]: item["tokens"] for item in custom_details})
        themes: list[dict[str, Any]] = []
        for entry in catalog:
            detail = (
                self._builtin_detail(str(entry["key"]))
                if entry.get("builtin")
                else next(
                    (item for item in custom_details if item["key"] == entry["key"]),
                    None,
                )
            )
            if detail is None:
                continue
            themes.append(
                {
                    **detail,
                    "tokens": tokens_by_key.get(str(entry["key"]), detail["tokens"]),
                }
            )
        return {
            "themes": themes,
            "builtin_keys": list(THEME_KEYS),
            "custom_keys": [item["key"] for item in custom_details],
            "spec": theme_design_spec(),
            "default_theme": (await self.get_assignments())["default_theme"],
            "assignments": await self.get_assignments(),
        }

    async def get_theme(self, key: str) -> dict[str, Any]:
        target = (key or "").strip()
        if target in THEMES:
            return self._builtin_detail(target)
        record = await self._find(target)
        if record is None:
            raise NotFoundError(f"主题不存在: {target}")
        return self._custom_detail(record)

    async def theme_exists(self, key: str) -> bool:
        target = (key or "").strip()
        if target in THEMES:
            return True
        return await self._find(target) is not None

    async def resolve_theme(self, key: str | None, *, fallback_default: bool = False) -> Theme:
        target = (key or "").strip()
        if not target:
            target = DEFAULT_THEME
        if target in THEMES:
            return THEMES[target]
        record = await self._find(target)
        if record is None:
            if fallback_default:
                return THEMES[DEFAULT_THEME]
            raise ValidationError(
                f"未知排版主题: {target}（可选内置主题 {'/'.join(THEME_KEYS)} 或已保存的自定义主题）"
            )
        return custom_theme_from_tokens(
            record["key"],
            record["tokens"],
            base_theme=record["base_theme"],
            label=record["label"],
            description=record.get("description") or "",
        )

    # ---- 管理（内置只读） ----

    @staticmethod
    def _base_tokens_sync(base_theme: str) -> tuple[str, dict[str, str]]:
        key = (base_theme or "").strip() or DEFAULT_THEME
        if key not in THEMES:
            raise ValidationError(f"未知内置主题: {key}（可选 {'/'.join(THEME_KEYS)}）")
        return key, builtin_theme_tokens(key)

    async def create_theme(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValidationError("主题配置必须是对象")
        raw_label = payload.get("label", payload.get("name"))
        try:
            label = normal_theme_name(raw_label)
            description = normal_theme_description(payload.get("description"))
        except ThemeTokenError as exc:
            raise ValidationError(str(exc)) from exc
        base_key, base_tokens = self._base_tokens_sync(
            str(payload.get("base_theme") or payload.get("based_on") or DEFAULT_THEME)
        )
        raw_tokens = payload.get("tokens")
        if raw_tokens is None:
            raw_tokens = {}
        try:
            tokens = clean_theme_tokens(raw_tokens, base=base_tokens)
        except ThemeTokenError as exc:
            raise ValidationError(f"主题样式校验失败：{exc}") from exc
        now = _now_iso()
        created_key = ""

        def _apply(current: dict[str, Any]) -> dict[str, Any]:
            nonlocal created_key
            themes = list(current.get("themes") or [])
            existing_keys = {str(item.get("key")) for item in themes if isinstance(item, dict)}
            created_key = _custom_key()
            while created_key in existing_keys or created_key in THEMES:
                created_key = _custom_key()
            themes.append(
                {
                    "key": created_key,
                    "label": label,
                    "description": description,
                    "base_theme": base_key,
                    "tokens": tokens,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            return {**current, "themes": themes}

        await self._settings.mutate(SETTING_THEMES, _apply)
        record = await self._find(created_key)
        if record is None:
            raise ValidationError("主题保存失败")
        return self._custom_detail(record)

    async def update_theme(self, key: str, payload: dict[str, Any]) -> dict[str, Any]:
        target = (key or "").strip()
        if is_builtin_theme(target):
            raise ValidationError("内置主题不可直接修改，请基于内置主题创建副本后再编辑")
        if not isinstance(payload, dict):
            raise ValidationError("主题配置必须是对象")
        record = await self._find(target)
        if record is None:
            raise NotFoundError(f"主题不存在: {target}")
        try:
            label = (
                normal_theme_name(payload.get("label", payload.get("name")))
                if ("label" in payload or "name" in payload)
                else record["label"]
            )
            description = (
                normal_theme_description(payload.get("description"))
                if "description" in payload
                else record.get("description") or ""
            )
            tokens = dict(record["tokens"])
            if "tokens" in payload and payload["tokens"] is not None:
                tokens = clean_theme_tokens(payload["tokens"], base=tokens)
        except ThemeTokenError as exc:
            raise ValidationError(f"主题样式校验失败：{exc}") from exc
        now = _now_iso()

        def _apply(current: dict[str, Any]) -> dict[str, Any]:
            themes = []
            for item in current.get("themes") or []:
                if isinstance(item, dict) and str(item.get("key")) == target:
                    themes.append(
                        {
                            **item,
                            "label": label,
                            "description": description,
                            "tokens": tokens,
                            "updated_at": now,
                        }
                    )
                else:
                    themes.append(item)
            return {**current, "themes": themes}

        await self._settings.mutate(SETTING_THEMES, _apply)
        updated = await self._find(target)
        if updated is None:
            raise NotFoundError(f"主题不存在: {target}")
        return self._custom_detail(updated)

    async def duplicate_theme(self, key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """复制任意主题（内置或自定义）为新的自定义主题。"""
        payload = payload if isinstance(payload, dict) else {}
        source = await self.get_theme(key)
        raw_label = payload.get("label") or payload.get("name") or f"{source['label']} 副本"
        try:
            label = normal_theme_name(raw_label)
            description = normal_theme_description(
                payload.get("description", source.get("description") or "")
            )
        except ThemeTokenError as exc:
            raise ValidationError(str(exc)) from exc
        base_key = source["key"] if source.get("builtin") else source.get("base_theme", DEFAULT_THEME)
        if base_key not in THEMES:
            base_key = DEFAULT_THEME
        raw_tokens = payload.get("tokens")
        base_tokens = dict(source["tokens"])
        try:
            if raw_tokens is not None:
                if not isinstance(raw_tokens, dict):
                    raise ValidationError("主题 tokens 必须是 JSON 对象")
                tokens = clean_theme_tokens(raw_tokens, base=base_tokens)
            else:
                tokens = clean_theme_tokens(base_tokens)
        except ThemeTokenError as exc:
            raise ValidationError(f"主题样式校验失败：{exc}") from exc
        now = _now_iso()
        created_key = ""

        def _apply(current: dict[str, Any]) -> dict[str, Any]:
            nonlocal created_key
            themes = list(current.get("themes") or [])
            existing_keys = {str(item.get("key")) for item in themes if isinstance(item, dict)}
            created_key = _custom_key()
            while created_key in existing_keys or created_key in THEMES:
                created_key = _custom_key()
            themes.append(
                {
                    "key": created_key,
                    "label": label,
                    "description": description,
                    "base_theme": base_key,
                    "tokens": tokens,
                    "created_at": now,
                    "updated_at": now,
                }
            )
            return {**current, "themes": themes}

        await self._settings.mutate(SETTING_THEMES, _apply)
        record = await self._find(created_key)
        if record is None:
            raise ValidationError("主题复制失败")
        return self._custom_detail(record)

    async def delete_theme(self, key: str) -> dict[str, Any]:
        target = (key or "").strip()
        if is_builtin_theme(target):
            raise ValidationError("内置主题不可删除")
        if await self._find(target) is None:
            raise NotFoundError(f"主题不存在: {target}")

        def _remove(current: dict[str, Any]) -> dict[str, Any]:
            themes = [
                item
                for item in (current.get("themes") or [])
                if not (isinstance(item, dict) and str(item.get("key")) == target)
            ]
            return {**current, "themes": themes}

        await self._settings.mutate(SETTING_THEMES, _remove)
        reset_scopes: list[str] = []

        def _cleanup_assignments(current: dict[str, Any]) -> dict[str, Any]:
            assignments = _clean_assignments(current)
            if assignments["default_theme"] == target:
                assignments["default_theme"] = DEFAULT_THEME
                reset_scopes.append("global")
            for bucket_name in ("platform_overrides", "article_type_overrides", "article_overrides"):
                bucket = dict(assignments.get(bucket_name) or {})
                for name, value in list(bucket.items()):
                    if value == target:
                        bucket.pop(name, None)
                        reset_scopes.append(f"{bucket_name}:{name}")
                assignments[bucket_name] = bucket
            return assignments

        await self._settings.mutate(SETTING_THEME_ASSIGNMENTS, _cleanup_assignments)
        return {
            "deleted": target,
            "fallback_theme": DEFAULT_THEME,
            "reset_scopes": reset_scopes,
            "assignments": await self.get_assignments(),
        }

    async def restore_theme(self, key: str) -> dict[str, Any]:
        """恢复内置主题原始样式 / 将自定义主题 Token 重置为其基础内置主题。"""
        target = (key or "").strip()
        if is_builtin_theme(target):
            # 内置主题从未被覆盖；幂等返回原始快照，确保「恢复内置主题」始终可用
            return {**self._builtin_detail(target), "restored": True, "builtin_protected": True}
        record = await self._find(target)
        if record is None:
            raise NotFoundError(f"主题不存在: {target}")
        base_key = record.get("base_theme") or DEFAULT_THEME
        base_tokens = builtin_theme_tokens(base_key)
        now = _now_iso()

        def _apply(current: dict[str, Any]) -> dict[str, Any]:
            themes = []
            for item in current.get("themes") or []:
                if isinstance(item, dict) and str(item.get("key")) == target:
                    themes.append(
                        {
                            **item,
                            "tokens": base_tokens,
                            "updated_at": now,
                        }
                    )
                else:
                    themes.append(item)
            return {**current, "themes": themes}

        await self._settings.mutate(SETTING_THEMES, _apply)
        updated = await self._find(target)
        if updated is None:
            raise NotFoundError(f"主题不存在: {target}")
        return {**self._custom_detail(updated), "restored": True, "builtin_protected": False}

    # ---- 默认主题与作用域 ----

    async def get_assignments(self) -> dict[str, Any]:
        stored = await self._settings.get(SETTING_THEME_ASSIGNMENTS)
        return _clean_assignments(stored)

    async def set_default(self, key: str) -> dict[str, Any]:
        theme = await self.resolve_theme(key)
        await self._settings.mutate(
            SETTING_THEME_ASSIGNMENTS,
            lambda current: {**_clean_assignments(current), "default_theme": theme.key},
        )
        return {
            "default_theme": theme.key,
            "theme": await self.get_theme(theme.key),
            "assignments": await self.get_assignments(),
        }

    async def set_scope(
        self, scope: str, target: str | None, theme_key: str | None
    ) -> dict[str, Any]:
        scope_name = (scope or "").strip().lower()
        if scope_name not in SCOPES:
            raise ValidationError(f"不支持的主题作用域: {scope}（可选 {'/'.join(SCOPES)}）")
        target_name = (target or "").strip()
        requested = (theme_key or "").strip()
        resolved_key = ""
        if requested:
            resolved_key = (await self.resolve_theme(requested)).key

        if scope_name == "global":
            await self._settings.mutate(
                SETTING_THEME_ASSIGNMENTS,
                lambda current: {
                    **_clean_assignments(current),
                    "default_theme": resolved_key or DEFAULT_THEME,
                },
            )
        else:
            if not target_name:
                raise ValidationError("作用域目标不能为空")
            if len(target_name) > 64:
                raise ValidationError("作用域目标过长（最多 64 字符）")
            bucket_name = {
                "platform": "platform_overrides",
                "article_type": "article_type_overrides",
                "article": "article_overrides",
            }[scope_name]
            if scope_name == "platform" and target_name not in PLATFORM_KEYS:
                raise ValidationError(f"未知平台: {target_name}（可选 {'/'.join(PLATFORM_KEYS)}）")
            if scope_name == "article_type":
                target_name = normalize_article_type_label(target_name)

            def _apply(current: dict[str, Any]) -> dict[str, Any]:
                assignments = _clean_assignments(current)
                bucket = dict(assignments.get(bucket_name) or {})
                if resolved_key:
                    bucket[target_name] = resolved_key
                else:
                    bucket.pop(target_name, None)
                assignments[bucket_name] = bucket
                return assignments

            await self._settings.mutate(SETTING_THEME_ASSIGNMENTS, _apply)

        return {
            "scope": scope_name,
            "target": target_name,
            "theme": resolved_key or None,
            "assignments": await self.get_assignments(),
        }

    async def clear_scope(self, scope: str, target: str | None = None) -> dict[str, Any]:
        return await self.set_scope(scope, target, None)

    # ---- 渲染解析 ----

    async def resolve_for_context(
        self,
        *,
        explicit_theme: str = "",
        author_brand_input: dict[str, Any] | None = None,
        platform: str | None = None,
        article_type: str | None = None,
        article_id: str | None = None,
        template_overrides: dict[str, Any] | None = None,
    ) -> tuple[Theme, str]:
        """按「显式 > 单次覆盖 > 单篇 > 文章类型 > 平台 > 全局 > default」解析主题。"""
        explicit = (explicit_theme or "").strip()
        if explicit:
            return await self.resolve_theme(explicit), "explicit"

        override = ""
        if isinstance(author_brand_input, dict):
            override = str(author_brand_input.get("default_theme") or "").strip()
        if override:
            return await self.resolve_theme(override), "request_override"

        if isinstance(template_overrides, dict):
            temp = str(template_overrides.get("default_theme") or "").strip()
            if temp:
                if await self.theme_exists(temp):
                    return await self.resolve_theme(temp), "article_override"
                return THEMES[DEFAULT_THEME], "fallback"

        assignments = _clean_assignments(await self._settings.get(SETTING_THEME_ASSIGNMENTS))
        candidates: list[tuple[str, str]] = []
        if article_id:
            candidates.append((str(article_id), "article_override"))
        if article_type:
            candidates.append((normalize_article_type_label(article_type), "article_type"))
        if platform:
            candidates.append((platform, "platform"))
        for target, source in candidates:
            bucket_name = {
                "article_override": "article_overrides",
                "article_type": "article_type_overrides",
                "platform": "platform_overrides",
            }[source]
            theme_key = str((assignments.get(bucket_name) or {}).get(target) or "").strip()
            if theme_key:
                if await self.theme_exists(theme_key):
                    return await self.resolve_theme(theme_key), source
                return THEMES[DEFAULT_THEME], "fallback"
        default_key = str(assignments.get("default_theme") or DEFAULT_THEME).strip() or DEFAULT_THEME
        if not await self.theme_exists(default_key):
            return THEMES[DEFAULT_THEME], "default"
        return await self.resolve_theme(default_key), "settings"

    async def snapshot_for_key(self, key: str | None) -> dict[str, Any]:
        theme = await self.resolve_theme(key, fallback_default=True)
        return theme_snapshot(theme)
