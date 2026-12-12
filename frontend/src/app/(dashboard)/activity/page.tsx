"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Activity, BookOpen, FileText, KeyRound, LogIn, LogOut, RefreshCw, Trash2, Upload, UserCog, Users,
  type LucideIcon,
} from "lucide-react";
import { api, getApiError } from "@/lib/api";
import { PageHeader } from "@/components/ui/page-header";

type AuditEntry = { id: number; action: string; created_at: string; details: Record<string, unknown> };

// Icon and color for an audit action, chosen by keywords in its name.
function actionStyle(action: string): { icon: LucideIcon; className: string } {
  const value = action.toLowerCase();
  if (value.includes("delete") || value.includes("removed")) return { icon: Trash2, className: "from-red-500 to-rose-500" };
  if (value.includes("upload")) return { icon: Upload, className: "from-brand-500 to-violet-500" };
  if (value.includes("knowledge_base")) return { icon: BookOpen, className: "from-emerald-500 to-teal-500" };
  if (value.includes("workspace")) return { icon: Users, className: "from-cyan-500 to-sky-500" };
  if (value.includes("document")) return { icon: FileText, className: "from-sky-500 to-blue-500" };
  if (value.includes("logout")) return { icon: LogOut, className: "from-slate-500 to-slate-600" };
  if (value.includes("login") || value.includes("oauth")) return { icon: LogIn, className: "from-emerald-500 to-green-500" };
  if (value.includes("password")) return { icon: KeyRound, className: "from-amber-500 to-orange-500" };
  if (value.includes("refresh")) return { icon: RefreshCw, className: "from-slate-400 to-slate-500" };
  if (value.includes("profile") || value.includes("user") || value.includes("register")) return { icon: UserCog, className: "from-fuchsia-500 to-pink-500" };
  return { icon: Activity, className: "from-brand-500 to-cyan-400" };
}

function humanize(action: string) {
  const text = action.replace(/[_-]+/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export default function ActivityPage() {
  const logs = useQuery({
    queryKey: ["audit"],
    queryFn: async () => (await api.get("/admin/audit")).data as AuditEntry[],
  });
  return (
    <div className="page-shell">
      <PageHeader icon={Activity} eyebrow="Management" title="Activity logs" description="Security and administrative events." />
      {logs.isError && <div className="alert-error">{getApiError(logs.error)}</div>}
      {logs.isLoading && <div className="surface-card space-y-4 p-6">{[1, 2, 3, 4, 5].map((item) => <div key={item} className="skeleton h-12" />)}</div>}
      {logs.isSuccess && (
        <div className="surface-card animate-fade-up overflow-hidden">
          {(logs.data || []).length === 0 ? (
            <div className="empty-state">
              <div className="empty-state-icon"><Activity className="h-6 w-6" /></div>
              <p className="font-medium">No audit activity returned</p>
            </div>
          ) : (
            <ol className="stagger relative px-6 py-5">
              {logs.data.map((log, index) => {
                const style = actionStyle(log.action);
                const Icon = style.icon;
                return (
                  <li key={log.id} className="relative flex gap-4 pb-5 last:pb-0">
                    {index < logs.data.length - 1 && <span aria-hidden="true" className="absolute left-[17px] top-10 h-[calc(100%-2.5rem)] w-px bg-gradient-to-b from-slate-200 to-transparent dark:from-white/10" />}
                    <span className={`relative flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br ${style.className} text-white shadow-md`}>
                      <Icon className="h-4 w-4" />
                    </span>
                    <div className="min-w-0 flex-1 pt-1">
                      <p className="text-sm font-medium">{humanize(log.action)}</p>
                      <p className="mt-0.5 text-xs text-slate-400 dark:text-zinc-500">{new Date(log.created_at).toLocaleString()}</p>
                    </div>
                  </li>
                );
              })}
            </ol>
          )}
        </div>
      )}
    </div>
  );
}
