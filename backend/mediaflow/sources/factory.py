"""Provider 工厂：按 URL 自动识别或显式指定创建 Provider。

Provider 依赖的业务配置（GitHub Token / Reader / Twitter 凭证）由
SourceService 在调用前注入，工厂保持无状态。
"""

from __future__ import annotations

from mediaflow.core.errors import ValidationError
from mediaflow.sources.base import SOURCE_BLOG, SOURCE_GITHUB, SOURCE_MANUAL, SOURCE_TWITTER, SOURCE_WEB
from mediaflow.sources.blog.provider import (
    BlogProvider,
    GenericWebProvider,
    ReaderConfig,
    WaybackConfig,
)
from mediaflow.sources.github.client import GitHubClient, GitHubConfig
from mediaflow.sources.github.provider import GitHubProvider
from mediaflow.sources.manual import ManualTextProvider
from mediaflow.sources.twitter.provider import TwitterConfig, TwitterProvider
from mediaflow.sources.urls import detect_source_type


def build_provider(
    source_type: str,
    *,
    github: GitHubConfig | None = None,
    reader: ReaderConfig | None = None,
    wayback: WaybackConfig | None = None,
    twitter: TwitterConfig | None = None,
):
    """按来源类型构建 Provider；未识别类型回退为 GenericWebProvider。"""
    if source_type == SOURCE_GITHUB:
        return GitHubProvider(client=GitHubClient(config=github or GitHubConfig()))
    if source_type == SOURCE_BLOG:
        return BlogProvider(reader=reader, wayback=wayback)
    if source_type == SOURCE_TWITTER:
        return TwitterProvider(config=twitter or TwitterConfig())
    if source_type == SOURCE_MANUAL:
        return ManualTextProvider()
    if source_type == SOURCE_WEB:
        return GenericWebProvider(reader=reader, wayback=wayback)
    raise ValidationError(f"未知来源类型: {source_type}")


def detect_and_build(url: str, **kwargs):
    """URL 自动识别 + 构建对应 Provider。"""
    return build_provider(detect_source_type(url), **kwargs)
