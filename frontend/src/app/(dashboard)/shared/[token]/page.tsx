"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Eye, FileText, Lock, Share2 } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect } from "react";
import { api, getApiError, getApiStatus } from "@/lib/api";
import { sourcesFromCitations, type Confidence, type DocumentCitation, type RagSource, type RetrievalInfo } from "@/lib/rag";
import { formatRelativeTime } from "@/lib/format";
import { RagAnswer } from "@/components/rag/rag-answer";
import { AnswerCommentsButton, FlagAnswerButton, PinFaqButton } from "@/components/collaboration/answer-actions";
import { UserAvatar } from "@/components/profile/user-avatar";

type Readable = { readable?: boolean };
type SharedMessage = {
  id: number;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  citations: {
    sources?: (RagSource & Readable)[];
    citations?: (DocumentCitation & Readable)[];
    attachments?: ({ document_id: number; filename: string } & Readable)[];
    confidence?: Confidence;
    retrieval?: RetrievalInfo;
    evidence_limitations?: string[];
  } | null;
};
type SharedChat = {
  token: string;
  session_id: number;
  title: string;
  owner: { id: number | null; name: string };
  is_owner: boolean;
  shared_at: string | null;
  created_at: string;
  messages: SharedMessage[];
};

/** Sources the viewer may not open keep their text but lose the link (document_id 0 = no viewer page). */
function viewerSources(message: SharedMessage): RagSource[] {
  const metadata = message.citations ?? {};
  if (metadata.sources?.length) {
    return metadata.sources.map(({ readable, ...source }) => (readable === false ? { ...source, document_id: 0 } : source));
  }
  return sourcesFromCitations(metadata.citations ?? []).map((source, index) =>
    metadata.citations?.[index]?.readable === false ? { ...source, document_id: 0 } : source,
  );
}

export default function SharedChatPage() {
  const params = useParams<{ token: string }>();
  const token = decodeURIComponent(params.token ?? "");
  const chat = useQuery({
    queryKey: ["shared-chat", token],
    queryFn: async () => (await api.get<SharedChat>(`/shared-chats/${encodeURIComponent(token)}`)).data,
    enabled: Boolean(token),
    retry: (count, error) => getApiStatus(error) !== 404 && count < 1,
  });

  // Links from notifications point at one answer: #message-123.
  useEffect(() => {
    if (!chat.data || !window.location.hash.startsWith("#message-")) return;
    const target = document.getElementById(window.location.hash.slice(1));
    if (target) {
      target.scrollIntoView({ block: "center" });
      target.focus({ preventScroll: true });
    }
  }, [chat.data]);

  if (chat.isLoading) {
    return (
      <div className="page-shell max-w-4xl" aria-busy="true">
        <div className="skeleton mb-6 h-16" />
        <div className="space-y-4"><div className="skeleton h-12 w-2/3" /><div className="skeleton h-40" /></div>
      </div>
    );
  }
  if (chat.isError || !chat.data) {
    const missing = getApiStatus(chat.error) === 404;
    return (
      <div className="page-shell max-w-3xl">
        <div className="surface-card empty-state">
          <div className="empty-state-icon"><Lock className="h-6 w-6" aria-hidden="true" /></div>
          <h1 className="text-lg font-semibold">{missing ? "This shared chat isn't available" : "Couldn't load the shared chat"}</h1>
          <p className="muted mt-1 max-w-md">
            {missing
              ? "The link may have been revoked, or the conversation belongs to another organization."
              : getApiError(chat.error)}
          </p>
          <Link href="/chat" className="primary-button mt-5">Go to AI Chat</Link>
        </div>
      </div>
    );
  }

  const data = chat.data;
  return (
    <div className="page-shell max-w-4xl">
      <header className="page-header">
        <div className="min-w-0">
          <p className="page-eyebrow mb-1"><Share2 className="h-3.5 w-3.5" aria-hidden="true" />Shared conversation</p>
          <h1 className="page-title break-words">{data.title}</h1>
          <p className="muted mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="inline-flex items-center gap-1.5">
              <UserAvatar name={data.owner.name} className="h-5 w-5 text-[9px]" />
              {data.is_owner ? "Shared by you" : `Shared by ${data.owner.name}`}
            </span>
            {data.shared_at && <span>· {formatRelativeTime(data.shared_at)}</span>}
            <span className="badge badge-neutral"><Eye className="h-3 w-3" aria-hidden="true" />Read-only</span>
          </p>
        </div>
        {data.is_owner && (
          <Link href={`/chat?session=${data.session_id}`} className="secondary-button">
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />Open in AI Chat
          </Link>
        )}
      </header>

      {data.messages.length === 0 ? (
        <div className="surface-card empty-state"><p className="muted">This conversation has no messages.</p></div>
      ) : (
        <ol className="space-y-6" aria-label="Conversation">
          {data.messages.map((message) => message.role === "user" ? (
            <li key={message.id} className="flex justify-end">
              <div className="max-w-[85%] rounded-2xl rounded-br-md bg-gradient-to-br from-brand-600 to-violet-600 px-4 py-3 text-sm leading-6 text-white shadow-glow">
                <p className="sr-only">Question:</p>
                <p className="whitespace-pre-wrap break-words">{message.content}</p>
                {message.citations?.attachments?.length ? (
                  <ul className="mt-2 flex flex-wrap gap-1.5" aria-label="Documents asked about">
                    {message.citations.attachments.map((item) => (
                      <li key={item.document_id}>
                        {item.readable === false ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-white/15 px-2 py-0.5 text-xs" title="You don't have access to this document">
                            <Lock className="h-3 w-3" aria-hidden="true" />{item.filename}
                          </span>
                        ) : (
                          <Link href={`/documents/${item.document_id}`} className="inline-flex items-center gap-1 rounded-full bg-white/15 px-2 py-0.5 text-xs underline-offset-2 hover:underline">
                            <FileText className="h-3 w-3" aria-hidden="true" />{item.filename}
                          </Link>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            </li>
          ) : (
            <li key={message.id} id={`message-${message.id}`} tabIndex={-1} className="scroll-mt-24 rounded-2xl outline-none focus-visible:ring-2 focus-visible:ring-brand-500">
              <p className="sr-only">Answer:</p>
              <RagAnswer
                messageKey={`shared-${message.id}`}
                content={message.content}
                sources={viewerSources(message)}
                confidence={message.citations?.confidence}
                retrieval={message.citations?.retrieval}
                limitations={message.citations?.evidence_limitations}
                actions={
                  <div className="flex items-center gap-0.5">
                    <AnswerCommentsButton messageId={message.id} shareToken={data.token} />
                    <FlagAnswerButton messageId={message.id} shareToken={data.token} />
                    <PinFaqButton messageId={message.id} shareToken={data.token} />
                  </div>
                }
              />
              {viewerSources(message).some((source) => source.document_id === 0) && (
                <p className="mt-2 flex items-center gap-1.5 text-xs text-slate-600 dark:text-zinc-400">
                  <Lock className="h-3.5 w-3.5" aria-hidden="true" />Some sources are in documents you can&apos;t open; their excerpts are shown without links.
                </p>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
