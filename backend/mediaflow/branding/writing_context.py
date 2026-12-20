"""写作上下文（Prompt 02）：把作者身份 / 表达个性 / 文章习惯 / 品牌注入写作 Prompt。

设计原则：
- 复用 GenerationContext 与 author_brand 配置，不新建并行上下文体系；
- 只渲染「已配置」的字段：全部为空时返回空字符串，不污染老用户 Prompt；
- 模式感知：faithful 模式只允许影响语言表达，禁止添加作者身份/开头/结尾/签名，
  也不能为个人风格改变原文技术含义；summary 模式区分「摘要客观」与「解读带判断」；
- 品牌开头只出现在第一章，结尾与签名只出现在最后一章——从渲染层杜绝
  「每章重复自我介绍」「中间章节插签名」；
- 不虚构个人经历：模板中的红线由写作 Prompt 承担，本模块只提供配置事实。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from mediaflow.branding.template import TemplateVariableError, render_template, validate_template
from mediaflow.pipeline.article_types import (
    STYLE_FIELDS,
    extract_explicit_style,
    normalize_article_type,
)

WRITING_CONTEXT_VERSION = 1

# 作者风格必须转化为选题/细节/观点/组织/首尾决策，而不是只影响措辞
STYLE_DECISION_FIELDS: tuple[tuple[str, str], ...] = (
    ("topic_angle_preference", "选题角度偏好"),
    ("technical_focus", "关注的技术细节"),
    ("opinion_formation", "观点形成方式"),
    ("organization_style", "事实与观点组织方式"),
)

# (配置字段, 展示名)
AUTHOR_PROFILE_FIELDS: tuple[tuple[str, str], ...] = (
    ("author_name", "作者名称"),
    ("author_bio", "作者介绍"),
    ("author_positioning", "作者定位"),
    ("author_domains", "主要创作领域"),
    ("target_readers", "目标读者"),
)

WRITING_PERSONALITY_FIELDS: tuple[tuple[str, str], ...] = (
    ("tone", "表达语气"),
    ("first_person_style", "第一人称使用习惯"),
    ("opinion_style", "观点表达方式"),
    ("technical_depth", "技术解释深度"),
    ("judgment_tendency", "个人判断倾向"),
    ("topic_angle_preference", "选题角度偏好"),
    ("technical_focus", "关注的技术细节"),
    ("opinion_formation", "观点形成方式"),
    ("organization_style", "事实与观点组织方式"),
)

ARTICLE_PREFERENCE_FIELDS: tuple[tuple[str, str], ...] = (
    ("opening_habit", "开头习惯"),
    ("body_organization", "正文组织习惯"),
    ("ending_habit", "结尾习惯"),
    ("title_preference", "标题偏好"),
    ("paragraph_length", "段落长度"),
    ("heading_style", "小标题风格"),
    ("emphasis_style", "强调方式"),
    ("visual_habits", "视觉排版习惯"),
)

BRAND_FIELDS: tuple[str, ...] = (
    "author_name",
    "author_bio",
    "author_signature",
    "opening_enabled",
    "opening_template",
    "ending_enabled",
    "ending_template",
    "signature_enabled",
    "signature_template",
    "auto_apply_opening",
    "auto_apply_ending",
)

MODE_BOUNDARIES: dict[str, str] = {
    "creative": "",
    "technical": (
        "技术解析模式：优先写出你对技术方案的判断、不同方案的比较、项目优缺点的独立分析、"
        "适用与不适用的场景；结论必须能追溯到事实清单或素材，不编造项目功能与性能数据。"
    ),
    "summary": (
        "摘要模式：摘要部分保持客观压缩，个人判断只出现在解读部分；"
        "解读不得引入素材之外的新事实。"
    ),
    "faithful": "",
}

_FAITHFUL_BOUNDARY = (
    "忠实模式红线：个人风格只能影响语言表达，不得改变原文技术含义；"
    "禁止添加作者身份介绍、文章开头/结尾套话、作者签名，禁止虚构个人经历或使用体验。"
)


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _pick(config: dict, fields: tuple[tuple[str, str], ...]) -> dict[str, str]:
    picked: dict[str, str] = {}
    for key, _label in fields:
        value = _clean_text(config.get(key))
        if value:
            picked[key] = value
    return picked


def _render_lines(items: dict[str, str], fields: tuple[tuple[str, str], ...]) -> list[str]:
    lines: list[str] = []
    for key, label in fields:
        value = items.get(key)
        if value:
            lines.append(f"- {label}：{value}")
    return lines


@dataclass
class WritingContext:
    """一次生成使用的作者写作上下文（从 author_brand 快照构建，可序列化落库）。"""

    author_profile: dict[str, str] = field(default_factory=dict)
    writing_personality: dict[str, str] = field(default_factory=dict)
    article_preferences: dict[str, str] = field(default_factory=dict)
    author_brand: dict[str, Any] = field(default_factory=dict)
    mode: str = "creative"
    platform: str = "generic"
    article_type: str = ""
    narrative_type: str = ""
    allow_colloquial: bool = False
    # Phase 1：结构化风格快照（只记录用户显式设置值；本阶段不改变 Prompt 渲染行为）
    structured_style: dict[str, str] = field(default_factory=dict)

    # ---- 序列化（生成记录快照；修改配置不会反向改变历史记录） ----

    def to_dict(self) -> dict:
        return {
            "version": WRITING_CONTEXT_VERSION,
            "author_profile": dict(self.author_profile),
            "writing_personality": dict(self.writing_personality),
            "article_preferences": dict(self.article_preferences),
            "author_brand": {
                key: self.author_brand.get(key) for key in BRAND_FIELDS
            },
            "mode": self.mode,
            "platform": self.platform,
            "article_type": self.article_type,
            "narrative_type": self.narrative_type,
            "allow_colloquial": bool(self.allow_colloquial),
            "structured_style": {
                key: self.structured_style[key]
                for key in STYLE_FIELDS
                if self.structured_style.get(key)
            },
        }

    @classmethod
    def from_dict(cls, raw: dict | None) -> WritingContext | None:
        if not isinstance(raw, dict) or not raw:
            return None
        return cls(
            author_profile={
                str(k): str(v) for k, v in (raw.get("author_profile") or {}).items() if str(v).strip()
            },
            writing_personality={
                str(k): str(v)
                for k, v in (raw.get("writing_personality") or {}).items()
                if str(v).strip()
            },
            article_preferences={
                str(k): str(v)
                for k, v in (raw.get("article_preferences") or {}).items()
                if str(v).strip()
            },
            author_brand=dict(raw.get("author_brand") or {}),
            mode=str(raw.get("mode") or "creative"),
            platform=str(raw.get("platform") or "generic"),
            article_type=normalize_article_type(str(raw.get("article_type") or "")),
            narrative_type=str(raw.get("narrative_type") or ""),
            allow_colloquial=bool(raw.get("allow_colloquial")),
            structured_style={
                str(k): str(v)
                for k, v in (raw.get("structured_style") or {}).items()
                if str(k) in STYLE_FIELDS and str(v).strip()
            },
        )

    # ---- 渲染 ----

    def render(
        self,
        *,
        article_title: str = "",
        article_category: str = "",
        section_index: int = 1,
        section_total: int = 1,
        include_brand: bool = True,
        today: date | None = None,
    ) -> str:
        """渲染为写作 Prompt 的「作者上下文」块；无配置时返回空字符串。

        include_brand=False 用于大纲/标题等非正文阶段：只提供身份与偏好，
        不注入固定开头/结尾/签名，避免在非正文阶段制造「必须插入品牌」的暗示。
        """
        if self.mode == "faithful":
            return self._render_faithful()

        parts: list[str] = []

        identity = _render_lines(self.author_profile, AUTHOR_PROFILE_FIELDS)
        if identity:
            parts.append(
                "【作者身份（统一视角与读者定位；不是每章都要介绍自己）】\n" + "\n".join(identity)
            )

        personality = _render_lines(self.writing_personality, WRITING_PERSONALITY_FIELDS)
        if self.allow_colloquial:
            personality.append("- 口语化：允许适度口语化，但不使用网络烂梗")
        if personality:
            parts.append(
                "【写作个性（表达习惯；不得据此虚构任何个人经历或使用体验）】\n"
                + "\n".join(personality)
            )

        preferences = _render_lines(self.article_preferences, ARTICLE_PREFERENCE_FIELDS)
        if preferences:
            parts.append("【文章习惯（结构偏好，不改变事实与大纲职责）】\n" + "\n".join(preferences))

        decisions = self._render_style_decisions(article_category)
        if decisions:
            parts.append(
                "【作者风格决策（必须影响选题、技术细节、观点形成、事实/观点组织与开头结尾，"
                "不能只改措辞）】\n" + "\n".join(decisions)
            )

        brand_lines = self._render_brand(
            article_title=article_title,
            article_category=article_category,
            section_index=section_index,
            section_total=section_total,
            today=today,
        ) if include_brand else []
        if brand_lines:
            parts.append("【作者品牌（仅本次文章生效）】\n" + "\n".join(brand_lines))

        # 完全没有作者信息时不改变 Prompt（升级兼容：老用户模板输出与之前一致）
        if not parts:
            return ""

        boundary = MODE_BOUNDARIES.get(self.mode, "")
        if boundary:
            parts.append("【模式边界】\n" + boundary)

        if include_brand:
            positions: list[str] = []
            if section_index > 1:
                positions.append(
                    "- 本章不是第一章：禁止再次自我介绍（不要写「大家好，我是……」），"
                    "禁止插入作者签名或固定开头"
                )
            elif section_total > 1:
                positions.append(
                    "- 本章是第一章：只在配置了固定开头时原样使用；未配置时自然开场，"
                    "不要机械套用「大家好，我是……」模板"
                )
            if section_total > 1 and section_index < section_total:
                positions.append("- 本章不是最后一章：不要写全文总结式结尾，不要放作者签名")
            elif section_total > 1:
                positions.append(
                    "- 本章是最后一章：结尾要给出真正有价值的判断，不机械复述全文；"
                    "固定结尾与签名按上面的品牌配置放置"
                )
            if positions:
                parts.append("【本章定位】\n" + "\n".join(positions))

        return "\n\n".join(part for part in parts if part.strip())

    def _render_style_decisions(self, article_category: str) -> list[str]:
        """把作者配置/历史习惯翻译成可执行的生成决策，避免风格只停留在措辞层。"""
        custom = {
            key: _clean_text(
                self.writing_personality.get(key)
                or self.author_brand.get(key)
                or self.article_preferences.get(key)
            )
            for key, _label in STYLE_DECISION_FIELDS
        }
        profile = self.author_profile
        personality = self.writing_personality
        prefs = self.article_preferences

        angle = custom.get("topic_angle_preference") or "；".join(
            part for part in (
                _clean_text(profile.get("author_positioning")),
                _clean_text(profile.get("author_domains")),
                _clean_text(profile.get("target_readers")),
            ) if part
        )
        details = custom.get("technical_focus") or _clean_text(personality.get("technical_depth"))
        opinion = custom.get("opinion_formation") or "；".join(
            part for part in (
                _clean_text(personality.get("opinion_style")),
                _clean_text(personality.get("judgment_tendency")),
            ) if part
        )
        organization = custom.get("organization_style") or _clean_text(prefs.get("body_organization"))
        opening = _clean_text(prefs.get("opening_habit"))
        ending = _clean_text(prefs.get("ending_habit"))
        lines: list[str] = []
        if angle:
            lines.append(f"- 选题角度：优先从「{angle}」关注的问题切入，而不是套用通用选题")
        if details:
            lines.append(f"- 关注的技术细节：{details}")
        if opinion:
            lines.append(
                f"- 观点形成方式：{opinion}；判断必须写出依据、代价与适用边界，"
                "不得把没有证据的观点包装成事实"
            )
        if organization:
            lines.append(
                f"- 事实和观点的组织方式（事实与观点组织）：{organization}；按本文叙述类型调整章节推进，"
                "不把一种组织方式强制套到所有文章"
            )
        if opening:
            lines.append(
                f"- 文章开头方式：{opening}（仅在无固定开头模板时采用；不同文章类型可调整，不必每篇相同）"
            )
        if ending:
            lines.append(
                f"- 文章结尾方式：{ending}（没有固定结尾模板时自然收束，不写空泛展望）"
            )
        current_type = self.narrative_type or self.article_type or article_category
        if lines and current_type:
            lines.append(
                f"- 类型化表达：当前类型为「{current_type}」；允许作者在不同文章类型中使用不同表达方式，"
                "不把某篇历史终稿的句式或结构复制到所有文章"
            )
        return lines

    def _render_faithful(self) -> str:
        """忠实模式：只用不影响技术含义的表达偏好，绝不注入身份/品牌。"""
        lines: list[str] = []
        for key, label in WRITING_PERSONALITY_FIELDS:
            if key in ("tone", "technical_depth", "opinion_style"):
                value = self.writing_personality.get(key)
                if value:
                    lines.append(f"- {label}：{value}")
        if self.allow_colloquial:
            lines.append("- 口语化：允许适度口语化，但不改变术语与结论")
        if not lines:
            return ""
        return (
            "【表达偏好（只影响语言表达，不得改变原文技术含义）】\n"
            + "\n".join(lines)
            + "\n\n【模式边界】\n"
            + _FAITHFUL_BOUNDARY
        )

    def _render_brand(
        self,
        *,
        article_title: str,
        article_category: str,
        section_index: int,
        section_total: int,
        today: date | None,
    ) -> list[str]:
        brand = self.author_brand or {}
        values = {
            "author_name": _clean_text(brand.get("author_name") or self.author_profile.get("author_name")),
            "author_bio": _clean_text(brand.get("author_bio") or self.author_profile.get("author_bio")),
            "author_signature": _clean_text(brand.get("author_signature")),
            "article_title": article_title,
            "article_category": article_category or self.article_type,
            "current_date": (today or date.today()).isoformat(),
        }

        def _render(template: str) -> str:
            template = _clean_text(template)
            if not template or validate_template(template):
                return ""
            try:
                return render_template(template, values, today=today).strip()
            except TemplateVariableError:
                return ""

        lines: list[str] = []
        is_first = section_index <= 1
        is_last = section_index >= section_total

        if is_first and brand.get("opening_enabled") and brand.get("auto_apply_opening"):
            opening = _render(brand.get("opening_template") or "")
            if opening:
                lines.append(f"- 固定开头（必须原样作为正文第一段，不要改写、不要加引号）：{opening}")
        if is_last and brand.get("ending_enabled") and brand.get("auto_apply_ending"):
            ending = _render(brand.get("ending_template") or "")
            if ending:
                lines.append(f"- 固定结尾（必须原样作为本章最后一段）：{ending}")
        if is_last and brand.get("signature_enabled"):
            signature = _render(brand.get("signature_template") or "")
            if signature:
                lines.append(f"- 作者签名（只在全文最末尾出现一次）：{signature}")
        return lines


def build_writing_context(
    config: dict,
    *,
    mode: str = "creative",
    platform: str = "generic",
    article_type: str = "",
    narrative_type: str = "",
) -> WritingContext:
    """从「已解析的有效作者品牌配置」构建写作上下文（不读数据库）。"""
    config = config if isinstance(config, dict) else {}
    brand = {key: config.get(key) for key in BRAND_FIELDS}
    # author_name/author_bio 同时属于身份与品牌模板变量
    return WritingContext(
        author_profile=_pick(config, AUTHOR_PROFILE_FIELDS),
        writing_personality=_pick(config, WRITING_PERSONALITY_FIELDS),
        article_preferences=_pick(config, ARTICLE_PREFERENCE_FIELDS),
        author_brand=brand,
        mode=mode,
        platform=platform or "generic",
        article_type=normalize_article_type(article_type),
        narrative_type=narrative_type or "",
        allow_colloquial=bool(config.get("allow_colloquial")),
        structured_style=extract_explicit_style(config),
    )
