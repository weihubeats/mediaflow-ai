"""A/B 实验服务：固定 Base 配置，只改变一个变量，一次生成两个可独立审查的 Run。"""

from __future__ import annotations

import copy
import hashlib
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.ai.factory import build_provider
from mediaflow.core.errors import InvalidStateError, NotFoundError, ValidationError
from mediaflow.db.base import utcnow
from mediaflow.generation.article_types import resolve_article_type
from mediaflow.generation.models import (
    EXPERIMENT_CANCELLED,
    EXPERIMENT_FAILED,
    EXPERIMENT_PARTIAL,
    EXPERIMENT_PENDING,
    EXPERIMENT_RUNNING,
    EXPERIMENT_SUCCEEDED,
    GenerationExperiment,
    GenerationJob,
)
from mediaflow.generation.profiles import (
    author_profile_from_partial,
    merge_author_profile,
)
from mediaflow.generation.prompt_store import PromptStore
from mediaflow.generation.schemas import AuthorProfile
from mediaflow.generation.service import (
    DEFAULT_MODEL_PARAMETERS,
    GenerationService,
    build_task_config,
    normalize_model_parameters,
)
from mediaflow.models.article import Article
from mediaflow.services.settings_service import SETTING_AI, SettingsService

EXPERIMENT_VARIABLES: list[dict[str, Any]] = [
    {
        "key": "article_type",
        "label": "文章类型",
        "description": "同一素材、模型、平台与作者档案，对比不同文章类型",
        "value_type": "string",
    },
    {
        "key": "platform",
        "label": "平台",
        "description": "对比不同目标平台的表达与排版",
        "value_type": "string",
    },
    {
        "key": "model",
        "label": "模型",
        "description": "对比不同模型（其余配置固定）",
        "value_type": "string",
    },
    {
        "key": "model_parameters",
        "label": "模型参数",
        "description": "对比 temperature / max_tokens 等参数",
        "value_type": "object",
    },
    {
        "key": "angle_prompt",
        "label": "Angle Prompt",
        "description": "对比 gen_angle_planning 的不同模板版本或内容",
        "value_type": "string_or_object",
    },
    {
        "key": "author_profile",
        "label": "作者风格",
        "description": "对比不同作者档案（在固定 Base 档案上覆盖）",
        "value_type": "object",
    },
    {
        "key": "custom_instruction",
        "label": "创作要求",
        "description": "对比不同显式创作指令",
        "value_type": "string",
    },
]
_ALLOWED_VARIABLES = {item["key"] for item in EXPERIMENT_VARIABLES}
_FIXED_FIELDS = (
    "source_ids",
    "article_id",
    "manual_title",
    "manual_text",
    "model",
    "model_parameters",
    "article_type",
    "platform",
    "author_profile",
)


def experiment_variable_catalog() -> list[dict[str, Any]]:
    return [dict(item) for item in EXPERIMENT_VARIABLES]


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:  # noqa: BLE001
        return str(value)


def _quality_status(job: GenerationJob | None) -> str:
    if job is None:
        return ""
    artifacts = job.artifacts or {}
    report = artifacts.get("final_quality_gate") if isinstance(artifacts, dict) else None
    if isinstance(report, dict):
        return str(report.get("status") or "")
    return ""


def _job_title(job: GenerationJob | None) -> str:
    if job is None or not isinstance(job.artifacts, dict):
        return ""
    artifacts = job.artifacts
    final = artifacts.get("final_article") or {}
    if isinstance(final, dict) and final.get("title"):
        return str(final.get("title"))
    revision = artifacts.get("editorial_revision") or {}
    if isinstance(revision, dict) and revision.get("title"):
        return str(revision.get("title"))
    outline = artifacts.get("outline_generation") or {}
    return str(outline.get("title") or "") if isinstance(outline, dict) else ""


def _job_words(job: GenerationJob | None) -> int | None:
    if job is None or not isinstance(job.artifacts, dict):
        return None
    final = job.artifacts.get("final_article") or {}
    if isinstance(final, dict) and final.get("word_count") is not None:
        return int(final.get("word_count") or 0)
    return None


def _compute_status(statuses: list[str]) -> str:
    if not statuses:
        return EXPERIMENT_FAILED
    active = [s for s in statuses if s in ("PENDING", "RUNNING")]
    if active:
        return EXPERIMENT_RUNNING if any(s == "RUNNING" for s in active) else EXPERIMENT_PENDING
    if all(s == "SUCCEEDED" for s in statuses):
        return EXPERIMENT_SUCCEEDED
    if any(s == "CANCELLED" for s in statuses) and all(
        s in ("CANCELLED", "FAILED") for s in statuses
    ):
        return EXPERIMENT_CANCELLED
    if all(s in ("FAILED", "CANCELLED") for s in statuses):
        return EXPERIMENT_FAILED
    return EXPERIMENT_PARTIAL


class ExperimentService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        generation_service: GenerationService,
        *,
        settings_service: SettingsService | None = None,
        prompt_store: PromptStore | None = None,
    ):
        self._factory = session_factory
        self._generation = generation_service
        self._settings = settings_service or getattr(generation_service, "_settings", None)
        self._prompts = prompt_store or getattr(generation_service, "_prompts", None)
        if self._prompts is None:
            self._prompts = PromptStore(session_factory)

    # ---- 准备配置 ----

    async def _effective_base(self, raw_base: dict[str, Any]) -> dict[str, Any]:
        task = build_task_config(raw_base)
        base = task.model_dump(mode="json")
        # A/B 的两个 Run 必须产出各自独立的文章：若素材是已有 article_id，先固化为
        # 手动素材快照再清空 article_id，避免两个 Run 写回同一篇文章互相覆盖/冲突。
        source_article_id = str(base.get("article_id") or "").strip()
        if source_article_id:
            async with self._factory() as session:
                article = await session.get(Article, source_article_id)
            if article is None:
                raise ValidationError(f"A/B 素材文章不存在: {source_article_id}")
            if not base.get("source_ids") and not str(base.get("manual_text") or "").strip():
                base["manual_title"] = base.get("manual_title") or article.title
                base["manual_text"] = article.content
            base["article_id"] = None
        try:
            resolved = await self._generation._resolve_config_profile(task)  # noqa: SLF001
            base["author_profile"] = resolved.author_profile.model_dump(mode="json")
        except Exception:  # noqa: BLE001
            pass
        if not str(base.get("model") or "").strip():
            try:
                if self._settings is not None:
                    ai_config = await self._settings.get(SETTING_AI)
                    base["model"] = build_provider(ai_config).model
            except Exception:  # noqa: BLE001 无有效 Key 时保留空值，由实际执行时按当前设置解析
                pass
        params = dict(DEFAULT_MODEL_PARAMETERS)
        params.update(normalize_model_parameters(base.get("model_parameters")))
        base["model_parameters"] = params
        return base

    async def _resolve_angle_prompt(
        self, value: Any, arm_label: str
    ) -> tuple[str, dict[str, Any]]:
        key = "gen_angle_planning"
        content: str | None = None
        version_label = ""
        if isinstance(value, dict):
            key = str(value.get("key") or value.get("prompt_key") or key).strip() or key
            if not key.startswith("gen_"):
                raise ValidationError(f"angle_prompt.key 只支持 gen_* Prompt: {key}")
            raw_content = value.get("content")
            raw_version = value.get("version")
            if isinstance(raw_content, str) and raw_content.strip():
                content = raw_content
                version_label = str(raw_version or "").strip() or (
                    f"inline:{hashlib.sha256(content.encode('utf-8')).hexdigest()[:8]}"
                )
            elif raw_version not in (None, ""):
                try:
                    content, version_label = await self._prompts._version_content(  # noqa: SLF001
                        key, raw_version
                    )
                except Exception as exc:  # noqa: BLE001
                    raise ValidationError(f"无法解析 Angle Prompt 版本: {exc}") from exc
            else:
                raise ValidationError("angle_prompt 对象必须包含 version 或 content")
        elif isinstance(value, str):
            text = value.strip()
            if not text:
                raise ValidationError("angle_prompt 值不能为空")
            try:
                content, version_label = await self._prompts._version_content(  # noqa: SLF001
                    key, text
                )
            except Exception as exc:  # noqa: BLE001
                if (
                    "{{" in text
                    or len(text) > 80
                    or " " in text
                    or any("\u4e00" <= ch <= "\u9fff" for ch in text)
                ):
                    content = text
                    version_label = (
                        f"inline:{hashlib.sha256(content.encode('utf-8')).hexdigest()[:8]}"
                    )
                else:
                    raise ValidationError(f"无法解析 Angle Prompt 版本: {exc}") from exc
        else:
            raise ValidationError("angle_prompt 值必须是版本号、Prompt 内容或对象")
        if not content or not content.strip():
            raise ValidationError("Angle Prompt 内容不能为空")
        override = {
            "content": content,
            "version": version_label,
            "label": f"{arm_label}:{version_label}",
        }
        summary = {
            "key": key,
            "version": version_label,
            "label": f"{arm_label}:{version_label}",
            "content_hash": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        }
        return key, {"override": override, "summary": summary}

    async def _apply_variable(
        self,
        base: dict[str, Any],
        variable: str,
        value: Any,
        arm_label: str,
    ) -> tuple[dict[str, Any], Any]:
        cfg = copy.deepcopy(base)
        summary: Any = value
        if variable == "article_type":
            try:
                resolved = resolve_article_type(str(value or ""))
            except ValueError as exc:
                raise ValidationError(f"article_type 值不合法: {value}") from exc
            cfg["article_type"] = resolved.value
            summary = resolved.value
        elif variable == "platform":
            platform = str(value or "").strip()
            if not platform:
                raise ValidationError("platform 值不能为空")
            cfg["platform"] = platform
            summary = platform
        elif variable == "model":
            model = str(value or "").strip()
            if not model:
                raise ValidationError("model 值不能为空")
            cfg["model"] = model[:100]
            summary = cfg["model"]
        elif variable == "model_parameters":
            if not isinstance(value, dict):
                raise ValidationError("model_parameters 变体必须是对象")
            update = normalize_model_parameters(value)
            params = dict(cfg.get("model_parameters") or {})
            params.update(update)
            cfg["model_parameters"] = params
            summary = update
        elif variable == "angle_prompt":
            key, resolved = await self._resolve_angle_prompt(value, arm_label)
            overrides = dict(cfg.get("prompt_overrides") or {})
            overrides[key] = resolved["override"]
            cfg["prompt_overrides"] = overrides
            summary = resolved["summary"]
        elif variable == "author_profile":
            raw_value = value
            if isinstance(raw_value, bool):
                raw_value = {"enabled": raw_value}
            elif isinstance(raw_value, str):
                raw_value = {"name": raw_value.strip()}
            if not isinstance(raw_value, dict):
                raise ValidationError("author_profile 变体必须是对象或字符串")
            raw_value = {k: v for k, v in raw_value.items() if v not in (None, "")}
            base_profile = AuthorProfile.model_validate(cfg.get("author_profile") or {})
            partial = author_profile_from_partial(raw_value)
            merged = merge_author_profile(base_profile, partial) if partial else base_profile
            cfg["author_profile"] = merged.model_dump(mode="json")
            summary = raw_value
        elif variable == "custom_instruction":
            cfg["custom_instruction"] = str(value or "").strip()
            summary = cfg["custom_instruction"]
        else:
            raise ValidationError(
                f"不支持的 A/B 变量: {variable}（可选 {' / '.join(sorted(_ALLOWED_VARIABLES))}）"
            )
        # 再经过一次强类型校验，保证两个 arm 都能真正创建生成任务
        try:
            validated = build_task_config(cfg)
        except Exception as exc:  # noqa: BLE001
            raise ValidationError(f"{arm_label} 配置不合法: {exc}") from exc
        return validated.model_dump(mode="json"), summary

    @staticmethod
    def _fixed_fields(base: dict[str, Any]) -> dict[str, Any]:
        source = {
            "source_ids": list(base.get("source_ids") or []),
            "article_id": base.get("article_id"),
            "manual_title": base.get("manual_title") or "",
            "manual_text": base.get("manual_text") or "",
        }
        return {
            "source": source,
            "source_ids": source["source_ids"],
            "article_id": source["article_id"],
            "manual_title": source["manual_title"],
            "manual_text": source["manual_text"],
            "model": base.get("model") or "",
            "model_parameters": dict(base.get("model_parameters") or {}),
            "article_type": base.get("article_type") or "",
            "platform": base.get("platform") or "",
            "author_profile": base.get("author_profile") or {},
        }

    # ---- 创建 / 查询 / 取消 ----

    async def create_experiment(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = dict(payload or {})
        variable = str(data.get("variable") or "").strip()
        if variable not in _ALLOWED_VARIABLES:
            raise ValidationError(
                f"不支持的 A/B 变量: {variable or '(空)'}（可选 {' / '.join(sorted(_ALLOWED_VARIABLES))}）"
            )
        values = data.get("values")
        if values is None and "a" in data and "b" in data:
            values = [data.get("a"), data.get("b")]
        if not isinstance(values, list) or len(values) != 2:
            raise ValidationError("A/B 实验必须提供恰好两个 values（A 与 B）")
        if values[0] == values[1]:
            raise ValidationError("A/B 实验的两个 values 不能相同")
        raw_base = (
            data.get("base")
            or data.get("base_config")
            or data.get("fixed")
            or data.get("config")
        )
        if not isinstance(raw_base, dict):
            raise ValidationError("A/B 实验必须提供 base 配置")
        base = await self._effective_base(raw_base)
        arm_specs: list[dict[str, Any]] = []
        for label, value in zip(("A", "B"), values, strict=True):
            cfg, value_summary = await self._apply_variable(base, variable, value, label)
            arm_specs.append({"label": label, "value": value_summary, "config": cfg})
        name = str(data.get("name") or "").strip() or f"{variable} A/B 实验"
        arms = [
            {"label": item["label"], "value": item["value"], "job_id": "", "status": ""}
            for item in arm_specs
        ]
        async with self._factory() as session:
            experiment = GenerationExperiment(
                name=name[:255],
                variable=variable,
                base_config=base,
                arms=arms,
                status=EXPERIMENT_PENDING,
                error_message=None,
            )
            session.add(experiment)
            await session.commit()
            experiment_id = experiment.id

        created_job_ids: list[tuple[int, str]] = []
        try:
            for index, item in enumerate(arm_specs):
                result = await self._generation.create_job(item["config"])
                job_id = str(result["job"]["id"])
                created_job_ids.append((index, job_id))
                async with self._factory() as session:
                    job = await session.get(GenerationJob, job_id)
                    if job is not None:
                        cfg = dict(job.config or {})
                        cfg["experiment_id"] = experiment_id
                        cfg["experiment_variable"] = variable
                        cfg["experiment_arm"] = item["label"]
                        cfg["experiment_value"] = item["value"]
                        job.config = cfg
                        job.updated_at = utcnow()
                        await session.commit()
        except Exception as exc:  # noqa: BLE001
            for _, job_id in created_job_ids:
                try:
                    await self._generation.cancel_job(job_id)
                except Exception:  # noqa: BLE001
                    pass
            async with self._factory() as session:
                row = await session.get(GenerationExperiment, experiment_id)
                if row is not None:
                    row.status = EXPERIMENT_FAILED
                    row.error_message = str(exc)[:1000]
                    row.updated_at = utcnow()
                    await session.commit()
            raise ValidationError(f"创建 A/B 实验任务失败: {exc}") from exc

        new_arms = []
        for index, item in enumerate(arm_specs):
            job_id = next((jid for idx, jid in created_job_ids if idx == index), "")
            new_arms.append(
                {
                    "label": item["label"],
                    "value": item["value"],
                    "job_id": job_id,
                    "status": "PENDING",
                }
            )
        async with self._factory() as session:
            row = await session.get(GenerationExperiment, experiment_id)
            if row is not None:
                row.arms = new_arms
                row.updated_at = utcnow()
                await session.commit()
        return await self.get_experiment(experiment_id)

    async def _load_jobs(self, job_ids: list[str]) -> dict[str, GenerationJob]:
        ids = [jid for jid in job_ids if jid]
        if not ids:
            return {}
        async with self._factory() as session:
            rows = (
                await session.execute(select(GenerationJob).where(GenerationJob.id.in_(ids)))
            ).scalars().all()
        return {row.id: row for row in rows}

    def _serialize(
        self,
        row: GenerationExperiment,
        jobs: dict[str, GenerationJob],
    ) -> dict[str, Any]:
        arms_raw = row.arms if isinstance(row.arms, list) else []
        enriched_arms: list[dict[str, Any]] = []
        statuses: list[str] = []
        for arm in arms_raw:
            item = dict(arm) if isinstance(arm, dict) else {}
            job_id = str(item.get("job_id") or "")
            job = jobs.get(job_id)
            if job is not None:
                statuses.append(job.status)
                arm_status = job.status
            else:
                statuses.append(str(item.get("status") or ""))
                arm_status = str(item.get("status") or "")
            enriched_arms.append(
                {
                    "label": item.get("label") or "",
                    "value": item.get("value"),
                    "job_id": job_id,
                    "status": arm_status,
                    "job_status": job.status if job else "",
                    "quality_status": _quality_status(job),
                    "title": _job_title(job),
                    "word_count": _job_words(job),
                    "article_id": job.article_id if job else None,
                    "error_code": job.error_code if job else "",
                    "error_message": job.error_message if job else None,
                }
            )
        status = _compute_status(statuses) if any(a["job_id"] for a in enriched_arms) else row.status
        return {
            "id": row.id,
            "name": row.name,
            "variable": row.variable,
            "status": status,
            "error_message": row.error_message,
            "base_config": row.base_config or {},
            "fixed_fields": self._fixed_fields(row.base_config or {}),
            "arms": enriched_arms,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }

    async def _sync_status(self, row: GenerationExperiment, jobs: dict[str, GenerationJob]) -> str:
        statuses: list[str] = []
        arms = row.arms if isinstance(row.arms, list) else []
        for arm in arms:
            job_id = str((arm or {}).get("job_id") or "") if isinstance(arm, dict) else ""
            job = jobs.get(job_id)
            statuses.append(job.status if job else str((arm or {}).get("status") or ""))
        computed = _compute_status(statuses)
        if computed != row.status:
            row.status = computed
            row.updated_at = utcnow()
            return computed
        return row.status

    async def get_experiment(self, experiment_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            row = await session.get(GenerationExperiment, experiment_id)
            if row is None:
                raise NotFoundError(f"A/B 实验不存在: {experiment_id}")
            arms = row.arms if isinstance(row.arms, list) else []
            job_ids = [
                str((arm or {}).get("job_id") or "")
                for arm in arms
                if isinstance(arm, dict)
            ]
        jobs = await self._load_jobs(job_ids)
        async with self._factory() as session:
            row = await session.get(GenerationExperiment, experiment_id)
            if row is None:
                raise NotFoundError(f"A/B 实验不存在: {experiment_id}")
            status = await self._sync_status(row, jobs)
            if status != row.status:
                row.status = status
                row.updated_at = utcnow()
            await session.commit()
            return self._serialize(row, jobs)

    async def list_experiments(
        self, *, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        async with self._factory() as session:
            total = int(
                (await session.execute(select(func.count()).select_from(GenerationExperiment))).scalar_one()
            )
            rows = (
                await session.execute(
                    select(GenerationExperiment)
                    .order_by(GenerationExperiment.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).scalars().all()
            all_job_ids = [
                str((arm or {}).get("job_id") or "")
                for row in rows
                for arm in (row.arms if isinstance(row.arms, list) else [])
                if isinstance(arm, dict)
            ]
        jobs = await self._load_jobs(all_job_ids)
        async with self._factory() as session:
            rows = (
                await session.execute(
                    select(GenerationExperiment)
                    .order_by(GenerationExperiment.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).scalars().all()
            items: list[dict[str, Any]] = []
            for row in rows:
                status = await self._sync_status(row, jobs)
                if status != row.status:
                    row.status = status
                    row.updated_at = utcnow()
                items.append(self._serialize(row, jobs))
            await session.commit()
        return {"items": items, "total": total}

    async def cancel_experiment(self, experiment_id: str) -> dict[str, Any]:
        async with self._factory() as session:
            row = await session.get(GenerationExperiment, experiment_id)
            if row is None:
                raise NotFoundError(f"A/B 实验不存在: {experiment_id}")
            arms = row.arms if isinstance(row.arms, list) else []
            job_ids = [
                str((arm or {}).get("job_id") or "")
                for arm in arms
                if isinstance(arm, dict)
            ]
        for job_id in job_ids:
            if not job_id:
                continue
            try:
                await self._generation.cancel_job(job_id)
            except InvalidStateError:
                pass
        jobs = await self._load_jobs(job_ids)
        async with self._factory() as session:
            row = await session.get(GenerationExperiment, experiment_id)
            if row is not None:
                row.status = _compute_status([jobs[j].status for j in job_ids if j in jobs])
                row.updated_at = utcnow()
                await session.commit()
        return await self.get_experiment(experiment_id)
