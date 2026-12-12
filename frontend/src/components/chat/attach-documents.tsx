"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, FileText, Loader2, Paperclip, Search, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { FileIcon } from "@/components/ui/file-icon";
import { api } from "@/lib/api";
import { cn, formatBytes, formatStatus } from "@/lib/utils";

export const MAX_ATTACHED_DOCUMENTS = 3;

export type AttachedDocument = { document_id: number; filename: string };

type DocumentOption = { id: number; filename: string; status: string; size_bytes: number; updated_at: string };

/** Documents that can be read for an answer (indexing ones are already searchable by keyword). */
const READY_STATUSES = new Set(["completed", "completed_keyword_only", "indexing"]);

const PANEL_HEIGHT = 384; // preferred height; less when the window is short
const GAP = 8;

/**
 * Paperclip button that opens a scrollable checklist of the user's documents.
 * Opens below the button when there is room, otherwise above it (the composer
 * sits at the bottom of the screen, so usually above).
 */
export function AttachDocumentsButton({
  selected,
  onChange,
  disabled,
}: {
  selected: AttachedDocument[];
  onChange: (next: AttachedDocument[]) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState("");
  const [placement, setPlacement] = useState<{ side: "top" | "bottom"; maxHeight: number }>({ side: "top", maxHeight: PANEL_HEIGHT });
  const wrapperRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const panelId = useId();

  const documents = useQuery({
    queryKey: ["documents", "chat-attach"],
    queryFn: async () => (await api.get<DocumentOption[]>("/documents/", { params: { sort: "updated_at", order: "desc", limit: 500 } })).data,
    enabled: open,
    staleTime: 15_000,
  });

  const place = useCallback(() => {
    const rect = buttonRef.current?.getBoundingClientRect();
    if (!rect) return;
    const below = window.innerHeight - rect.bottom - GAP * 2;
    const above = rect.top - GAP * 2;
    const side = below >= PANEL_HEIGHT || below >= above ? "bottom" : "top";
    setPlacement({ side, maxHeight: Math.max(200, Math.min(PANEL_HEIGHT, side === "bottom" ? below : above)) });
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, place]);

  useEffect(() => {
    if (!open) return;
    searchRef.current?.focus();
    const onPointer = (event: PointerEvent) => {
      if (!wrapperRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const chosen = new Set(selected.map((item) => item.document_id));
  const full = selected.length >= MAX_ATTACHED_DOCUMENTS;
  const term = filter.trim().toLowerCase();
  const items = (documents.data ?? []).filter((item) => !term || item.filename.toLowerCase().includes(term));

  const toggle = (item: DocumentOption) => {
    if (chosen.has(item.id)) onChange(selected.filter((entry) => entry.document_id !== item.id));
    else if (!full) onChange([...selected, { document_id: item.id, filename: item.filename }]);
  };

  return (
    <div ref={wrapperRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        disabled={disabled}
        onClick={() => setOpen((value) => !value)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label="Attach documents"
        title="Attach documents (up to 3)"
        className={cn(
          "relative flex h-8 w-8 items-center justify-center rounded-lg transition disabled:opacity-40",
          open || selected.length ? "bg-brand-500/10 text-brand-600 dark:text-brand-300" : "text-slate-500 hover:bg-slate-100 hover:text-brand-600 dark:hover:bg-white/5",
        )}
      >
        <Paperclip className="h-4 w-4" />
        {selected.length > 0 && (
          <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-brand-600 px-1 text-[10px] font-semibold text-white">{selected.length}</span>
        )}
      </button>

      {open && (
        <div
          id={panelId}
          role="dialog"
          aria-label="Attach documents"
          data-placement={placement.side}
          style={{ maxHeight: placement.maxHeight }}
          className={cn(
            "absolute left-0 z-50 flex w-[min(24rem,calc(100vw-2.5rem))] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl dark:border-white/10 dark:bg-[#12141d]",
            placement.side === "top" ? "bottom-full mb-2" : "top-full mt-2",
          )}
        >
          <div className="flex items-center justify-between gap-2 border-b border-slate-100 px-4 py-3 dark:border-white/[0.06]">
            <div>
              <p className="text-sm font-semibold">Ask about specific documents</p>
              <p className="text-xs text-slate-500">Choose 1 to {MAX_ATTACHED_DOCUMENTS} documents</p>
            </div>
            <span className={cn("rounded-full px-2 py-0.5 text-xs font-medium", full ? "bg-amber-500/15 text-amber-600 dark:text-amber-300" : "bg-slate-100 text-slate-600 dark:bg-white/5 dark:text-zinc-300")} aria-live="polite">
              {selected.length}/{MAX_ATTACHED_DOCUMENTS} selected
            </span>
          </div>
          <label className="mx-3 mt-3 flex items-center gap-2 rounded-lg bg-slate-100 px-3 dark:bg-white/5">
            <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            <input
              ref={searchRef}
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="Filter by name"
              aria-label="Filter documents"
              className="h-8 w-full bg-transparent text-xs outline-none placeholder:text-slate-400"
            />
          </label>
          {full && <p className="mx-4 mt-2 text-xs text-amber-600 dark:text-amber-300">Maximum reached. Remove one to choose another.</p>}

          <ul className="mt-2 min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-2" aria-label="Your documents">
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
              const blocked = !checked && (full || !ready);
              return (
                <li key={item.id}>
                  <label
                    className={cn(
                      "flex items-center gap-3 rounded-xl px-2 py-2 transition",
                      blocked ? "cursor-not-allowed opacity-50" : "cursor-pointer hover:bg-slate-50 dark:hover:bg-white/[0.04]",
                      checked && "bg-brand-500/[0.07]",
                    )}
                    title={!ready ? `Not available yet: ${formatStatus(item.status)}` : full && !checked ? "Up to 3 documents" : item.filename}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={blocked}
                      onChange={() => toggle(item)}
                      className="peer sr-only"
                      aria-label={item.filename}
                    />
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

          <div className="flex items-center justify-between gap-2 border-t border-slate-100 px-3 py-2 dark:border-white/[0.06]">
            <button type="button" onClick={() => onChange([])} disabled={!selected.length} className="rounded-lg px-2 py-1 text-xs text-slate-500 transition hover:text-red-500 disabled:opacity-40">
              Clear
            </button>
            <button type="button" onClick={() => setOpen(false)} className="primary-button h-8 px-3 text-xs">Done</button>
          </div>
        </div>
      )}
    </div>
  );
}

/** The attached documents above the question box, each removable. */
export function AttachedDocumentChips({
  documents,
  onRemove,
}: {
  documents: AttachedDocument[];
  onRemove?: (documentId: number) => void;
}) {
  if (!documents.length) return null;
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Attached documents">
      {documents.map((item) => (
        <li key={item.document_id} className="flex max-w-[16rem] items-center gap-1.5 rounded-lg bg-slate-100 py-1 pl-1.5 pr-1 text-xs dark:bg-white/5">
          <FileIcon filename={item.filename} size="sm" />
          <span className="truncate" title={item.filename}>{item.filename}</span>
          {onRemove && (
            <button type="button" onClick={() => onRemove(item.document_id)} className="flex h-5 w-5 shrink-0 items-center justify-center rounded text-slate-400 transition hover:bg-slate-200 hover:text-red-500 dark:hover:bg-white/10" aria-label={`Remove ${item.filename}`}>
              <X className="h-3 w-3" />
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}
