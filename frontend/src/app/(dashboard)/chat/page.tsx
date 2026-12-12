"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpRight, BookOpen, Check, Copy, Download, FileJson, FileText, GitCompare, History, Lightbulb, Loader2, MessageSquare, Pencil, Plus, Printer,
  RotateCcw, Search, Send, Sparkles, Square, Star, Telescope, ThumbsDown, ThumbsUp, Trash2, Upload, X,
} from "lucide-react";
import { useCallback, useDeferredValue, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AttachDocumentsButton, AttachedDocumentChips, type AttachedDocument } from "@/components/chat/attach-documents";
import { FileIcon } from "@/components/ui/file-icon";
import { api, downloadFromApi, getApiError } from "@/lib/api";
import { sourcesFromCitations, type Confidence, type DocumentCitation, type RagSource, type RetrievalInfo } from "@/lib/rag";
import { postEventStream, StreamError } from "@/lib/sse";
import { cn } from "@/lib/utils";
import { RagAnswer } from "@/components/rag/rag-answer";
import { toast } from "@/components/ui/toaster";
import { FollowUpSuggestions, StaleSourcesNote, type StaleSource } from "@/components/chat/answer-extras";
import { useDropUpload } from "@/components/chat/drop-upload";
import { ReadAloudButton, VoiceInputButton } from "@/components/chat/voice";
import { AnswerCommentsButton, FlagAnswerButton, PinFaqButton } from "@/components/collaboration/answer-actions";
import { ShareChatButton } from "@/components/collaboration/share-chat-button";
import { TableAnswer } from "@/components/tabular/table-answer";
import type { TabularResult } from "@/lib/tabular";

type ChatResponse = {
  session_id: number;
  user_message_id: number;
  assistant_message_id: number;
  answer: string;
  citations: DocumentCitation[];
  sources?: RagSource[];
  confidence?: Confidence;
  evidence_limitations: string[];
  retrieval?: RetrievalInfo;
  follow_ups?: string[];
  tabular?: TabularResult | null;
  faq?: FaqInfo | null;
};
type FaqInfo = { id: number; question: string };
type StreamMeta = { session_id: number; user_message_id: number; sources: RagSource[]; retrieval?: RetrievalInfo };
type StoredMetadata = {
  attachments?: AttachedDocument[];
  citations?: DocumentCitation[];
  sources?: RagSource[];
  confidence?: Confidence;
  retrieval?: RetrievalInfo;
  evidence_limitations?: string[];
  follow_ups?: string[];
  tabular?: TabularResult | null;
  faq?: FaqInfo | null;
};
type StoredMessage = {
  id: number;
  role: "user" | "assistant";
  content: string;
  is_favorite: boolean;
  citations?: StoredMetadata | null;
  feedback?: "up" | "down" | null;
  feedback_comment?: string | null;
  stale_sources?: StaleSource[];
};
type Rating = "up" | "down" | null;
type Message = {
  key: string;
  id?: number;
  role: "user" | "assistant";
  content: string;
  isFavorite?: boolean;
  attachments?: AttachedDocument[];
  sources?: RagSource[];
  confidence?: Confidence;
  retrieval?: RetrievalInfo;
  evidenceLimitations?: string[];
  feedback?: Rating;
  feedbackComment?: string | null;
  streaming?: boolean;
  error?: string;
  followUps?: string[];
  tabular?: TabularResult | null;
  faq?: FaqInfo | null;
  staleSources?: StaleSource[];
};
type KnowledgeBase = { id: number; name: string };
type ChatSession = { id: number; title: string; is_favorite: boolean; message_count: number; updated_at: string };

let keySeed = 0;
const newKey = () => `local-${keySeed++}`;

const PROGRESS_STEPS = [
  { after: 0, text: "Understanding your question" },
  { after: 700, text: "Searching your documents" },
  { after: 1800, text: "Ranking the most relevant passages" },
  { after: 3000, text: "Writing a grounded answer" },
];

function CopyQuestionButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1500);
    return () => window.clearTimeout(timer);
  }, [copied]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      toast.error("Couldn't copy to the clipboard");
    }
  };
  return (
    <button
      type="button"
      onClick={copy}
      className={cn("flex h-7 w-7 items-center justify-center rounded-lg transition", copied ? "text-emerald-500" : "text-slate-400 hover:text-brand-500")}
      aria-label={copied ? "Question copied" : "Copy question"}
      title={copied ? "Copied" : "Copy question"}
    >
      {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
    </button>
  );
}

/** Staged progress until the first words of the answer arrive. */
function PendingAnswer({ found }: { found?: number }) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(() => setElapsed(Date.now() - started), 250);
    return () => window.clearInterval(timer);
  }, []);
  // Once retrieval has reported back, the first three steps are done.
  const current = found !== undefined ? 3 : Math.min(2, PROGRESS_STEPS.filter((step) => elapsed >= step.after).length - 1);
  return (
    <div className="surface-card min-w-[17rem] px-4 py-3" role="status" aria-live="polite">
      <ol className="space-y-1.5">
        {PROGRESS_STEPS.map((step, index) => (
          <li key={step.text} className={`flex items-center gap-2.5 text-sm transition-opacity duration-300 ${index > current ? "opacity-40" : ""}`}>
            {index < current ? (
              <span className="flex h-4 w-4 items-center justify-center rounded-full bg-emerald-500 text-[9px] font-bold text-white">✓</span>
            ) : index === current ? (
              <span className="relative flex h-4 w-4 items-center justify-center">
                <span className="absolute h-4 w-4 animate-ping rounded-full bg-brand-400/40" />
                <span className="h-2 w-2 rounded-full bg-gradient-to-br from-brand-500 to-cyan-400" />
              </span>
            ) : (
              <span className="h-4 w-4 rounded-full border border-slate-300 dark:border-white/15" />
            )}
            <span className={index === current ? "font-medium text-slate-700 dark:text-zinc-200" : "text-slate-500 dark:text-zinc-500"}>
              {step.text}{index === 2 && found !== undefined ? ` · ${found} passage${found === 1 ? "" : "s"} found` : ""}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function fromStored(message: StoredMessage): Message {
  return {
    key: `m${message.id}`,
    id: message.id,
    role: message.role,
    content: message.content,
    isFavorite: message.is_favorite,
    attachments: message.role === "user" ? message.citations?.attachments : undefined,
    sources: message.citations?.sources ?? sourcesFromCitations(message.citations?.citations),
    confidence: message.citations?.confidence,
    retrieval: message.citations?.retrieval,
    evidenceLimitations: message.citations?.evidence_limitations,
    feedback: message.feedback ?? null,
    feedbackComment: message.feedback_comment ?? null,
    followUps: message.citations?.follow_ups ?? [],
    tabular: message.citations?.tabular ?? null,
    faq: message.citations?.faq ?? null,
    staleSources: message.stale_sources ?? [],
  };
}

function fromResponse(key: string, response: ChatResponse): Message {
  return {
    key,
    id: response.assistant_message_id,
    role: "assistant",
    content: response.answer,
    sources: response.sources ?? sourcesFromCitations(response.citations),
    confidence: response.confidence,
    retrieval: response.retrieval,
    evidenceLimitations: response.evidence_limitations,
    feedback: null,
    followUps: response.follow_ups ?? [],
    tabular: response.tabular ?? null,
    faq: response.faq ?? null,
    staleSources: [],
  };
}

export default function ChatPage() {
  const queryClient = useQueryClient();
  const [messages, setMessages] = useState<Message[]>([]);
  const [sessionId, setSessionId] = useState<number | undefined>();
  const [knowledgeBaseId, setKnowledgeBaseId] = useState("");
  // Documents attached to the question box. They stay attached for follow-up
  // questions until removed, like files added to a conversation.
  const [attachments, setAttachments] = useState<AttachedDocument[]>([]);
  const [question, setQuestion] = useState("");
  const [historyError, setHistoryError] = useState("");
  const [sessionSearch, setSessionSearch] = useState("");
  const searchTerm = useDeferredValue(sessionSearch.trim());
  const [renaming, setRenaming] = useState<{ id: number; title: string } | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  // Phones and small tablets: the conversation list is a drawer.
  const [historyOpen, setHistoryOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  // Deep research: plan sub-questions, search each, then write one answer.
  const [deepResearch, setDeepResearch] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const sessionRef = useRef<number | undefined>(undefined);
  sessionRef.current = sessionId;

  const knowledgeBases = useQuery({
    queryKey: ["knowledge-bases"],
    queryFn: async () => (await api.get<KnowledgeBase[]>("/knowledge-bases/")).data,
  });
  const sessions = useQuery({
    queryKey: ["chat-sessions", searchTerm],
    queryFn: async () => (await api.get<ChatSession[]>("/chat/sessions", { params: { q: searchTerm || undefined } })).data,
    placeholderData: (previous) => previous,
  });
  const refreshSessions = useCallback(() => queryClient.invalidateQueries({ queryKey: ["chat-sessions"] }), [queryClient]);

  const favoriteSession = useMutation({
    mutationFn: ({ id, is_favorite }: { id: number; is_favorite: boolean }) => api.patch(`/chat/sessions/${id}/favorite`, { is_favorite }),
    onSuccess: () => void refreshSessions(),
  });
  const renameSession = useMutation({
    mutationFn: ({ id, title }: { id: number; title: string }) => api.patch(`/chat/sessions/${id}`, { title }),
    onSuccess: () => {
      setRenaming(null);
      void refreshSessions();
    },
    meta: { errorToast: "Couldn't rename the conversation" },
  });
  const deleteSession = useMutation({
    mutationFn: (id: number) => api.delete(`/chat/sessions/${id}`),
    onSuccess: (_, id) => {
      if (sessionRef.current === id) startNewChat();
      void refreshSessions();
    },
    meta: { successToast: "Conversation deleted" },
  });
  const favoriteMessage = useMutation({
    mutationFn: ({ sessionId: selected, id, is_favorite }: { sessionId: number; id: number; is_favorite: boolean }) =>
      api.patch(`/chat/sessions/${selected}/messages/${id}/favorite`, { is_favorite }),
    onSuccess: (_, variables) => setMessages((current) => current.map((item) => (item.id === variables.id ? { ...item, isFavorite: variables.is_favorite } : item))),
  });
  const deleteMessage = useMutation({
    mutationFn: ({ sessionId: selected, id }: { sessionId: number; id: number }) => api.delete(`/chat/sessions/${selected}/messages/${id}`),
    onSuccess: (_, variables) => setMessages((current) => {
      const index = current.findIndex((item) => item.id === variables.id);
      const answerKey = current[index + 1]?.role === "assistant" ? current[index + 1].key : undefined;
      return current.filter((item) => item.id !== variables.id && item.key !== answerKey);
    }),
  });
  const feedback = useMutation({
    mutationFn: ({ id, rating, comment }: { id: number; rating: Rating; comment?: string | null }) =>
      api.put(`/chat/sessions/${sessionRef.current}/messages/${id}/feedback`, { rating, comment: comment || null }),
    onMutate: ({ id, rating, comment }) => {
      setMessages((current) => current.map((item) => (item.id === id ? { ...item, feedback: rating, feedbackComment: comment ?? null } : item)));
    },
    meta: { errorToast: "Couldn't save your feedback" },
  });

  function startNewChat() {
    setHistoryOpen(false);
    abortRef.current?.abort();
    setMessages([]);
    setSessionId(undefined);
    setHistoryError("");
    setAttachments([]);
  }

  const openSession = useCallback(async (selected: number, quiet = false) => {
    if (!quiet) {
      abortRef.current?.abort();
      setSessionId(selected);
      setMessages([]);
      setHistoryError("");
    }
    try {
      const response = await api.get<StoredMessage[]>(`/chat/sessions/${selected}/messages`);
      if (sessionRef.current === selected) {
        const loaded = response.data.map(fromStored);
        setMessages(loaded);
        // Continue with the documents the conversation was last asking about.
        if (!quiet) setAttachments([...loaded].reverse().find((item) => item.role === "user")?.attachments ?? []);
      }
    } catch (error) {
      setHistoryError(getApiError(error));
    }
  }, []);

  const patchMessage = (key: string, changes: Partial<Message>) =>
    setMessages((current) => current.map((item) => (item.key === key ? { ...item, ...changes } : item)));

  async function ask(text: string, regenerate?: Message, attachedOverride?: AttachedDocument[]) {
    if (busy) return;
    const controller = new AbortController();
    abortRef.current = controller;
    setBusy(true);
    const answerKey = regenerate?.key ?? newKey();
    const attached = attachedOverride ?? (regenerate ? [] : attachments);
    const questionKey = newKey();
    if (regenerate) {
      patchMessage(answerKey, { content: "", sources: [], confidence: undefined, retrieval: undefined, evidenceLimitations: undefined, feedback: null, streaming: true, error: undefined, id: undefined, followUps: [], tabular: null, faq: null, staleSources: [] });
    } else {
      setMessages((current) => [
        ...current,
        { key: questionKey, role: "user", content: text, attachments: attached.length ? attached : undefined },
        { key: answerKey, role: "assistant", content: "", streaming: true },
      ]);
    }
    let received = "";
    let finished = false;
    try {
      await postEventStream(
        "/chat/stream",
        {
          question: text,
          session_id: sessionRef.current,
          // Attached documents replace the knowledge-base filter; a regenerated
          // answer reuses the attachments saved with its question.
          knowledge_base_id: knowledgeBaseId && !attached.length ? Number(knowledgeBaseId) : undefined,
          document_ids: attached.length ? attached.map((item) => item.document_id) : undefined,
          regenerate_message_id: regenerate?.id,
          deep_research: deepResearch || undefined,
        },
        (event) => {
          if (event.event === "meta") {
            const meta = JSON.parse(event.data) as StreamMeta;
            if (sessionRef.current !== meta.session_id) {
              sessionRef.current = meta.session_id;
              setSessionId(meta.session_id);
              void refreshSessions();
            }
            if (!regenerate) patchMessage(questionKey, { id: meta.user_message_id, key: `m${meta.user_message_id}` });
            patchMessage(answerKey, { sources: meta.sources, retrieval: meta.retrieval });
          } else if (event.event === "token") {
            received += (JSON.parse(event.data) as { text: string }).text;
            patchMessage(answerKey, { content: received });
          } else if (event.event === "done") {
            finished = true;
            const final = fromResponse(answerKey, JSON.parse(event.data) as ChatResponse);
            patchMessage(answerKey, { ...final, streaming: false });
          } else if (event.event === "error") {
            finished = true;
            patchMessage(answerKey, { streaming: false, error: (JSON.parse(event.data) as { detail: string }).detail });
          }
        },
        controller.signal,
      );
      if (!finished) patchMessage(answerKey, { streaming: false, error: "The connection closed before the answer was complete." });
    } catch (error) {
      if (controller.signal.aborted) {
        // The server keeps what was written so far; sync ids once it's saved.
        patchMessage(answerKey, { streaming: false, evidenceLimitations: received ? ["Generation was stopped before the answer was complete."] : undefined, error: received ? undefined : "Stopped." });
        const stoppedSession = sessionRef.current;
        if (stoppedSession) window.setTimeout(() => { if (sessionRef.current === stoppedSession) void openSession(stoppedSession, true); }, 1200);
      } else {
        const message = error instanceof StreamError ? error.message : getApiError(error);
        patchMessage(answerKey, { streaming: false, error: message });
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      setBusy(false);
      void refreshSessions();
    }
  }

  function send(override?: string) {
    const text = (override ?? question).trim();
    if (!text || busy) return;
    setQuestion("");
    void ask(text);
  }

  function regenerate(answer: Message) {
    const index = messages.findIndex((item) => item.key === answer.key);
    const asked = [...messages.slice(0, index)].reverse().find((item) => item.role === "user");
    if (!asked) return;
    if (answer.id && sessionId) void ask(asked.content, answer);
    else {
      // The failed answer was never saved: ask again as a new turn.
      setMessages((current) => current.filter((item) => item.key !== answer.key && item.key !== asked.key));
      void ask(asked.content, undefined, asked.attachments ?? []);
    }
  }

  async function exportConversation(format: "markdown" | "json") {
    setExportOpen(false);
    if (!sessionId) return;
    try {
      await downloadFromApi(`/chat/sessions/${sessionId}/export`, `conversation.${format === "json" ? "json" : "md"}`, { format });
    } catch (error) {
      toast.error("Export failed", { description: getApiError(error) });
    }
  }

  // Keep the newest message in view while it is written.
  const lastContent = messages[messages.length - 1]?.content.length ?? 0;
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: busy ? "auto" : "smooth", block: "end" });
  }, [messages.length, lastContent, busy]);

  // Stop streaming when leaving the page.
  useEffect(() => () => abortRef.current?.abort(), []);

  // "Ask AI" links open /chat?q=<question>; ?session=<id> reopens a conversation.
  const handledLink = useRef(false);
  useEffect(() => {
    if (handledLink.current) return;
    handledLink.current = true;
    const params = new URLSearchParams(window.location.search);
    const asked = params.get("q")?.trim();
    const session = params.get("session");
    const fresh = params.get("new") === "1";
    window.history.replaceState(null, "", window.location.pathname);
    if (fresh) inputRef.current?.focus();
    if (session && /^\d+$/.test(session)) void openSession(Number(session));
    else if (asked) send(asked);
    // Runs once on mount by design: the link is consumed, then removed from the URL.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Files dropped on the conversation are uploaded, processed and attached.
  const drop = useDropUpload(useCallback((document: AttachedDocument) => {
    setAttachments((current) => (current.some((item) => item.document_id === document.document_id) ? current : [...current, document].slice(-3)));
    toast.success(`${document.filename} is attached`, { description: "Ask your question about it." });
  }, []));

  // Keyboard shortcuts. Handlers are read through a ref so they always see current state.
  const shortcutsRef = useRef({ startNewChat, regenerateLast: () => {}, stop: () => abortRef.current?.abort() });
  shortcutsRef.current = {
    startNewChat: () => { startNewChat(); window.setTimeout(() => inputRef.current?.focus(), 0); },
    regenerateLast: () => {
      const last = [...messages].reverse().find((item) => item.role === "assistant");
      if (last && !busy && !last.streaming) regenerate(last);
    },
    stop: () => abortRef.current?.abort(),
  };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing = !!target && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName));
      const mod = event.ctrlKey || event.metaKey;
      if (mod && event.shiftKey && event.code === "KeyO") {
        event.preventDefault();
        shortcutsRef.current.startNewChat();
      } else if (event.altKey && !mod && event.code === "KeyR") {
        event.preventDefault();
        shortcutsRef.current.regenerateLast();
      } else if (event.key === "Escape" && event.shiftKey) {
        event.preventDefault();
        inputRef.current?.focus();
      } else if (event.key === "Escape" && abortRef.current) {
        shortcutsRef.current.stop();
      } else if (event.key === "/" && !typing && !mod && !event.altKey) {
        event.preventDefault();
        inputRef.current?.focus();
      }
    };
    // The command palette (or any page) can start a new chat while /chat is open.
    const onNewChat = () => shortcutsRef.current.startNewChat();
    window.addEventListener("keydown", onKey);
    window.addEventListener("knowledgesphere:new-chat", onNewChat);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("knowledgesphere:new-chat", onNewChat);
    };
  }, []);

  const activeSession = sessions.data?.find((item) => item.id === sessionId);
  const lastAssistantKey = [...messages].reverse().find((item) => item.role === "assistant")?.key;

  return (
    // 100dvh follows the phone's visible area as the address bar shows and hides.
    <div className="relative flex h-[calc(100vh-4rem)] animate-fade-in supports-[height:100dvh]:h-[calc(100dvh-4rem)] print:block print:h-auto" {...drop.handlers}>
      {drop.dragging && (
        <div className="pointer-events-none absolute inset-3 z-50 flex animate-fade-in flex-col items-center justify-center gap-2 rounded-3xl border-2 border-dashed border-brand-400 bg-white/85 text-center backdrop-blur-sm dark:bg-[#0b0c16]/85" aria-hidden="true">
          <Upload className="h-8 w-8 text-brand-500" />
          <p className="text-sm font-semibold">Drop to upload and ask about it</p>
          <p className="text-xs text-slate-500">Up to 3 files · PDF, Office, text, images, audio</p>
        </div>
      )}
      {historyOpen && (
        <button className="fixed inset-0 z-40 animate-fade-in bg-slate-950/40 backdrop-blur-sm lg:hidden" aria-label="Close conversations" onClick={() => setHistoryOpen(false)} />
      )}
      <aside
        id="chat-history"
        aria-label="Conversations"
        className={cn(
          "w-72 flex-col border-r border-slate-200/70 bg-white/50 p-3 backdrop-blur-xl dark:border-white/[0.06] dark:bg-white/[0.015] lg:flex print:!hidden",
          historyOpen
            ? "fixed bottom-0 left-0 top-16 z-50 flex w-[min(20rem,88vw)] animate-slide-in-left !bg-white shadow-2xl dark:!bg-[#0b0c16] lg:static lg:z-auto lg:w-72 lg:animate-none lg:!bg-white/50 lg:shadow-none lg:dark:!bg-white/[0.015]"
            : "hidden",
        )}
      >
        <div className="flex gap-2">
          <button onClick={startNewChat} className="primary-button flex-1"><Plus className="h-4 w-4" />New chat</button>
          <button onClick={() => setHistoryOpen(false)} className="ghost-icon-button h-10 w-10 shrink-0 lg:hidden" aria-label="Close conversations"><X className="h-4 w-4" /></button>
        </div>
        <div className="group relative mt-3">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400 group-focus-within:text-brand-500" />
          <input value={sessionSearch} onChange={(event) => setSessionSearch(event.target.value)} className="field h-9 pl-8 pr-8 text-xs" placeholder="Search conversations" aria-label="Search conversations" />
          {sessionSearch && <button onClick={() => setSessionSearch("")} className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-700" aria-label="Clear search"><X className="h-3.5 w-3.5" /></button>}
        </div>
        <div className={cn("mt-1 flex-1 overflow-y-auto transition-opacity", sessions.isFetching && sessions.isPlaceholderData && "opacity-60")}>
          {sessions.isLoading ? <div className="mt-5 space-y-2">{[1, 2, 3, 4].map((item) => <div key={item} className="skeleton h-9" />)}</div> : (
            <>
              {searchTerm && sessions.data?.length === 0 && <p className="mt-6 px-2 text-center text-xs text-slate-500">No conversations mention “{searchTerm}”.</p>}
              {[
                { heading: searchTerm ? "Matching conversations" : "Favorites", items: (sessions.data || []).filter((item) => searchTerm || item.is_favorite) },
                { heading: "Recent conversations", items: searchTerm ? [] : (sessions.data || []).filter((item) => !item.is_favorite) },
              ].map((group) => group.items.length > 0 && (
                <div key={group.heading}>
                  <p className="mb-2 mt-5 px-2 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-slate-400 dark:text-zinc-500">{group.heading}</p>
                  <div className="space-y-0.5">
                    {group.items.map((session) => (
                      <div key={session.id} className={`group relative flex items-center rounded-xl transition ${sessionId === session.id ? "bg-gradient-to-r from-brand-500/[0.14] to-transparent dark:from-brand-400/20" : "hover:bg-slate-900/[0.04] dark:hover:bg-white/[0.04]"}`}>
                        {sessionId === session.id && <span className="absolute left-0 top-1/2 h-5 w-[3px] -translate-y-1/2 rounded-r-full bg-gradient-to-b from-brand-400 to-cyan-400" />}
                        {renaming?.id === session.id ? (
                          <form onSubmit={(event) => { event.preventDefault(); if (renaming.title.trim()) renameSession.mutate({ id: session.id, title: renaming.title.trim() }); }} className="flex min-w-0 flex-1 items-center gap-1 px-1.5 py-1">
                            <input
                              autoFocus
                              value={renaming.title}
                              onChange={(event) => setRenaming({ id: session.id, title: event.target.value })}
                              onKeyDown={(event) => { if (event.key === "Escape") setRenaming(null); }}
                              maxLength={200}
                              className="field h-8 min-w-0 flex-1 px-2 text-xs"
                              aria-label="Conversation title"
                            />
                            <button className="ghost-icon-button h-7 w-7 shrink-0" aria-label="Save title"><Check className="h-3.5 w-3.5" /></button>
                          </form>
                        ) : (
                          <>
                            <button onClick={() => { setHistoryOpen(false); void openSession(session.id); }} onDoubleClick={() => setRenaming({ id: session.id, title: session.title })} className="flex min-w-0 flex-1 items-center gap-2 px-3 py-2 text-left text-sm" title={session.title}>
                              <MessageSquare className={`h-4 w-4 shrink-0 ${sessionId === session.id ? "text-brand-500" : "text-slate-400"}`} />
                              <span className="truncate">{session.title}</span>
                            </button>
                            <button onClick={() => favoriteSession.mutate({ id: session.id, is_favorite: !session.is_favorite })} className={`flex h-8 w-6 shrink-0 items-center justify-center rounded text-amber-500 transition ${session.is_favorite ? "" : "opacity-0 group-hover:opacity-100 focus:opacity-100"}`} aria-label={session.is_favorite ? "Remove conversation from favorites" : "Add conversation to favorites"} title={session.is_favorite ? "Unfavorite" : "Favorite"}>
                              <Star className={`h-3.5 w-3.5 ${session.is_favorite ? "fill-current" : ""}`} />
                            </button>
                            <button onClick={() => setRenaming({ id: session.id, title: session.title })} className="flex h-8 w-6 shrink-0 items-center justify-center rounded text-slate-400 opacity-0 transition hover:text-brand-500 focus:opacity-100 group-hover:opacity-100" aria-label={`Rename ${session.title}`} title="Rename">
                              <Pencil className="h-3.5 w-3.5" />
                            </button>
                            <button onClick={() => { if (window.confirm(`Delete "${session.title}" and its messages?`)) deleteSession.mutate(session.id); }} className="mr-1 flex h-8 w-6 shrink-0 items-center justify-center rounded text-slate-400 opacity-0 transition hover:text-red-500 focus:opacity-100 group-hover:opacity-100" aria-label={`Delete ${session.title}`} title="Delete">
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </>
          )}
          {sessions.isError && <p role="alert" className="mt-2 px-2 text-xs text-red-500">{getApiError(sessions.error)}</p>}
          {historyError && <p role="alert" className="mt-2 px-2 text-xs text-red-500">{historyError}</p>}
        </div>
      </aside>

      <section className="flex min-w-0 flex-1 flex-col print:block">
        <div className="flex items-center gap-2 border-b border-slate-200/70 px-3 py-2 dark:border-white/[0.06] lg:hidden print:hidden">
          <button onClick={() => setHistoryOpen(true)} className="secondary-button h-9 px-3 text-sm" aria-controls="chat-history" aria-expanded={historyOpen}>
            <History className="h-4 w-4" />Conversations
          </button>
          <button onClick={startNewChat} className="secondary-button ml-auto h-9 px-3 text-sm"><Plus className="h-4 w-4" />New chat</button>
        </div>
        {sessionId && messages.length > 0 && (
          <div className="flex items-center gap-2 border-b border-slate-200/70 px-4 py-2 dark:border-white/[0.06] sm:px-8">
            <h1 className="min-w-0 flex-1 truncate text-sm font-semibold" title={activeSession?.title}>{activeSession?.title ?? "Conversation"}</h1>
            <span className="print:hidden"><ShareChatButton sessionId={sessionId} /></span>
            <div className="relative print:hidden">
              <button onClick={() => setExportOpen((value) => !value)} className="secondary-button h-8 px-3 text-xs" aria-haspopup="menu" aria-expanded={exportOpen} disabled={busy}>
                <Download className="h-3.5 w-3.5" />Export
              </button>
              {exportOpen && (
                <div role="menu" className="surface-card modal-panel absolute right-0 top-10 z-30 w-48 overflow-hidden p-1 !bg-white/95 dark:!bg-[#12141f]/95" onMouseLeave={() => setExportOpen(false)}>
                  <button role="menuitem" onClick={() => void exportConversation("markdown")} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-slate-100 dark:hover:bg-white/[0.06]"><FileText className="h-4 w-4 text-slate-400" />Markdown (.md)</button>
                  <button role="menuitem" onClick={() => void exportConversation("json")} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-slate-100 dark:hover:bg-white/[0.06]"><FileJson className="h-4 w-4 text-slate-400" />JSON (.json)</button>
                  <button role="menuitem" onClick={() => { setExportOpen(false); window.setTimeout(() => window.print(), 50); }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-slate-100 dark:hover:bg-white/[0.06]"><Printer className="h-4 w-4 text-slate-400" />Print or save as PDF</button>
                </div>
              )}
            </div>
          </div>
        )}
        <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-8 print:overflow-visible">
          {messages.length === 0 ? (
            <div className="mx-auto flex max-w-2xl animate-fade-up flex-col items-center pt-[10vh] text-center">
              <div className="relative">
                <span className="absolute inset-0 animate-pulse-ring rounded-3xl bg-brand-500/30" />
                <div className="relative flex h-16 w-16 animate-float items-center justify-center rounded-3xl bg-gradient-to-br from-brand-500 via-violet-500 to-cyan-400 text-white shadow-glow-lg">
                  <Sparkles className="h-8 w-8" />
                </div>
              </div>
              <h1 className="mt-7 text-3xl font-semibold tracking-tight">How can I <span className="bg-gradient-to-r from-brand-600 via-violet-500 to-cyan-500 bg-clip-text text-transparent">help you</span> today?</h1>
              <p className="mt-3 max-w-lg text-sm text-slate-500 dark:text-zinc-400">Ask a grounded question about documents available in your authorized knowledge base.</p>
              <div className="stagger mt-9 grid w-full gap-3 sm:grid-cols-2">
                {[
                  { text: "Summarize my uploaded documents", icon: FileText },
                  { text: "Find information across my knowledge base", icon: Search },
                  { text: "Explain a complex document", icon: Lightbulb },
                  { text: "Compare authorized documents", icon: GitCompare },
                ].map((prompt) => (
                  <button key={prompt.text} onClick={() => setQuestion(prompt.text)} className="surface-card card-hover group flex items-center gap-3 p-4 text-left text-sm font-medium">
                    <span className="icon-chip h-9 w-9 transition-transform group-hover:scale-110"><prompt.icon className="h-4 w-4" /></span>
                    <span className="flex-1">{prompt.text}</span>
                    <ArrowUpRight className="h-4 w-4 text-slate-300 transition group-hover:text-brand-500" />
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-6">
              {messages.map((message) => (
                <div key={message.key} className={`flex animate-fade-up gap-3 ${message.role === "user" ? "justify-end" : "justify-start"}`}>
                  {message.role === "assistant" && (
                    <span className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-brand-500 via-violet-500 to-cyan-400 text-white shadow-glow print:hidden">
                      <Sparkles className={cn("h-4 w-4", message.streaming && "animate-pulse")} />
                    </span>
                  )}
                  <div className={message.role === "user" ? "max-w-[85%]" : "min-w-0 max-w-[90%] flex-1"}>
                    {message.role === "assistant" ? (
                      message.streaming && !message.content ? (
                        <PendingAnswer found={message.retrieval ? message.sources?.length ?? 0 : undefined} />
                      ) : message.error && !message.content ? (
                        <div className="alert-error flex items-center justify-between gap-3">
                          <span>{message.error}</span>
                          {!busy && <button onClick={() => regenerate(message)} className="secondary-button h-8 shrink-0 px-3 text-xs"><RotateCcw className="h-3.5 w-3.5" />Try again</button>}
                        </div>
                      ) : (
                        <>
                          {message.staleSources && message.staleSources.length > 0 && (
                            <StaleSourcesNote sources={message.staleSources} onRegenerate={!busy && message.key === lastAssistantKey ? () => regenerate(message) : undefined} />
                          )}
                          <RagAnswer
                            messageKey={message.key}
                            content={message.content}
                            sources={message.sources ?? []}
                            confidence={message.confidence}
                            retrieval={message.retrieval}
                            limitations={message.evidenceLimitations}
                            streaming={message.streaming}
                            extra={message.tabular && !message.streaming ? <TableAnswer result={message.tabular} /> : undefined}
                            actions={!message.streaming && (
                              <AnswerActions
                                message={message}
                                knowledgeBaseId={knowledgeBaseId ? Number(knowledgeBaseId) : null}
                                canRegenerate={!busy && message.key === lastAssistantKey}
                                onRegenerate={() => regenerate(message)}
                                onFeedback={(rating, comment) => message.id && feedback.mutate({ id: message.id, rating, comment })}
                              />
                            )}
                          />
                          {message.error && <p className="mt-2 text-xs text-red-500">{message.error}</p>}
                          {message.key === lastAssistantKey && !message.streaming && (
                            <FollowUpSuggestions questions={message.followUps ?? []} disabled={busy} onAsk={(text) => send(text)} />
                          )}
                        </>
                      )
                    ) : (
                      <>
                      {message.attachments && message.attachments.length > 0 && (
                        <ul className="mb-1.5 flex flex-wrap justify-end gap-1.5" aria-label="Documents asked about">
                          {message.attachments.map((item) => (
                            <li key={item.document_id}>
                              <Link href={`/documents/${item.document_id}`} className="flex max-w-[14rem] items-center gap-1.5 rounded-lg border border-slate-200 bg-white/70 py-1 pl-1.5 pr-2 text-xs transition hover:border-brand-400 dark:border-white/10 dark:bg-white/5" title={item.filename}>
                                <FileIcon filename={item.filename} size="sm" />
                                <span className="truncate">{item.filename}</span>
                              </Link>
                            </li>
                          ))}
                        </ul>
                      )}
                      <div className="whitespace-pre-wrap rounded-2xl rounded-br-md bg-gradient-to-br from-brand-600 via-violet-600 to-brand-500 px-4 py-3 text-sm leading-6 text-white shadow-[0_8px_24px_-10px_rgba(91,63,238,.7)] print:bg-none print:text-black print:shadow-none">{message.content}</div>
                      </>
                    )}
                    {message.role === "user" && (
                      <div className="mt-1 flex justify-end gap-1 print:hidden">
                        <CopyQuestionButton text={message.content} />
                        {message.id && sessionId && (<>
                        <button onClick={() => favoriteMessage.mutate({ sessionId, id: message.id!, is_favorite: !message.isFavorite })} className={`flex h-7 w-7 items-center justify-center rounded-lg transition ${message.isFavorite ? "text-amber-400" : "text-slate-400 hover:text-amber-400"}`} aria-label={message.isFavorite ? "Remove question from favorites" : "Favorite question"} title={message.isFavorite ? "Unfavorite question" : "Favorite question"}>
                          <Star className={`h-4 w-4 ${message.isFavorite ? "fill-current" : ""}`} />
                        </button>
                        <button disabled={busy} onClick={() => { if (window.confirm("Delete this question and its answer from history?")) deleteMessage.mutate({ sessionId, id: message.id! }); }} className="flex h-7 w-7 items-center justify-center rounded-lg text-slate-400 transition hover:text-red-500 disabled:opacity-40" aria-label="Delete question and answer" title="Delete question and answer">
                          <Trash2 className="h-4 w-4" />
                        </button>
                        </>)}
                      </div>
                    )}
                  </div>
                </div>
              ))}
              <div ref={endRef} />
            </div>
          )}
        </div>
        <div className="border-t border-slate-200/70 bg-white/40 p-4 backdrop-blur-xl dark:border-white/[0.06] dark:bg-transparent print:hidden">
          <form onSubmit={(event) => { event.preventDefault(); send(); }} className="group mx-auto max-w-3xl rounded-2xl bg-gradient-to-r from-slate-200 via-slate-200 to-slate-200 p-px transition-all focus-within:from-brand-400 focus-within:via-violet-400 focus-within:to-cyan-400 focus-within:shadow-glow dark:from-white/10 dark:via-white/10 dark:to-white/10">
            <div className="rounded-[15px] bg-white p-2 dark:bg-[#0e1018]">
              {(attachments.length > 0 || drop.pending.length > 0) && (
                <div className="flex flex-wrap items-center gap-1.5 px-2 pb-1 pt-1">
                  {attachments.length > 0 && <AttachedDocumentChips documents={attachments} onRemove={(id) => setAttachments((current) => current.filter((item) => item.document_id !== id))} />}
                  {drop.pending.map((item) => (
                    <span key={item.name} role="status" className="inline-flex max-w-[16rem] items-center gap-1.5 rounded-lg border border-dashed border-brand-300 px-2 py-1 text-xs text-slate-600 dark:border-brand-400/40 dark:text-zinc-300">
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-brand-500" />
                      <span className="truncate">{item.name}</span>
                      <span className="shrink-0 text-slate-400">· {item.stage}</span>
                    </span>
                  ))}
                </div>
              )}
              <textarea ref={inputRef} value={question} onChange={(event) => setQuestion(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); send(); } }} rows={2} maxLength={10000} className="max-h-40 min-h-12 w-full resize-none bg-transparent px-3 py-2 text-sm outline-none placeholder:text-slate-400" placeholder={attachments.length ? `Ask about the attached document${attachments.length === 1 ? "" : "s"}…` : "Ask about your knowledge…"} aria-label="Your question" aria-keyshortcuts="/" onPaste={(event) => {
                const files = Array.from(event.clipboardData.files);
                if (files.length) { event.preventDefault(); drop.uploadFiles(files); }
              }} />
              <div className="flex items-center justify-between gap-2 px-1">
                <div className="flex min-w-0 items-center gap-1.5">
                <AttachDocumentsButton selected={attachments} onChange={setAttachments} disabled={busy} />
                <VoiceInputButton disabled={busy} onText={(text) => setQuestion(text)} />
                <button
                  type="button"
                  onClick={() => setDeepResearch((value) => !value)}
                  aria-pressed={deepResearch}
                  className={cn(
                    "inline-flex h-8 shrink-0 items-center gap-1 rounded-lg px-2 text-xs font-medium transition",
                    deepResearch ? "bg-brand-500/15 text-brand-700 dark:text-brand-200" : "text-slate-500 hover:bg-slate-100 dark:hover:bg-white/5",
                  )}
                  title="Deep research: break the question into sub-questions, search each, then write one thorough answer (slower)"
                >
                  <Telescope className="h-3.5 w-3.5" /><span className="hidden sm:inline">Deep research</span>
                </button>
                <label className="flex min-w-0 items-center gap-2 text-xs text-slate-500" title={attachments.length ? "Questions use the attached documents" : undefined}>
                  <BookOpen className="h-3.5 w-3.5 shrink-0 text-brand-500" />
                  <select value={knowledgeBaseId} onChange={(event) => setKnowledgeBaseId(event.target.value)} disabled={attachments.length > 0} className="h-8 min-w-0 max-w-[14rem] cursor-pointer truncate rounded-lg border-0 bg-slate-100 px-2 text-xs outline-none disabled:cursor-not-allowed disabled:opacity-50 dark:bg-white/5" aria-label="Knowledge base">
                    <option value="">All authorized documents</option>
                    {(knowledgeBases.data || []).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                  </select>
                </label>
                </div>
                <div className="flex items-center gap-2">
                  <span className="hidden text-[11px] text-slate-400 xl:inline">Enter to send · Shift+Enter for new line · drop files to attach</span>
                  {busy ? (
                    <button type="button" onClick={() => abortRef.current?.abort()} className="secondary-button h-9 w-9 px-0" aria-label="Stop generating" title="Stop generating"><Square className="h-3.5 w-3.5 fill-current" /></button>
                  ) : (
                    <button type="submit" disabled={!question.trim()} className="primary-button h-9 w-9 px-0" aria-label="Send message"><Send className="h-4 w-4" /></button>
                  )}
                </div>
              </div>
            </div>
          </form>
        </div>
      </section>
    </div>
  );
}

function AnswerActions({
  message,
  knowledgeBaseId,
  canRegenerate,
  onRegenerate,
  onFeedback,
}: {
  message: Message;
  knowledgeBaseId: number | null;
  canRegenerate: boolean;
  onRegenerate: () => void;
  onFeedback: (rating: Rating, comment?: string | null) => void;
}) {
  const [commenting, setCommenting] = useState(false);
  const [comment, setComment] = useState(message.feedbackComment ?? "");
  if (!message.id) return null;
  return (
    <span className="relative flex items-center gap-0.5 print:hidden">
      <button
        onClick={() => onFeedback(message.feedback === "up" ? null : "up")}
        className={cn("ghost-icon-button", message.feedback === "up" && "!text-emerald-500")}
        aria-label="Helpful answer"
        aria-pressed={message.feedback === "up"}
        title="Helpful"
      >
        <ThumbsUp className={cn("h-4 w-4", message.feedback === "up" && "fill-current")} />
      </button>
      <button
        onClick={() => {
          if (message.feedback === "down") return onFeedback(null);
          onFeedback("down");
          setCommenting(true);
        }}
        className={cn("ghost-icon-button", message.feedback === "down" && "!text-red-500")}
        aria-label="Not helpful"
        aria-pressed={message.feedback === "down"}
        title="Not helpful"
      >
        <ThumbsDown className={cn("h-4 w-4", message.feedback === "down" && "fill-current")} />
      </button>
      <ReadAloudButton text={message.content} />
      <AnswerCommentsButton messageId={message.id} />
      <FlagAnswerButton messageId={message.id} />
      {!message.faq && <PinFaqButton messageId={message.id} knowledgeBaseId={knowledgeBaseId} />}
      {canRegenerate && (
        <button onClick={onRegenerate} className="ghost-icon-button" aria-label="Regenerate answer" title="Regenerate (Alt+R)">
          <RotateCcw className="h-4 w-4" />
        </button>
      )}
      {commenting && (
        <form
          onSubmit={(event) => { event.preventDefault(); onFeedback("down", comment.trim()); setCommenting(false); toast.success("Thanks — your feedback helps improve answers"); }}
          className="surface-card modal-panel absolute bottom-10 right-0 z-30 w-72 p-3 !bg-white dark:!bg-[#141622]"
        >
          <label className="text-xs font-medium" htmlFor={`feedback-${message.key}`}>What was wrong with this answer?</label>
          <textarea id={`feedback-${message.key}`} autoFocus value={comment} onChange={(event) => setComment(event.target.value)} maxLength={2000} rows={3} className="field mt-2 h-auto py-2 text-xs" placeholder="Optional: missing information, wrong source, not grounded…" />
          <div className="mt-2 flex justify-end gap-1.5">
            <button type="button" onClick={() => setCommenting(false)} className="secondary-button h-8 px-3 text-xs">Skip</button>
            <button className="primary-button h-8 px-3 text-xs">Send</button>
          </div>
        </form>
      )}
    </span>
  );
}
