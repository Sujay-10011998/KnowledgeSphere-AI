"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, AtSign, Bell, BookmarkCheck, CheckCheck, FileCheck2, FileWarning, Flag, Settings2, ShieldAlert, UserPlus, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, type NotificationItem } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";

const ICONS: Record<string, typeof Bell> = {
  document_processed: FileCheck2,
  document_failed: FileWarning,
  invitation_accepted: UserPlus,
  member_joined: UserPlus,
  security: ShieldAlert,
  mention: AtSign,
  answer_flagged: Flag,
  flag_reviewed: CheckCheck,
  saved_search_match: BookmarkCheck,
};
const TONES: Record<string, string> = {
  document_processed: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-300",
  document_failed: "bg-red-500/10 text-red-600 dark:text-red-300",
  security: "bg-amber-500/10 text-amber-600 dark:text-amber-300",
  answer_flagged: "bg-amber-500/10 text-amber-600 dark:text-amber-300",
  flag_reviewed: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-300",
};

type NotificationList = { items: NotificationItem[]; total: number; unread_count: number };

export function NotificationBell() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const panelRef = useRef<HTMLDivElement>(null);

  const unread = useQuery({
    queryKey: ["notifications", "unread"],
    queryFn: async () => (await api.get<{ unread_count: number }>("/notifications/unread-count")).data.unread_count,
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
  });
  const list = useQuery({
    queryKey: ["notifications", "list"],
    queryFn: async () => (await api.get<NotificationList>("/notifications/", { params: { limit: 15 } })).data,
    enabled: open,
    staleTime: 0,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["notifications"] });
  const markRead = useMutation({ mutationFn: (id: number) => api.post(`/notifications/${id}/read`), onSuccess: refresh });
  const markAll = useMutation({ mutationFn: () => api.post("/notifications/read-all"), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (id: number) => api.delete(`/notifications/${id}`), onSuccess: refresh });

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      if (panelRef.current && !panelRef.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        panelRef.current?.querySelector<HTMLButtonElement>("button[aria-haspopup]")?.focus();
      }
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const count = unread.data ?? 0;

  function openItem(item: NotificationItem) {
    if (!item.is_read) markRead.mutate(item.id);
    if (item.link) {
      setOpen(false);
      router.push(item.link);
    }
  }

  return (
    <div ref={panelRef} className="relative">
      <button
        onClick={() => setOpen((value) => !value)}
        className="relative flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200/80 bg-white/70 transition hover:border-brand-200 dark:border-white/10 dark:bg-white/[0.03]"
        aria-label={count ? `Notifications, ${count} unread` : "Notifications"}
        aria-expanded={open}
        aria-haspopup="dialog"
      >
        <Bell className="h-4 w-4" />
        {count > 0 && (
          <span className="absolute -right-1 -top-1 flex h-[18px] min-w-[18px] animate-scale-in items-center justify-center rounded-full bg-gradient-to-br from-rose-500 to-fuchsia-500 px-1 text-[10px] font-bold text-white ring-2 ring-white dark:ring-[#07080f]">
            {count > 99 ? "99+" : count}
          </span>
        )}
      </button>
      {open && (
        <div role="dialog" aria-label="Notifications" className="surface-card modal-panel absolute right-0 top-11 z-50 w-[min(24rem,calc(100vw-2rem))] overflow-hidden !bg-white/95 dark:!bg-[#0e1018]/95">
          <div className="flex items-center justify-between gap-2 border-b border-slate-100 px-4 py-3 dark:border-white/[0.06]">
            <p className="text-sm font-semibold">Notifications</p>
            <div className="flex items-center gap-1">
              <button onClick={() => markAll.mutate()} disabled={count === 0 || markAll.isPending} className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-brand-700 transition hover:bg-brand-500/10 disabled:opacity-40 dark:text-brand-300">
                <CheckCheck className="h-3.5 w-3.5" />Mark all read
              </button>
              <Link href="/settings?tab=Notifications" onClick={() => setOpen(false)} className="ghost-icon-button" aria-label="Notification settings" title="Notification settings">
                <Settings2 className="h-4 w-4" />
              </Link>
            </div>
          </div>
          <div className="max-h-[60vh] overflow-y-auto">
            {list.isLoading && <div className="space-y-2 p-3">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-14" />)}</div>}
            {list.isError && <p className="flex items-center gap-2 p-4 text-sm text-red-500"><AlertCircle className="h-4 w-4" />Couldn&apos;t load notifications.</p>}
            {list.data && list.data.items.length === 0 && (
              <div className="px-6 py-10 text-center">
                <div className="empty-state-icon mx-auto h-12 w-12"><Bell className="h-5 w-5" /></div>
                <p className="text-sm font-medium">You&apos;re all caught up</p>
                <p className="muted mt-1 text-xs">Document processing results and account alerts appear here.</p>
              </div>
            )}
            {list.data?.items.map((item) => {
              const Icon = ICONS[item.type] ?? Bell;
              return (
                <div key={item.id} className={cn("group relative flex gap-3 border-b border-slate-100 px-4 py-3 last:border-0 dark:border-white/[0.05]", !item.is_read && "bg-brand-500/[0.04]")}>
                  <span className={cn("mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg", TONES[item.type] ?? "bg-brand-500/10 text-brand-600 dark:text-brand-300")}>
                    <Icon className="h-4 w-4" aria-hidden="true" />
                  </span>
                  <button onClick={() => openItem(item)} className="min-w-0 flex-1 text-left">
                    <p className={cn("text-sm", !item.is_read ? "font-semibold" : "font-medium text-slate-700 dark:text-zinc-300")}>{item.title}</p>
                    {item.body && <p className="mt-0.5 line-clamp-2 text-xs leading-5 text-slate-600 dark:text-zinc-400">{item.body}</p>}
                    <p className="mt-1 text-[11px] text-slate-600 dark:text-zinc-400">{formatRelativeTime(item.created_at)}</p>
                  </button>
                  {!item.is_read && <span className="absolute right-3 top-4 h-2 w-2 rounded-full bg-brand-500 group-hover:hidden" role="img" aria-label="Unread" />}
                  <button onClick={() => remove.mutate(item.id)} className="ghost-icon-button hidden h-7 w-7 shrink-0 group-hover:inline-flex focus:inline-flex" aria-label="Delete notification" title="Delete">
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
