/** File types the backend can ingest (mirrors app/document_processing/ingestion/file_registry.py). */
export const AUDIO_EXTENSIONS = [".mp3", ".mpga", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac"];
export const VIDEO_EXTENSIONS = [".mp4", ".m4v", ".webm", ".mov", ".mkv", ".mpeg"];
export const MEDIA_EXTENSIONS = [...AUDIO_EXTENSIONS, ...VIDEO_EXTENSIONS];

export const ACCEPTED_EXTENSIONS = [
  ".pdf", ".docx", ".doc", ".pptx", ".xlsx", ".csv", ".txt", ".md", ".html", ".htm", ".json", ".xml",
  ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp",
  ...MEDIA_EXTENSIONS,
];

export const TYPE_GROUPS = [
  { label: "Documents", items: "PDF, Word (.docx, .doc), PowerPoint (.pptx)" },
  { label: "Data", items: "Excel, CSV, JSON, XML" },
  { label: "Text & web", items: "TXT, Markdown, HTML" },
  { label: "Images (OCR)", items: "PNG, JPG, WEBP, TIFF, BMP" },
  { label: "Audio & video (transcribed)", items: "MP3, WAV, M4A, OGG, FLAC, MP4, WEBM, MOV, MKV" },
];

/** Default size limits (MB): backend MAX_UPLOAD_SIZE_MB and MAX_MEDIA_SIZE_MB. */
export const MAX_DOCUMENT_MB = 100;
export const MAX_MEDIA_MB = 100;
/** Larger media is only transcribed when the server has ffmpeg (the Whisper API takes 25 MB per file). */
export const TRANSCRIPTION_DIRECT_MB = 25;

/** Lower-case extension with its dot (".pdf"), or "" when there is none. */
export function fileExtension(filename: string): string {
  const index = filename.lastIndexOf(".");
  return index > 0 && index < filename.length - 1 ? filename.slice(index).toLowerCase() : "";
}

export function isAcceptedFile(filename: string): boolean {
  return ACCEPTED_EXTENSIONS.includes(fileExtension(filename));
}

export function mediaKind(filename: string): "audio" | "video" | null {
  const extension = fileExtension(filename);
  if (AUDIO_EXTENSIONS.includes(extension)) return "audio";
  if (VIDEO_EXTENSIONS.includes(extension)) return "video";
  return null;
}

export function maxUploadBytes(filename: string): number {
  return (mediaKind(filename) ? MAX_MEDIA_MB : MAX_DOCUMENT_MB) * 1024 * 1024;
}

/** "01:02:05" (or "02:05" under an hour) for a number of seconds. */
export function formatTimestamp(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  const pad = (value: number) => String(value).padStart(2, "0");
  return hours ? `${pad(hours)}:${pad(minutes)}:${pad(rest)}` : `${pad(minutes)}:${pad(rest)}`;
}

/** Transcripts have one "page" per minute: page N starts at (N - 1) minutes. */
export function transcriptPageToSeconds(page: number | null | undefined): number {
  return page && page > 0 ? (page - 1) * 60 : 0;
}

/** Seconds of a "[hh:mm:ss]" timestamp at the start of a transcript line, or null. */
export function parseTranscriptTimestamp(line: string): number | null {
  const match = /^\s*\[(\d{2}):(\d{2}):(\d{2})\]/.exec(line);
  if (!match) return null;
  return Number(match[1]) * 3600 + Number(match[2]) * 60 + Number(match[3]);
}

/** Lower-case, trimmed, de-duplicated tags (at most 20 of 40 characters), as the server stores them. */
export function normalizeTags(values: string[]): string[] {
  const result: string[] = [];
  for (const value of values) {
    const tag = value.replace(/\s+/g, " ").trim().toLowerCase().replace(/^#+/, "").slice(0, 40);
    if (tag && !result.includes(tag)) result.push(tag);
    if (result.length >= 20) break;
  }
  return result;
}

/** True for http(s) URLs worth sending to the server (it does the real checks). */
export function looksLikeWebUrl(value: string): boolean {
  try {
    const url = new URL(value.trim());
    return (url.protocol === "http:" || url.protocol === "https:") && Boolean(url.hostname);
  } catch {
    return false;
  }
}
