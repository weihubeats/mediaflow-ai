"""分层写作风格配置：全局作者 / 平台 / 文章类型 / 用户规则 / 范文学习。

设计目标：
- 建立独立于 Prompt 模板的分层风格配置，默认值可运行，用户无需填写 instruction；
- 平台、文章类型、组合场景、用户显式规则、范文学习规则有明确优先级；
- 只改变表达层，不降低技术深度、证据标准与事实边界；
- 不强制导入三篇范文：内置组合默认风格与显式规则都可以独立生效；
- 所有配置可查看、可修改、可追溯来源。

本模块是确定性配置层：不调用模型、不读写数据库、不依赖 pipeline 运行上下文。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from mediaflow.pipeline.article_types import (
    DEEP_ANALYSIS,
    HOT_TAKE,
    OPINION_COMMENTARY,
    PRODUCT_COMPARISON,
    PRODUCT_EXPERIENCE,
    PROJECT_RECOMMENDATION,
    STYLE_FIELDS,
    TECHNICAL_EXPLAINER,
    TUTORIAL,
    normalize_article_type,
    normalize_style_value,
    resolve_article_type,
)
from mediaflow.pipeline.platform_style import normalize_platform

SETTING_STYLE_CONFIG = "style_config"

LAYER_GLOBAL = "global_author"
LAYER_PLATFORM = "platform"
LAYER_ARTICLE_TYPE = "article_type"
LAYER_COMBINATION = "combination"
LAYER_USER_RULES = "user_rules"
LAYER_LEARNED = "learned_reference"

# 从高到低。article_override 由 branding.style_inheritance 单独处理，优先级最高。
LAYER_PRECEDENCE: tuple[str, ...] = (
    "article_override",
    LAYER_USER_RULES,
    LAYER_GLOBAL,
    LAYER_COMBINATION,
    LAYER_ARTICLE_TYPE,
    LAYER_PLATFORM,
    LAYER_LEARNED,
)

GUIDANCE_FIELDS: tuple[str, ...] = (
    "title",
    "opening",
    "tone",
    "subheading",
    "paragraph",
    "content_order",
    "onboarding",
    "ending",
    "citation",
)

GUIDANCE_LABELS: dict[str, str] = {
    "title": "标题",
    "opening": "开头",
    "tone": "语气",
    "subheading": "小标题",
    "paragraph": "段落",
    "content_order": "内容顺序",
    "onboarding": "上手步骤",
    "ending": "结尾",
    "citation": "引用与来源",
}

LAYER_LABELS: dict[str, str] = {
    LAYER_GLOBAL: "全局作者风格",
    LAYER_PLATFORM: "平台风格",
    LAYER_ARTICLE_TYPE: "文章类型风格",
    LAYER_COMBINATION: "平台×类型组合风格",
    LAYER_USER_RULES: "用户手动规则",
    LAYER_LEARNED: "范文学习风格",
}

_TEXT_FIELDS: tuple[str, ...] = (
    "author_identity",
    "salutation",
    "tone",
    "title_preference",
    "opening_habit",
    "body_organization",
    "ending_habit",
    "heading_style",
    "paragraph_length",
    "emphasis_style",
    "title",
    "opening",
    "subheading",
    "paragraph",
    "content_order",
    "onboarding",
    "ending",
    "citation",
)

_LIST_FIELDS: tuple[str, ...] = (
    "common_expressions",
    "opinion_habits",
    "forbidden_expressions",
    "rules",
)

MAX_TEXT_CHARS = 600
MAX_LIST_ITEMS = 30
MAX_LIST_ITEM_CHARS = 500


def _blank_guidance() -> dict[str, str]:
    return {field: "" for field in GUIDANCE_FIELDS}


def _default_article_type(
    *,
    title: str,
    content_order: str,
    ending: str,
    onboarding: str = "",
    style_fields: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "title": title,
        "content_order": content_order,
        "onboarding": onboarding,
        "ending": ending,
        "style_fields": dict(style_fields or {}),
    }


DEFAULT_STYLE_CONFIG: dict[str, Any] = {
    "version": 1,
    "enabled": True,
    "global": {
        "author_identity": "",
        "salutation": "",
        "tone": "",
        "common_expressions": [],
        "opinion_habits": [],
        "title_preference": "",
        "opening_habit": "",
        "body_organization": "",
        "ending_habit": "",
        "heading_style": "",
        "paragraph_length": "",
        "emphasis_style": "",
        "forbidden_expressions": [],
        "style_fields": {},
    },
    "platforms": {
        "wechat": {
            "tone": "自然、有观点，有一点情绪但不夸张；用「你」拉近距离，不写成论文或代码审计报告",
            "opening": "真实痛点或读者熟悉的使用场景，前 3 段说明读者为什么要看下去",
            "subheading": "短句、口号式小标题，可配少量 Emoji；避免「实现分析/源码分析/调用链」式审计标题",
            "paragraph": "尽量短，每段 1-3 句；避免连续大段技术说明",
            "ending": "给出明确观点与下一步建议：谁适合、谁先等等、下一步验证什么",
            "citation": "来源清晰，但正文不得出现内部证据编号、README 行号或源码路径堆砌；来源限定用一句话自然表达",
        },
        "twitter": {
            "tone": "直接、短句、一条只讲一个点",
            "paragraph": "短句为主，必要时拆成推文串",
            "ending": "结尾给一个明确判断或可转发的一句话",
        },
        "wordpress": {
            "tone": "清晰、面向博客读者，术语首次出现可简短解释",
            "paragraph": "中等段落，保留清晰的小标题层级",
            "ending": "给出结论或下一步",
        },
        "generic": {},
    },
    "article_types": {
        PROJECT_RECOMMENDATION: _default_article_type(
            title="标题优先数字冲击、反差与明确判断，标题短，不用宏大背景",
            content_order="先讲读者为什么需要，再讲项目是什么、有什么价值，最后给适用边界与推荐判断",
            onboarding="尽可能提供明确的安装和使用步骤；只使用素材中已经出现的命令与配置，不编造",
            ending="明确说明项目是否值得尝试、谁适合、谁应该先等等",
            style_fields={
                "colloquial_level": "high",
                "paragraph_length_preference": "short",
                "emoji_level": "low",
                "heading_style": "mixed",
                "metaphor_tendency": "medium",
                "rhetorical_question_tendency": "medium",
                "opinion_strength": "moderate",
                "technical_simplification": "accessible",
                "title_style_preference": "concrete",
            },
        ),
        TUTORIAL: _default_article_type(
            title="标题突出读者能完成什么结果",
            content_order="目标 → 前置条件 → 分步操作 → 验证方式 → 常见坑",
            onboarding="给出可复现的命令、配置与验证方式，关键参数就近解释",
            ending="回顾完成结果与验证方式，给出常见坑与下一步",
            style_fields={
                "colloquial_level": "medium",
                "paragraph_length_preference": "medium",
                "emoji_level": "low",
                "heading_style": "numbered",
                "metaphor_tendency": "low",
                "rhetorical_question_tendency": "low",
                "opinion_strength": "light",
                "technical_simplification": "accessible",
                "title_style_preference": "benefit",
            },
        ),
        DEEP_ANALYSIS: _default_article_type(
            title="标题突出机制、原因、代价或证据差异",
            content_order="问题与设计选择 → 关键实现证据 → 性能/测试可信度 → 边界与判断",
            onboarding="不强制安装步骤；必要时只说明理解实现所需的最小背景",
            ending="收束到源码证据支持的判断、适用边界与仍待验证的假设",
            style_fields={
                "colloquial_level": "medium",
                "paragraph_length_preference": "medium",
                "emoji_level": "low",
                "heading_style": "statement",
                "metaphor_tendency": "medium",
                "rhetorical_question_tendency": "medium",
                "opinion_strength": "moderate",
                "technical_simplification": "technical",
                "title_style_preference": "analytical",
            },
        ),
        HOT_TAKE: _default_article_type(
            title="标题突出反常识或与读者直觉相反的判断",
            content_order="现象 → 为什么大家会误判 → 证据 → 对读者的实际影响",
            ending="给出带边界的判断，不空泛升华",
            style_fields={
                "colloquial_level": "high",
                "paragraph_length_preference": "short",
                "emoji_level": "low",
                "heading_style": "mixed",
                "metaphor_tendency": "medium",
                "rhetorical_question_tendency": "high",
                "opinion_strength": "strong",
                "technical_simplification": "balanced",
                "title_style_preference": "hook",
            },
        ),
        OPINION_COMMENTARY: _default_article_type(
            title="标题直接给出有边界的立场",
            content_order="问题 → 作者判断 → 支撑事实 → 反方边界 → 行动建议",
            ending="明确作者立场，写清依据与适用边界",
            style_fields={
                "colloquial_level": "high",
                "paragraph_length_preference": "short",
                "emoji_level": "low",
                "heading_style": "statement",
                "metaphor_tendency": "medium",
                "rhetorical_question_tendency": "medium",
                "opinion_strength": "strong",
                "technical_simplification": "balanced",
                "title_style_preference": "judgment",
            },
        ),
        PRODUCT_EXPERIENCE: _default_article_type(
            title="标题突出真实体验与明确结论",
            content_order="使用场景 → 体验过程 → 优缺点 → 适合人群 → 结论",
            onboarding="给出上手过程与关键配置，明确哪些是亲测、哪些是项目自述",
            ending="说明是否推荐及适合谁",
            style_fields={
                "colloquial_level": "high",
                "paragraph_length_preference": "short",
                "emoji_level": "medium",
                "heading_style": "mixed",
                "metaphor_tendency": "medium",
                "rhetorical_question_tendency": "medium",
                "opinion_strength": "moderate",
                "technical_simplification": "accessible",
                "title_style_preference": "scene",
            },
        ),
        TECHNICAL_EXPLAINER: _default_article_type(
            title="标题点出要解释的概念或原理",
            content_order="概念 → 机制 → 例子 → 边界 → 下一步",
            ending="解释清楚机制与适用边界，不强行推荐",
            style_fields={
                "colloquial_level": "medium",
                "paragraph_length_preference": "medium",
                "emoji_level": "low",
                "heading_style": "statement",
                "metaphor_tendency": "medium",
                "rhetorical_question_tendency": "low",
                "opinion_strength": "light",
                "technical_simplification": "balanced",
                "title_style_preference": "concept",
            },
        ),
        PRODUCT_COMPARISON: _default_article_type(
            title="标题明确对比对象与选择维度",
            content_order="选择场景 → 对比维度 → 证据 → 取舍 → 结论",
            ending="给出按场景选择的明确建议",
            style_fields={
                "colloquial_level": "medium",
                "paragraph_length_preference": "medium",
                "emoji_level": "low",
                "heading_style": "mixed",
                "metaphor_tendency": "low",
                "rhetorical_question_tendency": "medium",
                "opinion_strength": "moderate",
                "technical_simplification": "balanced",
                "title_style_preference": "comparison",
            },
        ),
    },
    "combinations": {
        f"wechat|{PROJECT_RECOMMENDATION}": {
            "title": "短标题，数字冲击、反差、明确判断；不写宏大背景，不用「深度分析/源码解析」式标题",
            "opening": "从真实痛点或读者熟悉场景切入，前 3 段说明为什么值得继续读",
            "tone": "自然、有观点、有一定情绪但不夸张；多用「你/其实/说白了」，不写论文腔",
            "subheading": "短句、口号式小标题，可配置少量 Emoji；每节只承担一个读者价值点",
            "paragraph": "尽量短，每段 1-3 句；关键判断独立成段，避免连续大段技术说明",
            "content_order": "读者为什么需要 → 项目是什么 → 核心价值与证据 → 上手步骤 → 适用边界与推荐判断",
            "onboarding": "若素材含安装命令与入口，给出明确的安装和使用步骤；缺失时说明需查阅项目文档，不编造",
            "ending": "给出明确观点：谁值得试、谁先等等、下一步验证什么；不写空泛展望",
            "citation": "来源清晰但阅读体验优先：正文不写 fact-x、README 行号、源码路径清单；必要限定用一句自然表达",
            "emoji": {"level": "medium", "max": 6},
            "style_fields": {
                "colloquial_level": "high",
                "paragraph_length_preference": "short",
                "emoji_level": "medium",
                "heading_style": "mixed",
                "metaphor_tendency": "medium",
                "rhetorical_question_tendency": "medium",
                "opinion_strength": "moderate",
                "technical_simplification": "accessible",
                "title_style_preference": "judgment",
            },
        },
        f"wechat|{DEEP_ANALYSIS}": {
            "citation": "保留源码路径、函数/调用链与测量条件；平台可读性优化不得删减证据链",
            "paragraph": "拆分长段与长句，但不删除源码证据与测量口径",
        },
    },
    "user_rules": {
        "enabled": True,
        "rules": [],
    },
    "learned": {
        "enabled": True,
        "min_confidence": 0.6,
        "max_rules": 12,
        "require_multi_article": True,
        "auto_apply_single_article": False,
        "long_term_min_occurrences": 2,
    },
}


def default_style_config() -> dict[str, Any]:
    return deepcopy(DEFAULT_STYLE_CONFIG)


def merge_style_config(base: dict | None, patch: dict | None) -> dict[str, Any]:
    """部分更新：未出现的层级/字段沿用 base，避免 PUT 局部配置时清空其他层。"""
    result = clean_style_config(base)

    def _merge_mapping(target: dict[str, Any], incoming: Any) -> None:
        if not isinstance(incoming, dict):
            return
        for field in _TEXT_FIELDS:
            if field in incoming:
                target[field] = _clean_text(incoming.get(field))
        for field in _LIST_FIELDS:
            if field in incoming:
                target[field] = _clean_list(incoming.get(field))
        if "style_fields" in incoming and isinstance(incoming.get("style_fields"), dict):
            fields = dict(target.get("style_fields") or {})
            for key, value in incoming["style_fields"].items():
                normalized = normalize_style_value(str(key), value) if key in STYLE_FIELDS else ""
                if normalized:
                    fields[key] = normalized
            target["style_fields"] = fields
        if "emoji" in incoming:
            emoji = dict(target.get("emoji") or {"level": "", "max": 0})
            incoming_emoji = incoming.get("emoji")
            if isinstance(incoming_emoji, dict):
                if "level" in incoming_emoji:
                    emoji["level"] = normalize_style_value("emoji_level", incoming_emoji.get("level"))
                if "max" in incoming_emoji:
                    try:
                        emoji["max"] = max(0, min(100, int(incoming_emoji.get("max") or 0)))
                    except (TypeError, ValueError):
                        pass
            else:
                level = normalize_style_value("emoji_level", incoming_emoji)
                if level:
                    emoji["level"] = level
            target["emoji"] = emoji

    if not isinstance(patch, dict):
        return result
    if "enabled" in patch:
        result["enabled"] = bool(patch.get("enabled"))
    if "version" in patch:
        try:
            result["version"] = max(1, min(999, int(patch.get("version"))))
        except (TypeError, ValueError):
            pass
    if "global" in patch:
        _merge_mapping(result["global"], patch.get("global"))
    for bucket in ("platforms", "article_types", "combinations"):
        incoming_bucket = patch.get(bucket)
        if not isinstance(incoming_bucket, dict):
            continue
        target_bucket = result[bucket]
        for key, patch_value in incoming_bucket.items():
            name = str(key or "").strip()
            if not name or not isinstance(patch_value, dict):
                continue
            if bucket == "article_types" and name not in target_bucket:
                continue
            target = target_bucket.setdefault(name, {field: "" for field in _TEXT_FIELDS})
            target.setdefault("style_fields", {})
            target.setdefault("emoji", {"level": "", "max": 0})
            _merge_mapping(target, patch_value)
    if "user_rules" in patch and isinstance(patch.get("user_rules"), dict):
        incoming = patch["user_rules"]
        if "enabled" in incoming:
            result["user_rules"]["enabled"] = bool(incoming.get("enabled"))
        if "rules" in incoming:
            result["user_rules"]["rules"] = _clean_list(incoming.get("rules"))
    if "learned" in patch and isinstance(patch.get("learned"), dict):
        incoming = patch["learned"]
        for key in ("enabled", "require_multi_article", "auto_apply_single_article"):
            if key in incoming:
                result["learned"][key] = bool(incoming.get(key))
        if "min_confidence" in incoming:
            try:
                result["learned"]["min_confidence"] = round(
                    max(0.0, min(1.0, float(incoming.get("min_confidence")))), 3
                )
            except (TypeError, ValueError):
                pass
        for key, cap in (("max_rules", 32), ("long_term_min_occurrences", 10)):
            if key in incoming:
                try:
                    result["learned"][key] = max(1, min(cap, int(incoming.get(key))))
                except (TypeError, ValueError):
                    pass
    return clean_style_config(result)


def _clean_text(value: Any, max_chars: int = MAX_TEXT_CHARS) -> str:
    if value is None:
        return ""
    return str(value).strip()[:max_chars]


def _clean_list(value: Any, *, max_items: int = MAX_LIST_ITEMS) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = _clean_text(item, MAX_LIST_ITEM_CHARS)
        if text and text not in out:
            out.append(text)
        if len(out) >= max_items:
            break
    return out


def _clean_style_fields(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, str] = {}
    for field in STYLE_FIELDS:
        if field not in value:
            continue
        normalized = normalize_style_value(field, value.get(field))
        if normalized:
            out[field] = normalized
    return out


def _clean_emoji(value: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"level": "", "max": 0}
    if isinstance(value, dict):
        out["level"] = normalize_style_value("emoji_level", value.get("level"))
        try:
            out["max"] = max(0, min(100, int(value.get("max") or 0)))
        except (TypeError, ValueError):
            out["max"] = 0
    elif value is not None:
        out["level"] = normalize_style_value("emoji_level", value)
    return out


def _clean_text_mapping(target: dict[str, Any], incoming: Any) -> None:
    if not isinstance(incoming, dict):
        return
    for field in _TEXT_FIELDS:
        if field in incoming:
            target[field] = _clean_text(incoming.get(field))
    if "style_fields" in incoming:
        target["style_fields"] = _clean_style_fields(incoming.get("style_fields"))
    if "emoji" in incoming:
        target["emoji"] = _clean_emoji(incoming.get("emoji"))


def _clean_mapping_collection(
    defaults: dict[str, dict[str, Any]], incoming: Any, *, allow_unknown: bool
) -> dict[str, dict[str, Any]]:
    out = deepcopy(defaults)
    if not isinstance(incoming, dict):
        return out
    for key, patch in incoming.items():
        name = str(key or "").strip()
        if not name or not isinstance(patch, dict):
            continue
        if not allow_unknown and name not in out:
            continue
        target = out.get(name)
        if target is None:
            target = {field: "" for field in _TEXT_FIELDS}
            target.update({"style_fields": {}, "emoji": {"level": "", "max": 0}})
            out[name] = target
        _clean_text_mapping(target, patch)
    return out


def clean_style_config(raw: dict | None) -> dict[str, Any]:
    """规范化配置：已知字段白名单、类型修正、列表上限；不修改入参。"""
    config = default_style_config()
    if not isinstance(raw, dict):
        return config

    if "enabled" in raw:
        config["enabled"] = bool(raw.get("enabled"))
    if "version" in raw:
        try:
            config["version"] = max(1, min(999, int(raw.get("version"))))
        except (TypeError, ValueError):
            pass

    incoming_global = raw.get("global")
    if isinstance(incoming_global, dict):
        for field in _LIST_FIELDS:
            if field in incoming_global:
                config["global"][field] = _clean_list(incoming_global.get(field))
        _clean_text_mapping(config["global"], incoming_global)

    config["platforms"] = _clean_mapping_collection(
        config["platforms"], raw.get("platforms"), allow_unknown=True
    )
    config["article_types"] = _clean_mapping_collection(
        config["article_types"], raw.get("article_types"), allow_unknown=False
    )
    config["combinations"] = _clean_mapping_collection(
        config["combinations"], raw.get("combinations"), allow_unknown=True
    )

    incoming_user = raw.get("user_rules")
    if isinstance(incoming_user, dict):
        if "enabled" in incoming_user:
            config["user_rules"]["enabled"] = bool(incoming_user.get("enabled"))
        if "rules" in incoming_user:
            config["user_rules"]["rules"] = _clean_list(incoming_user.get("rules"))

    incoming_learned = raw.get("learned")
    if isinstance(incoming_learned, dict):
        learned = config["learned"]
        for key in ("enabled", "require_multi_article", "auto_apply_single_article"):
            if key in incoming_learned:
                learned[key] = bool(incoming_learned.get(key))
        try:
            learned["min_confidence"] = round(
                max(0.0, min(1.0, float(incoming_learned.get("min_confidence", 0.6)))), 3
            )
        except (TypeError, ValueError):
            pass
        for key, cap in (("max_rules", 32), ("long_term_min_occurrences", 10)):
            if key in incoming_learned:
                try:
                    learned[key] = max(1, min(cap, int(incoming_learned.get(key))))
                except (TypeError, ValueError):
                    pass
    return config


def _guidance_from_mapping(mapping: dict[str, Any]) -> dict[str, str]:
    guidance = _blank_guidance()
    for field in GUIDANCE_FIELDS:
        guidance[field] = _clean_text(mapping.get(field))
    global_source = mapping.get("global") if isinstance(mapping.get("global"), dict) else None
    if global_source:
        alias = {
            "title": "title_preference",
            "opening": "opening_habit",
            "tone": "tone",
            "subheading": "heading_style",
            "paragraph": "paragraph_length",
            "content_order": "body_organization",
            "ending": "ending_habit",
        }
        for target, source in alias.items():
            if not guidance[target] and global_source.get(source):
                guidance[target] = _clean_text(global_source.get(source))
        expressions = _clean_list(global_source.get("common_expressions"))
        opinions = _clean_list(global_source.get("opinion_habits"))
        extra = []
        if expressions:
            extra.append("常用表达：" + "、".join(expressions[:6]))
        if opinions:
            extra.append("观点习惯：" + "、".join(opinions[:6]))
        if extra and not guidance["tone"]:
            guidance["tone"] = "；".join(extra)
    emoji = mapping.get("emoji")
    if isinstance(emoji, dict) and emoji.get("level") == "none":
        guidance["paragraph"] = (guidance["paragraph"] + "；全文不使用 Emoji").strip("；")
    return guidance


def _style_fields_from_mapping(mapping: dict[str, Any]) -> dict[str, str]:
    fields = _clean_style_fields(mapping.get("style_fields"))
    emoji = mapping.get("emoji")
    if isinstance(emoji, dict):
        level = normalize_style_value("emoji_level", emoji.get("level"))
        if level:
            fields["emoji_level"] = level
    elif emoji is not None:
        level = normalize_style_value("emoji_level", emoji)
        if level:
            fields["emoji_level"] = level
    return fields


def _emoji_max_from_mapping(mapping: dict[str, Any]) -> int | None:
    emoji = mapping.get("emoji")
    if isinstance(emoji, dict):
        try:
            value = int(emoji.get("max") or 0)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None
    return None


def _learned_rules(
    learned_config: dict[str, Any], reference_profile: dict | None
) -> list[dict[str, Any]]:
    if not learned_config.get("enabled") or not isinstance(reference_profile, dict):
        return []
    min_confidence = float(learned_config.get("min_confidence") or 0.6)
    max_rules = int(learned_config.get("max_rules") or 12)
    require_multi = bool(learned_config.get("require_multi_article"))
    auto_single = bool(learned_config.get("auto_apply_single_article"))
    min_occurrences = int(learned_config.get("long_term_min_occurrences") or 2)
    out: list[dict[str, Any]] = []
    for rule in reference_profile.get("rules") or []:
        if not isinstance(rule, dict) or not rule.get("apply_eligible", True):
            continue
        confidence = float(rule.get("confidence") or 0.0)
        occurrences = int(rule.get("occurrences") or 0)
        eligible = confidence >= min_confidence and (occurrences >= min_occurrences or auto_single)
        if require_multi and occurrences < min_occurrences and not auto_single:
            eligible = False
        if eligible and len(out) < max_rules:
            out.append({
                "rule": _clean_text(rule.get("rule")),
                "confidence": round(confidence, 2),
                "occurrences": occurrences,
                "stability": "long_term",
            })
    return out


def resolve_layered_style(
    raw_config: dict | None,
    *,
    platform: str = "",
    article_type: str = "",
    mode: str = "creative",
    reference_profile: dict | None = None,
) -> dict[str, Any]:
    """解析一次分层风格；返回所有层的来源、生效字段、可执行指导与优先级。"""
    config = clean_style_config(raw_config)
    enabled = bool(config.get("enabled"))
    platform_key = normalize_platform(platform)
    resolution = resolve_article_type(article_type)
    canonical_type = resolution.canonical_key or normalize_article_type(article_type) or ""
    normalized_mode = (mode or "creative").strip().lower() or "creative"
    faithful = normalized_mode == "faithful"

    layers: list[dict[str, Any]] = []

    def add_layer(name: str, mapping: dict[str, Any] | None, *, default_layer: bool) -> None:
        if not enabled or not mapping:
            return
        if faithful and default_layer and name != LAYER_GLOBAL:
            return
        guidance = _guidance_from_mapping(mapping)
        fields = _style_fields_from_mapping(mapping)
        emoji_max = _emoji_max_from_mapping(mapping)
        if not any(guidance.values()) and not fields and emoji_max is None:
            return
        layers.append({
            "name": name,
            "label": LAYER_LABELS.get(name, name),
            "guidance": guidance,
            "style_fields": fields,
            "emoji_max": emoji_max,
            "default_layer": default_layer,
        })

    global_source = dict(config.get("global") or {})
    global_source["global"] = global_source
    add_layer(LAYER_GLOBAL, global_source, default_layer=False)
    if enabled and not faithful:
        add_layer(LAYER_PLATFORM, config.get("platforms", {}).get(platform_key), default_layer=True)
        add_layer(LAYER_ARTICLE_TYPE, config.get("article_types", {}).get(canonical_type), default_layer=True)
        add_layer(
            LAYER_COMBINATION,
            config.get("combinations", {}).get(f"{platform_key}|{canonical_type}"),
            default_layer=True,
        )

    user_rules: list[str] = []
    if enabled and config.get("user_rules", {}).get("enabled"):
        user_rules = _clean_list(config["user_rules"].get("rules"))
    if user_rules:
        layers.append({
            "name": LAYER_USER_RULES,
            "label": LAYER_LABELS[LAYER_USER_RULES],
            "guidance": {**_blank_guidance(), "user_rules": "；".join(user_rules)},
            "style_fields": {},
            "emoji_max": None,
            "default_layer": False,
        })

    rules = _learned_rules(config.get("learned") or {}, reference_profile)
    if rules:
        layers.append({
            "name": LAYER_LEARNED,
            "label": LAYER_LABELS[LAYER_LEARNED],
            "guidance": {
                **_blank_guidance(),
                "learned_rules": "；".join(
                    f"{item['rule']}（{item['occurrences']} 篇，置信度 {item['confidence']:.2f}）"
                    for item in rules
                ),
            },
            "style_fields": {},
            "emoji_max": None,
            "default_layer": False,
        })

    # 低 → 高合并：后面的层只覆盖同名字段，未出现字段继续沿用下层。
    style_fields: dict[str, str] = {}
    sources: dict[str, str] = {}
    guidance: dict[str, str] = _blank_guidance()
    emoji_max: int | None = None
    applied_layers: list[str] = []
    for layer in layers:
        applied_layers.append(layer["name"])
        for field, value in layer["style_fields"].items():
            if field in STYLE_FIELDS and value:
                style_fields[field] = value
                sources[field] = layer["name"]
        if layer["emoji_max"] is not None:
            emoji_max = layer["emoji_max"]
        for field, value in layer["guidance"].items():
            if not value:
                continue
            existing = guidance.get(field, "")
            # 高优先级在前，低优先级补充在后；不是简单覆盖，避免全局作者习惯
            # 被平台/类型默认完全抹掉，也避免范文规则覆盖用户显式规则。
            if existing and existing != value:
                guidance[field] = f"{value}；{existing}"
            else:
                guidance[field] = value

    return {
        "enabled": enabled,
        "config": config,
        "platform": platform_key,
        "article_type": canonical_type,
        "mode": normalized_mode,
        "faithful": faithful,
        "layers": layers,
        "applied_layers": applied_layers,
        "style_fields": style_fields,
        "sources": sources,
        "guidance": guidance,
        "emoji_max": emoji_max,
        "precedence": list(LAYER_PRECEDENCE),
    }


def layered_guidance_map(resolved: dict | None) -> dict[str, str]:
    """把分层指导转成 author_style_context 可复用的短句（不含空字段）。"""
    if not isinstance(resolved, dict) or not resolved.get("enabled"):
        return {}
    source = resolved.get("guidance") or {}
    out: dict[str, str] = {}
    for field in GUIDANCE_FIELDS:
        value = _clean_text(source.get(field))
        if value:
            out[field] = value
    for field in ("user_rules", "learned_rules"):
        value = _clean_text(source.get(field))
        if value:
            out[field] = value
    return out


def render_layered_style_guidance(resolved: dict | None, *, max_chars: int = 2000) -> str:
    """渲染可读的分层风格配置预览（API / 调试用）。"""
    if not isinstance(resolved, dict) or not resolved.get("enabled"):
        return ""
    guidance = layered_guidance_map(resolved)
    if not guidance:
        return ""
    lines = [
        f"【分层风格配置（platform={resolved.get('platform') or 'generic'}，"
        f"article_type={resolved.get('article_type') or 'unset'}）】"
    ]
    for field in GUIDANCE_FIELDS:
        if guidance.get(field):
            lines.append(f"- {GUIDANCE_LABELS[field]}：{guidance[field]}")
    if guidance.get("user_rules"):
        lines.append("- 用户手动规则：" + guidance["user_rules"])
    if guidance.get("learned_rules"):
        lines.append("- 范文学习规则：" + guidance["learned_rules"])
    emoji_max = resolved.get("emoji_max")
    if emoji_max:
        lines.append(f"- Emoji 数量上限：整篇最多 {emoji_max} 个（以更严格的 emoji_level 上限为准）")
    lines.append(
        "- 合并优先级：" + " > ".join(LAYER_LABELS.get(name, name) for name in LAYER_PRECEDENCE)
        + "；事实与证据边界始终最高"
    )
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 1].rstrip() + "…"
    return text


__all__ = [
    "SETTING_STYLE_CONFIG",
    "LAYER_PRECEDENCE",
    "LAYER_LABELS",
    "GUIDANCE_FIELDS",
    "DEFAULT_STYLE_CONFIG",
    "default_style_config",
    "clean_style_config",
    "merge_style_config",
    "resolve_layered_style",
    "layered_guidance_map",
    "render_layered_style_guidance",
]
