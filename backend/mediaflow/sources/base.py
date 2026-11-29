"""多来源采集抽象（第一节）：SourceProvider 统一输出 SourceDocument。

- 每个 Provider 独立实现 inspect（轻探测）与 fetch（完整抓取），
  禁止把所有解析逻辑塞进一个巨型函数；
- SourceDocument 是跨来源的统一中间表示，落库到 Source.document；
- 外部内容一律不可信：所有 HTTP 走 SafeHttpClient（SSRF 防护）。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any

from mediaflow.sources.ssrf import SafeHttpClient

# 来源类型常量（与 models/source.py 对齐）
SOURCE_GITHUB = "github"
SOURCE_BLOG = "blog"
SOURCE_TWITTER = "twitter"
SOURCE_WEB = "web"
SOURCE_MANUAL = "manual"

# GitHub 目标子类型
TARGET_REPO = "repo"
TARGET_TREE = "tree"     # 子目录 /tree/{branch}/{path}
TARGET_BLOB = "blob"     # 单文件 /blob/{branch}/{path}
TARGET_ISSUE = "issue"
TARGET_RELEASE = "release"
TARGET_PULL = "pull"


@dataclass
class SourceImage:
    url: str                 # 可直接下载的绝对 URL（GitHub 已转 raw）
    source_path: str = ""    # 在原文中的出处（文件路径或原文 URL）
    alt: str = ""
    kind: str = "image"      # image | diagram | screenshot


@dataclass
class CodeBlock:
    language: str = ""
    code: str = ""
    file_path: str = ""      # GitHub 来源时指向具体文件


@dataclass
class SourceDocument:
    """跨来源统一文档结构。"""

    source_type: str
    original_url: str
    normalized_url: str
    title: str = ""
    author: str = ""
    description: str = ""
    content: str = ""                    # 提取后的正文（Markdown 优先）
    markdown_content: str = ""
    images: list[SourceImage] = field(default_factory=list)
    code_blocks: list[CodeBlock] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    fetched_at: str = ""                 # ISO8601
    fetch_status: str = "fetched"        # fetched | failed | manual_required
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["images"] = [asdict(i) for i in self.images]
        data["code_blocks"] = [asdict(c) for c in self.code_blocks]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> SourceDocument:
        images = [SourceImage(**i) for i in (data.get("images") or [])]
        code_blocks = [CodeBlock(**c) for c in (data.get("code_blocks") or [])]
        return cls(
            source_type=data.get("source_type", ""),
            original_url=data.get("original_url", ""),
            normalized_url=data.get("normalized_url", ""),
            title=data.get("title", ""),
            author=data.get("author", ""),
            description=data.get("description", ""),
            content=data.get("content", ""),
            markdown_content=data.get("markdown_content", ""),
            images=images,
            code_blocks=code_blocks,
            metadata=data.get("metadata") or {},
            fetched_at=data.get("fetched_at", ""),
            fetch_status=data.get("fetch_status", "fetched"),
            warnings=list(data.get("warnings") or []),
        )


class SourceProvider(ABC):
    """来源 Provider 抽象：一种来源一个实现。"""

    source_type: str = "abstract"

    @abstractmethod
    async def inspect(self, url: str) -> dict:
        """轻量探测：识别目标类型与基本信息（供输入框即时反馈）。"""

    @abstractmethod
    async def fetch(self, url: str, *, options: dict | None = None,
                    manual_text: str | None = None) -> SourceDocument:
        """完整抓取与解析。manual_text 非空表示用户手动粘贴正文（降级路径）。"""

    def make_http_client(self, **kwargs) -> SafeHttpClient:
        """Provider 统一经此创建 HTTP 客户端（强制 SSRF 防护）。"""
        return SafeHttpClient(**kwargs)
