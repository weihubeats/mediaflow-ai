"""Prompt 管理（第七节 + 模板版本管理）：模板文件 + 数据库覆盖 + 版本记录。

- 模板文件在 mediaflow/prompts/*.j2（源码唯一的系统模板来源）；
- 数据库 override：prompt_templates 表，编辑走 API，version 自增；
- 版本历史：prompt_template_versions 表；
- render() 返回 (渲染文本, 版本标识)，StageRun 记录每次实际使用的版本。

系统模板版本管理（迁移 0021）：
- 系统行（source=system）记录 baseline_hash（最后一次与 .j2 对齐的文件 hash）；
  当且仅当 baseline_hash 非空、DB 内容仍等于该基线、且 .j2 已变化时自动升级。
- 用户在线编辑（PUT /prompts/{key}）标记 is_user_modified=True，自动升级永不覆盖；
  需显式 POST /prompts/{key}/sync-from-file 才交还系统管理。
- 历史行 baseline_hash='' 属于 legacy：无法判断来源，永不自动覆盖，状态查询会
  提示 legacy_baseline_missing，需一次性显式同步后才纳入自动管理。
- 任何同步异常都被吞掉并降级为「继续使用当前生效内容」，不影响文章生成。
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jinja2
import jinja2.meta
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.models.pipeline import PromptTemplate, PromptTemplateVersion
from mediaflow.models.setting import Setting
from mediaflow.pipeline.prompt_catalog import template_meta

logger = logging.getLogger(__name__)

# 与 pipeline/author_style_context.py 的 AUTHOR_STYLE_CONTEXT_MARKER 保持一致。
# 此处内联字面量而非 import，避免 style.deai → pipeline.prompts 的循环导入。
AUTHOR_STYLE_CONTEXT_MARKER = "【作者风格统一约束"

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

# 模板来源与同步状态
SOURCE_SYSTEM = "system"
SOURCE_USER = "user"

# 版本记录修改来源（prompt_template_versions.source，迁移 0023）
VERSION_SOURCE_SYSTEM = "system"      # 首次初始化 / 系统自动升级 / 显式从本地文件同步
VERSION_SOURCE_USER = "user"          # 用户在线编辑保存
VERSION_SOURCE_ROLLBACK = "rollback"  # 回滚到指定历史版本
VERSION_SOURCE_LEGACY = "legacy"      # 迁移前的历史版本，来源不可判定

# Jinja2 内置全局名，不属于模板业务变量
_JINJA_BUILTINS = frozenset(
    {"range", "dict", "lipsum", "cycler", "joiner", "namespace", "loop", "self", "super"}
)

# 同步策略状态（provenance.sync_status）
SYNC_SYSTEM_SYNCED = "synced"                       # DB 内容 == 基线 == 文件
SYNC_SYSTEM_UPDATE_AVAILABLE = "system_update_available"  # 系统模板有新版本，可自动更新
SYNC_USER_MODIFIED = "user_modified"                # 用户改过且文件未变
SYNC_USER_MODIFIED_UPDATE_AVAILABLE = "user_modified_update_available"  # 用户改过且文件有新版
SYNC_LEGACY_BASELINE_MISSING = "legacy_baseline_missing"  # 历史行，需一次性显式同步
SYNC_FILE_MISSING = "file_missing"
SYNC_DB_NOT_SEEDED = "db_not_seeded"
SYNC_SYSTEM_DIRTY = "system_dirty"                  # 系统行但 DB 内容 ≠ 基线（保护，不覆盖）


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()[:16]


def _full_hash(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def _iso_utc(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.replace(microsecond=0).isoformat() + "Z"


def normalize_style_rules(rules: str) -> str:
    return (rules or "").strip()


def _inject_author_style_block(rendered: str, block: str) -> str:
    """把统一作者风格块插到阶段标记行之后；无阶段标记时插到最前面。

    仅用于渲染期兜底（旧 DB 模板无占位符），模板本身已渲染同名标记时不会调用。
    """
    lines = rendered.split("\n")
    insert_at = 1 if lines and lines[0].startswith("[mediaflow-stage:") else 0
    return "\n".join(
        [*lines[:insert_at], "", block.strip(), "", *lines[insert_at:]]
    ).strip()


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

    def _file_info(self, key: str) -> dict[str, Any]:
        path = PROMPTS_DIR / f"{key}.j2"
        if not path.is_file():
            return {
                "content": None,
                "exists": False,
                "hash": "",
                "full_hash": "",
                "modified_at": "",
                "mtime": None,
            }
        content = path.read_text(encoding="utf-8")
        stat = path.stat()
        mtime = datetime.fromtimestamp(stat.st_mtime, UTC).replace(tzinfo=None)
        return {
            "content": content,
            "exists": True,
            "hash": _content_hash(content),
            "full_hash": _full_hash(content),
            "modified_at": _iso_utc(mtime),
            "mtime": mtime,
        }

    def _file_content(self, key: str) -> str | None:
        return self._file_info(key)["content"]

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

    async def provenance(self, key: str) -> dict[str, Any]:
        """返回模板文件版本与数据库生效版本的对照（不自动 seed）。

        关键语义：render/resolve_content 始终 DB 优先。若用户直接修改 .j2 文件，
        数据库旧内容仍然生效；这里显式暴露 db_overrides_file / sync_status，
        让 StageRun 与 Prompt API 能区分「文件是什么」和「实际用了什么」。
        """
        file_info = self._file_info(key)
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
        db_content = row.content if row is not None else ""
        db_hash = (row.content_hash if row is not None else "") or (
            _content_hash(db_content) if db_content else ""
        )
        db_version = int(row.version) if row is not None else 0
        db_updated = row.updated_at if row is not None else None
        file_hash = file_info["hash"]
        file_exists = bool(file_info["exists"])
        active_source = "database" if row is not None else ("file" if file_exists else "")
        active_hash = db_hash if row is not None else file_hash
        active_full_hash = (
            _full_hash(db_content) if row is not None
            else (file_info["full_hash"] if file_exists else "")
        )
        if row is not None and not file_exists:
            sync_status = "file_missing"
        elif row is None:
            sync_status = "db_not_seeded"
        elif file_hash == db_hash:
            sync_status = "synced"
        elif file_info["mtime"] is not None and db_updated is not None and file_info["mtime"] > db_updated:
            sync_status = "file_changed_after_db"
        else:
            sync_status = "db_overrides_file"
        database_overrides_file = bool(row is not None and file_exists and file_hash != db_hash)
        lifecycle = self._template_lifecycle(row, file_hash, file_exists)
        warning = ""
        if database_overrides_file:
            warning = (
                f"Prompt 文件 {key}.j2 ({file_hash[:12]}) 与数据库生效版本 v{db_version} "
                f"({db_hash[:12]}) 不一致；当前实际使用数据库版本，修改 .j2 暂不生效，"
                "请通过 Prompt API 保存或显式执行 sync_from_file"
            )
        elif sync_status == "file_missing":
            warning = f"Prompt 文件 {key}.j2 不存在，当前仅使用数据库版本 v{db_version}"
        if lifecycle["template_status"] == SYNC_LEGACY_BASELINE_MISSING:
            warning = (
                f"Prompt {key}.j2 的数据库行缺少同步基线（历史数据，来源不可判定），"
                "不会被自动更新；确认无用户自定义后请显式执行 sync-from-file 纳入系统管理"
            )
        elif lifecycle["template_status"] == SYNC_USER_MODIFIED_UPDATE_AVAILABLE:
            warning = (
                f"Prompt {key}.j2 有新版本 ({file_hash[:12]})，但该模板已被用户修改，"
                "自动更新已跳过；请查看差异后手动同步（sync-from-file）"
            )
        return {
            **lifecycle,
            "key": key,
            "template_key": key,
            "active_source": active_source,
            "active_hash": active_hash,
            "active_full_hash": active_full_hash,
            "active_version": (
                f"{key}@{active_hash[:12]}" + (f":dbv{db_version}" if db_version else "")
            ),
            "effective_version": (
                f"{key}@{active_hash[:12]}" + (f":dbv{db_version}" if db_version else "")
            ),
            "db_version": db_version,
            "db_hash": db_hash,
            "db_content_hash": db_hash,
            "db_updated_at": _iso_utc(db_updated),
            "file_hash": file_hash,
            "file_content_hash": file_hash,
            "file_full_hash": file_info["full_hash"],
            "file_version": f"file@{file_hash[:12]}" if file_hash else "",
            "file_modified_at": file_info["modified_at"],
            "file_exists": file_exists,
            "sync_status": sync_status,
            "has_sync_diff": sync_status != "synced",
            "database_overrides_file": database_overrides_file,
            "file_changed_after_db": sync_status == "file_changed_after_db",
            "warning": warning,
        }

    def _template_lifecycle(
        self, row: PromptTemplate | None, file_hash: str, file_exists: bool
    ) -> dict[str, Any]:
        """确定性计算模板生命周期状态（不改 DB）。

        优先级：legacy 无基线 > 用户修改 > 系统过期 > 已同步。
        user 与 system_dirty 都不属于「可自动更新」——任何非基线来源的内容都不被覆盖。
        """
        if row is None:
            return {
                "source": SOURCE_SYSTEM if file_exists else "",
                "baseline_hash": "",
                "is_user_modified": False,
                "synced_at": "",
                "template_status": SYNC_DB_NOT_SEEDED if file_exists else SYNC_FILE_MISSING,
                "update_available": False,
                "auto_update_allowed": False,
            }
        baseline = str(row.baseline_hash or "")
        source = str(row.source or SOURCE_SYSTEM)
        user_modified = bool(row.is_user_modified) or source == SOURCE_USER
        update_available = bool(file_exists and file_hash and file_hash != baseline)
        if user_modified:
            status = (
                SYNC_USER_MODIFIED_UPDATE_AVAILABLE if update_available
                else SYNC_USER_MODIFIED
            )
            auto_update = False
        elif not baseline:
            # 历史行：既非显式用户修改也无基线，保守处理，禁止自动覆盖。
            status = SYNC_LEGACY_BASELINE_MISSING if file_exists else SYNC_FILE_MISSING
            auto_update = False
        elif not file_exists:
            status, auto_update = SYNC_FILE_MISSING, False
        elif row.content_hash != baseline:
            # DB 内容偏离基线且未标记用户修改：宁可不动，提示人工核对。
            status, auto_update = SYNC_SYSTEM_DIRTY, False
        elif update_available:
            status, auto_update = SYNC_SYSTEM_UPDATE_AVAILABLE, True
        else:
            status, auto_update = SYNC_SYSTEM_SYNCED, False
        return {
            "source": source,
            "baseline_hash": baseline,
            "is_user_modified": user_modified,
            "synced_at": _iso_utc(row.synced_at),
            "template_status": status,
            "update_available": update_available,
            "auto_update_allowed": auto_update,
        }

    async def sync_from_file(self, key: str) -> dict:
        """把当前 .j2 文件内容写入数据库（显式操作，兼容原有调用签名）。

        这是「查看差异后手动同步」的执行入口：无论当前行是 user/legacy/system，
        都显式交还系统管理（source=system / is_user_modified=False / baseline_hash=文件 hash）。
        自动更新路径绝不调用本方法。
        """
        file_content = self._file_content(key)
        if file_content is None:
            raise KeyError(f"Prompt 模板不存在: {key}")
        result = await self.save(
            key,
            file_content,
            source=SOURCE_SYSTEM,
            force=True,
            version_source=VERSION_SOURCE_SYSTEM,
            note="从本地 .j2 文件同步",
        )
        provenance = await self.provenance(key)
        return {**result, **provenance}

    async def _ensure_seeded(self, key: str) -> None:
        """首次访问时把文件内容写入 DB 作为基线（幂等，容忍并发首访）。

        只做「DB 不存在→新增模板自动初始化」；已存在的过期/用户模板一律不在此覆盖，
        避免每次 render 无条件写库。
        """
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
            if row is not None:
                return
        file_content = self._file_content(key)
        if file_content is None:
            return
        try:
            await self.save(
                key,
                file_content,
                bump_version=False,
                source=SOURCE_SYSTEM,
                version_source=VERSION_SOURCE_SYSTEM,
                note="首次初始化",
            )
        except IntegrityError:
            # 多个 run 并发首次渲染同一模板时，另一事务已写入基线；
            # 只要 DB 中已存在该模板即视为成功。
            async with self._factory() as session:
                row = await session.get(PromptTemplate, key)
                if row is None:
                    raise

    def extract_variables(self, content: str) -> list[str]:
        """从 Jinja2 模板 AST 静态提取未声明的业务变量名（排序去重）。"""
        if not content:
            return []
        try:
            ast = self._env.parse(content)
            names = jinja2.meta.find_undeclared_variables(ast)
        except jinja2.TemplateSyntaxError:
            return []
        return sorted(name for name in names if name not in _JINJA_BUILTINS)

    def validate_template(self, content: str) -> dict:
        """Jinja2 语法校验 + 变量提取（保存前调用，不写库）。"""
        content = content or ""
        lines = content.count("\n") + 1 if content else 0
        if not content.strip():
            return {
                "valid": False,
                "error": "模板内容不能为空",
                "variables": [],
                "lines": lines,
                "chars": len(content),
            }
        try:
            ast = self._env.parse(content)
            # 编译一次，捕获 parse 之外可能出现的语法问题
            self._env.from_string(content)
        except jinja2.TemplateSyntaxError as exc:
            return {
                "valid": False,
                "error": f"模板语法错误: {exc}",
                "variables": [],
                "lines": lines,
                "chars": len(content),
            }
        names = jinja2.meta.find_undeclared_variables(ast)
        variables = sorted(name for name in names if name not in _JINJA_BUILTINS)
        return {
            "valid": True,
            "error": "",
            "variables": variables,
            "lines": lines,
            "chars": len(content),
        }

    async def save(
        self,
        key: str,
        content: str,
        *,
        bump_version: bool = True,
        source: str = SOURCE_USER,
        force: bool = False,
        version_source: str | None = None,
        note: str = "",
    ) -> dict:
        """写入模板。source=system 表示与 .j2 对齐（刷新基线）；默认 user 表示在线编辑。

        force 仅允许把 legacy/user 行显式交还系统管理；自动同步路径永不传 force。
        每次内容变化都会新增一条 PromptTemplateVersion（不覆盖历史版本）。
        """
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

        now_hash = _content_hash(content)
        is_system = source == SOURCE_SYSTEM
        resolved_version_source = version_source or (
            VERSION_SOURCE_SYSTEM if is_system else VERSION_SOURCE_USER
        )
        now = datetime.now(UTC).replace(tzinfo=None)
        changed = False
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
            if row is None:
                row = PromptTemplate(
                    key=key,
                    content=content,
                    version=1,
                    content_hash=now_hash,
                    source=SOURCE_SYSTEM if is_system else SOURCE_USER,
                    baseline_hash=now_hash if is_system else "",
                    is_user_modified=not is_system,
                    synced_at=now if is_system else None,
                )
                version = 1
                changed = True
            elif row.content_hash != now_hash:
                changed = True
                if bump_version:
                    row.version += 1
                row.content = content
                row.content_hash = now_hash
                version = row.version
            else:
                version = row.version  # 内容未变：不升版、不重复写版本记录
                if not is_system:
                    # 在线保存但内容与 DB 完全一致：不标记用户修改、不产生重复版本
                    return {
                        "key": key,
                        "version": version,
                        "content_hash": now_hash,
                        "changed": False,
                    }
            # 来源/基线只在显式同步（system）时更新；在线编辑保留原基线以便展示差异。
            if is_system:
                if force or not bool(row.is_user_modified) or not str(row.baseline_hash or ""):
                    row.source = SOURCE_SYSTEM
                    row.is_user_modified = False
                    row.baseline_hash = now_hash
                    row.synced_at = now
                else:
                    # 未 force 的用户修改行不应从这里被静默接管（sync_from_file 会传 force）。
                    raise ValueError(f"模板 {key} 已被用户修改，需 force=True 才能交还系统管理")
            elif changed:
                row.source = SOURCE_USER
                row.is_user_modified = True
                row.synced_at = None
            session.add(row)
            if changed:
                session.add(
                    PromptTemplateVersion(
                        key=key,
                        version=version,
                        content=content,
                        source=resolved_version_source,
                        note=note[:255],
                    )
                )
            await session.commit()
        return {
            "key": key,
            "version": version,
            "content_hash": now_hash,
            "changed": changed,
        }

    async def versions(self, key: str) -> list[dict]:
        from sqlalchemy import select

        async with self._factory() as session:
            current = await session.get(PromptTemplate, key)
            current_version = int(current.version) if current is not None else 0
            rows = (
                await session.execute(
                    select(PromptTemplateVersion)
                    .where(PromptTemplateVersion.key == key)
                    .order_by(PromptTemplateVersion.version.desc())
                )
            ).scalars().all()
        return [
            {
                "version": r.version,
                "created_at": r.created_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "content": r.content,
                "source": r.source or VERSION_SOURCE_LEGACY,
                "note": r.note or "",
                "content_hash": _content_hash(r.content),
                "chars": len(r.content),
                "is_current": r.version == current_version,
            }
            for r in rows
        ]

    async def version_diff(self, key: str, from_version: int, to_version: int) -> dict:
        """两个历史版本之间的 unified diff（不写库）。"""
        from sqlalchemy import select

        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(PromptTemplateVersion).where(
                        PromptTemplateVersion.key == key,
                        PromptTemplateVersion.version.in_([from_version, to_version]),
                    )
                )
            ).scalars().all()
        by_version: dict[int, PromptTemplateVersion] = {}
        for row in rows:
            by_version.setdefault(row.version, row)
        if from_version not in by_version:
            raise KeyError(f"Prompt 版本不存在: {key} v{from_version}")
        if to_version not in by_version:
            raise KeyError(f"Prompt 版本不存在: {key} v{to_version}")
        from_content = by_version[from_version].content
        to_content = by_version[to_version].content
        diff = difflib.unified_diff(
            from_content.splitlines(),
            to_content.splitlines(),
            fromfile=f"{key}:v{from_version}",
            tofile=f"{key}:v{to_version}",
            lineterm="",
        )
        return {
            "key": key,
            "from_version": from_version,
            "to_version": to_version,
            "from_content_hash": _content_hash(from_content),
            "to_content_hash": _content_hash(to_content),
            "identical": from_content == to_content,
            "diff": "\n".join(diff),
        }

    async def restore_version(self, key: str, version: int) -> dict:
        """恢复指定历史版本：基于历史内容生成新版本，绝不覆盖/删除历史记录。"""
        from sqlalchemy import select

        async with self._factory() as session:
            target = (
                await session.execute(
                    select(PromptTemplateVersion)
                    .where(
                        PromptTemplateVersion.key == key,
                        PromptTemplateVersion.version == version,
                    )
                    .order_by(PromptTemplateVersion.created_at.desc())
                )
            ).scalars().first()
        if target is None:
            raise KeyError(f"Prompt 版本不存在: {key} v{version}")
        result = await self.save(
            key,
            target.content,
            source=SOURCE_USER,
            version_source=VERSION_SOURCE_ROLLBACK,
            note=f"回滚到 v{version}",
        )
        provenance = await self.provenance(key)
        return {**result, "restored_from": version, **provenance}

    def _template_diff(self, db_content: str, file_content: str, key: str) -> str:
        """生成 DB→文件的 unified diff（供管理页查看差异，最多 120 行）。"""
        if db_content == file_content:
            return ""
        diff = difflib.unified_diff(
            (db_content or "").splitlines(),
            (file_content or "").splitlines(),
            fromfile=f"db:{key}.j2",
            tofile=f"file:{key}.j2",
            lineterm="",
        )
        return "\n".join(list(diff)[:120])

    async def sync_status(self, key: str) -> dict:
        """单模板同步状态（含 DB↔文件差异），供管理页展示；不写 DB。"""
        prov = await self.provenance(key)
        file_content = self._file_content(key) or ""
        row_content = ""
        async with self._factory() as session:
            row = await session.get(PromptTemplate, key)
            if row is not None:
                row_content = row.content
        return {
            **prov,
            "diff": self._template_diff(row_content, file_content, key),
            "file_content": file_content,
            "db_content": row_content,
            "variables": self.extract_variables(row_content),
            "file_variables": self.extract_variables(file_content),
        }

    async def sync_system_templates(self, *, force_legacy: bool = False) -> dict:
        """启动/手动触发的系统模板对齐。

        - 新增模板（DB 无行）：自动初始化；
        - 系统模板（未用户修改且内容==基线）且 .j2 有新版：自动升级；
        - 用户修改 / system_dirty：一律跳过，仅报告，等待显式 sync-from-file；
        - legacy 无基线：默认跳过（来源不可判定）；管理员确认无自定义后可传
          force_legacy=True 一次性纳入系统管理（等价逐条 sync-from-file）；
        - 单模板失败不阻断整体，也不影响生成（生成继续用当前 DB 内容）。
        """
        report: dict[str, Any] = {
            "scanned": 0,
            "seeded": [],
            "auto_updated": [],
            "skipped_user_modified": [],
            "skipped_legacy": [],
            "skipped_dirty": [],
            "unchanged": [],
            "file_missing": [],
            "errors": [],
        }
        try:
            keys = sorted(p.stem for p in PROMPTS_DIR.glob("*.j2"))
        except Exception as exc:  # noqa: BLE001 目录不可读不阻断启动
            report["errors"].append({"key": "*", "error": str(exc)})
            return report
        for key in keys:
            report["scanned"] += 1
            try:
                info = self._file_info(key)
                if not info["exists"]:
                    report["file_missing"].append(key)
                    continue
                async with self._factory() as session:
                    row = await session.get(PromptTemplate, key)
                if row is None:
                    await self.save(
                        key,
                        info["content"],
                        bump_version=False,
                        source=SOURCE_SYSTEM,
                        version_source=VERSION_SOURCE_SYSTEM,
                        note="首次初始化",
                    )
                    report["seeded"].append(key)
                    continue
                life = self._template_lifecycle(row, info["hash"], True)
                status = life["template_status"]
                if status == SYNC_SYSTEM_UPDATE_AVAILABLE:
                    await self.save(
                        key,
                        info["content"],
                        source=SOURCE_SYSTEM,
                        version_source=VERSION_SOURCE_SYSTEM,
                        note="系统模板自动升级",
                    )
                    report["auto_updated"].append(key)
                elif status in (SYNC_USER_MODIFIED, SYNC_USER_MODIFIED_UPDATE_AVAILABLE):
                    report["skipped_user_modified"].append(key)
                elif status == SYNC_LEGACY_BASELINE_MISSING:
                    if force_legacy:
                        await self.save(
                            key,
                            info["content"],
                            source=SOURCE_SYSTEM,
                            force=True,
                            version_source=VERSION_SOURCE_SYSTEM,
                            note="legacy 基线显式纳入系统管理",
                        )
                        report["auto_updated"].append(key)
                    else:
                        report["skipped_legacy"].append(key)
                elif status == SYNC_SYSTEM_DIRTY:
                    report["skipped_dirty"].append(key)
                elif status == SYNC_SYSTEM_SYNCED:
                    report["unchanged"].append(key)
                else:
                    report["file_missing"].append(key)
            except Exception as exc:  # noqa: BLE001 单模板失败隔离
                report["errors"].append({"key": key, "error": str(exc)})
        return report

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
        rendered = rendered.strip()
        # 统一作者风格上下文的渲染期兜底：
        # 旧数据库模板（尤其 deai）可能不含 {{ author_style_context }} 占位符，
        # 且 legacy 行默认不自动同步。只要调用方传入了非空上下文且模板里没有该标记，
        # 就在阶段标记行之后注入同一份文本，避免「传了变量但模板不渲染」导致风格丢失。
        # 这不会覆盖/改写数据库模板，也不影响未传该变量的普通渲染。
        author_style = str(merged.get("author_style_context") or "")
        if author_style and AUTHOR_STYLE_CONTEXT_MARKER not in rendered:
            rendered = _inject_author_style_block(rendered, author_style)
        version_label = f"{key}@{content_hash[:12]}" + (f":dbv{db_version}" if db_version else "")
        return rendered, version_label

    async def debug_render(
        self,
        key: str,
        variables: dict[str, Any] | None = None,
        *,
        style_rules: str | None = None,
        style_context: str | None = None,
    ) -> dict[str, Any]:
        """测试渲染（Task 2）：纯本地 Jinja2 渲染，不调用模型、不写库。

        与 render() 同口径：DB 优先取生效模板；自动注入 style_rules / style_context；
        使用 ChainableUndefined；结果 strip；缺失 author_style_context 标记时做同样的
        兜底注入。返回原始模板、变量实际值/类型/长度、最终渲染结果、渲染错误、
        Prompt 版本与变量注入检查（缺失 / 为空 / 未引用 / 截断 / 未使用 / 调用点缺口）。
        """
        from mediaflow.pipeline.prompt_variables import (
            evaluate_injection,
            sample_variables,
            template_variable_meta,
        )

        content, db_version, content_hash = await self.resolve_content(key)
        prov = await self.provenance(key)
        if variables is None:
            provided: dict[str, Any] = sample_variables(key)
            used_sample_defaults = True
        else:
            provided = {str(name): value for name, value in variables.items()}
            used_sample_defaults = False

        merged = dict(provided)
        resolved_rules = normalize_style_rules(
            style_rules if style_rules is not None else str(merged.get("style_rules") or "")
        )
        merged["style_rules"] = resolved_rules
        resolved_context = (
            style_context if style_context is not None else str(merged.get("style_context") or "")
        )
        merged["style_context"] = resolved_context

        template_refs = self.extract_variables(content)
        rendered: str | None = None
        render_error: dict[str, str] | None = None
        author_style_fallback = False
        try:
            env = self._env.overlay(undefined=jinja2.ChainableUndefined)
            text = env.from_string(content).render(**merged)
            text = text.strip()
            author_style = str(merged.get("author_style_context") or "")
            if author_style and AUTHOR_STYLE_CONTEXT_MARKER not in text:
                text = _inject_author_style_block(text, author_style)
                author_style_fallback = True
            rendered = text
        except jinja2.TemplateSyntaxError as exc:
            render_error = {"type": "syntax_error", "message": f"模板语法错误: {exc}"}
        except jinja2.exceptions.TemplateError as exc:
            render_error = {
                "type": "runtime_error",
                "message": f"{exc.__class__.__name__}: {exc}",
            }
        except Exception as exc:  # noqa: BLE001
            render_error = {
                "type": "runtime_error",
                "message": f"{exc.__class__.__name__}: {exc}",
            }

        evaluation = evaluate_injection(
            key,
            template_refs,
            provided,
            merged,
            fallback_variables={"author_style_context"} if author_style_fallback else None,
        )
        version_label = f"{key}@{content_hash[:12]}" + (f":dbv{db_version}" if db_version else "")
        meta = template_variable_meta(key)
        return {
            "key": key,
            "template_content": content,
            "template_chars": len(content),
            "template_version": version_label,
            "content_hash": content_hash,
            "db_version": db_version,
            "active_source": prov.get("active_source"),
            "effective_version": prov.get("effective_version"),
            "sync_status": prov.get("sync_status"),
            "test_render": True,
            "model_called": False,
            "disclaimer": "测试渲染仅执行本地 Jinja2 模板渲染，不会调用任何模型，也不产生 Token 费用。",
            "used_sample_defaults": used_sample_defaults,
            "variables_input": provided,
            "style_rules_effective": resolved_rules,
            "style_context_effective": resolved_context,
            "rendered": rendered,
            "rendered_chars": len(rendered) if rendered is not None else 0,
            "author_style_fallback_injected": author_style_fallback,
            "render_error": render_error,
            "template_variables": template_refs,
            "variable_rows": evaluation["rows"],
            "checks": evaluation["checks"],
            "call_sites": evaluation["call_sites"],
            "warnings": evaluation["warnings"],
            "catalog_known": evaluation["catalog_known"],
            "catalog_variables": meta["variables"],
        }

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
        """全部模板（文件 + DB 实际生效版本 + 同步状态 + 分类/变量/调用阶段元数据）。"""
        keys = sorted(p.stem for p in PROMPTS_DIR.glob("*.j2"))
        result = []
        for key in keys:
            file_info = self._file_info(key)
            file_content = file_info["content"] or ""
            content, db_version, content_hash = await self.resolve_content(key)
            prov = await self.provenance(key)
            meta = template_meta(key)
            active_source = prov["active_source"]
            result.append({
                "key": key,
                "name": meta["name"],
                "category": meta["category"],
                "category_label": meta["category_label"],
                "description": meta["description"],
                "stages": meta["stages"],
                "variables": self.extract_variables(content),
                "chars": len(content),
                "lines": content.count("\n") + 1 if content else 0,
                "version": db_version,
                "content_hash": content_hash,
                "is_overridden": db_version > 0,
                "content": content,
                "file_chars": len(file_content),
                "file_content": file_content,
                "file_hash": prov["file_hash"],
                "file_content_hash": prov["file_content_hash"],
                "file_version": prov["file_version"],
                "file_modified_at": prov["file_modified_at"],
                "file_exists": prov["file_exists"],
                "db_version": prov["db_version"],
                "db_content_hash": prov["db_content_hash"],
                "db_updated_at": prov["db_updated_at"],
                "active_source": active_source,
                "active_hash": prov["active_hash"],
                "active_full_hash": prov["active_full_hash"],
                "active_version": prov["active_version"],
                "effective_version": prov["effective_version"],
                "sync_status": prov["sync_status"],
                "has_sync_diff": prov["has_sync_diff"],
                "database_overrides_file": prov["database_overrides_file"],
                "file_changed_after_db": prov["file_changed_after_db"],
                "last_modified_at": (
                    prov["db_updated_at"]
                    if active_source == "database"
                    else prov["file_modified_at"]
                ),
                "source": prov["source"],
                "baseline_hash": prov["baseline_hash"],
                "is_user_modified": prov["is_user_modified"],
                "synced_at": prov["synced_at"],
                "template_status": prov["template_status"],
                "update_available": prov["update_available"],
                "auto_update_allowed": prov["auto_update_allowed"],
                "warning": prov["warning"],
            })
        return result

    async def prompt_provenance_summary(self) -> dict:
        templates = await self.list_templates()
        stale = [t["key"] for t in templates if t["database_overrides_file"]]
        by_status: dict[str, list[str]] = {}
        for item in templates:
            by_status.setdefault(item["template_status"], []).append(item["key"])
        attention = [
            t["key"] for t in templates
            if t["template_status"] in (
                SYNC_USER_MODIFIED_UPDATE_AVAILABLE,
                SYNC_LEGACY_BASELINE_MISSING,
                SYNC_SYSTEM_DIRTY,
            )
        ]
        return {
            "templates_total": len(templates),
            "database_overrides_file_keys": stale,
            "synced": len([t for t in templates if t["sync_status"] == "synced"]),
            "needs_attention": attention,
            "by_template_status": by_status,
            "auto_update_candidates": by_status.get(SYNC_SYSTEM_UPDATE_AVAILABLE, []),
        }
