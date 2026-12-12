import { expect, signIn, test } from "./fixtures";

test("clicking the avatar again on the profile returns to the previous page", async ({ page }) => {
  await signIn(page);
  await page.goto("/documents?sort=name");
  const avatar = page.getByRole("link", { name: "View profile and account settings" });
  await avatar.click();
  await expect(page).toHaveURL(/\/profile$/);

  const back = page.getByRole("link", { name: "Back to the previous page" }).last();
  await expect(back).toHaveAttribute("href", "/documents?sort=name");
  await back.click();
  await expect(page).toHaveURL(/\/documents\?sort=name$/);

  // Remembered across a reload of the profile page.
  await page.getByRole("link", { name: "View profile and account settings" }).click();
  await expect(page).toHaveURL(/\/profile$/);
  await page.reload();
  await expect(page.getByRole("link", { name: "Back to the previous page" }).last()).toHaveAttribute("href", "/documents?sort=name");
});

test("opening the profile directly falls back to the dashboard", async ({ page }) => {
  await signIn(page);
  await page.goto("/profile");
  await expect(page.getByRole("link", { name: "Back to the previous page" }).last()).toHaveAttribute("href", "/dashboard");
});

test("Ctrl+B hides and shows the sidebar, and the choice is remembered", async ({ page }) => {
  await signIn(page);
  await page.goto("/dashboard");
  const sidebar = page.getByRole("complementary", { name: "Main navigation" });
  await expect(sidebar).toBeVisible();

  await page.keyboard.press("Control+b");
  await expect(sidebar).toBeHidden();
  const show = page.getByRole("button", { name: "Show navigation" });
  await expect(show).toBeVisible();

  await page.reload();
  await expect(page.getByRole("button", { name: "Show navigation" })).toBeVisible();
  await expect(sidebar).toBeHidden();

  await page.keyboard.press("Control+b");
  await expect(sidebar).toBeVisible();
  await page.keyboard.press("Control+b");
  await expect(sidebar).toBeHidden();
  await show.click();
  await expect(sidebar).toBeVisible();
  await expect(show).toBeHidden();
});
