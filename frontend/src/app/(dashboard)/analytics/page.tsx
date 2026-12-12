"use client";

import { useQuery } from "@tanstack/react-query";
import { BarChart3, Building2, FileText, Users, type LucideIcon } from "lucide-react";
import { api, getApiError } from "@/lib/api";
import { useCountUp } from "@/lib/use-count-up";
import { PageHeader } from "@/components/ui/page-header";

type Analytics = { users: number; documents: number; organization_id: number | null };

function StatTile({ label, value, icon: Icon, accent, text }: { label: string; value: number | null; icon: LucideIcon; accent: string; text?: string }) {
  const animated = useCountUp(value ?? 0);
  return (
    <article className="surface-card card-hover group relative overflow-hidden p-6">
      <div className={`pointer-events-none absolute -right-10 -top-10 h-32 w-32 rounded-full bg-gradient-to-br ${accent} opacity-20 blur-2xl transition-opacity duration-500 group-hover:opacity-40`} />
      <div className="relative flex items-start justify-between">
        <p className="text-sm font-medium text-slate-500 dark:text-zinc-400">{label}</p>
        <span className={`flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br ${accent} text-white shadow-lg transition-transform duration-300 group-hover:rotate-6 group-hover:scale-110`}><Icon className="h-5 w-5" /></span>
      </div>
      <p className="relative mt-3 text-4xl font-semibold tabular-nums tracking-tight">{text ?? animated}</p>
    </article>
  );
}

export default function AnalyticsPage() {
  const analytics = useQuery({
    queryKey: ["analytics"],
    queryFn: async () => (await api.get("/admin/analytics")).data as Analytics,
  });
  return (
    <div className="page-shell">
      <PageHeader icon={BarChart3} eyebrow="Insights" title="Analytics" description="Organization usage available from the backend." />
      {analytics.isError && <div className="alert-error">{getApiError(analytics.error)}</div>}
      {analytics.isLoading && <div className="grid gap-4 sm:grid-cols-3">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-36 rounded-2xl" />)}</div>}
      {analytics.isSuccess && (
        <div className="stagger grid gap-4 sm:grid-cols-3">
          <StatTile label="Documents" value={analytics.data.documents} icon={FileText} accent="from-brand-500 to-violet-500" />
          <StatTile label="Users" value={analytics.data.users} icon={Users} accent="from-cyan-500 to-sky-500" />
          <StatTile label="Organization" value={null} text={analytics.data.organization_id != null ? `#${analytics.data.organization_id}` : "—"} icon={Building2} accent="from-fuchsia-500 to-pink-500" />
        </div>
      )}
    </div>
  );
}
