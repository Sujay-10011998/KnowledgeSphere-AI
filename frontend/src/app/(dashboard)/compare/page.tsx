"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeftRight, FileUp, GitCompare, Loader2, Plus, Square, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, getApiError, type DocumentItem } from "@/lib/api";
import { MAX_COMPARE_DOCUMENTS, type CompareMode, type ComparisonResult } from "@/lib/compare";
import type { RagSource, RetrievalInfo } from "@/lib/rag";
import { postEventStream, StreamError } from "@/lib/sse";
import { cn } from "@/lib/utils";
import { ComparisonHistory } from "@/components/compare/comparison-history";
import { ComparisonResultView } from "@/components/compare/comparison-result";
import { SameFilesPopup } from "@/components/compare/same-files-popup";
import { FileIcon } from "@/components/ui/file-icon";
import { PageHeader } from "@/components/ui/page-header";

type Live = {
  result: ComparisonResult;
  answer: string;
  sources: RagSource[];
  retrieval?: RetrievalInfo;
  streaming: boolean;
};

const MODES: { key: CompareMode; label: string; hint: string }[] = [
  { key: "auto", label: "Auto", hint: "Detect whether these are versions of one document" },
  { key: "versions", label: "Versions", hint: "Show what changed from the first to the second" },
  { key: "topics", label: "Different documents", hint: "Compare what they cover" },
];

export default function ComparePage() {
  const queryClient = useQueryClient();
  const [slots, setSlots] = useState<string[]>(["", ""]);
  const [file, setFile] = useState<File | null>(null);
  const [useFile, setUseFile] = useState(false);
  const [focus, setFocus] = useState("");
  const [mode, setMode] = useState<CompareMode>("auto");
  const [live, setLive] = useState<Live | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [savedId, setSavedId] = useState<number | null>(null);
  const [same, setSame] = useState<{ nonce: number; names?: string[] } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const saved = Number(params.get("saved"));
    if (saved > 0) setSavedId(saved);
    const ids = (params.get("ids") ?? "").split(",").filter(Boolean).slice(0, MAX_COMPARE_DOCUMENTS);
    const unique = Array.from(new Set(ids));
    if (unique.length) setSlots(unique.length >= 2 ? unique : [unique[0], ""]);
    else if (params.get("left") || params.get("right")) setSlots([params.get("left") ?? "", params.get("right") ?? ""]);
    return () => abort.current?.abort();
  }, []);

  const documents = useQuery({
    queryKey: ["documents", "compare-options"],
    queryFn: async () => (await api.get<DocumentItem[]>("/documents/", { params: { sort: "filename", order: "asc", limit: 500 } })).data,
  });
  const saved = useQuery({
    queryKey: ["comparisons", "saved", savedId],
    queryFn: async () => (await api.get<ComparisonResult>(`/comparison/saved/${savedId}`)).data,
    enabled: savedId !== null && live === null,
  });

  const options = (documents.data ?? []).filter((item) => item.status !== "failed");
  const byId = (id: string) => options.find((item) => String(item.id) === id);
  const showSame = useCallback((names?: string[]) => setSame({ nonce: Date.now(), names }), []);
  const closeSame = useCallback(() => setSame(null), []);

  const activeSlots = useFile ? slots.slice(0, 1) : slots;
  const chosen = activeSlots.filter(Boolean);
  const ready = useFile ? Boolean(slots[0] && file) : chosen.length >= 2 && new Set(chosen).size === chosen.length;
  const running = live?.streaming ?? false;

  function setSlot(index: number, value: string) {
    if (value && slots.some((other, position) => position !== index && other === value && (!useFile || position === 0))) {
      // Same document picked twice: refuse it and explain.
      const name = byId(value)?.filename;
      showSame(name ? [name] : undefined);
      return;
    }
    setSlots((current) => current.map((item, position) => (position === index ? value : item)));
  }

  function pickFile(next: File | null) {
    if (!next) return;
    const first = byId(slots[0]);
    if (first && first.filename === next.name && first.size_bytes === next.size) {
      showSame([first.filename]);
      return;
    }
    setFile(next);
  }

  function reset() {
    abort.current?.abort();
    setLive(null);
    setError(null);
    setSavedId(null);
    window.history.replaceState(null, "", window.location.pathname);
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (running) return;
    if (!useFile && new Set(chosen).size !== chosen.length) {
      showSame();
      return;
    }
    if (!ready) return;
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    setError(null);
    setSavedId(null);
    setLive(null);
    const ids = chosen.map(Number);
    if (!useFile) window.history.replaceState(null, "", `?ids=${ids.join(",")}`);

    let body: unknown;
    let path: string;
    if (useFile && file) {
      const form = new FormData();
      form.append("file", file);
      form.append("document_id", slots[0]);
      form.append("mode", mode);
      if (focus.trim()) form.append("focus", focus.trim());
      body = form;
      path = "/comparison/file/stream";
    } else {
      body = { document_ids: ids, focus: focus.trim() || undefined, mode };
      path = "/comparison/stream";
    }

    try {
      await postEventStream(path, body, ({ event, data }) => {
        const payload = JSON.parse(data);
        if (event === "analysis") {
          setLive({ result: payload, answer: "", sources: [], streaming: true });
        } else if (event === "meta") {
          setLive((current) => current && { ...current, sources: payload.sources ?? [], retrieval: payload.retrieval });
        } else if (event === "token") {
          setLive((current) => current && { ...current, answer: current.answer + payload.text });
        } else if (event === "done") {
          setLive({ result: payload, answer: payload.answer, sources: payload.sources ?? [], retrieval: payload.retrieval, streaming: false });
          setSavedId(payload.id);
          window.history.replaceState(null, "", `?saved=${payload.id}`);
          queryClient.invalidateQueries({ queryKey: ["comparisons", "saved"] });
        } else if (event === "error") {
          setError(payload.detail ?? "The comparison could not be completed.");
          setLive((current) => current && { ...current, streaming: false });
        }
      }, controller.signal);
    } catch (caught) {
      if (controller.signal.aborted) return;
      if (caught instanceof StreamError && caught.code === "same_documents") {
        showSame();
        setLive(null);
        return;
      }
      setError(caught instanceof Error ? caught.message : getApiError(caught));
      setLive((current) => current && { ...current, streaming: false });
    }
  }

  function stop() {
    abort.current?.abort();
    setLive((current) => current && { ...current, streaming: false });
  }

  const picker = (index: number, label: string) => {
    const value = slots[index] ?? "";
    const selected = byId(value);
    return (
      <div key={index} className="surface-card flex min-w-0 flex-1 items-center gap-3 p-4">
        {selected ? <FileIcon filename={selected.filename} /> : <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border-2 border-dashed border-slate-200 text-slate-300 dark:border-white/10">?</span>}
        <label className="min-w-0 flex-1 text-xs font-medium text-slate-500">
          {label}
          <select value={value} onChange={(event) => setSlot(index, event.target.value)} className="field mt-1 text-sm text-slate-900" disabled={documents.isLoading || running}>
            <option value="">{documents.isLoading ? "Loading documents…" : "Choose a document"}</option>
            {options.map((item) => <option key={item.id} value={item.id}>{item.filename}</option>)}
          </select>
        </label>
        {index >= 2 && (
          <button type="button" onClick={() => setSlots((current) => current.filter((_, position) => position !== index))} className="ghost-icon-button shrink-0" aria-label={`Remove ${label.toLowerCase()}`}>
            <X className="h-4 w-4" />
          </button>
        )}
      </div>
    );
  };

  const filePicker = (
    <div className="surface-card flex min-w-0 flex-1 items-center gap-3 p-4">
      {file ? <FileIcon filename={file.name} /> : <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border-2 border-dashed border-slate-200 text-slate-300 dark:border-white/10"><FileUp className="h-5 w-5" /></span>}
      <div className="min-w-0 flex-1 text-xs font-medium text-slate-500">
        File from your computer <span className="font-normal">(not uploaded to documents)</span>
        <div className="mt-1 flex items-center gap-2">
          <button type="button" onClick={() => fileInput.current?.click()} className="secondary-button h-10 min-w-0 flex-1 justify-start truncate text-sm" disabled={running}>
            <span className="truncate">{file ? file.name : "Choose a file…"}</span>
          </button>
          {file && <button type="button" onClick={() => setFile(null)} className="ghost-icon-button shrink-0" aria-label="Remove file"><X className="h-4 w-4" /></button>}
        </div>
        <input ref={fileInput} type="file" className="hidden" data-testid="compare-file-input" onChange={(event) => { pickFile(event.target.files?.[0] ?? null); event.target.value = ""; }} />
      </div>
    </div>
  );

  const shown: Live | null = live ?? (saved.data ? { result: saved.data, answer: saved.data.answer ?? "", sources: saved.data.sources ?? [], streaming: false } : null);
  const labels = ["First document", "Second document", "Third document", "Fourth document", "Fifth document"];

  return (
    <div className="page-shell">
      <PageHeader icon={GitCompare} eyebrow="Analysis" title="Compare documents" description="Exact changes, matched sections, key values and an AI explanation — for two versions of a document or up to five different ones." />
      {documents.isError && <div className="alert-error mb-4">{getApiError(documents.error)}</div>}

      <form onSubmit={submit} className="space-y-3">
        <div className="flex flex-col items-stretch gap-3 md:flex-row md:items-center">
          {picker(0, labels[0])}
          {(useFile || slots.length === 2) && (
            <button
              type="button"
              onClick={() => (useFile ? undefined : setSlots(([a, b]) => [b, a]))}
              disabled={useFile || running}
              className="secondary-button h-10 w-10 shrink-0 self-center px-0"
              aria-label="Swap documents" title="Swap"
            >
              <ArrowLeftRight className="h-4 w-4" />
            </button>
          )}
          {useFile ? filePicker : picker(1, labels[1])}
        </div>
        {!useFile && slots.length > 2 && (
          <div className="grid gap-3 md:grid-cols-3">{slots.slice(2).map((_, offset) => picker(offset + 2, labels[offset + 2]))}</div>
        )}

        <div className="flex flex-wrap items-center gap-2 text-sm">
          {!useFile && slots.length < MAX_COMPARE_DOCUMENTS && (
            <button type="button" onClick={() => setSlots((current) => [...current, ""])} className="secondary-button h-9" disabled={running}>
              <Plus className="h-4 w-4" />Add document
            </button>
          )}
          <button type="button" onClick={() => { setUseFile((value) => !value); setFile(null); }} className="secondary-button h-9" aria-pressed={useFile} disabled={running}>
            <FileUp className="h-4 w-4" />{useFile ? "Compare with a document instead" : "Compare with a file from my computer"}
          </button>
          <div className="ml-auto flex rounded-xl border border-slate-200 p-0.5 dark:border-white/10" role="radiogroup" aria-label="Comparison type">
            {MODES.map((item) => (
              <button
                key={item.key}
                type="button"
                role="radio"
                aria-checked={mode === item.key}
                title={item.hint}
                onClick={() => setMode(item.key)}
                disabled={running || (item.key === "versions" && !useFile && chosen.length > 2)}
                className={cn(
                  "rounded-lg px-3 py-1.5 text-xs font-medium transition-colors disabled:opacity-40",
                  mode === item.key ? "bg-brand-500 text-white" : "text-slate-600 hover:bg-slate-50 dark:text-zinc-400 dark:hover:bg-white/5",
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex flex-col gap-2 sm:flex-row">
          <input value={focus} onChange={(event) => setFocus(event.target.value)} maxLength={500} className="field h-11" placeholder="Optional focus, e.g. pricing, termination clauses, security requirements" aria-label="Comparison focus" />
          {running ? (
            <button type="button" onClick={stop} className="secondary-button h-11 shrink-0 px-5"><Square className="h-4 w-4" />Stop</button>
          ) : (
            <button disabled={!ready} className="primary-button h-11 shrink-0 px-5">
              <GitCompare className="h-4 w-4" />Compare{!useFile && chosen.length > 2 ? ` ${chosen.length}` : ""}
            </button>
          )}
        </div>
        {options.length > 0 && options.length < 2 && !useFile && (
          <p className="muted">You need at least two documents. <Link href="/upload" className="text-brand-600 hover:underline dark:text-brand-300">Upload another</Link>, or compare with a file from your computer.</p>
        )}
      </form>

      {error && <div className="alert-error mt-6">{error}</div>}
      {running && !live?.result && (
        <div className="mt-6 space-y-3" aria-label="Comparing"><div className="skeleton h-24" /><div className="skeleton h-64" /></div>
      )}
      {!live && savedId !== null && saved.isLoading && (
        <div className="mt-6 flex items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" />Opening saved comparison…</div>
      )}
      {!live && saved.isError && <div className="alert-error mt-6">{getApiError(saved.error)}</div>}
      {shown && (
        <>
          {(savedId !== null || shown.result.id) && !shown.streaming && (
            <div className="mt-6 flex justify-end">
              <button onClick={reset} className="text-sm text-brand-600 hover:underline dark:text-brand-300">New comparison</button>
            </div>
          )}
          <ComparisonResultView
            result={shown.result}
            streaming={shown.streaming}
            streamedAnswer={shown.answer}
            streamedSources={shown.sources}
            streamedRetrieval={shown.retrieval}
            onUpdated={(result) => {
              if (live) setLive({ ...live, result });
              else queryClient.setQueryData(["comparisons", "saved", savedId], result);
            }}
          />
        </>
      )}

      <ComparisonHistory
        activeId={savedId ?? undefined}
        onOpen={(id) => {
          abort.current?.abort();
          setLive(null);
          setError(null);
          setSavedId(id);
          window.history.replaceState(null, "", `?saved=${id}`);
          window.scrollTo({ top: 0, behavior: "smooth" });
        }}
        onDeleted={(id) => { if (id === savedId) reset(); }}
      />

      {same && <SameFilesPopup nonce={same.nonce} names={same.names} onClose={closeSame} />}
    </div>
  );
}
