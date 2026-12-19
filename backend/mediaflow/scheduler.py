"""APScheduler 定时任务：热点自动采集 + 定期备份。

真正的频率从设置表读取（任务内部自节流），改设置无需重启调度器；
间隔设 0 即关闭对应定时能力。

调度状态机（每个任务独立一份，持久化在 settings 表的内部键）：
    NEVER -> RUNNING -> SUCCESS -> (到达间隔) -> RUNNING
    RUNNING -> FAILED -> (退避到期且到达间隔) -> WAITING_RETRY -> RUNNING
只有真正成功后才写 last_success_at；入队失败/备份失败只记失败与退避时间。
跨重启时间一律用 UTC POSIX 时间戳；monotonic 不落库，只适合进程内计时。
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
from datetime import UTC, datetime
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from mediaflow.services.backup_service import BackupService
from mediaflow.services.settings_service import SETTING_BACKUP, SETTING_TRENDING, SettingsService
from mediaflow.services.trending_service import TrendingService

logger = logging.getLogger(__name__)

# 调度 tick 频率（分钟）；实际节奏由设置表控制
_TICK_MINUTES = 15

STATE_VERSION = 1
_JOBS = ("trending", "backup")
STATUS_NEVER = "never"
STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_WAITING_RETRY = "waiting_retry"
_STATUSES = (STATUS_NEVER, STATUS_RUNNING, STATUS_SUCCESS, STATUS_FAILED, STATUS_WAITING_RETRY)

# 重试：60s 起，指数翻倍，封顶 1 小时，±20% 抖动（失败次数也封顶记录）
RETRY_BASE_SECONDS = 60.0
RETRY_MAX_SECONDS = 3600.0
RETRY_MAX_EXPONENT = 6
RETRY_JITTER = 0.2
MAX_FAILURE_COUNT = 999
MAX_ERROR_CHARS = 500
# 系统时间跳变阈值：必须大于 15 分钟 tick 间隔与正常关机时长，
# 超过 2 小时的突变才视为时钟变化，平移已持久化的时间戳并跳过本轮。
CLOCK_JUMP_THRESHOLD_SECONDS = 7200.0


def _utc_epoch() -> float:
    """跨进程/跨重启统一的 UTC POSIX 时间戳（不用 monotonic）。"""
    return datetime.now(UTC).timestamp()


def retry_delay_seconds(failure_count: int, rng: float | None = None) -> float:
    """有上限指数退避 + 抖动：第 1 次失败约 60s，之后翻倍，封顶 3600s。

    rng 传入 [0,1) 的确定值可使抖动可复现（测试用）；抖动系数范围 [0.8, 1.2)。
    """
    exponent = min(max(0, failure_count - 1), RETRY_MAX_EXPONENT)
    base = min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (2**exponent))
    jitter = rng if rng is not None else random.random()
    factor = 1.0 + RETRY_JITTER * (2 * jitter - 1.0)
    return max(1.0, min(RETRY_MAX_SECONDS, base * factor))


def _default_job_state() -> dict[str, Any]:
    return {
        "status": STATUS_NEVER,
        "last_success_at": None,
        "last_failure_at": None,
        "failure_count": 0,
        "next_retry_at": None,
        "started_at": None,        # 本轮开始时间（UTC epoch），用于识别孤儿备份
        "last_task_id": None,      # 最近任务 ID（热点采集）
        "last_artifact": None,     # 最近备份文件名
        "last_error": None,
    }


def _default_state() -> dict[str, Any]:
    state: dict[str, Any] = {"version": STATE_VERSION, "last_seen_at": None}
    state.update({job: _default_job_state() for job in _JOBS})
    return state


def _timestamp(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 and math.isfinite(number) else None


def _normalize_job(raw: Any) -> dict[str, Any]:
    """容错归一化：旧快照缺字段/类型损坏都不能让调度器崩溃。"""
    out = _default_job_state()
    if not isinstance(raw, dict):
        return out
    for key in out:
        value = raw.get(key)
        if key == "status":
            if value in _STATUSES:
                out[key] = value
        elif key == "failure_count":
            try:
                out[key] = max(0, min(MAX_FAILURE_COUNT, int(value)))
            except (TypeError, ValueError, OverflowError):
                pass
        elif key in ("last_success_at", "last_failure_at", "next_retry_at", "started_at"):
            out[key] = _timestamp(value)
        elif isinstance(value, str):
            out[key] = value[:MAX_ERROR_CHARS]
    return out


def _normalize_state(raw: Any) -> dict[str, Any]:
    out = _default_state()
    if not isinstance(raw, dict):
        return out
    out["last_seen_at"] = _timestamp(raw.get("last_seen_at"))
    for job in _JOBS:
        out[job] = _normalize_job(raw.get(job))
    return out


def _interval_seconds(value: Any, default: int, scale: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        number = default
    return max(0, min(100000, number)) * scale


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
        self._stopping = False
        self._job_locks = {job: asyncio.Lock() for job in _JOBS}
        self._inflight: set[str] = set()
        self._rng = random.random  # 测试可替换，保证抖动可复现

    async def start(self) -> None:
        """启动调度器；先从 SQLite 恢复持久化状态，再开始 tick。"""
        self._stopping = False
        await self._recover_state()
        self._settings.add_change_listener(self._on_settings_changed)
        self._scheduler = AsyncIOScheduler()
        self._scheduler.add_job(
            self._tick, "interval", minutes=_TICK_MINUTES, id="mediaflow-tick",
            max_instances=1, coalesce=True,
        )
        self._scheduler.start()
        logger.info("调度器启动（tick=%d 分钟）", _TICK_MINUTES)

    async def stop(self) -> None:
        """停止后不再启动任何新的定时任务（已开始的动作自然收尾）。"""
        self._stopping = True
        self._settings.remove_change_listener(self._on_settings_changed)
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
        logger.info("调度器停止（不再启动新的定时任务）")

    async def tick_now(self) -> None:
        """手动触发一轮（测试/设置变更后立即生效均走同一入口）。"""
        await self._tick()

    # ---- 状态读写 ----

    async def _load_state(self) -> dict[str, Any]:
        return _normalize_state(await self._settings.get_scheduler_state())

    async def _update_job(self, job: str, mutator) -> dict[str, Any]:
        """在按 key 串行的锁内修改单个任务状态，避免两个调度实例互相覆盖。"""
        def apply(raw: Any) -> dict[str, Any]:
            state = _normalize_state(raw)
            mutator(state[job])
            return state

        return await self._settings.mutate_scheduler_state(apply)

    async def _sync_clock(self, now: float) -> tuple[dict[str, Any], bool]:
        """记录 last_seen；系统时间跳变时平移所有 UTC 时间戳并标记本轮跳过。"""
        jumped = False

        def apply(raw: Any) -> dict[str, Any]:
            nonlocal jumped
            state = _normalize_state(raw)
            seen = state["last_seen_at"]
            if seen is None:
                state["last_seen_at"] = now
                return state
            delta = now - seen
            if abs(delta) > CLOCK_JUMP_THRESHOLD_SECONDS:
                jumped = True
                for job in _JOBS:
                    for key in ("last_success_at", "last_failure_at", "next_retry_at", "started_at"):
                        value = state[job][key]
                        if value is not None:
                            state[job][key] = max(0.0, value + delta)
                state["last_seen_at"] = now
                logger.warning(
                    "检测到系统时间跳变 %.0fs，已平移调度时间窗，本轮跳过定时任务", delta
                )
            elif delta >= 0:
                state["last_seen_at"] = now
            # 小幅回拨时保留较新的 last_seen_at，避免反复触发跳变分支
            return state

        return await self._settings.mutate_scheduler_state(apply), jumped

    async def _recover_state(self) -> None:
        """启动时恢复：RUNNING 状态要核实结果，不能凭状态丢失就重复入队。"""
        state = await self._load_state()
        now = _utc_epoch()
        for job in _JOBS:
            if state[job]["status"] != STATUS_RUNNING:
                continue
            if job == "trending":
                await self._recover_trending(now)
            else:
                await self._recover_backup(now)

    async def _recover_trending(self, now: float) -> None:
        state = await self._load_state()
        task_id = state["trending"]["last_task_id"]
        if not task_id:
            await self._update_job(
                "trending",
                lambda job: self._mark_failed(job, now, "重启时发现采集任务 ID 缺失"),
            )
            return
        try:
            task = await self._trending.get_collect_task(task_id)
        except Exception as exc:  # noqa: BLE001 - 任务记录丢失也要恢复出可用状态
            reason = str(exc)
            await self._update_job("trending", lambda job: self._mark_failed(job, now, reason))
            logger.warning("重启恢复采集任务失败：%s", reason)
            return
        status = getattr(task, "status", "")
        if status == "SUCCESS":
            await self._update_job(
                "trending", lambda job: self._mark_success(job, now, task_id=task_id)
            )
        elif status in ("FAILED", "CANCELLED"):
            await self._update_job(
                "trending",
                lambda job: self._mark_failed(job, now, f"定时采集任务终态 {status}"),
            )
        # PENDING/RUNNING：保留 RUNNING，后续 tick 继续观察终态

    async def _recover_backup(self, now: float) -> None:
        state = await self._load_state()
        started_at = state["backup"]["started_at"] or (now - RETRY_MAX_SECONDS)
        found = await self._backup.find_backup_since(started_at)
        if found is not None:
            await self._update_job(
                "backup", lambda job: self._mark_success(job, now, artifact=found["filename"])
            )
            logger.info("重启恢复：识别到已生成的备份 %s", found["filename"])
            return
        await self._update_job(
            "backup", lambda job: self._mark_failed(job, now, "重启后未发现已生成的备份文件")
        )

    # ---- 状态迁移 ----

    @staticmethod
    def _mark_success(job: dict, now: float, *, task_id: str | None = None, artifact: str | None = None) -> dict:
        job.update(
            status=STATUS_SUCCESS,
            last_success_at=now,
            failure_count=0,
            next_retry_at=None,
            started_at=None,
            last_error=None,
        )
        if task_id:
            job["last_task_id"] = task_id
        if artifact:
            job["last_artifact"] = artifact
        return job

    def _mark_failed(self, job: dict, now: float, reason: Any) -> dict:
        count = min(int(job["failure_count"]) + 1, MAX_FAILURE_COUNT)
        job.update(
            status=STATUS_FAILED,
            last_failure_at=now,
            failure_count=count,
            next_retry_at=now + retry_delay_seconds(count, self._rng()),
            started_at=None,
            last_error=str(reason)[:MAX_ERROR_CHARS],
        )
        return job

    @staticmethod
    def _mark_running(job: dict, now: float, *, task_id: str | None = None) -> dict:
        job.update(status=STATUS_RUNNING, started_at=now, last_error=None)
        if task_id:
            job["last_task_id"] = task_id
        return job

    @staticmethod
    def _mark_waiting(job: dict) -> dict:
        """失败退避已过、但还没到计划间隔：等待下一个时间窗。"""
        if job["status"] == STATUS_FAILED:
            job["status"] = STATUS_WAITING_RETRY
        return job

    @staticmethod
    def _due(job: dict, now: float, interval: int) -> bool:
        if job["status"] == STATUS_RUNNING:
            return False
        if job["status"] == STATUS_NEVER:
            return True
        last_success = job["last_success_at"]
        interval_ok = last_success is None or now - last_success >= interval
        if job["status"] in (STATUS_FAILED, STATUS_WAITING_RETRY):
            retry_at = job["next_retry_at"]
            if retry_at is not None and now < retry_at:
                return False
        return interval_ok

    # ---- tick 与两个互相隔离的任务 ----

    async def _tick(self) -> None:
        if self._stopping:
            return
        now = _utc_epoch()
        try:
            _state, jumped = await self._sync_clock(now)
        except Exception:  # noqa: BLE001 - 时钟同步失败只跳过本轮
            logger.exception("调度状态同步失败，本轮定时任务跳过")
            return
        if jumped or self._stopping:
            return
        for job, runner in (
            ("trending", self._maybe_collect_trending),
            ("backup", self._maybe_backup),
        ):
            if self._stopping:
                return
            if job in self._inflight:
                continue
            self._inflight.add(job)
            try:
                await runner(now=now)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 一个任务异常不能影响另一个
                logger.exception("定时任务 %s 执行失败（不影响其他任务）", job)
            finally:
                self._inflight.discard(job)

    async def _on_settings_changed(self, key: str, before: dict, after: dict) -> None:
        """设置里调度间隔变化后立即按新值评估一次，不必等下一个 tick。"""
        if self._stopping:
            return
        if key == SETTING_TRENDING:
            field, runner = "schedule_interval_minutes", self._maybe_collect_trending
        elif key == SETTING_BACKUP:
            field, runner = "interval_hours", self._maybe_backup
        else:
            return
        if before.get(field) == after.get(field):
            return
        try:
            await runner()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 设置保存不能被定时任务拖垮
            logger.exception("设置变更后执行定时任务失败：%s", key)

    async def _maybe_collect_trending(self, now: float | None = None) -> None:
        if self._stopping:
            return
        now = now if now is not None else _utc_epoch()
        config = await self._settings.get(SETTING_TRENDING)
        if not config.get("enabled", True):
            return
        interval = _interval_seconds(config.get("schedule_interval_minutes", 180), 180, 60)
        if interval <= 0:
            return

        async with self._job_locks["trending"]:
            if self._stopping:
                return
            state = await self._load_state()
            job = state["trending"]

            # 已入队：观察任务终态，成功/失败只在终态落账
            if job["status"] == STATUS_RUNNING and job["last_task_id"]:
                task_id = job["last_task_id"]
                try:
                    task = await self._trending.get_collect_task(task_id)
                    status = getattr(task, "status", "")
                except Exception as exc:  # noqa: BLE001 - 任务记录丢失按失败处理
                    reason = str(exc)
                    await self._update_job(
                        "trending", lambda j: self._mark_failed(j, now, reason)
                    )
                    logger.warning("定时采集任务 %s 状态读取失败：%s", task_id, reason)
                    return
                if status == "SUCCESS":
                    await self._update_job(
                        "trending", lambda j: self._mark_success(j, now, task_id=task_id)
                    )
                    logger.info("定时热点采集完成：task=%s", task_id)
                    return
                if status in ("FAILED", "CANCELLED"):
                    await self._update_job(
                        "trending",
                        lambda j: self._mark_failed(j, now, f"采集任务终态 {status}"),
                    )
                    logger.warning("定时热点采集任务 %s 终态 %s，进入退避重试", task_id, status)
                    return
                return  # PENDING/RUNNING：同一周期不重复入队

            if not self._due(job, now, interval):
                if job["status"] == STATUS_FAILED:
                    await self._update_job("trending", self._mark_waiting)
                return

            # 已有同类型活跃任务：复用其 ID，绝不重复创建
            active = await self._trending.active_collect_task()
            if active is not None:
                active_id = str(active.id)
                await self._update_job(
                    "trending", lambda j: self._mark_running(j, now, task_id=active_id)
                )
                logger.info("定时热点采集复用已有活跃任务：task=%s", active_id)
                return

            # 先落 RUNNING，再做入队：失败不会被误记为成功执行
            await self._update_job("trending", lambda j: self._mark_running(j, now))
            try:
                task = await self._trending.enqueue_collect(None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 入队失败走退避，不阻断其他任务
                reason = str(exc)
                await self._update_job("trending", lambda j: self._mark_failed(j, now, reason))
                logger.warning("定时热点采集入队失败，进入退避重试：%s", reason)
                return
            task_id = str(task.id)
            await self._update_job(
                "trending", lambda j: self._mark_running(j, now, task_id=task_id)
            )
            logger.info("定时热点采集已入队：task=%s", task_id)

    async def _maybe_backup(self, now: float | None = None) -> None:
        if self._stopping:
            return
        now = now if now is not None else _utc_epoch()
        config = await self._settings.get(SETTING_BACKUP)
        interval = _interval_seconds(config.get("interval_hours", 24), 24, 3600)
        if interval <= 0:
            return

        async with self._job_locks["backup"]:
            if self._stopping:
                return
            state = await self._load_state()
            job = state["backup"]

            if job["status"] == STATUS_RUNNING:
                # 文件已生成但状态未落库（进程中断/写状态失败）时识别已有结果
                found = await self._backup.find_backup_since(job["started_at"] or (now - 60))
                if found is not None:
                    await self._update_job(
                        "backup",
                        lambda j: self._mark_success(j, now, artifact=found["filename"]),
                    )
                    logger.info("定时备份恢复：识别到已生成备份 %s", found["filename"])
                    return
                await self._update_job(
                    "backup", lambda j: self._mark_failed(j, now, "未找到已生成的备份文件")
                )
                logger.warning("定时备份处于执行中但未找到结果，按失败处理并退避重试")
                return

            if not self._due(job, now, interval):
                if job["status"] == STATUS_FAILED:
                    await self._update_job("backup", self._mark_waiting)
                return

            await self._update_job("backup", lambda j: self._mark_running(j, now))
            try:
                result = await self._backup.create_backup()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 备份失败走退避，不阻断其他任务
                reason = str(exc)
                await self._update_job("backup", lambda j: self._mark_failed(j, now, reason))
                logger.warning("定时备份失败，进入退避重试：%s", reason)
                return
            await self._update_job(
                "backup", lambda j: self._mark_success(j, now, artifact=result["filename"])
            )
            logger.info("定时备份完成：%s（%d bytes）", result["filename"], result["size_bytes"])
