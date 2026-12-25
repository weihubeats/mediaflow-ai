"""Asset（图片素材）模型。

relative_path 一律是相对存储根目录的路径（如 images/2026/01/ab12....png），
绝不写机器绝对路径——服务重启/换机后仍可用 StorageProvider 解析。
"""

from __future__ import annotations

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mediaflow.db.base import Base, TimestampMixin, UUIDPkMixin


class Asset(Base, UUIDPkMixin, TimestampMixin):
    __tablename__ = "assets"

    article_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("articles.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # auto=文章生成阶段自动采集；manual=用户在资产页主动下载
    category: Mapped[str] = mapped_column(
        String(16), default="manual", server_default="manual", nullable=False, index=True
    )
    # 净化/校验后图片字节的 SHA-256，用于内容级去重；历史行允许为空
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    url: Mapped[str] = mapped_column(Text, default="")  # 下载来源 URL
    relative_path: Mapped[str] = mapped_column(String(512), index=True)
    filename: Mapped[str] = mapped_column(String(255), default="")
    mime: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    format: Mapped[str | None] = mapped_column(String(20), nullable=True)
