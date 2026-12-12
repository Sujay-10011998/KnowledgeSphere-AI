"""Built-in document conversions.

Every document format is read into one intermediate form, sanitized HTML, and
every output is written from it:

    PDF / DOCX / DOC / TXT / RTF / ODT / MD / HTML  ->  HTML  ->  PDF / DOCX / TXT / RTF / MD / HTML

Untrusted input never reaches a renderer unchecked: HTML is reduced to an
allow-list of tags and attributes, scripts and external resources are dropped,
and only inline (data:) images survive, so nothing is fetched from the network
or the server's disk.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import html as html_lib
import io
import re
import tempfile
import zipfile
from pathlib import Path

from lxml import etree
from lxml import html as lxml_html

MAX_XML_BYTES = 200 * 1024 * 1024  # decompressed content.xml in an ODF file
CONTENT_WIDTH_PT = 480  # A4 minus margins

# ---------------------------------------------------------------- text helpers


def decode_text(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _esc(text: str) -> str:
    return html_lib.escape(text, quote=True)


def text_to_html(text: str) -> str:
    """Plain text: blank lines separate paragraphs, single newlines are kept."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    paragraphs = [block for block in re.split(r"\n\s*\n", text) if block.strip()]
    return "".join("<p>" + "<br/>".join(_esc(line) for line in block.split("\n")) + "</p>" for block in paragraphs)


# ---------------------------------------------------------------- sanitizing

_DROP = {
    "script", "style", "iframe", "frame", "frameset", "object", "embed", "noscript", "template", "head",
    "title", "meta", "link", "base", "svg", "math", "canvas", "video", "audio", "source", "track",
    "form", "input", "button", "select", "option", "textarea", "applet", "param", "map", "area",
}
_KEEP = {
    "body", "div", "section", "article", "main", "header", "footer", "nav", "aside", "blockquote", "center",
    "figure", "figcaption", "address", "p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "ul", "ol", "li",
    "dl", "dt", "dd", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "hr", "br", "img",
    "span", "b", "strong", "i", "em", "u", "ins", "s", "del", "strike", "code", "kbd", "samp", "tt", "var",
    "cite", "a", "sub", "sup", "small", "mark", "abbr", "q",
}
_ATTRIBUTES = {"href", "src", "alt", "colspan", "rowspan", "width", "height", "data-break"}
_DATA_IMAGE = re.compile(r"^data:image/(png|jpe?g|gif|bmp|webp);base64,", re.I)


def sanitize(markup: str) -> etree._Element:
    """Parse HTML into a <body> element holding only safe, known content."""
    markup = markup.strip() or "<p></p>"
    document = lxml_html.document_fromstring(markup, parser=lxml_html.HTMLParser(remove_comments=True, remove_pis=True, no_network=True))
    body = document.find("body")
    if body is None:
        body = lxml_html.fromstring("<body></body>")
        body.extend(list(document))
    for element in list(body.iter()):
        if not isinstance(element.tag, str):  # comments, entities
            if element.getparent() is not None:
                element.drop_tree()
            continue
        tag = element.tag.lower()
        if tag in _DROP:
            element.drop_tree()
            continue
        for name in list(element.attrib):
            value = element.attrib[name].strip()
            keep = name in _ATTRIBUTES
            if name == "href":
                keep = value.lower().startswith(("http://", "https://", "mailto:", "#"))
            elif name == "src":
                keep = bool(_DATA_IMAGE.match(value))
            if not keep:
                del element.attrib[name]
        if tag == "img" and "src" not in element.attrib:
            element.drop_tree()
            continue
        if tag not in _KEEP and element is not body:
            element.drop_tag()
    return body


def body_html(body: etree._Element) -> str:
    return "".join(
        lxml_html.tostring(child, encoding="unicode") for child in body
    ) if len(body) else _esc(body.text or "")


# ---------------------------------------------------------------- readers -> HTML


def pdf_to_html(data: bytes) -> str:
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as document:
        pages = []
        for index, page in enumerate(document):
            markup = page.get_text("xhtml")
            markup = re.sub(r"^<div[^>]*>|</div>\s*$", "", markup.strip())
            pages.append((f'<div data-break="page">' if index else "<div>") + markup + "</div>")
    return "".join(pages)


def pdf_to_text(data: bytes) -> str:
    import pymupdf

    with pymupdf.open(stream=data, filetype="pdf") as document:
        return "\n\n".join(page.get_text().strip() for page in document).strip() + "\n"


def docx_to_html(data: bytes) -> str:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    from docx.text.hyperlink import Hyperlink

    document = Document(io.BytesIO(data))
    list_formats = _docx_list_formats(document)
    parts: list[str] = []
    list_stack: list[str] = []

    def close_lists(level: int = 0) -> None:
        while len(list_stack) > level:
            parts.append(f"</{list_stack.pop()}>")

    def run_html(run) -> str:
        pieces = []
        for child in run._r:
            name = etree.QName(child).localname
            if name == "t":
                pieces.append(_esc(child.text or ""))
            elif name == "tab":
                pieces.append("\t")
            elif name == "br":
                kind = child.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}type")
                pieces.append('</p><div data-break="page"></div><p>' if kind == "page" else "<br/>")
            elif name in {"drawing", "pict"}:
                pieces.append(_docx_images(child, run.part))
        text = "".join(pieces)
        if not text:
            return ""
        if run.bold:
            text = f"<b>{text}</b>"
        if run.italic:
            text = f"<i>{text}</i>"
        if run.underline:
            text = f"<u>{text}</u>"
        font_name = run.font.name or ""
        if "mono" in font_name.lower() or font_name in {"Consolas", "Courier New", "Courier"}:
            text = f"<code>{text}</code>"
        return text

    def paragraph_html(paragraph: Paragraph) -> str:
        out = []
        for item in paragraph.iter_inner_content():
            if isinstance(item, Hyperlink):
                inner = "".join(run_html(run) for run in item.runs)
                address = item.address or ""
                out.append(f'<a href="{_esc(address)}">{inner}</a>' if address else inner)
            else:
                out.append(run_html(item))
        return "".join(out)

    for block in document.iter_inner_content():
        if isinstance(block, Table):
            close_lists()
            rows = []
            for row_index, row in enumerate(block.rows):
                tag = "th" if row_index == 0 else "td"
                cells = "".join(f"<{tag}>{_esc(cell.text.strip())}</{tag}>" for cell in row.cells)
                rows.append(f"<tr>{cells}</tr>")
            parts.append(f"<table>{''.join(rows)}</table>")
            continue
        paragraph = block
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        content = paragraph_html(paragraph)
        heading = re.match(r"Heading (\d)", style)
        properties = paragraph._p.pPr
        numbered = properties is not None and properties.numPr is not None
        if heading or style == "Title":
            close_lists()
            level = min(int(heading.group(1)), 6) if heading else 1
            parts.append(f"<h{level}>{content}</h{level}>")
        elif numbered or style.startswith(("List Bullet", "List Number")):
            level = 0
            ordered = "Number" in style
            if numbered and properties.numPr.ilvl is not None:
                level = int(properties.numPr.ilvl.val or 0)
            else:
                digits = re.search(r"(\d)$", style)
                level = int(digits.group(1)) - 1 if digits else 0
            if numbered and properties.numPr.numId is not None:
                ordered = list_formats.get((int(properties.numPr.numId.val), level), "bullet") != "bullet"
            level = min(level, 8)
            kind = "ol" if ordered else "ul"
            if list_stack and len(list_stack) == level + 1 and list_stack[-1] != kind:
                close_lists(level)
            close_lists(level + 1)
            while len(list_stack) < level + 1:
                list_stack.append(kind)
                parts.append(f"<{kind}>")
            parts.append(f"<li>{content}</li>")
        else:
            close_lists()
            if content.strip():
                parts.append(f"<p>{content}</p>")
    close_lists()
    return "".join(parts)


def _docx_list_formats(document) -> dict[tuple[int, int], str]:
    """(numId, level) -> numFmt ("bullet", "decimal", ...) from the numbering definitions."""
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        numbering = document.part.numbering_part.element
    except (KeyError, NotImplementedError, AttributeError):
        return {}
    abstract: dict[str, dict[int, str]] = {}
    for definition in numbering.iter(f"{w}abstractNum"):
        levels = {}
        for level in definition.iter(f"{w}lvl"):
            fmt = level.find(f"{w}numFmt")
            levels[int(level.get(f"{w}ilvl", "0"))] = fmt.get(f"{w}val") if fmt is not None else "bullet"
        abstract[definition.get(f"{w}abstractNumId")] = levels
    formats = {}
    for num in numbering.iter(f"{w}num"):
        reference = num.find(f"{w}abstractNumId")
        if reference is None:
            continue
        for level, fmt in abstract.get(reference.get(f"{w}val"), {}).items():
            formats[(int(num.get(f"{w}numId")), level)] = fmt
    return formats


def _docx_images(element, part) -> str:
    out = []
    for blip in element.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
        rel = blip.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
        image_part = part.related_parts.get(rel) if rel else None
        if image_part is None:
            continue
        uri = image_data_uri(image_part.blob)
        if uri:
            out.append(f'<img src="{uri}" alt=""/>')
    return "".join(out)


def image_data_uri(blob: bytes) -> str | None:
    """A PNG or JPEG data: URI for any image Pillow can read (EMF/WMF are skipped)."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(blob)) as image:
            fmt = (image.format or "").upper()
            if fmt in {"PNG", "JPEG"}:
                payload, mime = blob, "png" if fmt == "PNG" else "jpeg"
            else:
                buffer = io.BytesIO()
                image.convert("RGBA").save(buffer, "PNG")
                payload, mime = buffer.getvalue(), "png"
    except Exception:
        return None
    return f"data:image/{mime};base64," + base64.b64encode(payload).decode("ascii")


def markdown_to_html(text: str) -> str:
    from markdown_it import MarkdownIt

    # Raw HTML inside the Markdown is not rendered (it is shown as text).
    parser = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    return parser.render(text)


def rtf_to_text(data: bytes) -> str:
    from striprtf.striprtf import rtf_to_text as strip

    return strip(data.decode("cp1252", errors="replace"), errors="ignore")


def doc_to_text(data: bytes) -> str:
    from app.document_processing.extractors.doc_extractor import _from_word_stream

    with tempfile.TemporaryDirectory(prefix="ks-doc-") as directory:
        path = Path(directory) / "input.doc"
        path.write_bytes(data)
        return _from_word_stream(path)


def read_odf_xml(data: bytes, member: str = "content.xml") -> etree._Element:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo(member)
        if info.file_size > MAX_XML_BYTES:
            raise ValueError("The file is too large to convert")
        raw = archive.read(member)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, load_dtd=False)
    return etree.fromstring(raw, parser)


NS = {
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "style": "urn:oasis:names:tc:opendocument:xmlns:style:1.0",
    "fo": "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0",
    "draw": "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0",
    "presentation": "urn:oasis:names:tc:opendocument:xmlns:presentation:1.0",
}


def _q(prefix: str, name: str) -> str:
    return f"{{{NS[prefix]}}}{name}"


def odf_text_styles(root: etree._Element) -> dict[str, tuple[bool, bool, bool]]:
    """Automatic style name -> (bold, italic, underline)."""
    styles = {}
    for style in root.iter(_q("style", "style")):
        props = style.find(_q("style", "text-properties"))
        if props is None:
            continue
        styles[style.get(_q("style", "name"))] = (
            props.get(_q("fo", "font-weight")) == "bold",
            props.get(_q("fo", "font-style")) == "italic",
            props.get(_q("style", "text-underline-style"), "none") != "none",
        )
    return styles


def odf_inline(element: etree._Element, styles: dict) -> str:
    """The inline content of an ODF text:p / text:h / text:span as HTML."""
    out = [_esc(element.text or "")]
    for child in element:
        name = etree.QName(child).localname if isinstance(child.tag, str) else ""
        if name == "s":
            out.append(" " * int(child.get(_q("text", "c"), "1")))
        elif name == "tab":
            out.append("\t")
        elif name == "line-break":
            out.append("<br/>")
        elif name in {"span", "a"}:
            inner = odf_inline(child, styles)
            bold, italic, underline = styles.get(child.get(_q("text", "style-name")), (False, False, False))
            if bold:
                inner = f"<b>{inner}</b>"
            if italic:
                inner = f"<i>{inner}</i>"
            if underline:
                inner = f"<u>{inner}</u>"
            if name == "a":
                href = child.get("{http://www.w3.org/1999/xlink}href", "")
                inner = f'<a href="{_esc(href)}">{inner}</a>'
            out.append(inner)
        elif name in {"note", "annotation", "bookmark", "bookmark-start", "bookmark-end", "soft-page-break"}:
            pass
        elif isinstance(child.tag, str):
            out.append(_esc("".join(child.itertext())))
        out.append(_esc(child.tail or ""))
    return "".join(out)


def odf_blocks_html(container: etree._Element, styles: dict) -> str:
    parts = []
    for child in container:
        if not isinstance(child.tag, str):
            continue
        name = etree.QName(child).localname
        if name == "h":
            level = min(int(child.get(_q("text", "outline-level"), "1") or 1), 6)
            parts.append(f"<h{level}>{odf_inline(child, styles)}</h{level}>")
        elif name == "p":
            content = odf_inline(child, styles)
            if content.strip():
                parts.append(f"<p>{content}</p>")
        elif name == "list":
            items = []
            for item in child.iter(_q("text", "list-item")):
                if item.getparent() is not child:
                    continue
                items.append(f"<li>{odf_blocks_html(item, styles)}</li>")
            parts.append(f"<ul>{''.join(items)}</ul>")
        elif name == "table":
            rows = []
            for row in child.iter(_q("table", "table-row")):
                cells = []
                for cell in row:
                    if etree.QName(cell).localname not in {"table-cell", "covered-table-cell"}:
                        continue
                    text = " ".join("".join(p.itertext()) for p in cell.iter(_q("text", "p")))
                    repeat = min(int(cell.get(_q("table", "number-columns-repeated"), "1")), 64)
                    cells.extend([f"<td>{_esc(text)}</td>"] * (repeat if text else 1))
                while cells and cells[-1] == "<td></td>":
                    cells.pop()
                if cells:
                    rows.append(f"<tr>{''.join(cells)}</tr>")
            parts.append(f"<table>{''.join(rows)}</table>")
        elif name in {"section", "list-item", "list-header", "index-body", "table-of-content"}:
            parts.append(odf_blocks_html(child, styles))
    return "".join(parts)


def odt_to_html(data: bytes) -> str:
    root = read_odf_xml(data)
    styles = odf_text_styles(root)
    body = root.find(f"{_q('office', 'body')}/{_q('office', 'text')}")
    if body is None:
        raise ValueError("The file is not an OpenDocument text document")
    return odf_blocks_html(body, styles)


def read_html(data: bytes, fmt: str) -> str:
    """Any supported document format as an HTML fragment (not yet sanitized)."""
    if fmt == "pdf":
        return pdf_to_html(data)
    if fmt == "docx":
        return docx_to_html(data)
    if fmt == "doc":
        return text_to_html(doc_to_text(data))
    if fmt == "txt":
        return text_to_html(decode_text(data))
    if fmt == "md":
        return markdown_to_html(decode_text(data))
    if fmt == "html":
        return decode_text(data)
    if fmt == "rtf":
        return text_to_html(rtf_to_text(data))
    if fmt == "odt":
        return odt_to_html(data)
    raise ValueError(f"Cannot read {fmt} as a document")


# ---------------------------------------------------------------- HTML -> blocks


@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    code: bool = False
    href: str | None = None


@dataclass
class Block:
    kind: str  # heading | para | item | pre | table | image | rule | page
    runs: list[Run] = field(default_factory=list)
    level: int = 0
    ordered: bool = False
    text: str = ""
    rows: list[list[str]] = field(default_factory=list)
    image: bytes = b""

    @property
    def plain(self) -> str:
        return "".join(run.text for run in self.runs)


_BLOCK_TAGS = {
    "div", "section", "article", "main", "header", "footer", "nav", "aside", "blockquote", "center", "figure",
    "address", "p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "ul", "ol", "li", "dl", "dt", "dd", "table",
    "hr", "figcaption", "caption", "body",
}


def _style_for(tag: str, style: dict) -> dict:
    style = dict(style)
    if tag in {"b", "strong", "th"}:
        style["bold"] = True
    elif tag in {"i", "em", "cite", "var", "q"}:
        style["italic"] = True
    elif tag in {"u", "ins"}:
        style["underline"] = True
    elif tag in {"code", "kbd", "samp", "tt"}:
        style["code"] = True
    return style


def html_blocks(body: etree._Element) -> list[Block]:
    blocks: list[Block] = []

    def inline(element, style, runs: list[Run]) -> None:
        if element.text:
            runs.append(Run(element.text, **style))
        for child in element:
            tag = child.tag.lower() if isinstance(child.tag, str) else ""
            if tag == "br":
                runs.append(Run("\n", **style))
            elif tag == "img":
                decoded = _decode_image(child.get("src", ""))
                if decoded:
                    flush_into(runs)
                    blocks.append(Block("image", image=decoded))
            elif tag in _BLOCK_TAGS:
                # A block inside inline content (e.g. <li><p>..</p></li>): keep its text inline.
                runs.append(Run(" ", **style))
                inline(child, style, runs)
                runs.append(Run(" ", **style))
            else:
                child_style = _style_for(tag, style)
                if tag == "a" and child.get("href"):
                    child_style["href"] = child.get("href")
                inline(child, child_style, runs)
            if child.tail:
                runs.append(Run(child.tail, **style))

    pending: dict = {"runs": None}

    def flush_into(runs: list[Run]) -> None:
        """Emit inline text gathered so far as a paragraph (used before an image)."""
        if pending["runs"] is runs and _has_text(runs):
            blocks.append(Block("para", runs=_tidy(list(runs))))
            runs.clear()

    def container(element, list_level: int = 0) -> None:
        runs: list[Run] = []
        pending["runs"] = runs

        def flush() -> None:
            if _has_text(runs):
                blocks.append(Block("para", runs=_tidy(list(runs))))
            runs.clear()

        if element.text:
            runs.append(Run(element.text))
        for child in element:
            tag = child.tag.lower() if isinstance(child.tag, str) else ""
            if tag in _BLOCK_TAGS:
                flush()
                block(child, tag, list_level)
                pending["runs"] = runs
            else:
                holder = etree.Element("span")
                holder.append(_copy_without_tail(child))
                inline(holder, {}, runs)
            if child.tail:
                runs.append(Run(child.tail))
        flush()

    def block(element, tag: str, list_level: int) -> None:
        if element.get("data-break") == "page" and blocks:
            blocks.append(Block("page"))
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            runs: list[Run] = []
            pending["runs"] = runs
            inline(element, {}, runs)
            if _has_text(runs):
                blocks.append(Block("heading", runs=_tidy(runs), level=int(tag[1])))
        elif tag in {"p", "dt", "dd", "figcaption", "caption", "address"}:
            runs = []
            pending["runs"] = runs
            inline(element, {"bold": tag == "dt"}, runs)
            if _has_text(runs):
                blocks.append(Block("para", runs=_tidy(runs)))
        elif tag == "pre":
            blocks.append(Block("pre", text=element.text_content().rstrip("\n")))
        elif tag in {"ul", "ol"}:
            for item in element:
                if not isinstance(item.tag, str) or item.tag.lower() != "li":
                    continue
                runs = []
                pending["runs"] = runs
                nested = []
                holder = etree.Element("span")
                holder.text = item.text
                for child in item:
                    if isinstance(child.tag, str) and child.tag.lower() in {"ul", "ol"}:
                        nested.append(child)
                        if child.tail:
                            tail = etree.SubElement(holder, "span")
                            tail.text = child.tail
                    else:
                        holder.append(_copy_with_tail(child))
                inline(holder, {}, runs)
                blocks.append(Block("item", runs=_tidy(runs), level=list_level, ordered=tag == "ol"))
                for sublist in nested:
                    block(sublist, sublist.tag.lower(), list_level + 1)
        elif tag == "table":
            rows = []
            for row in element.iter("tr"):
                cells = [" ".join(cell.text_content().split()) for cell in row if isinstance(cell.tag, str) and cell.tag.lower() in {"td", "th"}]
                if any(cells):
                    rows.append(cells)
            if rows:
                blocks.append(Block("table", rows=rows))
        elif tag == "hr":
            blocks.append(Block("rule"))
        else:  # div, section, blockquote, li outside a list, ...
            container(element, list_level)

    container(body)
    return blocks


def _copy_without_tail(element):
    from copy import deepcopy

    copy = deepcopy(element)
    copy.tail = None
    return copy


def _copy_with_tail(element):
    from copy import deepcopy

    return deepcopy(element)


def _has_text(runs: list[Run]) -> bool:
    return any(run.text.strip() for run in runs)


def _tidy(runs: list[Run]) -> list[Run]:
    """Collapse HTML whitespace like a browser: runs of spaces become one; trim the ends."""
    tidy: list[Run] = []
    for run in runs:
        text = run.text if run.code else re.sub(r"[ \t\r\n\f]+", " ", run.text) if run.text != "\n" else "\n"
        if not text:
            continue
        if tidy and tidy[-1].text.endswith((" ", "\n")) and text.startswith(" "):
            text = text.lstrip(" ")
            if not text:
                continue
        tidy.append(Run(text, run.bold, run.italic, run.underline, run.code, run.href))
    if tidy:
        tidy[0].text = tidy[0].text.lstrip()
        tidy[-1].text = tidy[-1].text.rstrip()
    for run in tidy:
        run.text = run.text.replace(" \n", "\n").replace("\n ", "\n")
    return [run for run in tidy if run.text]


def _decode_image(src: str) -> bytes | None:
    if not _DATA_IMAGE.match(src):
        return None
    try:
        return base64.b64decode(src.split(",", 1)[1], validate=False)
    except ValueError:
        return None


# ---------------------------------------------------------------- writers


PDF_CSS = """
body { font-family: sans-serif; font-size: 10.5pt; line-height: 1.4; color: #111; }
h1 { font-size: 20pt; margin: 0 0 8pt 0; } h2 { font-size: 16pt; margin: 12pt 0 6pt 0; }
h3 { font-size: 13pt; margin: 10pt 0 4pt 0; } h4, h5, h6 { font-size: 11pt; margin: 8pt 0 4pt 0; }
p { margin: 0 0 6pt 0; }
pre, code { font-family: monospace; font-size: 9pt; }
pre { white-space: pre-wrap; background-color: #f4f4f6; padding: 6pt; }
table { border-collapse: collapse; margin: 4pt 0 8pt 0; }
th, td { border: 0.5pt solid #999; padding: 2pt 4pt; text-align: left; vertical-align: top; }
th { background-color: #eeeef4; font-weight: bold; }
blockquote { margin-left: 14pt; color: #444; }
a { color: #3b3bd8; text-decoration: underline; }
"""


def _size_images_for_page(body: etree._Element, width_pt: float) -> None:
    from PIL import Image

    for image in body.iter("img"):
        blob = _decode_image(image.get("src", ""))
        if not blob:
            continue
        try:
            with Image.open(io.BytesIO(blob)) as picture:
                width, height = picture.size
        except Exception:
            image.drop_tree()
            continue
        width_points = width * 0.75  # 96 dpi pixels -> points
        scale = min(1.0, width_pt / width_points) if width_points else 1.0
        image.set("width", str(max(1, int(width_points * scale))))
        image.set("height", str(max(1, int(height * 0.75 * scale))))


def html_to_pdf(markup: str, landscape: bool = False, extra_css: str = "") -> bytes:
    import pymupdf

    body = sanitize(markup)
    page = pymupdf.paper_rect("a4-l" if landscape else "a4")
    margin = 48
    _size_images_for_page(body, page.width - 2 * margin)
    for element in body.iter():
        if isinstance(element.tag, str) and element.get("data-break") == "page":
            element.set("style", "page-break-before: always")
    story = pymupdf.Story(html=body_html(body), user_css=PDF_CSS + extra_css)
    buffer = io.BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    where = page + (margin, margin, -margin, -margin)
    more = True
    pages = 0
    while more:
        device = writer.begin_page(page)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
        pages += 1
        if pages > 5000:
            raise ValueError("The document is too long to convert to PDF")
    writer.close()
    return buffer.getvalue()


def html_to_docx(markup: str) -> bytes:
    from docx import Document
    from docx.shared import Pt

    document = Document()
    for block in html_blocks(sanitize(markup)):
        _docx_block(document, block, Pt)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _docx_runs(paragraph, runs: list[Run]) -> None:
    from docx.shared import Pt, RGBColor

    for run in runs:
        pieces = run.text.split("\n")
        for index, piece in enumerate(pieces):
            if index:
                paragraph.add_run().add_break()
            if not piece:
                continue
            added = paragraph.add_run(piece)
            added.bold = run.bold or None
            added.italic = run.italic or None
            added.underline = run.underline or bool(run.href) or None
            if run.code:
                added.font.name = "Consolas"
                added.font.size = Pt(9.5)
            if run.href:
                added.font.color.rgb = RGBColor(0x1F, 0x4E, 0xD8)


def _docx_block(document, block: Block, Pt) -> None:
    if block.kind == "heading":
        paragraph = document.add_paragraph(style=f"Heading {min(block.level, 9)}")
        _docx_runs(paragraph, block.runs)
    elif block.kind == "para":
        _docx_runs(document.add_paragraph(), block.runs)
    elif block.kind == "item":
        level = min(block.level, 2)
        style = ("List Number" if block.ordered else "List Bullet") + (f" {level + 1}" if level else "")
        _docx_runs(document.add_paragraph(style=style), block.runs)
    elif block.kind == "pre":
        paragraph = document.add_paragraph()
        for index, line in enumerate(block.text.split("\n")):
            if index:
                paragraph.add_run().add_break()
            run = paragraph.add_run(line)
            run.font.name = "Consolas"
            run.font.size = Pt(9.5)
    elif block.kind == "table":
        columns = max(len(row) for row in block.rows)
        table = document.add_table(rows=len(block.rows), cols=columns)
        table.style = "Table Grid"
        for row_index, row in enumerate(block.rows):
            for column, value in enumerate(row):
                cell = table.cell(row_index, column)
                cell.text = value
                if row_index == 0:
                    for run in cell.paragraphs[0].runs:
                        run.bold = True
        document.add_paragraph()
    elif block.kind == "image":
        picture = _docx_picture(block.image)
        if picture:
            from docx.shared import Inches

            data, width_inches = picture
            document.add_picture(io.BytesIO(data), width=Inches(min(6.0, width_inches)))
    elif block.kind == "page":
        document.add_page_break()


def _docx_picture(blob: bytes) -> tuple[bytes, float] | None:
    from PIL import Image

    try:
        with Image.open(io.BytesIO(blob)) as image:
            width = image.size[0] / float((image.info.get("dpi") or (96, 96))[0] or 96)
            if (image.format or "").upper() in {"PNG", "JPEG", "GIF", "BMP"}:
                return blob, max(width, 0.2)
            buffer = io.BytesIO()
            image.convert("RGBA").save(buffer, "PNG")
            return buffer.getvalue(), max(width, 0.2)
    except Exception:
        return None


def html_to_text(markup: str) -> str:
    lines: list[str] = []
    counters: dict[int, int] = {}
    for block in html_blocks(sanitize(markup)):
        if block.kind != "item":
            counters.clear()
        if block.kind == "heading":
            lines += [block.plain, ""]
        elif block.kind == "para":
            lines += [block.plain, ""]
        elif block.kind == "item":
            for level in [key for key in counters if key > block.level]:
                del counters[level]
            counters[block.level] = counters.get(block.level, 0) + 1
            marker = f"{counters[block.level]}." if block.ordered else "-"
            lines.append("  " * block.level + f"{marker} {block.plain}")
        elif block.kind == "pre":
            lines += [block.text, ""]
        elif block.kind == "table":
            lines += ["\t".join(row) for row in block.rows] + [""]
        elif block.kind == "page":
            lines.append("")
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def html_document(markup: str, title: str) -> str:
    body = sanitize(markup)
    return (
        "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{_esc(title)}</title>\n<style>\n"
        "body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;line-height:1.55;max-width:860px;margin:2rem auto;padding:0 1rem;color:#111}"
        "table{border-collapse:collapse;margin:1rem 0}th,td{border:1px solid #ccc;padding:.3rem .55rem;text-align:left;vertical-align:top}"
        "th{background:#f3f3f7}pre{background:#f4f4f6;padding:.75rem;overflow:auto}img{max-width:100%;height:auto}"
        "[data-break=page]{border-top:1px dashed #ccc;margin-top:2rem;padding-top:1rem}\n"
        "</style>\n</head>\n<body>\n" + body_html(body) + "\n</body>\n</html>\n"
    )


def _rtf_escape(text: str) -> str:
    out = []
    for char in text:
        code = ord(char)
        if char in "\\{}":
            out.append("\\" + char)
        elif char == "\n":
            out.append("\\line ")
        elif char == "\t":
            out.append("\\tab ")
        elif code < 128:
            out.append(char)
        elif code < 0x10000:
            out.append(f"\\u{code if code < 32768 else code - 65536}?")
        else:  # outside the BMP: a UTF-16 surrogate pair
            code -= 0x10000
            for unit in (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)):
                out.append(f"\\u{unit - 65536}?")
    return "".join(out)


def _rtf_runs(runs: list[Run]) -> str:
    out = []
    for run in runs:
        codes = ("\\b" if run.bold else "") + ("\\i" if run.italic else "") + ("\\ul" if run.underline or run.href else "") + ("\\f1" if run.code else "")
        text = _rtf_escape(run.text)
        out.append("{" + codes + " " + text + "}" if codes else text)
    return "".join(out)


def html_to_rtf(markup: str) -> str:
    from PIL import Image

    sizes = {1: 40, 2: 32, 3: 28, 4: 24, 5: 22, 6: 22}
    parts = ["{\\rtf1\\ansi\\ansicpg1252\\deff0\\uc1{\\fonttbl{\\f0\\fswiss Calibri;}{\\f1\\fmodern Consolas;}}\\fs22\n"]
    counters: dict[int, int] = {}
    for block in html_blocks(sanitize(markup)):
        if block.kind != "item":
            counters.clear()
        if block.kind == "heading":
            parts.append(f"\\pard\\sb240\\sa120\\b\\fs{sizes.get(block.level, 22)} {_rtf_runs(block.runs)}\\b0\\fs22\\par\n")
        elif block.kind == "para":
            parts.append(f"\\pard\\sa120 {_rtf_runs(block.runs)}\\par\n")
        elif block.kind == "item":
            counters[block.level] = counters.get(block.level, 0) + 1
            marker = f"{counters[block.level]}." if block.ordered else "\\bullet"
            indent = 360 * (block.level + 1)
            parts.append(f"\\pard\\li{indent}\\fi-360\\sa60 {marker}\\tab {_rtf_runs(block.runs)}\\par\n")
        elif block.kind == "pre":
            parts.append(f"\\pard\\sa120\\f1\\fs18 {_rtf_escape(block.text)}\\f0\\fs22\\par\n")
        elif block.kind == "table":
            columns = max(len(row) for row in block.rows)
            width = 9000 // max(columns, 1)
            borders = "\\clbrdrt\\brdrs\\clbrdrl\\brdrs\\clbrdrb\\brdrs\\clbrdrr\\brdrs"
            for row_index, row in enumerate(block.rows):
                cells_def = "".join(f"{borders}\\cellx{width * (index + 1)}" for index in range(columns))
                cells = "".join(
                    ("{\\b " if row_index == 0 else "{") + _rtf_escape(value) + "}\\cell "
                    for value in row + [""] * (columns - len(row))
                )
                parts.append(f"\\trowd\\trgaph108{cells_def}\\pard\\intbl {cells}\\row\n")
            parts.append("\\pard\\sa120\\par\n")
        elif block.kind == "image":
            try:
                with Image.open(io.BytesIO(block.image)) as image:
                    width, height = image.size
                    if (image.format or "").upper() == "JPEG":
                        kind, payload = "\\jpegblip", block.image
                    else:
                        buffer = io.BytesIO()
                        image.convert("RGBA").save(buffer, "PNG")
                        kind, payload = "\\pngblip", buffer.getvalue()
            except Exception:
                continue
            goal_w = min(width * 15, 9000)  # twips at 96 dpi, at most the text width
            goal_h = int(height * 15 * goal_w / max(width * 15, 1))
            parts.append(f"\\pard{{\\pict{kind}\\picw{width}\\pich{height}\\picwgoal{goal_w}\\pichgoal{goal_h} {payload.hex()}}}\\par\n")
        elif block.kind == "page":
            parts.append("\\page\n")
    parts.append("}")
    return "".join(parts)


def title_from(markup: str, fallback: str) -> str:
    match = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", markup, re.I | re.S)
    if match:
        text = " ".join(re.sub(r"<[^>]+>", " ", match.group(1)).split())
        if text:
            return html_lib.unescape(text)[:120]
    return fallback
