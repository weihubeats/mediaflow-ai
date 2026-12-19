"""evolution_service（第六节/第十一节）：手动/自动进化 + 历史与撤销。"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import InvalidStateError, NotFoundError
from mediaflow.db.base import utcnow
from mediaflow.style.extraction_service import extract_preferences
from mediaflow.style.models import (
    SOURCE_FINAL_DRAFT,
    FinalDraft,
    StyleEvolution,
    StyleProposal,
    StyleRule,
)

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class EvolutionService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    # ---- 生命周期（feedback_service 的 _create_proposals 也复用） ----

    async def start_evolution(
        self, *, trigger: str, articles_analyzed: int,
        model: str, provider_name: str, reason: str,
    ) -> StyleEvolution:
        async with self._factory() as session:
            row = StyleEvolution(
                trigger=trigger,
                articles_analyzed=articles_analyzed,
                model=model,
                provider_name=provider_name,
                reason=reason[:2000],
            )
            session.add(row)
            await session.commit()
            session.expunge(row)
            return row

    async def finish_evolution(
        self, evolution_id: str, *, proposals_created: int, rules_boosted: int,
        rules_ignored: int, changes: list[dict],
    ) -> None:
        async with self._factory() as session:
            row = await session.get(StyleEvolution, evolution_id)
            if row is None:
                return
            row.proposals_created = proposals_created
            row.rules_boosted = rules_boosted
            row.rules_ignored = rules_ignored
            row.changes = changes
            await session.commit()

    # ---- 手动进化（第六节：分析最近 N 篇终稿） ----

    async def run_manual_evolution(
        self,
        *,
        limit: int = 5,
        platform: str | None = None,
        article_type: str | None = None,
        style_rules: str = "",
    ) -> dict:
        from mediaflow.ai.factory import build_provider
        from mediaflow.services.settings_service import SETTING_AI, SettingsService

        drafts = await self._recent_final_drafts(limit=limit, platform=platform, article_type=article_type)
        if not drafts:
            raise InvalidStateError("没有已确认的终稿，先在文章编辑器确认终稿")

        settings = SettingsService(self._factory)
        provider = build_provider(await settings.get(SETTING_AI))

        proposals_created = boosted = ignored = 0
        changes: list[dict] = []
        analyzed = 0

        evolution = await self.start_evolution(
            trigger="manual",
            articles_analyzed=len(drafts),
            model=provider.model,
            provider_name=provider.name,
            reason=f"手动进化：分析最近 {len(drafts)} 篇终稿",
        )

        for draft in drafts:
            versions = await self._article_versions(draft.article_id)
            ai_draft = next(
                (v.content for v in versions if v.version_no == draft.ai_draft_version_no), ""
            )
            deai_version = next(
                (v.content for v in versions if v.version_no == draft.deai_version_no), ""
            )
            extraction = await extract_preferences(
                provider,
                PromptManagerProxy(self._factory),
                ai_draft=ai_draft or draft.content,
                deai_version=deai_version,
                final_draft=draft.content,
                title=draft.title,
                platform=draft.platform,
                article_type=draft.article_type,
                article_id=draft.article_id,
            )
            analyzed += 1

            from mediaflow.style.common import rule_fingerprint
            from mediaflow.style.rule_service import RuleService

            for pref in extraction["preferences"]:
                fingerprint = pref.get("fingerprint") or rule_fingerprint(
                    pref.get("rule", ""), platform=draft.platform, article_type=draft.article_type
                )

                # 已有生效规则 → 提升置信度并累积支持示例（多篇持续出现相同行为）
                existing = await self._find_rule(fingerprint)
                if existing is not None:
                    example = {
                        **dict(pref.get("evidence") or {}),
                        "article_id": draft.article_id,
                        "article_title": draft.title,
                        "platform": draft.platform,
                        "article_type": draft.article_type,
                        "source": "evolution",
                    }
                    before = await RuleService(self._factory).boost_rule(
                        existing.id, example=example
                    )
                    changes.append({
                        "type": "rule_boosted", "rule_id": existing.id, "before": before,
                    })
                    boosted += 1
                    continue

                # 已有同指纹提案 → 合并证据（多篇证据聚合，置信度提升）
                pending = await self._find_pending_proposal(fingerprint)
                if pending is not None:
                    async with self._factory() as session:
                        row = await session.get(StyleProposal, pending.id)
                        if row is not None:
                            new_evidence = list(row.evidence or []) + [
                                dict(e) if isinstance(e, dict) else {"note": str(e)}
                                for e in [pref.get("evidence", {})]
                            ]
                            row.confidence = min(0.92, row.confidence + 0.12)
                            row.evidence = new_evidence[-20:]
                            row.updated_at = utcnow()
                            await session.commit()
                            changes.append({
                                "type": "proposal_boosted", "proposal_id": row.id,
                                "before": {"confidence": pending.confidence},
                            })
                    continue

                async with self._factory() as session:
                    proposal = StyleProposal(
                        category=pref.get("category", "LANGUAGE"),
                        rule=pref.get("rule", ""),
                        fingerprint=fingerprint,
                        confidence=pref.get("confidence", 0.55),
                        evidence=[pref.get("evidence", {})],
                        suggested_action=pref.get("suggested_action", ""),
                        source=SOURCE_FINAL_DRAFT,
                        platform=draft.platform,
                        article_type=draft.article_type,
                        evolution_id=evolution.id,
                        article_id=draft.article_id,
                    )
                    session.add(proposal)
                    await session.commit()
                    changes.append({"type": "proposal_created", "proposal_id": proposal.id})
                    proposals_created += 1

        await self.finish_evolution(
            evolution.id,
            proposals_created=proposals_created,
            rules_boosted=boosted,
            rules_ignored=ignored,
            changes=changes,
        )
        return {
            "evolution_id": evolution.id,
            "articles_analyzed": analyzed,
            "proposals_created": proposals_created,
            "rules_boosted": boosted,
        }

    # ---- 历史与撤销（第十一节） ----

    async def history(self, limit: int = 20) -> list[dict]:
        async with self._factory() as session:
            rows = (await session.execute(
                select(StyleEvolution).order_by(StyleEvolution.created_at.desc()).limit(limit)
            )).scalars().all()
            return [self._serialize(row) for row in rows]

    async def undo(self, evolution_id: str) -> dict:
        """撤销进化：删除本次创建的提案、回滚提升过的规则置信度；历史记录保留。"""
        async with self._factory() as session:
            row = await session.get(StyleEvolution, evolution_id)
            if row is None:
                raise NotFoundError(f"进化记录不存在: {evolution_id}")
            if row.undone:
                raise InvalidStateError("该进化已撤销过")
            if row.trigger == "auto":
                raise InvalidStateError("自动进化的单篇提案请直接在待审核列表拒绝")

            for change in row.changes or []:
                change_type = change.get("type")
                if change_type == "proposal_created":
                    proposal = await session.get(StyleProposal, change.get("proposal_id"))
                    if proposal is not None and proposal.status == "PENDING":
                        await session.delete(proposal)
                elif change_type == "proposal_boosted":
                    proposal = await session.get(StyleProposal, change.get("proposal_id"))
                    if proposal is not None:
                        proposal.confidence = change["before"]["confidence"]
                        proposal.updated_at = utcnow()
                elif change_type == "rule_boosted":
                    rule = await session.get(StyleRule, change.get("rule_id"))
                    before = change.get("before") or {}
                    if rule is not None and "confidence" in before:
                        rule.confidence = before["confidence"]
                        rule.evidence_count = before.get("evidence_count", rule.evidence_count)
                        rule.weight = before.get(
                            "weight", min(3.0, 1.0 + 0.2 * max(0, rule.evidence_count - 1))
                        )
                        if "supporting_count" in before:
                            examples = list(rule.supporting_examples or [])
                            rule.supporting_examples = examples[: int(before["supporting_count"])]
                        last_confirmed = before.get("last_confirmed_at")
                        if last_confirmed:
                            try:
                                rule.last_confirmed_at = datetime.fromisoformat(last_confirmed)
                            except ValueError:
                                rule.last_confirmed_at = None
                        else:
                            rule.last_confirmed_at = None
                        rule.updated_at = utcnow()

            row.undone = True
            await session.commit()
        return {"undone": True, "evolution_id": evolution_id}

    # ---- 内部 ----

    async def _recent_final_drafts(self, *, limit: int, platform: str | None, article_type: str | None) -> list[FinalDraft]:
        async with self._factory() as session:
            rows = (await session.execute(
                select(FinalDraft).order_by(FinalDraft.confirmed_at.desc()).limit(limit * 3)
            )).scalars().all()
        result = []
        for row in rows:
            if platform and row.platform not in ("", platform):
                continue
            if article_type and row.article_type not in ("", article_type):
                continue
            result.append(row)
            if len(result) >= limit:
                break
        return result

    async def _article_versions(self, article_id: str) -> list:
        from mediaflow.models.article import ArticleVersion

        async with self._factory() as session:
            rows = (await session.execute(
                select(ArticleVersion)
                .where(ArticleVersion.article_id == article_id)
                .order_by(ArticleVersion.version_no.desc())
            )).scalars().all()
            for row in rows:
                session.expunge(row)
            return list(rows)

    async def _find_rule(self, fingerprint: str):

        async with self._factory() as session:
            return (await session.execute(
                select(StyleRule).where(StyleRule.fingerprint == fingerprint)
            )).scalar_one_or_none()

    async def _find_pending_proposal(self, fingerprint: str) -> StyleProposal | None:
        async with self._factory() as session:
            return (await session.execute(
                select(StyleProposal).where(
                    StyleProposal.fingerprint == fingerprint,
                    StyleProposal.status == "PENDING",
                )
            )).scalar_one_or_none()

    @staticmethod
    def _serialize(row: StyleEvolution) -> dict:
        return {
            "id": row.id,
            "trigger": row.trigger,
            "articles_analyzed": row.articles_analyzed,
            "proposals_created": row.proposals_created,
            "rules_boosted": row.rules_boosted,
            "rules_ignored": row.rules_ignored,
            "reason": row.reason,
            "model": row.model,
            "provider_name": row.provider_name,
            "undone": row.undone,
            "changes": list(row.changes or []),
            "created_at": row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.created_at else None,
        }




class PromptManagerProxy:
    """惰性 PromptManager 包装（避免循环导入）。"""

    def __init__(self, session_factory):
        self._session_factory = session_factory
        self._inner = None

    async def render(self, key: str, variables: dict, *, style_rules: str = ""):
        if self._inner is None:
            from mediaflow.pipeline.prompts import PromptManager

            self._inner = PromptManager(self._session_factory)
        return await self._inner.render(key, variables, style_rules=style_rules)

    async def style_rules(self) -> str:
        if self._inner is None:
            from mediaflow.pipeline.prompts import PromptManager

            self._inner = PromptManager(self._session_factory)
        return await self._inner.style_rules()
