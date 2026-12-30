"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Activity, ArrowRight, BarChart3, Building2, Coins, FileText, MailPlus, ShieldCheck, ThumbsUp, Users } from "lucide-react";
import { useEffect, useState } from "react";
import { api, getApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import { PageHeader } from "@/components/ui/page-header";
import { FeedbackReportPanel, UsageDashboard } from "@/components/admin/usage-dashboard";
import { InvitationsPanel, MembersPanel, OrganizationOverview } from "@/components/organization/organization-panels";

type Analytics = { users: number; documents: number; organization_id: number | null; unassigned_users?: number | null };

const tabs = [
  { id: "overview", label: "Overview", icon: ShieldCheck },
  { id: "organization", label: "Organization", icon: Building2 },
  { id: "members", label: "Members", icon: Users },
  { id: "invitations", label: "Invitations", icon: MailPlus },
  { id: "usage", label: "Usage & cost", icon: Coins },
  { id: "feedback", label: "Answer feedback", icon: ThumbsUp },
] as const;
type TabId = (typeof tabs)[number]["id"];

const shortcuts = [
  { label: "Manage users", text: "Roles and access", href: "/users", icon: Users, accent: "from-cyan-500 to-sky-500" },
  { label: "Activity logs", text: "Audit trail", href: "/activity", icon: Activity, accent: "from-fuchsia-500 to-pink-500" },
  { label: "Analytics", text: "Usage overview", href: "/analytics", icon: BarChart3, accent: "from-emerald-500 to-teal-500" },
];

export default function AdminPage() {
  const user = useAuthStore((state) => state.user);
  const [tab, setTab] = useState<TabId>("overview");
  const hasOrganization = user?.organization_id != null;

  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get("tab");
    if (tabs.some((item) => item.id === requested)) setTab(requested as TabId);
  }, []);

  function select(id: TabId) {
    setTab(id);
    window.history.replaceState(null, "", id === "overview" ? window.location.pathname : `?tab=${id}`);
  }

  const analytics = useQuery({
    queryKey: ["admin-analytics"],
    queryFn: async () => (await api.get("/admin/analytics")).data as Analytics,
    enabled: tab === "overview",
  });

  if (user && user.role !== "ADMIN") {
    return (
      <div className="page-shell">
        <PageHeader icon={ShieldCheck} eyebrow="Administration" title="Admin panel" />
        <div className="surface-card empty-state">
          <div className="empty-state-icon"><ShieldCheck className="h-6 w-6" /></div>
          <p className="font-medium">Administrators only</p>
          <p className="muted mt-1">Ask an organization administrator for access.</p>
        </div>
      </div>
    );
  }

  return (
    <div className="page-shell">
      <PageHeader icon={ShieldCheck} eyebrow="Administration" title="Admin panel" description="Organization, members, invitations, model usage and answer quality." />
      <div className="mb-6 flex gap-1 overflow-x-auto rounded-2xl border border-slate-200/70 bg-white/60 p-1 backdrop-blur dark:border-white/[0.07] dark:bg-white/[0.02]" role="tablist">
        {tabs.map((item) => (
          <button
            key={item.id}
            role="tab"
            aria-selected={tab === item.id}
            onClick={() => select(item.id)}
            className={cn(
              "flex h-9 shrink-0 items-center gap-2 rounded-xl px-3 text-sm font-medium transition",
              tab === item.id ? "bg-gradient-to-br from-brand-500 to-violet-500 text-white shadow-glow" : "text-slate-600 hover:bg-slate-900/[0.04] dark:text-zinc-400 dark:hover:bg-white/[0.05]",
            )}
          >
            <item.icon className="h-4 w-4" />{item.label}
          </button>
        ))}
      </div>

      <div key={tab} className="animate-fade-up">
        {tab === "overview" && (
          <>
            {analytics.isError && <div className="alert-error">{getApiError(analytics.error)}</div>}
            {analytics.isLoading && <div className="skeleton h-28 rounded-2xl" />}
            {analytics.isSuccess && (
              <div className="surface-card flex flex-col gap-5 p-6 sm:flex-row sm:items-center">
                <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-emerald-500 to-teal-500 text-white shadow-md"><ShieldCheck className="h-6 w-6" /></span>
                <div className="flex-1">
                  <p className="font-semibold">Authorized administrator view</p>
                  <p className="muted">{hasOrganization ? "Your organization at a glance" : "Personal account — create an organization to invite people"}</p>
                </div>
                <div className="flex gap-6">
                  <div><p className="text-2xl font-semibold tabular-nums">{analytics.data.users}</p><p className="muted flex items-center gap-1"><Users className="h-3.5 w-3.5" />{hasOrganization ? "Members" : "Users"}</p></div>
                  <div><p className="text-2xl font-semibold tabular-nums">{analytics.data.documents}</p><p className="muted flex items-center gap-1"><FileText className="h-3.5 w-3.5" />Documents</p></div>
                  {!!analytics.data.unassigned_users && (
                    <button onClick={() => select("members")} className="text-left" title="People who signed up but aren't in your organization: invite them from Members">
                      <p className="text-2xl font-semibold tabular-nums text-amber-600 dark:text-amber-400">{analytics.data.unassigned_users}</p>
                      <p className="muted flex items-center gap-1"><Users className="h-3.5 w-3.5" />Not in organization</p>
                    </button>
                  )}
                </div>
              </div>
            )}
            <div className="stagger mt-6 grid gap-4 sm:grid-cols-3">
              {shortcuts.map((item) => (
                <Link key={item.href} href={item.href} className="surface-card card-hover group flex items-center gap-4 p-5">
                  <span className={`flex h-11 w-11 items-center justify-center rounded-xl bg-gradient-to-br ${item.accent} text-white shadow-md transition-transform group-hover:scale-110`}><item.icon className="h-5 w-5" /></span>
                  <span className="flex-1"><span className="block font-medium">{item.label}</span><span className="muted block">{item.text}</span></span>
                  <ArrowRight className="h-4 w-4 text-slate-300 transition group-hover:translate-x-1 group-hover:text-brand-500" />
                </Link>
              ))}
            </div>
          </>
        )}
        {tab === "organization" && <OrganizationOverview />}
        {tab === "members" && (hasOrganization ? <MembersPanel /> : <NeedsOrganization onCreate={() => select("organization")} />)}
        {tab === "invitations" && (hasOrganization ? <InvitationsPanel /> : <NeedsOrganization onCreate={() => select("organization")} />)}
        {tab === "usage" && <UsageDashboard />}
        {tab === "feedback" && <FeedbackReportPanel />}
      </div>
    </div>
  );
}

function NeedsOrganization({ onCreate }: { onCreate: () => void }) {
  return (
    <div className="surface-card empty-state">
      <div className="empty-state-icon"><Building2 className="h-6 w-6" /></div>
      <p className="font-medium">No organization yet</p>
      <p className="muted mt-1">Create an organization first, then invite and manage members.</p>
      <button onClick={onCreate} className="primary-button mt-5"><Building2 className="h-4 w-4" />Create organization</button>
    </div>
  );
}
