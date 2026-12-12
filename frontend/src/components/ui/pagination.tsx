"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { pageWindow } from "@/lib/format";
import { cn } from "@/lib/utils";

export function Pagination({
  page,
  pageCount,
  onChange,
  total,
  pageSize,
  noun = "item",
}: {
  page: number;
  pageCount: number;
  onChange: (page: number) => void;
  total?: number;
  pageSize?: number;
  noun?: string;
}) {
  if (pageCount <= 1 && total === undefined) return null;
  const first = total !== undefined && pageSize ? (page - 1) * pageSize + 1 : undefined;
  const last = total !== undefined && pageSize ? Math.min(page * pageSize, total) : undefined;
  return (
    <nav className="mt-4 flex flex-wrap items-center justify-between gap-3" aria-label="Pagination">
      <p className="text-xs text-slate-600 dark:text-zinc-400">
        {total !== undefined && first !== undefined && total > 0
          ? `${first}–${last} of ${total} ${noun}${total === 1 ? "" : "s"}`
          : total === 0 ? `No ${noun}s` : `Page ${page} of ${pageCount}`}
      </p>
      {pageCount > 1 && (
        <div className="flex items-center gap-1">
          <button onClick={() => onChange(page - 1)} disabled={page <= 1} className="ghost-icon-button h-9 w-9 disabled:opacity-40" aria-label="Previous page">
            <ChevronLeft className="h-4 w-4" />
          </button>
          {pageWindow(page, pageCount).map((value, index) =>
            value === null ? (
              <span key={`gap-${index}`} aria-hidden="true" className="px-1 text-sm text-slate-500">…</span>
            ) : (
              <button
                key={value}
                onClick={() => onChange(value)}
                aria-current={value === page ? "page" : undefined}
                className={cn(
                  "h-9 min-w-9 rounded-lg px-2 text-sm font-medium transition",
                  value === page
                    ? "bg-gradient-to-br from-brand-500 to-violet-500 text-white shadow-glow"
                    : "text-slate-600 hover:bg-slate-100 dark:text-zinc-400 dark:hover:bg-white/[0.06]",
                )}
              >
                {value}
              </button>
            ),
          )}
          <button onClick={() => onChange(page + 1)} disabled={page >= pageCount} className="ghost-icon-button h-9 w-9 disabled:opacity-40" aria-label="Next page">
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>
      )}
    </nav>
  );
}
