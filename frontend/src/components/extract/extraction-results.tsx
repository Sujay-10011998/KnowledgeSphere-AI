"use client";

import { AlertTriangle, Download, Loader2, Quote } from "lucide-react";
import Link from "next/link";
import { downloadFromApi, getApiError } from "@/lib/api";
import { sourceHref } from "@/lib/rag";
import { toast } from "@/components/ui/toaster";
import { FileIcon } from "@/components/ui/file-icon";
import { displayValue, type ExtractedValue, type Extraction } from "./types";

function ValueCell({ documentId, field, entry }: { documentId: number; field: string; entry?: ExtractedValue }) {
  const text = displayValue(entry?.value);
  if (!entry || !text) return <span className="text-slate-400" aria-label={`${field}: not found`}>—</span>;
  const href = sourceHref({ document_id: documentId, page_number: entry.page, chunk_index: entry.chunk_index });
  return (
    <div className="group relative">
      <span className="whitespace-pre-wrap break-words">{text}</span>
      {(entry.page || entry.quote) && (
        <Link
          href={href}
          className="ml-1 inline-flex items-center gap-0.5 whitespace-nowrap rounded px-1 text-[10px] font-medium text-brand-600 hover:bg-brand-500/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-400 dark:text-brand-300"
          aria-label={`Open the source of ${field}${entry.page ? ` on page ${entry.page}` : ""}${entry.quote ? `: “${entry.quote}”` : ""}`}
        >
          <Quote className="h-2.5 w-2.5" aria-hidden />{entry.page ? `p. ${entry.page}` : "source"}
        </Link>
      )}
      {entry.quote && (
        <div
          role="tooltip"
          className="pointer-events-none invisible absolute left-0 top-full z-20 mt-1 w-72 rounded-xl border border-slate-200 bg-white p-2.5 text-xs leading-5 text-slate-600 opacity-0 shadow-xl transition group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:opacity-100 dark:border-white/10 dark:bg-[#141622] dark:text-zinc-300"
        >
          “{entry.quote}”
          {entry.page && <span className="mt-1 block text-[10px] text-slate-400">Page {entry.page} · click to open</span>}
        </div>
      )}
    </div>
  );
}

export function ExtractionResults({ extraction }: { extraction: Extraction }) {
  const running = extraction.status === "running" || extraction.status === "queued";
  const total = extraction.document_ids.length;

  async function exportExcel() {
    try {
      await downloadFromApi(`/extractions/${extraction.id}/export.xlsx`, `${extraction.name}.xlsx`);
    } catch (error) {
      toast.error("Export failed", { description: getApiError(error) });
    }
  }

  return (
    <section className="surface-card mt-6 p-5" aria-labelledby="extraction-title">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h2 id="extraction-title" className="truncate font-semibold">{extraction.name}</h2>
          <p className="muted text-xs" aria-live="polite">
            {running ? (
              <span className="inline-flex items-center gap-1.5"><Loader2 className="h-3.5 w-3.5 animate-spin" />Reading document {Math.min(extraction.documents_done + 1, total)} of {total}…</span>
            ) : (
              `${extraction.fields.length} fields · ${total} document${total === 1 ? "" : "s"} · hover a value to see its quote`
            )}
          </p>
        </div>
        <button type="button" onClick={exportExcel} disabled={running || !extraction.rows.length} className="secondary-button h-9">
          <Download className="h-4 w-4" />Export to Excel
        </button>
      </div>

      {extraction.status === "failed" && <div className="alert-error mb-3">{extraction.error ?? "The extraction failed."}</div>}
      {extraction.status === "completed" && extraction.error && <div className="alert-warning mb-3">{extraction.error}</div>}

      <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-white/10">
        <table className="w-full border-collapse text-sm">
          <thead className="bg-slate-50 text-left text-xs dark:bg-white/[0.03]">
            <tr>
              <th scope="col" className="sticky left-0 z-10 min-w-48 border-b border-slate-200 bg-slate-50 px-3 py-2 font-semibold dark:border-white/10 dark:bg-[#181a24]">Document</th>
              {extraction.fields.map((field) => (
                <th key={field.name} scope="col" className="min-w-40 border-b border-slate-200 px-3 py-2 font-semibold dark:border-white/10" title={field.description || undefined}>
                  {field.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {extraction.rows.map((row) => (
              <tr key={row.document_id} className="border-b border-slate-100 align-top last:border-0 dark:border-white/[0.05]">
                <th scope="row" className="sticky left-0 z-10 bg-white px-3 py-2 text-left font-medium dark:bg-[#12141d]">
                  <Link href={`/documents/${row.document_id}`} className="flex items-center gap-2 hover:text-brand-600 dark:hover:text-brand-300">
                    <FileIcon filename={row.filename} size="sm" />
                    <span className="truncate">{row.filename}</span>
                  </Link>
                </th>
                {row.status === "failed" ? (
                  <td colSpan={extraction.fields.length} className="px-3 py-2 text-xs text-red-600 dark:text-red-400">
                    <span className="inline-flex items-center gap-1.5"><AlertTriangle className="h-3.5 w-3.5" />{row.error ?? "Not extracted"}</span>
                  </td>
                ) : (
                  extraction.fields.map((field) => (
                    <td key={field.name} className="px-3 py-2 text-xs">
                      <ValueCell documentId={row.document_id} field={field.name} entry={row.values[field.name]} />
                    </td>
                  ))
                )}
              </tr>
            ))}
            {running && (
              <tr>
                <td colSpan={extraction.fields.length + 1} className="px-3 py-3"><div className="skeleton h-6" /></td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
