"use client";

import { Check, ChevronDown, Copy, ExternalLink, Info, Layers, Search as SearchIcon, Sparkles, Timer } from "lucide-react";
import Link from "next/link";
import { useRef, useState, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { FileIcon } from "@/components/ui/file-icon";
import { cn } from "@/lib/utils";
import {
  answerWithSources, confidenceMeta, formatDuration, groupSourcesByDocument, linkCitations, relevanceMeta, sentenceParts, sourceHref,
  type Confidence, type RagSource, type RetrievalInfo, type SourceDocument,
} from "@/lib/rag";

type Props = {
  messageKey: string;
  content: string;
  sources: RagSource[];
  confidence?: Confidence;
  retrieval?: RetrievalInfo;
  limitations?: string[];
  /** Extra controls for the footer (feedback, regenerate, ...). */
  actions?: ReactNode;
  /** Shown while the answer is still being written (streaming). */
  streaming?: boolean;
  /** Open a source in place instead of navigating to the document viewer. */
  onOpenSource?: (source: RagSource) => void;
  /** Content shown under the answer text (e.g. a calculated table). */
  extra?: ReactNode;
};

export function RagAnswer({ messageKey, content, sources, confidence, retrieval, limitations, actions, streaming = false, onOpenSource, extra }: Props) {
  const [active, setActive] = useState<number | null>(null);
  const [showAll, setShowAll] = useState(false);
  const sourceId = (index: number) => `${messageKey}-source-${index}`;

  function focusSource(index: number) {
    setActive(index);
    setShowAll(true);
    window.requestAnimationFrame(() => {
      document.getElementById(sourceId(index))?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
    window.setTimeout(() => setActive((current) => (current === index ? null : current)), 2400);
  }

  const components: Components = {
    a({ href, children }) {
      if (href?.startsWith("#cite-")) {
        const index = Number(href.slice(6));
        const source = sources.find((item) => item.index === index);
        if (source) return <CitationChip source={source} onSelect={() => focusSource(index)} />;
      }
      // App pages (e.g. /documents/12 in a document list) open in place; other links in a new tab.
      if (href?.startsWith("/") && !href.startsWith("//")) return <Link href={href}>{children}</Link>;
      return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
    },
    pre({ children }) {
      return <CodeBlock>{children}</CodeBlock>;
    },
    table({ children }) {
      return <div className="my-3 overflow-x-auto rounded-xl border border-slate-200 dark:border-white/10"><table>{children}</table></div>;
    },
  };

  const cited = sources.filter((source) => source.cited);
  const primary = cited.length ? cited : sources;
  const others = cited.length ? sources.filter((source) => !source.cited) : [];

  return (
    // No overflow-hidden here: citation previews must be able to overflow the card.
    <div className="surface-card">
      {confidence && (
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 px-5 py-2.5 dark:border-white/[0.06]">
          <ConfidencePill confidence={confidence} />
          {retrieval?.intent === "summary" && <span className="badge badge-neutral">Summary</span>}
          {retrieval?.intent === "comparison" && <span className="badge badge-neutral">Comparison</span>}
          {retrieval?.mode === "faq" && <span className="badge badge-success" title="A reviewer approved this answer for this question">Approved answer</span>}
          {retrieval?.mode === "tabular" && <span className="badge badge-info" title="Calculated exactly from the spreadsheet rows, not estimated by the AI">Exact calculation</span>}
          {retrieval?.mode === "deep_research" && (
            <span className="badge badge-info" title={retrieval.sub_queries?.length ? `Searched for:\n${retrieval.sub_queries.map((item) => `• ${item}`).join("\n")}` : undefined}>Deep research</span>
          )}
          {retrieval?.language && <span className="badge badge-neutral" title={`Your question (${retrieval.language} script) was searched in English and answered in its own language`}>Answered in your language</span>}
          {retrieval?.rewritten && retrieval.query && (
            <span className="inline-flex min-w-0 items-center gap-1 text-xs text-slate-500 dark:text-zinc-400" title="Your follow-up was rewritten into a standalone search using the conversation.">
              <SearchIcon className="h-3 w-3 shrink-0" />
              <span className="truncate">Searched for “{retrieval.query}”</span>
            </span>
          )}
        </div>
      )}

      <div className="px-5 py-4">
        <article className="chat-markdown" aria-busy={streaming}>
          <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>{linkCitations(content, sources)}</ReactMarkdown>
          {streaming && <span className="ml-0.5 inline-block h-4 w-1.5 translate-y-0.5 animate-pulse rounded-sm bg-brand-500" aria-hidden="true" />}
        </article>
        {extra && <div className="mt-3">{extra}</div>}
        {limitations && limitations.length > 0 && (
          <div className="alert-warning mt-3 flex items-start gap-2 text-[13px]">
            <Info className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="space-y-1">{limitations.map((item) => <p key={item}>{item}</p>)}</div>
          </div>
        )}
      </div>

      {sources.length > 0 && (
        <div className="border-t border-slate-100 bg-slate-50/60 px-5 py-3 dark:border-white/[0.06] dark:bg-white/[0.015]">
          <div className="mb-2 flex items-center justify-between gap-2">
            <p className="flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-slate-400">
              <Layers className="h-3.5 w-3.5" />{sourceSummary(cited.length ? "Sources cited" : "Retrieved", primary)}
            </p>
            <button onClick={() => setShowAll((value) => !value)} className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-brand-600 transition hover:bg-brand-500/10 dark:text-brand-300">
              {showAll ? "Hide passages" : "Show passages"}
              <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", showAll && "rotate-180")} />
            </button>
          </div>
          <div className="space-y-2">
            {groupSourcesByDocument(primary).map((group) => (
              <SourceDocumentCard key={group.key} group={group} sourceId={sourceId} expanded={showAll} active={active} onOpen={onOpenSource} />
            ))}
          </div>
          {showAll && others.length > 0 && (
            <>
              <p className="mb-2 mt-4 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-slate-400">Also retrieved, not used in the answer</p>
              <div className="space-y-2 opacity-80">
                {groupSourcesByDocument(others).map((group) => (
                  <SourceDocumentCard key={group.key} group={group} sourceId={sourceId} expanded active={active} onOpen={onOpenSource} />
                ))}
              </div>
            </>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 px-3 py-1.5 dark:border-white/[0.06]">
        <RetrievalStats retrieval={retrieval} />
        <div className="flex items-center gap-0.5">
          {actions}
          {!streaming && <CopyButton text={answerWithSources(content, sources)} />}
        </div>
      </div>
    </div>
  );
}

export function ConfidencePill({ confidence }: { confidence: Confidence }) {
  const meta = confidenceMeta[confidence];
  return (
    <span className={cn("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium", meta.className)} title={meta.hint}>
      <span className={cn("h-1.5 w-1.5 rounded-full", meta.dot)} />{meta.label}
    </span>
  );
}

function CitationChip({ source, onSelect }: { source: RagSource; onSelect: () => void }) {
  return (
    <span className="group/cite relative mx-0.5 inline-block align-baseline">
      <button
        type="button"
        onClick={onSelect}
        className="inline-flex h-[18px] min-w-[18px] -translate-y-px items-center justify-center rounded-md bg-brand-500/10 px-1 text-[10.5px] font-semibold leading-none text-brand-700 ring-1 ring-brand-500/25 transition hover:bg-brand-500 hover:text-white dark:bg-brand-400/15 dark:text-brand-200"
        aria-label={`Source ${source.index}: ${source.filename}${source.page_number ? `, page ${source.page_number}` : ""}`}
      >
        {source.index}
      </button>
      <span role="tooltip" className="pointer-events-none invisible absolute bottom-full left-1/2 z-30 mb-2 w-72 -translate-x-1/2 translate-y-1 rounded-xl border border-slate-200 bg-white p-3 text-left text-xs leading-5 opacity-0 shadow-xl transition-all duration-150 group-hover/cite:visible group-hover/cite:translate-y-0 group-hover/cite:opacity-100 group-focus-within/cite:visible group-focus-within/cite:opacity-100 dark:border-white/10 dark:bg-[#141622]">
        <span className="flex items-center gap-1.5 font-semibold text-slate-800 dark:text-zinc-100">
          <span className="truncate">{source.filename}</span>
          {source.page_number && <span className="shrink-0 font-normal text-slate-400">· p. {source.page_number}</span>}
        </span>
        {source.excerpt && <span className="mt-1 line-clamp-4 block whitespace-pre-line text-slate-500 dark:text-zinc-400">{source.excerpt}</span>}
      </span>
    </span>
  );
}

function sourceSummary(label: string, sources: RagSource[]) {
  const documents = groupSourcesByDocument(sources).length;
  const detail = documents === sources.length
    ? `${documents}`
    : `${documents} document${documents === 1 ? "" : "s"}, ${sources.length} passages`;
  return `${label} (${detail})`;
}

/**
 * One card per document; each cited passage is a row inside it. The match
 * label belongs to the passage (how well that page answers the question), so
 * it sits on the passage row, not on the document.
 */
function SourceDocumentCard({ group, sourceId, expanded, active, onOpen }: {
  group: SourceDocument; sourceId: (index: number) => string; expanded: boolean; active: number | null; onOpen?: (source: RagSource) => void;
}) {
  const highlighted = group.sources.some((source) => source.index === active);
  const pages = Array.from(new Set(group.sources.map((source) => source.page_number).filter((page): page is number => page !== null))).sort((a, b) => a - b);
  const several = group.sources.length > 1;
  return (
    <div className={cn(
      "rounded-xl border bg-white transition-all duration-300 dark:bg-white/[0.02]",
      highlighted ? "border-brand-400 shadow-glow ring-2 ring-brand-400/30" : "border-slate-200/80 dark:border-white/[0.07]",
    )}>
      <div className="flex items-center gap-3 px-3 py-2">
        {several
          ? <FileIcon filename={group.filename} size="sm" />
          : <><SourceNumber index={group.sources[0].index} /><FileIcon filename={group.filename} size="sm" /></>}
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium" title={group.filename}>{group.filename}</p>
          <p className="text-xs text-slate-500 dark:text-zinc-500">
            {several
              ? `${group.sources.length} passages${pages.length ? ` · page${pages.length === 1 ? "" : "s"} ${pages.join(", ")}` : ""}`
              : passageLabel(group.sources[0])}
          </p>
        </div>
        {!several && <MatchLabel source={group.sources[0]} />}
        {!several && <OpenSource source={group.sources[0]} onOpen={onOpen} />}
      </div>
      {several && (
        <div className="divide-y divide-slate-100 border-t border-slate-100 dark:divide-white/[0.05] dark:border-white/[0.06]">
          {group.sources.map((source) => (
            <div key={source.index} id={sourceId(source.index)} className={cn("transition-colors", active === source.index && "bg-brand-500/[0.06]")}>
              <div className="flex items-center gap-3 px-3 py-1.5">
                <SourceNumber index={source.index} />
                <span className="flex-1 text-xs text-slate-600 dark:text-zinc-400">{passageLabel(source)}</span>
                <MatchLabel source={source} />
                <OpenSource source={source} onOpen={onOpen} />
              </div>
              {expanded && source.excerpt && <Excerpt text={source.excerpt} highlight={source.highlight} />}
            </div>
          ))}
        </div>
      )}
      {!several && (
        <div id={sourceId(group.sources[0].index)}>
          {expanded && group.sources[0].excerpt && <div className="border-t border-slate-100 dark:border-white/[0.06]"><Excerpt text={group.sources[0].excerpt} highlight={group.sources[0].highlight} /></div>}
        </div>
      )}
    </div>
  );
}

function SourceNumber({ index }: { index: number }) {
  return <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-brand-500 to-violet-500 text-[11px] font-bold text-white">{index}</span>;
}

function passageLabel(source: RagSource) {
  return source.page_number ? `Page ${source.page_number}` : source.chunk_index !== null ? `Section ${source.chunk_index + 1}` : "Document";
}

function MatchLabel({ source }: { source: RagSource }) {
  if (!source.excerpt) return null;
  const relevance = relevanceMeta[source.relevance] ?? relevanceMeta.medium;
  return <span className={cn(relevance.className, "hidden sm:inline-flex")} title="How closely this passage matches the question">{relevance.label}</span>;
}

function OpenSource({ source, onOpen }: { source: RagSource; onOpen?: (source: RagSource) => void }) {
  if (onOpen) {
    return (
      <button onClick={() => onOpen(source)} className="ghost-icon-button shrink-0" aria-label={`Show ${source.filename} at this passage`} title="Show in document">
        <ExternalLink className="h-4 w-4" />
      </button>
    );
  }
  // document_id 0 is a file compared without uploading it: there is no viewer page.
  if (source.document_id <= 0) return null;
  return (
    <Link href={sourceHref(source)} className="ghost-icon-button shrink-0" aria-label={`Open ${source.filename} at this passage`} title="Open in document viewer">
      <ExternalLink className="h-4 w-4" />
    </Link>
  );
}

function Excerpt({ text, highlight }: { text: string; highlight?: string | null }) {
  const [open, setOpen] = useState(false);
  const parts = sentenceParts(text, highlight);
  return (
    <div className="px-3 py-2.5">
      <p className={cn("whitespace-pre-line text-[13px] leading-6 text-slate-600 dark:text-zinc-400", !open && !highlight && "line-clamp-4", !open && highlight && "line-clamp-6")}>
        {parts.map((part, index) => part.match
          ? <mark key={index} className="rounded bg-amber-200/70 px-0.5 text-slate-800 dark:bg-amber-400/25 dark:text-amber-100" title="The sentence that supports the answer">{part.text}</mark>
          : <span key={index}>{part.text}</span>)}
      </p>
      {text.length > 280 && (
        <button onClick={() => setOpen((value) => !value)} className="mt-1 text-xs font-medium text-brand-600 hover:underline dark:text-brand-300">
          {open ? "Show less" : "Read full passage"}
        </button>
      )}
    </div>
  );
}

function RetrievalStats({ retrieval }: { retrieval?: RetrievalInfo }) {
  if (!retrieval || retrieval.documents_searched === undefined) return <span />;
  const attached = retrieval.attached_documents ?? 0;
  const earlier = retrieval.attached_from === "conversation";
  const method = retrieval.mode === "faq"
    ? "Approved answer from the FAQ"
    : retrieval.mode === "tabular"
    ? "Calculated from the spreadsheet"
    : retrieval.mode === "deep_research"
    ? `Deep research${retrieval.sub_queries?.length ? ` · ${retrieval.sub_queries.length} sub-questions` : ""}`
    : retrieval.mode === "attached_full"
    ? earlier
      ? `Used the document${attached === 1 ? "" : "s"} attached earlier in this chat`
      : `Read the attached document${attached === 1 ? "" : "s"} in full`
    : retrieval.mode === "scope_full"
    ? retrieval.knowledge_base
      ? `Read the “${retrieval.knowledge_base}” knowledge base in full`
      : `Read your document${retrieval.documents_searched === 1 ? "" : "s"} in full`
    : retrieval.mode === "keyword_fallback"
    ? "Keyword search"
    : retrieval.mode === "document_scan"
      ? "Whole-document summary"
      : retrieval.mode === "document_list"
        ? "Your document library"
        : `Hybrid search${retrieval.vector_store === "chroma" ? " (vector DB + keywords)" : " (semantic + keywords)"}${retrieval.reranked ? " · reranked" : ""}`;
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 px-2 text-[11px] text-slate-400 dark:text-zinc-500">
      <span className="inline-flex items-center gap-1"><Sparkles className="h-3 w-3" />{method}</span>
      <span>{retrieval.documents_searched} {attached && !earlier ? "attached " : ""}document{retrieval.documents_searched === 1 ? "" : "s"} {retrieval.mode === "document_list" ? "listed" : attached && !earlier ? "used" : "searched"}</span>
      {retrieval.passages_used !== undefined && retrieval.mode !== "document_list" && <span>{retrieval.passages_used} passage{retrieval.passages_used === 1 ? "" : "s"} used</span>}
      {retrieval.cached && <span title="The same question was answered recently from the same documents">Cached answer</span>}
      {retrieval.duration_ms !== undefined && <span className="inline-flex items-center gap-1"><Timer className="h-3 w-3" />{formatDuration(retrieval.duration_ms)}</span>}
    </span>
  );
}

function CodeBlock({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLPreElement>(null);
  return (
    <div className="group/code relative">
      <pre ref={ref}>{children}</pre>
      <span className="absolute right-2 top-2 opacity-0 transition group-hover/code:opacity-100 focus-within:opacity-100">
        <CopyButton text={() => ref.current?.innerText ?? ""} dark />
      </span>
    </div>
  );
}

export function CopyButton({ text, dark = false }: { text: string | (() => string); dark?: boolean }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      onClick={() => {
        void navigator.clipboard.writeText(typeof text === "function" ? text() : text).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        });
      }}
      className={dark ? "flex h-7 w-7 items-center justify-center rounded-lg bg-white/10 text-slate-300 backdrop-blur transition hover:bg-white/20 hover:text-white" : "ghost-icon-button"}
      aria-label={copied ? "Copied" : "Copy"}
      title={copied ? "Copied" : "Copy"}
    >
      {copied ? <Check className="h-4 w-4 text-emerald-400" /> : <Copy className="h-4 w-4" />}
    </button>
  );
}
