"""Publisher 抽象（第九节）+ 本地 Markdown 导出实现。

V1.0 只有本地导出；未来接公众号/知乎等平台时实现同一接口。
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

from mediaflow.core.errors import ValidationError
from mediaflow.storage.base import StorageProvider


@dataclass(frozen=True)
class PublishPayload:
    article_id: str
    title: str
    content_markdown: str


@dataclass(frozen=True)
class PublishResult:
    provider: str
    location: str  # 相对存储路径，如 exports/2026-11-29/我的标题/article.md
    url: str       # 应用内访问地址（/files/...）
    images_copied: int


def slugify_title(title: str, fallback: str) -> str:
    """标题转安全的目录名：保留中英文数字与常用符号，截断 60 字。"""
    cleaned = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", title or "").strip()
    cleaned = re.sub(r"\s+", "-", cleaned).strip("-.")
    cleaned = cleaned[:60].strip("-.")
    return cleaned or fallback


class PublisherProvider(ABC):
    name: str = "abstract"
    label: str = "Abstract"

    @abstractmethod
    async def publish(self, payload: PublishPayload) -> PublishResult:
        """发布/导出文章；返回可访问地址。"""


class LocalMarkdownPublisher(PublisherProvider):
    """导出为本地 Markdown bundle：article.md + images/ 子目录。

    文章里引用的 /files/<key> 链接会被改写为相对路径 images/<basename>，
    图片文件从 StorageProvider 读取后写入 bundle，保证整个目录可拷走即用。
    """

    name = "local_markdown"
    label = "本地 Markdown 导出"

    def __init__(self, storage: StorageProvider):
        self._storage = storage

    async def publish(self, payload: PublishPayload) -> PublishResult:
        if not payload.title.strip():
            raise ValidationError("导出文章标题不能为空")

        from datetime import date

        slug = slugify_title(payload.title, payload.article_id[:12])
        base = f"exports/{date.today():%Y-%m-%d}/{slug}"
        article_key = f"{base}/article.md"

        content, copied = await self._copy_images(payload.content_markdown, base)
        header = f"# {payload.title.strip()}\n\n"
        await self._storage.save(article_key, (header + content).encode("utf-8"))

        return PublishResult(
            provider=self.name,
            location=article_key,
            url=self._storage.get_url(article_key),
            images_copied=copied,
        )

    async def _copy_images(self, content: str, base: str) -> tuple[str, int]:
        """把 /files/<storage-key> 图片拷进 bundle 并改写为相对路径。"""
        pattern = re.compile(
            r"/files/((?:[\w\-.]+/)*[\w\-.]+\.(?:png|jpe?g|gif|webp|bmp))", re.IGNORECASE
        )
        mapping: dict[str, str] = {}
        count = 0

        async def _replace(match: re.Match) -> str:
            nonlocal count
            key = match.group(1)
            if key not in mapping:
                try:
                    data = await self._storage.read(key)
                except Exception:  # noqa: BLE001 图片丢失时保留原链接，不阻断导出
                    mapping[key] = match.group(0)
                    return match.group(0)
                ext = key.rsplit(".", 1)[-1].lower()
                target = f"images/img-{count:03d}.{ext}"
                await self._storage.save(f"{base}/{target}", data)
                mapping[key] = target
                count += 1
            return mapping[key]

        # re.sub 不支持 async 替换函数，手动按序遍历
        parts: list[str] = []
        last_end = 0
        for match in pattern.finditer(content):
            parts.append(content[last_end : match.start()])
            parts.append(await _replace(match))
            last_end = match.end()
        parts.append(content[last_end:])
        new_content = "".join(parts)
        return new_content, count
