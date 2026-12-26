"""AI 服务：把「一篇文章的 AI 生成」编排为后台任务，Provider 调用期间
不持有任何数据库事务（第六节硬约束，test_ai_service_no_txn.py 实证）。"""

from __future__ import annotations

import re
import time

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.base import AIProvider, GenerateRequest
from mediaflow.ai.config import resolve_ai_config_secrets, resolve_provider_entry
from mediaflow.ai.factory import build_provider
from mediaflow.ai.json_reliability import CallPolicy, JsonCallError, call_json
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
AI_MODE_EDIT = "edit"          # 按用户指令修改现有正文，保留未要求改动的部分
AI_MODE_OPTIMIZE = "optimize"  # 把整篇文章交给 AI 做整体优化，保留事实与图片
AI_MODES = (AI_MODE_CREATE, AI_MODE_POLISH, AI_MODE_CONTINUE, AI_MODE_EDIT, AI_MODE_OPTIMIZE)

_SYSTEM_PROMPT = (
    "你是专业的中文自媒体写作助手。输出 Markdown 格式正文（含小标题），"
    "风格自然口语化、有信息量，避免空洞套话；不要输出与写作无关的解释。"
    "正文中的英文专业名词、项目名、竞品名、技术栈、命令、文件路径与标识符"
    "一律用反引号包成行内代码；标题行不加反引号，数字与单位不加反引号。"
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
    AI_MODE_EDIT: (
        "请根据修改要求修改下面这篇现有文章，并输出修改后的完整正文。\n"
        "要求：只改与修改要求相关的部分；未要求改动的事实、数字、版本号、文件路径、"
        "命令、代码块、图片 Markdown 和标题层级保持原样，不要补充素材之外的新事实，"
        "不要输出解释或修改说明。只输出完整 Markdown 正文。\n\n"
        "修改要求：\n{instruction}\n\n现有正文：\n{content}\n"
    ),
    AI_MODE_OPTIMIZE: (
        "下面是一篇已经生成的完整文章。请把整篇文章交给 AI 做整体优化，"
        "直接输出优化后的完整 Markdown 正文（保留标题层级与本地图片链接）。\n\n"
        "优化要求：\n"
        "1. 开头第一段就点名文章对象并说明本文要回答什么，不要先用无关场景铺垫；\n"
        "2. 减少技术分析与参数堆砌，按读者决策价值分配篇幅，合并跨章节重复观点；\n"
        "3. 语言自然口语化、有信息增量，不要「读完你能判断」「往下看」「本文/这一节/后文」"
        "等元话语或大纲腔；\n"
        "4. 结尾给出明确、可记住的判断或建议，不要空泛收束；\n"
        "5. 严格保留原文中所有数字、版本号、金额、路径、命令、代码块、专有名词与"
        "图片 Markdown（![...](/files/...)），不新增原文之外的新事实，不改图片语义；"
        "正文中的英文专业名词、项目名、竞品名、技术栈、命令、路径与标识符一律用反引号"
        "包成行内代码，标题行不加反引号，数字与单位不加反引号；\n"
        "6. 不要输出优化说明、对照表或与正文无关的解释，只输出完整 Markdown 正文。\n\n"
        "额外优化要求（可为空）：\n{instruction}\n\n"
        "文章标题：{title}\n\n完整正文：\n{content}\n"
    ),
}

_LOCAL_IMAGE_RE = re.compile(r"!\[[^\]]*\]\((/files/[^)\s]+)(?:\s+\"[^\"]*\")?\)")


def _optimize_max_tokens(content: str) -> int:
    """整篇优化要输出完整正文，按原文长度放大输出预算，避免长文被截断。"""
    return min(12000, max(4096, int(len(content or "") * 1.6)))


def _preserve_local_images(original: str, optimized: str) -> tuple[str, int]:
    """确定性保全原文里的本地图片 Markdown；模型漏掉时补回尾部，避免文章丢图。"""
    seen: set[str] = set()
    missing: list[str] = []
    for match in _LOCAL_IMAGE_RE.finditer(original or ""):
        url = match.group(1)
        if url in seen:
            continue
        seen.add(url)
        if url not in (optimized or ""):
            missing.append(match.group(0))
    if not missing:
        return optimized, 0
    return (optimized or "").rstrip() + "\n\n" + "\n\n".join(missing) + "\n", len(missing)


def _dropped_fact_tokens(original: str, optimized: str) -> list[str]:
    """检测优化后消失的数字/标识符/路径，作为质量提醒写进任务结果。"""
    from mediaflow.generation.stages.validation import (
        _hard_claim_tokens,
        _normalize_presence,
    )

    haystack = _normalize_presence(optimized)
    return [
        token
        for token in _hard_claim_tokens(original)
        if _normalize_presence(token) not in haystack
    ][:20]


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
        if mode != AI_MODE_OPTIMIZE and not instruction.strip():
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
        上下文（作者档案/平台规则）来自新设置键，不从文章类型推导。
        """
        from mediaflow.generation.profiles import (
            SETTING_AUTHOR_PROFILE,
            SETTING_PLATFORM_PROFILES,
            platform_profile_for,
            profile_from_settings,
            render_author_profile_text,
            render_platform_profile_text,
        )
        from mediaflow.generation.prompt_store import PromptStore
        _ = source_id
        cleaned_sel = (selection or "").strip()
        if not cleaned_sel:
            raise ValidationError("请先选中需要处理的段落文本")
        if action not in PARAGRAPH_ACTIONS:
            raise ValidationError(
                f"不支持的段落操作: {action}（可选 {'/'.join(PARAGRAPH_ACTIONS)}）"
            )

        platform = "wechat"
        article_context = ""
        if article_id:
            article = await ArticleService(self._factory).get(article_id)
            article_context = f"文章标题：{article.title or ''}"
            async with self._factory() as session:
                from sqlalchemy import select

                from mediaflow.generation.models import GenerationJob

                job = (
                    await session.execute(
                        select(GenerationJob)
                        .where(GenerationJob.article_id == article_id)
                        .order_by(GenerationJob.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if job is not None:
                platform = job.platform or platform
                article_context += (
                    f"\n文章类型：{job.article_type}"
                    f"\n写作要求：{job.config.get('custom_instruction') if isinstance(job.config, dict) else ''}"
                )

        profile = profile_from_settings(
            await self._settings.get(SETTING_AUTHOR_PROFILE),
        )
        platform_profile = platform_profile_for(
            platform, await self._settings.get(SETTING_PLATFORM_PROFILES)
        )
        instruction_parts = [str(instruction or "").strip()]
        if (tone or "").strip():
            instruction_parts.append(f"语气要求：{tone.strip()}")
        if article_context:
            instruction_parts.append(article_context)
        instruction_parts.append("作者档案：\n" + render_author_profile_text(profile))
        instruction_parts.append("平台规则：\n" + render_platform_profile_text(platform_profile))
        composed_instruction = "\n\n".join(part for part in instruction_parts if part)

        prompts = PromptStore(self._factory)
        rendered = await prompts.render(
            "gen_paragraph_assist",
            {
                "action": action,
                "action_label": PARAGRAPH_ACTIONS[action],
                "selection": cleaned_sel,
                "context_before": (context_before or "")[-600:],
                "context_after": (context_after or "")[:600],
                "instruction": composed_instruction,
            },
        )

        ai_config = await self._settings.get(SETTING_AI)
        provider = self.build_provider(ai_config)
        raw_text = ""
        parsed_payload: dict | None = None
        gen_result = None
        try:
            outcome = await call_json(
                provider,
                GenerateRequest(prompt=rendered.text, max_tokens=2048, temperature=0.5),
                policy=CallPolicy(max_attempts=2),
            )
            parsed_payload = outcome.payload
            raw_text = (outcome.text or "").strip()
            gen_result = outcome.result
        except JsonCallError as exc:
            # 模型直出纯文本（未按 JSON 返回）时仍按原文返回，但保留失败原因便于定位
            raw_text = (exc.text or "").strip()
            gen_result = None
        if gen_result is None:
            from mediaflow.ai.base import GenerateResult

            gen_result = GenerateResult(
                text=raw_text, model=provider.model, provider=provider.name
            )
        revised = raw_text
        explanation = f"已完成{PARAGRAPH_ACTIONS[action]}"
        if parsed_payload is not None and str(parsed_payload.get("revised") or "").strip():
            revised = str(parsed_payload["revised"]).strip()
            explanation = str(parsed_payload.get("explanation") or explanation).strip()

        return {
            "action": action,
            "action_label": PARAGRAPH_ACTIONS[action],
            "original": selection,
            "revised": revised,
            "explanation": explanation,
            "has_reliable_source": bool(article_context),
            "source_refs": [],
            "template_version": rendered.version,
            "model": gen_result.model,
            "provider": gen_result.provider,
        }

    async def generate_titles_for_article(
        self, article_id: str, *, instruction: str = ""
    ) -> dict:
        """编辑器内重新生成标题：统一走 TitleSet 标题引擎（不覆盖正文）。"""
        from sqlalchemy import select

        from mediaflow.evidence import EvidenceStore
        from mediaflow.generation.models import GenerationJob
        from mediaflow.generation.prompt_store import PromptStore
        from mediaflow.generation.text import render_evidence_list
        from mediaflow.generation.titles import (
            TITLE_CATEGORIES,
            TITLE_CATEGORY_LABELS,
            TitleSetError,
            build_title_set,
        )

        article = await ArticleService(self._factory).get(article_id)
        body_text = (article.content or "").strip()
        if not body_text and not (article.title or "").strip():
            raise ValidationError("文章标题与正文均为空，无法生成标题候选")

        platform = "wechat"
        target_audience = ""
        evidence_store = EvidenceStore()
        async with self._factory() as session:
            job = (
                await session.execute(
                    select(GenerationJob)
                    .where(GenerationJob.article_id == article_id)
                    .order_by(GenerationJob.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        if job is not None:
            platform = job.platform or platform
            config = job.config if isinstance(job.config, dict) else {}
            target_audience = str(config.get("target_audience") or "").strip()
            artifacts = job.artifacts if isinstance(job.artifacts, dict) else {}
            raw_store = artifacts.get("evidence_extraction")
            if isinstance(raw_store, dict):
                try:
                    evidence_store = EvidenceStore.model_validate(raw_store)
                except Exception:  # noqa: BLE001 历史数据不阻断标题生成
                    evidence_store = EvidenceStore()

        categories_text = "、".join(
            f"{key}（{TITLE_CATEGORY_LABELS[key]}）" for key in TITLE_CATEGORIES
        )
        rendered = await PromptStore(self._factory).render(
            "gen_titles",
            {
                "article_title": article.title or "",
                "platform": platform,
                "target_audience": target_audience or "文章目标读者",
                "title_count": 8,
                "title_categories_text": categories_text,
                "custom_instruction": (instruction or "").strip() or "（无额外要求）",
                "article_content": body_text[:12000],
                "evidence_list": render_evidence_list(
                    evidence_store, limit=40, excerpt_chars=240
                ),
            },
        )
        ai_config = await self._settings.get(SETTING_AI)
        provider = self.build_provider(ai_config)
        try:
            outcome = await call_json(
                provider,
                GenerateRequest(
                    prompt=rendered.text,
                    max_tokens=4096,
                    temperature=0.6,
                    json_mode=True,
                ),
                policy=CallPolicy(max_attempts=2),
            )
        except JsonCallError as exc:
            raise ExternalServiceError(f"模型未返回可用标题 JSON：{exc.message}") from exc
        result = outcome.result
        data = outcome.payload or {}
        try:
            title_set = build_title_set(
                data,
                source_stage="editor_regeneration",
                target_audience=target_audience,
                evidence_store=evidence_store,
                final_content=body_text,
                strict_body=True,
                fallback_titles=[article.title or ""],
                instruction=(instruction or "").strip(),
                model=result.model,
                prompt_version=rendered.version,
                min_candidates=6,
                max_candidates=8,
            )
        except TitleSetError as exc:
            raise ExternalServiceError(f"模型未返回有效标题候选：{exc}") from exc
        return title_set.model_dump(mode="json")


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
    original_content = article.content or ""
    if mode == AI_MODE_OPTIMIZE:
        prompt = template.format(
            instruction=instruction,
            content=original_content or "（空）",
            title=article.title or "",
        )
        max_tokens = _optimize_max_tokens(original_content)
    else:
        prompt = template.format(instruction=instruction, content=original_content or "（空）")
        if mode == AI_MODE_CREATE:
            prompt += f"\n文章标题：{article.title}\n"
        max_tokens = 4096

    # 关键：Provider 调用（长请求）期间不打开任何数据库会话/事务
    await ctx.set_progress(30.0, "AI 生成中…")
    result = await provider.generate(
        GenerateRequest(prompt=prompt, system=_SYSTEM_PROMPT, max_tokens=max_tokens)
    )
    ctx.check_cancel()

    result_text = result.text
    restored_images = 0
    dropped_fact_tokens: list[str] = []
    if mode == AI_MODE_OPTIMIZE:
        result_text, restored_images = _preserve_local_images(original_content, result_text)
        dropped_fact_tokens = _dropped_fact_tokens(original_content, result_text)
        if restored_images:
            await ctx.log(f"已自动补回优化中丢失的 {restored_images} 张本地图片")
        if dropped_fact_tokens:
            await ctx.log(
                f"提醒：优化后可能遗漏 {len(dropped_fact_tokens)} 个硬事实 token："
                f"{', '.join(dropped_fact_tokens[:10])}"
            )

    # 与生成管线落稿一致：正文英文专名统一包成行内代码，标题保持裸名
    from mediaflow.generation.tech_terms import (
        collect_terms_from_texts,
        wrap_document_terms,
    )

    result_text = wrap_document_terms(
        result_text,
        terms=collect_terms_from_texts([article.title or "", result_text]),
    )

    await ctx.set_progress(85.0, "生成完成，保存正文与版本")
    article_service = ArticleService(ctx.session_factory)
    if mode == AI_MODE_CONTINUE:
        new_content = original_content + "\n\n" + result_text
        await article_service.update(article.id, content=new_content)
    else:
        await article_service.update(article.id, content=result_text)
    note = (
        "AI 优化全文" if mode == AI_MODE_OPTIMIZE
        else f"AI 修改（{mode}）" if mode == AI_MODE_EDIT
        else f"AI 生成（{mode}）"
    )
    version = await article_service.save_version(
        article.id, note=note, source=VERSION_SOURCE_AI
    )
    await ctx.log(
        f"生成完成：{len(result_text)} 字符，保存为版本 v{version.version_no}"
        f"（provider={result.provider}, model={result.model}）"
    )
    return {
        "provider": result.provider,
        "model": result.model,
        "version_no": version.version_no,
        "content_length": len(result_text),
        **(
            {
                "mode": mode,
                "restored_images": restored_images,
                "dropped_fact_tokens": dropped_fact_tokens,
            }
            if mode == AI_MODE_OPTIMIZE
            else {}
        ),
    }
