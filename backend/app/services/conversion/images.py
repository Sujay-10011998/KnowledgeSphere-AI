"""Image conversions (Pillow for raster images, PyMuPDF for SVG and PDF pages)."""
from __future__ import annotations

import io
import re
import zipfile

from lxml import etree

PIL_FORMATS = {"png": "PNG", "jpg": "JPEG", "webp": "WEBP", "bmp": "BMP", "tiff": "TIFF"}
MAX_PIXELS = 120_000_000
RENDER_DPI = 150
MAX_PAGES = 500


def _flatten(image, background=(255, 255, 255)):
    """RGB on a white background (for formats without transparency)."""
    from PIL import Image

    if image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, background)
        canvas.paste(rgba, mask=rgba.getchannel("A"))
        return canvas
    return image.convert("RGB")


def _encode(image, target: str) -> bytes:
    buffer = io.BytesIO()
    if target == "jpg":
        _flatten(image).save(buffer, "JPEG", quality=92, optimize=True)
    elif target == "bmp":
        _flatten(image).save(buffer, "BMP")
    elif target == "png":
        image = image if image.mode in {"RGB", "RGBA", "L", "LA", "P", "I;16"} else image.convert("RGBA")
        image.save(buffer, "PNG", optimize=True)
    elif target == "webp":
        image = image if image.mode in {"RGB", "RGBA"} else image.convert("RGBA")
        image.save(buffer, "WEBP", quality=90, method=4)
    elif target == "tiff":
        image = image if image.mode in {"RGB", "RGBA", "L", "1"} else image.convert("RGBA")
        image.save(buffer, "TIFF", compression="tiff_lzw")
    else:
        raise ValueError(f"Cannot write {target} images")
    return buffer.getvalue()


def _frames(data: bytes) -> list:
    from PIL import Image, ImageOps, ImageSequence

    image = Image.open(io.BytesIO(data))
    if image.size[0] * image.size[1] > MAX_PIXELS:
        raise ValueError("The image is too large to convert")
    frames = []
    for frame in ImageSequence.Iterator(image):
        frames.append(ImageOps.exif_transpose(frame.copy()))
        if len(frames) >= MAX_PAGES:
            break
    return frames


def zip_files(files: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in files:
            archive.writestr(name, payload)
    return buffer.getvalue()


def convert_raster(data: bytes, target: str, stem: str) -> tuple[bytes, bool]:
    """(output bytes, is_zip). Multi-frame TIFFs become one image per frame in a ZIP."""
    frames = _frames(data)
    if target == "pdf":
        return images_to_pdf(frames), False
    if len(frames) == 1:
        return _encode(frames[0], target), False
    extension = "jpg" if target == "jpg" else target
    return zip_files([(f"{stem}-{index}.{extension}", _encode(frame, target)) for index, frame in enumerate(frames, start=1)]), True


def images_to_pdf(frames) -> bytes:
    import pymupdf

    document = pymupdf.open()
    for frame in frames:
        dpi = frame.info.get("dpi") or (96, 96)
        try:
            x_dpi, y_dpi = float(dpi[0]) or 96.0, float(dpi[1]) or 96.0
        except (TypeError, ValueError, IndexError):
            x_dpi = y_dpi = 96.0
        width, height = frame.size[0] * 72 / x_dpi, frame.size[1] * 72 / y_dpi
        page = document.new_page(width=width, height=height)
        has_alpha = frame.mode in {"RGBA", "LA"} or (frame.mode == "P" and "transparency" in frame.info)
        payload = _encode(frame, "png") if has_alpha else _encode(frame, "jpg") if frame.mode not in {"1", "L"} else _encode(frame, "png")
        page.insert_image(page.rect, stream=payload)
    out = document.tobytes(garbage=3, deflate=True)
    document.close()
    return out


_SVG_DROP = {"script", "foreignObject", "iframe", "object", "embed", "audio", "video"}


def sanitize_svg(data: bytes) -> bytes:
    """Remove scripts and every reference that is not inline (data:) or internal (#id),
    so rendering never reads other files or the network."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False, remove_comments=True)
    try:
        root = etree.fromstring(data, parser)
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"The SVG file is not valid XML ({exc})") from exc
    for element in list(root.iter()):
        if not isinstance(element.tag, str):
            continue
        if etree.QName(element).localname in _SVG_DROP:
            parent = element.getparent()
            if parent is not None:
                parent.remove(element)
            continue
        for name, value in list(element.attrib.items()):
            local = etree.QName(name).localname
            lowered = value.strip().lower()
            if local.startswith("on"):
                del element.attrib[name]
            elif local in {"href", "src"} and not (lowered.startswith("#") or lowered.startswith("data:image/")):
                del element.attrib[name]
            elif "url(" in lowered and re.search(r"url\(\s*['\"]?(?!#|data:)", lowered):
                del element.attrib[name]
    for style in root.iter("{http://www.w3.org/2000/svg}style"):
        if style.text and re.search(r"(@import|url\(\s*['\"]?(?!#|data:))", style.text, re.I):
            style.text = ""
    return etree.tostring(root)


def convert_svg(data: bytes, target: str) -> bytes:
    import pymupdf

    document = pymupdf.open(stream=sanitize_svg(data), filetype="svg")
    try:
        if target == "pdf":
            return document.convert_to_pdf()
        page = document[0]
        # Small icons are rendered larger so the result is usable.
        longest = max(page.rect.width, page.rect.height) or 1
        zoom = max(2.0, min(8.0, 2048 / longest)) if longest < 1024 else 2.0
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=target == "png")
        if target == "png":
            return pixmap.tobytes("png")
        from PIL import Image

        image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
        return _encode(image, "jpg")
    finally:
        document.close()


def pdf_to_images(data: bytes, target: str, stem: str) -> tuple[bytes, bool]:
    """Each PDF page as an image; one page -> one image, several -> a ZIP."""
    import pymupdf
    from PIL import Image

    files = []
    with pymupdf.open(stream=data, filetype="pdf") as document:
        if document.page_count > MAX_PAGES:
            raise ValueError(f"The PDF has more than {MAX_PAGES} pages, too many to turn into images")
        for index, page in enumerate(document, start=1):
            pixmap = page.get_pixmap(dpi=RENDER_DPI, alpha=False)
            if target == "png":
                payload = pixmap.tobytes("png")
            else:
                image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                payload = _encode(image, "jpg")
            files.append((f"{stem}-page-{index}.{target}", payload))
    if not files:
        raise ValueError("The PDF has no pages")
    if len(files) == 1:
        return files[0][1], False
    return zip_files(files), True
