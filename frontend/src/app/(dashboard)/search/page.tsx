"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Brain, ExternalLink, Filter, Loader2, MessageSquareText, Quote, RotateCcw, Search, SlidersHorizontal, Sparkles, Timer, X,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, getApiError } from "@/lib/api";
import { formatDuration, highlightParts, relevanceMeta, sourceHref, type Relevance } from "@/lib/rag";
import { groupSearchResults, sortGroups, type GroupSort, type SearchResult } from "@/lib/search";
import { cn } from "@/lib/utils";
import { FileIcon } from "@/components/ui/file-icon";
import { Pagination } from "@/components/ui/pagination";
import { SavedSearchesBar, type SavedSearchState } from "@/components/search/saved-searches";
import { SearchOverview, useOverviewPreference, type OverviewRequest } from "@/components/search/search-overview";

type SearchStats = {
  documents_searched: number;
  passages_searched: number;
  candidates: number;
  vector_store: string | null;
  reranked: boolean;
  duration_ms: number;
};
type SearchResponse = { query: string; results: SearchResult[]; retrieval: string; warning?: string | null; stats?: SearchStats; filters_applied?: boolean };
type Facet = { value: string; count: number };
type Facets = { documents: number; file_types: Facet[]; categories: Facet[]; tags?: Facet[] };
type KnowledgeBase = { id: number; name: string };
type Workspace = { id: number; name: string };
type Filters = { workspaceId: string; knowledgeBaseId: string; fileTypes: string[]; categories: string[]; tags: string[]; after: string; before: string };

const EMPTY_FILTERS: Filters = { workspaceId: "", knowledgeBaseId: "", fileTypes: [], categories: [], tags: [], after: "", before: "" };
const GROUPS_PER_PAGE = 5;
const SORT_OPTIONS: { value: GroupSort; label: string }[] = [
  { value: "relevance", label: "Most relevant" },
  { value: "matches", label: "Most matches" },
  { value: "name", label: "Document name" },
];

/** The search request for a query and filters (shared by results and the AI overview). */
function searchRequest(text: string, applied: Filters): OverviewRequest {
  return {
    body: {
      query: text,
      file_types: applied.fileTypes,
      categories: applied.categories,
      tags: applied.tags,
      uploaded_after: applied.after || undefined,
      uploaded_before: applied.before || undefined,
    },
    params: {
      workspace_id: applied.workspaceId ? Number(applied.workspaceId) : undefined,
      knowledge_base_id: applied.knowledgeBaseId ? Number(applied.knowledgeBaseId) : undefined,
    },
  };
}

/** Filters as saved with a saved search (the API's names, as its alerts read them). */
function savedFilters(applied: Filters): Record<string, unknown> {
  return {
    workspace_id: applied.workspaceId ? Number(applied.workspaceId) : null,
    knowledge_base_id: applied.knowledgeBaseId ? Number(applied.knowledgeBaseId) : null,
    file_types: applied.fileTypes,
    categories: applied.categories,
    tags: applied.tags,
    uploaded_after: applied.after || null,
    uploaded_before: applied.before || null,
  };
}

function fromSavedFilters(saved: Record<string, unknown>): Filters {
  const list = (value: unknown) => (Array.isArray(value) ? value.map(String) : []);
  const text = (value: unknown) => (value === null || value === undefined ? "" : String(value));
  return {
    workspaceId: text(saved.workspace_id),
    knowledgeBaseId: text(saved.knowledge_base_id),
    fileTypes: list(saved.file_types),
    categories: list(saved.categories),
    tags: list(saved.tags),
    after: text(saved.uploaded_after).slice(0, 10),
    before: text(saved.uploaded_before).slice(0, 10),
  };
}

/** Facet options plus any selected value that is no longer among them, so it can still be unticked. */
function withSelected(facets: Facet[] | undefined, selected: string[]): Facet[] | undefined {
  if (!facets) return facets;
  const missing = selected.filter((value) => !facets.some((facet) => facet.value === value));
  return [...facets, ...missing.map((value) => ({ value, count: 0 }))];
}

function toggle(list: string[], value: string) {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

export default function SearchPage() {
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const [showFilters, setShowFilters] = useState(false);
  const [sort, setSort] = useState<GroupSort>("relevance");
  const [page, setPage] = useState(1);
  const [overviewEnabled, setOverviewEnabled] = useOverviewPreference();
  const knowledgeBases = useQuery({
    queryKey: ["knowledge-bases"],
    queryFn: async () => (await api.get<KnowledgeBase[]>("/knowledge-bases/")).data,
  });
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: async () => (await api.get<Workspace[]>("/workspaces/")).data,
  });
  const facets = useQuery({
    queryKey: ["search-facets", filters.workspaceId, filters.knowledgeBaseId],
    queryFn: async () => (await api.get<Facets>("/search/facets", {
      params: {
        workspace_id: filters.workspaceId ? Number(filters.workspaceId) : undefined,
        knowledge_base_id: filters.knowledgeBaseId ? Number(filters.knowledgeBaseId) : undefined,
      },
    })).data,
  });
  const search = useMutation({
    mutationFn: async ({ text, applied }: { text: string; applied: Filters }) => {
      const request = searchRequest(text, applied);
      return (await api.post<SearchResponse>("/search/", { ...request.body, limit: 40 }, { params: request.params })).data;
    },
    onSuccess: () => setPage(1),
  });

  const activeFilterCount = filters.fileTypes.length + filters.categories.length + filters.tags.length + (filters.after ? 1 : 0) + (filters.before ? 1 : 0) + (filters.workspaceId ? 1 : 0) + (filters.knowledgeBaseId ? 1 : 0);
  const submitted = search.data?.query ?? "";
  // Text, filters, or both: filters alone list the documents that match them.
  const canSearch = Boolean(query.trim()) || activeFilterCount > 0;
  const run = (applied = filters) => {
    if (canSearch) search.mutate({ text: query.trim(), applied });
  };

  // Re-run the last search when filters change, so results always match what's selected.
  const filterKey = JSON.stringify(filters);
  const appliedSaved = useRef(false);
  useEffect(() => {
    if (appliedSaved.current) {
      appliedSaved.current = false; // a saved search set the filters and already ran
      return;
    }
    if (!search.variables) return;
    if (submitted || activeFilterCount > 0) search.mutate({ text: submitted, applied: filters });
    else search.reset(); // was listing by filters only, and every filter was removed
    // Only filters trigger this; the query re-runs on submit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterKey]);

  // A saved search: its text and filters, run at once.
  const applySaved = (saved: SavedSearchState) => {
    const restored = fromSavedFilters(saved.filters);
    const text = saved.query.trim();
    appliedSaved.current = JSON.stringify(restored) !== filterKey;
    setQuery(text);
    setFilters(restored);
    setPage(1);
    const restoredCount = restored.fileTypes.length + restored.categories.length + restored.tags.length + Number(Boolean(restored.after)) + Number(Boolean(restored.before)) + Number(Boolean(restored.workspaceId)) + Number(Boolean(restored.knowledgeBaseId));
    if (text || restoredCount) search.mutate({ text, applied: restored });
  };

  // "Search" links (e.g. the command palette) open /search?q=<text>.
  useEffect(() => {
    const asked = new URLSearchParams(window.location.search).get("q")?.trim();
    if (!asked) return;
    window.history.replaceState(null, "", window.location.pathname);
    setQuery(asked);
    search.mutate({ text: asked, applied: EMPTY_FILTERS });
    // Runs once on mount by design.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const groups = useMemo(() => sortGroups(groupSearchResults(search.data?.results ?? []), sort), [search.data, sort]);
  const pageCount = Math.max(1, Math.ceil(groups.length / GROUPS_PER_PAGE));
  const visibleGroups = groups.slice((page - 1) * GROUPS_PER_PAGE, page * GROUPS_PER_PAGE);
  const stats = search.data?.stats;
  const browsing = search.data?.retrieval === "browse";
  const overviewRequest = useMemo(
    () => (search.variables?.text ? searchRequest(search.variables.text, search.variables.applied) : null),
    [search.variables],
  );

  return (
    <div className="page-shell">
      <div className="mx-auto max-w-5xl">
        <div className="relative py-10 text-center">
          <div aria-hidden="true" className="pointer-events-none absolute left-1/2 top-0 h-48 w-[36rem] max-w-full -translate-x-1/2 rounded-full bg-gradient-to-r from-brand-500/20 via-cyan-400/15 to-fuchsia-500/15 blur-3xl" />
          <p className="page-eyebrow relative justify-center"><Sparkles className="h-3.5 w-3.5" />Knowledge search</p>
          <h1 className="relative mt-3 text-3xl font-semibold tracking-tight sm:text-4xl">
            Find answers across <span className="bg-gradient-to-r from-brand-600 via-violet-500 to-cyan-500 bg-clip-text text-transparent">your documents</span>
          </h1>
          <p className="muted relative mt-3">Vector search and exact keywords, reranked for relevance, with a short cited AI overview on top.</p>
        </div>
        <form onSubmit={(event) => { event.preventDefault(); run(); }} className="rounded-2xl bg-gradient-to-r from-slate-200 via-slate-200 to-slate-200 p-px shadow-soft transition-all focus-within:from-brand-400 focus-within:via-violet-400 focus-within:to-cyan-400 focus-within:shadow-glow-lg dark:from-white/10 dark:via-white/10 dark:to-white/10 dark:focus-within:from-brand-400/70 dark:focus-within:via-violet-400/70 dark:focus-within:to-cyan-400/70">
          <div className="flex items-center rounded-[15px] bg-white p-2 dark:bg-[#0e1018]">
            <Search className="ml-3 h-5 w-5 text-brand-500" />
            <input value={query} onChange={(event) => setQuery(event.target.value)} maxLength={5000} className="h-12 min-w-0 flex-1 bg-transparent px-3 outline-none placeholder:text-slate-400" placeholder="Ask a natural language question or search for keywords..." aria-label="Search query" />
            <button type="submit" disabled={!canSearch || search.isPending} title={canSearch ? undefined : "Type something or choose a filter"} className="primary-button h-11 px-5">{search.isPending ? <><Loader2 className="h-4 w-4 animate-spin" />Searching</> : "Search"}</button>
          </div>
        </form>

        <div className="mt-4 flex flex-wrap items-center gap-2">
          <button onClick={() => setShowFilters((value) => !value)} className={cn("secondary-button h-10", showFilters && "!border-brand-300 !text-brand-700 dark:!text-brand-200")} aria-expanded={showFilters}>
            <SlidersHorizontal className="h-4 w-4" />Filters
            {activeFilterCount > 0 && <span className="flex h-5 min-w-5 items-center justify-center rounded-full bg-brand-500 px-1 text-[11px] font-semibold text-white">{activeFilterCount}</span>}
          </button>
          {filters.fileTypes.map((value) => <FilterChip key={`t-${value}`} label={`.${value}`} onRemove={() => setFilters((current) => ({ ...current, fileTypes: toggle(current.fileTypes, value) }))} />)}
          {filters.tags.map((value) => <FilterChip key={`g-${value}`} label={`#${value}`} onRemove={() => setFilters((current) => ({ ...current, tags: toggle(current.tags, value) }))} />)}
          {filters.categories.map((value) => <FilterChip key={`c-${value}`} label={value} onRemove={() => setFilters((current) => ({ ...current, categories: toggle(current.categories, value) }))} />)}
          {filters.after && <FilterChip label={`From ${filters.after}`} onRemove={() => setFilters((current) => ({ ...current, after: "" }))} />}
          {filters.before && <FilterChip label={`Until ${filters.before}`} onRemove={() => setFilters((current) => ({ ...current, before: "" }))} />}
          {activeFilterCount > 0 && (
            <button onClick={() => setFilters(EMPTY_FILTERS)} className="inline-flex h-8 items-center gap-1 rounded-lg px-2 text-xs font-medium text-slate-500 hover:text-slate-800 dark:hover:text-zinc-200"><RotateCcw className="h-3.5 w-3.5" />Clear all</button>
          )}
          <div className="ml-auto">
            <SavedSearchesBar current={canSearch ? { query: query.trim(), filters: savedFilters(filters) } : null} onApply={applySaved} />
          </div>
        </div>

        {showFilters && (
          <div className="surface-card mt-3 grid animate-fade-in gap-5 p-5 md:grid-cols-2">
            <div className="space-y-3">
              <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">Scope
                <select value={filters.workspaceId} onChange={(event) => setFilters((current) => ({ ...current, workspaceId: event.target.value }))} className="field mt-2 normal-case tracking-normal text-slate-900" aria-label="Workspace">
                  <option value="">All accessible workspaces</option>
                  {(workspaces.data || []).map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.name}</option>)}
                </select>
              </label>
              <select value={filters.knowledgeBaseId} onChange={(event) => setFilters((current) => ({ ...current, knowledgeBaseId: event.target.value }))} className="field" aria-label="Knowledge base">
                <option value="">All knowledge bases</option>
                {(knowledgeBases.data || []).map((base) => <option key={base.id} value={base.id}>{base.name}</option>)}
              </select>
              <div>
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">Uploaded</p>
                <div className="mt-2 flex items-center gap-2">
                  <input type="date" value={filters.after} max={filters.before || undefined} onChange={(event) => setFilters((current) => ({ ...current, after: event.target.value }))} className="field" aria-label="Uploaded on or after" />
                  <span className="text-xs text-slate-400">to</span>
                  <input type="date" value={filters.before} min={filters.after || undefined} onChange={(event) => setFilters((current) => ({ ...current, before: event.target.value }))} className="field" aria-label="Uploaded on or before" />
                </div>
              </div>
            </div>
            <div className="space-y-4">
              <FacetGroup title="File type" facets={withSelected(facets.data?.file_types, filters.fileTypes)} selected={filters.fileTypes} format={(value) => `.${value}`} onToggle={(value) => setFilters((current) => ({ ...current, fileTypes: toggle(current.fileTypes, value) }))} loading={facets.isLoading} />
              <FacetGroup title="Category" facets={withSelected(facets.data?.categories, filters.categories)} selected={filters.categories} onToggle={(value) => setFilters((current) => ({ ...current, categories: toggle(current.categories, value) }))} loading={facets.isLoading} />
              <FacetGroup title="Tags" facets={withSelected(facets.data?.tags, filters.tags)} selected={filters.tags} format={(value) => `#${value}`} onToggle={(value) => setFilters((current) => ({ ...current, tags: toggle(current.tags, value) }))} loading={facets.isLoading} />
            </div>
            <div className="flex items-center justify-end gap-3 border-t border-slate-100 pt-4 dark:border-white/[0.06] md:col-span-2">
              {!query.trim() && <p className="mr-auto text-xs text-slate-500 dark:text-zinc-500">No search text: shows every document that matches the filters.</p>}
              <button type="button" onClick={() => { run(); setShowFilters(false); }} disabled={!canSearch || search.isPending} className="primary-button h-9 px-4">
                {query.trim() ? "Search with filters" : "Show matching documents"}
              </button>
            </div>
          </div>
        )}

        {search.isError && <div className="alert-error mt-6">{getApiError(search.error)}</div>}
        {search.isPending && <div className="mt-6 space-y-3">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-28 rounded-2xl" />)}</div>}
        {!search.isPending && !search.isSuccess && !search.isError && (
          <div className="stagger mt-10 grid gap-3 sm:grid-cols-3">
            {[
              { icon: Brain, title: "Ask naturally", text: "“What is our data retention policy?”" },
              { icon: Quote, title: "Exact terms", text: "Names, codes and commands are matched precisely." },
              { icon: Filter, title: "Narrow the scope", text: "Filter by file type, category, date, workspace or knowledge base." },
            ].map((tip) => (
              <div key={tip.title} className="surface-card p-4">
                <span className="icon-chip h-9 w-9"><tip.icon className="h-4 w-4" /></span>
                <p className="mt-3 text-sm font-medium">{tip.title}</p>
                <p className="mt-1 text-xs text-slate-500 dark:text-zinc-500">{tip.text}</p>
              </div>
            ))}
          </div>
        )}
        {search.isSuccess && !search.isPending && (
          <section className="mt-6 animate-fade-in">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-500 dark:text-zinc-400">
                {browsing ? (
                  <span><strong className="font-semibold text-slate-800 dark:text-zinc-100">{groups.length}</strong> document{groups.length === 1 ? "" : "s"} match{groups.length === 1 ? "es" : ""} your filters</span>
                ) : (
                  <span>
                    <strong className="font-semibold text-slate-800 dark:text-zinc-100">{search.data.results.length}</strong> passage{search.data.results.length === 1 ? "" : "s"} in{" "}
                    <strong className="font-semibold text-slate-800 dark:text-zinc-100">{groups.length}</strong> document{groups.length === 1 ? "" : "s"}
                  </span>
                )}
                {stats && !browsing && (
                  <span className="inline-flex items-center gap-1 text-xs text-slate-400">
                    <Timer className="h-3 w-3" />{formatDuration(stats.duration_ms)} · searched {stats.documents_searched} document{stats.documents_searched === 1 ? "" : "s"}
                    {search.data.filters_applied ? " (filtered)" : ""}
                    {search.data.retrieval === "hybrid" ? ` · ${stats.vector_store === "chroma" ? "vector DB" : "semantic"} + keywords` : " · keywords only"}
                    {stats.reranked ? " · reranked" : ""}
                  </span>
                )}
              </div>
              {search.data.results.length > 0 && (
                <div className="flex items-center gap-2">
                  <select value={sort} onChange={(event) => { setSort(event.target.value as GroupSort); setPage(1); }} className="field h-9 w-40" aria-label="Sort results">
                    {SORT_OPTIONS.filter((option) => !browsing || option.value !== "matches").map((option) => (
                      <option key={option.value} value={option.value}>{browsing && option.value === "relevance" ? "Newest first" : option.label}</option>
                    ))}
                  </select>
                  {!browsing && (
                    <Link href={`/chat?q=${encodeURIComponent(submitted)}`} className="secondary-button h-9">
                      <MessageSquareText className="h-4 w-4 text-brand-500" />Ask AI
                    </Link>
                  )}
                </div>
              )}
            </div>
            {search.data.warning && <p className="alert-warning mb-3">{search.data.warning}</p>}
            {search.data.results.length === 0 ? (
              <div className="surface-card empty-state min-h-56">
                <div className="empty-state-icon"><Search className="h-6 w-6" /></div>
                {browsing ? (
                  <>
                    <p className="font-medium">No documents match these filters</p>
                    <p className="muted mt-1 max-w-md">Remove a filter or widen the date range.</p>
                  </>
                ) : (
                  <>
                    <p className="font-medium">No relevant documents found</p>
                    <p className="muted mt-1 max-w-md">None of your {activeFilterCount ? "filtered " : ""}documents matches “{submitted}” closely enough. Try other keywords{activeFilterCount ? " or clear some filters" : ""}.</p>
                  </>
                )}
              </div>
            ) : (
              <>
                {overviewRequest && <SearchOverview request={overviewRequest} enabled={overviewEnabled} onToggle={setOverviewEnabled} />}
                <div key={`${page}-${sort}`} className="stagger space-y-3">
                  {visibleGroups.map((group) => <DocumentResult key={group.documentId} documentId={group.documentId} filename={group.filename} passages={group.passages} browsing={browsing} />)}
                </div>
                <Pagination page={page} pageCount={pageCount} onChange={(value) => { setPage(value); window.scrollTo({ top: 0, behavior: "smooth" }); }} total={groups.length} pageSize={GROUPS_PER_PAGE} noun="document" />
              </>
            )}
          </section>
        )}
      </div>
    </div>
  );
}

function FilterChip({ label, onRemove }: { label: string; onRemove: () => void }) {
  return (
    <span className="inline-flex h-8 animate-scale-in items-center gap-1 rounded-full border border-brand-200 bg-brand-50 pl-3 pr-1 text-xs font-medium text-brand-700 dark:border-brand-400/20 dark:bg-brand-400/10 dark:text-brand-200">
      {label}
      <button onClick={onRemove} className="flex h-6 w-6 items-center justify-center rounded-full hover:bg-brand-500/15" aria-label={`Remove filter ${label}`}><X className="h-3 w-3" /></button>
    </span>
  );
}

function FacetGroup({ title, facets, selected, onToggle, format = (value) => value, loading }: { title: string; facets?: Facet[]; selected: string[]; onToggle: (value: string) => void; format?: (value: string) => string; loading: boolean }) {
  return (
    <div>
      <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">{title}</p>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {loading && [1, 2, 3].map((item) => <span key={item} className="skeleton h-7 w-16" />)}
        {facets?.length === 0 && <span className="text-xs text-slate-400">None yet</span>}
        {facets?.map((facet) => {
          const active = selected.includes(facet.value);
          return (
            <button
              key={facet.value}
              onClick={() => onToggle(facet.value)}
              aria-pressed={active}
              className={cn(
                "inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium transition",
                active ? "border-brand-400 bg-brand-500 text-white shadow-glow" : "border-slate-200 text-slate-600 hover:border-brand-300 dark:border-white/10 dark:text-zinc-300",
              )}
            >
              {format(facet.value)}<span className={active ? "text-white/80" : "text-slate-400"}>{facet.count}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

function DocumentResult({ documentId, filename, passages, browsing = false }: { documentId: number; filename: string; passages: SearchResult[]; browsing?: boolean }) {
  const [showAll, setShowAll] = useState(false);
  const best = passages.reduce<Relevance>(
    (current, passage) => (({ high: 0, medium: 1, low: 2 })[passage.relevance ?? "medium"] < ({ high: 0, medium: 1, low: 2 })[current] ? passage.relevance ?? "medium" : current),
    "low",
  );
  const pages = Array.from(new Set(passages.map((passage) => passage.page_number).filter((page): page is number => page !== null))).sort((a, b) => a - b);
  const visible = showAll ? passages : passages.slice(0, 2);
  return (
    <article className="surface-card card-hover p-5">
      <div className="flex items-start gap-4">
        <FileIcon filename={filename} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Link href={`/documents/${documentId}`} className="min-w-0 flex-1 truncate font-semibold hover:text-brand-600 dark:hover:text-brand-300" title={filename}>{filename}</Link>
            {!browsing && <span className={relevanceMeta[best].className}>{relevanceMeta[best].label}</span>}
          </div>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-zinc-500">
            {browsing ? "Beginning of the document" : <>
              {passages.length} matching passage{passages.length === 1 ? "" : "s"}
              {pages.length > 0 && ` · page${pages.length === 1 ? "" : "s"} ${pages.join(", ")}`}
            </>}
          </p>
          <div className="mt-3 space-y-3">
            {visible.map((passage) => <Passage key={`${passage.document_id}-${passage.chunk_index}`} passage={passage} browsing={browsing} />)}
          </div>
          {passages.length > 2 && (
            <button onClick={() => setShowAll((value) => !value)} className="mt-3 text-xs font-medium text-brand-600 hover:underline dark:text-brand-300">
              {showAll ? "Show fewer passages" : `Show ${passages.length - 2} more passage${passages.length - 2 === 1 ? "" : "s"}`}
            </button>
          )}
        </div>
      </div>
    </article>
  );
}

function Passage({ passage, browsing = false }: { passage: SearchResult; browsing?: boolean }) {
  const [open, setOpen] = useState(false);
  const relevance = relevanceMeta[passage.relevance ?? "medium"];
  return (
    <div className="relative rounded-xl border border-slate-100 bg-slate-50/60 px-4 py-3 dark:border-white/[0.06] dark:bg-white/[0.02]">
      <div className="mb-1.5 flex items-center gap-2 text-xs">
        <span className="font-semibold text-brand-600 dark:text-brand-300">
          {passage.page_number ? `Page ${passage.page_number}` : `Section ${passage.chunk_index + 1}`}
        </span>
        {!browsing && <>
          <span className="text-slate-300 dark:text-zinc-600">•</span>
          <span className="text-slate-500 dark:text-zinc-500">{relevance.label}</span>
        </>}
        {passage.matched_terms && passage.matched_terms.length > 0 && (
          <span className="hidden truncate text-slate-400 sm:inline">· matches {passage.matched_terms.join(", ")}</span>
        )}
        <Link href={sourceHref(passage)} className="ml-auto inline-flex shrink-0 items-center gap-1 font-medium text-brand-600 hover:underline dark:text-brand-300">
          View in document<ExternalLink className="h-3 w-3" />
        </Link>
      </div>
      <p className={cn("whitespace-pre-line text-sm leading-6 text-slate-600 dark:text-zinc-400", !open && "line-clamp-4")}>
        {highlightParts(passage.excerpt, passage.matched_terms ?? []).map((part, index) =>
          part.match
            ? <mark key={index} className="rounded bg-amber-200/70 px-0.5 text-slate-900 dark:bg-amber-400/25 dark:text-amber-100">{part.text}</mark>
            : <span key={index}>{part.text}</span>,
        )}
      </p>
      {passage.excerpt.length > 320 && (
        <button onClick={() => setOpen((value) => !value)} className="mt-1 text-xs font-medium text-brand-600 hover:underline dark:text-brand-300">
          {open ? "Show less" : "Read full passage"}
        </button>
      )}
    </div>
  );
}
