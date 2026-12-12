/** Pure helpers for the platform pages (jobs, answer quality, API & webhooks). */

export type EvalMetrics = {
  hit_rate: number | null;
  mrr: number | null;
  precision: number | null;
  decline_accuracy: number | null;
  answer_term_accuracy: number | null;
  citation_rate: number | null;
  avg_latency_ms: number | null;
  cases: number | null;
  errors: number | null;
};

export type EvalRun = {
  id: number;
  status: "running" | "completed" | "failed";
  with_answers: boolean;
  metrics: EvalMetrics;
  progress: { done: number; total: number } | null;
  error: string | null;
  started_at: string;
  finished_at: string | null;
};

/** "83%" for 0.834, "—" for null/undefined. */
export function formatPercent(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

/** Split a comma- or newline-separated field into trimmed, de-duplicated values. */
export function parseList(text: string): string[] {
  const seen = new Set<string>();
  const items: string[] = [];
  for (const raw of text.split(/[,\n]/)) {
    const item = raw.trim();
    if (item && !seen.has(item.toLowerCase())) {
      seen.add(item.toLowerCase());
      items.push(item);
    }
  }
  return items;
}

export const METRIC_SERIES = [
  { key: "hit_rate", label: "Hit rate" },
  { key: "mrr", label: "MRR" },
  { key: "decline_accuracy", label: "Decline accuracy" },
  { key: "answer_term_accuracy", label: "Answer accuracy" },
] as const;
export type MetricKey = (typeof METRIC_SERIES)[number]["key"];

/** Completed runs as chart rows (percentages), oldest first; series with no value in any run are dropped. */
export function runSeries(runs: EvalRun[]): { rows: Array<Record<string, number | string | null>>; keys: MetricKey[] } {
  const completed = runs.filter((run) => run.status === "completed");
  const rows = completed.map((run) => {
    const row: Record<string, number | string | null> = { id: run.id, at: run.finished_at ?? run.started_at };
    for (const { key } of METRIC_SERIES) {
      const value = run.metrics[key];
      row[key] = value === null || value === undefined ? null : Math.round(value * 1000) / 10;
    }
    return row;
  });
  const keys = METRIC_SERIES.map((item) => item.key).filter((key) => rows.some((row) => row[key] !== null));
  return { rows, keys };
}

/** Shell-safe single-quoted string. */
function shellQuote(value: string): string {
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

export function curlExample(apiUrl: string, key: string): string {
  const base = apiUrl.replace(/\/+$/, "");
  return [
    `curl -X POST ${shellQuote(`${base}/api/v1/chat/`)} \\`,
    `  -H ${shellQuote(`Authorization: Bearer ${key}`)} \\`,
    `  -H 'Content-Type: application/json' \\`,
    `  -d '{"question": "What is our annual leave policy?"}'`,
  ].join("\n");
}

export const JOB_GROUPS = ["queued", "processing", "indexing", "failed", "completed"] as const;
export type JobGroup = (typeof JOB_GROUPS)[number];

export function statusBadge(status: string | null | undefined): string {
  if (!status) return "badge-neutral";
  if (status === "failed") return "badge-danger";
  if (status.startsWith("completed")) return "badge-success";
  if (status === "processing" || status === "indexing" || status === "running") return "badge-info";
  return "badge-warning";
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}
