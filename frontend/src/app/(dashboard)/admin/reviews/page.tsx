"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ExternalLink, Flag, Loader2, Pin, RotateCcw, Search, XCircle } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useState } from "react";
import { api, getApiError } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { RagSource } from "@/lib/rag";
import { useAuthStore } from "@/stores/auth";
import { PageHeader } from "@/components/ui/page-header";
import { Dialog } from "@/components/ui/dialog";
import { toast } from "@/components/ui/toaster";
import { RagAnswer } from "@/components/rag/rag-answer";

type FlagStatus = "open" | "resolved" | "dismissed";
type FlagItem = {
  id: number;
  status: FlagStatus;
  reason: string;
  created_at: string;
  resolved_at: string | null;
  resolution_note: string | null;
  reporter: { id: number; name: string; email: string | null };
  resolved_by: { id: number; name: string } | null;
  message: {
    id: number;
    session_id: number | null;
    session_title: string | null;
    share_token: string | null;
    question: string;
    answer: string;
    sources: (RagSource & { readable?: boolean })[];
    confidence: "high" | "medium" | "low" | "none" | null;
    created_at: string | null;
  };
};
type FlagList = { items: FlagItem[]; total: number; counts: Record<FlagStatus, number>; is_admin_view: boolean };

const STATUS: Record<FlagStatus, { label: string; badge: string }> = {
  open: { label: "Open", badge: "badge badge-warning" },
  resolved: { label: "Resolved", badge: "badge badge-success" },
  dismissed: { label: "Dismissed", badge: "badge badge-neutral" },
};
const FILTERS: (FlagStatus | "all")[] = ["open", "resolved", "dismissed", "all"];

function FlagDetail({ flag, isAdmin, onClose }: { flag: FlagItem; isAdmin: boolean; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [note, setNote] = useState(flag.resolution_note ?? "");
  const [pinning, setPinning] = useState(false);
  const [question, setQuestion] = useState(flag.message.question);
  const [answer, setAnswer] = useState(flag.message.answer);
  const [knowledgeBaseId, setKnowledgeBaseId] = useState("");
  const ids = useId();

  const knowledgeBases = useQuery({
    queryKey: ["knowledge-bases"],
    queryFn: async () => (await api.get<{ id: number; name: string }[]>("/knowledge-bases/")).data,
    enabled: pinning,
  });

  const review = useMutation({
    mutationFn: async (status: FlagStatus) => (await api.patch<FlagItem>(`/reviews/flags/${flag.id}`, { status, note: note.trim() || null })).data,
    onSuccess: (item) => {
      void queryClient.invalidateQueries({ queryKey: ["review-flags"] });
      toast.success(item.status === "open" ? "Flag reopened" : `Flag ${item.status}`, {
        description: item.status === "open" ? undefined : `${item.reporter.name} has been notified.`,
      });
      if (item.status !== "open") onClose();
    },
    onError: (error) => toast.error("Couldn't update the flag", { description: getApiError(error) }),
  });
  const pin = useMutation({
    mutationFn: async () => (await api.post("/faq/", {
      message_id: flag.message.id,
      question: question.trim(),
      answer: answer.trim(),
      knowledge_base_id: knowledgeBaseId ? Number(knowledgeBaseId) : undefined,
    })).data,
    onSuccess: () => {
      setPinning(false);
      toast.success("Corrected answer pinned as FAQ", { description: "Matching questions now get this answer first." });
      if (!note.trim()) setNote("Corrected and pinned as an approved answer.");
    },
    onError: (error) => toast.error("Couldn't pin the answer", { description: getApiError(error) }),
  });

  const sources = flag.message.sources.map(({ readable, ...source }) => (readable === false ? { ...source, document_id: 0 } : source));

  return (
    <Dialog
      open
      onClose={onClose}
      size="xl"
      title={<span className="flex flex-wrap items-center gap-2">Flagged answer <span className={STATUS[flag.status].badge}>{STATUS[flag.status].label}</span></span>}
      description={`Reported by ${flag.reporter.name} ${formatRelativeTime(flag.created_at)}${flag.message.session_title ? ` · in “${flag.message.session_title}”` : ""}`}
      footer={isAdmin ? (
        <>
          {flag.status !== "open" && (
            <button type="button" className="secondary-button" disabled={review.isPending} onClick={() => review.mutate("open")}>
              <RotateCcw className="h-4 w-4" aria-hidden="true" />Reopen
            </button>
          )}
          <button type="button" className="secondary-button" disabled={review.isPending} onClick={() => review.mutate("dismissed")}>
            <XCircle className="h-4 w-4" aria-hidden="true" />Dismiss
          </button>
          <button type="button" className="primary-button" disabled={review.isPending} onClick={() => review.mutate("resolved")}>
            {review.isPending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <CheckCircle2 className="h-4 w-4" aria-hidden="true" />}Resolve
          </button>
        </>
      ) : undefined}
    >
      <div className="space-y-5">
        <section aria-labelledby={`${ids}-reason`}>
          <h3 id={`${ids}-reason`} className="text-sm font-semibold">Reason</h3>
          <p className="mt-1 whitespace-pre-wrap text-sm text-slate-700 dark:text-zinc-300">{flag.reason || <span className="text-slate-600 dark:text-zinc-400">No reason given.</span>}</p>
        </section>
        <section aria-labelledby={`${ids}-question`}>
          <h3 id={`${ids}-question`} className="text-sm font-semibold">Question</h3>
          <p className="mt-1 whitespace-pre-wrap rounded-xl bg-slate-50 px-3 py-2 text-sm dark:bg-white/[0.04]">{flag.message.question || "—"}</p>
        </section>
        <section aria-labelledby={`${ids}-answer`}>
          <h3 id={`${ids}-answer`} className="mb-2 text-sm font-semibold">Answer and sources</h3>
          <RagAnswer messageKey={`flag-${flag.id}`} content={flag.message.answer} sources={sources} confidence={flag.message.confidence ?? undefined} />
          {flag.message.share_token && (
            <Link href={`/shared/${flag.message.share_token}#message-${flag.message.id}`} className="mt-2 inline-flex items-center gap-1 text-sm font-medium text-brand-700 hover:underline dark:text-brand-300">
              Open the shared conversation<ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          )}
        </section>
        {flag.resolution_note && flag.status !== "open" && (
          <p className="rounded-xl border border-slate-200 px-3 py-2 text-sm dark:border-white/10">
            <span className="font-medium">{flag.resolved_by?.name ?? "An administrator"}:</span> {flag.resolution_note}
          </p>
        )}

        {isAdmin && (
          <>
            <div>
              <label htmlFor={`${ids}-note`} className="mb-1.5 block text-sm font-semibold">Note to the reporter</label>
              <textarea id={`${ids}-note`} value={note} onChange={(event) => setNote(event.target.value)} rows={3} maxLength={4000} className="field h-auto resize-y py-2" placeholder="What did you change? The reporter sees this note." />
            </div>
            <div className="rounded-2xl border border-brand-200/70 p-4 dark:border-brand-400/20">
              {!pinning ? (
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="text-sm text-slate-700 dark:text-zinc-300">Correct the answer and serve it first for this question.</p>
                  <button type="button" className="secondary-button" onClick={() => setPinning(true)}>
                    <Pin className="h-4 w-4" aria-hidden="true" />Pin corrected answer as FAQ
                  </button>
                </div>
              ) : (
                <form
                  className="space-y-3"
                  onSubmit={(event) => {
                    event.preventDefault();
                    pin.mutate();
                  }}
                >
                  <div>
                    <label htmlFor={`${ids}-faq-question`} className="mb-1.5 block text-sm font-medium">Question</label>
                    <input id={`${ids}-faq-question`} value={question} onChange={(event) => setQuestion(event.target.value)} className="field" required maxLength={2000} />
                  </div>
                  <div>
                    <label htmlFor={`${ids}-faq-answer`} className="mb-1.5 block text-sm font-medium">Corrected answer</label>
                    <textarea id={`${ids}-faq-answer`} value={answer} onChange={(event) => setAnswer(event.target.value)} rows={6} className="field h-auto resize-y py-2" required maxLength={20000} />
                  </div>
                  <div>
                    <label htmlFor={`${ids}-faq-kb`} className="mb-1.5 block text-sm font-medium">Applies to</label>
                    <select id={`${ids}-faq-kb`} value={knowledgeBaseId} onChange={(event) => setKnowledgeBaseId(event.target.value)} className="field">
                      <option value="">Every question in the organization</option>
                      {(knowledgeBases.data ?? []).map((item) => <option key={item.id} value={item.id}>Knowledge base: {item.name}</option>)}
                    </select>
                  </div>
                  <div className="flex justify-end gap-2">
                    <button type="button" className="secondary-button" onClick={() => setPinning(false)}>Cancel</button>
                    <button type="submit" className="primary-button" disabled={pin.isPending || !question.trim() || !answer.trim()}>
                      {pin.isPending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <Pin className="h-4 w-4" aria-hidden="true" />}Pin as FAQ
                    </button>
                  </div>
                </form>
              )}
            </div>
          </>
        )}
      </div>
    </Dialog>
  );
}

export default function ReviewQueuePage() {
  const user = useAuthStore((state) => state.user);
  const isAdmin = user?.role === "ADMIN";
  const [status, setStatus] = useState<FlagStatus | "all">("open");
  const [search, setSearch] = useState("");
  const [term, setTerm] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setTerm(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  // Notifications link to /admin/reviews?flag=12.
  useEffect(() => {
    const flag = Number(new URLSearchParams(window.location.search).get("flag"));
    if (flag) {
      setSelectedId(flag);
      setStatus("all");
    }
  }, []);

  const flags = useQuery({
    queryKey: ["review-flags", status, term],
    queryFn: async () => (await api.get<FlagList>("/reviews/flags", { params: { status: status === "all" ? undefined : status, q: term || undefined, limit: 100 } })).data,
    placeholderData: keepPreviousData,
  });
  const single = useQuery({
    queryKey: ["review-flag", selectedId],
    queryFn: async () => (await api.get<FlagItem>(`/reviews/flags/${selectedId}`)).data,
    enabled: selectedId !== null && !flags.data?.items.some((item) => item.id === selectedId),
  });
  const selected = flags.data?.items.find((item) => item.id === selectedId) ?? (single.data?.id === selectedId ? single.data : undefined);
  const adminView = flags.data?.is_admin_view ?? isAdmin;
  const counts = flags.data?.counts;

  return (
    <div className="page-shell">
      <PageHeader
        icon={Flag}
        eyebrow="Answer quality"
        title={adminView ? "Review Queue" : "Your flagged answers"}
        description={adminView ? "Answers your colleagues reported as wrong. Correct them, pin the right answer, and let the reporter know." : "Answers you reported as wrong, and what administrators decided."}
      />

      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div role="group" aria-label="Filter by status" className="flex flex-wrap gap-1.5">
          {FILTERS.map((item) => (
            <button
              key={item}
              type="button"
              aria-pressed={status === item}
              onClick={() => setStatus(item)}
              className={cn(
                "inline-flex h-9 items-center gap-1.5 rounded-xl border px-3 text-sm font-medium transition",
                status === item
                  ? "border-brand-300 bg-brand-50 text-brand-800 dark:border-brand-400/40 dark:bg-brand-400/10 dark:text-brand-100"
                  : "border-slate-200 bg-white/70 text-slate-700 hover:border-brand-200 dark:border-white/10 dark:bg-white/[0.03] dark:text-zinc-300",
              )}
            >
              {item === "all" ? "All" : STATUS[item].label}
              {counts && item !== "all" && <span className="tabular-nums text-xs opacity-80">{counts[item]}</span>}
            </button>
          ))}
        </div>
        <div className="relative w-full sm:max-w-xs">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" aria-hidden="true" />
          <input value={search} onChange={(event) => setSearch(event.target.value)} className="field pl-9" placeholder="Search reasons and answers" aria-label="Search flagged answers" type="search" />
        </div>
      </div>

      <section className="surface-card overflow-hidden" aria-label="Flagged answers" aria-busy={flags.isFetching}>
        {flags.isLoading ? (
          <div className="space-y-3 p-5">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-16" />)}</div>
        ) : flags.isError ? (
          <div className="p-5"><p className="alert-error" role="alert">{getApiError(flags.error)}</p></div>
        ) : !flags.data?.items.length ? (
          <div className="empty-state">
            <div className="empty-state-icon"><CheckCircle2 className="h-6 w-6" aria-hidden="true" /></div>
            <p className="font-medium">{status === "open" ? "Nothing to review" : "No flagged answers here"}</p>
            <p className="muted mt-1">Answers flagged as wrong from AI Chat show up here.</p>
          </div>
        ) : (
          <ul className="divide-y divide-slate-100 dark:divide-white/[0.05]">
            {flags.data.items.map((flag) => (
              <li key={flag.id}>
                <button
                  type="button"
                  onClick={() => setSelectedId(flag.id)}
                  className="flex w-full flex-col gap-1.5 px-5 py-4 text-left transition-colors hover:bg-brand-50/40 dark:hover:bg-white/[0.025] sm:flex-row sm:items-start sm:gap-4"
                  aria-label={`Review flag on: ${flag.message.question || "answer"}`}
                >
                  <span className={cn(STATUS[flag.status].badge, "w-fit shrink-0")}>{STATUS[flag.status].label}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium">{flag.message.question || "(question unavailable)"}</span>
                    <span className="mt-0.5 block line-clamp-2 text-sm text-slate-600 dark:text-zinc-400">{flag.reason || flag.message.answer}</span>
                  </span>
                  <span className="shrink-0 text-xs text-slate-600 dark:text-zinc-400">
                    {flag.reporter.name} · <time dateTime={flag.created_at}>{formatRelativeTime(flag.created_at)}</time>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {selected && <FlagDetail key={selected.id} flag={selected} isAdmin={adminView} onClose={() => setSelectedId(null)} />}
    </div>
  );
}
