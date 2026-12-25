"""配图规划阶段：确定性筛选来源图片、剔除推广图并匹配章节，不做模型调用。"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from mediaflow.generation.context import StageInputView
from mediaflow.generation.contracts import Stage
from mediaflow.generation.schemas import (
    ArticleOutline,
    ImagePlanReport,
    PlannedImage,
    TaskConfig,
)
from mediaflow.generation.writing_profiles import resolve_writing_profile

PROMO_TOKENS = (
    "微信群",
    "qq群",
    "加群",
    "交流群",
    "公众号",
    "二维码",
    "扫码",
    "扫一扫",
    "打赏",
    "赞助",
    "sponsor",
    "wechat group",
    "discord",
    "telegram",
    "qr code",
    "follow us",
    "star us",
)

DROPPED_ROLES = {"BADGE", "LOGO", "AVATAR", "SPONSOR", "PROMOTION", "UNKNOWN"}
USEFUL_ROLES = {"HERO", "SCREENSHOT", "ARCHITECTURE", "PERFORMANCE", "DEMO", "DIAGRAM"}
MAX_IMAGES_BY_PROFILE = {"quick_take": 3, "deep_review": 4}
MIN_SCORE = 1.0
# UI 截图优先：先选能让读者看到产品长什么样的图，再选架构/流程图
ROLE_PRIORITY = {
    "SCREENSHOT": 0,
    "DEMO": 1,
    "HERO": 2,
    "PERFORMANCE": 3,
    "ARCHITECTURE": 4,
    "DIAGRAM": 5,
}
PREFERRED_SECTION_HINTS = ("亮点", "功能", "上手", "怎么用", "体验", "界面", "特性")


def _tokens(text: str) -> set[str]:
    lowered = (text or "").lower()
    words = set(re.findall(r"[a-z0-9_]{3,}", lowered))
    cjk = re.findall(r"[\u4e00-\u9fff]{2,}", lowered)
    grams: set[str] = set()
    for chunk in cjk:
        for index in range(len(chunk) - 1):
            grams.add(chunk[index : index + 2])
    return words | grams


def _limit_reached(items: list[PlannedImage], limit: int) -> bool:
    return sum(1 for candidate in items if candidate.included) >= limit


def _is_promotional(*parts: str) -> bool:
    haystack = " ".join(part or "" for part in parts).lower()
    return any(token in haystack for token in PROMO_TOKENS)


def _score_against_sections(
    alt: str, outline: ArticleOutline
) -> tuple[Any | None, float]:
    alt_tokens = _tokens(alt)
    best_section = None
    best_score = 0.0
    for section in outline.sections:
        section_tokens = _tokens(
            f"{section.section_title} {section.key_message} {section.reader_question}"
        )
        if not alt_tokens or not section_tokens:
            continue
        score = float(len(alt_tokens & section_tokens))
        if any(hint in section.section_title for hint in PREFERRED_SECTION_HINTS):
            score += 0.4
        if score > best_score:
            best_section, best_score = section, score
    return best_section, best_score


def _as_number(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


_RETRYABLE_HTTP_RE = re.compile(r"HTTP\s+(?:429|5\d\d)|Backend\.max_conn", re.IGNORECASE)
_RETRY_DELAYS = (0.3, 1.0)


def _is_retryable_download_error(exc: Exception) -> bool:
    """只有瞬时网络/5xx 才退避重试；404、非法图片等永久错误立即失败。"""
    import httpx

    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
        return True
    return bool(_RETRYABLE_HTTP_RE.search(str(exc)))


async def _cached_asset_url(services: Any, url: str) -> str:
    """同一 URL 曾成功本地化且文件仍存在时直接复用，避免外部 CDN 抖动导致丢图。"""
    from mediaflow.services.asset_service import find_reusable_asset

    asset = await find_reusable_asset(
        services.session_factory, services.storage, url=url
    )
    return f"/files/{asset.relative_path}" if asset is not None else ""


async def localize_image(
    url: str, *, referer: str = "", source_id: str = ""
) -> tuple[str, str]:
    """下载到本地存储并登记 Asset，返回 (local_url, error)。失败返回 ("", 原因)。

    先复用同 URL 的已缓存 Asset（仅校验存储对象是否存在，不碰本地文件系统）；
    缓存未命中时下载，5xx/429/网络超时按退避重试，其他错误不重试。
    """
    from mediaflow.services.asset_service import (
        discard_saved_image,
        download_and_save_image,
        persist_asset,
    )
    from mediaflow.tasks.handlers.deps import get_services

    services = get_services()
    cached = await _cached_asset_url(services, url)
    if cached:
        return cached, ""
    last_error = ""
    for attempt in range(3):
        try:
            saved = await download_and_save_image(
                url,
                storage=services.storage,
                session_factory=services.session_factory,
                category="auto",
                source_id=source_id or None,
                referer=referer or None,
                max_bytes=5 * 1024 * 1024,
                timeout_seconds=20.0,
            )
            asset = await persist_asset(
                saved,
                services.session_factory,
                source_id=source_id or None,
                category="auto",
            )
            if asset.relative_path != saved.relative_path:
                await discard_saved_image(saved, services.storage)
            return f"/files/{asset.relative_path}", ""
        except Exception as exc:  # noqa: BLE001 单张失败只剔除该图
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt >= len(_RETRY_DELAYS) or not _is_retryable_download_error(exc):
                break
            await asyncio.sleep(_RETRY_DELAYS[attempt])
    # 重试期间其他任务可能已成功缓存同一 URL，失败前再查一次
    cached = await _cached_asset_url(services, url)
    if cached:
        return cached, ""
    return "", last_error[:300]


def build_image_plan(
    *,
    config: TaskConfig,
    source_images: list[dict[str, Any]],
    outline: ArticleOutline | None,
) -> ImagePlanReport:
    """按角色与语义匹配挑图：推广图/徽章/头像一律排除，匹配不到章节就不插。"""
    profile = resolve_writing_profile(config)
    limit = MAX_IMAGES_BY_PROFILE.get(profile.key, 2)
    sections = list(outline.sections) if outline is not None else []
    taken_sections: set[str] = set()
    items: list[PlannedImage] = []
    candidates: list[PlannedImage] = []
    seen_urls: set[str] = set()

    for index, raw in enumerate(source_images):
        url = str(raw.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        alt = str(raw.get("alt") or raw.get("caption") or "").strip()
        source_path = str(raw.get("source_path") or "").strip()
        kind = str(raw.get("kind") or "").strip()
        section_heading = str(raw.get("section_heading") or "").strip()
        role, confidence = _classify(
            url=url,
            alt=alt,
            source_path=source_path,
            kind=kind,
            section_heading=section_heading,
        )
        item = PlannedImage(
            image_id=f"img-{index + 1:02d}",
            url=url,
            alt=alt,
            role=role,
            confidence=confidence,
            source_path=source_path,
            source_id=str(raw.get("source_id") or ""),
        )
        exclusion = _exclusion_reason(
            url=url,
            alt=alt,
            source_path=source_path,
            role=role,
            kind=kind,
        )
        if exclusion:
            items.append(item.model_copy(update={"included": False, "exclusion_reason": exclusion}))
            continue
        candidates.append(item)

    # 先按角色优先级（UI 截图优先）与章节匹配得分排序，再顺序占坑
    ranked: list[tuple[tuple[int, float, int], PlannedImage, Any | None, float]] = []
    for order, item in enumerate(candidates):
        section, score = _score_against_sections(item.alt, outline) if outline else (None, 0.0)
        ranked.append(
            ((ROLE_PRIORITY.get(item.role, 9), -round(score, 2), order), item, section, score)
        )
    ranked.sort(key=lambda entry: entry[0])

    for _rank, item, section, score in ranked:
        if _limit_reached(items, limit):
            items.append(
                item.model_copy(
                    update={"included": False, "exclusion_reason": f"超出配图上限 {limit} 张"}
                )
            )
            continue
        if section is None or score < MIN_SCORE:
            if item.role not in {"SCREENSHOT", "HERO", "DEMO"}:
                items.append(
                    item.model_copy(
                        update={"included": False, "exclusion_reason": "没有匹配到合适章节"}
                    )
                )
                continue
            section = next(
                (candidate for candidate in sections if candidate.id not in taken_sections),
                None,
            )
            if section is None:
                items.append(
                    item.model_copy(
                        update={"included": False, "exclusion_reason": "没有匹配到合适章节"}
                    )
                )
                continue
            score = 0.5
        if section.id in taken_sections:
            items.append(
                item.model_copy(
                    update={
                        "included": False,
                        "exclusion_reason": "该章节已有配图（每节最多一张）",
                    }
                )
            )
            continue
        taken_sections.add(section.id)
        items.append(
            item.model_copy(
                update={
                    "target_section_id": section.id,
                    "target_section_title": section.section_title,
                    "target_section_index": section.index,
                    "score": round(score, 2),
                }
            )
        )
    included = [item for item in items if item.included]
    notes: list[str] = []
    if sections and not included:
        notes.append("没有匹配到可核对的来源图片，本篇不插图")
    if not source_images:
        notes.append("素材里没有图片")
    return ImagePlanReport(
        items=items,
        included_count=len(included),
        excluded_count=len(items) - len(included),
        notes=notes,
    )


def _classify(
    *,
    url: str,
    alt: str,
    source_path: str,
    kind: str,
    section_heading: str,
) -> tuple[str, float]:
    from mediaflow.sources.github.images import classify_image_role

    role, confidence = classify_image_role(
        alt=alt,
        caption="",
        source_path=source_path,
        url=url,
        section_heading=section_heading,
        kind=kind,
    )
    if role.value in DROPPED_ROLES and alt and _is_raster(url):
        # 项目 README 截图常只有英文描述，规则判不出用途时按截图处理（推广图已单独过滤）
        return "SCREENSHOT", 0.55
    if not alt and _is_raster(url) and re.search(
        r"(banner|screenshot|preview|demo|cover)", url, re.IGNORECASE
    ):
        # 没有 alt 的横幅/截图（常见于 README 顶部）按 HERO 备选，排在截图之后
        return "HERO", 0.5
    return role.value, float(confidence)


def _is_raster(url: str) -> bool:
    return bool(re.search(r"\.(png|jpe?g|webp|gif)(?:[?#].*)?$", (url or "").lower(), re.I))


def _exclusion_reason(
    *,
    url: str,
    alt: str,
    source_path: str,
    role: str,
    kind: str,
) -> str:
    if _is_promotional(alt, source_path, url):
        return "推广/社群二维码类图片"
    if role == "HERO":
        # 项目横幅/logo 是封面素材，不是正文截图，不占正文配图位
        return "项目横幅/封面图不占正文配图位"
    if url.lower().endswith(".svg") and role not in {"DIAGRAM", "ARCHITECTURE"}:
        return "SVG 徽章/统计图不适合正文配图"
    if url.lower().endswith(".svg") and _is_promotional(alt, url):
        return "SVG 徽章/统计图不适合正文配图"
    if role in DROPPED_ROLES:
        return f"图片角色 {role} 不作为正文配图"
    if role not in USEFUL_ROLES:
        return f"图片角色 {role} 未经确认"
    if not (alt or "").strip() and role != "HERO":
        return "缺少可核对的图片描述"
    if kind == "badge":
        return "徽章/统计图不作为正文配图"
    return ""


async def localize_plan(plan: ImagePlanReport, *, referer_by_source: dict[str, str]) -> ImagePlanReport:
    """把选中的图片逐张本地化；单张失败剔除并记原因，绝不回退远程 URL。"""
    localized: list[PlannedImage] = []
    for item in plan.items:
        if not item.included:
            localized.append(item)
            continue
        local_url, error = await localize_image(
            item.url,
            referer=referer_by_source.get(item.source_path, ""),
            source_id=item.source_id,
        )
        if error or not local_url:
            localized.append(
                item.model_copy(
                    update={
                        "included": False,
                        "local_url": "",
                        "exclusion_reason": f"图片本地化失败：{error or '未知原因'}",
                    }
                )
            )
            continue
        localized.append(item.model_copy(update={"local_url": local_url}))
    included = [item for item in localized if item.included]
    notes = list(plan.notes)
    if plan.included_count and not included:
        notes.append("选中的图片全部本地化失败，本篇不插图")
    return ImagePlanReport(
        items=localized,
        included_count=len(included),
        excluded_count=len(localized) - len(included),
        notes=notes,
    )


def insert_planned_images(content: str, plan: ImagePlanReport | None) -> str:
    """把已本地化的图片插到目标章节第一段之后；一张图全篇只出现一次。"""
    if plan is None:
        return content
    included = [item for item in plan.items if item.included and item.local_url]
    if not included:
        return content
    lines = (content or "").split("\n")
    for item in reversed(included):
        heading = f"## {item.target_section_title}".strip()
        index = next(
            (
                position
                for position, line in enumerate(lines)
                if line.strip().startswith(heading)
            ),
            None,
        )
        if index is None and item.target_section_index > 0:
            # 整篇重写后小节标题会变，按大纲顺序退回到第 N 个 H2
            headings = [
                position
                for position, line in enumerate(lines)
                if re.match(r"^##\s+", line.strip())
            ]
            if 0 < item.target_section_index <= len(headings):
                index = headings[item.target_section_index - 1]
        if index is None:
            continue
        end = len(lines)
        for position in range(index + 1, len(lines)):
            if re.match(r"^##\s+", lines[position].strip()):
                end = position
                break
        insert_at = end
        while insert_at > index + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        alt = item.alt.replace("[", "(").replace("]", ")").strip()
        if not alt:
            # 不再用「项目界面预览」这种与实际图片无关的兜底文案
            section = (item.target_section_title or "").strip()
            alt = f"{section} 相关配图" if section else "项目配图"
        lines[insert_at:insert_at] = ["", f"![{alt}]({item.local_url})"]
    return "\n".join(lines)


class ImagePlanningStage(Stage):
    """配图规划：来源图片分类、推广图剔除、章节匹配与本地化；不调用模型。"""

    key = "image_planning"
    label = "配图规划"
    reads = ("task_config", "source_collection", "article_outline")
    writes = "image_planning"
    output_model = ImagePlanReport
    quality_conditions = (
        "推广/社群二维码、徽章、头像与 Logo 不进入正文",
        "选中图片必须下载到本地存储并带真实描述",
    )
    accepted_warnings = ("没有匹配到合适图片时不插图", "单张图片下载失败被剔除")
    failure_conditions = ("配图规划产物不符合 Schema",)
    failure_disposition = "manual_fix"
    blocks_downstream = False

    async def run(self, inputs: StageInputView, runtime: Any) -> ImagePlanReport:
        _ = runtime
        config: TaskConfig = inputs.task_config
        collection = inputs.source_collection
        outline: ArticleOutline | None = inputs.article_outline
        images: list[dict[str, Any]] = []
        referers: dict[str, str] = {}
        for bundle in getattr(collection, "bundles", []) or []:
            document = getattr(bundle, "document", None)
            raw_images = []
            if isinstance(document, dict):
                raw_images = document.get("images") or []
            for raw in raw_images:
                if not isinstance(raw, dict):
                    continue
                candidate = dict(raw)
                candidate.setdefault("source_id", getattr(bundle, "source_id", ""))
                candidate.setdefault("source_path", document.get("path") if isinstance(document, dict) else "")
                images.append(candidate)
                source_path = str(candidate.get("source_path") or "")
                if source_path:
                    referers.setdefault(source_path, getattr(bundle, "url", "") or "")
        plan = build_image_plan(
            config=config,
            source_images=images,
            outline=outline,
        )
        try:
            plan = await localize_plan(plan, referer_by_source=referers)
        except Exception as exc:  # noqa: BLE001 图片环节不阻断文章生成
            return ImagePlanReport(
                items=[
                    item.model_copy(
                        update={
                            "included": False,
                            "exclusion_reason": f"配图本地化不可用：{str(exc)[:120]}",
                        }
                    )
                    for item in plan.items
                ],
                included_count=0,
                excluded_count=len(plan.items),
                notes=[*plan.notes, "配图本地化不可用，本篇不插图"],
            )
        return plan
