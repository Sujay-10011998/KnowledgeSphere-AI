/** Grouping and sorting of search results (pure, unit-tested). */
import type { Relevance } from "@/lib/rag";

export type SearchResult = {
  document_id: number;
  filename: string;
  score: number;
  relevance?: Relevance;
  matched_terms?: string[];
  excerpt: string;
  page_number: number | null;
  chunk_index: number;
};

export type ResultGroup = { documentId: number; filename: string; passages: SearchResult[]; bestScore: number; rank: number };
export type GroupSort = "relevance" | "matches" | "name";

/** Passages grouped by document, in the order the server ranked their best passage. */
export function groupSearchResults(results: SearchResult[]): ResultGroup[] {
  const groups = new Map<number, ResultGroup>();
  results.forEach((result, position) => {
    const group = groups.get(result.document_id);
    if (group) {
      group.passages.push(result);
      group.bestScore = Math.max(group.bestScore, result.score);
    } else {
      groups.set(result.document_id, { documentId: result.document_id, filename: result.filename, passages: [result], bestScore: result.score, rank: position });
    }
  });
  return Array.from(groups.values());
}

export function sortGroups(groups: ResultGroup[], sort: GroupSort): ResultGroup[] {
  const sorted = [...groups];
  if (sort === "relevance") sorted.sort((a, b) => a.rank - b.rank);
  else if (sort === "matches") sorted.sort((a, b) => b.passages.length - a.passages.length || a.rank - b.rank);
  else sorted.sort((a, b) => a.filename.localeCompare(b.filename, undefined, { sensitivity: "base", numeric: true }));
  return sorted;
}
