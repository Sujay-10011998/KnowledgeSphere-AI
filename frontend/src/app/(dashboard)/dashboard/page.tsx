"use client";

import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight, ArrowUpRight, BookOpen, FileText, HardDrive, MessageSquare, Search, Sparkles, Upload,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { api, getApiError, type DocumentItem } from "@/lib/api";
import { formatBytes, formatStatus, statusBadgeClass } from "@/lib/utils";
import { useCountUp } from "@/lib/use-count-up";
import { useAuthStore } from "@/stores/auth";
import { FileIcon } from "@/components/ui/file-icon";
import { GettingStarted, WelcomeTips } from "./onboarding";

type Metric = {
  label: string;
  value: number | null;
  format?: (value: number) => string;
  icon: LucideIcon;
  detail: string;
  accent: string;
  href: string;
};

function MetricCard({ metric }: { metric: Metric }) {
  const animated = useCountUp(metric.value ?? 0);
  const Icon = metric.icon;
  return (
    <Link href={metric.href} className="surface-card card-hover group relative overflow-hidden p-5">
      <div className={`pointer-events-none absolute -right-10 -top-10 h-32 w-32 rounded-full bg-gradient-to-br ${metric.accent} opacity-20 blur-2xl transition-opacity duration-500 group-hover:opacity-40`} />
      <div className="relative flex items-start justify-between">
        <div>
          <p className="text-sm font-medium text-slate-600 dark:text-zinc-400">{metric.label}</p>
          <p className="mt-2 text-3xl font-semibold tabular-nums tracking-tight">
            {metric.value === null ? <span className="skeleton inline-block h-8 w-16 align-middle" /> : metric.format ? metric.format(animated) : animated}
          </p>
        </div>
        <div className={`flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br ${metric.accent} text-white shadow-lg transition-transform duration-300 group-hover:rotate-6 group-hover:scale-110`}>
          <Icon className="h-5 w-5" aria-hidden="true" />
        </div>
      </div>
      <p className="relative mt-4 flex items-center gap-1 text-xs text-slate-600 dark:text-zinc-400">
        {metric.detail}
        <ArrowUpRight aria-hidden="true" className="h-3 w-3 opacity-0 transition-all group-hover:translate-x-0.5 group-hover:opacity-100" />
      </p>
    </Link>
  );
}

const quickActions = [
  { label: "Upload documents", text: "PDF, DOCX, XLSX, CSV, TXT", href: "/upload", icon: Upload, accent: "from-brand-500 to-violet-500" },
  { label: "Ask the AI", text: "Grounded answers with citations", href: "/chat", icon: Sparkles, accent: "from-fuchsia-500 to-pink-500" },
  { label: "Search knowledge", text: "Semantic + keyword", href: "/search", icon: Search, accent: "from-cyan-500 to-sky-500" },
  { label: "Knowledge bases", text: "Curate focused collections", href: "/knowledge-bases", icon: BookOpen, accent: "from-emerald-500 to-teal-500" },
];

function greeting() {
  const hour = Number(new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "numeric",
    hourCycle: "h23",
  }).format(new Date()));
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

export default function DashboardPage() {
  const user = useAuthStore((state) => state.user);
  const documents = useQuery({
    queryKey: ["documents"],
    queryFn: async () => (await api.get<DocumentItem[]>("/documents/")).data,
  });
  const knowledgeBases = useQuery({
    queryKey: ["knowledge-bases"],
    queryFn: async () => (await api.get<{ id: number }[]>("/knowledge-bases/")).data,
  });
  const chatSessions = useQuery({
    queryKey: ["chat-sessions"],
    queryFn: async () => (await api.get<{ id: number }[]>("/chat/sessions")).data,
  });

  const items = documents.data || [];
  const storage = items.reduce((sum, item) => sum + item.size_bytes, 0);
  const firstName = user?.full_name?.trim().split(/\s+/)[0];
  const metrics: Metric[] = [
    { label: "Total documents", value: documents.data ? items.length : null, icon: FileText, detail: "Across accessible workspaces", accent: "from-brand-500 to-violet-500", href: "/documents" },
    { label: "Knowledge bases", value: knowledgeBases.data ? knowledgeBases.data.length : null, icon: BookOpen, detail: "Curated document collections", accent: "from-emerald-500 to-teal-500", href: "/knowledge-bases" },
    { label: "AI conversations", value: chatSessions.data ? chatSessions.data.length : null, icon: MessageSquare, detail: "Saved conversation threads", accent: "from-fuchsia-500 to-pink-500", href: "/chat" },
    { label: "Storage used", value: documents.data ? storage : null, format: formatBytes, icon: HardDrive, detail: "Uploaded document storage", accent: "from-cyan-500 to-sky-500", href: "/documents" },
  ];

  return (
    <div className="page-shell">
      {/* Hero */}
      <section className="relative mb-6 overflow-hidden rounded-3xl bg-[#0b0a24] px-6 py-8 text-white shadow-glow-lg sm:px-10 sm:py-10">
        <div aria-hidden="true" className="pointer-events-none absolute inset-0">
          <div className="absolute -left-20 -top-24 h-72 w-72 animate-aurora rounded-full bg-brand-500/50 blur-3xl" />
          <div className="absolute -bottom-28 right-10 h-72 w-72 animate-aurora-slow rounded-full bg-cyan-400/30 blur-3xl" />
          <div className="absolute right-1/3 top-0 h-56 w-56 animate-aurora rounded-full bg-fuchsia-500/25 blur-3xl [animation-delay:-6s]" />
          <div className="bg-grid absolute inset-0 opacity-40 [mask-image:linear-gradient(to_left,black,transparent_70%)]" />
        </div>
        <div className="relative flex flex-col gap-6 lg:flex-row lg:items-center lg:justify-between">
          <div className="max-w-2xl">
            <p className="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/10 px-3 py-1 text-xs font-medium text-white/80 backdrop-blur">
              <span aria-hidden="true" className="relative flex h-2 w-2">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
                <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-400" />
              </span>
              KnowledgeSphere Enterprise AI 
            </p>
            <h1 className="mt-4 text-3xl font-semibold tracking-tight sm:text-4xl">
              {greeting()}{firstName ? <>, <span className="gradient-text">{firstName}</span></> : null}
            </h1>
            <p className="mt-3 max-w-xl text-[15px] leading-7 text-white/70">
              Ask questions, search across every document, and keep your organization&apos;s knowledge one step away.
            </p>
          </div>
          <div className="flex flex-wrap gap-3">
            <Link href="/chat" className="group inline-flex h-11 items-center gap-2 rounded-xl bg-white px-5 text-sm font-semibold text-slate-900 shadow-lg transition hover:-translate-y-0.5 hover:shadow-xl">
              <Sparkles className="h-4 w-4 text-brand-600" />Ask AI
              <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
            </Link>
            <Link href="/upload" className="inline-flex h-11 items-center gap-2 rounded-xl border border-white/20 bg-white/10 px-5 text-sm font-semibold text-white backdrop-blur transition hover:-translate-y-0.5 hover:bg-white/15">
              <Upload className="h-4 w-4" />Upload
            </Link>
          </div>
        </div>
      </section>

      <WelcomeTips />
      <GettingStarted
        documents={documents.data ? items.length : null}
        chats={chatSessions.data ? chatSessions.data.length : null}
        knowledgeBases={knowledgeBases.data ? knowledgeBases.data.length : null}
        isAdmin={user?.role === "ADMIN"}
      />

      {documents.isError && (
        <div className="alert-error mb-6">Document data could not be loaded. Verify the backend is running and your session is valid.</div>
      )}
      {(knowledgeBases.isError || chatSessions.isError) && (
        <div className="alert-error mb-6">
          {knowledgeBases.isError && <p>Knowledge base count could not be loaded: {getApiError(knowledgeBases.error)}</p>}
          {chatSessions.isError && <p>AI conversation count could not be loaded: {getApiError(chatSessions.error)}</p>}
        </div>
      )}

      <section aria-label="Overview" className="stagger grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {metrics.map((metric) => <MetricCard key={metric.label} metric={metric} />)}
      </section>

      <section className="mt-6 grid gap-6 xl:grid-cols-[1fr_360px]">
        <article className="surface-card animate-fade-up overflow-hidden [animation-delay:150ms]">
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4 dark:border-white/[0.06]">
            <div>
              <h2 className="font-semibold">Recent documents</h2>
              <p className="muted">Latest uploads in your authorized documents</p>
            </div>
            <Link href="/documents" className="group inline-flex items-center gap-1 text-sm font-medium text-brand-600 dark:text-brand-300">
              View all<ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
            </Link>
          </div>
          {documents.isLoading ? (
            <div className="space-y-3 p-5">{[1, 2, 3, 4].map((item) => <div key={item} className="skeleton h-12" />)}</div>
          ) : items.length === 0 ? (
            <div className="empty-state">
              <div className="empty-state-icon"><FileText className="h-6 w-6" /></div>
              <p className="font-medium">No documents yet</p>
              <p className="muted mt-1">Upload your first file to start building knowledge.</p>
              <Link href="/upload" className="primary-button mt-5"><Upload className="h-4 w-4" />Upload a document</Link>
            </div>
          ) : (
            <div className="stagger divide-y divide-slate-100 dark:divide-white/[0.05]">
              {items.slice(0, 6).map((document) => (
                <Link key={document.id} href={`/documents/${document.id}`} className="group flex items-center gap-3 px-5 py-3 transition-colors hover:bg-brand-50/40 dark:hover:bg-white/[0.025]">
                  <FileIcon filename={document.filename} size="sm" />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{document.filename}</p>
                    <p className="text-xs text-slate-600 dark:text-zinc-400">{formatBytes(document.size_bytes)} · {new Date(document.created_at).toLocaleDateString()}</p>
                  </div>
                  <span className={statusBadgeClass(document.status)}>{formatStatus(document.status)}</span>
                  <ArrowUpRight aria-hidden="true" className="h-4 w-4 text-slate-400 transition group-hover:-translate-y-0.5 group-hover:translate-x-0.5 group-hover:text-brand-500" />
                </Link>
              ))}
            </div>
          )}
        </article>

        <aside className="surface-card animate-fade-up p-5 [animation-delay:220ms]">
          <h2 className="font-semibold">Quick actions</h2>
          <p className="muted">Jump straight into common tasks</p>
          <div className="stagger mt-4 grid gap-2.5">
            {quickActions.map((action) => (
              <Link
                key={action.href}
                href={action.href}
                className="group flex items-center gap-3 rounded-xl border border-slate-200/70 p-3 transition-all hover:-translate-y-0.5 hover:border-brand-200 hover:shadow-glow dark:border-white/[0.06] dark:hover:border-brand-400/30"
              >
                <span className={`flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br ${action.accent} text-white shadow-md transition-transform group-hover:scale-110`}>
                  <action.icon className="h-[18px] w-[18px]" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium">{action.label}</span>
                  <span className="block truncate text-xs text-slate-600 dark:text-zinc-400">{action.text}</span>
                </span>
                <ArrowRight aria-hidden="true" className="h-4 w-4 text-slate-400 transition group-hover:translate-x-0.5 group-hover:text-brand-500" />
              </Link>
            ))}
          </div>
        </aside>
      </section>
    </div>
  );
}
