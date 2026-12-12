"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { AlertTriangle, CheckCircle2, Clock, Cog, Database, Layers, ListChecks, Loader2, RefreshCw, RotateCcw, Server } from "lucide-react";
import { useState } from "react";
import { api, getApiError } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import { PageHeader } from "@/components/ui/page-header";
import { toast } from "@/components/ui/toaster";
import { JOB_GROUPS, formatPercent, statusBadge, type JobGroup } from "@/components/platform/helpers";
import { AdminOnly, KpiTile } from "@/components/platform/ui";

type Summary = {
  documents: Record<JobGroup, number>;
  other_statuses: Record<string, number>;
  jobs: Record<string, number>;
  queue: { ok: boolean; mode: string; waiting?: number; extraction_workers?: number; error?: string };
  reindex: {
    embedding_model: string;
    documents: number;
    chunks: number;
    embedded_chunks: number;
    progress: number;
    documents_missing_embeddings: number;
    vector_store: string;
    vectors: null | { checked_documents?: number; indexed_documents?: number; stale_documents?: number; vectors?: number; error?: string };
  };
  generated_at: string;
};

type ProviderInfo = { name: string; role: string; model: string | null; host: string | null; configured: boolean };
type LlmStatus = {
  primary: ProviderInfo;
  fallbacks: ProviderInfo[];
  fallback_active: boolean;
  tracing: { enabled: boolean; exporter: string | null; service_name: string };
};

type JobItem = {
  document_id: number;
  filename: string;
  status: string;
  owner: string | null;
  job_status: string | null;
  attempts: number;
  error: string | null;
  updated_at: string;
};

const GROUP_META: Record<JobGroup, { label: string; icon: typeof Clock }> = {
  queued: { label: "Queued", icon: Clock },
  processing: { label: "Processing", icon: Cog },
  indexing: { label: "Indexing", icon: Layers },
  failed: { label: "Failed", icon: AlertTriangle },
  completed: { label: "Completed", icon: CheckCircle2 },
};

const REFRESH_OPTIONS = [
  { value: 5000, label: "Every 5 s" },
  { value: 15000, label: "Every 15 s" },
  { value: 60000, label: "Every minute" },
  { value: 0, label: "Paused" },
];

export default function JobsPage() {
  const user = useAuthStore((state) => state.user);
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<JobGroup | "all">("failed");
  const [refresh, setRefresh] = useState(5000);
  const [checkVectors, setCheckVectors] = useState(false);
  const isAdmin = user?.role === "ADMIN";

  const summary = useQuery({
    queryKey: ["admin-jobs-summary", checkVectors],
    queryFn: async () => (await api.get<Summary>("/admin/jobs/summary", { params: { check_vectors: checkVectors } })).data,
    refetchInterval: refresh || false,
    enabled: isAdmin,
  });
  const jobs = useQuery({
    queryKey: ["admin-jobs", filter],
    queryFn: async () => (await api.get<{ total: number; items: JobItem[] }>("/admin/jobs", { params: { status: filter === "all" ? undefined : filter, limit: 100 } })).data,
    refetchInterval: refresh || false,
    placeholderData: (previous) => previous,
    enabled: isAdmin,
  });

  const llm = useQuery({
    queryKey: ["admin-llm-status"],
    queryFn: async () => (await api.get<LlmStatus>("/admin/llm-status")).data,
    staleTime: 60_000,
    enabled: isAdmin,
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["admin-jobs-summary"] });
    void queryClient.invalidateQueries({ queryKey: ["admin-jobs"] });
  };
  const retryOne = useMutation({
    mutationFn: async (id: number) => (await api.post<{ queued: boolean }>(`/admin/jobs/${id}/retry`)).data,
    onSuccess: (data) => { toast.success(data.queued ? "Queued for processing" : "Already in progress"); invalidate(); },
    onError: (error) => toast.error("Could not retry", { description: getApiError(error) }),
  });
  const retryAll = useMutation({
    mutationFn: async () => (await api.post<{ queued: number; skipped: { filename: string; reason: string }[] }>("/admin/jobs/retry-failed")).data,
    onSuccess: (data) => {
      toast.success(`${data.queued} document${data.queued === 1 ? "" : "s"} queued again`, {
        description: data.skipped.length ? `${data.skipped.length} skipped (file missing or already running)` : undefined,
      });
      invalidate();
    },
    onError: (error) => toast.error("Could not retry failed documents", { description: getApiError(error) }),
  });
  const reindex = useMutation({
    mutationFn: async () => (await api.post<{ started: boolean; detail?: string }>("/admin/jobs/reindex")).data,
    onSuccess: (data) => { if (data.started) toast.success("Vector back-fill started"); else toast.info(data.detail ?? "Nothing to re-index"); invalidate(); },
    onError: (error) => toast.error("Could not start re-indexing", { description: getApiError(error) }),
  });

  if (user && !isAdmin) return <AdminOnly icon={ListChecks} title="Background jobs" />;

  const data = summary.data;
  const failedCount = data?.documents.failed ?? 0;
  const vectors = data?.reindex.vectors;

  return (
    <div className="page-shell">
      <PageHeader
        icon={ListChecks}
        eyebrow="Administration"
        title="Background jobs"
        description="Document processing queue, failures and re-indexing progress for your organization."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <label className="sr-only" htmlFor="jobs-refresh">Auto-refresh</label>
            <select id="jobs-refresh" className="field h-9 w-36" value={refresh} onChange={(event) => setRefresh(Number(event.target.value))}>
              {REFRESH_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
            <button type="button" className="secondary-button h-9" onClick={invalidate} aria-label="Refresh now">
              <RefreshCw className={cn("h-4 w-4", (summary.isFetching || jobs.isFetching) && "animate-spin")} />Refresh
            </button>
          </div>
        }
      />

      {summary.isError && <div className="alert-error mb-4">{getApiError(summary.error)}</div>}
      {summary.isLoading && <div className="grid gap-3 sm:grid-cols-5">{[1, 2, 3, 4, 5].map((item) => <div key={item} className="skeleton h-24" />)}</div>}

      {data && (
        <div className="space-y-5">
          <div className="stagger grid gap-3 sm:grid-cols-3 xl:grid-cols-5">
            {JOB_GROUPS.map((group) => {
              const meta = GROUP_META[group];
              return (
                <button
                  key={group}
                  type="button"
                  onClick={() => setFilter(group)}
                  aria-pressed={filter === group}
                  className={cn("text-left transition", filter === group && "rounded-2xl ring-2 ring-brand-400/60")}
                >
                  <KpiTile icon={meta.icon} label={meta.label} value={(data.documents[group] ?? 0).toLocaleString()} hint={group === "failed" && failedCount ? "click to see errors" : undefined} />
                </button>
              );
            })}
          </div>

          <div className="grid gap-4 xl:grid-cols-3">
            <section className="surface-card p-5">
              <h2 className="flex items-center gap-2 text-sm font-semibold"><Server className="h-4 w-4 text-brand-500" />Queue</h2>
              <dl className="mt-3 space-y-2 text-sm">
                <div className="flex justify-between"><dt className="muted">Mode</dt><dd className="font-medium">{data.queue.mode === "celery" ? "Celery worker" : data.queue.mode === "thread" ? "In-process threads" : data.queue.mode}</dd></div>
                <div className="flex justify-between"><dt className="muted">Health</dt><dd><span className={cn("badge", data.queue.ok ? "badge-success" : "badge-danger")}>{data.queue.ok ? "ok" : data.queue.error ?? "unavailable"}</span></dd></div>
                {data.queue.waiting !== undefined && <div className="flex justify-between"><dt className="muted">Waiting tasks</dt><dd className="font-medium tabular-nums">{data.queue.waiting}</dd></div>}
                {data.queue.extraction_workers !== undefined && <div className="flex justify-between"><dt className="muted">Extraction workers</dt><dd className="font-medium tabular-nums">{data.queue.extraction_workers}</dd></div>}
                {Object.entries(data.jobs).map(([status, count]) => (
                  <div key={status} className="flex justify-between"><dt className="muted">Jobs {status}</dt><dd className="tabular-nums">{count}</dd></div>
                ))}
              </dl>
            </section>

            <section className="surface-card p-5 xl:col-span-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="flex items-center gap-2 text-sm font-semibold"><Database className="h-4 w-4 text-brand-500" />Re-indexing progress</h2>
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex items-center gap-2 text-xs text-slate-600 dark:text-zinc-300">
                    <input type="checkbox" checked={checkVectors} onChange={(event) => setCheckVectors(event.target.checked)} />
                    Compare with vector store
                  </label>
                  <button type="button" className="secondary-button h-8 px-3 text-xs" onClick={() => reindex.mutate()} disabled={reindex.isPending}>
                    {reindex.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Layers className="h-3.5 w-3.5" />}Back-fill vectors
                  </button>
                </div>
              </div>
              <p className="muted mt-1 text-xs">Chunks of completed documents with an embedding from <span className="font-mono">{data.reindex.embedding_model}</span>.</p>
              <div className="mt-4">
                <div className="flex items-baseline justify-between text-sm">
                  <span className="font-medium tabular-nums">{data.reindex.embedded_chunks.toLocaleString()} / {data.reindex.chunks.toLocaleString()} chunks</span>
                  <span className="tabular-nums">{formatPercent(data.reindex.progress, 1)}</span>
                </div>
                <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-white/[0.06]" role="progressbar" aria-label="Chunks with embeddings" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(data.reindex.progress * 100)}>
                  <div className="h-full rounded-full bg-brand-500 transition-all dark:bg-brand-400" style={{ width: `${Math.round(data.reindex.progress * 100)}%` }} />
                </div>
                <p className="muted mt-2 text-xs">
                  {data.reindex.documents_missing_embeddings
                    ? `${data.reindex.documents_missing_embeddings} of ${data.reindex.documents} documents still need embeddings (they are embedded on first query or by a back-fill).`
                    : `All ${data.reindex.documents} completed documents have embeddings.`}
                  {" "}Vector store: {data.reindex.vector_store}.
                </p>
                {vectors && (
                  vectors.error ? <p className="alert-warning mt-3">{vectors.error}</p> : (
                    <p className="mt-3 text-xs text-slate-600 dark:text-zinc-300">
                      Vector store: {vectors.indexed_documents} of {vectors.checked_documents} documents in sync, {vectors.stale_documents} stale, {vectors.vectors?.toLocaleString()} vectors.
                    </p>
                  )
                )}
              </div>
            </section>
          </div>
        </div>
      )}

      {llm.data && (
        <section className="surface-card mt-5 p-5">
          <h2 className="flex items-center gap-2 text-sm font-semibold"><Cog className="h-4 w-4 text-brand-500" />AI providers</h2>
          <p className="muted mt-1 text-xs">
            {llm.data.fallback_active ? "When the primary is rate limited or unavailable, answers come from the next configured provider." : "No fallback configured (LLM_FALLBACK_PROVIDERS)."}
            {" "}Tracing: {llm.data.tracing.enabled ? `on (${llm.data.tracing.exporter}, ${llm.data.tracing.service_name})` : "off"}.
          </p>
          <ul className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
            {[llm.data.primary, ...llm.data.fallbacks].map((provider, index) => (
              <li key={`${provider.name}-${index}`} className="rounded-xl border border-slate-200 p-3 text-sm dark:border-white/10">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">{index === 0 ? "Primary" : `Fallback ${index}`}</span>
                  <span className={cn("badge", provider.configured ? "badge-success" : "badge-warning")}>{provider.configured ? "configured" : "not configured"}</span>
                </div>
                <p className="mt-1 font-mono text-xs">{provider.name}</p>
                <p className="muted text-xs">{provider.model ?? "—"}{provider.host ? ` · ${provider.host}` : ""}</p>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="surface-card mt-5 overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 p-4 dark:border-white/[0.06]">
          <div className="flex items-center gap-2">
            <label htmlFor="jobs-filter" className="text-sm font-semibold">Documents</label>
            <select id="jobs-filter" className="field h-9 w-40" value={filter} onChange={(event) => setFilter(event.target.value as JobGroup | "all")}>
              <option value="all">All statuses</option>
              {JOB_GROUPS.map((group) => <option key={group} value={group}>{GROUP_META[group].label}</option>)}
            </select>
            {jobs.data && <span className="muted text-xs">{jobs.data.total.toLocaleString()} total</span>}
          </div>
          <button type="button" className="primary-button h-9" disabled={!failedCount || retryAll.isPending} onClick={() => retryAll.mutate()}>
            {retryAll.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCcw className="h-4 w-4" />}Retry all failed{failedCount ? ` (${failedCount})` : ""}
          </button>
        </div>
        {jobs.isError && <div className="alert-error m-4">{getApiError(jobs.error)}</div>}
        {jobs.isLoading && <div className="skeleton m-4 h-32" />}
        {jobs.data && jobs.data.items.length === 0 && <p className="muted p-6 text-center">No documents with this status.</p>}
        {jobs.data && jobs.data.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="data-table w-full min-w-[720px] text-left text-sm">
              <thead><tr><th className="px-4 py-2.5">Document</th><th className="px-4 py-2.5">Status</th><th className="px-4 py-2.5">Attempts</th><th className="px-4 py-2.5">Updated</th><th className="px-4 py-2.5 text-right"><span className="sr-only">Actions</span></th></tr></thead>
              <tbody>
                {jobs.data.items.map((item) => (
                  <tr key={item.document_id} className="align-top">
                    <td className="px-4 py-2.5">
                      <Link href={`/documents/${item.document_id}`} className="font-medium hover:text-brand-600 dark:hover:text-brand-300">{item.filename}</Link>
                      {item.owner && <p className="text-xs text-slate-500">{item.owner}</p>}
                      {item.error && <p className="mt-1 max-w-xl whitespace-pre-line break-words text-xs text-red-600 dark:text-red-300">{item.error}</p>}
                    </td>
                    <td className="px-4 py-2.5"><span className={cn("badge", statusBadge(item.status))}>{item.status.replace(/_/g, " ")}</span></td>
                    <td className="px-4 py-2.5 tabular-nums">{item.attempts}</td>
                    <td className="px-4 py-2.5 text-slate-500">{formatRelativeTime(item.updated_at)}</td>
                    <td className="px-4 py-2.5 text-right">
                      {(item.status === "failed" || item.status.startsWith("completed")) && (
                        <button
                          type="button"
                          className="secondary-button h-8 px-3 text-xs"
                          onClick={() => retryOne.mutate(item.document_id)}
                          disabled={retryOne.isPending && retryOne.variables === item.document_id}
                          aria-label={`${item.status === "failed" ? "Retry" : "Re-process"} ${item.filename}`}
                        >
                          <RotateCcw className="h-3.5 w-3.5" />{item.status === "failed" ? "Retry" : "Re-process"}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
