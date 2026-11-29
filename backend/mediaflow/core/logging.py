"""日志：写文件到数据目录 logs/，同时输出控制台。"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_FMT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(logs_dir: Path, level: str = "INFO") -> Path:
    """初始化根日志器；返回日志文件路径。可重复调用（幂等）。"""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "mediaflow.log"

    root = logging.getLogger()
    root.setLevel(level.upper())

    file_handler = RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter(_FMT))
    root.addHandler(file_handler)

    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(logging.Formatter(_FMT))
    root.addHandler(console)

    # 第三方库日志降噪
    for noisy in ("apscheduler", "httpx", "httpcore", "pillow"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    return log_file
