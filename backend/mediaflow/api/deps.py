"""API 依赖：从 app.state.container 取服务。"""

from __future__ import annotations

from fastapi import Request

from mediaflow.app import Container


def get_container(request: Request) -> Container:
    return request.app.state.container
