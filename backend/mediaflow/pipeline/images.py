"""正文配图：只使用来源原始图片（已下载 Asset 优先），不生成、不编造图片。

约定：
- 图片一律以 Markdown `![alt](/files/images/...)` 插入正文；
- 没有本地 Asset 时退回来源原始 http(s) 图片 URL，但不允许模型自行生成/编造图片地址；
- 语义配图：按图片角色与来源章节、文章大纲/章节正文的相关性匹配，不再按章节数量均摊；
- 同一张图只出现一次，图片不连续堆叠，前后必须有语义正文，无合适章节时不插图；
- 旧的 inject_images_into_sections 仅保留兼容（不再由 article_assembly 使用）。
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from mediaflow.pipeline.context import split_markdown_blocks

MAX_ARTICLE_IMAGES = 6

IMAGE_MD_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_HTTP_RE = re.compile(r"^https?://", re.IGNORECASE)
_HEADING_RE = re.compile(r"^#{1,6}\s")


def normalize_image_url(url: str) -> str:
    """归一化图片 URL（去重/复用 Asset 的键）：去空白与 fragment，scheme/host 小写，去默认端口。

    保留 query（带签名的图片地址依赖 query 区分）；`/files/...` 本地地址原样返回。
    """
    raw = str(url or "").strip()
    if not raw:
        return ""
    if raw.startswith("/files/") or not _HTTP_RE.match(raw):
        return raw
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host:
        return raw
    host_part = f"[{host}]" if ":" in host and not host.startswith("[") else host
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = host_part
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host_part}:{port}"
    if parts.username:
        userinfo = parts.username + (f":{parts.password}" if parts.password else "")
        netloc = f"{userinfo}@{netloc}"
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def _clean_alt(text: str, fallback: str = "素材配图", limit: int = 80) -> str:
    alt = re.sub(r"[\[\]\r\n]+", " ", str(text or ""))
    alt = re.sub(r"\s+", " ", alt).strip()
    return (alt or fallback)[:limit]


def image_markdown(ref: dict[str, Any]) -> str:
    url = str(ref.get("url") or "").strip()
    alt = _clean_alt(
        str(ref.get("alt") or ref.get("source_title") or ref.get("source_path") or ""),
    )
    return f"![{alt}]({url})"


def build_image_refs(
    document_images: list[dict[str, Any]] | None,
    assets: list[dict[str, Any]] | None,
    *,
    source_id: str = "",
    source_title: str = "",
) -> list[dict[str, Any]]:
    """合并来源文档中的原始图片与已下载 Asset。

    优先使用本地 Asset（`/files/<relative_path>`），保留原始 URL 作为 source_url；
    文档里有但尚未下载的图片退回原始 http(s) URL（仍属于原图，不生成新图）。
    """
    assets_by_url = {
        normalize_image_url(str(item.get("url") or "")): item
        for item in (assets or [])
        if str(item.get("url") or "").strip()
    }
    refs: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _push(url: str, *, alt: str, source_url: str, source_path: str = "") -> None:
        key = normalize_image_url(url)
        if not is_allowed_image_url(url) or key in seen:
            return
        seen.add(key)
        refs.append({
            "url": url,
            "source_url": source_url,
            "alt": _clean_alt(alt or source_title),
            "source_path": source_path,
            "source_id": source_id,
            "source_title": source_title,
        })

    used_assets: set[str] = set()
    for raw in document_images or []:
        if not isinstance(raw, dict):
            continue
        original = str(raw.get("url") or "").strip()
        if not original:
            continue
        original_key = normalize_image_url(original)
        asset = assets_by_url.get(original_key)
        if asset is not None:
            relative = str(asset.get("relative_path") or "").strip()
            used_assets.add(original_key)
            local_url = f"/files/{relative}" if relative else original
            _push(
                local_url,
                alt=str(raw.get("alt") or ""),
                source_url=original,
                source_path=str(raw.get("source_path") or ""),
            )
        else:
            _push(
                original,
                alt=str(raw.get("alt") or ""),
                source_url=original,
                source_path=str(raw.get("source_path") or ""),
            )

    # 文档里没有记录、但已下载的 Asset 同样属于来源原图
    for original, asset in assets_by_url.items():
        if original in used_assets:
            continue
        relative = str(asset.get("relative_path") or "").strip()
        local_url = f"/files/{relative}" if relative else original
        _push(
            local_url,
            alt=str(asset.get("alt") or ""),
            source_url=original,
            source_path=original,
        )
    return refs


def is_allowed_image_url(url: str) -> bool:
    url = (url or "").strip()
    return url.startswith("/files/") or bool(_HTTP_RE.match(url))


def allowed_image_urls(refs: list[dict[str, Any]] | None) -> set[str]:
    """允许出现在正文里的图片地址：本地 Asset URL 与来源原始 URL。"""
    allowed: set[str] = set()
    for ref in refs or []:
        if not isinstance(ref, dict):
            continue
        for key in ("url", "source_url"):
            value = str(ref.get(key) or "").strip()
            if value and is_allowed_image_url(value):
                allowed.add(value)
    return allowed


def filter_unknown_images(content: str, allowed_urls: set[str]) -> str:
    """删除不在来源原图清单内的图片 Markdown（防止模型自己生成/编造图片）。"""

    def _replace(match: re.Match[str]) -> str:
        url = match.group(2).strip()
        return match.group(0) if url in allowed_urls else ""

    result = IMAGE_MD_RE.sub(_replace, content or "")
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result


def _insert_image_blocks(content: str, image_mds: list[str]) -> str:
    """在章节标题与首段之后插入图片块；多张图按块间隔依次插入。"""
    if not image_mds:
        return content
    blocks = split_markdown_blocks(content)
    if not blocks:
        return "\n\n".join(image_mds)
    has_heading = bool(_HEADING_RE.match(blocks[0].lstrip()))
    base = 2 if has_heading else 1
    inserts: dict[int, list[str]] = {}
    for index, md in enumerate(image_mds):
        pos = min(base + index * 2, len(blocks))
        inserts.setdefault(pos, []).append(md)
    result: list[str] = []
    for index in range(len(blocks) + 1):
        if index in inserts:
            result.extend(inserts[index])
        if index < len(blocks):
            result.append(blocks[index])
    return "\n\n".join(result)


def inject_images_into_sections(
    sections: list[str],
    refs: list[dict[str, Any]] | None,
    *,
    max_images: int = MAX_ARTICLE_IMAGES,
) -> tuple[list[str], list[dict[str, Any]], list[str]]:
    """把来源原图确定性地分配到各章节。

    返回 (新章节列表, 已使用图片, 跳过原因列表)。
    跳过原因：already_present（模型已写入）、over_limit（超过配图上限）、invalid（非法地址）。
    """
    contents = [str(section or "").strip() for section in sections]
    existing: set[str] = set()
    for section in contents:
        for match in IMAGE_MD_RE.finditer(section):
            existing.add(match.group(2).strip())

    candidates: list[dict[str, Any]] = []
    skipped: list[str] = []
    for ref in refs or []:
        if not isinstance(ref, dict):
            continue
        url = str(ref.get("url") or "").strip()
        if not is_allowed_image_url(url):
            skipped.append(f"invalid:{url}")
            continue
        if url in existing:
            skipped.append(f"already_present:{url}")
            continue
        if any(str(item.get("url")) == url for item in candidates):
            continue
        if len(candidates) >= max_images:
            skipped.append(f"over_limit:{url}")
            continue
        candidates.append(ref)

    if not candidates or not contents:
        return contents, [], skipped

    count = len(candidates)
    total = len(contents)
    per_section: dict[int, list[str]] = {}
    for index, ref in enumerate(candidates):
        if count == 1:
            section_index = 0
        else:
            section_index = round(index * (total - 1) / (count - 1))
        section_index = min(max(int(section_index), 0), total - 1)
        per_section.setdefault(section_index, []).append(image_markdown(ref))

    updated = [
        _insert_image_blocks(content, per_section.get(index, []))
        for index, content in enumerate(contents)
    ]
    used = [
        {
            "url": str(ref.get("url") or ""),
            "alt": _clean_alt(str(ref.get("alt") or ref.get("source_title") or "")),
            "source_url": str(ref.get("source_url") or ""),
        }
        for ref in candidates
    ]
    return updated, used, skipped


# ---------------------------------------------------------------------------
# 语义配图：图片描述 ↔ 大纲/章节内容的相关性匹配
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"[a-z][a-z0-9_+#.-]{1,}|[\u4e00-\u9fff]{2,8}")
_GENERIC_ALTS = {
    "image", "images", "img", "screenshot", "图片", "截图", "图", "untitled",
    "logo", "banner", "photo", "diagram", "source image", "素材配图",
}
_ROLE_TOKENS = {
    "ARCHITECTURE": ("architecture", "架构", "模块", "系统", "component", "拓扑"),
    "PERFORMANCE": ("performance", "benchmark", "性能", "吞吐", "延迟", "压测", "基准"),
    "SCREENSHOT": ("screenshot", "editor", "界面", "截图", "控制台", "功能", "feature"),
    "DEMO": ("demo", "演示", "预览", "preview"),
    "DIAGRAM": ("flow", "diagram", "流程", "调用链", "架构"),
    "HERO": ("overview", "介绍", "概览", "项目", "intro"),
}
_SECTION_ROLE_HINTS = {
    "architecture": ("architecture", "架构", "技术架构", "系统设计", "技术原理", "实现"),
    "performance": ("performance", "benchmark", "性能", "基准", "吞吐", "延迟", "压测"),
    "feature": ("feature", "功能", "特性", "能力", "产品", "编辑器"),
    "demo": ("demo", "演示", "案例", "实战", "效果"),
    "overview": ("overview", "介绍", "概览", "背景", "是什么", "简介"),
}
_POSITION_KEYWORDS = {
    "after_point": ("观点", "认为", "关键", "值得注意", "事实上", "结论", "因此", "核心"),
    "after_feature": ("功能", "支持", "特性", "能力", "提供", "实现"),
    "after_performance": ("性能", "吞吐", "延迟", "基准", "测试", "毫秒", "qps", "fps"),
    "after_architecture": ("架构", "模块", "组件", "分层", "流程", "链路", "层"),
}
_MIN_MATCH_SCORE = 0.32
MAX_SECTION_IMAGES = 1
MIN_SECTION_GAP = 1  # 每个章节最多一张图；相邻章节可各有一张，但图片之间始终有正文隔开


def _tokens(text: str) -> set[str]:
    """中英文混合分词：英文整词 + 中文 2-gram（不需要外部分词依赖）。"""
    raw = (text or "").lower()
    tokens: set[str] = set()
    for match in _TOKEN_RE.finditer(raw):
        word = match.group(0)
        tokens.add(word)
        if re.fullmatch(r"[\u4e00-\u9fff]+", word):
            tokens.update(word[i:i + 2] for i in range(len(word) - 1))
            if len(word) <= 4:
                tokens.add(word)
    return tokens


def _section_role(title: str, content: str) -> str:
    head = f"{title} {content[:600]}".lower()
    for role, hints in _SECTION_ROLE_HINTS.items():
        if any(hint in head for hint in hints):
            return role
    return ""


def _position_for(role: str, section_role: str) -> str:
    if role == "PERFORMANCE":
        return "after_performance"
    if role in ("ARCHITECTURE", "DIAGRAM"):
        return "after_architecture"
    if role in ("SCREENSHOT", "DEMO", "HERO"):
        return "after_feature" if section_role in ("feature", "demo") else "after_point"
    return "after_point"


def descriptive_alt(meta: dict[str, Any], *, repo_title: str = "") -> str:
    """生成有实际描述的 alt；仓库名/通用词不能充当全部图片的 alt。"""
    from mediaflow.sources.github.images import IMAGE_ROLE_LABELS, ImageRole

    raw = _clean_alt(str(meta.get("alt") or ""), fallback="")
    generic = raw.strip().lower() in _GENERIC_ALTS
    repo = (repo_title or "").strip().lower()
    if raw and not generic and (not repo or raw.strip().lower() != repo):
        return raw[:80]
    role = str(meta.get("image_role") or ImageRole.UNKNOWN.value)
    label = IMAGE_ROLE_LABELS.get(ImageRole(role), "来源图片") if role in ImageRole._value2member_map_ else "来源图片"
    section = str(meta.get("source_section") or "").strip()
    parts = [label]
    if section:
        parts.append(section)
    elif str(meta.get("source_path") or "").strip():
        parts.append("项目素材")
    return _clean_alt("：".join(parts), fallback="")


def match_images_to_sections(
    sections: list[dict[str, Any]],
    metadata: list[dict[str, Any]] | None,
    *,
    max_images: int = MAX_ARTICLE_IMAGES,
) -> tuple[list[dict[str, Any]], list[str]]:
    """把准入图片与文章章节做确定性语义匹配。

    返回 (placements, skipped_reason)。每张图最多命中一个章节，每个章节最多一张图；
    没有达到相关性阈值或没有合适章节时宁可不插图。
    """
    from mediaflow.sources.github.images import IMAGE_ROLE_LABELS, ImageRole

    def _as_meta_dict(item: Any) -> dict[str, Any]:
        if hasattr(item, "to_dict"):
            return dict(item.to_dict())
        return item if isinstance(item, dict) else {}

    entries = [s for s in sections if isinstance(s, dict)]
    skipped: list[str] = []
    if not entries or not metadata:
        return [], skipped

    images: list[dict[str, Any]] = []
    for meta in (_as_meta_dict(item) for item in metadata):
        if not isinstance(meta, dict) or not meta.get("allowed", True):
            skipped.append(f"not_allowed:{meta.get('image_id', '')}")
            continue
        url = str(meta.get("local_asset_url") or meta.get("source_url") or "").strip()
        if not is_allowed_image_url(url):
            skipped.append(f"invalid:{meta.get('image_id', '')}")
            continue
        images.append({**meta, "url": url})

    scored: list[dict[str, Any]] = []
    for image in images:
        role = str(image.get("image_role") or ImageRole.UNKNOWN.value)
        descriptor = " ".join(filter(None, (
            str(image.get("alt") or ""), str(image.get("caption") or ""),
            str(image.get("source_section") or ""), str(image.get("source_path") or ""),
        )))
        image_tokens = _tokens(descriptor)
        image_tokens.update(_tokens(" ".join(_ROLE_TOKENS.get(role, ()))))
        # 文件名只是弱信号：参与打分但不单独决定角色或匹配
        filename = str(image.get("source_url") or "").rsplit("/", 1)[-1].split("?", 1)[0]
        weak_tokens = _tokens(filename)
        best: dict[str, Any] | None = None
        # 用户显式指定的章节优先：即使自动相关性打分为 0 也按用户意图插图
        forced_id = str(image.get("suggested_section_id") or "")
        for index, section in enumerate(entries):
            sid = str(section.get("section_id") or f"section-{index + 1}")
            if forced_id and sid == forced_id:
                best = {
                    "score": 1.0, "index": index, "section_id": sid,
                    "title": str(section.get("title") or ""),
                    "section_role": _section_role(str(section.get("title") or ""), str(section.get("content") or "")),
                    "keywords": [], "forced": True,
                }
                break
        for index, section in enumerate(entries):
            if best is not None:
                break
            sid = str(section.get("section_id") or f"section-{index + 1}")
            title = str(section.get("title") or "")
            content = str(section.get("content") or "")
            section_role = _section_role(title, content)
            title_tokens = _tokens(title)
            body_tokens = _tokens(content[:4000])
            overlap = image_tokens & (title_tokens | body_tokens)
            if not overlap:
                continue
            title_hits = len(image_tokens & title_tokens)
            weak_hits = len(weak_tokens & (title_tokens | body_tokens))
            score = min(0.85, len(overlap) / max(3, len(image_tokens)) * 0.7)
            score += min(0.2, title_hits * 0.12)
            score += min(0.08, weak_hits * 0.03)
            if role in _ROLE_TOKENS and section_role in _SECTION_ROLE_HINTS:
                if any(hint in f"{title} {content[:600]}".lower() for hint in _ROLE_TOKENS[role]):
                    score += 0.30 if role in ("ARCHITECTURE", "PERFORMANCE") else 0.18
            score += min(0.1, float(image.get("confidence") or 0.0) * 0.1)
            forced = str(image.get("suggested_section_id") or "")
            if forced and forced == sid:
                score = 1.0
            if best is None or score > best["score"]:
                best = {
                    "score": round(score, 3), "index": index, "section_id": sid,
                    "title": title, "section_role": section_role,
                    "keywords": sorted(overlap)[:6], "forced": bool(forced and forced == sid),
                }
        if best is None:
            skipped.append(f"no_section:{image.get('image_id', '')}")
            continue
        if best["score"] < _MIN_MATCH_SCORE and not best["forced"]:
            skipped.append(f"low_relevance:{image.get('image_id', '')}")
            continue
        label = IMAGE_ROLE_LABELS.get(ImageRole(role), "图片") if role in ImageRole._value2member_map_ else "图片"
        position = str(image.get("placement_reason") or "") or _position_for(role, best["section_role"])
        if position not in _POSITION_KEYWORDS and position != "section_start":
            position = _position_for(role, best["section_role"])
        reason = (
            f"{label}与章节「{best['title'] or best['section_id']}」语义相关"
            f"（关键词：{'、'.join(best['keywords']) or '用户指定'}；相关度 {best['score']:.2f}）"
        )
        if best["forced"]:
            reason = f"用户手动指定插入章节「{best['title'] or best['section_id']}」"
        scored.append({
            "image_id": str(image.get("image_id") or ""),
            "target_section_id": best["section_id"],
            "section_index": best["index"],
            "relevance_score": best["score"],
            "placement_reason": reason,
            "position": position,
            "forced": best["forced"],
            "image": image,
        })

    scored.sort(key=lambda item: (-item["relevance_score"], item["section_index"]))
    used_sections: set[int] = set()
    placements: list[dict[str, Any]] = []
    for item in scored:
        index = item["section_index"]
        if index in used_sections:
            skipped.append(f"section_taken:{item['image_id']}")
            continue
        if not item["forced"] and any(abs(index - used) < MIN_SECTION_GAP for used in used_sections):
            skipped.append(f"adjacent_section:{item['image_id']}")
            continue
        if len(placements) >= max_images:
            skipped.append(f"over_limit:{item['image_id']}")
            continue
        used_sections.add(index)
        placements.append(item)
    placements.sort(key=lambda item: item["section_index"])
    return placements, skipped


def _insert_position(blocks: list[str], position: str) -> int | None:
    """在章节块中选择插入点：保证图片前后都有正文语义。"""
    if not blocks:
        return None
    body_start = 1 if _HEADING_RE.match(blocks[0].lstrip()) else 0
    if body_start >= len(blocks):
        return None
    if position == "section_start":
        return body_start
    keywords = _POSITION_KEYWORDS.get(position, ())
    for index in range(body_start, len(blocks)):
        block = blocks[index].lower()
        if IMAGE_MD_RE.search(blocks[index]):
            continue
        if any(word in block for word in keywords):
            # 命中块之后插入；确保后面还有正文块，否则退回到其前面
            if index + 1 < len(blocks) and not IMAGE_MD_RE.search(blocks[index + 1]):
                return index + 1
            if index > body_start:
                return index
    # 没有关键词命中：章节标题之后的第一个正文段落之后（其后仍有正文时才插）
    if body_start + 1 < len(blocks) and not IMAGE_MD_RE.search(blocks[body_start]):
        return body_start + 1
    if body_start < len(blocks) and not IMAGE_MD_RE.search(blocks[body_start]):
        return body_start
    return None


def inject_semantic_images(
    sections: list[dict[str, Any]],
    placements: list[dict[str, Any]],
    metadata: list[dict[str, Any]] | None = None,
    *,
    repo_title: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """按语义匹配结果插图；返回 (更新后的章节, 已用图片, 跳过原因)。"""
    updated = [dict(section) for section in sections]
    used: list[dict[str, Any]] = []
    skipped: list[str] = []
    meta_by_id: dict[str, dict[str, Any]] = {}
    for item in metadata or []:
        data = item.to_dict() if hasattr(item, "to_dict") else item
        if isinstance(data, dict):
            meta_by_id[str(data.get("image_id") or "")] = data
    present: set[str] = set()
    for section in updated:
        for match in IMAGE_MD_RE.finditer(str(section.get("content") or "")):
            present.add(normalize_image_url(match.group(2).strip()))

    for placement in placements:
        image = dict(placement.get("image") or {})
        image_id = str(placement.get("image_id") or image.get("image_id") or "")
        meta = meta_by_id.get(image_id, image)
        url = str(
            image.get("url") or image.get("local_asset_url") or meta.get("local_asset_url")
            or meta.get("source_url") or ""
        ).strip()
        key = normalize_image_url(url)
        if not is_allowed_image_url(url):
            skipped.append(f"invalid:{image_id}")
            continue
        if key in present:
            skipped.append(f"already_present:{image_id}")
            continue
        alt = descriptive_alt(meta, repo_title=repo_title)
        if not alt:
            skipped.append(f"no_descriptive_alt:{image_id}")
            continue
        target_id = str(placement.get("target_section_id") or "")
        matches = [
            index for index, section in enumerate(updated)
            if str(section.get("section_id") or f"section-{index + 1}") == target_id
        ]
        if not matches:
            skipped.append(f"section_missing:{image_id}")
            continue
        index = matches[0]
        content = str(updated[index].get("content") or "").strip()
        blocks = split_markdown_blocks(content)
        insert_at = _insert_position(blocks, str(placement.get("position") or "after_point"))
        if insert_at is None:
            skipped.append(f"no_semantic_context:{image_id}")
            continue
        # 不与其他图片相邻：前后块若已是图片则微调插入点
        if insert_at > 0 and IMAGE_MD_RE.search(blocks[insert_at - 1]):
            insert_at -= 1
        if insert_at < len(blocks) and IMAGE_MD_RE.search(blocks[insert_at]):
            insert_at += 1
        blocks.insert(insert_at, f"![{alt}]({url})")
        updated[index]["content"] = "\n\n".join(blocks)
        present.add(key)
        used.append({
            "image_id": image_id,
            "url": url,
            "alt": alt,
            "source_url": str(meta.get("source_url") or ""),
            "source_section": str(meta.get("source_section") or ""),
            "image_role": str(meta.get("image_role") or ""),
            "target_section_id": target_id,
            "position": str(placement.get("position") or ""),
            "placement_reason": str(placement.get("placement_reason") or ""),
            "relevance_score": float(placement.get("relevance_score") or 0.0),
        })
    return updated, used, skipped
