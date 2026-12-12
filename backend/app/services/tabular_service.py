"""Exact calculations over CSV/TSV/XLSX/XLS documents.

The LLM never sees the data and never computes anything. It reads only the
schema (sheet names, column names and types, three sample rows) and writes a
small JSON query spec. The spec is validated against the schema and executed
here in pure Python, so every number in the answer is exact.

Query spec (the DSL)::

    {
      "source": {"document_id": 12, "sheet": "Sales"},
      "filters": [
        {"column": "Region", "op": "=", "value": "North"},
        {"column": "Order date", "part": "year", "op": "=", "value": 2024}
      ],
      "group_by": ["Region", {"column": "Order date", "part": "month"}],
      "aggregations": [{"fn": "sum", "column": "Amount", "as": "Total amount"}],
      "columns": ["Region", "Amount"],          # rows to list when nothing is aggregated
      "sort": [{"by": "Total amount", "dir": "desc"}],
      "limit": 10,
      "chart": {"type": "bar"}                  # bar | line | pie | null
    }

ops: = != > >= < <= contains in between. Date parts: year, quarter, month
(filters compare numbers: year 2024, quarter 1-4, month 1-12; groups use
labels: "2024", "2024-Q1", "2024-03"). Aggregations: sum avg count min max
count_distinct.
"""
from __future__ import annotations

from collections import OrderedDict
import csv
from dataclasses import dataclass, field
from datetime import date, datetime
import io
import json
import logging
from pathlib import Path
import re
import threading

from app.core.config import settings

logger = logging.getLogger(__name__)

TABULAR_EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls"}
MAX_RESULT_ROWS = 1000
DEFAULT_LOOKUP_ROWS = 50
OPS = ("=", "!=", ">", ">=", "<", "<=", "contains", "in", "between")
FUNCTIONS = ("sum", "avg", "count", "min", "max", "count_distinct")
DATE_PARTS = ("year", "quarter", "month")
CHART_TYPES = ("bar", "line", "pie")


class TabularError(Exception):
    """The question cannot be answered from the tables (shown to the user)."""


# ------------------------------------------------------------------ parsing

_CURRENCY_SYMBOLS = "$€£¥₹"
_NUMBER = re.compile(
    r"^(?P<neg>-|\()?\s*(?P<cur>[$€£¥₹]|USD|EUR|GBP|INR)?\s*(?P<neg2>-)?\s*"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)\s*(?P<pct>%)?\s*(?P<cur2>[$€£¥₹]|USD|EUR|GBP|INR)?\s*\)?$",
    re.IGNORECASE,
)
_DATE_FORMATS = (
    "%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M",
    "%m/%d/%Y", "%d/%m/%Y", "%m/%d/%y", "%d-%m-%Y", "%d.%m.%Y", "%m-%d-%Y",
    "%b %d %Y", "%b %d, %Y", "%d %b %Y", "%B %d %Y", "%B %d, %Y", "%d %B %Y", "%d-%b-%Y", "%d-%b-%y",
    "%Y-%m", "%b %Y", "%B %Y",
)


def parse_number(value) -> float | None:
    """A number from a cell: 1200, "1,200.50", "$1,200.50", "(300)", "-€5", "12%"."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    text = value.strip().replace(" ", "").replace(" ", "")
    if not text:
        return None
    match = _NUMBER.match(text)
    if not match:
        return None
    if text.startswith("(") != text.endswith(")"):
        return None
    number = float(match.group("num").replace(",", ""))
    if match.group("neg") or match.group("neg2"):
        number = -number
    return number


def currency_symbol(value) -> str | None:
    if not isinstance(value, str):
        return None
    for symbol in _CURRENCY_SYMBOLS:
        if symbol in value:
            return symbol
    upper = value.upper()
    for code, symbol in (("USD", "$"), ("EUR", "€"), ("GBP", "£"), ("INR", "₹")):
        if code in upper:
            return symbol
    return None


def parse_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 40 or not re.search(r"\d", text):
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def _is_empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


# ------------------------------------------------------------------ tables

@dataclass
class Column:
    name: str
    type: str  # number | date | text
    currency: str | None = None
    percent: bool = False


@dataclass
class Table:
    document_id: int
    filename: str
    sheet: str | None
    columns: list[Column]
    rows: list[list]  # typed values: float | date | str | None
    rows_scanned: int
    truncated: bool = False

    def column(self, name) -> Column | None:
        if not isinstance(name, str):
            return None
        for column in self.columns:
            if column.name == name:
                return column
        lowered = name.strip().lower()
        for column in self.columns:
            if column.name.lower() == lowered:
                return column
        return None

    def index(self, column: Column) -> int:
        return self.columns.index(column)


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _looks_like_header(row: list, width: int) -> bool:
    cells = [cell for cell in row if not _is_empty(cell)]
    if not cells or len(cells) < max(1, (width + 1) // 2):
        return False
    texty = sum(1 for cell in cells if isinstance(cell, str) and parse_number(cell) is None and parse_date(cell) is None)
    return texty >= max(1, int(len(cells) * 0.7)) and len({_cell_text(cell).lower() for cell in cells}) == len(cells)


def _unique_names(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    result = []
    for position, name in enumerate(names):
        name = re.sub(r"\s+", " ", name).strip() or f"Column {position + 1}"
        key = name.lower()
        if key in seen:
            seen[key] += 1
            name = f"{name} ({seen[key]})"
        else:
            seen[key] = 1
        result.append(name)
    return result


def build_table(raw_rows: list[list], document_id: int, filename: str, sheet: str | None, truncated: bool = False) -> Table | None:
    """Detect the header row, infer column types and convert the cells."""
    rows = [list(row) for row in raw_rows if any(not _is_empty(cell) for cell in row)]
    if not rows:
        return None
    width = max(len(row) for row in rows[:200])
    # Trailing columns that are empty everywhere (spreadsheet formatting) are dropped.
    while width > 0 and all(len(row) < width or _is_empty(row[width - 1]) for row in rows[:2000]):
        width -= 1
    if width == 0:
        return None
    rows = [(row + [None] * width)[:width] for row in rows]
    header_index = None
    for position, row in enumerate(rows[:10]):
        if _looks_like_header(row, width):
            header_index = position
            break
    if header_index is None:
        names = [f"Column {position + 1}" for position in range(width)]
        body = rows
    else:
        names = [_cell_text(cell) for cell in rows[header_index]]
        body = rows[header_index + 1:]
    names = _unique_names(names)

    columns: list[Column] = []
    for position, name in enumerate(names):
        values = [row[position] for row in body if not _is_empty(row[position])]
        sample = values[:5000]
        numbers = sum(1 for value in sample if parse_number(value) is not None)
        dates = sum(1 for value in sample if not isinstance(value, (int, float)) and parse_date(value) is not None)
        kind = "text"
        if sample and numbers >= 0.9 * len(sample):
            kind = "number"
        elif sample and dates >= 0.9 * len(sample):
            kind = "date"
        column = Column(name, kind)
        if kind == "number":
            symbols = [currency_symbol(value) for value in sample if isinstance(value, str)]
            symbols = [symbol for symbol in symbols if symbol]
            if symbols and len(symbols) >= 0.5 * len(sample):
                column.currency = max(set(symbols), key=symbols.count)
            percents = sum(1 for value in sample if isinstance(value, str) and value.strip().endswith("%"))
            column.percent = bool(sample) and percents >= 0.5 * len(sample)
        columns.append(column)

    typed_rows = []
    for row in body:
        typed = []
        for column, value in zip(columns, row):
            if _is_empty(value):
                typed.append(None)
            elif column.type == "number":
                typed.append(parse_number(value))
            elif column.type == "date":
                typed.append(parse_date(value))
            else:
                typed.append(_cell_text(value))
        typed_rows.append(typed)
    return Table(document_id, filename, sheet, columns, typed_rows, len(typed_rows), truncated)


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _read_delimited(path: Path, suffix: str, limit: int) -> tuple[list[list], bool]:
    text = _decode(path.read_bytes())
    delimiter = "\t" if suffix == ".tsv" else ","
    if suffix != ".tsv":
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    rows: list[list] = []
    truncated = False
    for row in csv.reader(io.StringIO(text), delimiter=delimiter):
        if len(rows) > limit:  # one extra row for the header
            truncated = True
            break
        rows.append(row)
    return rows, truncated


def _read_xlsx(path: Path, limit: int) -> list[tuple[str, list[list], bool]]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    sheets = []
    try:
        for worksheet in workbook.worksheets:
            rows: list[list] = []
            truncated = False
            for row in worksheet.iter_rows(values_only=True):
                if len(rows) > limit:
                    truncated = True
                    break
                rows.append(list(row))
            sheets.append((worksheet.title, rows, truncated))
    finally:
        workbook.close()
    return sheets


def _read_xls(path: Path, limit: int) -> list[tuple[str, list[list], bool]]:
    try:
        import xlrd
    except ImportError as exc:  # pragma: no cover - xlrd is optional
        raise TabularError("Old Excel (.xls) files can't be read on this server. Save it as .xlsx.") from exc
    book = xlrd.open_workbook(str(path))
    sheets = []
    for sheet in book.sheets():
        rows = []
        count = min(sheet.nrows, limit + 1)
        for index in range(count):
            row = []
            for cell in sheet.row(index):
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                    except Exception:
                        row.append(cell.value)
                elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    row.append(None)
                else:
                    row.append(cell.value)
            rows.append(row)
        sheets.append((sheet.name, rows, sheet.nrows > limit + 1))
    return sheets


def is_tabular_document(document) -> bool:
    return Path(getattr(document, "filename", "") or "").suffix.lower() in TABULAR_EXTENSIONS


_CACHE: "OrderedDict[tuple, list[Table]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_SIZE = 8


def load_tables(document) -> list[Table]:
    """Every non-empty sheet of a spreadsheet document (one table for CSV/TSV)."""
    path = Path(document.storage_path or "")
    if not path.is_file():
        raise TabularError(f"The original file of {document.filename} is not available.")
    suffix = Path(document.filename or path.name).suffix.lower()
    if suffix not in TABULAR_EXTENSIONS:
        suffix = path.suffix.lower()
    limit = max(1, int(settings.tabular_max_rows))
    stat = path.stat()
    key = (document.id, str(path), stat.st_mtime_ns, stat.st_size, limit)
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    try:
        if suffix in {".csv", ".tsv"}:
            rows, truncated = _read_delimited(path, suffix, limit)
            sheets = [(None, rows, truncated)]
        elif suffix == ".xls":
            sheets = _read_xls(path, limit)
        else:
            sheets = _read_xlsx(path, limit)
    except TabularError:
        raise
    except Exception as exc:
        logger.warning("Could not read spreadsheet %s", document.id, exc_info=True)
        raise TabularError(f"{document.filename} could not be read as a spreadsheet.") from exc
    tables = []
    for sheet, rows, truncated in sheets:
        table = build_table(rows, document.id, document.filename, sheet, truncated)
        if table is not None and table.rows:
            tables.append(table)
    with _CACHE_LOCK:
        _CACHE[key] = tables
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    return tables


# ------------------------------------------------------------------ schema

def _json_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return int(value)
        return round(value, 6)
    return value


def table_schema(table: Table) -> dict:
    columns = []
    for position, column in enumerate(table.columns):
        entry = {"name": column.name, "type": column.type}
        if column.currency:
            entry["currency"] = column.currency
        if column.type == "date":
            values = [row[position] for row in table.rows if row[position] is not None]
            if values:
                entry["range"] = [min(values).isoformat(), max(values).isoformat()]
        columns.append(entry)
    return {
        "document_id": table.document_id,
        "filename": table.filename,
        "sheet": table.sheet,
        "row_count": len(table.rows),
        "truncated": table.truncated,
        "columns": columns,
        "sample_rows": [[_json_value(value) for value in row] for row in table.rows[:3]],
    }


def _schema_prompt(tables: list[Table]) -> str:
    parts = []
    for table in tables:
        schema = table_schema(table)
        sheet = f', sheet "{table.sheet}"' if table.sheet else ""
        lines = [f'document_id={table.document_id} "{table.filename}"{sheet} ({schema["row_count"]} rows)']
        for column in schema["columns"]:
            extra = ""
            if column.get("currency"):
                extra = f", {column['currency']}"
            if column.get("range"):
                extra += f", {column['range'][0]}..{column['range'][1]}"
            text = column["name"][:80]
            lines.append(f"- {text} ({column['type']}{extra})")
        for row in schema["sample_rows"]:
            cells = [str(value)[:40] if value is not None else "" for value in row[:20]]
            lines.append("  sample: " + json.dumps(cells, ensure_ascii=False))
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


# ------------------------------------------------------------------ the spec

SPEC_SYSTEM_PROMPT = """You translate a question about spreadsheet data into a JSON query. You see only the schema, never the data. Reply with JSON only, no prose.
Format:
{"source":{"document_id":N,"sheet":"name or null"},
"filters":[{"column":"C","op":"=|!=|>|>=|<|<=|contains|in|between","value":V,"part":"year|quarter|month (date columns only, optional)"}],
"group_by":["C" or {"column":"C","part":"year|quarter|month"}],
"aggregations":[{"fn":"sum|avg|count|min|max|count_distinct","column":"C (omit for count of rows)","as":"short label"}],
"columns":["C"] (rows to list when nothing is aggregated),
"sort":[{"by":"a group column, an aggregation label or a column","dir":"asc|desc"}],
"limit":N,
"chart":{"type":"bar|line|pie"} or null}
Rules: use exact column names from the schema. "in" takes a list, "between" takes [low, high]. Dates as "YYYY-MM-DD". With "part", filter values are numbers (year 2024, quarter 1-4, month 1-12). For "top N" sort desc and set limit. Use a line chart for trends over time, bar for comparisons across categories, pie only for shares of a whole, null for a single number or a row lookup.
If the data cannot answer the question, reply {"unanswerable":"reason"}."""


def _strip_fences(text: str) -> str:
    text = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fenced:
        text = fenced.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start:end + 1]
    return text


def parse_json_object(text: str) -> dict:
    data = json.loads(_strip_fences(text))
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data


@dataclass
class Filter:
    column: Column
    op: str
    value: object
    part: str | None = None


@dataclass
class GroupKey:
    column: Column
    part: str | None = None

    @property
    def label(self) -> str:
        return f"{self.column.name} ({self.part})" if self.part else self.column.name


@dataclass
class Aggregation:
    fn: str
    column: Column | None
    label: str


@dataclass
class Spec:
    table: Table
    filters: list[Filter] = field(default_factory=list)
    group_by: list[GroupKey] = field(default_factory=list)
    aggregations: list[Aggregation] = field(default_factory=list)
    columns: list[Column] = field(default_factory=list)
    sort: list[tuple[str, str]] = field(default_factory=list)
    limit: int | None = None
    chart: str | None = None
    raw: dict = field(default_factory=dict)


def _coerce(column: Column, value, part: str | None):
    if part:
        number = parse_number(value) if not isinstance(value, str) or not value.upper().startswith("Q") else parse_number(value[1:])
        if number is None:
            raise ValueError(f"{part} filter on {column.name} needs a number")
        return int(number)
    if column.type == "number":
        number = parse_number(value)
        if number is None:
            raise ValueError(f"{column.name} is a number column; {value!r} is not a number")
        return number
    if column.type == "date":
        parsed = parse_date(value) if isinstance(value, str) else None
        if parsed is None:
            raise ValueError(f"{column.name} is a date column; {value!r} is not a date (use YYYY-MM-DD)")
        return parsed
    if isinstance(value, (dict, list)):
        raise ValueError(f"Invalid value for {column.name}")
    return _cell_text(value)


def validate_spec(raw: dict, tables: list[Table]) -> Spec:
    """Check a model-written spec against the schema. Raises ValueError with the reason."""
    if not isinstance(raw, dict):
        raise ValueError("The query must be a JSON object")
    source = raw.get("source") or {}
    if not isinstance(source, dict):
        raise ValueError("source must be an object")
    try:
        document_id = int(source.get("document_id")) if source.get("document_id") is not None else None
    except (TypeError, ValueError):
        raise ValueError("source.document_id must be a number") from None
    sheet = source.get("sheet")
    candidates = [table for table in tables if document_id is None or table.document_id == document_id]
    if sheet:
        named = [table for table in candidates if (table.sheet or "").lower() == str(sheet).strip().lower()]
        candidates = named or ([] if any(table.sheet for table in candidates) else candidates)
    if not candidates:
        raise ValueError(f"Unknown source {source!r}")
    if len(candidates) > 1 and document_id is None:
        raise ValueError("source.document_id is required when there are several tables")
    table = candidates[0]

    def column_of(name, what: str) -> Column:
        column = table.column(name)
        if column is None:
            raise ValueError(f"Unknown column {name!r} in {what}")
        return column

    spec = Spec(table=table, raw=raw)
    filters = raw.get("filters") or []
    if not isinstance(filters, list):
        raise ValueError("filters must be a list")
    for item in filters[:20]:
        if not isinstance(item, dict):
            raise ValueError("Each filter must be an object")
        column = column_of(item.get("column"), "filters")
        op = str(item.get("op", "=")).strip().lower()
        op = {"==": "=", "<>": "!=", "eq": "=", "ne": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}.get(op, op)
        if op not in OPS:
            raise ValueError(f"Unknown operator {op!r}")
        part = item.get("part") or None
        if part is not None:
            part = str(part).lower()
            if part not in DATE_PARTS:
                raise ValueError(f"Unknown date part {part!r}")
            if column.type != "date":
                raise ValueError(f"{column.name} is not a date column")
        value = item.get("value")
        if op == "contains":
            if part:
                raise ValueError("contains cannot be used with a date part")
            value = _cell_text(value).lower()
            if not value:
                raise ValueError("contains needs a value")
        elif op == "in":
            if not isinstance(value, list) or not value:
                raise ValueError("in needs a non-empty list")
            value = [_coerce(column, entry, part) for entry in value[:200]]
        elif op == "between":
            if not isinstance(value, list) or len(value) != 2:
                raise ValueError("between needs [low, high]")
            value = [_coerce(column, entry, part) for entry in value]
        else:
            if value is None:
                raise ValueError(f"Filter on {column.name} needs a value")
            value = _coerce(column, value, part)
            if column.type == "text" and not part and op in {">", ">=", "<", "<="}:
                raise ValueError(f"{column.name} is a text column; use = or contains")
        spec.filters.append(Filter(column, op, value, part))

    group_by = raw.get("group_by") or []
    if isinstance(group_by, (str, dict)):
        group_by = [group_by]
    if not isinstance(group_by, list):
        raise ValueError("group_by must be a list")
    for item in group_by[:3]:
        if isinstance(item, str):
            column, part = column_of(item, "group_by"), None
        elif isinstance(item, dict):
            column = column_of(item.get("column"), "group_by")
            part = item.get("part") or None
        else:
            raise ValueError("Invalid group_by entry")
        if part is not None:
            part = str(part).lower()
            if part not in DATE_PARTS:
                raise ValueError(f"Unknown date part {part!r}")
            if column.type != "date":
                raise ValueError(f"{column.name} is not a date column")
        spec.group_by.append(GroupKey(column, part))

    aggregations = raw.get("aggregations") or []
    if isinstance(aggregations, dict):
        aggregations = [aggregations]
    if not isinstance(aggregations, list):
        raise ValueError("aggregations must be a list")
    labels: set[str] = {key.label.lower() for key in spec.group_by}
    for item in aggregations[:8]:
        if not isinstance(item, dict):
            raise ValueError("Each aggregation must be an object")
        fn = str(item.get("fn", "")).strip().lower()
        fn = {"average": "avg", "mean": "avg", "total": "sum", "distinct": "count_distinct", "nunique": "count_distinct"}.get(fn, fn)
        if fn not in FUNCTIONS:
            raise ValueError(f"Unknown aggregation {fn!r}")
        name = item.get("column")
        column = None if name in (None, "", "*") else column_of(name, "aggregations")
        if column is None and fn != "count":
            raise ValueError(f"{fn} needs a column")
        if fn in {"sum", "avg"} and column.type != "number":
            raise ValueError(f"{fn} needs a number column; {column.name} is {column.type}")
        if fn in {"min", "max"} and column.type == "text":
            raise ValueError(f"{fn} needs a number or date column")
        label = str(item.get("as") or "").strip()[:60]
        if not label:
            prefix = {"avg": "Average", "count_distinct": "Distinct"}.get(fn, fn.capitalize())
            label = "Rows" if column is None else f"{prefix} {column.name}"
        base, counter = label, 2
        while label.lower() in labels:
            label = f"{base} ({counter})"
            counter += 1
        labels.add(label.lower())
        spec.aggregations.append(Aggregation(fn, column, label))
    if spec.group_by and not spec.aggregations:
        spec.aggregations.append(Aggregation("count", None, "Rows"))

    columns = raw.get("columns") or []
    if isinstance(columns, list) and not spec.aggregations:
        spec.columns = [column_of(name, "columns") for name in columns[:30]]

    sort = raw.get("sort") or []
    if isinstance(sort, (dict, str)):
        sort = [sort]
    if not isinstance(sort, list):
        raise ValueError("sort must be a list")
    output = _output_columns(spec)
    for item in sort[:3]:
        if isinstance(item, str):
            by, direction = item, "asc"
        elif isinstance(item, dict):
            by, direction = item.get("by") or item.get("column"), str(item.get("dir") or item.get("direction") or "asc").lower()
        else:
            raise ValueError("Invalid sort entry")
        matched = next((name for name in output if isinstance(by, str) and name.lower() == by.strip().lower()), None)
        if matched is None:
            # A plain column name for a grouped date part ("Date" for "Date (month)").
            matched = next((key.label for key in spec.group_by if isinstance(by, str) and key.column.name.lower() == by.strip().lower()), None)
        if matched is None:
            raise ValueError(f"Cannot sort by {by!r}; use one of {output}")
        spec.sort.append((matched, "desc" if direction.startswith("desc") else "asc"))

    limit = raw.get("limit")
    if limit not in (None, ""):
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            raise ValueError("limit must be a number") from None
        if limit < 1:
            raise ValueError("limit must be at least 1")
        spec.limit = min(limit, MAX_RESULT_ROWS)

    chart = raw.get("chart")
    if isinstance(chart, dict):
        chart = chart.get("type")
    if isinstance(chart, str) and chart.strip().lower() in CHART_TYPES:
        spec.chart = chart.strip().lower()
    return spec


def _output_columns(spec: Spec) -> list[str]:
    if spec.aggregations:
        return [key.label for key in spec.group_by] + [item.label for item in spec.aggregations]
    return [column.name for column in (spec.columns or spec.table.columns)]


# ------------------------------------------------------------------ execution

def _date_part(value: date, part: str, for_group: bool):
    if part == "year":
        return str(value.year) if for_group else value.year
    if part == "quarter":
        quarter = (value.month - 1) // 3 + 1
        return f"{value.year}-Q{quarter}" if for_group else quarter
    return f"{value.year}-{value.month:02d}" if for_group else value.month


def _matches(value, item: Filter) -> bool:
    if value is None:
        return False
    if item.part:
        value = _date_part(value, item.part, for_group=False)
    if item.op == "contains":
        return item.value in _cell_text(value).lower()
    if isinstance(value, str):
        value = value.strip().lower()

        def norm(entry):
            return entry.strip().lower() if isinstance(entry, str) else entry
    else:
        def norm(entry):
            return entry
    target = item.value
    try:
        if item.op == "=":
            return value == norm(target)
        if item.op == "!=":
            return value != norm(target)
        if item.op == "in":
            return value in {norm(entry) for entry in target}
        if item.op == "between":
            low, high = norm(target[0]), norm(target[1])
            return low <= value <= high
        if item.op == ">":
            return value > norm(target)
        if item.op == ">=":
            return value >= norm(target)
        if item.op == "<":
            return value < norm(target)
        if item.op == "<=":
            return value <= norm(target)
    except TypeError:
        return False
    return False


class _Accumulator:
    def __init__(self, fn: str):
        self.fn = fn
        self.count = 0
        self.total = 0.0
        self.best = None
        self.distinct: set = set()

    def add(self, value, counted: bool) -> None:
        if self.fn == "count":
            if counted:
                self.count += 1
            return
        if value is None:
            return
        self.count += 1
        if self.fn in {"sum", "avg"}:
            self.total += value
        elif self.fn == "count_distinct":
            self.distinct.add(value.lower() if isinstance(value, str) else value)
        elif self.fn == "min":
            self.best = value if self.best is None or value < self.best else self.best
        elif self.fn == "max":
            self.best = value if self.best is None or value > self.best else self.best

    def result(self):
        if self.fn == "count":
            return self.count
        if self.fn == "sum":
            return self.total
        if self.fn == "avg":
            return self.total / self.count if self.count else None
        if self.fn == "count_distinct":
            return len(self.distinct)
        return self.best


def _sort_key(value):
    # None last; numbers before text; dates by date.
    if value is None:
        return (2, "")
    if isinstance(value, (int, float)):
        return (0, value)
    if isinstance(value, (date, datetime)):
        return (0, value.toordinal())
    return (1, str(value).lower())


@dataclass
class Execution:
    columns: list[str]
    rows: list[list]
    matched_rows: int
    total_groups: int


def execute(spec: Spec) -> Execution:
    table = spec.table
    filters = [(table.index(item.column), item) for item in spec.filters]
    matched = [row for row in table.rows if all(_matches(row[index], item) for index, item in filters)]

    if spec.aggregations:
        group_indexes = [(table.index(key.column), key.part) for key in spec.group_by]
        groups: "OrderedDict[tuple, list[_Accumulator]]" = OrderedDict()
        if not spec.group_by:
            groups[()] = [_Accumulator(item.fn) for item in spec.aggregations]
        for row in matched:
            key = []
            for index, part in group_indexes:
                value = row[index]
                if part and value is not None:
                    value = _date_part(value, part, for_group=True)
                key.append(value)
            key = tuple(key)
            accumulators = groups.get(key)
            if accumulators is None:
                accumulators = groups[key] = [_Accumulator(item.fn) for item in spec.aggregations]
            for accumulator, item in zip(accumulators, spec.aggregations):
                accumulator.add(row[table.index(item.column)] if item.column else None, True)
        rows = [list(key) + [acc.result() for acc in accumulators] for key, accumulators in groups.items()]
        columns = _output_columns(spec)
        if spec.group_by and not spec.sort and any(key.part for key in spec.group_by):
            rows.sort(key=lambda row: [_sort_key(value) for value in row[:len(spec.group_by)]])
    else:
        source_columns = spec.columns or table.columns
        indexes = [table.index(column) for column in source_columns]
        rows = [[row[index] for index in indexes] for row in matched]
        columns = [column.name for column in source_columns]

    for name, direction in reversed(spec.sort):
        position = columns.index(name)
        present = [row for row in rows if row[position] is not None]
        missing = [row for row in rows if row[position] is None]
        present.sort(key=lambda row: _sort_key(row[position]), reverse=direction == "desc")
        rows = present + missing
    total_groups = len(rows)
    limit = spec.limit or (MAX_RESULT_ROWS if spec.aggregations else DEFAULT_LOOKUP_ROWS)
    rows = rows[:limit]
    return Execution(columns, [[_json_value(value) for value in row] for row in rows], len(matched), total_groups)


# ------------------------------------------------------------------ wording

def format_number(value, column: Column | None = None, fn: str | None = None) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, str):
        return value
    if fn in {"count", "count_distinct"}:
        return f"{int(value):,}"
    number = float(value)
    if number.is_integer() and abs(number) < 1e15:
        text = f"{int(number):,}"
    elif abs(number) >= 100:
        text = f"{number:,.2f}"
    else:
        text = f"{number:,.4f}".rstrip("0").rstrip(".")
        if column is not None and column.currency:
            text = f"{number:,.2f}"
    if column is not None and column.currency:
        sign = "-" if text.startswith("-") else ""
        return f"{sign}{column.currency}{text.lstrip('-')}"
    if column is not None and column.percent:
        return f"{text}%"
    return text


def _value_text(value, aggregation: Aggregation | None) -> str:
    column = aggregation.column if aggregation else None
    if column is not None and column.type == "date" and isinstance(value, str):
        return value
    return format_number(value, column, aggregation.fn if aggregation else None)


def _agg_phrase(item: Aggregation) -> str:
    if item.column is None:
        return "number of rows"
    words = {"sum": "total", "avg": "average", "count": "count of", "min": "minimum", "max": "maximum",
             "count_distinct": "number of distinct"}
    return f"{words[item.fn]} {item.column.name}"


def _filter_phrase(item: Filter) -> str:
    def show(value):
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, float):
            return format_number(value, item.column)
        return str(value)

    name = f"{item.part} of {item.column.name}" if item.part else item.column.name
    if item.op == "in":
        return f"{name} is one of {', '.join(show(entry) for entry in item.value)}"
    if item.op == "between":
        return f"{name} is between {show(item.value[0])} and {show(item.value[1])}"
    if item.op == "contains":
        return f'{name} contains "{item.value}"'
    return f"{name} {item.op} {show(item.value)}"


def describe_operation(spec: Spec) -> list[str]:
    """The query in plain words, step by step."""
    table = spec.table
    where = f"{table.filename}" + (f' (sheet "{table.sheet}")' if table.sheet else "")
    steps = [f"Read {len(table.rows):,} rows from {where}" + (" (row limit reached)" if table.truncated else "") + "."]
    if spec.filters:
        steps.append("Kept rows where " + " and ".join(_filter_phrase(item) for item in spec.filters) + ".")
    if spec.group_by:
        steps.append("Grouped by " + ", ".join(key.label for key in spec.group_by) + ".")
    if spec.aggregations:
        steps.append("Calculated " + ", ".join(_agg_phrase(item) for item in spec.aggregations) + ".")
    elif spec.columns:
        steps.append("Listed " + ", ".join(column.name for column in spec.columns) + ".")
    if spec.sort:
        steps.append("Sorted by " + ", ".join(f"{name} ({'highest' if direction == 'desc' else 'lowest'} first)" for name, direction in spec.sort) + ".")
    if spec.limit:
        steps.append(f"Kept the first {spec.limit}.")
    return steps


def compose_answer(spec: Spec, result: Execution) -> str:
    """1-2 sentences stating the exact result, built from the computed numbers."""
    condition = ""
    if spec.filters:
        condition = " where " + " and ".join(_filter_phrase(item) for item in spec.filters)
    if spec.aggregations and not spec.group_by:
        row = result.rows[0] if result.rows else [None] * len(spec.aggregations)
        parts = [f"the {_agg_phrase(item)} is **{_value_text(value, item)}**" for item, value in zip(spec.aggregations, row)]
        sentence = "; ".join(parts)
        sentence = sentence[0].upper() + sentence[1:]
        return f"{sentence} ({result.matched_rows:,} matching row{'s' if result.matched_rows != 1 else ''}{condition})."
    if spec.aggregations:
        if not result.rows:
            return f"No rows match{condition or ' the question'}."
        first = spec.aggregations[0]
        position = len(spec.group_by)
        group_label = ", ".join(key.label for key in spec.group_by)

        def name(row):
            return " / ".join("(blank)" if value is None else str(value) for value in row[:position])

        shown = result.rows if len(result.rows) <= 5 else result.rows[:3]
        listing = "; ".join(f"{name(row)}: **{_value_text(row[position], first)}**" for row in shown)
        more = "" if len(result.rows) <= 5 else f"; … ({result.total_groups:,} groups in total, see the table)"
        phrase = _agg_phrase(first)
        lead = f"{phrase[0].upper()}{phrase[1:]} by {group_label}{condition}"
        if spec.sort and spec.sort[0][0] == first.label and len(result.rows) > 1:
            best = result.rows[0]
            word = "highest" if spec.sort[0][1] == "desc" else "lowest"
            return f"**{name(best)}** has the {word} {_agg_phrase(first)}: **{_value_text(best[position], first)}**. {lead}: {listing}{more}."
        return f"{lead}: {listing}{more}."
    count = result.matched_rows
    if count == 0:
        return f"No rows match{condition or ' the question'}."
    sentence = f"Found **{count:,}** matching row{'s' if count != 1 else ''}{condition}."
    if count == 1 and result.rows and len(result.columns) <= 6:
        def cell(name, value):
            if value is None:
                return ""
            if isinstance(value, (int, float)):
                return format_number(value, spec.table.column(name))
            return str(value)

        cells = ", ".join(f"{name}: **{cell(name, value)}**" for name, value in zip(result.columns, result.rows[0]))
        sentence += f" {cells}."
    elif count > len(result.rows):
        sentence += f" Showing the first {len(result.rows):,}."
    return sentence


def _chart(spec: Spec, result: Execution) -> dict | None:
    if not spec.group_by or not spec.aggregations or len(result.rows) < 2:
        return None
    if len(spec.group_by) != 1:
        return None
    numeric = next((item for item in spec.aggregations if not (item.column and item.column.type == "date" and item.fn in {"min", "max"})), None)
    if numeric is None:
        return None
    kind = spec.chart
    if kind is None:
        kind = "line" if spec.group_by[0].part or spec.group_by[0].column.type == "date" else "bar"
    if kind == "pie":
        position = result.columns.index(numeric.label)
        values = [row[position] for row in result.rows]
        if len(values) > 8 or any(value is None or value < 0 for value in values):
            kind = "bar"
    return {"type": kind, "x": spec.group_by[0].label, "y": numeric.label}


def operation_dict(spec: Spec) -> dict:
    def value(item):
        if isinstance(item, date):
            return item.isoformat()
        if isinstance(item, list):
            return [value(entry) for entry in item]
        return _json_value(item)

    return {
        "source": {"document_id": spec.table.document_id, "sheet": spec.table.sheet},
        "filters": [
            {"column": item.column.name, "op": item.op, "value": value(item.value), **({"part": item.part} if item.part else {})}
            for item in spec.filters
        ],
        "group_by": [{"column": key.column.name, **({"part": key.part} if key.part else {})} for key in spec.group_by],
        "aggregations": [
            {"fn": item.fn, "column": item.column.name if item.column else None, "as": item.label} for item in spec.aggregations
        ],
        "columns": [column.name for column in spec.columns],
        "sort": [{"by": name, "dir": direction} for name, direction in spec.sort],
        "limit": spec.limit,
        "chart": {"type": spec.chart} if spec.chart else None,
        "steps": describe_operation(spec),
    }


def run_spec(spec: Spec) -> dict:
    result = execute(spec)
    answer = compose_answer(spec, result)
    if spec.table.truncated:
        answer += f" Only the first {spec.table.rows_scanned:,} rows of the sheet were read."
    return {
        "answer": answer,
        "table": {"columns": result.columns, "rows": result.rows},
        "chart": _chart(spec, result),
        "operation": operation_dict(spec),
        "sources": [{
            "document_id": spec.table.document_id,
            "filename": spec.table.filename,
            "sheet": spec.table.sheet,
            "rows_scanned": spec.table.rows_scanned,
        }],
    }


# ------------------------------------------------------------------ entry points

_CALCULATION = re.compile(
    r"\b(total|totals|sum|summed|add up|average|avg|mean|median|count|how many|how much|number of|max|maximum|min|minimum|"
    r"highest|lowest|largest|smallest|biggest|top|bottom|most|least|per|by|group|grouped|breakdown|trend|over time|"
    r"monthly|quarterly|yearly|annual|each|compare|rank|ranking|distinct|unique|percentage|share|revenue|sales|rows?|"
    r"which|list|show|greater than|less than|more than|between)\b",
    re.IGNORECASE,
)
_STRONG = re.compile(
    r"\b(total|sum|average|avg|mean|count|how many|how much|number of|max|maximum|min|minimum|highest|lowest|largest|"
    r"smallest|top \d+|bottom \d+|grouped|breakdown|trend|monthly|quarterly|yearly|distinct|unique)\b",
    re.IGNORECASE,
)


def looks_like_table_question(question: str, column_names: list[str] | None = None) -> bool:
    """Cheap pre-check before any LLM call."""
    text = (question or "").strip()
    if not text:
        return False
    if _STRONG.search(text):
        return True
    lowered = text.lower()
    mentioned = [name for name in column_names or [] if len(name) >= 3 and re.search(rf"\b{re.escape(name.lower())}\b", lowered)]
    return bool(mentioned) and bool(_CALCULATION.search(text))


def _llm_spec(question: str, tables: list[Table], provider, record_usage) -> dict:
    prompt = f"Tables:\n{_schema_prompt(tables)}\n\nQuestion: {question.strip()[:1000]}"
    reply = provider.generate(SPEC_SYSTEM_PROMPT, prompt)
    record_usage()
    try:
        raw = parse_json_object(reply)
    except (ValueError, json.JSONDecodeError) as exc:
        reply = provider.generate(SPEC_SYSTEM_PROMPT, f"{prompt}\n\nYour previous reply was not valid JSON ({exc}). Reply with the JSON object only.")
        record_usage()
        raw = parse_json_object(reply)
    if raw.get("unanswerable"):
        raise TabularError(str(raw.get("unanswerable")) if isinstance(raw.get("unanswerable"), str) else "The tables can't answer this question.")
    try:
        validate_spec(raw, tables)
    except ValueError as exc:
        reply = provider.generate(
            SPEC_SYSTEM_PROMPT,
            f"{prompt}\n\nYour previous query {json.dumps(raw, ensure_ascii=False)[:1500]} was invalid: {exc}. Reply with a corrected JSON object only.",
        )
        record_usage()
        raw = parse_json_object(reply)
        if raw.get("unanswerable"):
            raise TabularError("The tables can't answer this question.")
    return raw


def tables_for(documents: list) -> tuple[list[Table], list[str]]:
    tables: list[Table] = []
    problems: list[str] = []
    for document in documents:
        if not is_tabular_document(document):
            continue
        try:
            tables.extend(load_tables(document))
        except TabularError as exc:
            problems.append(str(exc))
    return tables, problems


def ask(db, user, question: str, documents: list, llm_factory, *, require_heuristic: bool = False) -> dict:
    """Answer a calculation over the spreadsheets among `documents`. Raises TabularError."""
    from app.services import usage_service

    tables, problems = tables_for(documents)
    if not tables:
        raise TabularError(problems[0] if problems else "None of the chosen documents is a spreadsheet (CSV, TSV, XLSX).")
    if require_heuristic and not looks_like_table_question(question, [column.name for table in tables for column in table.columns]):
        raise TabularError("not a calculation")
    # Keep the prompt small: at most 6 tables, and only the most relevant ones.
    if len(tables) > 6:
        words = set(re.findall(r"[a-z0-9]+", question.lower()))
        tables.sort(key=lambda table: -sum(1 for column in table.columns if set(re.findall(r"[a-z0-9]+", column.name.lower())) & words))
        tables = tables[:6]
    provider = llm_factory()

    def record_usage():
        usage = getattr(provider, "last_usage", None)
        if usage:
            usage_service.record(db, user, "tabular", usage)
            provider.last_usage = None

    try:
        raw = _llm_spec(question, tables, provider, record_usage)
        spec = validate_spec(raw, tables)
    except (ValueError, json.JSONDecodeError) as exc:
        raise TabularError(f"Couldn't turn the question into a calculation: {exc}") from exc
    return run_spec(spec)


def answer_table_question(db, user, question: str, documents: list, llm_factory) -> dict | None:
    """A TabularResult dict (see frontend/src/lib/tabular.ts) when the question is a calculation over
    the given spreadsheet documents, else None (the normal RAG answer is used)."""
    if not question or not any(is_tabular_document(document) for document in documents or []):
        return None
    try:
        return ask(db, user, question, documents, llm_factory, require_heuristic=True)
    except TabularError as exc:
        logger.info("Tabular answer not used: %s", exc)
        return None
    except Exception:
        logger.warning("Tabular answer failed; falling back to RAG", exc_info=True)
        return None


def schema_for_document(document) -> dict:
    tables = load_tables(document)
    return {
        "document_id": document.id,
        "filename": document.filename,
        "tables": [table_schema(table) for table in tables],
    }


__all__ = [
    "TabularError", "answer_table_question", "ask", "schema_for_document", "looks_like_table_question",
    "validate_spec", "execute", "run_spec", "load_tables", "build_table", "parse_number", "parse_date",
    "is_tabular_document", "parse_json_object",
]
