"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AtSign, Loader2, MessageSquare, Pencil, Send, Trash2 } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { api, getApiError } from "@/lib/api";
import {
  activeMentionQuery, insertMention, mentionedIds, parseCommentBody, plainCommentText, type MentionUser,
} from "@/lib/collaboration";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import { UserAvatar } from "@/components/profile/user-avatar";
import { toast } from "@/components/ui/toaster";

export type CommentItem = {
  id: number;
  target_type: "document" | "message";
  target_id: number;
  body: string;
  mentions: { id: number; name: string }[];
  author: { id: number; name: string };
  created_at: string;
  updated_at: string | null;
  can_edit: boolean;
  can_delete: boolean;
};

type Props = {
  targetType: "document" | "message";
  targetId: number;
  /** For answers in a chat shared with the viewer. */
  shareToken?: string | null;
  className?: string;
};

function CommentBody({ body }: { body: string }) {
  return (
    <p className="whitespace-pre-wrap break-words text-sm leading-6 text-slate-800 dark:text-zinc-200">
      {parseCommentBody(body).map((part, index) =>
        part.type === "text" ? (
          <span key={index}>{part.text}</span>
        ) : (
          <span key={index} className="rounded-md bg-brand-50 px-1 font-medium text-brand-700 dark:bg-brand-400/15 dark:text-brand-200">
            @{part.name}
          </span>
        ),
      )}
    </p>
  );
}

/** A textarea with @-mention autocomplete of colleagues in the same organization. */
function MentionComposer({
  value, onChange, onSubmit, label, placeholder, autoFocus = false, disabled = false,
}: {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  label: string;
  placeholder?: string;
  autoFocus?: boolean;
  disabled?: boolean;
}) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const listId = useId();
  const [mention, setMention] = useState<{ query: string; start: number } | null>(null);
  const [highlight, setHighlight] = useState(0);
  const [debounced, setDebounced] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(mention?.query ?? ""), 150);
    return () => window.clearTimeout(timer);
  }, [mention?.query]);

  const people = useQuery({
    queryKey: ["mentionable", debounced],
    queryFn: async () => (await api.get<MentionUser[]>("/comments/mentionable", { params: { q: debounced } })).data,
    enabled: mention !== null,
    staleTime: 60_000,
  });
  const options = mention ? people.data ?? [] : [];
  const open = mention !== null && options.length > 0;

  useEffect(() => setHighlight(0), [debounced]);

  function sync(text: string, caret: number) {
    setMention(activeMentionQuery(text, caret));
  }

  function choose(user: MentionUser) {
    const textarea = textareaRef.current;
    if (!textarea || !mention) return;
    const result = insertMention(value, mention.start, textarea.selectionStart, user);
    onChange(result.text);
    setMention(null);
    window.requestAnimationFrame(() => {
      textarea.focus();
      textarea.setSelectionRange(result.caret, result.caret);
    });
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (open) {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setHighlight((index) => (index + 1) % options.length);
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        setHighlight((index) => (index - 1 + options.length) % options.length);
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        event.preventDefault();
        choose(options[highlight]);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setMention(null);
        return;
      }
    }
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      onSubmit();
    }
  }

  return (
    <div className="relative">
      <label className="sr-only" htmlFor={`${listId}-input`}>{label}</label>
      <textarea
        id={`${listId}-input`}
        ref={textareaRef}
        value={value}
        autoFocus={autoFocus}
        disabled={disabled}
        rows={3}
        placeholder={placeholder}
        onChange={(event) => {
          onChange(event.target.value);
          sync(event.target.value, event.target.selectionStart);
        }}
        onKeyDown={onKeyDown}
        onClick={(event) => sync(event.currentTarget.value, event.currentTarget.selectionStart)}
        onBlur={() => window.setTimeout(() => setMention(null), 150)}
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open ? `${listId}-option-${highlight}` : undefined}
        className="field h-auto min-h-[84px] resize-y py-2 leading-6"
      />
      {open && (
        <ul
          id={listId}
          role="listbox"
          aria-label="Mention a colleague"
          className="absolute bottom-full left-0 z-20 mb-1 max-h-56 w-full max-w-xs overflow-y-auto rounded-xl border border-slate-200 bg-white p-1 shadow-xl dark:border-white/10 dark:bg-[#12141f]"
        >
          {options.map((user, index) => (
            <li
              key={user.id}
              id={`${listId}-option-${index}`}
              role="option"
              aria-selected={index === highlight}
              onMouseDown={(event) => {
                event.preventDefault();
                choose(user);
              }}
              onMouseEnter={() => setHighlight(index)}
              className={cn(
                "flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm",
                index === highlight ? "bg-brand-500/10 text-brand-800 dark:text-brand-100" : "text-slate-700 dark:text-zinc-300",
              )}
            >
              <UserAvatar name={user.name} className="h-6 w-6 text-[10px]" />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{user.name}</span>
                {user.email && <span className="block truncate text-xs text-slate-600 dark:text-zinc-400">{user.email}</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Comments with @mentions on a document or an answer. */
export function CommentsPanel({ targetType, targetId, shareToken, className }: Props) {
  const queryClient = useQueryClient();
  const me = useAuthStore((state) => state.user);
  const key = ["comments", targetType, targetId];
  const [draft, setDraft] = useState("");
  const [editing, setEditing] = useState<{ id: number; body: string } | null>(null);
  const headingId = useId();

  const comments = useQuery({
    queryKey: key,
    queryFn: async () => (await api.get<CommentItem[]>("/comments/", {
      params: { target_type: targetType, target_id: targetId, share_token: shareToken || undefined },
    })).data,
  });

  const create = useMutation({
    mutationFn: async (body: string) => (await api.post<CommentItem>("/comments/", {
      target_type: targetType, target_id: targetId, body, mentions: mentionedIds(body), share_token: shareToken || undefined,
    })).data,
    onSuccess: (comment) => {
      setDraft("");
      queryClient.setQueryData<CommentItem[]>(key, (current) => [...(current ?? []), comment]);
      if (comment.mentions.length) toast.success(`Comment posted; ${comment.mentions.map((item) => item.name).join(", ")} will be notified`);
    },
    onError: (error) => toast.error("Couldn't post the comment", { description: getApiError(error) }),
  });
  const update = useMutation({
    mutationFn: async ({ id, body }: { id: number; body: string }) =>
      (await api.patch<CommentItem>(`/comments/${id}`, { body, mentions: mentionedIds(body) })).data,
    onSuccess: (comment) => {
      setEditing(null);
      queryClient.setQueryData<CommentItem[]>(key, (current) => current?.map((item) => (item.id === comment.id ? comment : item)));
    },
    onError: (error) => toast.error("Couldn't save the comment", { description: getApiError(error) }),
  });
  const remove = useMutation({
    mutationFn: async (id: number) => api.delete(`/comments/${id}`),
    onSuccess: (_data, id) => {
      queryClient.setQueryData<CommentItem[]>(key, (current) => current?.filter((item) => item.id !== id));
      toast.success("Comment deleted");
    },
    onError: (error) => toast.error("Couldn't delete the comment", { description: getApiError(error) }),
  });

  const items = comments.data ?? [];
  const submit = () => {
    const body = draft.trim();
    if (body && !create.isPending) create.mutate(body);
  };

  return (
    <section aria-labelledby={headingId} className={cn("flex flex-col gap-4", className)}>
      <div className="flex items-center gap-2">
        <MessageSquare className="h-4 w-4 text-brand-600 dark:text-brand-300" aria-hidden="true" />
        <h3 id={headingId} className="text-sm font-semibold">
          Comments{items.length ? <span className="ml-1 font-normal text-slate-600 dark:text-zinc-400">({items.length})</span> : null}
        </h3>
      </div>

      {comments.isLoading ? (
        <div className="space-y-2" aria-busy="true" aria-label="Loading comments">
          <div className="skeleton h-14" />
          <div className="skeleton h-14" />
        </div>
      ) : comments.isError ? (
        <p className="alert-error" role="alert">{getApiError(comments.error)}</p>
      ) : items.length === 0 ? (
        <p className="rounded-xl border border-dashed border-slate-200 px-4 py-6 text-center text-sm text-slate-600 dark:border-white/10 dark:text-zinc-400">
          No comments yet. Start the discussion, and type @ to mention a colleague.
        </p>
      ) : (
        <ol className="space-y-3" aria-label="Comment thread">
          {items.map((comment) => {
            const isEditing = editing?.id === comment.id;
            return (
              <li key={comment.id} className="flex gap-3">
                <UserAvatar name={comment.author.name} className="h-8 w-8 shrink-0 text-[11px]" />
                <div className="min-w-0 flex-1 rounded-xl border border-slate-200/80 bg-white/70 px-3 py-2 dark:border-white/[0.07] dark:bg-white/[0.03]">
                  <div className="flex flex-wrap items-baseline gap-x-2">
                    <span className="text-sm font-semibold">{comment.author.id === me?.id ? "You" : comment.author.name}</span>
                    <time dateTime={comment.created_at} title={new Date(comment.created_at).toLocaleString()} className="text-xs text-slate-600 dark:text-zinc-400">
                      {formatRelativeTime(comment.created_at)}
                    </time>
                    {comment.updated_at && <span className="text-xs text-slate-600 dark:text-zinc-400">(edited)</span>}
                    <span className="ml-auto flex gap-0.5">
                      {comment.can_edit && !isEditing && (
                        <button type="button" className="ghost-icon-button h-7 w-7" aria-label="Edit comment" onClick={() => setEditing({ id: comment.id, body: comment.body })}>
                          <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      )}
                      {comment.can_delete && (
                        <button
                          type="button"
                          className="ghost-icon-button h-7 w-7 hover:!text-red-600"
                          aria-label={`Delete comment: ${plainCommentText(comment.body).slice(0, 60)}`}
                          disabled={remove.isPending}
                          onClick={() => {
                            if (window.confirm("Delete this comment?")) remove.mutate(comment.id);
                          }}
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                      )}
                    </span>
                  </div>
                  {isEditing ? (
                    <div className="mt-2 space-y-2">
                      <MentionComposer
                        value={editing.body}
                        onChange={(body) => setEditing({ id: comment.id, body })}
                        onSubmit={() => editing.body.trim() && update.mutate({ id: comment.id, body: editing.body.trim() })}
                        label="Edit comment"
                        autoFocus
                      />
                      <div className="flex justify-end gap-2">
                        <button type="button" className="secondary-button h-8 px-3" onClick={() => setEditing(null)}>Cancel</button>
                        <button
                          type="button"
                          className="primary-button h-8 px-3"
                          disabled={!editing.body.trim() || update.isPending}
                          onClick={() => update.mutate({ id: comment.id, body: editing.body.trim() })}
                        >
                          {update.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}Save
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="mt-1"><CommentBody body={comment.body} /></div>
                  )}
                </div>
              </li>
            );
          })}
        </ol>
      )}

      <form
        className="space-y-2"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <MentionComposer
          value={draft}
          onChange={setDraft}
          onSubmit={submit}
          label="Write a comment"
          placeholder="Write a comment… Type @ to mention a colleague"
          disabled={create.isPending}
        />
        <div className="flex items-center justify-between gap-2">
          <p className="flex items-center gap-1 text-xs text-slate-600 dark:text-zinc-400">
            <AtSign className="h-3.5 w-3.5" aria-hidden="true" />Mentions notify colleagues · Ctrl+Enter to post
          </p>
          <button type="submit" className="primary-button h-9 px-3" disabled={!draft.trim() || create.isPending}>
            {create.isPending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <Send className="h-4 w-4" aria-hidden="true" />}
            Post
          </button>
        </div>
      </form>
    </section>
  );
}
