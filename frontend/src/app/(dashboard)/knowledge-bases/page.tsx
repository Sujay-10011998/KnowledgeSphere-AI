"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { ArrowRight, BookOpen, FileText, MessageCircleQuestion, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, getApiError, type DocumentItem } from "@/lib/api";
import { FileIcon } from "@/components/ui/file-icon";
import { PageHeader } from "@/components/ui/page-header";

type KnowledgeBase = {
  id: number;
  name: string;
  slug: string;
  description: string;
  workspace_id: number | null;
  document_count: number;
  documents?: DocumentItem[];
};

export default function KnowledgeBasesPage() {
  const queryClient = useQueryClient();
  const [dialog, setDialog] = useState<"create" | "manage" | null>(null);
  const [active, setActive] = useState<KnowledgeBase | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [selectedDocument, setSelectedDocument] = useState("");
  const [error, setError] = useState("");

  const bases = useQuery({
    queryKey: ["knowledge-bases"],
    queryFn: async () => (await api.get<KnowledgeBase[]>("/knowledge-bases/")).data,
  });
  const documents = useQuery({
    queryKey: ["documents"],
    queryFn: async () => (await api.get<DocumentItem[]>("/documents/")).data,
  });

  const create = useMutation({
    mutationFn: () => api.post<KnowledgeBase>("/knowledge-bases/", { name, description }),
    onSuccess: () => {
      setName("");
      setDescription("");
      setDialog(null);
      setError("");
      queryClient.invalidateQueries({ queryKey: ["knowledge-bases"] });
    },
    onError: (caught) => setError(getApiError(caught)),
  });
  const getDetails = useMutation({
    mutationFn: async (id: number) => (await api.get<KnowledgeBase>(`/knowledge-bases/${id}`)).data,
    onSuccess: (data) => { setActive(data); setDialog("manage"); },
    onError: (caught) => setError(getApiError(caught)),
  });
  const addDocument = useMutation({
    mutationFn: (documentId: string) => api.post(`/knowledge-bases/${active?.id}/documents/${documentId}`),
    onSuccess: async () => {
      if (active) {
        const detail = await api.get<KnowledgeBase>(`/knowledge-bases/${active.id}`);
        setActive(detail.data);
      }
      setSelectedDocument("");
      queryClient.invalidateQueries({ queryKey: ["knowledge-bases"] });
    },
    onError: (caught) => setError(getApiError(caught)),
  });
  const removeDocument = useMutation({
    mutationFn: (documentId: number) => api.delete(`/knowledge-bases/${active?.id}/documents/${documentId}`),
    onSuccess: async () => {
      if (active) setActive((await api.get<KnowledgeBase>(`/knowledge-bases/${active.id}`)).data);
      queryClient.invalidateQueries({ queryKey: ["knowledge-bases"] });
    },
    onError: (caught) => setError(getApiError(caught)),
  });
  const removeBase = useMutation({
    mutationFn: (id: number) => api.delete(`/knowledge-bases/${id}`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["knowledge-bases"] }),
    onError: (caught) => setError(getApiError(caught)),
  });

  return (
    <div className="page-shell">
      <PageHeader
        icon={BookOpen}
        eyebrow="Collections"
        title="Knowledge bases"
        description="Group documents into focused collections for search and AI chat."
        actions={<div className="flex flex-wrap gap-2"><Link href="/knowledge-bases/faq" className="secondary-button"><MessageCircleQuestion className="h-4 w-4" />Approved answers (FAQ)</Link><button onClick={() => { setError(""); setDialog("create"); }} className="primary-button"><Plus className="h-4 w-4" />Create knowledge base</button></div>}
      />
      {bases.isError && <div role="alert" className="alert-error mb-4">{getApiError(bases.error)}</div>}
      {error && <div role="alert" className="alert-error mb-4">{error}</div>}
      {bases.isLoading ? <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-48 rounded-2xl" />)}</div> : (
        <div className="stagger grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {(bases.data || []).map((base) => (
            <article key={base.id} className="surface-card card-hover group relative overflow-hidden p-5">
              <div className="pointer-events-none absolute -right-12 -top-12 h-32 w-32 rounded-full bg-gradient-to-br from-brand-500 to-cyan-400 opacity-10 blur-2xl transition-opacity duration-500 group-hover:opacity-30" />
              <div className="relative flex items-start justify-between">
                <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-500 to-teal-500 text-white shadow-md transition-transform duration-300 group-hover:rotate-6 group-hover:scale-110"><BookOpen className="h-5 w-5" /></div>
                <button onClick={() => { if (confirm(`Delete knowledge base “${base.name}”?`)) removeBase.mutate(base.id); }} className="ghost-icon-button hover:!bg-red-500/10 hover:!text-red-500" aria-label={`Delete ${base.name}`}><Trash2 className="h-4 w-4" /></button>
              </div>
              <h2 className="relative mt-4 font-semibold">{base.name}</h2>
              <p className="relative mt-1 line-clamp-2 min-h-10 text-sm text-slate-500 dark:text-zinc-400">{base.description || "No description"}</p>
              <div className="relative mt-5 flex items-center justify-between border-t border-slate-100 pt-4 dark:border-white/[0.06]">
                <span className="badge badge-neutral"><FileText className="h-3.5 w-3.5" />{base.document_count} document{base.document_count === 1 ? "" : "s"}</span>
                <button onClick={() => { setError(""); getDetails.mutate(base.id); }} className="group/manage inline-flex items-center gap-1 text-sm font-medium text-brand-600 dark:text-brand-300">Manage<ArrowRight className="h-3.5 w-3.5 transition-transform group-hover/manage:translate-x-0.5" /></button>
              </div>
            </article>
          ))}
          {(bases.data || []).length === 0 && (
            <div className="surface-card empty-state col-span-full">
              <div className="empty-state-icon"><BookOpen className="h-6 w-6" /></div>
              <p className="font-medium">No knowledge bases yet</p>
              <p className="muted mt-1">Create a collection, then add documents to it.</p>
              <button onClick={() => { setError(""); setDialog("create"); }} className="primary-button mt-5"><Plus className="h-4 w-4" />Create knowledge base</button>
            </div>
          )}
        </div>
      )}

      {dialog && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" onClick={() => setDialog(null)}>
          <div className="surface-card modal-panel w-full max-w-lg p-6" onClick={(event) => event.stopPropagation()}>
            {dialog === "create" ? (
              <form onSubmit={(event) => { event.preventDefault(); create.mutate(); }}>
                <h2 className="text-lg font-semibold">Create knowledge base</h2>
                <label className="mt-5 block text-sm font-medium">Name<input className="field mt-2" value={name} onChange={(event) => setName(event.target.value)} minLength={2} maxLength={200} required /></label>
                <label className="mt-4 block text-sm font-medium">Description<textarea className="field mt-2 h-24 py-2" value={description} onChange={(event) => setDescription(event.target.value)} maxLength={5000} /></label>
                <div className="mt-6 flex justify-end gap-2"><button type="button" className="secondary-button" onClick={() => setDialog(null)}>Cancel</button><button disabled={create.isPending} className="primary-button">{create.isPending ? "Creating..." : "Create"}</button></div>
              </form>
            ) : (
              <div>
                <h2 className="text-lg font-semibold">{active?.name}</h2>
                <p className="muted mt-1">Documents in this knowledge base</p>
                <div className="mt-4 flex gap-2">
                  <select className="field min-w-0 flex-1" value={selectedDocument} onChange={(event) => setSelectedDocument(event.target.value)}>
                    <option value="">Select a document to add</option>
                    {(documents.data || []).filter((doc) => !(active?.documents || []).some((added) => added.id === doc.id)).map((doc) => <option key={doc.id} value={doc.id}>{doc.filename}</option>)}
                  </select>
                  <button disabled={!selectedDocument || addDocument.isPending} onClick={() => addDocument.mutate(selectedDocument)} className="primary-button">Add</button>
                </div>
                <div className="mt-4 max-h-64 divide-y divide-slate-100 overflow-y-auto dark:divide-white/[0.05]">
                  {(active?.documents || []).map((doc) => <div key={doc.id} className="flex animate-fade-in items-center gap-3 py-2.5"><FileIcon filename={doc.filename} size="sm" /><span className="min-w-0 flex-1 truncate text-sm">{doc.filename}</span><button onClick={() => removeDocument.mutate(doc.id)} className="rounded-lg px-2 py-1 text-xs font-medium text-red-500 transition hover:bg-red-500/10">Remove</button></div>)}
                  {(active?.documents || []).length === 0 && <p className="py-6 text-center text-sm text-slate-500">No documents added yet.</p>}
                </div>
                <div className="mt-5 flex justify-end"><button className="secondary-button" onClick={() => setDialog(null)}>Done</button></div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
