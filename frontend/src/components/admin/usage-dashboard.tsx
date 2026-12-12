"use client";

import { useQuery } from "@tanstack/react-query";
import { Activity, Coins, Gauge, MessageSquareWarning, Table2, ThumbsDown, ThumbsUp, Timer, Zap } from "lucide-react";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, getApiError, type FeedbackReport, type UsageReport } from "@/lib/api";
import { formatCompact, formatCost, formatRelativeTime } from "@/lib/format";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";

// Two-series palette, validated for color-vision deficiency and contrast in
// each mode (light on #fff, dark on the dark card surface).
const SERIES = {
  light: { input: "#6d5bf8", output: "#0e9fbf", grid: "#e2e8f0", axis: "#94a3b8", surface: "#ffffff" },
  dark: { input: "#8a7dff", output: "#0e9fbf", grid: "rgba(255,255,255,.07)", axis: "#71717a", surface: "#16171f" },
};

const RANGES = [7, 30, 90] as const;

const OPERATION_LABELS: Record<string, string> = {
  question: "Answers to questions",
  condense: "Follow-up rewriting",
  summary: "Summaries",
  comparison: "Comparisons",
};

function shortDay(day: string) {
  const date = new Date(`${day}T00:00:00`);
  return Number.isNaN(date.getTime()) ? day : date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** Fill in days with no calls so the time axis is continuous. */
function continuousDays(rows: UsageReport["by_day"], days: number) {
  const byDay = new Map(rows.map((row) => [row.day, row]));
  const result = [];
  const today = new Date();
  for (let offset = days - 1; offset >= 0; offset -= 1) {
    const date = new Date(today.getFullYear(), today.getMonth(), today.getDate() - offset);
    const key = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
    const row = byDay.get(key);
    result.push({ day: key, cost_usd: row?.cost_usd ?? 0, input_tokens: row?.input_tokens ?? 0, output_tokens: row?.output_tokens ?? 0, calls: row?.calls ?? 0 });
  }
  return result;
}

function StatTile({ icon: Icon, label, value, hint }: { icon: typeof Zap; label: string; value: string; hint?: string }) {
  return (
    <div className="surface-card p-4">
      <p className="flex items-center gap-1.5 text-xs font-medium text-slate-500 dark:text-zinc-400"><Icon className="h-3.5 w-3.5" />{label}</p>
      <p className="mt-2 text-2xl font-semibold tabular-nums tracking-tight">{value}</p>
      {hint && <p className="mt-0.5 text-xs text-slate-400">{hint}</p>}
    </div>
  );
}

type TooltipEntry = { dataKey?: unknown; name?: unknown; value?: unknown; color?: string };

function ChartTooltip({ active, payload, label, format }: { active?: boolean; payload?: readonly TooltipEntry[]; label?: unknown; format: (name: string, value: number) => string }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-xl border border-slate-200 bg-white/95 px-3 py-2 text-xs shadow-xl dark:border-white/10 dark:bg-[#141622]/95">
      <p className="mb-1 font-semibold">{shortDay(String(label))}</p>
      {payload.map((item) => (
        <p key={String(item.dataKey)} className="flex items-center gap-2 text-slate-600 dark:text-zinc-300">
          <span className="h-2 w-2 rounded-sm" style={{ background: item.color }} />
          <span className="flex-1">{String(item.name)}</span>
          <span className="font-medium tabular-nums text-slate-900 dark:text-white">{format(String(item.dataKey), Number(item.value))}</span>
        </p>
      ))}
    </div>
  );
}

function InlineBar({ value, max }: { value: number; max: number }) {
  return (
    <div className="h-1.5 w-full min-w-16 overflow-hidden rounded-full bg-slate-100 dark:bg-white/[0.06]">
      <div className="h-full rounded-full bg-brand-500 dark:bg-brand-400" style={{ width: `${max ? Math.max(2, (value / max) * 100) : 0}%` }} />
    </div>
  );
}

export function UsageDashboard() {
  const [days, setDays] = useState<number>(30);
  const [showTable, setShowTable] = useState(false);
  const { theme } = useTheme();
  const colors = SERIES[theme === "dark" ? "dark" : "light"];
  const usage = useQuery({
    queryKey: ["admin-usage", days],
    queryFn: async () => (await api.get<UsageReport>("/admin/usage", { params: { days } })).data,
    placeholderData: (previous) => previous,
  });

  const data = usage.data;
  const series = data ? continuousDays(data.by_day, days) : [];
  const totalTokens = data ? data.totals.input_tokens + data.totals.output_tokens : 0;
  const maxModelCost = Math.max(0, ...(data?.by_model.map((row) => row.cost_usd) ?? []));
  const maxUserCost = Math.max(0, ...(data?.top_users.map((row) => row.cost_usd) ?? []));
  const axis = { stroke: colors.axis, fontSize: 11, tickLine: false, axisLine: false } as const;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-semibold">LLM usage and cost</h2>
          <p className="muted">Estimated from token counts and list prices; your provider&apos;s invoice is authoritative.</p>
        </div>
        <div className="flex rounded-xl border border-slate-200 bg-white/80 p-1 dark:border-white/10 dark:bg-white/[0.03]" role="group" aria-label="Time range">
          {RANGES.map((range) => (
            <button key={range} onClick={() => setDays(range)} aria-pressed={days === range} className={cn("h-8 rounded-lg px-3 text-xs font-medium transition", days === range ? "bg-gradient-to-br from-brand-500 to-violet-500 text-white shadow-glow" : "text-slate-500 hover:text-slate-800 dark:hover:text-zinc-200")}>
              {range} days
            </button>
          ))}
        </div>
      </div>
      {usage.isError && <div className="alert-error">{getApiError(usage.error)}</div>}
      {usage.isLoading && <div className="grid gap-3 sm:grid-cols-4">{[1, 2, 3, 4].map((item) => <div key={item} className="skeleton h-24" />)}</div>}
      {data && (
        <div className={cn("space-y-5 transition-opacity", usage.isFetching && "opacity-70")}>
          <div className="stagger grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <StatTile icon={Coins} label="Estimated cost" value={formatCost(data.totals.cost_usd)} hint={`last ${days} days`} />
            <StatTile icon={Zap} label="Model calls" value={data.totals.calls.toLocaleString()} />
            <StatTile icon={Activity} label="Tokens" value={formatCompact(totalTokens)} hint={`${formatCompact(data.totals.input_tokens)} in · ${formatCompact(data.totals.output_tokens)} out`} />
            <StatTile icon={Timer} label="Average latency" value={data.totals.avg_latency_ms ? `${(data.totals.avg_latency_ms / 1000).toFixed(1)} s` : "—"} hint="per model call" />
          </div>

          {data.totals.calls === 0 ? (
            <div className="surface-card empty-state min-h-48">
              <div className="empty-state-icon"><Gauge className="h-6 w-6" /></div>
              <p className="font-medium">No model calls in this period</p>
              <p className="muted mt-1">Usage appears here once people chat, summarize or compare documents.</p>
            </div>
          ) : (
            <>
              <div className="grid gap-4 xl:grid-cols-2">
                <section className="surface-card p-5">
                  <h3 className="text-sm font-semibold">Estimated cost per day</h3>
                  <div className="mt-4 h-56" role="img" aria-label={`Bar chart of estimated cost per day over the last ${days} days`}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={series} margin={{ top: 4, right: 4, bottom: 0, left: 0 }} barCategoryGap={2}>
                        <CartesianGrid vertical={false} stroke={colors.grid} />
                        <XAxis dataKey="day" tickFormatter={shortDay} minTickGap={24} {...axis} />
                        <YAxis width={56} tickFormatter={(value: number) => formatCost(value)} {...axis} />
                        <Tooltip cursor={{ fill: theme === "dark" ? "rgba(255,255,255,.04)" : "rgba(15,23,42,.04)" }} content={(props) => <ChartTooltip {...props} format={(_name, value) => formatCost(value)} />} />
                        <Bar dataKey="cost_usd" name="Cost" fill={colors.input} radius={[4, 4, 0, 0]} maxBarSize={28} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </section>
                <section className="surface-card p-5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold">Tokens per day</h3>
                    <div className="flex items-center gap-3 text-xs text-slate-600 dark:text-zinc-300" aria-hidden="true">
                      <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: colors.input }} />Input</span>
                      <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: colors.output }} />Output</span>
                    </div>
                  </div>
                  <div className="mt-4 h-56" role="img" aria-label={`Stacked bar chart of input and output tokens per day over the last ${days} days`}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={series} margin={{ top: 4, right: 4, bottom: 0, left: 0 }} barCategoryGap={2}>
                        <CartesianGrid vertical={false} stroke={colors.grid} />
                        <XAxis dataKey="day" tickFormatter={shortDay} minTickGap={24} {...axis} />
                        <YAxis width={56} tickFormatter={(value: number) => formatCompact(value)} {...axis} />
                        <Tooltip cursor={{ fill: theme === "dark" ? "rgba(255,255,255,.04)" : "rgba(15,23,42,.04)" }} content={(props) => <ChartTooltip {...props} format={(_name, value) => value.toLocaleString()} />} />
                        {/* A 2px surface-colored stroke separates the stacked segments. */}
                        <Bar dataKey="input_tokens" name="Input" stackId="tokens" fill={colors.input} stroke={colors.surface} strokeWidth={1} maxBarSize={28} />
                        <Bar dataKey="output_tokens" name="Output" stackId="tokens" fill={colors.output} stroke={colors.surface} strokeWidth={1} radius={[4, 4, 0, 0]} maxBarSize={28} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </section>
              </div>

              <div className="flex justify-end">
                <button onClick={() => setShowTable((value) => !value)} className="secondary-button h-8 px-3 text-xs" aria-expanded={showTable}>
                  <Table2 className="h-3.5 w-3.5" />{showTable ? "Hide" : "Show"} daily figures as a table
                </button>
              </div>
              {showTable && (
                <div className="surface-card max-h-80 overflow-auto">
                  <table className="data-table w-full text-left text-sm">
                    <thead><tr><th className="px-4 py-2.5">Day</th><th className="px-4 py-2.5 text-right">Calls</th><th className="px-4 py-2.5 text-right">Input tokens</th><th className="px-4 py-2.5 text-right">Output tokens</th><th className="px-4 py-2.5 text-right">Cost</th></tr></thead>
                    <tbody>
                      {series.filter((row) => row.calls > 0).reverse().map((row) => (
                        <tr key={row.day}><td className="px-4 py-2">{shortDay(row.day)}</td><td className="px-4 py-2 text-right tabular-nums">{row.calls}</td><td className="px-4 py-2 text-right tabular-nums">{row.input_tokens.toLocaleString()}</td><td className="px-4 py-2 text-right tabular-nums">{row.output_tokens.toLocaleString()}</td><td className="px-4 py-2 text-right tabular-nums">{formatCost(row.cost_usd)}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="grid gap-4 xl:grid-cols-3">
                <section className="surface-card overflow-x-auto p-5 xl:col-span-2">
                  <h3 className="text-sm font-semibold">By model</h3>
                  <table className="data-table mt-3 w-full min-w-[520px] text-left text-sm">
                    <thead><tr><th className="py-2 pr-3">Model</th><th className="py-2 pr-3 text-right">Calls</th><th className="py-2 pr-3 text-right">Tokens</th><th className="w-1/4 py-2 pr-3">Cost</th><th className="py-2 text-right" /></tr></thead>
                    <tbody>
                      {data.by_model.map((row) => (
                        <tr key={`${row.provider}-${row.model}`}>
                          <td className="py-2 pr-3"><p className="font-medium">{row.model}</p><p className="text-xs text-slate-500">{row.provider}</p></td>
                          <td className="py-2 pr-3 text-right tabular-nums">{row.calls.toLocaleString()}</td>
                          <td className="py-2 pr-3 text-right tabular-nums">{formatCompact(row.input_tokens + row.output_tokens)}</td>
                          <td className="py-2 pr-3"><InlineBar value={row.cost_usd} max={maxModelCost} /></td>
                          <td className="py-2 text-right tabular-nums">{formatCost(row.cost_usd)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <h3 className="mt-6 text-sm font-semibold">By feature</h3>
                  <table className="data-table mt-3 w-full min-w-[520px] text-left text-sm">
                    <thead><tr><th className="py-2 pr-3">Feature</th><th className="py-2 pr-3 text-right">Calls</th><th className="py-2 pr-3 text-right">Tokens</th><th className="py-2 text-right">Cost</th></tr></thead>
                    <tbody>
                      {[...data.by_operation].sort((a, b) => b.cost_usd - a.cost_usd).map((row) => (
                        <tr key={row.operation}>
                          <td className="py-2 pr-3 font-medium">{OPERATION_LABELS[row.operation] ?? row.operation.replace(/_/g, " ")}</td>
                          <td className="py-2 pr-3 text-right tabular-nums">{row.calls.toLocaleString()}</td>
                          <td className="py-2 pr-3 text-right tabular-nums">{formatCompact(row.input_tokens + row.output_tokens)}</td>
                          <td className="py-2 text-right tabular-nums">{formatCost(row.cost_usd)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </section>
                <section className="surface-card p-5">
                  <h3 className="text-sm font-semibold">Top users by cost</h3>
                  <ul className="mt-3 space-y-3">
                    {data.top_users.map((row) => (
                      <li key={row.id}>
                        <div className="flex items-center justify-between gap-2 text-sm">
                          <span className="truncate font-medium">{row.name}</span>
                          <span className="shrink-0 tabular-nums text-slate-600 dark:text-zinc-300">{formatCost(row.cost_usd)}</span>
                        </div>
                        <div className="mt-1 flex items-center gap-2">
                          <InlineBar value={row.cost_usd} max={maxUserCost} />
                          <span className="shrink-0 text-[11px] text-slate-400">{row.calls} calls</span>
                        </div>
                      </li>
                    ))}
                  </ul>
                </section>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export function FeedbackReportPanel() {
  const [days, setDays] = useState<number>(30);
  const report = useQuery({
    queryKey: ["admin-feedback", days],
    queryFn: async () => (await api.get<FeedbackReport>("/admin/feedback", { params: { days } })).data,
    placeholderData: (previous) => previous,
  });
  const data = report.data;
  const rated = data ? data.up + data.down : 0;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-semibold">Answer feedback</h2>
          <p className="muted">Thumbs up and down from chat. Poorly rated answers show where documents or retrieval need work.</p>
        </div>
        <select value={days} onChange={(event) => setDays(Number(event.target.value))} className="field h-9 w-36" aria-label="Time range">
          {RANGES.map((range) => <option key={range} value={range}>Last {range} days</option>)}
        </select>
      </div>
      {report.isError && <div className="alert-error">{getApiError(report.error)}</div>}
      {report.isLoading && <div className="skeleton h-28 rounded-2xl" />}
      {data && (
        <>
          <div className="stagger grid gap-3 sm:grid-cols-3">
            <StatTile icon={Gauge} label="Satisfaction" value={data.satisfaction === null ? "—" : `${Math.round(data.satisfaction * 100)}%`} hint={rated ? `of ${rated} rated answer${rated === 1 ? "" : "s"}` : "no ratings yet"} />
            <StatTile icon={ThumbsUp} label="Helpful" value={data.up.toLocaleString()} />
            <StatTile icon={ThumbsDown} label="Not helpful" value={data.down.toLocaleString()} />
          </div>
          <section className="surface-card p-5">
            <h3 className="flex items-center gap-2 text-sm font-semibold"><MessageSquareWarning className="h-4 w-4 text-amber-500" />Recent answers rated not helpful</h3>
            {data.recent_negative.length === 0 ? (
              <p className="muted mt-3">No negative ratings in this period.</p>
            ) : (
              <div className="mt-3 divide-y divide-slate-100 dark:divide-white/[0.05]">
                {data.recent_negative.map((item) => (
                  <details key={item.message_id} className="group py-3">
                    <summary className="flex cursor-pointer list-none items-start gap-3">
                      <ThumbsDown className="mt-0.5 h-4 w-4 shrink-0 text-red-500" />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium">{item.question || "(question deleted)"}</p>
                        {item.comment && <p className="mt-0.5 text-sm text-slate-600 dark:text-zinc-300">“{item.comment}”</p>}
                        <p className="mt-0.5 text-xs text-slate-400">{formatRelativeTime(item.created_at)}{item.confidence ? ` · ${item.confidence} confidence` : ""}</p>
                      </div>
                      <span className="text-xs text-brand-600 group-open:hidden dark:text-brand-300">Show answer</span>
                    </summary>
                    <p className="ml-7 mt-2 whitespace-pre-line rounded-xl bg-slate-50 p-3 text-[13px] leading-6 text-slate-600 dark:bg-white/[0.03] dark:text-zinc-400">{item.answer}</p>
                  </details>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
