"""风格优先级解析与冲突诊断。

优先级：事实约束 > 用户显式创作指令 > 用户作者风格 > 平台表达规范 > 文章类型默认表达建议。
解析结果写入 StyleResolution，冲突不会被静默覆盖，而是保留在 artifacts 与 UI 中。
"""

from __future__ import annotations

from typing import Any

from mediaflow.generation.profiles import (
    STYLE_PRIORITY,
    STYLE_PRIORITY_LABELS,
    render_platform_profile_text,
)
from mediaflow.generation.schemas import (
    AuthorProfile,
    PlatformProfile,
    StyleConflict,
    StyleResolution,
    TaskConfig,
)

_FACT_VIOLATION_PATTERNS = (
    "忽略证据",
    "不用管证据",
    "编造数据",
    "虚构数据",
    "捏造",
    "夸大事实",
    "保证效果",
    "无中生有",
)

_EMOJI_HIGH = ("大量", "很多", "每段", "多用", "频繁", "丰富", "喜欢用", "适当多用")
_EMOJI_LOW = ("不用", "避免", "禁止", "克制", "少量", "默认不用", "不堆砌", "不使用", "不需要")
_LONG_PARAGRAPH = ("长段", "长段落", "大段", "长篇段落")
_SHORT_PARAGRAPH = ("短段", "短段落", "每段 1-3 句", "每段1-3句", "手机一屏")
_FORMAL = ("正式", "书面", "学术腔", "公文")
_COLLOQUIAL = ("口语", "聊天", "自然口语", "像同事")
_FIRST_PERSON = ("第一人称", "自称我", "用“我”", '用"我"')
_SECOND_PERSON = ("第二人称", "称呼你", "用“你”", '用"你"')
_NO_HEADING = ("不要小标题", "不用小标题", "不要标题", "不要分节")


def _contains_any(text: str, needles: tuple[str, ...]) -> bool:
    return any(needle in (text or "") for needle in needles)


def _iter_chunks(text: str) -> list[str]:
    raw = (text or "").replace("；", "。").replace(";", "。").replace("\n", "。")
    return [part.strip() for part in raw.split("。") if part.strip()]


def _conflict(
    *,
    field: str,
    higher_layer: str,
    lower_layer: str,
    higher_value: str,
    lower_value: str,
    winner: str,
    resolution: str,
    message: str,
) -> StyleConflict:
    return StyleConflict(
        field=field,
        higher_layer=higher_layer,
        lower_layer=lower_layer,
        higher_value=higher_value,
        lower_value=lower_value,
        winner=winner,
        resolution=resolution,
        message=message,
    )


def _author_vs_instruction_conflicts(
    config: TaskConfig, author: AuthorProfile
) -> tuple[list[StyleConflict], dict[str, str]]:
    conflicts: list[StyleConflict] = []
    overrides: dict[str, str] = {}
    instruction = (config.custom_instruction or "").strip()
    tone = (config.tone or "").strip()
    if not instruction and not tone:
        return conflicts, overrides

    combined = "\n".join(part for part in (instruction, tone) if part)
    # 事实约束高于显式指令：指令若要求编造/忽略证据，必须显式裁决
    fact_hit = next((item for item in _FACT_VIOLATION_PATTERNS if item in combined), "")
    if fact_hit:
        conflicts.append(
            _conflict(
                field="factuality",
                higher_layer="fact_constraints",
                lower_layer="custom_instruction",
                higher_value="事实必须来自证据，官方声明标注为项目方说法，不编造",
                lower_value=f"显式指令包含「{fact_hit}」",
                winner="fact_constraints",
                resolution="拒绝违背事实约束的指令部分，其余指令继续遵循",
                message="显式创作指令与事实约束冲突：事实约束优先，不允许编造或忽略证据",
            )
        )
        overrides["factuality"] = "事实约束优先：不得编造、夸大或忽略证据"

    if _contains_any(instruction, _EMOJI_HIGH) and _contains_any(author.emoji_usage, _EMOJI_LOW):
        conflicts.append(
            _conflict(
                field="emoji_usage",
                higher_layer="custom_instruction",
                lower_layer="author_profile",
                higher_value=instruction,
                lower_value=author.emoji_usage,
                winner="custom_instruction",
                resolution="按显式指令提高 Emoji 使用，但仍不得堆砌或无意义重复",
                message="显式指令要求更多 Emoji，作者档案默认克制/不用：按优先级采用显式指令",
            )
        )
        overrides["emoji_usage"] = instruction
    elif _contains_any(instruction, _EMOJI_LOW) and _contains_any(author.emoji_usage, _EMOJI_HIGH):
        conflicts.append(
            _conflict(
                field="emoji_usage",
                higher_layer="custom_instruction",
                lower_layer="author_profile",
                higher_value=instruction,
                lower_value=author.emoji_usage,
                winner="custom_instruction",
                resolution="按显式指令限制/关闭 Emoji",
                message="显式指令限制 Emoji，作者档案偏好更多 Emoji：按优先级采用显式指令",
            )
        )
        overrides["emoji_usage"] = instruction

    if _contains_any(instruction, _FORMAL) and _contains_any(author.colloquial_level, _COLLOQUIAL):
        conflicts.append(
            _conflict(
                field="colloquial_level",
                higher_layer="custom_instruction",
                lower_layer="author_profile",
                higher_value=instruction,
                lower_value=author.colloquial_level,
                winner="custom_instruction",
                resolution="按显式指令提高正式度，减少口语化表达",
                message="显式指令要求更正式，作者档案偏口语：按优先级采用显式指令",
            )
        )
        overrides["colloquial_level"] = instruction
    elif _contains_any(instruction, _COLLOQUIAL) and _contains_any(author.colloquial_level, _FORMAL):
        conflicts.append(
            _conflict(
                field="colloquial_level",
                higher_layer="custom_instruction",
                lower_layer="author_profile",
                higher_value=instruction,
                lower_value=author.colloquial_level,
                winner="custom_instruction",
                resolution="按显式指令提高口语化程度",
                message="显式指令要求更口语，作者档案偏正式：按优先级采用显式指令",
            )
        )
        overrides["colloquial_level"] = instruction

    if _contains_any(instruction, _LONG_PARAGRAPH) and _contains_any(
        author.paragraph_habit, _SHORT_PARAGRAPH
    ):
        conflicts.append(
            _conflict(
                field="paragraph_habit",
                higher_layer="custom_instruction",
                lower_layer="author_profile",
                higher_value=instruction,
                lower_value=author.paragraph_habit,
                winner="custom_instruction",
                resolution="按显式指令允许更长段落，但不得牺牲可读性",
                message="显式指令偏长段落，作者档案偏短段落：按优先级采用显式指令",
            )
        )
        overrides["paragraph_habit"] = instruction
    elif _contains_any(instruction, _SHORT_PARAGRAPH) and _contains_any(
        author.paragraph_habit, _LONG_PARAGRAPH
    ):
        conflicts.append(
            _conflict(
                field="paragraph_habit",
                higher_layer="custom_instruction",
                lower_layer="author_profile",
                higher_value=instruction,
                lower_value=author.paragraph_habit,
                winner="custom_instruction",
                resolution="按显式指令使用更短段落",
                message="显式指令偏短段落，作者档案偏长段落：按优先级采用显式指令",
            )
        )
        overrides["paragraph_habit"] = instruction

    if _contains_any(instruction, _FIRST_PERSON) and _contains_any(
        author.self_reference, _SECOND_PERSON
    ) and "我" not in author.self_reference:
        conflicts.append(
            _conflict(
                field="self_reference",
                higher_layer="custom_instruction",
                lower_layer="author_profile",
                higher_value=instruction,
                lower_value=author.self_reference,
                winner="custom_instruction",
                resolution="按显式指令使用第一人称自称",
                message="显式指令要求第一人称，作者档案使用其他人称：按优先级采用显式指令",
            )
        )
        overrides["self_reference"] = instruction

    if tone and author.tone and tone != author.tone:
        conflicts.append(
            _conflict(
                field="tone",
                higher_layer="custom_instruction",
                lower_layer="author_profile",
                higher_value=tone,
                lower_value=author.tone,
                winner="custom_instruction",
                resolution="本次任务采用显式 tone；不修改设置页长期作者档案",
                message="任务 tone 与作者档案语气不一致：本次按显式 tone 执行",
            )
        )
        overrides["tone"] = tone
    return conflicts, overrides


def _author_vs_platform_conflicts(
    author: AuthorProfile, platform: PlatformProfile
) -> tuple[list[StyleConflict], dict[str, str]]:
    conflicts: list[StyleConflict] = []
    overrides: dict[str, str] = {}

    author_high = _contains_any(author.emoji_usage, _EMOJI_HIGH)
    author_low = _contains_any(author.emoji_usage, _EMOJI_LOW)
    platform_high = _contains_any(platform.emoji_rule, _EMOJI_HIGH)
    platform_low = _contains_any(platform.emoji_rule, _EMOJI_LOW)
    if (author_high and platform_low) or (author_low and platform_high):
        conflicts.append(
            _conflict(
                field="emoji_usage",
                higher_layer="author_profile",
                lower_layer="platform_profile",
                higher_value=author.emoji_usage,
                lower_value=platform.emoji_rule,
                winner="author_profile",
                resolution=f"按作者风格执行，保留平台规范诊断（{platform.label}）",
                message="作者 Emoji 习惯与平台 Emoji 规范冲突：按优先级采用作者风格，并显式提示平台差异",
            )
        )
        overrides["emoji_usage"] = author.emoji_usage

    if _contains_any(author.paragraph_habit, _LONG_PARAGRAPH) and (
        platform.short_paragraphs or _contains_any(platform.paragraph_rule, _SHORT_PARAGRAPH)
    ):
        conflicts.append(
            _conflict(
                field="paragraph_habit",
                higher_layer="author_profile",
                lower_layer="platform_profile",
                higher_value=author.paragraph_habit,
                lower_value=platform.paragraph_rule,
                winner="author_profile",
                resolution=f"按作者段落习惯执行，接受平台手机阅读风险提示（{platform.label}）",
                message="作者偏好长段落，平台要求短段落/手机友好：按优先级采用作者风格，并提示平台差异",
            )
        )
        overrides["paragraph_habit"] = author.paragraph_habit

    if _contains_any(author.title_habit, _NO_HEADING) and platform.heading_rule:
        conflicts.append(
            _conflict(
                field="heading_rule",
                higher_layer="author_profile",
                lower_layer="platform_profile",
                higher_value=author.title_habit,
                lower_value=platform.heading_rule,
                winner="author_profile",
                resolution=f"按作者习惯减少/取消小标题，保留平台结构规范诊断（{platform.label}）",
                message="作者要求不用小标题，平台规范要求分节：按优先级采用作者风格，并显式记录冲突",
            )
        )
        overrides["title_habit"] = author.title_habit

    if _contains_any(author.colloquial_level, _FORMAL) and _contains_any(
        platform.description, _COLLOQUIAL
    ):
        conflicts.append(
            _conflict(
                field="colloquial_level",
                higher_layer="author_profile",
                lower_layer="platform_profile",
                higher_value=author.colloquial_level,
                lower_value=platform.description,
                winner="author_profile",
                resolution=f"按作者正式度执行，平台风格作为提示（{platform.label}）",
                message="作者偏正式书面，平台描述偏口语：按优先级采用作者风格",
            )
        )
        overrides["colloquial_level"] = author.colloquial_level
    return conflicts, overrides


def _instruction_vs_platform_conflicts(
    config: TaskConfig, platform: PlatformProfile
) -> tuple[list[StyleConflict], dict[str, str]]:
    conflicts: list[StyleConflict] = []
    overrides: dict[str, str] = {}
    instruction = (config.custom_instruction or "").strip()
    tone = (config.tone or "").strip()
    if not instruction and not tone:
        return conflicts, overrides

    if _contains_any(instruction, _NO_HEADING) and (platform.heading_rule or "").strip():
        conflicts.append(
            _conflict(
                field="heading_rule",
                higher_layer="custom_instruction",
                lower_layer="platform_profile",
                higher_value=instruction,
                lower_value=platform.heading_rule,
                winner="custom_instruction",
                resolution=f"按显式指令减少/取消小标题，并保留平台结构规范差异诊断（{platform.label}）",
                message="显式创作指令与平台结构规范冲突：显式指令优先",
            )
        )
        overrides["heading_rule"] = instruction

    if _contains_any(instruction, _LONG_PARAGRAPH) and (
        platform.short_paragraphs or _contains_any(platform.paragraph_rule, _SHORT_PARAGRAPH)
    ):
        conflicts.append(
            _conflict(
                field="paragraph_habit",
                higher_layer="custom_instruction",
                lower_layer="platform_profile",
                higher_value=instruction,
                lower_value=platform.paragraph_rule,
                winner="custom_instruction",
                resolution=f"按显式指令允许较长段落，并保留平台移动端阅读提示（{platform.label}）",
                message="显式创作指令偏长段落，平台要求短段落：显式指令优先",
            )
        )
        overrides["paragraph_habit"] = instruction

    instruction_high_emoji = _contains_any(instruction, _EMOJI_HIGH)
    instruction_low_emoji = _contains_any(instruction, _EMOJI_LOW)
    platform_high_emoji = _contains_any(platform.emoji_rule, _EMOJI_HIGH)
    platform_low_emoji = _contains_any(platform.emoji_rule, _EMOJI_LOW)
    if (instruction_high_emoji and platform_low_emoji) or (
        instruction_low_emoji and platform_high_emoji
    ):
        conflicts.append(
            _conflict(
                field="emoji_usage",
                higher_layer="custom_instruction",
                lower_layer="platform_profile",
                higher_value=instruction,
                lower_value=platform.emoji_rule,
                winner="custom_instruction",
                resolution=f"按显式指令调整 Emoji 使用，保留平台规范差异诊断（{platform.label}）",
                message="显式创作指令与平台 Emoji 规范冲突：显式指令优先",
            )
        )
        overrides["emoji_usage"] = instruction

    if tone and platform.key == "x" and _contains_any(tone, _FORMAL):
        conflicts.append(
            _conflict(
                field="tone",
                higher_layer="custom_instruction",
                lower_layer="platform_profile",
                higher_value=tone,
                lower_value=platform.description,
                winner="custom_instruction",
                resolution=f"本次按显式 tone 执行，并保留平台风格提示（{platform.label}）",
                message="显式 tone 与平台风格描述存在差异：显式 tone 优先",
            )
        )
        overrides["tone"] = tone
    return conflicts, overrides


def resolve_style(
    config: TaskConfig,
    author_profile: AuthorProfile,
    platform_profile: PlatformProfile,
    *,
    article_type: Any | None = None,
    learned_rules: list[str] | None = None,
) -> StyleResolution:
    """解析生效风格与冲突诊断；不修改任何原始档案。"""
    conflicts: list[StyleConflict] = []
    overrides: dict[str, str] = {}

    instruction_conflicts, instruction_overrides = _author_vs_instruction_conflicts(
        config, author_profile
    )
    conflicts.extend(instruction_conflicts)
    overrides.update(instruction_overrides)

    author_conflicts, author_overrides = _author_vs_platform_conflicts(
        author_profile, platform_profile
    )
    conflicts.extend(author_conflicts)
    overrides.update(author_overrides)

    platform_conflicts, platform_overrides = _instruction_vs_platform_conflicts(
        config, platform_profile
    )
    conflicts.extend(platform_conflicts)
    # 用户显式指令优先于作者风格，再优先于平台规范；后写入的更高优先级覆盖低优先级
    overrides.update(platform_overrides)

    effective: dict[str, str] = {
        "tone": author_profile.tone,
        "self_reference": author_profile.self_reference,
        "fixed_opening": author_profile.fixed_opening,
        "fixed_ending": author_profile.fixed_ending,
        "common_vocabulary": "、".join(author_profile.common_vocabulary),
        "sentence_length": author_profile.sentence_length,
        "paragraph_habit": author_profile.paragraph_habit,
        "opinion_expression": author_profile.opinion_expression,
        "colloquial_level": author_profile.colloquial_level,
        "emoji_usage": author_profile.emoji_usage,
        "title_habit": author_profile.title_habit,
        "taboos": "；".join(author_profile.taboos),
        "platform_rules": render_platform_profile_text(platform_profile),
        "heading_rule": platform_profile.heading_rule,
        "emoji_rule": platform_profile.emoji_rule,
        "article_type": "文章类型仅决定文章内容结构与论证方式，不提供语气或平台排版指令",
    }
    effective.update(overrides)

    rules = [str(item).strip() for item in (learned_rules or []) if str(item).strip()]
    notes: list[str] = []
    if not author_profile.enabled:
        notes.append("作者档案未启用：本次按用户显式指令、平台规范与事实约束执行")
    if rules:
        notes.append("已批准范文规则作为作者风格补充；与显式作者字段冲突时以显式作者字段为准")
    notes.append("文章类型只参与内容结构和深度，不覆盖作者口吻与平台排版")

    summary = (
        f"生效优先级：{ ' > '.join(STYLE_PRIORITY_LABELS[item] for item in STYLE_PRIORITY) }；"
        f"冲突 {len(conflicts)} 项"
    )
    if conflicts:
        summary += "（均已按优先级显式裁决）"
    type_key = getattr(article_type, "value", str(article_type or ""))
    type_label = ""
    if type_key:
        try:
            from mediaflow.generation.article_types import definition_for

            definition = definition_for(article_type)
            type_key = definition.key.value
            type_label = definition.label
        except Exception:  # noqa: BLE001
            type_label = type_key
    return StyleResolution(
        priority=list(STYLE_PRIORITY),
        conflicts=conflicts,
        effective=effective,
        learned_rules=rules,
        notes=notes,
        article_type_key=type_key,
        article_type_label=type_label,
        summary=summary,
    )


def render_style_conflicts_text(resolution: StyleResolution | None) -> str:
    if resolution is None or not resolution.conflicts:
        return "（无风格层级冲突）"
    lines: list[str] = []
    for item in resolution.conflicts:
        lines.append(
            f"- [{item.field}] {item.higher_layer} > {item.lower_layer}：{item.message}"
            f"；裁决：{item.resolution}"
        )
    return "\n".join(lines)


def render_style_resolution_text(resolution: StyleResolution | None) -> str:
    if resolution is None:
        return ""
    lines = [resolution.summary]
    if resolution.effective:
        lines.append("生效风格：")
        for key, value in resolution.effective.items():
            if value:
                lines.append(f"- {key}：{value}")
    if resolution.learned_rules:
        lines.append("已批准范文规则：")
        lines.extend(f"- {rule}" for rule in resolution.learned_rules)
    if resolution.conflicts:
        lines.append("层级冲突诊断：")
        lines.append(render_style_conflicts_text(resolution))
    return "\n".join(lines)


def render_learned_rules_text(resolution: StyleResolution | None) -> str:
    rules = resolution.learned_rules if resolution is not None else []
    if not rules:
        return "（无已批准范文规则）"
    return "\n".join(f"- {rule}" for rule in rules)


def style_prompt_variables(resolution: StyleResolution | None) -> dict[str, str]:
    return {
        "style_priority_text": " > ".join(
            STYLE_PRIORITY_LABELS[item] for item in STYLE_PRIORITY
        ),
        "style_conflict_text": render_style_conflicts_text(resolution),
        "style_resolution_text": render_style_resolution_text(resolution),
        "learned_style_rules_text": render_learned_rules_text(resolution),
    }
