"""context_builder（第九节 / Prompt 04 第三节 / Prompt 02 第六节）：风格上下文构建。

- 按文章类型与平台筛选规则（全平台规则 + 当前平台规则，避免跨平台污染）；
- 低置信度规则不自动注入（confidence < MIN_INJECT_CONFIDENCE）；
- 按权重 × 置信度排序；
- 示例片段优先选择「与当前文章类型/平台一致」的终稿，并区分开头 / 观点表达 / 结尾用途；
- 严格控制上下文长度——绝不把历史文章整篇塞进模型上下文；
- 记录本次注入的规则与语料快照（供「某篇文章使用了哪些风格规则」追溯）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mediaflow.style.common import MIN_INJECT_CONFIDENCE, is_injectable, normalize_article_type
from mediaflow.style.corpus_service import CorpusHit, CorpusService
from mediaflow.style.expression_habits import render_stable_habits
from mediaflow.style.models import SOURCE_IMPORTED, SOURCE_MANUAL
from mediaflow.style.rule_service import RuleService
from mediaflow.style.template_reuse import (
    extract_article_voice_profile,
    render_recent_patterns_guidance,
    summarize_recent_patterns,
)

MAX_RULES = 12
MAX_RULE_CHARS = 1200
# 3 段代表性示例（开头/观点/结尾）+ 最多 1 段主题相关示例；不靠堆数量。
MAX_CORPUS_EXCERPTS = 4
MAX_CORPUS_CHARS = 1500
MAX_SNIPPET_CHARS = 320
EXAMPLE_SECTIONS: tuple[tuple[str, str], ...] = (
    ("opening", "开头示例"),
    ("opinion", "观点表达示例"),
    ("ending", "结尾示例"),
    ("related", "主题相关示例"),
)


def _rule_layer(source: str) -> str:
    """显式规则、范文学习规则、终稿沉淀规则分层展示，避免来源混淆。"""
    if source == SOURCE_MANUAL:
        return "用户显式规则"
    if source == SOURCE_IMPORTED:
        return "范文学习规则"
    return "终稿沉淀规则"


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
    # Prompt 02：按用途分组的作者示例与可追溯的语料样本
    examples: dict[str, list[dict]] = field(default_factory=dict)
    corpus_samples: list[dict] = field(default_factory=list)
    stable_habits: list[dict] = field(default_factory=list)
    # 近期文章重复模式（只描述开头/结尾类型与句式框架，不含历史原句）
    recent_patterns: dict = field(default_factory=dict)
    # 近期文章表达画像（仅骨架，用于生成/润色阶段做跨篇复用检测）
    recent_profiles: list[dict] = field(default_factory=list)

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
            "examples": self.examples,
            "corpus_samples": self.corpus_samples,
            "stable_habits": self.stable_habits,
            "recent_patterns": self.recent_patterns,
            "recent_profiles": self.recent_profiles,
        }

    def render(self) -> str:
        """渲染为注入 Prompt 的文本块：作者规则与作者示例分区，避免混淆。"""
        parts = []
        if self.rules_text:
            parts.append(
                "【作者规则（用户显式规则 / 范文学习 / 终稿沉淀分层注入，需遵守；事实与大纲优先级更高）】\n"
                + self.rules_text
            )
        example_lines: list[str] = []
        for key, label in EXAMPLE_SECTIONS:
            for item in self.examples.get(key) or []:
                snippet = str(item.get("snippet") or "").strip()
                if not snippet:
                    continue
                example_lines.append(f"- {label}（《{item.get('title') or '历史终稿'}》）：{snippet}")
        if example_lines:
            parts.append(
                "【作者示例（只模仿表达方式与语气，禁止抄袭内容、事实与个人经历）】\n"
                + "\n".join(example_lines)
            )
        elif self.corpus_text:
            parts.append("【你的历史终稿片段（模仿其表达方式，不要抄袭内容）】\n" + self.corpus_text)
        habits_text = render_stable_habits(self.stable_habits)
        if habits_text:
            parts.append(habits_text)
        recent_text = render_recent_patterns_guidance(self.recent_patterns)
        if recent_text:
            parts.append(recent_text)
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
        categories: tuple[str, ...] | None = None,
        include_corpus: bool = True,
        exclude_article_id: str = "",
    ) -> StyleContext:
        # 1-2. 按类型与平台筛选（规则 platform 为空表示全平台）
        rules = await self._rules.list_rules(platform=platform, article_type=article_type)
        rules = [rule for rule in rules if rule.enabled]
        # Prompt 05：faithful 等受限模式只注入指定类别（如仅 LANGUAGE 表达规则）
        if categories is not None:
            allowed = {str(item).strip().upper() for item in categories if str(item).strip()}
            rules = [rule for rule in rules if rule.category in allowed]
        def _is_manual(rule) -> bool:
            return str(getattr(rule, "source", "") or "") == SOURCE_MANUAL

        # 低置信度规则不自动注入：显式规则默认 confidence=0.9，可独立生效；
        # 低置信度规则（含手工创建后主动调低的规则）仍需手动批准/提升置信度。
        low_confidence = [
            rule for rule in rules if not is_injectable(enabled=rule.enabled, confidence=rule.confidence)
        ]
        rules = [
            rule for rule in rules
            if rule.confidence >= max(min_confidence, MIN_INJECT_CONFIDENCE)
        ]

        # 3. 同等置信度下显式规则优先，其次按权重 × 置信度排序，截断条数
        rules.sort(
            key=lambda r: (_is_manual(r), r.weight * r.confidence),
            reverse=True,
        )
        rules = rules[:max_rules]

        rules_lines: list[str] = []
        rules_chars = 0
        rule_ids: list[str] = []
        rule_snapshots: list[dict] = []
        for rule in rules:
            layer = _rule_layer(str(rule.source or ""))
            line = (
                f"- [{layer}/{rule.category}] {rule.rule}"
                f"（置信度 {rule.confidence:.2f}，证据 {rule.evidence_count} 篇）"
            )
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
                "article_type": normalize_article_type(rule.article_type),
                "source": rule.source,
                "layer": layer,
                "enabled": rule.enabled,
                "injectable": True,
            })

        # 4. 作者示例：优先「同平台 + 同文章类型」的开头/观点/结尾代表片段。
        # Prompt 05：B 模式（仅作者品牌）或 faithful 模式可通过 include_corpus=False 关闭语料注入。
        hits: list[CorpusHit] = []
        if include_corpus:
            representative = await self._corpus.representative_examples(
                platform=platform, article_type=article_type, per_section=1
            )
            for key in ("opening", "opinion", "ending"):
                hits.extend(representative.get(key) or [])

            # 5. 主题相关示例只补 1 条，且不与代表片段重复（不靠增加数量）。
            keyword_hits: list[CorpusHit] = []
            if keywords.strip():
                from mediaflow.db.fts import match_query

                if match_query(keywords):
                    keyword_hits = await self._corpus.search(
                        keywords,
                        platform=platform,
                        article_type=article_type,
                        limit=MAX_CORPUS_EXCERPTS,
                    )
            seen_drafts = {hit.draft_id for hit in hits}
            for hit in keyword_hits:
                if hit.draft_id in seen_drafts:
                    continue
                hits.append(
                    CorpusHit(
                        draft_id=hit.draft_id,
                        article_id=hit.article_id,
                        title=hit.title,
                        platform=hit.platform,
                        article_type=hit.article_type,
                        snippet=hit.snippet,
                        score=hit.score,
                        section="related",
                    )
                )
                seen_drafts.add(hit.draft_id)
                break
            if not hits:
                # 完全没有代表片段时的兜底：最近终稿开头，明确标记为 related。
                for hit in await self._corpus.latest_excerpts(
                    platform=platform, article_type=article_type, limit=1
                ):
                    hits.append(
                        CorpusHit(
                            draft_id=hit.draft_id,
                            article_id=hit.article_id,
                            title=hit.title,
                            platform=hit.platform,
                            article_type=hit.article_type,
                            snippet=hit.snippet,
                            score=hit.score,
                            section="related",
                        )
                    )

        examples: dict[str, list[dict]] = {}
        corpus_lines: list[str] = []
        corpus_chars = 0
        sources: list[str] = []
        corpus_samples: list[dict] = []
        for hit in hits:
            if len(corpus_samples) >= MAX_CORPUS_EXCERPTS:
                break
            snippet = re.sub(r"\s+", " ", hit.snippet or "").strip()[:MAX_SNIPPET_CHARS]
            if not snippet:
                continue
            section = hit.section or "related"
            line = f"- {dict(EXAMPLE_SECTIONS).get(section, '示例')}（《{hit.title}》）：{snippet}"
            if corpus_chars + len(line) > max_corpus_chars:
                break
            corpus_lines.append(line)
            corpus_chars += len(line)
            examples.setdefault(section, []).append({
                "title": hit.title,
                "snippet": snippet,
                "draft_id": hit.draft_id,
            })
            corpus_samples.append({
                "draft_id": hit.draft_id,
                "title": hit.title,
                "section": section,
                "platform": hit.platform,
                "article_type": hit.article_type,
            })
            if hit.title not in sources:
                sources.append(hit.title)

        stable_habits: list[dict] = []
        recent_patterns: dict = {}
        recent_profiles: list[dict] = []
        if include_corpus:
            try:
                stable_habits = await self._corpus.stable_expression_habits(
                    platform=platform, article_type=article_type
                )
            except Exception:  # noqa: BLE001 终稿习惯提取失败不阻断生成
                stable_habits = []
            try:
                recent_contents = await self._corpus.recent_article_contents(
                    limit=6,
                    platform=platform,
                    article_type=article_type,
                    exclude_article_id=exclude_article_id or None,
                )
                recent_profiles = [
                    extract_article_voice_profile(item) for item in recent_contents
                ]
                recent_patterns = summarize_recent_patterns(recent_profiles=recent_profiles)
            except Exception:  # noqa: BLE001 近期复用检查失败不阻断生成
                recent_patterns = {}
                recent_profiles = []

        context = StyleContext(
            rules_text="\n".join(rules_lines),
            corpus_text="\n".join(corpus_lines),
            rule_count=len(rules_lines),
            excerpt_count=len(corpus_lines),
            sources=sources,
            rule_ids=rule_ids,
            rule_snapshots=rule_snapshots,
            skipped_low_confidence=len(low_confidence),
            examples=examples,
            corpus_samples=corpus_samples,
            stable_habits=stable_habits,
            recent_patterns=recent_patterns,
            recent_profiles=recent_profiles,
        )
        context.total_chars = rules_chars + corpus_chars
        return context
