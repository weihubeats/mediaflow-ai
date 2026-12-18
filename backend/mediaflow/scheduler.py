"""APScheduler 定时任务：热点自动采集 + 定期备份。

真正的频率从设置表读取（任务内部自节流），改设置无需重启调度器；
间隔设 0 即关闭对应定时能力。
"""

from __future__ import annotations

import logging
import time

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from mediaflow.services.backup_service import BackupService
from mediaflow.services.settings_service import SETTING_BACKUP, SETTING_TRENDING, SettingsService
from mediaflow.services.trending_service import TrendingService

logger = logging.getLogger(__name__)

# 调度 tick 频率（分钟）；实际节奏由设置表控制
_TICK_MINUTES = 15


class MediaflowScheduler:
    def __init__(
        self,
        *,
        settings_service: SettingsService,
        trending_service: TrendingService,
        backup_service: BackupService,
    ):
        self._settings = settings_service
        self._trending = trending_service
        self._backup = backup_service
        self._scheduler: AsyncIOScheduler | None = None
        # None 表示尚未运行过：不能用 0.0，否则刚启动的机器（monotonic 小于节流间隔）
        # 首次调度会被误判为「刚运行过」而跳过
        self._last_trending_run: float | None = None
        self._last_backup_run: float | None = None

    def start(self) -> None:
        self._scheduler = AsyncIOScheduler()
        self._scheduler.add_job(
            self._tick, "interval", minutes=_TICK_MINUTES, id="mediaflow-tick",
            max_instances=1, coalesce=True,
        )
        self._scheduler.start()
        logger.info("调度器启动（tick=%d 分钟）", _TICK_MINUTES)

    async def stop(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
            logger.info("调度器停止")

    async def _tick(self) -> None:
        try:
            await self._maybe_collect_trending()
            await self._maybe_backup()
        except Exception:  # noqa: BLE001 调度循环不中断
            logger.exception("定时任务执行异常")

    async def _maybe_collect_trending(self) -> None:
        config = await self._settings.get(SETTING_TRENDING)
        if not config.get("enabled", True):
            return
        interval_minutes = int(config.get("schedule_interval_minutes", 180))
        if interval_minutes <= 0:
            return
        now = time.monotonic()
        if self._last_trending_run is not None and now - self._last_trending_run < interval_minutes * 60:
            return
        self._last_trending_run = now
        task = await self._trending.enqueue_collect(None)
        logger.info("定时热点采集已入队：task=%s", task.id)

    async def _maybe_backup(self) -> None:
        config = await self._settings.get(SETTING_BACKUP)
        interval_hours = int(config.get("interval_hours", 24))
        if interval_hours <= 0:
            return
        now = time.monotonic()
        if self._last_backup_run is not None and now - self._last_backup_run < interval_hours * 3600:
            return
        self._last_backup_run = now
        result = await self._backup.create_backup()
        logger.info("定时备份完成：%s（%d bytes）", result["filename"], result["size_bytes"])
