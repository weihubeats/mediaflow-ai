"""Prompt Studio 存储：文件基线 + 数据库覆盖 + 版本/发布/回滚/渲染预览。

- 文件 `generation/prompts/gen_*.j2` 是内置模板基线；
- 数据库 `prompt_templates` 保存当前生效覆盖，`prompt_template_versions` 保存历史版本；
- 每次保存/发布/回滚都会生成递增版本，支持 diff 与回滚；
- 渲染只做模板渲染，不调用模型；模型测试由 API 层在事务外调用 Provider。
"""

from __future__ import annotations

import difflib
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import jinja2
import jinja2.meta
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.core.errors import NotFoundError
from mediaflow.db.base import utcnow
from mediaflow.generation.models import PromptTemplate, PromptTemplateVersion
from mediaflow.generation.schemas import STAGE_LABELS

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

PROMPT_TEMPLATE_META: dict[str, dict[str, Any]] = {
    "gen_research_analysis": {
        "stage_key": "research_analysis",
        "name": "素材研究",
        "description": "按文章类型的研究维度分析证据，区分源码事实与项目方声明。",
    },
    "gen_angle_planning": {
        "stage_key": "angle_planning",
        "name": "选题角度",
        "description": "从读者痛点、核心价值、证据亮点、发布目的、读者行动与局限确定角度。",
    },
    "gen_editorial_brief": {
        "stage_key": "editorial_brief",
        "name": "编辑 Brief",
        "description": "把角度落成核心信息、关键观点、证据映射、注意事项与读者行动。",
    },
    "gen_outline_generation": {
        "stage_key": "outline_generation",
        "name": "文章大纲",
        "description": "按文章类型必要章节生成读者问题驱动的大纲。",
    },
    "gen_title_planning": {
        "stage_key": "title_planning",
        "name": "标题规划",
        "description": "在创作规划阶段基于 Angle/Brief/Outline/Evidence 生成多方向标题候选。",
    },
    "gen_title_finalization": {
        "stage_key": "title_finalization",
        "name": "标题定稿",
        "description": "正文完成后对照终稿删除不一致标题、补充候选并重新推荐排序。",
    },
    "gen_article_drafting": {
        "stage_key": "article_drafting",
        "name": "文章写作",
        "description": "依据 Brief、大纲、证据与生效风格写初稿。",
    },
    "gen_editorial_revision": {
        "stage_key": "editorial_revision",
        "name": "编辑修订",
        "description": "按编辑标准与生效风格修订初稿，保持事实与章节完整性。",
    },
    "gen_quick_take_rewrite": {
        "stage_key": "editorial_revision",
        "name": "轻量推荐重写",
        "description": "把初稿整篇重写为轻量推荐文（钩子+数字+步骤+判断，篇幅不做限制）。",
    },
    "gen_factual_validation": {
        "stage_key": "factual_validation",
        "name": "事实质量检查",
        "description": "核对正文中的事实、官方声明口径与证据绑定，输出 supported/unsupported/overclaimed。",
    },
    "gen_editorial_quality": {
        "stage_key": "final_quality_gate",
        "stage_label": "编辑/平台质量审查",
        "name": "编辑质量审查",
        "description": "模型只审查文章目标、角度、读者价值、观点、重复与审稿口吻。",
    },
    "gen_platform_quality": {
        "stage_key": "final_quality_gate",
        "stage_label": "编辑/平台质量审查",
        "name": "平台质量审查",
        "description": "模型审查微信公众号阅读习惯、移动端体验、标题开头与结尾行动。",
    },
    "gen_quality_fix": {
        "stage_key": "final_quality_gate",
        "stage_label": "编辑/平台质量审查",
        "name": "质量问题修复",
        "description": "按问题类型生成修复任务，逐条修复并记录修改范围与原因。",
    },
    "gen_paragraph_assist": {
        "stage_key": "assist",
        "stage_label": "写作辅助",
        "name": "段落润色",
        "description": "对选中段落执行润色、改写、扩写、精简等辅助操作。",
    },
    "gen_titles": {
        "stage_key": "assist",
        "stage_label": "写作辅助",
        "name": "标题重新生成",
        "description": "编辑器内基于最终正文重新生成统一领域模型的标题候选。",
    },
    "gen_trending_analyze": {
        "stage_key": "assist",
        "stage_label": "写作辅助",
        "name": "热点分析",
        "description": "区分热点原始事实与模型推断，生成选题方向。",
    },
    "gen_trending_summary_zh": {
        "stage_key": "assist",
        "stage_label": "写作辅助",
        "name": "热点中文简介",
        "description": "把采集到的热点标题与来源简介翻译/归纳为中文简介，不编造素材之外的细节。",
    },
}

PROMPT_VARIABLE_META: dict[str, dict[str, Any]] = {
    "article_type_text": {
        "label": "文章类型指引",
        "description": "文章类型的写作目标、核心内容、结构与质量标准",
        "sample": "文章类型：项目推荐（project_recommendation）\n写作目标：帮读者判断项目是否值得尝试",
    },
    "article_type_key": {"label": "文章类型 key", "description": "当前文章类型枚举 key", "sample": "project_recommendation"},
    "target_audience": {"label": "目标读者", "description": "文章面向的读者群体", "sample": "正在评估项目的开发者"},
    "content_goal": {
        "label": "发布目的",
        "description": "希望读者读完后的认知或行动变化",
        "sample": "让读者判断是否值得尝试并知道如何快速体验",
    },
    "target_words": {"label": "目标字数", "description": "文章目标字数", "sample": 1500},
    "platform": {"label": "目标平台", "description": "平台 key，如 wechat / x / markdown_blog", "sample": "wechat"},
    "tone": {"label": "本次语气", "description": "用户显式指定的语气；为空时遵循作者档案", "sample": "专业克制"},
    "custom_instruction": {
        "label": "用户显式创作指令",
        "description": "本篇文章的额外要求，优先级高于作者风格",
        "sample": "开头用真实场景切入，结论明确",
    },
    "research_findings": {"label": "研究发现", "description": "ResearchAnalysisStage 的发现与未知项", "sample": "（无研究发现）"},
    "evidence_digest": {"label": "证据摘要", "description": "证据清单摘要，用于规划与 Brief", "sample": "（无证据）"},
    "evidence_list": {"label": "证据清单", "description": "带 evidence_id 的证据正文，用于写作与核查", "sample": "（无证据）"},
    "key_facts_text": {
        "label": "决策事实卡",
        "description": "按读者决策相关度排序的关键事实（渠道、排除项、覆盖率、成本、安装命令等）",
        "sample": "（无）",
    },
    "angle_plan": {"label": "选题角度 JSON", "description": "AnglePlan 结构化产物", "sample": {}},
    "editorial_brief": {"label": "编辑 Brief JSON", "description": "EditorialBrief 结构化产物", "sample": {}},
    "section_id": {"label": "章节 ID", "description": "当前生成章节的 outline section id", "sample": "sec-1"},
    "section_index": {"label": "章节序号", "description": "当前章节在全文中的序号", "sample": 1},
    "section_title": {"label": "章节标题", "description": "当前章节标题", "sample": "痛点开场"},
    "section_role": {"label": "章节角色", "description": "当前章节在文章类型中的内容角色", "sample": "pain_point"},
    "writing_goal": {"label": "写作目标", "description": "当前章节的写作目标", "sample": "用读者熟悉的真实场景说明问题"},
    "section_target_reader": {"label": "章节目标读者", "description": "当前章节面向的目标读者", "sample": "正在选型的后端工程师"},
    "key_message": {"label": "本章核心观点", "description": "当前章节必须传达的核心观点", "sample": "启动成本高会打断日常工作流"},
    "reader_question": {"label": "读者问题", "description": "当前章节回答的读者问题", "sample": "这个问题为什么值得关注？"},
    "evidence_ids": {
        "label": "证据 ID 列表",
        "description": "当前章节允许使用的 Evidence Store ID",
        "sample": ["ev-0001"],
    },
    "evidence_ids_text": {
        "label": "证据 ID 文本",
        "description": "当前章节证据 ID 的展示文本",
        "sample": "ev-0001",
    },
    "word_budget": {
        "label": "章节字数预算",
        "description": "当前章节目标字数",
        "sample": 300,
    },
    "section_context": {
        "label": "章节上下文",
        "description": "文章核心信息、章节读者问题与写作方向",
        "sample": "文章核心信息：...",
    },
    "previous_section": {
        "label": "前一章关系",
        "description": "前一章节的 ID、标题与核心信息",
        "sample": "（无）",
    },
    "next_section": {
        "label": "后一章关系",
        "description": "后一章节的 ID、标题与核心信息",
        "sample": "（无）",
    },
    "section_outline": {
        "label": "单章大纲 JSON",
        "description": "当前章节的 OutlineSection 结构化数据",
        "sample": {},
    },
    "edit_task_key": {
        "label": "编辑任务 key",
        "description": "当前独立编辑任务 key",
        "sample": "language_polish",
    },
    "edit_task_label": {
        "label": "编辑任务名称",
        "description": "当前独立编辑任务中文名",
        "sample": "语言润色",
    },
    "edit_task_instruction": {
        "label": "编辑任务说明",
        "description": "当前独立编辑任务的执行边界",
        "sample": "只润色语言，不改变事实",
    },
    "edit_task_index": {
        "label": "编辑任务序号",
        "description": "当前编辑任务序号（从 1 开始）",
        "sample": 1,
    },
    "edit_task_total": {
        "label": "编辑任务总数",
        "description": "独立编辑任务总数",
        "sample": 7,
    },
    "completed_tasks_text": {
        "label": "已完成任务",
        "description": "此前编辑任务及其状态",
        "sample": "（尚无已完成任务）",
    },
    "fact_ledger": {
        "label": "Fact Ledger JSON",
        "description": "结构化关键事实保护清单",
        "sample": [],
    },
    "fact_ledger_text": {
        "label": "Fact Ledger 精简视图",
        "description": "关键事实的文本摘要",
        "sample": "（无 Fact Ledger）",
    },
    "outline": {"label": "大纲 JSON", "description": "ArticleOutline 结构化产物", "sample": {}},
    "outline_text": {"label": "大纲文本", "description": "渲染后的大纲文本", "sample": "## 痛点开场\n..."},
    "draft_content": {"label": "初稿正文", "description": "ArticleDraftingStage 产出的文章初稿", "sample": "初稿正文示例"},
    "article_content": {"label": "待校验正文", "description": "编辑修订后的正文", "sample": "正文示例"},
    "author_profile_text": {
        "label": "作者风格档案",
        "description": "生效作者档案文本",
        "sample": "自称方式：我\n段落习惯：短段落",
    },
    "platform_profile_text": {
        "label": "平台规范",
        "description": "当前平台表达与排版规范",
        "sample": "平台：微信公众号\n段落：短段落",
    },
    "style_priority_text": {
        "label": "风格优先级",
        "description": "事实 > 显式指令 > 作者风格 > 平台规范 > 文章类型",
        "sample": "事实约束 > 用户显式创作指令 > 用户作者风格 > 平台表达规范 > 文章类型默认表达建议",
    },
    "style_conflict_text": {
        "label": "风格冲突诊断",
        "description": "各层级风格冲突及裁决结果",
        "sample": "（无风格层级冲突）",
    },
    "learned_style_rules_text": {
        "label": "已批准范文规则",
        "description": "范文学习后人工批准的作者侧补充风格规则",
        "sample": "（无已批准范文规则）",
    },
    "style_resolution_text": {
        "label": "生效风格解析",
        "description": "最终生效风格与冲突诊断的完整文本",
        "sample": "生效优先级：...",
    },
    "forbidden_content_text": {"label": "禁止内容", "description": "文章类型禁止内容", "sample": "性能口径审计；营销式推荐"},
    "action": {"label": "段落操作", "description": "段落辅助操作 key", "sample": "polish"},
    "action_label": {"label": "段落操作名称", "description": "段落辅助操作中文名", "sample": "润色"},
    "selection": {"label": "选中段落", "description": "待处理的正文段落", "sample": "这是一段需要润色的文字。"},
    "context_before": {"label": "前文上下文", "description": "选中段落之前的上下文", "sample": ""},
    "context_after": {"label": "后文上下文", "description": "选中段落之后的上下文", "sample": ""},
    "instruction": {"label": "辅助指令", "description": "段落/标题辅助的综合指令", "sample": "保持原意，让表达更自然"},
    "title_count": {"label": "标题数量", "description": "生成标题候选数量", "sample": 6},
    "article_title": {"label": "文章标题", "description": "当前文章标题", "sample": "项目推荐示例"},
    "content_excerpt": {"label": "正文摘录", "description": "用于生成标题的正文摘录", "sample": "正文摘录示例"},
    "title": {"label": "标题", "description": "热点标题", "sample": "热点标题示例"},
    "content": {"label": "内容", "description": "热点内容", "sample": "热点内容示例"},
    "claims_text": {"label": "待核验声明", "description": "README 声称/待核验声明文本", "sample": "（无）"},
    "coverage_text": {"label": "证据覆盖", "description": "证据覆盖率摘要", "sample": "（无）"},
    "modules_text": {"label": "模块列表", "description": "采样模块摘要", "sample": "（无）"},
    "required_areas_text": {"label": "研究维度", "description": "文章类型要求的研究维度", "sample": "（无）"},
    "research_status": {"label": "研究状态", "description": "complete/partial/degraded/failed", "sample": "partial"},
    "status_reasons_text": {"label": "状态原因", "description": "研究状态诊断原因", "sample": "（无）"},
    "claims_to_label": {"label": "待标注声明", "description": "需要标注为项目方说法的声明", "sample": "（无）"},
    "quality_issues": {
        "label": "质量问题 JSON",
        "description": "当前修复任务要处理的 QualityIssue 列表",
        "sample": [],
    },
    "quality_issues_text": {
        "label": "质量问题文本",
        "description": "当前修复任务的 Issue 摘要（含定位、严重程度、修复建议）",
        "sample": "（无质量问题）",
    },
    "fix_category": {
        "label": "修复类别",
        "description": "当前质量修复任务类别 key",
        "sample": "editorial",
    },
    "fix_category_label": {
        "label": "修复类别名称",
        "description": "当前质量修复任务类别中文名",
        "sample": "编辑质量",
    },
}


def _sha256(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


@dataclass(frozen=True)
class RenderedPrompt:
    key: str
    text: str
    version: str
    content_hash: str
    template_content: str = ""
    template_source: str = "file"
    missing_variables: list[str] = field(default_factory=list)
    extra_variables: list[str] = field(default_factory=list)


class PromptStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory
        self._env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(PROMPTS_DIR),
            keep_trailing_newline=True,
            undefined=jinja2.StrictUndefined,
            autoescape=False,
        )

        def _tojson(value: Any, indent: int | None = None) -> str:
            return json.dumps(value, ensure_ascii=False, indent=indent)

        self._env.filters["tojson"] = _tojson

    # ---- 基础读取 ----

    def _file_content(self, key: str) -> str | None:
        path = PROMPTS_DIR / f"{key}.j2"
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8")

    def _ensure_key(self, key: str) -> None:
        if not key.startswith("gen_") or self._file_content(key) is None:
            raise NotFoundError(f"Prompt 模板不存在: {key}")

    def _template_variables(self, content: str) -> list[str]:
        try:
            parsed = self._env.parse(content or "")
            return sorted(jinja2.meta.find_undeclared_variables(parsed))
        except jinja2.TemplateSyntaxError:
            return []

    def _meta_for(self, key: str, content: str) -> dict[str, Any]:
        meta = dict(PROMPT_TEMPLATE_META.get(key) or {})
        stage_key = meta.get("stage_key") or "assist"
        stage_label = meta.get("stage_label") or STAGE_LABELS.get(stage_key, stage_key)
        return {
            "key": key,
            "name": meta.get("name") or key,
            "description": meta.get("description") or "",
            "stage_key": stage_key,
            "stage_label": stage_label,
            "stage_order": list(STAGE_LABELS).index(stage_key) if stage_key in STAGE_LABELS else 99,
            "variables": self._template_variables(content),
        }

    def variable_definitions(self, key: str, content: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name in self._template_variables(content):
            meta = PROMPT_VARIABLE_META.get(name) or {}
            out.append(
                {
                    "name": name,
                    "label": meta.get("label") or name,
                    "description": meta.get("description") or f"模板变量 {name}",
                    "required": True,
                    "type": "string",
                    "sample": meta.get("sample") if "sample" in meta else f"示例 {name}",
                }
            )
        return out

    async def _active(self, key: str) -> tuple[str, str, str]:
        """返回 (content, version, source)：source 为 database 或 file。"""
        self._ensure_key(key)
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
        if row is not None:
            return row.content, f"db:v{row.version}", "database"
        file_content = self._file_content(key) or ""
        return file_content, f"file:{_sha256(file_content)[:8]}", "file"

    # ---- 渲染 ----

    async def render(
        self,
        key: str,
        variables: dict[str, Any] | None = None,
        *,
        content_override: str | None = None,
        version_override: str | None = None,
    ) -> RenderedPrompt:
        if content_override is not None:
            content = content_override
            version = version_override or f"override:{_sha256(content)[:8]}"
            source = "override"
        else:
            content, version, source = await self._active(key)
        variables = dict(variables or {})
        template_vars = self._template_variables(content)
        missing = sorted(name for name in template_vars if name not in variables)
        extra = sorted(name for name in variables if name not in template_vars)
        template = self._env.from_string(content)
        rendered = template.render(**variables).strip()
        if not rendered.splitlines() or not rendered.splitlines()[0].startswith(
            "[mediaflow-stage:"
        ):
            rendered = f"[mediaflow-stage:{key}]\n{rendered}"
        return RenderedPrompt(
            key=key,
            text=rendered,
            version=version,
            content_hash=_sha256(content),
            template_content=content,
            template_source=source,
            missing_variables=missing,
            extra_variables=extra,
        )

    async def render_preview(
        self,
        key: str,
        variables: dict[str, Any] | None = None,
        *,
        content: str | None = None,
    ) -> dict[str, Any]:
        """只渲染、不调用模型；返回结构化预览与缺失变量。"""
        self._ensure_key(key)
        active_content, active_version, active_source = await self._active(key)
        draft = content if content is not None else active_content
        template_vars = self._template_variables(draft)
        provided = dict(variables or {})
        missing = sorted(name for name in template_vars if name not in provided)
        extra = sorted(name for name in provided if name not in template_vars)
        rendered_text: str | None = None
        error = ""
        if not missing:
            try:
                template = self._env.from_string(draft)
                rendered_text = template.render(**provided).strip()
                if not rendered_text.splitlines() or not rendered_text.splitlines()[0].startswith(
                    "[mediaflow-stage:"
                ):
                    rendered_text = f"[mediaflow-stage:{key}]\n{rendered_text}"
            except jinja2.TemplateError as exc:
                error = str(exc)
        else:
            error = "缺少模板变量：" + "、".join(missing)
        version = "draft" if content is not None else active_version
        return {
            "key": key,
            "rendered": rendered_text,
            "rendered_chars": len(rendered_text or ""),
            "rendered_lines": len((rendered_text or "").splitlines()),
            "template_content": draft,
            "version": version,
            "content_hash": _sha256(draft),
            "active_version": active_version,
            "source": "draft" if content is not None else active_source,
            "variables_input": provided,
            "variables": template_vars,
            "missing_variables": missing,
            "extra_variables": extra,
            "variable_definitions": self.variable_definitions(key, draft),
            "error": error,
        }

    # ---- 目录 / 详情 ----

    def _file_meta(self, key: str, content: str) -> dict[str, Any]:
        file_hash = _sha256(content)
        return {
            "file_version": f"file:{file_hash[:8]}",
            "file_hash": file_hash,
            "file_content": content,
        }

    async def catalog(self, stage: str | None = None) -> list[dict[str, Any]]:
        keys = sorted(path.stem for path in PROMPTS_DIR.glob("gen_*.j2"))
        file_contents = {key: self._file_content(key) or "" for key in keys}
        async with self._factory() as session:
            rows = {}
            for key in keys:
                row = await session.get(PromptTemplate, key)
                if row is not None:
                    rows[key] = row
        out: list[dict[str, Any]] = []
        for key in keys:
            file_content = file_contents[key]
            content = file_content
            row = rows.get(key)
            active_version = f"file:{_sha256(file_content)[:8]}"
            active_source = "file"
            db_version = ""
            db_hash = ""
            db_content = ""
            if row is not None:
                content = row.content
                active_version = f"db:v{row.version}"
                active_source = "database"
                db_version = f"db:v{row.version}"
                db_hash = _sha256(row.content)
                db_content = row.content
            meta = self._meta_for(key, content)
            item = {
                **meta,
                "version": active_version,
                "effective_version": active_version,
                "content_hash": _sha256(content),
                "source": active_source,
                "template_source": active_source,
                "active_source": active_source,
                "has_override": row is not None,
                "is_user_modified": bool(row.is_user_modified) if row is not None else False,
                "content": content,
                "file_content": file_content,
                "file_version": f"file:{_sha256(file_content)[:8]}",
                "file_hash": _sha256(file_content),
                "db_version": db_version,
                "db_hash": db_hash,
                "db_content": db_content,
                "variable_definitions": self.variable_definitions(key, content),
                "sample_variables": {
                    item["name"]: item["sample"]
                    for item in self.variable_definitions(key, content)
                },
            }
            if stage and meta["stage_key"] != stage:
                continue
            out.append(item)
        out.sort(key=lambda item: (item["stage_order"], item["key"]))
        return out

    async def get(self, key: str) -> dict[str, Any]:
        self._ensure_key(key)
        item = next((x for x in await self.catalog() if x["key"] == key), None)
        if item is None:
            raise NotFoundError(f"Prompt 模板不存在: {key}")
        return item

    async def sample_variables(self, key: str) -> dict[str, Any]:
        detail = await self.get(key)
        return {
            name: (PROMPT_VARIABLE_META.get(name) or {}).get("sample", f"示例 {name}")
            for name in detail.get("variables") or []
        }

    # ---- 保存 / 版本 / 发布 / 回滚 / Diff ----

    async def _next_version(self, session: AsyncSession, key: str, row: PromptTemplate | None) -> int:
        max_version = int(
            (
                await session.execute(
                    select(func.max(PromptTemplateVersion.version)).where(
                        PromptTemplateVersion.key == key
                    )
                )
            ).scalar()
            or 0
        )
        return max(max_version, int(row.version or 0) if row is not None else 0) + 1

    async def save(self, key: str, content: str, *, note: str = "") -> dict[str, Any]:
        if not key.startswith("gen_"):
            raise NotFoundError(f"仅允许编辑生成阶段 Prompt: {key}")
        if self._file_content(key) is None:
            raise NotFoundError(f"Prompt 模板不存在: {key}")
        clean = (content or "").strip()
        if not clean:
            raise ValueError("Prompt 内容不能为空")
        digest = _sha256(clean)
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
            version_no = await self._next_version(session, key, row)
            if row is None:
                row = PromptTemplate(
                    key=key,
                    content=clean,
                    version=version_no,
                    content_hash=digest,
                    source="user",
                    is_user_modified=True,
                    synced_at=utcnow(),
                )
                session.add(row)
            else:
                row.content = clean
                row.version = version_no
                row.content_hash = digest
                row.source = "user"
                row.is_user_modified = True
                row.updated_at = utcnow()
                row.synced_at = utcnow()
            session.add(
                PromptTemplateVersion(
                    key=key,
                    version=version_no,
                    content=clean,
                    source="user",
                    note=(note or "")[:255],
                )
            )
            await session.commit()
        return await self.get(key)

    async def versions(self, key: str) -> dict[str, Any]:
        self._ensure_key(key)
        file_content = self._file_content(key) or ""
        file_hash = _sha256(file_content)
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
            version_rows = (
                await session.execute(
                    select(PromptTemplateVersion)
                    .where(PromptTemplateVersion.key == key)
                    .order_by(PromptTemplateVersion.version.desc())
                )
            ).scalars().all()
        active_version = f"db:v{row.version}" if row is not None else f"file:{file_hash[:8]}"
        items: list[dict[str, Any]] = []
        for version in version_rows:
            label = f"db:v{version.version}"
            items.append(
                {
                    "version": label,
                    "version_no": version.version,
                    "label": label,
                    "source": version.source or "user",
                    "note": version.note or "",
                    "content": version.content,
                    "content_hash": _sha256(version.content),
                    "created_at": _iso(version.created_at),
                    "active": label == active_version,
                }
            )
        items.append(
            {
                "version": "file",
                "version_no": 0,
                "label": f"file:{file_hash[:8]}",
                "source": "file",
                "note": "内置模板基线",
                "content": file_content,
                "content_hash": file_hash,
                "created_at": None,
                "active": row is None,
            }
        )
        return {
            "key": key,
            "active_version": active_version,
            "effective_version": active_version,
            "versions": items,
        }

    async def _version_content(self, key: str, version: str | int | None) -> tuple[str, str]:
        """返回 (content, label)；version 为空取当前生效版本。"""
        if version is None or version == "":
            content, active_version, _ = await self._active(key)
            return content, active_version
        label = str(version).strip()
        if label in ("file", "file:baseline") or label.startswith("file:"):
            return self._file_content(key) or "", f"file:{_sha256(self._file_content(key) or '')[:8]}"
        raw = label[3:] if label.startswith("db:") else label
        if raw.startswith("v"):
            raw = raw[1:]
        try:
            version_no = int(raw)
        except ValueError as exc:
            raise ValueError(f"非法版本号: {version}") from exc
        async with self._factory() as session:
            row = await session.execute(
                select(PromptTemplateVersion).where(
                    PromptTemplateVersion.key == key,
                    PromptTemplateVersion.version == version_no,
                )
            )
            version_row = row.scalars().first()
        if version_row is not None:
            return version_row.content, f"db:v{version_no}"
        raise NotFoundError(f"Prompt 版本不存在: {key} {label}")

    async def diff(
        self, key: str, from_version: str | None = None, to_version: str | None = None
    ) -> dict[str, Any]:
        self._ensure_key(key)
        if from_version is None:
            from_content = self._file_content(key) or ""
            from_label = f"file:{_sha256(from_content)[:8]}"
        else:
            from_content, from_label = await self._version_content(key, from_version)
        if to_version is None:
            to_content, to_label, _ = await self._active(key)
        else:
            to_content, to_label = await self._version_content(key, to_version)
        diff_lines = list(
            difflib.unified_diff(
                from_content.splitlines(),
                to_content.splitlines(),
                fromfile=from_label,
                tofile=to_label,
                lineterm="",
            )
        )
        return {
            "key": key,
            "from_version": from_label,
            "to_version": to_label,
            "from_content_hash": _sha256(from_content),
            "to_content_hash": _sha256(to_content),
            "identical": from_content == to_content,
            "diff": "\n".join(diff_lines),
            "from_content": from_content,
            "to_content": to_content,
        }

    async def activate_version(
        self, key: str, version: str | int | None, *, action: str = "rollback"
    ) -> dict[str, Any]:
        """把指定版本发布/回滚为当前生效版本；生成新的递增 DB 版本，历史不丢失。"""
        self._ensure_key(key)
        if version is None or version == "":
            raise ValueError("必须指定版本")
        content, target_label = await self._version_content(key, version)
        clean = content.strip()
        if not clean:
            raise ValueError("目标 Prompt 版本内容为空")
        digest = _sha256(clean)
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
            if row is not None and row.version and row.content == clean:
                # 已经在当前生效版本
                return await self.get(key)
            if row is None and target_label.startswith("file:"):
                return await self.get(key)
            version_no = await self._next_version(session, key, row)
            if row is None:
                row = PromptTemplate(
                    key=key,
                    content=clean,
                    version=version_no,
                    content_hash=digest,
                    source="user",
                    is_user_modified=True,
                    synced_at=utcnow(),
                )
                session.add(row)
            else:
                row.content = clean
                row.version = version_no
                row.content_hash = digest
                row.source = "user"
                row.is_user_modified = True
                row.updated_at = utcnow()
                row.synced_at = utcnow()
            session.add(
                PromptTemplateVersion(
                    key=key,
                    version=version_no,
                    content=clean,
                    source=action,
                    note=f"{action} {target_label}"[:255],
                )
            )
            await session.commit()
        return await self.get(key)

    async def rollback(self, key: str, version: str | int | None) -> dict[str, Any]:
        return await self.activate_version(key, version, action="rollback")

    async def publish(self, key: str, version: str | int | None) -> dict[str, Any]:
        return await self.activate_version(key, version, action="publish")
