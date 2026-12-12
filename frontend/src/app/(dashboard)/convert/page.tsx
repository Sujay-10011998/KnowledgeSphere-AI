"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, ArrowLeftRight, ArrowRight, CheckCircle2, Copy, Download, Eye, FilePlus2, Info,
  Loader2, RotateCcw, Sparkles, UploadCloud, X,
} from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import {
  api, downloadFromApi, getApiError, getApiErrorBody, getApiStatus,
  type ConversionCatalog, type ConversionResult, type ConversionSource, type DuplicateUpload,
} from "@/lib/api";
import { cn, formatBytes } from "@/lib/utils";
import { FileIcon } from "@/components/ui/file-icon";
import { PageHeader } from "@/components/ui/page-header";
import { toast } from "@/components/ui/toaster";

type Status = "idle" | "uploading" | "converting" | "done" | "failed";

type Item = {
  id: string;
  file: File;
  source?: ConversionSource;
  target: string;
  status: Status;
  progress: number;
  result?: ConversionResult;
  error?: string;
  /** Rejected before converting (type, size): retrying can't help. */
  blocked?: boolean;
  added?: { id: number } | { duplicateOf: { id: number; filename: string } };
  adding?: boolean;
};

const BUILT_IN = "Built-in converter";
const PARALLEL = 2;

function extensionOf(name: string) {
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot).toLowerCase() : "";
}

function sourceFor(catalog: ConversionCatalog | undefined, name: string) {
  const extension = extensionOf(name);
  for (const category of catalog?.categories ?? []) {
    const match = category.formats.find((format) => format.extensions.includes(extension));
    if (match) return match;
  }
  return undefined;
}

function firstAvailable(source: ConversionSource | undefined) {
  return source?.targets.find((target) => target.available)?.key ?? "";
}

export default function ConvertPage() {
  const queryClient = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [dragging, setDragging] = useState(false);
  const catalog = useQuery({
    queryKey: ["convert-formats"],
    queryFn: async () => (await api.get<ConversionCatalog>("/convert/formats")).data,
    staleTime: 5 * 60_000,
  });
  const maxMb = catalog.data?.max_size_mb ?? 50;

  const patch = (id: string, changes: Partial<Item>) =>
    setItems((current) => current.map((item) => (item.id === id ? { ...item, ...changes } : item)));

  function addFiles(files: FileList | File[] | null) {
    if (!files?.length) return;
    if (!catalog.data) {
      toast.info("Still loading the supported formats", { description: "Add the files again in a moment." });
      return;
    }
    const added = Array.from(files).map((file): Item => {
      const source = sourceFor(catalog.data, file.name);
      let error: string | undefined;
      if (!source) error = `${extensionOf(file.name).toUpperCase().slice(1) || "This"} files can't be converted.`;
      else if (file.size > maxMb * 1024 * 1024) error = `This file is larger than the ${maxMb} MB limit.`;
      else if (file.size === 0) error = "This file is empty.";
      return {
        id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
        file,
        source,
        target: firstAvailable(source),
        status: error ? "failed" : "idle",
        progress: 0,
        error,
        blocked: Boolean(error),
      };
    });
    setItems((current) => [...current, ...added]);
  }

  async function convertItem(item: Item) {
    if (!item.source || !item.target) return;
    patch(item.id, { status: "uploading", progress: 0, error: undefined, result: undefined, added: undefined });
    const form = new FormData();
    form.append("file", item.file);
    form.append("target", item.target);
    try {
      const response = await api.post<ConversionResult>("/convert", form, {
        // The client defaults to JSON, which would serialize the form instead of uploading it.
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 600_000,
        onUploadProgress: (event) => {
          if (!event.total) return;
          const progress = Math.round((event.loaded / event.total) * 100);
          patch(item.id, progress >= 100 ? { status: "converting", progress } : { progress });
        },
      });
      patch(item.id, { status: "done", result: response.data });
    } catch (error) {
      patch(item.id, { status: "failed", error: getApiError(error) });
    }
  }

  async function convertAll() {
    const queue = items.filter((item) => item.status === "idle" && item.target);
    const workers = Array.from({ length: Math.min(PARALLEL, queue.length) }, async () => {
      for (let next = queue.shift(); next; next = queue.shift()) await convertItem(next);
    });
    await Promise.all(workers);
  }

  async function download(item: Item) {
    if (!item.result) return;
    try {
      await downloadFromApi(`/convert/results/${item.result.id}/download`, item.result.filename);
    } catch (error) {
      if (getApiStatus(error) === 404) {
        patch(item.id, { status: "idle", result: undefined, error: "The converted file has expired. Convert it again." });
      } else {
        toast.error("Download failed", { description: getApiError(error) });
      }
    }
  }

  async function addToDocuments(item: Item, allowDuplicate = false) {
    if (!item.result) return;
    patch(item.id, { adding: true });
    try {
      const response = await api.post<{ id: number; filename: string }>(
        `/convert/results/${item.result.id}/documents`,
        null,
        { params: allowDuplicate ? { allow_duplicate: true } : undefined },
      );
      patch(item.id, { adding: false, added: { id: response.data.id } });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      toast.success("Added to your documents", { description: `${response.data.filename} is being processed for search and chat.` });
    } catch (error) {
      const body = getApiErrorBody<DuplicateUpload>(error);
      if (getApiStatus(error) === 409 && body?.code === "duplicate") {
        patch(item.id, { adding: false, added: { duplicateOf: { id: body.existing_document_id, filename: body.existing_filename } } });
      } else {
        patch(item.id, { adding: false });
        toast.error("Couldn't add the file", { description: getApiError(error) });
      }
    }
  }

  function discard(item: Item) {
    if (item.result) void api.delete(`/convert/results/${item.result.id}`).catch(() => undefined);
    setItems((current) => current.filter((entry) => entry.id !== item.id));
  }

  const idle = items.filter((item) => item.status === "idle" && item.target).length;
  const busy = items.some((item) => item.status === "uploading" || item.status === "converting");
  const done = items.filter((item) => item.status === "done").length;
  const retentionHours = Math.round((catalog.data?.retention_minutes ?? 120) / 60);

  return (
    <div className="page-shell">
      <PageHeader
        icon={ArrowLeftRight}
        eyebrow="Tools"
        title="Convert files"
        description="Convert documents, spreadsheets, presentations and images, then download the result or add it to your documents."
      />

      <div
        onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => { event.preventDefault(); setDragging(false); addFiles(event.dataTransfer.files); }}
        onClick={() => inputRef.current?.click()}
        onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); inputRef.current?.click(); } }}
        role="button"
        tabIndex={0}
        aria-label="Choose files to convert"
        className={cn(
          "group relative flex min-h-56 cursor-pointer flex-col items-center justify-center overflow-hidden rounded-3xl border-2 border-dashed p-6 text-center transition-all duration-300 sm:p-8",
          dragging
            ? "scale-[1.01] border-brand-400 bg-brand-500/[0.06] shadow-glow-lg"
            : "border-slate-300/80 bg-white/60 hover:border-brand-300 hover:bg-white/80 dark:border-white/10 dark:bg-white/[0.02] dark:hover:border-brand-400/40",
        )}
      >
        <div aria-hidden="true" className={cn("pointer-events-none absolute inset-0 transition-opacity duration-500", dragging ? "opacity-100" : "opacity-0 group-hover:opacity-60")}>
          <div className="absolute left-1/4 top-0 h-40 w-40 animate-aurora rounded-full bg-brand-500/20 blur-3xl" />
          <div className="absolute bottom-0 right-1/4 h-40 w-40 animate-aurora-slow rounded-full bg-cyan-400/20 blur-3xl" />
        </div>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={catalog.data?.accept}
          className="hidden"
          data-testid="convert-input"
          onChange={(event) => { addFiles(event.target.files); event.target.value = ""; }}
        />
        <div className={cn("relative flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-brand-500 via-violet-500 to-cyan-400 text-white shadow-glow-lg transition-transform duration-300", dragging ? "-translate-y-1 scale-110" : "group-hover:-translate-y-1")}>
          <UploadCloud className="h-7 w-7" />
        </div>
        <p className="relative mt-4 text-lg font-semibold">{dragging ? "Release to add files" : "Drop files here or browse"}</p>
        <p className="relative mt-1 max-w-xl text-sm text-slate-500 dark:text-zinc-400">
          PDF, Word, Excel, PowerPoint, OpenDocument, text, Markdown, HTML, CSV, JSON and images · up to {maxMb} MB each
        </p>
      </div>

      {items.length > 0 && (
        <section className="surface-card mt-6 animate-fade-up overflow-hidden" aria-label="Files to convert">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-4 py-4 sm:px-5 dark:border-white/[0.06]">
            <div>
              <p className="font-semibold">Your files</p>
              <p className="muted">
                {done} of {items.length} converted · results are kept for {retentionHours} {retentionHours === 1 ? "hour" : "hours"}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {idle > 1 && (
                <button onClick={() => void convertAll()} disabled={busy} className="primary-button h-9">
                  <Sparkles className="h-4 w-4" />Convert all ({idle})
                </button>
              )}
              <button onClick={() => { items.forEach((item) => item.result && void api.delete(`/convert/results/${item.result.id}`).catch(() => undefined)); setItems([]); }} disabled={busy} className="secondary-button h-9">
                Clear
              </button>
            </div>
          </div>
          <ul className="divide-y divide-slate-100 dark:divide-white/[0.05]">
            {items.map((item) => (
              <ConvertRow
                key={item.id}
                item={item}
                onTarget={(target) => patch(item.id, item.blocked ? { target } : { target, status: "idle", error: undefined, result: undefined, added: undefined })}
                onConvert={() => void convertItem(item)}
                onDownload={() => void download(item)}
                onAdd={(allowDuplicate) => void addToDocuments(item, allowDuplicate)}
                onRemove={() => discard(item)}
              />
            ))}
          </ul>
        </section>
      )}

      <SupportedConversions catalog={catalog.data} loading={catalog.isLoading} />
    </div>
  );
}

function ConvertRow({
  item, onTarget, onConvert, onDownload, onAdd, onRemove,
}: {
  item: Item;
  onTarget: (target: string) => void;
  onConvert: () => void;
  onDownload: () => void;
  onAdd: (allowDuplicate?: boolean) => void;
  onRemove: () => void;
}) {
  const working = item.status === "uploading" || item.status === "converting";
  const result = item.result;
  const exact = result && result.engine !== BUILT_IN;
  return (
    <li className="animate-fade-in px-4 py-4 sm:px-5">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="flex min-w-0 flex-1 items-center gap-3">
          <FileIcon filename={item.file.name} />
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium" title={item.file.name}>{item.file.name}</p>
            <p className="mt-0.5 text-xs text-slate-500">
              {formatBytes(item.file.size)}
              {item.source && ` · ${item.source.label}`}
              {item.status === "uploading" && ` · uploading ${item.progress}%`}
              {item.status === "converting" && " · converting…"}
            </p>
          </div>
        </div>

        {item.source && (
          <div className="flex flex-wrap items-center gap-2 sm:flex-nowrap">
            <ArrowRight aria-hidden="true" className="hidden h-4 w-4 shrink-0 text-slate-400 sm:block" />
            <label className="sr-only" htmlFor={`target-${item.id}`}>Convert {item.file.name} to</label>
            <select
              id={`target-${item.id}`}
              value={item.target}
              disabled={working}
              onChange={(event) => onTarget(event.target.value)}
              className="field h-9 w-full min-w-0 py-0 sm:w-56"
            >
              {item.source.targets.map((target) => (
                <option key={target.key} value={target.key} disabled={!target.available}>
                  {target.label}{!target.available ? " — needs LibreOffice" : ""}
                </option>
              ))}
            </select>
            {item.target && (item.status === "idle" || (item.status === "failed" && !item.blocked)) && (
              <button onClick={onConvert} className="primary-button h-9 shrink-0">
                {item.status === "failed" ? <><RotateCcw className="h-4 w-4" />Retry</> : <>Convert</>}
              </button>
            )}
            {working && <span className="badge badge-info shrink-0"><Loader2 className="h-3.5 w-3.5 animate-spin" />{item.status === "uploading" ? "Uploading" : "Converting"}</span>}
          </div>
        )}
        <button onClick={onRemove} disabled={working} className="ghost-icon-button hidden h-9 w-9 shrink-0 disabled:opacity-40 lg:inline-flex" aria-label={`Remove ${item.file.name}`} title="Remove">
          <X className="h-4 w-4" />
        </button>
      </div>

      {working && (
        <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-white/[0.06]">
          {item.status === "uploading" ? (
            <div className="h-full rounded-full bg-gradient-to-r from-brand-500 to-cyan-400 transition-[width] duration-300" style={{ width: `${item.progress}%` }} />
          ) : (
            <div className="h-full w-full animate-shimmer bg-[linear-gradient(90deg,transparent,#6d5bf8,#22d3ee,transparent)] bg-[length:200%_100%]" />
          )}
        </div>
      )}

      {item.source && !item.target && (
        <p className="mt-2 flex items-start gap-1.5 text-xs text-amber-700 dark:text-amber-300">
          <Info className="mt-px h-3.5 w-3.5 shrink-0" />
          Converting {item.source.key.toUpperCase()} files needs LibreOffice or Microsoft Office on the server. Ask your administrator to install LibreOffice.
        </p>
      )}

      {item.error && (
        <p role="alert" className="mt-2 flex items-start gap-1.5 text-xs text-red-500">
          <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" />{item.error}
        </p>
      )}

      {item.status === "done" && result && (
        <div className="mt-3 animate-scale-in rounded-2xl border border-emerald-200/70 bg-emerald-50/60 p-3 dark:border-emerald-400/15 dark:bg-emerald-500/[0.06]">
          <div className="flex flex-col gap-3 md:flex-row md:items-center">
            <div className="flex min-w-0 flex-1 items-center gap-3">
              <FileIcon filename={result.filename} size="sm" />
              <div className="min-w-0">
                <p className="flex min-w-0 items-center gap-2 text-sm font-medium">
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                  <span className="min-w-0 truncate" title={result.filename}>{result.filename}</span>
                </p>
                <p className="mt-0.5 text-xs text-slate-500 dark:text-zinc-400">
                  {formatBytes(result.size_bytes)}
                  {typeof result.seconds === "number" && ` · ${result.seconds < 1 ? "under a second" : `${result.seconds.toFixed(1)} s`}`}
                  {" · "}
                  <span className={cn("font-medium", exact ? "text-emerald-600 dark:text-emerald-300" : "text-slate-600 dark:text-zinc-300")}>
                    {exact ? `Exact copy (${result.engine})` : result.note ? "Simplified" : "Converted"}
                  </span>
                </p>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <button onClick={onDownload} className="primary-button h-9" aria-label={`Download ${result.filename}`}>
                <Download className="h-4 w-4" />Download
              </button>
              <AddButton item={item} onAdd={onAdd} />
            </div>
          </div>
          {result.note && (
            <p className="mt-2 flex items-start gap-1.5 text-xs text-slate-600 dark:text-zinc-400">
              <Info className="mt-px h-3.5 w-3.5 shrink-0 text-brand-500" />{result.note}
            </p>
          )}
          {item.added && "duplicateOf" in item.added && (
            <p className="mt-2 flex items-start gap-1.5 text-xs text-amber-700 dark:text-amber-300">
              <Copy className="mt-px h-3.5 w-3.5 shrink-0" />
              <span>
                An identical file is already in your documents as{" "}
                <Link href={`/documents/${item.added.duplicateOf.id}`} className="font-semibold underline underline-offset-2">{item.added.duplicateOf.filename}</Link>.{" "}
                <button onClick={() => onAdd(true)} className="font-semibold underline underline-offset-2">Add anyway</button>
              </span>
            </p>
          )}
        </div>
      )}

      <button onClick={onRemove} disabled={working} className="secondary-button mt-3 h-8 w-full text-xs disabled:opacity-40 lg:hidden" aria-label={`Remove ${item.file.name}`}>
        <X className="h-3.5 w-3.5" />Remove
      </button>
    </li>
  );
}

function AddButton({ item, onAdd }: { item: Item; onAdd: (allowDuplicate?: boolean) => void }) {
  const result = item.result;
  if (!result) return null;
  if (item.added && "id" in item.added) {
    return (
      <Link href={`/documents/${item.added.id}`} className="secondary-button h-9">
        <Eye className="h-4 w-4" />Open document
      </Link>
    );
  }
  if (!result.can_add_to_documents) {
    return (
      <span className="secondary-button h-9 cursor-not-allowed opacity-60" title={`${result.filename.split(".").pop()?.toUpperCase()} files can't be searched yet; download the file instead.`} aria-disabled="true">
        <FilePlus2 className="h-4 w-4" />Can&apos;t add this type
      </span>
    );
  }
  return (
    <button onClick={() => onAdd()} disabled={item.adding} className="secondary-button h-9" aria-label={`Add ${result.filename} to documents`}>
      {item.adding ? <Loader2 className="h-4 w-4 animate-spin" /> : <FilePlus2 className="h-4 w-4" />}Add to documents
    </button>
  );
}

function SupportedConversions({ catalog, loading }: { catalog?: ConversionCatalog; loading: boolean }) {
  return (
    <section className="surface-card mt-6 p-4 sm:p-5" aria-labelledby="supported-conversions">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 id="supported-conversions" className="font-semibold">Supported conversions</h2>
          <p className="muted mt-0.5">
            {catalog?.office_engine
              ? `Office formats are converted exactly with ${catalog.office_engine}. Everything else uses the built-in converter.`
              : "Install LibreOffice on the server for exact Word, Excel and PowerPoint conversions. Without it, files are rebuilt from their content."}
          </p>
        </div>
        <span className="flex items-center gap-3 text-[11px] text-slate-500 dark:text-zinc-400">
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-emerald-500" />Exact</span>
          <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-amber-400" />Simplified</span>
        </span>
      </div>
      {loading && <div className="skeleton mt-4 h-40 rounded-2xl" />}
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        {catalog?.categories?.map((category) => (
          <div key={category.key} className="min-w-0 rounded-2xl border border-slate-100 p-3 dark:border-white/[0.06]">
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-zinc-400">{category.label}</h3>
            <ul className="space-y-2">
              {category.formats.map((format) => (
                <li key={format.key} className="flex flex-wrap items-center gap-1.5 text-sm">
                  <span className="w-14 shrink-0 font-semibold">{format.key.toUpperCase()}</span>
                  <ArrowRight aria-hidden="true" className="h-3.5 w-3.5 text-slate-400" />
                  {format.targets.map((target) => (
                    <span
                      key={target.key}
                      title={!target.available ? "Needs LibreOffice or Microsoft Office on the server" : target.exact ? "Exact conversion" : "Simplified: content is kept, layout may differ"}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium",
                        !target.available
                          ? "border-slate-200 text-slate-400 line-through dark:border-white/10 dark:text-zinc-600"
                          : target.exact
                            ? "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-400/20 dark:bg-emerald-500/10 dark:text-emerald-300"
                            : "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-400/20 dark:bg-amber-500/10 dark:text-amber-300",
                      )}
                    >
                      {target.key.toUpperCase()}
                    </span>
                  ))}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}
