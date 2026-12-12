"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Download, FileDiff, Hash, Layers, Link2, Loader2, Share2, Sparkles, Users } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, filenameFromDisposition, getApiError } from "@/lib/api";
import { sourcesFromCitations, type RagSource, type RetrievalInfo } from "@/lib/rag";
import { cn } from "@/lib/utils";
import type { ComparisonResult } from "@/lib/compare";
import { RagAnswer } from "@/components/rag/rag-answer";
import { FileIcon } from "@/components/ui/file-icon";
import { toast } from "@/components/ui/toaster";
import { DiffView } from "./diff-view";
import { FactsView } from "./facts-view";
import { PairsTable, ScoreMeters } from "./scores";
import { SectionsView } from "./sections-view";

type Tab = "changes" | "ai" | "sections" | "values" | "similarity";

type Props = {
  result: ComparisonResult;
  /** While the AI comparison is still being written. */
  streaming?: boolean;
  streamedAnswer?: string;
  streamedSources?: RagSource[];
  streamedRetrieval?: RetrievalInfo;
  onUpdated?: (result: ComparisonResult) => void;
};

async function download(id: number, format: "pdf" | "docx" | "md") {
  const response = await api.get<Blob>(`/comparison/saved/${id}/export`, { params: { format }, responseType: "blob", timeout: 120_000 });
  const name = filenameFromDisposition(response.headers["content-disposition"], `comparison.${format}`);
  const url = URL.createObjectURL(response.data);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ComparisonResultView({ result, streaming = false, streamedAnswer, streamedSources, streamedRetrieval, onUpdated }: Props) {
  const queryClient = useQueryClient();
  const analysis = result.analysis;
  const documents = result.documents;
  const pair = documents.length === 2;
  const names: [string, string] = [documents[0]?.filename ?? "", documents[1]?.filename ?? ""];
  const versions = result.mode === "versions";

  const tabs: { key: Tab; label: string; icon: typeof Sparkles; count?: number }[] = [];
  const changeCount = analysis.diff ? analysis.diff.stats.changed + analysis.diff.stats.added + analysis.diff.stats.removed : 0;
  const differingValues = analysis.facts.filter((row) => row.status !== "same").length;
  const aiTab = { key: "ai" as const, label: versions ? "AI summary of changes" : "AI comparison", icon: Sparkles };
  if (pair && analysis.diff) {
    const changes = { key: "changes" as const, label: "Exact changes", icon: FileDiff, count: changeCount };
    // Versions of one document lead with the exact diff; different documents with the AI comparison.
    tabs.push(...(versions ? [changes, aiTab] : [aiTab]));
    tabs.push({ key: "values", label: "Key values", icon: Hash, count: differingValues });
    tabs.push({ key: "sections", label: "Sections", icon: Layers, count: analysis.sections?.items.length });
    if (!versions) tabs.push(changes);
  } else {
    tabs.push(aiTab, { key: "values", label: "Key values", icon: Hash, count: differingValues }, { key: "similarity", label: "Similarity", icon: Users });
  }
  const [tab, setTab] = useState<Tab>(tabs[0].key);
  useEffect(() => setTab(tabs[0].key), [result.mode, documents.length]); // eslint-disable-line react-hooks/exhaustive-deps

  const share = useMutation({
    mutationFn: async (isShared: boolean) => (await api.patch<ComparisonResult>(`/comparison/saved/${result.id}`, { is_shared: isShared })).data,
    onSuccess: (updated) => {
      onUpdated?.({ ...result, is_shared: updated.is_shared });
      queryClient.invalidateQueries({ queryKey: ["comparisons"] });
      toast.success(updated.is_shared ? "Shared with your organization" : "No longer shared", {
        description: updated.is_shared ? "Colleagues who can read all the compared documents can open the link." : undefined,
      });
    },
    onError: (error) => toast.error("Couldn't change sharing", { description: getApiError(error) }),
  });
  const exporting = useMutation({
    mutationFn: (format: "pdf" | "docx" | "md") => download(result.id as number, format),
    onError: (error) => toast.error("Export failed", { description: getApiError(error) }),
  });
  const [copied, setCopied] = useState(false);
  async function copyLink() {
    await navigator.clipboard.writeText(`${window.location.origin}/compare?saved=${result.id}`);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }

  const sources = streaming ? streamedSources ?? [] : result.sources ?? sourcesFromCitations(result.citations);
  const answer = streaming ? streamedAnswer ?? "" : result.answer ?? "";

  return (
    <div className="mt-6 animate-fade-up space-y-4" data-testid="comparison-result">
      <div className="surface-card space-y-4 p-5">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-medium">
              {documents.map((item, index) => (
                <span key={item.key} className="flex min-w-0 items-center gap-2">
                  {index > 0 && <span className="text-slate-400">vs</span>}
                  <FileIcon filename={item.filename} size="sm" />
                  {item.document_id ? (
                    <Link href={`/documents/${item.document_id}`} className="truncate hover:text-brand-600 dark:hover:text-brand-300">{item.filename}</Link>
                  ) : (
                    <span className="truncate" title="Compared without uploading">{item.filename} <span className="text-xs font-normal text-slate-400">(not uploaded)</span></span>
                  )}
                </span>
              ))}
            </div>
            <p className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span className={cn("badge normal-case", versions ? "badge-info" : "badge-neutral")}>{versions ? "Versions of one document" : "Different documents"}</span>
              {analysis.detected_mode !== result.mode && <span>(chosen manually)</span>}
              {result.focus && <span>Focus: {result.focus}</span>}
              {result.is_owner === false && <span className="badge normal-case badge-neutral normal-case"><Users className="h-3 w-3" />Shared with you</span>}
            </p>
          </div>
          {result.id !== undefined && (
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex items-center gap-1" role="group" aria-label="Export">
                <Download className="h-4 w-4 text-slate-400" aria-hidden />
                {(["pdf", "docx", "md"] as const).map((format) => (
                  <button key={format} onClick={() => exporting.mutate(format)} disabled={exporting.isPending} className="secondary-button h-8 px-2.5 text-xs uppercase" aria-label={`Export as ${format.toUpperCase()}`}>
                    {exporting.isPending && exporting.variables === format ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : format}
                  </button>
                ))}
              </div>
              {result.is_owner !== false && (
                <button onClick={() => share.mutate(!result.is_shared)} disabled={share.isPending} className={cn("h-8 px-3 text-xs", result.is_shared ? "primary-button" : "secondary-button")} aria-pressed={!!result.is_shared}>
                  {share.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Share2 className="h-3.5 w-3.5" />}
                  {result.is_shared ? "Shared" : "Share"}
                </button>
              )}
              {(result.is_shared || result.is_owner === false) && (
                <button onClick={copyLink} className="secondary-button h-8 px-3 text-xs">
                  {copied ? <Check className="h-3.5 w-3.5" /> : <Link2 className="h-3.5 w-3.5" />}{copied ? "Copied" : "Copy link"}
                </button>
              )}
            </div>
          )}
        </div>
        {analysis.scores && <ScoreMeters scores={analysis.scores} uploaded={!!result.upload_filename} />}
        {versions && analysis.diff && (
          <p className="text-sm text-slate-600 dark:text-zinc-400">
            <b>{analysis.diff.stats.changed}</b> {analysis.diff.stats.changed === 1 ? "paragraph" : "paragraphs"} changed, <b>{analysis.diff.stats.added}</b> added, <b>{analysis.diff.stats.removed}</b> removed
            {differingValues > 0 && <>; <b>{differingValues}</b> {differingValues === 1 ? "value differs" : "values differ"}</>}.
          </p>
        )}
      </div>

      <div className="surface-card p-2 sm:p-3">
        <div className="flex gap-1 overflow-x-auto border-b border-slate-100 pb-2 dark:border-white/[0.06]" role="tablist" aria-label="Comparison views">
          {tabs.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.key}
                role="tab"
                aria-selected={tab === item.key}
                onClick={() => setTab(item.key)}
                className={cn(
                  "flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm transition-colors",
                  tab === item.key ? "bg-brand-50 font-medium text-brand-700 dark:bg-brand-400/10 dark:text-brand-200" : "text-slate-600 hover:bg-slate-50 dark:text-zinc-400 dark:hover:bg-white/5",
                )}
              >
                <Icon className="h-4 w-4" />{item.label}
                {item.key === "ai" && streaming && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {item.count !== undefined && item.count > 0 && <span className="rounded-full bg-slate-100 px-1.5 text-[11px] tabular-nums text-slate-500 dark:bg-white/10">{item.count}</span>}
              </button>
            );
          })}
        </div>
        <div className="p-2 pt-4 sm:p-3" role="tabpanel">
          {tab === "changes" && analysis.diff && <DiffView rows={analysis.diff.rows} stats={analysis.diff.stats} names={names} truncated={analysis.diff.truncated} />}
          {tab === "ai" && (
            answer || !streaming ? (
              <RagAnswer
                messageKey={`comparison-${result.id ?? "live"}`}
                content={answer}
                sources={sources}
                confidence={streaming ? undefined : result.confidence}
                retrieval={streaming ? streamedRetrieval : result.retrieval}
                limitations={streaming ? undefined : result.evidence_limitations}
                streaming={streaming}
              />
            ) : (
              <div className="space-y-2" aria-label="Writing the comparison"><div className="skeleton h-5 w-2/3" /><div className="skeleton h-32" /></div>
            )
          )}
          {tab === "values" && <FactsView rows={analysis.facts} documents={documents} />}
          {tab === "sections" && analysis.sections && <SectionsView items={analysis.sections.items} method={analysis.sections.method} names={names} />}
          {tab === "similarity" && <PairsTable analysis={analysis} documents={documents} />}
        </div>
      </div>
    </div>
  );
}
