"use client";

import { useQuery } from "@tanstack/react-query";
import { CalendarClock, ExternalLink, FileText, History, X } from "lucide-react";
import Link from "next/link";
import { useId } from "react";
import { api, getApiError } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn, formatStatus, statusBadgeClass } from "@/lib/utils";
import type { Connector, ConnectorDocument, SyncRun } from "@/components/connectors/types";

const RUN_BADGE: Record<SyncRun["status"], string> = {
  ok: "badge badge-success",
  partial: "badge badge-warning",
  error: "badge badge-danger",
  running: "badge badge-info",
};

/** Past runs (counts and errors) and the documents a connector brought in. */
export function SyncHistory({ connector, onClose }: { connector: Connector; onClose: () => void }) {
  const titleId = useId();
  const history = useQuery({
    queryKey: ["connectors", connector.id, "history"],
    queryFn: async () => (await api.get<SyncRun[]>(`/connectors/${connector.id}/history`)).data,
  });
  const documents = useQuery({
    queryKey: ["connectors", connector.id, "documents"],
    queryFn: async () => (await api.get<ConnectorDocument[]>(`/connectors/${connector.id}/documents`, { params: { limit: 50 } })).data,
  });

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby={titleId} onClick={onClose}>
      <div className="surface-card modal-panel max-h-[90vh] w-full max-w-2xl overflow-y-auto p-6" onClick={(event) => event.stopPropagation()}>
        <div className="flex items-start gap-3">
          <span className="icon-chip"><History className="h-5 w-5" /></span>
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-lg font-semibold">{connector.name}</h2>
            <p className="muted">Sync history and imported documents</p>
          </div>
          <button type="button" onClick={onClose} className="ghost-icon-button" aria-label="Close"><X className="h-4 w-4" /></button>
        </div>

        <h3 className="mt-6 text-sm font-semibold">Recent syncs</h3>
        {history.isLoading && <div className="mt-2 space-y-2">{[1, 2].map((item) => <div key={item} className="skeleton h-12" />)}</div>}
        {history.isError && <div className="alert-error mt-2 text-sm">{getApiError(history.error)}</div>}
        {history.data?.length === 0 && <p className="muted mt-2">No syncs yet.</p>}
        {history.data && history.data.length > 0 && (
          <ol className="mt-2 divide-y divide-slate-100 rounded-xl border border-slate-100 dark:divide-white/[0.05] dark:border-white/[0.06]">
            {history.data.map((run) => (
              <li key={run.started_at} className="px-4 py-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={RUN_BADGE[run.status] ?? "badge badge-neutral"}>{run.status === "ok" ? "Succeeded" : run.status === "partial" ? "Some items failed" : run.status === "error" ? "Failed" : "Running"}</span>
                  <span className="text-slate-500 dark:text-zinc-400" title={new Date(run.started_at).toLocaleString()}>{formatRelativeTime(run.started_at)}</span>
                  <span className="inline-flex items-center gap-1 text-xs text-slate-500"><CalendarClock className="h-3.5 w-3.5" />{run.trigger === "schedule" ? "Scheduled" : "Manual"}</span>
                  <span className="ml-auto text-xs text-slate-600 dark:text-zinc-300">+{run.added} new · {run.updated} updated · {run.skipped} unchanged{run.failed ? ` · ${run.failed} failed` : ""}</span>
                </div>
                {run.errors.length > 0 && (
                  <ul className="mt-2 space-y-1 text-xs text-red-600 dark:text-red-300">
                    {run.errors.slice(0, 5).map((error, index) => <li key={index} className="break-words">{error}</li>)}
                    {run.errors.length > 5 && <li>…and {run.errors.length - 5} more</li>}
                  </ul>
                )}
              </li>
            ))}
          </ol>
        )}

        <h3 className="mt-6 text-sm font-semibold">Documents ({connector.document_count})</h3>
        {documents.isLoading && <div className="skeleton mt-2 h-24" />}
        {documents.data?.length === 0 && <p className="muted mt-2">Nothing imported yet.</p>}
        {documents.data && documents.data.length > 0 && (
          <ul className="mt-2 divide-y divide-slate-100 rounded-xl border border-slate-100 dark:divide-white/[0.05] dark:border-white/[0.06]">
            {documents.data.map((document) => (
              <li key={document.id} className="flex items-center gap-3 px-4 py-2 text-sm">
                <FileText className="h-4 w-4 shrink-0 text-slate-400" />
                <Link href={`/documents/${document.id}`} className="min-w-0 flex-1 truncate hover:text-brand-600 dark:hover:text-brand-300">{document.filename}</Link>
                <span className={cn(statusBadgeClass(document.status), "shrink-0")}>{formatStatus(document.status)}</span>
                {document.source_url && (
                  <a href={document.source_url} target="_blank" rel="noopener noreferrer" className="ghost-icon-button h-8 w-8" aria-label={`Open ${document.filename} at the source`} title="Open at the source">
                    <ExternalLink className="h-4 w-4" />
                  </a>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
