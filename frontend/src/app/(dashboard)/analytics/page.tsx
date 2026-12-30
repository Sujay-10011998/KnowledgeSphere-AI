"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, BarChart3, Building2, FileText, Users, type LucideIcon } from "lucide-react";
import { api, getApiError } from "@/lib/api";
import { formatBytes } from "@/lib/utils";
import { useCountUp } from "@/lib/use-count-up";
import { PageHeader } from "@/components/ui/page-header";

type Analytics = {
  users: number;
  active_users: number;
  inactive_users: number;
  documents: number;
  document_statuses: Record<string, number>;
  storage_bytes: number;
  organization_id: number | null;
  organization_name: string | null;
  organization_active: boolean | null;
  unassigned_users: number | null;
};

function StatTile({
  label,
  value,
  icon: Icon,
  accent,
  detail,
  href,
  action,
  text,
}: {
  label: string;
  value: number | null;
  icon: LucideIcon;
  accent: string;
  detail: string;
  href: string;
  action: string;
  text?: string;
}) {
  const animated = useCountUp(value ?? 0);
  const displayValue = text ?? animated;
  return (
    <Link
      href={href}
      aria-label={`${label}: ${displayValue}. ${detail}. ${action}`}
      className="surface-card card-hover group relative flex min-h-48 flex-col overflow-hidden p-6 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400"
    >
      <div className={`pointer-events-none absolute -right-10 -top-10 h-32 w-32 rounded-full bg-gradient-to-br ${accent} opacity-20 blur-2xl transition-opacity duration-500 group-hover:opacity-40`} />
      <div className="relative flex items-start justify-between gap-3">
        <p className="text-sm font-medium text-slate-500 dark:text-zinc-400">{label}</p>
        <span className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br ${accent} text-white shadow-lg transition-transform duration-300 group-hover:rotate-6 group-hover:scale-110`}>
          <Icon className="h-5 w-5" />
        </span>
      </div>
      <p className={`relative mt-3 truncate font-semibold tabular-nums tracking-tight ${text ? "text-xl sm:text-2xl" : "text-4xl"}`} title={text}>
        {displayValue}
      </p>
      <div className="relative mt-auto flex items-end justify-between gap-3 pt-3">
        <p className="muted text-sm">{detail}</p>
        <span className="flex shrink-0 items-center gap-1 text-xs font-semibold text-brand-600 transition-colors group-hover:text-brand-500 dark:text-brand-300">
          {action}<ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
        </span>
      </div>
    </Link>
  );
}

function statusSummary(statuses: Record<string, number>) {
  const labels: Record<string, string> = {
    completed: "ready",
    failed: "failed",
    partial: "partial",
    processing: "processing",
    queued: "queued",
    uploaded: "uploaded",
  };
  const entries = Object.entries(statuses)
    .filter(([, count]) => count > 0)
    .sort(([left], [right]) => left.localeCompare(right));
  return entries.length
    ? entries.map(([status, count]) => `${count} ${labels[status] ?? status}`).join(" · ")
    : "No documents yet";
}

export default function AnalyticsPage() {
  const analytics = useQuery({
    queryKey: ["analytics"],
    queryFn: async () => (await api.get<Analytics>("/admin/analytics")).data,
  });
  const data = analytics.data;
  const organizationLabel = data?.organization_id == null
    ? "Personal account"
    : data.organization_name || `Organization #${data.organization_id}`;

  return (
    <div className="page-shell">
      <PageHeader
        icon={BarChart3}
        eyebrow="Insights"
        title="Analytics"
        description="Explore document health, team membership and organization details."
      />
      {analytics.isError && <div className="alert-error">{getApiError(analytics.error)}</div>}
      {analytics.isLoading && <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-48 rounded-2xl" />)}</div>}
      {data && (
        <div className="stagger grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <StatTile
            label="Documents"
            value={data.documents}
            icon={FileText}
            accent="from-brand-500 to-violet-500"
            detail={`${formatBytes(data.storage_bytes)} stored · ${statusSummary(data.document_statuses)}`}
            href="/documents"
            action="View documents"
          />
          <StatTile
            label="Users"
            value={data.users}
            icon={Users}
            accent="from-cyan-500 to-sky-500"
            detail={`${data.active_users} active · ${data.inactive_users} inactive${data.unassigned_users == null ? "" : ` · ${data.unassigned_users} unassigned`}`}
            href={data.organization_id == null ? "/profile" : "/users"}
            action={data.organization_id == null ? "View your account" : "View all members"}
          />
          <StatTile
            label="Organization"
            value={null}
            text={organizationLabel}
            icon={Building2}
            accent="from-fuchsia-500 to-pink-500"
            detail={data.organization_id == null ? "No organization is linked to this account" : data.organization_active ? "Organization active" : "Organization inactive"}
            href="/settings?tab=Organization"
            action="View organization"
          />
        </div>
      )}
    </div>
  );
}
