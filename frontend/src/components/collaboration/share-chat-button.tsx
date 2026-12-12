"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Link2, Loader2, Share2, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, getApiError } from "@/lib/api";
import { Dialog } from "@/components/ui/dialog";
import { toast } from "@/components/ui/toaster";

type ShareInfo = { session_id: number; token: string | null; path: string | null; shared_at: string | null };

function shareUrl(token: string) {
  return `${window.location.origin}/shared/${token}`;
}

/** Create, copy or revoke a read-only link to a chat for colleagues in the same organization. */
export function ShareChatButton({ sessionId, className }: { sessionId: number; className?: string }) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const queryClient = useQueryClient();
  const key = ["chat-share", sessionId];

  const info = useQuery({
    queryKey: key,
    queryFn: async () => (await api.get<ShareInfo>(`/shared-chats/sessions/${sessionId}`)).data,
    enabled: open,
  });
  const create = useMutation({
    mutationFn: async () => (await api.post<ShareInfo>(`/shared-chats/${sessionId}`)).data,
    onSuccess: (data) => queryClient.setQueryData(key, data),
    meta: { errorToast: "Couldn't create the link" },
  });
  const revoke = useMutation({
    mutationFn: async () => api.delete(`/shared-chats/${sessionId}`),
    onSuccess: () => {
      queryClient.setQueryData<ShareInfo>(key, (current) => current && { ...current, token: null, path: null, shared_at: null });
      toast.success("Link revoked", { description: "Colleagues can no longer open this chat." });
    },
    meta: { errorToast: "Couldn't revoke the link" },
  });

  const token = info.data?.token ?? null;

  async function copy() {
    if (!token) return;
    try {
      await navigator.clipboard.writeText(shareUrl(token));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
      toast.success("Link copied");
    } catch {
      toast.error("Couldn't copy the link", { description: "Select the link and copy it manually." });
    }
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className={className ?? "secondary-button h-9 px-3"}
        aria-haspopup="dialog"
        title="Share a read-only link with colleagues"
      >
        <Share2 className="h-4 w-4" aria-hidden="true" />
        <span>Share</span>
      </button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Share this conversation"
        description="Colleagues in your organization can read it, with its answers and sources. They can't continue it, and sources they aren't allowed to open stay unlinked."
        footer={<button type="button" className="secondary-button" onClick={() => setOpen(false)}>Done</button>}
      >
        {info.isLoading ? (
          <div className="skeleton h-20" aria-label="Loading sharing settings" />
        ) : info.isError ? (
          <p className="alert-error" role="alert">{getApiError(info.error)}</p>
        ) : token ? (
          <div className="space-y-3">
            <label htmlFor={`share-link-${sessionId}`} className="text-sm font-medium">Read-only link</label>
            <div className="flex gap-2">
              <input
                id={`share-link-${sessionId}`}
                readOnly
                value={shareUrl(token)}
                className="field min-w-0 flex-1 font-mono text-xs"
                onFocus={(event) => event.currentTarget.select()}
              />
              <button type="button" onClick={copy} className="primary-button shrink-0" aria-live="polite">
                {copied ? <Check className="h-4 w-4" aria-hidden="true" /> : <Copy className="h-4 w-4" aria-hidden="true" />}
                {copied ? "Copied" : "Copy link"}
              </button>
            </div>
            {info.data?.shared_at && (
              <p className="text-xs text-slate-600 dark:text-zinc-400">Shared since {new Date(info.data.shared_at).toLocaleString()}</p>
            )}
            <button
              type="button"
              onClick={() => revoke.mutate()}
              disabled={revoke.isPending}
              className="inline-flex items-center gap-2 text-sm font-medium text-red-700 hover:underline disabled:opacity-60 dark:text-red-300"
            >
              {revoke.isPending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <Trash2 className="h-4 w-4" aria-hidden="true" />}
              Revoke link
            </button>
          </div>
        ) : (
          <div className="flex flex-col items-start gap-3">
            <p className="text-sm text-slate-600 dark:text-zinc-400">This conversation isn&apos;t shared. Create a link to send it to a colleague.</p>
            <button type="button" onClick={() => create.mutate()} disabled={create.isPending} className="primary-button">
              {create.isPending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <Link2 className="h-4 w-4" aria-hidden="true" />}
              Create link
            </button>
          </div>
        )}
      </Dialog>
    </>
  );
}
