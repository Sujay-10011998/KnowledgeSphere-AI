"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, FileText, Image as ImageIcon, Loader2, Minus, Plus, ScanText } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, getApiError, type DocumentChunkItem, type DocumentDetail, type HighlightRect } from "@/lib/api";
import { mediaKind } from "@/lib/file-types";
import { sentenceParts } from "@/lib/rag";
import { cn } from "@/lib/utils";

export type ViewerTarget = { page: number | null; chunk: number | null; nonce: number; /** The cited sentence, marked more strongly than its passage. */ sentence?: string | null };

const ZOOMS = [0.75, 1, 1.25, 1.5, 2];

/** All indexed passages of a document (used by the text view and to find a cited passage's text). */
export function useDocumentChunks(documentId: number, enabled = true) {
  return useQuery({
    queryKey: ["document", documentId, "chunks"],
    queryFn: async () => (await api.get<DocumentChunkItem[]>(`/documents/${documentId}/chunks`, { params: { limit: 1000 } })).data,
    enabled,
    staleTime: 5 * 60_000,
  });
}

/** A PDF page (or image) as an object URL fetched with the user's token. */
function usePageImage(documentId: number, page: number, dpi: number, enabled: boolean) {
  const query = useQuery({
    queryKey: ["document", documentId, "page", page, dpi],
    queryFn: async () => (await api.get<Blob>(`/documents/${documentId}/pages/${page}/image`, { params: { dpi }, responseType: "blob", timeout: 60_000 })).data,
    enabled,
    staleTime: 10 * 60_000,
  });
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!query.data) return;
    const objectUrl = URL.createObjectURL(query.data);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [query.data]);
  return { ...query, url };
}

export function DocumentViewer({ document, target }: { document: DocumentDetail; target: ViewerTarget }) {
  const visual = document.viewer !== "text" && document.file_available;
  const [mode, setMode] = useState<"visual" | "text">(visual ? "visual" : "text");
  const pageCount = document.page_count ?? 1;
  const [page, setPage] = useState(() => Math.min(Math.max(target.page ?? 1, 1), pageCount));
  const chunks = useDocumentChunks(document.id);

  // Follow new targets (a citation clicked on this page, or the URL).
  useEffect(() => {
    if (target.page) setPage(Math.min(Math.max(target.page, 1), pageCount));
    if (target.chunk !== null && !target.page) setMode("text");
  }, [target, pageCount]);

  const targetChunk = useMemo(
    () => (target.chunk === null ? undefined : chunks.data?.find((item) => item.chunk_index === target.chunk)),
    [chunks.data, target.chunk],
  );

  return (
    <div className="surface-card flex min-h-[70vh] flex-col overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 px-3 py-2 dark:border-white/[0.06]">
        <div className="flex rounded-lg bg-slate-100 p-0.5 dark:bg-white/[0.05]" role="tablist" aria-label="Viewer mode">
          {visual && (
            <button role="tab" aria-selected={mode === "visual"} onClick={() => setMode("visual")} className={cn("flex h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition", mode === "visual" ? "bg-white shadow-sm dark:bg-white/10" : "text-slate-500")}>
              {document.viewer === "pdf" ? <FileText className="h-3.5 w-3.5" /> : <ImageIcon className="h-3.5 w-3.5" />}{document.viewer === "pdf" ? "Pages" : "Image"}
            </button>
          )}
          <button role="tab" aria-selected={mode === "text"} onClick={() => setMode("text")} className={cn("flex h-8 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition", mode === "text" ? "bg-white shadow-sm dark:bg-white/10" : "text-slate-500")}>
            <ScanText className="h-3.5 w-3.5" />Extracted text
          </button>
        </div>
        {mode === "visual" && document.viewer === "pdf" && pageCount > 1 && (
          <div className="ml-auto flex items-center gap-1">
            <button onClick={() => setPage((value) => Math.max(1, value - 1))} disabled={page <= 1} className="ghost-icon-button disabled:opacity-40" aria-label="Previous page"><ChevronLeft className="h-4 w-4" /></button>
            <label className="flex items-center gap-1 text-xs text-slate-500">
              Page
              <input
                type="number"
                min={1}
                max={pageCount}
                value={page}
                onChange={(event) => { const value = Number(event.target.value); if (value >= 1 && value <= pageCount) setPage(value); }}
                className="field h-8 w-14 px-1.5 text-center text-xs"
                aria-label="Page number"
              />
              of {pageCount}
            </label>
            <button onClick={() => setPage((value) => Math.min(pageCount, value + 1))} disabled={page >= pageCount} className="ghost-icon-button disabled:opacity-40" aria-label="Next page"><ChevronRight className="h-4 w-4" /></button>
          </div>
        )}
      </div>
      <div className="flex-1 overflow-auto bg-slate-100/60 dark:bg-black/20">
        {mode === "visual" ? (
          <PageView
            documentId={document.id}
            page={page}
            kind={document.viewer}
            highlightText={targetChunk && (targetChunk.page_number === page || document.viewer === "image") ? targetChunk.text : undefined}
            sentence={targetChunk && targetChunk.page_number === page ? target.sentence : undefined}
          />
        ) : (
          <TextView chunks={chunks.data} loading={chunks.isLoading} error={chunks.isError ? getApiError(chunks.error) : ""} activeChunk={target.chunk} sentence={target.sentence} media={Boolean(mediaKind(document.filename))} nonce={target.nonce} fallbackText={document.extracted_text} />
        )}
      </div>
    </div>
  );
}

function PageView({ documentId, page, kind, highlightText, sentence }: { documentId: number; page: number; kind: DocumentDetail["viewer"]; highlightText?: string; sentence?: string | null }) {
  const [zoom, setZoom] = useState(1);
  const image = usePageImage(documentId, kind === "image" ? 1 : page, zoom > 1.25 ? 160 : 110, true);
  const highlights = useQuery({
    queryKey: ["document", documentId, "highlights", page, highlightText],
    queryFn: async () => (await api.post<{ rects: HighlightRect[]; matched_lines: number; total_lines: number }>(`/documents/${documentId}/pages/${page}/highlights`, { text: highlightText })).data,
    enabled: kind === "pdf" && Boolean(highlightText),
    staleTime: Infinity,
  });
  // The cited sentence, located separately so it stands out inside its passage.
  const sentenceRects = useQuery({
    queryKey: ["document", documentId, "highlights", page, "sentence", sentence],
    queryFn: async () => (await api.post<{ rects: HighlightRect[] }>(`/documents/${documentId}/pages/${page}/highlights`, { text: sentence })).data,
    enabled: kind === "pdf" && Boolean(sentence),
    staleTime: Infinity,
  });
  const firstRect = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (highlights.data?.rects.length) firstRect.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [highlights.data, image.url]);

  return (
    <div className="relative flex min-h-full flex-col items-center p-4">
      <div className="sticky top-0 z-10 mb-3 flex items-center gap-1 self-end rounded-lg border border-slate-200 bg-white/90 p-0.5 shadow-sm backdrop-blur dark:border-white/10 dark:bg-[#12141f]/90">
        <button onClick={() => setZoom((value) => ZOOMS[Math.max(0, ZOOMS.indexOf(value) - 1)])} disabled={zoom === ZOOMS[0]} className="ghost-icon-button h-7 w-7 disabled:opacity-40" aria-label="Zoom out"><Minus className="h-3.5 w-3.5" /></button>
        <span className="w-11 text-center text-[11px] font-medium tabular-nums">{Math.round(zoom * 100)}%</span>
        <button onClick={() => setZoom((value) => ZOOMS[Math.min(ZOOMS.length - 1, ZOOMS.indexOf(value) + 1)])} disabled={zoom === ZOOMS[ZOOMS.length - 1]} className="ghost-icon-button h-7 w-7 disabled:opacity-40" aria-label="Zoom in"><Plus className="h-3.5 w-3.5" /></button>
      </div>
      {image.isError && <div className="alert-error">{getApiError(image.error)}</div>}
      {!image.url && !image.isError && (
        <div className="flex h-[60vh] w-full max-w-3xl items-center justify-center rounded-lg bg-white shadow dark:bg-white/[0.04]" role="status">
          <Loader2 className="h-6 w-6 animate-spin text-brand-500" /><span className="sr-only">Loading page</span>
        </div>
      )}
      {image.url && (
        <div className="relative shadow-xl ring-1 ring-slate-900/5 transition-[width] duration-200" style={{ width: `min(${Math.round(zoom * 100)}%, ${Math.round(zoom * 900)}px)` }}>
          {/* eslint-disable-next-line @next/next/no-img-element -- authenticated blob URL, not optimizable */}
          <img src={image.url} alt={kind === "pdf" ? `Page ${page}` : "Document image"} className="block w-full bg-white" />
          {highlights.data?.rects.map((rect, index) => (
            <div
              key={`${rect.x}-${rect.y}-${index}`}
              ref={index === 0 ? firstRect : undefined}
              className="pointer-events-none absolute animate-fade-in rounded-[2px] bg-amber-300/45 mix-blend-multiply ring-1 ring-amber-500/50 dark:bg-amber-300/50"
              style={{ left: `${rect.x * 100}%`, top: `${rect.y * 100}%`, width: `${rect.w * 100}%`, height: `${rect.h * 100}%` }}
            />
          ))}
          {sentenceRects.data?.rects.map((rect, index) => (
            <div
              key={`s-${rect.x}-${rect.y}-${index}`}
              data-testid="sentence-highlight"
              className="pointer-events-none absolute animate-fade-in rounded-[2px] bg-orange-400/45 mix-blend-multiply ring-2 ring-orange-500/70"
              style={{ left: `${rect.x * 100}%`, top: `${rect.y * 100}%`, width: `${rect.w * 100}%`, height: `${rect.h * 100}%` }}
            />
          ))}
        </div>
      )}
      {highlightText && kind === "pdf" && highlights.data && highlights.data.rects.length === 0 && (
        <p className="alert-warning mt-3 max-w-xl">The cited passage couldn&apos;t be located on this page&apos;s text layer (it may come from OCR). See it highlighted under Extracted text.</p>
      )}
      {highlightText && kind === "image" && (
        <p className="mt-3 max-w-xl text-center text-xs text-slate-500">Text in images is read with OCR; the cited passage is highlighted under Extracted text.</p>
      )}
    </div>
  );
}

function TextView({ chunks, loading, error, activeChunk, sentence, media = false, nonce, fallbackText }: { chunks?: DocumentChunkItem[]; loading: boolean; error: string; activeChunk: number | null; sentence?: string | null; media?: boolean; nonce: number; fallbackText: string | null }) {
  const activeRef = useRef<HTMLElement>(null);
  useEffect(() => {
    activeRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [activeChunk, nonce, chunks]);

  if (loading) return <div className="space-y-3 p-5">{[1, 2, 3, 4].map((item) => <div key={item} className="skeleton h-20" />)}</div>;
  if (error) return <div className="alert-error m-4">{error}</div>;
  if (!chunks?.length) {
    return fallbackText
      ? <pre className="whitespace-pre-wrap p-6 font-sans text-sm leading-7 text-slate-700 dark:text-zinc-300">{fallbackText}</pre>
      : <p className="muted p-8 text-center">No text has been extracted from this document yet.</p>;
  }
  let lastPage: number | null = null;
  return (
    <div className="mx-auto max-w-3xl space-y-2 p-5">
      {chunks.map((chunk) => {
        const showPage = chunk.page_number !== null && chunk.page_number !== lastPage;
        lastPage = chunk.page_number;
        const active = chunk.chunk_index === activeChunk;
        return (
          <div key={chunk.id}>
            {showPage && <p className="mb-2 mt-5 text-[11px] font-semibold uppercase tracking-[0.14em] text-slate-400 first:mt-0">{media ? `From ${minuteLabel(chunk.page_number!)}` : `Page ${chunk.page_number}`}</p>}
            <section
              ref={active ? activeRef : undefined}
              aria-current={active ? "true" : undefined}
              className={cn(
                "whitespace-pre-line rounded-xl border px-4 py-3 text-sm leading-7 transition-all duration-500",
                active
                  ? "border-amber-300 bg-amber-50 text-slate-900 shadow-[0_0_0_4px_rgba(251,191,36,.15)] dark:border-amber-400/40 dark:bg-amber-400/10 dark:text-amber-50"
                  : "border-transparent bg-white/70 text-slate-700 dark:bg-white/[0.02] dark:text-zinc-300",
              )}
            >
              {active && sentence
                ? sentenceParts(chunk.text, sentence).map((part, index) => part.match
                  ? <mark key={index} className="rounded bg-orange-300/70 px-0.5 font-medium text-slate-900 dark:bg-orange-400/30 dark:text-orange-50">{part.text}</mark>
                  : <span key={index}>{part.text}</span>)
                : chunk.text}
            </section>
          </div>
        );
      })}
    </div>
  );
}

/** Transcripts store one "page" per minute of media: page N starts at minute N-1. */
function minuteLabel(page: number): string {
  const minutes = Math.max(0, page - 1);
  const hours = Math.floor(minutes / 60);
  const rest = String(minutes % 60).padStart(2, "0");
  return hours ? `${hours}:${rest}:00` : `${rest}:00`;
}
