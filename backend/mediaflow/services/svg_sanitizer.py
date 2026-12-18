"""SVG 安全净化：defusedxml 安全解析 + nh3（Rust ammonia）元素/属性白名单。

安全策略（不依赖黑名单正则）：

1. 解析前硬限制：字节上限、元素数量上限、嵌套深度上限，避免超大/过深 XML 消耗资源；
2. ``defusedxml`` 安全解析：禁止 DOCTYPE、内部/外部实体、外部引用与畸形 XML，
   从根源阻断 XXE、实体扩展（Billion Laughs）与 DTD 攻击；
3. 解析后的结构校验：根元素必须是 ``<svg>``；出现 ``script`` / ``foreignObject`` /
   非 SVG 命名空间元素等主动内容直接拒绝（``ValidationError``）；
4. 统一重新序列化为 UTF-8 XML 文本后交给 ``nh3``（维护中的 ammonia 绑定）按白名单净化：
   - 只保留静态 SVG 元素（形状/文字/渐变/裁剪/滤镜等），未知元素被剥离；
   - 只保留安全属性，所有 ``on*`` 事件属性被剥离；
   - ``href`` / ``xlink:href`` 只允许内部 ``#id`` 引用，外部 URL / ``javascript:`` / ``data:`` 一律剥离；
   - 绘制类属性（``fill`` / ``stroke`` / ``clip-path`` / ``filter`` 等）中的 ``url()``
     只允许内部 ``#id``；
   - ``style`` 属性仅保留安全 CSS 属性，并拒绝 ``url()`` / ``@import`` / ``expression()`` /
     ``javascript:`` / 反斜杠转义等；``<style>`` 元素整体删除（含 CSS import/url）；
   - ``<image>`` 元素整体删除（禁止外部图片与 data URI 内嵌）；
5. 净化结果重新做 XML 解析校验并统一输出 UTF-8 字节，编码/大小写绕过在 XML 解析与
   HTML5 解析两层被归一化。
"""

from __future__ import annotations

import codecs
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import nh3
from defusedxml import ElementTree as DefusedET
from defusedxml.common import (
    DTDForbidden,
    EntitiesForbidden,
    ExternalReferenceForbidden,
)

from mediaflow.core.errors import ValidationError

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"

# 硬限制：先于解析执行，避免超大/过深 XML 造成资源消耗
MAX_SVG_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_SVG_ELEMENTS = 5000
MAX_SVG_DEPTH = 64

# 允许的静态 SVG 元素（白名单，采用 SVG 规范大小写；HTML5 解析器会做大小写归一）
_SVG_TAGS = frozenset({
    "svg", "g", "defs", "title", "desc", "symbol", "use", "view",
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan", "textPath",
    "linearGradient", "radialGradient", "stop",
    "clipPath", "mask", "pattern", "marker",
    "filter", "feBlend", "feColorMatrix", "feComponentTransfer", "feComposite",
    "feConvolveMatrix", "feDiffuseLighting", "feDisplacementMap", "feDistantLight",
    "feDropShadow", "feFlood", "feFuncA", "feFuncB", "feFuncG", "feFuncR",
    "feGaussianBlur", "feMerge", "feMergeNode", "feMorphology", "feOffset",
    "fePointLight", "feSpecularLighting", "feSpotLight", "feTile", "feTurbulence",
})

# 危险元素：连同内容一起删除（脚本/样式/富文本/外部媒体）
_CLEAN_CONTENT_TAGS = frozenset({
    "script", "style", "foreignObject", "image", "iframe", "object", "embed",
    "audio", "video", "canvas", "handler", "listener",
})

# 出现即直接拒绝的主动/可执行内容（保持与既有「含脚本 SVG 拒绝保存」语义一致）
_REJECTED_ELEMENTS = frozenset({
    "script", "foreignobject", "iframe", "object", "embed", "applet",
    "handler", "listener",
})

# 允许的属性（白名单）；事件属性 on* 不在其中，且会在 attribute_filter 再次显式拒绝
_SVG_ATTRIBUTES = frozenset({
    "id", "xmlns", "xmlns:xlink", "version",
    "width", "height", "viewBox", "preserveAspectRatio",
    "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "d", "points", "pathLength", "transform", "rotate",
    "dx", "dy", "textLength", "lengthAdjust", "startOffset", "method", "spacing", "side",
    "fill", "fill-opacity", "fill-rule",
    "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit",
    "stroke-dasharray", "stroke-dashoffset", "stroke-opacity",
    "opacity", "color", "display", "visibility", "overflow",
    "font-family", "font-size", "font-size-adjust", "font-weight", "font-style", "font-variant",
    "font-stretch", "text-anchor", "dominant-baseline", "alignment-baseline", "baseline-shift",
    "letter-spacing", "word-spacing", "text-decoration", "text-rendering", "white-space",
    "direction", "writing-mode", "unicode-bidi", "paint-order", "vector-effect",
    "shape-rendering", "image-rendering", "color-interpolation", "color-interpolation-filters",
    "clip-rule", "clip-path", "mask", "filter", "marker-start", "marker-mid", "marker-end",
    "stop-color", "stop-opacity", "offset",
    "gradientUnits", "gradientTransform", "spreadMethod", "fx", "fy", "fr",
    "patternUnits", "patternContentUnits", "patternTransform",
    "clipPathUnits", "maskUnits", "maskContentUnits",
    "markerUnits", "markerWidth", "markerHeight", "refX", "refY", "orient",
    "primitiveUnits", "in", "in2", "result", "mode", "operator", "k1", "k2", "k3", "k4",
    "stdDeviation", "values", "tableValues", "slope", "intercept", "amplitude", "exponent",
    "type", "baseFrequency", "numOctaves", "seed", "stitchTiles", "scale",
    "xChannelSelector", "yChannelSelector", "radius", "order", "divisor", "bias",
    "targetX", "targetY", "edgeMode", "preserveAlpha", "surfaceScale",
    "diffuseConstant", "specularConstant", "specularExponent", "limitingConeAngle",
    "azimuth", "elevation", "pointsAtX", "pointsAtY", "pointsAtZ",
    "flood-color", "flood-opacity", "lighting-color", "kernelMatrix", "kernelUnitLength",
    "href", "xlink:href", "style",
})

# style 属性允许的 CSS 属性（白名单）；过滤后由 nh3 归一化并丢弃 @规则/非法声明
_CSS_PROPERTIES = frozenset({
    "fill", "fill-opacity", "fill-rule",
    "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit",
    "stroke-dasharray", "stroke-dashoffset", "stroke-opacity",
    "opacity", "color", "display", "visibility",
    "font-family", "font-size", "font-weight", "font-style", "font-variant",
    "text-anchor", "dominant-baseline", "letter-spacing", "word-spacing", "text-decoration",
    "stop-color", "stop-opacity", "clip-rule", "paint-order", "vector-effect",
    "shape-rendering", "text-rendering", "white-space",
})

# 允许出现 url(#id) 内部引用的绘制属性
_URL_REFERENCE_ATTRIBUTES = frozenset({
    "fill", "stroke", "clip-path", "mask", "filter",
    "marker-start", "marker-mid", "marker-end",
})

_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:-]*$")
_INTERNAL_REF_RE = re.compile(r"^#[A-Za-z_][A-Za-z0-9_.:-]*$")
_URL_FUNC_RE = re.compile(r"url\(\s*(['\"]?)([^)'\"]*)\1\s*\)", re.IGNORECASE)
_COMPACT_WS_RE = re.compile(r"[\x00-\x20\x7f]+")
_SVG_ROOT_TAG_RE = re.compile(r"<svg\b[^>]*>", re.IGNORECASE)
_NUMBER_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)")

# 危险值 token（在去除空白/控制字符并转小写后的字符串上匹配，防空白/换行/大小写绕过）
_DANGEROUS_TOKENS = (
    "javascript:", "vbscript:", "livescript:", "mocha:", "data:",
    "http:", "https:", "//", "expression(", "@import", "behavior:", "-moz-binding",
    "var(", "attr(",
)
_DANGEROUS_STYLE_TOKENS = _DANGEROUS_TOKENS + ("url(", "@", "\\")


@dataclass(frozen=True)
class SanitizedSvg:
    data: bytes
    width: int | None
    height: int | None


def _compact_lower(value: str) -> str:
    return _COMPACT_WS_RE.sub("", value).lower()


def _contains_dangerous(value: str, tokens: tuple[str, ...] = _DANGEROUS_TOKENS) -> bool:
    compact = _compact_lower(value)
    return any(token in compact for token in tokens)


def _sanitize_attribute(tag: str, attr: str, value: str) -> str | None:
    """nh3 attribute_filter：白名单之外的危险属性值返回 None（剥离该属性）。"""
    name = attr.lower()
    # 事件处理器（onload/onerror/onclick...）一律剥离
    if name.startswith("on"):
        return None
    # 命名空间声明只允许标准 SVG / XLink 值
    if name == "xmlns":
        return value if value.strip() == SVG_NAMESPACE else None
    if name == "xmlns:xlink":
        return value if value.strip() == XLINK_NAMESPACE else None
    # 链接只允许文档内部片段引用（#id），禁止外部 URL / javascript: / data:
    if name in ("href", "xlink:href"):
        candidate = value.strip()
        return candidate if _INTERNAL_REF_RE.match(candidate) else None
    if name == "id":
        return value if _ID_RE.match(value) else None
    if any(ord(ch) < 0x20 and ch not in "\t\n\r" for ch in value):
        return None
    # style：拒绝任何 url()/@import/表达式/协议/转义；其余交给 nh3 按 CSS 属性白名单过滤
    if name == "style":
        if "\\" in value or _contains_dangerous(value, _DANGEROUS_STYLE_TOKENS):
            return None
        return value
    # 绘制属性中的 url() 只允许内部 #id 引用
    if name in _URL_REFERENCE_ATTRIBUTES:
        if "\\" in value or _contains_dangerous(value):
            return None
        if "url(" in _compact_lower(value):
            refs = _URL_FUNC_RE.findall(value)
            if not refs:
                return None
            for _quote, target in refs:
                if not _INTERNAL_REF_RE.match(target.strip()):
                    return None
        return value
    # 其余属性拒绝危险协议/表达式/反斜杠转义
    if "\\" in value or _contains_dangerous(value):
        return None
    return value


_CLEANER = nh3.Cleaner(
    tags=set(_SVG_TAGS),
    clean_content_tags=set(_CLEAN_CONTENT_TAGS),
    attributes={"*": set(_SVG_ATTRIBUTES)},
    attribute_filter=_sanitize_attribute,
    url_schemes=set(),
    link_rel=None,
    strip_comments=True,
    filter_style_properties=set(_CSS_PROPERTIES),
)


def _parse_xml(payload: bytes | str) -> ET.Element:
    """defusedxml 安全解析：禁止 DOCTYPE / 实体 / 外部引用，拒绝畸形 XML。"""
    try:
        return DefusedET.fromstring(
            payload, forbid_dtd=True, forbid_entities=True, forbid_external=True
        )
    except (DTDForbidden, EntitiesForbidden, ExternalReferenceForbidden) as exc:
        raise ValidationError("SVG 不允许包含 DOCTYPE 或 XML 实体") from exc
    except Exception as exc:  # noqa: BLE001 - 解析层任何异常统一转校验错误
        raise ValidationError(f"SVG 解析失败: {exc}") from exc


def _split_tag(tag: object) -> tuple[str, str]:
    if not isinstance(tag, str):
        return "", ""
    if tag.startswith("{"):
        ns, _, local = tag[1:].partition("}")
        return ns, local
    return "", tag


def _inspect_tree(root: ET.Element) -> None:
    """校验根元素/命名空间/禁止元素，并限制元素数量与嵌套深度（迭代遍历）。"""
    root_ns, root_local = _split_tag(root.tag)
    if root_local.lower() != "svg" or root_ns not in ("", SVG_NAMESPACE):
        raise ValidationError("SVG 根元素必须为 <svg> 且位于 SVG 命名空间")
    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        elem, depth = stack.pop()
        count += 1
        if count > MAX_SVG_ELEMENTS:
            raise ValidationError(f"SVG 元素数量超过上限（{MAX_SVG_ELEMENTS}）")
        if depth > MAX_SVG_DEPTH:
            raise ValidationError(f"SVG 嵌套层级超过上限（{MAX_SVG_DEPTH}）")
        ns, local = _split_tag(elem.tag)
        if not local:
            continue
        if ns not in ("", SVG_NAMESPACE):
            raise ValidationError(f"SVG 包含不允许的命名空间元素: {local}")
        if local.lower() in _REJECTED_ELEMENTS:
            raise ValidationError(f"SVG 含不允许的元素 <{local}>，拒绝保存")
        for child in list(elem):
            stack.append((child, depth + 1))


def _ensure_root_namespaces(markup: str) -> str:
    """nh3 输出可能丢掉 xmlns/xmlns:xlink 声明，补齐后再做 XML 校验。"""
    match = _SVG_ROOT_TAG_RE.search(markup)
    if not match:
        raise ValidationError("SVG 净化失败：缺少 <svg> 根元素")
    tag = match.group(0)
    additions: list[str] = []
    if not re.search(r"\bxmlns\s*=", tag, re.IGNORECASE):
        additions.append(f' xmlns="{SVG_NAMESPACE}"')
    if "xlink:" in markup and not re.search(r"\bxmlns:xlink\s*=", tag, re.IGNORECASE):
        additions.append(f' xmlns:xlink="{XLINK_NAMESPACE}"')
    if additions:
        new_tag = tag[:-1] + "".join(additions) + ">"
        markup = markup[: match.start()] + new_tag + markup[match.end():]
    return markup


def _parse_dimension(value: str | None) -> int | None:
    if not value:
        return None
    match = _NUMBER_RE.match(value)
    if not match:
        return None
    try:
        number = float(match.group(1))
    except (ValueError, OverflowError):
        return None
    if number < 0 or number != number or number == float("inf"):
        return None
    return int(number)


def looks_like_svg(data: bytes) -> bool:
    """按开头文本判断是否 SVG/XML 文本（仅用于分流，安全判断交给 sanitize_svg）。"""
    sample = data[:2048]
    if not sample:
        return False
    if sample.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = sample.decode("utf-16", errors="ignore")
    elif b"\x00" in sample:
        # 无 BOM 的 UTF-16：尝试两种字节序
        le = sample.decode("utf-16-le", errors="ignore")
        be = sample.decode("utf-16-be", errors="ignore")
        text = le if le.lstrip().startswith(("<", "\ufeff")) else be
    else:
        text = sample.decode("utf-8-sig", errors="ignore")
    head = text.lstrip("\ufeff \t\r\n").lower()
    return head.startswith(("<svg", "<?xml", "<!--", "<!doctype"))


def sanitize_svg(data: bytes) -> SanitizedSvg:
    """净化 SVG 字节并返回安全的 UTF-8 SVG；不合规内容抛 ValidationError。"""
    if not data:
        raise ValidationError("SVG 内容为空")
    if len(data) > MAX_SVG_BYTES:
        raise ValidationError(f"SVG 超过大小上限（{MAX_SVG_BYTES} 字节）")

    root = _parse_xml(data)
    _inspect_tree(root)

    # 统一转成 UTF-8 XML 文本（消除编码差异与大小写绕过），交给 nh3 白名单净化
    ET.register_namespace("", SVG_NAMESPACE)
    ET.register_namespace("xlink", XLINK_NAMESPACE)
    markup = ET.tostring(root, encoding="unicode")
    cleaned = _CLEANER.clean(markup)
    if not cleaned or not cleaned.strip():
        raise ValidationError("SVG 净化后内容为空")
    cleaned = _ensure_root_namespaces(cleaned)

    # 净化结果重新做 XML 解析与结构校验（必须仍是合法 SVG）
    final_root = _parse_xml(cleaned)
    _inspect_tree(final_root)

    output = ET.tostring(final_root, encoding="utf-8", xml_declaration=True)
    if len(output) > MAX_SVG_BYTES:
        raise ValidationError(f"SVG 超过大小上限（{MAX_SVG_BYTES} 字节）")
    return SanitizedSvg(
        data=output,
        width=_parse_dimension(final_root.attrib.get("width")),
        height=_parse_dimension(final_root.attrib.get("height")),
    )
