"""创作配置模板、重新生成配置差异/预检与 Run 配置快照。

所有逻辑只读取/计算配置，不调用 AI、不修改生成任务；
重新生成预检与真正的任务创建共用本模块，保证「预览看到的差异/告警」就是新任务的有效配置。
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError, ValidationError
from mediaflow.generation.article_types import (
    DEFAULT_ARTICLE_TYPE,
    definition_for,
)
from mediaflow.generation.models import CreationTemplate
from mediaflow.generation.profiles import (
    SETTING_PLATFORM_PROFILES,
    author_profile_has_content,
    platform_profile_for,
    profile_from_settings,
)
from mediaflow.generation.schemas import AuthorProfile, TaskConfig
from mediaflow.generation.style_resolver import resolve_style
from mediaflow.services.settings_service import SettingsService

REGEN_MODE_INHERIT = "inherit"
REGEN_MODE_RECONFIGURE = "reconfigure"
REGEN_MODES = (REGEN_MODE_INHERIT, REGEN_MODE_RECONFIGURE)

TASK_CONFIG_KEYS: tuple[str, ...] = tuple(TaskConfig.model_fields)
EDITABLE_CONFIG_KEYS: tuple[str, ...] = tuple(
    key
    for key in TASK_CONFIG_KEYS
    if key
    not in {
        "article_id",  # 写回文章由原 Run 绑定，不通过创作配置修改
        "experiment_id",
        "experiment_variable",
        "experiment_arm",
        "experiment_value",
    }
)
EXPLICIT_KEYS: tuple[str, ...] = (
    "source_ids",
    "manual_title",
    "manual_text",
    "platform",
    "article_type",
    "target_audience",
    "content_goal",
    "target_words",
    "tone",
    "author_profile",
    "custom_instruction",
    "model",
    "model_parameters",
    "prompt_overrides",
)

DEFAULT_MODEL_PARAMETERS: dict[str, Any] = {
    "max_tokens": 8192,
    "temperature": 0.4,
    "disable_thinking": False,
}

FIELD_GROUPS: dict[str, str] = {
    "article_type": "structure",
    "target_words": "structure",
    "platform": "platform",
    "target_audience": "audience",
    "content_goal": "goal",
    "tone": "style",
    "author_profile": "style",
    "custom_instruction": "instruction",
    "model": "model",
    "model_parameters": "model",
    "source_ids": "material",
    "manual_text": "material",
    "manual_title": "material",
}

FIELD_LABELS: dict[str, str] = {
    "article_type": "文章类型",
    "target_words": "目标字数",
    "platform": "发布平台",
    "target_audience": "目标读者",
    "content_goal": "内容目标",
    "tone": "语气",
    "author_profile": "作者风格",
    "custom_instruction": "额外指令",
    "model": "模型",
    "model_parameters": "模型参数",
    "source_ids": "素材来源",
    "manual_text": "手动素材",
    "manual_title": "素材标题",
    "prompt_overrides": "Prompt 覆盖",
}

# 平台适配矩阵：平台负责排版与阅读节奏，文章类型负责内容结构。
PLATFORM_TYPE_FIT: dict[str, set[str]] = {
    "wechat": {
        "project_recommendation",
        "project_introduction",
        "technical_tutorial",
        "deep_analysis",
        "news_commentary",
        "comparison",
        "summary",
    },
    "zhihu": {
        "project_recommendation",
        "project_introduction",
        "technical_tutorial",
        "deep_analysis",
        "comparison",
        "summary",
    },
    "wordpress": {
        "project_recommendation",
        "project_introduction",
        "technical_tutorial",
        "deep_analysis",
        "news_commentary",
        "comparison",
        "summary",
    },
    "markdown_blog": {
        "project_recommendation",
        "project_introduction",
        "technical_tutorial",
        "deep_analysis",
        "news_commentary",
        "comparison",
        "summary",
    },
    "x": {"news_commentary", "summary", "hot_take", "opinion_commentary"},
    "twitter": {"news_commentary", "summary", "hot_take", "opinion_commentary"},
    "generic": {
        "project_recommendation",
        "project_introduction",
        "technical_tutorial",
        "deep_analysis",
        "news_commentary",
        "comparison",
        "summary",
    },
}

REQUIRED_PROMPT_KEYS: tuple[str, ...] = (
    "gen_research_analysis",
    "gen_angle_planning",
    "gen_editorial_brief",
    "gen_outline_generation",
    "gen_title_planning",
    "gen_article_drafting",
    "gen_editorial_revision",
    "gen_quick_take_rewrite",
    "gen_factual_validation",
    "gen_editorial_quality",
    "gen_platform_quality",
    "gen_quality_fix",
    "gen_title_finalization",
)

BUILTIN_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "builtin-wechat-project-recommendation",
        "name": "微信公众号项目推荐",
        "description": "1500 字公众号项目推荐：高口语化、短段落、场景型标题与明确推荐结论。",
        "builtin": True,
        "config": {
            "article_type": "project_recommendation",
            "platform": "wechat",
            "target_words": 1500,
            "target_audience": "希望快速判断项目是否值得尝试的开发者",
            "content_goal": "让读者在 3 分钟内判断项目价值、适用人群和上手路径",
            "tone": "自然口语、直接、有判断",
            "author_profile": {
                "enabled": True,
                "colloquial_level": "高：像资深开发者面对面讲解，避免书面腔",
                "paragraph_habit": "短段落：每段 1-2 句，适合手机一屏阅读",
                "title_habit": "场景型标题：用读者熟悉的场景和问题切入",
                "opinion_expression": "明确给出推荐结论，同时说明适用边界与局限",
            },
            "custom_instruction": "面向公众号移动端阅读，先给场景和结论，再给证据与上手路径；明确推荐或不推荐结论。",
        },
    },
    {
        "id": "builtin-wechat-deep-analysis",
        "name": "微信公众号技术深度分析",
        "description": "3000 字公众号深度分析：技术细节优先、保留证据链、技术解释充分。",
        "builtin": True,
        "config": {
            "article_type": "deep_analysis",
            "platform": "wechat",
            "target_words": 3000,
            "target_audience": "有工程背景、关注实现原理与取舍的开发者",
            "content_goal": "沿证据链解释技术如何工作、为什么这样设计以及边界在哪里",
            "tone": "专业、克制、以证据为中心",
            "author_profile": {
                "enabled": True,
                "colloquial_level": "中等：专业但易读，避免学术腔与公文腔",
                "paragraph_habit": "短到中等段落：复杂推导拆段，每段只讲一个要点",
                "title_habit": "信息型标题：直接表达技术判断与关键问题",
                "opinion_expression": "先给判断，再给证据链、源码依据和适用边界",
            },
            "custom_instruction": "技术细节优先，保留完整证据链，关键机制做充分技术解释；区分项目方声称与已验证事实。",
        },
    },
)

_BUILTIN_BY_ID = {item["id"]: item for item in BUILTIN_TEMPLATES}


def _utcnow_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def task_config_public(config: TaskConfig | dict[str, Any]) -> dict[str, Any]:
    """前端/快照可见的创作配置（隐藏 article_id 等运行内部字段）。"""
    data = config.model_dump(mode="json") if isinstance(config, TaskConfig) else dict(config)
    keys = (
        "article_type",
        "platform",
        "target_words",
        "target_audience",
        "content_goal",
        "tone",
        "author_profile",
        "custom_instruction",
        "model",
        "model_parameters",
        "source_ids",
        "manual_text",
        "manual_title",
    )
    return {key: data.get(key) for key in keys}


def _raw_config_values(config: TaskConfig | dict[str, Any] | None) -> dict[str, Any]:
    if config is None:
        return {}
    if isinstance(config, TaskConfig):
        data = config.model_dump(mode="json")
    else:
        data = dict(config)
    return {key: data.get(key) for key in TASK_CONFIG_KEYS if key in data}


def _author_profile_effective(
    raw: AuthorProfile | dict[str, Any] | None,
) -> dict[str, Any]:
    if isinstance(raw, AuthorProfile):
        return raw.model_dump(mode="json")
    if isinstance(raw, dict):
        return AuthorProfile.model_validate(raw).model_dump(mode="json")
    return AuthorProfile().model_dump(mode="json")


def _field_value_changed(key: str, old: TaskConfig, new: TaskConfig) -> tuple[Any, Any, bool]:
    old_data = old.model_dump(mode="json")
    new_data = new.model_dump(mode="json")
    old_value = old_data.get(key)
    new_value = new_data.get(key)
    if key == "author_profile":
        # 比较作者风格的关键表达字段，忽略未启用时的空结构差异
        important = (
            "enabled",
            "tone",
            "colloquial_level",
            "paragraph_habit",
            "title_habit",
            "opinion_expression",
            "sentence_length",
            "emoji_usage",
            "name",
            "fixed_opening",
            "fixed_ending",
            "common_vocabulary",
            "taboos",
        )
        old_cmp = {k: old_value.get(k) for k in important} if isinstance(old_value, dict) else old_value
        new_cmp = {k: new_value.get(k) for k in important} if isinstance(new_value, dict) else new_value
        return old_cmp, new_cmp, old_cmp != new_cmp
    return old_value, new_value, old_value != new_value


def build_config_diff(old: TaskConfig, new: TaskConfig) -> dict[str, Any]:
    """生成新旧创作任务配置差异与影响说明。"""
    fields: list[dict[str, Any]] = []
    for key in EDITABLE_CONFIG_KEYS:
        if key in {"prompt_overrides"}:
            continue
        old_value, new_value, changed = _field_value_changed(key, old, new)
        if not changed:
            continue
        old_public = old.model_dump(mode="json").get(key)
        new_public = new.model_dump(mode="json").get(key)
        fields.append(
            {
                "key": key,
                "label": FIELD_LABELS.get(key, key),
                "group": FIELD_GROUPS.get(key, "other"),
                "old": old_public,
                "new": new_public,
                "old_summary": _summarize_value(key, old_public),
                "new_summary": _summarize_value(key, new_public),
            }
        )
    changed_keys = {item["key"] for item in fields}
    structure_changed = bool(changed_keys & {"article_type", "target_words"})
    style_changed = bool(
        changed_keys & {"author_profile", "tone", "platform", "article_type"}
    )
    instruction_changed = "custom_instruction" in changed_keys
    material_changed = bool(changed_keys & {"source_ids", "manual_text", "manual_title"})
    model_changed = bool(changed_keys & {"model", "model_parameters"})
    is_simple_polish = not (
        structure_changed or style_changed or material_changed or model_changed
    )
    impact_level = (
        "high"
        if structure_changed or material_changed
        else "medium"
        if style_changed or model_changed
        else "low"
    )
    if structure_changed:
        message = (
            "这次重新生成将改变文章结构和表达方式，不是简单润色："
            "文章类型或目标字数已变化，大纲、章节结构与论证方式会重新生成。"
        )
    elif style_changed:
        message = (
            "这次重新生成将改变表达方式，不是简单润色："
            "平台或作者风格已变化，成稿语气与组织方式会明显不同。"
        )
    elif instruction_changed:
        message = "这次重新生成仅修改额外创作要求，沿用原有文章结构、字数、平台与作者风格。"
    elif material_changed:
        message = "这次重新生成更换了素材，事实依据与文章内容将随之重新组织。"
    elif model_changed:
        message = "这次重新生成更换了模型或模型参数，输出质量与表达会随模型变化。"
    else:
        message = "这次重新生成沿用原有创作配置，仅按新的创作要求重新写一篇。"
    return {
        "changed_fields": fields,
        "changed_keys": sorted(changed_keys),
        "structure_changed": structure_changed,
        "style_changed": style_changed,
        "material_changed": material_changed,
        "model_changed": model_changed,
        "is_simple_polish": is_simple_polish,
        "impact_level": impact_level,
        "summary": (
            "未检测到配置差异"
            if not fields
            else f"共 {len(fields)} 项创作配置发生变化（影响级别：{impact_level}）"
        ),
        "message": message,
    }


def _summarize_value(key: str, value: Any) -> str:
    if key == "author_profile" and isinstance(value, dict):
        parts = []
        if value.get("enabled") is False:
            parts.append("已关闭作者风格")
        else:
            for field, label in (
                ("colloquial_level", "口语化"),
                ("paragraph_habit", "段落"),
                ("title_habit", "标题"),
                ("opinion_expression", "观点表达"),
                ("tone", "语气"),
            ):
                text = str(value.get(field) or "").strip()
                if text:
                    parts.append(f"{label}：{text[:36]}")
        return "；".join(parts) or "使用默认作者风格"
    if key == "model_parameters" and isinstance(value, dict):
        if not value:
            return "默认参数"
        return "；".join(f"{k}={v}" for k, v in value.items())
    if key == "source_ids" and isinstance(value, list):
        return f"{len(value)} 个来源"
    if key == "manual_text":
        return f"{len(str(value or ''))} 字手动素材"
    if key == "target_words":
        return f"{value} 字"
    if key == "article_type":
        try:
            return definition_for(str(value)).label
        except Exception:  # noqa: BLE001
            return str(value or "未设置")
    if key == "platform":
        return _platform_label(str(value or ""))
    return str(value or "未设置")


def _platform_label(platform: str) -> str:
    return {
        "wechat": "微信公众号",
        "zhihu": "知乎",
        "wordpress": "WordPress",
        "markdown_blog": "Markdown 博客",
        "x": "X / Twitter",
        "twitter": "X / Twitter",
        "generic": "通用 Markdown",
        "local_markdown": "本地 Markdown",
    }.get(platform, platform or "未设置")


def _check(
    checks: list[dict[str, Any]],
    key: str,
    label: str,
    status: str,
    message: str,
    suggestion: str = "",
) -> None:
    checks.append(
        {
            "key": key,
            "label": label,
            "status": status,
            "message": message,
            "suggestion": suggestion,
        }
    )


async def build_preflight(
    config: TaskConfig,
    *,
    settings_service: SettingsService,
    prompt_store: Any | None = None,
    old_job: Any | None = None,
    template: dict[str, Any] | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> dict[str, Any]:
    """创作配置预检：只报告 warning/建议，不静默修改配置。"""
    checks: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    suggestions: list[str] = []
    conflicts: list[dict[str, Any]] = []

    def add_check(
        key: str,
        label: str,
        status: str,
        message: str,
        suggestion: str = "",
    ) -> None:
        _check(checks, key, label, status, message, suggestion)
        if status in {"warning", "error"}:
            warnings.append(
                {
                    "key": key,
                    "label": label,
                    "severity": status,
                    "message": message,
                    "suggestion": suggestion,
                }
            )
        if suggestion and suggestion not in suggestions:
            suggestions.append(suggestion)

    # 1) 文章类型与平台
    type_key = config.article_type.value
    try:
        type_def = definition_for(type_key)
        type_label = type_def.label
        type_range = type_def.word_range
        recommended_words = type_def.recommended_words
    except Exception:  # noqa: BLE001
        type_label = type_key
        type_range = (300, 20000)
        recommended_words = config.target_words
    platform = (config.platform or "").strip().lower()
    fit_types = PLATFORM_TYPE_FIT.get(platform)
    if fit_types is None:
        add_check(
            "platform_type_fit",
            "文章类型与目标平台",
            "warning",
            f"目标平台「{platform or '未设置'}」没有已知的排版配置，文章类型匹配度无法判断",
            "确认平台名称是否正确，或选择微信 / 知乎 / WordPress / X / 通用等受支持平台。",
        )
    elif type_key not in fit_types:
        add_check(
            "platform_type_fit",
            "文章类型与目标平台",
            "warning",
            f"「{type_label}」与目标平台「{_platform_label(platform)}」的内容节奏可能不匹配",
            "如果主要发布到短内容平台，可考虑换成更短、更直接的表达结构或选择其他文章类型；"
            "系统不会自动修改配置。",
        )
    elif platform in {"x", "twitter"} and config.target_words > 600:
        add_check(
            "platform_type_fit",
            "文章类型与目标平台",
            "warning",
            f"X / Twitter 适合短内容，当前目标字数 {config.target_words} 字可能无法单条发布",
            "保留当前配置时建议使用推文串发布，或把目标字数降到 600 字以内。",
        )
    else:
        add_check(
            "platform_type_fit",
            "文章类型与目标平台",
            "pass",
            f"「{type_label}」与「{_platform_label(platform)}」匹配",
        )

    # 2) 目标字数
    low, high = type_range
    if config.target_words < low:
        add_check(
            "target_words",
            "目标字数",
            "warning",
            f"目标字数 {config.target_words} 低于「{type_label}」建议范围 {low}-{high} 字",
            f"建议至少 {recommended_words} 字；字数过低可能导致必要章节无法充分展开。",
        )
    elif config.target_words > high:
        add_check(
            "target_words",
            "目标字数",
            "warning",
            f"目标字数 {config.target_words} 高于「{type_label}」建议范围 {low}-{high} 字",
            f"建议控制在 {high} 字以内，避免内容注水或超出平台阅读限制。",
        )
    elif platform == "wechat" and config.target_words > 5000:
        add_check(
            "target_words",
            "目标字数",
            "warning",
            f"微信公众号发布 {config.target_words} 字长文，移动端阅读压力较大",
            "可拆分为系列文章，或把目标字数调整到 3000 字左右。",
        )
    else:
        add_check(
            "target_words",
            "目标字数",
            "pass",
            f"目标字数 {config.target_words} 字在「{type_label}」建议范围内",
        )

    # 3) 素材是否足够
    material_parts: list[str] = []
    if config.manual_text.strip():
        material_parts.append(f"手动素材 {len(config.manual_text.strip())} 字")
    if config.source_ids:
        material_parts.append(f"来源 {len(config.source_ids)} 个")
    if config.article_id:
        material_parts.append("绑定文章素材")
    if not material_parts:
        add_check(
            "material",
            "素材是否足够",
            "error",
            "没有可用的素材来源，无法创建或重新生成文章",
            "至少选择一个来源、提供手动素材，或绑定一篇已有文章。",
        )
    else:
        manual_len = len(config.manual_text.strip())
        if manual_len and manual_len < 200 and not config.source_ids and not config.article_id:
            add_check(
                "material",
                "素材是否足够",
                "warning",
                f"手动素材只有 {manual_len} 字，信息量可能不足以支撑 {config.target_words} 字文章",
                "补充项目背景、功能细节、数据或限制条件，减少事实空白和内容注水风险。",
            )
        elif manual_len and manual_len < 300 and not config.source_ids:
            add_check(
                "material",
                "素材是否足够",
                "warning",
                f"手动素材 {manual_len} 字偏少，文章可能缺少足够事实依据",
                "建议补充更多来源或更详细的项目说明。",
            )
        else:
            stale_titles = await _stale_source_titles(config, session_factory)
            if stale_titles:
                add_check(
                    "material",
                    "素材是否足够",
                    "error",
                    "素材采样记录缺少文件正文（旧格式），生成时会自动重抓或阻断："
                    + "、".join(stale_titles[:3]),
                    "在素材中心对来源点击「重新抓取」，或删除后重新添加该来源。",
                )
            else:
                add_check(
                    "material",
                    "素材是否足够",
                    "pass",
                    "已选择素材：" + "、".join(material_parts),
                )

    # 4) 证据覆盖
    evidence_count = _evidence_count(old_job)
    if evidence_count < 0:
        add_check(
            "evidence_coverage",
            "证据覆盖",
            "pass",
            "生成时会从当前素材重新提取证据",
        )
    elif evidence_count == 0:
        add_check(
            "evidence_coverage",
            "证据覆盖",
            "warning",
            "历史 Run 尚未提取到证据，重新配置后需要重新提取；素材较少时事实覆盖可能不足",
            "确认素材中包含可验证的事实、数据和限制条件，必要时补充来源。",
        )
    elif evidence_count < 3:
        add_check(
            "evidence_coverage",
            "证据覆盖",
            "warning",
            f"历史证据仅 {evidence_count} 条，深度内容可能缺少足够论据",
            "补充来源或手动素材，或降低对技术细节/数据对比的篇幅预期。",
        )
    elif type_key == "deep_analysis" and evidence_count < 5:
        add_check(
            "evidence_coverage",
            "证据覆盖",
            "warning",
            f"深度分析当前仅覆盖 {evidence_count} 条证据，可能不足以支撑完整技术解释",
            "补充源码、文档或实测数据，保留证据链与出处。",
        )
    else:
        add_check(
            "evidence_coverage",
            "证据覆盖",
            "pass",
            f"历史 Run 已提取 {evidence_count} 条证据，重新生成时会复用并重新校验",
        )

    # 5) 作者风格
    author = config.author_profile
    if not author.enabled:
        add_check(
            "author_style",
            "作者风格",
            "warning",
            "作者风格未启用：本次生成不会注入作者表达档案",
            "如果需要稳定的个人语气与排版习惯，请在作者风格中启用或选择包含作者风格的模板。",
        )
    elif not author_profile_has_content(author):
        add_check(
            "author_style",
            "作者风格",
            "warning",
            "作者风格已启用但配置为空，将按通用表达规则生成",
            "可以填写语气、口语化程度、段落习惯或选择创作模板。",
        )
    else:
        add_check(
            "author_style",
            "作者风格",
            "pass",
            f"作者风格已启用（{author.name or author.tone or '自定义表达档案'}）",
        )

    # 6) 模型可用性
    model_info = await _check_model(config, settings_service)
    add_check(
        "model",
        "模型是否可用",
        model_info["status"],
        model_info["message"],
        model_info.get("suggestion") or "",
    )

    # 7) Prompt 是否存在
    prompt_result = await _check_prompts(config, prompt_store)
    if prompt_result["missing"]:
        add_check(
            "prompts",
            "Prompt 是否存在",
            "error",
            "缺少必要的 Prompt 模板：" + "、".join(prompt_result["missing"]),
            "在 Prompt Studio 中恢复这些模板，或检查后端 prompts 目录是否完整。",
        )
    else:
        add_check(
            "prompts",
            "Prompt 是否存在",
            "pass",
            f"生成所需 {len(prompt_result['required'])} 个 Prompt 均存在",
        )

    # 8) 指令矛盾与风格冲突
    style_conflicts = await _style_conflicts(config, settings_service)
    conflicts.extend(style_conflicts)
    for conflict in style_conflicts:
        add_check(
            f"style_conflict:{conflict.get('field') or 'style'}",
            "风格/指令冲突",
            "warning",
            str(conflict.get("message") or "检测到风格层级冲突"),
            str(conflict.get("resolution") or "系统按优先级执行，不会静默改写配置；请确认是否符合预期。"),
        )
    instruction_conflicts = _instruction_conflicts(config)
    for conflict in instruction_conflicts:
        conflicts.append(conflict)
        add_check(
            f"instruction_conflict:{conflict.get('key')}",
            "指令矛盾",
            "warning",
            conflict["message"],
            conflict.get("suggestion") or "请确认额外指令与结构化配置是否一致。",
        )
    if not instruction_conflicts and not style_conflicts:
        add_check(
            "instruction_conflicts",
            "指令一致性",
            "pass",
            "未检测到互相矛盾的创作指令",
        )

    # 模板来源信息（不改变配置，只做诊断）
    template_info = (
        {
            "id": template.get("id"),
            "name": template.get("name"),
            "builtin": bool(template.get("builtin")),
        }
        if template
        else None
    )
    return {
        "ok": not any(item["status"] == "error" for item in checks),
        "checks": checks,
        "warnings": warnings,
        "suggestions": suggestions,
        "conflicts": conflicts,
        "model": {
            "provider": model_info.get("provider"),
            "model": model_info.get("model"),
            "configured_model": model_info.get("configured_model"),
            "parameters": model_info.get("parameters") or {},
            "available": model_info.get("available"),
        },
        "evidence": {
            "count": evidence_count,
            "previous_job_id": getattr(old_job, "id", None),
        },
        "prompts": prompt_result,
        "template": template_info,
    }


def _evidence_count(old_job: Any | None) -> int:
    if old_job is None:
        return -1
    raw_artifacts = (
        old_job.get("artifacts")
        if isinstance(old_job, dict)
        else getattr(old_job, "artifacts", None)
    )
    artifacts = dict(raw_artifacts or {})
    for key in ("evidence_extraction", "evidence_store"):
        raw = artifacts.get(key)
        if isinstance(raw, dict):
            items = raw.get("items")
            if isinstance(items, list):
                return len(items)
    return 0


async def _check_model(config: TaskConfig, settings_service: SettingsService) -> dict[str, Any]:
    from mediaflow.ai.config import resolve_provider_entry
    from mediaflow.ai.factory import build_provider
    from mediaflow.services.settings_service import SETTING_AI

    params = {**DEFAULT_MODEL_PARAMETERS, **dict(config.model_parameters or {})}
    try:
        ai_config = await settings_service.get(SETTING_AI)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "warning",
            "message": f"无法读取 AI 设置：{exc}",
            "suggestion": "检查设置页 AI 配置后重试。",
            "provider": "",
            "model": config.model,
            "configured_model": "",
            "parameters": params,
            "available": False,
        }
    entry = resolve_provider_entry(ai_config)
    kind = str(entry.get("kind") or entry.get("id") or "mock")
    api_key = str(entry.get("api_key") or "").strip()
    base_url = str(entry.get("base_url") or "").strip()
    configured_model = str(entry.get("model") or "").strip()
    if kind != "mock" and kind in {"openai", "anthropic"} and not api_key:
        return {
            "status": "warning",
            "message": f"当前模型供应商「{entry.get('name') or kind}」未配置 API Key，任务会因模型不可用而失败",
            "suggestion": "到设置页填写 API Key，或切换到 Mock / 已配置的供应商。",
            "provider": kind,
            "model": config.model or configured_model,
            "configured_model": configured_model,
            "parameters": params,
            "available": False,
        }
    if kind == "openai_compatible" and not base_url:
        return {
            "status": "warning",
            "message": f"当前模型供应商「{entry.get('name') or kind}」未配置 Base URL，无法调用模型",
            "suggestion": "到设置页填写兼容接口 Base URL，或切换到其它已配置模型。",
            "provider": kind,
            "model": config.model or configured_model,
            "configured_model": configured_model,
            "parameters": params,
            "available": False,
        }
    try:
        provider = build_provider(ai_config)
        model = config.model or getattr(provider, "model", "") or configured_model
        available = True
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "warning",
            "message": f"模型配置不可用：{exc}",
            "suggestion": "检查设置页模型配置；系统不会静默替换你的模型选择。",
            "provider": kind,
            "model": config.model,
            "configured_model": configured_model,
            "parameters": params,
            "available": False,
        }
    models = entry.get("models") if isinstance(entry.get("models"), list) else []
    if config.model and models and config.model not in [str(x) for x in models]:
        return {
            "status": "warning",
            "message": f"模型「{config.model}」不在当前供应商已配置模型列表中，仍会按指定模型名调用",
            "suggestion": f"确认该模型名在供应商侧可用，或改用 {configured_model or (models[0] if models else '已配置模型')}。",
            "provider": kind,
            "model": model,
            "configured_model": configured_model,
            "parameters": params,
            "available": available,
        }
    return {
        "status": "pass",
        "message": f"模型可用：{kind} / {model or '(默认模型)'}；参数 {params}",
        "suggestion": "",
        "provider": kind,
        "model": model,
        "configured_model": configured_model,
        "parameters": params,
        "available": available,
    }


async def _check_prompts(config: TaskConfig, prompt_store: Any | None) -> dict[str, Any]:
    if prompt_store is None:
        # 调用方通常已注入；没有时无法读取数据库，只能基于内置文件目录检查
        from mediaflow.generation.prompt_store import PROMPTS_DIR

        available = {path.stem for path in PROMPTS_DIR.glob("gen_*.j2")}
    else:
        try:
            items = await prompt_store.catalog()
            available = {str(item.get("key")) for item in items}
        except Exception:  # noqa: BLE001
            from mediaflow.generation.prompt_store import PROMPTS_DIR

            available = {path.stem for path in PROMPTS_DIR.glob("gen_*.j2")}
    missing = [key for key in REQUIRED_PROMPT_KEYS if key not in available]
    override_keys = list((config.prompt_overrides or {}).keys())
    for key in override_keys:
        if key not in available:
            missing.append(key)
    return {
        "required": list(REQUIRED_PROMPT_KEYS),
        "missing": sorted(dict.fromkeys(missing)),
        "available": sorted(available),
        "checked": len(REQUIRED_PROMPT_KEYS) + len(override_keys),
    }


async def _style_conflicts(config: TaskConfig, settings_service: SettingsService) -> list[dict[str, Any]]:
    try:
        raw_profiles = await settings_service.get(SETTING_PLATFORM_PROFILES)
    except Exception:  # noqa: BLE001
        raw_profiles = {}
    platform_profile = platform_profile_for(config.platform, raw_profiles if isinstance(raw_profiles, dict) else None)
    try:
        resolution = resolve_style(
            config,
            config.author_profile,
            platform_profile,
            article_type=config.article_type,
        )
    except Exception:  # noqa: BLE001
        return []
    return [conflict.model_dump(mode="json") for conflict in resolution.conflicts]


def _instruction_conflicts(config: TaskConfig) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    instruction = config.custom_instruction or ""
    if not instruction:
        return conflicts
    explicit_words: list[int] = []
    for match in re.finditer(r"(\d{3,5})\s*(?:字|words?)", instruction, re.IGNORECASE):
        explicit_words.append(int(match.group(1)))
    for words in explicit_words:
        if abs(words - config.target_words) > max(200, int(config.target_words * 0.2)):
            conflicts.append(
                {
                    "key": "target_words",
                    "message": (
                        f"额外指令写的是 {words} 字，但目标字数为 {config.target_words} 字，二者互相矛盾"
                    ),
                    "suggestion": "统一额外指令中的字数与目标字数输入，避免模型收到冲突要求。",
                }
            )
            break
    # 典型矛盾：要求极短/无结构但选择深度分析，或要求不要小标题但平台要求 H2 结构
    if (
        re.search(r"(不要|不需要|禁止).{0,4}(小标题|标题|分节|章节)", instruction)
        and config.article_type.value in {"deep_analysis", "technical_tutorial"}
    ):
        conflicts.append(
            {
                "key": "structure",
                "message": "额外指令要求减少/取消小标题，但所选文章类型依赖章节结构展开",
                "suggestion": "保留必要的小标题层级，或改成短文章类型。",
            }
        )
    if (
        re.search(r"(不要|禁止).{0,4}(观点|判断|结论)", instruction)
        and config.article_type.value in {"project_recommendation", "hot_take", "opinion_commentary"}
    ):
        conflicts.append(
            {
                "key": "opinion",
                "message": "额外指令禁止观点，但所选文章类型要求明确判断/推荐结论",
                "suggestion": "允许在证据基础上给出判断，或切换到纯技术介绍类型。",
            }
        )
    return conflicts


def normalize_template_config(raw: Any) -> dict[str, Any]:
    """校验并规范化创作模板配置（拒绝素材类运行字段）。"""
    if not isinstance(raw, dict):
        raise ValidationError("模板 config 必须是对象")
    data = dict(raw)
    for forbidden in ("article_id", "source_ids", "manual_text", "manual_title"):
        if forbidden in data:
            raise ValidationError(f"创作模板不应包含运行素材字段: {forbidden}")
    validation_payload = dict(data)
    validation_payload["manual_text"] = "模板校验占位素材"
    from mediaflow.generation.service import build_task_config

    config = build_task_config(validation_payload)
    cleaned = config.model_dump(mode="json")
    for key in ("article_id", "source_ids", "manual_text", "manual_title", "prompt_overrides"):
        cleaned.pop(key, None)
    # 模板只保存显式声明的字段，避免空默认值在应用模板时覆盖原任务配置
    for key in list(cleaned.keys()):
        if key not in data:
            cleaned.pop(key, None)
    raw_author = data.get("author_profile")
    if isinstance(raw_author, dict) and isinstance(cleaned.get("author_profile"), dict):
        cleaned["author_profile"] = {
            key: value
            for key, value in cleaned["author_profile"].items()
            if key in raw_author
        }
    raw_params = data.get("model_parameters")
    if isinstance(raw_params, dict) and isinstance(cleaned.get("model_parameters"), dict):
        cleaned["model_parameters"] = {
            key: value
            for key, value in cleaned["model_parameters"].items()
            if key in raw_params
        }
    return cleaned


def _template_payload(
    *,
    template_id: str,
    name: str,
    description: str,
    builtin: bool,
    config: dict[str, Any],
    created_at: str | None,
    updated_at: str | None,
) -> dict[str, Any]:
    payload = {
        "id": template_id,
        "name": name,
        "description": description,
        "builtin": builtin,
        "config": config,
        "created_at": created_at,
        "updated_at": updated_at,
    }
    # 同时提供顶层扁平字段，便于前端/接口直接读取模板核心创作配置；config 仍为权威来源
    for key, value in config.items():
        payload.setdefault(key, value)
    return payload


def builtin_template_payloads() -> list[dict[str, Any]]:
    return [
        _template_payload(
            template_id=item["id"],
            name=item["name"],
            description=item["description"],
            builtin=True,
            config=normalize_template_config(item["config"]),
            created_at=None,
            updated_at=None,
        )
        for item in BUILTIN_TEMPLATES
    ]


class CreationTemplateService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory

    async def list_templates(self) -> dict[str, Any]:
        builtin = builtin_template_payloads()
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(CreationTemplate).order_by(CreationTemplate.created_at.asc())
                )
            ).scalars().all()
        custom = [self._serialize(row) for row in rows]
        return {
            "items": builtin + custom,
            "templates": builtin + custom,
            "builtin": builtin,
            "custom": custom,
            "total": len(builtin) + len(custom),
        }

    async def get_template(self, template_id: str) -> dict[str, Any]:
        key = str(template_id or "").strip()
        if key in _BUILTIN_BY_ID:
            return next(item for item in builtin_template_payloads() if item["id"] == key)
        async with self._factory() as session:
            row = await session.get(CreationTemplate, key)
            if row is None:
                raise NotFoundError(f"创作模板不存在: {template_id}")
            return self._serialize(row)

    async def save_template(self, body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name") or "").strip()
        if not name:
            raise ValidationError("模板名称不能为空")
        raw_config = body.get("config")
        if raw_config is None:
            # 兼容扁平提交：去掉模板元字段后取配置字段
            raw_config = {
                key: value
                for key, value in body.items()
                if key not in {"id", "name", "description", "config"}
            }
        config = normalize_template_config(raw_config)
        description = str(body.get("description") or "").strip()[:500]
        template_id = str(body.get("id") or "").strip()
        if template_id in _BUILTIN_BY_ID:
            raise ValidationError("内置模板不可修改，请另存为新模板")
        async with self._factory() as session:
            row = await session.get(CreationTemplate, template_id) if template_id else None
            if row is None:
                row = CreationTemplate(
                    id=template_id or str(uuid.uuid4()),
                    name=name[:120],
                    description=description,
                    config=config,
                )
                session.add(row)
            else:
                row.name = name[:120]
                row.description = description
                row.config = config
            await session.commit()
            return self._serialize(row)

    async def delete_template(self, template_id: str) -> dict[str, Any]:
        key = str(template_id or "").strip()
        if key in _BUILTIN_BY_ID:
            raise ValidationError("内置模板不可删除")
        async with self._factory() as session:
            row = await session.get(CreationTemplate, key)
            if row is None:
                raise NotFoundError(f"创作模板不存在: {template_id}")
            await session.delete(row)
            await session.commit()
        return {"deleted": key}

    @staticmethod
    def _serialize(row: CreationTemplate) -> dict[str, Any]:
        return _template_payload(
            template_id=row.id,
            name=row.name,
            description=row.description,
            builtin=False,
            config=dict(row.config or {}),
            created_at=row.created_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.created_at else None,
            updated_at=row.updated_at.strftime("%Y-%m-%dT%H:%M:%SZ") if row.updated_at else None,
        )


async def _stale_source_titles(
    config: TaskConfig,
    session_factory: async_sessionmaker[AsyncSession] | None,
) -> list[str]:
    """预检：来源采样记录是否只剩元数据（旧格式，缺少文件正文）。"""
    if not config.source_ids or session_factory is None:
        return []
    from mediaflow.generation.sources import sampling_is_stale, source_sampling_files
    from mediaflow.models.source import Source

    async with session_factory() as session:
        rows = (
            await session.execute(select(Source).where(Source.id.in_(config.source_ids)))
        ).scalars().all()
    return [
        row.title or row.url or row.id
        for row in rows
        if sampling_is_stale(source_sampling_files(row))
    ]


async def build_defaults_snapshot(
    config: TaskConfig,
    *,
    settings_service: SettingsService,
) -> dict[str, Any]:
    """构造默认值快照：文章类型/平台/字数/设置页作者档案/当前模型与参数。"""
    from mediaflow.ai.config import resolve_provider_entry
    from mediaflow.services.settings_service import SETTING_AI

    try:
        raw_author = await settings_service.get("author_profile")
        author_default = profile_from_settings(
            raw_author if isinstance(raw_author, dict) else None
        ).model_dump(mode="json")
    except Exception:  # noqa: BLE001
        author_default = AuthorProfile().model_dump(mode="json")
    default_type = DEFAULT_ARTICLE_TYPE.value
    try:
        default_words = definition_for(default_type).recommended_words
    except Exception:  # noqa: BLE001
        default_words = 1500
    model_default = ""
    provider_default = ""
    try:
        ai_config = await settings_service.get(SETTING_AI)
        entry = resolve_provider_entry(ai_config)
        provider_default = str(entry.get("kind") or entry.get("id") or "mock")
        model_default = str(entry.get("model") or "")
    except Exception:  # noqa: BLE001
        pass
    return {
        "article_type": default_type,
        "platform": "wechat",
        "target_words": default_words,
        "target_audience": "",
        "content_goal": "",
        "tone": "",
        "author_profile": author_default,
        "custom_instruction": "",
        "model": model_default,
        "provider": provider_default,
        "model_parameters": dict(DEFAULT_MODEL_PARAMETERS),
        "source_ids": [],
        "manual_text": "",
        "manual_title": "",
    }


def make_config_snapshot(
    *,
    mode: str,
    submitted: dict[str, Any],
    defaults: dict[str, Any],
    user_overrides: dict[str, Any],
    effective: TaskConfig,
    preflight: dict[str, Any],
    template: dict[str, Any] | None = None,
    template_values: dict[str, Any] | None = None,
    source_job_id: str | None = None,
    diff: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """最终有效配置快照：提交/模板/默认/覆盖/生效/冲突/模型全部随 Run 保存。"""
    effective_data = effective.model_dump(mode="json")
    model_params = {
        **DEFAULT_MODEL_PARAMETERS,
        **dict(effective.model_parameters or {}),
    }
    model_info = dict(preflight.get("model") or {})
    model_info["parameters"] = model_params
    template_source = None
    if template:
        template_source = {
            "id": template.get("id"),
            "name": template.get("name"),
            "builtin": bool(template.get("builtin")),
            "description": template.get("description") or "",
        }
    return _json_safe(
        {
            "version": 1,
            "mode": mode,
            "source_job_id": source_job_id,
            "submitted": submitted,
            "submitted_config": submitted,
            "template": template_source,
            "template_source": template_source,
            "template_values": template_values,
            "defaults": defaults,
            "user_overrides": user_overrides,
            "effective": effective_data,
            "effective_config": effective_data,
            "conflict_diagnostics": list(preflight.get("conflicts") or []),
            "conflicts": list(preflight.get("conflicts") or []),
            "model": model_info,
            "model_parameters": model_params,
            "preflight": {
                "ok": preflight.get("ok", True),
                "warnings": preflight.get("warnings") or [],
                "suggestions": preflight.get("suggestions") or [],
                "checks": preflight.get("checks") or [],
            },
            "diff": diff,
            "created_at": _utcnow_iso(),
        }
    )


def extract_user_overrides(body: dict[str, Any]) -> dict[str, Any]:
    """从 API 请求体提取用户显式提交的配置字段（忽略控制字段）。"""
    out: dict[str, Any] = {}
    for key in EXPLICIT_KEYS:
        if key in body and body[key] is not None:
            out[key] = body[key]
    return out
