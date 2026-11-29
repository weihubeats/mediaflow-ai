"""业务设置服务：AI / 热点 / 备份策略，存 settings 表（JSON）。

读取时与默认值做深合并（新增字段自动有默认值）；API 层负责脱敏 api_key。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.repositories.settings import SqlAlchemySettingRepository

SETTING_AI = "ai"
SETTING_TRENDING = "trending"
SETTING_BACKUP = "backup"
SETTING_GITHUB = "github"
SETTING_READER = "reader"
SETTING_TWITTER = "twitter"
KNOWN_KEYS = (SETTING_AI, SETTING_TRENDING, SETTING_BACKUP, SETTING_GITHUB, SETTING_READER, SETTING_TWITTER)

DEFAULT_SETTINGS: dict[str, dict] = {
    SETTING_AI: {
        "provider": "mock",
        "timeout_seconds": 120,
        "openai": {"api_key": "", "model": "gpt-4o-mini", "base_url": ""},
        "anthropic": {"api_key": "", "model": "claude-sonnet-4-20250514", "base_url": ""},
        "openai_compatible": {"api_key": "", "model": "", "base_url": ""},
    },
    SETTING_TRENDING: {
        "enabled": True,
        "sources": ["hackernews", "v2ex", "demo"],
        "max_per_source": 15,
        "schedule_interval_minutes": 180,  # 0 表示关闭定时采集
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
        "extract_base_url": "",    # 提取服务（可选，如 https://api.fxtwitter.com）；空 = 关闭
    },
}

# 哪些字段是密钥（API 返回前脱敏）
SECRET_FIELDS: dict[str, tuple[str, ...]] = {
    SETTING_AI: ("api_key",),
    SETTING_GITHUB: ("token",),
    SETTING_READER: ("api_key",),
    SETTING_TWITTER: ("bearer_token",),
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


class SettingsService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    def _repo(self, session: AsyncSession) -> SqlAlchemySettingRepository:
        return SqlAlchemySettingRepository(session)

    async def get(self, key: str) -> dict:
        """读取设置（合并默认值，原始值含明文密钥）。"""
        if key not in KNOWN_KEYS:
            raise NotFoundError(f"未知设置项: {key}")
        async with self._factory() as session:
            stored = await self._repo(session).get_value(key)
        merged = dict(DEFAULT_SETTINGS[key])
        if stored:
            merged = _deep_merge(merged, stored)
        return merged

    async def update(self, key: str, patch: dict) -> dict:
        """增量更新（深合并）。api_key 字段：None 表示清除，缺省表示保留。"""
        if key not in KNOWN_KEYS:
            raise NotFoundError(f"未知设置项: {key}")
        if not isinstance(patch, dict):
            raise ValidationError("设置更新必须是对象")

        current = await self.get(key)
        patch = _clear_secret_nones(patch, SECRET_FIELDS.get(key, ()))
        merged = _deep_merge(current, patch)
        async with self._factory() as session:
            await self._repo(session).put_value(key, merged)
            await session.commit()
        return merged

    async def all_masked(self) -> dict[str, dict]:
        return {key: self.mask(await self.get(key), key) for key in KNOWN_KEYS}

    def mask(self, value: dict, key: str) -> dict:
        """脱敏副本：密钥字段只留前后 4 位。"""

        def _mask_str(v: str) -> str:
            if not v:
                return ""
            if len(v) <= 8:
                return "*" * len(v)
            return f"{v[:4]}****{v[-4:]}"

        out = _deep_merge({}, value)

        def _walk(node: dict) -> None:
            for k, v in node.items():
                if isinstance(v, dict):
                    _walk(v)
                elif k in SECRET_FIELDS.get(key, ()) and isinstance(v, str):
                    node[k] = _mask_str(v)

        _walk(out)
        return out
