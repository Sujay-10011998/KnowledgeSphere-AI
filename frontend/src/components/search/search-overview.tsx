"use client";

import { useQuery } from "@tanstack/react-query";
import { Clock, RotateCw, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { RagAnswer } from "@/components/rag/rag-answer";
import { api, getApiError } from "@/lib/api";
import type { Confidence, RagSource } from "@/lib/rag";
import { cn } from "@/lib/utils";

export type OverviewRequest = {
  body: Record<string, unknown>;
  params: Record<string, number | undefined>;
};

type OverviewResponse = {
  available: boolean;
  overview: string | null;
  sources: RagSource[];
  confidence: Confidence;
  reason: string | null;
  rate_limited: boolean;
  cached: boolean;
};

export const OVERVIEW_PREFERENCE_KEY = "ks-search-overview";

/** Whether the user wants AI overviews (on unless they turned them off). */
export function useOverviewPreference() {
  // null until the saved choice is read, so no overview is requested for someone who turned it off.
  const [enabled, setEnabled] = useState<boolean | null>(null);
  useEffect(() => {
    setEnabled(window.localStorage.getItem(OVERVIEW_PREFERENCE_KEY) !== "off");
  }, []);
  const update = (value: boolean) => {
    setEnabled(value);
    window.localStorage.setItem(OVERVIEW_PREFERENCE_KEY, value ? "on" : "off");
  };
  return [enabled, update] as const;
}

/**
 * A short AI-written, cited overview above the search results. It loads after
 * the results (which never wait for it) and is skipped quietly when the AI is
 * unavailable, so search keeps working at the provider's rate limit.
 */
export function SearchOverview({ request, enabled: preference, onToggle }: { request: OverviewRequest; enabled: boolean | null; onToggle: (value: boolean) => void }) {
  const enabled = preference !== false;
  const overview = useQuery({
    queryKey: ["search-overview", request],
    queryFn: async () => (await api.post<OverviewResponse>("/search/overview", request.body, { params: request.params })).data,
    enabled: preference === true,
    retry: false,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
  });

  const toggle = (
    <button
      type="button"
      role="switch"
      aria-checked={enabled}
      aria-label="AI overview"
      onClick={() => onToggle(!enabled)}
      className={cn("relative h-5 w-9 shrink-0 rounded-full transition-colors", enabled ? "bg-brand-500" : "bg-slate-300 dark:bg-white/15")}
    >
      <span className={cn("absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all", enabled ? "left-[18px]" : "left-0.5")} />
    </button>
  );

  const header = (
    <div className="mb-2 flex items-center justify-between gap-3">
      <p className="flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-slate-400">
        <Sparkles className="h-3.5 w-3.5 text-brand-500" />AI overview
        {overview.data?.cached && enabled && <span className="normal-case tracking-normal text-slate-400">· saved</span>}
      </p>
      <label className="flex items-center gap-2 text-xs text-slate-500 dark:text-zinc-400">{enabled ? "On" : "Off"}{toggle}</label>
    </div>
  );

  if (!enabled) {
    return <section className="mb-4" aria-label="AI overview">{header}</section>;
  }

  let body;
  if (overview.isPending || overview.isFetching) {
    body = (
      <div className="surface-card space-y-2 px-5 py-4" aria-busy="true">
        <p className="text-xs text-slate-500 dark:text-zinc-400">Writing an overview from the top passages…</p>
        <div className="skeleton h-3.5 w-full rounded" />
        <div className="skeleton h-3.5 w-11/12 rounded" />
        <div className="skeleton h-3.5 w-2/3 rounded" />
      </div>
    );
  } else if (overview.isError) {
    body = <OverviewNote text={getApiError(overview.error)} onRetry={() => overview.refetch()} />;
  } else if (!overview.data.available || !overview.data.overview) {
    body = overview.data.reason
      ? <OverviewNote text={overview.data.reason} waiting={overview.data.rate_limited} onRetry={overview.data.rate_limited ? () => overview.refetch() : undefined} />
      : null;
  } else {
    body = (
      <RagAnswer
        messageKey="search-overview"
        content={overview.data.overview}
        sources={overview.data.sources}
        confidence={overview.data.confidence}
      />
    );
  }

  return <section className="mb-4 animate-fade-in" aria-label="AI overview">{header}{body}</section>;
}

function OverviewNote({ text, waiting = false, onRetry }: { text: string; waiting?: boolean; onRetry?: () => void }) {
  return (
    <div className={cn("flex items-center gap-2 rounded-xl border px-4 py-2.5 text-[13px]", waiting
      ? "border-amber-200 bg-amber-50 text-amber-800 dark:border-amber-400/20 dark:bg-amber-400/10 dark:text-amber-200"
      : "border-slate-200 bg-slate-50 text-slate-500 dark:border-white/10 dark:bg-white/[0.02] dark:text-zinc-400")}>
      {waiting && <Clock className="h-4 w-4 shrink-0" />}
      <span className="flex-1">{text}</span>
      {onRetry && (
        <button type="button" onClick={onRetry} className="inline-flex shrink-0 items-center gap-1 font-medium text-brand-600 hover:underline dark:text-brand-300">
          <RotateCw className="h-3.5 w-3.5" />Try again
        </button>
      )}
    </div>
  );
}
