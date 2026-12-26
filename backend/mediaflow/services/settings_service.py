"""业务设置服务：AI / 热点 / 备份策略，存 settings 表（JSON）。

读取时与默认值做深合并（新增字段自动有默认值）；API 层负责脱敏 api_key。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from copy import deepcopy

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.generation.profiles import (
    SETTING_AUTHOR_PROFILE,
    SETTING_PLATFORM_PROFILES,
    clean_author_profile,
    clean_platform_profiles,
)
from mediaflow.repositories.settings import SqlAlchemySettingRepository

logger = logging.getLogger(__name__)

SETTING_AI = "ai"
SETTING_TRENDING = "trending"
SETTING_BACKUP = "backup"
SETTING_GITHUB = "github"
SETTING_READER = "reader"
SETTING_TWITTER = "twitter"
SETTING_PUBLISH = "publish"
SETTING_PRICING = "pricing"
SETTING_THEMES = "custom_themes"
# 主题作用域分配：global default_theme + platform/article_type/article overrides
SETTING_THEME_ASSIGNMENTS = "theme_assignments"
# 指令出稿默认配置：默认风格锚（范文画像）+ 标题数量等复用偏好
SETTING_BRIEF_DEFAULTS = "brief_defaults"
# 调度器内部状态：故意不放进 KNOWN_KEYS，避免出现在设置 API 或被用户覆盖
SCHEDULER_STATE_KEY = "__scheduler_state"
KNOWN_KEYS = (
    SETTING_AI,
    SETTING_TRENDING,
    SETTING_BACKUP,
    SETTING_GITHUB,
    SETTING_READER,
    SETTING_TWITTER,
    SETTING_PUBLISH,
    SETTING_PRICING,
    SETTING_AUTHOR_PROFILE,
    SETTING_PLATFORM_PROFILES,
    SETTING_THEME_ASSIGNMENTS,
    SETTING_THEMES,
    SETTING_BRIEF_DEFAULTS,
)

DEFAULT_SETTINGS: dict[str, dict] = {
    SETTING_AI: {
        "provider": "mock",
        "timeout_seconds": 120,
        "openai": {"api_key": "", "model": "gpt-4o-mini", "base_url": "", "models": []},
        "anthropic": {
            "api_key": "",
            "model": "claude-sonnet-4-20250514",
            "base_url": "",
            "models": [],
        },
        "openai_compatible": {"api_key": "", "model": "", "base_url": "", "models": []},
    },
    SETTING_TRENDING: {
        "enabled": True,
        "sources": ["github", "hackernews", "v2ex", "demo"],
        "max_per_source": 15,
        "schedule_interval_minutes": 180,  # 0 表示关闭定时采集
        "rss_feeds": [],
        "custom_rss_feeds": [],
        "reddit": {"enabled": False, "subreddits": ["programming"]},
        "producthunt": {"enabled": False, "token": ""},
        "x_enabled": False,
        "x_query": "(AI OR opensource) -is:retweet",
    },
    SETTING_BACKUP: {
        "retention": 10,           # 保留最近 N 份
        "interval_hours": 24,      # 0 表示关闭定时备份
    },
    SETTING_GITHUB: {
        "token": "",               # 可选；未配置时走匿名 API（60 次/小时）
    },
    SETTING_READER: {
        "enabled": True,
        "base_url": "https://r.jina.ai",  # Reader API 基地址，可换自建
        "api_key": "",
    },
    SETTING_TWITTER: {
        "bearer_token": "",        # 官方 API（可选）
        # 优先使用公共可用提取服务；留空表示明确关闭，可改为自建服务地址
        "extract_base_url": "https://api.fxtwitter.com",
    },
    # 发布中心：真实平台发布的授权凭证（API 返回脱敏；未配置时仅展示授权要求，不假装发布）
    SETTING_PUBLISH: {
        "wechat": {
            "app_id": "",
            "app_secret": "",
            "thumb_media_id": "",
            "author": "",
            "publish_mode": "publish",  # publish=提交发布；draft=仅存草稿
        },
        "twitter": {
            "consumer_key": "",
            "consumer_secret": "",
            "access_token": "",
            "access_token_secret": "",
        },
        "wordpress": {
            "base_url": "",
            "username": "",
            "application_password": "",
            "default_status": "publish",
        },
    },
    # 模型价格表：仅用于估算费用；未配置 provider/model 时不估算（只显示 Token）
    SETTING_PRICING: {
        "default_currency": "USD",
        "models": {},
    },
    # 作者档案：只决定「如何表达」，与文章类型/内容结构/平台规则/证据解耦
    SETTING_AUTHOR_PROFILE: clean_author_profile(None),
    # 平台规则：只决定排版与阅读体验（标题/小标题/段落/Emoji/Markdown 约束）
    SETTING_PLATFORM_PROFILES: clean_platform_profiles(None),
    # 主题作用域分配：default_theme + platform_overrides/article_type_overrides/article_overrides
    SETTING_THEME_ASSIGNMENTS: {
        "default_theme": "default",
        "platform_overrides": {},
        "article_type_overrides": {},
        "article_overrides": {},
    },
    # 自定义排版主题（安全 JSON token，内置主题不在此存储、不可覆盖）
    SETTING_THEMES: {"themes": []},
    # 指令出稿默认配置：只影响「指令出稿」，不自动改全局风格规则
    SETTING_BRIEF_DEFAULTS: {
        "style_reference_id": "",
        "style_reference_url": "",
        "style_title": "",
        "style_features": {},
        "title_count": 5,
        "platform": "wechat",
    },
}

# 哪些字段是密钥（API 返回前脱敏）
SECRET_FIELDS: dict[str, tuple[str, ...]] = {
    SETTING_AI: ("api_key",),
    SETTING_GITHUB: ("token",),
    SETTING_READER: ("api_key",),
    SETTING_TWITTER: ("bearer_token",),
    SETTING_TRENDING: ("token",),
    SETTING_PUBLISH: (
        "app_secret",
        "consumer_key",
        "consumer_secret",
        "access_token",
        "access_token_secret",
        "application_password",
    ),
}


def _deep_merge(base: dict, patch: dict) -> dict:
    """递归合并 patch 到 base 的副本；patch 里的 None 保留（调用方自行解释）。"""
    out = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}****{value[-4:]}"


def _clear_secret_nones(patch: dict, secret_fields: tuple[str, ...]) -> dict:
    """把 patch 里 secret 字段的 None 处理成 ""（显式清除语义）。"""
    out: dict = {}
    for key, value in patch.items():
        if isinstance(value, dict):
            out[key] = _clear_secret_nones(value, secret_fields)
        elif key in secret_fields and value is None:
            out[key] = ""
        else:
            out[key] = value
    return out


def _drop_masked_secrets(patch: dict, current: dict, secret_fields: tuple[str, ...]) -> dict:
    """丢弃「脱敏原值」回传：前端保存整份表单时，机密字段带着掩码回来不能覆盖真实密钥。"""
    out: dict = {}
    for key, value in patch.items():
        current_value = current.get(key) if isinstance(current, dict) else None
        if isinstance(value, dict):
            out[key] = (
                _drop_masked_secrets(value, current_value, secret_fields)
                if isinstance(current_value, dict)
                else value
            )
        elif (
            key in secret_fields
            and isinstance(value, str)
            and isinstance(current_value, str)
            and current_value
            and value == _mask_secret(current_value)
        ):
            continue
        else:
            out[key] = value
    return out


def resolve_masked_secrets(patch: dict, current: dict, secret_fields: tuple[str, ...]) -> dict:
    """把临时配置里的脱敏值替换成已保存的真实密钥（测试连通性场景）。

    与 `_drop_masked_secrets` 对应：设置页拿回显的掩码值做连通性测试时，
    后端需要还原成真实密钥，否则会把 "sk-1****abcd" 当成 Key 去请求。
    """
    out: dict = {}
    for key, value in patch.items():
        current_value = current.get(key) if isinstance(current, dict) else None
        if isinstance(value, dict):
            out[key] = (
                resolve_masked_secrets(value, current_value, secret_fields)
                if isinstance(current_value, dict)
                else value
            )
        elif (
            key in secret_fields
            and isinstance(value, str)
            and isinstance(current_value, str)
            and current_value
            and value == _mask_secret(current_value)
        ):
            out[key] = current_value
        else:
            out[key] = value
    return out


# 进程内按 key 串行化「读-合并-写」，避免并发增量更新相互覆盖/撞唯一约束。
_UPDATE_LOCKS: dict[str, asyncio.Lock] = {}


def _update_lock(key: str) -> asyncio.Lock:
    lock = _UPDATE_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _UPDATE_LOCKS[key] = lock
    return lock


class SettingsService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory
        self._change_listeners: list[Callable[[str, dict, dict], Awaitable[None] | None]] = []

    def add_change_listener(self, listener: Callable[[str, dict, dict], Awaitable[None] | None]) -> None:
        """注册设置变更监听（调度器用它让间隔变更立即生效）。"""
        if listener not in self._change_listeners:
            self._change_listeners.append(listener)

    def remove_change_listener(self, listener: Callable[[str, dict, dict], Awaitable[None] | None]) -> None:
        if listener in self._change_listeners:
            self._change_listeners.remove(listener)

    async def _notify_change(self, key: str, before: dict, after: dict) -> None:
        for listener in list(self._change_listeners):
            try:
                result = listener(key, before, after)
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001 - 监听器异常不能让设置保存失败
                logger.exception("设置变更监听器执行失败：%s", key)

    def _repo(self, session: AsyncSession) -> SqlAlchemySettingRepository:
        return SqlAlchemySettingRepository(session)

    async def _get_unlocked(self, key: str) -> dict:
        async with self._factory() as session:
            stored = await self._repo(session).get_value(key)
        merged = deepcopy(DEFAULT_SETTINGS[key])
        if stored:
            merged = _deep_merge(merged, stored)
        if key == SETTING_AI:
            from mediaflow.ai.config import normalize_ai_config

            return normalize_ai_config(merged)
        return merged

    async def get(self, key: str) -> dict:
        """读取设置（合并默认值，原始值含明文密钥）。"""
        if key not in KNOWN_KEYS:
            raise NotFoundError(f"未知设置项: {key}")
        return await self._get_unlocked(key)

    async def get_scheduler_state(self) -> dict:
        """读取调度器内部状态（不存在/损坏时返回空字典，由调度器补默认值）。"""
        async with self._factory() as session:
            stored = await self._repo(session).get_value(SCHEDULER_STATE_KEY)
        return stored if isinstance(stored, dict) else {}

    async def mutate_scheduler_state(self, mutator) -> dict:
        """按 key 串行化「读 → 修改 → 整份写回」，保证两个调度实例并发更新不互相覆盖。"""
        async with _update_lock(SCHEDULER_STATE_KEY):
            async with self._factory() as session:
                stored = await self._repo(session).get_value(SCHEDULER_STATE_KEY)
            current = stored if isinstance(stored, dict) else {}
            updated = mutator(current)
            if not isinstance(updated, dict):
                raise ValidationError("调度状态修改结果必须是对象")
            async with self._factory() as session:
                await self._repo(session).put_value(SCHEDULER_STATE_KEY, updated)
                await session.commit()
            return updated

    async def mutate(self, key: str, mutator) -> dict:
        """在按 key 串行的锁内「读 → 交给 mutator 修改 → 整份写回」。

        用于列表型/需要删除键的设置（深合并 update 无法删除嵌套键）；
        mutator 接收当前值的深拷贝，返回完整的新值。
        """
        if key not in KNOWN_KEYS:
            raise NotFoundError(f"未知设置项: {key}")
        from copy import deepcopy as _deepcopy

        async with _update_lock(key):
            current = await self._get_unlocked(key)
            updated = mutator(_deepcopy(current))
            if not isinstance(updated, dict):
                raise ValidationError("设置修改结果必须是对象")
            async with self._factory() as session:
                await self._repo(session).put_value(key, updated)
                await session.commit()
            await self._notify_change(key, current, updated)
            return updated

    async def update(self, key: str, patch: dict) -> dict:
        """增量更新（深合并）。api_key 字段：None 表示清除，缺省表示保留。"""
        if key not in KNOWN_KEYS:
            raise NotFoundError(f"未知设置项: {key}")
        if not isinstance(patch, dict):
            raise ValidationError("设置更新必须是对象")

        async with _update_lock(key):
            current = await self.get(key)
            if key == SETTING_PRICING:
                merged = self._merge_pricing(current, patch)
            elif key == SETTING_AI:
                # AI 配置含 providers 列表（增删供应商/脱敏密钥按 id 还原），需专用合并逻辑
                from mediaflow.ai.config import apply_ai_update

                merged = apply_ai_update(current, patch)
            else:
                secret_fields = SECRET_FIELDS.get(key, ())
                patch = _clear_secret_nones(patch, secret_fields)
                patch = _drop_masked_secrets(patch, current, secret_fields)
                merged = _deep_merge(current, patch)
            async with self._factory() as session:
                await self._repo(session).put_value(key, merged)
                await session.commit()
            await self._notify_change(key, current, merged)
            return merged

    @staticmethod
    def _merge_pricing(current: dict, patch: dict) -> dict:
        """价格表更新：models 整体替换（便于删除模型条目），并严格校验非法价格。"""
        from mediaflow.pricing import validate_pricing

        candidate = {
            "default_currency": patch.get("default_currency", current.get("default_currency", "USD")),
            "models": patch.get("models", current.get("models", {})),
        }
        try:
            validated = validate_pricing(candidate)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        return validated

    async def all_masked(self) -> dict[str, dict]:
        return {key: self.mask(await self.get(key), key) for key in KNOWN_KEYS}

    def mask(self, value: dict, key: str) -> dict:
        """脱敏副本：密钥字段只留前后 4 位。"""
        out = _deep_merge({}, value)

        def _walk(node: dict) -> None:
            for k, v in node.items():
                if isinstance(v, dict):
                    _walk(v)
                elif isinstance(v, list):
                    for item in v:
                        if isinstance(item, dict):
                            _walk(item)
                elif k in SECRET_FIELDS.get(key, ()) and isinstance(v, str):
                    node[k] = _mask_secret(v)

        _walk(out)
        return out
