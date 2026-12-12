/** Result of an exact calculation over CSV/XLSX data (see backend app/services/tabular_service.py). */
export type TabularResult = {
  answer: string; // Markdown sentence(s) stating the result
  table: { columns: string[]; rows: (string | number | null)[][] };
  chart: { type: "bar" | "line" | "pie"; x: string; y: string } | null;
  operation: Record<string, unknown>; // the executed query spec, shown as "how this was calculated"
  sources: { document_id: number; filename: string; sheet?: string | null; rows_scanned: number }[];
};

export type TableCell = TabularResult["table"]["rows"][number][number];
export type SortDirection = "asc" | "desc";

/** Rows sorted by one column: numbers numerically, text case-insensitively, blanks last. */
export function sortRows(rows: TableCell[][], column: number, direction: SortDirection): TableCell[][] {
  const factor = direction === "asc" ? 1 : -1;
  return [...rows].sort((left, right) => {
    const a = left[column];
    const b = right[column];
    const aBlank = a === null || a === undefined || a === "";
    const bBlank = b === null || b === undefined || b === "";
    if (aBlank || bBlank) return aBlank === bBlank ? 0 : aBlank ? 1 : -1;
    if (typeof a === "number" && typeof b === "number") return (a - b) * factor;
    return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" }) * factor;
  });
}

/** A cell for display: numbers with thousands separators (up to 4 decimals). */
export function formatCell(value: TableCell): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return value.toLocaleString("en-US", { maximumFractionDigits: 4 });
  return value;
}

function csvField(value: TableCell): string {
  if (value === null || value === undefined) return "";
  const text = String(value);
  return /[",\r\n]/.test(text) || /^\s|\s$/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/** RFC 4180 CSV of the table (raw values, not formatted). */
export function tableToCsv(table: TabularResult["table"]): string {
  return [table.columns, ...table.rows].map((row) => row.map(csvField).join(",")).join("\r\n") + "\r\n";
}

type Filter = { column?: string; op?: string; value?: unknown; part?: string };
type Group = { column?: string; part?: string } | string;
type Aggregation = { fn?: string; column?: string | null; as?: string };

const FN_WORDS: Record<string, string> = {
  sum: "total of",
  avg: "average of",
  count: "count of",
  min: "minimum of",
  max: "maximum of",
  count_distinct: "number of distinct",
};

function show(value: unknown): string {
  if (Array.isArray(value)) return value.map(show).join(", ");
  // Years and other small integers read better without separators.
  if (typeof value === "number" && !(Number.isInteger(value) && Math.abs(value) < 10_000)) return value.toLocaleString("en-US");
  return String(value);
}

/** The executed query in plain words, one step per line. Prefers the server's own `steps`. */
export function describeOperation(operation: Record<string, unknown>): string[] {
  const steps = operation.steps;
  if (Array.isArray(steps) && steps.every((step) => typeof step === "string")) return steps as string[];
  const lines: string[] = [];
  const filters = (operation.filters as Filter[] | undefined) ?? [];
  if (filters.length) {
    lines.push(
      "Kept rows where " +
        filters
          .map((item) => {
            const name = item.part ? `${item.part} of ${item.column}` : String(item.column);
            if (item.op === "between" && Array.isArray(item.value)) return `${name} is between ${show(item.value[0])} and ${show(item.value[1])}`;
            if (item.op === "in") return `${name} is one of ${show(item.value)}`;
            return `${name} ${item.op ?? "="} ${show(item.value)}`;
          })
          .join(" and ") + ".",
    );
  }
  const groups = (operation.group_by as Group[] | undefined) ?? [];
  if (groups.length) {
    lines.push("Grouped by " + groups.map((item) => (typeof item === "string" ? item : item.part ? `${item.column} (${item.part})` : item.column)).join(", ") + ".");
  }
  const aggregations = (operation.aggregations as Aggregation[] | undefined) ?? [];
  if (aggregations.length) {
    lines.push("Calculated " + aggregations.map((item) => (item.column ? `${FN_WORDS[item.fn ?? ""] ?? item.fn} ${item.column}` : "number of rows")).join(", ") + ".");
  }
  const sort = (operation.sort as { by?: string; dir?: string }[] | undefined) ?? [];
  if (sort.length) lines.push("Sorted by " + sort.map((item) => `${item.by} (${item.dir === "desc" ? "highest" : "lowest"} first)`).join(", ") + ".");
  if (typeof operation.limit === "number") lines.push(`Kept the first ${operation.limit}.`);
  return lines.length ? lines : ["Listed the matching rows."];
}

/** Chart data: one object per table row, keyed by column name, with numeric y values only. */
export function chartData(result: TabularResult): { name: string; value: number }[] {
  if (!result.chart) return [];
  const x = result.table.columns.indexOf(result.chart.x);
  const y = result.table.columns.indexOf(result.chart.y);
  if (x < 0 || y < 0) return [];
  return result.table.rows
    .filter((row) => typeof row[y] === "number")
    .map((row) => ({ name: row[x] === null ? "(blank)" : String(row[x]), value: row[y] as number }));
}
