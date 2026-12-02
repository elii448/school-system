import { http, HttpResponse } from "msw";

/**
 * Default MSW handlers. Later features add handlers per test with
 * `server.use(...)`; the exact `/api/v1/...` paths must match the contract.
 */
export const handlers = [
  http.get("*/api/v1/health", () =>
    HttpResponse.json({ status: "ok", version: "0.1.0", time: "2026-12-02T00:00:00+00:00" }),
  ),
];
