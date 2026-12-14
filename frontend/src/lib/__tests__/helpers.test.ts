import { describe, expect, it } from "vitest";
import { filenameFromDisposition } from "@/lib/api";
import { fileExtension, isAcceptedFile } from "@/lib/file-types";
import { formatCompact, formatCost, formatDateTime, formatRelativeTime, pageWindow } from "@/lib/format";
import { safeNextPath } from "@/lib/navigation";
import { passwordProblem } from "@/lib/password";
import { groupSearchResults, sortGroups, type SearchResult } from "@/lib/search";
import { getInitials } from "@/lib/utils";

describe("getInitials", () => {
  it("takes the first letter of every word", () => {
    expect(getInitials("Malay Kumar Bangal")).toBe("MKB");
    expect(getInitials("Sujay Mondal")).toBe("SM");
    expect(getInitials("Sumit")).toBe("S");
    expect(getInitials("  ada   lovelace ")).toBe("AL");
    expect(getInitials("malay@gmail.com")).toBe("M");
    expect(getInitials("(Ana) Ruiz")).toBe("AR");
    expect(getInitials("")).toBe("U");
    expect(getInitials(null)).toBe("U");
  });
});

describe("format", () => {
  it("windows page numbers with gaps", () => {
    expect(pageWindow(1, 1)).toEqual([1]);
    expect(pageWindow(5, 10)).toEqual([1, null, 4, 5, 6, null, 10]);
    expect(pageWindow(3, 10)).toEqual([1, 2, 3, 4, null, 10]);
    expect(pageWindow(2, 4)).toEqual([1, 2, 3, 4]);
  });

  it("formats cost with sub-cent precision", () => {
    expect(formatCost(0)).toBe("$0.00");
    expect(formatCost(0.00042)).toBe("$0.0004");
    expect(formatCost(12.5)).toBe("$12.50");
  });

  it("formats relative times", () => {
    const now = Date.parse("2026-12-07T12:00:00Z");
    expect(formatRelativeTime("2026-12-07T11:59:50Z", now)).toBe("just now");
    expect(formatRelativeTime("2026-12-07T11:55:00Z", now)).toBe("5 minutes ago");
    expect(formatRelativeTime("2026-12-06T12:00:00Z", now)).toBe("yesterday");
    expect(formatRelativeTime("not a date", now)).toBe("");
  });

  it("formats compact numbers", () => {
    expect(formatCompact(1234)).toBe("1.2K");
  });
});

describe("safeNextPath", () => {
  it("allows same-site paths only", () => {
    expect(safeNextPath("/invite/abc")).toBe("/invite/abc");
    expect(safeNextPath("https://evil.example")).toBeNull();
    expect(safeNextPath("//evil.example")).toBeNull();
    expect(safeNextPath("/\\evil.example")).toBeNull();
    expect(safeNextPath("/login?next=/x")).toBeNull();
    expect(safeNextPath(null)).toBeNull();
  });
});

describe("passwordProblem", () => {
  it("mirrors the backend rules", () => {
    expect(passwordProblem("short")).toMatch(/8 characters/);
    expect(passwordProblem("alllowercase1")).toMatch(/uppercase/);
    expect(passwordProblem("ALLUPPERCASE1")).toMatch(/lowercase/);
    expect(passwordProblem("NoDigitsHere")).toMatch(/number/);
    expect(passwordProblem("Secure123")).toBeNull();
  });
});

describe("file types", () => {
  it("accepts the backend's types, case-insensitively", () => {
    expect(fileExtension("Report.Final.PDF")).toBe(".pdf");
    expect(fileExtension(".env")).toBe("");
    expect(isAcceptedFile("deck.pptx")).toBe(true);
    expect(isAcceptedFile("scan.TIFF")).toBe(true);
    expect(isAcceptedFile("setup.exe")).toBe(false);
  });
});

describe("filenameFromDisposition", () => {
  it("reads plain and RFC 5987 filenames", () => {
    expect(filenameFromDisposition('attachment; filename="Policy (v2).pdf"', "x")).toBe("Policy (v2).pdf");
    expect(filenameFromDisposition("attachment; filename*=UTF-8''Caf%C3%A9.md", "x")).toBe("Café.md");
    expect(filenameFromDisposition(undefined, "fallback.md")).toBe("fallback.md");
  });
});

describe("search grouping", () => {
  const result = (document_id: number, filename: string, score: number): SearchResult => ({
    document_id, filename, score, excerpt: "", page_number: null, chunk_index: 0,
  });
  const results = [result(2, "beta.pdf", 0.9), result(1, "alpha.pdf", 0.8), result(1, "alpha.pdf", 0.7), result(3, "Gamma.pdf", 0.6)];

  it("groups passages by document in server rank order", () => {
    const groups = groupSearchResults(results);
    expect(groups.map((group) => group.documentId)).toEqual([2, 1, 3]);
    expect(groups[1].passages).toHaveLength(2);
  });

  it("sorts by matches or name", () => {
    const groups = groupSearchResults(results);
    expect(sortGroups(groups, "matches").map((group) => group.documentId)).toEqual([1, 2, 3]);
    expect(sortGroups(groups, "name").map((group) => group.filename)).toEqual(["alpha.pdf", "beta.pdf", "Gamma.pdf"]);
    expect(sortGroups(groups, "relevance").map((group) => group.documentId)).toEqual([2, 1, 3]);
  });
});

describe("formatDateTime", () => {
  it("shows the exact date and time in the viewer's time zone", () => {
    const value = "2026-12-07T22:17:22Z";
    const expected = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" }).format(new Date(value));
    expect(formatDateTime(value, "en-GB")).toBe(expected);
    expect(formatDateTime(value, "en-GB")).toMatch(/2026/);
  });

  it("is empty for a missing or invalid value", () => {
    expect(formatDateTime(null)).toBe("");
    expect(formatDateTime("not a date")).toBe("");
  });
});
