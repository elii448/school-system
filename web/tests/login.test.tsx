import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LoginForm } from "@/components/auth/LoginForm";
import { RotatePasswordForm } from "@/components/auth/RotatePasswordForm";
import { queryKeys } from "@/lib/query-keys";

import { server } from "./msw/server";

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: router.replace, push: router.push }),
}));

const SESSION_USER = {
  id: 7,
  email: "ana@school.test",
  full_name: "Ana Reyes",
  role: "registrar",
  must_change_password: false,
};

const SERVER_PASSWORD_TOO_SHORT = "String should have at least 12 characters";
const GENERIC_401 = "Incorrect email or password.";
const FALLBACK = "Sign in failed. Try again.";

function problem(
  status: number,
  code: string,
  detail: string,
  extra: Record<string, unknown> = {},
) {
  return HttpResponse.json(
    { type: "about:blank", title: "Error", status, detail, code, ...extra },
    { status },
  );
}

function renderLogin(props: { next?: string } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <LoginForm {...props} />
    </QueryClientProvider>,
  );
  return { client, ...view };
}

function fillCredentials(): void {
  fireEvent.change(screen.getByLabelText("Email"), {
    target: { value: "ana@school.test" },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "correct-horse-battery" },
  });
}

function submitLogin(): void {
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

function fillRotation(current: string, next: string, confirm: string): void {
  fireEvent.change(screen.getByLabelText("Temporary password"), { target: { value: current } });
  fireEvent.change(screen.getByLabelText("New password"), { target: { value: next } });
  fireEvent.change(screen.getByLabelText("Confirm new password"), { target: { value: confirm } });
}

function serveSuccessfulLogin(): void {
  server.use(http.post("*/api/v1/auth/login", () => HttpResponse.json({ user: SESSION_USER })));
}

beforeEach(() => {
  router.replace.mockClear();
  router.push.mockClear();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("LoginForm", () => {
  it("signs in and replaces history with /dashboard", async () => {
    serveSuccessfulLogin();

    const { client } = renderLogin();
    fillCredentials();
    submitLogin();

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/dashboard"));
    expect(router.push).not.toHaveBeenCalled();
    expect(client.getQueryData(queryKeys.session())).toMatchObject({
      id: 7,
      role: "registrar",
      last_login_at: null,
    });
  });

  it("returns to a same-origin ?next= path after signing in", async () => {
    serveSuccessfulLogin();

    renderLogin({ next: "/students" });
    fillCredentials();
    submitLogin();

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/students"));
  });

  // Adversarial: an attacker-supplied next must not become an open redirect.
  it.each([
    "https://evil.example/login",
    "//evil.example",
    "/\\evil.example",
    "javascript:alert(1)",
    "evil.example",
  ])("refuses an off-site ?next= target (%s)", async (target) => {
    serveSuccessfulLogin();

    renderLogin({ next: target });
    fillCredentials();
    submitLogin();

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/dashboard"));
    expect(router.replace).not.toHaveBeenCalledWith(target);
  });

  // Adversarial: the URL parser deletes tab/newline/CR, so "/\t/evil.example"
  // resolves to protocol-relative "//evil.example" unless the guard rejects the
  // control character itself.
  it.each(["\t", "\n", "\r"])(
    "refuses a ?next= target containing the control character %j",
    async (control) => {
      serveSuccessfulLogin();

      renderLogin({ next: `/${control}/evil.example` });
      fillCredentials();
      submitLogin();

      await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/dashboard"));
    },
  );

  // Adversarial: a repeated parameter reaches the prop as an array.
  it("refuses a repeated ?next= parameter instead of throwing", async () => {
    serveSuccessfulLogin();

    renderLogin({ next: ["/students", "/reports"] as unknown as string });
    fillCredentials();
    submitLogin();

    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/dashboard"));
  });

  // Adversarial: the 401 message may not reveal whether the email exists.
  it("shows one generic message on 401", async () => {
    server.use(
      http.post("*/api/v1/auth/login", () =>
        problem(401, "invalid_credentials", "Invalid email or password"),
      ),
    );

    renderLogin();
    fillCredentials();
    submitLogin();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(GENERIC_401);
    expect(alert.textContent).not.toMatch(/unknown|not found|no such/i);
    expect(router.replace).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  });

  it("disables submit while the request is in flight", async () => {
    let release: (() => void) | undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post("*/api/v1/auth/login", async () => {
        await gate;
        return HttpResponse.json({ user: SESSION_USER });
      }),
    );

    renderLogin();
    fillCredentials();
    submitLogin();

    expect(await screen.findByRole("button", { name: "Signing in…" })).toBeDisabled();
    release?.();
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled());
  });

  it("shows the account lock with the remaining minutes on 423", async () => {
    server.use(
      http.post("*/api/v1/auth/login", () =>
        problem(423, "account_locked", "Account is locked; try again in 900 seconds", {
          retry_after_seconds: 900,
        }),
      ),
    );

    renderLogin();
    fillCredentials();
    submitLogin();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/locked/i);
    expect(alert.textContent).toContain("15 minutes");
  });

  it("shows the rate-limit message on 429", async () => {
    server.use(
      http.post("*/api/v1/auth/login", () =>
        problem(429, "too_many_requests", "Too many login attempts", {
          retry_after_seconds: 42,
        }),
      ),
    );

    renderLogin();
    fillCredentials();
    submitLogin();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many attempts. Try again in a minute.",
    );
  });

  it("swaps to the rotation form on 403 password_change_required and holds the ticket in state", async () => {
    server.use(
      http.post("*/api/v1/auth/login", () =>
        problem(403, "password_change_required", "Password change required before signing in", {
          rotation_ticket: "ticket-from-the-api",
        }),
      ),
    );

    renderLogin();
    fillCredentials();
    submitLogin();

    expect(await screen.findByLabelText("Temporary password")).toBeInTheDocument();
    expect(screen.queryByLabelText("Email")).not.toBeInTheDocument();
    // Never in storage, never in the URL.
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    expect(window.location.search).not.toContain("ticket");
  });

  it("does not offer a password rotation for an inactive account", async () => {
    server.use(
      http.post("*/api/v1/auth/login", () =>
        problem(403, "account_inactive", "This account is not active"),
      ),
    );

    renderLogin();
    fillCredentials();
    submitLogin();

    // Generic on purpose: the server's detail would confirm the account exists.
    expect(await screen.findByRole("alert")).toHaveTextContent(FALLBACK);
    expect(screen.queryByLabelText("Temporary password")).not.toBeInTheDocument();
  });

  it("posts the ticket, then returns to the login form with the success message", async () => {
    let posted: Record<string, unknown> | undefined;
    server.use(
      http.post("*/api/v1/auth/login", () =>
        problem(403, "password_change_required", "Password change required before signing in", {
          rotation_ticket: "ticket-from-the-api",
        }),
      ),
      http.post("*/api/v1/auth/change-password", async ({ request }) => {
        posted = (await request.json()) as Record<string, unknown>;
        return new HttpResponse(null, { status: 204 });
      }),
    );

    renderLogin();
    fillCredentials();
    submitLogin();

    await screen.findByLabelText("Temporary password");
    fillRotation("old-password-here", "a-brand-new-password", "a-brand-new-password");
    fireEvent.click(screen.getByRole("button", { name: "Update password" }));

    await waitFor(() =>
      expect(posted).toMatchObject({
        current_password: "old-password-here",
        new_password: "a-brand-new-password",
        rotation_ticket: "ticket-from-the-api",
      }),
    );

    expect(
      await screen.findByText("Password updated — sign in with your new password"),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
  });
});

describe("RotatePasswordForm", () => {
  it("rejects a new password under 12 characters with the server's message and makes no request", async () => {
    const onPasswordPost = vi.fn();
    server.use(
      http.post("*/api/v1/auth/change-password", () => {
        onPasswordPost();
        return new HttpResponse(null, { status: 204 });
      }),
    );

    render(<RotatePasswordForm ticket="ticket-1" onDone={vi.fn()} />);
    fillRotation("old-password-here", "too-short", "too-short");
    fireEvent.click(screen.getByRole("button", { name: "Update password" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(SERVER_PASSWORD_TOO_SHORT);
    expect(onPasswordPost).not.toHaveBeenCalled();
  });

  it("requires the confirmation to match the new password", async () => {
    const onPasswordPost = vi.fn();
    server.use(
      http.post("*/api/v1/auth/change-password", () => {
        onPasswordPost();
        return new HttpResponse(null, { status: 204 });
      }),
    );

    render(<RotatePasswordForm ticket="ticket-1" onDone={vi.fn()} />);
    fillRotation("old-password-here", "a-brand-new-password", "a-different-password");
    fireEvent.click(screen.getByRole("button", { name: "Update password" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The passwords do not match.");
    expect(onPasswordPost).not.toHaveBeenCalled();
  });

  it("reports an invalid rotation ticket and offers a way back to sign in", async () => {
    const onDone = vi.fn();
    server.use(
      http.post("*/api/v1/auth/change-password", () =>
        problem(401, "invalid_rotation_ticket", "Rotation ticket is not valid"),
      ),
    );

    render(<RotatePasswordForm ticket="stale-ticket" onDone={onDone} />);
    fillRotation("old-password-here", "a-brand-new-password", "a-brand-new-password");
    fireEvent.click(screen.getByRole("button", { name: "Update password" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/expired|not valid|sign in/i);
    fireEvent.click(screen.getByRole("button", { name: "Back to sign in" }));
    expect(onDone).toHaveBeenCalledWith(false);
  });
});
