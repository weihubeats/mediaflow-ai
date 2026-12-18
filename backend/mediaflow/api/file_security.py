"""文件响应安全头：统一加固 /files 直链与 /api/v1/assets/{id}/file。

- 所有响应带 ``X-Content-Type-Options: nosniff``，防止 MIME 嗅探；
- SVG 以 ``image/svg+xml`` 返回，但强制 ``Content-Disposition: attachment`` +
  ``Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; sandbox``，
  即使存量/异常 SVG 含活动内容，也不会在应用同源上下文内联执行；
  ``<img src>`` 子资源加载不受 Content-Disposition 影响，正常预览仍可用；
- 位图（PNG/JPEG/WebP/GIF/BMP）保持内联展示，只补 nosniff；
- 其他未知/非图片类型按不可信附件处理（attachment + CSP default-src 'none'）。
"""

from __future__ import annotations

from urllib.parse import quote

SVG_MEDIA_TYPE = "image/svg+xml"
SVG_CSP = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
UNTRUSTED_CSP = "default-src 'none'; sandbox"
RASTER_MEDIA_TYPES = frozenset({
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp",
})


def normalize_media_type(media_type: str | None) -> str:
    return (media_type or "").split(";", 1)[0].strip().lower()


def is_svg_media_type(media_type: str | None) -> bool:
    return normalize_media_type(media_type) == SVG_MEDIA_TYPE


def safe_filename(filename: str | None) -> str:
    raw = (filename or "download").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in raw if ch.isprintable() and ch not in '"\\;\r\n')
    return cleaned.strip()[:120] or "download"


def content_disposition_attachment(filename: str | None) -> str:
    safe = safe_filename(filename)
    ascii_fallback = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in '"\\;' else "_" for ch in safe
    ) or "download"
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(safe, safe='')}"


def apply_file_security_headers(
    response,  # noqa: ANN001 - Starlette/FastAPI Response
    *,
    media_type: str | None,
    filename: str | None = None,
) -> None:
    """按响应类型补充安全头（幂等，可重复调用）。"""
    response.headers["X-Content-Type-Options"] = "nosniff"
    normalized = normalize_media_type(media_type)
    if normalized == SVG_MEDIA_TYPE:
        response.headers["Content-Type"] = SVG_MEDIA_TYPE
        response.headers["Content-Security-Policy"] = SVG_CSP
        response.headers["Content-Disposition"] = content_disposition_attachment(filename)
        response.headers["Referrer-Policy"] = "no-referrer"
        return
    if normalized in RASTER_MEDIA_TYPES:
        # 正常位图允许内联展示，不覆盖 Content-Type / Content-Disposition
        return
    response.headers["Content-Security-Policy"] = UNTRUSTED_CSP
    response.headers["Content-Disposition"] = content_disposition_attachment(filename)
