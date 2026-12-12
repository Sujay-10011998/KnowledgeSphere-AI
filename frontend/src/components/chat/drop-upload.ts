"use client";

import { isAxiosError } from "axios";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, getApiError } from "@/lib/api";
import { toast } from "@/components/ui/toaster";
import type { AttachedDocument } from "@/components/chat/attach-documents";

const POLL_MS = 2000;
const MAX_WAIT_MS = 10 * 60_000;
export const MAX_DROPPED_FILES = 3;

type Status = { status: string; error?: string | null };

async function waitUntilProcessed(documentId: number, signal: AbortSignal): Promise<void> {
  const started = Date.now();
  while (!signal.aborted) {
    const { data } = await api.get<Status>(`/documents/${documentId}/status`);
    if (data.status === "completed") return;
    if (data.status === "failed") throw new Error(data.error || "Processing failed");
    if (Date.now() - started > MAX_WAIT_MS) throw new Error("Processing is taking too long; attach it later from your documents");
    await new Promise((resolve) => window.setTimeout(resolve, POLL_MS));
  }
}

/**
 * Files dropped on the chat are uploaded, processed, then attached to the question.
 * An identical file that is already uploaded is attached as it is.
 */
export function useDropUpload(onReady: (document: AttachedDocument) => void) {
  const [pending, setPending] = useState<{ name: string; stage: string }[]>([]);
  const [dragging, setDragging] = useState(false);
  const depth = useRef(0);
  const abort = useRef(new AbortController());
  // Stop polling when the chat closes (re-armed on mount, so dev strict mode is fine).
  useEffect(() => {
    abort.current = new AbortController();
    return () => abort.current.abort();
  }, []);

  const uploadOne = useCallback(async (file: File) => {
    const setStage = (stage: string) => setPending((current) => current.map((item) => (item.name === file.name ? { ...item, stage } : item)));
    setPending((current) => [...current, { name: file.name, stage: "Uploading" }]);
    try {
      let document: AttachedDocument;
      try {
        const form = new FormData();
        form.append("file", file);
        const { data } = await api.post<{ id: number; filename?: string }>("/documents/upload", form, {
          headers: { "Content-Type": "multipart/form-data" },
          timeout: 10 * 60_000,
        });
        document = { document_id: data.id, filename: data.filename ?? file.name };
        setStage("Reading the document");
        await waitUntilProcessed(data.id, abort.current.signal);
      } catch (error) {
        const body = isAxiosError(error) ? (error.response?.data as { code?: string; existing_document_id?: number; existing_filename?: string } | undefined) : undefined;
        if (body?.code !== "duplicate" || !body.existing_document_id) throw error;
        document = { document_id: body.existing_document_id, filename: body.existing_filename ?? file.name };
      }
      if (!abort.current.signal.aborted) onReady(document);
    } catch (error) {
      toast.error(`Couldn't attach ${file.name}`, { description: error instanceof Error && !isAxiosError(error) ? error.message : getApiError(error) });
    } finally {
      setPending((current) => current.filter((item) => item.name !== file.name));
    }
  }, [onReady]);

  const handlers = {
    onDragEnter: (event: React.DragEvent) => {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      depth.current += 1;
      setDragging(true);
    },
    onDragOver: (event: React.DragEvent) => {
      if (event.dataTransfer.types.includes("Files")) event.preventDefault();
    },
    onDragLeave: () => {
      depth.current = Math.max(0, depth.current - 1);
      if (depth.current === 0) setDragging(false);
    },
    onDrop: (event: React.DragEvent) => {
      if (!event.dataTransfer.files.length) return;
      event.preventDefault();
      depth.current = 0;
      setDragging(false);
      const files = Array.from(event.dataTransfer.files);
      if (files.length > MAX_DROPPED_FILES) toast.error(`Drop up to ${MAX_DROPPED_FILES} files at a time`);
      files.slice(0, MAX_DROPPED_FILES).forEach((file) => void uploadOne(file));
    },
  };

  return { dragging, pending, handlers, uploadFiles: (files: File[]) => files.slice(0, MAX_DROPPED_FILES).forEach((file) => void uploadOne(file)) };
}
