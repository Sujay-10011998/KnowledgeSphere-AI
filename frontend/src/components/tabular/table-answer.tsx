"use client";

import { ArrowDown, ArrowUp, ArrowUpDown, Calculator, ChevronDown, Download, FileSpreadsheet } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import {
  Bar, BarChart, CartesianGrid, Cell, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { saveBlob } from "@/lib/api";
import { chartData, describeOperation, formatCell, sortRows, tableToCsv, type SortDirection, type TabularResult } from "@/lib/tabular";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";

// Categorical palette (pie slices), checked for contrast on light and dark surfaces.
const PALETTE = {
  light: ["#6d5bf8", "#0e9fbf", "#e8833a", "#2f9e6e", "#d0498a", "#8a6d3b", "#5b7bd6", "#a0a0b0"],
  dark: ["#8a7dff", "#22b8d8", "#f09a55", "#43b886", "#e0679f", "#b39467", "#7d98e6", "#8c8c9c"],
};
const AXIS = {
  light: { grid: "#e2e8f0", axis: "#94a3b8", surface: "#ffffff", cursor: "rgba(15,23,42,.04)" },
  dark: { grid: "rgba(255,255,255,.07)", axis: "#71717a", surface: "#16171f", cursor: "rgba(255,255,255,.04)" },
};

type TooltipEntry = { value?: unknown; payload?: { name?: string } };

function ChartTooltip({ active, payload, label, measure }: { active?: boolean; payload?: readonly TooltipEntry[]; label?: unknown; measure: string }) {
  if (!active || !payload?.length) return null;
  const entry = payload[0];
  return (
    <div className="rounded-xl border border-slate-200 bg-white/95 px-3 py-2 text-xs shadow-xl dark:border-white/10 dark:bg-[#141622]/95">
      <p className="mb-0.5 font-semibold">{String(label ?? entry.payload?.name ?? "")}</p>
      <p className="text-slate-600 dark:text-zinc-300">
        {measure}: <span className="font-medium tabular-nums text-slate-900 dark:text-white">{formatCell(Number(entry.value))}</span>
      </p>
    </div>
  );
}

function ResultChart({ result }: { result: TabularResult }) {
  const { theme } = useTheme();
  const mode = theme === "dark" ? "dark" : "light";
  const colors = AXIS[mode];
  const palette = PALETTE[mode];
  const data = useMemo(() => chartData(result), [result]);
  if (!result.chart || data.length < 2) return null;
  const { type, x, y } = result.chart;
  const axis = { stroke: colors.axis, fontSize: 11, tickLine: false, axisLine: false } as const;
  const tooltip = <Tooltip cursor={type === "line" ? { stroke: colors.grid } : { fill: colors.cursor }} content={(props) => <ChartTooltip {...props} measure={y} />} />;

  return (
    <figure className="mt-4" aria-label={`${type} chart of ${y} by ${x}`}>
      <div className="h-56 w-full">
        <ResponsiveContainer width="100%" height="100%">
          {type === "pie" ? (
            <PieChart>
              <Pie data={data} dataKey="value" nameKey="name" innerRadius="45%" outerRadius="80%" stroke={colors.surface} strokeWidth={2} isAnimationActive={false}
                label={({ name }) => String(name)} labelLine={false} fontSize={11}>
                {data.map((item, index) => <Cell key={item.name} fill={palette[index % palette.length]} />)}
              </Pie>
              {tooltip}
            </PieChart>
          ) : type === "line" ? (
            <LineChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke={colors.grid} />
              <XAxis dataKey="name" {...axis} minTickGap={12} />
              <YAxis {...axis} width={56} tickFormatter={(value: number) => formatCell(value)} />
              {tooltip}
              <Line type="monotone" dataKey="value" name={y} stroke={palette[0]} strokeWidth={2} dot={data.length <= 24 ? { r: 2.5, fill: palette[0], strokeWidth: 0 } : false} isAnimationActive={false} />
            </LineChart>
          ) : (
            <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke={colors.grid} />
              <XAxis dataKey="name" {...axis} interval={data.length > 12 ? "preserveStartEnd" : 0} />
              <YAxis {...axis} width={56} tickFormatter={(value: number) => formatCell(value)} />
              {tooltip}
              <Bar dataKey="value" name={y} fill={palette[0]} radius={[4, 4, 0, 0]} maxBarSize={32} isAnimationActive={false} />
            </BarChart>
          )}
        </ResponsiveContainer>
      </div>
      <figcaption className="mt-1 text-center text-[11px] text-slate-500 dark:text-zinc-400">{y} by {x}</figcaption>
    </figure>
  );
}

/** The table, chart and explanation of an exact spreadsheet calculation. */
export function TableAnswer({ result }: { result: TabularResult }) {
  const [sort, setSort] = useState<{ column: number; direction: SortDirection } | null>(null);
  const rows = useMemo(
    () => (sort ? sortRows(result.table.rows, sort.column, sort.direction) : result.table.rows),
    [result.table.rows, sort],
  );
  const numeric = result.table.columns.map((_, index) => result.table.rows.some((row) => typeof row[index] === "number"));
  const steps = describeOperation(result.operation ?? {});

  function toggleSort(column: number) {
    setSort((current) => {
      if (!current || current.column !== column) return { column, direction: numeric[column] ? "desc" : "asc" };
      if (current.direction === (numeric[column] ? "desc" : "asc")) return { column, direction: numeric[column] ? "asc" : "desc" };
      return null;
    });
  }

  function downloadCsv() {
    const base = (result.sources[0]?.filename ?? "table").replace(/\.[^.]+$/, "");
    saveBlob(new Blob([tableToCsv(result.table)], { type: "text/csv;charset=utf-8" }), `${base} result.csv`);
  }

  return (
    <div className="space-y-3" data-testid="table-answer">
      <div className="chat-markdown flex items-start gap-2">
        <Calculator className="mt-1.5 h-4 w-4 shrink-0 text-brand-500" aria-hidden />
        <div className="min-w-0 [&>p]:my-0"><ReactMarkdown>{result.answer}</ReactMarkdown></div>
      </div>

      {result.table.columns.length > 0 && (
        <div className="max-h-80 overflow-auto rounded-xl border border-slate-200 dark:border-white/10">
          <table className="w-full border-collapse text-xs">
            <thead className="sticky top-0 z-10 bg-slate-50 dark:bg-[#181a24]">
              <tr>
                {result.table.columns.map((column, index) => {
                  const active = sort?.column === index;
                  const Icon = !active ? ArrowUpDown : sort.direction === "asc" ? ArrowUp : ArrowDown;
                  return (
                    <th
                      key={column}
                      scope="col"
                      aria-sort={active ? (sort.direction === "asc" ? "ascending" : "descending") : "none"}
                      className={cn("border-b border-slate-200 px-3 py-2 font-semibold dark:border-white/10", numeric[index] ? "text-right" : "text-left")}
                    >
                      <button type="button" onClick={() => toggleSort(index)} className={cn("inline-flex items-center gap-1 hover:text-brand-600 dark:hover:text-brand-300", numeric[index] && "flex-row-reverse")}>
                        {column}
                        <Icon className={cn("h-3 w-3", active ? "text-brand-500" : "text-slate-300 dark:text-zinc-600")} aria-hidden />
                      </button>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex} className="border-b border-slate-100 last:border-0 odd:bg-white even:bg-slate-50/50 dark:border-white/[0.04] dark:odd:bg-transparent dark:even:bg-white/[0.02]">
                  {row.map((value, index) => (
                    <td key={index} className={cn("px-3 py-1.5", numeric[index] ? "text-right tabular-nums" : "text-left")}>
                      {value === null ? <span className="text-slate-400">—</span> : formatCell(value)}
                    </td>
                  ))}
                </tr>
              ))}
              {rows.length === 0 && (
                <tr><td colSpan={result.table.columns.length} className="px-3 py-4 text-center text-slate-500">No matching rows.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      <ResultChart result={result} />

      <details className="group rounded-xl border border-slate-200 px-3 py-2 text-xs dark:border-white/10">
        <summary className="flex cursor-pointer list-none items-center gap-1.5 font-medium text-slate-600 dark:text-zinc-300">
          <ChevronDown className="h-3.5 w-3.5 transition group-open:rotate-180" aria-hidden />
          How this was calculated
        </summary>
        <ol className="mt-2 list-decimal space-y-1 pl-5 text-slate-600 dark:text-zinc-400">
          {steps.map((step, index) => <li key={index}>{step}</li>)}
        </ol>
        <p className="mt-2 text-[11px] text-slate-500">Computed exactly from the file; the AI only chose the columns and steps.</p>
      </details>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <ul className="flex flex-wrap gap-1.5" aria-label="Spreadsheets used">
          {result.sources.map((source) => (
            <li key={`${source.document_id}-${source.sheet ?? ""}`}>
              <Link href={`/documents/${source.document_id}`} className="badge inline-flex items-center gap-1 hover:text-brand-600 dark:hover:text-brand-300">
                <FileSpreadsheet className="h-3 w-3" aria-hidden />
                {source.filename}{source.sheet ? ` · ${source.sheet}` : ""} · {source.rows_scanned.toLocaleString()} rows
              </Link>
            </li>
          ))}
        </ul>
        {result.table.rows.length > 0 && (
          <button type="button" onClick={downloadCsv} className="secondary-button h-8 px-3 text-xs">
            <Download className="h-3.5 w-3.5" />Download CSV
          </button>
        )}
      </div>
    </div>
  );
}
