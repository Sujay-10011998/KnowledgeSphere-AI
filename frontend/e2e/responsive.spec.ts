import { expect, mockApi, signIn, test, user, type Mocks } from "./fixtures";

/**
 * Every page at phone, tablet and desktop widths: nothing may overflow the
 * viewport sideways (the classic "page scrolls left-right on a phone" bug).
 * Wide tables are allowed to scroll inside their own container.
 */
const VIEWPORTS = [
  { name: "phone", width: 360, height: 740 },
  { name: "tablet", width: 768, height: 1024 },
  { name: "laptop", width: 1280, height: 800 },
];

const now = new Date().toISOString();
const doc = (id: number, filename: string, status = "completed") => ({
  id, filename, status, content_type: "application/pdf", size_bytes: 482_113, created_at: now, updated_at: now,
  owner_id: 1, organization_id: 7, workspace_id: null, category: "hr", checksum: "x", page_count: 12, chunk_count: 40,
});
const documents = [
  doc(1, "Employee Handbook 2026 — Global Edition (final, approved by HR leadership).pdf"),
  doc(2, "Quarterly revenue analysis Q3.xlsx", "processing"),
  doc(3, "Security policy.docx", "failed"),
];
const members = {
  items: [
    { ...user, is_active: true, last_login_at: now, is_locked: false },
    { id: 2, email: "malay.kumar.bangal@verylongcompanydomain.example.com", full_name: "Malay Kumar Bangal", role: "MANAGER", is_active: true, created_at: now, last_login_at: null, is_locked: true },
  ],
  total: 2,
};

const PAGES: { path: string; mocks?: Mocks }[] = [
  { path: "/dashboard", mocks: { "GET /documents/": documents } },
  { path: "/documents", mocks: { "GET /documents/": documents } },
  { path: "/upload" },
  { path: "/convert" },
  { path: "/search", mocks: { "GET /search/facets": { documents: 3, file_types: [{ value: "pdf", count: 2 }], categories: [] } } },
  { path: "/chat", mocks: { "GET /chat/sessions": [{ id: 1, title: "What is the annual leave policy for contractors in Germany?", created_at: now, updated_at: now, message_count: 4, is_favorite: true }] } },
  { path: "/compare", mocks: { "GET /documents/": documents } },
  { path: "/knowledge-bases" },
  { path: "/workspaces" },
  { path: "/analytics" },
  { path: "/activity" },
  { path: "/users", mocks: { "GET /users/": members, "GET /users/roles": { can_change_roles: true, my_role: "ADMIN", items: [
    { role: "ADMIN", label: "Administrator", description: "Full control.", members: 1 },
    { role: "MANAGER", label: "Manager", description: "Invites users.", members: 1 },
    { role: "USER", label: "User", description: "Uses documents.", members: 0 },
  ] } } },
  { path: "/admin" },
  { path: "/settings" },
  { path: "/profile" },
];

for (const viewport of VIEWPORTS) {
  test.describe(`${viewport.name} ${viewport.width}px`, () => {
    test.use({ viewport: { width: viewport.width, height: viewport.height } });

    for (const pageInfo of PAGES) {
      test(`${pageInfo.path} fits the screen`, async ({ page }) => {
        await signIn(page, pageInfo.mocks ?? {});
        await page.goto(pageInfo.path);
        await page.waitForLoadState("networkidle");
        await page.waitForTimeout(400); // entrance animations
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        await page.screenshot({ path: `test-results/responsive/${viewport.name}${pageInfo.path.replaceAll("/", "_")}.png`, fullPage: true });
        expect(overflow, `page is ${overflow}px wider than the screen`).toBeLessThanOrEqual(0);
      });
    }

    for (const path of ["/login", "/register", "/forgot-password"]) {
      test(`${path} fits the screen`, async ({ page }) => {
        await mockApi(page);
        await page.goto(path);
        await page.waitForTimeout(400);
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        await page.screenshot({ path: `test-results/responsive/${viewport.name}${path.replaceAll("/", "_")}.png`, fullPage: true });
        expect(overflow, `page is ${overflow}px wider than the screen`).toBeLessThanOrEqual(0);
      });
    }
  });
}

test.describe("phone navigation", () => {
  test.use({ viewport: { width: 360, height: 740 } });
  test("the menu opens as a drawer and closes after navigating", async ({ page }) => {
    await signIn(page, { "GET /documents/": documents });
    await page.goto("/dashboard");
    const sidebar = page.getByRole("complementary", { name: "Main navigation" });
    await expect(sidebar).not.toBeInViewport();
    await page.getByRole("button", { name: "Show navigation" }).click();
    await expect(sidebar).toBeInViewport();
    await sidebar.getByRole("link", { name: "Documents" }).click();
    await expect(page).toHaveURL(/\/documents$/);
    await expect(sidebar).not.toBeInViewport();
    // Phones get cards with every action, not a table cut off at the screen edge.
    await expect(page.getByRole("link", { name: "Open", exact: true }).first()).toBeInViewport();
    await expect(page.getByRole("button", { name: /^Delete Employee Handbook/ })).toBeInViewport();
  });

  test("chat history is a drawer on phones", async ({ page }) => {
    await signIn(page, { "GET /chat/sessions": [{ id: 1, title: "Leave policy for contractors", created_at: now, updated_at: now, message_count: 4, is_favorite: false }] });
    await page.goto("/chat");
    const history = page.getByRole("complementary", { name: "Conversations" });
    await expect(history).toBeHidden();
    await page.getByRole("button", { name: "Conversations" }).click();
    await expect(history).toBeInViewport();
    await expect(history).toContainText("Leave policy for contractors");
    await history.getByRole("button", { name: "Close conversations" }).click();
    await expect(history).toBeHidden();
  });

  test("members restack into cards with their role and actions visible", async ({ page }) => {
    await signIn(page, { "GET /users/": members, "GET /users/roles": { can_change_roles: true, my_role: "ADMIN", items: [] } });
    await page.goto("/users");
    await expect(page.getByLabel("Role for malay.kumar.bangal@verylongcompanydomain.example.com")).toBeInViewport();
    await expect(page.getByRole("button", { name: "Remove malay.kumar.bangal@verylongcompanydomain.example.com" })).toBeInViewport();
  });
});
