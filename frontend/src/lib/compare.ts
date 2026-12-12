import type { Confidence, DocumentCitation, RagSource, RetrievalInfo } from "@/lib/rag";

export type CompareMode = "auto" | "versions" | "topics";
export type Location = { text: string; location: string | null };
export type DiffSegment = ["=" | "-" | "+", string];

export type DiffRow =
  | { kind: "same"; left: Location; right: Location }
  | { kind: "changed"; left: Location; right: Location; segments: DiffSegment[] }
  | { kind: "added"; right: Location }
  | { kind: "removed"; left: Location }
  | { kind: "skip"; count: number };

export type DiffStats = { added: number; removed: number; changed: number; unchanged: number };
export type Scores = { text_match: number; meaning: number | null; vocabulary: number };

export type SectionSide = { title: string; index: number; words: number; location: string | null };
export type SectionItem = {
  status: "same" | "changed" | "only_left" | "only_right";
  left: SectionSide | null;
  right: SectionSide | null;
  text_match: number;
  moved: boolean;
  renamed: boolean;
};

export type FactCell = { value: string; context: string; location: string | null } | null;
export type FactRow = {
  kind: string;
  kind_label: string;
  label: string;
  status: "same" | "changed" | "partial";
  values: FactCell[];
};

export type Analysis = {
  mode: "versions" | "topics";
  detected_mode: "versions" | "topics";
  scores?: Scores;
  diff?: { rows: DiffRow[]; stats: DiffStats; text_match: number; truncated: boolean };
  sections?: { items: SectionItem[]; method: string[]; stats: Record<string, number> };
  pairs?: { a: number; b: number; scores: Scores; stats: DiffStats }[];
  facts: FactRow[];
  duration_ms: number;
};

export type ComparedDocument = { key: string; document_id: number | null; filename: string };

export type ComparisonResult = {
  id?: number;
  title: string;
  is_shared?: boolean;
  is_owner?: boolean;
  created_at?: string;
  documents: ComparedDocument[];
  mode: "versions" | "topics";
  focus: string | null;
  upload_filename: string | null;
  analysis: Analysis;
  answer?: string;
  citations?: DocumentCitation[];
  sources?: RagSource[];
  confidence?: Confidence;
  evidence_limitations?: string[];
  retrieval?: RetrievalInfo;
};

export type SavedComparison = {
  id: number;
  title: string;
  is_shared: boolean;
  is_owner: boolean;
  created_at: string;
  mode: "versions" | "topics";
  focus: string | null;
  document_count: number;
  upload_filename: string | null;
};

export const MAX_COMPARE_DOCUMENTS = 5;
export const SAME_FILES_MESSAGE = "Both files are the same. Choose different files to compare.";

export function percent(value: number | null | undefined) {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

export function textMatchLabel(score: number) {
  if (score >= 0.9) return "Nearly identical text";
  if (score >= 0.6) return "Mostly the same text";
  if (score >= 0.35) return "Same document, heavily edited";
  if (score >= 0.1) return "Some shared passages";
  return "Different text";
}

export function meaningLabel(score: number | null) {
  if (score === null) return "Not available";
  if (score >= 0.7) return "Same subject";
  if (score >= 0.45) return "Related subjects";
  if (score >= 0.25) return "Loosely related";
  return "Unrelated subjects";
}

export function vocabularyLabel(score: number) {
  if (score >= 0.6) return "Very similar vocabulary";
  if (score >= 0.35) return "Substantial overlap";
  if (score >= 0.15) return "Some shared terms";
  return "Mostly different terms";
}
