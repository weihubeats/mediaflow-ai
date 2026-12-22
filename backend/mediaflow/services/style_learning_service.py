"""范文学习服务：管理多篇范文、提取结构化特征、生成/审批/停用/删除规则与对比文章。"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.generation.style_learning import (
    compare_style_features,
    derive_rule_proposals,
    extract_style_features,
)
from mediaflow.models.article import Article
from mediaflow.models.style import (
    STYLE_RULE_APPROVED,
    STYLE_RULE_DISABLED,
    STYLE_RULE_PROPOSED,
    StyleReference,
    StyleRule,
)


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def serialize_rule(rule: StyleRule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "reference_id": rule.reference_id,
        "field": rule.field,
        "category": rule.category,
        "label": rule.label,
        "rule": rule.rule,
        "rule_value": rule.rule_value,
        "description": rule.description,
        "confidence": rule.confidence,
        "evidence": rule.evidence,
        "status": rule.status,
        "manually_edited": rule.manually_edited,
        "approved_at": _iso(rule.approved_at),
        "disabled_at": _iso(rule.disabled_at),
        "created_at": _iso(rule.created_at),
        "updated_at": _iso(rule.updated_at),
    }


def serialize_reference(
    reference: StyleReference, rules: list[StyleRule] | None = None
) -> dict[str, Any]:
    rules = rules or []
    return {
        "id": reference.id,
        "title": reference.title,
        "source": reference.source,
        "platform": reference.platform,
        "content": reference.content,
        "content_hash": reference.content_hash,
        "char_count": reference.char_count,
        "enabled": reference.enabled,
        "features": reference.features or {},
        "metadata": reference.metadata_json or {},
        "rule_counts": {
            "total": len(rules),
            "proposed": sum(1 for r in rules if r.status == STYLE_RULE_PROPOSED),
            "approved": sum(1 for r in rules if r.status == STYLE_RULE_APPROVED),
            "disabled": sum(1 for r in rules if r.status == STYLE_RULE_DISABLED),
        },
        "created_at": _iso(reference.created_at),
        "updated_at": _iso(reference.updated_at),
    }


class StyleLearningService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    async def create_reference(self, body: dict[str, Any]) -> dict[str, Any]:
        title = str(body.get("title") or "").strip()[:255]
        content = str(body.get("content") or "").strip()
        if not content:
            raise ValidationError("范文正文不能为空")
        source = str(body.get("source") or "wechat").strip()[:64] or "wechat"
        platform = str(body.get("platform") or "wechat").strip()[:32] or "wechat"
        metadata = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        features = extract_style_features(content, title=title)
        reference = StyleReference(
            title=title or "未命名范文",
            source=source,
            platform=platform,
            content=content,
            content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            char_count=len(content),
            enabled=True,
            features=features,
            metadata_json=metadata,
        )
        async with self._factory() as session:
            session.add(reference)
            await session.commit()
            await session.refresh(reference)
            return serialize_reference(reference, [])

    async def list_references(self, *, include_disabled: bool = True) -> dict[str, Any]:
        async with self._factory() as session:
            stmt = select(StyleReference).order_by(StyleReference.created_at.desc())
            if not include_disabled:
                stmt = stmt.where(StyleReference.enabled.is_(True))
            refs = (await session.execute(stmt)).scalars().all()
            rules = (
                await session.execute(select(StyleRule).order_by(StyleRule.created_at.asc()))
            ).scalars().all()
        by_ref: dict[str, list[StyleRule]] = {}
        for rule in rules:
            if rule.reference_id:
                by_ref.setdefault(rule.reference_id, []).append(rule)
        items = [serialize_reference(ref, by_ref.get(ref.id, [])) for ref in refs]
        return {"items": items, "total": len(items)}

    async def get_reference(self, reference_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            ref = await session.get(StyleReference, reference_id)
            if ref is None:
                raise NotFoundError(f"范文不存在: {reference_id}")
            rules = (
                await session.execute(
                    select(StyleRule)
                    .where(StyleRule.reference_id == reference_id)
                    .order_by(StyleRule.created_at.asc())
                )
            ).scalars().all()
        return {**serialize_reference(ref, list(rules)), "rules": [serialize_rule(r) for r in rules]}

    async def update_reference(self, reference_id: str, body: dict[str, Any]) -> dict[str, Any]:
        async with self._factory() as session:
            ref = await session.get(StyleReference, reference_id)
            if ref is None:
                raise NotFoundError(f"范文不存在: {reference_id}")
            if "title" in body:
                ref.title = str(body.get("title") or "").strip()[:255] or ref.title
            if "platform" in body:
                ref.platform = str(body.get("platform") or ref.platform).strip()[:32]
            if "source" in body:
                ref.source = str(body.get("source") or ref.source).strip()[:64]
            if "enabled" in body:
                ref.enabled = bool(body.get("enabled"))
            if "content" in body and str(body.get("content") or "").strip():
                content = str(body.get("content")).strip()
                ref.content = content
                ref.char_count = len(content)
                ref.content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
                ref.features = extract_style_features(content, title=ref.title)
            if isinstance(body.get("metadata"), dict):
                ref.metadata_json = body["metadata"]
            ref.updated_at = utcnow()
            await session.commit()
            await session.refresh(ref)
            rules = (
                await session.execute(select(StyleRule).where(StyleRule.reference_id == ref.id))
            ).scalars().all()
        return {
            **serialize_reference(ref, list(rules)),
            "rules": [serialize_rule(r) for r in rules],
        }

    async def delete_reference(self, reference_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            ref = await session.get(StyleReference, reference_id)
            if ref is None:
                raise NotFoundError(f"范文不存在: {reference_id}")
            rules = (
                await session.execute(select(StyleRule).where(StyleRule.reference_id == reference_id))
            ).scalars().all()
            for rule in rules:
                await session.delete(rule)
            await session.delete(ref)
            await session.commit()
        return {"deleted": True, "id": reference_id}

    async def analyze_reference(self, reference_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            ref = await session.get(StyleReference, reference_id)
            if ref is None:
                raise NotFoundError(f"范文不存在: {reference_id}")
            features = extract_style_features(ref.content, title=ref.title)
            ref.features = features
            ref.updated_at = utcnow()
            proposals = derive_rule_proposals(features, reference_id=reference_id)
            existing = (
                await session.execute(select(StyleRule).where(StyleRule.reference_id == reference_id))
            ).scalars().all()
            by_field = {rule.field: rule for rule in existing}
            for proposal in proposals:
                rule = by_field.get(proposal["field"])
                if rule is None:
                    rule = StyleRule(reference_id=reference_id, field=proposal["field"])
                    session.add(rule)
                if rule.status == STYLE_RULE_APPROVED and not rule.manually_edited:
                    # 人工已批准的规则不静默改写，只刷新证据与说明
                    rule.description = proposal["description"]
                    rule.evidence = proposal["evidence"]
                    continue
                if rule.status in (STYLE_RULE_APPROVED, STYLE_RULE_DISABLED):
                    continue
                rule.category = proposal["category"]
                rule.label = proposal["label"]
                rule.rule = proposal["rule"]
                rule.rule_value = proposal["rule_value"]
                rule.description = proposal["description"]
                rule.confidence = proposal["confidence"]
                rule.evidence = proposal["evidence"]
                rule.updated_at = utcnow()
            await session.commit()
        return await self.get_reference(reference_id)

    async def list_rules(
        self,
        *,
        status: str | None = None,
        reference_id: str | None = None,
        field: str | None = None,
    ) -> dict[str, Any]:
        async with self._factory() as session:
            stmt = select(StyleRule).order_by(StyleRule.created_at.asc())
            if status:
                stmt = stmt.where(StyleRule.status == status)
            if reference_id:
                stmt = stmt.where(StyleRule.reference_id == reference_id)
            if field:
                stmt = stmt.where(StyleRule.field == field)
            rules = (await session.execute(stmt)).scalars().all()
        items = [serialize_rule(rule) for rule in rules]
        return {"items": items, "total": len(items)}

    async def update_rule(self, rule_id: str, body: dict[str, Any]) -> dict[str, Any]:
        async with self._factory() as session:
            rule = await session.get(StyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            if "rule" in body and str(body.get("rule") or "").strip():
                rule.rule = str(body["rule"]).strip()
            if "label" in body and str(body.get("label") or "").strip():
                rule.label = str(body["label"]).strip()[:100]
            if "rule_value" in body:
                rule.rule_value = body["rule_value"]
                if "rule" not in body or not str(body.get("rule") or "").strip():
                    value = body["rule_value"]
                    if isinstance(value, list):
                        text = "、".join(str(item) for item in value)
                    else:
                        text = str(value or "")
                    if text:
                        rule.rule = f"{rule.label or rule.field}：{text}"
            if "description" in body:
                rule.description = str(body.get("description") or "").strip()
            if "confidence" in body:
                try:
                    rule.confidence = max(0.0, min(1.0, float(body["confidence"])))
                except (TypeError, ValueError):
                    pass
            rule.manually_edited = True
            rule.updated_at = utcnow()
            await session.commit()
            await session.refresh(rule)
        return serialize_rule(rule)

    async def approve_rule(self, rule_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            rule = await session.get(StyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            rule.status = STYLE_RULE_APPROVED
            rule.approved_at = utcnow()
            rule.disabled_at = None
            rule.updated_at = utcnow()
            await session.commit()
            await session.refresh(rule)
        return serialize_rule(rule)

    async def disable_rule(self, rule_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            rule = await session.get(StyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            rule.status = STYLE_RULE_DISABLED
            rule.disabled_at = utcnow()
            rule.updated_at = utcnow()
            await session.commit()
            await session.refresh(rule)
        return serialize_rule(rule)

    async def delete_rule(self, rule_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            rule = await session.get(StyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            await session.delete(rule)
            await session.commit()
        return {"deleted": True, "id": rule_id}

    async def approved_rules(self) -> list[dict[str, Any]]:
        async with self._factory() as session:
            rules = (
                await session.execute(
                    select(StyleRule)
                    .where(StyleRule.status == STYLE_RULE_APPROVED)
                    .order_by(StyleRule.created_at.asc())
                )
            ).scalars().all()
        return [serialize_rule(rule) for rule in rules]

    async def approved_rule_texts(self) -> list[str]:
        rules = await self.approved_rules()
        return [str(item.get("rule") or "").strip() for item in rules if str(item.get("rule") or "").strip()]

    async def compare_reference(
        self,
        reference_id: str,
        *,
        article_id: str | None = None,
        content: str | None = None,
        title: str = "",
    ) -> dict[str, Any]:
        async with self._factory() as session:
            ref = await session.get(StyleReference, reference_id)
            if ref is None:
                raise NotFoundError(f"范文不存在: {reference_id}")
            ref_features = ref.features or extract_style_features(ref.content, title=ref.title)
            article_content = str(content or "")
            article_title = title
            if article_id:
                article = await session.get(Article, article_id)
                if article is None:
                    raise NotFoundError(f"文章不存在: {article_id}")
                article_content = article.content or ""
                article_title = article.title or ""
            if not article_content.strip():
                raise ValidationError("需要提供 article_id 或 content 用于对比")
        article_features = extract_style_features(article_content, title=article_title)
        comparison = compare_style_features(ref_features, article_features)
        return {
            "reference_id": reference_id,
            "article_id": article_id,
            "reference": {
                "title": ref.title,
                "features": ref_features,
            },
            "article": {
                "title": article_title,
                "features": article_features,
            },
            **comparison,
        }
