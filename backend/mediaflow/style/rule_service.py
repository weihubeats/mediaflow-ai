"""rule_service（第四节 / Prompt 04 第三节）：规则 CRUD、证据与置信度、合并、冲突识别、文章规则使用记录。"""

from __future__ import annotations

import difflib
import json
import logging
import re

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.models.pipeline import PromptTemplate  # noqa: F401  (确保模型注册)
from mediaflow.style.common import (
    article_type_query_values,
    is_injectable,
    merge_confidence,
    normalize_article_type,
    normalize_category,
    platform_filter_values,
    rule_fingerprint,
    rule_platform,
    weight_for,
)
from mediaflow.style.models import (
    CATEGORIES,
    SOURCE_IMPORTED,
    SOURCE_MANUAL,
    SOURCES,
    StyleRule,
)

logger = logging.getLogger(__name__)

MAX_EXAMPLES = 20
_NEGATIVE_WORDS = ("避免", "不要", "不用", "禁止", "减少", "少用", "删除", "去掉", "不写", "别用")
_POSITIVE_WORDS = ("多用", "使用", "采用", "优先", "保留", "增加", "加强", "保持", "推荐")


def _normalize_examples(evidence: list | None) -> list[dict]:
    """把证据/示例统一成可读结构，截断过长字段。"""
    out: list[dict] = []
    for item in evidence or []:
        if isinstance(item, dict):
            entry: dict = {}
            for key in (
                "article_id", "article_title", "title", "platform", "article_type",
                "excerpt", "note", "before", "after", "source", "topic", "test_id",
                "imported_article_id", "evidence_id", "usage", "position", "line",
                "dimension", "trait", "source_url", "author",
            ):
                value = item.get(key)
                if value in (None, ""):
                    continue
                entry[key] = value[:300] if isinstance(value, str) else value
            if "article_title" not in entry and "title" in entry:
                entry["article_title"] = entry.pop("title")
            if entry:
                out.append(entry)
        elif str(item).strip():
            out.append({"note": str(item).strip()[:300]})
    return out


def _append_examples(existing: list | None, incoming: list[dict], *, limit: int = MAX_EXAMPLES) -> list[dict]:
    merged = [item for item in (existing or []) if isinstance(item, dict)]
    seen = {json.dumps(item, ensure_ascii=False, sort_keys=True) for item in merged}
    for item in incoming:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            merged.append(item)
            seen.add(key)
    return merged[-limit:]


def _polarity(text: str) -> int:
    """规则极性：-1 避免/否定（否定优先，如「避免使用」），+1 倡导/肯定，0 中性。"""
    if any(word in text for word in _NEGATIVE_WORDS):
        return -1
    if any(word in text for word in _POSITIVE_WORDS):
        return 1
    return 0


def _topic_text(rule: str) -> str:
    text = rule or ""
    for word in (*_NEGATIVE_WORDS, *_POSITIVE_WORDS):
        text = text.replace(word, "")
    return re.sub(r"[\s。，、；：！？（）\"'「」]+", "", text)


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
                # 全平台规则（空/历史 generic）始终生效；具体平台只取本平台规则，避免跨平台污染
                stmt = stmt.where(StyleRule.platform.in_(platform_filter_values(platform)))
            if article_type:
                # 兼容旧库：按 canonical + 所有历史别名匹配，避免归一化后旧规则无法命中
                type_values = ("", *article_type_query_values(article_type))
                stmt = stmt.where(StyleRule.article_type.in_(type_values))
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
        """新增规则；指纹已存在时合并（evidence++、置信度提升、示例累积）。返回 (rule, created)。"""
        category = normalize_category(category)
        if not category:
            raise ValidationError(f"风格类别必须是 {'/'.join(CATEGORIES)} 之一")
        rule = (rule or "").strip()
        if not rule:
            raise ValidationError("规则内容不能为空")
        if source not in SOURCES:
            raise ValidationError(f"未知规则来源: {source}")
        platform = rule_platform(platform)
        # 新写入统一使用 canonical key（未知类型保留原值，不映射到不相关类型）
        article_type = normalize_article_type(article_type)
        confidence = max(0.0, min(1.0, float(confidence)))
        examples = _normalize_examples(evidence)

        fingerprint = rule_fingerprint(rule, platform=platform, article_type=article_type)
        async with self._factory() as session:
            existing = (await session.execute(
                select(StyleRule).where(StyleRule.fingerprint == fingerprint)
            )).scalar_one_or_none()
            if existing is not None:
                existing.evidence_count += 1
                existing.confidence = merge_confidence(existing.confidence, confidence)
                existing.weight = weight_for(existing.evidence_count)
                merged_evidence = list(existing.evidence or []) + list(evidence or [])
                existing.evidence = merged_evidence[-MAX_EXAMPLES:]
                existing.supporting_examples = _append_examples(
                    existing.supporting_examples, examples
                )
                existing.last_confirmed_at = utcnow()
                existing.updated_at = utcnow()
                await session.commit()
                session.expunge(existing)
                return existing, False

            now = utcnow()
            row = StyleRule(
                category=category,
                rule=rule,
                fingerprint=fingerprint,
                source=source,
                confidence=confidence,
                weight=weight_for(1),
                evidence_count=1,
                evidence=list(evidence or [])[:MAX_EXAMPLES],
                supporting_examples=_append_examples([], examples),
                contradicting_examples=[],
                last_confirmed_at=now,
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
                row.fingerprint = rule_fingerprint(
                    rule, platform=row.platform, article_type=row.article_type
                )
                row.last_confirmed_at = utcnow()
            if enabled is not None:
                if enabled and not row.enabled:
                    row.last_confirmed_at = utcnow()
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
            await session.execute(
                update(StyleRule).where(StyleRule.conflict_with == rule_id).values(conflict_with=None)
            )
            await session.delete(row)
            await session.commit()

    # ---- 证据与置信度（重复出现才逐步提高，单次不固化） ----

    async def boost_rule(self, rule_id: str, *, example: dict | None = None, delta: float = 0.08) -> dict:
        """规则再次被终稿/进化确认：提升置信度与证据数，记录支持示例。返回 before 快照（供撤销）。"""
        async with self._factory() as session:
            row = await session.get(StyleRule, rule_id)
            if row is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            before = {
                "confidence": row.confidence,
                "evidence_count": row.evidence_count,
                "weight": row.weight,
                "last_confirmed_at": (
                    row.last_confirmed_at.isoformat() if row.last_confirmed_at else None
                ),
                "supporting_count": len(row.supporting_examples or []),
            }
            row.confidence = min(0.95, row.confidence + delta)
            row.evidence_count += 1
            row.weight = weight_for(row.evidence_count)
            row.last_confirmed_at = utcnow()
            if example:
                row.supporting_examples = _append_examples(
                    row.supporting_examples, _normalize_examples([example])
                )
            row.updated_at = utcnow()
            await session.commit()
            return before

    async def record_support(self, rule_id: str, example: dict | None = None) -> StyleRule:
        """记录一条支持证据（如 A/B 试写选择 B 版本），小幅提升置信度。"""
        async with self._factory() as session:
            row = await session.get(StyleRule, rule_id)
            if row is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            row.confidence = min(0.95, row.confidence + 0.02)
            row.last_confirmed_at = utcnow()
            if example:
                row.supporting_examples = _append_examples(
                    row.supporting_examples, _normalize_examples([example])
                )
            row.updated_at = utcnow()
            await session.commit()
            session.expunge(row)
            return row

    async def record_contradiction(
        self, rule_id: str, example: dict | None = None, *, penalty: float = 0.08
    ) -> StyleRule:
        """记录一条反例：保存到 contradicting_examples 并降低置信度；低于阈值后不再自动注入。"""
        async with self._factory() as session:
            row = await session.get(StyleRule, rule_id)
            if row is None:
                raise NotFoundError(f"风格规则不存在: {rule_id}")
            row.contradicting_examples = _append_examples(
                row.contradicting_examples, _normalize_examples([example or {}])
            )
            row.confidence = max(0.2, round(row.confidence - penalty, 4))
            row.updated_at = utcnow()
            await session.commit()
            session.expunge(row)
            return row

    # ---- 冲突识别（相似 + 极性相反） ----

    async def detect_conflicts(self, *, similarity_threshold: float = 0.45) -> list[dict]:
        """同类别内疑似冲突/重复的规则对：语义相近或表达方向相反。"""
        rules = await self.list_rules(enabled=None)
        conflicts: list[dict] = []
        seen: set[frozenset] = set()
        for i, a in enumerate(rules):
            for b in rules[i + 1:]:
                if a.category != b.category:
                    continue
                a_platform, b_platform = rule_platform(a.platform), rule_platform(b.platform)
                if a_platform and b_platform and a_platform != b_platform:
                    continue
                if a.article_type and b.article_type and a.article_type != b.article_type:
                    continue
                pair_key = frozenset({a.id, b.id})
                if pair_key in seen:
                    continue
                ratio = difflib.SequenceMatcher(
                    None, re.sub(r"\W", "", a.rule), re.sub(r"\W", "", b.rule)
                ).ratio()
                a_pol, b_pol = _polarity(a.rule), _polarity(b.rule)
                topic_ratio = difflib.SequenceMatcher(
                    None, _topic_text(a.rule), _topic_text(b.rule)
                ).ratio()
                opposite = (a_pol == -1 and b_pol == 1) or (a_pol == 1 and b_pol == -1)
                is_contradiction = opposite and topic_ratio >= 0.25
                is_similar = similarity_threshold <= ratio < 0.92
                if not (is_similar or is_contradiction):
                    continue
                seen.add(pair_key)
                kind = "contradiction" if is_contradiction else "similar"
                reason = (
                    "两条规则方向相反（一条倡导、一条避免），可能互相冲突"
                    if kind == "contradiction"
                    else "两条规则语义相近但指纹不同，建议合并"
                )
                conflicts.append({
                    "rule_a": self._serialize(a),
                    "rule_b": self._serialize(b),
                    "similarity": round(ratio, 2),
                    "topic_similarity": round(topic_ratio, 2),
                    "kind": kind,
                    "reason": reason,
                })
        return conflicts

    async def merge_rules(self, keep_id: str, drop_id: str) -> StyleRule:
        """人工合并两条规则：证据/示例并入保留方，另一条删除。"""
        keep = await self.get_rule(keep_id)
        drop = await self.get_rule(drop_id)
        if keep.id == drop.id:
            raise ValidationError("不能合并同一条规则")
        async with self._factory() as session:
            row = await session.get(StyleRule, keep_id)
            if row is None:
                raise NotFoundError(f"风格规则不存在: {keep_id}")
            row.evidence = (list(row.evidence or []) + list(drop.evidence or []))[-MAX_EXAMPLES:]
            row.supporting_examples = _append_examples(
                row.supporting_examples, _normalize_examples(drop.supporting_examples or [])
            )
            row.contradicting_examples = _append_examples(
                row.contradicting_examples, _normalize_examples(drop.contradicting_examples or [])
            )
            row.evidence_count += drop.evidence_count
            row.confidence = merge_confidence(row.confidence, drop.confidence)
            row.weight = weight_for(row.evidence_count)
            if drop.last_confirmed_at and (
                row.last_confirmed_at is None or drop.last_confirmed_at > row.last_confirmed_at
            ):
                row.last_confirmed_at = drop.last_confirmed_at
            row.updated_at = utcnow()
            await session.commit()
        await self.delete_rule(drop_id)
        return await self.get_rule(keep_id)

    # ---- 画像（第十节：个人写作画像；Prompt 04 第四节：基于终稿证据的可读画像） ----

    async def profile(self) -> dict:
        from mediaflow.style.profile_service import build_style_profile

        rules = await self.list_rules(enabled=None)
        return await build_style_profile(
            self._factory,
            rules=[self._serialize(rule) for rule in rules],
        )

    # ---- 某篇文章使用了哪些风格规则（Prompt 04 第六节） ----

    async def article_usage(self, article_id: str) -> dict:
        from mediaflow.models.pipeline import GenerationRun
        from mediaflow.services.article_service import ArticleService

        article = await ArticleService(self._factory).get(article_id)
        async with self._factory() as session:
            runs = (await session.execute(
                select(GenerationRun)
                .where(GenerationRun.article_id == article_id)
                .order_by(GenerationRun.created_at.desc())
                .limit(5)
            )).scalars().all()
        run = next(
            (r for r in runs if (r.config_snapshot or {}).get("use_style") is not False),
            runs[0] if runs else None,
        )
        if run is None:
            return {
                "article_id": article_id,
                "title": article.title,
                "run_id": None,
                "platform": "generic",
                "article_type": "",
                "used_style": False,
                "rules": [],
                "rule_count": 0,
                "context_sources": [],
                "style_context": "",
                "author_brand": {},
                "writing_context": {},
                "corpus_samples": [],
                "prompt_versions": {},
                "mode": "",
                "created_at": None,
                "message": "该文章没有生成记录，无法追溯风格规则使用情况",
            }

        snap = dict(run.config_snapshot or {})
        snapshots = [item for item in (snap.get("style_rule_snapshots") or []) if isinstance(item, dict)]
        rule_ids = [str(rid) for rid in (snap.get("style_rule_ids") or []) if rid]
        rules_out: list[dict] = []
        if snapshots:
            rules_out = snapshots
        elif rule_ids:
            by_id = {rule.id: rule for rule in await self.list_rules(enabled=None)}
            rules_out = [self._serialize(by_id[rid]) for rid in rule_ids if rid in by_id]
        else:
            # 兼容旧 run：从已保存的 style_context 文本中反查规则
            context_text = str(snap.get("style_context") or "")
            if context_text:
                all_rules = await self.list_rules(enabled=None)
                rules_out = [
                    self._serialize(rule)
                    for rule in all_rules
                    if rule.rule and rule.rule in context_text
                ]

        used_style = snap.get("use_style") is not False
        return {
            "article_id": article_id,
            "title": article.title,
            "run_id": run.id,
            "platform": snap.get("platform") or "generic",
            "article_type": snap.get("article_type") or "",
            "used_style": used_style,
            "rules": rules_out,
            "rule_count": len(rules_out),
            "context_sources": list(snap.get("style_context_sources") or []),
            "style_context": str(snap.get("style_context") or ""),
            # Prompt 02：作者品牌与写作上下文使用快照（改动配置不反向影响历史记录）
            "author_brand": dict(snap.get("author_brand_snapshot") or {}),
            "writing_context": dict(snap.get("writing_context") or {}),
            "corpus_samples": list(snap.get("style_corpus_samples") or []),
            "prompt_versions": dict(run.prompt_versions or {}),
            "mode": run.mode,
            "created_at": run.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if run.created_at else None,
            "message": "" if rules_out else (
                "本次生成未使用个人风格规则" if used_style else "本次生成关闭了个人风格注入"
            ),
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
            "supporting_examples": list(rule.supporting_examples or []),
            "contradicting_examples": list(rule.contradicting_examples or []),
            "last_confirmed_at": (
                rule.last_confirmed_at.strftime("%Y-%m-%dT%H:%M:%SZ")
                if rule.last_confirmed_at
                else None
            ),
            "enabled": rule.enabled,
            "injectable": is_injectable(enabled=rule.enabled, confidence=rule.confidence),
            "layer": (
                "用户显式规则"
                if rule.source == SOURCE_MANUAL
                else ("范文学习规则" if rule.source == SOURCE_IMPORTED else "终稿沉淀规则")
            ),
            "platform": rule.platform or "generic",
            "article_type": normalize_article_type(rule.article_type),
            "conflict_with": rule.conflict_with,
            "created_at": rule.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if rule.created_at else None,
            "updated_at": rule.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ") if rule.updated_at else None,
        }
