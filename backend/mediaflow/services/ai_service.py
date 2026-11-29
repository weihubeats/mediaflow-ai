"""AI 服务：把「一篇文章的 AI 生成」编排为后台任务，Provider 调用期间
不持有任何数据库事务（第六节硬约束，test_ai_service_no_txn.py 实证）。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.base import AIProvider, GenerateRequest
from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import ExternalServiceError
from mediaflow.models.article import VERSION_SOURCE_AI
from mediaflow.models.task import TaskRecord
from mediaflow.services.article_service import ArticleService
from mediaflow.services.settings_service import SETTING_AI, SettingsService
from mediaflow.tasks.context import TaskContext
from mediaflow.tasks.registry import task_handler
from mediaflow.tasks.service import TaskService

TASK_TYPE_AI_GENERATE = "ai_generate"

# 生成模式
AI_MODE_CREATE = "create"    # 按指令从头创作，替换正文
AI_MODE_POLISH = "polish"    # 润色改写现有正文
AI_MODE_CONTINUE = "continue"  # 在现有正文后继续写
AI_MODES = (AI_MODE_CREATE, AI_MODE_POLISH, AI_MODE_CONTINUE)

_SYSTEM_PROMPT = (
    "你是专业的中文自媒体写作助手。输出 Markdown 格式正文（含小标题），"
    "风格自然口语化、有信息量，避免空洞套话；不要输出与写作无关的解释。"
)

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

    async def test_provider(self, ai_config: dict | None = None) -> dict:
        """连通性测试：用传入配置（未传则用当前设置）构造 Provider 并 ping。"""
        config = ai_config if ai_config is not None else await self._settings.get(SETTING_AI)
        provider = self.build_provider(config)
        return await provider.health_check()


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
