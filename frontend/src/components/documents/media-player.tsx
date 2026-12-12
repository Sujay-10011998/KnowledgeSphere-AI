"use client";

import { useQuery } from "@tanstack/react-query";
import { Clock, Film, Loader2, Music } from "lucide-react";
import { useEffect, useRef } from "react";
import { API_URL, api, getApiError } from "@/lib/api";
import { formatTimestamp, transcriptPageToSeconds } from "@/lib/file-types";

type MediaLink = { url: string; kind: "audio" | "video"; content_type: string; expires_at: number };

/**
 * Plays an audio/video document from a signed, short-lived URL (media elements
 * can't send the bearer token). A citation's page is a minute of the
 * transcript, so `seekPage` N jumps to (N - 1) minutes.
 */
export function MediaPlayer({ documentId, kind, seekPage, seekNonce }: { documentId: number; kind: "audio" | "video"; seekPage?: number | null; seekNonce?: number }) {
  const mediaRef = useRef<HTMLMediaElement | null>(null);
  const link = useQuery({
    queryKey: ["document", documentId, "media-url"],
    queryFn: async () => (await api.get<MediaLink>(`/documents/${documentId}/media-url`)).data,
    staleTime: 60 * 60_000, // links last six hours
  });

  useEffect(() => {
    const element = mediaRef.current;
    if (!element || !seekPage) return;
    const seconds = transcriptPageToSeconds(seekPage);
    const seek = () => { element.currentTime = seconds; };
    if (element.readyState >= 1) seek();
    else element.addEventListener("loadedmetadata", seek, { once: true });
    return () => element.removeEventListener("loadedmetadata", seek);
  }, [seekPage, seekNonce, link.data?.url]);

  const Icon = kind === "video" ? Film : Music;
  return (
    <section className="surface-card mb-5 p-4" aria-label={kind === "video" ? "Video player" : "Audio player"}>
      <div className="mb-3 flex items-center gap-2 text-sm font-medium">
        <Icon className="h-4 w-4 text-brand-500" />
        {kind === "video" ? "Video" : "Audio"}
        {seekPage ? (
          <span className="badge badge-info ml-auto py-0 text-[11px]"><Clock className="h-3 w-3" />Cited at {formatTimestamp(transcriptPageToSeconds(seekPage))}</span>
        ) : (
          <span className="ml-auto text-xs font-normal text-slate-500 dark:text-zinc-400">Transcript lines start with their time; citations jump here.</span>
        )}
      </div>
      {link.isLoading && <div className="flex h-14 items-center gap-2 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" />Loading player…</div>}
      {link.isError && <div className="alert-error text-sm">{getApiError(link.error)}</div>}
      {link.data && (kind === "video" ? (
        <video
          ref={(element) => { mediaRef.current = element; }}
          src={`${API_URL}${link.data.url}`}
          controls
          preload="metadata"
          playsInline
          className="max-h-[60vh] w-full rounded-xl bg-black"
        >
          Your browser can&apos;t play this video; download it instead.
        </video>
      ) : (
        <audio
          ref={(element) => { mediaRef.current = element; }}
          src={`${API_URL}${link.data.url}`}
          controls
          preload="metadata"
          className="w-full"
        >
          Your browser can&apos;t play this audio; download it instead.
        </audio>
      ))}
    </section>
  );
}
