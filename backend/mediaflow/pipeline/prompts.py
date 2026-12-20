"""Prompt 管理（第七节）：模板文件 + 数据库覆盖 + 版本记录。

- 模板文件在 mediaflow/prompts/*.j2（首次读取即入库作为 v1 基线）；
- 数据库 override：prompt_templates 表，编辑走 API，version 自增；
- 版本历史：prompt_template_versions 表；
- render() 返回 (渲染文本, 版本标识)，StageRun 记录每次实际使用的版本。
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

import jinja2
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.models.pipeline import PromptTemplate, PromptTemplateVersion
from mediaflow.models.setting import Setting

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

# 写作阶段的模式 → 模板 key 映射（article=creative 默认，faithful/technical/summary 独立模板）
WRITING_TEMPLATE_BY_MODE = {
    "creative": "article",
    "faithful": "faithful",
    "technical": "technical",
    "summary": "summary",
}

# 设置表里的 key
SETTING_STYLE = "style"

DEFAULT_SETTINGS_STYLE = {"rules": ""}


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()[:16]


def normalize_style_rules(rules: str) -> str:
    return (rules or "").strip()


class PromptManager:
    """模板渲染与版本管理（读写均走短事务）。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._factory = session_factory
        self._env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(PROMPTS_DIR),
            keep_trailing_newline=True,
            undefined=jinja2.StrictUndefined,
        )
        # 中文 Prompt 中直接输出可读 JSON（Jinja 默认 tojson 会把中文转成 \uXXXX，
        # 既增加 Prompt 长度又降低模型对中文任务/源码证据的理解）。
        self._env.filters["tojson"] = lambda value, indent=None: json.dumps(
            value, ensure_ascii=False, indent=indent
        )

    # ---- 模板内容解析（文件基线 + DB 覆盖） ----

    def _file_content(self, key: str) -> str | None:
        path = PROMPTS_DIR / f"{key}.j2"
        if path.is_file():
            return path.read_text(encoding="utf-8")
        return None

    async def resolve_content(self, key: str) -> tuple[str, int, str]:
        """返回 (模板内容, DB 版本号, 内容 hash)。DB 覆盖优先，文件为基线。"""
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
            if row is not None:
                return row.content, row.version, row.content_hash
        file_content = self._file_content(key)
        if file_content is None:
            raise KeyError(f"Prompt 模板不存在: {key}")
        return file_content, 0, _content_hash(file_content)

    async def _ensure_seeded(self, key: str) -> None:
        """首次访问时把文件内容写入 DB 作为 v1 基线（幂等，容忍并发首访）。"""
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
            if row is not None:
                return
        file_content = self._file_content(key)
        if file_content is None:
            return
        try:
            await self.save(key, file_content, bump_version=False)
        except IntegrityError:
            # 多个 run 并发首次渲染同一模板时，另一事务已写入基线；
            # 只要 DB 中已存在该模板即视为成功。
            async with self._factory() as session:
                row = await session.get(PromptTemplate, key)
                if row is None:
                    raise

    async def save(self, key: str, content: str, *, bump_version: bool = True) -> dict:
        if not content.strip():
            from mediaflow.core.errors import ValidationError

            raise ValidationError("模板内容不能为空")
        # 校验模板语法（用 ChainableUndefined 渲染：缺变量由渲染期兜底，tojson 缺变量可能抛 TypeError）
        try:
            jinja2.Template(content, undefined=jinja2.ChainableUndefined).render()
        except jinja2.TemplateSyntaxError as exc:
            from mediaflow.core.errors import ValidationError

            raise ValidationError(f"模板语法错误: {exc}") from exc
        except (jinja2.exceptions.UndefinedError, TypeError, ValueError):
            pass  # 变量缺失在渲染期兜底，语法本身 OK

        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
            now_hash = _content_hash(content)
            if row is None:
                row = PromptTemplate(key=key, content=content, version=1, content_hash=now_hash)
                version = 1
            elif bump_version and row.content_hash != now_hash:
                row.version += 1
                row.content = content
                row.content_hash = now_hash
                version = row.version
            else:
                version = row.version  # 内容未变或显式不升版
                if not bump_version:
                    row.content = content
                    row.content_hash = now_hash
            session.add(row)
            session.add(
                PromptTemplateVersion(key=key, version=version, content=content)
            )
            await session.commit()
        return {"key": key, "version": version, "content_hash": now_hash}

    async def versions(self, key: str) -> list[dict]:
        from sqlalchemy import select

        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(PromptTemplateVersion)
                    .where(PromptTemplateVersion.key == key)
                    .order_by(PromptTemplateVersion.version.desc())
                )
            ).scalars().all()
        return [
            {"version": r.version, "created_at": r.created_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
             "content": r.content}
            for r in rows
        ]

    # ---- 渲染 ----

    async def render(
        self,
        key: str,
        variables: dict[str, Any],
        *,
        style_rules: str = "",
        style_context: str = "",
    ) -> tuple[str, str]:
        """渲染模板，返回 (prompt 文本, 版本标识 "key@hash[:dbv]")。

        variables 里自动注入 style_rules（个人风格规则，第七节）与
        style_context（结构化作者风格上下文，Phase 1/2）。
        """
        await self._ensure_seeded(key)
        content, db_version, content_hash = await self.resolve_content(key)
        merged = dict(variables)
        resolved_rules = normalize_style_rules(style_rules)
        if not resolved_rules:
            resolved_rules = normalize_style_rules(str(merged.get("style_rules") or ""))
        merged["style_rules"] = resolved_rules
        merged["style_context"] = style_context or str(merged.get("style_context") or "")
        try:
            env = self._env.overlay(undefined=jinja2.ChainableUndefined)
            rendered = env.from_string(content).render(**merged)
        except jinja2.TemplateSyntaxError as exc:
            from mediaflow.core.errors import ValidationError

            raise ValidationError(f"模板 {key} 渲染失败: {exc}") from exc
        version_label = f"{key}@{content_hash[:12]}" + (f":dbv{db_version}" if db_version else "")
        return rendered.strip(), version_label

    async def writing_template_key(self, mode: str, article_type: str | None = None) -> str:
        """写作模板选择：faithful/technical/summary 按模式固定；creative 按文章类型路由。"""
        from mediaflow.pipeline.article_types import writing_template_for_type

        if mode == "creative" and article_type:
            template = writing_template_for_type(article_type)
            if template:
                return template
        return WRITING_TEMPLATE_BY_MODE.get(mode, "article")

    # ---- 风格规则 ----

    async def style_rules(self) -> str:
        """从设置表读取个人风格规则（第七节：注入个人风格）。"""
        from sqlalchemy import select

        async with self._factory() as session:
            row = (
                await session.execute(select(Setting).where(Setting.key == SETTING_STYLE))
            ).scalar_one_or_none()
        value = (row.value if row else None) or DEFAULT_SETTINGS_STYLE
        return normalize_style_rules(str(value.get("rules") or ""))

    async def save_style_rules(self, rules: str) -> dict:
        from mediaflow.repositories.settings import SqlAlchemySettingRepository

        async with self._factory() as session:
            await SqlAlchemySettingRepository(session).put_value(
                SETTING_STYLE, {"rules": normalize_style_rules(rules)}
            )
            await session.commit()
        return {"rules": normalize_style_rules(rules)}

    # ---- 列表 ----

    async def list_templates(self) -> list[dict]:
        """全部模板（文件 + DB 覆盖状态）。"""
        keys = sorted(p.stem for p in PROMPTS_DIR.glob("*.j2"))
        result = []
        for key in keys:
            file_content = self._file_content(key) or ""
            content, db_version, content_hash = await self.resolve_content(key)
            result.append({
                "key": key,
                "version": db_version,
                "content_hash": content_hash,
                "is_overridden": db_version > 0,
                "content": content,
                "file_chars": len(file_content),
            })
        return result
