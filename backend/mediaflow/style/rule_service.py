"""rule_service（第四节）：规则 CRUD、合并、冲突识别、权重调整。"""

from __future__ import annotations

import difflib
import logging
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.models.pipeline import PromptTemplate  # noqa: F401  (确保模型注册)
from mediaflow.style.common import (
    merge_confidence,
    normalize_category,
    normalize_platform,
    rule_fingerprint,
    weight_for,
)
from mediaflow.style.models import (
    CATEGORIES,
    SOURCE_MANUAL,
    SOURCES,
    StyleRule,
)

logger = logging.getLogger(__name__)


class RuleService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    # ---- 查询 ----

    async def list_rules(
        self,
        *,
        category: str | None = None,
        platform: str | None = None,
        article_type: str | None = None,
        enabled: bool | None = None,
    ) -> list[StyleRule]:
        async with self._factory() as session:
            stmt = select(StyleRule).order_by(StyleRule.weight.desc(), StyleRule.confidence.desc())
            if category:
                stmt = stmt.where(StyleRule.category == category)
            if platform:
                stmt = stmt.where(StyleRule.platform.in_(("", platform)))
            if article_type:
                stmt = stmt.where(StyleRule.article_type.in_(("", article_type)))
            if enabled is not None:
                stmt = stmt.where(StyleRule.enabled == enabled)
            rows = (await session.execute(stmt)).scalars().all()
            for row in rows:
                session.expunge(row)
            return list(rows)

    async def get_rule(self, rule_id: str) -> StyleRule:
        async with self._factory() as session:
            row = await session.get(StyleRule, rule_id)
            if row is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            session.expunge(row)
            return row

    # ---- 创建（手动）与合并 ----

    async def add_rule(
        self,
        *,
        category: str,
        rule: str,
        source: str = SOURCE_MANUAL,
        confidence: float = 0.9,
        evidence: list[dict] | None = None,
        platform: str = "",
        article_type: str = "",
        suggested_action: str = "",
    ) -> tuple[StyleRule, bool]:
        """新增规则；指纹已存在时合并（evidence++、置信度提升）。返回 (rule, created)。"""
        category = normalize_category(category)
        if not category:
            raise ValidationError(f"风格类别必须是 {'/'.join(CATEGORIES)} 之一")
        rule = (rule or "").strip()
        if not rule:
            raise ValidationError("规则内容不能为空")
        if source not in SOURCES:
            raise ValidationError(f"未知规则来源: {source}")
        platform = normalize_platform(platform)

        fingerprint = rule_fingerprint(rule)
        async with self._factory() as session:
            existing = (await session.execute(
                select(StyleRule).where(StyleRule.fingerprint == fingerprint)
            )).scalar_one_or_none()
            if existing is not None:
                existing.evidence_count += 1
                existing.confidence = merge_confidence(existing.confidence, confidence)
                existing.weight = weight_for(existing.evidence_count)
                merged_evidence = list(existing.evidence or []) + list(evidence or [])
                existing.evidence = merged_evidence[-20:]
                existing.updated_at = utcnow()
                await session.commit()
                session.expunge(existing)
                return existing, False

            row = StyleRule(
                category=category,
                rule=rule,
                fingerprint=fingerprint,
                source=source,
                confidence=confidence,
                weight=weight_for(1),
                evidence_count=1,
                evidence=list(evidence or [])[:20],
                platform=platform,
                article_type=article_type or "",
            )
            session.add(row)
            await session.commit()
            session.expunge(row)
            return row, True

    async def update_rule(self, rule_id: str, *, rule: str | None = None,
                          enabled: bool | None = None,
                          weight: float | None = None) -> StyleRule:
        async with self._factory() as session:
            row = await session.get(StyleRule, rule_id)
            if row is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            if rule is not None:
                rule = rule.strip()
                if not rule:
                    raise ValidationError("规则内容不能为空")
                row.rule = rule
                row.fingerprint = rule_fingerprint(rule)
            if enabled is not None:
                row.enabled = enabled
            if weight is not None:
                if not 0.1 <= weight <= 3.0:
                    raise ValidationError("权重必须在 0.1-3.0 之间")
                row.weight = weight
            row.updated_at = utcnow()
            await session.commit()
            session.expunge(row)
            return row

    async def delete_rule(self, rule_id: str) -> None:
        async with self._factory() as session:
            row = await session.get(StyleRule, rule_id)
            if row is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            await session.delete(row)
            await session.commit()

    # ---- 冲突识别 ----

    async def detect_conflicts(self, *, similarity_threshold: float = 0.45) -> list[dict]:
        """同类别内语义相近但指纹不同的规则对（疑似互相冲突/重复）。"""
        rules = await self.list_rules(enabled=None)
        conflicts: list[dict] = []
        seen: set[frozenset] = set()
        for i, a in enumerate(rules):
            for b in rules[i + 1:]:
                if a.category != b.category:
                    continue
                if a.platform and b.platform and a.platform != b.platform:
                    continue
                if a.article_type and b.article_type and a.article_type != b.article_type:
                    continue
                pair_key = frozenset({a.id, b.id})
                if pair_key in seen:
                    continue
                ratio = difflib.SequenceMatcher(
                    None, re.sub(r"\W", "", a.rule), re.sub(r"\W", "", b.rule)
                ).ratio()
                if similarity_threshold <= ratio < 0.92:  # 相近但不是同一条
                    seen.add(pair_key)
                    conflicts.append({
                        "rule_a": self._serialize(a),
                        "rule_b": self._serialize(b),
                        "similarity": round(ratio, 2),
                    })
        return conflicts

    async def merge_rules(self, keep_id: str, drop_id: str) -> StyleRule:
        """人工合并两条规则：证据并入保留方，另一条删除。"""
        keep = await self.get_rule(keep_id)
        drop = await self.get_rule(drop_id)
        if keep.id == drop.id:
            raise ValidationError("不能合并同一条规则")
        async with self._factory() as session:
            row = await session.get(StyleRule, keep_id)
            if row is None:
                raise NotFoundError(f"风格规则不存在: {keep_id}")
            row.evidence = list(row.evidence or []) + list(drop.evidence or [])
            row.evidence_count += drop.evidence_count
            row.confidence = merge_confidence(row.confidence, drop.confidence)
            row.weight = weight_for(row.evidence_count)
            row.updated_at = utcnow()
            await session.commit()
        await self.delete_rule(drop_id)
        return await self.get_rule(keep_id)

    # ---- 画像（第十节：个人写作画像） ----

    async def profile(self) -> dict:
        rules = await self.list_rules(enabled=None)
        by_category: dict[str, dict] = {}
        for rule in rules:
            bucket = by_category.setdefault(rule.category, {
                "total": 0, "enabled": 0, "avg_confidence": 0.0, "rules": [],
            })
            bucket["total"] += 1
            if rule.enabled:
                bucket["enabled"] += 1
            bucket["rules"].append(self._serialize(rule))
        for bucket in by_category.values():
            confidences = [r["confidence"] for r in bucket["rules"]]
            bucket["avg_confidence"] = round(sum(confidences) / len(confidences), 2) if confidences else 0.0
        return {
            "total_rules": len(rules),
            "enabled_rules": len([r for r in rules if r.enabled]),
            "by_category": by_category,
            "platforms": sorted({r.platform or "generic" for r in rules}),
        }

    @staticmethod
    def _serialize(rule: StyleRule) -> dict:
        return {
            "id": rule.id,
            "category": rule.category,
            "rule": rule.rule,
            "fingerprint": rule.fingerprint,
            "source": rule.source,
            "confidence": round(rule.confidence, 2),
            "weight": round(rule.weight, 2),
            "evidence_count": rule.evidence_count,
            "evidence": rule.evidence,
            "enabled": rule.enabled,
            "platform": rule.platform or "generic",
            "article_type": rule.article_type,
            "conflict_with": rule.conflict_with,
            "created_at": rule.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if rule.created_at else None,
            "updated_at": rule.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ") if rule.updated_at else None,
        }
