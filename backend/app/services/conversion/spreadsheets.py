"""Built-in spreadsheet conversions: every format is read into a list of sheets
(name + rows of cell values) and every output is written from it."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, time
import html as html_lib
import io
import json
import re
import zipfile

from app.services.conversion.documents import NS, decode_text, html_to_pdf, read_odf_xml

MAX_CELLS = 5_000_000
MAX_PDF_ROWS = 20_000
Value = str | int | float | bool | datetime | date | time | None


class TooLarge(ValueError):
    pass


@dataclass
class Sheet:
    name: str
    rows: list[list[Value]]


def _trim(rows: list[list[Value]]) -> list[list[Value]]:
    """Drop trailing empty cells and rows."""
    trimmed = []
    for row in rows:
        row = list(row)
        while row and (row[-1] is None or row[-1] == ""):
            row.pop()
        trimmed.append(row)
    while trimmed and not trimmed[-1]:
        trimmed.pop()
    return trimmed


def _count(sheets: list[Sheet]) -> None:
    if sum(len(row) for sheet in sheets for row in sheet.rows) > MAX_CELLS:
        raise TooLarge("The spreadsheet has too many cells to convert")


# ---------------------------------------------------------------- readers


def read_xlsx(data: bytes) -> list[Sheet]:
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        sheets, cells = [], 0
        for worksheet in workbook.worksheets:
            rows = []
            for row in worksheet.iter_rows(values_only=True):
                rows.append(list(row))
                cells += len(row)
                if cells > MAX_CELLS:
                    raise TooLarge("The spreadsheet has too many cells to convert")
            sheets.append(Sheet(worksheet.title, _trim(rows)))
        return sheets
    finally:
        workbook.close()


def read_xls(data: bytes) -> list[Sheet]:
    import xlrd

    book = xlrd.open_workbook(file_contents=data, on_demand=True)
    try:
        sheets = []
        for sheet in book.sheets():
            rows = []
            for index in range(sheet.nrows):
                row = []
                for cell in sheet.row(index):
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                        except (ValueError, OverflowError):
                            row.append(cell.value)
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        row.append(bool(cell.value))
                    elif cell.ctype == xlrd.XL_CELL_NUMBER:
                        row.append(int(cell.value) if float(cell.value).is_integer() else cell.value)
                    elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                        row.append(None)
                    else:
                        row.append(cell.value)
                rows.append(row)
            sheets.append(Sheet(sheet.name, _trim(rows)))
        _count(sheets)
        return sheets
    finally:
        book.release_resources()


def _number(text: str) -> Value:
    """CSV text -> int/float when it is plainly a number (no leading zeros, no thousands separators)."""
    stripped = text.strip()
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})", stripped):
        return int(stripped)
    if re.fullmatch(r"-?(0|[1-9]\d*)\.\d+", stripped):
        return float(stripped)
    return text


def read_csv(data: bytes, typed: bool = True) -> list[Sheet]:
    text = decode_text(data)
    sample = text[:20000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    cells = 0
    for row in csv.reader(io.StringIO(text, newline=""), dialect):
        rows.append([(_number(value) if typed else value) if value != "" else None for value in row])
        cells += len(row)
        if cells > MAX_CELLS:
            raise TooLarge("The CSV file has too many cells to convert")
    return [Sheet("Sheet1", _trim(rows))]


def read_ods(data: bytes) -> list[Sheet]:
    root = read_odf_xml(data)
    table_ns, office_ns, text_ns = NS["table"], NS["office"], NS["text"]
    sheets, cells = [], 0
    for table in root.iter(f"{{{table_ns}}}table"):
        rows: list[list[Value]] = []
        for row in table.iter(f"{{{table_ns}}}table-row"):
            values: list[Value] = []
            for cell in row:
                local = cell.tag.split("}")[-1] if isinstance(cell.tag, str) else ""
                if local not in {"table-cell", "covered-table-cell"}:
                    continue
                kind = cell.get(f"{{{office_ns}}}value-type")
                if kind in {"float", "percentage", "currency"}:
                    raw = float(cell.get(f"{{{office_ns}}}value", "0"))
                    value: Value = int(raw) if raw.is_integer() else raw
                elif kind == "boolean":
                    value = cell.get(f"{{{office_ns}}}boolean-value") == "true"
                elif kind == "date":
                    raw_date = cell.get(f"{{{office_ns}}}date-value", "")
                    try:
                        value = datetime.fromisoformat(raw_date) if "T" in raw_date else date.fromisoformat(raw_date)
                    except ValueError:
                        value = raw_date
                else:
                    value = "\n".join("".join(p.itertext()) for p in cell.iter(f"{{{text_ns}}}p")) or None
                repeat = int(cell.get(f"{{{table_ns}}}number-columns-repeated", "1"))
                # Formatting often repeats empty cells to the sheet's edge (16384 columns).
                values.extend([value] * (repeat if value not in (None, "") else min(repeat, 1)))
            repeat_rows = int(row.get(f"{{{table_ns}}}number-rows-repeated", "1"))
            copies = repeat_rows if any(v not in (None, "") for v in values) else min(repeat_rows, 1)
            for _ in range(copies):
                rows.append(list(values))
                cells += len(values)
            if cells > MAX_CELLS:
                raise TooLarge("The spreadsheet has too many cells to convert")
        sheets.append(Sheet(table.get(f"{{{table_ns}}}name") or f"Sheet{len(sheets) + 1}", _trim(rows)))
    if not sheets:
        raise ValueError("The file is not an OpenDocument spreadsheet")
    return sheets


def _records_to_rows(records: list) -> list[list[Value]]:
    if all(isinstance(item, dict) for item in records):
        header: list[str] = []
        for item in records:
            for key in item:
                if key not in header:
                    header.append(key)
        return [list(header)] + [[_json_cell(item.get(key)) for key in header] for item in records]
    if all(isinstance(item, list) for item in records):
        return [[_json_cell(value) for value in item] for item in records]
    return [["value"]] + [[_json_cell(item)] for item in records]


def _json_cell(value) -> Value:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def read_json(data: bytes) -> list[Sheet]:
    try:
        parsed = json.loads(decode_text(data))
    except ValueError as exc:
        raise ValueError(f"The file is not valid JSON ({exc})") from exc
    if isinstance(parsed, list):
        sheets = [Sheet("Sheet1", _records_to_rows(parsed))]
    elif isinstance(parsed, dict) and parsed and all(isinstance(value, list) for value in parsed.values()):
        sheets = [Sheet(str(name)[:31] or f"Sheet{index + 1}", _records_to_rows(value)) for index, (name, value) in enumerate(parsed.items())]
    elif isinstance(parsed, dict):
        sheets = [Sheet("Sheet1", _records_to_rows([parsed]))]
    else:
        sheets = [Sheet("Sheet1", [["value"], [_json_cell(parsed)]])]
    _count(sheets)
    return sheets


READERS = {"xlsx": read_xlsx, "xls": read_xls, "csv": read_csv, "ods": read_ods, "json": read_json}


# ---------------------------------------------------------------- writers


def _text(value: Value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds") if value.time() != time() else value.date().isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, float):
        return repr(value) if not value.is_integer() else str(int(value))
    return str(value)


def _safe_sheet_name(name: str, used: set[str], limit: int = 31) -> str:
    base = re.sub(r"[\[\]:*?/\\]", "_", name).strip("'") or "Sheet"
    candidate, counter = base[:limit], 2
    while candidate.lower() in used:
        suffix = f" ({counter})"
        candidate = base[: limit - len(suffix)] + suffix
        counter += 1
    used.add(candidate.lower())
    return candidate


def write_csv(sheets: list[Sheet]) -> tuple[bytes, bool]:
    """CSV bytes, or a ZIP of one CSV per sheet when there are several. Returns (data, is_zip)."""
    def one(sheet: Sheet) -> bytes:
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\r\n")
        for row in sheet.rows:
            writer.writerow([_text(value) for value in row])
        # UTF-8 with BOM so Excel opens non-English text correctly.
        return ("﻿" + buffer.getvalue()).encode("utf-8")

    sheets = [sheet for sheet in sheets if sheet.rows] or sheets[:1]
    if len(sheets) == 1:
        return one(sheets[0]), False
    buffer = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for sheet in sheets:
            archive.writestr(f"{_safe_sheet_name(sheet.name, used, 80)}.csv", one(sheet))
    return buffer.getvalue(), True


def write_xlsx(sheets: list[Sheet]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    workbook = Workbook(write_only=True)
    used: set[str] = set()
    for sheet in sheets or [Sheet("Sheet1", [])]:
        worksheet = workbook.create_sheet(_safe_sheet_name(sheet.name, used))
        for row in sheet.rows:
            cells = []
            for value in row:
                if isinstance(value, str) and value.startswith(("=", "+", "-", "@")) and _number(value) == value:
                    # Text that looks like a formula stays text (no formula injection).
                    cell = WriteOnlyCell(worksheet, value=value)
                    cell.data_type = "s"
                    cells.append(cell)
                else:
                    cells.append(value)
            worksheet.append(cells)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def write_xls(sheets: list[Sheet]) -> bytes:
    import xlwt

    workbook = xlwt.Workbook(encoding="utf-8")
    date_style = xlwt.easyxf(num_format_str="yyyy-mm-dd")
    datetime_style = xlwt.easyxf(num_format_str="yyyy-mm-dd hh:mm:ss")
    used: set[str] = set()
    for sheet in sheets or [Sheet("Sheet1", [])]:
        if len(sheet.rows) > 65536 or any(len(row) > 256 for row in sheet.rows):
            raise TooLarge(f"Sheet '{sheet.name}' is larger than the XLS format allows (65,536 rows × 256 columns)")
        worksheet = workbook.add_sheet(_safe_sheet_name(sheet.name, used), cell_overwrite_ok=True)
        for r, row in enumerate(sheet.rows):
            for c, value in enumerate(row):
                if value is None:
                    continue
                if isinstance(value, datetime):
                    worksheet.write(r, c, value, datetime_style)
                elif isinstance(value, date):
                    worksheet.write(r, c, value, date_style)
                elif isinstance(value, time):
                    worksheet.write(r, c, value.isoformat())
                elif isinstance(value, str):
                    worksheet.write(r, c, value[:32767])
                else:
                    worksheet.write(r, c, value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _xml(text: str) -> str:
    return html_lib.escape(text, quote=True)


def write_ods(sheets: list[Sheet]) -> bytes:
    tables = []
    used: set[str] = set()
    for sheet in sheets or [Sheet("Sheet1", [])]:
        rows = []
        for row in sheet.rows:
            cells = []
            for value in row:
                if value is None or value == "":
                    cells.append("<table:table-cell/>")
                elif isinstance(value, bool):
                    cells.append(f'<table:table-cell office:value-type="boolean" office:boolean-value="{str(value).lower()}"><text:p>{_text(value)}</text:p></table:table-cell>')
                elif isinstance(value, (int, float)):
                    cells.append(f'<table:table-cell office:value-type="float" office:value="{value}"><text:p>{_text(value)}</text:p></table:table-cell>')
                elif isinstance(value, (datetime, date)):
                    iso = value.isoformat()
                    cells.append(f'<table:table-cell office:value-type="date" office:date-value="{iso}"><text:p>{_text(value)}</text:p></table:table-cell>')
                else:
                    paragraphs = "".join(f"<text:p>{_xml(line)}</text:p>" for line in _text(value).split("\n"))
                    cells.append(f'<table:table-cell office:value-type="string">{paragraphs}</table:table-cell>')
            rows.append(f"<table:table-row>{''.join(cells) or '<table:table-cell/>'}</table:table-row>")
        name = _xml(_safe_sheet_name(sheet.name, used))
        tables.append(f'<table:table table:name="{name}">{"".join(rows) or "<table:table-row><table:table-cell/></table:table-row>"}</table:table>')
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<office:document-content xmlns:office="{NS["office"]}" xmlns:table="{NS["table"]}" xmlns:text="{NS["text"]}" office:version="1.2">'
        f'<office:body><office:spreadsheet>{"".join(tables)}</office:spreadsheet></office:body></office:document-content>'
    )
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
        '<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.spreadsheet"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        "</manifest:manifest>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        # The mimetype entry must come first and be stored uncompressed.
        archive.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.spreadsheet", compress_type=zipfile.ZIP_STORED)
        archive.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("META-INF/manifest.xml", manifest, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def write_json(sheets: list[Sheet]) -> bytes:
    def records(sheet: Sheet) -> list:
        if not sheet.rows:
            return []
        header = [_text(value) or f"column_{index + 1}" for index, value in enumerate(sheet.rows[0])]
        width = max(len(row) for row in sheet.rows)
        header += [f"column_{index + 1}" for index in range(len(header), width)]
        out = []
        for row in sheet.rows[1:]:
            item = {}
            for index, key in enumerate(header):
                value = row[index] if index < len(row) else None
                item[key] = value.isoformat() if isinstance(value, (datetime, date, time)) else value
            out.append(item)
        return out

    sheets = [sheet for sheet in sheets if sheet.rows] or sheets[:1]
    payload = records(sheets[0]) if len(sheets) == 1 else {sheet.name: records(sheet) for sheet in sheets}
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_pdf(sheets: list[Sheet]) -> bytes:
    if sum(len(sheet.rows) for sheet in sheets) > MAX_PDF_ROWS:
        raise TooLarge(f"The spreadsheet has more than {MAX_PDF_ROWS:,} rows, too many for a PDF")
    parts = []
    widest = 0
    for index, sheet in enumerate(sheets):
        rows = sheet.rows
        width = max((len(row) for row in rows), default=0)
        widest = max(widest, width)
        attribute = ' data-break="page"' if index else ""
        body = "".join(
            "<tr>" + "".join(f"<td>{_xml(_text(row[c]) if c < len(row) else '')}</td>" for c in range(width)) + "</tr>"
            for row in rows
        )
        parts.append(f"<div{attribute}><h2>{_xml(sheet.name)}</h2>" + (f"<table>{body}</table>" if body else "<p>(empty sheet)</p>") + "</div>")
    return html_to_pdf("".join(parts), landscape=widest > 6, extra_css="body { font-size: 8.5pt; } td { padding: 1pt 3pt; }")
