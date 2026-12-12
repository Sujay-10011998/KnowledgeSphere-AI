"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, FileText, Loader2, Search } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { FileIcon } from "@/components/ui/file-icon";
import { api } from "@/lib/api";
import { cn, formatBytes, formatStatus } from "@/lib/utils";

export type PickedDocument = { document_id: number; filename: string };

type DocumentOption = { id: number; filename: string; status: string; size_bytes: number };

/** Documents whose text can be read (indexing ones are already readable). */
const READY_STATUSES = new Set(["completed", "completed_keyword_only", "indexing"]);

/** An inline, filterable checklist of the user's documents (adapted from the chat attach picker). */
export function DocumentChecklist({
  selected,
  onChange,
  max,
  disabled,
  label = "Documents",
}: {
  selected: PickedDocument[];
  onChange: (next: PickedDocument[]) => void;
  max: number;
  disabled?: boolean;
  label?: string;
}) {
  const [filter, setFilter] = useState("");
  const documents = useQuery({
    queryKey: ["documents", "checklist"],
    queryFn: async () => (await api.get<DocumentOption[]>("/documents/", { params: { sort: "updated_at", order: "desc", limit: 500 } })).data,
    staleTime: 15_000,
  });

  const chosen = new Set(selected.map((item) => item.document_id));
  const full = selected.length >= max;
  const term = filter.trim().toLowerCase();
  const items = (documents.data ?? []).filter((item) => item.status !== "failed" && (!term || item.filename.toLowerCase().includes(term)));

  const toggle = (item: DocumentOption) => {
    if (chosen.has(item.id)) onChange(selected.filter((entry) => entry.document_id !== item.id));
    else if (!full) onChange([...selected, { document_id: item.id, filename: item.filename }]);
  };

  return (
    <div className="flex min-h-0 flex-col">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="text-sm font-semibold">{label}</p>
        <span className={cn("rounded-full px-2 py-0.5 text-xs font-medium", full ? "bg-amber-500/15 text-amber-600 dark:text-amber-300" : "bg-slate-100 text-slate-600 dark:bg-white/5 dark:text-zinc-300")} aria-live="polite">
          {selected.length}/{max} selected
        </span>
      </div>
      <label className="flex items-center gap-2 rounded-lg bg-slate-100 px-3 dark:bg-white/5">
        <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden />
        <input
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
          placeholder="Filter by name"
          aria-label="Filter documents"
          className="h-8 w-full bg-transparent text-xs outline-none placeholder:text-slate-400"
        />
      </label>
      <ul className="mt-2 max-h-72 min-h-0 overflow-y-auto overscroll-contain" aria-label="Your documents">
        {documents.isLoading && (
          <li className="flex items-center gap-2 px-2 py-6 text-xs text-slate-500"><Loader2 className="h-4 w-4 animate-spin" />Loading your documents…</li>
        )}
        {documents.isError && <li className="px-2 py-6 text-xs text-red-500">Couldn&apos;t load your documents.</li>}
        {documents.data && documents.data.length === 0 && (
          <li className="px-2 py-6 text-center text-xs text-slate-500">
            <FileText className="mx-auto mb-2 h-5 w-5 text-slate-400" />
            No documents yet. <Link href="/upload" className="font-medium text-brand-600 hover:underline dark:text-brand-300">Upload one</Link>
          </li>
        )}
        {documents.data && documents.data.length > 0 && items.length === 0 && (
          <li className="px-2 py-6 text-center text-xs text-slate-500">No document matches “{filter.trim()}”.</li>
        )}
        {items.map((item) => {
          const checked = chosen.has(item.id);
          const ready = READY_STATUSES.has(item.status);
          const blocked = disabled || (!checked && (full || !ready));
          return (
            <li key={item.id}>
              <label
                className={cn(
                  "flex items-center gap-3 rounded-xl px-2 py-1.5 transition",
                  blocked ? "cursor-not-allowed opacity-50" : "cursor-pointer hover:bg-slate-50 dark:hover:bg-white/[0.04]",
                  checked && "bg-brand-500/[0.07]",
                )}
                title={!ready ? `Not available yet: ${formatStatus(item.status)}` : full && !checked ? `Up to ${max} documents` : item.filename}
              >
                <input type="checkbox" checked={checked} disabled={blocked} onChange={() => toggle(item)} className="peer sr-only" aria-label={item.filename} />
                <span
                  aria-hidden
                  className={cn(
                    "flex h-4 w-4 shrink-0 items-center justify-center rounded border transition peer-focus-visible:ring-2 peer-focus-visible:ring-brand-400",
                    checked ? "border-brand-600 bg-brand-600 text-white" : "border-slate-300 dark:border-white/20",
                  )}
                >
                  {checked && <Check className="h-3 w-3" />}
                </span>
                <FileIcon filename={item.filename} size="sm" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm">{item.filename}</span>
                  <span className="block text-[11px] text-slate-500">
                    {formatBytes(item.size_bytes)}{!ready && ` · ${formatStatus(item.status)}`}
                  </span>
                </span>
              </label>
            </li>
          );
        })}
      </ul>
      {selected.length > 0 && (
        <button type="button" onClick={() => onChange([])} disabled={disabled} className="mt-2 self-start rounded-lg px-1 text-xs text-slate-500 transition hover:text-red-500 disabled:opacity-40">
          Clear selection
        </button>
      )}
    </div>
  );
}
