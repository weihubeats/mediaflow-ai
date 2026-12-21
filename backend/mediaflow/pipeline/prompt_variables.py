"""Prompt 变量契约与测试渲染注入检查。

变量清单**来自实际调用点代码**，不是按模板名猜测：
- 管线阶段：mediaflow/pipeline/stages.py
- 质量服务：mediaflow/quality/service.py
- 去 AI 味：mediaflow/deai/service.py / rewriter.py / scoring.py
- 风格服务：mediaflow/style/extraction_service.py / compare_service.py / ab_service.py
- 其他服务：mediaflow/services/ai_service.py / pipeline_service.py / trending_service.py

每个模板登记：
- variables：变量名 → 类型 / 说明 / 示例值 / 调用点截断规则 / 来源（caller 或 prompt_manager）
- call_sites：实际调用该模板的位置与传入的变量集合（用于检查「模板需要但调用方没传」与
  「调用方传了但模板未引用」）

调试渲染只做本地 Jinja2 渲染，不调用任何模型。
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

AUTO_VARIABLE_NAMES = frozenset({"style_rules", "style_context"})

VAR_TYPE_LABELS = {
    "string": "字符串",
    "markdown": "Markdown 文本",
    "json_string": "JSON 字符串",
    "list": "列表",
    "object": "对象",
    "object_list": "对象列表",
    "number": "数字",
    "boolean": "布尔",
}

VALUE_TYPE_LABELS = {
    "str": "字符串",
    "list": "列表",
    "dict": "对象",
    "int": "整数",
    "float": "小数",
    "bool": "布尔",
    "NoneType": "空值",
}

PREVIEW_CHARS = 600


def _trunc(limit: int | None, rule: str) -> dict[str, Any]:
    return {"limit": limit, "rule": rule}


def _spec(
    type_: str,
    description: str,
    sample: Any,
    *,
    truncation: dict[str, Any] | None = None,
    origin: str = "caller",
) -> dict[str, Any]:
    return {
        "type": type_,
        "type_label": VAR_TYPE_LABELS.get(type_, type_),
        "description": description,
        "sample": sample,
        "truncation": truncation,
        "origin": origin,
    }


def _site(
    site_id: str,
    file: str,
    function: str,
    kind: str,
    variables: list[str],
) -> dict[str, Any]:
    return {
        "id": site_id,
        "file": file,
        "function": function,
        "kind": kind,
        "variables": list(variables),
    }


def _merge(*groups: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for group in groups:
        merged.update(group)
    return merged


# ---------------------------------------------------------------------------
# 公共变量：PromptManager.render 自动注入
# ---------------------------------------------------------------------------

AUTO_SPECS: dict[str, dict[str, Any]] = {
    "style_rules": _spec(
        "string",
        "个人风格规则（PromptManager.render 自动注入：显式 style_rules 参数或变量值，默认空串）",
        "- 段落以短句为主，避免模板化过渡语",
        origin="prompt_manager",
    ),
    "style_context": _spec(
        "markdown",
        "结构化作者风格上下文（调用方传入；PromptManager.render 保证始终存在，缺省为空串）",
        "【作者风格上下文】\n- 偏好具体数字与源码细节\n- 避免空泛总结",
        origin="prompt_manager",
    ),
}

# ---------------------------------------------------------------------------
# _type_style_vars(ctx)：stages.py 938 行，多阶段共用
# ---------------------------------------------------------------------------

TYPE_STYLE_SPECS: dict[str, dict[str, Any]] = {
    "common_technical_rules": _spec(
        "string",
        "通用技术写作规则文本（render_common_technical_rules）",
        "- 结论必须能被事实清单或素材支撑",
    ),
    "benchmark_evidence_rules": _spec(
        "string",
        "性能/基准数字证据规则文本（render_benchmark_evidence_rules）",
        "- 性能数字必须注明测试条件与来源",
    ),
    "article_type": _spec(
        "string",
        "规范化文章类型 key（ctx.article_type）",
        "deep_analysis",
    ),
    "article_type_label": _spec(
        "string",
        "文章类型中文名（article_type_label(ctx.article_type)）",
        "深度解读",
    ),
    "article_type_guidance": _spec(
        "string",
        "文章类型写作指导（render_article_type_guidance，max_chars=1100）",
        "【文章类型指导·深度解读】先给结论，再给证据链。",
        truncation=_trunc(1100, "render_article_type_guidance(max_chars=1100)"),
    ),
    "author_style_guidance": _spec(
        "string",
        "结构化作者风格可执行基线（render_style_guidance，max_chars=700）",
        "【作者表达基线】少用形容词，多用动词和数字。",
        truncation=_trunc(700, "render_style_guidance(max_chars=700)"),
    ),
    "author_style_context": _spec(
        "markdown",
        "统一作者风格约束文本（build_author_style_text，9 字段）",
        "【作者风格统一约束】\n- 第一人称经验只用于已发生的事实",
    ),
    "review_checklist": _spec(
        "string",
        "文章类型审稿清单（review_checklist_for，按行拼接）",
        "- 结论是否有证据支撑\n- 是否出现空泛总结",
    ),
    "quality_review_profile": _spec(
        "object",
        "文章类型质量审查 profile（quality_review_profile_for）",
        {"key": "deep_analysis", "label": "深度解读", "max_claims": 15},
    ),
    "quality_review_guidance": _spec(
        "string",
        "质量审查指导文本（render_quality_review_guidance）",
        "【质量审查重点】检查结论与证据是否匹配。",
    ),
    "quality_claim_policy": _spec(
        "object",
        "文章类型 Claim 策略（quality_claim_policy_for）",
        {"max_claims": 15, "allow_speculation": False},
    ),
    "section_role_options": _spec(
        "string",
        "允许的章节角色及说明（section_roles_catalog + allowed_section_roles）",
        "背景（交代问题从哪来）、核心机制（解释怎么实现）",
    ),
    "outline_guidance": _spec(
        "string",
        "文章类型大纲指导（article_types meta.outline_guidance）",
        "每章只回答一个核心问题。",
    ),
    "brief_strategy": _spec(
        "object",
        "文章类型策划策略（brief_strategy_for_type）",
        {"mode": "evidence_first", "focus": "证据链"},
    ),
    "brief_strategy_guidance": _spec(
        "string",
        "策划策略指导文本（render_brief_strategy_guidance）",
        "【策划策略】先列证据再给判断。",
    ),
    "outline_strategy": _spec(
        "object",
        "文章类型大纲策略（outline_strategy_for_type）",
        {"mode": "reader_value", "max_sections": 6},
    ),
    "outline_strategy_guidance": _spec(
        "string",
        "大纲策略指导文本（render_outline_strategy_guidance）",
        "【大纲策略】每章提供独立信息增量。",
    ),
    "target_words_guidance": _spec(
        "string",
        "目标字数指导（target_words_guidance_for_type）",
        "全文目标约 2500 字，各章按建议长度分配。",
    ),
    "platform": _spec(
        "string",
        "发布平台 key（normalize_platform(ctx.platform)，缺省 generic）",
        "wechat",
    ),
    "platform_style_profile": _spec(
        "object",
        "发布平台表达风格配置（platform_style_profile_for）",
        {"key": "wechat", "label": "微信公众号", "applies_to_prompt": True},
    ),
    "platform_style_guidance": _spec(
        "string",
        "发布平台表达风格指导文本（render_platform_style_guidance；generic 为空）",
        "【发布平台表达风格：微信公众号】短段落、自然口语、开头钩子、结尾行动建议。",
    ),
    "platform_quality_checks": _spec(
        "string",
        "发布平台阅读体验检查清单（render_platform_quality_checks；generic 为空）",
        "【发布平台阅读体验检查】开头钩子/超长段落/源码路径过度/素材不足表述/读者收益。",
    ),
}

TYPE_STYLE_KEYS = list(TYPE_STYLE_SPECS.keys())

# ---------------------------------------------------------------------------
# 写作阶段公共变量：stages.py 4602-4679 行 common_vars
# ---------------------------------------------------------------------------

_SAMPLE_FACTS_JSON = json.dumps(
    [
        {
            "fact_id": "f1",
            "statement": "MediaFlow AI 使用 SQLite WAL 模式存储本地数据",
            "source_file_path": "backend/mediaflow/db/engine.py",
            "source_line_start": 10,
            "source_excerpt": "PRAGMA journal_mode=WAL",
            "verification_status": "verified",
        }
    ],
    ensure_ascii=False,
)

_SAMPLE_OUTLINE = [
    {
        "section_id": "s1",
        "title": "为什么需要本地内容工作流",
        "estimated_length": 600,
        "key_points": ["数据留在本地", "生成链路可追溯"],
    }
]

_SAMPLE_EDITORIAL_BRIEF = {
    "core_question": "如何搭建可追溯的本地内容工作流？",
    "core_judgment": "关键在素材筛选与事实证据链。",
    "key_evidence": [{"fact_id": "f1", "claim": "SQLite 使用 WAL 模式"}],
    "target_reader": "独立开发者",
    "author_insight": "先解决事实来源，再谈写作效率。",
}

_SAMPLE_NARRATIVE_PLAN = {
    "narrative_type": "problem_solution",
    "label": "问题-方案",
    "sections": [{"section_id": "s1", "role": "background"}],
}

_SAMPLE_WHOLE_ARTICLE_REVIEW = {
    "summary": "全文推进清晰",
    "must_edit": [],
    "edits": [],
    "warnings": [],
    "metrics": {"sections": 4},
    "narrative_fit": "ok",
    "whole_article_guidance": ["第 2 章与前文结论重复，建议改为新证据。"],
    "author_voice": {"score": 8},
}

_SAMPLE_WHOLE_ARTICLE_PROMPT = {
    "summary": "全文推进清晰",
    "must_edit": [],
    "edits": [],
    "warnings": [],
    "metrics": {"sections": 4},
    "narrative_fit": "ok",
}

_SAMPLE_AUTHOR_VOICE = {"score": 8, "notes": ["第一人称使用克制"]}

WRITING_COMMON_SPECS: dict[str, dict[str, Any]] = {
    "title": _spec("string", "文章标题（ctx.material.title）", "示例：用 MediaFlow AI 搭建本地内容工作流"),
    "angle": _spec("string", "已选创作角度（angle_selection.angle）", "从本地数据闭环看工具设计"),
    "outline": _spec("object_list", "全文大纲章节列表（outline.sections）", _SAMPLE_OUTLINE),
    "section_index": _spec("number", "当前章节序号（从 1 开始）", 1),
    "section_total": _spec("number", "总章节数", 4),
    "section_title": _spec("string", "当前章节标题", "为什么需要本地内容工作流"),
    "section_length": _spec("number", "当前章节建议字数（plan_section.suggested_length 或 section.estimated_length）", 600),
    "target_words": _spec("number", "全文目标字数（ctx.target_words）", 2500),
    "section_key_points": _spec("list", "当前章节要点（section.key_points）", ["数据留在本地", "生成链路可追溯"]),
    "editorial_brief": _spec("object", "文章策划报告 EditorialBrief（_brief_from_ctx）", _SAMPLE_EDITORIAL_BRIEF),
    "target_reader": _spec("string", "目标读者（outline.target_reader 或 editorial_brief.target_reader）", "独立开发者"),
    "section_purpose": _spec("string", "当前章节目的（section.section_purpose / purpose）", "交代问题背景与读者收益"),
    "section_core_message": _spec("string", "当前章节核心信息（section.core_message）", "本地存储让内容生产可追溯"),
    "section_edit_contract": _spec(
        "string", "章节编辑契约文本（render_section_edit_contract）", "本章唯一职责：解释为什么本地优先；禁止重复前文结论。"
    ),
    "section_necessary_facts": _spec("list", "本章必要事实（section.necessary_facts）", ["SQLite 使用 WAL 模式"]),
    "section_recommended_expression": _spec(
        "string", "建议表达方式（section.recommended_expression）", "用对比数字说明本地与云端差异"
    ),
    "section_role": _spec("string", "章节角色中文标签（plan_section.section_role_label 或 section.section_role_label）", "背景"),
    "section_role_key": _spec("string", "章节角色 key（plan_section.section_role 或 section.section_role）", "background"),
    "main_question": _spec(
        "string", "本章核心问题（plan_section.research_question / section.main_question）", "为什么本地优先对内容生产重要？"
    ),
    "research_question": _spec("string", "本章研究问题（同 main_question，写作模板共用）", "为什么本地优先对内容生产重要？"),
    "section_key_claims": _spec("list", "本章关键结论（section.key_claims）", ["数据留在本地才能保证可迁移"]),
    "required_evidence": _spec("list", "必须使用的证据（section.required_evidence）", ["f1"]),
    "must_study": _spec("list", "本章必须研究的素材（plan_section.must_study / section.must_study）", ["README 架构章节"]),
    "allowed_evidence": _spec(
        "list", "本章允许使用的事实与证据（plan_section.allowed_evidence / section.allowed_evidence）", ["f1"]
    ),
    "new_information": _spec(
        "string",
        "本章信息增量目标（plan_section.information_gain_target / section.new_information）",
        "给出本地存储与云端存储的 2 个具体差异",
    ),
    "information_gain_target": _spec("string", "本章信息增量目标（同 new_information）", "给出本地存储与云端存储的 2 个具体差异"),
    "previous_section_dependency": _spec(
        "string", "与前文章节依赖关系（section.previous_section_dependency）", "依赖第 1 章提出的问题定义"
    ),
    "depends_on": _spec("list", "依赖的前文章节 id（plan_section.depends_on / section.depends_on）", ["s1"]),
    "avoid_repeating": _spec("list", "需要避免重复的内容（section.avoid_repeating）", ["不要在开头重复摘要"]),
    "previous_core_conclusions": _spec(
        "list", "前文已表达的核心观点（plan_section.previous_core_conclusions + 实际提取，最多 12 条）", ["本地优先减少外部依赖"]
    ),
    "forbidden_repeats": _spec(
        "list", "禁止重复的前文结论（plan_section.forbidden_repeats + 前文结论，最多 16 条）", ["本地优先减少外部依赖"]
    ),
    "evidence_status": _spec("string", "素材充分性状态（plan_section.evidence_status，默认 supported）", "supported"),
    "scope_instruction": _spec("string", "证据边界说明（plan_section.scope_instruction）", "只使用本章允许的证据"),
    "author_analysis": _spec("string", "作者分析（section.author_analysis）", "作者判断：本地化是内容资产可控的前提。"),
    "section_fact_ids": _spec("list", "本章请求的事实 id 列表（requested_fact_ids）", ["f1"]),
    "facts": _spec(
        "json_string",
        "本章事实清单 JSON 字符串（compact_facts_for_prompt 后按 facts_for_writing 预算选择，截断时追加系统提示）",
        _SAMPLE_FACTS_JSON,
        truncation=_trunc(30000, "ctx.budget('facts_for_writing', 默认 30000) + _select_compact_facts（按条保留）"),
    ),
    "material": _spec(
        "markdown",
        "本章素材片段（_select_material_for_section，按 material_for_writing 预算选择）",
        "项目 README 摘录：MediaFlow AI 是本地优先的自媒体内容工具，使用 FastAPI + SQLite。",
        truncation=_trunc(12000, "ctx.budget('material_for_writing', 默认 12000) + _select_material_for_section"),
    ),
    "previous_tail": _spec(
        "string", "前一章结尾片段（previous_context 预算内）", "上一章结尾：因此本地存储是内容资产可控的前提。"
    ),
    "written_titles": _spec("list", "已写章节标题（之前章节标题）", ["为什么需要本地内容工作流"]),
    "style_context": AUTO_SPECS["style_context"],
    "writing_context": _spec(
        "string",
        "作者身份/表达习惯快照（_writing_identity，按章节定位开头/结尾，可能为空）",
        "【作者身份】独立开发者，偏好具体数字与源码细节。",
    ),
    "narrative_plan": _spec("object", "叙述规划（_narrative_plan_for_ctx）", _SAMPLE_NARRATIVE_PLAN),
    "narrative_type": _spec("string", "叙述类型 key（narrative_plan.narrative_type）", "problem_solution"),
    "narrative_label": _spec("string", "叙述类型中文名（narrative_plan.label）", "问题-方案"),
    "narrative_guidance": _spec(
        "string", "全文叙述指导（render_narrative_guidance）", "【叙述指导】按问题-方案推进，避免平铺直叙。"
    ),
    "section_narrative_guidance": _spec(
        "string", "本章叙述指导（render_narrative_guidance(include_overview=False)）", "【本章叙述】先给冲突，再给方案。"
    ),
    "project_url": _spec(
        "string", "项目真实地址（_project_url_for_ctx，只取来源/事实已有 URL）", "https://github.com/example/demo"
    ),
    "user_requirements": _spec("string", "用户额外要求（ctx.instruction，缺省「无特殊要求」）", "无特殊要求"),
    "github_analysis": _spec(
        "object",
        "GitHub 仓库分析报告（ctx.material.github_analysis）",
        {
            "repo_url": "https://github.com/example/demo",
            "summary": "本地优先内容工具，FastAPI + SQLite",
            "files": ["backend/app.py", "frontend/src/main.tsx"],
        },
        truncation=_trunc(6000, "ctx.budget('github_analysis_for_writing', 默认 6000)"),
    ),
    "section_source_evidence": _spec(
        "markdown",
        "本章源码证据摘录（section_evidence.prompt_text）",
        "【源码证据】backend/mediaflow/db/engine.py:10 PRAGMA journal_mode=WAL",
        truncation=_trunc(6000, "ctx.budget('section_source_evidence', 默认 6000)"),
    ),
    "research_findings": _spec(
        "string",
        "源码研究发现精简文本（_research_findings_for_prompt）",
        "【源码研究发现】SQLite 连接在 db/engine.py 统一设置 WAL。",
        truncation=_trunc(1500, "_research_findings_for_prompt(ctx, max_chars=1500)"),
    ),
    "summary": _spec("string", "素材理解摘要（understand.summary）", "项目用本地 SQLite 存储文章、素材与生成记录。"),
    "targeted_evidence": _spec(
        "string",
        "本章定向检索证据包（事实 + 源码摘录 + 素材片段）",
        '定向事实：[{"fact_id":"f1"}]\n定向素材片段：README 架构说明……',
        truncation=_trunc(4200, "_targeted_evidence_for_section(...)[:4200]"),
    ),
}

WRITING_COMMON_KEYS = list(WRITING_COMMON_SPECS.keys())
WRITING_ALL_SPECS = _merge(WRITING_COMMON_SPECS, TYPE_STYLE_SPECS, AUTO_SPECS)
WRITING_CALL_VARS = [*WRITING_COMMON_KEYS, *TYPE_STYLE_KEYS]


# ---------------------------------------------------------------------------
# 逐模板契约
# ---------------------------------------------------------------------------

TEMPLATE_VARIABLES: dict[str, dict[str, Any]] = {}


def _register(key: str, variables: dict[str, dict[str, Any]], call_sites: list[dict[str, Any]]) -> None:
    TEMPLATE_VARIABLES[key] = {"variables": variables, "call_sites": call_sites}


_register(
    "understand",
    _merge(
        {
            "title": _spec("string", "素材/文章标题（ctx.material.title）", "示例：用 MediaFlow AI 搭建本地内容工作流"),
            "source_type": _spec("string", "素材来源类型（ctx.material.source_type）", "github"),
            "content": _spec(
                "markdown",
                "素材正文（_writing_material_text(ctx)，按 material_for_understand 预算截断）",
                "项目 README 摘录：MediaFlow AI 是本地优先的自媒体内容工具。",
                truncation=_trunc(45000, "ctx.budget('material_for_understand', 默认 45000) + _ctx_truncate"),
            ),
            "budget": _spec("number", "本阶段素材字符预算", 45000),
            "github_analysis": _spec(
                "object",
                "GitHub 仓库分析（compact_analysis）",
                {"repo_url": "https://github.com/example/demo", "summary": "本地优先内容工具"},
                truncation=_trunc(8000, "ctx.budget('github_analysis_for_understand', 默认 8000)"),
            ),
            "user_requirements": _spec("string", "用户要求（ctx.instruction，缺省「无特殊要求」）", "无特殊要求"),
            "style_context": AUTO_SPECS["style_context"],
        },
    ),
    [
        _site(
            "stages.py::stage_understand",
            "mediaflow/pipeline/stages.py",
            "stage_understand",
            "pipeline",
            ["title", "source_type", "content", "budget", "github_analysis", "style_context", "user_requirements"],
        )
    ],
)

_register(
    "article_type_select",
    {
        "mode": _spec("string", "生成模式（ctx.mode）", "creative"),
        "instruction": _spec("string", "用户指令（ctx.instruction）", "重点解释技术设计"),
        "summary": _spec("string", "素材理解摘要（understand.summary）", "项目用本地 SQLite 存储文章、素材与生成记录。"),
        "key_points": _spec("list", "素材理解要点（understand.key_points）", ["本地优先", "FastAPI + SQLite"]),
        "material_excerpt": _spec(
            "string",
            "素材正文压缩节选（空白折叠后前 600 字）",
            "MediaFlow AI 是本地优先的自媒体内容工具，后端 FastAPI + SQLite。",
            truncation=_trunc(600, "' '.join(material_text.split())[:600]"),
        ),
        "target_audience": _spec("string", "目标读者（understand.target_audience）", "独立开发者"),
        "source_features": _spec(
            "object",
            "素材特征（source_type / has_github_analysis / material_chars / has_code_block）",
            {
                "source_type": "github",
                "has_github_analysis": True,
                "material_chars": 12000,
                "has_code_block": True,
            },
        ),
        "type_catalog": _spec(
            "object_list",
            "可选文章类型目录（article_type_catalog().types 的 6 字段精简）",
            [
                {
                    "key": "deep_analysis",
                    "label": "深度解读",
                    "description": "解释技术设计与取舍",
                    "target_reader": "开发者",
                    "writing_purpose": "讲清原理与证据",
                    "technical_depth": "high",
                }
            ],
        ),
        "user_requirements": _spec("string", "用户要求（instruction 或「无特殊要求」）", "重点解释技术设计"),
    },
    [
        _site(
            "stages.py::stage_article_type_selection",
            "mediaflow/pipeline/stages.py",
            "stage_article_type_selection",
            "pipeline",
            [
                "mode",
                "instruction",
                "summary",
                "key_points",
                "material_excerpt",
                "target_audience",
                "source_features",
                "type_catalog",
                "user_requirements",
            ],
        )
    ],
)

_register(
    "source_research",
    {
        "title": _spec("string", "素材标题（ctx.material.title）", "示例：MediaFlow AI"),
        "instruction": _spec("string", "用户指令（ctx.instruction）", "重点解释架构设计"),
        "topic": _spec(
            "string",
            "研究主题文本（选题/README 摘要，前 1200 字）",
            "MediaFlow AI 的本地内容工作流与证据链设计",
            truncation=_trunc(1200, "topic_text[:1200]"),
        ),
        "tasks": _spec(
            "object_list",
            "7 类源码研究任务（问题 / 为什么重要 / 所需证据 / 候选模块）",
            [
                {
                    "id": "T1",
                    "question": "项目定位和功能是什么？",
                    "why_it_matters": "确定选题边界",
                    "required_evidence": "README + 核心模块",
                }
            ],
        ),
        "modules": _spec(
            "object_list",
            "动态选择的源码模块摘录（select_research_modules，默认最多 5 个）",
            [
                {
                    "path": "backend/mediaflow/pipeline/prompts.py",
                    "role": "Prompt 管理与渲染",
                    "symbols": ["PromptManager.render"],
                    "calls": ["resolve_content"],
                    "hooks": [],
                    "routes": [],
                    "tests": ["tests/test_prompt_management.py"],
                    "benchmarks": [],
                    "design_signals": ["模板文件 + 数据库覆盖"],
                }
            ],
        ),
        "readme_claims": _spec(
            "list",
            "README 声称清单（待源码核验）",
            [{"claim": "支持离线运行", "verification": "readme_only"}],
        ),
        "deterministic_findings": _spec(
            "object_list",
            "确定性源码研究发现（build_repository_research）",
            [
                {
                    "dimension": "技术栈和系统架构",
                    "finding": "FastAPI + SQLAlchemy async + SQLite",
                    "evidence": ["backend/mediaflow/db/engine.py:10-40"],
                }
            ],
        ),
        "research_mode": _spec("string", "研究模式（full / lite 等）", "full"),
        "research_dimensions": _spec(
            "list",
            "研究维度列表（research_dimensions_for_type）",
            ["项目定位和功能", "技术栈和系统架构", "核心模块实现"],
        ),
        "research_budget": _spec(
            "object",
            "研究预算（research_budget_for_type）",
            {"max_files": 5, "max_chars": 16000},
        ),
        "documentation": _spec(
            "object_list",
            "文档摘录（README 等）",
            [{"path": "README.md", "title": "README", "excerpt": "本地优先的自媒体内容工具……"}],
        ),
        "project_facts": _spec(
            "object_list",
            "项目事实（README/API 摘录）",
            [{"fact": "使用 FastAPI + SQLite", "source": "README.md"}],
        ),
    },
    [
        _site(
            "stages.py::stage_source_research",
            "mediaflow/pipeline/stages.py",
            "stage_source_research",
            "pipeline",
            [
                "title",
                "instruction",
                "topic",
                "tasks",
                "modules",
                "readme_claims",
                "deterministic_findings",
                "research_mode",
                "research_dimensions",
                "research_budget",
                "documentation",
                "project_facts",
            ],
        )
    ],
)

_register(
    "fact_extraction",
    {
        "content": _spec(
            "markdown", "当前待提取事实的素材分块（plan_chunks 分块）", "素材分块正文：MediaFlow AI 使用 SQLite WAL 模式……"
        ),
        "budget": _spec("number", "当前分块字符数（len(chunk)）", 4000),
        "key_data": _spec(
            "object_list",
            "已识别关键数据白名单（understand.key_data）",
            [{"value": "1200", "context": "测试用例数"}],
        ),
        "sources": _spec(
            "object_list",
            "来源摘要（_sources_summary(ctx)）",
            [{"id": "src-1", "title": "示例项目 README", "url": "https://github.com/example/demo", "source_type": "github"}],
        ),
        "source_files": _spec(
            "object_list",
            "GitHub 源码文件摘要（_github_source_files(ctx)）",
            [{"path": "backend/mediaflow/db/engine.py", "language": "python", "chars": 1200}],
        ),
        "chunk_index": _spec("number", "分块序号（从 1 开始；缓存键探测时为 0）", 1),
        "chunk_total": _spec("number", "总分块数（缓存键探测时为 1）", 1),
    },
    [
        _site(
            "stages.py::stage_fact_extraction(cache-key)",
            "mediaflow/pipeline/stages.py",
            "stage_fact_extraction",
            "pipeline",
            ["content", "budget", "key_data", "sources", "source_files", "chunk_index", "chunk_total"],
        ),
        _site(
            "stages.py::stage_fact_extraction(chunk)",
            "mediaflow/pipeline/stages.py",
            "stage_fact_extraction",
            "pipeline",
            ["content", "budget", "key_data", "sources", "source_files", "chunk_index", "chunk_total"],
        ),
    ],
)

_register(
    "angle",
    _merge(
        {
            "summary": _spec("string", "素材理解摘要（understand.summary）", "项目用本地 SQLite 存储文章、素材与生成记录。"),
            "key_points": _spec("list", "素材理解要点（understand.key_points）", ["本地优先", "FastAPI + SQLite"]),
            "recommended_angles": _spec(
                "list",
                "候选角度（understand.recommended_angles）",
                ["从本地数据闭环看工具设计", "为什么内容工具需要证据链"],
            ),
            "target_audience": _spec("string", "目标读者（understand.target_audience）", "独立开发者"),
            "limitations": _spec("list", "素材已知局限（understand.limitations）", ["缺少真实用户数据"]),
            "facts": _spec(
                "object_list",
                "可用关键事实（angle_facts，仅数字/结论来源）",
                [{"fact_id": "f1", "statement": "SQLite 使用 WAL 模式"}],
            ),
            "mode": _spec("string", "生成模式（ctx.mode）", "creative"),
            "user_requirements": _spec("string", "用户要求（ctx.instruction，缺省「无特殊要求」）", "无特殊要求"),
            "research_findings": _spec("string", "源码研究发现精简文本", "【源码研究发现】Prompt 模板支持数据库覆盖。"),
            "writing_context": _spec(
                "string",
                "作者身份/表达习惯快照（_writing_identity(include_brand=False)）",
                "【作者身份】独立开发者，偏好具体数字。",
            ),
            "style_context": AUTO_SPECS["style_context"],
            "narrative_plan": _spec("object", "叙述规划（_narrative_plan_for_ctx）", _SAMPLE_NARRATIVE_PLAN),
            "narrative_type": _spec("string", "叙述类型 key", "problem_solution"),
            "narrative_label": _spec("string", "叙述类型中文名", "问题-方案"),
            "narrative_guidance": _spec("string", "叙述指导文本", "【叙述指导】按问题-方案推进。"),
            "content_goal_guidance": _spec(
                "string",
                "内容目标指导（render_content_goal_guidance；项目推荐强约束，其他类型简短）",
                "【内容目标】项目推荐（由文章类型唯一决定，写作深度不改变它）",
            ),
            "angle_strategy": _spec(
                "object",
                "Angle 类型策略（angle_strategy_for_type）",
                {"mode": "reader_value", "recommendation_strength_default": "positive"},
            ),
            "angle_strategy_guidance": _spec(
                "string",
                "Angle 类型策略指导文本（render_angle_strategy_guidance）",
                "【项目推荐选题策略（angle 必须遵守）】",
            ),
        },
        TYPE_STYLE_SPECS,
    ),
    [
        _site(
            "stages.py::stage_angle_selection",
            "mediaflow/pipeline/stages.py",
            "stage_angle_selection",
            "pipeline",
            [
                "summary",
                "key_points",
                "recommended_angles",
                "target_audience",
                "limitations",
                "facts",
                "mode",
                "user_requirements",
                "research_findings",
                "writing_context",
                "style_context",
                "narrative_plan",
                "narrative_type",
                "narrative_label",
                "narrative_guidance",
                "content_goal_guidance",
                "angle_strategy",
                "angle_strategy_guidance",
                *TYPE_STYLE_KEYS,
            ],
        )
    ],
)

_register(
    "editorial_brief",
    _merge(
        {
            "title": _spec("string", "文章标题（ctx.material.title）", "示例：用 MediaFlow AI 搭建本地内容工作流"),
            "angle": _spec(
                "object",
                "已选角度对象（angle_selection 输出：angle/hook/rationale 等）",
                {"angle": "从本地数据闭环看工具设计", "hook": "为什么生成的文章总像模板？"},
            ),
            "summary": _spec("string", "素材理解摘要（understand.summary）", "项目用本地 SQLite 存储文章、素材与生成记录。"),
            "key_points": _spec("list", "素材理解要点（understand.key_points）", ["本地优先", "FastAPI + SQLite"]),
            "advantages": _spec("list", "素材优势（understand.advantages）", ["有真实源码与测试"]),
            "limitations": _spec("list", "素材局限（understand.limitations）", ["缺少真实用户数据"]),
            "target_audience": _spec("string", "目标读者（understand.target_audience）", "独立开发者"),
            "facts": _spec(
                "object_list",
                "可用事实清单（brief_facts，按 facts_for_outline 预算选择）",
                [{"fact_id": "f1", "statement": "SQLite 使用 WAL 模式"}],
                truncation=_trunc(30000, "ctx.budget('facts_for_outline', 默认 30000) + _select_compact_facts"),
            ),
            "target_words": _spec("number", "全文目标字数（ctx.target_words）", 2500),
            "material": _spec(
                "markdown",
                "写作素材（_writing_material_text，按 material_for_outline 预算截断）",
                "项目 README 摘录：MediaFlow AI 是本地优先的自媒体内容工具。",
                truncation=_trunc(24000, "ctx.budget('material_for_outline', 默认 24000) + _ctx_truncate"),
            ),
            "user_requirements": _spec("string", "用户要求（ctx.instruction，缺省「无特殊要求」）", "无特殊要求"),
            "writing_context": _spec(
                "string",
                "作者身份/表达习惯快照（_writing_identity(include_brand=False)）",
                "【作者身份】独立开发者，偏好具体数字。",
            ),
            "style_context": AUTO_SPECS["style_context"],
            "research_findings": _spec(
                "string",
                "源码研究发现精简文本（max_chars=1200）",
                "【源码研究发现】Prompt 模板支持数据库覆盖。",
                truncation=_trunc(1200, "_research_findings_for_prompt(ctx, max_chars=1200)"),
            ),
            "narrative_plan": _spec("object", "叙述规划（_narrative_plan_for_ctx）", _SAMPLE_NARRATIVE_PLAN),
            "narrative_type": _spec("string", "叙述类型 key", "problem_solution"),
            "narrative_label": _spec("string", "叙述类型中文名", "问题-方案"),
            "narrative_guidance": _spec("string", "叙述指导文本", "【叙述指导】按问题-方案推进。"),
            "style_rules": AUTO_SPECS["style_rules"],
        },
        TYPE_STYLE_SPECS,
    ),
    [
        _site(
            "stages.py::stage_editorial_brief",
            "mediaflow/pipeline/stages.py",
            "stage_editorial_brief",
            "pipeline",
            [
                "title",
                "angle",
                "summary",
                "key_points",
                "advantages",
                "limitations",
                "target_audience",
                "facts",
                "target_words",
                "material",
                "user_requirements",
                "writing_context",
                "style_context",
                "research_findings",
                "narrative_plan",
                "narrative_type",
                "narrative_label",
                "narrative_guidance",
                *TYPE_STYLE_KEYS,
            ],
        )
    ],
)

_register(
    "outline",
    _merge(
        {
            "title": _spec("string", "文章标题（ctx.material.title）", "示例：用 MediaFlow AI 搭建本地内容工作流"),
            "angle": _spec("string", "已选角度（angle_selection.angle）", "从本地数据闭环看工具设计"),
            "hook": _spec("string", "开篇钩子（angle_selection.hook）", "为什么生成的文章总像模板？"),
            "brief": _spec("object", "文章策划报告 EditorialBrief（_brief_from_ctx）", _SAMPLE_EDITORIAL_BRIEF),
            "summary": _spec("string", "素材理解摘要（understand.summary）", "项目用本地 SQLite 存储文章、素材与生成记录。"),
            "key_points": _spec("list", "素材理解要点（understand.key_points）", ["本地优先", "FastAPI + SQLite"]),
            "facts": _spec(
                "object_list",
                "事实清单（outline_facts，按 facts_for_outline 预算选择）",
                [{"fact_id": "f1", "statement": "SQLite 使用 WAL 模式"}],
                truncation=_trunc(30000, "ctx.budget('facts_for_outline', 默认 30000) + _select_compact_facts"),
            ),
            "target_words": _spec("number", "全文目标字数（ctx.target_words）", 2500),
            "material": _spec(
                "markdown",
                "写作素材（_writing_material_text，按 material_for_outline 预算截断）",
                "项目 README 摘录：MediaFlow AI 是本地优先的自媒体内容工具。",
                truncation=_trunc(24000, "ctx.budget('material_for_outline', 默认 24000) + _ctx_truncate"),
            ),
            "user_requirements": _spec("string", "用户要求（ctx.instruction，缺省「无特殊要求」）", "无特殊要求"),
            "writing_context": _spec(
                "string",
                "作者身份/表达习惯快照（_writing_identity(include_brand=False)）",
                "【作者身份】独立开发者，偏好具体数字。",
            ),
            "style_context": AUTO_SPECS["style_context"],
            "review_issues": _spec("list", "审查意见列表（重写大纲时传入，否则 None）", []),
            "research_findings": _spec(
                "string",
                "源码研究发现精简文本（max_chars=1500）",
                "【源码研究发现】Prompt 模板支持数据库覆盖。",
                truncation=_trunc(1500, "_research_findings_for_prompt(ctx, max_chars=1500)"),
            ),
            "narrative_plan": _spec("object", "叙述规划（_narrative_plan_for_ctx）", _SAMPLE_NARRATIVE_PLAN),
            "narrative_type": _spec("string", "叙述类型 key", "problem_solution"),
            "narrative_label": _spec("string", "叙述类型中文名", "问题-方案"),
            "narrative_guidance": _spec("string", "叙述指导文本", "【叙述指导】按问题-方案推进。"),
            "style_rules": AUTO_SPECS["style_rules"],
        },
        TYPE_STYLE_SPECS,
    ),
    [
        _site(
            "stages.py::_generate_outline",
            "mediaflow/pipeline/stages.py",
            "_generate_outline",
            "pipeline",
            [
                "title",
                "angle",
                "hook",
                "brief",
                "summary",
                "key_points",
                "facts",
                "target_words",
                "material",
                "user_requirements",
                "writing_context",
                "style_context",
                "review_issues",
                "research_findings",
                "narrative_plan",
                "narrative_type",
                "narrative_label",
                "narrative_guidance",
                *TYPE_STYLE_KEYS,
            ],
        )
    ],
)

_register(
    "outline_review",
    _merge(
        {
            "angle": _spec("string", "已选角度（angle_selection.angle）", "从本地数据闭环看工具设计"),
            "brief": _spec("object", "文章策划报告 EditorialBrief（_brief_from_ctx）", _SAMPLE_EDITORIAL_BRIEF),
            "target_reader": _spec("string", "目标读者（outline.target_reader 或 brief.target_reader）", "独立开发者"),
            "outline": _spec("object_list", "待审查大纲章节列表（outline.sections）", _SAMPLE_OUTLINE),
            "facts": _spec(
                "object_list",
                "事实清单（review_facts，按 facts_for_outline 预算选择）",
                [{"fact_id": "f1", "statement": "SQLite 使用 WAL 模式"}],
                truncation=_trunc(30000, "ctx.budget('facts_for_outline', 默认 30000) + _select_compact_facts"),
            ),
            "outline_quality": _spec(
                "object",
                "确定性大纲质量分析结果（analyze_outline_quality 精简字段）",
                {
                    "ok": True,
                    "issues": [],
                    "warnings": [],
                    "duplicate_pairs": [],
                    "title_pattern_repeats": [],
                    "readme_paraphrase": [],
                    "off_brief": [],
                    "similar_question_pairs": [],
                    "information_gain_issues": [],
                    "evidence_gaps": [],
                    "dependencies": {},
                    "role_counts": {},
                    "research_report_consecutive": [],
                },
            ),
            "target_words": _spec("number", "全文目标字数（ctx.target_words）", 2500),
            "research_findings": _spec(
                "string",
                "源码研究发现精简文本（max_chars=1500）",
                "【源码研究发现】Prompt 模板支持数据库覆盖。",
                truncation=_trunc(1500, "_research_findings_for_prompt(ctx, max_chars=1500)"),
            ),
        },
        TYPE_STYLE_SPECS,
    ),
    [
        _site(
            "stages.py::stage_outline_review",
            "mediaflow/pipeline/stages.py",
            "stage_outline_review",
            "pipeline",
            [
                "angle",
                "brief",
                "target_reader",
                "outline",
                "facts",
                "outline_quality",
                "target_words",
                "research_findings",
                *TYPE_STYLE_KEYS,
            ],
        )
    ],
)

# 写作模板（creative 按文章类型路由 / faithful 分支）
for _writing_key in ("article", "article_tutorial", "article_recommend", "technical", "summary"):
    _register(
        _writing_key,
        _merge(WRITING_COMMON_SPECS, TYPE_STYLE_SPECS, AUTO_SPECS),
        [
            _site(
                f"stages.py::stage_writing({_writing_key})",
                "mediaflow/pipeline/stages.py",
                "stage_writing",
                "pipeline",
                WRITING_CALL_VARS,
            )
        ],
    )

_register(
    "faithful",
    {
        "chunk": _spec(
            "markdown",
            "忠实模式原文片段（_faithful_chunk_for(section, material_text)）",
            "原文片段：MediaFlow AI 是本地优先的自媒体内容工具，数据保存在 SQLite。",
            truncation=_trunc(12000, "ctx.budget('material_for_writing', 默认 12000) + _ctx_truncate"),
        ),
        "style_context": AUTO_SPECS["style_context"],
        "writing_context": _spec("string", "作者身份/表达习惯快照（按章节定位）", "【作者身份】独立开发者，偏好具体数字。"),
        "author_style_context": _spec(
            "markdown", "统一作者风格约束文本（build_author_style_text）", "【作者风格统一约束】\n- 保持原文事实与顺序"
        ),
    },
    [
        _site(
            "stages.py::stage_writing(faithful)",
            "mediaflow/pipeline/stages.py",
            "stage_writing",
            "pipeline",
            ["chunk", "style_context", "writing_context", "author_style_context"],
        )
    ],
)

_register(
    "style_structure_plan",
    {
        "article": _spec(
            "markdown",
            "待规划正文或章节标题摘要（超过 article_for_style_polish 预算时改用 section_outline）",
            "# 标题\n\n## 为什么需要本地内容工作流\n正文……",
            truncation=_trunc(24000, "ctx.budget('article_for_style_polish', 默认 24000)"),
        ),
        "section_outline": _spec(
            "string", "全文章节标题与摘要（render_section_outline）", "1. 为什么需要本地内容工作流（约 600 字）\n2. 核心机制"
        ),
        "article_type": _spec("string", "文章类型 key（ctx.article_type）", "deep_analysis"),
        "article_type_label": _spec("string", "文章类型中文名", "深度解读"),
        "style_polish_profile": _spec(
            "object",
            "风格润色 profile（调用方传入；当前模板未引用）",
            {"key": "deep_analysis", "label": "深度解读", "restructure_allowed": True},
        ),
        "style_polish_guidance": _spec(
            "string", "风格润色指导（render_style_polish_guidance）", "【风格润色指导】保留事实与数字，只调整表达节奏。"
        ),
        "platform_style_guidance": _spec(
            "string",
            "发布平台表达风格指导（render_platform_style_guidance；generic 为空）",
            "【发布平台表达风格：微信公众号】短段落、自然口语。",
        ),
        "project_editorial_guidance": _spec(
            "string", "项目编辑指导（render_project_editorial_guidance）", "【项目编辑指导】围绕真实使用场景给出判断。"
        ),
        "fulltext_edit_plan": _spec(
            "string", "全文编辑计划文本（render_fulltext_edit_plan）", "全文编辑计划：\n1. 第 2 章删除与第 1 章重复的结论。"
        ),
        "author_style_guidance": _spec("string", "结构化作者风格基线", "【作者表达基线】少用形容词，多用动词和数字。"),
        "writing_context": _spec(
            "string", "作者身份/表达习惯快照（_writing_identity(include_brand=False)）", "【作者身份】独立开发者，偏好具体数字。"
        ),
        "style_habits_guidance": _spec(
            "string", "多篇终稿归纳的表达习惯（render_stable_habits）", "【稳定表达习惯】偏好先结论后论据。"
        ),
        "style_guard_guidance": _spec(
            "string", "模板化表达/重复句式守卫提示（render_style_guard_guidance）", "【表达守卫】未发现模板化表达。"
        ),
        "author_style_context": _spec(
            "markdown", "统一作者风格约束文本", "【作者风格统一约束】\n- 第一人称经验只用于已发生的事实"
        ),
        "style_rules": AUTO_SPECS["style_rules"],
    },
    [
        _site(
            "stages.py::stage_style_polish(structure-plan)",
            "mediaflow/pipeline/stages.py",
            "stage_style_polish",
            "pipeline",
            [
                "article",
                "section_outline",
                "article_type",
                "article_type_label",
                "style_polish_profile",
                "style_polish_guidance",
                "platform_style_guidance",
                "project_editorial_guidance",
                "fulltext_edit_plan",
                "author_style_guidance",
                "writing_context",
                "style_habits_guidance",
                "style_guard_guidance",
                "author_style_context",
            ],
        )
    ],
)

_register(
    "style_polish",
    {
        "article": _spec(
            "markdown",
            "当前待润色正文片段（_split_deai_chunks 分块）",
            "## 为什么需要本地内容工作流\n本地优先让内容资产可控……",
            truncation=_trunc(None, "_split_deai_chunks 分块（单块上限 DEAI_CHUNK_CHARS）"),
        ),
        "chunk_index": _spec("number", "分块序号（从 1 开始）", 1),
        "chunk_total": _spec("number", "总分块数", 1),
        "article_type": _spec("string", "文章类型 key（ctx.article_type）", "deep_analysis"),
        "article_type_label": _spec("string", "文章类型中文名", "深度解读"),
        "author_style_guidance": _spec("string", "结构化作者风格基线", "【作者表达基线】少用形容词，多用动词和数字。"),
        "writing_context": _spec("string", "作者身份/表达习惯快照", "【作者身份】独立开发者，偏好具体数字。"),
        "style_polish_profile": _spec(
            "object",
            "风格润色 profile（render_style_polish_profile；模板用 restructure_allowed 分支）",
            {"key": "deep_analysis", "label": "深度解读", "restructure_allowed": True},
        ),
        "style_polish_guidance": _spec("string", "风格润色指导", "【风格润色指导】保留事实与数字，只调整表达节奏。"),
        "platform_style_guidance": _spec(
            "string",
            "发布平台表达风格指导（render_platform_style_guidance；generic 为空）",
            "【发布平台表达风格：微信公众号】短段落、自然口语。",
        ),
        "project_editorial_guidance": _spec("string", "项目编辑指导", "【项目编辑指导】围绕真实使用场景给出判断。"),
        "structure_plan_summary": _spec(
            "string", "结构规划摘要（render_structure_plan_summary）", "结构规划：保留 4 章，合并重复卖点。"
        ),
        "style_habits_guidance": _spec("string", "稳定表达习惯文本", "【稳定表达习惯】偏好先结论后论据。"),
        "style_guard_guidance": _spec("string", "表达守卫提示文本", "【表达守卫】未发现模板化表达。"),
        "author_style_context": _spec(
            "markdown", "统一作者风格约束文本", "【作者风格统一约束】\n- 第一人称经验只用于已发生的事实"
        ),
        "style_rules": AUTO_SPECS["style_rules"],
    },
    [
        _site(
            "stages.py::stage_style_polish",
            "mediaflow/pipeline/stages.py",
            "stage_style_polish",
            "pipeline",
            [
                "article",
                "chunk_index",
                "chunk_total",
                "article_type",
                "article_type_label",
                "author_style_guidance",
                "writing_context",
                "style_polish_profile",
                "style_polish_guidance",
                "platform_style_guidance",
                "project_editorial_guidance",
                "structure_plan_summary",
                "style_habits_guidance",
                "style_guard_guidance",
                "author_style_context",
            ],
        )
    ],
)

_register(
    "titles",
    _merge(
        {
            "title_count": _spec("number", "期望标题数量（固定 6）", 6),
            "summary": _spec(
                "string", "摘要（understand.summary / 文章正文前 1200 字）", "项目用本地 SQLite 存储文章、素材与生成记录。"
            ),
            "angle": _spec("string", "已选角度（angle_selection.angle）", "从本地数据闭环看工具设计"),
            "key_data": _spec("object_list", "关键真实数字（understand.key_data）", [{"value": "1200", "context": "测试用例数"}]),
            "user_requirements": _spec("string", "用户要求（instruction 或「无特殊要求」）", "无特殊要求"),
            "writing_context": _spec(
                "string",
                "作者身份/表达习惯快照（_writing_identity(include_brand=False)）",
                "【作者身份】独立开发者，偏好具体数字。",
            ),
            "project_editorial_guidance": _spec(
                "string", "项目编辑指导（render_project_editorial_guidance）", "【项目编辑指导】围绕真实使用场景给出判断。"
            ),
            "style_rules": AUTO_SPECS["style_rules"],
        },
        TYPE_STYLE_SPECS,
    ),
    [
        _site(
            "stages.py::stage_title_generation",
            "mediaflow/pipeline/stages.py",
            "stage_title_generation",
            "pipeline",
            [
                "title_count",
                "summary",
                "angle",
                "key_data",
                "user_requirements",
                "writing_context",
                "project_editorial_guidance",
                *TYPE_STYLE_KEYS,
            ],
        ),
        _site(
            "ai_service.py::generate_titles_for_article",
            "mediaflow/services/ai_service.py",
            "AIService.generate_titles_for_article",
            "service",
            ["title_count", "summary", "angle", "key_data", "user_requirements"],
        ),
        _site(
            "pipeline_service.py::regenerate_titles",
            "mediaflow/services/pipeline_service.py",
            "PipelineService.regenerate_titles",
            "service",
            [
                "title_count",
                "summary",
                "angle",
                "key_data",
                "user_requirements",
                "article_type",
                "article_type_guidance",
                "author_style_guidance",
                "review_checklist",
            ],
        ),
    ],
)

_register(
    "quality_review",
    _merge(
        {
            "article": _spec(
                "markdown",
                "待审文章正文（_assembled_content(ctx)，按 article_for_review 预算截断）",
                "## 为什么需要本地内容工作流\n本地优先让内容资产可控……",
                truncation=_trunc(30000, "ctx.budget('article_for_review', 默认 30000) + _ctx_truncate"),
            ),
            "brief": _spec("object", "文章策划报告 EditorialBrief（_brief_from_ctx）", _SAMPLE_EDITORIAL_BRIEF),
            "facts": _spec(
                "object_list",
                "事实清单（review_facts，按 facts_for_review 预算选择）",
                [{"fact_id": "f1", "statement": "SQLite 使用 WAL 模式"}],
                truncation=_trunc(30000, "ctx.budget('facts_for_review', 默认 30000) + _select_compact_facts"),
            ),
            "target_words": _spec("number", "全文目标字数（ctx.target_words）", 2500),
            "narrative_plan": _spec(
                "object", "叙述规划（_narrative_plan_for_ctx(sections=outline_sections)）", _SAMPLE_NARRATIVE_PLAN
            ),
            "narrative_type": _spec("string", "叙述类型 key", "problem_solution"),
            "narrative_label": _spec("string", "叙述类型中文名", "问题-方案"),
            "narrative_guidance": _spec("string", "叙述指导文本", "【叙述指导】按问题-方案推进。"),
            "whole_article_review": _spec(
                "object", "全文整体阅读报告（build_whole_article_review；当前模板未引用）", _SAMPLE_WHOLE_ARTICLE_REVIEW
            ),
            "whole_article_prompt": _spec(
                "object",
                "全文整体阅读精简字段（summary/must_edit/edits/warnings/metrics/narrative_fit）",
                _SAMPLE_WHOLE_ARTICLE_PROMPT,
            ),
            "author_voice": _spec("object", "作者声音评估（whole_article_review.author_voice）", _SAMPLE_AUTHOR_VOICE),
            "project_editorial_guidance": _spec("string", "项目编辑指导", "【项目编辑指导】围绕真实使用场景给出判断。"),
        },
        TYPE_STYLE_SPECS,
    ),
    [
        _site(
            "stages.py::stage_quality_review",
            "mediaflow/pipeline/stages.py",
            "stage_quality_review",
            "pipeline",
            [
                "article",
                "brief",
                "facts",
                "target_words",
                "narrative_plan",
                "narrative_type",
                "narrative_label",
                "narrative_guidance",
                "whole_article_review",
                "whole_article_prompt",
                "author_voice",
                "project_editorial_guidance",
                *TYPE_STYLE_KEYS,
            ],
        )
    ],
)

_register(
    "quality_revise",
    _merge(
        {
            "title": _spec(
                "string", "文章标题（ctx.material.title / article.title）", "示例：用 MediaFlow AI 搭建本地内容工作流"
            ),
            "instructions": _spec("string", "用户修订要求（ctx.instruction / instructions，缺省「（无）」）", "（无）"),
            "issues_json": _spec(
                "json_string",
                "待修订问题清单 JSON（issues_payload / 选中 issues）",
                json.dumps(
                    [
                        {
                            "issue_id": "qr-1",
                            "issue_type": "quality_review",
                            "message": "结论缺少证据",
                            "excerpt": "本地优先一定更好。",
                            "action": "rewrite",
                            "suggestion": "补充事实清单中的证据",
                        }
                    ],
                    ensure_ascii=False,
                ),
            ),
            "facts_json": _spec(
                "json_string",
                "事实清单 JSON（compact_facts_for_prompt(limit=30)）",
                _SAMPLE_FACTS_JSON,
            ),
            "claims_json": _spec(
                "json_string",
                "未验证/冲突/确定性违规 Claim 清单 JSON",
                json.dumps([{"issue": "unverified_claim", "message": "未找到来源"}], ensure_ascii=False),
            ),
            "editorial_revisions": _spec(
                "object_list",
                "编辑质量修订建议（build_editorial_quality_review.required_revisions）",
                [
                    {
                        "revision_id": "eq-1",
                        "issue_type": "repetition",
                        "message": "同一结论重复解释",
                        "excerpt": "如前所述……",
                        "action": "rewrite",
                        "suggestion": "删除重复解释，补充新证据",
                    }
                ],
            ),
            "fulltext_edit_plan": _spec(
                "string", "全文编辑计划文本（render_fulltext_edit_plan）", "全文编辑计划：\n1. 第 2 章删除与第 1 章重复的结论。"
            ),
            "narrative_plan": _spec(
                "object", "叙述规划（_narrative_plan_for_ctx(sections=outline_sections)）", _SAMPLE_NARRATIVE_PLAN
            ),
            "narrative_type": _spec("string", "叙述类型 key", "problem_solution"),
            "narrative_label": _spec("string", "叙述类型中文名", "问题-方案"),
            "narrative_guidance": _spec("string", "叙述指导文本", "【叙述指导】按问题-方案推进。"),
            "whole_article_review": _spec("object", "全文整体阅读报告（whole_review）", _SAMPLE_WHOLE_ARTICLE_REVIEW),
            "whole_article_prompt": _spec("object", "全文整体阅读精简字段", _SAMPLE_WHOLE_ARTICLE_PROMPT),
            "project_editorial_guidance": _spec("string", "项目编辑指导", "【项目编辑指导】围绕真实使用场景给出判断。"),
            "project_editorial_report": _spec(
                "object", "项目编辑检查报告（editorial.project_editorial）", {"ok": True, "issues": [], "checks": []}
            ),
            "author_voice": _spec(
                "object", "作者声音评估（review.author_voice 或 whole_review.author_voice）", _SAMPLE_AUTHOR_VOICE
            ),
            "content": _spec(
                "markdown",
                "待修订文章正文（original，按 article_for_review 预算截断）",
                "## 为什么需要本地内容工作流\n本地优先让内容资产可控……",
                truncation=_trunc(
                    30000,
                    "ctx.budget('article_for_review', 默认 30000) + _ctx_truncate；"
                    "quality/service.py 为 _truncate_content[:30000]",
                ),
            ),
            "style_rules": AUTO_SPECS["style_rules"],
        },
        TYPE_STYLE_SPECS,
    ),
    [
        _site(
            "stages.py::stage_quality_revise",
            "mediaflow/pipeline/stages.py",
            "stage_quality_revise",
            "pipeline",
            [
                "title",
                "instructions",
                "issues_json",
                "facts_json",
                "claims_json",
                "editorial_revisions",
                "fulltext_edit_plan",
                "narrative_plan",
                "narrative_type",
                "narrative_label",
                "narrative_guidance",
                "whole_article_review",
                "whole_article_prompt",
                "project_editorial_guidance",
                "project_editorial_report",
                "author_voice",
                "content",
                *TYPE_STYLE_KEYS,
            ],
        ),
        _site(
            "quality/service.py::QualityService.revise",
            "mediaflow/quality/service.py",
            "QualityService.revise",
            "service",
            ["title", "instructions", "issues_json", "facts_json", "claims_json", "content"],
        ),
    ],
)

_register(
    "deai",
    {
        "article": _spec(
            "markdown",
            "去 AI 味正文片段（body_for_deai 按 article_for_deai 预算截断后 _split_deai_chunks 分块）",
            "## 为什么需要本地内容工作流\n值得注意的是，本地优先让内容资产可控……",
            truncation=_trunc(30000, "ctx.budget('article_for_deai', 默认 30000) + _ctx_truncate + _split_deai_chunks"),
        ),
        "chunk_index": _spec("number", "分块序号（从 1 开始）", 1),
        "chunk_total": _spec("number", "总分块数", 1),
        "author_style_guidance": _spec(
            "string", "结构化作者风格基线（_style_guidance_for_ctx）", "【作者表达基线】少用形容词，多用动词和数字。"
        ),
        "style_guard_guidance": _spec("string", "表达守卫提示（render_style_guard_guidance）", "【表达守卫】未发现模板化表达。"),
        "style_habits_guidance": _spec("string", "稳定表达习惯（render_stable_habits）", "【稳定表达习惯】偏好先结论后论据。"),
        "author_style_context": _spec(
            "markdown",
            "统一作者风格约束文本（build_author_style_text(stage='deai')）",
            "【作者风格统一约束】\n- 第一人称经验只用于已发生的事实",
        ),
    },
    [
        _site(
            "stages.py::stage_deai",
            "mediaflow/pipeline/stages.py",
            "stage_deai",
            "pipeline",
            [
                "article",
                "chunk_index",
                "chunk_total",
                "author_style_guidance",
                "style_guard_guidance",
                "style_habits_guidance",
                "author_style_context",
            ],
        )
    ],
)

_register(
    "quality_evaluate",
    {
        "title": _spec("string", "文章标题（title 参数）", "示例：用 MediaFlow AI 搭建本地内容工作流"),
        "target_words": _spec("number", "目标字数（target_words 或「未指定」）", 2500),
        "metrics_json": _spec(
            "json_string",
            "确定性检查指标 JSON（run_deterministic_checks.metrics）",
            json.dumps({"chars": 2100, "paragraphs": 12, "sections": 4}, ensure_ascii=False),
        ),
        "deterministic_issues_json": _spec(
            "json_string",
            "确定性检查问题 JSON（最多 _MAX_PROMPT_ISSUES=12 条）",
            json.dumps(
                [{"issue_id": "det-1", "severity": "minor", "message": "段落偏长", "suggestion": "拆分段落"}],
                ensure_ascii=False,
            ),
            truncation=_trunc(None, "report.issues[:_MAX_PROMPT_ISSUES]，_MAX_PROMPT_ISSUES=12"),
        ),
        "facts_json": _spec(
            "json_string",
            "事实清单 JSON（_facts_json，compact_facts_for_prompt(limit=30)）",
            _SAMPLE_FACTS_JSON,
        ),
        "sources_json": _spec(
            "json_string",
            "来源摘要 JSON（_sources_summary）",
            json.dumps(
                [{"id": "src-1", "title": "示例项目 README", "url": "https://github.com/example/demo"}], ensure_ascii=False
            ),
        ),
        "article_type": _spec("string", "文章类型 key（ctx.article_type；当前模板未引用）", "deep_analysis"),
        "article_type_guidance": _spec(
            "string", "文章类型指导（render_article_type_guidance）", "【文章类型指导·深度解读】先给结论，再给证据链。"
        ),
        "quality_review_guidance": _spec(
            "string", "质量审查指导（render_quality_review_guidance）", "【质量审查重点】检查结论与证据是否匹配。"
        ),
        "quality_review_profile": _spec(
            "object", "文章类型质量审查 profile", {"key": "deep_analysis", "label": "深度解读", "max_claims": 15}
        ),
        "content": _spec(
            "markdown",
            "待审正文（_truncate_content，超 30000 字追加截断说明）",
            "## 为什么需要本地内容工作流\n本地优先让内容资产可控……",
            truncation=_trunc(30000, "quality/service.py::_truncate_content，_MAX_PROMPT_CONTENT=30000"),
        ),
        "style_rules": AUTO_SPECS["style_rules"],
    },
    [
        _site(
            "quality/service.py::QualityService.evaluate",
            "mediaflow/quality/service.py",
            "QualityService.evaluate",
            "service",
            [
                "title",
                "target_words",
                "metrics_json",
                "deterministic_issues_json",
                "facts_json",
                "sources_json",
                "article_type",
                "article_type_guidance",
                "quality_review_guidance",
                "quality_review_profile",
                "content",
            ],
        )
    ],
)

_register(
    "deai_analyze",
    {
        "article": _spec(
            "markdown",
            "待扫描文章正文（article.content，前 30000 字）",
            "## 为什么需要本地内容工作流\n值得注意的是，本地优先让内容资产可控……",
            truncation=_trunc(30000, "deai/service.py::analyze content[:30000]"),
        ),
        "intensity": _spec("string", "去 AI 味强度（standard / gentle / aggressive 等）", "standard"),
    },
    [
        _site(
            "deai/service.py::DeAIService.analyze",
            "mediaflow/deai/service.py",
            "DeAIService.analyze",
            "service",
            ["article", "intensity"],
        )
    ],
)

_register(
    "deai_rewrite",
    {
        "article": _spec(
            "markdown",
            "待改写正文（content，前 MAX_ARTICLE_CHARS=40000 字）",
            "## 为什么需要本地内容工作流\n值得注意的是，本地优先让内容资产可控……",
            truncation=_trunc(40000, "deai/rewriter.py::rewrite content[:MAX_ARTICLE_CHARS]，MAX_ARTICLE_CHARS=40000"),
        ),
        "issues": _spec(
            "object_list",
            "本次要修订的 AI 味问题（按强度过滤后最多 40 条）",
            [
                {
                    "category": "structure",
                    "severity": "minor",
                    "excerpt": "首先……其次……",
                    "message": "模板化过渡",
                    "suggestion": "直接陈述",
                }
            ],
            truncation=_trunc(None, "scoped_issues[:40]"),
        ),
        "intensity": _spec("string", "去 AI 味强度", "standard"),
        "intensity_instructions": _spec(
            "string", "强度对应的改写要求（_intensity_instructions）", "标准：优先消除模板化过渡与空泛总结，保留全部事实。"
        ),
        "protected": _spec(
            "object",
            "必须原样保留的事实快照（数字/版本/日期/命令/代码块计数/行内代码/URL 数）",
            {
                "numbers": ["1200", "30%"],
                "versions": ["v1.2.0"],
                "dates": ["2026-12-21"],
                "commands": ["npm run build"],
                "code_block_count": 1,
                "inline_code": ["fastapi"],
                "url_count": 2,
            },
        ),
        "style_rules": AUTO_SPECS["style_rules"],
    },
    [
        _site(
            "deai/rewriter.py::DeAIRewriter.rewrite",
            "mediaflow/deai/rewriter.py",
            "DeAIRewriter.rewrite",
            "service",
            ["article", "issues", "intensity", "intensity_instructions", "protected"],
        )
    ],
)

_register(
    "deai_validate",
    {
        "article": _spec(
            "markdown",
            "待评分文章正文（前 30000 字）",
            "## 为什么需要本地内容工作流\n本地优先让内容资产可控……",
            truncation=_trunc(30000, "deai/scoring.py::ai_scores content[:30000]"),
        ),
        "style_rules": AUTO_SPECS["style_rules"],
    },
    [
        _site(
            "deai/scoring.py::ai_scores",
            "mediaflow/deai/scoring.py",
            "ai_scores",
            "service",
            ["article"],
        )
    ],
)

_register(
    "paragraph_assist",
    {
        "action": _spec("string", "段落操作类型（PARAGRAPH_ACTIONS 的 key）", "polish"),
        "action_label": _spec("string", "段落操作中文名（PARAGRAPH_ACTIONS[action]）", "润色"),
        "selection": _spec("string", "选中的段落文本（cleaned_sel）", "这段可以更具体。"),
        "context_before": _spec(
            "string",
            "选区前文（最后 600 字）",
            "上一段结尾：本地优先减少了外部依赖。",
            truncation=_trunc(600, "(context_before or '')[-600:]"),
        ),
        "context_after": _spec(
            "string",
            "选区后文（前 600 字）",
            "下一段开头：接下来看存储实现。",
            truncation=_trunc(600, "(context_after or '')[:600]"),
        ),
        "tone": _spec("string", "期望语气（tone）", "克制"),
        "user_instruction": _spec("string", "用户补充指令（instruction）", "更口语一点"),
        "reliable_material": _spec(
            "string",
            "关联的可靠素材摘录（前 6000 字）",
            "素材：MediaFlow AI 使用 SQLite WAL 模式存储文章与生成记录。",
            truncation=_trunc(6000, "reliable_material[:6000]"),
        ),
        "style_context": AUTO_SPECS["style_context"],
        "article_type": _spec("string", "文章类型 key（当前模板未引用）", "deep_analysis"),
        "article_type_guidance": _spec(
            "string", "文章类型指导（render_article_type_guidance）", "【文章类型指导·深度解读】先给结论，再给证据链。"
        ),
        "author_style_guidance": _spec(
            "string", "结构化作者风格基线（render_style_guidance）", "【作者表达基线】少用形容词，多用动词和数字。"
        ),
        "review_checklist": _spec("string", "审稿清单（当前模板未引用）", "- 结论是否有证据支撑\n- 是否出现空泛总结"),
    },
    [
        _site(
            "ai_service.py::assist_paragraph",
            "mediaflow/services/ai_service.py",
            "AIService.assist_paragraph",
            "service",
            [
                "action",
                "action_label",
                "selection",
                "context_before",
                "context_after",
                "tone",
                "user_instruction",
                "reliable_material",
                "style_context",
                "article_type",
                "article_type_guidance",
                "author_style_guidance",
                "review_checklist",
            ],
        )
    ],
)

_register(
    "style_extract",
    {
        "title": _spec("string", "文章标题（title 参数）", "示例：用 MediaFlow AI 搭建本地内容工作流"),
        "platform": _spec("string", "发布平台（platform）", "wechat"),
        "article_type": _spec("string", "文章类型（article_type 或「通用」）", "deep_analysis"),
        "diff_stats": _spec(
            "object", "段落差异统计（analyze_paragraph_diff.stats）", {"added": 120, "removed": 45, "changed": 8}
        ),
        "similarity": _spec("number", "AI 初稿与终稿相似度（similarity_ratio）", 0.82),
        "excerpts": _spec(
            "object_list",
            "修改片段（extract_excerpts(diff)，最多 8 条）",
            [{"before": "原句……", "after": "改写后的句子……", "reason": "更具体"}],
            truncation=_trunc(None, "extract_excerpts(diff)[:8]"),
        ),
        "moved_blocks": _spec(
            "object_list",
            "段落移动（diff.paragraph_moves，最多 4 条）",
            [{"from": 3, "to": 1, "summary": "把结论提前"}],
            truncation=_trunc(None, "diff.paragraph_moves[:4]"),
        ),
        "heading_changes": _spec(
            "object_list",
            "标题变化（diff.heading_changes，最多 4 条）",
            [{"before": "二、实现", "after": "二、核心机制"}],
            truncation=_trunc(None, "diff.heading_changes[:4]"),
        ),
        "technical_additions": _spec(
            "object_list",
            "技术细节补充（diff.technical_additions，最多 4 条）",
            [{"text": "补充了事务边界说明"}],
            truncation=_trunc(None, "diff.technical_additions[:4]"),
        ),
        "hollow_removals": _spec(
            "object_list",
            "空话删除（diff.hollow_removals，最多 4 条）",
            [{"text": "删除了空泛总结"}],
            truncation=_trunc(None, "diff.hollow_removals[:4]"),
        ),
        "fact_corrections_count": _spec("number", "事实修正条数（len(diff.fact_corrections)）", 1),
        "ai_draft_sample": _spec(
            "markdown",
            "AI 初稿样本（前 3000 字）",
            "AI 初稿：本地优先是一种设计理念……",
            truncation=_trunc(3000, "ai_draft[:3000]"),
        ),
        "final_sample": _spec(
            "markdown",
            "终稿样本（前 4000 字）",
            "终稿：本地优先让内容资产可控……",
            truncation=_trunc(4000, "final_draft[:4000]"),
        ),
        "deai_diff_summary": _spec("object", "去 AI 味阶段差异统计（无则 None）", {"changed": 6}),
    },
    [
        _site(
            "style/extraction_service.py::extract_preferences",
            "mediaflow/style/extraction_service.py",
            "extract_preferences",
            "service",
            [
                "title",
                "platform",
                "article_type",
                "diff_stats",
                "similarity",
                "excerpts",
                "moved_blocks",
                "heading_changes",
                "technical_additions",
                "hollow_removals",
                "fact_corrections_count",
                "ai_draft_sample",
                "final_sample",
                "deai_diff_summary",
            ],
        )
    ],
)

_register(
    "style_compare",
    {
        "variant": _spec("string", "对比版本（COMPARE_VARIANTS：A/B/C）", "B"),
        "variant_label": _spec("string", "版本中文名（VARIANT_LABELS）", "个人风格版"),
        "platform_label": _spec("string", "平台中文名（PLATFORM_LABELS）", "公众号"),
        "article_type_label": _spec("string", "文章类型中文名（ARTICLE_TYPE_LABELS）", "深度解读"),
        "material_title": _spec("string", "素材标题（material.material_title）", "示例素材标题"),
        "material": _spec(
            "markdown", "素材正文（material.material_text）", "素材正文：MediaFlow AI 是本地优先的自媒体内容工具……"
        ),
        "facts_block": _spec("string", "素材事实清单（每行 - 事实）", "- MediaFlow AI 使用 SQLite WAL 模式"),
        "instruction": _spec("string", "用户指令（instruction）", "重点解释技术设计"),
        "target_words": _spec("number", "目标字数（target_words）", 1200),
        "writing_context": _spec(
            "string", "版本对应的作者上下文（variant_style_context_text）", "【作者身份】独立开发者，偏好具体数字。"
        ),
        "style_context": _spec("string", "版本对应的风格上下文（variant_extra_style_text）", "【风格规则】段落短句为主。"),
        "visual_habits": _spec("string", "版本对应的视觉/排版习惯（variant_visual_text）", "每节 2-3 段，段间留空行。"),
        "faithful_guarded": _spec("boolean", "是否启用忠实保护（faithful_guarded 且 variant 为 B/C）", True),
    },
    [
        _site(
            "style/compare_service.py::StyleCompareService.compare",
            "mediaflow/style/compare_service.py",
            "StyleCompareService.compare",
            "service",
            [
                "variant",
                "variant_label",
                "platform_label",
                "article_type_label",
                "material_title",
                "material",
                "facts_block",
                "instruction",
                "target_words",
                "writing_context",
                "style_context",
                "visual_habits",
                "faithful_guarded",
            ],
        )
    ],
)

_register(
    "style_test",
    {
        "topic": _spec("string", "试写主题（topic）", "如何设计本地优先的内容工具"),
        "platform": _spec("string", "发布平台（platform / resolved_platform）", "wechat"),
        "style_context": AUTO_SPECS["style_context"],
        "writing_context": _spec(
            "string", "作者身份/表达习惯快照（build_writing_context）", "【作者身份】独立开发者，偏好具体数字。"
        ),
    },
    [
        _site(
            "style/ab_service.py::ABService.run(plain)",
            "mediaflow/style/ab_service.py",
            "ABService.run",
            "service",
            ["topic", "platform", "style_context"],
        ),
        _site(
            "style/ab_service.py::ABService.run(styled)",
            "mediaflow/style/ab_service.py",
            "ABService.run",
            "service",
            ["topic", "platform", "style_context", "writing_context"],
        ),
        _site(
            "style/ab_service.py::ABService.run_with_reference(plain)",
            "mediaflow/style/ab_service.py",
            "ABService.run_with_reference",
            "service",
            ["topic", "platform", "style_context"],
        ),
        _site(
            "style/ab_service.py::ABService.run_with_reference(styled)",
            "mediaflow/style/ab_service.py",
            "ABService.run_with_reference",
            "service",
            ["topic", "platform", "style_context", "writing_context"],
        ),
    ],
)

_register(
    "style_import",
    {
        "articles": _spec(
            "object_list",
            "历史文章样本列表（历史风格导入模板，当前代码无现役调用方）",
            [{"title": "示例文章", "content": "正文……", "platform": "wechat"}],
        ),
        "platform": _spec("string", "发布平台（历史模板参数，当前无现役调用方）", "wechat"),
    },
    [],
)

_register(
    "trending_analyze",
    {
        "source": _spec("string", "热点来源（topic.source）", "hackernews"),
        "title": _spec("string", "热点标题（topic.title）", "Show HN: Local-first writing tool"),
        "url": _spec("string", "热点链接（topic.url）", "https://news.ycombinator.com/item?id=1"),
        "summary": _spec("string", "热点摘要（topic.summary）", "一个本地优先的写作工具"),
        "metric": _spec("string", "热度指标（topic.metric，缺省空串）", "320 points"),
        "published_at": _spec("string", "发布时间 ISO 字符串（topic.published_at，缺省空串）", "2026-12-20T10:00:00"),
        "category": _spec("string", "分类（topic.category）", "tech"),
    },
    [
        _site(
            "trending_service.py::TrendingService.analyze",
            "mediaflow/services/trending_service.py",
            "TrendingService.analyze",
            "service",
            ["source", "title", "url", "summary", "metric", "published_at", "category"],
        )
    ],
)


# ---------------------------------------------------------------------------
# 查询 / 测试变量 / 注入检查
# ---------------------------------------------------------------------------


def contract_for(key: str) -> dict[str, Any] | None:
    return TEMPLATE_VARIABLES.get(key)


def sample_variables(key: str) -> dict[str, Any]:
    """按调用点契约生成一份可直接渲染的测试变量（深拷贝，避免被修改）。"""
    contract = contract_for(key)
    if not contract:
        return {}
    return {name: deepcopy(spec["sample"]) for name, spec in contract["variables"].items()}


def template_variable_meta(key: str) -> dict[str, Any]:
    """返回某模板的变量说明与调用点清单（供 API/前端展示）。"""
    contract = contract_for(key)
    if not contract:
        return {
            "variables": [],
            "call_sites": [],
            "catalog_known": False,
        }
    variables = []
    for name, spec in contract["variables"].items():
        truncation = spec.get("truncation") or {}
        variables.append(
            {
                "name": name,
                "type": spec["type"],
                "type_label": spec["type_label"],
                "description": spec["description"],
                "sample": deepcopy(spec["sample"]),
                "origin": spec["origin"],
                "auto_injected": name in AUTO_VARIABLE_NAMES,
                "truncation_rule": truncation.get("rule") or "",
                "truncation_limit": truncation.get("limit"),
            }
        )
    return {
        "variables": variables,
        "call_sites": deepcopy(contract["call_sites"]),
        "catalog_known": True,
    }


def _is_empty_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, set, dict)):
        return len(value) == 0
    return False


def _value_chars(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value)
    if isinstance(value, (list, tuple, set, dict)):
        return len(json.dumps(value, ensure_ascii=False, default=str))
    return len(str(value))


def _value_preview(value: Any) -> tuple[str, bool]:
    if value is None:
        return "", False
    if isinstance(value, str):
        text = value
    elif isinstance(value, (list, tuple, set, dict)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value)
    if len(text) <= PREVIEW_CHARS:
        return text, False
    return text[:PREVIEW_CHARS], True


def _infer_spec(name: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        type_ = "boolean"
    elif isinstance(value, (int, float)):
        type_ = "number"
    elif isinstance(value, dict):
        type_ = "object"
    elif isinstance(value, (list, tuple, set)):
        type_ = "object_list"
    elif isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith(("{", "[")):
            try:
                json.loads(stripped)
                type_ = "json_string"
            except Exception:  # noqa: BLE001
                type_ = "string"
        else:
            type_ = "string"
    else:
        type_ = "string"
    return {
        "type": type_,
        "type_label": VAR_TYPE_LABELS.get(type_, type_),
        "description": "模板引用/测试输入中存在，但调用点变量契约未登记（可能来自新改动）",
        "sample": None,
        "truncation": None,
        "origin": "unknown",
    }


def evaluate_injection(
    key: str,
    template_refs: list[str],
    provided_variables: dict[str, Any],
    merged_variables: dict[str, Any],
    *,
    fallback_variables: set[str] | None = None,
) -> dict[str, Any]:
    """对比模板引用、测试变量与真实调用点，产出变量注入检查。

    - template_refs: 模板实际引用的变量（jinja2.meta.find_undeclared_variables）
    - provided_variables: 测试输入原始变量（用户编辑的 JSON）
    - merged_variables: 经过 PromptManager.render 同口径注入 style_rules/style_context 后
      真正传给 Jinja2 的变量
    """
    contract = contract_for(key)
    specs: dict[str, dict[str, Any]] = contract["variables"] if contract else {}
    fallback_set = set(fallback_variables or set())
    refs_set = set(template_refs)
    provided_keys = set(provided_variables.keys())
    merged_keys = set(merged_variables.keys())

    # 行顺序：先契约登记变量（过滤掉模板未引用且未显式传入的自动变量），再模板引用，最后额外输入
    names: list[str] = []
    seen: set[str] = set()
    for name in specs:
        if name in AUTO_VARIABLE_NAMES and name not in refs_set and name not in provided_keys:
            continue
        names.append(name)
        seen.add(name)
    for name in sorted(refs_set):
        if name not in seen:
            names.append(name)
            seen.add(name)
    for name in provided_variables:
        if name not in seen:
            names.append(name)
            seen.add(name)

    rows: list[dict[str, Any]] = []
    for name in names:
        spec = specs.get(name) or _infer_spec(name, merged_variables.get(name))
        passed = name in merged_keys
        value = merged_variables.get(name) if passed else None
        in_provided = name in provided_keys
        auto_injected = name in AUTO_VARIABLE_NAMES and not in_provided
        if in_provided:
            input_source = "test_input"
        elif auto_injected:
            input_source = "prompt_manager"
        elif passed:
            input_source = "prompt_manager"
        else:
            input_source = "missing"
        trunc = spec.get("truncation") or {}
        limit = trunc.get("limit")
        chars = _value_chars(value) if passed else 0
        truncated = bool(passed and limit is not None and chars > limit)
        truncation_note = ""
        if truncated:
            truncation_note = f"超过调用点上限 {limit} 字符（{trunc.get('rule') or '调用点截断'}），真实调用会被截断"
        preview, preview_truncated = _value_preview(value)
        value_type = type(value).__name__ if passed else "NoneType"
        rows.append(
            {
                "name": name,
                "type": spec["type"],
                "type_label": spec["type_label"],
                "description": spec["description"],
                "sample": deepcopy(spec["sample"]),
                "origin": spec["origin"],
                "in_catalog": name in specs,
                "referenced": name in refs_set,
                "passed": passed,
                "input_source": input_source,
                "auto_injected": auto_injected,
                "empty": _is_empty_value(value) if passed else True,
                "value_type": value_type,
                "value_type_label": VALUE_TYPE_LABELS.get(value_type, value_type),
                "value_chars": chars,
                "value_preview": preview,
                "value_preview_truncated": preview_truncated,
                "truncation_rule": trunc.get("rule") or "",
                "truncation_limit": limit,
                "truncated": truncated,
                "truncation_note": truncation_note,
                "unused": passed and name not in refs_set and name not in fallback_set,
                "missing": name in refs_set and not passed,
                "fallback_injected": name in fallback_set,
            }
        )

    call_site_results: list[dict[str, Any]] = []
    for site in (contract or {}).get("call_sites", []):
        site_vars = set(site["variables"])
        site_missing = sorted(ref for ref in refs_set if ref not in site_vars and ref not in AUTO_VARIABLE_NAMES)
        site_unused = sorted(var for var in site_vars if var not in refs_set)
        call_site_results.append(
            {
                **deepcopy(site),
                "variable_count": len(site_vars),
                "missing": site_missing,
                "unused": site_unused,
                "ok": not site_missing and not site_unused,
            }
        )

    missing = sorted(row["name"] for row in rows if row["missing"])
    unused = sorted(row["name"] for row in rows if row["unused"])
    empty = sorted(row["name"] for row in rows if row["passed"] and row["empty"])
    truncated_vars = sorted(row["name"] for row in rows if row["truncated"])
    caller_missing = sorted({name for site in call_site_results for name in site["missing"]})
    caller_unused = sorted({name for site in call_site_results for name in site["unused"]})

    warnings: list[str] = []
    if not contract:
        warnings.append(f"模板 {key} 未登记变量契约，变量清单仅来自模板本身。")
    if not call_site_results:
        warnings.append("该模板没有现役调用方（历史模板），调用点检查不适用；变量清单仅来自模板本身。")
    if missing:
        warnings.append(f"模板引用了未传入的变量：{', '.join(missing)}")
    if empty:
        warnings.append(f"已传入但值为空的变量：{', '.join(empty)}")
    if truncated_vars:
        warnings.append(f"超过调用点截断上限的变量：{', '.join(truncated_vars)}")
    if unused:
        warnings.append(f"已传入但模板未引用的变量：{', '.join(unused)}")
    for site in call_site_results:
        if site["missing"]:
            warnings.append(f"调用点 {site['id']} 缺少模板需要但未传入的变量：{', '.join(site['missing'])}")
        if site["unused"]:
            warnings.append(f"调用点 {site['id']} 传入了模板未引用的变量：{', '.join(site['unused'])}")
    unknown_refs = sorted(ref for ref in refs_set if ref not in specs)
    if unknown_refs:
        warnings.append(f"模板引用了变量契约未登记的变量：{', '.join(unknown_refs)}")

    return {
        "rows": rows,
        "checks": {
            "template_variables": sorted(refs_set),
            "passed": sorted(row["name"] for row in rows if row["passed"]),
            "missing": missing,
            "empty": empty,
            "truncated": truncated_vars,
            "unused": unused,
            "caller_missing": caller_missing,
            "caller_unused": caller_unused,
            "unknown_template_variables": unknown_refs,
            "no_caller": not call_site_results,
        },
        "call_sites": call_site_results,
        "warnings": warnings,
        "catalog_known": bool(contract),
    }
