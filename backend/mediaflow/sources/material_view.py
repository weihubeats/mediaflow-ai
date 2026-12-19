"""ArticleMaterialView：经过语义筛选的写作素材视图。

- 写作阶段只消费本视图（不含赞助 / 推广正文与推广图片）；
- 事实核查阶段仍可使用 SourceDocument 的完整原文；
- 过滤是规则驱动的确定性结果，排除项与原因全部可追溯；
- 用户偏好（策略 / 章节角色 / 恢复开关）只改变视图，不改动原始来源内容。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from mediaflow.sources.github.markdown_sections import (
    DEFAULT_EXCLUDED_ROLES,
    EXCLUSION_REASONS,
    ROLE_VALUES,
    ContentRole,
    MarkdownSection,
)

STRATEGIES = ("auto", "technical", "business", "include_all")

# 文章主题命中这些词时视为「商业模式 / 融资 / 赞助生态」，自动采用包含赞助内容的策略
_BUSINESS_TOKENS = (
    "商业模式", "商业模型", "盈利模式", "变现", "融资", "赞助生态", "赞助商",
    "赞助体系", "商业化", "business model", "business", "funding", "sponsorship",
    "monetization", "revenue",
)


def detect_business_topic(article_type: str, instruction: str) -> bool:
    """判断文章主题是否就是商业模式 / 融资 / 赞助生态。"""
    text = f"{article_type or ''} {instruction or ''}".lower()
    return any(token in text for token in _BUSINESS_TOKENS)


def resolve_strategy(strategy: str, *, article_type: str = "", instruction: str = "") -> str:
    """把 auto 解析成实际生效策略；显式策略原样保留。"""
    value = (strategy or "auto").strip().lower()
    if value not in STRATEGIES:
        value = "auto"
    if value == "auto":
        return "business" if detect_business_topic(article_type, instruction) else "technical"
    return value


def normalize_overrides(raw: Any) -> list[dict[str, Any]]:
    """清洗用户手动调整项：只允许已知章节 key、合法角色和布尔开关。"""
    result: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return result
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = str(item.get("section_key") or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        entry: dict[str, Any] = {"section_key": key}
        if isinstance(item.get("included"), bool):
            entry["included"] = item["included"]
        role = str(item.get("role") or "").strip().upper()
        if role in ROLE_VALUES:
            entry["role"] = role
        if len(entry) > 1:
            result.append(entry)
    return result


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if limit <= 0 or len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…（已截断）"


def _section_text(section: dict[str, Any]) -> str:
    heading = str(section.get("heading") or "").strip()
    content = str(section.get("raw_content") or "").strip()
    return f"### {heading}\n{content}".strip() if heading else content


def _url_variants(url: str) -> set[str]:
    value = (url or "").strip().split("#", 1)[0].split("?", 1)[0]
    if not value:
        return set()
    variants = {value}
    if "/" in value:
        variants.add(value.rstrip("/").rsplit("/", 1)[-1])
    return {v.lower() for v in variants if v}


@dataclass
class ArticleMaterialView:
    """写作阶段可用的筛选素材集合（全部为可序列化字段）。"""

    strategy: str = "technical"
    project_overview: str = ""
    features: list[str] = field(default_factory=list)
    architecture: str = ""
    performance_evidence: list[str] = field(default_factory=list)
    key_implementation: str = ""
    limitations: list[str] = field(default_factory=list)
    available_images: list[dict[str, Any]] = field(default_factory=list)
    fact_citations: list[dict[str, Any]] = field(default_factory=list)
    excluded_content: list[dict[str, Any]] = field(default_factory=list)
    excluded_images: list[dict[str, Any]] = field(default_factory=list)
    included_sections: list[dict[str, Any]] = field(default_factory=list)
    business_context: list[str] = field(default_factory=list)
    restored_content: list[str] = field(default_factory=list)
    installation: str = ""
    documentation: str = ""
    demos: list[str] = field(default_factory=list)
    community: list[str] = field(default_factory=list)
    override_applied: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "project_overview": self.project_overview,
            "features": self.features,
            "architecture": self.architecture,
            "performance_evidence": self.performance_evidence,
            "key_implementation": self.key_implementation,
            "limitations": self.limitations,
            "available_images": self.available_images,
            "fact_citations": self.fact_citations,
            "excluded_content": self.excluded_content,
            "excluded_images": self.excluded_images,
            "included_sections": self.included_sections,
            "business_context": self.business_context,
            "restored_content": self.restored_content,
            "installation": self.installation,
            "documentation": self.documentation,
            "demos": self.demos,
            "community": self.community,
            "override_applied": self.override_applied,
            "warnings": self.warnings,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ArticleMaterialView:
        data = data if isinstance(data, dict) else {}
        return cls(
            strategy=str(data.get("strategy") or "technical"),
            project_overview=str(data.get("project_overview") or ""),
            features=list(data.get("features") or []),
            architecture=str(data.get("architecture") or ""),
            performance_evidence=list(data.get("performance_evidence") or []),
            key_implementation=str(data.get("key_implementation") or ""),
            limitations=[str(x) for x in (data.get("limitations") or [])],
            available_images=[dict(x) for x in (data.get("available_images") or []) if isinstance(x, dict)],
            fact_citations=[dict(x) for x in (data.get("fact_citations") or []) if isinstance(x, dict)],
            excluded_content=[dict(x) for x in (data.get("excluded_content") or []) if isinstance(x, dict)],
            excluded_images=[dict(x) for x in (data.get("excluded_images") or []) if isinstance(x, dict)],
            included_sections=[dict(x) for x in (data.get("included_sections") or []) if isinstance(x, dict)],
            business_context=[str(x) for x in (data.get("business_context") or [])],
            restored_content=[str(x) for x in (data.get("restored_content") or [])],
            installation=str(data.get("installation") or ""),
            documentation=str(data.get("documentation") or ""),
            demos=[str(x) for x in (data.get("demos") or [])],
            community=[str(x) for x in (data.get("community") or [])],
            override_applied=[dict(x) for x in (data.get("override_applied") or []) if isinstance(x, dict)],
            warnings=[str(x) for x in (data.get("warnings") or [])],
        )

    def to_prompt_text(self, max_chars: int = 12000) -> str:
        """渲染为写作 Prompt 使用的确定性文本。

        被排除章节只输出「标题 + 原因」，绝不把推广正文塞回写作上下文。
        """
        blocks: list[str] = [
            f"【素材视图 · 过滤策略 {self.strategy}】",
            "以下素材已按章节语义筛选；「被排除内容」仅供核对，不要写入正文。",
            "== 项目介绍 ==",
            _clip(self.project_overview, 2400),
        ]
        if self.features:
            blocks.append("== 功能 ==")
            blocks.append("\n".join(f"- {_clip(item, 900)}" for item in self.features[:8]))
        if self.architecture:
            blocks.append("== 技术架构 ==")
            blocks.append(_clip(self.architecture, 2400))
        if self.performance_evidence:
            blocks.append("== 性能证据 ==")
            blocks.append("\n".join(f"- {_clip(item, 700)}" for item in self.performance_evidence[:8]))
        if self.key_implementation:
            blocks.append("== 关键实现 ==")
            blocks.append(_clip(self.key_implementation, 2400))
        if self.limitations:
            blocks.append("== 重要限制 ==")
            blocks.append("\n".join(f"- {_clip(item, 600)}" for item in self.limitations[:6]))
        if self.installation:
            blocks.append("== 安装与使用 ==")
            blocks.append(_clip(self.installation, 1400))
        if self.documentation:
            blocks.append("== 文档指引 ==")
            blocks.append(_clip(self.documentation, 1400))
        if self.demos:
            blocks.append("== 演示与截图 ==")
            blocks.append("\n".join(f"- {_clip(item, 600)}" for item in self.demos[:6]))
        if self.business_context:
            blocks.append("== 商业 / 赞助背景（文章主题相关，本次允许使用） ==")
            blocks.append("\n".join(f"- {_clip(item, 900)}" for item in self.business_context[:8]))
        if self.restored_content:
            blocks.append("== 用户手动恢复的内容（本次允许使用） ==")
            blocks.append("\n".join(f"- {_clip(item, 900)}" for item in self.restored_content[:8]))
        if self.community:
            blocks.append("== 社区 ==")
            blocks.append("\n".join(f"- {_clip(item, 500)}" for item in self.community[:6]))
        if self.available_images:
            blocks.append("== 可用图片（仅可使用来源原图） ==")
            blocks.append("\n".join(
                f"- {_clip(str(img.get('alt') or '来源图片'), 80)} ｜ {img.get('source_path', '')}"
                for img in self.available_images[:12]
            ))
        if self.fact_citations:
            blocks.append("== 事实引用（可追溯） ==")
            blocks.append("\n".join(
                f"- {cite.get('path', '')}：{_clip(str(cite.get('excerpt') or ''), 160)}"
                for cite in self.fact_citations[:12]
            ))
        if self.excluded_content:
            blocks.append("== 被排除内容（禁止写入正文） ==")
            blocks.append("\n".join(
                f"- [{item.get('role', '')}] {item.get('heading') or '(无标题)'}：{item.get('reason', '')}"
                for item in self.excluded_content[:12]
            ))
        return _clip("\n\n".join(blocks), max_chars)


def _analysis_sections(analysis: dict[str, Any] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    if not isinstance(analysis, dict):
        return result
    for item in analysis.get("sections") or []:
        if isinstance(item, dict) and item.get("key"):
            result[str(item["key"])] = str(item.get("content") or "")
    return result


def _match_section_for_image(image: dict[str, Any], by_url: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    for candidate in (image.get("source_url"), image.get("url")):
        for value in _url_variants(str(candidate or "")):
            hit = by_url.get(value)
            if hit is not None:
                return hit
    return None


def build_material_view(
    sections: list[MarkdownSection | dict[str, Any]],
    images: list[dict[str, Any]] | None = None,
    analysis: dict[str, Any] | None = None,
    *,
    strategy: str = "auto",
    article_type: str = "",
    instruction: str = "",
    overrides: list[dict[str, Any]] | None = None,
) -> ArticleMaterialView:
    """根据章节语义、用户偏好与仓库分析报告构建写作素材视图。"""
    effective = resolve_strategy(strategy, article_type=article_type, instruction=instruction)
    include_excluded = effective in ("business", "include_all")
    override_map = {item["section_key"]: item for item in normalize_overrides(overrides)}
    view = ArticleMaterialView(strategy=effective)
    image_section_by_url: dict[str, dict[str, Any]] = {}
    section_data: list[dict[str, Any]] = []
    seen_excluded_images: set[str] = set()

    for raw in sections:
        data = raw.to_dict() if isinstance(raw, MarkdownSection) else dict(raw)
        key = str(data.get("key") or "")
        if not key:
            continue
        section_data.append(data)
        for img in data.get("images") or []:
            if not isinstance(img, dict):
                continue
            # provider 注解同时给出原文 src 与解析后的绝对 URL，两者都建立索引
            for field_name in ("url", "resolved_url"):
                for url in _url_variants(str(img.get(field_name) or "")):
                    image_section_by_url.setdefault(url, data)

    for data in section_data:
        key = str(data.get("key") or "")
        role = str(data.get("content_role") or ContentRole.UNKNOWN.value).upper()
        if role not in ROLE_VALUES:
            role = ContentRole.UNKNOWN.value
        override = override_map.get(key)
        forced_include = bool(override and override.get("included") is True)
        forced_exclude = bool(override and override.get("included") is False)
        if override and override.get("role") in ROLE_VALUES:
            role = str(override["role"])
            view.override_applied.append({
                "section_key": key, "heading": data.get("heading", ""),
                "role": role, "action": "手动调整分类",
            })
        excluded = (role in DEFAULT_EXCLUDED_ROLES and not include_excluded) or forced_exclude
        if forced_include:
            excluded = False
            view.override_applied.append({
                "section_key": key, "heading": data.get("heading", ""),
                "role": role, "action": "手动恢复纳入",
            })

        heading = str(data.get("heading") or "").strip()
        text = _section_text(data)
        meta = {
            "key": key, "heading": heading, "role": role,
            "heading_level": data.get("heading_level", 0),
            "start_line": data.get("start_line", 0), "end_line": data.get("end_line", 0),
            "source_path": data.get("source_path", "README.md"),
        }

        if excluded:
            reason = EXCLUSION_REASONS.get(role, "用户手动标记为排除") if not forced_exclude else "用户手动标记为排除"
            view.excluded_content.append({
                **meta,
                "reason": reason,
                "preview": _clip(str(data.get("raw_content") or ""), 240),
                "image_urls": [str(img.get("url") or "") for img in (data.get("images") or []) if isinstance(img, dict)],
                "link_urls": [str(link.get("url") or "") for link in (data.get("links") or []) if isinstance(link, dict)],
            })
            for img in data.get("images") or []:
                if not isinstance(img, dict):
                    continue
                img_url = str(img.get("resolved_url") or img.get("url") or "")
                normalized_img = re.sub(r"[?#].*$", "", img_url).lower()
                if not img_url or normalized_img in seen_excluded_images:
                    continue
                seen_excluded_images.add(normalized_img)
                view.excluded_images.append({
                    "url": img_url,
                    "alt": str(img.get("alt") or ""),
                    "source_path": data.get("source_path", "README.md"),
                    "section": heading,
                    "role": role,
                    "reason": reason,
                })
            continue

        view.included_sections.append(meta)
        if role == ContentRole.PROJECT_OVERVIEW.value:
            view.project_overview = (view.project_overview + "\n\n" + text).strip()
        elif role == ContentRole.FEATURE.value:
            view.features.append(text)
        elif role == ContentRole.ARCHITECTURE.value:
            view.architecture = (view.architecture + "\n\n" + text).strip()
        elif role == ContentRole.PERFORMANCE.value:
            view.performance_evidence.append(text)
        elif role == ContentRole.INSTALLATION.value:
            view.installation = (view.installation + "\n\n" + text).strip()
        elif role == ContentRole.DOCUMENTATION.value:
            view.documentation = (view.documentation + "\n\n" + text).strip()
        elif role in (ContentRole.DEMO.value, ContentRole.SCREENSHOT.value):
            view.demos.append(text)
        elif role == ContentRole.COMMUNITY.value:
            view.community.append(text)
        elif role == ContentRole.AUTHOR_NOTICE.value:
            view.limitations.append(text)
        elif role in (ContentRole.SPONSOR.value, ContentRole.PROMOTION.value):
            # 商业模式 / 融资 / 赞助生态文章：赞助与推广内容作为背景事实纳入；
            # 技术文章里用户手动恢复的章节同样进入视图（尊重人工判断）。
            if forced_include:
                view.restored_content.append(text)
            elif include_excluded:
                view.business_context.append(text)

    # 图片：来源原图清单中落在排除章节内的图片不进入写作视图（原文仍完整保留）
    seen_available: set[str] = set()
    excluded_keys = {str(item.get("key") or "") for item in view.excluded_content}
    excluded_by_key = {str(item.get("key") or ""): item for item in view.excluded_content}
    for image in images or []:
        if not isinstance(image, dict):
            continue
        url = str(image.get("source_url") or image.get("url") or "").strip()
        owner_section = _match_section_for_image(image, image_section_by_url)
        if owner_section is not None:
            owner_key = str(owner_section.get("key") or "")
            excluded_hit = excluded_by_key.get(owner_key) if owner_key in excluded_keys else None
            if excluded_hit is not None:
                normalized_excluded = re.sub(r"[?#].*$", "", url).lower()
                if url and normalized_excluded not in seen_excluded_images:
                    seen_excluded_images.add(normalized_excluded)
                    view.excluded_images.append({
                        "url": url,
                        "alt": str(image.get("alt") or ""),
                        "source_path": str(image.get("source_path") or ""),
                        "section": owner_section.get("heading", ""),
                        "role": owner_section.get("content_role", ""),
                        "reason": excluded_hit["reason"],
                    })
                continue
        normalized = re.sub(r"[?#].*$", "", url).lower()
        if not url or normalized in seen_available:
            continue
        seen_available.add(normalized)
        view.available_images.append({
            "url": url,
            "display_url": str(image.get("url") or ""),
            "alt": str(image.get("alt") or ""),
            "source_path": str(image.get("source_path") or ""),
            "source_id": str(image.get("source_id") or ""),
            "section": str((owner_section or {}).get("heading") or ""),
        })

    # 事实引用与限制：来自 RepositoryAnalysis 的确定性事实（完整原文仍供事实核查阶段使用）
    analysis_map = _analysis_sections(analysis)
    view.key_implementation = analysis_map.get("key_implementation_details", "")
    limitations = analysis_map.get("limitations", "")
    if limitations:
        view.limitations.extend(line.strip("-* ") for line in limitations.splitlines() if line.strip())
    for item in (analysis.get("evidence_index") if isinstance(analysis, dict) else None) or []:
        if not isinstance(item, dict):
            continue
        view.fact_citations.append({
            "path": str(item.get("path") or ""),
            "excerpt": str(item.get("excerpt") or ""),
            "location": str(item.get("location") or ""),
            "evidence_type": str(item.get("evidence_type") or ""),
        })

    if not view.project_overview and section_data:
        view.warnings.append("未识别到明确的项目介绍章节，请检查 README 结构")
    if not view.features:
        view.warnings.append("未识别到功能章节，功能描述可能需要人工补充")
    return view
