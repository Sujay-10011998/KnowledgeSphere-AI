"use client";

import { ChevronsUpDown, Minus, PencilLine, Plus } from "lucide-react";
import { useMemo, useState } from "react";
import { cn } from "@/lib/utils";
import type { DiffRow, DiffSegment, DiffStats, Location } from "@/lib/compare";

type Filter = "all" | "changed" | "added" | "removed";

function Segments({ segments, side }: { segments: DiffSegment[]; side: "left" | "right" }) {
  return (
    <>
      {segments.map(([op, text], index) => {
        if (op === "=") return <span key={index}>{text}</span>;
        if (side === "left" && op === "-") {
          return <del key={index} className="rounded bg-red-100 text-red-800 decoration-red-500/70 dark:bg-red-500/20 dark:text-red-200">{text}</del>;
        }
        if (side === "right" && op === "+") {
          return <ins key={index} className="rounded bg-emerald-100 text-emerald-800 no-underline dark:bg-emerald-500/20 dark:text-emerald-200">{text}</ins>;
        }
        return null;
      })}
    </>
  );
}

function Cell({ side, location, children, tone, phoneLabel, className }: {
  side: string; location?: string | null; children: React.ReactNode; tone?: "added" | "removed" | "muted"; phoneLabel?: string; className?: string;
}) {
  return (
    <div
      className={cn(
        "min-w-0 rounded-lg px-3 py-2 text-sm leading-6",
        className,
        tone === "added" && "bg-emerald-50 dark:bg-emerald-400/[0.07]",
        tone === "removed" && "bg-red-50 dark:bg-red-400/[0.07]",
        tone === "muted" && "text-slate-500 dark:text-zinc-500",
      )}
    >
      <span className="sr-only">{side}: </span>
      {phoneLabel && <span className="mr-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400 md:hidden">{phoneLabel}</span>}
      <span className="whitespace-pre-wrap break-words">{children}</span>
      {location && <span className="ml-2 whitespace-nowrap text-[11px] text-slate-400">{location}</span>}
    </div>
  );
}

const empty = <div className="hidden md:block" aria-hidden />;

function Row({ row }: { row: Exclude<DiffRow, { kind: "skip" }> }) {
  const left = "left" in row ? (row.left as Location) : null;
  const right = "right" in row ? (row.right as Location) : null;
  const badge = {
    same: null,
    changed: <span className="badge normal-case badge-warning"><PencilLine className="h-3 w-3" />Changed</span>,
    added: <span className="badge normal-case badge-success"><Plus className="h-3 w-3" />Added</span>,
    removed: <span className="badge normal-case badge-danger"><Minus className="h-3 w-3" />Removed</span>,
  }[row.kind];
  return (
    <li className="py-2" data-kind={row.kind}>
      {badge && <div className="mb-1 md:hidden">{badge}</div>}
      <div className="grid gap-1 md:grid-cols-[1fr_auto_1fr] md:gap-3">
        {left ? (
          <Cell side="First document" location={left.location} tone={row.kind === "removed" ? "removed" : row.kind === "same" ? "muted" : undefined} phoneLabel={row.kind === "changed" ? "Before" : undefined}>
            {row.kind === "changed" ? <Segments segments={row.segments} side="left" /> : row.kind === "removed" ? <del className="decoration-red-500/60">{left.text}</del> : left.text}
          </Cell>
        ) : empty}
        <div className="hidden w-20 items-start justify-center pt-2 md:flex">{badge}</div>
        {right ? (
          <Cell
            side="Second document" location={right.location} tone={row.kind === "added" ? "added" : row.kind === "same" ? "muted" : undefined}
            phoneLabel={row.kind === "changed" ? "After" : undefined}
            // An unchanged paragraph reads the same on both sides: phones show it once.
            className={row.kind === "same" ? "hidden md:block" : undefined}
          >
            {row.kind === "changed" ? <Segments segments={row.segments} side="right" /> : right.text}
          </Cell>
        ) : empty}
      </div>
    </li>
  );
}

export function DiffView({ rows, stats, names, truncated }: { rows: DiffRow[]; stats: DiffStats; names: [string, string]; truncated: boolean }) {
  const [filter, setFilter] = useState<Filter>("all");
  const visible = useMemo(
    () => (filter === "all" ? rows : rows.filter((row) => row.kind === filter)),
    [filter, rows],
  );
  const filters: { key: Filter; label: string; count: number }[] = [
    { key: "all", label: "All", count: stats.changed + stats.added + stats.removed },
    { key: "changed", label: "Changed", count: stats.changed },
    { key: "added", label: "Added", count: stats.added },
    { key: "removed", label: "Removed", count: stats.removed },
  ];

  if (!stats.changed && !stats.added && !stats.removed) {
    return <p className="muted py-6 text-center">The text of both documents is identical.</p>;
  }
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Show changes">
        {filters.map((item) => (
          <button
            key={item.key}
            onClick={() => setFilter(item.key)}
            aria-pressed={filter === item.key}
            className={cn(
              "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
              filter === item.key
                ? "border-brand-300 bg-brand-50 text-brand-700 dark:border-brand-400/30 dark:bg-brand-400/10 dark:text-brand-200"
                : "border-slate-200 text-slate-600 hover:bg-slate-50 dark:border-white/10 dark:text-zinc-400 dark:hover:bg-white/5",
            )}
          >
            {item.label} <span className="tabular-nums text-slate-400">{item.count}</span>
          </button>
        ))}
        <span className="ml-auto text-xs text-slate-500">{stats.unchanged} paragraphs unchanged</span>
      </div>
      <div className="mt-3 hidden grid-cols-[1fr_auto_1fr] gap-3 border-b border-slate-100 pb-2 text-xs font-medium text-slate-500 dark:border-white/[0.06] md:grid">
        <span className="truncate">{names[0]}</span><span className="w-20" /><span className="truncate">{names[1]}</span>
      </div>
      <ol className="divide-y divide-slate-100 dark:divide-white/[0.05]" aria-label="Changes">
        {visible.map((row, index) =>
          row.kind === "skip" ? (
            <li key={index} className="flex items-center justify-center gap-2 py-2 text-xs text-slate-400">
              <ChevronsUpDown className="h-3.5 w-3.5" />{row.count} unchanged paragraph{row.count === 1 ? "" : "s"}
            </li>
          ) : (
            <Row key={index} row={row} />
          ),
        )}
      </ol>
      {truncated && <p className="alert-warning mt-3 text-sm">These documents are very long: only the first part of the changes is shown.</p>}
    </div>
  );
}
