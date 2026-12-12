"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Copy, Eye, Globe, Link2, Loader2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { api, getApiError, getApiErrorBody, getApiStatus, type DuplicateUpload } from "@/lib/api";
import { looksLikeWebUrl } from "@/lib/file-types";
import { toast } from "@/components/ui/toaster";

type ImportResult = { id: number; filename: string; status: string };

/** "Import from URL": the server fetches one public page (or file) and adds it as a document. */
export function UrlImportBox({ workspaceId, knowledgeBaseId }: { workspaceId?: number | null; knowledgeBaseId?: number | null }) {
  const queryClient = useQueryClient();
  const [url, setUrl] = useState("");
  const [imported, setImported] = useState<ImportResult[]>([]);
  const [duplicate, setDuplicate] = useState<DuplicateUpload | null>(null);
  const [error, setError] = useState("");

  const importUrl = useMutation({
    mutationFn: async (allowDuplicate: boolean) => (await api.post<ImportResult>("/connectors/import-url", {
      url: url.trim(),
      workspace_id: workspaceId ?? undefined,
      knowledge_base_id: knowledgeBaseId ?? undefined,
      allow_duplicate: allowDuplicate,
    }, { timeout: 90_000 })).data,
    onMutate: () => { setError(""); setDuplicate(null); },
    onSuccess: (result) => {
      setImported((current) => [result, ...current].slice(0, 5));
      setUrl("");
      toast.success("Page imported", { description: `${result.filename} is being processed.` });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
    onError: (caught) => {
      const body = getApiErrorBody<DuplicateUpload>(caught);
      if (getApiStatus(caught) === 409 && body?.code === "duplicate") setDuplicate(body);
      else setError(getApiError(caught));
    },
  });

  const valid = looksLikeWebUrl(url);
  return (
    <section className="surface-card p-5" aria-labelledby="url-import-title">
      <div className="flex items-start gap-3">
        <span className="icon-chip"><Globe className="h-5 w-5" /></span>
        <div className="min-w-0">
          <h2 id="url-import-title" className="font-semibold">Import from URL</h2>
          <p className="muted">Add a public web page (or a PDF, Word or text file on the web). To follow a whole site on a schedule, use a <Link href="/connectors" className="font-medium text-brand-600 underline-offset-2 hover:underline dark:text-brand-300">website connector</Link>.</p>
        </div>
      </div>
      <form
        className="mt-4 flex flex-col gap-2 sm:flex-row"
        onSubmit={(event) => { event.preventDefault(); if (valid && !importUrl.isPending) importUrl.mutate(false); }}
      >
        <label className="sr-only" htmlFor="import-url">Web page address</label>
        <div className="relative flex-1">
          <Link2 className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input
            id="import-url"
            type="url"
            inputMode="url"
            value={url}
            onChange={(event) => { setUrl(event.target.value); setError(""); }}
            className="field h-11 pl-10"
            placeholder="https://example.com/handbook/leave-policy"
            maxLength={2000}
            autoComplete="url"
          />
        </div>
        <button type="submit" disabled={!valid || importUrl.isPending} className="primary-button h-11 shrink-0">
          {importUrl.isPending ? <><Loader2 className="h-4 w-4 animate-spin" />Importing…</> : "Import page"}
        </button>
      </form>
      {url && !valid && <p className="mt-2 text-xs text-slate-500">Enter a full address starting with http:// or https://</p>}
      {error && <div role="alert" className="alert-error mt-3 text-sm">{error}</div>}
      {duplicate && (
        <div role="status" className="alert-warning mt-3 flex flex-wrap items-center gap-2 text-sm">
          <Copy className="h-4 w-4 shrink-0" />
          <span className="flex-1">This page is identical to <Link href={`/documents/${duplicate.existing_document_id}`} className="font-semibold underline underline-offset-2">{duplicate.existing_filename}</Link>, which is already in your library.</span>
          <button type="button" onClick={() => importUrl.mutate(true)} className="secondary-button h-8">Import anyway</button>
        </div>
      )}
      {imported.length > 0 && (
        <ul className="mt-4 divide-y divide-slate-100 rounded-xl border border-slate-100 dark:divide-white/[0.05] dark:border-white/[0.06]">
          {imported.map((item) => (
            <li key={item.id} className="flex items-center gap-3 px-3 py-2 text-sm">
              <Globe className="h-4 w-4 shrink-0 text-brand-500" />
              <span className="min-w-0 flex-1 truncate">{item.filename}</span>
              <span className="badge badge-info">Processing</span>
              <Link href={`/documents/${item.id}`} className="ghost-icon-button h-8 w-8" aria-label={`Open ${item.filename}`} title="Open document"><Eye className="h-4 w-4" /></Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
