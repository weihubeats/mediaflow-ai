"""统一作者风格上下文（任务二：全流程作者风格一致）。

把既有三条风格通道（``style_context`` / ``style_rules`` / ``author_style_guidance``）
与 ``writing_context`` 的作者身份/表达个性/文章习惯聚合为单一 ``AuthorStyleContext``，
供所有「生成或改写文章」的阶段共用同一份约束。

设计原则：
- **不新建平行配置系统**：所有字段都从 ``GenerationContext`` 已有快照派生，复用
  ``resolve_effective_style`` / ``STYLE_FIELD_GUIDANCE`` / ``WritingContext`` 字段；
- **不改默认值、不改质量评分**：本模块只产出 Prompt 文本，不参与任何判定；
- **确定性、无 DB/无 IO**：同一份 ctx 在任何阶段渲染出的核心约束完全相同；
- **未配置零影响**：9 个字段全为空时渲染为空串，不污染未配置作者的老用户 Prompt。

统一字段（顺序固定，渲染稳定）：
- expression_habits        作者表达习惯
- colloquial_level         口语化程度
- paragraph_length         段落长度
- emoji_level              Emoji 使用程度
- title_habit              标题习惯
- opening_ending           开头和结尾
- opinion_expression       观点表达习惯
- technical_explanation    技术解释方式
- forbidden_expressions    禁止出现的表达方式
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mediaflow.branding.style_inheritance import resolve_effective_style
from mediaflow.branding.style_profile import STYLE_FIELD_GUIDANCE
from mediaflow.branding.writing_context import (
    ARTICLE_PREFERENCE_FIELDS,
    WRITING_PERSONALITY_FIELDS,
)
from mediaflow.pipeline.article_types import STYLE_FIELDS, normalize_style_value
from mediaflow.pipeline.context import GenerationContext
from mediaflow.style.expression_habits import render_stable_habits
from mediaflow.style.layered_config import layered_guidance_map

AUTHOR_STYLE_CONTEXT_MARKER = "【作者风格统一约束"

UNIFIED_STYLE_FIELDS: tuple[str, ...] = (
    "expression_habits",
    "colloquial_level",
    "paragraph_length",
    "emoji_level",
    "title_habit",
    "opening_ending",
    "opinion_expression",
    "technical_explanation",
    "forbidden_expressions",
)

FIELD_LABELS: dict[str, str] = {
    "expression_habits": "作者表达习惯",
    "colloquial_level": "口语化程度",
    "paragraph_length": "段落长度",
    "emoji_level": "Emoji 使用程度",
    "title_habit": "标题习惯",
    "opening_ending": "开头和结尾",
    "opinion_expression": "观点表达习惯",
    "technical_explanation": "技术解释方式",
    "forbidden_expressions": "禁止出现的表达方式",
}

# 结构化风格字段 → 统一字段的映射（确定性渲染，复用 STYLE_FIELD_GUIDANCE）
_STRUCTURED_TO_UNIFIED: dict[str, str] = {
    "colloquial_level": "colloquial_level",
    "paragraph_length_preference": "paragraph_length",
    "emoji_level": "emoji_level",
    "opinion_strength": "opinion_expression",
    "technical_simplification": "technical_explanation",
}

# 去 AI 味阶段的作者风格保护（固定五条，与文章类型/风格取值无关）
DEAI_STYLE_PRESERVATION = (
    "【去 AI 味时的作者风格保护（五项必须同时满足）】\n"
    "- 去除机械化表达：删除空洞开场/总结套话、机械对仗与万能句式"
    "（如「不是…而是…」「不仅…更是…」「本质上」「换句话说」）、填充词与强行升华；"
    "但不得因此删除有信息量的段落。\n"
    "- 不改变事实和数据：数字、代码、命令、文件路径、函数/类名、专有名词与结论边界原样保留，"
    "不新增、不删减、不改写事实与数据。\n"
    "- 不删除作者个人表达习惯：上面的表达习惯、口语化语感、观点方式与开头结尾"
    "属于作者个人风格，不得当作「AI 味」删除。\n"
    "- 不把口语化改成公文风格：口语化程度严格按上面的约束保持，"
    "不得因去 AI 味而改成书面公文腔或官方口径。\n"
    "- 不擅自改变文章立场：观点表达习惯与判断边界保持不变，"
    "不弱化、不反转、不把鲜明判断改成中立复述。"
)

# 固定的 AI 味句式红线（与用户规则合流到 forbidden_expressions，确定性、无模型调用）
_BASE_FORBIDDEN = (
    "空洞开场（「在当今…时代」）、总结套话（「总而言之/综上所述」）、"
    "机械对仗与万能句式（「不是…而是…」「不仅…更是…」「本质上」「换句话说」）、"
    "填充词（「值得注意的是/不难发现/毋庸置疑」）、无信息增量的强行升华"
)

_BOUNDARY = (
    "【边界】以上只约束表达方式，不改变事实、数字、代码、路径、结论与文章立场；"
    "改写/润色/修订/去 AI 味阶段同样生效，风格冲突时以事实与证据边界为先。"
)


@dataclass(frozen=True)
class AuthorStyleContext:
    """一份 stage 无关的作者风格约束；字段为已渲染的可执行文本（空串表示该维度未配置）。"""

    expression_habits: str = ""
    colloquial_level: str = ""
    paragraph_length: str = ""
    emoji_level: str = ""
    title_habit: str = ""
    opening_ending: str = ""
    opinion_expression: str = ""
    technical_explanation: str = ""
    forbidden_expressions: str = ""

    def is_empty(self) -> bool:
        return not any(getattr(self, name) for name in UNIFIED_STYLE_FIELDS)

    def render_core(self) -> str:
        """渲染 9 个统一字段的核心块；同一 ctx 在任何阶段返回完全一致的字符串。"""
        if self.is_empty():
            return ""
        lines = [AUTHOR_STYLE_CONTEXT_MARKER + "（全流程一致；改写/润色/修订/去 AI 味时同样生效）】"]
        for name in UNIFIED_STYLE_FIELDS:
            value = getattr(self, name)
            if value:
                lines.append(f"- {FIELD_LABELS[name]}：{value}")
        lines.append(_BOUNDARY)
        return "\n".join(lines)

    def render(self, *, stage: str = "") -> str:
        """核心块 + 阶段专属附录；deai 阶段追加五项作者风格保护。"""
        core = self.render_core()
        if not core:
            return ""
        if stage == "deai":
            return core + "\n\n" + DEAI_STYLE_PRESERVATION
        return core


def effective_style_from_ctx(ctx: GenerationContext) -> dict[str, Any]:
    """复用运行快照的 resolve 结果；快照缺失时按类型基线 + 作者显式配置重算。

    本函数与 ``stages._effective_style_for_ctx`` 共用同一实现，避免两条链路口径漂移。
    """
    stored = ctx.effective_style if isinstance(ctx.effective_style, dict) else {}
    if isinstance(stored.get("effective_style"), dict):
        return stored
    if stored:
        return {"effective_style": dict(stored), "sources": {}}
    config: dict[str, Any] = {}
    if ctx.writing_context is not None and ctx.writing_context.structured_style:
        config = dict(ctx.writing_context.structured_style)
    elif isinstance(ctx.author_brand, dict) and ctx.author_brand:
        config = dict(ctx.author_brand)
    return resolve_effective_style(
        config,
        article_type=ctx.article_type,
        platform=ctx.platform,
        mode=ctx.mode,
    )


def _effective_values(effective: dict[str, Any]) -> dict[str, str]:
    source = effective.get("effective_style")
    if not isinstance(source, dict):
        source = effective.get("values") if isinstance(effective.get("values"), dict) else effective
    values: dict[str, str] = {}
    for field_name in STYLE_FIELDS:
        value = normalize_style_value(field_name, source.get(field_name))
        if value:
            values[field_name] = value
    return values


def _guidance(field_name: str, value: str) -> str:
    return STYLE_FIELD_GUIDANCE.get(field_name, {}).get(value, f"{field_name}：{value}")


def _pick_from_brand(ctx: GenerationContext, key: str) -> str:
    """writing_context 快照缺失时，回退到 author_brand 同名字段（与风格继承回退口径一致）。"""
    brand = ctx.author_brand if isinstance(ctx.author_brand, dict) else {}
    return str(brand.get(key) or "").strip()


def _pick_personality(ctx: GenerationContext, keys: tuple[str, ...]) -> list[str]:
    labels = dict(WRITING_PERSONALITY_FIELDS)
    personality = ctx.writing_context.writing_personality if ctx.writing_context else {}
    lines: list[str] = []
    for key in keys:
        value = str(personality.get(key) or "").strip() or _pick_from_brand(ctx, key)
        if value:
            lines.append(f"{labels.get(key, key)}：{value}")
    return lines


def _pick_preference(ctx: GenerationContext, keys: tuple[str, ...]) -> list[str]:
    labels = dict(ARTICLE_PREFERENCE_FIELDS)
    preferences = ctx.writing_context.article_preferences if ctx.writing_context else {}
    lines: list[str] = []
    for key in keys:
        value = str(preferences.get(key) or "").strip() or _pick_from_brand(ctx, key)
        if value:
            lines.append(f"{labels.get(key, key)}：{value}")
    return lines


def build_author_style_context(ctx: GenerationContext) -> AuthorStyleContext:
    """从 ctx 已有数据构建统一作者风格上下文（纯函数，不改配置、不查库）。"""
    resolved = effective_style_from_ctx(ctx)
    values = _effective_values(resolved)
    layered = resolved.get("layered_style") if isinstance(resolved, dict) else {}
    layered_text = layered_guidance_map(layered)

    # 1) 结构化风格字段 → 统一字段（复用现有可执行指引文案）
    buckets: dict[str, list[str]] = {name: [] for name in UNIFIED_STYLE_FIELDS}
    for field_name, unified_name in _STRUCTURED_TO_UNIFIED.items():
        value = values.get(field_name)
        if value:
            buckets[unified_name].append(_guidance(field_name, value))

    # 1b) 独立分层配置：把可配置的表达/结构要求合流到既有 9 个统一字段，
    #     不新增字段、不改变各阶段 Prompt 契约。
    def _layered(field_name: str, prefix: str = "") -> str:
        value = str(layered_text.get(field_name) or "").strip()
        if not value:
            return ""
        return f"{prefix}{value[:400]}" if prefix else value[:400]

    for field_name, unified_name in (
        ("title", "title_habit"),
        ("subheading", "title_habit"),
        ("opening", "opening_ending"),
        ("ending", "opening_ending"),
        ("tone", "expression_habits"),
        ("paragraph", "paragraph_length"),
        ("content_order", "expression_habits"),
        ("onboarding", "technical_explanation"),
    ):
        text = _layered(field_name)
        if text:
            buckets[unified_name].append(text)
    emoji_max = layered.get("emoji_max") if isinstance(layered, dict) else None
    if emoji_max:
        buckets["emoji_level"].append(f"整篇 Emoji 上限：{int(emoji_max)} 个")
    for field_name in ("user_rules", "learned_rules"):
        text = _layered(field_name, prefix="用户手动规则：" if field_name == "user_rules" else "范文学习规则：")
        if text:
            buckets["expression_habits"].append(text)
    citation = _layered("citation", prefix="引用格式约束：")
    if citation:
        buckets["forbidden_expressions"].append(citation)

    # 2) 标题习惯：标题风格 + 小标题风格 + 作者标题偏好
    for field_name in ("title_style_preference", "heading_style"):
        value = values.get(field_name)
        if value:
            buckets["title_habit"].append(_guidance(field_name, value))
    buckets["title_habit"].extend(_pick_preference(ctx, ("title_preference", "heading_style")))

    # 3) 作者表达习惯：写作个性 + 多篇终稿稳定习惯 + 历史风格画像（限长）
    buckets["expression_habits"].extend(
        _pick_personality(ctx, ("tone", "first_person_style", "organization_style"))
    )
    habits = render_stable_habits(list(ctx.style_stable_habits or []))
    if habits:
        buckets["expression_habits"].append(habits)
    style_context = (ctx.style_context or "").strip()
    if style_context:
        buckets["expression_habits"].append("历史风格画像：" + style_context[:600])

    # 4) 开头和结尾：只放作者的「习惯」取向。
    #    固定的品牌开头/结尾/签名带章节位置语义（仅首章/末章），由 writing_context.render()
    #    按 section_index 注入；统一上下文是 stage 无关的，不带这些位置化模板，
    #    否则会让每一章、每个改写阶段都误以为要插入开头/签名。
    buckets["opening_ending"].extend(_pick_preference(ctx, ("opening_habit", "ending_habit")))

    # 5) 观点表达习惯 / 技术解释方式：写作个性补充（与结构化字段合流）
    buckets["opinion_expression"].extend(
        _pick_personality(ctx, ("opinion_style", "judgment_tendency", "opinion_formation"))
    )
    buckets["technical_explanation"].extend(
        _pick_personality(ctx, ("technical_depth", "technical_focus"))
    )

    def _join(name: str) -> str:
        items = [item.strip() for item in buckets.get(name, []) if item and item.strip()]
        # 去重保序，避免同一约束在核心块重复出现
        return "；".join(dict.fromkeys(items))

    # 6) 禁止出现的表达方式：用户自定义规则 + 固定 AI 味红线。
    #    仅当作者确实配置了风格（其余 8 项任一非空）时才附带通用 AI 味红线，
    #    保证「未配置零影响」；deai 模板自身已有完整清单，不依赖此字段。
    rules = (ctx.style_rules or "").strip()
    forbidden_parts: list[str] = []
    if rules:
        forbidden_parts.append("用户自定义禁止项：" + rules[:800])
    if ctx.mode == "faithful":
        forbidden_parts.append(
            "忠实模式红线：不得添加作者身份介绍/开头结尾套话/签名，不得虚构个人经历，"
            "个人风格只能影响语言表达，不得改变原文技术含义"
        )
    any_configured = any(_join(name) for name in UNIFIED_STYLE_FIELDS if name != "forbidden_expressions")
    if any_configured:
        forbidden_parts.insert(0, _BASE_FORBIDDEN)
    buckets["forbidden_expressions"] = forbidden_parts

    return AuthorStyleContext(**{name: _join(name) for name in UNIFIED_STYLE_FIELDS})


def build_author_style_text(ctx: GenerationContext, *, stage: str = "") -> str:
    """一步构建并渲染；供 stages 直接注入 PromptManager.render。"""
    return build_author_style_context(ctx).render(stage=stage)


__all__ = [
    "AUTHOR_STYLE_CONTEXT_MARKER",
    "UNIFIED_STYLE_FIELDS",
    "FIELD_LABELS",
    "DEAI_STYLE_PRESERVATION",
    "AuthorStyleContext",
    "effective_style_from_ctx",
    "build_author_style_context",
    "build_author_style_text",
]
