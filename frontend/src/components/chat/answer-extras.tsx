"use client";

import { AlertTriangle, CornerDownRight } from "lucide-react";
import Link from "next/link";

export type StaleSource = { document_id: number; filename: string; reason: "updated" | "deleted" };

/** Suggested next questions, shown under the newest answer. */
export function FollowUpSuggestions({ questions, onAsk, disabled }: { questions: string[]; onAsk: (question: string) => void; disabled?: boolean }) {
  if (!questions.length) return null;
  return (
    <div className="mt-3 print:hidden" aria-label="Suggested follow-up questions">
      <p className="mb-1.5 px-1 text-[11px] font-medium uppercase tracking-[0.12em] text-slate-400">Ask next</p>
      <div className="flex flex-wrap gap-1.5">
        {questions.map((question) => (
          <button
            key={question}
            type="button"
            disabled={disabled}
            onClick={() => onAsk(question)}
            className="group inline-flex max-w-full items-center gap-1.5 rounded-xl border border-slate-200 bg-white/70 px-3 py-1.5 text-left text-xs text-slate-700 transition hover:border-brand-400 hover:text-brand-700 disabled:opacity-50 dark:border-white/10 dark:bg-white/[0.04] dark:text-zinc-300 dark:hover:text-brand-200"
          >
            <CornerDownRight className="h-3.5 w-3.5 shrink-0 text-slate-400 group-hover:text-brand-500" />
            <span className="line-clamp-2">{question}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** Cited documents that changed (or were deleted) after this answer was written. */
export function StaleSourcesNote({ sources, onRegenerate }: { sources: StaleSource[]; onRegenerate?: () => void }) {
  if (!sources.length) return null;
  const deleted = sources.every((item) => item.reason === "deleted");
  return (
    <div role="note" className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-xl border border-amber-300/70 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-400/30 dark:bg-amber-400/10 dark:text-amber-200">
      <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
      <span className="font-medium">{deleted ? "A source was deleted since this answer" : "Source updated since this answer"}:</span>
      {sources.map((item, index) => (
        <span key={item.document_id}>
          {item.reason === "deleted" ? <s>{item.filename}</s> : <Link href={`/documents/${item.document_id}`} className="underline underline-offset-2">{item.filename}</Link>}
          {item.reason === "updated" ? " (new version)" : " (deleted)"}{index < sources.length - 1 ? "," : ""}
        </span>
      ))}
      {onRegenerate && <button onClick={onRegenerate} className="ml-auto font-semibold underline underline-offset-2">Regenerate</button>}
    </div>
  );
}
