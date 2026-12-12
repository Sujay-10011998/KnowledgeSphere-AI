"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Bell, Building2, Check, Lock, Mail, Palette, Settings, UserCircle2 } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, getApiError, type NotificationPreference } from "@/lib/api";
import { useAuthStore } from "@/stores/auth";
import { InvitationsPanel, OrganizationOverview } from "@/components/organization/organization-panels";
import { useTheme, type Theme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { PageHeader } from "@/components/ui/page-header";

const tabs = [
  { id: "Profile", icon: UserCircle2 },
  { id: "Organization", icon: Building2 },
  { id: "Appearance", icon: Palette },
  { id: "Notifications", icon: Bell },
] as const;

function ThemePreview({ mode }: { mode: Theme }) {
  const dark = mode === "dark";
  return (
    <div className={cn("flex h-24 overflow-hidden rounded-xl border", dark ? "border-white/10 bg-[#07080f]" : "border-slate-200 bg-[#f5f6fb]")}>
      <div className={cn("w-1/4 space-y-1.5 border-r p-2", dark ? "border-white/10 bg-[#0a0b14]" : "border-slate-200 bg-white")}>
        <div className="h-2 w-2 rounded bg-gradient-to-br from-brand-500 to-cyan-400" />
        {[1, 2, 3].map((item) => <div key={item} className={cn("h-1.5 rounded", dark ? "bg-white/10" : "bg-slate-200")} />)}
      </div>
      <div className="flex-1 space-y-2 p-2.5">
        <div className="h-5 rounded-md bg-gradient-to-r from-brand-600 to-violet-500" />
        <div className="grid grid-cols-2 gap-1.5">
          {[1, 2].map((item) => <div key={item} className={cn("h-7 rounded-md", dark ? "bg-white/[0.06]" : "bg-white shadow-sm")} />)}
        </div>
      </div>
    </div>
  );
}

export default function SettingsPage() {
  const [tab, setTab] = useState<(typeof tabs)[number]["id"]>("Profile");
  const { theme, setTheme } = useTheme();
  const user = useAuthStore((state) => state.user);
  const canInvite = user?.organization_id != null && (user.role === "ADMIN" || user.role === "MANAGER");

  // /settings?tab=Notifications (linked from the notification bell)
  useEffect(() => {
    const requested = new URLSearchParams(window.location.search).get("tab");
    const match = tabs.find((item) => item.id.toLowerCase() === requested?.toLowerCase());
    if (match) setTab(match.id);
  }, []);
  return (
    <div className="page-shell">
      <PageHeader icon={Settings} eyebrow="Preferences" title="Settings" description="Manage your account and preferences." />
      <div className="grid gap-6 lg:grid-cols-[230px_1fr]">
        <nav className="surface-card h-fit space-y-0.5 p-2">
          {tabs.map((item) => (
            <button
              key={item.id}
              onClick={() => setTab(item.id)}
              className={cn(
                "flex h-10 w-full items-center gap-2.5 rounded-xl px-3 text-left text-sm font-medium transition",
                tab === item.id
                  ? "bg-gradient-to-r from-brand-500/[0.14] to-transparent text-brand-700 dark:from-brand-400/20 dark:text-white"
                  : "text-slate-600 hover:bg-slate-900/[0.04] dark:text-zinc-400 dark:hover:bg-white/[0.05]",
              )}
            >
              <item.icon className="h-4 w-4" />{item.id}
            </button>
          ))}
        </nav>
        <section key={tab} className="surface-card animate-fade-up p-6">
          {tab === "Profile" && (
            <div className="max-w-xl">
              <h2 className="font-semibold">Profile and security</h2>
              <p className="muted mt-2">Update your personal details, profile photo, and password.</p>
              <Link href="/profile" className="primary-button mt-5">Manage profile</Link>
            </div>
          )}
          {tab === "Appearance" && (
            <div>
              <h2 className="font-semibold">Appearance</h2>
              <p className="muted mt-1">Your choice is saved on this device.</p>
              <div className="mt-5 grid max-w-lg gap-4 sm:grid-cols-2">
                {(["light", "dark"] as const).map((mode) => (
                  <button
                    key={mode}
                    onClick={() => setTheme(mode)}
                    className={cn(
                      "group rounded-2xl border p-3 text-left transition-all hover:-translate-y-0.5",
                      theme === mode ? "border-brand-400 shadow-glow" : "border-slate-200 hover:border-brand-200 dark:border-white/10",
                    )}
                  >
                    <ThemePreview mode={mode} />
                    <span className="mt-3 flex items-center justify-between text-sm font-medium capitalize">
                      {mode}
                      {theme === mode && <span className="flex h-5 w-5 items-center justify-center rounded-full bg-gradient-to-br from-brand-500 to-violet-500 text-white"><Check className="h-3 w-3" /></span>}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
          {tab === "Notifications" && <NotificationSettings />}
          {tab === "Organization" && (
            <div className="space-y-5">
              <div>
                <h2 className="font-semibold">Organization</h2>
                <p className="muted mt-1">Share documents and knowledge with your team.</p>
              </div>
              <OrganizationOverview />
              {canInvite && <InvitationsPanel />}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

type PreferencesResponse = { items: NotificationPreference[]; email_delivery: "smtp" | "console" };

function Toggle({ checked, disabled, onChange, label }: { checked: boolean; disabled?: boolean; onChange: (value: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative h-6 w-11 shrink-0 rounded-full transition-colors focus-visible:ring-2 focus-visible:ring-brand-400 disabled:cursor-not-allowed disabled:opacity-60",
        checked ? "bg-gradient-to-r from-brand-500 to-violet-500" : "bg-slate-200 dark:bg-white/10",
      )}
    >
      <span className={cn("absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow transition-transform", checked && "translate-x-5")} />
    </button>
  );
}

function NotificationSettings() {
  const queryClient = useQueryClient();
  const preferences = useQuery({
    queryKey: ["notification-preferences"],
    queryFn: async () => (await api.get<PreferencesResponse>("/notifications/preferences")).data,
  });
  const save = useMutation({
    mutationFn: async (change: { type: string; channel: "in_app" | "email"; value: boolean }) =>
      (await api.put<PreferencesResponse>("/notifications/preferences", {
        preferences: { [change.type]: { [change.channel]: change.value } },
      })).data,
    onMutate: async (change) => {
      await queryClient.cancelQueries({ queryKey: ["notification-preferences"] });
      const previous = queryClient.getQueryData<PreferencesResponse>(["notification-preferences"]);
      if (previous) {
        queryClient.setQueryData<PreferencesResponse>(["notification-preferences"], {
          ...previous,
          items: previous.items.map((item) => (item.type === change.type ? { ...item, [change.channel]: change.value } : item)),
        });
      }
      return { previous };
    },
    onError: (_error, _change, context) => {
      if (context?.previous) queryClient.setQueryData(["notification-preferences"], context.previous);
    },
    onSuccess: (data) => queryClient.setQueryData(["notification-preferences"], data),
    meta: { errorToast: "Couldn't save your notification settings" },
  });

  return (
    <div>
      <h2 className="font-semibold">Notifications</h2>
      <p className="muted mt-1">Choose what you hear about, in the app and by email. Changes are saved immediately.</p>
      {preferences.data?.email_delivery === "console" && (
        <p className="alert-warning mt-4 flex max-w-2xl items-start gap-2"><Mail className="mt-px h-3.5 w-3.5 shrink-0" />Email delivery isn&apos;t configured on this server yet, so email notifications are logged instead of sent.</p>
      )}
      {preferences.isError && <div className="alert-error mt-4 max-w-2xl">{getApiError(preferences.error)}</div>}
      {preferences.isLoading && <div className="mt-5 max-w-2xl space-y-3">{[1, 2, 3, 4].map((item) => <div key={item} className="skeleton h-16" />)}</div>}
      {preferences.data && (
        <div className="mt-5 max-w-2xl overflow-hidden rounded-xl border border-slate-200 dark:border-white/10">
          <div className="grid grid-cols-[1fr_4.5rem_4.5rem] items-center gap-2 border-b border-slate-100 bg-slate-50/70 px-4 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400 dark:border-white/[0.06] dark:bg-white/[0.02]">
            <span>Event</span><span className="text-center">In-app</span><span className="text-center">Email</span>
          </div>
          {preferences.data.items.map((item) => (
            <div key={item.type} className="grid grid-cols-[1fr_4.5rem_4.5rem] items-center gap-2 border-b border-slate-100 px-4 py-3.5 last:border-0 dark:border-white/[0.05]">
              <div className="min-w-0">
                <p className="flex items-center gap-1.5 text-sm font-medium">{item.label}{item.in_app_locked && <Lock className="h-3 w-3 text-slate-400" aria-label="Always on" />}</p>
                <p className="mt-0.5 text-xs text-slate-500 dark:text-zinc-500">{item.description}</p>
              </div>
              <div className="flex justify-center">
                <Toggle
                  label={`${item.label}: in-app`}
                  checked={item.in_app}
                  disabled={item.in_app_locked}
                  onChange={(value) => save.mutate({ type: item.type, channel: "in_app", value })}
                />
              </div>
              <div className="flex justify-center">
                <Toggle label={`${item.label}: email`} checked={item.email} onChange={(value) => save.mutate({ type: item.type, channel: "email", value })} />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
