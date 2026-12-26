"""应用装配：Container 持有全部依赖，create_app 组装 FastAPI。

启动顺序：目录 → 日志 → 迁移 → 引擎 → 服务 → Worker → 调度器。
关闭顺序相反；停止时不伪造任务终态（RUNNING 行交给下次启动恢复）。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from mediaflow import __version__
from mediaflow.api.file_security import apply_file_security_headers
from mediaflow.config import Settings
from mediaflow.core.logging import setup_logging
from mediaflow.db.engine import create_db_engine, run_migrations
from mediaflow.db.session import make_session_factory
from mediaflow.generation.experiments import ExperimentService
from mediaflow.generation.orchestrator import GenerationOrchestrator
from mediaflow.generation.prompt_store import PromptStore
from mediaflow.generation.service import GenerationService
from mediaflow.publishers.local_markdown import LocalMarkdownPublisher
from mediaflow.publishers.service import PublishService
from mediaflow.publishers.theme_service import ThemeService
from mediaflow.scheduler import MediaflowScheduler
from mediaflow.services.ai_service import AIService
from mediaflow.services.article_service import ArticleService
from mediaflow.services.asset_service import AssetService
from mediaflow.services.backup_service import BackupService
from mediaflow.services.settings_service import SettingsService
from mediaflow.services.source_service import SourceService
from mediaflow.services.trending_service import TrendingService
from mediaflow.storage.local import LocalStorageProvider
from mediaflow.tasks.handlers.deps import set_services
from mediaflow.tasks.service import CancelHub, TaskDefaults, TaskService
from mediaflow.tasks.worker import TaskWorker

logger = logging.getLogger(__name__)

# 仓库根目录（backend/mediaflow/app.py -> parents[2]）
REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"

_PLACEHOLDER_HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>MediaFlow AI</title></head>
<body style="font-family: system-ui; max-width: 40em; margin: 8rem auto; line-height: 1.8">
<h1>MediaFlow AI 后端已启动</h1>
<p>前端产物尚未构建。请执行：<code>cd frontend &amp;&amp; npm install &amp;&amp; npm run build</code>，然后重启服务。</p>
<p>API 健康检查：<a href="/api/v1/health">/api/v1/health</a></p>
</body></html>"""


class SecureStaticFiles(StaticFiles):
    """本地素材直链：在默认文件响应上补充 nosniff / CSP / 下载处置等安全头。

    SVG 强制 attachment + CSP sandbox，避免存量或异常 SVG 在应用同源上下文内联执行；
    PNG/JPEG/WebP/GIF 等位图保持内联展示，仅补 nosniff。
    """

    def file_response(self, full_path, stat_result, scope, status_code=200):  # noqa: ANN001
        response = super().file_response(full_path, stat_result, scope, status_code)
        media_type = getattr(response, "media_type", None) or response.headers.get("content-type")
        apply_file_security_headers(
            response,
            media_type=media_type,
            filename=os.path.basename(os.fspath(full_path)),
        )
        return response


class Container:
    """依赖容器：全部服务在此装配，handler/API 通过它取用。"""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.hub = CancelHub()
        self.engine = None
        self.session_factory = None
        self.storage = None
        self.worker: TaskWorker | None = None
        self.scheduler: MediaflowScheduler | None = None

        # 需要引擎的组件在 startup() 里创建
        self.task_service: TaskService | None = None
        self.settings_service: SettingsService | None = None
        self.article_service: ArticleService | None = None
        self.asset_service: AssetService | None = None
        self.ai_service: AIService | None = None
        self.trending_service: TrendingService | None = None
        self.backup_service: BackupService | None = None
        self.publisher: LocalMarkdownPublisher | None = None
        self.publish_service: PublishService | None = None
        self.source_service: SourceService | None = None
        self.themes_service: ThemeService | None = None
        self.prompt_store: PromptStore | None = None
        self.prompt_studio_service = None
        self.generation_orchestrator: GenerationOrchestrator | None = None
        self.generation_service: GenerationService | None = None
        self.experiment_service: ExperimentService | None = None

    async def startup(self) -> None:
        s = self.settings
        s.ensure_dirs()
        setup_logging(s.logs_dir, s.log_level)
        logger.info("MediaFlow AI 启动：data_home=%s", s.data_home)

        run_migrations(s.database_path, busy_timeout_ms=s.busy_timeout_ms)
        self.engine = create_db_engine(s.database_path, busy_timeout_ms=s.busy_timeout_ms)
        self.session_factory = make_session_factory(self.engine)

        self.storage = LocalStorageProvider(s.storage_dir)
        self.settings_service = SettingsService(self.session_factory)
        self.themes_service = ThemeService(self.settings_service)
        self.prompt_store = PromptStore(self.session_factory)
        from mediaflow.services.prompt_studio_service import PromptStudioService

        self.prompt_studio_service = PromptStudioService(
            self.session_factory, self.settings_service
        )
        self.article_service = ArticleService(self.session_factory)
        self.task_service = TaskService(
            self.session_factory,
            hub=self.hub,
            defaults=TaskDefaults(max_attempts=3, timeout_seconds=600),
        )
        self.asset_service = AssetService(
            self.session_factory, storage=self.storage, task_service=self.task_service
        )
        self.ai_service = AIService(
            self.session_factory,
            task_service=self.task_service,
            settings_service=self.settings_service,
        )
        self.trending_service = TrendingService(
            self.session_factory,
            task_service=self.task_service,
            settings_service=self.settings_service,
        )
        self.backup_service = BackupService(s.database_path, s.backups_dir)
        self.publisher = LocalMarkdownPublisher(self.storage)
        self.publish_service = PublishService(
            self.session_factory,
            storage=self.storage,
            settings_service=self.settings_service,
            article_service=self.article_service,
            themes_service=self.themes_service,
        )
        recovered = await self.publish_service.recover_interrupted_requests()
        if recovered:
            logger.warning("发布请求恢复：%d 个中断请求已标记（PUBLISHING→UNKNOWN 或可重试）", recovered)
        self.source_service = SourceService(
            self.session_factory,
            task_service=self.task_service,
            settings_service=self.settings_service,
            storage=self.storage,
        )
        self.generation_orchestrator = GenerationOrchestrator(
            self.session_factory,
            settings_service=self.settings_service,
            prompt_store=self.prompt_store,
        )
        self.generation_service = GenerationService(
            self.session_factory,
            task_service=self.task_service,
            settings_service=self.settings_service,
        )
        self.experiment_service = ExperimentService(
            self.session_factory,
            self.generation_service,
            settings_service=self.settings_service,
            prompt_store=self.prompt_store,
        )

        # 注册 handler 并注入依赖定位器
        import mediaflow.briefs.service  # noqa: F401
        import mediaflow.generation.service  # noqa: F401
        import mediaflow.services.ai_service  # noqa: F401
        import mediaflow.services.asset_service  # noqa: F401
        import mediaflow.services.source_service  # noqa: F401
        import mediaflow.services.trending_service  # noqa: F401

        set_services(self)

        self.worker = TaskWorker(self.session_factory, self.hub, concurrency=s.worker_concurrency)
        await self.worker.start()
        fixed = await self.generation_service.reconcile_orphan_jobs()
        if fixed:
            logger.warning("生成任务恢复：%d 个中断任务已标记", fixed)

        self.scheduler = MediaflowScheduler(
            settings_service=self.settings_service,
            trending_service=self.trending_service,
            backup_service=self.backup_service,
        )
        await self.scheduler.start()  # 启动前先从 SQLite 恢复调度状态
        logger.info("MediaFlow AI 就绪：http://%s:%d", s.host, s.port)

    async def shutdown(self) -> None:
        set_services(None)
        if self.scheduler:
            await self.scheduler.stop()
            self.scheduler = None
        if self.worker:
            await self.worker.stop()
            self.worker = None
        if self.engine:
            await self.engine.dispose()
            self.engine = None
        logger.info("MediaFlow AI 已停止")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    settings.ensure_dirs()  # /files 静态挂载需要目录先存在
    setup_logging(settings.logs_dir, settings.log_level)

    container = Container(settings)

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await container.startup()
        try:
            yield
        finally:
            await container.shutdown()

    app = FastAPI(title="MediaFlow AI", version=__version__, lifespan=lifespan)
    app.state.container = container

    from mediaflow.api.errors import install_error_handlers
    from mediaflow.api.v1 import api_router

    install_error_handlers(app)

    app.include_router(api_router, prefix="/api/v1")

    # 本地素材直链（LocalStorageProvider.get_url 的服务端实现）
    app.mount("/files", SecureStaticFiles(directory=settings.storage_dir), name="files")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        """SPA 路由兜底：命中前端产物文件则直出，否则回 index.html。"""
        if full_path.startswith(("api/", "files/")):
            return HTMLResponse(status_code=404, content="not found")
        if FRONTEND_DIST.is_dir():
            candidate = (FRONTEND_DIST / full_path).resolve()
            try:
                candidate.relative_to(FRONTEND_DIST.resolve())
            except ValueError:
                candidate = FRONTEND_DIST / "index.html"
            if full_path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(FRONTEND_DIST / "index.html")
        return HTMLResponse(_PLACEHOLDER_HTML)

    return app
