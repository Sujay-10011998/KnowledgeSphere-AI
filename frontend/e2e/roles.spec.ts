import { expect, json, signIn, test, user } from "./fixtures";

const members = (role: string) => ({
  items: [
    { ...user, is_active: true, last_login_at: null, is_locked: false },
    { id: 2, email: "bob@example.com", full_name: "Bob Stone", role, is_active: true, created_at: "2026-01-02T00:00:00Z", last_login_at: null, is_locked: false },
  ],
  total: 2,
});

const catalog = (canChange: boolean, counts: [number, number, number]) => ({
  can_change_roles: canChange,
  my_role: canChange ? "ADMIN" : "MANAGER",
  items: [
    { role: "ADMIN", label: "Administrator", description: "Full control.", members: counts[0] },
    { role: "MANAGER", label: "Manager", description: "Invites users.", members: counts[1] },
    { role: "USER", label: "User", description: "Uses documents.", members: counts[2] },
  ],
});

test("an administrator changes roles by row and by email, and the list follows", async ({ page }) => {
  let bobRole = "USER";
  const calls: { path: string; body: unknown }[] = [];
  await signIn(page);
  // Stateful handlers, registered after signIn so they take precedence.
  await page.route(/\/api\/v1\/users\/(\?.*)?$/, (route) => json(members(bobRole))(route));
  await page.route(/\/api\/v1\/users\/roles$/, (route) =>
    json(catalog(true, bobRole === "USER" ? [1, 0, 1] : bobRole === "MANAGER" ? [1, 1, 0] : [2, 0, 0]))(route));
  await page.route(/\/api\/v1\/users\/(2|by-email)\/role$/, async (route) => {
    const body = route.request().postDataJSON() as { role: string; email?: string };
    calls.push({ path: new URL(route.request().url()).pathname, body });
    const previous = bobRole;
    bobRole = body.role;
    await json({ id: 2, email: "bob@example.com", full_name: "Bob Stone", previous_role: previous, role: bobRole, is_active: true, changed: previous !== bobRole })(route);
  });

  await page.goto("/users");
  const select = page.getByLabel("Role for bob@example.com");
  await expect(select).toHaveValue("USER");
  await select.selectOption("MANAGER");
  await expect(page.getByText("Bob Stone is now manager")).toBeVisible();
  await expect(select).toHaveValue("MANAGER");
  await expect(page.getByLabel("1 with role Manager")).toBeVisible();

  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByLabel("Member email").fill("bob@example.com");
  await page.getByLabel("New role").selectOption("ADMIN");
  await page.getByRole("button", { name: "Apply role" }).click();
  await expect(page.getByText("Bob Stone is now admin")).toBeVisible();
  await expect(select).toHaveValue("ADMIN");
  await expect(page.getByLabel("2 with role Administrator")).toBeVisible();

  expect(calls).toEqual([
    { path: "/api/v1/users/2/role", body: { role: "MANAGER" } },
    { path: "/api/v1/users/by-email/role", body: { email: "bob@example.com", role: "ADMIN" } },
  ]);
});

test("managers see roles but cannot change them", async ({ page }) => {
  await signIn(page, { "GET /auth/me": { ...user, role: "MANAGER" } });
  await page.route(/\/api\/v1\/users\/(\?.*)?$/, (route) => json(members("USER"))(route));
  await page.route(/\/api\/v1\/users\/roles$/, (route) => json(catalog(false, [1, 1, 1]))(route));
  await page.goto("/users");
  await expect(page.getByText("Only administrators can change roles.")).toBeVisible();
  await expect(page.getByLabel("Role for bob@example.com")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Apply role" })).toHaveCount(0);
});
