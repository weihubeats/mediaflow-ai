"""ab_service（Prompt 04 第五节）：风格 A/B 试写与对比。

- A：不注入个人风格；
- B：注入个人风格（StyleContextBuilder 构建的规则 + 终稿片段）；
- 对比结构差异、句式差异、语言表达、信息密度、标题风格、规则命中情况；
- 用户可选择更接近自己的版本：选 B 为命中规则增加支持证据，选 A 记录反例。
"""

from __future__ import annotations

import asyncio
import logging
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.base import GenerateRequest
from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.style.common import (
    MIN_INJECT_CONFIDENCE,
    normalize_article_type,
    normalize_platform,
    rule_fingerprint,
)
from mediaflow.style.context_builder import StyleContextBuilder
from mediaflow.style.models import StyleABTest
from mediaflow.style.rule_service import RuleService

logger = logging.getLogger(__name__)

MAX_REFERENCE_TRIAL_RULES = 6

_MECHANICAL_PHRASES = (
    "首先", "其次", "综上所述", "总而言之", "值得注意的是", "不难发现", "由此可见",
    "在当今", "不仅如此", "让我们一起", "赋能", "引领变革", "众所周知", "总的来说",
)
_HOLLOW_PHRASES = (
    "综上所述", "总而言之", "由此可见", "总的来说", "不难发现", "值得注意的是",
    "让我们一起", "未来可期", "相信在不久的将来", "值得关注的是", "毋庸置疑", "众所周知",
)
_UNCERTAINTY_MARKERS = ("可能", "或许", "大概率", "不确定", "尚不清楚", "待验证", "未必", "据称", "尚未证实")
_JUDGMENT_MARKERS = ("我认为", "我的判断", "在我看来", "更准确地说", "关键是", "本质上", "实际上", "我更倾向")
_FIRST_PERSON = ("我们", "我", "笔者")
_AVOID_VERBS = ("避免", "不要", "不用", "禁止", "减少", "少用", "删除", "去掉", "不写", "别用")
_STOP_PREFIXES = (
    "避免", "不要", "不用", "禁止", "减少", "少用", "删除", "去掉", "多用", "使用", "采用",
    "优先", "保留", "增加", "保持", "每章", "每段", "每个", "每篇", "开头", "结尾",
)
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_HEADING_RE = re.compile(r"^#{1,6}\s+")
_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)、])\s+")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?%?")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;\n]+")
_QUOTED_RE = re.compile(r"[「『\"“]([^」』\"”]+)[」』\"”]")

DISCLAIMER = "试写为模型即时输出，用于对比个人风格是否生效；正式创作请在创作工作台走完整管线"


def _non_space_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text or ""))


def analyze_text_style(text: str, *, title: str = "") -> dict:
    """确定性文本风格指标（用于 A/B 对比，不依赖模型）。"""
    raw = text or ""
    body = _CODE_FENCE_RE.sub("\n", raw)
    lines = raw.split("\n")
    headings = [line.strip() for line in lines if _HEADING_RE.match(line.strip())]
    question_headings = [h for h in headings if "？" in h or "?" in h]
    paragraphs = [
        part.strip()
        for part in re.split(r"\n\s*\n", body)
        if part.strip() and not _HEADING_RE.match(part.strip())
    ]
    sentences = [
        part.strip()
        for part in _SENTENCE_SPLIT_RE.split(body)
        if part.strip() and not _HEADING_RE.match(part.strip())
    ]
    lengths = [_non_space_len(sentence) for sentence in sentences]
    chars = _non_space_len(raw)
    code_blocks = len(re.findall(r"```", raw)) // 2
    inline_code = len(re.findall(r"`[^`\n]+`", raw))
    list_items = len([line for line in lines if _LIST_RE.match(line)])
    numbers = len(_NUMBER_RE.findall(body))
    mechanical = sum(body.count(word) for word in _MECHANICAL_PHRASES)
    tokens = re.findall(r"[A-Za-z0-9_]+", body) + re.findall(r"[\u4e00-\u9fff]{2}", body)
    info_density = round(
        (len(set(tokens)) + numbers * 2 + inline_code * 2 + code_blocks * 8 + list_items * 2)
        / max(chars, 1) * 1000,
        1,
    )

    opening = paragraphs[0] if paragraphs else ""
    if "？" in opening or "?" in opening:
        opening_type = "question"
    elif _NUMBER_RE.search(opening):
        opening_type = "data"
    elif opening:
        opening_type = "statement"
    else:
        opening_type = "none"
    ending = paragraphs[-1] if paragraphs else ""

    return {
        "chars": chars,
        "paragraphs": len(paragraphs),
        "avg_paragraph_len": round(
            sum(_non_space_len(p) for p in paragraphs) / len(paragraphs), 1
        ) if paragraphs else 0.0,
        "headings": len(headings),
        "question_heading_ratio": round(
            len(question_headings) / len(headings), 2
        ) if headings else 0.0,
        "title_question": bool("？" in (title or "") or "?" in (title or "")),
        "sentences": len(sentences),
        "avg_sentence_len": round(sum(lengths) / len(lengths), 1) if lengths else 0.0,
        "short_sentence_ratio": round(
            len([n for n in lengths if n <= 15]) / len(lengths), 2
        ) if lengths else 0.0,
        "question_sentence_ratio": round(
            len([s for s in sentences if "？" in s or "?" in s]) / len(sentences), 2
        ) if sentences else 0.0,
        "mechanical_phrases": mechanical,
        "first_person": sum(body.count(word) for word in _FIRST_PERSON),
        "uncertainty": sum(body.count(word) for word in _UNCERTAINTY_MARKERS),
        "judgment": sum(body.count(word) for word in _JUDGMENT_MARKERS),
        "code_blocks": code_blocks,
        "inline_code": inline_code,
        "list_items": list_items,
        "numbers": numbers,
        "info_density": info_density,
        "opening_type": opening_type,
        "ending_hollow": any(phrase in ending for phrase in _HOLLOW_PHRASES),
    }


def _rule_keywords(rule_text: str) -> list[str]:
    keywords: list[str] = []
    keywords.extend(_QUOTED_RE.findall(rule_text or ""))
    for segment in re.split(r"[，,。；;、\s/|]+", rule_text or ""):
        seg = segment.strip()
        if not seg:
            continue
        changed = True
        while changed:
            changed = False
            for prefix in _STOP_PREFIXES:
                if seg.startswith(prefix) and len(seg) > len(prefix) + 1:
                    seg = seg[len(prefix):]
                    changed = True
        seg = re.sub(r"^(?:或|和|与|并|地|的)", "", seg)
        if len(seg) >= 2:
            keywords.append(seg)
    # 去重保持顺序
    seen: set[str] = set()
    result: list[str] = []
    for keyword in keywords:
        if keyword and keyword not in seen:
            seen.add(keyword)
            result.append(keyword)
    return result


def match_rules(text: str, rules: list[dict]) -> list[dict]:
    """检查注入的规则是否在生成文本中命中（确定性关键词/问句标题/避免词检测）。"""
    metrics = analyze_text_style(text)
    results: list[dict] = []
    for rule in rules or []:
        rule_text = str(rule.get("rule") or "")
        if not rule_text:
            continue
        quoted = _QUOTED_RE.findall(rule_text)
        is_avoid = any(verb in rule_text for verb in _AVOID_VERBS)
        hit = False
        evidence = ""
        if quoted and is_avoid:
            missing = [term for term in quoted if term not in (text or "")]
            hit = bool(missing)
            evidence = (
                f"已避免：{'、'.join(missing)}" if hit else f"仍出现：{'、'.join(quoted)}"
            )
        elif "标题" in rule_text and "问题" in rule_text:
            hit = metrics["question_heading_ratio"] > 0 or metrics["title_question"]
            evidence = f"问句小标题占比 {metrics['question_heading_ratio']}"
        else:
            keywords = _rule_keywords(rule_text)
            matched = [keyword for keyword in keywords if keyword in (text or "")]
            hit = bool(matched)
            evidence = (
                f"命中关键词：{'、'.join(matched)}" if matched else "未命中关键词"
            )
        results.append({
            "rule_id": rule.get("id"),
            "rule": rule_text,
            "category": rule.get("category", ""),
            "hit": hit,
            "evidence": evidence,
        })
    return results


def _dimension(
    plain: dict, styled: dict, keys: tuple[str, ...], *, title: str
) -> dict:
    plain_part = {key: plain[key] for key in keys}
    styled_part = {key: styled[key] for key in keys}
    delta: dict[str, float] = {}
    for key in keys:
        p_val, s_val = plain[key], styled[key]
        if isinstance(p_val, (int, float)) and not isinstance(p_val, bool):
            delta[key] = round(s_val - p_val, 2)
    return {"label": title, "plain": plain_part, "styled": styled_part, "delta": delta}


def compare_versions(
    plain: str, styled: str, rule_hits: list[dict], rules: list[dict]
) -> dict:
    """对比 A/B 两个版本：结构、句式、语言表达、信息密度、标题风格、规则命中。"""
    plain_metrics = analyze_text_style(plain)
    styled_metrics = analyze_text_style(styled)
    structure = _dimension(
        plain_metrics,
        styled_metrics,
        (
            "paragraphs", "avg_paragraph_len", "headings",
            "question_heading_ratio", "list_items",
        ),
        title="结构差异",
    )
    structure["plain"]["opening_type"] = plain_metrics["opening_type"]
    structure["styled"]["opening_type"] = styled_metrics["opening_type"]
    structure["plain"]["ending_hollow"] = plain_metrics["ending_hollow"]
    structure["styled"]["ending_hollow"] = styled_metrics["ending_hollow"]

    sentence = _dimension(
        plain_metrics,
        styled_metrics,
        ("sentences", "avg_sentence_len", "short_sentence_ratio", "question_sentence_ratio"),
        title="句式差异",
    )
    language = _dimension(
        plain_metrics,
        styled_metrics,
        ("mechanical_phrases", "first_person", "uncertainty", "judgment"),
        title="语言表达",
    )
    information_density = _dimension(
        plain_metrics,
        styled_metrics,
        ("chars", "numbers", "inline_code", "code_blocks", "list_items", "info_density"),
        title="信息密度",
    )
    title_dim = _dimension(
        plain_metrics,
        styled_metrics,
        ("headings", "question_heading_ratio", "title_question"),
        title="标题风格",
    )

    hit_count = len([item for item in rule_hits if item.get("hit")])
    highlights: list[str] = []
    if plain_metrics["avg_sentence_len"] != styled_metrics["avg_sentence_len"]:
        highlights.append(
            f"平均句长：A {plain_metrics['avg_sentence_len']} 字 → B "
            f"{styled_metrics['avg_sentence_len']} 字"
        )
    if plain_metrics["mechanical_phrases"] != styled_metrics["mechanical_phrases"]:
        highlights.append(
            f"机械/套话表达：A {plain_metrics['mechanical_phrases']} 处 → B "
            f"{styled_metrics['mechanical_phrases']} 处"
        )
    if plain_metrics["info_density"] != styled_metrics["info_density"]:
        highlights.append(
            f"信息密度：A {plain_metrics['info_density']} → B {styled_metrics['info_density']}（每千字信息单元）"
        )
    if rules:
        highlights.append(f"个人风格规则命中：{hit_count}/{len(rules)} 条")
    else:
        highlights.append("本次没有可注入的个人风格规则，A/B 结果仅反映通用输出差异")

    return {
        "structure": structure,
        "sentence": sentence,
        "language": language,
        "information_density": information_density,
        "title": title_dim,
        "rule_hits": rule_hits,
        "rule_hit_summary": {"total": len(rules), "hit": hit_count},
        "highlights": highlights,
        "metrics": {"plain": plain_metrics, "styled": styled_metrics},
    }


class ABTestService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory
        self._rules = RuleService(session_factory)

    async def _provider(self):
        from mediaflow.ai.factory import build_provider
        from mediaflow.services.settings_service import SETTING_AI, SettingsService

        config = await SettingsService(self._factory).get(SETTING_AI)
        provider = build_provider(config)
        return provider, provider.name, provider.model

    async def run(
        self, *, topic: str, platform: str = "generic", article_type: str = ""
    ) -> dict:
        topic = (topic or "").strip()
        if not topic:
            raise ValidationError("试写主题不能为空")
        article_type = normalize_article_type(article_type)
        from mediaflow.pipeline.prompts import PromptManager

        provider, provider_name, model = await self._provider()
        context = await StyleContextBuilder(self._factory).build(
            platform=platform, article_type=article_type, keywords=topic
        )
        rendered_context = context.render()
        rules = list(context.rule_snapshots)

        prompts = PromptManager(self._factory)
        # 作者身份与表达习惯也参与 B 版本试写（A 版本保持无个人化基线）
        writing_context_text = ""
        try:
            from mediaflow.branding.service import load_effective_brand
            from mediaflow.branding.writing_context import build_writing_context
            from mediaflow.services.settings_service import SettingsService

            effective_brand = await load_effective_brand(
                SettingsService(self._factory), platform=platform, article_type=article_type
            )
            writing_context_text = build_writing_context(
                effective_brand, mode="creative", platform=platform, article_type=article_type
            ).render(article_title=topic, article_category=article_type)
        except Exception:  # noqa: BLE001 作者上下文缺失不影响 A/B 主体
            writing_context_text = ""

        plain_prompt, prompt_version = await prompts.render(
            "style_test", {"topic": topic, "platform": platform, "style_context": None}
        )
        styled_prompt, _ = await prompts.render(
            "style_test",
            {
                "topic": topic,
                "platform": platform,
                "style_context": rendered_context or None,
                "writing_context": writing_context_text or None,
            },
            style_rules="",
        )

        async def _generate(prompt: str) -> str:
            result = await provider.generate(
                GenerateRequest(prompt=prompt, max_tokens=800, temperature=0.7)
            )
            return (result.text or "").strip()

        plain, styled = await asyncio.gather(
            _generate(plain_prompt), _generate(styled_prompt)
        )
        rule_hits = match_rules(styled, rules) if rendered_context else []
        comparison = compare_versions(plain, styled, rule_hits, rules)
        warning = "" if rendered_context else "当前没有达到注入阈值的个人风格规则或终稿语料，A/B 结果仅供参考"

        async with self._factory() as session:
            row = StyleABTest(
                topic=topic[:255],
                platform=platform or "generic",
                article_type=article_type or "",
                plain_text=plain,
                styled_text=styled,
                comparison=comparison,
                style_context=context.to_dict(),
                rule_snapshots=rules,
                model=model,
                provider_name=provider_name,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            session.expunge(row)

        result = self._serialize(row)
        result.update({
            "plain": row.plain_text,
            "styled": row.styled_text,
            "prompt_version": prompt_version,
            "warning": warning,
            "disclaimer": DISCLAIMER,
        })
        return result

    async def run_with_reference(
        self,
        *,
        topic: str,
        reference_article_id: str,
        platform: str = "",
        article_type: str = "",
    ) -> dict:
        """风格试写：选择一篇历史范文 + 新主题 → 原始版本 / 风格化版本 / 差异说明 / 规则应用情况。"""
        topic = (topic or "").strip()
        if not topic:
            raise ValidationError("试写主题不能为空")
        reference_id = (reference_article_id or "").strip()
        if not reference_id:
            raise ValidationError("请选择一篇历史范文")
        from mediaflow.style.models import ImportedArticle
        from mediaflow.style.reference_analyzer import (
            analyze_reference_article,
            parse_reference_markdown,
        )

        async with self._factory() as session:
            ref = await session.get(ImportedArticle, reference_id)
            if ref is None:
                raise NotFoundError(f"参考范文不存在: {reference_id}")
            ref_data = {
                "id": ref.id,
                "title": ref.title,
                "author": ref.author,
                "url": ref.url,
                "content": ref.content,
                "platform": ref.platform,
                "article_type": ref.article_type,
                "source_kind": ref.source_kind,
                "analysis": ref.analysis or {},
            }
        analysis = ref_data["analysis"]
        if not (analysis.get("dimensions") and analysis.get("rule_proposals") is not None):
            structure = parse_reference_markdown(
                ref_data["content"],
                title=ref_data["title"],
                author=ref_data["author"],
                source_url=ref_data["url"],
                source_kind=ref_data["source_kind"],
            )
            analysis = analyze_reference_article(
                structure,
                article_id=ref_data["id"],
                platform=ref_data["platform"],
                article_type=ref_data["article_type"],
            )

        platform_value = (platform or "").strip().lower()
        if platform_value and platform_value not in ("auto", "generic"):
            resolved_platform = normalize_platform(platform)
        else:
            resolved_platform = normalize_platform(ref_data["platform"] or "generic")
        resolved_type = (
            normalize_article_type(article_type)
            if article_type
            else normalize_article_type(ref_data["article_type"] or "")
        )

        from mediaflow.pipeline.prompts import PromptManager

        provider, provider_name, model = await self._provider()
        context = await StyleContextBuilder(self._factory).build(
            platform=resolved_platform, article_type=resolved_type, keywords=topic
        )
        confirmed_rules = list(context.rule_snapshots)
        all_rules = await self._rules.list_rules(
            platform=resolved_platform, article_type=resolved_type, enabled=None
        )

        confirmed_fps = {
            rule_fingerprint(
                str(rule.get("rule") or ""),
                platform=resolved_platform,
                article_type=resolved_type,
            )
            for rule in confirmed_rules
        }
        applied_rules: list[dict] = []
        unapplied_rules: list[dict] = []
        context_rule_ids = set(context.rule_ids)
        for rule in all_rules:
            if rule.id in context_rule_ids:
                continue
            fp = rule_fingerprint(
                rule.rule,
                platform=rule.platform or resolved_platform,
                article_type=rule.article_type or resolved_type,
            )
            if not rule.enabled:
                reason = "规则已禁用"
            elif rule.confidence < MIN_INJECT_CONFIDENCE:
                reason = f"置信度 {rule.confidence:.2f} 低于自动注入阈值 {MIN_INJECT_CONFIDENCE:.2f}"
            else:
                reason = "超出本次风格上下文条数或长度上限"
            unapplied_rules.append({
                "rule_id": rule.id,
                "rule": rule.rule,
                "category": rule.category,
                "confidence": round(rule.confidence, 2),
                "source": "style_rule",
                "reason": reason,
                "fingerprint": fp,
            })
        for rule in confirmed_rules:
            applied_rules.append({
                "rule_id": rule.get("id"),
                "rule": rule.get("rule", ""),
                "category": rule.get("category", ""),
                "confidence": rule.get("confidence", 0),
                "source": "style_rule",
                "fingerprint": rule_fingerprint(
                    str(rule.get("rule") or ""),
                    platform=resolved_platform,
                    article_type=resolved_type,
                ),
                "matched": False,
                "evidence": "",
            })

        reference_candidates = list(analysis.get("rule_proposals") or [])
        eligible: list[dict] = []
        for candidate in reference_candidates:
            fp = candidate.get("fingerprint") or rule_fingerprint(
                str(candidate.get("rule") or ""),
                platform=resolved_platform,
                article_type=resolved_type,
            )
            if fp in confirmed_fps:
                continue  # 已有同指纹已确认规则，已计入 applied_rules
            if not candidate.get("apply_eligible", True):
                unapplied_rules.append({
                    "rule": candidate.get("rule", ""),
                    "category": candidate.get("category", ""),
                    "confidence": round(float(candidate.get("confidence", 0)), 2),
                    "source": "reference_sample",
                    "reason": "固定签名/关注引导属于作者个人模板，新主题试写不套用",
                    "fingerprint": fp,
                })
                continue
            eligible.append({**candidate, "fingerprint": fp})
        eligible.sort(
            key=lambda item: (float(item.get("strength", 0.5)), float(item.get("confidence", 0))),
            reverse=True,
        )
        applied_reference = eligible[:MAX_REFERENCE_TRIAL_RULES]
        applied_reference_fps = {item["fingerprint"] for item in applied_reference}
        for candidate in eligible:
            if candidate["fingerprint"] in applied_reference_fps:
                continue
            unapplied_rules.append({
                "rule": candidate.get("rule", ""),
                "category": candidate.get("category", ""),
                "confidence": round(float(candidate.get("confidence", 0)), 2),
                "source": "reference_sample",
                "reason": f"超过单次试写最多注入 {MAX_REFERENCE_TRIAL_RULES} 条参考规则的上限",
                "fingerprint": candidate["fingerprint"],
            })
        for candidate in applied_reference:
            applied_rules.append({
                "rule_id": None,
                "rule": candidate.get("rule", ""),
                "category": candidate.get("category", ""),
                "confidence": round(float(candidate.get("confidence", 0)), 2),
                "source": "reference_sample",
                "fingerprint": candidate["fingerprint"],
                "dimension": candidate.get("dimension", ""),
                "matched": False,
                "evidence": "",
            })

        reference_block = self._render_reference_block(
            ref_data["title"], applied_reference, analysis
        )
        combined_context = "\n\n".join(
            part for part in [context.render(), reference_block] if part
        )
        writing_context_text = await self._writing_context(
            resolved_platform, resolved_type, topic
        )
        prompts = PromptManager(self._factory)
        plain_prompt, prompt_version = await prompts.render(
            "style_test", {"topic": topic, "platform": resolved_platform, "style_context": None}
        )
        styled_prompt, _ = await prompts.render(
            "style_test",
            {
                "topic": topic,
                "platform": resolved_platform,
                "style_context": combined_context or None,
                "writing_context": writing_context_text or None,
            },
            style_rules="",
        )

        async def _generate(prompt: str) -> str:
            result = await provider.generate(
                GenerateRequest(prompt=prompt, max_tokens=800, temperature=0.7)
            )
            return (result.text or "").strip()

        plain, styled = await asyncio.gather(_generate(plain_prompt), _generate(styled_prompt))
        rule_hits = match_rules(styled, applied_rules) if applied_rules else []
        hits_by_rule = {hit.get("rule"): hit for hit in rule_hits}
        for rule in applied_rules:
            hit = hits_by_rule.get(rule["rule"]) or {}
            rule["matched"] = bool(hit.get("hit"))
            rule["evidence"] = str(hit.get("evidence") or "")
        comparison = compare_versions(plain, styled, rule_hits, applied_rules)
        hit_count = len([hit for hit in rule_hits if hit.get("hit")])
        diff_summary = [
            f"原始版本（A）不注入任何风格；风格化版本（B）参考历史范文《{ref_data['title']}》"
            f"的写作画像与 {len(applied_rules)} 条规则生成。",
            *comparison.get("highlights", []),
            f"规则命中：{hit_count}/{len(applied_rules)} 条；未应用规则 "
            f"{len(unapplied_rules)} 条（原因见 unapplied_rules）。",
        ]
        diff_explanation = {
            "summary": diff_summary,
            "applied_count": len(applied_rules),
            "unapplied_count": len(unapplied_rules),
            "rule_hits": rule_hits,
        }
        comparison.update({
            "mode": "reference",
            "reference_article_id": ref_data["id"],
            "reference_title": ref_data["title"],
            "applied_rules": applied_rules,
            "unapplied_rules": unapplied_rules,
            "diff_explanation": diff_explanation,
            "style_context_text": combined_context,
        })
        style_context_snapshot = {
            **context.to_dict(),
            "reference": {
                "article_id": ref_data["id"],
                "title": ref_data["title"],
                "platform": ref_data["platform"],
                "article_type": ref_data["article_type"],
                "profile": analysis.get("profile"),
                "representative_samples": analysis.get("representative_samples"),
                "applied_rules": applied_rules,
                "unapplied_rules": unapplied_rules,
            },
            "style_context_text": combined_context,
        }
        async with self._factory() as session:
            row = StyleABTest(
                topic=topic[:255],
                platform=resolved_platform,
                article_type=resolved_type,
                plain_text=plain,
                styled_text=styled,
                comparison=comparison,
                style_context=style_context_snapshot,
                rule_snapshots=applied_rules,
                model=model,
                provider_name=provider_name,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            session.expunge(row)

        result = self._serialize(row)
        result.update({
            "plain": row.plain_text,
            "styled": row.styled_text,
            "prompt_version": prompt_version,
            "warning": "" if applied_rules else "参考范文未提取到可注入的规则，B 版本仅包含通用风格基线",
            "disclaimer": DISCLAIMER,
        })
        return result

    async def _writing_context(self, platform: str, article_type: str, topic: str) -> str:
        try:
            from mediaflow.branding.service import load_effective_brand
            from mediaflow.branding.writing_context import build_writing_context
            from mediaflow.services.settings_service import SettingsService

            article_type = normalize_article_type(article_type)
            effective_brand = await load_effective_brand(
                SettingsService(self._factory), platform=platform, article_type=article_type
            )
            return build_writing_context(
                effective_brand, mode="creative", platform=platform, article_type=article_type
            ).render(article_title=topic, article_category=article_type)
        except Exception:  # noqa: BLE001 作者上下文缺失不影响试写主体
            return ""

    @staticmethod
    def _render_reference_block(title: str, applied_reference: list[dict], analysis: dict) -> str:
        lines = [f"【参考范文风格画像（来自历史范文《{title}》，只模仿写法，禁止照抄内容与事实）】"]
        for candidate in applied_reference:
            lines.append(f"- [{candidate.get('category', '')}] {candidate.get('rule', '')}")
        samples = analysis.get("representative_samples") or {}
        for key, label in (
            ("opening", "开头示例"),
            ("opinion", "观点表达示例"),
            ("ending", "结尾示例"),
        ):
            items = samples.get(key) or []
            if not items:
                continue
            snippet = re.sub(r"\s+", " ", str(items[0].get("text") or "")).strip()[:160]
            if snippet:
                lines.append(f"- {label}：{snippet}")
        return "\n".join(lines)

    async def pick(self, test_id: str, choice: str) -> dict:
        chosen = (choice or "").strip().upper()
        if chosen not in ("A", "B"):
            raise ValidationError("choice 只能是 A 或 B")
        async with self._factory() as session:
            row = await session.get(StyleABTest, test_id)
            if row is None:
                raise NotFoundError(f"A/B 试写记录不存在: {test_id}")
            if row.chosen and row.chosen != chosen:
                raise InvalidStateError(f"该 A/B 试写已选择版本 {row.chosen}，不能重复更改")
            already_chosen = bool(row.chosen)
            row.chosen = chosen
            row.chosen_at = utcnow()
            comparison = dict(row.comparison or {})
            topic = row.topic
            rule_hits = list(comparison.get("rule_hits") or [])
            await session.commit()

        updated_rules: list[dict] = []
        if not already_chosen:
            example = {
                "source": "ab_test",
                "test_id": test_id,
                "topic": topic,
                "note": (
                    "A/B 试写选择 B（注入个人风格）版本"
                    if chosen == "B"
                    else "A/B 试写选择 A（未注入风格）版本"
                ),
            }
            for hit in rule_hits:
                if not hit.get("hit") or not hit.get("rule_id"):
                    continue
                try:
                    if chosen == "B":
                        rule = await self._rules.record_support(hit["rule_id"], example=example)
                    else:
                        rule = await self._rules.record_contradiction(
                            hit["rule_id"], example=example, penalty=0.05
                        )
                    updated_rules.append(self._rules._serialize(rule))  # noqa: SLF001
                except NotFoundError:
                    continue
        test = await self.get(test_id)
        return {"test": test, "updated_rules": updated_rules}

    async def get(self, test_id: str) -> dict:
        async with self._factory() as session:
            row = await session.get(StyleABTest, test_id)
            if row is None:
                raise NotFoundError(f"A/B 试写记录不存在: {test_id}")
            return self._serialize(row)

    async def history(self, limit: int = 20) -> list[dict]:
        async with self._factory() as session:
            rows = (await session.execute(
                select(StyleABTest).order_by(StyleABTest.created_at.desc()).limit(limit)
            )).scalars().all()
            return [self._serialize(row) for row in rows]

    @staticmethod
    def _serialize(row: StyleABTest) -> dict:
        return {
            "id": row.id,
            "test_id": row.id,
            "topic": row.topic,
            "platform": row.platform,
            "article_type": normalize_article_type(row.article_type or ""),
            "plain": row.plain_text,
            "styled": row.styled_text,
            "comparison": row.comparison,
            "rule_hits": (row.comparison or {}).get("rule_hits") or [],
            "style_context": row.style_context,
            "rules_injected": row.rule_snapshots,
            "model": row.model,
            "provider": row.provider_name,
            "chosen": row.chosen,
            "chosen_at": row.chosen_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.chosen_at else None,
            "created_at": row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.created_at else None,
            "disclaimer": DISCLAIMER,
            "mode": (row.comparison or {}).get("mode") or "ab",
            "reference_article_id": (row.comparison or {}).get("reference_article_id"),
            "reference_title": (row.comparison or {}).get("reference_title", ""),
            "applied_rules": (row.comparison or {}).get("applied_rules") or [],
            "unapplied_rules": (row.comparison or {}).get("unapplied_rules") or [],
            "diff_explanation": (row.comparison or {}).get("diff_explanation") or {},
        }


__all__ = [
    "ABTestService",
    "DISCLAIMER",
    "analyze_text_style",
    "compare_versions",
    "match_rules",
]
