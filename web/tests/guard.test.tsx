import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api-client";
import { queryKeys } from "@/lib/query-keys";
import { SESSION_COOKIE_NAME, shouldRedirectToLogin, useSession } from "@/lib/session";
import { middleware } from "@/middleware";

import { server } from "./msw/server";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: router.replace, push: router.push }),
}));

function request(path: string, cookie?: string): NextRequest {
  const headers = new Headers();
  if (cookie !== undefined) {
    headers.set("cookie", `${SESSION_COOKIE_NAME}=${cookie}`);
  }
  return new NextRequest(`http://localhost:3000${path}`, { headers });
}

function locationOf(response: Response | undefined | null): URL {
  expect(response).toBeTruthy();
  const location = (response as Response).headers.get("location");
  expect(location).toBeTruthy();
  return new URL(location as string);
}

const ME = {
  id: 7,
  email: "ana@school.test",
  full_name: "Ana Reyes",
  role: "registrar",
  must_change_password: false,
  last_login_at: "2026-12-01T08:00:00+00:00",
};

describe("middleware", () => {
  it("redirects an unauthenticated request to /login with the exact path in next", () => {
    const response = middleware(request("/students"));

    const location = locationOf(response);
    expect(location.pathname).toBe("/login");
    expect(location.searchParams.get("next")).toBe("/students");
  });

  // Adversarial: next is the requested path, not a mapped or whitelisted one.
  it("redirects an arbitrary protected path with no route table", () => {
    const response = middleware(request("/reports/2026/summary"));

    expect(locationOf(response).searchParams.get("next")).toBe("/reports/2026/summary");
  });

  it("sends a signed-in request for /login to /dashboard", () => {
    const response = middleware(request("/login", "token"));

    const location = locationOf(response);
    expect(location.pathname).toBe("/dashboard");
    expect(location.search).toBe("");
  });

  it("lets /login through without a cookie", () => {
    expect(middleware(request("/login"))).toBeUndefined();
  });

  it("treats /api/* as public", () => {
    expect(middleware(request("/api/v1/auth/me"))).toBeUndefined();
  });

  it("treats /_next/* and real static assets as public", () => {
    expect(middleware(request("/_next/static/chunks/main.js"))).toBeUndefined();
    expect(middleware(request("/favicon.ico"))).toBeUndefined();
    expect(middleware(request("/logo.svg"))).toBeUndefined();
  });

  // Adversarial: "the last segment has a dot" is not the asset test — a
  // protected page whose name merely contains a dot must still be guarded.
  it("guards dotted paths that are not assets", () => {
    expect(locationOf(middleware(request("/dashboard.html"))).pathname).toBe("/login");
    expect(locationOf(middleware(request("/admin/users.json"))).pathname).toBe("/login");
  });

  // Adversarial: a path that merely starts with "api" is not the API.
  it("does not treat a path that merely starts with 'api' as public", () => {
    expect(locationOf(middleware(request("/apidocs"))).pathname).toBe("/login");
  });

  it("sends / to /dashboard with a cookie and lets it through without one", () => {
    expect(locationOf(middleware(request("/", "token"))).pathname).toBe("/dashboard");
    expect(middleware(request("/"))).toBeUndefined();
  });

  // Adversarial: presence only — a garbage cookie is still "signed in" here,
  // because the API decides whether the session is real.
  it("treats a garbage cookie value as a session, presence only", () => {
    expect(middleware(request("/students", "not-a-real-token"))).toBeUndefined();
  });

  it("lets the expired-session login page through even with a cookie", () => {
    expect(middleware(request("/login?expired=1", "token"))).toBeUndefined();
  });
});

function Probe() {
  const { session, isLoading, isError } = useSession();
  return (
    <p data-testid="probe">
      {JSON.stringify({
        role: session?.role ?? null,
        name: session?.full_name ?? null,
        isLoading,
        isError,
      })}
    </p>
  );
}

function renderProbe() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Probe />
    </QueryClientProvider>,
  );
  return client;
}

describe("shouldRedirectToLogin", () => {
  const unauthorized = new ApiError({
    title: "Unauthorized",
    status: 401,
    detail: "Not authenticated",
    code: "unauthorized",
  });

  // Adversarial: a revoked-but-present cookie must not bounce the browser
  // forever, so the second 401 of the same mount must not redirect again.
  it("redirects on the first 401 and never on a later one", () => {
    expect(shouldRedirectToLogin(unauthorized, false)).toBe(true);
    expect(shouldRedirectToLogin(unauthorized, true)).toBe(false);
  });

  it("does not redirect for any other outcome", () => {
    const serverError = new ApiError({
      title: "Internal Server Error",
      status: 500,
      detail: "boom",
      code: "internal_error",
    });

    expect(shouldRedirectToLogin(serverError, false)).toBe(false);
    expect(shouldRedirectToLogin(undefined, false)).toBe(false);
    expect(shouldRedirectToLogin(new Error("network"), false)).toBe(false);
    expect(shouldRedirectToLogin({ status: 401 }, false)).toBe(false);
  });
});

describe("useSession", () => {
  beforeEach(() => {
    router.replace.mockClear();
    router.push.mockClear();
  });

  it("clears the session cache and replaces history with /login?expired=1 on 401", async () => {
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json(
          {
            type: "about:blank",
            title: "Unauthorized",
            status: 401,
            detail: "Not authenticated",
            code: "unauthorized",
          },
          { status: 401 },
        ),
      ),
    );

    const client = renderProbe();

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/login?expired=1"));
    expect(client.getQueryData(queryKeys.session())).toBeUndefined();
  });

  it("replaces history exactly once for a single 401", async () => {
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json(
          { title: "Unauthorized", status: 401, detail: "Not authenticated", code: "unauthorized" },
          { status: 401 },
        ),
      ),
    );

    renderProbe();

    await waitFor(() => expect(router.replace).toHaveBeenCalled(), { timeout: 2000 });
    await waitFor(() => expect(router.replace).toHaveBeenCalledTimes(1), { timeout: 2000 });
  });

  it("exposes the session and no error on 200", async () => {
    server.use(http.get("*/api/v1/auth/me", () => HttpResponse.json(ME)));

    renderProbe();

    await waitFor(() => {
      expect(screen.getByTestId("probe")).toHaveTextContent('"role":"registrar"');
    });
    expect(screen.getByTestId("probe")).toHaveTextContent('"name":"Ana Reyes"');
    expect(screen.getByTestId("probe")).toHaveTextContent('"isLoading":false');
    expect(screen.getByTestId("probe")).toHaveTextContent('"isError":false');
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("reports a non-401 failure as an error without redirecting", async () => {
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json(
          { title: "Internal Server Error", status: 500, detail: "boom", code: "internal_error" },
          { status: 500 },
        ),
      ),
    );

    renderProbe();

    await waitFor(() => {
      expect(screen.getByTestId("probe")).toHaveTextContent('"isError":true');
    });
    expect(screen.getByTestId("probe")).toHaveTextContent('"role":null');
    expect(router.replace).not.toHaveBeenCalled();
  });
});
