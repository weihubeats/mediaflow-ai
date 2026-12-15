"""12 个生成阶段（第二节）。

每个阶段只负责「取上下文 → 渲染 prompt → 调 Provider → 校验/兜底 → 返回输出」；
编排、进度持久化、取消、恢复由 runner 负责。AI 调用期间不持有任何数据库事务。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from mediaflow.ai.base import GenerateRequest
from mediaflow.core.errors import ValidationError
from mediaflow.pipeline.context import GenerationContext
from mediaflow.pipeline.prompts import PromptManager
from mediaflow.pipeline.validators import (
    filter_fabricated_data,
    final_checks,
    load_json_from_llm,
    section_overlap_warning,
    validate_facts,
    validate_outline,
    validate_understanding,
)

logger = logging.getLogger(__name__)

ProgressHook = Callable[[str, str], Awaitable[None]]  # (stage_key, message)

# 阶段序列（唯一事实来源；runner 按此执行/恢复）
STAGE_SEQUENCE: list[str] = [
    "source_analysis",
    "understand",
    "fact_extraction",
    "angle_selection",
    "outline",
    "outline_review",
    "writing",
    "article_assembly",
    "title_generation",
    "quality_review",
    "deai",
    "final_validation",
]

STAGE_LABELS: dict[str, str] = {
    "source_analysis": "读取素材",
    "understand": "AI 理解素材",
    "fact_extraction": "提取关键事实",
    "angle_selection": "选择创作角度",
    "outline": "生成大纲",
    "outline_review": "大纲审查",
    "writing": "分章节写作",
    "article_assembly": "组装文章",
    "title_generation": "生成标题候选",
    "quality_review": "质量检查",
    "deai": "去 AI 味",
    "final_validation": "最终校验",
}


class PipelineCancelled(Exception):
    """任务在阶段之间/章节之间被取消（runner 捕获后标记 CANCELLED）。"""


class StageDeps:
    """阶段共享依赖：Provider / PromptManager / Recorder / 进度与取消。"""

    def __init__(
        self,
        provider,  # AIProvider
        prompts: PromptManager,
        recorder,  # StageRecorder
        run_id: str,
        progress: ProgressHook | None = None,
        *,
        check_cancel: Callable[[], None] | None = None,
        model: str = "",
        template_version_overrides: dict[str, str] | None = None,
    ):
        self.provider = provider
        self.prompts = prompts
        self.recorder = recorder
        self.run_id = run_id
        self.progress = progress or (lambda stage, message: _noop())
        self.check_cancel = check_cancel or (lambda: None)
        self.model = model
        self._overrides = template_version_overrides or {}

    async def begin_ai(self, stage_key: str, template_key: str, template_version: str,
                       rendered_prompt: str) -> str:
        """记录 StageRun RUNNING（含渲染后的 prompt 快照）。"""
        return await self.recorder.start_stage(
            self.run_id,
            stage_key,
            attempt=1,
            template_key=template_key,
            template_version=template_version,
            model=self.model,
            rendered_prompt=rendered_prompt,
        )

    async def end_ai(self, stage_run_id: str, *, status: str, output: dict | None = None,
                     error: str | None = None, input_tokens: int | None = None,
                     output_tokens: int | None = None) -> None:
        await self.recorder.finish_stage(
            stage_run_id, status=status, output=output, error=error,
            input_tokens=input_tokens, output_tokens=output_tokens,
        )


async def _noop() -> None:
    return None


async def _generate_json(deps: StageDeps, stage_key: str, prompt: str,
                         template_key: str, template_version: str, *,
                         max_tokens: int = 4096,
                         temperature: float = 0.6) -> tuple[dict, int, int]:
    """调 Provider 解析 JSON，同时记录 StageRun；返回 (data, input_tokens, output_tokens)。"""
    stage_run_id = await deps.begin_ai(stage_key, template_key, template_version, prompt)
    try:
        result = await deps.provider.generate(
            GenerateRequest(
                prompt=prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                json_mode=True,
            )
        )
        data = load_json_from_llm(result.text)
    except Exception as exc:
        await deps.end_ai(stage_run_id, status="FAILED", error=str(exc))
        raise
    await deps.end_ai(
        stage_run_id, status="SUCCESS",
        input_tokens=result.input_tokens or 0, output_tokens=result.output_tokens or 0,
    )
    return data, result.input_tokens or 0, result.output_tokens or 0


# ---------------------------------------------------------------------------
# 1. source_analysis：读取结构化素材（无 AI；第八节：不再重新抓取来源）
# ---------------------------------------------------------------------------

async def stage_source_analysis(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("source_analysis", "读取来源素材")
    material_text = ""
    title = ""
    source_type = "manual"
    github_analysis: dict | None = None
    source_meta: dict = {}

    if ctx.material.get("manual_text"):
        material_text = str(ctx.material["manual_text"])
        title = str(ctx.material.get("title") or "手动素材")
        source_type = "manual"
    else:
        # 由 runner 预加载的 Source 行数据（短事务读取，见 runner）
        source = ctx.material.get("source_row") or {}
        material_text = str(source.get("content") or "")
        title = str(source.get("title") or "")
        source_type = str(source.get("source_type") or "manual")
        source_meta = dict(source.get("metadata") or {})
        analysis = source.get("analysis")
        github_analysis = analysis if isinstance(analysis, dict) else None
        if not material_text and github_analysis:
            # 纯仓库来源：用分析报告作为素材
            material_text = json.dumps(github_analysis, ensure_ascii=False)[:20000]
            title = title or str(github_analysis.get("project") or "GitHub 项目")

    if not material_text.strip():
        raise ValidationError("素材内容为空（来源未抓取成功或未粘贴正文）")

    if not title:
        title = material_text.split("\n", 1)[0][:60] or "未命名素材"

    budget = ctx.budget("material_for_understand")
    output = {
        "title": title,
        "source_type": source_type,
        "material_chars": len(material_text),
        "material_truncated": len(material_text) > budget,
        "has_github_analysis": github_analysis is not None,
        "source_meta_preview": {k: source_meta.get(k) for k in ("branch", "target_kind") if k in source_meta},
    }
    # 素材本体放入 ctx（不落 stage_outputs 全文，run.stage_outputs 只存结构化摘要）
    ctx.material["material_text"] = material_text
    ctx.material["title"] = title
    ctx.material["source_type"] = source_type
    ctx.material["github_analysis"] = github_analysis
    return output


# ---------------------------------------------------------------------------
# 2. understand：AI 理解素材（第三节结构化输出）
# ---------------------------------------------------------------------------

async def stage_understand(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("understand", "AI 理解素材中")
    budget = ctx.budget("material_for_understand")
    github_analysis = ctx.material.get("github_analysis")
    prompt, version = await deps.prompts.render(
        "understand",
        {
            "title": ctx.material.get("title", ""),
            "source_type": ctx.material.get("source_type", ""),
            "content": GenerationContext.truncate_with_note(
                ctx.material.get("material_text", ""), budget
            ),
            "budget": budget,
            "github_analysis": github_analysis,
            "style_context": ctx.style_context or None,
            "user_requirements": ctx.instruction or "无特殊要求",
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "understand", prompt, "understand", version
    )
    understanding = validate_understanding(data)

    # 反编造过滤：key_data 数值必须出现在素材原文
    kept, dropped = filter_fabricated_data(understanding["key_data"], ctx.material.get("material_text", ""))
    understanding["key_data"] = kept
    if dropped:
        ctx.warnings.append(f"理解阶段剔除 {len(dropped)} 条疑似编造数据")
        await deps.progress("understand", f"剔除 {len(dropped)} 条编造数据")

    output = {**understanding, "tokens": {"input": input_tokens, "output": output_tokens}}
    return output


# ---------------------------------------------------------------------------
# 3. fact_extraction：提取关键事实
# ---------------------------------------------------------------------------

async def stage_fact_extraction(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("fact_extraction", "提取可引用事实")
    understanding = ctx.output("understand")
    budget = ctx.budget("material_for_outline")
    prompt, version = await deps.prompts.render(
        "fact_extraction",
        {
            "content": GenerationContext.truncate_with_note(
                ctx.material.get("material_text", ""), budget
            ),
            "budget": budget,
            "key_data": understanding.get("key_data", []),
        },
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "fact_extraction", prompt, "fact_extraction", version
    )
    facts = validate_facts(data)
    kept, dropped = filter_fabricated_data(facts["facts"], ctx.material.get("material_text", ""))
    facts["facts"] = kept
    if dropped:
        ctx.warnings.append(f"事实提取剔除 {len(dropped)} 条疑似编造条目")
    return facts


# ---------------------------------------------------------------------------
# 4. angle_selection：选择创作角度
# ---------------------------------------------------------------------------

async def stage_angle_selection(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("angle_selection", "选择创作角度")
    understanding = ctx.output("understand")
    prompt, version = await deps.prompts.render(
        "angle",
        {
            "summary": understanding.get("summary", ""),
            "key_points": understanding.get("key_points", []),
            "recommended_angles": understanding.get("recommended_angles", []),
            "target_audience": understanding.get("target_audience", ""),
            "mode": ctx.mode,
            "user_requirements": ctx.instruction or "无特殊要求",
        },
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "angle_selection", prompt, "angle", version
    )
    return {
        "angle": str(data.get("angle") or "技术解读"),
        "rationale": str(data.get("rationale") or ""),
        "hook": str(data.get("hook") or ""),
    }


# ---------------------------------------------------------------------------
# 5. outline：生成大纲（第四节字段）
# ---------------------------------------------------------------------------

async def stage_outline(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("outline", "生成文章大纲")
    understanding = ctx.output("understand")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    budget = ctx.budget("material_for_outline")
    prompt, version = await deps.prompts.render(
        "outline",
        {
            "title": ctx.material.get("title", ""),
            "angle": angle.get("angle", ""),
            "hook": angle.get("hook", ""),
            "summary": understanding.get("summary", ""),
            "key_points": understanding.get("key_points", []),
            "facts": facts.get("facts", []),
            "target_words": ctx.target_words,
            "material": GenerationContext.truncate_with_note(
                ctx.material.get("material_text", ""), budget
            ),
            "user_requirements": ctx.instruction or "无特殊要求",
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "outline", prompt, "outline", version
    )
    outline = validate_outline(data, ctx.target_words)
    if outline.get("drift_warning"):
        ctx.warnings.append(outline["drift_warning"])
    return outline


# ---------------------------------------------------------------------------
# 6. outline_review：检查大纲完整性（可自动修订）
# ---------------------------------------------------------------------------

async def stage_outline_review(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("outline_review", "审查大纲")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    outline = ctx.output("outline")
    prompt, version = await deps.prompts.render(
        "outline_review",
        {
            "angle": angle.get("angle", ""),
            "outline": outline.get("sections", []),
            "facts": facts.get("facts", []),
            "target_words": ctx.target_words,
        },
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "outline_review", prompt, "outline_review", version
    )
    issues = [str(i) for i in (data.get("issues") or [])]
    revised = data.get("revised_outline")
    result: dict[str, Any] = {"ok": bool(data.get("ok")), "issues": issues, "revised": False}
    if revised:
        try:
            new_outline = validate_outline(revised, ctx.target_words)
            ctx.set_output("outline", new_outline)
            result["revised"] = True
        except ValueError as exc:
            result["issues"] = issues + [f"修订大纲无效（保留原大纲）：{exc}"]
    if not result["ok"] and not result["revised"]:
        # 结构性缺陷且无修订 → 记录问题但继续（人工可在前端编辑大纲后继续）
        ctx.warnings.append("大纲审查未通过且无自动修订：可人工编辑大纲后从 writing 继续")
    return result


# ---------------------------------------------------------------------------
# 7. writing：分章节生成正文（第五节：逐章 + 上下文衔接 + 防重复）
# ---------------------------------------------------------------------------

async def stage_writing(ctx: GenerationContext, deps: StageDeps) -> dict:
    outline = ctx.output("outline")
    facts = ctx.output("fact_extraction")
    angle = ctx.output("angle_selection")
    understanding = ctx.output("understand")
    sections = outline["sections"]
    total = len(sections)

    template_key = await deps.prompts.writing_template_key(ctx.mode)
    regen_section = str(ctx.extra.get("regen_section") or "")
    existing = ctx.outputs.get("writing", {}).get("sections", [])
    written: dict[str, dict] = {s.get("section_id"): s for s in existing}
    material_budget = ctx.budget("material_for_writing")
    facts_budget = ctx.budget("facts_for_writing")
    prev_budget = ctx.budget("previous_context")
    github_analysis = ctx.material.get("github_analysis")

    tokens_in = tokens_out = 0
    prompts_used: list[str] = []
    outline_for_prompt = {"sections": sections}

    for index, section in enumerate(sections, start=1):
        section_id = section["section_id"]
        if regen_section and section_id != regen_section and section_id in written:
            continue  # 单章重生成：跳过已完成章节
        deps.check_cancel()
        await deps.progress(
            "writing", f"写作 {index}/{total}：{section['title']}（模板 {template_key}）"
        )

        # 前文上下文：已写章节的结尾 + 已用标题（防重复、保衔接）
        previous_contents = [s["content"] for s in existing if s.get("content")]
        previous_tail = previous_contents[-1][-prev_budget:] if previous_contents else ""
        written_titles = [s.get("title") for s in existing if s.get("title") and s.get("section_id") != section_id]

        # faithful 模式按块翻译（原文分块走独立模板，不走大纲）
        if ctx.mode == "faithful":
            chunk = _faithful_chunk_for(section, ctx.material.get("material_text", ""))
            prompt, version = await deps.prompts.render(
                template_key,
                {
                    "chunk": GenerationContext.truncate_with_note(chunk, material_budget, "原文片段"),
                    "style_context": ctx.style_context or None,
                },
            )
        else:
            common_vars = {
                "title": ctx.material.get("title", ""),
                "angle": angle.get("angle", ""),
                "outline": outline_for_prompt,
                "section_index": index,
                "section_total": total,
                "section_title": section["title"],
                "section_length": section["estimated_length"],
                "section_key_points": section["key_points"],
                "facts": GenerationContext.truncate_with_note(
                    json.dumps(facts.get("facts", []), ensure_ascii=False), facts_budget, "事实清单"
                ),
                "material": GenerationContext.truncate_with_note(
                    ctx.material.get("material_text", ""), material_budget
                ),
                "previous_tail": previous_tail,
                "written_titles": written_titles,
                "style_context": ctx.style_context or None,
                "user_requirements": ctx.instruction or "无特殊要求",
                "github_analysis": github_analysis or {},
                "summary": understanding.get("summary", ""),
            }
            prompt, version = await deps.prompts.render(template_key, common_vars, style_rules=ctx.style_rules)

        section_stage_id = await deps.begin_ai(
            "writing", template_key, version, prompt
        )
        try:
            result = await deps.provider.generate(
                GenerateRequest(prompt=prompt, max_tokens=8000, temperature=0.7)
            )
        except Exception as exc:
            await deps.end_ai(section_stage_id, status="FAILED", error=str(exc))
            raise
        tokens_in += result.input_tokens or 0
        tokens_out += result.output_tokens or 0
        prompts_used.append(version)

        content = (result.text or "").strip()
        if not content:
            await deps.end_ai(section_stage_id, status="FAILED", error="章节生成结果为空")
            raise ValidationError(f"章节 {section_id} 生成结果为空")
        await deps.end_ai(
            section_stage_id, status="SUCCESS",
            output={"section_id": section_id, "chars": len(content)},
            input_tokens=result.input_tokens or 0, output_tokens=result.output_tokens or 0,
        )
        overlap = section_overlap_warning(content, previous_contents)
        if overlap:
            ctx.warnings.append(f"章节 {section_id}：{overlap}")

        written[section_id] = {
            "section_id": section_id,
            "title": section["title"],
            "content": content,
            "template_version": version,
            "input_tokens": result.input_tokens or 0,
            "output_tokens": result.output_tokens or 0,
        }
        existing = [written[s["section_id"]] for s in sections if s["section_id"] in written]

    return {
        "sections": [written[s["section_id"]] for s in sections if s["section_id"] in written],
        "template_key": template_key,
        "prompts_used": prompts_used,
        "tokens": {"input": tokens_in, "output": tokens_out},
        "regenerated_only": regen_section or None,
    }


def _faithful_chunk_for(section: dict, material_text: str) -> str:
    """faithful 模式：把原文按大纲章节数等分成块（保持段落完整），对号入座。"""
    text = (material_text or "").strip()
    try:
        index = int(section["section_id"].rsplit("-", 1)[-1])
    except (ValueError, AttributeError):
        index = 1
    # 大纲 section 数与分块数一致（faithful 大纲基于原文块生成）
    chunks = _split_chunks(text, max_chars=6000)
    if index <= len(chunks):
        return chunks[index - 1]
    return chunks[-1] if chunks else text


def _split_chunks(text: str, max_chars: int) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if not current:
            current = paragraph
        elif len(current) + len(paragraph) + 2 <= max_chars:
            current = f"{current}\n\n{paragraph}"
        else:
            chunks.append(current)
            current = paragraph
        while len(current) > max_chars:  # 单段超长兜底切分
            chunks.append(current[:max_chars])
            current = current[max_chars:]
    if current:
        chunks.append(current)
    return chunks or [text.strip()]


# ---------------------------------------------------------------------------
# 8. article_assembly：组装文章（确定性）
# ---------------------------------------------------------------------------

async def stage_article_assembly(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("article_assembly", "组装全文")
    writing = ctx.output("writing")
    parts = []
    for section in writing["sections"]:
        content = (section["content"] or "").strip()
        parts.append(content)
    assembled = "\n\n".join(p for p in parts if p)
    word_count = len(assembled.replace(" ", "").replace("\n", ""))
    return {"content": assembled, "word_count": word_count, "sections_count": len(writing["sections"])}


# ---------------------------------------------------------------------------
# 9. title_generation：标题候选（第六节：5-8 个 + 类型 + 解释 + 评分）
# ---------------------------------------------------------------------------

async def stage_title_generation(ctx: GenerationContext, deps: StageDeps) -> dict:
    if ctx.extra.get("auto_title") is False:
        await deps.progress("title_generation", "按创作配置跳过自动生成标题")
        base_title = (ctx.material.get("title") or "未命名文章").strip()
        angle_name = str(ctx.outputs.get("angle_selection", {}).get("angle") or "")
        fallback_titles = [
            {
                "title": base_title[:60],
                "type": "tech_value",
                "formula": "素材原题",
                "explanation": "已关闭自动生成标题，默认保留素材标题（可随时手动重新生成）",
                "score": 7.5,
            }
        ]
        if angle_name and angle_name != base_title:
            fallback_titles.append(
                {
                    "title": f"{base_title[:36]}：{angle_name[:24]}",
                    "type": "experience",
                    "formula": "角度直述型",
                    "explanation": "基于当前创作角度生成备选",
                    "score": 7.2,
                }
            )
        return {"titles": fallback_titles, "skipped": True}

    await deps.progress("title_generation", "生成标题候选")
    understanding = ctx.output("understand")
    angle = ctx.output("angle_selection")
    prompt, version = await deps.prompts.render(
        "titles",
        {
            "title_count": 6,
            "summary": understanding.get("summary", ""),
            "angle": angle.get("angle", ""),
            "key_data": understanding.get("key_data", []),
            "user_requirements": ctx.instruction or "无特殊要求",
        },
        style_rules=ctx.style_rules,
    )
    data, input_tokens, output_tokens = await _generate_json(
        deps, "title_generation", prompt, "titles", version
    )
    titles = []
    for item in (data.get("titles") or [])[:8]:
        if not isinstance(item, dict) or not str(item.get("title") or "").strip():
            continue
        titles.append({
            "title": str(item["title"]).strip(),
            "type": str(item.get("type") or "tech_value"),
            "formula": str(item.get("formula") or ""),
            "explanation": str(item.get("explanation") or ""),
            "score": float(item.get("score") or 6.0),
        })
    if len(titles) < 5:
        raise ValidationError(f"标题候选不足 5 个（收到 {len(titles)}）")
    return {"titles": titles}


# ---------------------------------------------------------------------------
# 10. quality_review：质量检查（非阻断，产出 issues/suggestions）
# ---------------------------------------------------------------------------

async def stage_quality_review(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("quality_review", "质量检查中")
    assembled = ctx.output("article_assembly")
    facts = ctx.output("fact_extraction")
    budget = ctx.budget("article_for_review")
    prompt, version = await deps.prompts.render(
        "quality_review",
        {
            "article": GenerationContext.truncate_with_note(assembled["content"], budget, "文章"),
            "facts": facts.get("facts", []),
            "target_words": ctx.target_words,
        },
    )
    try:
        data, input_tokens, output_tokens = await _generate_json(
            deps, "quality_review", prompt, "quality_review", version
        )
    except Exception as exc:  # noqa: BLE001 质量检查失败不阻断主流程
        ctx.warnings.append(f"质量检查阶段失败（保留原文）：{exc}")
        await deps.progress("quality_review", "质量检查失败，保留原文")
        return {"score": None, "issues": [], "suggestions": [], "failed": True}
    return {
        "score": data.get("score"),
        "issues": [str(i) for i in (data.get("issues") or [])][:10],
        "suggestions": [str(s) for s in (data.get("suggestions") or [])][:5],
    }


# ---------------------------------------------------------------------------
# 11. deai：去 AI 味（faithful 模式跳过，保持忠实性——InkFlow 实证规则）
# ---------------------------------------------------------------------------

async def stage_deai(ctx: GenerationContext, deps: StageDeps) -> dict:
    if ctx.mode == "faithful":
        await deps.progress("deai", "忠实模式跳过去 AI 味（保持忠实性）")
        assembled = ctx.output("article_assembly")
        return {"content": assembled["content"], "skipped": True}
    if ctx.extra.get("auto_deai") is False:
        await deps.progress("deai", "按创作配置跳过自动去 AI 味（可在编辑器手动执行）")
        assembled = ctx.output("article_assembly")
        return {"content": assembled["content"], "skipped": True, "reason": "disabled_by_user"}

    await deps.progress("deai", "对照清单去 AI 味")
    assembled = ctx.output("article_assembly")
    budget = ctx.budget("article_for_deai")
    prompt, version = await deps.prompts.render(
        "deai",
        {"article": GenerationContext.truncate_with_note(assembled["content"], budget, "文章")},
    )
    stage_run_id = await deps.begin_ai("deai", "deai", version, prompt)
    result = await deps.provider.generate(GenerateRequest(prompt=prompt, max_tokens=8000, temperature=0.5))
    revised = (result.text or "").strip()
    # 输出不可用时保底原文（InkFlow 实证规则）
    if not revised or len(revised) < len(assembled["content"]) * 0.5:
        await deps.end_ai(stage_run_id, status="SUCCESS", output={"kept_original": True})
        ctx.warnings.append("去 AI 味输出异常，保留原文")
        return {"content": assembled["content"], "skipped": True, "template_version": version}
    await deps.end_ai(
        stage_run_id, status="SUCCESS",
        input_tokens=result.input_tokens or 0, output_tokens=result.output_tokens or 0,
    )
    return {
        "content": revised,
        "skipped": False,
        "template_version": version,
        "tokens": {"input": result.input_tokens or 0, "output": result.output_tokens or 0},
    }


# ---------------------------------------------------------------------------
# 12. final_validation：最终校验（确定性）+ 落终稿
# ---------------------------------------------------------------------------

async def stage_final_validation(ctx: GenerationContext, deps: StageDeps) -> dict:
    await deps.progress("final_validation", "最终校验")
    deai = ctx.output("deai")
    facts = ctx.output("fact_extraction")
    understanding = ctx.output("understand")
    titles = ctx.output("title_generation")
    review = ctx.outputs.get("quality_review", {})

    content = deai["content"]
    source_refs = _collect_source_references(ctx)
    if source_refs:
        # 引用来源：明确列出原始素材链接，避免读者把生成内容当作无出处信息
        ref_lines = ["## 参考来源", ""]
        for ref in source_refs:
            label = ref.get("title") or ref.get("url") or "原始素材"
            if ref.get("url"):
                ref_lines.append(f"- [{label}]({ref['url']})")
            else:
                ref_lines.append(f"- {label}")
        if "## 参考来源" not in content:
            content = content.rstrip() + "\n\n" + "\n".join(ref_lines)
    report = final_checks(content, facts.get("facts", []), target_words=ctx.target_words)

    # 标题默认取评分最高者（用户选择可在前端改）
    candidates = titles.get("titles", [])
    best_title = max(candidates, key=lambda t: t.get("score", 0), default=None)
    final_title = ctx.extra.get("selected_title") or (best_title or {}).get("title") or ctx.material.get("title", "")

    return {
        "content": content,
        "title": final_title,
        "word_count": report["word_count"],
        "checks": report,
        "quality_review_score": review.get("score"),
        "quality_issues": review.get("issues", []),
        "warnings": list(ctx.warnings),
        "title_candidates": candidates,
        "understanding_summary": understanding.get("summary", ""),
        "source_references": source_refs,
        "material_source": {
            "source_id": ctx.source_id,
            "source_type": ctx.material.get("source_type", ""),
            "material_chars": len(ctx.material.get("material_text", "")),
        },
    }


def _collect_source_references(ctx: GenerationContext) -> list[dict]:
    """汇总可引用的原始来源（URL/标题/来源类型），手工素材不产生引用。"""
    refs: list[dict] = []
    seen: set[str] = set()
    source_row = ctx.material.get("source_row") or {}
    if isinstance(source_row, dict):
        url = str(source_row.get("url") or "").strip()
        title = str(source_row.get("title") or "").strip()
        if url and url not in seen:
            seen.add(url)
            refs.append({
                "title": title or url,
                "url": url,
                "source_id": str(source_row.get("id") or ctx.source_id or ""),
                "source_type": str(source_row.get("source_type") or ""),
            })
    # 合并多来源时 runner 会把 primary 的 url 保留在 source_row；补充 source_ids 文本里的标题线索
    for item in (ctx.output("fact_extraction").get("facts") or []):
        ref = str(item.get("source_ref") or "").strip()
        if ref.startswith(("http://", "https://")) and ref not in seen:
            seen.add(ref)
            refs.append({"title": ref, "url": ref, "source_id": "", "source_type": ""})
    return refs[:8]


# 阶段注册表：key -> 函数
STAGE_FUNCTIONS: dict[str, Callable[[GenerationContext, StageDeps], Awaitable[dict]]] = {
    "source_analysis": stage_source_analysis,
    "understand": stage_understand,
    "fact_extraction": stage_fact_extraction,
    "angle_selection": stage_angle_selection,
    "outline": stage_outline,
    "outline_review": stage_outline_review,
    "writing": stage_writing,
    "article_assembly": stage_article_assembly,
    "title_generation": stage_title_generation,
    "quality_review": stage_quality_review,
    "deai": stage_deai,
    "final_validation": stage_final_validation,
}
