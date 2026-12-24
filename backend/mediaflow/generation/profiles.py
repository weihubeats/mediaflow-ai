"""风格配置目录：作者风格、平台风格与文章类型的关系。

五层职责分离与优先级：
- 事实约束（EvidenceStore / 事实校验）最高，任何风格都不能改写事实；
- 用户显式创作指令（TaskConfig.custom_instruction / tone）；
- 用户作者风格（AuthorProfile）；
- 平台表达规范（PlatformProfile）；
- 文章类型默认表达建议（ArticleType 只提供内容结构与论证方式，不作为语气/排版指令）。

冲突时按上述优先级解析，并产生可见的 StyleConflict 诊断，不允许静默覆盖。
"""

from __future__ import annotations

from typing import Any

from mediaflow.generation.article_types import (
    ARTICLE_TYPE_DEFINITIONS,
    DEFAULT_ARTICLE_TYPE,
    article_type_catalog,
    default_words_for,
    definition_for,
    normalize_article_type,
    normalize_article_type_label,
    recommended_structure_text,
    render_article_type_guidance,
    required_sections_text,
    resolve_article_type,
)
from mediaflow.generation.schemas import (
    AuthorProfile,
    PlatformProfile,
)

SETTING_AUTHOR_PROFILE = "author_profile"
SETTING_PLATFORM_PROFILES = "platform_profiles"

ARTICLE_TYPE_CATALOG = article_type_catalog
DEFAULT_WORDS_BY_ARTICLE_TYPE: dict[str, int] = {
    definition.key.value: definition.recommended_words
    for definition in ARTICLE_TYPE_DEFINITIONS
}

__all__ = [
    "SETTING_AUTHOR_PROFILE",
    "SETTING_PLATFORM_PROFILES",
    "ARTICLE_TYPE_DEFINITIONS",
    "ARTICLE_TYPE_CATALOG",
    "DEFAULT_ARTICLE_TYPE",
    "DEFAULT_WORDS_BY_ARTICLE_TYPE",
    "AUTHOR_PROFILE_FIELDS",
    "DEFAULT_AUTHOR_PROFILE",
    "DEFAULT_PLATFORM_PROFILES",
    "PLATFORM_ALIASES",
    "STYLE_PRIORITY",
    "STYLE_PRIORITY_LABELS",
    "article_type_catalog",
    "author_profile_from_partial",
    "author_profile_has_content",
    "clean_author_profile",
    "clean_platform_profiles",
    "default_words_for",
    "definition_for",
    "merge_author_profile",
    "normalize_article_type",
    "normalize_article_type_label",
    "platform_profile_for",
    "profile_from_settings",
    "recommended_structure_text",
    "render_article_type_guidance",
    "render_author_profile_text",
    "render_platform_profile_text",
    "render_style_priority_text",
    "required_sections_text",
    "resolve_article_type",
]


DEFAULT_FIXED_OPENING = "大家好，这里是**小奏技术**，觉得文章不错可以点个赞和关注"

AUTHOR_PROFILE_FIELDS: tuple[str, ...] = (
    "name",
    "enabled",
    "tone",
    "self_reference",
    "fixed_opening",
    "fixed_ending",
    "opening_enabled",
    "ending_enabled",
    "common_vocabulary",
    "sentence_length",
    "paragraph_habit",
    "opinion_expression",
    "colloquial_level",
    "emoji_usage",
    "title_habit",
    "taboos",
)

DEFAULT_AUTHOR_PROFILE: dict[str, Any] = {
    "name": "",
    "enabled": True,
    "tone": "",
    "self_reference": "我（与读者交流时用“你”）",
    "fixed_opening": DEFAULT_FIXED_OPENING,
    "fixed_ending": "",
    "opening_enabled": True,
    "ending_enabled": True,
    "common_vocabulary": [],
    "sentence_length": "短句为主，每句 15-25 字，避免连续长句",
    "paragraph_habit": "短段落：每段 1-3 句，手机一屏能读完",
    "opinion_expression": "先给判断，再给证据与适用边界；不把推断写成事实",
    "colloquial_level": "中等：自然口语，避免学术腔与公文腔",
    "emoji_usage": "克制：小标题可少量使用，正文默认不用",
    "title_habit": "具体、有信息量，优先问题/数字/反差，不标题党",
    "taboos": ["不编造未核实的数据", "不写官话套话", "不堆砌术语"],
}

DEFAULT_PLATFORM_PROFILES: dict[str, dict[str, Any]] = {
    "wechat": {
        "key": "wechat",
        "label": "微信公众号",
        "description": "手机阅读友好：移动端阅读优先，短段落、小标题清晰、合理 Emoji、避免超长技术段落",
        "content_format": "markdown",
        "title_rule": "标题 10-28 字，具体、有信息量；可用数字反差/场景痛点，避免夸张标题党",
        "heading_rule": "正文小标题统一用 ##（H2），每 300-500 字一个小节；不要 H1",
        "paragraph_rule": "短段落：每段 1-3 句，手机阅读友好；单段尽量不超过 120 字，避免过长技术段落",
        "emoji_rule": "合理克制：小标题可少量使用 1 个 Emoji，正文不堆砌",
        "markdown_rules": [
            "只输出 Markdown 正文，不输出与文章无关的解释",
            "代码块必须闭合并标注语言",
            "表格仅在确实需要对比时使用，且保证每行列数一致",
        ],
        "length_rule": (
            "以任务字数模式（word_mode）为准：目标/范围模式下把篇幅控制在目标区间内，"
            "自由模式下按内容完整度自然决定"
        ),
        "forbidden": ["HTML 标签", "未闭合代码块", "空章节", "虚假链接"],
        "mobile_friendly": True,
        "short_paragraphs": True,
        "paragraph_max_chars": 120,
        "subheading_frequency": "每 300-500 字一个小标题",
    },
    "x": {
        "key": "x",
        "label": "Twitter / X",
        "description": "推文串与短内容：短句、强钩子、自然段分节、克制 Emoji",
        "content_format": "markdown",
        "title_rule": "首行作为推文串钩子，简短直接",
        "heading_rule": "不使用 Markdown 标题或多级结构，按自然段分节",
        "paragraph_rule": "每段尽量短，单条推文不超过 280 字符",
        "emoji_rule": "克制，最多少量点缀",
        "markdown_rules": ["输出纯文本/Markdown 混合，供发布中心转为推文串"],
        "length_rule": "精炼，优先保留观点与证据",
        "forbidden": ["HTML 标签", "多级 Markdown 标题"],
        "mobile_friendly": True,
        "short_paragraphs": True,
        "paragraph_max_chars": 140,
        "subheading_frequency": "不强制小标题",
    },
    "markdown_blog": {
        "key": "markdown_blog",
        "label": "Markdown 博客",
        "description": "长文技术博客：完整标题层级、代码块与表格、可读性与检索友好",
        "content_format": "markdown",
        "title_rule": "标题清晰准确，体现主题与核心判断",
        "heading_rule": "使用 ## 作为主小节，必要时用 ###；不要 H1，标题层级不跳级",
        "paragraph_rule": "段落清晰、逻辑递进；技术段落可以较长，但一段只讲一个要点",
        "emoji_rule": "默认不用；作者明确要求时可少量使用",
        "markdown_rules": [
            "代码块必须闭合并标注语言",
            "表格列数一致，复杂对比可使用表格",
            "链接使用真实 URL，不输出虚假链接",
        ],
        "length_rule": "以任务字数模式（word_mode）为准，不强行压缩或拉长",
        "forbidden": ["HTML 标签", "未闭合代码块", "空章节", "虚假链接"],
        "mobile_friendly": False,
        "short_paragraphs": False,
        "paragraph_max_chars": 260,
        "subheading_frequency": "每 400-800 字一个小标题",
    },
    "zhihu": {
        "key": "zhihu",
        "label": "知乎",
        "description": "问答与观点文章：段落适中、逻辑递进、少用 Emoji",
        "content_format": "markdown",
        "title_rule": "标题清晰表达问题或判断，不夸张",
        "heading_rule": "正文用 ## 分节",
        "paragraph_rule": "段落适中，逻辑递进清晰",
        "emoji_rule": "正文不使用 Emoji",
        "markdown_rules": ["兼容 Markdown"],
        "length_rule": "以任务字数模式（word_mode）为准，论证完整",
        "forbidden": ["HTML 标签"],
        "mobile_friendly": True,
        "short_paragraphs": True,
        "paragraph_max_chars": 180,
        "subheading_frequency": "每 500-800 字一个小标题",
    },
    "generic": {
        "key": "generic",
        "label": "通用 Markdown",
        "description": "通用 Markdown 排版：清晰段落与二级标题",
        "content_format": "markdown",
        "title_rule": "标题清晰准确",
        "heading_rule": "正文用 ## 分节，不使用 H1",
        "paragraph_rule": "段落清晰，避免超长段落",
        "emoji_rule": "克制",
        "markdown_rules": ["代码块闭合", "表格列数一致"],
        "length_rule": "以任务字数模式（word_mode）为准",
        "forbidden": ["HTML 标签"],
        "mobile_friendly": True,
        "short_paragraphs": True,
        "paragraph_max_chars": 180,
        "subheading_frequency": "每 400-600 字一个小标题",
    },
    "local_markdown": {
        "key": "local_markdown",
        "label": "本地 Markdown 导出",
        "description": "本地导出 Markdown：结构与格式规范",
        "content_format": "markdown",
        "title_rule": "标题清晰准确",
        "heading_rule": "正文用 ## 分节，不使用 H1",
        "paragraph_rule": "段落清晰",
        "emoji_rule": "不限制",
        "markdown_rules": ["标准 Markdown"],
        "length_rule": "以任务字数模式（word_mode）为准",
        "forbidden": [],
        "mobile_friendly": False,
        "short_paragraphs": False,
        "paragraph_max_chars": 260,
        "subheading_frequency": "每 400-800 字一个小标题",
    },
}

STYLE_PRIORITY: tuple[str, ...] = (
    "fact_constraints",
    "custom_instruction",
    "author_profile",
    "platform_profile",
    "article_type",
)

STYLE_PRIORITY_LABELS: dict[str, str] = {
    "fact_constraints": "事实约束",
    "custom_instruction": "用户显式创作指令",
    "author_profile": "用户作者风格",
    "platform_profile": "平台表达规范",
    "article_type": "文章类型默认表达建议",
}

PLATFORM_ALIASES: dict[str, str] = {
    "twitter": "x",
    "twitter_x": "x",
    "markdown": "markdown_blog",
    "blog": "markdown_blog",
    "markdownblog": "markdown_blog",
    "global": "generic",
}


def _clean_list(value: Any, *, max_items: int = 40) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()][:max_items]
    if isinstance(value, str):
        return [part.strip() for part in value.splitlines() if part.strip()][:max_items]
    return []


def clean_author_profile(raw: dict[str, Any] | None) -> dict[str, Any]:
    """规范化作者表达档案；未知/旧字段忽略，只用新分层字段。"""
    merged = dict(DEFAULT_AUTHOR_PROFILE)
    if not isinstance(raw, dict):
        return merged
    for field in AUTHOR_PROFILE_FIELDS:
        if field not in raw:
            continue
        value = raw[field]
        if field in ("common_vocabulary", "taboos"):
            merged[field] = _clean_list(value)
        elif field in ("enabled", "opening_enabled", "ending_enabled"):
            merged[field] = bool(value)
        else:
            merged[field] = "" if value is None else str(value).strip()
    return merged


def profile_from_settings(raw: dict[str, Any] | None) -> AuthorProfile:
    """构造作者档案：默认基线 + 设置覆盖；文章类型不参与风格字段推导。"""
    cleaned = clean_author_profile(raw)
    return AuthorProfile(**{key: cleaned[key] for key in AUTHOR_PROFILE_FIELDS})


def author_profile_from_partial(raw: dict[str, Any] | None) -> AuthorProfile | None:
    """把请求中的部分作者档案字段规范化为 AuthorProfile（未填字段留空，不覆盖设置基线）。"""
    if not isinstance(raw, dict):
        return None
    data: dict[str, Any] = {}
    for field in AUTHOR_PROFILE_FIELDS:
        if field not in raw:
            continue
        value = raw[field]
        if field in ("common_vocabulary", "taboos"):
            data[field] = _clean_list(value)
        elif field == "enabled":
            data[field] = bool(value)
        else:
            data[field] = "" if value is None else str(value).strip()
    return AuthorProfile(**data)


def author_profile_has_content(profile: AuthorProfile | None) -> bool:
    """判断作者档案覆盖是否包含显式内容或关闭意图。"""
    if profile is None:
        return False
    if not profile.enabled:
        return True
    for field in AUTHOR_PROFILE_FIELDS:
        if field == "enabled":
            continue
        value = getattr(profile, field)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, list) and value:
            return True
    return False


def merge_author_profile(base: AuthorProfile, override: AuthorProfile) -> AuthorProfile:
    """把单篇作者档案覆盖合并到设置基线：只覆盖显式填写字段。"""
    updates: dict[str, Any] = {}
    for field in AUTHOR_PROFILE_FIELDS:
        if field == "enabled":
            continue
        value = getattr(override, field)
        if isinstance(value, str):
            if value.strip():
                updates[field] = value
        elif isinstance(value, list):
            if value:
                updates[field] = list(value)
    updates["enabled"] = bool(override.enabled)
    return base.model_copy(update=updates)


def render_author_profile_text(profile: AuthorProfile) -> str:
    if not profile.enabled:
        return "（本次未启用作者档案，仅遵循通用清晰表达要求）"
    lines: list[str] = []
    if profile.name:
        lines.append(f"作者：{profile.name}")
    for label, value in (
        ("语气", profile.tone),
        ("自称方式", profile.self_reference),
        (
            "固定开场",
            f"{profile.fixed_opening}（由程序插入到正文开头，正文里不要再写这句，也不要改写它）"
            if profile.fixed_opening and profile.opening_enabled
            else "",
        ),
        (
            "固定结尾",
            f"{profile.fixed_ending}（由程序插入到文末，正文里不要重复）"
            if profile.fixed_ending and profile.ending_enabled
            else "",
        ),
        ("句子长度", profile.sentence_length),
        ("段落习惯", profile.paragraph_habit),
        ("观点表达", profile.opinion_expression),
        ("口语化程度", profile.colloquial_level),
        ("Emoji 使用", profile.emoji_usage),
        ("标题习惯", profile.title_habit),
    ):
        if value:
            lines.append(f"{label}：{value}")
    if profile.common_vocabulary:
        lines.append("常用词汇：" + "、".join(profile.common_vocabulary))
    if profile.taboos:
        lines.append("个人表达禁忌：" + "；".join(profile.taboos))
    return "\n".join(lines) or "（作者档案为空，按自然清晰的通用表达写作）"


def clean_platform_profiles(raw: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {
        key: {**value, "markdown_rules": list(value.get("markdown_rules") or []), "forbidden": list(value.get("forbidden") or [])}
        for key, value in DEFAULT_PLATFORM_PROFILES.items()
    }
    if not isinstance(raw, dict):
        return merged
    for key, patch in raw.items():
        if not isinstance(patch, dict):
            continue
        base = dict(merged.get(str(key)) or DEFAULT_PLATFORM_PROFILES["generic"])
        for field in (
            "label",
            "description",
            "content_format",
            "title_rule",
            "heading_rule",
            "paragraph_rule",
            "emoji_rule",
            "length_rule",
            "subheading_frequency",
        ):
            if field in patch and isinstance(patch[field], str):
                base[field] = patch[field]
        for field in ("mobile_friendly", "short_paragraphs"):
            if field in patch:
                base[field] = bool(patch[field])
        if "paragraph_max_chars" in patch:
            try:
                base["paragraph_max_chars"] = max(40, min(1000, int(patch["paragraph_max_chars"])))
            except (TypeError, ValueError):
                pass
        for field in ("markdown_rules", "forbidden"):
            if field in patch and isinstance(patch[field], list):
                base[field] = [str(x).strip() for x in patch[field] if str(x).strip()]
        base["key"] = str(key)
        merged[str(key)] = base
    return merged


def platform_profile_for(
    platform: str, custom: dict[str, Any] | None = None
) -> PlatformProfile:
    profiles = clean_platform_profiles(custom)
    raw_key = (platform or "generic").strip() or "generic"
    key = PLATFORM_ALIASES.get(raw_key.lower(), raw_key)
    if key not in profiles:
        base = dict(DEFAULT_PLATFORM_PROFILES["generic"])
        base["key"] = key
        base["label"] = key
        profiles[key] = base
    return PlatformProfile(
        **{k: v for k, v in profiles[key].items() if k in PlatformProfile.model_fields}
    )


def render_platform_profile_text(profile: PlatformProfile) -> str:
    lines = [
        f"平台：{profile.label}",
        f"标题：{profile.title_rule}",
        f"结构：{profile.heading_rule}",
        f"段落：{profile.paragraph_rule}",
        f"Emoji：{profile.emoji_rule}",
        f"篇幅：{profile.length_rule}",
    ]
    if profile.subheading_frequency:
        lines.append(f"小标题频率：{profile.subheading_frequency}")
    if profile.description:
        lines.append(f"平台风格：{profile.description}")
    if profile.markdown_rules:
        lines.append("格式要求：" + "；".join(profile.markdown_rules))
    if profile.forbidden:
        lines.append("禁止：" + "；".join(profile.forbidden))
    return "\n".join(lines)


def render_style_priority_text() -> str:
    return " > ".join(STYLE_PRIORITY_LABELS[item] for item in STYLE_PRIORITY)
