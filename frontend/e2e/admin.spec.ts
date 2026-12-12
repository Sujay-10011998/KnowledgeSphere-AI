import { expect, signIn, test } from "./fixtures";

function day(offset: number) {
  const date = new Date();
  date.setDate(date.getDate() - offset);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

test("admin usage dashboard shows totals, charts and breakdowns", async ({ page }) => {
  const byDay = Array.from({ length: 12 }, (_, index) => ({
    day: day(index * 2),
    calls: 20 + index * 3,
    input_tokens: 40_000 + index * 9_000,
    output_tokens: 8_000 + index * 2_500,
    cost_usd: 0.4 + index * 0.11,
  }));
  await signIn(page, {
    "GET /admin/usage": {
      days: 30,
      totals: { calls: 1234, input_tokens: 2_400_000, output_tokens: 410_000, cost_usd: 18.42, avg_latency_ms: 2300 },
      by_model: [
        { provider: "anthropic", model: "claude-opus-5-5", calls: 900, input_tokens: 2_000_000, output_tokens: 350_000, cost_usd: 16.1 },
        { provider: "openai_compatible", model: "openai/gpt-oss-120b", calls: 334, input_tokens: 400_000, output_tokens: 60_000, cost_usd: 2.32 },
      ],
      by_operation: [
        { operation: "question", calls: 1000, input_tokens: 2_000_000, output_tokens: 300_000, cost_usd: 15 },
        { operation: "summary", calls: 234, input_tokens: 400_000, output_tokens: 110_000, cost_usd: 3.42 },
      ],
      by_day: byDay,
      top_users: [{ id: 1, name: "Ada Lovelace", calls: 700, cost_usd: 11.2 }, { id: 2, name: "Alan Turing", calls: 534, cost_usd: 7.22 }],
    },
  });
  await page.goto("/admin?tab=usage");
  await expect(page.getByText("$18.42")).toBeVisible();
  await expect(page.getByRole("img", { name: /Stacked bar chart of input and output tokens/ })).toBeVisible();
  await expect(page.getByText("claude-opus-5-5")).toBeVisible();
  await expect(page.getByText("Answers to questions")).toBeVisible();
  await page.screenshot({ path: "test-results/admin-usage.png", fullPage: true });
});
