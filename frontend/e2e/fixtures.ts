import { test as base, type Page, type Route } from "@playwright/test";

export type Handler = (route: Route, url: URL) => Promise<void> | void;
export type Mocks = Record<string, Handler | Record<string, unknown> | unknown[] | null>;

export const user = {
  id: 1,
  email: "ada@example.com",
  full_name: "Ada Lovelace",
  role: "ADMIN",
  organization_id: 7,
  created_at: "2026-01-01T00:00:00Z",
  avatar_url: null,
  has_password: true,
};

/** The API lives on another origin than the app, so mocked responses need CORS headers. */
export const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, content-type, accept",
  "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
  "Access-Control-Expose-Headers": "X-Total-Count, Content-Disposition, Retry-After",
};

export const json = (body: unknown, status = 200) => (route: Route) =>
  route.fulfill({ status, contentType: "application/json", headers: cors, body: JSON.stringify(body) });

/**
 * Mock every API call. `mocks` keys are "METHOD /path" (path after /api/v1,
 * no query string); values are a response body or a handler. Unmatched GETs
 * return [] and other methods {} so pages render without a backend.
 */
export async function mockApi(page: Page, mocks: Mocks = {}, { healthy = true } = {}) {
  await page.route(/\/health$/, (route) => (healthy ? json({ status: "healthy" })(route) : route.abort("connectionrefused")));
  await page.route(/\/api\/v1\//, async (route) => {
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^.*\/api\/v1/, "");
    const key = `${route.request().method()} ${path}`;
    const mock = mocks[key];
    if (typeof mock === "function") return (mock as Handler)(route, url);
    if (mock !== undefined) return json(mock)(route);
    return json(route.request().method() === "GET" ? [] : {})(route);
  });
}

/** Start signed in: tokens in sessionStorage, /auth/me answered. */
export async function signIn(page: Page, mocks: Mocks = {}, options?: { healthy?: boolean }) {
  await page.addInitScript(() => {
    window.sessionStorage.setItem("ks_access_token", "e2e-access-token");
    window.sessionStorage.setItem("ks_refresh_token", "e2e-refresh-token-0000000000");
  });
  await mockApi(page, {
    "GET /auth/me": user,
    "GET /notifications/unread-count": { unread_count: 0 },
    "GET /organizations/current": null,
    ...mocks,
  }, options);
}

export const test = base;
export { expect } from "@playwright/test";
