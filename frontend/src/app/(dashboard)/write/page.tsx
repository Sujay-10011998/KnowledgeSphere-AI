"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, FileDown, History, Loader2, PenLine, RefreshCw, Save, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { DocumentChecklist, type PickedDocument } from "@/components/extract/document-checklist";
import { RagAnswer } from "@/components/rag/rag-answer";
import { PageHeader } from "@/components/ui/page-header";
import { toast } from "@/components/ui/toaster";
import { EXAMPLES, LENGTHS, TONES, type Draft, type DraftLength, type DraftSummary, type DraftTone } from "@/components/write/types";
import { api, downloadFromApi, getApiError } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const MAX_DOCUMENTS = 50;
type Scope = "all" | "documents" | "knowledge_base";

export default function WritePage() {
  const queryClient = useQueryClient();
  const [title, setTitle] = useState("");
  const [instructions, setInstructions] = useState("");
  const [scope, setScope] = useState<Scope>("all");
  const [documents, setDocuments] = useState<PickedDocument[]>([]);
  const [knowledgeBaseId, setKnowledgeBaseId] = useState("");
  const [length, setLength] = useState<DraftLength>("medium");
  const [tone, setTone] = useState<DraftTone>("neutral");
  const [activeId, setActiveId] = useState<number | null>(null);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");

  useEffect(() => {
    const saved = Number(new URLSearchParams(window.location.search).get("id"));
    if (saved > 0) setActiveId(saved);
  }, []);

  const knowledgeBases = useQuery({
    queryKey: ["knowledge-bases", "write-options"],
    queryFn: async () => (await api.get<{ id: number; name: string; document_count?: number }[]>("/knowledge-bases/")).data,
    enabled: scope === "knowledge_base",
  });
  const history = useQuery({
    queryKey: ["drafts", "history"],
    queryFn: async () => (await api.get<DraftSummary[]>("/drafts")).data,
  });
  const active = useQuery({
    queryKey: ["drafts", "detail", activeId],
    queryFn: async () => (await api.get<Draft>(`/drafts/${activeId}`)).data,
    enabled: activeId !== null,
  });
  const draft = active.data;

  useEffect(() => {
    setText(draft?.content ?? "");
    setEditing(false);
  }, [draft?.id, draft?.content]);

  function open(next: Draft) {
    queryClient.setQueryData(["drafts", "detail", next.id], next);
    setActiveId(next.id);
    window.history.replaceState(null, "", `?id=${next.id}`);
    queryClient.invalidateQueries({ queryKey: ["drafts", "history"] });
  }

  const create = useMutation({
    mutationFn: async () => (await api.post<Draft>("/drafts", {
      title: title.trim(),
      instructions: instructions.trim(),
      document_ids: scope === "documents" ? documents.map((item) => item.document_id) : [],
      knowledge_base_id: scope === "knowledge_base" && knowledgeBaseId ? Number(knowledgeBaseId) : null,
      length,
      tone,
    }, { timeout: 180_000 })).data,
    onSuccess: open,
    onError: (error) => toast.error("Couldn't write the draft", { description: getApiError(error) }),
  });

  const regenerate = useMutation({
    mutationFn: async (id: number) => (await api.post<Draft>(`/drafts/${id}/regenerate`, { length, tone }, { timeout: 180_000 })).data,
    onSuccess: (next) => { open(next); toast.success("Draft rewritten"); },
    onError: (error) => toast.error("Couldn't regenerate", { description: getApiError(error) }),
  });

  const save = useMutation({
    mutationFn: async (id: number) => (await api.patch<Draft>(`/drafts/${id}`, { content: text })).data,
    onSuccess: (next) => { open(next); toast.success("Draft saved"); },
    onError: (error) => toast.error("Couldn't save", { description: getApiError(error) }),
  });

  const remove = useMutation({
    mutationFn: async (id: number) => api.delete(`/drafts/${id}`),
    onSuccess: (_, id) => {
      if (id === activeId) {
        setActiveId(null);
        window.history.replaceState(null, "", window.location.pathname);
      }
      queryClient.invalidateQueries({ queryKey: ["drafts", "history"] });
      toast.success("Draft deleted");
    },
    onError: (error) => toast.error("Couldn't delete", { description: getApiError(error) }),
  });

  async function exportAs(format: "docx" | "pdf") {
    if (!draft) return;
    if (text !== draft.content) {
      toast.warning("Save your edits first", { description: "Exports use the saved version of the draft." });
      return;
    }
    try {
      await downloadFromApi(`/drafts/${draft.id}/export.${format}`, `${draft.title}.${format}`);
    } catch (error) {
      toast.error("Export failed", { description: getApiError(error) });
    }
  }

  const busy = create.isPending || regenerate.isPending;
  const scopeReady = scope === "all" || (scope === "documents" ? documents.length > 0 : Boolean(knowledgeBaseId));
  const ready = instructions.trim().length >= 3 && scopeReady && !busy;
  const dirty = Boolean(draft) && text !== draft?.content;

  return (
    <div className="page-shell">
      <PageHeader icon={PenLine} eyebrow="Document AI" title="Write from your documents" description="Draft a memo, summary or brief grounded in your documents, with a citation for every statement. Edit it, then export to Word or PDF." />

      <form onSubmit={(event) => { event.preventDefault(); if (ready) create.mutate(); }} className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="surface-card space-y-4 p-5">
          <label className="block text-xs font-medium text-slate-500">
            What should I write?
            <textarea value={instructions} onChange={(event) => setInstructions(event.target.value)} maxLength={4000} rows={4} className="field mt-1 resize-y py-2 text-sm" placeholder="e.g. Draft a policy summary memo for managers, highlighting what changed" />
          </label>
          <div className="flex flex-wrap gap-1.5" aria-label="Examples">
            {EXAMPLES.map((example) => (
              <button key={example} type="button" onClick={() => setInstructions(example)} className="badge hover:text-brand-600 dark:hover:text-brand-300">{example}</button>
            ))}
          </div>
          <label className="block text-xs font-medium text-slate-500">
            Title (optional)
            <input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={300} className="field mt-1 text-sm" placeholder="Derived from the instructions when empty" />
          </label>
          <div className="flex flex-wrap items-end gap-4">
            <div>
              <p className="mb-1 text-xs font-medium text-slate-500" id="length-label">Length</p>
              <div className="flex rounded-xl border border-slate-200 p-0.5 dark:border-white/10" role="radiogroup" aria-labelledby="length-label">
                {LENGTHS.map((item) => (
                  <button key={item.key} type="button" role="radio" aria-checked={length === item.key} title={item.hint} onClick={() => setLength(item.key)}
                    className={cn("rounded-lg px-3 py-1.5 text-xs font-medium transition-colors", length === item.key ? "bg-brand-500 text-white" : "text-slate-600 hover:bg-slate-50 dark:text-zinc-400 dark:hover:bg-white/5")}>
                    {item.label}
                  </button>
                ))}
              </div>
            </div>
            <label className="text-xs font-medium text-slate-500">
              Tone
              <select value={tone} onChange={(event) => setTone(event.target.value as DraftTone)} className="field mt-1 h-9 text-sm capitalize">
                {TONES.map((item) => <option key={item} value={item}>{item[0].toUpperCase() + item.slice(1)}</option>)}
              </select>
            </label>
            <button disabled={!ready} className="primary-button ml-auto h-10 px-5">
              {create.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <PenLine className="h-4 w-4" />}
              {create.isPending ? "Writing…" : "Write draft"}
            </button>
          </div>
        </div>

        <div className="surface-card space-y-3 p-5">
          <div>
            <p className="mb-2 text-sm font-semibold" id="scope-label">Sources</p>
            <div className="grid grid-cols-3 rounded-xl border border-slate-200 p-0.5 dark:border-white/10" role="radiogroup" aria-labelledby="scope-label">
              {([["all", "All documents"], ["documents", "Choose"], ["knowledge_base", "Knowledge base"]] as [Scope, string][]).map(([key, label]) => (
                <button key={key} type="button" role="radio" aria-checked={scope === key} onClick={() => setScope(key)}
                  className={cn("rounded-lg px-2 py-1.5 text-xs font-medium transition-colors", scope === key ? "bg-brand-500 text-white" : "text-slate-600 hover:bg-slate-50 dark:text-zinc-400 dark:hover:bg-white/5")}>
                  {label}
                </button>
              ))}
            </div>
          </div>
          {scope === "all" && <p className="muted text-xs">The most relevant passages from every document you can read.</p>}
          {scope === "documents" && <DocumentChecklist selected={documents} onChange={setDocuments} max={MAX_DOCUMENTS} disabled={busy} label="Documents" />}
          {scope === "knowledge_base" && (
            <label className="block text-xs font-medium text-slate-500">
              Knowledge base
              <select value={knowledgeBaseId} onChange={(event) => setKnowledgeBaseId(event.target.value)} className="field mt-1 text-sm" disabled={knowledgeBases.isLoading}>
                <option value="">{knowledgeBases.isLoading ? "Loading…" : "Choose a knowledge base"}</option>
                {(knowledgeBases.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}{item.document_count !== undefined ? ` (${item.document_count})` : ""}</option>)}
              </select>
              {knowledgeBases.isError && <span className="mt-1 block text-red-500">{getApiError(knowledgeBases.error)}</span>}
            </label>
          )}
        </div>
      </form>

      {busy && <div className="mt-6 space-y-3" aria-label="Writing"><div className="skeleton h-8 w-1/2" /><div className="skeleton h-48" /></div>}
      {active.isError && <div className="alert-error mt-6">{getApiError(active.error)}</div>}

      {draft && !busy && (
        <section className="surface-card mt-6 p-5" aria-labelledby="draft-title">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div className="min-w-0">
              <h2 id="draft-title" className="truncate font-semibold">{draft.title}</h2>
              <p className="muted truncate text-xs" title={draft.instructions}>{draft.instructions}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" onClick={() => setEditing((value) => !value)} className="secondary-button h-9" aria-pressed={editing}>
                {editing ? <Eye className="h-4 w-4" /> : <PenLine className="h-4 w-4" />}{editing ? "Preview" : "Edit"}
              </button>
              {dirty && (
                <button type="button" onClick={() => save.mutate(draft.id)} disabled={save.isPending} className="primary-button h-9">
                  {save.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}Save
                </button>
              )}
              <button type="button" onClick={() => { if (!dirty || window.confirm("Regenerating replaces your edits. Continue?")) regenerate.mutate(draft.id); }} className="secondary-button h-9" title={`Write again (${length}, ${tone})`}>
                <RefreshCw className="h-4 w-4" />Regenerate
              </button>
              <button type="button" onClick={() => exportAs("docx")} className="secondary-button h-9"><FileDown className="h-4 w-4" />Word</button>
              <button type="button" onClick={() => exportAs("pdf")} className="secondary-button h-9"><FileDown className="h-4 w-4" />PDF</button>
            </div>
          </div>
          {editing ? (
            <label className="block">
              <span className="sr-only">Draft content (Markdown)</span>
              <textarea value={text} onChange={(event) => setText(event.target.value)} rows={22} className="field resize-y py-3 font-mono text-[13px] leading-6" spellCheck />
              <span className="mt-1 block text-xs text-slate-500">Markdown. Keep the [n] citations to link statements to their sources.</span>
            </label>
          ) : (
            <RagAnswer messageKey={`draft-${draft.id}`} content={text} sources={draft.sources} />
          )}
        </section>
      )}

      <section className="mt-8" aria-labelledby="draft-history">
        <h2 id="draft-history" className="mb-3 flex items-center gap-2 font-semibold"><History className="h-4 w-4" />History</h2>
        {history.isError && <div className="alert-error">{getApiError(history.error)}</div>}
        {history.data && history.data.length === 0 && <div className="empty-state">No drafts yet. Describe what to write above.</div>}
        <ul className="space-y-2">
          {(history.data ?? []).map((item) => (
            <li key={item.id} className={cn("surface-card flex items-center gap-3 px-4 py-3", item.id === activeId && "ring-2 ring-brand-500/40")}>
              <button type="button" onClick={() => { setActiveId(item.id); window.history.replaceState(null, "", `?id=${item.id}`); window.scrollTo({ top: 0, behavior: "smooth" }); }} className="min-w-0 flex-1 text-left">
                <span className="block truncate text-sm font-medium">{item.title}</span>
                <span className="block truncate text-xs text-slate-500">
                  {item.created_at ? `${formatRelativeTime(item.created_at)} · ` : ""}{item.preview}
                </span>
              </button>
              <button type="button" onClick={() => { if (window.confirm(`Delete “${item.title}”?`)) remove.mutate(item.id); }} className="ghost-icon-button hover:text-red-500" aria-label={`Delete ${item.title}`} title="Delete">
                <Trash2 className="h-4 w-4" />
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
