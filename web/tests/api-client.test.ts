import { HttpResponse, http } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiFetch, isApiError } from "@/lib/api-client";

import { server } from "./msw/server";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("apiFetch", () => {
  it("returns the parsed JSON body on success", async () => {
    server.use(http.get("*/api/v1/health", () => HttpResponse.json({ status: "ok" })));

    const body = await apiFetch<{ status: string }>("/health");

    expect(body.status).toBe("ok");
  });

  it("returns undefined for 204 No Content", async () => {
    server.use(http.delete("*/api/v1/students/1", () => new HttpResponse(null, { status: 204 })));

    await expect(apiFetch("/students/1", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it("throws ApiError with status, code, detail and field errors from problem+json", async () => {
    server.use(
      http.post("*/api/v1/enrollments", () =>
        HttpResponse.json(
          {
            type: "https://school-system.local/errors/already_enrolled",
            title: "Conflict",
            status: 409,
            detail: "This student is already enrolled for this school year",
            code: "already_enrolled",
            errors: [{ loc: ["body", "student_id"], message: "already enrolled" }],
          },
          { status: 409, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    const error = await apiFetch("/enrollments", { method: "POST", body: "{}" }).catch((caught) => caught);

    expect(isApiError(error)).toBe(true);
    if (!isApiError(error)) return;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(409);
    expect(error.code).toBe("already_enrolled");
    expect(error.detail).toContain("already enrolled");
    expect(error.fieldErrors.student_id).toBe("already enrolled");
  });

  it("exposes retry_after_seconds from a 423 problem", async () => {
    server.use(
      http.post("*/api/v1/auth/login", () =>
        HttpResponse.json(
          { title: "Locked", status: 423, detail: "Account locked", code: "locked", retry_after_seconds: 900 },
          { status: 423, headers: { "Content-Type": "application/problem+json" } },
        ),
      ),
    );

    const error = await apiFetch("/auth/login", { method: "POST", body: "{}" }).catch((caught) => caught);

    if (!isApiError(error)) throw new Error("expected an ApiError");
    expect(error.retryAfterSeconds).toBe(900);
  });

  it("passes caller headers through and adds the CSRF header without overwriting", async () => {
    server.use(
      http.post("*/api/v1/ledger/entries", ({ request }) => {
        expect(request.headers.get("Idempotency-Key")).toBe("key-1");
        expect(request.headers.get("X-Requested-With")).toBe("XMLHttpRequest");
        expect(request.headers.get("Content-Type")).toContain("application/json");
        return HttpResponse.json({ id: 1 });
      }),
    );

    await apiFetch("/ledger/entries", {
      method: "POST",
      body: JSON.stringify({ amount_minor: 100 }),
      headers: { "Idempotency-Key": "key-1" },
    });
  });

  it("joins the base URL, sends credentials and never double-slashes", async () => {
    const fetchMock = vi.fn<(input: string | URL | Request, init?: RequestInit) => Promise<Response>>(
      async () =>
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await apiFetch("/students?q=ana");

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/v1/students?q=ana");
    expect(init?.credentials).toBe("include");
  });

  it("turns a non-problem error body into a still-usable ApiError", async () => {
    server.use(
      http.get("*/api/v1/students", () =>
        new HttpResponse("upstream exploded", { status: 502, headers: { "Content-Type": "text/plain" } }),
      ),
    );

    const error = await apiFetch("/students").catch((caught) => caught);

    if (!isApiError(error)) throw new Error("expected an ApiError");
    expect(error.status).toBe(502);
    expect(error.code).toBe("http_502");
    expect(error.detail).toBe("upstream exploded");
  });
});
