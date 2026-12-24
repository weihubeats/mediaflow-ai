"""素材装载：把 Source/文章记录转成阶段 2 的 MaterialCollection（原始素材层）。

素材层只承载「抓到了什么原始内容、采样预算如何分配」；证据分类由独立
Evidence Engine 在阶段 3 完成，这里不做任何证据推断。
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mediaflow.generation.contracts import StageFailure
from mediaflow.generation.schemas import TaskConfig
from mediaflow.materials.models import (
    ManualMaterial,
    MaterialBundle,
    MaterialCollection,
    MaterialFile,
    MaterialSummary,
)
from mediaflow.models.article import Article
from mediaflow.models.source import SOURCE_FETCHED, Source

_MATERIAL_FILE_FIELDS = set(MaterialFile.model_fields)


def source_sampling_files(source: Source) -> list[dict[str, Any]]:
    analysis = source.analysis if isinstance(source.analysis, dict) else {}
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    raw = sampling.get("files") if isinstance(sampling.get("files"), list) else []
    return [item for item in raw if isinstance(item, dict)]


def sampling_is_stale(raw_files: list[dict[str, Any]]) -> bool:
    """采集记录声称读过内容、却没有留下任何正文：属于旧格式/损坏的素材。

    旧版本只把 path/chars 写进 analysis.sampling.files，文件内容丢失；这类素材
    进入管线后所有文件都会被判定为 skipped，证据只剩 README，生成出来的文章
    没有任何源码级事实。这里显式识别，交给上层重新抓取或直接阻断。
    """
    claimed = [
        item
        for item in raw_files
        if int(item.get("chars") or item.get("kept_chars") or 0) > 0
        and not str(item.get("content") or "").strip()
    ]
    if not claimed:
        return False
    usable = [
        item
        for item in raw_files
        if str(item.get("content") or "").strip()
    ]
    return not usable


async def _refresh_stale_source(
    session_factory: async_sessionmaker[AsyncSession],
    source_id: str,
) -> Source | None:
    from mediaflow.services.source_service import refresh_source_inline

    try:
        return await refresh_source_inline(session_factory, source_id)
    except Exception:  # noqa: BLE001 - 重抓失败交给调用方给出可读阻断
        return None


def material_file_from_record(raw: Any) -> MaterialFile | None:
    """把采集记录（analysis.sampling.files 项）规范化为 MaterialFile。"""
    if not isinstance(raw, dict):
        return None
    path = str(raw.get("path") or raw.get("file_path") or "").strip()
    if not path:
        return None
    data = {key: value for key, value in raw.items() if key in _MATERIAL_FILE_FIELDS}
    data["path"] = path
    content = str(data.get("content") or "")
    if not data.get("category"):
        data["category"] = "source"
    if not data.get("status"):
        data["status"] = "sampled" if content.strip() else "skipped"
    if not data.get("truncation_strategy"):
        data["truncation_strategy"] = "none" if data["status"] == "sampled" else "skipped"
    if "kept_chars" not in data:
        data["kept_chars"] = len(content)
    if "allocated_budget" not in data:
        # 真实采集记录始终显式带预算；缺省字段时按实际内容长度补齐，显式 0 保持不变
        data["allocated_budget"] = (
            max(len(content), 1) if data["status"] in ("sampled", "truncated") else 0
        )
    if "failure_reason" not in data and data["status"] == "skipped":
        data["failure_reason"] = "skipped"
    try:
        return MaterialFile.model_validate(data)
    except PydanticValidationError:
        return None


def _repository_info(
    *,
    analysis: dict[str, Any],
    metadata: dict[str, Any],
    sampling: dict[str, Any],
    summary: dict[str, Any],
    commit_sha: str,
    branch: str,
    collected_at: str,
) -> dict[str, Any]:
    analysis_sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    budget = (
        analysis_sampling.get("budget")
        or sampling.get("budget")
        or summary.get("budget")
        or {}
    )
    return {
        "project": analysis.get("project") or "",
        "project_type": analysis.get("project_type")
        or metadata.get("project_type")
        or summary.get("project_type")
        or "",
        "stacks": analysis.get("stacks") or metadata.get("stacks") or summary.get("stacks") or [],
        "branch": branch,
        "commit_sha": commit_sha,
        "collected_at": collected_at,
        "sampling": {"summary": summary, "budget": budget},
        "modules": summary.get("modules") or [],
        "structure": analysis.get("structure") or {},
    }


def _bundle_from_source(source: Source, metadata: dict[str, Any]) -> MaterialBundle:
    document = source.document if isinstance(source.document, dict) else {}
    analysis = source.analysis if isinstance(source.analysis, dict) else {}
    sampling = analysis.get("sampling") if isinstance(analysis.get("sampling"), dict) else {}
    if not sampling:
        sampling = metadata.get("sampling") if isinstance(metadata.get("sampling"), dict) else {}
    summary = sampling.get("summary") if isinstance(sampling.get("summary"), dict) else {}
    if not summary:
        summary = (
            metadata.get("sampling_summary")
            if isinstance(metadata.get("sampling_summary"), dict)
            else {}
        )
    commit_sha = str(
        analysis.get("commit_sha") or metadata.get("commit_sha") or ""
    ).strip()
    branch = str(
        analysis.get("branch") or metadata.get("branch") or ""
    ).strip()
    collected_at = str(
        metadata.get("collected_at") or analysis.get("generated_at") or ""
    ).strip()

    files: list[MaterialFile] = []
    raw_files = sampling.get("files") if isinstance(sampling.get("files"), list) else []
    for raw in raw_files:
        record = material_file_from_record(raw)
        if record is not None:
            files.append(record)

    repository = _repository_info(
        analysis=analysis,
        metadata=metadata,
        sampling=sampling,
        summary=summary,
        commit_sha=commit_sha,
        branch=branch,
        collected_at=collected_at,
    )
    return MaterialBundle(
        source_id=source.id,
        title=source.title or "",
        url=source.url or "",
        source_type=source.source_type or "",
        author=source.author or "",
        description=source.description or "",
        commit_sha=commit_sha,
        branch=branch,
        collected_at=collected_at,
        content=source.content or "",
        markdown_content=source.markdown_content or "",
        files=files,
        repository=repository,
        document=document,
        metadata=metadata,
    )


async def load_material_collection(
    session_factory: async_sessionmaker[AsyncSession],
    config: TaskConfig,
) -> MaterialCollection:
    bundles: list[MaterialBundle] = []
    manifest: list[MaterialSummary] = []
    if config.source_ids:
        async with session_factory() as session:
            rows = (
                await session.execute(select(Source).where(Source.id.in_(config.source_ids)))
            ).scalars().all()
        by_id = {row.id: row for row in rows}
        for source_id in config.source_ids:
            source = by_id.get(source_id)
            if source is None:
                raise StageFailure("source_not_found", f"素材不存在: {source_id}")
            metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
            if sampling_is_stale(source_sampling_files(source)):
                refreshed = await _refresh_stale_source(session_factory, source.id)
                if refreshed is not None:
                    source = refreshed
                    metadata = (
                        source.metadata_json
                        if isinstance(source.metadata_json, dict)
                        else {}
                    )
            if sampling_is_stale(source_sampling_files(source)):
                raise StageFailure(
                    "material_stale",
                    (
                        f"素材「{source.title or source.url or source_id}」的采样记录缺少文件正文"
                        "（旧格式），无法提供源码级证据。请先重新抓取该素材再生成。"
                    ),
                )
            bundle = _bundle_from_source(source, metadata)
            has_body = bool(
                (source.content or "").strip()
                or (source.markdown_content or "").strip()
                or bundle.files
                or source.analysis
            )
            if source.fetch_status != SOURCE_FETCHED or not has_body:
                raise StageFailure(
                    "source_not_ready",
                    f"素材未抓取成功（{source.title or source.url or source_id}）",
                )
            bundles.append(bundle)
            manifest.append(
                MaterialSummary(
                    source_id=source.id,
                    title=source.title or "",
                    url=source.url or "",
                    source_type=source.source_type or "",
                    author=source.author or "",
                    commit_sha=bundle.commit_sha,
                    fetch_status=source.fetch_status or "",
                    content_chars=len(source.content or ""),
                    file_count=len(bundle.files),
                    kept_chars=sum(file.kept_chars for file in bundle.files if file.usable),
                    has_repository=bool(bundle.files or bundle.repository),
                )
            )
    manual: ManualMaterial | None = None
    if config.manual_text.strip():
        manual = ManualMaterial(title=config.manual_title, text=config.manual_text)
    elif not bundles and config.article_id:
        async with session_factory() as session:
            article = await session.get(Article, config.article_id)
        if article is None:
            raise StageFailure("article_not_found", f"文章不存在: {config.article_id}")
        if (article.content or "").strip():
            manual = ManualMaterial(title=article.title or "", text=article.content)
    if not bundles and manual is None:
        raise StageFailure("missing_material", "没有可用素材：请选择已抓取来源或粘贴正文")
    return MaterialCollection(manifest=manifest, bundles=bundles, manual=manual)
