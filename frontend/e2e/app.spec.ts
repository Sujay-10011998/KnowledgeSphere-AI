import { cors, expect, json, signIn, test } from "./fixtures";

const sse = (...events: [string, unknown][]) =>
  events.map(([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`).join("");

const source = {
  index: 1, document_id: 42, filename: "Leave Policy.pdf", page_number: 2, chunk_index: 3,
  excerpt: "Annual leave is 24 days per year.", relevance: "high", cited: true,
};

test("chat streams an answer, then accepts feedback", async ({ page }) => {
  let feedback: unknown;
  await signIn(page, {
    "POST /chat/stream": (route) => route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      headers: cors,
      body: sse(
        ["meta", { session_id: 9, user_message_id: 100, sources: [source], retrieval: { intent: "question" } }],
        ["token", { text: "Annual leave is " }],
        ["token", { text: "24 days [1]." }],
        ["done", {
          session_id: 9, user_message_id: 100, assistant_message_id: 101, answer: "Annual leave is 24 days [1].",
          citations: [], sources: [source], confidence: "high", evidence_limitations: [], retrieval: { intent: "question" },
        }],
      ),
    }),
    "PUT /chat/sessions/9/messages/101/feedback": async (route) => {
      feedback = route.request().postDataJSON();
      await json({ id: 101, feedback: "up" })(route);
    },
  });
  await page.goto("/chat");
  await page.getByLabel("Your question").fill("How many leave days do I get?");
  await page.getByRole("button", { name: "Send message" }).click();

  await expect(page.locator("article.chat-markdown")).toContainText("Annual leave is 24 days");
  await expect(page.getByText("High confidence")).toBeVisible();
  // The source card links to the viewer at the cited page and passage.
  await expect(page.getByRole("link", { name: "Open Leave Policy.pdf at this passage" })).toHaveAttribute("href", "/documents/42?page=2&chunk=3");

  await page.getByRole("button", { name: "Helpful answer" }).click();
  await expect.poll(() => feedback).toEqual({ rating: "up", comment: null });
  await expect(page.getByRole("button", { name: "Helpful answer" })).toHaveAttribute("aria-pressed", "true");

  // The question has a copy button that puts it on the clipboard.
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.getByRole("button", { name: "Copy question" }).click();
  await expect(page.getByRole("button", { name: "Question copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("How many leave days do I get?");
  await expect(page.getByRole("button", { name: "Copy question" })).toBeVisible();
});

test("answers offer follow-ups, mark the cited sentence, and deep research is sent on request", async ({ page }) => {
  const asked: Record<string, unknown>[] = [];
  const highlighted = { ...source, excerpt: "Leave rules. Annual leave is 24 days per year. Carry-over is limited.", highlight: "Annual leave is 24 days per year." };
  const done = (followUps: string[]) => ({
    session_id: 9, user_message_id: 100, assistant_message_id: 101, answer: "Annual leave is 24 days [1].",
    citations: [], sources: [highlighted], confidence: "high", evidence_limitations: [],
    retrieval: { intent: "question", mode: "deep_research", sub_queries: ["leave days", "carry-over"] }, follow_ups: followUps,
  });
  await signIn(page, {
    "POST /chat/stream": (route) => {
      asked.push(route.request().postDataJSON());
      return route.fulfill({
        status: 200, contentType: "text/event-stream", headers: cors,
        body: sse(["meta", { session_id: 9, user_message_id: 100, sources: [highlighted] }], ["done", done(["Can unused leave be carried over?"])]),
      });
    },
  });
  await page.goto("/chat");
  await page.getByRole("button", { name: "Deep research" }).click();
  await page.getByRole("textbox", { name: "Your question" }).fill("How many leave days do I get?");
  await page.getByRole("button", { name: "Send message" }).click();

  await expect(page.locator("article.chat-markdown")).toContainText("Annual leave is 24 days");
  expect(asked[0].deep_research).toBe(true);
  await expect(page.getByText("Deep research", { exact: true }).first()).toBeVisible();
  // The source link carries the cited sentence to the viewer.
  await expect(page.getByRole("link", { name: "Open Leave Policy.pdf at this passage" })).toHaveAttribute("href", /hl=Annual\+leave\+is\+24\+days/);
  await page.getByRole("button", { name: "Show passages" }).click();
  await expect(page.locator("mark", { hasText: "Annual leave is 24 days per year." })).toBeVisible();

  // A suggested follow-up is asked with one click.
  await page.getByRole("button", { name: "Can unused leave be carried over?" }).click();
  await expect.poll(() => asked.length).toBe(2);
  expect(asked[1].question).toBe("Can unused leave be carried over?");
});

test("a stored answer warns when its source changed since", async ({ page }) => {
  await signIn(page, {
    "GET /chat/sessions/9/messages": [
      { id: 100, role: "user", content: "How many leave days?", is_favorite: false, citations: null, stale_sources: [] },
      {
        id: 101, role: "assistant", content: "Annual leave is 24 days [1].", is_favorite: false,
        citations: { sources: [source], confidence: "high", retrieval: { intent: "question" }, follow_ups: [] },
        stale_sources: [{ document_id: 42, filename: "Leave Policy.pdf", reason: "updated" }],
      },
    ],
  });
  await page.goto("/chat?session=9");
  await expect(page.getByRole("note")).toContainText("Source updated since this answer");
  await expect(page.getByRole("note")).toContainText("Leave Policy.pdf");
});

test("the notification bell shows unread items", async ({ page }) => {
  await signIn(page, {
    "GET /notifications/unread-count": { unread_count: 2 },
    "GET /notifications/": {
      items: [
        { id: 1, type: "document_processed", title: "Leave Policy.pdf is ready", body: "12 passages indexed.", link: "/documents/42", data: {}, is_read: false, created_at: new Date().toISOString() },
        { id: 2, type: "security", title: "Your password was changed", body: null, link: null, data: {}, is_read: false, created_at: new Date().toISOString() },
      ],
      total: 2,
      unread_count: 2,
    },
  });
  await page.goto("/dashboard");
  const bell = page.getByRole("button", { name: "Notifications, 2 unread" });
  await expect(bell).toBeVisible();
  await bell.click();
  await expect(page.getByRole("dialog", { name: "Notifications" })).toContainText("Leave Policy.pdf is ready");
  await expect(page.getByRole("dialog", { name: "Notifications" })).toContainText("Your password was changed");
});

test("a banner appears while the backend is unreachable", async ({ page }) => {
  await signIn(page, {}, { healthy: false });
  await page.goto("/dashboard");
  await expect(page.getByText("Can't reach the KnowledgeSphere server")).toBeVisible();
});

test("a duplicate upload can be opened or uploaded anyway", async ({ page }) => {
  let attempts = 0;
  await signIn(page, {
    "POST /documents/upload": async (route, url) => {
      attempts += 1;
      if (url.searchParams.get("allow_duplicate") === "true") return json({ id: 77, status: "queued" }, 201)(route);
      return json({ detail: "An identical file was already uploaded", code: "duplicate", existing_document_id: 42, existing_filename: "Leave Policy.pdf" }, 409)(route);
    },
    "GET /documents/77/status": { id: 77, status: "completed", error: null },
    "POST /documents/upload/check": { matches: {} },
  });
  await page.goto("/upload");
  await page.locator('input[type="file"][multiple]').setInputFiles({ name: "leave.txt", mimeType: "text/plain", buffer: Buffer.from("Annual leave is 24 days.") });
  await expect(page.getByText("An identical file is already in your library")).toBeVisible();
  await expect(page.getByRole("link", { name: "Open existing" })).toHaveAttribute("href", "/documents/42");
  await page.getByRole("button", { name: "Upload anyway" }).click();
  await expect(page.getByText("Ready", { exact: true })).toBeVisible();
  expect(attempts).toBe(2);
});

test("search filters are sent to the API and results link to the viewer", async ({ page }) => {
  let body: Record<string, unknown> = {};
  await signIn(page, {
    "GET /search/facets": { documents: 3, file_types: [{ value: "pdf", count: 2 }, { value: "docx", count: 1 }], categories: [{ value: "hr", count: 2 }] },
    "POST /search/": async (route) => {
      body = route.request().postDataJSON();
      await json({
        query: body.query, retrieval: "hybrid", warning: null, filters_applied: true,
        results: [{ document_id: 42, filename: "Leave Policy.pdf", score: 0.9, relevance: "high", matched_terms: ["leave"], excerpt: "Annual leave is 24 days per year.", page_number: 2, chunk_index: 3 }],
        stats: { documents_searched: 2, passages_searched: 10, candidates: 10, vector_store: "chroma", reranked: true, duration_ms: 120 },
      })(route);
    },
  });
  await page.goto("/search");
  await page.getByRole("button", { name: "Filters" }).click();
  await page.getByRole("button", { name: ".pdf 2" }).click();
  await page.getByLabel("Search query").fill("leave days");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByRole("link", { name: "View in document" })).toHaveAttribute("href", "/documents/42?page=2&chunk=3");
  expect(body).toMatchObject({ query: "leave days", file_types: ["pdf"] });
});

test("filters alone list the matching documents, and a selected filter stays visible to untick", async ({ page }) => {
  let body: Record<string, unknown> = {};
  let overviewCalls = 0;
  await signIn(page, {
    "GET /knowledge-bases/": [{ id: 5, name: "Test" }],
    // The "Test" knowledge base holds only images; everything else also has a PDF.
    "GET /search/facets": (route, url) => json(url.searchParams.get("knowledge_base_id") === "5"
      ? { documents: 1, file_types: [{ value: "png", count: 1 }], categories: [] }
      : { documents: 2, file_types: [{ value: "pdf", count: 1 }, { value: "png", count: 1 }], categories: [] })(route),
    "POST /search/overview": (route) => { overviewCalls += 1; return json({})(route); },
    "POST /search/": async (route) => {
      body = route.request().postDataJSON();
      await json({
        query: "", retrieval: "browse", warning: null, filters_applied: true,
        results: [{ document_id: 7, filename: "diagram.png", score: 0, relevance: null, matched_terms: [], excerpt: "Image description: an architecture diagram.", page_number: 1, chunk_index: 0 }],
        stats: { documents_searched: 1, passages_searched: 1, candidates: 1, vector_store: null, reranked: false, duration_ms: 3 },
      })(route);
    },
  });
  await page.goto("/search");
  const searchButton = page.getByRole("button", { name: "Search", exact: true });
  await expect(searchButton).toBeDisabled(); // nothing typed, nothing filtered
  await page.getByRole("button", { name: "Filters" }).click();
  await page.getByRole("button", { name: ".png 1" }).click();
  await expect(searchButton).toBeEnabled();
  await page.getByRole("button", { name: "Show matching documents" }).click();
  await expect(page.getByText("1 document matches your filters")).toBeVisible();
  await expect(page.getByRole("link", { name: "diagram.png" })).toBeVisible();
  await expect(page.getByRole("region", { name: "AI overview" })).toHaveCount(0);
  expect(body).toMatchObject({ query: "", file_types: ["png"] });
  expect(overviewCalls).toBe(0);
  // A filter chosen earlier that the current facets no longer offer can still be unticked.
  await page.getByRole("button", { name: "Filters" }).click();
  await page.getByRole("button", { name: ".pdf 1" }).click();
  await page.getByLabel("Knowledge base").selectOption("5");
  const stalePdf = page.getByRole("button", { name: ".pdf 0" });
  await expect(stalePdf).toHaveAttribute("aria-pressed", "true");
  await stalePdf.click();
  await expect(stalePdf).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Remove filter .pdf" })).toHaveCount(0);
});

test("search shows a cited AI overview above the results, handles rate limits and can be turned off", async ({ page }) => {
  let overviewCalls = 0;
  let rateLimited = false;
  await signIn(page, {
    "POST /search/": (route) => json({
      query: "leave days", retrieval: "hybrid", warning: null, filters_applied: false,
      results: [{ document_id: 42, filename: "Leave Policy.pdf", score: 0.9, relevance: "high", matched_terms: ["leave"], excerpt: "Annual leave is 24 days per year.", page_number: 2, chunk_index: 3 }],
      stats: { documents_searched: 2, passages_searched: 10, candidates: 10, vector_store: "chroma", reranked: true, duration_ms: 120 },
    })(route),
    "POST /search/overview": (route) => {
      overviewCalls += 1;
      return json(rateLimited
        ? { available: false, overview: null, sources: [], confidence: "none", rate_limited: true, cached: false,
            reason: "The AI usage limit was reached (too many requests or tokens per minute). Try again in about 7 seconds." }
        : { available: true, overview: "Employees get 24 days of annual leave per year [1].", confidence: "high", reason: null, rate_limited: false, cached: false,
            sources: [{ index: 1, document_id: 42, filename: "Leave Policy.pdf", page_number: 2, chunk_index: 3, excerpt: "Annual leave is 24 days per year.", relevance: "high", cited: true }] })(route);
    },
  });
  await page.goto("/search");
  const overview = page.getByRole("region", { name: "AI overview" });
  await page.getByLabel("Search query").fill("leave days");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(overview.getByText("Employees get 24 days of annual leave per year")).toBeVisible();
  await expect(overview.locator("text=Leave Policy.pdf >> visible=true").first()).toBeVisible();
  await expect(page.getByRole("link", { name: "View in document" })).toBeVisible(); // results are still shown

  rateLimited = true;
  await page.getByLabel("Search query").fill("annual leave");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(overview.getByText(/usage limit was reached/)).toBeVisible();
  rateLimited = false;
  await overview.getByRole("button", { name: "Try again" }).click();
  await expect(overview.getByText("Employees get 24 days of annual leave per year")).toBeVisible();

  await overview.getByRole("switch", { name: "AI overview" }).click();
  await expect(overview.getByRole("switch", { name: "AI overview" })).toHaveAttribute("aria-checked", "false");
  const callsBefore = overviewCalls;
  await page.reload();
  await page.getByLabel("Search query").fill("holiday rules");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByRole("link", { name: "View in document" })).toBeVisible();
  await expect(page.getByRole("region", { name: "AI overview" }).getByRole("switch")).toHaveAttribute("aria-checked", "false");
  expect(overviewCalls).toBe(callsBefore); // turned off, remembered across reloads: no AI call
});

test("asking which documents are uploaded lists them with links that open in place", async ({ page }) => {
  const answer = "You can search **2** documents, newest first:\n\n| # | Document | Type |\n|---|---|---|\n| 1 | [Leave Policy.pdf](/documents/42) | PDF |\n| 2 | [Docker.md](/documents/43) | MD |";
  await signIn(page, {
    "POST /chat/stream": (route) => route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      headers: cors,
      body: sse(
        ["meta", { session_id: 11, user_message_id: 200, sources: [], retrieval: { intent: "inventory", mode: "document_list", documents_searched: 2 } }],
        ["done", { session_id: 11, user_message_id: 200, assistant_message_id: 201, answer, citations: [], sources: [], confidence: "high",
          evidence_limitations: [], retrieval: { intent: "inventory", mode: "document_list", documents_searched: 2, passages_used: 0 } }],
      ),
    }),
  });
  await page.goto("/chat");
  await page.getByPlaceholder("Ask about your knowledge…").fill("what are the docs uploaded?");
  await page.keyboard.press("Enter");
  const link = page.getByRole("link", { name: "Leave Policy.pdf" });
  await expect(link).toHaveAttribute("href", "/documents/42");
  await expect(link).not.toHaveAttribute("target", "_blank");
  await expect(page.getByText("Your document library")).toBeVisible();
  await expect(page.getByText("2 documents listed")).toBeVisible();
  await expect(page.getByText("Insufficient evidence")).toHaveCount(0);
});

test("documents can be attached to a question: 1 to 3, picker opens above the box", async ({ page }) => {
  const doc = (id: number, filename: string, status = "completed") => ({
    id, filename, status, size_bytes: 20_480, content_type: "application/pdf", category: "uncategorized",
    workspace_id: null, created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
  });
  let asked: Record<string, unknown> | undefined;
  await signIn(page, {
    "GET /documents/": [
      doc(1, "Leave Policy.pdf"), doc(2, "Docker Commands.pdf"), doc(3, "8131880.png"),
      doc(4, "Security Handbook.docx"), doc(5, "Still Uploading.pdf", "processing"),
    ],
    "GET /knowledge-bases/": [{ id: 3, name: "HR" }],
    "POST /chat/stream": (route) => {
      asked = route.request().postDataJSON();
      return route.fulfill({
        status: 200, contentType: "text/event-stream", headers: cors,
        body: sse(
          ["meta", { session_id: 12, user_message_id: 200, sources: [source], retrieval: { intent: "question" } }],
          ["token", { text: "Annual leave is 24 days [1]." }],
          ["done", {
            session_id: 12, user_message_id: 200, assistant_message_id: 201, answer: "Annual leave is 24 days [1].",
            citations: [], sources: [source], confidence: "high", evidence_limitations: [],
            retrieval: { intent: "question", mode: "attached_full", attached_documents: 3, documents_searched: 3, passages_used: 4 },
          }],
        ),
      });
    },
  });
  await page.goto("/chat");
  await page.getByRole("button", { name: "Attach documents" }).click();
  const picker = page.getByRole("dialog", { name: "Attach documents" });
  await expect(picker).toBeVisible();
  // The question box is at the bottom of the screen, so the list opens upward.
  await expect(picker).toHaveAttribute("data-placement", "top");
  await expect(picker.getByLabel("Still Uploading.pdf")).toBeDisabled();

  await picker.getByText("Leave Policy.pdf").click();
  await picker.getByText("Docker Commands.pdf").click();
  await picker.getByText("8131880.png").click();
  await expect(picker.getByText("3/3 selected")).toBeVisible();
  // With 3 chosen, the remaining boxes are disabled; chosen ones can still be unticked.
  await expect(picker.getByLabel("Security Handbook.docx")).toBeDisabled();
  await expect(picker.getByLabel("Leave Policy.pdf")).toBeEnabled();
  await picker.getByLabel("Filter documents").fill("docker");
  await expect(picker.getByText("Leave Policy.pdf")).toHaveCount(0);
  await picker.getByRole("button", { name: "Done" }).click();
  await expect(picker).toBeHidden();

  const chips = page.getByRole("list", { name: "Attached documents" });
  await expect(chips.getByRole("listitem")).toHaveCount(3);
  await expect(page.getByLabel("Knowledge base")).toBeDisabled();

  await page.getByLabel("Your question").fill("What do these say about leave?");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator("article.chat-markdown")).toContainText("Annual leave is 24 days");
  expect(asked?.document_ids).toEqual([1, 2, 3]);
  expect(asked?.knowledge_base_id).toBeUndefined();
  // The question shows what it was asked about; the answer says how it was read.
  await expect(page.getByRole("list", { name: "Documents asked about" }).getByRole("link")).toHaveCount(3);
  await expect(page.getByText("Read the attached documents in full")).toBeVisible();

  // Attachments stay for follow-ups until removed.
  await chips.getByRole("button", { name: "Remove 8131880.png" }).click();
  await expect(chips.getByRole("listitem")).toHaveCount(2);
});

test("admins see accounts outside the organization and invite them", async ({ page }) => {
  const now = new Date().toISOString();
  let invited = "";
  await signIn(page, {
    "GET /users/": { items: [{ id: 1, email: "ada@example.com", full_name: "Ada Lovelace", role: "ADMIN", is_active: true, created_at: now, last_login_at: now, is_locked: false }], total: 1 },
    "GET /users/roles": { can_change_roles: true, my_role: "ADMIN", items: [] },
    "GET /users/unassigned": { items: [{ id: 2, email: "solo@example.com", full_name: "Solo Signup", is_active: true, created_at: now, last_login_at: null, invited: false }], total: 1 },
    "POST /organizations/current/invitations": async (route) => {
      invited = JSON.parse(route.request().postData() ?? "{}").email;
      await json({ id: 5, email: invited, role: "USER", status: "pending", invited_by: "Ada", expires_at: now, accepted_at: null, created_at: now, email_sent: true })(route);
    },
  });
  await page.goto("/users");
  const section = page.getByRole("region", { name: /Accounts not in an organization/ });
  await expect(section).toContainText("solo@example.com");
  await section.getByRole("button", { name: "Invite solo@example.com" }).click();
  await expect.poll(() => invited).toBe("solo@example.com");
});
