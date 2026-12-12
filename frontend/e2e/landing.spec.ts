import { expect, mockApi, signIn, test } from "./fixtures";

test.describe("landing page", () => {
  test("stays on the landing page with the animation running, and Sign in opens the login page", async ({ page }) => {
    await mockApi(page);
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "KnowledgeSphere AI" })).toBeVisible();

    // No automatic redirect: still here after the old splash would have moved on.
    await page.waitForTimeout(2500);
    await expect(page).toHaveURL(/\/$/);

    // The logo, pulse rings and aurora loop forever.
    const looping = await page.evaluate(() =>
      document.getAnimations().filter((animation) => animation.effect?.getTiming().iterations === Infinity).length,
    );
    expect(looping).toBeGreaterThanOrEqual(4);

    await expect(page.getByRole("link", { name: "Create an account" })).toHaveAttribute("href", "/register");
    await page.getByRole("link", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  });

  test("a signed-in visitor gets a button to the dashboard instead", async ({ page }) => {
    await signIn(page);
    await page.goto("/");
    await page.getByRole("link", { name: "Open dashboard" }).click();
    await expect(page).toHaveURL(/\/dashboard$/);
  });

  for (const viewport of [{ width: 360, height: 740 }, { width: 1280, height: 800 }]) {
    test(`fits a ${viewport.width}px screen`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await mockApi(page);
      await page.goto("/");
      await expect(page.getByRole("link", { name: "Sign in" })).toBeInViewport();
      await page.waitForTimeout(1600);
      await page.screenshot({ path: `test-results/responsive/landing-${viewport.width}.png` });
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow).toBeLessThanOrEqual(0);
    });
  }
});
