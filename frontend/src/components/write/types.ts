import type { RagSource } from "@/lib/rag";

/** Types for drafted documents (backend app/api/v1/endpoints/drafts.py). */
export type DraftLength = "short" | "medium" | "long";
export type DraftTone = "neutral" | "formal" | "friendly" | "concise" | "persuasive" | "technical";

export type Draft = {
  id: number;
  title: string;
  instructions: string;
  document_ids: number[];
  created_at: string | null;
  content: string;
  sources: RagSource[];
};

export type DraftSummary = Omit<Draft, "content" | "sources"> & { preview: string };

export const LENGTHS: { key: DraftLength; label: string; hint: string }[] = [
  { key: "short", label: "Short", hint: "About 250 words" },
  { key: "medium", label: "Medium", hint: "About 500 words" },
  { key: "long", label: "Long", hint: "About 900 words" },
];

export const TONES: DraftTone[] = ["neutral", "formal", "friendly", "concise", "persuasive", "technical"];

export const EXAMPLES = [
  "Draft a policy summary memo for all employees",
  "Write an executive briefing on the key risks and obligations",
  "Prepare an FAQ for new hires based on these documents",
];
