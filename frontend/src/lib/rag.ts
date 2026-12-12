/** Types and helpers for retrieval-augmented answers and search results. */

export type Relevance = "high" | "medium" | "low";
export type Confidence = "high" | "medium" | "low" | "none";

export type RagSource = {
  index: number;
  document_id: number;
  filename: string;
  page_number: number | null;
  chunk_index: number | null;
  excerpt: string;
  relevance: Relevance;
  cited: boolean;
  /** The sentence of the excerpt that best supports the answer. */
  highlight?: string | null;
};

export type RetrievalInfo = {
  intent?: "question" | "summary" | "comparison" | string;
  query?: string;
  rewritten?: boolean;
  mode?: string;
  vector_store?: string | null;
  reranked?: boolean;
  documents_searched?: number;
  attached_documents?: number;
  attached_from?: "question" | "conversation" | null;
  /** The selected knowledge base, when its documents were read in full. */
  knowledge_base?: string | null;
  candidates?: number;
  passages_used?: number;
  duration_ms?: number;
  /** Served from the answer cache. */
  cached?: boolean;
  /** Deep research: the sub-questions searched. */
  sub_queries?: string[];
  /** Language the question was asked in (non-English questions). */
  language?: string | null;
};

export type DocumentCitation = { document_id: number; filename: string; page_number?: number | null };

export const relevanceMeta: Record<Relevance, { label: string; className: string }> = {
  high: { label: "Strong match", className: "badge badge-success" },
  medium: { label: "Good match", className: "badge badge-info" },
  low: { label: "Partial match", className: "badge badge-neutral" },
};

export const confidenceMeta: Record<Confidence, { label: string; hint: string; dot: string; className: string }> = {
  high: {
    label: "High confidence",
    hint: "The answer is backed by passages that closely match your question.",
    dot: "bg-emerald-500",
    className: "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-400/20 dark:bg-emerald-400/10 dark:text-emerald-300",
  },
  medium: {
    label: "Medium confidence",
    hint: "The answer is supported by related passages; verify the details in the sources.",
    dot: "bg-amber-500",
    className: "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-400/20 dark:bg-amber-400/10 dark:text-amber-300",
  },
  low: {
    label: "Low confidence",
    hint: "Only loosely related passages were found; treat the answer with care.",
    dot: "bg-orange-500",
    className: "border-orange-200 bg-orange-50 text-orange-700 dark:border-orange-400/20 dark:bg-orange-400/10 dark:text-orange-300",
  },
  none: {
    label: "No evidence",
    hint: "None of your documents contains information about this question.",
    dot: "bg-slate-400",
    className: "border-slate-200 bg-slate-50 text-slate-600 dark:border-white/10 dark:bg-white/5 dark:text-zinc-300",
  },
};

const CODE = /(```[\s\S]*?```|`[^`\n]*`)/;

/** Apply `transform` to the parts of a Markdown string that are not code. */
function outsideCode(markdown: string, transform: (text: string) => string) {
  return markdown
    .split(CODE)
    .map((part, index) => (index % 2 ? part : transform(part)))
    .join("");
}

/**
 * Turn "[2]" citations into "[2](#cite-2)" links the renderer shows as chips.
 * Older answers used "[document_id=12]"; those map onto the source list too.
 */
export function linkCitations(markdown: string, sources: RagSource[]) {
  const valid = new Set(sources.map((source) => source.index));
  return outsideCode(markdown, (text) =>
    text
      .replace(/\[\s*document_id\s*=\s*(\d+)\s*\]/gi, (_, id: string) => {
        const source = sources.find((item) => item.document_id === Number(id));
        return source ? `[${source.index}]` : "";
      })
      .replace(/\[(\d{1,3}(?:\s*,\s*\d{1,3})+)\]/g, (_, list: string) =>
        list.split(",").map((value) => `[${value.trim()}]`).join(""),
      )
      .replace(/\[(\d{1,3})\](?!\()/g, (match, value: string) =>
        valid.has(Number(value)) ? `[${value}](#cite-${value})` : match,
      )
      .replace(/[ \t]+([.,;:])/g, "$1"),
  );
}

/** Plain-text copy of an answer with its sources listed underneath. */
export function answerWithSources(markdown: string, sources: RagSource[]) {
  const cited = sources.filter((source) => source.cited);
  const listed = cited.length ? cited : sources;
  if (!listed.length) return markdown;
  const lines = listed.map((source) => `[${source.index}] ${source.filename}${source.page_number ? `, page ${source.page_number}` : ""}`);
  return `${markdown}\n\nSources:\n${lines.join("\n")}`;
}

/** Sources for answers saved before passage-level sources existed. */
export function sourcesFromCitations(citations: DocumentCitation[] = []): RagSource[] {
  return citations.map((citation, position) => ({
    index: position + 1,
    document_id: citation.document_id,
    filename: citation.filename,
    page_number: citation.page_number ?? null,
    chunk_index: null,
    excerpt: "",
    relevance: "medium",
    cited: true,
  }));
}

export function formatDuration(milliseconds?: number) {
  if (milliseconds === undefined) return "";
  return milliseconds < 1000 ? `${milliseconds} ms` : `${(milliseconds / 1000).toFixed(1)} s`;
}

/** Split text into parts, flagging those that match any of the terms. */
export function highlightParts(text: string, terms: string[]) {
  const words = terms.filter((term) => term.length > 1).map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!words.length) return [{ text, match: false }];
  // Terms are stemmed ("command"), so also match their inflections ("commands").
  const pattern = new RegExp(`\\b(${words.join("|")})\\w*`, "gi");
  const parts: { text: string; match: boolean }[] = [];
  let last = 0;
  for (const found of text.matchAll(pattern)) {
    const start = found.index ?? 0;
    if (start > last) parts.push({ text: text.slice(last, start), match: false });
    parts.push({ text: found[0], match: true });
    last = start + found[0].length;
  }
  if (last < text.length) parts.push({ text: text.slice(last), match: false });
  return parts;
}

/** Link to the document viewer, opened at the cited page with the passage highlighted. */
export function sourceHref(source: Pick<RagSource, "document_id" | "page_number" | "chunk_index"> & { highlight?: string | null }): string {
  const params = new URLSearchParams();
  if (source.page_number) params.set("page", String(source.page_number));
  if (source.chunk_index !== null && source.chunk_index !== undefined) params.set("chunk", String(source.chunk_index));
  // The cited sentence, marked strongly in the viewer.
  if (source.highlight) params.set("hl", source.highlight.slice(0, 300));
  const query = params.toString();
  return `/documents/${source.document_id}${query ? `?${query}` : ""}`;
}

export type SourceDocument = { key: string; document_id: number; filename: string; sources: RagSource[] };

/**
 * Sources grouped by document, in order of first appearance, so a document
 * cited for two passages is listed once (with both passages inside it).
 * Files compared without uploading share document_id 0, so the name is part of the key.
 */
export function groupSourcesByDocument(sources: RagSource[]): SourceDocument[] {
  const groups = new Map<string, SourceDocument>();
  for (const source of sources) {
    const key = `${source.document_id}:${source.filename}`;
    const group = groups.get(key);
    if (group) group.sources.push(source);
    else groups.set(key, { key, document_id: source.document_id, filename: source.filename, sources: [source] });
  }
  return Array.from(groups.values());
}

/** Split text around one sentence (whitespace-insensitive), for marking the cited sentence. */
export function sentenceParts(text: string, sentence?: string | null): { text: string; match: boolean }[] {
  const target = sentence?.trim();
  if (!target) return [{ text, match: false }];
  const pattern = target.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+");
  const found = new RegExp(pattern, "i").exec(text);
  if (!found) return [{ text, match: false }];
  return [
    { text: text.slice(0, found.index), match: false },
    { text: found[0], match: true },
    { text: text.slice(found.index + found[0].length), match: false },
  ].filter((part) => part.text);
}
