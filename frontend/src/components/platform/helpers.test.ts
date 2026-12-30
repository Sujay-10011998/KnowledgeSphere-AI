import { describe, expect, it } from "vitest";
import { curlExample, formatDuration, formatPercent, statusBadge } from "./helpers";

describe("platform helpers", () => {
  it("formats percentages", () => {
    expect(formatPercent(0.834)).toBe("83%");
    expect(formatPercent(0.5, 1)).toBe("50.0%");
    expect(formatPercent(null)).toBe("—");
  });

  it("quotes the curl example safely", () => {
    const text = curlExample("http://api.test/", "ks_abc'd");
    expect(text).toContain("'http://api.test/api/v1/chat/'");
    expect(text).toContain(`'Authorization: Bearer ks_abc'\\''d'`);
  });

  it("maps statuses and durations", () => {
    expect(statusBadge("failed")).toBe("badge-danger");
    expect(statusBadge("completed_keyword_only")).toBe("badge-success");
    expect(statusBadge("indexing")).toBe("badge-info");
    expect(statusBadge("queued")).toBe("badge-warning");
    expect(formatDuration(1500)).toBe("1.5 s");
  });
});
