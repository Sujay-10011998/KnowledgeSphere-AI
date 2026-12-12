import { cors, expect, json, signIn, test } from "./fixtures";

const sse = (...events: [string, unknown][]) =>
  events.map(([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join("");

const doc = (id: number, filename: string) => ({
  id, filename, content_type: "application/pdf", status: "completed", size_bytes: 1000 + id, created_at: "2026-12-01T10:00:00Z",
});
const documents = [doc(1, "contract-v1.pdf"), doc(2, "contract-v2.pdf"), doc(3, "leave.docx")];

const loc = (text: string) => ({ text, location: "page 1" });
const versionAnalysis = {
  mode: "versions",
  detected_mode: "versions",
  scores: { text_match: 0.67, meaning: 0.91, vocabulary: 0.75 },
  diff: {
    rows: [
      { kind: "skip", count: 4 },
      { kind: "same", left: loc("3. Termination"), right: loc("3. Termination") },
      { kind: "changed", left: loc("Either party may terminate with 30 days notice."), right: loc("Either party may terminate with 60 days notice."),
        segments: [["=", "Either party may terminate with "], ["-", "30"], ["+", "60"], ["=", " days notice."]] },
      { kind: "added", right: loc("This agreement is governed by the laws of England.") },
      { kind: "removed", left: loc("Old clause about fax machines.") },
    ],
    stats: { added: 1, removed: 1, changed: 1, unchanged: 5 },
    text_match: 0.67,
    truncated: false,
  },
  sections: {
    items: [
      { status: "same", left: { title: "4. Confidentiality", index: 3, words: 9, location: null }, right: { title: "2. Confidentiality", index: 1, words: 9, location: null }, text_match: 1, moved: true, renamed: false },
      { status: "only_right", left: null, right: { title: "5. Governing law", index: 4, words: 9, location: null }, text_match: 0, moved: false, renamed: false },
    ],
    method: ["headings", "headings"],
    stats: { same: 1, changed: 0, only_left: 0, only_right: 1, moved: 1 },
  },
  facts: [
    { kind: "duration", kind_label: "Duration", label: "party may terminate", status: "changed",
      values: [{ value: "30 days", context: "Either party may terminate with 30 days notice.", location: "page 1" }, { value: "60 days", context: "…", location: "page 1" }] },
    { kind: "percent", kind_label: "Percentage", label: "Late payments incur", status: "same",
      values: [{ value: "2%", context: "", location: null }, { value: "2%", context: "", location: null }] },
  ],
  duration_ms: 12,
};
const documentsOf = (...names: [number | null, string][]) =>
  names.map(([id, filename]) => ({ key: id ? `document:${id}` : "upload", document_id: id, filename }));
const base = {
  title: "contract-v1.pdf vs contract-v2.pdf",
  documents: documentsOf([1, "contract-v1.pdf"], [2, "contract-v2.pdf"]),
  mode: "versions",
  focus: null,
  upload_filename: null,
  analysis: versionAnalysis,
};
const source = { index: 1, document_id: 2, filename: "contract-v2.pdf", page_number: 1, chunk_index: 0, excerpt: "Either party may terminate with 60 days notice.", relevance: "high", cited: true };
const saved = {
  ...base, id: 7, is_shared: false, is_owner: true, created_at: "2026-12-09T10:00:00+00:00",
  answer: "The notice period doubled to 60 days [1].", citations: [], sources: [source], confidence: "high", evidence_limitations: [], retrieval: { intent: "comparison" },
};
const stream = (body: string) => (route: import("@playwright/test").Route) =>
  route.fulfill({ status: 200, contentType: "text/event-stream", headers: cors, body });

test("picking the same document twice shows a popup for 3 seconds", async ({ page }) => {
  await signIn(page, { "GET /documents/": documents });
  await page.goto("/compare");
  const first = page.getByRole("combobox", { name: "First document" });
  const second = page.getByRole("combobox", { name: "Second document" });
  await first.selectOption("1");
  await second.selectOption("2");
  await second.selectOption("1");

  const popup = page.getByTestId("same-files-popup");
  await expect(popup).toBeVisible();
  await expect(popup).toContainText("Both files are the same");
  await expect(popup).toContainText("Choose different files to compare.");
  await expect(second).toHaveValue("2"); // the duplicate choice is refused
  const shownAt = Date.now();
  await expect(popup).toBeHidden({ timeout: 5000 });
  const visibleFor = Date.now() - shownAt;
  expect(visibleFor).toBeGreaterThan(2000);
  expect(visibleFor).toBeLessThan(4500);
});

test("two files with identical content: the server's answer shows the same popup", async ({ page }) => {
  await signIn(page, {
    "GET /documents/": documents,
    "POST /comparison/stream": json({ detail: "Both files are the same. Choose different files to compare.", code: "same_documents", filenames: ["contract-v1.pdf", "leave.docx"] }, 422),
  });
  await page.goto("/compare?left=1&right=3");
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByTestId("same-files-popup")).toBeVisible();
  await expect(page.locator(".alert-error")).toHaveCount(0);
});

test("versions: exact changes first, AI summary streams, values, sections, export and share", async ({ page }) => {
  let requestBody: Record<string, unknown> = {};
  let shared: unknown;
  await signIn(page, {
    "GET /documents/": documents,
    "POST /comparison/stream": async (route) => {
      requestBody = route.request().postDataJSON();
      await stream(sse(
        ["analysis", base],
        ["meta", { sources: [source], retrieval: { intent: "comparison" } }],
        ["token", { text: "The notice period " }],
        ["token", { text: "doubled to 60 days [1]." }],
        ["done", saved],
      ))(route);
    },
    "GET /comparison/saved": [{ id: 7, title: saved.title, is_shared: false, is_owner: true, created_at: saved.created_at, mode: "versions", focus: null, document_count: 2, upload_filename: null }],
    "PATCH /comparison/saved/7": async (route) => {
      shared = route.request().postDataJSON();
      await json({ ...saved, is_shared: true })(route);
    },
    "GET /comparison/saved/7/export": (route) => route.fulfill({
      status: 200,
      headers: { ...cors, "Content-Type": "application/pdf", "Content-Disposition": "attachment; filename=\"contract-v1.pdf-vs-contract-v2.pdf.pdf\"" },
      body: "%PDF-1.7 test",
    }),
  });
  await page.goto("/compare?ids=1,2");
  await expect(page.getByRole("combobox", { name: "First document" })).toHaveValue("1");
  await page.getByPlaceholder(/Optional focus/).fill("notice");
  await page.getByRole("button", { name: "Compare", exact: true }).click();

  const result = page.getByTestId("comparison-result");
  await expect(result.getByText("Versions of one document")).toBeVisible();
  await expect(result.getByRole("meter", { name: "Text match" })).toHaveAttribute("aria-valuenow", "67");
  await expect(result.getByRole("tab", { name: /Exact changes/ })).toHaveAttribute("aria-selected", "true");
  await expect(result.locator("del", { hasText: "30" })).toBeVisible();
  await expect(result.locator("ins", { hasText: "60" })).toBeVisible();
  await expect(result.getByText("4 unchanged paragraphs")).toBeVisible();
  await result.getByRole("button", { name: /^Added/ }).click();
  await expect(result.locator("li[data-kind]")).toHaveCount(1);
  expect(requestBody).toEqual({ document_ids: [1, 2], focus: "notice", mode: "auto" });

  await result.getByRole("tab", { name: /AI summary/ }).click();
  await expect(result.getByText("The notice period doubled to 60 days")).toBeVisible();
  await result.getByRole("tab", { name: /Key values/ }).click();
  await expect(result.getByRole("cell", { name: "party may terminate Duration" })).toBeVisible();
  await expect(result.getByRole("cell", { name: /60 days/ })).toBeVisible();
  await expect(result.getByText("Late payments incur")).toHaveCount(0); // only differences by default
  await result.getByRole("tab", { name: /Sections/ }).click();
  await expect(result.getByText("Moved", { exact: true })).toBeVisible();
  await expect(result.getByText("Only in second")).toBeVisible();
  await expect(page).toHaveURL(/\?saved=7$/);

  const download = page.waitForEvent("download");
  await result.getByRole("button", { name: "Export as PDF" }).click();
  expect((await download).suggestedFilename()).toBe("contract-v1.pdf-vs-contract-v2.pdf.pdf");
  await result.getByRole("button", { name: "Share" }).click();
  await expect(result.getByRole("button", { name: "Copy link" })).toBeVisible();
  expect(shared).toEqual({ is_shared: true });
  await expect(page.getByRole("heading", { name: "Recent comparisons" })).toBeVisible();
});

test("compare an indexed document with a file from the computer without uploading it", async ({ page }) => {
  let contentType = "";
  await signIn(page, {
    "GET /documents/": documents,
    "POST /comparison/file/stream": async (route) => {
      contentType = route.request().headers()["content-type"] ?? "";
      const body = { ...base, title: "contract-v1.pdf vs draft.txt", upload_filename: "draft.txt", documents: documentsOf([1, "contract-v1.pdf"], [null, "draft.txt"]),
        analysis: { ...versionAnalysis, scores: { ...versionAnalysis.scores, meaning: null } } };
      await stream(sse(["analysis", body], ["meta", { sources: [] }], ["done", { ...saved, ...body, id: 8 }]))(route);
    },
  });
  await page.goto("/compare");
  await page.getByRole("combobox", { name: "First document" }).selectOption("1");
  await page.getByRole("button", { name: "Compare with a file from my computer" }).click();
  await page.getByTestId("compare-file-input").setInputFiles({ name: "draft.txt", mimeType: "text/plain", buffer: Buffer.from("A new draft") });
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  const result = page.getByTestId("comparison-result");
  await expect(result.getByText("(not uploaded)")).toBeVisible();
  await expect(result.getByText("Not available for unindexed files")).toBeVisible();
  expect(contentType).toMatch(/^multipart\/form-data; boundary=/);
});

test("three documents: pairwise similarity and one values table", async ({ page }) => {
  let ids: unknown;
  const three = {
    title: "contract-v1.pdf vs contract-v2.pdf vs leave.docx",
    documents: documentsOf([1, "contract-v1.pdf"], [2, "contract-v2.pdf"], [3, "leave.docx"]),
    mode: "topics", focus: null, upload_filename: null,
    analysis: {
      mode: "topics", detected_mode: "topics", duration_ms: 5,
      pairs: [
        { a: 0, b: 1, scores: { text_match: 0.67, meaning: 0.9, vocabulary: 0.7 }, stats: { added: 1, removed: 1, changed: 1, unchanged: 5 } },
        { a: 0, b: 2, scores: { text_match: 0.0, meaning: 0.2, vocabulary: 0.05 }, stats: { added: 3, removed: 8, changed: 0, unchanged: 0 } },
        { a: 1, b: 2, scores: { text_match: 0.0, meaning: 0.21, vocabulary: 0.05 }, stats: { added: 3, removed: 9, changed: 0, unchanged: 0 } },
      ],
      facts: [{ kind: "date", kind_label: "Date", label: "expires", status: "partial", values: [null, null, { value: "March 2026", context: "", location: null }] }],
    },
  };
  await signIn(page, {
    "GET /documents/": documents,
    "POST /comparison/stream": async (route) => {
      ids = route.request().postDataJSON().document_ids;
      await stream(sse(["analysis", three], ["meta", { sources: [] }], ["done", { ...three, id: 9, answer: "| Topic | A | B | C |", sources: [] }]))(route);
    },
  });
  await page.goto("/compare?ids=1,2");
  await page.getByRole("button", { name: "Add document" }).click();
  await page.getByRole("combobox", { name: "Third document" }).selectOption("3");
  await page.getByRole("button", { name: "Compare 3" }).click();
  expect(ids).toEqual([1, 2, 3]);
  const result = page.getByTestId("comparison-result");
  await result.getByRole("tab", { name: /Similarity/ }).click();
  await expect(result.getByRole("row")).toHaveCount(4);
  await result.getByRole("tab", { name: /Key values/ }).click();
  await expect(result.getByRole("cell", { name: "March 2026" })).toBeVisible();
});

test("a shared link opens the saved comparison read-only for a colleague", async ({ page }) => {
  await signIn(page, {
    "GET /documents/": documents,
    "GET /comparison/saved/7": { ...saved, is_shared: true, is_owner: false },
  });
  await page.goto("/compare?saved=7");
  const result = page.getByTestId("comparison-result");
  await expect(result.getByText("Shared with you")).toBeVisible();
  await expect(result.getByRole("button", { name: "Share" })).toHaveCount(0);
  await expect(result.getByRole("button", { name: "Copy link" })).toBeVisible();
  await expect(result.locator("ins", { hasText: "60" })).toBeVisible();
});
