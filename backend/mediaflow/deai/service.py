"""DeAIService（第三节/第七节）：检测→修订→验证→接受/拒绝/撤销 的编排。

关键约束：
- 检测与修订分离（DeAIAnalyzer / DeAIRewriter）；
- 事实保护强制：修订后比对 FactSnapshot，失败标记 FAILED 不自动覆盖原文；
- 原始初稿靠文章版本系统保留；应用结果存独立版本（source=deai）；
- AI 调用期间不持有数据库事务（全程短事务）。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.base import GenerateRequest
from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.models.article import VERSION_SOURCE_DEAI
from mediaflow.models.deai import (
    INTENSITIES,
    PASS_ANALYZED,
    PASS_APPLIED,
    PASS_FAILED,
    PASS_REJECTED,
    PASS_REWRITTEN,
    PASS_UNDONE,
    DeAIPass,
)
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.validators import load_json_from_llm
from mediaflow.services.article_service import ArticleService
from mediaflow.services.settings_service import SETTING_AI, SettingsService

logger = logging.getLogger(__name__)

_MAX_STORED_RESULT = 100_000


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class DeAIService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory
        self._prompts = PromptManager(session_factory)
        self._settings = SettingsService(session_factory)

    async def _provider(self):
        config = await self._settings.get(SETTING_AI)
        provider = build_provider(config)
        return provider, provider.name, provider.model

    # ---- 仅检测（第七节：仅检测不修改） ----

    async def analyze(self, article_id: str, *, intensity: str = "standard") -> dict:
        from mediaflow.deai.analyzer import DeAIIssue, merge_ai_issues, rule_hit_count, rule_scan
        from mediaflow.deai.rules_config import DeAIRulesService
        from mediaflow.deai.snapshot import extract_snapshot

        if intensity not in INTENSITIES:
            raise ValidationError(f"未知强度: {intensity}")
        article = await ArticleService(self._factory).get(article_id)
        content = article.content
        if not content.strip():
            raise ValidationError("文章内容为空")

        rules_config = await DeAIRulesService(self._factory).load()

        # 近期文章正文：用于检测开头/过渡句/结尾是否跨篇复用（短事务读，不持有连接）
        recent_contents: list[str] = []
        try:
            from mediaflow.style.corpus_service import CorpusService

            recent_contents = await CorpusService(self._factory).recent_article_contents(
                limit=6, exclude_article_id=article_id
            )
        except Exception as exc:  # noqa: BLE001 近期复用检查失败不阻断检测
            logger.warning("读取近期文章失败（跳过跨篇复用检查）：%s", exc)

        # AI 扫描（独立短事务读规则；调用期间无事务；失败由规则扫描兜底）
        provider, provider_name, model = await self._provider()
        ai_issues: list[DeAIIssue] = []
        try:
            prompt, _version = await self._prompts.render(
                "deai_analyze",
                {"article": content[:30000], "intensity": intensity},
            )
            result = await provider.generate(
                GenerateRequest(prompt=prompt, max_tokens=3000, temperature=0.3)
            )
            raw = load_json_from_llm(result.text)
            ai_issues = merge_ai_issues(content, raw.get("issues") or [], rules_config.disabled_keys)
        except Exception as exc:  # noqa: BLE001
            logger.warning("DeAI AI 扫描失败（规则扫描兜底）：%s", exc)

        rule_issues = rule_scan(
            content,
            rules_config.catalog,
            disabled_keys=rules_config.disabled_keys,
            custom_rules=list(rules_config.custom_rules),
            recent_contents=recent_contents,
        )
        all_issues = rule_issues + ai_issues

        async with self._factory() as session:
            row = DeAIPass(
                article_id=article_id,
                intensity=intensity,
                status=PASS_ANALYZED,
                issues=[issue.to_dict() for issue in all_issues],
                rule_hits_before=rule_hit_count(rule_issues),
                rules_config={
                    "disabled_keys": sorted(rules_config.disabled_keys),
                    "custom_rules": list(rules_config.custom_rules),
                },
                fact_snapshot=extract_snapshot(content).to_dict(),
                model=model,
                provider_name=provider_name,
            )
            session.add(row)
            await session.commit()
            pass_id = row.id
        return await self.get_pass(pass_id)

    # ---- 修订（同步端点：一次 Provider 调用；全程短事务） ----

    async def rewrite(self, pass_id: str, *, style_rules: str = "") -> dict:
        from mediaflow.deai.analyzer import DeAIIssue, rule_scan
        from mediaflow.deai.rewriter import DeAIRewriter
        from mediaflow.deai.scoring import build_final_scores, deterministic_scores
        from mediaflow.deai.snapshot import FactGuardError, FactSnapshot

        pass_row = await self._load(pass_id)
        if pass_row.status not in (PASS_ANALYZED, PASS_REWRITTEN, PASS_FAILED):
            raise InvalidStateError(f"状态 {pass_row.status} 不能执行修订")
        article = await ArticleService(self._factory).get(pass_row.article_id)
        issues = [DeAIIssue(**item) for item in (pass_row.issues or [])]

        provider, provider_name, model = await self._provider()
        rewriter = DeAIRewriter(provider, self._prompts, model=model, provider_name=provider_name)

        if not style_rules:
            style_rules = await self._prompts.style_rules()

        try:
            outcome = await rewriter.rewrite(
                pass_row.article_id,
                article.content,
                issues,
                pass_row.intensity,
                FactSnapshot(**(pass_row.fact_snapshot or {})),
                style_rules=style_rules,
            )
        except FactGuardError as exc:
            # 事实保护失败：标记 FAILED，保留修订稿与比对详情，不覆盖原文（第四节）
            async with self._factory() as session:
                row = await session.get(DeAIPass, pass_id)
                if row is not None:
                    row.status = PASS_FAILED
                    row.fact_check = exc.fact_check
                    row.result_content = exc.rewritten[:_MAX_STORED_RESULT]
                    row.diff = None
                    row.error_message = str(exc)[:2000]
                    row.updated_at = utcnow()
                    await session.commit()
            return await self.get_pass(pass_id)

        # 修订成功：评分 + 入库（REWRITTEN，未应用）
        issues_after = rule_scan(outcome.content)
        deterministic = deterministic_scores(
            issues, issues_after, article.content, outcome.content, fact_passed=True
        )
        try:
            provider2, _name, _model = await self._provider()
            ai_scores = await self._ai_scores(provider2, outcome.content)
        except Exception as exc:  # noqa: BLE001 模型评分失败不影响修订结果
            logger.warning("DeAI 模型评分失败：%s", exc)
            ai_scores = None

        async with self._factory() as session:
            row = await session.get(DeAIPass, pass_id)
            if row is None:
                raise NotFoundError(f"处理记录不存在: {pass_id}")
            row.status = PASS_REWRITTEN
            row.result_content = outcome.content
            row.diff = outcome.diff
            row.fact_check = outcome.fact_check
            row.scores = build_final_scores(deterministic, ai_scores)
            row.rule_hits_after = outcome.rule_hits_after
            row.model = model
            row.provider_name = provider_name
            row.error_message = None
            row.updated_at = utcnow()
            await session.commit()
        return await self.get_pass(pass_id)

    async def _ai_scores(self, provider, content: str) -> dict:
        from mediaflow.deai.scoring import ai_scores

        style_rules = await self._prompts.style_rules()
        return await ai_scores(provider, self._prompts, content, style_rules)

    # ---- 接受 / 拒绝 / 撤销 ----

    async def apply(self, pass_id: str, *, accepted_indexes: list[int] | None = None) -> dict:
        """应用修订：accept 全部（None）或指定分段索引；原文与结果各存独立版本。"""
        from mediaflow.deai.rewriter import apply_segments

        pass_row = await self._load(pass_id)
        if pass_row.status != PASS_REWRITTEN:
            raise InvalidStateError(f"状态 {pass_row.status} 不能应用（先执行修订）")
        if not (pass_row.result_content or "").strip():
            raise InvalidStateError("修订稿为空")

        if accepted_indexes is None:
            new_content = pass_row.result_content or ""
        else:
            new_content = apply_segments(pass_row.diff or [], accepted_indexes)
        if not new_content.strip():
            raise ValidationError("应用后的内容为空")

        article_service = ArticleService(self._factory)
        # 原文快照版本（撤销锚点）
        original_version = await article_service.save_version(
            pass_row.article_id,
            note=f"去 AI 味前原文（{pass_row.intensity}）",
            source="manual",
        )
        # 应用修订
        await article_service.update(pass_row.article_id, content=new_content)
        # 修订稿独立版本
        result_version = await article_service.save_version(
            pass_row.article_id,
            note=f"去 AI 味结果（{pass_row.intensity}）",
            source=VERSION_SOURCE_DEAI,
        )

        async with self._factory() as session:
            row = await session.get(DeAIPass, pass_id)
            if row is None:
                raise NotFoundError(f"处理记录不存在: {pass_id}")
            row.status = PASS_APPLIED
            row.original_version_no = original_version.version_no
            row.result_version_no = result_version.version_no
            row.applied_at = _now()
            row.updated_at = utcnow()
            await session.commit()
        return await self.get_pass(pass_id)

    async def undo(self, pass_id: str) -> dict:
        """撤销：文章回到处理前版本（新建撤销版本，历史可追溯）。"""
        pass_row = await self._load(pass_id)
        if pass_row.status != PASS_APPLIED:
            raise InvalidStateError(f"状态 {pass_row.status} 不能撤销")
        if not pass_row.original_version_no:
            raise InvalidStateError("缺少原始版本号")
        article_service = ArticleService(self._factory)
        original = await article_service.get_version(
            pass_row.article_id, pass_row.original_version_no
        )
        await article_service.update(
            pass_row.article_id, content=original.content, title=original.title
        )
        undo_version = await article_service.save_version(
            pass_row.article_id, note="撤销去 AI 味", source=VERSION_SOURCE_DEAI
        )
        async with self._factory() as session:
            row = await session.get(DeAIPass, pass_id)
            if row is None:
                raise NotFoundError(f"处理记录不存在: {pass_id}")
            row.status = PASS_UNDONE
            row.result_version_no = undo_version.version_no
            row.updated_at = utcnow()
            await session.commit()
        return await self.get_pass(pass_id)

    async def reject(self, pass_id: str) -> dict:
        pass_row = await self._load(pass_id)
        if pass_row.status not in (PASS_ANALYZED, PASS_REWRITTEN, PASS_FAILED):
            raise InvalidStateError(f"状态 {pass_row.status} 不能拒绝")
        async with self._factory() as session:
            row = await session.get(DeAIPass, pass_id)
            if row is None:
                raise NotFoundError(f"处理记录不存在: {pass_id}")
            row.status = PASS_REJECTED
            row.updated_at = utcnow()
            await session.commit()
        return await self.get_pass(pass_id)

    # ---- 查询 ----

    async def get_pass(self, pass_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(DeAIPass, pass_id)
            if row is None:
                raise NotFoundError(f"处理记录不存在: {pass_id}")
            return self._serialize(row)

    async def list_passes(self, article_id: str) -> list[dict]:
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(DeAIPass)
                    .where(DeAIPass.article_id == article_id)
                    .order_by(DeAIPass.created_at.desc())
                )
            ).scalars().all()
            return [self._serialize(row) for row in rows]

    @staticmethod
    def _serialize(row: DeAIPass) -> dict:
        return {
            "id": row.id,
            "article_id": row.article_id,
            "intensity": row.intensity,
            "status": row.status,
            "issues": row.issues,
            "rule_hits_before": row.rule_hits_before,
            "rules_config": row.rules_config,
            "fact_check": row.fact_check,
            "fact_snapshot_summary": {
                "numbers": len((row.fact_snapshot or {}).get("numbers", [])),
                "code_blocks": len((row.fact_snapshot or {}).get("code_blocks", [])),
                "urls": len((row.fact_snapshot or {}).get("urls", [])),
                "images": len((row.fact_snapshot or {}).get("images", [])),
                "inline_code": len((row.fact_snapshot or {}).get("inline_code", [])),
            }
            if row.fact_snapshot
            else None,
            "result_preview": (row.result_content or "")[:400] if row.result_content else None,
            "diff": row.diff,
            "scores": row.scores,
            "rule_hits_after": row.rule_hits_after,
            "original_version_no": row.original_version_no,
            "result_version_no": row.result_version_no,
            "model": row.model,
            "provider_name": row.provider_name,
            "error_message": row.error_message,
            "created_at": row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.created_at else None,
            "updated_at": row.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.updated_at else None,
        }

    async def _load(self, pass_id: str) -> DeAIPass:
        async with self._factory() as session:
            row = await session.get(DeAIPass, pass_id)
            if row is None:
                raise NotFoundError(f"处理记录不存在: {pass_id}")
            session.expunge(row)
            return row
