"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, BookOpen, CalendarClock, Cloud, FileText, Globe, Hash, History, Loader2, MessageSquare, Pause, Pencil, Play, Plug,
  Plus, RefreshCw, Share2, Trash2, type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { api, getApiError, getApiStatus } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { ConnectorForm } from "@/components/connectors/connector-form";
import { SyncHistory } from "@/components/connectors/sync-history";
import { intervalLabel, type Connector, type ConnectorKind, type ConnectorStats, type TestResult } from "@/components/connectors/types";
import { PageHeader } from "@/components/ui/page-header";
import { toast } from "@/components/ui/toaster";

const KIND_ICONS: Record<string, LucideIcon> = {
  google_drive: Cloud,
  sharepoint: Share2,
  confluence: BookOpen,
  notion: FileText,
  slack: MessageSquare,
  website: Globe,
};

const STATUS: Record<Connector["status"], { label: string; className: string }> = {
  idle: { label: "Not synced yet", className: "badge badge-neutral" },
  syncing: { label: "Syncing", className: "badge badge-info" },
  ok: { label: "Up to date", className: "badge badge-success" },
  error: { label: "Error", className: "badge badge-danger" },
};

export default function ConnectorsPage() {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<{ kind: ConnectorKind; connector?: Connector } | null>(null);
  const [historyOf, setHistoryOf] = useState<Connector | null>(null);
  const [choosing, setChoosing] = useState(false);

  const kinds = useQuery({
    queryKey: ["connectors", "kinds"],
    queryFn: async () => (await api.get<ConnectorKind[]>("/connectors/kinds")).data,
    staleTime: 60 * 60_000,
  });
  const connectors = useQuery({
    queryKey: ["connectors", "list"],
    queryFn: async () => (await api.get<Connector[]>("/connectors/")).data,
    retry: (count, error) => getApiStatus(error) !== 403 && count < 2,
    refetchInterval: (query) => (query.state.data?.some((item) => item.status === "syncing") ? 3000 : false),
  });
  const stats = useQuery({
    queryKey: ["connectors", "stats", connectors.dataUpdatedAt],
    queryFn: async () => (await api.get<ConnectorStats>("/connectors/stats")).data,
    enabled: connectors.isSuccess,
  });
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["connectors"] });

  const sync = useMutation({
    mutationFn: (id: number) => api.post(`/connectors/${id}/sync`),
    onSuccess: () => { toast.success("Sync started", { description: "New and changed items are imported in the background." }); void invalidate(); },
    onError: (error) => toast.error("Couldn't start the sync", { description: getApiError(error) }),
  });
  const test = useMutation({
    mutationFn: async (id: number) => (await api.post<TestResult>(`/connectors/${id}/test`, {}, { timeout: 60_000 })).data,
    onSuccess: (result) => (result.ok ? toast.success("Connection works", { description: result.message }) : toast.error("Connection failed", { description: result.message })),
    onError: (error) => toast.error("Connection failed", { description: getApiError(error) }),
  });
  const toggle = useMutation({
    mutationFn: (connector: Connector) => api.patch(`/connectors/${connector.id}`, { is_active: !connector.is_active }),
    onSuccess: () => void invalidate(),
    meta: { errorToast: "Couldn't update the connector" },
  });
  const remove = useMutation({
    mutationFn: ({ id, deleteDocuments }: { id: number; deleteDocuments: boolean }) =>
      api.delete(`/connectors/${id}`, { params: { delete_documents: deleteDocuments } }),
    onSuccess: () => { void invalidate(); void queryClient.invalidateQueries({ queryKey: ["documents"] }); },
    meta: { successToast: "Connector deleted", errorToast: "Couldn't delete the connector" },
  });

  function confirmDelete(connector: Connector) {
    if (!confirm(`Delete the connector “${connector.name}”? Scheduled syncs stop.`)) return;
    const deleteDocuments = connector.document_count > 0
      && confirm(`Also delete the ${connector.document_count} document${connector.document_count === 1 ? "" : "s"} it imported? Choose Cancel to keep them in your library.`);
    remove.mutate({ id: connector.id, deleteDocuments });
  }

  const kindOf = (name: string) => kinds.data?.find((item) => item.kind === name);
  const forbidden = getApiStatus(connectors.error) === 403;

  return (
    <div className="page-shell">
      <PageHeader
        icon={Plug}
        eyebrow="Ingestion"
        title="Connectors"
        description="Keep documents from Google Drive, SharePoint, Confluence, Notion, Slack and websites in sync."
        actions={!forbidden && <button onClick={() => setChoosing(true)} className="primary-button" disabled={!kinds.data}><Plus className="h-4 w-4" />Add connector</button>}
      />

      {forbidden && (
        <div className="surface-card empty-state">
          <div className="empty-state-icon"><Plug className="h-6 w-6" /></div>
          <p className="font-medium">Only administrators manage connectors</p>
          <p className="muted mt-1">Ask an administrator to connect a source. You can still import a single web page from the upload page.</p>
          <Link href="/upload" className="secondary-button mt-5"><Globe className="h-4 w-4" />Import from URL</Link>
        </div>
      )}
      {connectors.isError && !forbidden && <div role="alert" className="alert-error mb-4">{getApiError(connectors.error)}</div>}

      {stats.data && (connectors.data?.length ?? 0) > 0 && (
        <div className="mb-5 grid gap-3 sm:grid-cols-4">
          <Stat label="Connectors" value={`${stats.data.active} active / ${stats.data.connectors}`} />
          <Stat label="Documents synced" value={String(stats.data.documents)} />
          <Stat label="With errors" value={String(stats.data.errors)} tone={stats.data.errors ? "warning" : undefined} />
          <Stat label="Last sync" value={stats.data.last_synced_at ? formatRelativeTime(stats.data.last_synced_at) : "Never"} />
        </div>
      )}
      {stats.data && !stats.data.scheduler_enabled && (connectors.data?.length ?? 0) > 0 && (
        <div className="alert-warning mb-5 flex items-center gap-2 text-sm"><AlertTriangle className="h-4 w-4 shrink-0" />Scheduled syncs are turned off on this server (CONNECTOR_SYNC_ENABLED=false); use “Sync now”.</div>
      )}

      {connectors.isLoading && <div className="grid gap-4 md:grid-cols-2">{[1, 2].map((item) => <div key={item} className="skeleton h-48 rounded-2xl" />)}</div>}

      {connectors.data && connectors.data.length === 0 && (
        <section aria-labelledby="sources-title">
          <h2 id="sources-title" className="mb-3 text-sm font-semibold text-slate-600 dark:text-zinc-300">Choose a source to connect</h2>
          <KindGrid kinds={kinds.data ?? []} onPick={(kind) => setEditing({ kind })} />
        </section>
      )}

      {connectors.data && connectors.data.length > 0 && (
        <div className="stagger grid gap-4 md:grid-cols-2">
          {connectors.data.map((connector) => {
            const Icon = KIND_ICONS[connector.kind] ?? Plug;
            const status = STATUS[connector.status] ?? STATUS.idle;
            const lastRun = connector.stats.last_run;
            const kind = kindOf(connector.kind);
            return (
              <article key={connector.id} className={cn("surface-card relative p-5", !connector.is_active && "opacity-75")}>
                <div className="flex items-start gap-3">
                  <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-brand-500 to-cyan-400 text-white shadow-md"><Icon className="h-5 w-5" /></div>
                  <div className="min-w-0 flex-1">
                    <h2 className="truncate font-semibold" title={connector.name}>{connector.name}</h2>
                    <p className="text-xs text-slate-500 dark:text-zinc-400">{connector.kind_label}{describeSource(connector)}</p>
                  </div>
                  <span className={status.className}>{connector.status === "syncing" && <Loader2 className="h-3 w-3 animate-spin" />}{status.label}</span>
                </div>
                <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
                  <div><dt className="text-slate-500">Documents</dt><dd className="font-medium">{connector.document_count}</dd></div>
                  <div><dt className="text-slate-500">Schedule</dt><dd className="flex items-center gap-1 font-medium"><CalendarClock className="h-3.5 w-3.5" />{connector.is_active ? intervalLabel(connector.sync_interval_minutes) : "Paused"}</dd></div>
                  <div><dt className="text-slate-500">Last sync</dt><dd className="font-medium">{connector.last_synced_at ? formatRelativeTime(connector.last_synced_at) : "Never"}</dd></div>
                  <div>
                    <dt className="text-slate-500">Last run</dt>
                    <dd className="font-medium">{lastRun ? `+${lastRun.added} · ${lastRun.updated} updated${lastRun.failed ? ` · ${lastRun.failed} failed` : ""}` : "—"}</dd>
                  </div>
                </dl>
                {connector.last_error && (
                  <p className={cn("mt-3 flex items-start gap-1.5 text-xs", connector.status === "error" ? "text-red-600 dark:text-red-300" : "text-amber-600 dark:text-amber-300")}>
                    <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" /><span className="line-clamp-3 break-words">{connector.last_error}</span>
                  </p>
                )}
                <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-100 pt-4 dark:border-white/[0.06]">
                  <button onClick={() => sync.mutate(connector.id)} disabled={connector.status === "syncing" || (sync.isPending && sync.variables === connector.id)} className="primary-button h-9">
                    <RefreshCw className={cn("h-4 w-4", connector.status === "syncing" && "animate-spin")} />Sync now
                  </button>
                  <button onClick={() => test.mutate(connector.id)} disabled={test.isPending} className="secondary-button h-9">
                    {test.isPending && test.variables === connector.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plug className="h-4 w-4" />}Test
                  </button>
                  <button onClick={() => setHistoryOf(connector)} className="secondary-button h-9"><History className="h-4 w-4" />History</button>
                  <div className="ml-auto flex gap-1">
                    {kind && <button onClick={() => setEditing({ kind, connector })} className="ghost-icon-button" aria-label={`Edit ${connector.name}`} title="Edit"><Pencil className="h-4 w-4" /></button>}
                    <button onClick={() => toggle.mutate(connector)} className="ghost-icon-button" aria-label={connector.is_active ? `Pause ${connector.name}` : `Resume ${connector.name}`} title={connector.is_active ? "Pause scheduled syncs" : "Resume scheduled syncs"}>
                      {connector.is_active ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
                    </button>
                    <button onClick={() => confirmDelete(connector)} className="ghost-icon-button hover:!bg-red-500/10 hover:!text-red-500" aria-label={`Delete ${connector.name}`} title="Delete"><Trash2 className="h-4 w-4" /></button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {choosing && kinds.data && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="choose-source-title" onClick={() => setChoosing(false)}>
          <div className="surface-card modal-panel w-full max-w-3xl p-6" onClick={(event) => event.stopPropagation()}>
            <h2 id="choose-source-title" className="text-lg font-semibold">Add a connector</h2>
            <p className="muted mb-4">Tokens are pasted in, no app registration needed; each form explains where to get them.</p>
            <KindGrid kinds={kinds.data} onPick={(kind) => { setChoosing(false); setEditing({ kind }); }} />
          </div>
        </div>
      )}
      {editing && (
        <ConnectorForm
          kind={editing.kind}
          connector={editing.connector}
          onClose={() => setEditing(null)}
          onSaved={() => {
            toast.success(editing.connector ? "Connector saved" : "Connector created", { description: editing.connector ? undefined : "Run “Sync now” to import its documents." });
            setEditing(null);
            void invalidate();
          }}
        />
      )}
      {historyOf && <SyncHistory connector={historyOf} onClose={() => setHistoryOf(null)} />}
    </div>
  );
}

function describeSource(connector: Connector): string {
  const config = connector.config;
  const detail = config.space_key ?? config.start_url ?? config.folder_path ?? config.folder_id ?? config.site_id ?? config.channel_ids;
  return detail ? ` · ${String(detail).split("\n").join(", ")}` : "";
}

function KindGrid({ kinds, onPick }: { kinds: ConnectorKind[]; onPick: (kind: ConnectorKind) => void }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {kinds.map((kind) => {
        const Icon = KIND_ICONS[kind.kind] ?? Hash;
        return (
          <button key={kind.kind} type="button" onClick={() => onPick(kind)} className="surface-card card-hover flex items-start gap-3 p-4 text-left">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-500/10 text-brand-600 dark:text-brand-300"><Icon className="h-5 w-5" /></span>
            <span className="min-w-0">
              <span className="block font-medium">{kind.label}</span>
              <span className="mt-0.5 block text-xs leading-5 text-slate-500 dark:text-zinc-400">{kind.description}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: "warning" }) {
  return (
    <div className="surface-card px-4 py-3">
      <p className="text-xs text-slate-500 dark:text-zinc-400">{label}</p>
      <p className={cn("mt-1 text-lg font-semibold", tone === "warning" && "text-amber-600 dark:text-amber-300")}>{value}</p>
    </div>
  );
}
