"""feedback_service（第三节）：终稿确认与提案审核。

终稿确认时：
1. 保存不可变终稿版本（source=final_draft）；
2. 定位 AI 初稿与去 AI 味版本；
3. Diff 分析 → 偏好提取（extraction_service）→ 自动创建待审核提案（第六节自动进化）；
4. 语料库 FTS 入索引。

提案审核：approve 合并入库（fingerprint 聚合）；reject 留档。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.models.article import VERSION_SOURCE_AI, ArticleVersion
from mediaflow.style.common import (
    MIN_INJECT_CONFIDENCE,
    normalize_article_type,
    normalize_platform,
    rule_fingerprint,
)
from mediaflow.style.corpus_service import CorpusService
from mediaflow.style.models import (
    PROPOSAL_APPROVED,
    PROPOSAL_PENDING,
    PROPOSAL_REJECTED,
    FinalDraft,
    StyleProposal,
)
from mediaflow.style.rule_service import RuleService

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class FeedbackService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory
        self._corpus = CorpusService(session_factory)
        self._rules = RuleService(session_factory)
        from mediaflow.pipeline.prompts import PromptManager

        self._prompts = PromptManager(session_factory)

    # ---- 终稿预览与确认（第三节） ----

    async def preview_final_draft(self, article_id: str) -> dict:
        """终稿确认前检查单：当前版本、AI 初稿、用户最终修改 Diff、是否去 AI 味、是否已选标题。"""
        from mediaflow.deai.snapshot import line_diff
        from mediaflow.models.deai import PASS_APPLIED, DeAIPass
        from mediaflow.models.pipeline import GenerationRun
        from mediaflow.services.article_service import ArticleService
        from mediaflow.style.diff_service import analyze_paragraph_diff, chapter_reorg_detected

        article_service = ArticleService(self._factory)
        article = await article_service.get(article_id)

        async with self._factory() as session:
            versions = (
                await session.execute(
                    select(ArticleVersion)
                    .where(ArticleVersion.article_id == article_id)
                    .order_by(ArticleVersion.version_no.desc())
                )
            ).scalars().all()

            passes = (
                await session.execute(
                    select(DeAIPass)
                    .where(DeAIPass.article_id == article_id)
                    .order_by(DeAIPass.created_at.desc())
                    .limit(10)
                )
            ).scalars().all()

            latest_run = (
                await session.execute(
                    select(GenerationRun)
                    .where(GenerationRun.article_id == article_id)
                    .order_by(GenerationRun.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

            latest_final = (
                await session.execute(
                    select(FinalDraft)
                    .where(FinalDraft.article_id == article_id)
                    .order_by(FinalDraft.confirmed_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

        ai_version = next((v for v in versions if v.source == VERSION_SOURCE_AI), None)
        deai_version = next((v for v in versions if v.source == "deai"), None)
        applied_pass = next((p for p in passes if p.status == PASS_APPLIED), None)
        run_deai_done = bool(
            latest_run
            and "deai" in (latest_run.stage_outputs or {})
            and not ((latest_run.stage_outputs or {}).get("deai") or {}).get("skipped", False)
        )
        deai_applied = deai_version is not None or applied_pass is not None or run_deai_done

        selected_title = latest_run.selected_title if latest_run else None
        title_selected = bool(
            selected_title
            or (
                article.title.strip()
                and not article.title.startswith("未命名")
            )
        )
        snap = dict(latest_run.config_snapshot or {}) if latest_run else {}
        ai_content = ai_version.content if ai_version else ""
        current_content = article.content or ""

        diff_analysis = analyze_paragraph_diff(ai_content, current_content)
        diff_segments = line_diff(ai_content, current_content) if ai_content else []
        word_count = len(current_content.replace(" ", "").replace("\n", ""))

        return {
            "article_id": article.id,
            "title": article.title,
            "status": article.status,
            "current_version_no": article.current_version_no,
            "word_count": word_count,
            "content": current_content,
            "ai_draft_version_no": ai_version.version_no if ai_version else None,
            "ai_draft_title": ai_version.title if ai_version else "",
            "ai_draft_content": ai_content,
            "deai_applied": deai_applied,
            "deai_version_no": deai_version.version_no if deai_version else None,
            "latest_deai_status": passes[0].status if passes else None,
            "title_selected": title_selected,
            "selected_title": selected_title,
            "run_id": latest_run.id if latest_run else None,
            "platform": str(snap.get("platform") or "generic"),
            "article_type": normalize_article_type(str(snap.get("article_type") or "")),
            "diff_stats": diff_analysis.get("stats") or {},
            "similarity_ratio": diff_analysis.get("similarity_ratio"),
            "chapter_reorg": chapter_reorg_detected(ai_content, current_content) if ai_content else False,
            "diff_segments": diff_segments[:120],
            "already_confirmed": bool(
                latest_final and latest_final.content == current_content and latest_final.title == article.title
            ),
            "last_confirmed_at": (
                latest_final.confirmed_at.strftime("%Y-%m-%dT%H:%M:%SZ")
                if latest_final and latest_final.confirmed_at
                else None
            ),
        }

    async def confirm_final_draft(
        self,
        *,
        article_id: str,
        platform: str = "generic",
        article_type: str = "",
        note: str = "",
        auto_evolve: bool = True,
    ) -> dict:
        from mediaflow.services.article_service import ArticleService
        from mediaflow.style.extraction_service import extract_preferences
        from mediaflow.style.models import SOURCE_FINAL_DRAFT

        article_service = ArticleService(self._factory)
        article = await article_service.get(article_id)
        if not (article.content or "").strip():
            raise ValidationError("文章内容为空，不能确认终稿")
        # 新写入统一使用 canonical key（旧别名自动归一化；未知值保留原值）
        article_type = normalize_article_type(article_type)

        # 定位 AI 初稿与去 AI 味版本（第三个取最新；没有则留空）
        async with self._factory() as session:
            versions = (await session.execute(
                select(ArticleVersion)
                .where(ArticleVersion.article_id == article_id)
                .order_by(ArticleVersion.version_no.desc())
            )).scalars().all()
        ai_version_no = next(
            (v.version_no for v in versions if v.source == VERSION_SOURCE_AI), None
        )
        deai_version_no = next(
            (v.version_no for v in versions if v.source == "deai"), None
        )
        ai_draft = next((v.content for v in versions if v.version_no == ai_version_no), "")
        deai_version = next((v.content for v in versions if v.version_no == deai_version_no), "")

        # 1. 保存不可变终稿版本
        final_version = await article_service.save_version(
            article_id, note=f"确认终稿（{platform}）", source="final_draft"
        )

        # 5-6. Diff 分析
        from mediaflow.style.diff_service import analyze_paragraph_diff, chapter_reorg_detected

        diff_analysis = analyze_paragraph_diff(ai_draft or "", article.content)
        diff_analysis["chapter_reorg"] = chapter_reorg_detected(ai_draft or "", article.content)
        diff_analysis["has_ai_draft"] = bool(ai_draft)
        diff_analysis["has_deai_version"] = bool(deai_version)

        # 3-4. 落 FinalDraft 行
        async with self._factory() as session:
            duplicate = (await session.execute(
                select(FinalDraft).where(
                    FinalDraft.article_id == article_id,
                    FinalDraft.version_no == final_version.version_no,
                )
            )).scalar_one_or_none()
            if duplicate is not None:
                raise InvalidStateError("该版本已确认为终稿")
            row = FinalDraft(
                article_id=article_id,
                version_no=final_version.version_no,
                ai_draft_version_no=ai_version_no,
                deai_version_no=deai_version_no,
                title=article.title,
                content=article.content,
                platform=normalize_platform(platform),
                article_type=article_type or "",
                note=note[:255],
                diff_analysis=diff_analysis,
                confirmed_at=_now(),
            )
            session.add(row)
            await session.commit()
            draft_id = row.id

        # 8. 语料库入索引
        async with self._factory() as session:
            await self._corpus.index_draft(
                session,
                draft_id=draft_id,
                title=article.title,
                content=article.content,
                platform=platform,
                article_type=article_type,
            )
            await session.commit()

        # 9. 自动进化：创建待审核提案（第六节；单篇证据，置信度封顶 0.9）
        proposals_created = 0
        evolution_id = None
        if auto_evolve:
            provider, provider_name, model = await self._provider()
            extraction = await extract_preferences(
                provider,
                self._prompts,
                ai_draft=ai_draft,
                deai_version=deai_version,
                final_draft=article.content,
                title=article.title,
                platform=platform,
                article_type=article_type,
                article_id=article_id,
            )
            evolution_id, proposals_created = await self._create_proposals(
                extraction["preferences"],
                source=SOURCE_FINAL_DRAFT,
                article_id=article_id,
                platform=platform,
                article_type=article_type,
                trigger="auto",
                articles_analyzed=1,
                model=model,
                provider_name=provider_name,
                reason=f"终稿确认自动分析：{article.title}",
            )

        # 10. 作者品牌与写作习惯学习（Prompt 05）：只生成建议提案，不修改全局配置
        brand_proposals_created = 0
        brand_run_id = None
        if auto_evolve:
            try:
                from mediaflow.branding.learning_service import BrandLearningService
                from mediaflow.services.settings_service import SettingsService

                brand_result = await BrandLearningService(
                    self._factory, SettingsService(self._factory)
                ).analyze_history(trigger="final_draft")
                brand_proposals_created = brand_result["proposals_created"]
                brand_run_id = brand_result["run_id"]
            except InvalidStateError:
                pass
            except Exception as exc:  # noqa: BLE001 品牌学习失败不影响终稿确认
                logger.warning("作者品牌学习失败：%s", exc)

        return {
            "draft": await self.get_final_draft(draft_id),
            "proposals_created": proposals_created,
            "evolution_id": evolution_id,
            "brand_proposals_created": brand_proposals_created,
            "brand_learning_run_id": brand_run_id,
        }

    async def _provider(self):
        from mediaflow.ai.factory import build_provider
        from mediaflow.services.settings_service import SETTING_AI, SettingsService

        config = await SettingsService(self._factory).get(SETTING_AI)
        provider = build_provider(config)
        return provider, provider.name, provider.model

    async def _create_proposals(
        self,
        preferences: list[dict],
        *,
        source: str,
        article_id: str | None,
        platform: str,
        article_type: str,
        trigger: str,
        articles_analyzed: int,
        model: str,
        provider_name: str,
        reason: str,
    ) -> tuple[str | None, int]:
        """创建提案（跳过：已有同指纹生效规则 → 提升其置信度；被拒过的指纹跳过）。"""
        from mediaflow.style.evolution_service import EvolutionService

        evolution = await EvolutionService(self._factory).start_evolution(
            trigger=trigger, articles_analyzed=articles_analyzed,
            model=model, provider_name=provider_name, reason=reason,
        )
        created = boosted = ignored = 0
        changes: list[dict] = []

        for pref in preferences:
            fingerprint = pref.get("fingerprint") or rule_fingerprint(
                pref.get("rule", ""), platform=platform, article_type=article_type
            )
            existing_rule = await self._find_rule_by_fingerprint(fingerprint)
            rejected = await self._rejected_fingerprint(fingerprint)

            if rejected:
                ignored += 1
                continue
            if existing_rule is not None:
                # 多篇终稿持续出现相同修改行为 → 提升置信度并累积支持示例（第六节）
                example = {
                    **dict(pref.get("evidence") or {}),
                    "article_id": article_id,
                    "platform": platform,
                    "article_type": article_type,
                    "source": source,
                }
                before = await self._rules.boost_rule(existing_rule.id, example=example)
                changes.append({
                    "type": "rule_boosted", "rule_id": existing_rule.id, "before": before,
                })
                boosted += 1
                continue

            async with self._factory() as session:
                proposal = StyleProposal(
                    category=pref.get("category", "LANGUAGE"),
                    rule=pref.get("rule", ""),
                    fingerprint=fingerprint,
                    confidence=pref.get("confidence", 0.55),
                    evidence=[pref.get("evidence", {})],
                    suggested_action=pref.get("suggested_action", ""),
                    source=source,
                    platform=platform,
                    article_type=article_type,
                    evolution_id=evolution.id,
                    article_id=article_id,
                )
                session.add(proposal)
                await session.commit()
                changes.append({"type": "proposal_created", "proposal_id": proposal.id})
                created += 1

        await EvolutionService(self._factory).finish_evolution(
            evolution.id,
            proposals_created=created,
            rules_boosted=boosted,
            rules_ignored=ignored,
            changes=changes,
        )
        return evolution.id, created

    async def _find_rule_by_fingerprint(self, fingerprint: str):
        from mediaflow.style.models import StyleRule

        async with self._factory() as session:
            return (await session.execute(
                select(StyleRule).where(StyleRule.fingerprint == fingerprint)
            )).scalar_one_or_none()

    async def _rejected_fingerprint(self, fingerprint: str) -> bool:
        async with self._factory() as session:
            row = (await session.execute(
                select(StyleProposal).where(
                    StyleProposal.fingerprint == fingerprint,
                    StyleProposal.status == PROPOSAL_REJECTED,
                )
            )).scalar_one_or_none()
        return row is not None

    # ---- 提案审核（第六节：不能未经确认就大规模修改规则） ----

    async def list_proposals(self, *, status: str | None = None, limit: int = 50) -> list[dict]:
        async with self._factory() as session:
            stmt = select(StyleProposal).order_by(StyleProposal.created_at.desc()).limit(limit)
            if status:
                stmt = stmt.where(StyleProposal.status == status)
                stmt = stmt.order_by(StyleProposal.created_at.desc()).limit(limit)
            rows = (await session.execute(stmt)).scalars().all()
            return [self._serialize_proposal(row) for row in rows]

    async def approve_proposal(self, proposal_id: str) -> dict:
        proposal = await self._load_proposal(proposal_id)
        if proposal.status != PROPOSAL_PENDING:
            raise InvalidStateError(f"提案状态 {proposal.status} 不能审核")
        rule, created = await self._rules.add_rule(
            category=proposal.category,
            rule=proposal.rule,
            source=(
                proposal.source
                if proposal.source
                in ("final_draft", "evolution", "imported_article", "manual", "compare_feedback")
                else "final_draft"
            ),
            confidence=max(0.65, min(0.9, proposal.confidence + 0.05)),  # 用户确认是额外正证据
            evidence=list(proposal.evidence or []),
            platform=proposal.platform,
            article_type=proposal.article_type,
        )
        async with self._factory() as session:
            row = await session.get(StyleProposal, proposal_id)
            if row is None:
                raise NotFoundError(f"提案不存在: {proposal_id}")
            row.status = PROPOSAL_APPROVED
            row.decided_at = _now()
            await session.commit()
        return {"approved": created, "rule": RuleService(self._factory)._serialize(rule)}

    async def reject_proposal(self, proposal_id: str) -> dict:
        proposal = await self._load_proposal(proposal_id)
        if proposal.status != PROPOSAL_PENDING:
            raise InvalidStateError(f"提案状态 {proposal.status} 不能审核")
        async with self._factory() as session:
            row = await session.get(StyleProposal, proposal_id)
            if row is None:
                raise NotFoundError(f"提案不存在: {proposal_id}")
            row.status = PROPOSAL_REJECTED
            row.decided_at = _now()
            await session.commit()
        return self._serialize_proposal(row)

    # ---- 终稿查询 ----

    async def get_final_draft(self, draft_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(FinalDraft, draft_id)
            if row is None:
                raise NotFoundError(f"终稿不存在: {draft_id}")
            return self._serialize_draft(row)

    async def list_final_drafts(self, *, limit: int = 50) -> list[dict]:
        async with self._factory() as session:
            rows = (await session.execute(
                select(FinalDraft).order_by(FinalDraft.confirmed_at.desc()).limit(limit)
            )).scalars().all()
            return [self._serialize_draft(row) for row in rows]

    @staticmethod
    def _serialize_draft(row: FinalDraft) -> dict:
        return {
            "id": row.id,
            "article_id": row.article_id,
            "version_no": row.version_no,
            "ai_draft_version_no": row.ai_draft_version_no,
            "deai_version_no": row.deai_version_no,
            "title": row.title,
            "platform": row.platform,
            "article_type": normalize_article_type(row.article_type),
            "note": row.note,
            "diff_stats": (row.diff_analysis or {}).get("stats"),
            "similarity_ratio": (row.diff_analysis or {}).get("similarity_ratio"),
            "content_preview": (row.content or "")[:300],
            "confirmed_at": row.confirmed_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.confirmed_at else None,
        }

    @staticmethod
    def _serialize_proposal(row: StyleProposal) -> dict:
        evidence = list(row.evidence or [])
        imported_ids = {
            str(item.get("imported_article_id"))
            for item in evidence
            if isinstance(item, dict) and item.get("imported_article_id")
        }
        occurrences = len(imported_ids) if imported_ids else len(evidence)
        return {
            "id": row.id,
            "category": row.category,
            "rule": row.rule,
            "fingerprint": row.fingerprint,
            "status": row.status,
            "confidence": round(row.confidence, 2),
            "evidence": row.evidence,
            "occurrences": occurrences,
            "low_confidence": row.confidence < MIN_INJECT_CONFIDENCE,
            "suggested_action": row.suggested_action,
            "source": row.source,
            "platform": row.platform or "generic",
            "article_type": normalize_article_type(row.article_type),
            "evolution_id": row.evolution_id,
            "article_id": row.article_id,
            "created_at": row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.created_at else None,
        }

    async def _load_proposal(self, proposal_id: str) -> StyleProposal:
        async with self._factory() as session:
            row = await session.get(StyleProposal, proposal_id)
            if row is None:
                raise NotFoundError(f"提案不存在: {proposal_id}")
            session.expunge(row)
            return row
