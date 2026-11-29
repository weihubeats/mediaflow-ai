"""进程入口：python -m mediaflow  或  uvicorn mediaflow.main:app"""

from __future__ import annotations

import uvicorn

from mediaflow.app import create_app
from mediaflow.config import Settings

app = create_app()


def main() -> None:
    settings = Settings()
    settings.ensure_dirs()
    # log_config=None：沿用 mediaflow.core.logging 的根日志配置
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
