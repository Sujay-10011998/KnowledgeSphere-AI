import { describe, expect, it } from "vitest";
import {
  formatTimestamp, isAcceptedFile, looksLikeWebUrl, maxUploadBytes, mediaKind, normalizeTags, parseTranscriptTimestamp,
  transcriptPageToSeconds,
} from "@/lib/file-types";

describe("file types", () => {
  it("accepts audio and video and knows which is which", () => {
    expect(isAcceptedFile("Standup.MP3")).toBe(true);
    expect(isAcceptedFile("demo.mkv")).toBe(true);
    expect(isAcceptedFile("setup.exe")).toBe(false);
    expect(mediaKind("call.m4a")).toBe("audio");
    expect(mediaKind("demo.mov")).toBe("video");
    expect(mediaKind("report.pdf")).toBeNull();
    expect(maxUploadBytes("a.mp4")).toBe(100 * 1024 * 1024);
  });

  it("maps transcript pages and timestamps to seconds", () => {
    expect(transcriptPageToSeconds(4)).toBe(180);
    expect(transcriptPageToSeconds(null)).toBe(0);
    expect(parseTranscriptTimestamp("[01:02:05] Hello")).toBe(3725);
    expect(parseTranscriptTimestamp("Hello [00:00:01]")).toBeNull();
    expect(formatTimestamp(3725)).toBe("01:02:05");
    expect(formatTimestamp(65)).toBe("01:05");
  });

  it("normalizes tags like the server", () => {
    expect(normalizeTags([" Leave ", "leave", "#HR", "", "two  words"])).toEqual(["leave", "hr", "two words"]);
  });

  it("recognizes web URLs", () => {
    expect(looksLikeWebUrl("https://example.com/a")).toBe(true);
    expect(looksLikeWebUrl("ftp://example.com")).toBe(false);
    expect(looksLikeWebUrl("not a url")).toBe(false);
  });
});
