"use client";

import { cn } from "@/lib/utils";
import {
  meaningLabel, percent, textMatchLabel, vocabularyLabel,
  type Analysis, type ComparedDocument, type Scores,
} from "@/lib/compare";

function Meter({ label, value, caption, hint }: { label: string; value: number | null; caption: string; hint: string }) {
  const shown = value === null ? 0 : Math.round(value * 100);
  return (
    <div className="min-w-0" title={hint}>
      <div className="flex items-baseline justify-between gap-2 text-xs text-slate-500">
        <span>{label}</span>
        <span className="text-lg font-semibold tabular-nums text-slate-900 dark:text-white">{percent(value)}</span>
      </div>
      <div
        className="mt-1 h-2 overflow-hidden rounded-full bg-slate-100 dark:bg-white/[0.06]"
        role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={shown} aria-label={label}
      >
        <div
          className={cn("h-full rounded-full transition-[width] duration-700", value === null ? "bg-transparent" : "bg-brand-500 dark:bg-brand-400")}
          style={{ width: `${value === null ? 0 : Math.max(2, shown)}%` }}
        />
      </div>
      <p className="mt-1 truncate text-xs text-slate-500">{caption}</p>
    </div>
  );
}

export function ScoreMeters({ scores, uploaded }: { scores: Scores; uploaded?: boolean }) {
  return (
    <div className="grid gap-4 sm:grid-cols-3">
      <Meter
        label="Text match" value={scores.text_match} caption={textMatchLabel(scores.text_match)}
        hint="Share of the text that is exactly the same, from the full paragraph-by-paragraph comparison."
      />
      <Meter
        label="Meaning similarity" value={scores.meaning}
        caption={scores.meaning === null ? (uploaded ? "Not available for unindexed files" : "No stored embeddings") : meaningLabel(scores.meaning)}
        hint="How close the subjects are, from the AI embeddings of every passage — high even when the wording differs."
      />
      <Meter
        label="Shared vocabulary" value={scores.vocabulary} caption={vocabularyLabel(scores.vocabulary)}
        hint="Share of distinctive words that both documents use."
      />
    </div>
  );
}

export function PairsTable({ analysis, documents }: { analysis: Analysis; documents: ComparedDocument[] }) {
  if (!analysis.pairs?.length) return null;
  return (
    <div className="overflow-x-auto">
      <table className="data-table w-full text-sm">
        <thead>
          <tr><th className="py-2 pr-3 text-left">Documents</th><th className="px-3 py-2 text-right">Text match</th><th className="px-3 py-2 text-right">Meaning</th><th className="py-2 pl-3 text-right">Vocabulary</th></tr>
        </thead>
        <tbody>
          {analysis.pairs.map((pair) => (
            <tr key={`${pair.a}-${pair.b}`}>
              <td className="max-w-[18rem] py-2 pr-3">
                <span className="block truncate">{documents[pair.a]?.filename}</span>
                <span className="block truncate text-xs text-slate-500">↔ {documents[pair.b]?.filename}</span>
              </td>
              <td className="px-3 py-2 text-right tabular-nums" title={textMatchLabel(pair.scores.text_match)}>{percent(pair.scores.text_match)}</td>
              <td className="px-3 py-2 text-right tabular-nums" title={meaningLabel(pair.scores.meaning)}>{percent(pair.scores.meaning)}</td>
              <td className="py-2 pl-3 text-right tabular-nums" title={vocabularyLabel(pair.scores.vocabulary)}>{percent(pair.scores.vocabulary)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
