"""Pydantic schemas：序列化约定 naive UTC -> ISO8601 带 Z 后缀。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


def iso_z(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


class ArticleListItem(BaseModel):
    id: str
    title: str
    status: str
    tags: list[str]
    current_version_no: int
    created_at: str | None
    updated_at: str | None
    last_version_at: str | None


class ArticleDetail(ArticleListItem):
    content: str


class ArticleCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = ""
    tags: list[str] = []
    status: str = "draft"


class ArticleUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    content: str | None = None
    tags: list[str] | None = None
    status: str | None = None
    expected_updated_at: str | None = None
    expected_version_no: int | None = None


class VersionItem(BaseModel):
    version_no: int
    title: str
    source: str
    note: str | None
    created_at: str | None


class VersionDetail(VersionItem):
    content: str


class AssetItem(BaseModel):
    id: str
    article_id: str | None
    source_id: str | None
    url: str
    relative_path: str
    filename: str
    mime: str
    size_bytes: int
    width: int | None
    height: int | None
    format: str | None
    file_url: str
    created_at: str | None


class AssetDownloadRequest(BaseModel):
    url: str
    article_id: str | None = None


class TaskItem(BaseModel):
    id: str
    type: str
    payload: dict
    status: str
    priority: int
    progress: float
    progress_message: str | None
    attempts: int
    max_attempts: int
    timeout_seconds: int
    last_error: str | None
    next_run_at: str | None
    started_at: str | None
    finished_at: str | None
    result: dict | None
    created_at: str | None
    updated_at: str | None


class TaskLogItem(BaseModel):
    level: str
    message: str
    created_at: str | None


class TopicItem(BaseModel):
    id: str
    source: str
    title: str
    url: str
    metric: int | None
    summary: str | None
    bookmarked: bool = False
    category: str = "other"
    language: str = ""
    hot_score: float = 0
    published_at: str | None = None
    status: str = "new"
    ai_summary: str | None = None
    ai_analysis: dict | None = None
    relevance_score: float | None = None
    source_metadata: dict = {}
    collected_at: str | None


class AIGenerateRequest(BaseModel):
    article_id: str
    instruction: str = Field(min_length=1, max_length=4000)
    mode: str = "create"
    timeout_seconds: int = 300


class AIParagraphRequest(BaseModel):
    selection: str = Field(min_length=1, max_length=12000)
    action: str = "polish"
    article_id: str | None = None
    source_id: str | None = None
    context_before: str = ""
    context_after: str = ""
    tone: str = ""
    instruction: str = ""


class TrendingCollectRequest(BaseModel):
    source: str | None = None


class PublishRequest(BaseModel):
    article_id: str
    platform: str = "markdown"
    format: str = "markdown"
    mark_published: bool = False


class ErrorResponse(BaseModel):
    code: str
    message: str
