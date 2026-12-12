"""Exact conversions through an office suite: LibreOffice, or Microsoft Office on Windows.

LibreOffice is preferred (it is what a Linux server or container would run).
On Windows without it, the installed Microsoft Office is driven through COM by
office_convert.ps1. Either way the conversion runs in a child process with a
timeout, one at a time, on a private temporary copy of the file.
"""
from __future__ import annotations

from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

from app.core.config import settings

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 180
SCRIPT = Path(__file__).with_name("office_convert.ps1")
_lock = threading.Lock()

_APP_FOR = {
    "doc": "word", "docx": "word", "rtf": "word", "odt": "word",
    "xls": "excel", "xlsx": "excel", "ods": "excel",
    "ppt": "powerpoint", "pptx": "powerpoint", "odp": "powerpoint",
}
_EXECUTABLE = {"word": "WINWORD.EXE", "excel": "EXCEL.EXE", "powerpoint": "POWERPNT.EXE"}

# LibreOffice --convert-to filters, by output format.
_LIBREOFFICE_FILTERS = {
    "pdf": "pdf",
    "docx": "docx:MS Word 2007 XML",
    "txt": "txt:Text (encoded):UTF8",
    "rtf": "rtf:Rich Text Format",
    "xlsx": "xlsx:Calc MS Excel 2007 XML",
    "xls": "xls:MS Excel 97",
    "ods": "ods",
    "pptx": "pptx:Impress MS PowerPoint 2007 XML",
    "ppt": "ppt:MS PowerPoint 97",
}


class OfficeError(RuntimeError):
    pass


def _libreoffice_binary() -> str | None:
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def _ms_office_apps() -> frozenset[str]:
    if sys.platform != "win32":
        return frozenset()
    import winreg

    apps = set()
    for app, prog_id in (("word", "Word.Application"), ("excel", "Excel.Application"), ("powerpoint", "PowerPoint.Application")):
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id))
            apps.add(app)
        except OSError:
            pass
    return frozenset(apps)


@lru_cache(maxsize=1)
def detect() -> tuple[str | None, str | None, frozenset[str]]:
    """(engine name, LibreOffice binary, Microsoft Office apps) for the configured choice."""
    choice = settings.conversion_office_engine.strip().lower()
    if choice in {"none", "off", "disabled"}:
        return None, None, frozenset()
    if choice in {"auto", "libreoffice"}:
        binary = _libreoffice_binary()
        if binary:
            return "LibreOffice", binary, frozenset()
    if choice in {"auto", "msoffice", "microsoft"}:
        apps = _ms_office_apps()
        if apps:
            return "Microsoft Office", None, apps
    return None, None, frozenset()


def engine_name() -> str | None:
    return detect()[0]


def can_convert(source: str, target: str) -> bool:
    name, binary, apps = detect()
    if name is None or source not in _APP_FOR:
        return False
    if binary:
        return target in _LIBREOFFICE_FILTERS
    return _APP_FOR[source] in apps


def convert(data: bytes, source: str, target: str) -> bytes:
    """Convert with the office engine; raises OfficeError if it fails."""
    name, binary, _ = detect()
    if name is None:
        raise OfficeError("No office suite is available")
    with _lock, tempfile.TemporaryDirectory(prefix="ks-convert-") as work:
        directory = Path(work)
        source_path = directory / f"input.{source}"
        source_path.write_bytes(data)
        if binary:
            output = _run_libreoffice(binary, directory, source_path, target)
        else:
            output = _run_ms_office(directory, source_path, source, target)
        if not output.exists() or output.stat().st_size == 0:
            raise OfficeError(f"{name} did not produce a {target.upper()} file")
        return output.read_bytes()


def _run_libreoffice(binary: str, directory: Path, source_path: Path, target: str) -> Path:
    out = directory / "out"
    profile = (directory / "profile").resolve().as_uri()
    command = [
        binary, f"-env:UserInstallation={profile}", "--headless", "--norestore", "--nolockcheck",
        "--convert-to", _LIBREOFFICE_FILTERS[target], "--outdir", str(out), str(source_path),
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as exc:
        raise OfficeError("LibreOffice took too long to convert this file") from exc
    except (subprocess.CalledProcessError, OSError) as exc:
        raise OfficeError("LibreOffice could not convert this file") from exc
    return out / f"input.{target}"


def _run_ms_office(directory: Path, source_path: Path, source: str, target: str) -> Path:
    app = _APP_FOR[source]
    output = directory / f"output.{target}"
    before = _process_ids(_EXECUTABLE[app])
    command = [
        "powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
        "-App", app, "-Source", str(source_path.resolve()), "-Target", str(output.resolve()), "-Format", target,
    ]
    try:
        subprocess.run(
            command, check=True, capture_output=True, timeout=TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        # A dialog nobody can see (repair, password, conversion prompt) keeps
        # Office waiting forever: end the instance this conversion started.
        _end_new_automation_instances(app, before)
        raise OfficeError("Microsoft Office took too long to convert this file") from exc
    except subprocess.CalledProcessError as exc:
        _end_new_automation_instances(app, before)
        detail = (exc.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        logger.warning("Microsoft Office conversion %s -> %s failed: %s", source, target, " ".join(detail[:3]))
        raise OfficeError("Microsoft Office could not open or convert this file (it may be damaged or password-protected)") from exc
    except OSError as exc:
        raise OfficeError("Microsoft Office could not be started") from exc
    return output


def _process_ids(executable: str) -> set[int]:
    """PIDs of running processes with this executable name (a fast Toolhelp snapshot)."""
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return set()
    pids = set()
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.szExeFile.lower() == executable.lower():
                pids.add(int(entry.th32ProcessID))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return pids


def _automation_pids(app: str) -> set[int]:
    """Office processes started by automation (never ones a person opened)."""
    query = (
        f"Get-CimInstance Win32_Process -Filter \"Name='{_EXECUTABLE[app]}'\" | "
        "Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", query],
            capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        rows = json.loads(result.stdout or b"[]")
    except (subprocess.SubprocessError, OSError, ValueError):
        return set()
    if isinstance(rows, dict):
        rows = [rows]
    return {
        int(row["ProcessId"]) for row in rows
        if "/automation" in str(row.get("CommandLine") or "").lower()
    }


def _end_new_automation_instances(app: str, before: set[int]) -> None:
    """End the Office instance this conversion started: new since `before`, and
    launched by automation (an instance a person opened meanwhile is left alone)."""
    for pid in _automation_pids(app) - before:
        try:
            os.kill(pid, 9)
        except OSError:
            pass
