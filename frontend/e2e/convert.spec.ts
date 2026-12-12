import { cors, expect, json, signIn, test, user } from "./fixtures";

const target = (key: string, label: string, exact = false, available = true) => ({
  key, label, available, exact, engine: available ? (exact ? "Microsoft Office" : "Built-in converter") : null,
});

const catalog = {
  office_engine: "Microsoft Office",
  max_size_mb: 50,
  retention_minutes: 120,
  accept: ".docx,.pdf,.ppt,.xlsx,.png",
  categories: [
    { key: "document", label: "Documents", formats: [
      { key: "docx", label: "Word (DOCX)", extensions: [".docx"], targets: [target("pdf", "PDF", true), target("txt", "Plain text (TXT)"), target("rtf", "Rich Text (RTF)", true)] },
      { key: "pdf", label: "PDF", extensions: [".pdf"], targets: [target("docx", "Word (DOCX)"), target("png", "PNG image")] },
    ] },
    { key: "spreadsheet", label: "Spreadsheets", formats: [
      { key: "xlsx", label: "Excel (XLSX)", extensions: [".xlsx"], targets: [target("csv", "CSV"), target("pdf", "PDF", true)] },
    ] },
    { key: "presentation", label: "Presentations", formats: [
      { key: "ppt", label: "PowerPoint 97-2003 (PPT)", extensions: [".ppt"], targets: [target("pptx", "PowerPoint (PPTX)", false, false)] },
    ] },
    { key: "image", label: "Images", formats: [
      { key: "png", label: "PNG image", extensions: [".png"], targets: [target("jpg", "JPG image", true)] },
    ] },
  ],
};

const result = (id: string, filename: string, extra: Record<string, unknown> = {}) => ({
  id, filename, media_type: "application/pdf", target: filename.split(".").pop(), size_bytes: 20_480,
  source_filename: "report.docx", engine: "Microsoft Office", note: null, expires_at: Date.now() / 1000 + 7200,
  can_add_to_documents: true, seconds: 3.2, ...extra,
});

test("convert a Word file to PDF, download it and add it to documents", async ({ page }) => {
  let contentType = "";
  await signIn(page, {
    "GET /convert/formats": catalog,
    "POST /convert": async (route) => {
      contentType = route.request().headers()["content-type"] ?? "";
      await json(result("a".repeat(32), "report.pdf"), 201)(route);
    },
    [`GET /convert/results/${"a".repeat(32)}/download`]: (route) => route.fulfill({
      status: 200,
      headers: { ...cors, "Content-Type": "application/pdf", "Content-Disposition": "attachment; filename=\"report.pdf\"; filename*=UTF-8''report.pdf" },
      body: "%PDF-1.7 test",
    }),
    [`POST /convert/results/${"a".repeat(32)}/documents`]: json({ id: 42, filename: "report.pdf", status: "queued" }, 201),
  });
  await page.goto("/convert");
  await expect(page.getByRole("heading", { name: "Convert files" })).toBeVisible();
  await expect(page.getByText("Office formats are converted exactly with Microsoft Office")).toBeVisible();

  await page.getByTestId("convert-input").setInputFiles({ name: "report.docx", mimeType: "application/octet-stream", buffer: Buffer.from("PK\u0003\u0004 docx") });
  const select = page.getByLabel("Convert report.docx to");
  await expect(select).toHaveValue("pdf");
  await select.selectOption("txt");
  await select.selectOption("pdf");
  await page.getByRole("button", { name: "Convert", exact: true }).click();

  await expect(page.getByText("Exact copy (Microsoft Office)")).toBeVisible();
  // The file must be uploaded as a multipart form (the API client defaults to JSON).
  expect(contentType).toMatch(/^multipart\/form-data; boundary=/);

  const downloadEvent = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download report.pdf" }).click();
  expect((await downloadEvent).suggestedFilename()).toBe("report.pdf");

  await page.getByRole("button", { name: "Add report.pdf to documents" }).click();
  await expect(page.getByRole("link", { name: "Open document" })).toHaveAttribute("href", "/documents/42");
});

test("simplified results explain themselves; duplicates, ZIPs and unsupported files are handled", async ({ page }) => {
  const id = "b".repeat(32);
  const zipId = "c".repeat(32);
  let addAnyway = false;
  let conversions = 0;
  await signIn(page, {
    "GET /convert/formats": catalog,
    // Chromium doesn't expose uploaded file bodies to interception: answer in turn.
    "POST /convert": async (route) => {
      if (conversions++ === 0) {
        await json(result(zipId, "figures-csv.zip", { engine: "Built-in converter", can_add_to_documents: false, note: "The workbook has several sheets, so you get a ZIP with one CSV file per sheet." }), 201)(route);
      } else {
        await json(result(id, "scan.docx", { engine: "Built-in converter", note: "Text, headings and pictures are kept; the exact page layout of the PDF is not." }), 201)(route);
      }
    },
    [`POST /convert/results/${id}/documents`]: async (route, url) => {
      if (url.searchParams.get("allow_duplicate")) {
        addAnyway = true;
        return json({ id: 77, filename: "scan.docx" }, 201)(route);
      }
      return json({ detail: "duplicate", code: "duplicate", existing_document_id: 9, existing_filename: "scan.docx" }, 409)(route);
    },
  });
  await page.goto("/convert");
  await page.getByTestId("convert-input").setInputFiles([
    { name: "scan.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.7") },
    { name: "figures.xlsx", mimeType: "application/octet-stream", buffer: Buffer.from("PK\u0003\u0004") },
    { name: "setup.exe", mimeType: "application/octet-stream", buffer: Buffer.from("MZ") },
    { name: "old.ppt", mimeType: "application/octet-stream", buffer: Buffer.from("ÐÏ") },
  ]);
  await expect(page.getByText("EXE files can't be converted.")).toBeVisible();
  // Conversions this server can't do are listed but not selectable.
  await expect(page.getByLabel("Convert old.ppt to").locator("option", { hasText: "needs LibreOffice" })).toBeDisabled();
  await expect(page.getByText("Converting PPT files needs LibreOffice or Microsoft Office on the server")).toBeVisible();

  await page.getByRole("button", { name: /Convert all \(2\)/ }).click();
  await expect(page.getByText("the exact page layout of the PDF is not")).toBeVisible();
  await expect(page.getByRole("region", { name: "Files to convert" }).getByText("Simplified", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("one CSV file per sheet")).toBeVisible();
  await expect(page.getByText("Can't add this type")).toBeVisible();

  await page.getByRole("button", { name: "Add scan.docx to documents" }).click();
  await expect(page.getByText("An identical file is already in your documents")).toBeVisible();
  await page.getByRole("button", { name: "Add anyway" }).click();
  await expect(page.getByRole("link", { name: "Open document" })).toHaveAttribute("href", "/documents/77");
  expect(addAnyway).toBe(true);
});

test("every role can convert files: the page is in the navigation for regular users", async ({ page }) => {
  await signIn(page, { "GET /auth/me": { ...user, role: "USER" }, "GET /convert/formats": catalog });
  await page.goto("/dashboard");
  await page.getByRole("complementary", { name: "Main navigation" }).getByRole("link", { name: "Convert" }).click();
  await expect(page).toHaveURL(/\/convert$/);
  await expect(page.getByRole("heading", { name: "Supported conversions" })).toBeVisible();
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 360, height: 740 } });
  test("results and their actions fit the screen", async ({ page }) => {
    await signIn(page, {
      "GET /convert/formats": catalog,
      "POST /convert": json(result("d".repeat(32), "a-very-long-report-name-for-the-quarterly-board-meeting.pdf"), 201),
    });
    await page.goto("/convert");
    await page.getByTestId("convert-input").setInputFiles({ name: "a-very-long-report-name-for-the-quarterly-board-meeting.docx", mimeType: "application/octet-stream", buffer: Buffer.from("PK") });
    await page.getByRole("button", { name: "Convert", exact: true }).click();
    for (const action of [page.getByRole("button", { name: /^Download / }), page.getByRole("button", { name: /^Add .* to documents$/ })]) {
      await action.scrollIntoViewIfNeeded();
      await expect(action).toBeInViewport({ ratio: 1 }); // fully visible: not cut off at the screen edge
    }
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    await page.screenshot({ path: "test-results/responsive/phone_convert_result.png", fullPage: true });
  });
});
