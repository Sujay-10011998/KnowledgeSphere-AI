"""Legacy Word 97-2003 (.doc) documents.

LibreOffice (soffice) gives a faithful conversion when it is installed.
Otherwise the text is recovered from the WordDocument stream: Word stores the
body either as 8-bit (cp1252) or UTF-16 runs, so both are scanned and the more
complete reading wins. Formatting and tables are lost in that fallback.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from app.document_processing.extractors.base import BaseExtractor

_UTF16_RUN = re.compile(rb"(?:[\x20-\x7e\x09\x0a\x0d]\x00|[\xa0-\xff]\x00){8,}")
_CP1252_RUN = re.compile(rb"[\x20-\x7e\x09\x0a\x0d\x91-\x97\xa0-\xff]{12,}")


class DocExtractor(BaseExtractor):
    def extract(self, path: Path) -> str:
        converted = _with_libreoffice(path)
        if converted is not None:
            return converted
        return _from_word_stream(path)


def _with_libreoffice(path: Path) -> str | None:
    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary:
        return None
    with tempfile.TemporaryDirectory(prefix="ks-doc-") as directory:
        try:
            subprocess.run(
                [binary, "--headless", "--convert-to", "txt:Text", "--outdir", directory, str(path)],
                check=True, capture_output=True, timeout=120,
            )
        except (subprocess.SubprocessError, OSError):
            return None
        output = Path(directory) / f"{path.stem}.txt"
        return output.read_text(encoding="utf-8", errors="replace") if output.exists() else None


def _from_word_stream(path: Path) -> str:
    try:
        import olefile
    except ImportError as exc:
        raise RuntimeError("olefile is required for .doc extraction (or install LibreOffice)") from exc
    if not olefile.isOleFile(str(path)):
        raise ValueError("The file is not a Word 97-2003 document")
    with olefile.OleFileIO(str(path)) as ole:
        if not ole.exists("WordDocument"):
            raise ValueError("The file has no Word document stream")
        data = ole.openstream("WordDocument").read()
    wide = [match.decode("utf-16-le", errors="ignore") for match in _UTF16_RUN.findall(data)]
    narrow = [match.decode("cp1252", errors="ignore") for match in _CP1252_RUN.findall(data[0x200:])]
    runs = wide if sum(map(len, wide)) >= sum(map(len, narrow)) else narrow
    text = "\n".join(run.replace("\r", "\n") for run in runs)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if len(line) > 1)
