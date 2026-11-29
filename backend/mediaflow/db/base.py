"""SQLAlchemy 基类与公共 Mixin。

约定：
- 主键一律 UUID（32 位 hex 字符串），由应用层生成；
- 时间统一存 naive UTC（datetime.now(UTC) 去掉 tzinfo），序列化时由 schema 加 Z；
- SQLite 驱动为 aiosqlite。
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import DateTime, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    """naive UTC now（SQLite 存取一致性）。"""
    return datetime.now(UTC).replace(tzinfo=None)


def new_uuid() -> str:
    return uuid4().hex


class Base(DeclarativeBase):
    pass


class UUIDPkMixin:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
