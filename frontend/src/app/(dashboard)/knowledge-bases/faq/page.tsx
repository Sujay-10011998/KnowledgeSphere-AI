"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, BookOpenCheck, FileText, Loader2, Pencil, Pin, Search, Trash2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useState } from "react";
import { api, getApiError } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { PageHeader } from "@/components/ui/page-header";
import { Dialog } from "@/components/ui/dialog";
import { toast } from "@/components/ui/toaster";

type FaqSource = { index: number | null; document_id: number | null; filename: string; page_number: number | null };
type FaqEntry = {
  id: number;
  question: string;
  answer: string;
  sources: FaqSource[];
  knowledge_base_id: number | null;
  knowledge_base_name: string | null;
  message_id: number | null;
  is_active: boolean;
  use_count: number;
  has_embedding: boolean;
  created_by: { id: number; name: string };
  created_at: string;
  can_manage: boolean;
};

function EditEntry({ entry, onClose }: { entry: FaqEntry; onClose: () => void }) {
  const queryClient = useQueryClient();
  const ids = useId();
  const [question, setQuestion] = useState(entry.question);
  const [answer, setAnswer] = useState(entry.answer);
  const [active, setActive] = useState(entry.is_active);
  const save = useMutation({
    mutationFn: async () => (await api.patch<FaqEntry>(`/faq/${entry.id}`, { question: question.trim(), answer: answer.trim(), is_active: active })).data,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["faq"] });
      toast.success("FAQ entry saved");
      onClose();
    },
    onError: (error) => toast.error("Couldn't save the entry", { description: getApiError(error) }),
  });
  return (
    <Dialog
      open
      onClose={onClose}
      size="lg"
      title="Edit approved answer"
      footer={
        <>
          <button type="button" className="secondary-button" onClick={onClose}>Cancel</button>
          <button type="submit" form={`${ids}-form`} className="primary-button" disabled={save.isPending || !question.trim() || !answer.trim()}>
            {save.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}Save
          </button>
        </>
      }
    >
      <form
        id={`${ids}-form`}
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <div>
          <label htmlFor={`${ids}-q`} className="mb-1.5 block text-sm font-medium">Question</label>
          <input id={`${ids}-q`} value={question} onChange={(event) => setQuestion(event.target.value)} className="field" required maxLength={2000} data-autofocus />
        </div>
        <div>
          <label htmlFor={`${ids}-a`} className="mb-1.5 block text-sm font-medium">Answer</label>
          <textarea id={`${ids}-a`} value={answer} onChange={(event) => setAnswer(event.target.value)} rows={8} className="field h-auto resize-y py-2" required maxLength={20000} />
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={active} onChange={(event) => setActive(event.target.checked)} />
          Active: serve this answer to matching questions
        </label>
      </form>
    </Dialog>
  );
}

export default function FaqPage() {
  const queryClient = useQueryClient();
  const [knowledgeBaseId, setKnowledgeBaseId] = useState("");
  const [search, setSearch] = useState("");
  const [term, setTerm] = useState("");
  const [editing, setEditing] = useState<FaqEntry | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setTerm(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  const knowledgeBases = useQuery({
    queryKey: ["knowledge-bases"],
    queryFn: async () => (await api.get<{ id: number; name: string }[]>("/knowledge-bases/")).data,
  });
  const entries = useQuery({
    queryKey: ["faq", knowledgeBaseId, term],
    queryFn: async () => (await api.get<FaqEntry[]>("/faq/", { params: { knowledge_base_id: knowledgeBaseId || undefined, q: term || undefined } })).data,
    placeholderData: keepPreviousData,
  });
  const toggle = useMutation({
    mutationFn: async (entry: FaqEntry) => (await api.patch<FaqEntry>(`/faq/${entry.id}`, { is_active: !entry.is_active })).data,
    onSuccess: (entry) => {
      void queryClient.invalidateQueries({ queryKey: ["faq"] });
      toast.success(entry.is_active ? "Answer activated" : "Answer deactivated");
    },
    onError: (error) => toast.error("Couldn't change the entry", { description: getApiError(error) }),
  });
  const remove = useMutation({
    mutationFn: async (entry: FaqEntry) => api.delete(`/faq/${entry.id}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["faq"] });
      toast.success("FAQ entry deleted");
    },
    onError: (error) => toast.error("Couldn't delete the entry", { description: getApiError(error) }),
  });

  return (
    <div className="page-shell">
      <PageHeader
        icon={BookOpenCheck}
        eyebrow="Knowledge bases"
        title="Approved answers (FAQ)"
        description="Pinned answers are served first when someone asks the same or a very similar question."
        actions={<Link href="/knowledge-bases" className="secondary-button"><ArrowLeft className="h-4 w-4" aria-hidden="true" />Knowledge bases</Link>}
      />

      <div className="mb-4 flex flex-col gap-3 sm:flex-row">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" aria-hidden="true" />
          <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} className="field pl-9" placeholder="Search questions and answers" aria-label="Search approved answers" />
        </div>
        <select value={knowledgeBaseId} onChange={(event) => setKnowledgeBaseId(event.target.value)} className="field sm:max-w-xs" aria-label="Knowledge base">
          <option value="">All knowledge bases</option>
          {(knowledgeBases.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </div>

      {entries.isLoading ? (
        <div className="space-y-3">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-28" />)}</div>
      ) : entries.isError ? (
        <p className="alert-error" role="alert">{getApiError(entries.error)}</p>
      ) : !entries.data?.length ? (
        <div className="surface-card empty-state">
          <div className="empty-state-icon"><Pin className="h-6 w-6" aria-hidden="true" /></div>
          <p className="font-medium">No approved answers yet</p>
          <p className="muted mt-1 max-w-md">In AI Chat, use the pin button under a good answer, or pin a corrected answer from the Review Queue.</p>
        </div>
      ) : (
        <ul className="space-y-3" aria-label="Approved answers">
          {entries.data.map((entry) => (
            <li key={entry.id} className={cn("surface-card p-5", !entry.is_active && "opacity-75")}>
              <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
                <div className="min-w-0 flex-1">
                  <div className="mb-1.5 flex flex-wrap items-center gap-2">
                    <span className={entry.is_active ? "badge badge-success" : "badge badge-neutral"}>{entry.is_active ? "Active" : "Inactive"}</span>
                    <span className="badge badge-info">{entry.knowledge_base_name ?? "Whole organization"}</span>
                    <span className="text-xs text-slate-600 dark:text-zinc-400">Served {entry.use_count} {entry.use_count === 1 ? "time" : "times"}</span>
                  </div>
                  <h2 className="break-words font-semibold">{entry.question}</h2>
                  <p className="mt-1 line-clamp-4 whitespace-pre-wrap break-words text-sm leading-6 text-slate-700 dark:text-zinc-300">{entry.answer}</p>
                  {entry.sources.length > 0 && (
                    <ul className="mt-2 flex flex-wrap gap-1.5" aria-label="Sources">
                      {entry.sources.map((source, index) => (
                        <li key={`${source.document_id}-${index}`} className="inline-flex items-center gap-1 rounded-full border border-slate-200 px-2 py-0.5 text-xs text-slate-700 dark:border-white/10 dark:text-zinc-300">
                          <FileText className="h-3 w-3" aria-hidden="true" />{source.filename}{source.page_number ? `, p. ${source.page_number}` : ""}
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className="mt-2 text-xs text-slate-600 dark:text-zinc-400">
                    Pinned by {entry.created_by.name} · <time dateTime={entry.created_at}>{formatRelativeTime(entry.created_at)}</time>
                    {!entry.has_embedding && " · exact-match only"}
                  </p>
                </div>
                {entry.can_manage && (
                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      type="button"
                      role="switch"
                      aria-checked={entry.is_active}
                      aria-label={`Serve “${entry.question}”`}
                      className={cn("relative h-6 w-11 rounded-full transition", entry.is_active ? "bg-brand-600" : "bg-slate-300 dark:bg-white/15")}
                      onClick={() => toggle.mutate(entry)}
                      disabled={toggle.isPending}
                    >
                      <span className={cn("absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all", entry.is_active ? "left-[22px]" : "left-0.5")} />
                    </button>
                    <button type="button" className="ghost-icon-button" aria-label={`Edit “${entry.question}”`} onClick={() => setEditing(entry)}>
                      <Pencil className="h-4 w-4" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      className="ghost-icon-button hover:!text-red-600"
                      aria-label={`Delete “${entry.question}”`}
                      onClick={() => {
                        if (window.confirm("Delete this approved answer?")) remove.mutate(entry);
                      }}
                    >
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </button>
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {editing && <EditEntry key={editing.id} entry={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}
