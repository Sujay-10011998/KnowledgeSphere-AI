import { describe, expect, it } from "vitest";
import { chartData, describeOperation, formatCell, sortRows, tableToCsv, type TabularResult } from "@/lib/tabular";

const result: TabularResult = {
  answer: "x",
  table: { columns: ["Region", "Total"], rows: [["North", 1500.5], ["South", 300], [null, 20], ["East", null]] },
  chart: { type: "bar", x: "Region", y: "Total" },
  operation: {},
  sources: [{ document_id: 1, filename: "sales.csv", sheet: null, rows_scanned: 5 }],
};

describe("sortRows", () => {
  it("sorts numbers numerically and keeps blanks last in both directions", () => {
    expect(sortRows(result.table.rows, 1, "asc").map((row) => row[1])).toEqual([20, 300, 1500.5, null]);
    expect(sortRows(result.table.rows, 1, "desc").map((row) => row[1])).toEqual([1500.5, 300, 20, null]);
    expect(sortRows(result.table.rows, 0, "asc").map((row) => row[0])).toEqual(["East", "North", "South", null]);
  });

  it("does not mutate the input", () => {
    const rows = [[2], [1]];
    sortRows(rows, 0, "asc");
    expect(rows).toEqual([[2], [1]]);
  });
});

describe("tableToCsv", () => {
  it("quotes commas, quotes and line breaks", () => {
    expect(tableToCsv({ columns: ["a", "b"], rows: [['x, "y"', 1.5], [null, "line\nbreak"]] })).toBe(
      'a,b\r\n"x, ""y""",1.5\r\n,"line\nbreak"\r\n',
    );
  });
});

describe("formatCell", () => {
  it("formats numbers with separators", () => {
    expect(formatCell(1234567.891)).toBe("1,234,567.891");
    expect(formatCell(null)).toBe("");
    expect(formatCell("text")).toBe("text");
  });
});

describe("describeOperation", () => {
  it("uses the server's steps when present", () => {
    expect(describeOperation({ steps: ["Read 5 rows.", "Grouped by Region."] })).toEqual(["Read 5 rows.", "Grouped by Region."]);
  });

  it("describes a spec in words otherwise", () => {
    expect(describeOperation({
      filters: [{ column: "Date", part: "year", op: "=", value: 2024 }, { column: "Amount", op: "between", value: [1, 5] }],
      group_by: [{ column: "Region" }],
      aggregations: [{ fn: "sum", column: "Amount" }, { fn: "count", column: null }],
      sort: [{ by: "Total", dir: "desc" }],
      limit: 3,
    })).toEqual([
      "Kept rows where year of Date = 2024 and Amount is between 1 and 5.",
      "Grouped by Region.",
      "Calculated total of Amount, number of rows.",
      "Sorted by Total (highest first).",
      "Kept the first 3.",
    ]);
  });
});

describe("chartData", () => {
  it("keeps rows with a numeric y and names blanks", () => {
    expect(chartData(result)).toEqual([
      { name: "North", value: 1500.5 },
      { name: "South", value: 300 },
      { name: "(blank)", value: 20 },
    ]);
  });
});
