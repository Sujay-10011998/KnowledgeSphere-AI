import { expect, signIn, test, user } from "./fixtures";

test("the profile shows initials of every word and copies the email", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await signIn(page, { "GET /auth/me": { ...user, full_name: "Malay Kumar Bangal", email: "malay@example.com", role: "USER" } });
  await page.goto("/profile");

  const avatar = page.getByRole("img", { name: "Malay Kumar Bangal" }).last();
  await expect(avatar).toHaveText("MKB");
  // The banner must not cover the circle: the top of the avatar is the topmost element there.
  const box = (await avatar.boundingBox())!;
  const topElement = await page.evaluate(({ x, y }) => document.elementFromPoint(x, y)?.closest("[role=img]")?.getAttribute("aria-label"), { x: box.x + box.width / 2, y: box.y + 6 });
  expect(topElement).toBe("Malay Kumar Bangal");

  await page.getByRole("button", { name: "Copy email address" }).click();
  await expect(page.getByRole("button", { name: "Email address copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("malay@example.com");
  await page.screenshot({ path: "test-results/profile-light.png", clip: { x: 0, y: 0, width: 1280, height: 520 } });
  await page.evaluate(() => window.localStorage.setItem("ks_theme", "dark"));
  await page.reload();
  await expect(page.getByRole("img", { name: "Malay Kumar Bangal" }).last()).toHaveText("MKB");
  await page.screenshot({ path: "test-results/profile-dark.png", clip: { x: 0, y: 0, width: 1280, height: 520 } });
});
