"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import {
  Ban, Flag, FlaskConical, Gauge, Loader2, MessageSquareWarning, Pencil, Play, Plus, Target, ThumbsDown, Trash2, TrendingUp, X,
} from "lucide-react";
import { useState, type FormEvent } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, getApiError } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import { PageHeader } from "@/components/ui/page-header";
import { toast } from "@/components/ui/toaster";
import { METRIC_SERIES, formatDuration, formatPercent, parseList, runSeries, statusBadge, type EvalRun, type MetricKey } from "@/components/platform/helpers";
import { AdminOnly, KpiTile } from "@/components/platform/ui";

type EvalCase = { id: number; question: string; expected_documents: string[]; must_include: string[]; should_decline: boolean };
type WorstAnswer = {
  message_id: number;
  session_id: number;
  question: string | null;
  answer: string;
  comment: string | null;
  confidence: string | null;
  created_at: string;
  model?: string | null;
  sources?: { document_id: number | null; filename: string | null; page_number: number | null }[];
};
type Overview = {
  days: number;
  feedback: { up: number; down: number; satisfaction: number | null; by_day: { day: string; up: number; down: number; satisfaction: number | null }[] };
  open_flags: number;
  cases: number;
  latest_run: EvalRun | null;
  current_run: EvalRun | null;
  worst_answers: WorstAnswer[];
};
type CaseResult = {
  id: string;
  question: string;
  retrieved: string[];
  hit: boolean | null;
  reciprocal_rank: number | null;
  declined_correctly: boolean | null;
  answer_has_terms: boolean | null;
  error: string | null;
  latency_ms: number;
};

// Four series, distinguishable in light and dark mode (paired with a legend).
const PALETTE = {
  light: { hit_rate: "#6d5bf8", mrr: "#0e9fbf", decline_accuracy: "#c2410c", answer_term_accuracy: "#be185d", up: "#0e9f6e", down: "#dc2626", grid: "#e2e8f0", axis: "#94a3b8" },
  dark: { hit_rate: "#8a7dff", mrr: "#22b8d8", decline_accuracy: "#f59e0b", answer_term_accuracy: "#f472b6", up: "#34d399", down: "#f87171", grid: "rgba(255,255,255,.07)", axis: "#71717a" },
};
const RANGES = [7, 30, 90] as const;

function shortDay(value: string) {
  const date = new Date(value.length === 10 ? `${value}T00:00:00` : value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

type TooltipEntry = { dataKey?: unknown; name?: unknown; value?: unknown; color?: string };
function ChartTooltip({ active, payload, label, suffix = "" }: { active?: boolean; payload?: readonly TooltipEntry[]; label?: unknown; suffix?: string }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-xl border border-slate-200 bg-white/95 px-3 py-2 text-xs shadow-xl dark:border-white/10 dark:bg-[#141622]/95">
      <p className="mb-1 font-semibold">{shortDay(String(label))}</p>
      {payload.map((item) => (
        <p key={String(item.dataKey)} className="flex items-center gap-2 text-slate-600 dark:text-zinc-300">
          <span className="h-2 w-2 rounded-sm" style={{ background: item.color }} />
          <span className="flex-1">{String(item.name)}</span>
          <span className="font-medium tabular-nums text-slate-900 dark:text-white">{item.value === null || item.value === undefined ? "—" : `${Number(item.value)}${suffix}`}</span>
        </p>
      ))}
    </div>
  );
}

function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600 dark:text-zinc-300" aria-hidden="true">
      {items.map((item) => (
        <span key={item.label} className="inline-flex items-center gap-1.5"><span className="h-0.5 w-3 rounded" style={{ background: item.color, height: 3 }} />{item.label}</span>
      ))}
    </div>
  );
}

export default function QualityPage() {
  const user = useAuthStore((state) => state.user);
  const isAdmin = user?.role === "ADMIN";
  const queryClient = useQueryClient();
  const { theme } = useTheme();
  const colors = PALETTE[theme === "dark" ? "dark" : "light"];
  const [days, setDays] = useState<number>(30);
  const [withAnswers, setWithAnswers] = useState(false);
  const [openRun, setOpenRun] = useState<number | null>(null);

  const overview = useQuery({
    queryKey: ["quality-overview", days],
    queryFn: async () => (await api.get<Overview>("/admin/quality/overview", { params: { days } })).data,
    placeholderData: (previous) => previous,
    enabled: isAdmin,
    refetchInterval: (query) => (query.state.data?.current_run?.status === "running" ? 3000 : false),
  });
  const running = overview.data?.current_run?.status === "running";
  const runs = useQuery({
    queryKey: ["quality-runs"],
    queryFn: async () => (await api.get<EvalRun[]>("/admin/quality/runs", { params: { limit: 50 } })).data,
    enabled: isAdmin,
    refetchInterval: running ? 3000 : false,
  });
  const runDetail = useQuery({
    queryKey: ["quality-run", openRun],
    queryFn: async () => (await api.get<EvalRun & { cases: CaseResult[] }>(`/admin/quality/runs/${openRun}`)).data,
    enabled: isAdmin && openRun !== null,
  });

  const start = useMutation({
    mutationFn: async () => (await api.post<EvalRun>("/admin/quality/runs", { with_answers: withAnswers })).data,
    onSuccess: () => {
      toast.success("Evaluation started", { description: withAnswers ? "Answers are generated too; this uses LLM tokens." : "Retrieval only; no LLM tokens are used." });
      void queryClient.invalidateQueries({ queryKey: ["quality-overview"] });
      void queryClient.invalidateQueries({ queryKey: ["quality-runs"] });
    },
    onError: (error) => toast.error("Could not start the evaluation", { description: getApiError(error) }),
  });

  if (user && !isAdmin) return <AdminOnly icon={Target} title="Answer quality" />;

  const data = overview.data;
  const latest = data?.latest_run?.metrics;
  const current = data?.current_run;
  const { rows: trendRows, keys: trendKeys } = runSeries(runs.data ?? []);
  const axis = { stroke: colors.axis, fontSize: 11, tickLine: false, axisLine: false } as const;
  const rated = data ? data.feedback.up + data.feedback.down : 0;

  return (
    <div className="page-shell">
      <PageHeader
        icon={Target}
        eyebrow="Administration"
        title="Answer quality"
        description="Test questions with known answers, evaluation runs over time, and what users rate as unhelpful."
        actions={
          <select value={days} onChange={(event) => setDays(Number(event.target.value))} className="field h-9 w-36" aria-label="Feedback time range">
            {RANGES.map((range) => <option key={range} value={range}>Last {range} days</option>)}
          </select>
        }
      />
      {overview.isError && <div className="alert-error mb-4">{getApiError(overview.error)}</div>}
      {overview.isLoading && <div className="grid gap-3 sm:grid-cols-4">{[1, 2, 3, 4].map((item) => <div key={item} className="skeleton h-24" />)}</div>}

      {data && (
        <div className="space-y-5">
          <div className="stagger grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <KpiTile icon={Gauge} label="Satisfaction" value={formatPercent(data.feedback.satisfaction)} hint={rated ? `${rated} rated answer${rated === 1 ? "" : "s"}, last ${days} days` : "no ratings yet"} />
            <KpiTile icon={Target} label="Eval hit rate" value={formatPercent(latest?.hit_rate)} hint={data.latest_run ? `run ${formatRelativeTime(data.latest_run.finished_at ?? data.latest_run.started_at)}` : "no run yet"} />
            <KpiTile icon={TrendingUp} label="MRR" value={latest?.mrr === null || latest?.mrr === undefined ? "—" : latest.mrr.toFixed(2)} hint="mean reciprocal rank" />
            <KpiTile icon={Ban} label="Decline accuracy" value={formatPercent(latest?.decline_accuracy)} hint="unanswerable questions declined" />
          </div>
          {data.open_flags > 0 && (
            <p className="alert-warning flex items-center gap-2">
              <Flag className="h-3.5 w-3.5" />{data.open_flags} flagged answer{data.open_flags === 1 ? "" : "s"} waiting for review.
              <Link href="/admin/reviews" className="font-semibold underline">Review</Link>
            </p>
          )}

          <section className="surface-card p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="flex items-center gap-2 text-sm font-semibold"><FlaskConical className="h-4 w-4 text-brand-500" />Run the evaluation</h2>
                <p className="muted mt-0.5 text-xs">{data.cases} test question{data.cases === 1 ? "" : "s"}. Retrieval-only runs are free; answers call the LLM once per question.</p>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" checked={withAnswers} onChange={(event) => setWithAnswers(event.target.checked)} disabled={running} />
                  Also check answers (uses tokens)
                </label>
                <button type="button" className="primary-button h-9" onClick={() => start.mutate()} disabled={running || start.isPending || data.cases === 0}>
                  {running || start.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}{running ? "Running…" : "Run evaluation"}
                </button>
              </div>
            </div>
            {current && (
              <div className="mt-3 flex flex-wrap items-center gap-2 text-xs" aria-live="polite">
                <span className={cn("badge", statusBadge(current.status))}>{current.status}</span>
                {current.status === "running" && current.progress && <span className="tabular-nums">{current.progress.done} / {current.progress.total} questions</span>}
                {current.status === "failed" && current.error && <span className="text-red-600 dark:text-red-300">{current.error}</span>}
                {current.status === "completed" && <span className="muted">finished {formatRelativeTime(current.finished_at ?? current.started_at)}</span>}
              </div>
            )}
          </section>

          <div className="grid gap-4 xl:grid-cols-2">
            <section className="surface-card p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold">Accuracy over time</h2>
                <Legend items={trendKeys.map((key) => ({ label: METRIC_SERIES.find((item) => item.key === key)!.label, color: colors[key] }))} />
              </div>
              {trendRows.length === 0 ? (
                <p className="muted mt-6 text-center text-sm">Completed runs appear here.</p>
              ) : (
                <div className="mt-4 h-56" role="img" aria-label={`Line chart of evaluation metrics across ${trendRows.length} runs`}>
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={trendRows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
                      <CartesianGrid vertical={false} stroke={colors.grid} />
                      <XAxis dataKey="at" tickFormatter={shortDay} minTickGap={24} {...axis} />
                      <YAxis width={40} domain={[0, 100]} tickFormatter={(value: number) => `${value}%`} {...axis} />
                      <Tooltip content={(props) => <ChartTooltip {...props} suffix="%" />} />
                      {trendKeys.map((key: MetricKey) => (
                        <Line key={key} type="monotone" dataKey={key} name={METRIC_SERIES.find((item) => item.key === key)!.label} stroke={colors[key]} strokeWidth={1.5} dot={{ r: 2 }} activeDot={{ r: 4 }} connectNulls isAnimationActive={false} />
                      ))}
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              )}
            </section>
            <section className="surface-card p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold">Ratings per day</h2>
                <div className="flex items-center gap-3 text-xs text-slate-600 dark:text-zinc-300" aria-hidden="true">
                  <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: colors.up }} />Helpful</span>
                  <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: colors.down }} />Not helpful</span>
                </div>
              </div>
              {data.feedback.by_day.length === 0 ? (
                <p className="muted mt-6 text-center text-sm">No ratings in this period.</p>
              ) : (
                <div className="mt-4 h-56" role="img" aria-label={`Stacked bar chart of helpful and not helpful ratings per day over the last ${days} days`}>
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={data.feedback.by_day} margin={{ top: 4, right: 4, bottom: 0, left: 0 }} barCategoryGap={2}>
                      <CartesianGrid vertical={false} stroke={colors.grid} />
                      <XAxis dataKey="day" tickFormatter={shortDay} minTickGap={24} {...axis} />
                      <YAxis width={32} allowDecimals={false} {...axis} />
                      <Tooltip cursor={{ fill: theme === "dark" ? "rgba(255,255,255,.04)" : "rgba(15,23,42,.04)" }} content={(props) => <ChartTooltip {...props} />} />
                      <Bar dataKey="up" name="Helpful" stackId="rating" fill={colors.up} maxBarSize={28} />
                      <Bar dataKey="down" name="Not helpful" stackId="rating" fill={colors.down} radius={[4, 4, 0, 0]} maxBarSize={28} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </section>
          </div>

          <CaseManager />

          {runs.data && runs.data.length > 0 && (
            <section className="surface-card overflow-x-auto p-5">
              <h2 className="text-sm font-semibold">Runs</h2>
              <table className="data-table mt-3 w-full min-w-[640px] text-left text-sm">
                <thead><tr><th className="py-2 pr-3">Started</th><th className="py-2 pr-3">Status</th><th className="py-2 pr-3 text-right">Hit rate</th><th className="py-2 pr-3 text-right">MRR</th><th className="py-2 pr-3 text-right">Declines</th><th className="py-2 pr-3 text-right">Answers</th><th className="py-2 text-right"><span className="sr-only">Details</span></th></tr></thead>
                <tbody>
                  {[...runs.data].reverse().map((run) => (
                    <tr key={run.id}>
                      <td className="py-2 pr-3">{formatRelativeTime(run.started_at)}{run.with_answers && <span className="badge badge-info ml-2 py-0 text-[10px]">answers</span>}</td>
                      <td className="py-2 pr-3"><span className={cn("badge", statusBadge(run.status))}>{run.status}</span></td>
                      <td className="py-2 pr-3 text-right tabular-nums">{formatPercent(run.metrics.hit_rate)}</td>
                      <td className="py-2 pr-3 text-right tabular-nums">{run.metrics.mrr === null ? "—" : run.metrics.mrr.toFixed(2)}</td>
                      <td className="py-2 pr-3 text-right tabular-nums">{formatPercent(run.metrics.decline_accuracy)}</td>
                      <td className="py-2 pr-3 text-right tabular-nums">{formatPercent(run.metrics.answer_term_accuracy)}</td>
                      <td className="py-2 text-right">
                        {run.status === "completed" && (
                          <button type="button" className="secondary-button h-8 px-3 text-xs" onClick={() => setOpenRun(openRun === run.id ? null : run.id)} aria-expanded={openRun === run.id}>
                            {openRun === run.id ? "Hide" : "Details"}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {openRun !== null && runDetail.data && (
                <div className="mt-4 space-y-2">
                  {runDetail.data.cases.map((item) => (
                    <div key={item.id} className="rounded-xl border border-slate-100 p-3 text-sm dark:border-white/[0.06]">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="flex-1 font-medium">{item.question}</p>
                        {item.hit !== null && <span className={cn("badge", item.hit ? "badge-success" : "badge-danger")}>{item.hit ? "found" : "missed"}</span>}
                        {item.declined_correctly !== null && <span className={cn("badge", item.declined_correctly ? "badge-success" : "badge-danger")}>{item.declined_correctly ? "declined" : "should decline"}</span>}
                        {item.answer_has_terms !== null && <span className={cn("badge", item.answer_has_terms ? "badge-success" : "badge-warning")}>{item.answer_has_terms ? "terms present" : "terms missing"}</span>}
                        <span className="muted text-xs">{formatDuration(item.latency_ms)}</span>
                      </div>
                      <p className="muted mt-1 text-xs">Retrieved: {item.retrieved.length ? item.retrieved.join(", ") : "nothing"}</p>
                      {item.error && <p className="mt-1 text-xs text-red-600 dark:text-red-300">{item.error}</p>}
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          <section className="surface-card p-5">
            <h2 className="flex items-center gap-2 text-sm font-semibold"><MessageSquareWarning className="h-4 w-4 text-amber-500" />Worst-rated answers</h2>
            {data.worst_answers.length === 0 ? (
              <p className="muted mt-3">No answers rated not helpful in this period.</p>
            ) : (
              <div className="mt-3 divide-y divide-slate-100 dark:divide-white/[0.05]">
                {data.worst_answers.map((item) => (
                  <details key={item.message_id} className="group py-3">
                    <summary className="flex cursor-pointer list-none items-start gap-3">
                      <ThumbsDown className="mt-0.5 h-4 w-4 shrink-0 text-red-500" aria-hidden="true" />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium">{item.question || "(question deleted)"}</p>
                        {item.comment && <p className="mt-0.5 text-sm text-slate-600 dark:text-zinc-300">“{item.comment}”</p>}
                        <p className="mt-0.5 text-xs text-slate-400">{formatRelativeTime(item.created_at)}{item.confidence ? ` · ${item.confidence} confidence` : ""}{item.model ? ` · ${item.model}` : ""}</p>
                      </div>
                      <span className="text-xs text-brand-600 group-open:hidden dark:text-brand-300">Show answer</span>
                    </summary>
                    <div className="ml-7 mt-2 space-y-2">
                      <p className="whitespace-pre-line rounded-xl bg-slate-50 p-3 text-[13px] leading-6 text-slate-600 dark:bg-white/[0.03] dark:text-zinc-400">{item.answer}</p>
                      {item.sources && item.sources.length > 0 && (
                        <p className="text-xs text-slate-500">
                          Sources:{" "}
                          {item.sources.map((source, index) => (
                            <span key={`${source.document_id}-${index}`}>
                              {index > 0 && ", "}
                              {source.document_id ? <Link className="underline hover:text-brand-600" href={`/documents/${source.document_id}`}>{source.filename ?? `Document ${source.document_id}`}</Link> : source.filename}
                              {source.page_number ? ` (p. ${source.page_number})` : ""}
                            </span>
                          ))}
                        </p>
                      )}
                      <Link href={`/chat?session=${item.session_id}`} className="text-xs font-medium text-brand-600 hover:underline dark:text-brand-300">Open the conversation</Link>
                    </div>
                  </details>
                ))}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}

function CaseManager() {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<EvalCase | null>(null);
  const [adding, setAdding] = useState(false);
  const cases = useQuery({
    queryKey: ["quality-cases"],
    queryFn: async () => (await api.get<EvalCase[]>("/admin/quality/cases")).data,
  });
  const names = useQuery({
    queryKey: ["quality-document-names"],
    queryFn: async () => (await api.get<string[]>("/admin/quality/document-names")).data,
    staleTime: 60_000,
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["quality-cases"] });
    void queryClient.invalidateQueries({ queryKey: ["quality-overview"] });
  };
  const remove = useMutation({
    mutationFn: (id: number) => api.delete(`/admin/quality/cases/${id}`),
    onSuccess: () => { toast.success("Test question removed"); refresh(); },
    onError: (error) => toast.error("Could not remove it", { description: getApiError(error) }),
  });

  return (
    <section className="surface-card p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold">Test questions</h2>
          <p className="muted text-xs">Each question names the document(s) that should answer it, or should be declined.</p>
        </div>
        {!adding && <button type="button" className="secondary-button h-9" onClick={() => { setAdding(true); setEditing(null); }}><Plus className="h-4 w-4" />Add question</button>}
      </div>
      <datalist id="quality-document-names">{names.data?.map((name) => <option key={name} value={name} />)}</datalist>
      {adding && <CaseForm onDone={() => { setAdding(false); refresh(); }} onCancel={() => setAdding(false)} />}
      {cases.isError && <div className="alert-error mt-3">{getApiError(cases.error)}</div>}
      {cases.data && cases.data.length === 0 && !adding && <p className="muted mt-4 text-sm">No test questions yet. Add a few questions your documents should answer.</p>}
      <ul className="mt-3 divide-y divide-slate-100 dark:divide-white/[0.05]">
        {cases.data?.map((item) => (
          <li key={item.id} className="py-3">
            {editing?.id === item.id ? (
              <CaseForm initial={item} onDone={() => { setEditing(null); refresh(); }} onCancel={() => setEditing(null)} />
            ) : (
              <div className="flex items-start gap-3">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium">{item.question}</p>
                  <div className="mt-1 flex flex-wrap gap-1.5 text-xs">
                    {item.should_decline && <span className="badge badge-warning">should decline</span>}
                    {item.expected_documents.map((name) => <span key={name} className="badge badge-neutral normal-case">{name}</span>)}
                    {item.must_include.length > 0 && <span className="muted">must include: {item.must_include.join(", ")}</span>}
                  </div>
                </div>
                <button type="button" className="ghost-icon-button" onClick={() => { setEditing(item); setAdding(false); }} aria-label={`Edit "${item.question}"`}><Pencil className="h-4 w-4" /></button>
                <button type="button" className="ghost-icon-button" onClick={() => remove.mutate(item.id)} aria-label={`Delete "${item.question}"`}><Trash2 className="h-4 w-4" /></button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function CaseForm({ initial, onDone, onCancel }: { initial?: EvalCase; onDone: () => void; onCancel: () => void }) {
  const [question, setQuestion] = useState(initial?.question ?? "");
  const [expected, setExpected] = useState(initial?.expected_documents.join(", ") ?? "");
  const [terms, setTerms] = useState(initial?.must_include.join(", ") ?? "");
  const [decline, setDecline] = useState(initial?.should_decline ?? false);
  const prefix = initial ? `case-${initial.id}` : "case-new";
  const save = useMutation({
    mutationFn: async () => {
      const body = { question: question.trim(), expected_documents: decline ? [] : parseList(expected), must_include: parseList(terms), should_decline: decline };
      return initial ? api.put(`/admin/quality/cases/${initial.id}`, body) : api.post("/admin/quality/cases", body);
    },
    onSuccess: () => { toast.success(initial ? "Test question saved" : "Test question added"); onDone(); },
    onError: (error) => toast.error("Could not save the question", { description: getApiError(error) }),
  });
  function submit(event: FormEvent) {
    event.preventDefault();
    if (question.trim().length >= 3) save.mutate();
  }
  return (
    <form onSubmit={submit} className="mt-3 space-y-3 rounded-xl border border-slate-200 p-4 dark:border-white/10">
      <div>
        <label htmlFor={`${prefix}-question`} className="text-xs font-medium">Question</label>
        <input id={`${prefix}-question`} className="field mt-1" value={question} onChange={(event) => setQuestion(event.target.value)} required minLength={3} placeholder="How many days of annual leave do employees get?" />
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={decline} onChange={(event) => setDecline(event.target.checked)} />
        No document answers this: the assistant should decline
      </label>
      {!decline && (
        <div>
          <label htmlFor={`${prefix}-expected`} className="text-xs font-medium">Expected documents (file names, comma-separated)</label>
          <input id={`${prefix}-expected`} className="field mt-1" list="quality-document-names" value={expected} onChange={(event) => setExpected(event.target.value)} placeholder="Leave policy.pdf" />
        </div>
      )}
      <div>
        <label htmlFor={`${prefix}-terms`} className="text-xs font-medium">The answer must include (optional, comma-separated; checked in runs with answers)</label>
        <input id={`${prefix}-terms`} className="field mt-1" value={terms} onChange={(event) => setTerms(event.target.value)} placeholder="24 days" />
      </div>
      <div className="flex gap-2">
        <button type="submit" className="primary-button h-9" disabled={save.isPending || question.trim().length < 3}>
          {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}{initial ? "Save" : "Add question"}
        </button>
        <button type="button" className="secondary-button h-9" onClick={onCancel}><X className="h-4 w-4" />Cancel</button>
      </div>
    </form>
  );
}
