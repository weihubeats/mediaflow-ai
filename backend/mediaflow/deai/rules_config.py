"""DeAI 规则的在线配置（第二节：支持在线配置审查规则）。

存 settings 表 key=deai_rules：
{
  "disabled_keys": ["bold_overuse"],
  "custom_rules": [{"key": "my_rule", "category": "WORDING", "pattern": "...",
                    "severity": 2, "message": "...", "suggestion": "..."}]
}
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.deai.rules import DEFAULT_CATALOG, RuleCatalog
from mediaflow.repositories.settings import SqlAlchemySettingRepository

SETTING_DEAI_RULES = "deai_rules"

DEFAULT_DEAI_RULES_CONFIG = {"disabled_keys": [], "custom_rules": []}


@dataclass(frozen=True)
class RulesConfig:
    disabled_keys: frozenset[str] = frozenset()
    custom_rules: tuple[dict, ...] = ()
    catalog: RuleCatalog = field(default_factory=lambda: DEFAULT_CATALOG)


class DeAIRulesService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    async def get_config(self) -> dict:
        async with self._factory() as session:
            stored = await SqlAlchemySettingRepository(session).get_value(SETTING_DEAI_RULES)
        merged = dict(DEFAULT_DEAI_RULES_CONFIG)
        if stored:
            merged.update(stored)
        return merged

    async def save_config(self, patch: dict) -> dict:
        current = await self.get_config()
        disabled = patch.get("disabled_keys", current.get("disabled_keys", []))
        custom = patch.get("custom_rules", current.get("custom_rules", []))
        if not isinstance(disabled, list):
            disabled = []
        if not isinstance(custom, list):
            custom = []
        merged = {"disabled_keys": [str(k) for k in disabled], "custom_rules": custom}
        async with self._factory() as session:
            await SqlAlchemySettingRepository(session).put_value(SETTING_DEAI_RULES, merged)
            await session.commit()
        return merged

    async def load(self) -> RulesConfig:
        config = await self.get_config()
        return RulesConfig(
            disabled_keys=frozenset(str(k) for k in config.get("disabled_keys", [])),
            custom_rules=tuple(config.get("custom_rules", [])),
        )
