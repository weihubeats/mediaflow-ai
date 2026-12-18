"""SVG 安全净化与文件响应加固测试。

覆盖：安全 SVG 正常保留、script/foreignObject/事件属性/外部引用/CSS url/import/
DOCTYPE 与实体/data URI/编码与大小写变体/超大与过深/畸形 XML，以及
/api/v1/assets/{id}/file 与 /files 直链的安全响应头与位图预览兼容性。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from mediaflow.core.errors import ValidationError
from mediaflow.services.asset_service import parse_image_bytes
from mediaflow.services.svg_sanitizer import (
    MAX_SVG_BYTES,
    MAX_SVG_DEPTH,
    MAX_SVG_ELEMENTS,
    looks_like_svg,
    sanitize_svg,
)
from tests.conftest import wait_task

SAFE_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="240" height="120" viewBox="0 0 240 120">
  <defs>
    <linearGradient id="grad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#ff0000"/>
      <stop offset="1" stop-color="#0000ff"/>
    </linearGradient>
  </defs>
  <title>示意图</title>
  <desc>安全 SVG 示例</desc>
  <rect x="4" y="4" width="232" height="112" rx="8" fill="url(#grad)" stroke="#333" stroke-width="2"/>
  <circle cx="60" cy="60" r="24" fill="white" opacity="0.8"/>
  <path d="M100 80 L140 40 L180 80 Z" fill="none" stroke="#222" stroke-linejoin="round"/>
  <polyline points="20,100 40,90 60,100" fill="none" stroke="green"/>
  <text x="120" y="110" font-family="Arial" font-size="14" text-anchor="middle">Hello SVG</text>
</svg>
""".encode()


def _sanitized(data: bytes) -> bytes:
    return sanitize_svg(data).data


def _assert_no_active_content(output: bytes) -> None:
    lowered = output.lower()
    for token in (b"<script", b"foreignobject", b"javascript:", b"onload", b"onerror", b"onclick"):
        assert token not in lowered, f"净化结果仍含危险内容 {token!r}: {output[:400]!r}"


# ---------------------------------------------------------------------------
# 正常 SVG：结构、文字、形状、渐变、内部引用保留
# ---------------------------------------------------------------------------


def test_safe_svg_is_preserved_and_renderable():
    parsed = parse_image_bytes(SAFE_SVG)
    assert parsed.format == "SVG"
    assert parsed.ext == "svg"
    assert parsed.mime == "image/svg+xml"
    assert parsed.width == 240 and parsed.height == 120

    output = parsed.data
    assert b"<svg" in output
    assert b'xmlns="http://www.w3.org/2000/svg"' in output
    assert b"viewBox" in output
    for tag in (b"<rect", b"<circle", b"<path", b"<polyline", b"<text", b"<linearGradient", b"<stop"):
        assert tag in output
    assert "示意图".encode() in output
    assert b"Hello SVG" in output
    assert b'fill="url(#grad)"' in output

    # 输出必须是合法 XML 且根为 svg，浏览器 <img> 才能正常渲染
    root = ET.fromstring(output)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"


def test_svg_internal_xlink_reference_is_preserved_with_namespace():
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        b'width="20" height="20"><defs><linearGradient id="g"><stop offset="0" stop-color="red"/>'
        b'</linearGradient></defs><rect width="20" height="20" fill="url(#g)"/>'
        b'<use xlink:href="#g"/></svg>'
    )
    output = _sanitized(svg)
    assert b'xlink:href="#g"' in output
    assert b'xmlns:xlink="http://www.w3.org/1999/xlink"' in output
    ET.fromstring(output)


def test_svg_without_xmlns_gets_svg_namespace():
    output = _sanitized(b'<svg width="10" height="10"><rect width="10" height="10" fill="red"/></svg>')
    assert b'xmlns="http://www.w3.org/2000/svg"' in output
    assert ET.fromstring(output).tag == "{http://www.w3.org/2000/svg}svg"


def test_svg_safe_style_properties_are_kept():
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="5" height="5" '
        b'style="fill:red;stroke:blue;opacity:0.5"/></svg>'
    )
    output = _sanitized(svg)
    assert b"fill:red" in output
    assert b"stroke:blue" in output
    assert b"opacity:0.5" in output
    ET.fromstring(output)


def test_unsafe_style_attribute_is_dropped_entirely():
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="5" height="5" '
        b'style="fill:red;background-image:url(http://evil.example/x);position:fixed"/></svg>'
    )
    output = _sanitized(svg)
    assert b"url(" not in output.lower()
    assert b"background" not in output.lower()
    assert b"position" not in output.lower()
    assert b"evil.example" not in output.lower()
    assert b"<rect" in output
    ET.fromstring(output)


# ---------------------------------------------------------------------------
# 恶意内容：script / foreignObject / 事件属性 / 外部引用 / CSS / data URI
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><SCRIPT>alert(1)</SCRIPT><rect width="1" height="1"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div xmlns="http://www.w3.org/1999/xhtml"><script>alert(1)</script></div></foreignObject></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><FOREIGNOBJECT><body xmlns="http://www.w3.org/1999/xhtml"/></FOREIGNOBJECT></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><iframe src="https://evil/x"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><html:script xmlns:html="http://www.w3.org/1999/xhtml">alert(1)</html:script></svg>',
    ],
)
def test_rejects_active_elements(payload):
    with pytest.raises(ValidationError):
        parse_image_bytes(payload)


@pytest.mark.parametrize(
    "payload",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10" onload="alert(1)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><circle cx="5" cy="5" r="5"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10" ONERROR="alert(1)" onClick="x()"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><text onmouseover="alert(1)">hi</text></svg>',
    ],
)
def test_strips_event_handler_attributes(payload):
    output = _sanitized(payload)
    _assert_no_active_content(output)
    assert b"<rect" in output or b"<circle" in output or b"<text" in output
    ET.fromstring(output)


@pytest.mark.parametrize(
    "payload",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        b'<a href="javascript:alert(1)"><rect width="5" height="5"/></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        b'<use xlink:href="javascript:alert(1)"/><rect id="ok" width="1" height="1"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><use href="JaVaScRiPt:alert(1)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><a href="&#106;avascript:alert(1)"><rect width="1" height="1"/></a></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1" fill="javascript:alert(1)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1" fill="url(javascript:alert(1))"/></svg>',
    ],
)
def test_strips_javascript_schemes(payload):
    output = _sanitized(payload)
    _assert_no_active_content(output)
    assert b"javascript" not in output.lower()
    ET.fromstring(output)


@pytest.mark.parametrize(
    "payload",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        b'<use href="http://evil.example/x.svg#a"/><rect width="5" height="5"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        b'<use xlink:href="https://evil.example/x.svg#a"/><rect width="5" height="5"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><use href="//evil.example/x.svg#a"/><rect width="5" height="5"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<image href="http://evil.example/x.png" width="10" height="10"/><rect width="5" height="5"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b'<image href="data:image/png;base64,AAAA" width="10" height="10"/><rect width="5" height="5"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="5" height="5" fill="url(http://evil.example/x.svg#a)"/></svg>',
    ],
)
def test_forbids_external_references_and_embedded_images(payload):
    output = _sanitized(payload)
    lowered = output.lower()
    assert b"evil.example" not in lowered
    assert b"<image" not in lowered
    assert b"data:" not in lowered
    assert b"url(http" not in lowered
    assert b"url(https" not in lowered
    assert b"url(//" not in lowered
    assert b"url(data" not in lowered
    assert b"<rect" in output  # 安全形状仍保留
    ET.fromstring(output)


def test_css_url_and_import_are_removed():
    style_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        b"<style>@import url(https://evil.example/a.css); .x{fill:url(http://evil.example/x)}</style>"
        b'<rect class="x" width="5" height="5" fill="red"/></svg>'
    )
    output = _sanitized(style_svg)
    lowered = output.lower()
    assert b"@import" not in lowered
    assert b"url(" not in lowered
    assert b"<style" not in lowered
    assert b"evil.example" not in lowered
    assert b'fill="red"' in output
    ET.fromstring(output)

    attr_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="5" height="5" '
        b'style="fill:url(http://evil.example/x);stroke:red;background:url(javascript:alert(1))"/></svg>'
    )
    output = _sanitized(attr_svg)
    assert b"url(" not in output.lower()
    assert b"javascript" not in output.lower()
    assert b"evil.example" not in output.lower()
    assert b"style=" not in output.lower()
    ET.fromstring(output)


def test_css_escape_obfuscation_is_removed():
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="5" height="5" '
        b'style="fill:u\\72l(http://evil.example/x);stroke:blue"/></svg>'
    )
    output = _sanitized(svg)
    assert b"evil.example" not in output.lower()
    assert b"\\" not in output
    ET.fromstring(output)


# ---------------------------------------------------------------------------
# XML 安全：DOCTYPE / 实体 / 畸形 / 编码与大小写
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        b'<!DOCTYPE svg SYSTEM "http://evil.example/x.dtd">'
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>',
        b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg xmlns="http://www.w3.org/2000/svg"><text>&xxe;</text></svg>',
        b'<!DOCTYPE svg [<!ENTITY a "lol"><!ENTITY b "&a;&a;&a;&a;"><!ENTITY c "&b;&b;&b;&b;">]><svg xmlns="http://www.w3.org/2000/svg"><text>&c;</text></svg>',
    ],
)
def test_rejects_doctype_and_xml_entities(payload):
    with pytest.raises(ValidationError):
        parse_image_bytes(payload)


@pytest.mark.parametrize(
    "payload",
    [
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="10"',
        b'not xml at all',
        b"",
    ],
)
def test_rejects_malformed_xml(payload):
    if payload and not looks_like_svg(payload):
        # 非 XML 开头的内容按普通图片走 Pillow 校验，同样应被拒绝
        with pytest.raises(ValidationError):
            parse_image_bytes(payload)
        return
    with pytest.raises(ValidationError):
        parse_image_bytes(payload)


def test_rejects_non_svg_xml_root():
    with pytest.raises(ValidationError):
        parse_image_bytes(b'<?xml version="1.0"?><rss><channel><title>x</title></channel></rss>')


def test_utf16_encoded_svg_is_normalized_and_sanitized():
    safe = (
        '<?xml version="1.0" encoding="utf-16"?>'
        '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="20">'
        '<rect width="30" height="20" onload="alert(1)"/></svg>'
    ).encode("utf-16")
    assert looks_like_svg(safe)
    output = _sanitized(safe)
    assert b"onload" not in output.lower()
    assert b'encoding="UTF-8"' in output or b"encoding='utf-8'" in output
    assert ET.fromstring(output).tag == "{http://www.w3.org/2000/svg}svg"

    evil = '<?xml version="1.0" encoding="utf-16"?><svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'.encode("utf-16")
    with pytest.raises(ValidationError):
        parse_image_bytes(evil)


def test_mixed_case_tags_and_attributes_are_normalized():
    svg = (
        b'<SVG XMLNS="http://www.w3.org/2000/svg" WIDTH="10" HEIGHT="10">'
        b'<RECT WIDTH="5" HEIGHT="5" FILL="red" ONLOAD="alert(1)"/></SVG>'
    )
    output = _sanitized(svg)
    assert b"onload" not in output.lower()
    assert b"<rect" in output
    assert ET.fromstring(output).tag == "{http://www.w3.org/2000/svg}svg"


def test_cdata_text_cannot_inject_elements():
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg"><desc>'
        b"<![CDATA[<script>alert(1)</script>]]></desc><rect width=\"1\" height=\"1\"/></svg>"
    )
    output = _sanitized(svg)
    assert b"<script" not in output.lower()
    assert b"&lt;script&gt;" in output
    ET.fromstring(output)


# ---------------------------------------------------------------------------
# 资源限制：超大 / 过深 / 元素过多
# ---------------------------------------------------------------------------


def test_rejects_oversized_svg():
    payload = b'<svg xmlns="http://www.w3.org/2000/svg">' + b" " * (MAX_SVG_BYTES + 1) + b"</svg>"
    with pytest.raises(ValidationError):
        parse_image_bytes(payload)


def test_rejects_deeply_nested_svg():
    depth = MAX_SVG_DEPTH + 5
    payload = (
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        + b"<g>" * depth
        + b'<rect width="1" height="1"/>'
        + b"</g>" * depth
        + b"</svg>"
    )
    with pytest.raises(ValidationError):
        parse_image_bytes(payload)


def test_rejects_too_many_elements():
    payload = (
        b'<svg xmlns="http://www.w3.org/2000/svg">'
        + b'<rect width="1" height="1"/>' * (MAX_SVG_ELEMENTS + 1)
        + b"</svg>"
    )
    with pytest.raises(ValidationError):
        parse_image_bytes(payload)


# ---------------------------------------------------------------------------
# 下载链路：保存的是净化后的 SVG
# ---------------------------------------------------------------------------


async def test_downloaded_svg_is_sanitized_on_disk(app, client, image_http_server):
    # script 会被直接拒绝；这里用仅含事件属性/外部引用的样本验证落盘净化
    raw = (
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="40" height="30">'
        b'<rect width="40" height="30" onload="alert(2)" fill="red"/>'
        b'<use xlink:href="http://evil.example/x.svg#a"/>'
        b'<style>@import url(https://evil.example/a.css);</style></svg>'
    )
    image_http_server.routes["/evil.svg"] = {"body": raw, "ctype": "image/svg+xml"}
    resp = await client.post("/api/v1/assets/download", json={"url": f"{image_http_server.url}/evil.svg"})
    assert resp.status_code == 200
    task = await wait_task(client, resp.json()["id"])
    assert task["status"] == "SUCCESS", task

    assets = (await client.get("/api/v1/assets")).json()["items"]
    asset = assets[0]
    assert asset["format"] == "SVG" and asset["mime"] == "image/svg+xml"
    stored = app.state.container.storage.resolve(asset["relative_path"]).read_bytes()
    assert b"onload" not in stored.lower()
    assert b"evil.example" not in stored.lower()
    assert b"@import" not in stored.lower()
    assert b"<rect" in stored
    ET.fromstring(stored)


# ---------------------------------------------------------------------------
# 文件响应安全头（/api/v1/assets/{id}/file 与 /files 直链）
# ---------------------------------------------------------------------------


async def test_svg_file_response_headers_are_hardened(app, client, image_http_server):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><rect width="20" height="20" fill="blue"/></svg>'
    image_http_server.routes["/logo.svg"] = {"body": svg, "ctype": "image/svg+xml"}
    resp = await client.post("/api/v1/assets/download", json={"url": f"{image_http_server.url}/logo.svg"})
    task = await wait_task(client, resp.json()["id"])
    assert task["status"] == "SUCCESS", task
    asset = (await client.get("/api/v1/assets")).json()["items"][0]

    for url in (f"/api/v1/assets/{asset['id']}/file", asset["file_url"]):
        file_resp = await client.get(url)
        assert file_resp.status_code == 200
        headers = {k.lower(): v for k, v in file_resp.headers.items()}
        assert headers["content-type"].startswith("image/svg+xml")
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["content-disposition"].startswith("attachment;")
        csp = headers["content-security-policy"]
        assert "default-src 'none'" in csp
        assert "sandbox" in csp
        # 响应体仍是合法 SVG，可作为 <img> 子资源渲染
        root = ET.fromstring(file_resp.content)
        assert root.tag == "{http://www.w3.org/2000/svg}svg"


async def test_legacy_svg_file_is_served_with_sandbox_headers(app, client):
    """存量未净化 SVG 直接落盘：响应头仍阻止同源内联执行。"""
    storage = app.state.container.storage
    key = await storage.save(
        "images/legacy/evil.svg",
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>alert(1)</script></svg>',
    )
    resp = await client.get(f"/files/{key}")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("image/svg+xml")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-disposition"].startswith("attachment;")
    assert "sandbox" in resp.headers["content-security-policy"]
    assert "default-src 'none'" in resp.headers["content-security-policy"]


async def test_raster_image_response_headers_keep_inline_preview(app, client, image_http_server, png_bytes):
    resp = await client.post("/api/v1/assets/download", json={"url": f"{image_http_server.url}/img.png"})
    task = await wait_task(client, resp.json()["id"])
    assert task["status"] == "SUCCESS", task
    asset = (await client.get("/api/v1/assets")).json()["items"][0]

    for url in (f"/api/v1/assets/{asset['id']}/file", asset["file_url"]):
        file_resp = await client.get(url)
        assert file_resp.status_code == 200
        headers = {k.lower(): v for k, v in file_resp.headers.items()}
        assert headers["content-type"] == "image/png"
        assert headers["x-content-type-options"] == "nosniff"
        disposition = headers.get("content-disposition", "")
        assert not disposition.lower().startswith("attachment")
        assert file_resp.content == png_bytes


async def test_non_image_file_served_as_attachment(app, client):
    storage = app.state.container.storage
    key = await storage.save("misc/page.html", b"<html><body><script>alert(1)</script></body></html>")
    resp = await client.get(f"/files/{key}")
    assert resp.status_code == 200
    headers = {k.lower(): v for k, v in resp.headers.items()}
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["content-disposition"].startswith("attachment;")
    assert "default-src 'none'" in headers["content-security-policy"]
