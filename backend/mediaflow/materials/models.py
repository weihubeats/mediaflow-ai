"""素材模型（原始输入层，不包含结构化证据）。

素材层与证据层分离：
- MaterialFile/SampledFile 记录「抓取到了什么原始内容、预算怎么花、是否截断」；
- EvidenceItem 才记录「这条内容能作为什么类型的事实引用」。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class MaterialFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    category: str = "source"          # source | test | config | dependency | doc | readme
    role: str = "general"             # entry | core_module | test | config | dependency | doc
    module: str = ""
    language: str = ""
    status: str = "sampled"           # sampled | truncated | skipped
    content: str = ""
    original_size: int = 0            # 目录树中的原始大小（字节）
    original_chars: int = 0           # 原始正文长度（字符，读取后可知）
    allocated_budget: int = 0         # 分配预算（字符）
    fetched_chars: int = 0            # 实际读取大小（字符）
    kept_chars: int = 0               # 最终保留大小（字符）
    truncation_strategy: str = "none"  # none | symbol_selection | head_truncate | skipped
    failure_reason: str = ""
    line_count: int = 0
    symbols: list[dict[str, Any]] = Field(default_factory=list)
    call_edges: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def usable(self) -> bool:
        """只有预算 > 0 且实际采样到非空正文的文件才能进入证据集合。"""
        return (
            self.allocated_budget > 0
            and self.status in ("sampled", "truncated")
            and bool(self.content.strip())
        )


class MaterialSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: str
    title: str = ""
    url: str = ""
    source_type: str = ""
    commit_sha: str = ""
    fetch_status: str = ""
    author: str = ""
    content_chars: int = 0
    file_count: int = 0
    kept_chars: int = 0
    has_repository: bool = False


class MaterialBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_id: str
    title: str = ""
    url: str = ""
    source_type: str = ""
    author: str = ""
    description: str = ""
    commit_sha: str = ""
    branch: str = ""
    collected_at: str = ""
    content: str = ""
    markdown_content: str = ""
    files: list[MaterialFile] = Field(default_factory=list)
    repository: dict[str, Any] = Field(default_factory=dict)
    document: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ManualMaterial(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = ""
    text: str = ""
    collected_at: str = ""


class MaterialCollection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest: list[MaterialSummary] = Field(default_factory=list)
    bundles: list[MaterialBundle] = Field(default_factory=list)
    manual: ManualMaterial | None = None
