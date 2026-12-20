"""作者品牌学习服务（Prompt 05）：历史终稿分析、建议审核、手动优先与版本恢复。

核心原则：
- 自动学习只产生待审核提案，绝不未经用户确认修改全局 author_brand 配置；
- 手动修改配置会记录版本快照并把字段标记为 manual（手动配置优先）；
- 采纳建议按提案的作用域写入：仅公众号 → platform_overrides，仅某文章类型 →
  article_type_overrides，全平台/全类型才写全局；不会把局部习惯扩散到其他平台；
- 历史最多保留，可恢复到任意历史版本；拒绝/禁用的建议指纹不会被自动重复创建；
- 每次学习记录分析文章数、新增/更新/跳过提案与高置信度学习示例。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.branding.config import (
    _BOOL_FIELDS,
    _TEXT_FIELDS,
    AUTHOR_BRAND_DEFAULTS,
    SETTING_AUTHOR_BRAND,
    THEMES,
    clean_author_brand,
)
from mediaflow.branding.learning import (
    SUGGESTION_CONFIDENCE,
    analyze_brand_signals,
    normalize_expression,
)
from mediaflow.branding.models import (
    PROPOSAL_APPROVED,
    PROPOSAL_DISABLED,
    PROPOSAL_PENDING,
    PROPOSAL_REJECTED,
    AuthorBrandFieldMeta,
    AuthorBrandProposal,
    AuthorBrandRevision,
    BrandLearningRun,
)
from mediaflow.branding.service import AuthorBrandingService
from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.pipeline.article_types import (
    article_type_query_values,
    normalize_article_type,
)
from mediaflow.style.models import FinalDraft

logger = logging.getLogger(__name__)

LEARNING_LIMIT = 200
MAX_EVIDENCE = 20


def _now_iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _scope_key(platform: str, article_type: str) -> str:
    if platform:
        return f"platform:{platform}"
    if article_type:
        return f"type:{article_type}"
    return ""


def _meta_key(scope_key: str, field: str) -> str:
    return f"{scope_key}|{field}"


def _snapshot(config: dict) -> dict:
    return clean_author_brand(config)


def _field_value_for_kind(kind: str, value: str) -> str:
    if kind == "opening":
        return value.strip()
    if kind == "ending":
        return value.strip()
    if kind == "signature":
        return value.strip()
    return value.strip()


class BrandLearningService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], settings_service):
        self._factory = session_factory
        self._settings = settings_service
        self._branding = AuthorBrandingService(settings_service)

    # ------------------------------------------------------------------ 读取终稿

    async def _load_records(
        self,
        *,
        platform: str | None = None,
        article_type: str | None = None,
        limit: int = LEARNING_LIMIT,
    ) -> list[dict]:
        from mediaflow.models.article import ArticleVersion

        async with self._factory() as session:
            stmt = select(FinalDraft).order_by(FinalDraft.confirmed_at.asc()).limit(limit * 2)
            if platform:
                stmt = stmt.where(FinalDraft.platform == platform)
            if article_type:
                stmt = stmt.where(
                    FinalDraft.article_type.in_(article_type_query_values(article_type))
                )
            rows = (await session.execute(stmt)).scalars().all()
            rows = rows[-limit:] if len(rows) > limit else rows
            if not rows:
                return []
            article_ids = list({row.article_id for row in rows})
            versions = (await session.execute(
                select(ArticleVersion).where(ArticleVersion.article_id.in_(article_ids))
            )).scalars().all()
            version_map = {(v.article_id, v.version_no): v for v in versions}
            records: list[dict] = []
            for row in rows:
                ai_content = ""
                if row.ai_draft_version_no is not None:
                    ai_version = version_map.get((row.article_id, row.ai_draft_version_no))
                    if ai_version is not None:
                        ai_content = ai_version.content or ""
                if not ai_content:
                    ai_versions = [v for v in versions if v.article_id == row.article_id and v.source == "ai"]
                    if ai_versions:
                        ai_content = max(ai_versions, key=lambda v: v.version_no).content or ""
                records.append({
                    "draft_id": row.id,
                    "article_id": row.article_id,
                    "title": row.title,
                    "content": row.content or "",
                    "platform": row.platform or "generic",
                    "article_type": normalize_article_type(row.article_type or ""),
                    "ai_content": ai_content,
                    "confirmed_at": row.confirmed_at,
                })
        return records

    # ------------------------------------------------------------------ 学习主流程

    async def analyze_history(
        self,
        *,
        trigger: str = "manual",
        platform: str | None = None,
        article_type: str | None = None,
        limit: int = LEARNING_LIMIT,
        force: bool = False,
    ) -> dict:
        """分析历史终稿并生成/更新建议提案（不修改作者品牌配置）。"""
        records = await self._load_records(platform=platform, article_type=article_type, limit=limit)
        if not records:
            raise InvalidStateError("没有已确认的终稿可供学习，请先在文章编辑器确认终稿")

        analysis = analyze_brand_signals(records)
        candidates: list[dict] = analysis["candidates"]

        now = utcnow()
        async with self._factory() as session:
            run = BrandLearningRun(
                trigger=trigger,
                platform=platform or "",
                article_type=article_type or "",
                articles_analyzed=len(records),
                article_ids=[r["article_id"] for r in records][-50:],
                highlights=[],
            )
            session.add(run)
            await session.commit()
            run_id = run.id

        created = updated = skipped = 0
        touched_proposals: list[AuthorBrandProposal] = []
        fingerprints = [c["fingerprint"] for c in candidates]
        async with self._factory() as session:
            existing_rows = []
            if fingerprints:
                existing_rows = (await session.execute(
                    select(AuthorBrandProposal)
                    .where(AuthorBrandProposal.fingerprint.in_(fingerprints))
                    .order_by(AuthorBrandProposal.created_at.desc())
                )).scalars().all()
            by_fp: dict[str, list[AuthorBrandProposal]] = {}
            for row in existing_rows:
                by_fp.setdefault(row.fingerprint, []).append(row)

            for cand in candidates:
                rows = by_fp.get(cand["fingerprint"], [])
                if any(r.status in (PROPOSAL_REJECTED, PROPOSAL_DISABLED) for r in rows) and not force:
                    skipped += 1
                    continue
                if any(r.status == PROPOSAL_APPROVED for r in rows):
                    skipped += 1
                    continue
                pending = next((r for r in rows if r.status == PROPOSAL_PENDING), None)
                evidence = self._merge_evidence(pending.evidence if pending else [], cand["evidence"])
                occurrences = len(evidence)
                if pending is not None:
                    if not pending.edited:
                        pending.value = cand["value"]
                        pending.description = cand["description"]
                        pending.excerpt = cand["excerpt"]
                        pending.suggested_action = cand["suggested_action"]
                    pending.confidence = cand["confidence"]
                    pending.occurrences = occurrences
                    pending.platform = cand["platform"]
                    pending.article_type = cand["article_type"]
                    pending.temporary = cand["temporary"]
                    pending.evidence = evidence
                    pending.updated_at = now
                    touched_proposals.append(pending)
                    updated += 1
                else:
                    row = AuthorBrandProposal(
                        kind=cand["kind"],
                        field=cand["field"],
                        value=cand["value"],
                        description=cand["description"],
                        excerpt=cand["excerpt"],
                        fingerprint=cand["fingerprint"],
                        status=PROPOSAL_PENDING,
                        confidence=cand["confidence"],
                        occurrences=occurrences,
                        platform=cand["platform"],
                        article_type=cand["article_type"],
                        temporary=cand["temporary"],
                        evidence=evidence,
                        suggested_action=cand["suggested_action"],
                        source="final_draft" if trigger == "final_draft" else "evolution",
                        article_id=(cand["evidence"][0].get("article_id") if cand["evidence"] else None),
                        run_id=run_id,
                    )
                    session.add(row)
                    touched_proposals.append(row)
                    created += 1
            await session.commit()
            for row in touched_proposals:
                session.expunge(row)

        highlights = [
            {
                "kind": c["kind"],
                "field": c["field"],
                "value": c["value"],
                "description": c["description"],
                "confidence": c["confidence"],
                "occurrences": c["occurrences"],
                "platform": c["platform"],
                "article_type": c["article_type"],
                "temporary": c["temporary"],
                "low_confidence": c["confidence"] < SUGGESTION_CONFIDENCE,
                "sample_titles": [e.get("article_title") for e in c["evidence"][:3]],
                "excerpt": c["excerpt"],
            }
            for c in candidates[:20]
        ]
        async with self._factory() as session:
            run_row = await session.get(BrandLearningRun, run_id)
            if run_row is not None:
                run_row.proposals_created = created
                run_row.proposals_updated = updated
                run_row.proposals_skipped = skipped
                run_row.highlights = highlights
                await session.commit()

        proposals = []
        if touched_proposals:
            meta_map = await self._meta_map()
            config = await self._clean_config()
            for row in touched_proposals:
                proposals.append(self._serialize_proposal(row, meta_map=meta_map, config=config))

        return {
            "run_id": run_id,
            "trigger": trigger,
            "articles_analyzed": len(records),
            "proposals_created": created,
            "proposals_updated": updated,
            "proposals_skipped": skipped,
            "low_confidence_count": analysis["low_confidence_count"],
            "highlights": highlights,
            "proposals": proposals,
            "config_changed": False,
        }

    @staticmethod
    def _merge_evidence(existing: list, incoming: list) -> list[dict]:
        merged: list[dict] = []
        seen: set[str] = set()
        for item in [*(existing or []), *(incoming or [])]:
            if not isinstance(item, dict):
                continue
            key = str(
                item.get("draft_id")
                or item.get("article_id")
                or item.get("excerpt")
                or item.get("article_title")
            )
            entry = dict(item)
            if key in seen:
                # 同一文章重复分析：保留较新的片段，避免重复计数
                for idx, prior in enumerate(merged):
                    prior_key = str(
                        prior.get("draft_id")
                        or prior.get("article_id")
                        or prior.get("excerpt")
                        or prior.get("article_title")
                    )
                    if prior_key == key:
                        merged[idx] = entry
                        break
                continue
            seen.add(key)
            merged.append(entry)
        return merged[-MAX_EVIDENCE:]

    # ------------------------------------------------------------------ 提案查询与审核

    async def list_proposals(self, *, status: str | None = "PENDING", limit: int = 100) -> list[dict]:
        async with self._factory() as session:
            stmt = select(AuthorBrandProposal).order_by(
                AuthorBrandProposal.created_at.desc(), AuthorBrandProposal.confidence.desc()
            ).limit(limit)
            if status:
                stmt = stmt.where(AuthorBrandProposal.status == status)
            rows = (await session.execute(stmt)).scalars().all()
            for row in rows:
                session.expunge(row)
        meta_map = await self._meta_map()
        config = await self._clean_config()
        return [self._serialize_proposal(row, meta_map=meta_map, config=config) for row in rows]

    async def _load_proposal(self, proposal_id: str) -> AuthorBrandProposal:
        async with self._factory() as session:
            row = await session.get(AuthorBrandProposal, proposal_id)
            if row is None:
                raise NotFoundError(f"作者品牌建议不存在: {proposal_id}")
            session.expunge(row)
            return row

    async def update_proposal(
        self, proposal_id: str, *, value: str | None = None, description: str | None = None
    ) -> dict:
        """手动修改建议内容（采纳前可调整文案/模板）。"""
        async with self._factory() as session:
            row = await session.get(AuthorBrandProposal, proposal_id)
            if row is None:
                raise NotFoundError(f"作者品牌建议不存在: {proposal_id}")
            if row.status != PROPOSAL_PENDING:
                raise InvalidStateError(f"建议状态 {row.status} 不可修改")
            if value is not None:
                cleaned = value.strip()
                if not cleaned:
                    raise ValidationError("建议内容不能为空")
                row.value = cleaned[:2000]
                row.edited = True
            if description is not None:
                row.description = description.strip()[:500]
            row.updated_at = utcnow()
            await session.commit()
            session.expunge(row)
        meta_map = await self._meta_map()
        config = await self._clean_config()
        return self._serialize_proposal(row, meta_map=meta_map, config=config)

    async def reject_proposal(self, proposal_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(AuthorBrandProposal, proposal_id)
            if row is None:
                raise NotFoundError(f"作者品牌建议不存在: {proposal_id}")
            if row.status != PROPOSAL_PENDING:
                raise InvalidStateError(f"建议状态 {row.status} 不能拒绝")
            row.status = PROPOSAL_REJECTED
            row.decided_at = utcnow()
            await session.commit()
            session.expunge(row)
        meta_map = await self._meta_map()
        config = await self._clean_config()
        return self._serialize_proposal(row, meta_map=meta_map, config=config)

    async def disable_proposal(self, proposal_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(AuthorBrandProposal, proposal_id)
            if row is None:
                raise NotFoundError(f"作者品牌建议不存在: {proposal_id}")
            if row.status == PROPOSAL_APPROVED:
                raise InvalidStateError("已采纳的建议请直接修改作者品牌配置")
            row.status = PROPOSAL_DISABLED
            row.decided_at = utcnow()
            await session.commit()
            session.expunge(row)
        meta_map = await self._meta_map()
        config = await self._clean_config()
        return self._serialize_proposal(row, meta_map=meta_map, config=config)

    async def _theme_allowed(self, value: str) -> bool:
        if value in THEMES:
            return True
        stored = await self._settings.get("custom_themes")
        raw = stored.get("themes") if isinstance(stored, dict) else []
        return any(
            isinstance(item, dict) and str(item.get("key") or "") == value
            for item in (raw if isinstance(raw, list) else [])
        )

    async def approve_proposal(self, proposal_id: str) -> dict:
        """采纳建议：按作用域（全局 / 平台 / 文章类型）写入配置并记录历史版本。"""
        proposal = await self._load_proposal(proposal_id)
        if proposal.status != PROPOSAL_PENDING:
            raise InvalidStateError(f"建议状态 {proposal.status} 不能采纳")
        field = proposal.field
        if field not in (*_TEXT_FIELDS, *_BOOL_FIELDS):
            raise ValidationError(f"建议目标字段非法: {field}")
        value = (proposal.value or "").strip()
        if not value:
            raise ValidationError("建议内容为空，无法采纳")
        if field == "default_theme" and not await self._theme_allowed(value):
            raise ValidationError(f"主题必须是 {'/'.join(THEMES)} 或已保存的自定义主题之一")

        config_with_meta = await self._branding.get_config()
        before_config = {k: v for k, v in config_with_meta.items() if k != "_meta"}
        config = _snapshot(before_config)
        scope = _scope_key(proposal.platform, proposal.article_type)
        applied_fields: list[str] = []

        patch: dict[str, Any] = {}
        if proposal.kind == "opening":
            patch["opening_template"] = value
            patch["opening_enabled"] = True
        elif proposal.kind == "ending":
            patch["ending_template"] = value
            patch["ending_enabled"] = True
        elif proposal.kind == "signature":
            patch["signature_template"] = value
            patch["signature_enabled"] = True
        elif proposal.kind == "self_intro":
            patch["author_bio"] = value
        elif proposal.kind == "title_style":
            patch["title_preference"] = value
        elif proposal.kind == "heading_style":
            patch["heading_style"] = value
        elif proposal.kind == "visual_habit":
            current = config.get("visual_habits", "")
            bucket = self._override_bucket(config, proposal.platform, proposal.article_type)
            if bucket is not None and field in bucket:
                current = str(bucket[field])
            parts = [p.strip() for p in re.split(r"[；;\n]+", current or "") if p.strip()]
            norm_value = normalize_expression(value)
            if not any(normalize_expression(p) == norm_value for p in parts):
                parts.append(value)
            patch["visual_habits"] = "；".join(parts)
        elif proposal.kind == "theme_preference":
            patch["default_theme"] = value
        else:
            patch[field] = value

        if proposal.platform:
            bucket = dict(config.get("platform_overrides") or {})
            target = dict(bucket.get(proposal.platform) or {})
            target.update(patch)
            bucket[proposal.platform] = target
            config["platform_overrides"] = bucket
            applied_fields = list(patch.keys())
        elif proposal.article_type:
            type_key = normalize_article_type(proposal.article_type) or proposal.article_type
            bucket = dict(config.get("article_type_overrides") or {})
            target = dict(bucket.get(type_key) or {})
            target.update(patch)
            bucket[type_key] = target
            config["article_type_overrides"] = bucket
            applied_fields = list(patch.keys())
        else:
            config.update(patch)
            applied_fields = list(patch.keys())

        clean = clean_author_brand(config)
        AuthorBrandingService.validate_config_templates(clean)
        updated = await self._settings.update(SETTING_AUTHOR_BRAND, clean)
        merged = dict(AUTHOR_BRAND_DEFAULTS)
        merged.update(clean_author_brand(updated))

        baseline_before = _snapshot(before_config)
        await self._record_change(
            before=baseline_before,
            after=merged,
            action="approve_proposal",
            summary=f"采纳建议：{proposal.description or proposal.kind}",
            fields=[f"{scope + ':' if scope else ''}{name}" for name in applied_fields],
            restore_of=None,
        )
        async with self._factory() as session:
            for name in applied_fields:
                await self._upsert_meta(session, scope, name, "proposal", proposal.id)
            row = await session.get(AuthorBrandProposal, proposal_id)
            if row is None:
                raise NotFoundError(f"作者品牌建议不存在: {proposal_id}")
            row.status = PROPOSAL_APPROVED
            row.decided_at = utcnow()
            await session.commit()

        meta_map = await self._meta_map()
        config_after = await self._clean_config()
        serialized = self._serialize_proposal(proposal, meta_map=meta_map, config=config_after)
        return {
            "approved": True,
            "proposal": serialized,
            "config": await self._config_response(),
            "revision": await self._latest_revision(),
        }

    @staticmethod
    def _override_bucket(
        config: dict, platform: str, article_type: str
    ) -> dict | None:
        if platform:
            return (config.get("platform_overrides") or {}).get(platform)
        if article_type:
            bucket = config.get("article_type_overrides") or {}
            canonical = normalize_article_type(article_type)
            for key, patch in bucket.items():
                if key == article_type or (canonical and normalize_article_type(key) == canonical):
                    return patch
            return None
        return None

    # ------------------------------------------------------------------ 手动配置记录（手动优先）

    async def record_manual_update(self, before: dict, after: dict) -> dict | None:
        """手动保存作者品牌配置后：标记字段为 manual 并记录历史版本快照。"""
        before_clean = _snapshot(before)
        after_clean = _snapshot(after)
        changed = self._diff_fields(before_clean, after_clean)
        if not changed:
            return None
        async with self._factory() as session:
            for field in changed:
                key = _meta_key("", field)
                meta = await session.get(AuthorBrandFieldMeta, key)
                if meta is None:
                    session.add(AuthorBrandFieldMeta(
                        meta_key=key, field=field, scope="", source="manual", updated_at=utcnow()
                    ))
                else:
                    meta.source = "manual"
                    meta.proposal_id = None
                    meta.updated_at = utcnow()
            await session.commit()
        return await self._record_change(
            before=before_clean,
            after=after_clean,
            action="manual_update",
            summary="手动修改作者品牌配置：" + "、".join(changed[:6]),
            fields=changed,
            restore_of=None,
        )

    @staticmethod
    def _diff_fields(before: dict, after: dict) -> list[str]:
        changed: list[str] = []
        for field in (*_TEXT_FIELDS, *_BOOL_FIELDS):
            if before.get(field) != after.get(field):
                changed.append(field)
        for bucket in ("platform_overrides", "article_type_overrides", "article_overrides"):
            if (before.get(bucket) or {}) != (after.get(bucket) or {}):
                changed.append(bucket)
        return changed

    # ------------------------------------------------------------------ 历史版本

    async def _record_change(
        self,
        *,
        before: dict,
        after: dict,
        action: str,
        summary: str,
        fields: list[str],
        restore_of: str | None,
    ) -> dict:
        snapshot = clean_author_brand(after)
        before_snapshot = clean_author_brand(before)
        async with self._factory() as session:
            has_any = (await session.execute(select(AuthorBrandRevision.id).limit(1))).first()
            if has_any is None:
                session.add(AuthorBrandRevision(
                    action="baseline",
                    summary="初始作者品牌配置",
                    fields=[],
                    snapshot=before_snapshot,
                    created_at=utcnow(),
                ))
            revision = AuthorBrandRevision(
                action=action,
                summary=summary[:500],
                fields=fields,
                snapshot=snapshot,
                restore_of=restore_of,
                created_at=utcnow(),
            )
            session.add(revision)
            await session.commit()
            session.expunge(revision)
        return self._serialize_revision(revision)

    async def _latest_revision(self) -> dict | None:
        async with self._factory() as session:
            row = (await session.execute(
                select(AuthorBrandRevision).order_by(AuthorBrandRevision.created_at.desc()).limit(1)
            )).scalar_one_or_none()
        return self._serialize_revision(row) if row else None

    async def list_revisions(self, limit: int = 30) -> list[dict]:
        async with self._factory() as session:
            rows = (await session.execute(
                select(AuthorBrandRevision).order_by(AuthorBrandRevision.created_at.desc()).limit(limit)
            )).scalars().all()
        return [self._serialize_revision(row) for row in rows]

    async def restore_revision(self, revision_id: str) -> dict:
        """恢复历史版本：把快照写回配置，记录 restore 版本，不删除任何历史。"""
        async with self._factory() as session:
            target = await session.get(AuthorBrandRevision, revision_id)
            if target is None:
                raise NotFoundError(f"历史版本不存在: {revision_id}")
            snapshot = clean_author_brand(target.snapshot or {})
            label = target.created_at.strftime("%Y-%m-%d %H:%M:%S") if target.created_at else revision_id
        AuthorBrandingService.validate_config_templates(snapshot)
        before_with_meta = await self._branding.get_config()
        before = _snapshot({k: v for k, v in before_with_meta.items() if k != "_meta"})
        updated = await self._settings.update(SETTING_AUTHOR_BRAND, snapshot)
        merged = dict(AUTHOR_BRAND_DEFAULTS)
        merged.update(clean_author_brand(updated))
        changed = [f for f in self._diff_fields(before, merged)]
        async with self._factory() as session:
            for field in changed:
                if field in _TEXT_FIELDS or field in _BOOL_FIELDS:
                    key = _meta_key("", field)
                    meta = await session.get(AuthorBrandFieldMeta, key)
                    if meta is None:
                        session.add(AuthorBrandFieldMeta(
                            meta_key=key, field=field, scope="", source="manual", updated_at=utcnow()
                        ))
                    else:
                        meta.source = "manual"
                        meta.proposal_id = None
                        meta.updated_at = utcnow()
            await session.commit()
        revision = await self._record_change(
            before=before,
            after=merged,
            action="restore",
            summary=f"恢复历史版本（{label}）",
            fields=changed,
            restore_of=revision_id,
        )
        return {"restored": True, "revision": revision, "config": await self._config_response()}

    @staticmethod
    def _serialize_revision(row: AuthorBrandRevision) -> dict:
        return {
            "id": row.id,
            "action": row.action,
            "summary": row.summary,
            "fields": list(row.fields or []),
            "snapshot": dict(row.snapshot or {}),
            "restore_of": row.restore_of,
            "created_at": _now_iso(row.created_at),
        }

    # ------------------------------------------------------------------ 学习记录与概览

    async def list_runs(self, limit: int = 30) -> list[dict]:
        async with self._factory() as session:
            rows = (await session.execute(
                select(BrandLearningRun).order_by(BrandLearningRun.created_at.desc()).limit(limit)
            )).scalars().all()
        return [
            {
                "id": row.id,
                "trigger": row.trigger,
                "platform": row.platform,
                "article_type": row.article_type,
                "articles_analyzed": row.articles_analyzed,
                "proposals_created": row.proposals_created,
                "proposals_updated": row.proposals_updated,
                "proposals_skipped": row.proposals_skipped,
                "article_ids": list(row.article_ids or []),
                "highlights": list(row.highlights or []),
                "created_at": _now_iso(row.created_at),
            }
            for row in rows
        ]

    async def get_overview(self) -> dict:
        config = await self._branding.get_config()
        meta_map = await self._meta_map()
        pending = (await self.execute_count(AuthorBrandProposal.status == PROPOSAL_PENDING))
        manual_fields = sorted(
            {item["field"] for item in meta_map.values() if item.get("source") == "manual"}
        )
        visual_habits = [
            part.strip()
            for part in re.split(r"[；;\n]+", str(config.get("visual_habits") or ""))
            if part.strip()
        ]
        return {
            "config": config,
            "field_meta": list(meta_map.values()),
            "manual_fields": manual_fields,
            "visual_habits": visual_habits,
            "pending_proposals": pending,
            "has_revisions": bool(await self.list_revisions(limit=1)),
        }

    async def execute_count(self, condition) -> int:
        from sqlalchemy import func

        async with self._factory() as session:
            return int((await session.execute(
                select(func.count()).select_from(AuthorBrandProposal).where(condition)
            )).scalar_one())

    async def _meta_map(self) -> dict[str, dict]:
        async with self._factory() as session:
            rows = (await session.execute(select(AuthorBrandFieldMeta))).scalars().all()
        return {
            row.meta_key: {
                "key": row.meta_key,
                "field": row.field,
                "scope": row.scope,
                "source": row.source,
                "proposal_id": row.proposal_id,
                "updated_at": _now_iso(row.updated_at),
            }
            for row in rows
        }

    async def _upsert_meta(self, session, scope: str, field: str, source: str, proposal_id: str | None):
        key = _meta_key(scope, field)
        meta = await session.get(AuthorBrandFieldMeta, key)
        now = utcnow()
        if meta is None:
            meta = AuthorBrandFieldMeta(
                meta_key=key, field=field, scope=scope, source=source,
                proposal_id=proposal_id, updated_at=now,
            )
            session.add(meta)
        else:
            meta.source = source
            meta.proposal_id = proposal_id
            meta.updated_at = now
        return meta

    async def _clean_config(self) -> dict:
        config = await self._branding.get_config()
        return _snapshot({k: v for k, v in config.items() if k != "_meta"})

    async def _config_response(self) -> dict:
        return await self._branding.get_config()

    # ------------------------------------------------------------------ 序列化

    def _serialize_proposal(
        self, row: AuthorBrandProposal, *, meta_map: dict | None = None, config: dict | None = None
    ) -> dict:
        evidence = [item for item in (row.evidence or []) if isinstance(item, dict)]
        scope = _scope_key(row.platform, row.article_type)
        manual_override = False
        if meta_map is not None:
            exact = meta_map.get(_meta_key(scope, row.field))
            global_meta = meta_map.get(_meta_key("", row.field))
            manual_override = bool(
                (exact and exact.get("source") == "manual")
                or (global_meta and global_meta.get("source") == "manual")
            )
        current_value: Any = None
        if config is not None:
            bucket = self._override_bucket(config, row.platform, row.article_type)
            if bucket and row.field in bucket:
                current_value = bucket[row.field]
            else:
                current_value = config.get(row.field)
        manual_conflict = bool(
            manual_override
            and current_value not in (None, "")
            and str(current_value).strip() != str(row.value).strip()
        )
        status_labels = {
            PROPOSAL_PENDING: "待审核",
            PROPOSAL_APPROVED: "已采纳",
            PROPOSAL_REJECTED: "已拒绝",
            PROPOSAL_DISABLED: "已禁用",
        }
        return {
            "id": row.id,
            "kind": row.kind,
            "field": row.field,
            "value": row.value,
            "description": row.description,
            "rule": row.description or row.value,
            "excerpt": row.excerpt,
            "fingerprint": row.fingerprint,
            "status": row.status,
            "status_label": status_labels.get(row.status, row.status),
            "confidence": round(row.confidence, 2),
            "low_confidence": row.confidence < SUGGESTION_CONFIDENCE,
            "suggestion_only": row.confidence < SUGGESTION_CONFIDENCE,
            "occurrences": row.occurrences,
            "platform": row.platform or "",
            "platform_label": {"wechat": "公众号", "x": "X", "blog": "博客"}.get(row.platform, row.platform or "全平台"),
            "article_type": row.article_type or "",
            "article_type_label": row.article_type or "全类型",
            "temporary": bool(row.temporary),
            "edited": bool(row.edited),
            "evidence": evidence,
            "sample_articles": [
                {
                    "draft_id": item.get("draft_id"),
                    "article_id": item.get("article_id"),
                    "article_title": item.get("article_title") or "",
                    "platform": item.get("platform") or "",
                    "article_type": item.get("article_type") or "",
                    "excerpt": item.get("excerpt") or "",
                    "confirmed_at": item.get("confirmed_at"),
                }
                for item in evidence
            ],
            "sample_count": len({e.get("article_id") or e.get("article_title") for e in evidence}),
            "suggested_action": row.suggested_action,
            "source": row.source,
            "article_id": row.article_id,
            "run_id": row.run_id,
            "manual_override": manual_override,
            "manual_conflict": manual_conflict,
            "current_value": current_value,
            "created_at": _now_iso(row.created_at),
            "updated_at": _now_iso(row.updated_at),
            "decided_at": _now_iso(row.decided_at),
        }
