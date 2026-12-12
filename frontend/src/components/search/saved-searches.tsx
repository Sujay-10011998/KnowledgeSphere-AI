"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, BellOff, Bookmark, BookmarkPlus, ChevronDown, Loader2, Play, Trash2 } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { api, getApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Dialog } from "@/components/ui/dialog";
import { toast } from "@/components/ui/toaster";

export type SavedSearchState = { query: string; filters: Record<string, unknown> };

type SavedSearch = {
  id: number;
  name: string;
  query: string;
  filters: Record<string, unknown>;
  alert: boolean;
  last_alerted_at: string | null;
  created_at: string;
};

const KEY = ["saved-searches"];

function hasFilters(filters: Record<string, unknown>) {
  return Object.values(filters).some((value) => (Array.isArray(value) ? value.length > 0 : value !== null && value !== undefined && value !== ""));
}

function describe(search: SavedSearchState) {
  const parts: string[] = [];
  if (search.query.trim()) parts.push(`“${search.query.trim()}”`);
  const filters = search.filters;
  for (const [key, label] of [["file_types", "types"], ["categories", "categories"], ["tags", "tags"]] as const) {
    const value = filters[key];
    if (Array.isArray(value) && value.length) parts.push(`${label}: ${value.join(", ")}`);
  }
  if (filters.knowledge_base_id) parts.push("in a knowledge base");
  if (filters.workspace_id) parts.push("in a workspace");
  if (filters.uploaded_after || filters.uploaded_before) parts.push("date range");
  return parts.join(" · ") || "All documents";
}

/** Save the current search (optionally with new-document alerts) and re-run saved ones. */
export function SavedSearchesBar({ current, onApply }: { current: SavedSearchState | null; onApply: (saved: SavedSearchState) => void }) {
  const queryClient = useQueryClient();
  const [saveOpen, setSaveOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [name, setName] = useState("");
  const [alert, setAlert] = useState(false);
  const nameId = useId();
  const menuId = useId();
  const menuRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const saved = useQuery({
    queryKey: KEY,
    queryFn: async () => (await api.get<SavedSearch[]>("/saved-searches/")).data,
  });
  const items = saved.data ?? [];
  const canSave = Boolean(current && (current.query.trim() || hasFilters(current.filters)));

  const create = useMutation({
    mutationFn: async () => (await api.post<SavedSearch>("/saved-searches/", {
      name: name.trim(), query: current?.query ?? "", filters: current?.filters ?? {}, alert,
    })).data,
    onSuccess: (item) => {
      queryClient.setQueryData<SavedSearch[]>(KEY, (list) => [...(list ?? []), item].sort((a, b) => a.name.localeCompare(b.name)));
      setSaveOpen(false);
      toast.success(`Saved “${item.name}”`, { description: item.alert ? "You'll be notified when a new document matches." : undefined });
    },
    onError: (error) => toast.error("Couldn't save the search", { description: getApiError(error) }),
  });
  const toggleAlert = useMutation({
    mutationFn: async (item: SavedSearch) => (await api.patch<SavedSearch>(`/saved-searches/${item.id}`, { alert: !item.alert })).data,
    onSuccess: (item) => {
      queryClient.setQueryData<SavedSearch[]>(KEY, (list) => list?.map((entry) => (entry.id === item.id ? item : entry)));
      toast.info(item.alert ? `Alerts on for “${item.name}”` : `Alerts off for “${item.name}”`);
    },
    onError: (error) => toast.error("Couldn't change the alert", { description: getApiError(error) }),
  });
  const remove = useMutation({
    mutationFn: async (item: SavedSearch) => api.delete(`/saved-searches/${item.id}`),
    onSuccess: (_data, item) => {
      queryClient.setQueryData<SavedSearch[]>(KEY, (list) => list?.filter((entry) => entry.id !== item.id));
      toast.success(`Deleted “${item.name}”`);
    },
    onError: (error) => toast.error("Couldn't delete the saved search", { description: getApiError(error) }),
  });

  // Close the menu on outside click or Escape (focus back on the trigger).
  useEffect(() => {
    if (!menuOpen) return;
    const onPointer = (event: MouseEvent) => {
      if (!menuRef.current?.contains(event.target as Node) && !triggerRef.current?.contains(event.target as Node)) setMenuOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        setMenuOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [menuOpen]);

  function openSave() {
    setName(current?.query.trim().slice(0, 80) || "");
    setAlert(false);
    setSaveOpen(true);
  }

  return (
    <div className="relative flex flex-wrap items-center gap-2">
      <button
        ref={triggerRef}
        type="button"
        className="secondary-button h-9 px-3"
        aria-expanded={menuOpen}
        aria-controls={menuOpen ? menuId : undefined}
        onClick={() => setMenuOpen((value) => !value)}
      >
        <Bookmark className="h-4 w-4" aria-hidden="true" />
        Saved searches{items.length ? <span className="badge badge-neutral ml-0.5 px-1.5 py-0">{items.length}</span> : null}
        <ChevronDown className={cn("h-4 w-4 transition-transform", menuOpen && "rotate-180")} aria-hidden="true" />
      </button>
      <button type="button" className="secondary-button h-9 px-3" onClick={openSave} disabled={!canSave} title={canSave ? "Save this search" : "Enter a query or pick a filter first"}>
        <BookmarkPlus className="h-4 w-4" aria-hidden="true" />Save search
      </button>

      {menuOpen && (
        <div
          id={menuId}
          ref={menuRef}
          role="region"
          aria-label="Saved searches"
          className="surface-card absolute left-0 top-full z-30 mt-2 w-[min(26rem,calc(100vw-2rem))] !bg-white/95 p-2 shadow-xl dark:!bg-[#12141f]/95"
        >
          {saved.isLoading ? (
            <div className="space-y-2 p-2"><div className="skeleton h-10" /><div className="skeleton h-10" /></div>
          ) : saved.isError ? (
            <p className="alert-error" role="alert">{getApiError(saved.error)}</p>
          ) : items.length === 0 ? (
            <p className="px-3 py-6 text-center text-sm text-slate-600 dark:text-zinc-400">No saved searches yet. Run a search, then choose “Save search”.</p>
          ) : (
            <ul className="max-h-80 space-y-1 overflow-y-auto">
              {items.map((item) => (
                <li key={item.id} className="flex items-center gap-1 rounded-xl px-1 py-1 hover:bg-slate-50 dark:hover:bg-white/[0.04]">
                  <button
                    type="button"
                    className="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2 py-1.5 text-left"
                    onClick={() => {
                      setMenuOpen(false);
                      onApply({ query: item.query, filters: item.filters ?? {} });
                    }}
                    aria-label={`Run saved search ${item.name}`}
                  >
                    <Play className="h-3.5 w-3.5 shrink-0 text-brand-600 dark:text-brand-300" aria-hidden="true" />
                    <span className="min-w-0">
                      <span className="block truncate text-sm font-medium">{item.name}</span>
                      <span className="block truncate text-xs text-slate-600 dark:text-zinc-400">{describe(item)}</span>
                    </span>
                  </button>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={item.alert}
                    aria-label={`New-document alerts for ${item.name}`}
                    title={item.alert ? "Alerts on: you're notified when a new document matches" : "Alerts off"}
                    className={cn("ghost-icon-button", item.alert && "!text-brand-600 dark:!text-brand-300")}
                    disabled={toggleAlert.isPending}
                    onClick={() => toggleAlert.mutate(item)}
                  >
                    {item.alert ? <Bell className="h-4 w-4" aria-hidden="true" /> : <BellOff className="h-4 w-4" aria-hidden="true" />}
                  </button>
                  <button
                    type="button"
                    className="ghost-icon-button hover:!text-red-600"
                    aria-label={`Delete saved search ${item.name}`}
                    disabled={remove.isPending}
                    onClick={() => {
                      if (window.confirm(`Delete the saved search “${item.name}”?`)) remove.mutate(item);
                    }}
                  >
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <Dialog
        open={saveOpen}
        onClose={() => setSaveOpen(false)}
        title="Save this search"
        description={current ? describe(current) : undefined}
        size="sm"
        footer={
          <>
            <button type="button" className="secondary-button" onClick={() => setSaveOpen(false)}>Cancel</button>
            <button type="submit" form={`${nameId}-form`} className="primary-button" disabled={!name.trim() || create.isPending}>
              {create.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}Save
            </button>
          </>
        }
      >
        <form
          id={`${nameId}-form`}
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            if (name.trim()) create.mutate();
          }}
        >
          <div>
            <label htmlFor={nameId} className="mb-1.5 block text-sm font-medium">Name</label>
            <input id={nameId} value={name} onChange={(event) => setName(event.target.value)} maxLength={200} className="field" data-autofocus required />
          </div>
          <label className="flex items-start gap-3 text-sm">
            <input type="checkbox" className="mt-1" checked={alert} onChange={(event) => setAlert(event.target.checked)} />
            <span>
              <span className="block font-medium">Alert me about new documents</span>
              <span className="block text-slate-600 dark:text-zinc-400">Get a notification when a newly uploaded document matches this search.</span>
            </span>
          </label>
        </form>
      </Dialog>
    </div>
  );
}
