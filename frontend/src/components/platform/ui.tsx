"use client";

import { Check, Copy, ShieldCheck, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { PageHeader } from "@/components/ui/page-header";
import { toast } from "@/components/ui/toaster";

export function KpiTile({ icon: Icon, label, value, hint }: { icon: LucideIcon; label: string; value: string; hint?: string }) {
  return (
    <div className="surface-card p-4">
      <p className="flex items-center gap-1.5 text-xs font-medium text-slate-500 dark:text-zinc-400"><Icon className="h-3.5 w-3.5" aria-hidden="true" />{label}</p>
      <p className="mt-2 text-2xl font-semibold tabular-nums tracking-tight">{value}</p>
      {hint && <p className="mt-0.5 text-xs text-slate-400">{hint}</p>}
    </div>
  );
}

export function AdminOnly({ icon, title }: { icon: LucideIcon; title: string }) {
  return (
    <div className="page-shell">
      <PageHeader icon={icon} eyebrow="Administration" title={title} />
      <div className="surface-card empty-state">
        <div className="empty-state-icon"><ShieldCheck className="h-6 w-6" /></div>
        <p className="font-medium">Administrators only</p>
        <p className="muted mt-1">Ask an organization administrator for access.</p>
      </div>
    </div>
  );
}

export function CopyButton({ value, label = "Copy" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error("Could not copy", { description: "Select the text and copy it manually." });
    }
  }
  return (
    <button type="button" onClick={copy} className="secondary-button h-8 shrink-0 px-3 text-xs" aria-label={copied ? "Copied" : label}>
      {copied ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
      {copied ? "Copied" : label}
    </button>
  );
}

/** A secret shown once, with a copy button and a warning. */
export function ShowOnce({ title, value, onDismiss }: { title: string; value: string; onDismiss: () => void }) {
  return (
    <div className="rounded-2xl border border-emerald-200 bg-emerald-50/80 p-4 dark:border-emerald-400/20 dark:bg-emerald-400/10" role="status">
      <p className="text-sm font-semibold text-emerald-800 dark:text-emerald-200">{title}</p>
      <p className="mt-1 text-xs text-emerald-700 dark:text-emerald-300">Copy it now: it will not be shown again.</p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <code className="min-w-0 flex-1 break-all rounded-lg bg-white px-3 py-2 font-mono text-xs text-slate-800 dark:bg-black/30 dark:text-zinc-100">{value}</code>
        <CopyButton value={value} />
        <button type="button" onClick={onDismiss} className="secondary-button h-8 px-3 text-xs">Done</button>
      </div>
    </div>
  );
}
