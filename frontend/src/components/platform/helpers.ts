/** Pure helpers for the platform pages (jobs, API keys and webhooks). */

/** "83%" for 0.834, "—" for null/undefined. */
export function formatPercent(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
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
