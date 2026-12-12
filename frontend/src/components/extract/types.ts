/** Types for structured extraction (backend app/api/v1/endpoints/extractions.py). */
export type FieldType = "text" | "number" | "date" | "money" | "list";

export type ExtractionField = { name: string; description: string; type: FieldType };

export type ExtractionPreset = { key: string; label: string; fields: ExtractionField[] };

export type ExtractedValue = {
  value: string | number | string[] | null;
  page: number | null;
  quote: string | null;
  chunk_index: number | null;
};

export type ExtractionRow = {
  document_id: number;
  filename: string;
  status: "completed" | "failed";
  error: string | null;
  values: Record<string, ExtractedValue>;
};

export type ExtractionSummary = {
  id: number;
  name: string;
  fields: ExtractionField[];
  document_ids: number[];
  status: "queued" | "running" | "completed" | "failed";
  error: string | null;
  created_at: string | null;
  documents_done: number;
};

export type Extraction = ExtractionSummary & { rows: ExtractionRow[] };

export const FIELD_TYPES: { key: FieldType; label: string }[] = [
  { key: "text", label: "Text" },
  { key: "number", label: "Number" },
  { key: "date", label: "Date" },
  { key: "money", label: "Money" },
  { key: "list", label: "List" },
];

export function displayValue(value: ExtractedValue["value"] | undefined): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.join("; ");
  if (typeof value === "number") return value.toLocaleString("en-US", { maximumFractionDigits: 4 });
  return value;
}
