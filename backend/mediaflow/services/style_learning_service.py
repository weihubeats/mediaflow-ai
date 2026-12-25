"""范文学习服务：管理多篇范文、提取结构化特征、生成/审批/停用/删除规则与对比文章；
并扩展人工终稿风格学习样本、学习规则版本与来源追溯。
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.generation.author_style_learning import (
    HIGH_CONFIDENCE_THRESHOLD,
    MIN_STABLE_SAMPLES,
    PROFILE_FIELD_BY_RULE_FIELD,
    analyze_edit_sample,
    derive_learned_rule_candidates,
)
from mediaflow.generation.models import GenerationJob
from mediaflow.generation.profiles import DEFAULT_AUTHOR_PROFILE, SETTING_AUTHOR_PROFILE
from mediaflow.generation.style_learning import (
    compare_style_features,
    derive_rule_proposals,
    extract_style_features,
)
from mediaflow.models.article import (
    VERSION_SOURCE_AI,
    Article,
    ArticleVersion,
)
from mediaflow.models.style import (
    LEARNED_RULE_APPROVED,
    LEARNED_RULE_CREATED,
    LEARNED_RULE_DISABLED,
    LEARNED_RULE_UPDATED,
    STYLE_RULE_APPROVED,
    STYLE_RULE_DISABLED,
    STYLE_RULE_PROPOSED,
    LearnedStyleRule,
    LearnedStyleRuleVersion,
    StyleLearningSample,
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


def serialize_learning_sample(sample: StyleLearningSample) -> dict[str, Any]:
    return {
        "id": sample.id,
        "article_id": sample.article_id,
        "run_id": sample.run_id,
        "article_type": sample.article_type or "",
        "platform": sample.platform or "",
        "ai_title": sample.ai_title or "",
        "final_title": sample.final_title or "",
        "ai_content": sample.ai_content or "",
        "final_content": sample.final_content or "",
        "diff": sample.diff_json or {},
        "analysis": sample.analysis or {},
        "confirmed": bool(sample.confirmed),
        "confirmed_at": _iso(sample.confirmed_at),
        "modified_at": _iso(sample.modified_at),
        "created_at": _iso(sample.created_at),
        "updated_at": _iso(sample.updated_at),
    }


def _rule_snapshot(rule: LearnedStyleRule) -> dict[str, Any]:
    return {
        "learned_rule": rule.learned_rule,
        "field": rule.field,
        "category": rule.category,
        "label": rule.label,
        "article_type": rule.article_type,
        "platform": rule.platform,
        "rule_value": rule.rule_value,
        "description": rule.description,
        "evidence": rule.evidence,
        "confidence": rule.confidence,
        "sample_count": rule.sample_count,
        "source_samples": list(rule.source_samples or []),
        "status": rule.status,
        "manually_edited": bool(rule.manually_edited),
    }


def serialize_learned_rule(rule: LearnedStyleRule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "learned_rule": rule.learned_rule,
        "rule": rule.learned_rule,
        "field": rule.field,
        "category": rule.category,
        "label": rule.label,
        "article_type": rule.article_type or "",
        "platform": rule.platform or "",
        "rule_value": rule.rule_value,
        "description": rule.description,
        "evidence": rule.evidence,
        "confidence": rule.confidence,
        "sample_count": rule.sample_count,
        "source_samples": list(rule.source_samples or []),
        "status": rule.status,
        "manually_edited": bool(rule.manually_edited),
        "approved_at": _iso(rule.approved_at),
        "disabled_at": _iso(rule.disabled_at),
        "created_at": _iso(rule.created_at),
        "updated_at": _iso(rule.updated_at),
    }


def serialize_rule_version(version: LearnedStyleRuleVersion) -> dict[str, Any]:
    snapshot = dict(version.snapshot or {})
    return {
        "id": version.id,
        "rule_id": version.rule_id,
        "version": version.version,
        "action": version.action,
        "note": version.note or "",
        "created_by": version.created_by or "system",
        "created_at": _iso(version.created_at),
        "snapshot": snapshot,
        **snapshot,
    }


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    text = str(value or "").strip()
    if not text:
        return None
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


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

    # ---- 作者风格学习：人工终稿样本 ----

    async def create_learning_sample(self, body: dict[str, Any]) -> dict[str, Any]:
        """记录一次「AI 原稿 → 人工终稿」样本；只有显式确认后才作为高权重学习样本。"""
        if not isinstance(body, dict):
            raise ValidationError("请求体必须是对象")
        article_id = str(body.get("article_id") or "").strip() or None
        run_id = str(body.get("run_id") or "").strip() or None
        article_type = str(body.get("article_type") or "").strip()[:32]
        platform = str(body.get("platform") or "").strip()[:32]
        ai_title = str(body.get("ai_title") or "").strip()[:255]
        final_title = str(body.get("final_title") or "").strip()[:255]
        ai_content = str(body.get("ai_content") or "")
        final_content = str(body.get("final_content") or body.get("content") or "")
        modified_at = _parse_datetime(body.get("modified_at"))
        confirmed = bool(body.get("confirmed") or body.get("confirm_as_style_sample"))

        if article_id:
            async with self._factory() as session:
                article = await session.get(Article, article_id)
                if article is None:
                    raise NotFoundError(f"文章不存在: {article_id}")
                if not article_type:
                    article_type = (article.article_type or "").strip()[:32]
                if not platform:
                    platform = (article.publish_platform or "").strip()[:32]
                if not final_title:
                    final_title = (article.title or "").strip()[:255]
                if not final_content:
                    final_content = article.content or ""
                if modified_at is None:
                    modified_at = article.last_version_at or article.updated_at
                if not run_id:
                    job = (
                        await session.execute(
                            select(GenerationJob)
                            .where(GenerationJob.article_id == article_id)
                            .order_by(GenerationJob.created_at.desc())
                        )
                    ).scalars().first()
                    if job is not None:
                        run_id = job.id
                        if not ai_content:
                            final_artifact = (job.artifacts or {}).get("final_article")
                            if isinstance(final_artifact, dict):
                                ai_content = str(final_artifact.get("content") or "")
                                if not ai_title:
                                    ai_title = str(final_artifact.get("title") or "")[:255]
                        if not article_type:
                            article_type = (job.article_type or "")[:32]
                        if not platform:
                            platform = (job.platform or "")[:32]
                if not ai_content:
                    ai_version = (
                        await session.execute(
                            select(ArticleVersion)
                            .where(
                                ArticleVersion.article_id == article_id,
                                ArticleVersion.source == VERSION_SOURCE_AI,
                            )
                            .order_by(ArticleVersion.version_no.desc())
                        )
                    ).scalars().first()
                    if ai_version is not None:
                        ai_content = ai_version.content or ""
                        if not ai_title:
                            ai_title = (ai_version.title or "")[:255]

        final_content = final_content.strip()
        if not final_content:
            raise ValidationError("人工终稿内容不能为空")
        if modified_at is None:
            modified_at = utcnow()
        analysis = analyze_edit_sample(
            ai_content,
            final_content,
            ai_title=ai_title,
            final_title=final_title,
        )
        diff_payload = analysis.pop("diff", {})
        sample = StyleLearningSample(
            article_id=article_id,
            run_id=run_id,
            article_type=article_type,
            platform=platform,
            ai_title=ai_title,
            final_title=final_title,
            ai_content=ai_content,
            final_content=final_content,
            diff_json=diff_payload,
            analysis=analysis,
            confirmed=False,
            confirmed_at=None,
            modified_at=modified_at,
        )
        async with self._factory() as session:
            session.add(sample)
            await session.commit()
            await session.refresh(sample)
        if confirmed:
            return await self.confirm_learning_sample(sample.id)
        return serialize_learning_sample(sample)

    async def list_learning_samples(
        self,
        *,
        confirmed: bool | None = None,
        article_id: str | None = None,
        article_type: str | None = None,
        platform: str | None = None,
    ) -> dict[str, Any]:
        async with self._factory() as session:
            stmt = select(StyleLearningSample).order_by(StyleLearningSample.created_at.desc())
            if confirmed is not None:
                stmt = stmt.where(StyleLearningSample.confirmed.is_(confirmed))
            if article_id:
                stmt = stmt.where(StyleLearningSample.article_id == article_id)
            if article_type:
                stmt = stmt.where(StyleLearningSample.article_type == article_type)
            if platform:
                stmt = stmt.where(StyleLearningSample.platform == platform)
            rows = (await session.execute(stmt)).scalars().all()
        items = [serialize_learning_sample(row) for row in rows]
        return {"items": items, "total": len(items)}

    async def get_learning_sample(self, sample_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            sample = await session.get(StyleLearningSample, sample_id)
            if sample is None:
                raise NotFoundError(f"风格学习样本不存在: {sample_id}")
            return serialize_learning_sample(sample)

    async def confirm_learning_sample(self, sample_id: str) -> dict[str, Any]:
        """用户显式确认终稿作为高权重风格学习样本，并触发候选规则推导。"""
        async with self._factory() as session:
            sample = await session.get(StyleLearningSample, sample_id)
            if sample is None:
                raise NotFoundError(f"风格学习样本不存在: {sample_id}")
            sample.confirmed = True
            sample.confirmed_at = utcnow()
            sample.updated_at = utcnow()
            await session.commit()
            await session.refresh(sample)
        summary = await self.analyze_confirmed_samples()
        detail = await self.get_learning_sample(sample_id)
        return {**detail, "analysis_summary": summary}

    async def delete_learning_sample(self, sample_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            sample = await session.get(StyleLearningSample, sample_id)
            if sample is None:
                raise NotFoundError(f"风格学习样本不存在: {sample_id}")
            await session.delete(sample)
            await session.commit()
        return {"deleted": True, "id": sample_id}

    async def _record_rule_version(
        self,
        session: AsyncSession,
        rule: LearnedStyleRule,
        *,
        action: str,
        note: str = "",
        created_by: str = "system",
    ) -> LearnedStyleRuleVersion:
        max_version = (
            await session.execute(
                select(func.max(LearnedStyleRuleVersion.version)).where(
                    LearnedStyleRuleVersion.rule_id == rule.id
                )
            )
        ).scalar_one_or_none()
        version = LearnedStyleRuleVersion(
            rule_id=rule.id,
            version=int(max_version or 0) + 1,
            action=action,
            snapshot=_rule_snapshot(rule),
            note=(note or "")[:255],
            created_by=created_by[:32],
        )
        session.add(version)
        return version

    async def analyze_confirmed_samples(self) -> dict[str, Any]:
        """基于全部已确认终稿聚合稳定规则，提出/更新候选规则（不自动批准）。"""
        async with self._factory() as session:
            samples = (
                await session.execute(
                    select(StyleLearningSample)
                    .where(StyleLearningSample.confirmed.is_(True))
                    .order_by(StyleLearningSample.created_at.asc())
                )
            ).scalars().all()
            sample_payloads = [
                {
                    "id": sample.id,
                    "article_type": sample.article_type or "",
                    "platform": sample.platform or "",
                    "final_title": sample.final_title or "",
                    "final_content": sample.final_content or "",
                    "analysis": sample.analysis or {},
                }
                for sample in samples
            ]
            candidates = derive_learned_rule_candidates(sample_payloads)
            existing_rules = (
                await session.execute(
                    select(LearnedStyleRule).order_by(LearnedStyleRule.created_at.asc())
                )
            ).scalars().all()
            by_key = {
                (rule.field, rule.article_type or "", rule.platform or ""): rule
                for rule in existing_rules
            }
            created = 0
            updated = 0
            for candidate in candidates:
                key = (
                    str(candidate.get("field") or ""),
                    str(candidate.get("article_type") or ""),
                    str(candidate.get("platform") or ""),
                )
                rule = by_key.get(key)
                if rule is None:
                    rule = LearnedStyleRule(
                        field=key[0],
                        category=str(candidate.get("category") or key[0]),
                        label=str(candidate.get("label") or "")[:100],
                        article_type=key[1],
                        platform=key[2],
                        learned_rule=str(candidate.get("learned_rule") or ""),
                        rule_value=candidate.get("rule_value"),
                        description=str(candidate.get("description") or ""),
                        evidence=str(candidate.get("evidence") or ""),
                        confidence=float(candidate.get("confidence") or 0.0),
                        sample_count=int(candidate.get("sample_count") or 0),
                        source_samples=list(candidate.get("source_samples") or []),
                        status=str(candidate.get("status") or STYLE_RULE_PROPOSED),
                        manually_edited=False,
                    )
                    session.add(rule)
                    await session.flush()
                    await self._record_rule_version(
                        session,
                        rule,
                        action=LEARNED_RULE_CREATED,
                        note="从确认终稿自动提出候选规则",
                    )
                    by_key[key] = rule
                    created += 1
                    continue

                changed = False
                new_stats = {
                    "confidence": float(candidate.get("confidence") or 0.0),
                    "sample_count": int(candidate.get("sample_count") or 0),
                    "source_samples": list(candidate.get("source_samples") or []),
                    "evidence": str(candidate.get("evidence") or ""),
                    "description": str(candidate.get("description") or ""),
                }
                for attr, value in new_stats.items():
                    if getattr(rule, attr) != value:
                        setattr(rule, attr, value)
                        changed = True
                # 已批准/已停用/人工编辑过的规则不静默改写规则正文与状态
                if rule.status == STYLE_RULE_PROPOSED and not rule.manually_edited:
                    for attr, value in (
                        ("category", str(candidate.get("category") or key[0])),
                        ("label", str(candidate.get("label") or "")[:100]),
                        ("learned_rule", str(candidate.get("learned_rule") or "")),
                        ("rule_value", candidate.get("rule_value")),
                    ):
                        if getattr(rule, attr) != value:
                            setattr(rule, attr, value)
                            changed = True
                if changed:
                    rule.updated_at = utcnow()
                    await session.flush()
                    await self._record_rule_version(
                        session,
                        rule,
                        action=LEARNED_RULE_UPDATED,
                        note="根据确认终稿样本更新规则统计",
                    )
                    updated += 1
            await session.commit()
        return {
            "analyzed_samples": len(sample_payloads),
            "proposed": created,
            "updated": updated,
            "min_samples": MIN_STABLE_SAMPLES,
            "high_confidence_threshold": HIGH_CONFIDENCE_THRESHOLD,
        }

    # ---- 作者风格学习：规则管理 ----

    async def list_learned_rules(
        self,
        *,
        status: str | None = None,
        category: str | None = None,
        article_type: str | None = None,
        platform: str | None = None,
        min_confidence: float | None = None,
    ) -> dict[str, Any]:
        async with self._factory() as session:
            stmt = select(LearnedStyleRule).order_by(
                LearnedStyleRule.article_type.asc(),
                LearnedStyleRule.field.asc(),
                LearnedStyleRule.created_at.asc(),
            )
            if status:
                stmt = stmt.where(LearnedStyleRule.status == status)
            if category:
                stmt = stmt.where(LearnedStyleRule.category == category)
            if article_type is not None:
                stmt = stmt.where(LearnedStyleRule.article_type == article_type)
            if platform is not None:
                stmt = stmt.where(LearnedStyleRule.platform == platform)
            if min_confidence is not None:
                stmt = stmt.where(LearnedStyleRule.confidence >= min_confidence)
            rules = (await session.execute(stmt)).scalars().all()
        items = [serialize_learned_rule(rule) for rule in rules]
        return {"items": items, "total": len(items)}

    async def get_learned_rule(self, rule_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            rule = await session.get(LearnedStyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格学习规则不存在: {rule_id}")
            versions = (
                await session.execute(
                    select(LearnedStyleRuleVersion)
                    .where(LearnedStyleRuleVersion.rule_id == rule_id)
                    .order_by(LearnedStyleRuleVersion.version.asc())
                )
            ).scalars().all()
            source_ids = [str(item) for item in (rule.source_samples or [])]
            sample_rows = []
            if source_ids:
                rows = (
                    await session.execute(
                        select(StyleLearningSample).where(StyleLearningSample.id.in_(source_ids))
                    )
                ).scalars().all()
                by_id = {row.id: row for row in rows}
                sample_rows = [by_id[sid] for sid in source_ids if sid in by_id]
        return {
            **serialize_learned_rule(rule),
            "source_sample_details": [serialize_learning_sample(row) for row in sample_rows],
            "versions": [serialize_rule_version(item) for item in versions],
        }

    async def update_learned_rule(self, rule_id: str, body: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValidationError("请求体必须是对象")
        async with self._factory() as session:
            rule = await session.get(LearnedStyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格学习规则不存在: {rule_id}")
            if "learned_rule" in body or "rule" in body:
                text = str(body.get("learned_rule") if "learned_rule" in body else body.get("rule") or "").strip()
                if text:
                    rule.learned_rule = text
            if "label" in body and str(body.get("label") or "").strip():
                rule.label = str(body["label"]).strip()[:100]
            if "category" in body and str(body.get("category") or "").strip():
                rule.category = str(body["category"]).strip()[:64]
            if "rule_value" in body:
                rule.rule_value = body["rule_value"]
                if "learned_rule" not in body and "rule" not in body:
                    value = body["rule_value"]
                    if isinstance(value, list):
                        text_value = "、".join(str(item) for item in value)
                    else:
                        text_value = str(value or "")
                    if text_value:
                        rule.learned_rule = f"{rule.label or rule.field}：{text_value}"
            if "confidence" in body:
                try:
                    rule.confidence = max(0.0, min(1.0, float(body["confidence"])))
                except (TypeError, ValueError):
                    pass
            if "article_type" in body:
                rule.article_type = str(body.get("article_type") or "").strip()[:32]
            if "platform" in body:
                rule.platform = str(body.get("platform") or "").strip()[:32]
            if "description" in body:
                rule.description = str(body.get("description") or "").strip()
            rule.manually_edited = True
            rule.updated_at = utcnow()
            await session.flush()
            await self._record_rule_version(
                session,
                rule,
                action=LEARNED_RULE_UPDATED,
                note=str(body.get("note") or "人工编辑学习规则")[:255],
                created_by="user",
            )
            await session.commit()
            await session.refresh(rule)
        return serialize_learned_rule(rule)

    async def _apply_rule_to_author_profile(
        self, rule: LearnedStyleRule
    ) -> dict[str, list[str]]:
        """批准规则后把可映射字段写入作者档案；用户已自定义的字段不覆盖。"""
        profile_field = PROFILE_FIELD_BY_RULE_FIELD.get(rule.field)
        if not profile_field:
            return {"applied": [], "skipped": []}
        value: Any = rule.rule_value
        if isinstance(value, list):
            value = [str(item).strip() for item in value if str(item).strip()]
        else:
            value = str(value or "").strip()
            if not value and "：" in (rule.learned_rule or ""):
                value = (rule.learned_rule or "").split("：", 1)[1].strip()
        if not value:
            return {"applied": [], "skipped": [profile_field]}
        from mediaflow.services.settings_service import SettingsService

        settings_service = SettingsService(self._factory)
        current_profile = await settings_service.get(SETTING_AUTHOR_PROFILE)
        current_value = current_profile.get(profile_field)
        default_value = DEFAULT_AUTHOR_PROFILE.get(profile_field)
        if current_value == value:
            return {"applied": [], "skipped": [profile_field]}
        # 仅当该字段仍是默认值/空值时自动写入，避免覆盖用户原有配置
        if current_value not in (None, "") and current_value != default_value:
            return {"applied": [], "skipped": [profile_field]}
        await settings_service.update(SETTING_AUTHOR_PROFILE, {profile_field: value})
        return {"applied": [profile_field], "skipped": []}

    async def approve_learned_rule(
        self, rule_id: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        payload = body if isinstance(body, dict) else {}
        apply_to_profile = bool(payload.get("apply_to_profile", True))
        async with self._factory() as session:
            rule = await session.get(LearnedStyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格学习规则不存在: {rule_id}")
            rule.status = STYLE_RULE_APPROVED
            rule.approved_at = utcnow()
            rule.disabled_at = None
            rule.updated_at = utcnow()
            await session.flush()
            await self._record_rule_version(
                session,
                rule,
                action=LEARNED_RULE_APPROVED,
                note=str(payload.get("note") or "用户批准学习规则")[:255],
                created_by="user",
            )
            await session.commit()
            await session.refresh(rule)
        profile_result = {"applied": [], "skipped": []}
        if apply_to_profile:
            profile_result = await self._apply_rule_to_author_profile(rule)
        return {**serialize_learned_rule(rule), "profile_updates": profile_result}

    async def disable_learned_rule(
        self, rule_id: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        payload = body if isinstance(body, dict) else {}
        async with self._factory() as session:
            rule = await session.get(LearnedStyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格学习规则不存在: {rule_id}")
            rule.status = STYLE_RULE_DISABLED
            rule.disabled_at = utcnow()
            rule.updated_at = utcnow()
            await session.flush()
            await self._record_rule_version(
                session,
                rule,
                action=LEARNED_RULE_DISABLED,
                note=str(payload.get("note") or "用户停用学习规则")[:255],
                created_by="user",
            )
            await session.commit()
            await session.refresh(rule)
        return serialize_learned_rule(rule)

    async def delete_learned_rule(self, rule_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            rule = await session.get(LearnedStyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格学习规则不存在: {rule_id}")
            await session.delete(rule)
            await session.commit()
        return {"deleted": True, "id": rule_id}

    async def list_learned_rule_versions(self, rule_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            rule = await session.get(LearnedStyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格学习规则不存在: {rule_id}")
            versions = (
                await session.execute(
                    select(LearnedStyleRuleVersion)
                    .where(LearnedStyleRuleVersion.rule_id == rule_id)
                    .order_by(LearnedStyleRuleVersion.version.asc())
                )
            ).scalars().all()
        items = [serialize_rule_version(item) for item in versions]
        return {"rule_id": rule_id, "items": items, "versions": items, "total": len(items)}

    async def list_learned_rule_samples(self, rule_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            rule = await session.get(LearnedStyleRule, rule_id)
            if rule is None:
                raise NotFoundError(f"风格学习规则不存在: {rule_id}")
            source_ids = [str(item) for item in (rule.source_samples or [])]
            rows = []
            if source_ids:
                result = (
                    await session.execute(
                        select(StyleLearningSample).where(StyleLearningSample.id.in_(source_ids))
                    )
                ).scalars().all()
                by_id = {row.id: row for row in result}
                rows = [by_id[sid] for sid in source_ids if sid in by_id]
        items = [serialize_learning_sample(row) for row in rows]
        return {"rule_id": rule_id, "items": items, "total": len(items)}

    async def learned_rule_context(
        self,
        *,
        article_type: str | None = None,
        platform: str | None = None,
    ) -> list[dict[str, Any]]:
        """生成前读取生效的高置信度作者风格学习规则（按文章类型/平台过滤）。"""
        async with self._factory() as session:
            rules = (
                await session.execute(
                    select(LearnedStyleRule)
                    .where(
                        LearnedStyleRule.status == STYLE_RULE_APPROVED,
                        LearnedStyleRule.confidence >= HIGH_CONFIDENCE_THRESHOLD,
                        LearnedStyleRule.sample_count >= MIN_STABLE_SAMPLES,
                    )
                    .order_by(LearnedStyleRule.created_at.asc())
                )
            ).scalars().all()
        type_key = (article_type or "").strip()
        platform_key = (platform or "").strip()
        eligible: list[LearnedStyleRule] = []
        for rule in rules:
            rule_type = (rule.article_type or "").strip()
            rule_platform = (rule.platform or "").strip()
            if rule_type and type_key and rule_type != type_key:
                continue
            if rule_type and not type_key:
                # 未指定文章类型时只使用全局规则，避免把其他类型的偏好混入
                continue
            if rule_platform and platform_key and rule_platform != platform_key:
                continue
            eligible.append(rule)
        # 同字段优先更具体作用域（文章类型精确匹配 > 全局）与更高置信度
        best: dict[str, LearnedStyleRule] = {}
        for rule in eligible:
            field = rule.field or rule.id
            current = best.get(field)
            if current is None:
                best[field] = rule
                continue
            current_score = (
                (1 if current.article_type else 0)
                + (0.5 if current.platform else 0)
                + float(current.confidence or 0) / 1000.0
            )
            rule_score = (
                (1 if rule.article_type else 0)
                + (0.5 if rule.platform else 0)
                + float(rule.confidence or 0) / 1000.0
            )
            if rule_score > current_score:
                best[field] = rule
        ordered = sorted(
            best.values(),
            key=lambda rule: (
                -float(rule.confidence or 0),
                rule.field,
            ),
        )
        return [
            {
                "id": rule.id,
                "learned_rule": rule.learned_rule,
                "rule": rule.learned_rule,
                "field": rule.field,
                "category": rule.category,
                "label": rule.label,
                "rule_value": rule.rule_value,
                "confidence": rule.confidence,
                "sample_count": rule.sample_count,
                "source_samples": list(rule.source_samples or []),
                "article_type": rule.article_type or "",
                "platform": rule.platform or "",
                "status": rule.status,
            }
            for rule in ordered
        ]
