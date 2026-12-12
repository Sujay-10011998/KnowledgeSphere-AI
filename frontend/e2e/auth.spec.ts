import { expect, json, mockApi, test } from "./fixtures";

test("a locked account explains how to unlock it", async ({ page }) => {
  await mockApi(page, {
    "POST /auth/login": json({ detail: "Too many failed sign-in attempts. This account is locked for 14 more minutes." }, 423),
  });
  await page.goto("/login");
  await page.getByLabel("Email").fill("ada@example.com");
  await page.getByLabel("Password", { exact: true }).fill("Wrong1234");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("alert").filter({ hasText: "locked for 14 more minutes" })).toBeVisible();
  await expect(page.getByRole("link", { name: "reset your password" })).toBeVisible();
});

test("forgot password sends the request and confirms", async ({ page }) => {
  let sent: unknown;
  await mockApi(page, {
    "POST /auth/forgot-password": async (route) => {
      sent = route.request().postDataJSON();
      await json({ detail: "If an account exists for this email, a reset link is on its way. It expires in 30 minutes." })(route);
    },
  });
  await page.goto("/forgot-password");
  await page.getByLabel("Email").fill("ada@example.com");
  await page.getByRole("button", { name: "Send reset link" }).click();
  await expect(page.getByRole("heading", { name: "Check your inbox" })).toBeVisible();
  expect(sent).toEqual({ email: "ada@example.com" });
});

test("reset password verifies the token, then sets the new password", async ({ page }) => {
  let body: { token?: string; new_password?: string } = {};
  await mockApi(page, {
    "POST /auth/reset-password/verify": { valid: true, email: "a***@example.com" },
    "POST /auth/reset-password": async (route) => {
      body = route.request().postDataJSON();
      await json({ detail: "Your password has been reset. You can sign in with the new password." })(route);
    },
  });
  await page.goto("/reset-password?token=abcdefghijklmnopqrstuvwxyz123456");
  await expect(page.getByText("a***@example.com")).toBeVisible();
  // The token is removed from the address bar once read.
  await expect(page).toHaveURL(/\/reset-password$/);
  await page.getByLabel("New password").fill("weak");
  await page.getByLabel("Confirm password").fill("weak");
  await page.getByRole("button", { name: "Update password" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "at least 8 characters" })).toBeVisible();
  await page.getByLabel("New password").fill("Better123");
  await page.getByLabel("Confirm password").fill("Better123");
  await page.getByRole("button", { name: "Update password" }).click();
  await expect(page.getByRole("heading", { name: "Password updated" })).toBeVisible();
  expect(body).toEqual({ token: "abcdefghijklmnopqrstuvwxyz123456", new_password: "Better123" });
});

test("an expired reset link offers a new one", async ({ page }) => {
  await mockApi(page, {
    "POST /auth/reset-password/verify": json({ detail: "This reset link is invalid or has expired. Request a new one." }, 400),
  });
  await page.goto("/reset-password?token=expiredexpiredexpiredexpired");
  await expect(page.getByRole("heading", { name: "Link can't be used" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Request a new link" })).toHaveAttribute("href", "/forgot-password");
});

test("an invitation for a new person leads to registration with the email filled in", async ({ page }) => {
  await mockApi(page, {
    "GET /organizations/invitations/tok_123456789012345678901": {
      organization: "Acme", email: "new.person@example.com", role: "MANAGER", invited_by: "Ada Lovelace",
      expires_at: "2027-01-01T00:00:00Z", has_account: false,
    },
  });
  await page.goto("/invite/tok_123456789012345678901");
  await expect(page.getByText("Ada Lovelace invited")).toBeVisible();
  await page.getByRole("link", { name: "Create your account" }).click();
  await expect(page).toHaveURL(/\/register\?invite=tok_123456789012345678901/);
  await expect(page.getByLabel("Work email")).toHaveValue("new.person@example.com");
  await expect(page.getByText("You're joining by invitation")).toBeVisible();
});
