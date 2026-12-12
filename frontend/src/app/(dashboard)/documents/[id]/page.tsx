"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft, Building2, CalendarDays, Copy, Download, FileClock, GitCompare, Globe, History, Loader2, MessageSquareText, Plug, RefreshCw,
  Sparkles, Tags, Upload, Users, X,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, downloadFromApi, getApiError, type DocumentDetail, type DocumentVersionItem } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { sourcesFromCitations, type Confidence, type DocumentCitation, type RagSource, type RetrievalInfo } from "@/lib/rag";
import { cn, formatBytes, formatStatus, statusBadgeClass } from "@/lib/utils";
import { DocumentViewer, type ViewerTarget } from "@/components/documents/document-viewer";
import { MediaPlayer } from "@/components/documents/media-player";
import { TagChips, TagEditor } from "@/components/documents/tag-chips";
import { CommentsPanel } from "@/components/collaboration/comments-panel";
import { RagAnswer } from "@/components/rag/rag-answer";
import { FileIcon } from "@/components/ui/file-icon";
import { toast } from "@/components/ui/toaster";

type SummaryResponse = {
  answer: string;
  citations: DocumentCitation[];
  sources?: RagSource[];
  confidence?: Confidence;
  evidence_limitations: string[];
  retrieval?: RetrievalInfo;
  style: string;
};
/** GET /documents/{id}: the fields added for ingestion and enrichment. */
type DocumentPageData = DocumentDetail & {
  media?: "audio" | "video" | null;
  tags?: string[];
  ai_summary?: string | null;
  entities?: { people?: string[]; organizations?: string[]; dates?: string[] };
  source_type?: "upload" | "url" | "connector" | "recording";
  source_url?: string | null;
  connector?: { id: number; name: string; kind: string } | null;
  near_duplicate_of?: { id: number; filename: string } | null;
};
type SavedComparison = { id: number };

const STYLES = [
  { value: "brief", label: "Brief" },
  { value: "detailed", label: "Detailed" },
  { value: "executive", label: "Executive" },
] as const;

function hostOf(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

function readTarget(): ViewerTarget {
  const params = new URLSearchParams(window.location.search);
  const number = (key: string) => {
    const value = params.get(key);
    return value !== null && /^\d+$/.test(value) ? Number(value) : null;
  };
  return { page: number("page"), chunk: number("chunk"), sentence: params.get("hl"), nonce: Date.now() };
}

export default function DocumentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const documentId = Number(id);
  const queryClient = useQueryClient();
  const router = useRouter();
  const [target, setTarget] = useState<ViewerTarget | null>(null);
  const [style, setStyle] = useState<(typeof STYLES)[number]["value"]>("brief");
  const [focus, setFocus] = useState("");
  const [versionOpen, setVersionOpen] = useState(false);

  useEffect(() => setTarget(readTarget()), []);

  const document = useQuery({
    queryKey: ["document", documentId, "detail"],
    queryFn: async () => (await api.get<DocumentPageData>(`/documents/${documentId}`, { params: { include_text: false } })).data,
    enabled: Number.isFinite(documentId),
    refetchInterval: (query) => (["queued", "processing", "indexing"].includes(query.state.data?.status ?? "") ? 3000 : false),
  });
  const versions = useQuery({
    queryKey: ["document", documentId, "versions"],
    queryFn: async () => (await api.get<DocumentVersionItem[]>(`/documents/${documentId}/versions`)).data,
    enabled: Number.isFinite(documentId),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["document", documentId] });
  const reprocess = useMutation({
    mutationFn: () => api.post(`/documents/${documentId}/reprocess`),
    onSuccess: () => {
      void refresh();
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
    meta: { successToast: "Re-indexing started", errorToast: "Couldn't re-index the document" },
  });
  const saveTags = useMutation({
    mutationFn: (tags: string[]) => api.patch(`/documents/${documentId}`, { tags }),
    onSuccess: () => {
      void refresh();
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
    meta: { errorToast: "Couldn't save the tags" },
  });
  const compareVersion = useMutation({
    mutationFn: async (versionId: number) =>
      (await api.post<SavedComparison>(`/documents/${documentId}/versions/${versionId}/compare`, {}, { timeout: 180_000 })).data,
    onSuccess: (result) => router.push(`/compare?saved=${result.id}`),
    onError: (error) => toast.error("Couldn't compare the versions", { description: getApiError(error) }),
  });
  const summary = useMutation({
    mutationFn: async () => (await api.post<SummaryResponse>(`/summaries/documents/${documentId}`, { style, focus: focus.trim() || undefined }, { timeout: 180_000 })).data,
  });

  // A document that finished processing changes its text, chunks and pages.
  const previousStatus = useRef<string | undefined>(undefined);
  useEffect(() => {
    const status = document.data?.status;
    if (previousStatus.current && ["queued", "processing"].includes(previousStatus.current) && status && !["queued", "processing"].includes(status)) {
      void queryClient.invalidateQueries({ queryKey: ["document", documentId, "chunks"] });
      void queryClient.invalidateQueries({ queryKey: ["document", documentId, "versions"] });
    }
    previousStatus.current = status;
  }, [document.data?.status, documentId, queryClient]);

  async function download(path: string, name: string) {
    try {
      await downloadFromApi(path, name);
    } catch (error) {
      toast.error("Download failed", { description: getApiError(error) });
    }
  }

  if (document.isLoading || !target) {
    return <div className="page-shell space-y-4"><div className="skeleton h-16" /><div className="grid gap-4 lg:grid-cols-[1fr_380px]"><div className="skeleton h-[70vh]" /><div className="skeleton h-96" /></div></div>;
  }
  if (document.isError || !document.data) {
    return (
      <div className="page-shell">
        <div className="surface-card empty-state">
          <p className="font-medium">Document unavailable</p>
          <p className="muted mt-1">{document.isError ? getApiError(document.error) : "It may have been deleted, or you don't have access."}</p>
          <Link href="/documents" className="secondary-button mt-5"><ArrowLeft className="h-4 w-4" />Back to documents</Link>
        </div>
      </div>
    );
  }

  const doc = document.data;
  const processing = ["queued", "processing"].includes(doc.status);
  const summarySources = summary.data ? summary.data.sources ?? sourcesFromCitations(summary.data.citations) : [];
  const previousVersion = versions.data?.find((version) => !version.is_current && version.file_available);
  const entities = doc.entities ?? {};
  const entityGroups = [
    { key: "people", label: "People", icon: Users, values: entities.people ?? [] },
    { key: "organizations", label: "Organizations", icon: Building2, values: entities.organizations ?? [] },
    { key: "dates", label: "Dates", icon: CalendarDays, values: entities.dates ?? [] },
  ].filter((group) => group.values.length > 0);

  return (
    <div className="page-shell">
      <Link href="/documents" className="mb-4 inline-flex items-center gap-1.5 text-sm text-slate-500 transition hover:text-brand-600 dark:hover:text-brand-300"><ArrowLeft className="h-4 w-4" />Documents</Link>
      <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-center">
        <FileIcon filename={doc.filename} />
        <div className="min-w-0 flex-1">
          <h1 className="truncate text-xl font-semibold tracking-tight sm:text-2xl" title={doc.filename}>{doc.filename}</h1>
          <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-500 dark:text-zinc-400">
            <span className={statusBadgeClass(doc.status)}>{processing && <Loader2 className="h-3 w-3 animate-spin" />}{formatStatus(doc.status)}</span>
            <span>{doc.file_type}</span>
            <span>{formatBytes(doc.size_bytes)}</span>
            {doc.page_count ? <span>{doc.page_count} page{doc.page_count === 1 ? "" : "s"}</span> : null}
            <span>{doc.chunk_count} passage{doc.chunk_count === 1 ? "" : "s"} indexed</span>
            {doc.owner && <span>{doc.source_type === "connector" ? "Synced for" : "Uploaded by"} {doc.owner.name}</span>}
            {doc.source_type === "url" && doc.source_url && (
              <a href={doc.source_url} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-xs items-center gap-1 truncate hover:text-brand-600 dark:hover:text-brand-300" title={doc.source_url}><Globe className="h-3.5 w-3.5 shrink-0" />{hostOf(doc.source_url)}</a>
            )}
            {doc.connector && (
              <span className="inline-flex items-center gap-1" title={doc.source_url ?? undefined}><Plug className="h-3.5 w-3.5" />Synced from {doc.connector.name}</span>
            )}
            <span title={new Date(doc.created_at).toLocaleString()}>{formatRelativeTime(doc.created_at)}</span>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link href={`/chat?q=${encodeURIComponent(`What are the key points of ${doc.filename}?`)}`} className="secondary-button"><MessageSquareText className="h-4 w-4 text-brand-500" />Ask AI</Link>
          <Link href={`/compare?left=${doc.id}`} className="secondary-button"><GitCompare className="h-4 w-4" />Compare</Link>
          {previousVersion && !doc.media && (
            <button
              onClick={() => compareVersion.mutate(previousVersion.id)}
              disabled={compareVersion.isPending || processing}
              className="secondary-button disabled:opacity-50"
              title={`Compare version ${previousVersion.version_number} with the current version`}
            >
              {compareVersion.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <History className="h-4 w-4" />}Compare with previous version
            </button>
          )}
          <button onClick={() => void download(`/documents/${doc.id}/download`, doc.filename)} disabled={!doc.file_available} className="secondary-button disabled:opacity-50"><Download className="h-4 w-4" />Download</button>
          {doc.can_edit && (
            <>
              <button onClick={() => reprocess.mutate()} disabled={processing || reprocess.isPending || !doc.file_available} className="secondary-button disabled:opacity-50" title="Extract, chunk and embed again">
                <RefreshCw className={cn("h-4 w-4", (processing || reprocess.isPending) && "animate-spin")} />Re-index
              </button>
              <button onClick={() => setVersionOpen(true)} disabled={processing} className="primary-button disabled:opacity-50"><Upload className="h-4 w-4" />New version</button>
            </>
          )}
        </div>
      </div>
      {doc.error && ["failed", "completed_keyword_only", "completed_without_text"].includes(doc.status) && (
        <div className={cn("mb-4", doc.status === "failed" ? "alert-error" : "alert-warning text-sm")}>{doc.error}</div>
      )}
      {doc.near_duplicate_of && (
        <div role="status" className="alert-warning mb-4 flex flex-wrap items-center gap-2 text-sm">
          <Copy className="h-4 w-4 shrink-0" />
          <span className="flex-1">Near-duplicate of <Link href={`/documents/${doc.near_duplicate_of.id}`} className="font-semibold underline underline-offset-2">{doc.near_duplicate_of.filename}</Link>: the text is almost the same.</span>
          <Link href={`/compare?ids=${doc.near_duplicate_of.id},${doc.id}`} className="secondary-button h-8"><GitCompare className="h-4 w-4" />Compare</Link>
        </div>
      )}

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_400px]">
        <div className="min-w-0">
          {doc.media && doc.file_available && <MediaPlayer documentId={doc.id} kind={doc.media} seekPage={target.page} seekNonce={target.nonce} />}
          {doc.media && processing && <p className="mb-3 flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin text-brand-500" />Transcribing… the timestamped transcript appears below when it is ready.</p>}
          <DocumentViewer document={doc} target={target} />
        </div>

        <aside className="space-y-5">
          <section className="surface-card p-5" aria-labelledby="insights-title">
            <h2 id="insights-title" className="flex items-center gap-2 font-semibold"><Tags className="h-4 w-4 text-brand-500" />Insights</h2>
            <p className="muted mt-1">Category <span className="font-medium text-slate-700 dark:text-zinc-200">{doc.category || "uncategorized"}</span>{doc.ai_summary || (doc.tags ?? []).length ? " · suggested by AI after processing" : ""}</p>
            {doc.ai_summary && <p className="mt-3 text-sm leading-6 text-slate-700 dark:text-zinc-300">{doc.ai_summary}</p>}
            <div className="mt-3">
              {doc.can_edit
                ? <TagEditor tags={doc.tags ?? []} onChange={(tags) => saveTags.mutate(tags)} disabled={saveTags.isPending} />
                : (doc.tags ?? []).length ? <TagChips tags={doc.tags ?? []} /> : <p className="text-xs text-slate-500">No tags.</p>}
            </div>
            {entityGroups.length > 0 && (
              <dl className="mt-4 space-y-2 border-t border-slate-100 pt-3 text-xs dark:border-white/[0.06]">
                {entityGroups.map((group) => (
                  <div key={group.key} className="flex gap-2">
                    <dt className="flex w-28 shrink-0 items-center gap-1.5 font-medium text-slate-500 dark:text-zinc-400"><group.icon className="h-3.5 w-3.5" />{group.label}</dt>
                    <dd className="min-w-0 flex-1 text-slate-700 dark:text-zinc-300">{group.values.join(" · ")}</dd>
                  </div>
                ))}
              </dl>
            )}
          </section>

          <section className="surface-card p-5">
            <h2 className="flex items-center gap-2 font-semibold"><Sparkles className="h-4 w-4 text-brand-500" />AI summary</h2>
            <p className="muted mt-1">Grounded in this document, with citations you can click to jump to the passage.</p>
            <div className="mt-3 flex rounded-lg bg-slate-100 p-0.5 dark:bg-white/[0.05]" role="radiogroup" aria-label="Summary style">
              {STYLES.map((item) => (
                <button key={item.value} role="radio" aria-checked={style === item.value} onClick={() => setStyle(item.value)} className={cn("h-8 flex-1 rounded-md text-xs font-medium transition", style === item.value ? "bg-white shadow-sm dark:bg-white/10" : "text-slate-500")}>
                  {item.label}
                </button>
              ))}
            </div>
            <input value={focus} onChange={(event) => setFocus(event.target.value)} maxLength={500} className="field mt-2 h-9 text-xs" placeholder="Optional focus, e.g. deadlines and obligations" aria-label="Summary focus" />
            <button onClick={() => summary.mutate()} disabled={summary.isPending || processing || doc.chunk_count === 0} className="primary-button mt-3 h-9 w-full">
              {summary.isPending ? <><Loader2 className="h-4 w-4 animate-spin" />Summarizing…</> : summary.data ? "Summarize again" : "Summarize"}
            </button>
            {processing && <p className="mt-2 text-xs text-slate-500">Available once processing finishes.</p>}
            {summary.isError && <div className="alert-error mt-3">{getApiError(summary.error)}</div>}
          </section>
          {summary.data && (
            <div className="animate-fade-up">
              <RagAnswer
                messageKey={`summary-${doc.id}`}
                content={summary.data.answer}
                sources={summarySources}
                confidence={summary.data.confidence}
                retrieval={summary.data.retrieval}
                limitations={summary.data.evidence_limitations}
                onOpenSource={(source) => setTarget({ page: source.page_number, chunk: source.chunk_index, sentence: source.highlight, nonce: Date.now() })}
              />
            </div>
          )}

          <section className="surface-card p-5">
            <h2 className="flex items-center gap-2 font-semibold"><History className="h-4 w-4 text-brand-500" />Versions</h2>
            {versions.isLoading && <div className="mt-3 space-y-2">{[1, 2].map((item) => <div key={item} className="skeleton h-12" />)}</div>}
            {versions.isError && <p className="mt-2 text-sm text-red-500">{getApiError(versions.error)}</p>}
            {versions.data && versions.data.length === 0 && <p className="muted mt-2">No version history.</p>}
            {versions.data && versions.data.length === 1 && doc.can_edit && <p className="muted mt-2">Upload a new version to keep the history and compare changes.</p>}
            {versions.data && versions.data.length > 0 && (
              <ol className="relative mt-4 space-y-4 border-l border-slate-200 pl-5 dark:border-white/10">
                {versions.data.map((version) => (
                  <li key={version.id} className="relative">
                    <span className={cn("absolute -left-[26px] top-1 h-3 w-3 rounded-full ring-4 ring-white dark:ring-zinc-900", version.is_current ? "bg-gradient-to-br from-brand-500 to-cyan-400" : "bg-slate-300 dark:bg-zinc-600")} />
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-sm font-medium">Version {version.version_number}{version.is_current && <span className="badge badge-info ml-2 py-0 text-[10px]">Current</span>}</p>
                        <p className="text-xs text-slate-500">{version.uploaded_by ?? "Unknown"} · {formatRelativeTime(version.created_at)}</p>
                        {version.change_summary && <p className="mt-1 text-xs leading-5 text-slate-600 dark:text-zinc-300">{version.change_summary}</p>}
                      </div>
                      <div className="flex shrink-0 items-center gap-0.5">
                        {!version.is_current && !doc.media && (
                          <button
                            onClick={() => compareVersion.mutate(version.id)}
                            disabled={!version.file_available || compareVersion.isPending || processing}
                            className="ghost-icon-button disabled:opacity-40"
                            aria-label={`Compare version ${version.version_number} with the current version`}
                            title="Compare with the current version"
                          >
                            {compareVersion.isPending && compareVersion.variables === version.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <GitCompare className="h-4 w-4" />}
                          </button>
                        )}
                        <button
                          onClick={() => void download(`/documents/${doc.id}/versions/${version.id}/download`, doc.filename)}
                          disabled={!version.file_available}
                          className="ghost-icon-button disabled:opacity-40"
                          aria-label={`Download version ${version.version_number}`}
                          title={version.file_available ? "Download this version" : "File no longer stored"}
                        >
                          <Download className="h-4 w-4" />
                        </button>
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </section>

          <CommentsPanel targetType="document" targetId={doc.id} />
        </aside>
      </div>

      {versionOpen && <NewVersionDialog document={doc} onClose={() => setVersionOpen(false)} onUploaded={() => { void refresh(); void queryClient.invalidateQueries({ queryKey: ["documents"] }); }} />}
    </div>
  );
}

function NewVersionDialog({ document, onClose, onUploaded }: { document: DocumentDetail; onClose: () => void; onUploaded: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [note, setNote] = useState("");
  const [progress, setProgress] = useState(0);
  const extension = document.filename.includes(".") ? `.${document.filename.split(".").pop()?.toLowerCase()}` : "";
  const upload = useMutation({
    mutationFn: async () => {
      const form = new FormData();
      form.append("file", file as File);
      form.append("change_summary", note.trim());
      return api.post(`/documents/${document.id}/versions`, form, {
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 10 * 60_000,
        onUploadProgress: (event) => { if (event.total) setProgress(Math.round((event.loaded / event.total) * 100)); },
      });
    },
    onSuccess: () => {
      toast.success("New version uploaded", { description: "It's being processed and will replace the current text when ready." });
      onUploaded();
      onClose();
    },
  });
  const wrongType = file && extension && !file.name.toLowerCase().endsWith(extension);
  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="version-title" onClick={onClose}>
      <form onSubmit={(event) => { event.preventDefault(); if (file && !wrongType) upload.mutate(); }} className="surface-card modal-panel w-full max-w-md p-6" onClick={(event) => event.stopPropagation()}>
        <div className="flex items-start gap-3">
          <span className="icon-chip"><FileClock className="h-5 w-5" /></span>
          <div className="min-w-0 flex-1">
            <h2 id="version-title" className="text-lg font-semibold">Upload a new version</h2>
            <p className="muted">Replaces the content of {document.filename}. Earlier versions stay downloadable.</p>
          </div>
          <button type="button" onClick={onClose} className="ghost-icon-button" aria-label="Close"><X className="h-4 w-4" /></button>
        </div>
        <label className="mt-5 block text-sm font-medium">
          File ({extension || "same type"})
          <input type="file" accept={extension || undefined} onChange={(event) => setFile(event.target.files?.[0] ?? null)} className="field mt-2 h-auto py-2 file:mr-3 file:rounded-lg file:border-0 file:bg-brand-500/10 file:px-3 file:py-1 file:text-xs file:font-medium file:text-brand-700 dark:file:text-brand-200" required />
        </label>
        {wrongType && <p className="mt-2 text-xs text-red-500">Choose a {extension} file: a new version must have the same type.</p>}
        <label className="mt-4 block text-sm font-medium">
          What changed? <span className="font-normal text-slate-400">(optional)</span>
          <textarea value={note} onChange={(event) => setNote(event.target.value)} maxLength={2000} rows={3} className="field mt-2 h-auto py-2" placeholder="e.g. Updated pricing for 2027" />
        </label>
        {upload.isPending && <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-white/[0.06]"><div className="h-full rounded-full bg-gradient-to-r from-brand-500 to-cyan-400 transition-[width]" style={{ width: `${progress}%` }} /></div>}
        {upload.isError && <p className="mt-3 text-sm text-red-500">{getApiError(upload.error)}</p>}
        <div className="mt-6 flex justify-end gap-2">
          <button type="button" onClick={onClose} className="secondary-button">Cancel</button>
          <button disabled={!file || Boolean(wrongType) || upload.isPending} className="primary-button">
            {upload.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}Upload version
          </button>
        </div>
      </form>
    </div>
  );
}
