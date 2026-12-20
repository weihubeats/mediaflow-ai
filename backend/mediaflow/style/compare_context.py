"""三模式对比上下文构建（Prompt 05 第二节）。

- A 基础生成：不注入作者品牌 / 历史终稿 / 风格规则，仅素材与事实清单；
- B 作者品牌生成：注入作者身份、固定开头/结尾/签名与表达偏好，不注入历史语料与风格规则；
- C 完整个人风格生成：作者品牌 + 高置信度风格规则 + 同平台同类型终稿片段 + 结构化视觉习惯；
- faithful 模式守卫：B/C 只保留表达偏好（及 LANGUAGE 类规则），不注入身份/品牌/
  固定开头结尾签名/历史语料/视觉习惯，避免个人风格改写技术含义。
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select

from mediaflow.branding.service import load_effective_brand
from mediaflow.branding.writing_context import build_writing_context
from mediaflow.pipeline.article_types import (
    article_type_choices,
    article_type_query_values,
    normalize_article_type,
)
from mediaflow.style.common import normalize_platform, platform_filter_values
from mediaflow.style.context_builder import StyleContextBuilder

VARIANT_LABELS: dict[str, str] = {
    "A": "基础生成",
    "B": "作者品牌生成",
    "C": "完整个人风格生成",
}

VARIANT_DESCRIPTIONS: dict[str, str] = {
    "A": "不注入作者品牌、历史终稿与个人风格规则；只依据素材与事实清单生成。",
    "B": "注入作者身份、固定开头/结尾/签名与表达偏好；不注入历史终稿与风格规则。",
    "C": "注入作者品牌、高置信度风格规则、同平台同类型历史终稿片段与结构化视觉习惯；保留事实证据与素材约束。",
}

MODE_LABELS: dict[str, str] = {
    "creative": "创意创作",
    "technical": "技术解析",
    "summary": "摘要解读",
    "faithful": "忠实改写",
}

PLATFORM_LABELS: dict[str, str] = {
    "generic": "通用",
    "wechat": "公众号",
    "x": "X / Twitter",
    "blog": "博客",
    "wordpress": "WordPress",
}

# 由文章类型注册表派生（不再维护独立类型标签表）；保留空 key 表示未指定
ARTICLE_TYPE_LABELS: dict[str, str] = {
    "": "未指定（通用）",
    **{key: label for key, label in article_type_choices()},
}

# faithful 模式只允许注入语言表达类规则（不改结构/标题/内容/视觉/平台策略）
FAITHFUL_RULE_CATEGORIES: tuple[str, ...] = ("LANGUAGE",)

_BRAND_HABIT_FIELDS: tuple[tuple[str, str], ...] = (
    ("visual_habits", "视觉排版习惯"),
    ("heading_style", "小标题风格"),
    ("emphasis_style", "强调方式"),
    ("paragraph_length", "段落长度"),
)


def extract_material_facts(material: str, *, limit: int = 8) -> list[str]:
    """从素材确定性提取事实清单（只摘录含数值或关键陈述的原句，不推断不编造）。"""
    text = material or ""
    text = re.sub(r"```[\s\S]*?```", " ", text)
    parts = [
        part.strip(" \t-*+>#\n")
        for part in re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
    ]
    picked: list[str] = []
    seen: set[str] = set()

    def _add(sentence: str) -> None:
        normalized = re.sub(r"\s+", " ", sentence).strip()
        if len(normalized) < 8 or normalized in seen:
            return
        seen.add(normalized)
        picked.append(normalized[:160])

    for sentence in parts:
        if re.search(r"\d", sentence):
            _add(sentence)
        if len(picked) >= limit:
            return picked
    for sentence in parts:
        if len(sentence) >= 14 and not sentence.startswith("```"):
            _add(sentence)
        if len(picked) >= limit:
            break
    return picked


def _visual_stats(content: str) -> dict[str, float]:
    """单篇终稿的视觉结构统计（确定性，用于聚合结构化视觉习惯）。"""
    raw = content or ""
    body = re.sub(r"```[\s\S]*?```", "", raw)
    chars = len(re.sub(r"\s+", "", raw)) or 1
    lines = raw.splitlines()
    headings = [line.strip() for line in lines if re.match(r"^#{2,6}\s+", line.strip())]
    question_headings = [h for h in headings if "？" in h or "?" in h]
    list_items = len([line for line in lines if re.match(r"^\s*(?:[-*+]|\d+[.)、])\s+", line)])
    code_blocks = len(re.findall(r"```", raw)) // 2
    bold = len(re.findall(r"\*\*[^*\n]+\*\*", body))
    quotes = len([line for line in lines if line.strip().startswith(">")])
    paragraphs = [
        p.strip()
        for p in re.split(r"\n\s*\n", body)
        if p.strip() and not p.strip().startswith("#")
    ]
    avg_para = (
        sum(len(re.sub(r"\s+", "", p)) for p in paragraphs) / len(paragraphs)
        if paragraphs
        else 0.0
    )
    per_k = 1000.0 / chars
    return {
        "headings_per_k": round(len(headings) * per_k, 2),
        "question_heading_ratio": round(
            len(question_headings) / len(headings), 2
        ) if headings else 0.0,
        "list_items_per_k": round(list_items * per_k, 2),
        "code_blocks_per_k": round(code_blocks * per_k, 2),
        "bold_per_k": round(bold * per_k, 2),
        "quotes_per_k": round(quotes * per_k, 2),
        "avg_paragraph_len": round(avg_para, 1),
    }


async def collect_visual_habits(
    session_factory,
    *,
    platform: str,
    article_type: str,
    brand: dict[str, Any] | None = None,
    max_drafts: int = 50,
) -> dict[str, Any]:
    """聚合「作者配置的视觉习惯 + 同平台同文章类型终稿的视觉统计」。"""
    configured: dict[str, str] = {}
    for field, _label in _BRAND_HABIT_FIELDS:
        value = str((brand or {}).get(field) or "").strip()
        if value:
            configured[field] = value
    normalized = normalize_platform(platform)
    allowed_platforms = platform_filter_values(normalized)
    # 终稿历史库中 platform 为具体平台或 generic（通用终稿全平台共享）
    from mediaflow.style.models import FinalDraft

    async with session_factory() as session:
        stmt = select(FinalDraft).order_by(FinalDraft.confirmed_at.desc()).limit(max_drafts)
        conditions = []
        if normalized == "generic":
            conditions.append(FinalDraft.platform.in_(("", "generic")))
        else:
            conditions.append(FinalDraft.platform.in_(allowed_platforms))
        if article_type:
            conditions.append(
                FinalDraft.article_type.in_(("", *article_type_query_values(article_type)))
            )
        if conditions:
            stmt = stmt.where(*conditions)
        rows = (await session.execute(stmt)).scalars().all()

    stats_list = [_visual_stats(row.content or "") for row in rows if (row.content or "").strip()]
    aggregated: dict[str, float] = {}
    if stats_list:
        keys = list(stats_list[0].keys())
        for key in keys:
            aggregated[key] = round(
                sum(float(item.get(key, 0)) for item in stats_list) / len(stats_list), 2
            )
    return {
        "configured": configured,
        "draft_count": len(stats_list),
        "stats": aggregated,
        "scope": {"platform": normalized, "article_type": article_type or ""},
    }


def render_visual_habits(visual: dict[str, Any] | None) -> str:
    """把结构化视觉习惯渲染为 Prompt 文本块（无内容返回空字符串）。"""
    visual = visual or {}
    lines: list[str] = []
    for field, label in _BRAND_HABIT_FIELDS:
        value = str((visual.get("configured") or {}).get(field) or "").strip()
        if value:
            lines.append(f"- {label}：{value}")
    stats = visual.get("stats") or {}
    count = int(visual.get("draft_count") or 0)
    if count > 0 and stats:
        lines.append(
            f"- 同平台同类型终稿统计（{count} 篇）："
            f"每千字小标题 {stats.get('headings_per_k', 0)} 个，"
            f"问句小标题占比 {stats.get('question_heading_ratio', 0)}，"
            f"列表项 {stats.get('list_items_per_k', 0)}/千字，"
            f"代码块 {stats.get('code_blocks_per_k', 0)}/千字，"
            f"加粗 {stats.get('bold_per_k', 0)}/千字，"
            f"引用块 {stats.get('quotes_per_k', 0)}/千字，"
            f"平均段长 {stats.get('avg_paragraph_len', 0)} 字"
        )
    return "\n".join(lines)


async def build_compare_contexts(
    session_factory,
    settings_service,
    *,
    platform: str = "generic",
    article_type: str = "",
    mode: str = "creative",
    article_id: str | None = None,
    material_title: str = "",
    keywords: str = "",
) -> dict[str, Any]:
    """构建 A/B/C 三种模式的注入上下文与快照（不调用模型）。"""
    normalized_platform = normalize_platform(platform)
    article_type = normalize_article_type(article_type)
    faithful = mode == "faithful"

    effective_brand = await load_effective_brand(
        settings_service,
        platform=normalized_platform,
        article_type=article_type or None,
        article_id=article_id or None,
    )
    writing_ctx = build_writing_context(
        effective_brand,
        mode=mode,
        platform=normalized_platform,
        article_type=article_type or "",
    )
    writing_text = writing_ctx.render(
        article_title=material_title or keywords or "",
        article_category=article_type or "",
        section_index=1,
        section_total=1,
    ).strip()

    # 风格规则 + 历史终稿片段：仅 C 使用；faithful 只保留 LANGUAGE 规则且不注入语料
    builder = StyleContextBuilder(session_factory)
    if faithful:
        style_ctx = await builder.build(
            platform=normalized_platform,
            article_type=article_type or "",
            keywords="",
            categories=FAITHFUL_RULE_CATEGORIES,
            include_corpus=False,
        )
    else:
        style_ctx = await builder.build(
            platform=normalized_platform,
            article_type=article_type or "",
            keywords=keywords or material_title or "",
            include_corpus=True,
        )
    style_text = style_ctx.render().strip()

    visual = await collect_visual_habits(
        session_factory,
        platform=normalized_platform,
        article_type=article_type or "",
        brand=effective_brand,
    )
    visual_text = "" if faithful else render_visual_habits(visual)

    # faithful 模式只注入表达偏好（tone/technical_depth/opinion_style），不算注入作者品牌
    brand_injected = bool(writing_text) and not faithful
    rules_injected = bool(style_ctx.rules_text)
    corpus_injected = bool(style_ctx.excerpt_count and style_ctx.examples)
    visual_injected = bool(visual_text)

    injections = {
        "A": {
            "brand": False,
            "rules": False,
            "corpus": False,
            "visual_habits": False,
            "facts": True,
            "faithful_guarded": faithful,
        },
        "B": {
            "brand": brand_injected,
            "rules": False,
            "corpus": False,
            "visual_habits": False,
            "facts": True,
            "faithful_guarded": faithful,
        },
        "C": {
            "brand": brand_injected,
            "rules": rules_injected,
            "corpus": corpus_injected,
            "visual_habits": visual_injected,
            "facts": True,
            "faithful_guarded": faithful,
        },
    }

    warnings: list[str] = []
    if not writing_text:
        warnings.append("未配置作者品牌（身份/表达偏好/开头结尾签名）：B 模式与 A 模式可能没有差异")
        if faithful:
            warnings.append("faithful 模式下仅允许注入表达偏好（tone/technical_depth/opinion_style）")
    if faithful:
        warnings.append(
            "faithful 模式守卫已生效：B/C 不注入作者身份、固定开头/结尾/签名、历史终稿与结构性规则，"
            "C 仅可注入 LANGUAGE 类表达规则"
        )
    if faithful:
        # faithful 按设计不注入终稿/视觉/结构规则，不能再按「C 缺少终稿片段」告警
        if not rules_injected:
            warnings.append(
                "faithful 模式下 C 未注入达到阈值（置信度 ≥ 0.6）的 LANGUAGE 类风格规则，"
                "当前仅含表达偏好与素材约束"
            )
    elif not rules_injected and not corpus_injected and not visual_injected:
        warnings.append("没有达到注入阈值的风格规则/终稿片段/视觉习惯，C 模式缺少风格注入")
    elif not rules_injected:
        warnings.append("没有达到注入阈值（置信度 ≥ 0.6）的个人风格规则，C 仅含终稿片段/视觉习惯")
    elif not corpus_injected:
        warnings.append("同平台同文章类型暂无历史终稿片段，C 仅含规则与视觉习惯")

    brand_segments = (
        {"opening": "", "ending": "", "signature": "", "author_name": "", "author_signature": ""}
        if faithful
        else render_brand_segments(
            effective_brand,
            article_title=material_title or keywords or "",
            article_category=article_type or "",
        )
    )

    return {
        "platform": normalized_platform,
        "article_type": article_type or "",
        "mode": mode,
        "faithful_guarded": faithful,
        "effective_brand": effective_brand,
        "brand_segments": brand_segments,
        "writing_context": writing_ctx.to_dict(),
        "writing_context_text": writing_text,
        "style_context": style_ctx.to_dict(),
        "style_context_text": style_text,
        "style_rule_snapshots": list(style_ctx.rule_snapshots),
        "style_rule_ids": list(style_ctx.rule_ids),
        "corpus_sources": list(style_ctx.sources),
        "corpus_samples": list(style_ctx.corpus_samples),
        "visual_habits": visual,
        "visual_habits_text": visual_text,
        "injections": injections,
        "warnings": warnings,
    }


def variant_style_context_text(contexts: dict[str, Any], variant: str) -> str:
    """按版本取需要注入模板的上下文文本（A 永远为空）。"""
    if variant == "A":
        return ""
    if variant == "B":
        return str(contexts.get("writing_context_text") or "")
    return str(contexts.get("writing_context_text") or "")


def variant_extra_style_text(contexts: dict[str, Any], variant: str) -> str:
    """C 额外注入的风格规则/作者示例文本（B/A 为空）。"""
    if variant != "C":
        return ""
    return str(contexts.get("style_context_text") or "")


def variant_visual_text(contexts: dict[str, Any], variant: str) -> str:
    if variant != "C":
        return ""
    return str(contexts.get("visual_habits_text") or "")


def render_brand_segments(
    brand: dict[str, Any] | None,
    *,
    article_title: str = "",
    article_category: str = "",
) -> dict[str, str]:
    """按作者品牌配置渲染固定开头/结尾/签名（确定性，用于生成注入与命中检测）。"""
    from datetime import date

    from mediaflow.branding.template import TemplateVariableError, render_template, validate_template

    brand = brand or {}

    def _clean(value: Any) -> str:
        return "" if value is None else str(value).strip()

    values = {
        "author_name": _clean(brand.get("author_name")),
        "author_bio": _clean(brand.get("author_bio")),
        "author_signature": _clean(brand.get("author_signature")),
        "article_title": article_title,
        "article_category": article_category,
        "current_date": date.today().isoformat(),
    }

    def _render(template: Any) -> str:
        text = _clean(template)
        if not text or validate_template(text):
            return ""
        try:
            return render_template(text, values, today=date.today()).strip()
        except TemplateVariableError:
            return ""

    opening = (
        _render(brand.get("opening_template"))
        if brand.get("opening_enabled") and brand.get("auto_apply_opening")
        else ""
    )
    ending = (
        _render(brand.get("ending_template"))
        if brand.get("ending_enabled") and brand.get("auto_apply_ending")
        else ""
    )
    signature = _render(brand.get("signature_template")) if brand.get("signature_enabled") else ""
    return {
        "opening": opening,
        "ending": ending,
        "signature": signature,
        "author_name": _clean(brand.get("author_name")),
        "author_signature": _clean(brand.get("author_signature")),
    }
