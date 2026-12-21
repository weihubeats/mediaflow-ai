"""Prompt 模板目录元数据：分类、中文名、说明与调用阶段。

与 ``pipeline/prompts.py`` 的存储/渲染逻辑分离：这里只维护静态展示元数据，
供 Prompt 管理 API 与前端管理页展示「模板属于哪个分类、被哪些阶段调用」。
新增 .j2 模板时若未登记，管理页会回退到 key 作为名称并归入未分类。
"""

from __future__ import annotations

from typing import Any

# 管理页左侧分类顺序（唯一事实来源）
PROMPT_CATEGORIES: list[dict[str, Any]] = [
    {
        "key": "material_understanding",
        "label": "素材理解",
        "order": 1,
        "description": "理解原始素材、源码研究、事实提取与热点分析",
    },
    {
        "key": "topic_planning",
        "label": "选题策划",
        "order": 2,
        "description": "确定文章类型、创作角度、编辑策划与候选标题",
    },
    {
        "key": "outline",
        "label": "大纲生成",
        "order": 3,
        "description": "生成文章大纲并做大纲审查",
    },
    {
        "key": "writing",
        "label": "正文写作",
        "order": 4,
        "description": "按模式与文章类型路由的正文写作及段落级 AI 辅助",
    },
    {
        "key": "style_polish",
        "label": "风格润色",
        "order": 5,
        "description": "作者风格润色、结构规划、风格测试/对比/提取",
    },
    {
        "key": "deai",
        "label": "去 AI 味",
        "order": 6,
        "description": "AI 味检测、按问题清单修订与去 AI 味终审",
    },
    {
        "key": "quality_review",
        "label": "质量审查",
        "order": 7,
        "description": "管线质量检查与深度质量评估引擎 AI 审阅",
    },
    {
        "key": "quality_revise",
        "label": "质量修订",
        "order": 8,
        "description": "按质量报告问题清单修订文章正文",
    },
    {
        "key": "technical_review",
        "label": "技术审查",
        "order": 9,
        "description": "最终技术事实审查（当前为确定性规则检查，无独立 Prompt 模板）",
    },
    {
        "key": "final_validation",
        "label": "最终校验",
        "order": 10,
        "description": "去 AI 味修订后的多维质量评分验证",
    },
]

CATEGORY_BY_KEY: dict[str, dict[str, Any]] = {
    item["key"]: item for item in PROMPT_CATEGORIES
}


def _stage(
    stage: str,
    label: str,
    *,
    kind: str = "pipeline",
    detail: str = "",
) -> dict[str, str]:
    return {"stage": stage, "label": label, "kind": kind, "detail": detail}


TEMPLATE_CATALOG: dict[str, dict[str, Any]] = {
    "understand": {
        "name": "素材理解",
        "category": "material_understanding",
        "description": "阅读素材内容，提炼摘要、核心观点、关键数据与可写角度。",
        "stages": [
            _stage("understand", "AI 理解素材", detail="stage_understand"),
        ],
    },
    "source_research": {
        "name": "源码研究",
        "category": "material_understanding",
        "description": "针对 GitHub 采样源码逐项回答研究任务，区分源码证据与 README 声称。",
        "stages": [
            _stage("source_research", "源码研究", detail="stage_source_research"),
        ],
    },
    "fact_extraction": {
        "name": "事实提取",
        "category": "material_understanding",
        "description": "从素材中提取可引用事实清单与证据链，供写作与事实核查使用。",
        "stages": [
            _stage("fact_extraction", "提取关键事实", detail="stage_fact_extraction"),
        ],
    },
    "article_type_select": {
        "name": "文章类型选择",
        "category": "material_understanding",
        "description": "根据用户意图与素材判断最合适的文章类型。",
        "stages": [
            _stage(
                "article_type_selection",
                "确定文章类型",
                detail="stage_article_type_selection",
            ),
        ],
    },
    "trending_analyze": {
        "name": "热点分析",
        "category": "material_understanding",
        "description": "对热点来源原文做转述与推断分析，区分来源事实与模型判断。",
        "stages": [
            _stage(
                "trending_analyze",
                "热点探索 / AI 分析",
                kind="service",
                detail="TrendingService.analyze",
            ),
        ],
    },
    "angle": {
        "name": "选题角度",
        "category": "topic_planning",
        "description": "从素材理解与事实中确定文章的创作角度与核心论点。",
        "stages": [
            _stage("angle_selection", "选择创作角度", detail="stage_angle_selection"),
        ],
    },
    "editorial_brief": {
        "name": "编辑策划",
        "category": "topic_planning",
        "description": "生成文章策划 Brief：读者、结构策略、证据与表达要求。",
        "stages": [
            _stage("editorial_brief", "生成文章策划", detail="stage_editorial_brief"),
        ],
    },
    "titles": {
        "name": "标题生成",
        "category": "topic_planning",
        "description": "基于摘要、角度与关键数据生成多个候选标题。",
        "stages": [
            _stage("title_generation", "生成标题候选", detail="stage_title_generation"),
            _stage(
                "regenerate_titles",
                "重新生成候选标题",
                kind="service",
                detail="PipelineService.regenerate_titles",
            ),
            _stage(
                "ai_generate_titles",
                "文章 AI 生成标题",
                kind="service",
                detail="AIService.generate_titles",
            ),
        ],
    },
    "outline": {
        "name": "大纲生成",
        "category": "outline",
        "description": "根据策划与事实生成分章节大纲（标题、要点、证据与篇幅）。",
        "stages": [
            _stage("outline", "生成大纲", detail="stage_outline"),
        ],
    },
    "outline_review": {
        "name": "大纲审查",
        "category": "outline",
        "description": "审查大纲完整性、逻辑推进与章节配比，并输出修改建议。",
        "stages": [
            _stage("outline_review", "大纲审查", detail="stage_outline_review"),
        ],
    },
    "article": {
        "name": "正文写作（通用）",
        "category": "writing",
        "description": "creative 模式下未指定文章类型时的默认正文写作模板。",
        "stages": [
            _stage(
                "writing",
                "分章节写作（creative 默认）",
                detail="stage_writing / writing_template_key",
            ),
        ],
    },
    "article_recommend": {
        "name": "正文写作（项目推荐）",
        "category": "writing",
        "description": "技术项目推荐 / 产品体验分享文章类型的正文写作模板。",
        "stages": [
            _stage(
                "writing",
                "分章节写作（项目推荐 / 产品体验）",
                detail="stage_writing / article_types",
            ),
        ],
    },
    "article_tutorial": {
        "name": "正文写作（技术教程）",
        "category": "writing",
        "description": "技术教程文章类型的正文写作模板。",
        "stages": [
            _stage(
                "writing",
                "分章节写作（技术教程）",
                detail="stage_writing / article_types",
            ),
        ],
    },
    "faithful": {
        "name": "正文写作（忠实编译）",
        "category": "writing",
        "description": "faithful 模式正文写作：严格保留原文结构、术语、代码与数字。",
        "stages": [
            _stage(
                "writing",
                "分章节写作（faithful 模式）",
                detail="stage_writing / WRITING_TEMPLATE_BY_MODE",
            ),
        ],
    },
    "technical": {
        "name": "正文写作（技术解析）",
        "category": "writing",
        "description": "technical 模式及深度分析类文章使用的技术正文写作模板。",
        "stages": [
            _stage(
                "writing",
                "分章节写作（technical 模式 / 深度分析）",
                detail="stage_writing / WRITING_TEMPLATE_BY_MODE",
            ),
        ],
    },
    "summary": {
        "name": "正文写作（精华解读）",
        "category": "writing",
        "description": "summary 模式正文写作：提炼核心信息点与可落地判断。",
        "stages": [
            _stage(
                "writing",
                "分章节写作（summary 模式）",
                detail="stage_writing / WRITING_TEMPLATE_BY_MODE",
            ),
        ],
    },
    "paragraph_assist": {
        "name": "段落 AI 辅助",
        "category": "writing",
        "description": "对选中段落执行润色、去 AI 味、扩写、缩写、改写等操作。",
        "stages": [
            _stage(
                "paragraph_assist",
                "编辑器段落 AI 辅助",
                kind="service",
                detail="AIService.paragraph_assist",
            ),
        ],
    },
    "style_polish": {
        "name": "风格润色",
        "category": "style_polish",
        "description": "按作者风格上下文与文章类型边界润色已组装好的文章。",
        "stages": [
            _stage("style_polish", "作者风格润色", detail="stage_style_polish"),
        ],
    },
    "style_structure_plan": {
        "name": "结构规划",
        "category": "style_polish",
        "description": "润色前对项目推荐类文章做一次整体结构规划，不直接重写全文。",
        "stages": [
            _stage(
                "style_polish",
                "作者风格润色（整体结构规划）",
                detail="stage_style_polish / plan_prompt",
            ),
        ],
    },
    "style_compare": {
        "name": "风格效果对比",
        "category": "style_polish",
        "description": "同一素材下生成不同风格变体文章，用于作者风格 A/B/C 对比。",
        "stages": [
            _stage(
                "style_compare",
                "作者风格效果对比",
                kind="service",
                detail="StyleCompareService",
            ),
        ],
    },
    "style_test": {
        "name": "风格测试",
        "category": "style_polish",
        "description": "围绕主题写一段文章开头，用于风格测试与 A/B 对比。",
        "stages": [
            _stage(
                "style_test",
                "个人风格测试 / A/B 测试",
                kind="service",
                detail="ABTestService",
            ),
        ],
    },
    "style_extract": {
        "name": "终稿风格提取",
        "category": "style_polish",
        "description": "对比 AI 初稿与用户确认终稿的人工修改，提取写作风格偏好。",
        "stages": [
            _stage(
                "style_extract",
                "终稿风格学习",
                kind="service",
                detail="style/extraction_service",
            ),
        ],
    },
    "style_import": {
        "name": "范文风格导入（历史）",
        "category": "style_polish",
        "description": "从他人范文提炼可模仿的写作风格特征（历史模板，当前导入流程使用确定性分析）。",
        "stages": [],
    },
    "deai": {
        "name": "去 AI 味终审",
        "category": "deai",
        "description": "按 AI 味审查清单逐条审查并改写文章，只改表达不改事实与结构。",
        "stages": [
            _stage("deai", "去 AI 味", detail="stage_deai"),
        ],
    },
    "deai_analyze": {
        "name": "AI 味检测",
        "category": "deai",
        "description": "仅检测 AI 味问题（词语、句式、语气、结构与节奏），不修改文章。",
        "stages": [
            _stage(
                "deai_analyze",
                "去 AI 味 / AI 扫描",
                kind="service",
                detail="DeAIService.analyze",
            ),
        ],
    },
    "deai_rewrite": {
        "name": "AI 味修订",
        "category": "deai",
        "description": "只针对已检测出的 AI 味问题清单修订文章，目标降低 AI 味而非重写。",
        "stages": [
            _stage(
                "deai_rewrite",
                "去 AI 味 / 按问题清单修订",
                kind="service",
                detail="DeAIRewriter",
            ),
        ],
    },
    "deai_validate": {
        "name": "多维质量评分",
        "category": "final_validation",
        "description": "对去 AI 味修订后的文章做自然度、信息密度、重复控制等维度评分。",
        "stages": [
            _stage(
                "deai_validate",
                "去 AI 味修订后多维评分",
                kind="service",
                detail="deai/scoring.ai_scores",
            ),
        ],
    },
    "quality_review": {
        "name": "质量检查",
        "category": "quality_review",
        "description": "按文章类型审查标准检查文章并输出问题清单与修订要求。",
        "stages": [
            _stage("quality_review", "质量检查", detail="stage_quality_review"),
        ],
    },
    "quality_evaluate": {
        "name": "深度质量审阅",
        "category": "quality_review",
        "description": "质量评估引擎的 AI 审阅：结合确定性指标与事实清单输出深度质量报告。",
        "stages": [
            _stage(
                "quality_evaluate",
                "质量评估引擎 / AI 审阅",
                kind="service",
                detail="QualityService.evaluate",
            ),
        ],
    },
    "quality_revise": {
        "name": "按问题清单修订",
        "category": "quality_revise",
        "description": "只针对待修复问题清单修订文章正文，未列入清单的内容保持原样。",
        "stages": [
            _stage(
                "quality_revise",
                "按问题清单修订（管线阶段）",
                detail="stage_quality_revise",
            ),
            _stage(
                "quality_revise",
                "质量报告选择性修订",
                kind="service",
                detail="QualityService.revise",
            ),
        ],
    },
}


def template_meta(key: str) -> dict[str, Any]:
    """返回模板展示元数据；未登记模板回退为 key + 未分类。"""
    meta = TEMPLATE_CATALOG.get(key)
    if meta is not None:
        category = CATEGORY_BY_KEY.get(meta["category"])
        return {
            "name": meta["name"],
            "category": meta["category"],
            "category_label": category["label"] if category else "未分类",
            "description": meta["description"],
            "stages": [dict(item) for item in meta.get("stages", [])],
        }
    return {
        "name": key,
        "category": "uncategorized",
        "category_label": "未分类",
        "description": "未登记到模板目录的 Prompt 模板。",
        "stages": [],
    }
