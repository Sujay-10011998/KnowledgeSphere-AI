import { describe, expect, it } from "vitest";
import { curlExample, formatDuration, formatPercent, parseList, runSeries, statusBadge, type EvalRun } from "./helpers";

function run(id: number, status: EvalRun["status"], metrics: Partial<EvalRun["metrics"]>): EvalRun {
  return {
    id,
    status,
    with_answers: false,
    metrics: { hit_rate: null, mrr: null, precision: null, decline_accuracy: null, answer_term_accuracy: null, citation_rate: null, avg_latency_ms: null, cases: null, errors: null, ...metrics },
    progress: null,
    error: null,
    started_at: `2026-12-0${id}T10:00:00Z`,
    finished_at: null,
  };
}

describe("platform helpers", () => {
  it("formats percentages", () => {
    expect(formatPercent(0.834)).toBe("83%");
    expect(formatPercent(0.5, 1)).toBe("50.0%");
    expect(formatPercent(null)).toBe("—");
  });

  it("parses comma and newline lists without duplicates", () => {
    expect(parseList(" a.pdf, b.docx\nA.pdf ,, ")).toEqual(["a.pdf", "b.docx"]);
  });

  it("builds chart rows from completed runs and drops empty series", () => {
    const { rows, keys } = runSeries([
      run(1, "completed", { hit_rate: 0.5, mrr: 0.25 }),
      run(2, "failed", { hit_rate: 1 }),
      run(3, "completed", { hit_rate: 0.75, mrr: 0.5, decline_accuracy: 1 }),
    ]);
    expect(rows.map((row) => row.id)).toEqual([1, 3]);
    expect(rows[0].hit_rate).toBe(50);
    expect(keys).toEqual(["hit_rate", "mrr", "decline_accuracy"]);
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
