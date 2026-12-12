"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, History, Loader2, Plus, Table2, Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { DocumentChecklist, type PickedDocument } from "@/components/extract/document-checklist";
import { ExtractionResults } from "@/components/extract/extraction-results";
import { FIELD_TYPES, type Extraction, type ExtractionField, type ExtractionPreset, type ExtractionSummary, type FieldType } from "@/components/extract/types";
import { PageHeader } from "@/components/ui/page-header";
import { toast } from "@/components/ui/toaster";
import { api, downloadFromApi, getApiError } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const MAX_DOCUMENTS = 25;
const MAX_FIELDS = 20;
const EMPTY_FIELD: ExtractionField = { name: "", description: "", type: "text" };

export default function ExtractPage() {
  const queryClient = useQueryClient();
  const [documents, setDocuments] = useState<PickedDocument[]>([]);
  const [preset, setPreset] = useState<string | null>(null);
  const [fields, setFields] = useState<ExtractionField[]>([{ ...EMPTY_FIELD }]);
  const [name, setName] = useState("");
  const [activeId, setActiveId] = useState<number | null>(null);

  useEffect(() => {
    const saved = Number(new URLSearchParams(window.location.search).get("id"));
    if (saved > 0) setActiveId(saved);
  }, []);

  const presets = useQuery({
    queryKey: ["extractions", "presets"],
    queryFn: async () => (await api.get<ExtractionPreset[]>("/extractions/presets")).data,
    staleTime: Infinity,
  });
  const history = useQuery({
    queryKey: ["extractions", "history"],
    queryFn: async () => (await api.get<ExtractionSummary[]>("/extractions")).data,
  });
  const active = useQuery({
    queryKey: ["extractions", "detail", activeId],
    queryFn: async () => (await api.get<Extraction>(`/extractions/${activeId}`)).data,
    enabled: activeId !== null,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "running" || status === "queued" ? 2000 : false;
    },
  });

  const activeStatus = active.data?.status;
  useEffect(() => {
    if (activeStatus === "completed" || activeStatus === "failed") queryClient.invalidateQueries({ queryKey: ["extractions", "history"] });
  }, [activeStatus, queryClient]);

  const run = useMutation({
    mutationFn: async () => {
      const named = fields.filter((field) => field.name.trim());
      const body = {
        name: name.trim(),
        document_ids: documents.map((item) => item.document_id),
        preset: preset ?? undefined,
        fields: named.map((field) => ({ ...field, name: field.name.trim() })),
      };
      return (await api.post<Extraction>("/extractions", body, { timeout: 60_000 })).data;
    },
    onSuccess: (extraction) => {
      queryClient.setQueryData(["extractions", "detail", extraction.id], extraction);
      setActiveId(extraction.id);
      window.history.replaceState(null, "", `?id=${extraction.id}`);
      queryClient.invalidateQueries({ queryKey: ["extractions", "history"] });
    },
    onError: (error) => toast.error("Couldn't start the extraction", { description: getApiError(error) }),
  });

  const remove = useMutation({
    mutationFn: async (id: number) => api.delete(`/extractions/${id}`),
    onSuccess: (_, id) => {
      if (id === activeId) {
        setActiveId(null);
        window.history.replaceState(null, "", window.location.pathname);
      }
      queryClient.invalidateQueries({ queryKey: ["extractions", "history"] });
      toast.success("Extraction deleted");
    },
    onError: (error) => toast.error("Couldn't delete", { description: getApiError(error) }),
  });

  function choosePreset(item: ExtractionPreset | null) {
    setPreset(item?.key ?? null);
    setFields(item ? item.fields.map((field) => ({ ...field })) : [{ ...EMPTY_FIELD }]);
  }

  function updateField(index: number, patch: Partial<ExtractionField>) {
    setFields((current) => current.map((field, position) => (position === index ? { ...field, ...patch } : field)));
  }

  const namedFields = fields.filter((field) => field.name.trim());
  const duplicate = new Set(namedFields.map((field) => field.name.trim().toLowerCase())).size !== namedFields.length;
  const ready = documents.length > 0 && namedFields.length > 0 && !duplicate;

  return (
    <div className="page-shell">
      <PageHeader icon={Table2} eyebrow="Document AI" title="Extract data" description="Pull the same fields out of many documents into one table, with the page and quote behind every value. Export to Excel." />

      <form
        onSubmit={(event) => { event.preventDefault(); if (ready && !run.isPending) run.mutate(); }}
        className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]"
      >
        <div className="surface-card space-y-4 p-5">
          <div>
            <p className="mb-2 text-sm font-semibold">Template</p>
            <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Field template">
              {(presets.data ?? []).map((item) => (
                <button key={item.key} type="button" role="radio" aria-checked={preset === item.key} onClick={() => choosePreset(item)}
                  className={cn("secondary-button h-9", preset === item.key && "border-brand-500 bg-brand-500/10 text-brand-700 dark:text-brand-200")}>
                  {item.label}
                </button>
              ))}
              <button type="button" role="radio" aria-checked={preset === null} onClick={() => choosePreset(null)}
                className={cn("secondary-button h-9", preset === null && "border-brand-500 bg-brand-500/10 text-brand-700 dark:text-brand-200")}>
                Custom fields
              </button>
            </div>
          </div>

          <label className="block text-xs font-medium text-slate-500">
            Name (optional)
            <input value={name} onChange={(event) => setName(event.target.value)} maxLength={200} className="field mt-1 text-sm" placeholder="e.g. Vendor contracts 2024" />
          </label>

          <fieldset>
            <legend className="mb-2 text-sm font-semibold">Fields</legend>
            <ul className="space-y-2">
              {fields.map((field, index) => (
                <li key={index} className="grid gap-2 sm:grid-cols-[minmax(0,10rem)_minmax(0,1fr)_7rem_auto]">
                  <input value={field.name} onChange={(event) => { setPreset(null); updateField(index, { name: event.target.value }); }} maxLength={80} className="field h-9 text-sm" placeholder="Field name" aria-label={`Field ${index + 1} name`} />
                  <input value={field.description} onChange={(event) => { setPreset(null); updateField(index, { description: event.target.value }); }} maxLength={300} className="field h-9 text-sm" placeholder="What to look for (helps accuracy)" aria-label={`Field ${index + 1} description`} />
                  <select value={field.type} onChange={(event) => { setPreset(null); updateField(index, { type: event.target.value as FieldType }); }} className="field h-9 text-sm" aria-label={`Field ${index + 1} type`}>
                    {FIELD_TYPES.map((type) => <option key={type.key} value={type.key}>{type.label}</option>)}
                  </select>
                  <button type="button" onClick={() => { setPreset(null); setFields((current) => (current.length > 1 ? current.filter((_, position) => position !== index) : [{ ...EMPTY_FIELD }])); }} className="ghost-icon-button h-9 w-9" aria-label={`Remove field ${field.name || index + 1}`}>
                    <X className="h-4 w-4" />
                  </button>
                </li>
              ))}
            </ul>
            {duplicate && <p className="mt-2 text-xs text-red-500">Two fields have the same name.</p>}
            {fields.length < MAX_FIELDS && (
              <button type="button" onClick={() => { setPreset(null); setFields((current) => [...current, { ...EMPTY_FIELD }]); }} className="secondary-button mt-2 h-8 text-xs">
                <Plus className="h-3.5 w-3.5" />Add field
              </button>
            )}
          </fieldset>

          <div className="flex items-center justify-end gap-3">
            {!documents.length && <p className="muted text-xs">Choose at least one document.</p>}
            <button disabled={!ready || run.isPending} className="primary-button h-10 px-5">
              {run.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Table2 className="h-4 w-4" />}
              Extract from {documents.length || ""} document{documents.length === 1 ? "" : "s"}
            </button>
          </div>
        </div>

        <div className="surface-card p-5">
          <DocumentChecklist selected={documents} onChange={setDocuments} max={MAX_DOCUMENTS} disabled={run.isPending} />
        </div>
      </form>

      {active.isError && <div className="alert-error mt-6">{getApiError(active.error)}</div>}
      {activeId !== null && active.isLoading && (
        <div className="mt-6 flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" />Opening extraction…</div>
      )}
      {active.data && <ExtractionResults extraction={active.data} />}

      <section className="mt-8" aria-labelledby="extraction-history">
        <h2 id="extraction-history" className="mb-3 flex items-center gap-2 font-semibold"><History className="h-4 w-4" />History</h2>
        {history.isError && <div className="alert-error">{getApiError(history.error)}</div>}
        {history.data && history.data.length === 0 && <div className="empty-state">No extractions yet. Choose documents and fields above to create one.</div>}
        <ul className="space-y-2">
          {(history.data ?? []).map((item) => (
            <li key={item.id} className={cn("surface-card flex flex-wrap items-center gap-3 px-4 py-3", item.id === activeId && "ring-2 ring-brand-500/40")}>
              <button type="button" onClick={() => { setActiveId(item.id); window.history.replaceState(null, "", `?id=${item.id}`); window.scrollTo({ top: 0, behavior: "smooth" }); }} className="min-w-0 flex-1 text-left">
                <span className="block truncate text-sm font-medium">{item.name}</span>
                <span className="block text-xs text-slate-500">
                  {item.fields.length} fields · {item.document_ids.length} documents{item.created_at ? ` · ${formatRelativeTime(item.created_at)}` : ""}
                </span>
              </button>
              <span className={cn("badge", item.status === "failed" && "text-red-600 dark:text-red-400")}>{item.status}</span>
              <button type="button" onClick={() => downloadFromApi(`/extractions/${item.id}/export.xlsx`, `${item.name}.xlsx`).catch((error) => toast.error("Export failed", { description: getApiError(error) }))}
                disabled={item.status !== "completed"} className="ghost-icon-button" aria-label={`Export ${item.name} to Excel`} title="Export to Excel">
                <Download className="h-4 w-4" />
              </button>
              <button type="button" onClick={() => { if (window.confirm(`Delete “${item.name}”?`)) remove.mutate(item.id); }} className="ghost-icon-button hover:text-red-500" aria-label={`Delete ${item.name}`} title="Delete">
                <Trash2 className="h-4 w-4" />
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
