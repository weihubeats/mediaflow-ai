"""本地导出实现：Markdown / Markdown+图片 ZIP / HTML / TXT / PDF / DOCX。

所有产物经 StorageProvider 写入 `exports/YYYY-MM-DD/<slug>-<articleId>/`，
业务层不直接触碰文件系统；图片从存储读取后打包/内嵌。
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date
from xml.sax.saxutils import escape as xml_escape

from mediaflow.core.errors import ValidationError
from mediaflow.markdown.ast import validate_markdown_ast
from mediaflow.markdown.normalizer import normalize_markdown
from mediaflow.publishers.base import PublishResult
from mediaflow.publishers.formatting import (
    Block,
    parse_markdown,
    render_plain_text,
    render_standalone_html,
)
from mediaflow.publishers.themes import DEFAULT_THEME, Theme
from mediaflow.storage.base import StorageProvider

EXPORT_FORMATS: tuple[str, ...] = ("markdown", "zip", "html", "txt", "pdf", "docx")
FORMAT_LABELS: dict[str, str] = {
    "markdown": "Markdown",
    "zip": "Markdown + 图片 ZIP",
    "html": "HTML",
    "txt": "TXT",
    "pdf": "PDF",
    "docx": "DOCX",
}

_IMAGE_RE = re.compile(
    r"/files/((?:[\w\-.]+/)*[\w\-.]+\.(?:png|jpe?g|gif|webp|bmp))", re.IGNORECASE
)


def slugify_title(title: str, fallback: str) -> str:
    """标题转安全的目录名：保留中英文数字与常用符号，截断 60 字。"""
    cleaned = re.sub(r"[\\/:*?\"<>|\r\n\t]+", " ", title or "").strip()
    cleaned = re.sub(r"\s+", "-", cleaned).strip("-.")
    cleaned = cleaned[:60].strip("-.")
    return cleaned or fallback


def export_base(article_id: str, title: str) -> str:
    slug = slugify_title(title, article_id[:12])
    suffix = re.sub(r"[^a-zA-Z0-9]", "", article_id)[:8] or "article"
    return f"exports/{date.today():%Y-%m-%d}/{slug}-{suffix}"


async def collect_images(
    content: str, storage: StorageProvider
) -> tuple[str, list[tuple[str, bytes]], dict[str, str]]:
    """收集正文引用的本地图片并改写为相对路径 images/img-NNN.ext。

    返回 (改写后的正文, [(相对目标路径, 图片字节)], {"/files/key" or key: 目标路径})。
    """
    mapping: dict[str, str] = {}
    files: list[tuple[str, bytes]] = []
    parts: list[str] = []
    last_end = 0
    for match in _IMAGE_RE.finditer(content or ""):
        key = match.group(1)
        parts.append(content[last_end : match.start()])
        if key not in mapping:
            try:
                data = await storage.read(key)
            except Exception:  # noqa: BLE001 图片丢失时保留原链接，不阻断导出
                mapping[key] = match.group(0)
                mapping[f"/files/{key}"] = match.group(0)
                parts.append(match.group(0))
                last_end = match.end()
                continue
            ext = key.rsplit(".", 1)[-1].lower()
            target = f"images/img-{len(files):03d}.{ext}"
            mapping[key] = target
            mapping[f"/files/{key}"] = target
            files.append((target, data))
        parts.append(mapping[key])
        last_end = match.end()
    parts.append((content or "")[last_end:])
    return "".join(parts), files, mapping


# ---------------------------------------------------------------------------
# PDF（Pillow 分页排版：真实可读 PDF，中文字体来自系统字体，无则降级）
# ---------------------------------------------------------------------------

_PDF_FONT_CANDIDATES = (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _load_pdf_font(size: int):  # noqa: ANN202
    from PIL import ImageFont

    for path in _PDF_FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # 旧版 Pillow
        return ImageFont.load_default()


class _PdfLayout:
    WIDTH, HEIGHT = 1190, 1684  # A4 @ 144dpi
    MARGIN = 84

    def __init__(self, title: str):
        from PIL import Image, ImageDraw

        self._Image = Image
        self._draw_mod = ImageDraw
        self.pages = []
        self._new_page()
        self._title = title

    def _new_page(self) -> None:
        page = self._Image.new("RGB", (self.WIDTH, self.HEIGHT), "white")
        self.pages.append(page)
        self.draw = self._draw_mod.Draw(page)
        self.y = self.MARGIN

    @property
    def content_width(self) -> int:
        return self.WIDTH - self.MARGIN * 2

    def ensure(self, height: int) -> None:
        if self.y + height > self.HEIGHT - self.MARGIN:
            self._new_page()

    def wrap(self, text: str, font, max_width: int) -> list[str]:  # noqa: ANN001
        lines: list[str] = []
        for raw_line in (text or "").split("\n"):
            if raw_line == "":
                lines.append("")
                continue
            current = ""
            for char in raw_line:
                candidate = current + char
                try:
                    width = self.draw.textlength(candidate, font=font)
                except Exception:  # noqa: BLE001
                    width = len(candidate) * 10
                if width > max_width and current:
                    lines.append(current)
                    current = char
                else:
                    current = candidate
            if current:
                lines.append(current)
        return lines or [""]

    def draw_lines(
        self,
        lines: list[str],
        *,
        font,  # noqa: ANN001
        line_height: int,
        x: int = MARGIN,
        color=(30, 41, 59),
    ) -> None:
        for line in lines:
            self.ensure(line_height)
            if line:
                try:
                    self.draw.text((x, self.y), line, font=font, fill=color)
                except Exception:  # noqa: BLE001 字体缺字时降级跳过，不破坏 PDF
                    pass
            self.y += line_height

    def paragraph(self, text: str, *, size: int = 16, color=(30, 41, 59), gap: int = 12,
                  bold: bool = False, indent: int = 0) -> None:
        font = _load_pdf_font(size)
        lines = self.wrap(text, font, self.content_width - indent)
        self.draw_lines(lines, font=font, line_height=int(size * 1.7), x=self.MARGIN + indent, color=color)
        self.y += gap

    def code_block(self, code: str) -> None:
        font = _load_pdf_font(13)
        lines = self.wrap(code, font, self.content_width - 36)
        block_h = len(lines) * 23 + 24
        self.ensure(min(block_h, self.HEIGHT - self.MARGIN * 2))
        top = self.y
        # 简单灰底：按页内高度逐段绘制
        y = self.y + 12
        for line in lines:
            if y + 23 > self.HEIGHT - self.MARGIN:
                self.y = y
                self._new_page()
                y = self.y + 12
            try:
                self.draw.text((self.MARGIN + 18, y), line, font=font, fill=(51, 65, 85))
            except Exception:  # noqa: BLE001
                pass
            y += 23
        self.draw.rectangle(
            [self.MARGIN, top, self.WIDTH - self.MARGIN, min(y + 8, self.HEIGHT - self.MARGIN)],
            outline=(226, 232, 240),
            width=1,
        )
        self.y = y + 16

    def image_block(self, data: bytes) -> None:
        from PIL import Image

        try:
            image = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:  # noqa: BLE001
            return
        max_w = self.content_width
        max_h = int(self.HEIGHT * 0.55)
        ratio = min(max_w / image.width, max_h / image.height, 1.0)
        new_size = (max(1, int(image.width * ratio)), max(1, int(image.height * ratio)))
        if ratio < 1.0:
            image = image.resize(new_size, Image.LANCZOS)
        self.ensure(image.height + 16)
        self.pages[-1].paste(image, (self.MARGIN + (max_w - image.width) // 2, self.y))
        self.y += image.height + 16

    def save(self) -> bytes:
        buf = io.BytesIO()
        self.pages[0].save(
            buf,
            format="PDF",
            save_all=True,
            append_images=self.pages[1:],
            resolution=144.0,
        )
        return buf.getvalue()


def build_pdf(title: str, content: str, image_files: list[tuple[str, bytes]]) -> bytes:
    parsed = parse_markdown(content)
    images = {name: data for name, data in image_files}
    layout = _PdfLayout(title)
    layout.paragraph(title.strip() or "未命名文章", size=28, color=(15, 23, 42), gap=22)

    heading_sizes = {1: 24, 2: 20, 3: 18, 4: 16, 5: 15, 6: 15}
    for block in parsed.blocks:
        if block.kind == "heading":
            layout.paragraph(block.text, size=heading_sizes.get(block.level, 16), color=(15, 23, 42),
                             gap=10, bold=True)
            # 细分隔线
            layout.y += 4
        elif block.kind == "paragraph":
            text = render_plain_text("", block.text).strip()
            layout.paragraph(text)
        elif block.kind == "code":
            layout.code_block(block.text)
        elif block.kind == "quote":
            from mediaflow.publishers.formatting import parse_markdown as _pm

            inner = _pm(block.text)
            quote_text = "\n".join(b.text for b in inner.blocks if b.text)
            layout.draw.rectangle(
                [layout.MARGIN, layout.y, layout.MARGIN + 4, layout.y + 28], fill=(147, 197, 253)
            )
            layout.paragraph(quote_text, size=15, color=(71, 85, 105), gap=12, indent=20)
        elif block.kind == "list":
            for idx, item in enumerate(block.items, start=1):
                prefix = f"{idx}. " if block.ordered else "• "
                layout.paragraph(prefix + render_plain_text("", item).strip(), size=16, gap=4, indent=16)
            layout.y += 8
        elif block.kind == "image":
            target = block.url
            for name, data in images.items():
                if target.endswith(name):
                    layout.image_block(data)
                    break
        elif block.kind == "table":
            for row in block.rows:
                layout.paragraph(" | ".join(row), size=14, gap=4)
            layout.y += 8
        elif block.kind == "hr":
            layout.ensure(24)
            layout.draw.line(
                [(layout.MARGIN, layout.y), (layout.WIDTH - layout.MARGIN, layout.y)],
                fill=(226, 232, 240),
                width=1,
            )
            layout.y += 22
    return layout.save()


# ---------------------------------------------------------------------------
# DOCX（最小合规 OOXML，支持标题/正文/列表/引用/代码/链接/图片）
# ---------------------------------------------------------------------------

_XML_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_OOXML_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_DRAWING_URI = "http://schemas.openxmlformats.org/drawingml/2006/picture"

_DOCX_CONTENT_TYPES = (
    _XML_HEAD
    + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
    '<Default Extension="xml" ContentType="application/xml"/>\n'
    '<Default Extension="png" ContentType="image/png"/>\n'
    '<Default Extension="jpg" ContentType="image/jpeg"/>\n'
    '<Default Extension="jpeg" ContentType="image/jpeg"/>\n'
    '<Default Extension="gif" ContentType="image/gif"/>\n'
    '<Default Extension="webp" ContentType="image/webp"/>\n'
    '<Default Extension="bmp" ContentType="image/bmp"/>\n'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.'
    'wordprocessingml.document.main+xml"/>\n'
    '<Override PartName="/word/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.'
    'wordprocessingml.styles+xml"/>\n'
    "</Types>"
)

_DOCX_ROOT_RELS = (
    _XML_HEAD
    + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    f'<Relationship Id="rId1" Type="{_OOXML_NS}/officeDocument" Target="word/document.xml"/>\n'
    "</Relationships>"
)

_DOCX_STYLES = (
    _XML_HEAD
    + f'<w:styles xmlns:w="{_W_NS}">\n'
    '<w:docDefaults><w:rPrDefault><w:rPr>'
    '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="PingFang SC"/>'
    '<w:sz w:val="22"/></w:rPr></w:rPrDefault></w:docDefaults>\n'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
    '<w:name w:val="Normal"/><w:pPr>'
    '<w:spacing w:after="160" w:line="360" w:lineRule="auto"/></w:pPr></w:style>\n'
    '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="240"/></w:pPr>'
    '<w:rPr><w:b/><w:sz w:val="44"/></w:rPr></w:style>\n'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:spacing w:before="280" w:after="140"/>'
    '<w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="36"/>'
    '<w:color w:val="0F172A"/></w:rPr></w:style>\n'
    '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:spacing w:before="240" w:after="120"/>'
    '<w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:sz w:val="30"/>'
    '<w:color w:val="0F172A"/></w:rPr></w:style>\n'
    '<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:spacing w:before="200" w:after="100"/>'
    '<w:outlineLvl w:val="2"/></w:pPr><w:rPr><w:b/><w:sz w:val="26"/>'
    '<w:color w:val="0F172A"/></w:rPr></w:style>\n'
    '<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:ind w:left="480"/><w:pBdr>'
    '<w:left w:val="single" w:sz="18" w:space="8" w:color="93C5FD"/>'
    '</w:pBdr></w:pPr><w:rPr><w:color w:val="475569"/><w:i/></w:rPr></w:style>\n'
    '<w:style w:type="paragraph" w:styleId="CodeBlock"><w:name w:val="Code Block"/>'
    '<w:basedOn w:val="Normal"/><w:pPr>'
    '<w:shd w:val="clear" w:color="auto" w:fill="F6F8FA"/>'
    '<w:spacing w:line="260" w:lineRule="auto"/></w:pPr>'
    '<w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:eastAsia="PingFang SC"/>'
    '<w:sz w:val="18"/></w:rPr></w:style>\n'
    '<w:style w:type="paragraph" w:styleId="ListParagraph">'
    '<w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/>'
    '<w:pPr><w:ind w:left="480"/><w:spacing w:after="80"/></w:pPr></w:style>\n'
    "</w:styles>"
)

_INLINE_TOKEN_RE = re.compile(r"(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\([^)\s]+\))")
_XML_BAD_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xml_text(text: str) -> str:
    return xml_escape(_XML_BAD_RE.sub("", text or ""))


class _DocxBuilder:
    def __init__(self, title: str, images: dict[str, tuple[str, bytes]]):
        self.title = title
        self.images = images  # target relative path -> (media name, bytes)
        self.body: list[str] = []
        self.rels: list[str] = [
            f'<Relationship Id="rId1" Type="{_OOXML_NS}/styles" Target="styles.xml"/>'
        ]
        self._next_rid = 2
        self._next_docpr = 1
        self.media: dict[str, bytes] = {}

    def _rid(self) -> str:
        rid = f"rId{self._next_rid}"
        self._next_rid += 1
        return rid

    def _run(self, text: str, *, bold: bool = False, italic: bool = False, code: bool = False,
             color: str = "", underline: bool = False) -> str:
        props = []
        if code:
            props.append('<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:eastAsia="PingFang SC"/>')
            props.append('<w:shd w:val="clear" w:color="auto" w:fill="F1F5F9"/>')
        if bold:
            props.append("<w:b/>")
        if italic:
            props.append("<w:i/>")
        if color:
            props.append(f'<w:color w:val="{color}"/>')
        if underline:
            props.append('<w:u w:val="single"/>')
        rpr = f"<w:rPr>{''.join(props)}</w:rPr>" if props else ""
        text_xml = _xml_text(text).replace("\n", '</w:t><w:br/><w:t xml:space="preserve">')
        return f'<w:r>{rpr}<w:t xml:space="preserve">{text_xml}</w:t></w:r>'

    def _inline_runs(self, text: str) -> str:
        parts: list[str] = []
        pos = 0
        for match in _INLINE_TOKEN_RE.finditer(text or ""):
            if match.start() > pos:
                parts.append(self._run(text[pos : match.start()]))
            token = match.group(0)
            if token.startswith("**") and token.endswith("**"):
                parts.append(self._run(token[2:-2], bold=True))
            elif token.startswith("`") and token.endswith("`"):
                parts.append(self._run(token[1:-1], code=True))
            elif token.startswith("["):
                close = token.find("](")
                label, url = token[1:close], token[close + 2 : -1]
                rid = self._rid()
                self.rels.append(
                    f'<Relationship Id="{rid}" Type="{_OOXML_NS}/hyperlink" '
                    f'Target="{_xml_text(url)}" TargetMode="External"/>'
                )
                parts.append(
                    f'<w:hyperlink r:id="{rid}">{self._run(label, color="0563C1", underline=True)}</w:hyperlink>'
                )
            pos = match.end()
        if pos < len(text or ""):
            parts.append(self._run(text[pos:]))
        return "".join(parts) or self._run("")

    def paragraph(self, runs: str, *, style: str = "Normal", extra_ppr: str = "") -> None:
        style_xml = f'<w:pStyle w:val="{style}"/>' if style and style != "Normal" else ""
        ppr = f"<w:pPr>{style_xml}{extra_ppr}</w:pPr>" if (style_xml or extra_ppr) else ""
        self.body.append(f"<w:p>{ppr}{runs}</w:p>")

    def add_image(self, target: str) -> bool:
        entry = self.images.get(target)
        if entry is None:
            # 也允许按后缀匹配（正文链接可能是绝对 /files 路径，已被改写为相对路径）
            entry = next((v for k, v in self.images.items() if target.endswith(k)), None)
        if entry is None:
            return False
        from PIL import Image

        media_name, data = entry
        try:
            with Image.open(io.BytesIO(data)) as img:
                width_px, height_px = img.size
        except Exception:  # noqa: BLE001
            return False
        max_emu = 5_486_400  # 6 英寸
        cx = max_emu
        cy = int(max_emu * height_px / max(width_px, 1))
        if cy > 6_858_000:  # 7.5 英寸
            cy = 6_858_000
            cx = int(cy * width_px / max(height_px, 1))
        rid = self._rid()
        media_path = f"media/{media_name}"
        self.media[media_path] = data
        self.rels.append(
            f'<Relationship Id="{rid}" Type="{_OOXML_NS}/image" Target="{media_path}"/>'
        )
        docpr = self._next_docpr
        self._next_docpr += 1
        drawing = (
            '<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{docpr}" name="Picture {docpr}"/>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{docpr}" name="{_xml_text(media_name)}"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
            "</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"
        )
        self.paragraph(drawing, extra_ppr='<w:jc w:val="center"/>')
        return True

    def fill_blocks(self, blocks: list[Block], *, heading_offset: int = 0) -> None:
        for block in blocks:
            if block.kind == "heading":
                level = max(1, min(3, block.level + heading_offset))
                self.paragraph(self._inline_runs(block.text), style=f"Heading{level}")
            elif block.kind == "paragraph":
                self.paragraph(self._inline_runs(block.text))
            elif block.kind == "code":
                runs = self._run(block.text)
                self.paragraph(runs, style="CodeBlock")
            elif block.kind == "quote":
                inner = parse_markdown(block.text)
                for sub in inner.blocks:
                    if sub.kind in ("heading", "paragraph"):
                        self.paragraph(self._inline_runs(sub.text), style="Quote")
                    elif sub.kind == "code":
                        self.paragraph(self._run(sub.text), style="CodeBlock")
                if not inner.blocks:
                    self.paragraph(self._inline_runs(block.text), style="Quote")
            elif block.kind == "list":
                for idx, item in enumerate(block.items, start=1):
                    prefix = f"{idx}. " if block.ordered else "• "
                    self.paragraph(self._run(prefix) + self._inline_runs(item), style="ListParagraph")
            elif block.kind == "image":
                if not self.add_image(block.url):
                    self.paragraph(self._run(f"[图片：{block.alt or block.url}]"), style="Normal")
            elif block.kind == "table":
                for row in block.rows:
                    self.paragraph(self._run(" | ".join(row)), style="Normal")
            elif block.kind == "hr":
                self.paragraph(self._run("————————"), style="Normal")

    def build(self) -> bytes:
        document = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            "<w:body>"
            + "".join(self.body)
            + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" '
              'w:bottom="1440" w:left="1440" w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>'
            "</w:body></w:document>"
        )
        rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(self.rels)
            + "</Relationships>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", _DOCX_CONTENT_TYPES)
            zf.writestr("_rels/.rels", _DOCX_ROOT_RELS)
            zf.writestr("word/document.xml", document)
            zf.writestr("word/styles.xml", _DOCX_STYLES)
            zf.writestr("word/_rels/document.xml.rels", rels)
            for path, data in self.media.items():
                zf.writestr(f"word/{path}", data)
        return buf.getvalue()


def build_docx(title: str, content: str, image_files: list[tuple[str, bytes]]) -> bytes:
    parsed = parse_markdown(content)
    images: dict[str, tuple[str, bytes]] = {}
    for index, (target, data) in enumerate(image_files, start=1):
        ext = target.rsplit(".", 1)[-1].lower()
        media_name = f"image{index}.{ext}"
        images[target] = (media_name, data)
    builder = _DocxBuilder(title, images)
    builder.paragraph(builder._run(title.strip() or "未命名文章"), style="Title")
    builder.fill_blocks(parsed.blocks)
    return builder.build()


# ---------------------------------------------------------------------------
# 导出总入口
# ---------------------------------------------------------------------------


async def export_article(
    storage: StorageProvider,
    *,
    article_id: str,
    title: str,
    content_markdown: str,
    fmt: str,
    provider_name: str = "local_markdown",
    theme: Theme | str = DEFAULT_THEME,
) -> PublishResult:
    """把文章导出为指定本地格式，写入 exports 目录并返回结果。"""
    fmt = (fmt or "markdown").lower()
    if fmt not in EXPORT_FORMATS:
        raise ValidationError(f"不支持的导出格式: {fmt}（可选 {'/'.join(EXPORT_FORMATS)}）")
    title = (title or "").strip()
    if not title:
        raise ValidationError("导出文章标题不能为空")
    # 导出与预览/发布共用同一份规范化 Markdown（修复错误转义/空行/重复参考来源，代码与公式原样保留）
    content_markdown = normalize_markdown(content_markdown or "").normalized
    ast_validation = validate_markdown_ast(content_markdown, main_title=title)
    # 导出同样不允许无法解析的 Markdown、未闭合/不支持的扩展块与内部标识泄漏；
    # 标题层级问题由预览/发布门禁负责（旧文章导出保持可用，但在发布前会被阻断）。
    export_blocking_codes = {
        "unclosed_code_fence",
        "unclosed_directive",
        "stray_directive_close",
        "unsupported_directive",
        "markdown_parse_error",
        "malformed_table",
        "table_column_mismatch",
        "malformed_image",
        "malformed_link",
        "internal_id_leak",
    }
    export_errors = [
        issue["message"]
        for issue in ast_validation["errors"]
        if issue.get("code") in export_blocking_codes
    ]
    if export_errors:
        raise ValidationError("导出前 Markdown 校验未通过：" + "；".join(export_errors))

    base = export_base(article_id, title)
    rewritten, files, mapping = await collect_images(content_markdown or "", storage)
    header = f"# {title}\n\n"
    images_copied = len(files)

    if fmt == "markdown":
        location = f"{base}/article.md"
        data = (header + rewritten).encode("utf-8")
        await storage.save(location, data)
        for target, blob in files:
            await storage.save(f"{base}/{target}", blob)
        return PublishResult(
            provider=provider_name, location=location, url=storage.get_url(location),
            images_copied=images_copied, format=fmt, size_bytes=len(data),
            meta={"mapping": mapping},
        )

    if fmt == "zip":
        location = f"{base}/article.zip"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("article.md", (header + rewritten).encode("utf-8"))
            for target, blob in files:
                zf.writestr(target, blob)
        data = buf.getvalue()
        await storage.save(location, data)
        return PublishResult(
            provider=provider_name, location=location, url=storage.get_url(location),
            images_copied=images_copied, format=fmt, size_bytes=len(data),
        )

    if fmt == "html":
        location = f"{base}/article.html"
        # 先把图片拷到 bundle（HTML 以相对 images/ 引用）
        for target, blob in files:
            await storage.save(f"{base}/{target}", blob)
        data = render_standalone_html(title, rewritten, theme=theme).encode("utf-8")
        await storage.save(location, data)
        return PublishResult(
            provider=provider_name, location=location, url=storage.get_url(location),
            images_copied=images_copied, format=fmt, size_bytes=len(data),
        )

    if fmt == "txt":
        location = f"{base}/article.txt"
        data = render_plain_text(title, content_markdown or "").encode("utf-8")
        await storage.save(location, data)
        return PublishResult(
            provider=provider_name, location=location, url=storage.get_url(location),
            images_copied=0, format=fmt, size_bytes=len(data),
        )

    if fmt == "pdf":
        location = f"{base}/article.pdf"
        data = build_pdf(title, content_markdown or "", files)
        await storage.save(location, data)
        return PublishResult(
            provider=provider_name, location=location, url=storage.get_url(location),
            images_copied=images_copied, format=fmt, size_bytes=len(data),
        )

    # docx
    location = f"{base}/article.docx"
    data = build_docx(title, rewritten, files)
    await storage.save(location, data)
    return PublishResult(
        provider=provider_name, location=location, url=storage.get_url(location),
        images_copied=images_copied, format=fmt, size_bytes=len(data),
    )
