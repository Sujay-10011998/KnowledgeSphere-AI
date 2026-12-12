"""Supported file types: their extractor and how to recognize a genuine file.

Upload validation and extraction both read this table, so a type is either
fully supported or not accepted at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.document_processing.extractors.base import BaseExtractor
from app.document_processing.extractors.csv_extractor import CsvExtractor
from app.document_processing.extractors.doc_extractor import DocExtractor
from app.document_processing.extractors.docx_extractor import DocxExtractor
from app.document_processing.extractors.excel_extractor import ExcelExtractor
from app.document_processing.extractors.html_extractor import HtmlExtractor
from app.document_processing.extractors.image_extractor import ImageExtractor
from app.document_processing.extractors.json_extractor import JsonExtractor
from app.document_processing.extractors.media_extractor import MediaExtractor
from app.document_processing.extractors.pdf_extractor import PdfExtractor
from app.document_processing.extractors.powerpoint_extractor import PowerPointExtractor
from app.document_processing.extractors.txt_extractor import TxtExtractor
from app.document_processing.extractors.xml_extractor import XmlExtractor

ZIP = b"PK\x03\x04"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _starts(*prefixes: bytes) -> Callable[[bytes], bool]:
    return lambda data: data.startswith(prefixes)


def _is_text(data: bytes) -> bool:
    """No NUL bytes in the first 8 KB (UTF-16 files start with a BOM)."""
    head = data[:8192]
    return head.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" not in head


def _is_webp(data: bytes) -> bool:
    return len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"


def _is_mp3(data: bytes) -> bool:
    return data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0)


def _is_wav(data: bytes) -> bool:
    return len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WAVE"


# ISO base media (MP4, M4A, MOV): the first box is usually ftyp; old QuickTime
# files may start with another top-level atom.
_MP4_ATOMS = (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip", b"pnot")


def _is_mp4(data: bytes) -> bool:
    return len(data) >= 8 and data[4:8] in _MP4_ATOMS


def _is_aac(data: bytes) -> bool:
    return data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xF6 == 0xF0)


def _is_mpeg_video(data: bytes) -> bool:
    return data.startswith((b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3")) or (len(data) > 188 and data[0] == 0x47 and data[188] == 0x47)


@dataclass(frozen=True)
class FileType:
    label: str
    extractor: type[BaseExtractor]
    looks_valid: Callable[[bytes], bool]
    invalid_message: str


FILE_TYPES: dict[str, FileType] = {
    ".pdf": FileType("PDF", PdfExtractor, _starts(b"%PDF"), "The file is not a valid PDF"),
    ".docx": FileType("Word", DocxExtractor, _starts(ZIP), "The file is not a valid Word document"),
    ".doc": FileType("Word 97-2003", DocExtractor, _starts(OLE), "The file is not a valid Word 97-2003 document"),
    ".pptx": FileType("PowerPoint", PowerPointExtractor, _starts(ZIP), "The file is not a valid PowerPoint presentation"),
    ".xlsx": FileType("Excel", ExcelExtractor, _starts(ZIP), "The file is not a valid Excel workbook"),
    ".csv": FileType("CSV", CsvExtractor, _is_text, "The file is not a text CSV file"),
    ".txt": FileType("Text", TxtExtractor, _is_text, "The file is not a text file"),
    ".md": FileType("Markdown", TxtExtractor, _is_text, "The file is not a text file"),
    ".html": FileType("HTML", HtmlExtractor, _is_text, "The file is not a text HTML file"),
    ".htm": FileType("HTML", HtmlExtractor, _is_text, "The file is not a text HTML file"),
    ".json": FileType("JSON", JsonExtractor, _is_text, "The file is not a text JSON file"),
    ".xml": FileType("XML", XmlExtractor, _is_text, "The file is not a text XML file"),
    ".png": FileType("Image", ImageExtractor, _starts(b"\x89PNG\r\n\x1a\n"), "The file is not a valid PNG image"),
    ".jpg": FileType("Image", ImageExtractor, _starts(b"\xff\xd8\xff"), "The file is not a valid JPEG image"),
    ".jpeg": FileType("Image", ImageExtractor, _starts(b"\xff\xd8\xff"), "The file is not a valid JPEG image"),
    ".webp": FileType("Image", ImageExtractor, _is_webp, "The file is not a valid WebP image"),
    ".tif": FileType("Image", ImageExtractor, _starts(b"II*\x00", b"MM\x00*"), "The file is not a valid TIFF image"),
    ".tiff": FileType("Image", ImageExtractor, _starts(b"II*\x00", b"MM\x00*"), "The file is not a valid TIFF image"),
    ".bmp": FileType("Image", ImageExtractor, _starts(b"BM"), "The file is not a valid BMP image"),
    # Audio and video: transcribed with timestamps (see media_extractor).
    ".mp3": FileType("Audio", MediaExtractor, _is_mp3, "The file is not a valid MP3 file"),
    ".mpga": FileType("Audio", MediaExtractor, _is_mp3, "The file is not a valid MP3 file"),
    ".wav": FileType("Audio", MediaExtractor, _is_wav, "The file is not a valid WAV file"),
    ".m4a": FileType("Audio", MediaExtractor, _is_mp4, "The file is not a valid M4A file"),
    ".aac": FileType("Audio", MediaExtractor, _is_aac, "The file is not a valid AAC file"),
    ".ogg": FileType("Audio", MediaExtractor, _starts(b"OggS"), "The file is not a valid Ogg file"),
    ".oga": FileType("Audio", MediaExtractor, _starts(b"OggS"), "The file is not a valid Ogg file"),
    ".opus": FileType("Audio", MediaExtractor, _starts(b"OggS"), "The file is not a valid Opus file"),
    ".flac": FileType("Audio", MediaExtractor, _starts(b"fLaC"), "The file is not a valid FLAC file"),
    ".mp4": FileType("Video", MediaExtractor, _is_mp4, "The file is not a valid MP4 file"),
    ".m4v": FileType("Video", MediaExtractor, _is_mp4, "The file is not a valid MP4 file"),
    ".mov": FileType("Video", MediaExtractor, _is_mp4, "The file is not a valid QuickTime (MOV) file"),
    ".webm": FileType("Video", MediaExtractor, _starts(b"\x1a\x45\xdf\xa3"), "The file is not a valid WebM file"),
    ".mkv": FileType("Video", MediaExtractor, _starts(b"\x1a\x45\xdf\xa3"), "The file is not a valid MKV file"),
    ".mpeg": FileType("Video", MediaExtractor, _is_mpeg_video, "The file is not a valid MPEG file"),
}
SUPPORTED_EXTENSIONS = frozenset(FILE_TYPES)
IMAGE_EXTENSIONS = frozenset(suffix for suffix, kind in FILE_TYPES.items() if kind.extractor is ImageExtractor)
MEDIA_EXTENSIONS = frozenset(suffix for suffix, kind in FILE_TYPES.items() if kind.extractor is MediaExtractor)


def get_extractor(path: Path) -> BaseExtractor:
    file_type = FILE_TYPES.get(path.suffix.lower())
    if file_type is None:
        raise ValueError(f"No extractor is configured for {path.suffix or 'unknown file type'}")
    return file_type.extractor()


def validate_content(data: bytes, suffix: str) -> str | None:
    """None when the bytes match the extension, else a message saying why not."""
    file_type = FILE_TYPES.get(suffix)
    if file_type is None:
        return f"Unsupported file type: {suffix or 'unknown'}"
    return None if file_type.looks_valid(data) else file_type.invalid_message
