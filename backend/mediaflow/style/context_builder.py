"""context_builder（第九节 / Prompt 04 第三节）：风格上下文构建，注入 AI Prompt。

- 按文章类型与平台筛选规则（全平台规则 + 当前平台规则，避免跨平台污染）；
- 低置信度规则不自动注入（confidence < MIN_INJECT_CONFIDENCE）；
- 按权重 × 置信度排序；
- 检索相关历史终稿片段；
- 严格控制上下文长度——绝不把历史文章整篇塞进模型上下文；
- 记录本次注入的规则快照（供「某篇文章使用了哪些风格规则」追溯）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mediaflow.style.common import MIN_INJECT_CONFIDENCE, is_injectable
from mediaflow.style.corpus_service import CorpusService
from mediaflow.style.rule_service import RuleService

MAX_RULES = 12
MAX_RULE_CHARS = 1200
MAX_CORPUS_EXCERPTS = 3
MAX_CORPUS_CHARS = 1500


@dataclass
class StyleContext:
    rules_text: str = ""
    corpus_text: str = ""
    rule_count: int = 0
    excerpt_count: int = 0
    total_chars: int = 0
    sources: list[str] = field(default_factory=list)  # 参考的终稿标题（引用来源）
    rule_ids: list[str] = field(default_factory=list)
    rule_snapshots: list[dict] = field(default_factory=list)
    skipped_low_confidence: int = 0

    def to_dict(self) -> dict:
        return {
            "rules_text": self.rules_text,
            "corpus_text": self.corpus_text,
            "rule_count": self.rule_count,
            "excerpt_count": self.excerpt_count,
            "total_chars": self.total_chars,
            "sources": self.sources,
            "rule_ids": self.rule_ids,
            "rule_snapshots": self.rule_snapshots,
            "skipped_low_confidence": self.skipped_low_confidence,
        }

    def render(self) -> str:
        """渲染为注入 Prompt 的文本块。"""
        parts = []
        if self.rules_text:
            parts.append("【个人风格规则（按置信度与权重排序）】\n" + self.rules_text)
        if self.corpus_text:
            parts.append("【你的历史终稿片段（模仿其表达方式，不要抄袭内容）】\n" + self.corpus_text)
        return "\n\n".join(parts)


class StyleContextBuilder:
    def __init__(self, session_factory):
        self._rules = RuleService(session_factory)
        self._corpus = CorpusService(session_factory)

    async def build(
        self,
        *,
        platform: str = "generic",
        article_type: str = "",
        keywords: str = "",
        max_rules: int = MAX_RULES,
        max_rule_chars: int = MAX_RULE_CHARS,
        max_corpus_chars: int = MAX_CORPUS_CHARS,
        min_confidence: float = MIN_INJECT_CONFIDENCE,
    ) -> StyleContext:
        # 1-2. 按类型与平台筛选（规则 platform 为空表示全平台）
        rules = await self._rules.list_rules(platform=platform, article_type=article_type)
        rules = [rule for rule in rules if rule.enabled]
        low_confidence = [
            rule for rule in rules if not is_injectable(enabled=rule.enabled, confidence=rule.confidence)
        ]
        rules = [
            rule for rule in rules
            if rule.confidence >= max(min_confidence, MIN_INJECT_CONFIDENCE)
        ]

        # 3. 按权重 × 置信度排序，截断条数
        rules.sort(key=lambda r: r.weight * r.confidence, reverse=True)
        rules = rules[:max_rules]

        rules_lines: list[str] = []
        rules_chars = 0
        rule_ids: list[str] = []
        rule_snapshots: list[dict] = []
        for rule in rules:
            line = f"- [{rule.category}] {rule.rule}（置信度 {rule.confidence:.2f}，证据 {rule.evidence_count} 篇）"
            if rules_chars + len(line) > max_rule_chars:
                break
            rules_lines.append(line)
            rules_chars += len(line)
            rule_ids.append(rule.id)
            rule_snapshots.append({
                "id": rule.id,
                "category": rule.category,
                "rule": rule.rule,
                "confidence": round(rule.confidence, 2),
                "weight": round(rule.weight, 2),
                "evidence_count": rule.evidence_count,
                "platform": rule.platform or "generic",
                "article_type": rule.article_type,
                "source": rule.source,
                "enabled": rule.enabled,
                "injectable": True,
            })

        # 4. 相关历史终稿片段
        excerpts = []
        sources: list[str] = []
        if keywords.strip():
            from mediaflow.db.fts import match_query

            if match_query(keywords):
                excerpts = await self._corpus.search(
                    keywords, platform=platform, article_type=article_type, limit=MAX_CORPUS_EXCERPTS
                )
        if not excerpts:
            excerpts = await self._corpus.latest_excerpts(
                platform=platform, article_type=article_type, limit=MAX_CORPUS_EXCERPTS
            )

        corpus_lines: list[str] = []
        corpus_chars = 0
        for hit in excerpts:
            snippet = re.sub(r"\s+", " ", hit.snippet)[:400]
            line = f"-《{hit.title}》：{snippet}"
            if corpus_chars + len(line) > max_corpus_chars:
                break
            corpus_lines.append(line)
            corpus_chars += len(line)
            sources.append(hit.title)

        context = StyleContext(
            rules_text="\n".join(rules_lines),
            corpus_text="\n".join(corpus_lines),
            rule_count=len(rules_lines),
            excerpt_count=len(corpus_lines),
            sources=sources,
            rule_ids=rule_ids,
            rule_snapshots=rule_snapshots,
            skipped_low_confidence=len(low_confidence),
        )
        context.total_chars = rules_chars + corpus_chars
        return context
