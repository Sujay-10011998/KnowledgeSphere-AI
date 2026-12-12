import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatBytes(bytes: number): string {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}`;
}

/** Maps a document/processing status to one of the `.badge-*` styles. */
export function statusBadgeClass(status: string | null | undefined): string {
  const value = (status || "").toLowerCase();
  if (["processed", "completed", "indexed", "ready", "active", "success"].includes(value)) return "badge badge-success";
  if (["queued", "processing", "pending", "uploading", "extracting", "indexing"].includes(value)) return "badge badge-info";
  if (["failed", "error", "deleted"].includes(value)) return "badge badge-danger";
  if (["partial", "warning", "completed_keyword_only", "completed_without_text"].includes(value)) return "badge badge-warning";
  return "badge badge-neutral";
}

const statusLabels: Record<string, string> = {
  completed: "Ready",
  completed_keyword_only: "Keyword only",
  indexing: "Searchable · indexing",
  completed_without_text: "No text",
  queued: "Queued",
  processing: "Processing",
  failed: "Failed",
};

/** Human-friendly label for a document status. */
export function formatStatus(status: string | null | undefined): string {
  const value = (status || "").toLowerCase();
  return statusLabels[value] ?? value.replace(/_/g, " ");
}

/** Short label and accent colors for a file, based on its extension. */
export function fileTypeStyle(filename: string): { label: string; className: string } {
  const extension = filename.split(".").pop()?.toLowerCase() || "";
  const styles: Record<string, string> = {
    pdf: "from-rose-500/15 to-rose-500/5 text-rose-600 ring-rose-500/15 dark:text-rose-300",
    docx: "from-sky-500/15 to-sky-500/5 text-sky-600 ring-sky-500/15 dark:text-sky-300",
    doc: "from-sky-500/15 to-sky-500/5 text-sky-600 ring-sky-500/15 dark:text-sky-300",
    xlsx: "from-emerald-500/15 to-emerald-500/5 text-emerald-600 ring-emerald-500/15 dark:text-emerald-300",
    csv: "from-teal-500/15 to-teal-500/5 text-teal-600 ring-teal-500/15 dark:text-teal-300",
    txt: "from-slate-500/15 to-slate-500/5 text-slate-600 ring-slate-500/15 dark:text-slate-300",
    pptx: "from-amber-500/15 to-amber-500/5 text-amber-600 ring-amber-500/15 dark:text-amber-300",
    md: "from-slate-500/15 to-slate-500/5 text-slate-600 ring-slate-500/15 dark:text-slate-300",
    html: "from-orange-500/15 to-orange-500/5 text-orange-600 ring-orange-500/15 dark:text-orange-300",
    htm: "from-orange-500/15 to-orange-500/5 text-orange-600 ring-orange-500/15 dark:text-orange-300",
    json: "from-lime-500/15 to-lime-500/5 text-lime-700 ring-lime-500/15 dark:text-lime-300",
    xml: "from-lime-500/15 to-lime-500/5 text-lime-700 ring-lime-500/15 dark:text-lime-300",
    ...Object.fromEntries(["png", "jpg", "jpeg", "webp", "tif", "tiff", "bmp"].map((type) => [type, "from-fuchsia-500/15 to-fuchsia-500/5 text-fuchsia-600 ring-fuchsia-500/15 dark:text-fuchsia-300"])),
  };
  return {
    label: extension ? extension.slice(0, 4).toUpperCase() : "FILE",
    className: `bg-gradient-to-br ring-1 ring-inset ${styles[extension] || "from-brand-500/15 to-brand-500/5 text-brand-600 ring-brand-500/15 dark:text-brand-300"}`,
  };
}
/**
 * The first letter of every word of a name, upper-cased:
 * "Malay Kumar Bangal" -> "MKB", "Sujay Mondal" -> "SM", "Sumit" -> "S".
 * An email address counts as one word (its first letter). Empty -> "U".
 */
export function getInitials(name: string | null | undefined) {
  const source = (name ?? "").trim();
  const words = source.split(/\s+/);
  const letters = words
    .map((word) => Array.from(word.replace(/^[^\p{L}\p{N}]+/u, ""))[0] ?? "")
    .join("")
    .toLocaleUpperCase();
  return letters || "U";
}
