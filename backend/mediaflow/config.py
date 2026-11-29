"""应用配置。

数据根目录默认 ``~/.mediaflow``，可通过环境变量 ``MEDIAFLOW_DATA_HOME`` 修改；
其余进程级配置同样走 ``MEDIAFLOW_*`` 环境变量。业务级配置（AI、热点来源、
备份策略）存数据库，由 SettingsService 管理，不在这里。
"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """进程级配置（全部有默认值，零配置可启动）。"""

    model_config = SettingsConfigDict(env_prefix="MEDIAFLOW_")

    data_home: Path = Path.home() / ".mediaflow"
    host: str = "127.0.0.1"  # 本地优先：默认仅监听回环地址
    port: int = 8200
    log_level: str = "INFO"
    busy_timeout_ms: int = 5000
    db_filename: str = "mediaflow.db"
    worker_concurrency: int = 3

    # ---- 数据目录布局（第七节） ----

    @property
    def database_dir(self) -> Path:
        return self.data_home / "database"

    @property
    def storage_dir(self) -> Path:
        return self.data_home / "storage"

    @property
    def logs_dir(self) -> Path:
        return self.data_home / "logs"

    @property
    def backups_dir(self) -> Path:
        return self.data_home / "backups"

    @property
    def config_dir(self) -> Path:
        return self.data_home / "config"

    @property
    def run_dir(self) -> Path:
        return self.data_home / "run"

    @property
    def database_path(self) -> Path:
        return self.database_dir / self.db_filename

    def ensure_dirs(self) -> list[Path]:
        """启动时自动创建所有所需目录，返回创建（或已存在）的目录列表。"""
        dirs = [
            self.data_home,
            self.database_dir,
            self.storage_dir,
            self.logs_dir,
            self.backups_dir,
            self.config_dir,
            self.run_dir,
        ]
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)
        return dirs
