"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Flag, Loader2, MessageSquare, Pin } from "lucide-react";
import { useId, useState } from "react";
import { api, getApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import { Dialog } from "@/components/ui/dialog";
import { toast } from "@/components/ui/toaster";
import { CommentsPanel, type CommentItem } from "@/components/collaboration/comments-panel";

const iconButton = "ghost-icon-button h-8 w-8";

/** Report an answer as wrong: it goes to the administrators' review queue. */
export function FlagAnswerButton({ messageId, shareToken }: { messageId: number; shareToken?: string | null }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [flagged, setFlagged] = useState(false);
  const reasonId = useId();
  const flag = useMutation({
    mutationFn: async () => (await api.post("/reviews/flags", { message_id: messageId, reason: reason.trim(), share_token: shareToken || undefined })).data,
    onSuccess: () => {
      setFlagged(true);
      setOpen(false);
      setReason("");
      toast.success("Thanks, the answer was flagged", { description: "An administrator will review it; you'll be notified." });
    },
    onError: (error) => toast.error("Couldn't flag the answer", { description: getApiError(error) }),
  });

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className={cn(iconButton, flagged && "!text-amber-600 dark:!text-amber-300")}
        aria-label={flagged ? "Answer flagged as wrong" : "Flag answer as wrong"}
        aria-haspopup="dialog"
        title={flagged ? "Flagged for review" : "Report this answer as wrong"}
      >
        <Flag className="h-4 w-4" aria-hidden="true" fill={flagged ? "currentColor" : "none"} />
      </button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Flag this answer as wrong"
        description="Administrators review flagged answers, correct them and can pin the right answer for everyone."
        footer={
          <>
            <button type="button" className="secondary-button" onClick={() => setOpen(false)}>Cancel</button>
            <button type="button" className="primary-button" disabled={flag.isPending} onClick={() => flag.mutate()}>
              {flag.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}Send for review
            </button>
          </>
        }
      >
        <label htmlFor={reasonId} className="mb-1.5 block text-sm font-medium">What&apos;s wrong? <span className="font-normal text-slate-600 dark:text-zinc-400">(optional)</span></label>
        <textarea
          id={reasonId}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          maxLength={2000}
          rows={4}
          data-autofocus
          className="field h-auto resize-y py-2"
          placeholder="e.g. The policy changed in 2026: it's 25 days now."
        />
      </Dialog>
    </>
  );
}

/** Approve an answer as an FAQ: later questions that match it get this answer first. */
export function PinFaqButton({ messageId, knowledgeBaseId, shareToken }: { messageId: number; knowledgeBaseId?: number | null; shareToken?: string | null }) {
  const user = useAuthStore((state) => state.user);
  const [open, setOpen] = useState(false);
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState<"kb" | "all">(knowledgeBaseId ? "kb" : "all");
  const [pinned, setPinned] = useState(false);
  const questionId = useId();
  const canPin = !user?.organization_id || user.role === "ADMIN" || user.role === "MANAGER" || Boolean(knowledgeBaseId);
  const pin = useMutation({
    mutationFn: async () => (await api.post("/faq/", {
      message_id: messageId,
      knowledge_base_id: scope === "kb" && knowledgeBaseId ? knowledgeBaseId : undefined,
      question: question.trim() || undefined,
      share_token: shareToken || undefined,
    })).data,
    onSuccess: () => {
      setPinned(true);
      setOpen(false);
      toast.success("Pinned as an approved answer", { description: "Matching questions will get this answer first." });
    },
    onError: (error) => toast.error("Couldn't pin the answer", { description: getApiError(error) }),
  });
  if (!canPin) return null;

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className={cn(iconButton, pinned && "!text-brand-600 dark:!text-brand-300")}
        aria-label={pinned ? "Pinned as FAQ" : "Pin as approved FAQ answer"}
        aria-haspopup="dialog"
        title="Pin as an approved answer"
      >
        <Pin className="h-4 w-4" aria-hidden="true" fill={pinned ? "currentColor" : "none"} />
      </button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Pin as an approved answer"
        description="When someone asks the same (or a very similar) question, this answer and its sources are served first."
        footer={
          <>
            <button type="button" className="secondary-button" onClick={() => setOpen(false)}>Cancel</button>
            <button type="button" className="primary-button" disabled={pin.isPending} onClick={() => pin.mutate()}>
              {pin.isPending && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}Pin answer
            </button>
          </>
        }
      >
        <div className="space-y-4">
          <div>
            <label htmlFor={questionId} className="mb-1.5 block text-sm font-medium">Question</label>
            <input
              id={questionId}
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              className="field"
              maxLength={2000}
              placeholder="Defaults to the question that was asked"
              data-autofocus
            />
          </div>
          {knowledgeBaseId ? (
            <fieldset>
              <legend className="mb-1.5 text-sm font-medium">Applies to</legend>
              <div className="flex flex-col gap-1.5 text-sm">
                <label className="flex items-center gap-2">
                  <input type="radio" name={`${questionId}-scope`} checked={scope === "kb"} onChange={() => setScope("kb")} />
                  This knowledge base only
                </label>
                <label className="flex items-center gap-2">
                  <input type="radio" name={`${questionId}-scope`} checked={scope === "all"} onChange={() => setScope("all")} />
                  Every question in the organization
                </label>
              </div>
            </fieldset>
          ) : null}
        </div>
      </Dialog>
    </>
  );
}

/** Open the comments of an answer in a side drawer. */
export function AnswerCommentsButton({ messageId, shareToken }: { messageId: number; shareToken?: string | null }) {
  const [open, setOpen] = useState(false);
  // The count shows on the button once loaded (cheap: one small list per answer, cached).
  const comments = useQuery({
    queryKey: ["comments", "message", messageId],
    queryFn: async () => (await api.get<CommentItem[]>("/comments/", {
      params: { target_type: "message", target_id: messageId, share_token: shareToken || undefined },
    })).data,
    staleTime: 60_000,
    retry: false,
  });
  const count = comments.data?.length ?? 0;
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className={cn(iconButton, "relative w-auto min-w-8 gap-1 px-1.5")}
        aria-label={count ? `Comments (${count})` : "Comment on this answer"}
        aria-haspopup="dialog"
        title="Comments"
      >
        <MessageSquare className="h-4 w-4" aria-hidden="true" />
        {count > 0 && <span className="text-xs font-medium tabular-nums">{count}</span>}
      </button>
      <Dialog open={open} onClose={() => setOpen(false)} variant="drawer" title="Comments on this answer" description="Discuss the answer with colleagues; type @ to mention someone.">
        <CommentsPanel targetType="message" targetId={messageId} shareToken={shareToken} />
      </Dialog>
    </>
  );
}
