"""AI 服务：把「一篇文章的 AI 生成」编排为后台任务，Provider 调用期间
不持有任何数据库事务（第六节硬约束，test_ai_service_no_txn.py 实证）。"""

from __future__ import annotations

import time

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.base import AIProvider, GenerateRequest
from mediaflow.ai.config import resolve_ai_config_secrets, resolve_provider_entry
from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import ExternalServiceError, ValidationError
from mediaflow.models.article import VERSION_SOURCE_AI
from mediaflow.models.task import TaskRecord
from mediaflow.services.article_service import ArticleService
from mediaflow.services.settings_service import (
    SETTING_AI,
    SettingsService,
)
from mediaflow.tasks.context import TaskContext
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

TASK_TYPE_AI_GENERATE = "ai_generate"

PARAGRAPH_ACTIONS: dict[str, str] = {
    "polish": "润色",
    "deai": "去 AI 味",
    "expand": "扩写",
    "condense": "精简",
    "rewrite": "改写",
    "explain": "技术解释",
    "add_case": "补充案例",
    "tone": "调整语气",
}

# 生成模式
AI_MODE_CREATE = "create"    # 按指令从头创作，替换正文
AI_MODE_POLISH = "polish"    # 润色改写现有正文
AI_MODE_CONTINUE = "continue"  # 在现有正文后继续写
AI_MODES = (AI_MODE_CREATE, AI_MODE_POLISH, AI_MODE_CONTINUE)

_SYSTEM_PROMPT = (
    "你是专业的中文自媒体写作助手。输出 Markdown 格式正文（含小标题），"
    "风格自然口语化、有信息量，避免空洞套话；不要输出与写作无关的解释。"
)

def _collect_secrets(config: dict | None) -> list[str]:
    """收集当前配置里的真实密钥，用于测试结果/异常文本脱敏。"""
    secrets: list[str] = []
    if not isinstance(config, dict):
        return secrets
    for entry in config.get("providers") or []:
        if isinstance(entry, dict) and str(entry.get("api_key") or ""):
            secrets.append(str(entry["api_key"]))
    for section in ("openai", "anthropic", "openai_compatible"):
        sec = config.get(section)
        if isinstance(sec, dict) and str(sec.get("api_key") or ""):
            secrets.append(str(sec["api_key"]))
    return list(dict.fromkeys(secrets))


def _scrub_text(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


def _scrub_result(value, secrets: list[str]):  # noqa: ANN001
    """递归清理 Provider 测试/模型接口返回值里的密钥字段与密钥字符串。"""
    secret_fields = {"api_key", "apikey", "authorization", "x-api-key"}
    if isinstance(value, dict):
        return {
            key: (
                "***"
                if str(key).lower() in secret_fields
                else _scrub_result(item, secrets)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_scrub_result(item, secrets) for item in value]
    if isinstance(value, str):
        return _scrub_text(value, secrets)
    return value


_MODE_PROMPTS = {
    AI_MODE_CREATE: (
        "请根据以下写作要求，从零创作一篇完整文章。\n\n写作要求：\n{instruction}\n"
    ),
    AI_MODE_POLISH: (
        "请润色改写下面的文章，保持原意与结构，让表达更自然流畅，"
        "不要新增事实。\n\n写作要求：\n{instruction}\n\n原文：\n{content}\n"
    ),
    AI_MODE_CONTINUE: (
        "请接着下面的文章继续写作（直接续写正文，不要重复已有内容）。\n\n"
        "写作要求：\n{instruction}\n\n已有正文：\n{content}\n"
    ),
}


class AIService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        task_service: TaskService,
        settings_service: SettingsService,
    ):
        self._factory = session_factory
        self._tasks = task_service
        self._settings = settings_service

    def build_provider(self, ai_config: dict | None = None) -> AIProvider:
        return build_provider(ai_config or {})

    # ---- 任务编排 ----

    async def enqueue_generation(
        self,
        article_id: str,
        *,
        instruction: str,
        mode: str = AI_MODE_CREATE,
        timeout_seconds: int = 300,
    ) -> TaskRecord:
        """创建 AI 生成任务（异步执行，前端轮询任务进度）。"""
        if mode not in AI_MODES:
            raise ExternalServiceError(f"未知生成模式: {mode}")
        if not instruction.strip():
            raise ExternalServiceError("写作要求不能为空")
        await _load_article(self._factory, article_id)  # 校验文章存在
        return await self._tasks.create(
            TASK_TYPE_AI_GENERATE,
            {
                "article_id": article_id,
                "instruction": instruction.strip(),
                "mode": mode,
            },
            timeout_seconds=timeout_seconds,
        )

    async def list_models(self, ai_config: dict | None = None) -> dict:
        """从 Provider 接口拉取可用模型列表（设置页“从接口拉取”按钮）。

        与 test_provider 一致：临时配置里携带的脱敏密钥会先按供应商 id 还原为已保存的真实密钥。
        """
        saved = await self._settings.get(SETTING_AI)
        config = saved if ai_config is None else resolve_ai_config_secrets(ai_config, saved)
        entry = resolve_provider_entry(config)
        provider = self.build_provider(config)
        secrets = _collect_secrets(config)
        try:
            models = await provider.list_models()
        except Exception as exc:  # noqa: BLE001 - 网络异常文本统一脱敏后返回，不落日志
            raise ExternalServiceError(_scrub_text(str(exc), secrets)) from None
        return {
            "provider": str(entry.get("kind") or "mock"),
            "provider_id": str(entry.get("id") or ""),
            "provider_name": str(entry.get("name") or ""),
            "models": _scrub_result(models, secrets),
        }

    async def test_provider(self, ai_config: dict | None = None) -> dict:
        """连通性测试：用传入配置（未传则用当前设置）构造 Provider 并 ping。

        传入的临时配置可携带设置页回显的脱敏密钥，会先还原为已保存的真实密钥；
        响应带 provider / model / latency_ms 便于设置页展示结果。
        """
        saved = await self._settings.get(SETTING_AI)
        config = saved if ai_config is None else resolve_ai_config_secrets(ai_config, saved)
        entry = resolve_provider_entry(config)
        provider_name = str(entry.get("kind") or "mock")
        started = time.perf_counter()
        provider = self.build_provider(config)
        secrets = _collect_secrets(config)
        try:
            raw_result = dict(await provider.health_check())
        except Exception as exc:  # noqa: BLE001 - 连通测试异常文本统一脱敏，不落日志
            raise ExternalServiceError(_scrub_text(str(exc), secrets)) from None
        result = _scrub_result(raw_result, secrets)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        result.setdefault("provider", provider_name)
        result.setdefault("provider_id", str(entry.get("id") or ""))
        result.setdefault("provider_name", str(entry.get("name") or ""))
        result.setdefault("model", getattr(provider, "model", ""))
        result["latency_ms"] = elapsed_ms
        return result

    async def assist_paragraph(
        self,
        *,
        selection: str,
        action: str,
        article_id: str | None = None,
        source_id: str | None = None,
        context_before: str = "",
        context_after: str = "",
        tone: str = "",
        instruction: str = "",
    ) -> dict:
        """段落级 AI 辅助：保留原文不直接落库，返回 {original, revised, explanation, ...}。

        严格遵守：AI Provider 调用期间不持有任何数据库会话/事务。
        """
        from sqlalchemy import select

        from mediaflow.models.pipeline import GenerationRun
        from mediaflow.models.source import SOURCE_FETCHED, Source
        from mediaflow.pipeline.prompts import PromptManager
        from mediaflow.pipeline.validators import load_json_from_llm
        from mediaflow.style.context_builder import StyleContextBuilder

        cleaned_sel = (selection or "").strip()
        if not cleaned_sel:
            raise ValidationError("请先选中需要处理的段落文本")
        if action not in PARAGRAPH_ACTIONS:
            raise ValidationError(
                f"不支持的段落操作: {action}（可选 {'/'.join(PARAGRAPH_ACTIONS)}）"
            )

        # 短事务读取可靠素材、关联运行、AI 配置（读完立即关闭会话）
        source_refs: list[str] = []
        material_chunks: list[str] = []
        platform = "generic"
        article_type = ""
        effective_style_snapshot: dict = {}

        async with self._factory() as session:
            resolved_source_ids: list[str] = []
            if source_id:
                resolved_source_ids.append(source_id)

            if article_id:
                run_row = (
                    await session.execute(
                        select(GenerationRun)
                        .where(GenerationRun.article_id == article_id)
                        .order_by(GenerationRun.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if run_row is not None:
                    snap = dict(run_row.config_snapshot or {})
                    platform = str(snap.get("platform") or "generic")
                    article_type = str(snap.get("article_type") or "")
                    if isinstance(snap.get("effective_style"), dict):
                        effective_style_snapshot = dict(snap["effective_style"])
                    extra_ids = (run_row.extra or {}).get("source_ids") or []
                    for sid in extra_ids:
                        if sid and sid not in resolved_source_ids:
                            resolved_source_ids.append(str(sid))
                    if run_row.source_id and run_row.source_id not in resolved_source_ids:
                        resolved_source_ids.append(run_row.source_id)
                    facts_out = (run_row.stage_outputs or {}).get("fact_extraction") or {}
                    fact_items = facts_out.get("facts") or []
                    if fact_items:
                        lines = [
                            f"- {f.get('fact', '')}（来源：{f.get('source_ref', '素材')}）"
                            for f in fact_items[:15]
                            if isinstance(f, dict) and f.get("fact")
                        ]
                        if lines:
                            material_chunks.append("提取事实清单：\n" + "\n".join(lines))
                            source_refs.append(f"运行事实清单 ({len(lines)} 条)")
                    manual_txt = str((run_row.extra or {}).get("manual_text") or "").strip()
                    if manual_txt:
                        material_chunks.append("手动素材摘录：\n" + manual_txt[:3000])
                        source_refs.append(
                            str((run_row.extra or {}).get("manual_title") or "手动粘贴素材")
                        )

            for sid in resolved_source_ids[:4]:
                src = await session.get(Source, sid)
                if src is not None and src.fetch_status == SOURCE_FETCHED and (src.content or "").strip():
                    label = src.title or src.url or sid[:8]
                    source_refs.append(label)
                    material_chunks.append(f"来源《{label}》摘录：\n{(src.content or '')[:3000]}")

        reliable_material = "\n\n".join(material_chunks).strip()
        has_reliable_source = bool(reliable_material)

        if action == "add_case" and not has_reliable_source:
            raise ValidationError(
                "补充案例必须基于可靠素材：当前文章尚未关联已抓取的素材来源或事实清单，请先关联素材来源后再试"
            )

        ai_config = await self._settings.get(SETTING_AI)
        provider = self.build_provider(ai_config)
        prompts = PromptManager(self._factory)
        style_ctx = ""
        try:
            built = await StyleContextBuilder(self._factory).build(
                platform=platform, keywords=cleaned_sel[:120]
            )
            style_ctx = built.render()
        except Exception:  # noqa: BLE001
            style_ctx = ""

        from mediaflow.branding.style_profile import render_style_guidance
        from mediaflow.pipeline.article_types import (
            normalize_article_type,
            render_article_type_guidance,
            review_checklist_for,
        )

        article_type = normalize_article_type(article_type) if article_type else ""
        author_style_guidance = render_style_guidance(effective_style_snapshot)
        rendered_prompt, template_version = await prompts.render(
            "paragraph_assist",
            {
                "action": action,
                "action_label": PARAGRAPH_ACTIONS[action],
                "selection": cleaned_sel,
                "context_before": (context_before or "")[-600:],
                "context_after": (context_after or "")[:600],
                "tone": (tone or "").strip(),
                "user_instruction": (instruction or "").strip(),
                "reliable_material": reliable_material[:6000],
                "style_context": style_ctx or None,
                "article_type": article_type,
                "article_type_guidance": render_article_type_guidance(article_type)
                if article_type
                else "",
                "author_style_guidance": author_style_guidance,
                "review_checklist": "\n".join(
                    f"- {item}" for item in review_checklist_for(article_type)
                ),
            },
        )

        # AI 长请求期间零数据库会话
        gen_result = await provider.generate(
            GenerateRequest(prompt=rendered_prompt, max_tokens=2048, temperature=0.5)
        )
        raw_text = (gen_result.text or "").strip()
        revised = raw_text
        explanation = f"已完成{PARAGRAPH_ACTIONS[action]}"
        try:
            parsed = load_json_from_llm(raw_text)
            if isinstance(parsed, dict) and str(parsed.get("revised") or "").strip():
                revised = str(parsed["revised"]).strip()
                explanation = str(parsed.get("explanation") or explanation).strip()
        except Exception:  # noqa: BLE001 模型直出纯文本时优雅兜底
            revised = raw_text

        return {
            "action": action,
            "action_label": PARAGRAPH_ACTIONS[action],
            "original": selection,
            "revised": revised,
            "explanation": explanation,
            "has_reliable_source": has_reliable_source,
            "source_refs": source_refs,
            "template_version": template_version,
            "model": gen_result.model,
            "provider": gen_result.provider,
        }

    async def generate_titles_for_article(
        self, article_id: str, *, instruction: str = ""
    ) -> dict:
        """为文章独立生成 5-8 个标题候选（不改写文章标题/正文，AI 期间零事务）。"""
        import re as _re

        from mediaflow.pipeline.prompts import PromptManager
        from mediaflow.pipeline.validators import load_json_from_llm

        article = await ArticleService(self._factory).get(article_id)
        body_text = (article.content or "").strip()
        if not body_text and not (article.title or "").strip():
            raise ValidationError("文章标题与正文均为空，无法生成标题候选")

        summary_seed = (body_text[:1200] or article.title).strip()
        nums = list(dict.fromkeys(_re.findall(r"\d+(?:\.\d+)?(?:%|万|亿|GB|MB|ms|k|x)?", body_text)))[:6]
        key_data = [{"value": n, "context": "文章正文提及"} for n in nums]

        prompts = PromptManager(self._factory)
        style_rules = await prompts.style_rules()
        prompt, version = await prompts.render(
            "titles",
            {
                "title_count": 6,
                "summary": summary_seed,
                "angle": article.title or "技术与内容深度解读",
                "key_data": key_data,
                "user_requirements": instruction.strip() or "无特殊要求",
            },
            style_rules=style_rules,
        )

        ai_config = await self._settings.get(SETTING_AI)
        provider = self.build_provider(ai_config)
        result = await provider.generate(
            GenerateRequest(prompt=prompt, max_tokens=2048, temperature=0.65)
        )
        data = load_json_from_llm(result.text)
        titles = []
        for item in (data.get("titles") or [])[:8]:
            if not isinstance(item, dict) or not str(item.get("title") or "").strip():
                continue
            titles.append(
                {
                    "title": str(item["title"]).strip(),
                    "type": str(item.get("type") or "tech_value"),
                    "formula": str(item.get("formula") or ""),
                    "explanation": str(item.get("explanation") or ""),
                    "score": float(item.get("score") or 7.0),
                }
            )
        if not titles:
            raise ExternalServiceError("模型未返回有效标题候选")
        return {
            "titles": titles,
            "template_version": version,
            "model": result.model,
            "provider": result.provider,
        }


# ---- handler：AI 生成任务 ----

async def _load_article(session_factory, article_id: str):  # noqa: ANN001
    from mediaflow.services.article_service import ArticleService

    service = ArticleService(session_factory)
    return await service.get(article_id)


@task_handler(TASK_TYPE_AI_GENERATE)
async def ai_generate_handler(ctx: TaskContext) -> dict:
    article = await _load_article(ctx.session_factory, ctx.payload["article_id"])
    await ctx.set_progress(10.0, "已加载文章，准备生成")

    from mediaflow.services.settings_service import SETTING_AI, SettingsService

    # 读设置：短事务即用即关
    settings_service = SettingsService(ctx.session_factory)
    ai_config = await settings_service.get(SETTING_AI)
    provider = build_provider(ai_config)
    await ctx.log(f"使用 Provider: {provider.name} / {provider.model}")
    ctx.check_cancel()

    mode = ctx.payload.get("mode", AI_MODE_CREATE)
    instruction = ctx.payload.get("instruction", "")
    template = _MODE_PROMPTS[mode]
    prompt = template.format(instruction=instruction, content=article.content or "（空）")
    if mode == AI_MODE_CREATE:
        prompt += f"\n文章标题：{article.title}\n"

    # 关键：Provider 调用（长请求）期间不打开任何数据库会话/事务
    await ctx.set_progress(30.0, "AI 生成中…")
    result = await provider.generate(
        GenerateRequest(prompt=prompt, system=_SYSTEM_PROMPT, max_tokens=4096)
    )
    ctx.check_cancel()

    await ctx.set_progress(85.0, "生成完成，保存正文与版本")
    article_service = ArticleService(ctx.session_factory)
    if mode == AI_MODE_CONTINUE:
        new_content = (article.content or "") + "\n\n" + result.text
        await article_service.update(article.id, content=new_content)
    else:
        await article_service.update(article.id, content=result.text)
    version = await article_service.save_version(
        article.id, note=f"AI 生成（{mode}）", source=VERSION_SOURCE_AI
    )
    await ctx.log(
        f"生成完成：{len(result.text)} 字符，保存为版本 v{version.version_no}"
        f"（provider={result.provider}, model={result.model}）"
    )
    return {
        "provider": result.provider,
        "model": result.model,
        "version_no": version.version_no,
        "content_length": len(result.text),
    }
