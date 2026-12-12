"use client";

import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Camera, CheckCircle2, Copy, Eye, FileClock, Loader2, RotateCcw, Upload, UploadCloud, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, getApiError, getApiErrorBody, getApiStatus, type DuplicateUpload } from "@/lib/api";
import { ACCEPTED_EXTENSIONS, fileExtension, MAX_DOCUMENT_MB, MAX_MEDIA_MB, maxUploadBytes, mediaKind, TRANSCRIPTION_DIRECT_MB, TYPE_GROUPS } from "@/lib/file-types";
import { formatBytes } from "@/lib/utils";
import { FileIcon } from "@/components/ui/file-icon";
import { UrlImportBox } from "@/components/documents/url-import-box";
import { PageHeader } from "@/components/ui/page-header";

// waiting → uploading (bytes in flight) → processing (server-side extraction,
// polled) → ready | partial | failed. "ready" with `indexing` set: searchable
// already (keyword), AI vectors still being computed; polling continues.
// "duplicate": the server already has an identical file and asks before storing it again.
// "checking" → "same_name": a document with this name exists; the user chooses
// between saving the file as its new version or as a separate document.
type ItemStatus = "checking" | "same_name" | "waiting" | "uploading" | "processing" | "ready" | "partial" | "failed" | "duplicate";

type SameNameMatch = { id: number; filename: string; status: string; busy: boolean };

type UploadItem = {
  id: string;
  file: File;
  status: ItemStatus;
  progress: number;
  stage?: string;
  documentId?: number;
  error?: string;
  warning?: string;
  duplicateOf?: { id: number; filename: string };
  allowDuplicate?: boolean;
  indexing?: boolean;
  sameName?: SameNameMatch;
  /** Upload as a new version of this document instead of a new document. */
  versionOf?: SameNameMatch;
};

type StatusResponse = { id: number; status: string; error: string | null };

const MAX_PARALLEL_UPLOADS = 3;
const POLL_INTERVAL_MS = 2000;
// Large files on slow connections need longer than the default API timeout.
const UPLOAD_TIMEOUT_MS = 10 * 60 * 1000;

let nextId = 0;

function validate(file: File): string | undefined {
  const extension = `.${file.name.split(".").pop()?.toLowerCase() ?? ""}`;
  if (!ACCEPTED_EXTENSIONS.includes(extension)) return `Unsupported file type (${extension}). Use ${ACCEPTED_EXTENSIONS.join(", ")}.`;
  if (file.size > maxUploadBytes(file.name)) return `File is larger than the ${mediaKind(file.name) ? MAX_MEDIA_MB : MAX_DOCUMENT_MB} MB limit.`;
  if (file.size === 0) return "File is empty.";
  return undefined;
}

function applyServerStatus(item: UploadItem, data: StatusResponse): UploadItem {
  switch (data.status) {
    case "queued":
      return { ...item, stage: "Queued for processing" };
    case "processing":
      return { ...item, stage: mediaKind(item.file.name) ? "Transcribing" : "Extracting text" };
    case "indexing":
      return { ...item, status: "ready", stage: undefined, indexing: true };
    case "completed":
      return { ...item, status: "ready", stage: undefined, indexing: false };
    case "completed_keyword_only":
      return { ...item, status: "partial", stage: undefined, indexing: false, warning: `Keyword search only — semantic indexing failed${data.error ? `: ${data.error}` : "."}` };
    case "completed_without_text":
      return { ...item, status: "partial", stage: undefined, indexing: false, warning: data.error || "No readable text was found in this file." };
    case "failed":
      return { ...item, status: "failed", stage: undefined, indexing: false, error: data.error || "Processing failed." };
    default:
      return item;
  }
}

function mediaNote(file: File): string | undefined {
  if (!mediaKind(file.name)) return undefined;
  return file.size > TRANSCRIPTION_DIRECT_MB * 1024 * 1024
    ? `Over ${TRANSCRIPTION_DIRECT_MB} MB: transcription needs ffmpeg on the server to split it.`
    : undefined;
}

export default function UploadPage() {
  const inputRef = useRef<HTMLInputElement>(null);
  const cameraRef = useRef<HTMLInputElement>(null);
  const startedRef = useRef(new Set<string>());
  const queryClient = useQueryClient();
  const [items, setItems] = useState<UploadItem[]>([]);
  const [dragging, setDragging] = useState(false);

  const patch = useCallback((id: string, changes: Partial<UploadItem>) => {
    setItems((current) => current.map((item) => (item.id === id ? { ...item, ...changes } : item)));
  }, []);

  function addFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    const added = Array.from(files).map<UploadItem>((file) => {
      const error = validate(file);
      return { id: `upload-${nextId++}`, file, status: error ? "failed" : "checking", progress: 0, error, warning: error ? undefined : mediaNote(file) };
    });
    setItems((current) => [...current, ...added]);
    const checking = added.filter((item) => item.status === "checking");
    if (checking.length) void checkNames(checking);
  }

  // Files named like an existing document: ask whether this is a new version of it.
  async function checkNames(checking: UploadItem[]) {
    let matches: Record<string, SameNameMatch> = {};
    try {
      const response = await api.post<{ matches: Record<string, SameNameMatch> }>("/documents/upload/check", {
        filenames: checking.map((item) => item.file.name),
      });
      matches = response.data?.matches ?? {};
    } catch {
      matches = {}; // the check is a convenience: upload normally if it fails
    }
    const ids = new Set(checking.map((item) => item.id));
    setItems((current) => current.map((item) => {
      if (!ids.has(item.id) || item.status !== "checking") return item;
      const match = matches[item.file.name];
      return match ? { ...item, status: "same_name", sameName: match } : { ...item, status: "waiting" };
    }));
  }

  function chooseNewVersion(item: UploadItem) {
    if (!item.sameName) return;
    patch(item.id, { status: "waiting", versionOf: item.sameName, sameName: undefined });
  }

  function chooseNewDocument(item: UploadItem) {
    patch(item.id, { status: "waiting", sameName: undefined, versionOf: undefined });
  }

  const startUpload = useCallback(async (item: UploadItem) => {
    startedRef.current.add(item.id);
    patch(item.id, { status: "uploading", progress: 0, error: undefined, warning: undefined, duplicateOf: undefined });
    try {
      const form = new FormData();
      form.append("file", item.file);
      if (item.versionOf) {
        form.append("change_summary", "Uploaded from the upload page");
        const response = await api.post<{ id: number; status: string; version_number: number }>(`/documents/${item.versionOf.id}/versions`, form, {
          headers: { "Content-Type": "multipart/form-data" },
          timeout: UPLOAD_TIMEOUT_MS,
          onUploadProgress: (event) => {
            if (event.total) patch(item.id, { progress: Math.round((event.loaded / event.total) * 100) });
          },
        });
        patch(item.id, { status: "processing", progress: 100, documentId: response.data.id, stage: `Saved as version ${response.data.version_number} · queued` });
        queryClient.invalidateQueries({ queryKey: ["documents"] });
        queryClient.invalidateQueries({ queryKey: ["document", response.data.id] });
        return;
      }
      const response = await api.post<{ id: number; status: string }>("/documents/upload", form, {
        params: item.allowDuplicate ? { allow_duplicate: true } : undefined,
        headers: { "Content-Type": "multipart/form-data" },
        timeout: UPLOAD_TIMEOUT_MS,
        onUploadProgress: (event) => {
          if (event.total) patch(item.id, { progress: Math.round((event.loaded / event.total) * 100) });
        },
      });
      patch(item.id, { status: "processing", progress: 100, documentId: response.data.id, stage: "Queued for processing" });
      queryClient.invalidateQueries({ queryKey: ["documents"] });
    } catch (error) {
      const body = getApiErrorBody<DuplicateUpload>(error);
      if (getApiStatus(error) === 409 && body?.code === "duplicate") {
        patch(item.id, { status: "duplicate", progress: 0, duplicateOf: { id: body.existing_document_id, filename: body.existing_filename } });
      } else {
        patch(item.id, { status: "failed", error: getApiError(error) });
      }
    }
  }, [patch, queryClient]);

  function uploadAnyway(item: UploadItem) {
    startedRef.current.delete(item.id);
    patch(item.id, { status: "waiting", allowDuplicate: true, duplicateOf: undefined });
  }

  // Upload automatically, a few files at a time.
  useEffect(() => {
    const active = items.filter((item) => item.status === "uploading").length;
    const ready = items.filter((item) => item.status === "waiting" && !startedRef.current.has(item.id));
    ready.slice(0, Math.max(MAX_PARALLEL_UPLOADS - active, 0)).forEach((item) => void startUpload(item));
  }, [items, startUpload]);

  // Follow server-side processing for every uploaded file that isn't finished.
  const processingIds = items
    .filter((item) => (item.status === "processing" || item.indexing) && item.documentId)
    .map((item) => item.documentId)
    .join(",");

  useEffect(() => {
    if (!processingIds) return;
    const ids = processingIds.split(",").map(Number);
    let cancelled = false;
    const poll = async () => {
      const results = await Promise.allSettled(ids.map((id) => api.get<StatusResponse>(`/documents/${id}/status`)));
      if (cancelled) return;
      setItems((current) => current.map((item) => {
        if ((item.status !== "processing" && !item.indexing) || !item.documentId) return item;
        const result = results[ids.indexOf(item.documentId)];
        if (!result || result.status !== "fulfilled") return item;
        return applyServerStatus(item, result.value.data);
      }));
      const finished = results.some(
        (result) => result.status === "fulfilled" && result.value.data.status !== "queued" && result.value.data.status !== "processing",
      );
      if (finished) queryClient.invalidateQueries({ queryKey: ["documents"] });
    };
    const timer = window.setInterval(() => void poll(), POLL_INTERVAL_MS);
    void poll();
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [processingIds, queryClient]);

  async function retry(item: UploadItem) {
    if (item.documentId) {
      // Stored already: re-run processing instead of uploading a duplicate.
      patch(item.id, { status: "processing", error: undefined, warning: undefined, stage: "Queued for processing" });
      try {
        await api.post(`/documents/${item.documentId}/reprocess`);
      } catch (error) {
        patch(item.id, { status: "failed", error: getApiError(error) });
      }
      return;
    }
    if (validate(item.file)) return;
    startedRef.current.delete(item.id);
    patch(item.id, { status: "waiting", progress: 0, error: undefined });
  }

  const counts = {
    total: items.length,
    done: items.filter((item) => item.status === "ready" || item.status === "partial").length,
    busy: items.filter((item) => ["checking", "waiting", "uploading", "processing"].includes(item.status)).length,
    sameName: items.filter((item) => item.status === "same_name").length,
    failed: items.filter((item) => item.status === "failed").length,
    duplicates: items.filter((item) => item.status === "duplicate").length,
  };

  return (
    <div className="page-shell">
      <PageHeader icon={Upload} eyebrow="Ingestion" title="Upload documents" description="Add files to your organization's knowledge base." />
      <div
        onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => { event.preventDefault(); setDragging(false); addFiles(event.dataTransfer.files); }}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); inputRef.current?.click(); } }}
        role="button"
        tabIndex={0}
        aria-label="Choose files to upload"
        className={`group relative flex min-h-72 cursor-pointer flex-col items-center justify-center overflow-hidden rounded-3xl border-2 border-dashed p-8 text-center transition-all duration-300 ${dragging ? "scale-[1.01] border-brand-400 bg-brand-500/[0.06] shadow-glow-lg" : "border-slate-300/80 bg-white/60 hover:border-brand-300 hover:bg-white/80 dark:border-white/10 dark:bg-white/[0.02] dark:hover:border-brand-400/40"}`}
      >
        <div aria-hidden="true" className={`pointer-events-none absolute inset-0 transition-opacity duration-500 ${dragging ? "opacity-100" : "opacity-0 group-hover:opacity-60"}`}>
          <div className="absolute left-1/4 top-0 h-40 w-40 animate-aurora rounded-full bg-brand-500/20 blur-3xl" />
          <div className="absolute bottom-0 right-1/4 h-40 w-40 animate-aurora-slow rounded-full bg-cyan-400/20 blur-3xl" />
        </div>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPTED_EXTENSIONS.join(",")}
          className="hidden"
          onChange={(event) => { addFiles(event.target.files); event.target.value = ""; }}
        />
        <div className="relative">
          <span className={`absolute inset-0 rounded-2xl bg-brand-500/30 ${dragging ? "animate-pulse-ring" : ""}`} />
          <div className={`relative flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-br from-brand-500 via-violet-500 to-cyan-400 text-white shadow-glow-lg transition-transform duration-300 ${dragging ? "-translate-y-1 scale-110" : "group-hover:-translate-y-1"}`}>
            <UploadCloud className="h-8 w-8" />
          </div>
        </div>
        <p className="relative mt-5 text-lg font-semibold">{dragging ? "Release to add files" : "Drop files here or browse"}</p>
        <p className="relative mt-1 text-sm text-slate-500 dark:text-zinc-400">Select as many files as you like · up to 100 MB each · they upload automatically</p>
        <div className="relative mt-5 flex flex-wrap justify-center gap-2">
          {["sample.pdf", "sample.docx", "sample.pptx", "sample.xlsx", "sample.csv", "sample.html", "sample.json", "sample.png"].map((name) => <span key={name} className="scale-90"><FileIcon filename={name} size="sm" /></span>)}
        </div>
        <div className="relative mt-4 flex flex-wrap justify-center gap-x-4 gap-y-1 text-[11px] text-slate-500 dark:text-zinc-500">
          {TYPE_GROUPS.map((group) => <span key={group.label}><span className="font-semibold text-slate-600 dark:text-zinc-400">{group.label}:</span> {group.items}</span>)}
        </div>
      </div>

      <div className="mt-4 flex flex-wrap items-center justify-center gap-2 sm:justify-start">
        <input
          ref={cameraRef}
          type="file"
          accept="image/*"
          capture="environment"
          className="hidden"
          aria-hidden="true"
          tabIndex={-1}
          onChange={(event) => { addFiles(renamePhotos(event.target.files)); event.target.value = ""; }}
        />
        <button type="button" onClick={() => cameraRef.current?.click()} className="secondary-button">
          <Camera className="h-4 w-4 text-brand-500" />Take a photo
        </button>
        <span className="text-xs text-slate-500 dark:text-zinc-400">On a phone, photograph a page or whiteboard: the text is read with OCR.</span>
      </div>

      <div className="mt-6">
        <UrlImportBox />
      </div>

      {items.length > 0 && (
        <section className="surface-card mt-6 animate-fade-up overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4 dark:border-white/[0.06]">
            <div>
              <p className="font-semibold">Upload queue</p>
              <p className="muted">
                {counts.done} of {counts.total} ready
                {counts.busy > 0 && ` · ${counts.busy} in progress`}
                {counts.failed > 0 && ` · ${counts.failed} failed`}
                {counts.duplicates > 0 && ` · ${counts.duplicates} already uploaded`}
                {counts.sameName > 0 && ` · ${counts.sameName} waiting for your choice`}
              </p>
            </div>
            <div className="flex gap-2">
              {counts.done > 0 && <Link href="/documents" className="secondary-button h-9">View documents</Link>}
              {items.some((item) => item.status === "ready" || item.status === "partial") && (
                <button onClick={() => setItems((current) => current.filter((item) => item.status !== "ready" && item.status !== "partial"))} className="secondary-button h-9">
                  Clear finished
                </button>
              )}
            </div>
          </div>
          <div className="divide-y divide-slate-100 dark:divide-white/[0.05]">
            {items.map((item) => (
              <div key={item.id} className="relative flex animate-fade-in flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center">
                <FileIcon filename={item.file.name} />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{item.file.name}</p>
                  <p className="mt-0.5 text-xs text-slate-500">
                    {formatBytes(item.file.size)}
                    {item.status === "uploading" && ` · uploading ${item.progress}%`}
                    {item.status === "processing" && item.stage && ` · ${item.stage}`}
                    {item.status === "waiting" && (item.versionOf ? ` · will be saved as a new version of ${item.versionOf.filename}` : " · waiting to upload")}
                    {item.status === "checking" && " · checking…"}
                  </p>
                  {item.status === "ready" && item.indexing && (
                    <p className="mt-1 flex items-center gap-1.5 text-xs text-slate-500 dark:text-zinc-400">
                      <Loader2 className="h-3 w-3 animate-spin text-brand-500" />
                      Searchable now · finishing the AI search index in the background
                    </p>
                  )}
                  {(item.status === "uploading" || item.status === "processing") && (
                    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-white/[0.06]">
                      {item.status === "uploading" ? (
                        <div className="h-full rounded-full bg-gradient-to-r from-brand-500 to-cyan-400 transition-[width] duration-300" style={{ width: `${item.progress}%` }} />
                      ) : (
                        <div className="h-full w-full animate-shimmer bg-[linear-gradient(90deg,transparent,#6d5bf8,#22d3ee,transparent)] bg-[length:200%_100%]" />
                      )}
                    </div>
                  )}
                  {item.error && <p className="mt-1 text-xs text-red-500">{item.error}</p>}
                  {item.warning && <p className="mt-1 flex items-start gap-1 text-xs text-amber-600 dark:text-amber-300"><AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" />{item.warning}</p>}
                  {item.status === "same_name" && item.sameName && (
                    <p className="mt-1 flex items-start gap-1 text-xs text-brand-700 dark:text-brand-200">
                      <FileClock className="mt-px h-3.5 w-3.5 shrink-0" />
                      <span>
                        You already have <Link href={`/documents/${item.sameName.id}`} className="font-semibold underline underline-offset-2">{item.sameName.filename}</Link>.
                        {item.sameName.busy ? " It is still being processed, so a new version can be added once it finishes." : " Save this file as its new version, or keep both?"}
                      </span>
                    </p>
                  )}
                  {item.status === "duplicate" && item.duplicateOf && (
                    <p className="mt-1 flex items-start gap-1 text-xs text-amber-600 dark:text-amber-300">
                      <Copy className="mt-px h-3.5 w-3.5 shrink-0" />
                      <span>An identical file is already in your library as <Link href={`/documents/${item.duplicateOf.id}`} className="font-semibold underline underline-offset-2">{item.duplicateOf.filename}</Link>.</span>
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  {item.status === "ready" && <span className="badge badge-success animate-scale-in"><CheckCircle2 className="h-3.5 w-3.5" />Ready</span>}
                  {item.status === "partial" && <span className="badge badge-warning animate-scale-in"><AlertTriangle className="h-3.5 w-3.5" />Limited</span>}
                  {item.status === "uploading" && <span className="badge badge-info"><Loader2 className="h-3.5 w-3.5 animate-spin" />Uploading</span>}
                  {item.status === "processing" && <span className="badge badge-info"><Loader2 className="h-3.5 w-3.5 animate-spin" />Processing</span>}
                  {item.status === "waiting" && <span className="badge badge-neutral">Waiting</span>}
                  {item.status === "checking" && <span className="badge badge-neutral"><Loader2 className="h-3.5 w-3.5 animate-spin" />Checking</span>}
                  {item.status === "same_name" && item.sameName && (
                    <>
                      <button onClick={() => chooseNewVersion(item)} disabled={item.sameName.busy} className="primary-button h-9 disabled:opacity-50" title={`Save as new version of ${item.sameName.filename}`}>
                        <FileClock className="h-4 w-4" /><span className="max-w-48 truncate">Save as new version of {item.sameName.filename}</span>
                      </button>
                      <button onClick={() => chooseNewDocument(item)} className="secondary-button h-9">Keep both</button>
                    </>
                  )}
                  {item.status === "duplicate" && item.duplicateOf && (
                    <>
                      <Link href={`/documents/${item.duplicateOf.id}`} className="secondary-button h-9"><Eye className="h-4 w-4" />Open existing</Link>
                      <button onClick={() => uploadAnyway(item)} className="secondary-button h-9">Upload anyway</button>
                    </>
                  )}
                  {(item.status === "ready" || item.status === "partial") && item.documentId && (
                    <Link href={`/documents/${item.documentId}`} className="ghost-icon-button h-9 w-9" aria-label={`Open ${item.file.name}`} title="Open document"><Eye className="h-4 w-4" /></Link>
                  )}
                  {item.status === "failed" && !validate(item.file) && (
                    <button onClick={() => void retry(item)} className="secondary-button h-9"><RotateCcw className="h-4 w-4" />Retry</button>
                  )}
                  <button
                    onClick={() => setItems((current) => current.filter((entry) => entry.id !== item.id))}
                    disabled={item.status === "uploading"}
                    className="ghost-icon-button h-9 w-9 disabled:opacity-40"
                    aria-label={item.status === "processing" ? "Hide from queue (processing continues)" : "Remove file"}
                    title={item.status === "processing" ? "Hide from queue — processing continues on the server" : "Remove file"}
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

/** Camera photos are often all called "image.jpg": give each a distinct, dated name. */
function renamePhotos(files: FileList | null): FileList | null {
  if (!files || files.length === 0 || typeof DataTransfer === "undefined") return files;
  const stamp = new Date().toISOString().slice(0, 19).replace(/[T:]/g, "-");
  const transfer = new DataTransfer();
  Array.from(files).forEach((file, index) => {
    const extension = fileExtension(file.name) || (file.type === "image/png" ? ".png" : ".jpg");
    const name = `Photo ${stamp}${files.length > 1 ? `-${index + 1}` : ""}${extension}`;
    transfer.items.add(new File([file], name, { type: file.type, lastModified: file.lastModified }));
  });
  return transfer.files;
}
