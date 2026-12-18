"""正文配图：只使用来源原始图片（已下载 Asset 优先），不生成、不编造图片。

约定：
- 图片一律以 Markdown `![alt](/files/images/...)` 插入正文；
- 没有本地 Asset 时退回来源原始 http(s) 图片 URL，但不允许模型自行生成/编造图片地址；
- 插入位置由确定性算法分配（按章节均摊，落在章节标题+首段之后），与模型无关；
- 同一张图只出现一次：模型或前文已包含的 URL 不再重复插入。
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
