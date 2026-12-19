"""图片语义元数据与过滤策略。

- 每张来源图都有稳定 image_id 与完整结构化元数据，原始 SourceDocument 不被删改；
- 分类规则在 sources/github/images.py（规则优先，AI 不得单独决定过滤）；
- 本模块负责：章节归属、准入判定、用户手动覆盖（来源级 + 单篇 run 级）；
- 写作阶段看到的图片清单与前端素材管理共用同一份元数据，避免策略漂移。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from mediaflow.sources.github.images import (
    IMAGE_ROLE_LABELS,
    IMAGE_ROLE_VALUES,
    ImageRole,
    classify_image_role,
)
from mediaflow.sources.material_view import STRATEGIES, resolve_strategy

# 技术解读默认禁止进入正文的角色
DEFAULT_EXCLUDED_ROLES = frozenset({
    ImageRole.SPONSOR.value,
    ImageRole.PROMOTION.value,
    ImageRole.BADGE.value,
    ImageRole.AVATAR.value,
})
# 默认不自动插入（可由用户手动启用）
DEFAULT_NO_AUTO_ROLES = frozenset({ImageRole.LOGO.value, ImageRole.UNKNOWN.value})
# 商业模式 / 赞助生态主题允许放宽的角色
BUSINESS_ALLOWED_ROLES = frozenset({ImageRole.SPONSOR.value, ImageRole.PROMOTION.value})

VALID_POSITIONS = ("section_start", "after_point", "after_feature", "after_performance", "after_architecture")


@dataclass
class ImageMeta:
    """单张图片的完整结构化元数据（可序列化，前后端共用）。"""

    image_id: str
    source_url: str
    local_asset_url: str = ""
    source_id: str = ""
    source_path: str = ""
    source_section: str = ""
    source_line: int = 0
    alt: str = ""
    caption: str = ""
    image_role: str = ImageRole.UNKNOWN.value
    content_role: str = ""
    relevance_score: float = 0.0
    confidence: float = 0.0
    exclusion_reason: str = ""
    allowed: bool = True
    width: int | None = None
    height: int | None = None
    mime_type: str = ""
    suggested_section_id: str = ""
    placement_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "image_id": self.image_id,
            "source_url": self.source_url,
            "local_asset_url": self.local_asset_url,
            "source_id": self.source_id,
            "source_path": self.source_path,
            "source_section": self.source_section,
            "source_line": self.source_line,
            "alt": self.alt,
            "caption": self.caption,
            "image_role": self.image_role,
            "content_role": self.content_role,
            "relevance_score": round(float(self.relevance_score), 3),
            "confidence": round(float(self.confidence), 3),
            "exclusion_reason": self.exclusion_reason,
            "allowed": bool(self.allowed),
            "width": self.width,
            "height": self.height,
            "mime_type": self.mime_type,
            "suggested_section_id": self.suggested_section_id,
            "placement_reason": self.placement_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ImageMeta:
        data = data if isinstance(data, dict) else {}
        width = data.get("width")
        height = data.get("height")
        return cls(
            image_id=str(data.get("image_id") or ""),
            source_url=str(data.get("source_url") or ""),
            local_asset_url=str(data.get("local_asset_url") or ""),
            source_id=str(data.get("source_id") or ""),
            source_path=str(data.get("source_path") or ""),
            source_section=str(data.get("source_section") or ""),
            source_line=int(data.get("source_line") or 0),
            alt=str(data.get("alt") or ""),
            caption=str(data.get("caption") or ""),
            image_role=str(data.get("image_role") or ImageRole.UNKNOWN.value),
            content_role=str(data.get("content_role") or ""),
            relevance_score=float(data.get("relevance_score") or 0.0),
            confidence=float(data.get("confidence") or 0.0),
            exclusion_reason=str(data.get("exclusion_reason") or ""),
            allowed=bool(data.get("allowed", True)),
            width=int(width) if isinstance(width, (int, float)) else None,
            height=int(height) if isinstance(height, (int, float)) else None,
            mime_type=str(data.get("mime_type") or ""),
            suggested_section_id=str(data.get("suggested_section_id") or ""),
            placement_reason=str(data.get("placement_reason") or ""),
        )


def image_id_for(url: str) -> str:
    """稳定 image_id：归一化的原始 URL SHA1 前 12 位。"""
    return hashlib.sha1((url or "").strip().encode("utf-8")).hexdigest()[:12]


def normalize_image_preferences(raw: Any) -> dict[str, Any]:
    """清洗用户偏好：只允许合法角色、开关、目标章节与插入位置。"""
    data = raw if isinstance(raw, dict) else {}
    result: dict[str, Any] = {}
    strategy = str(data.get("strategy") or "").strip().lower()
    if strategy in STRATEGIES:
        result["strategy"] = strategy
    images: dict[str, dict[str, Any]] = {}
    raw_images = data.get("images")
    if isinstance(raw_images, dict):
        items = raw_images.items()
    elif isinstance(raw_images, list):
        # 列表项可用 source_url 作为标识：前端不必先算 image_id
        items = [
            (
                str(item.get("image_id") or image_id_for(str(item.get("source_url") or ""))),
                item,
            )
            for item in raw_images
            if isinstance(item, dict)
        ]
    else:
        items = []
    for key, item in items:
        key = str(key or "").strip()
        if not key or not isinstance(item, dict) or key in images:
            continue
        entry: dict[str, Any] = {}
        if isinstance(item.get("enabled"), bool):
            entry["enabled"] = item["enabled"]
        role = str(item.get("role") or "").strip().upper()
        if role in IMAGE_ROLE_VALUES:
            entry["role"] = role
        target = str(item.get("target_section_id") or "").strip()
        if target:
            entry["target_section_id"] = target[:80]
        position = str(item.get("position") or "").strip().lower()
        if position in VALID_POSITIONS:
            entry["position"] = position
        if entry:
            images[key] = entry
    if images:
        result["images"] = images
    return result


def merge_image_preferences(
    base: dict[str, Any] | None,
    override: dict[str, Any] | None,
) -> dict[str, Any]:
    """合并来源级与单篇 run 级偏好：run 级逐字段覆盖来源级。"""
    merged = normalize_image_preferences(base)
    extra = normalize_image_preferences(override)
    if "strategy" in extra:
        merged["strategy"] = extra["strategy"]
    images = dict(merged.get("images") or {})
    for key, item in (extra.get("images") or {}).items():
        images[key] = {**images.get(key, {}), **item}
    if images:
        merged["images"] = images
    return merged


def _url_keys(url: str) -> set[str]:
    value = (url or "").strip().split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()
    if not value:
        return set()
    keys = {value}
    if "/" in value:
        keys.add(value.rsplit("/", 1)[-1])
    return keys


def _section_index(sections: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for section in sections:
        if not isinstance(section, dict):
            continue
        for img in section.get("images") or []:
            if not isinstance(img, dict):
                continue
            for field_name in ("resolved_url", "url"):
                for key in _url_keys(str(img.get(field_name) or "")):
                    index.setdefault(key, {"section": section, "image": img})
    return index


def build_image_metadata(
    refs: list[dict[str, Any]] | None,
    sections: list[dict[str, Any]] | None = None,
    *,
    source_id: str = "",
    source_title: str = "",
    strategy: str = "auto",
    article_type: str = "",
    instruction: str = "",
    preferences: dict[str, Any] | None = None,
) -> list[ImageMeta]:
    """为每张来源图生成完整元数据与默认准入判定（不改动原始图片与文档）。"""
    prefs = normalize_image_preferences(preferences)
    effective = resolve_strategy(
        str(prefs.get("strategy") or strategy or "auto"),
        article_type=article_type,
        instruction=instruction,
    )
    include_promotion = effective in ("business", "include_all")
    pref_images = prefs.get("images") or {}
    index = _section_index(sections or [])
    result: list[ImageMeta] = []
    seen: set[str] = set()

    for ref in refs or []:
        if not isinstance(ref, dict):
            continue
        source_url = str(ref.get("source_url") or ref.get("url") or "").strip()
        if not source_url:
            continue
        image_id = str(ref.get("image_id") or image_id_for(source_url))
        if image_id in seen:
            continue
        seen.add(image_id)
        display_url = str(ref.get("url") or source_url)
        hit = index.get(next(iter(_url_keys(source_url)), "")) if _url_keys(source_url) else None
        if hit is None:
            for key in _url_keys(display_url):
                hit = index.get(key)
                if hit is not None:
                    break
        section = hit.get("section", {}) if hit else {}
        section_image = hit.get("image", {}) if hit else {}
        heading = str(section.get("heading") or "")
        section_role = str(section.get("content_role") or "").upper()
        line = section_image.get("line")
        alt = str(ref.get("alt") or section_image.get("alt") or "").strip()
        caption = str(ref.get("caption") or section_image.get("caption") or "").strip()
        role, confidence = classify_image_role(
            alt=alt,
            caption=caption,
            source_path=str(ref.get("source_path") or section.get("source_path") or ""),
            url=source_url,
            section_heading=heading,
            content_role=section_role,
            section_text=str(section.get("raw_content") or ""),
            width=ref.get("width"),
            height=ref.get("height"),
            kind=str(ref.get("kind") or ""),
        )
        override = pref_images.get(image_id, {})
        if override.get("role"):
            role = str(override["role"])
            confidence = 1.0
        role_value = role.value if isinstance(role, ImageRole) else str(role).upper()
        if role_value not in IMAGE_ROLE_VALUES:
            role_value = ImageRole.UNKNOWN.value

        reason = ""
        allowed = True
        if override.get("enabled") is False:
            allowed, reason = False, "用户手动禁用"
        elif override.get("enabled") is True:
            reason = ""
        elif role in (ImageRole.BADGE.value, ImageRole.AVATAR.value):
            allowed, reason = False, f"默认过滤：{IMAGE_ROLE_LABELS[role]}"
        elif not override.get("enabled"):
            if role in (ImageRole.SPONSOR.value, ImageRole.PROMOTION.value) and not include_promotion:
                allowed, reason = False, f"默认过滤：{IMAGE_ROLE_LABELS[role]}"
            elif role in DEFAULT_NO_AUTO_ROLES:
                allowed, reason = False, f"默认不自动插入：{IMAGE_ROLE_LABELS[role]}（需手动启用）"

        meta = ImageMeta(
            image_id=image_id,
            source_url=source_url,
            local_asset_url=display_url if display_url.startswith("/files/") else "",
            source_id=str(ref.get("source_id") or source_id),
            source_path=str(ref.get("source_path") or ""),
            source_section=heading,
            source_line=int(line) if isinstance(line, (int, float)) else 0,
            alt=alt,
            caption=caption,
            image_role=role_value,
            content_role=section_role,
            relevance_score=float(ref.get("relevance_score") or 0.0),
            confidence=float(confidence),
            exclusion_reason=reason,
            allowed=allowed,
            width=int(ref["width"]) if isinstance(ref.get("width"), (int, float)) else None,
            height=int(ref["height"]) if isinstance(ref.get("height"), (int, float)) else None,
            mime_type=str(ref.get("mime_type") or ""),
        )
        # 用户偏好里的目标章节 / 位置即使图片暂未准入也保留，便于前端回显
        meta.suggested_section_id = str(override.get("target_section_id") or "")
        meta.placement_reason = str(override.get("position") or "")
        result.append(meta)
    return result
