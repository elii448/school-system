"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { apiFetch, isApiError } from "@/lib/api-client";
import { queryKeys } from "@/lib/query-keys";
import type { LoginResponse, Session } from "@/lib/session";

import { RotatePasswordForm } from "./RotatePasswordForm";

/** Deliberately identical for an unknown email and a wrong password. */
const GENERIC_FAILURE = "Incorrect email or password.";
const RATE_LIMITED = "Too many attempts. Try again in a minute.";
const PASSWORD_UPDATED = "Password updated — sign in with your new password";
const FALLBACK_FAILURE = "Sign in failed. Try again.";

const ROTATION_REQUIRED = "password_change_required";

// A fixed, non-routable origin: it exists only so a relative `next` can be
// resolved and its real origin compared. It is never navigated to.
const SAME_ORIGIN_BASE = "http://same-origin.invalid";

/**
 * True for whitespace/control characters (which the URL parser strips, rejoining
 * `/\t/evil` into `//evil`) and for a backslash (which browsers treat as a
 * slash). Checked code point by code point so the rule stays legible.
 */
function hasUnsafeCharacter(raw: string): boolean {
  for (const character of raw) {
    const code = character.codePointAt(0) ?? 0;
    if (code <= 0x20 || code === 0x7f || code === 0x85 || code === 0x2028 || code === 0x2029) {
      return true;
    }
    if (character === "\\") return true;
  }
  return false;
}

/**
 * Only a same-origin, relative path survives. `next` arrives from the URL, so it
 * is attacker-controlled and the check must be a positive one: reject unsafe
 * characters, require a single leading slash, then compare the resolved origin.
 */
function safeNext(raw: unknown): string | null {
  if (typeof raw !== "string" || raw.length === 0) return null;
  if (hasUnsafeCharacter(raw)) return null;
  if (!raw.startsWith("/") || raw.startsWith("//")) return null;
  try {
    const url = new URL(raw, SAME_ORIGIN_BASE);
    if (url.origin !== SAME_ORIGIN_BASE) return null;
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return null;
  }
}

function lockMessage(seconds: number | undefined): string {
  if (seconds === undefined) return "This account is locked. Try again later.";
  if (seconds < 60) {
    return `This account is locked. Try again in ${seconds} second${seconds === 1 ? "" : "s"}.`;
  }
  const minutes = Math.ceil(seconds / 60);
  return `This account is locked. Try again in ${minutes} minute${minutes === 1 ? "" : "s"}.`;
}

export function LoginForm({ next }: { next?: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [rotationTicket, setRotationTicket] = useState<string | null>(null);

  function afterRotation(updated: boolean): void {
    setRotationTicket(null);
    setPassword("");
    if (updated) setNotice(PASSWORD_UPDATED);
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setPending(true);
    try {
      const body = await apiFetch<LoginResponse>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      // /auth/login returns the user without `last_login_at`; fill it so the
      // shell can render straight from cache instead of flashing a skeleton.
      const session: Session = { ...body.user, last_login_at: null };
      queryClient.setQueryData(queryKeys.session(), session);
      router.replace(safeNext(next) ?? "/dashboard");
    } catch (caught) {
      if (!isApiError(caught)) {
        setError(FALLBACK_FAILURE);
        return;
      }
      if (caught.status === 401) {
        setError(GENERIC_FAILURE);
        return;
      }
      if (caught.status === 403 && caught.code === ROTATION_REQUIRED) {
        // The ticket lives in component state only: never the URL, never storage.
        const ticket = caught.problem.rotation_ticket;
        if (typeof ticket === "string" && ticket.length > 0) {
          setRotationTicket(ticket);
          return;
        }
        setError(FALLBACK_FAILURE);
        return;
      }
      if (caught.status === 423) {
        setError(lockMessage(caught.retryAfterSeconds));
        return;
      }
      if (caught.status === 429) {
        setError(RATE_LIMITED);
        return;
      }
      // Never echo a server detail here: the login surface must not become an
      // oracle for which accounts exist or why they were refused.
      setError(FALLBACK_FAILURE);
    } finally {
      setPending(false);
    }
  }

  if (rotationTicket) {
    return <RotatePasswordForm ticket={rotationTicket} onDone={afterRotation} />;
  }

  return (
    <form onSubmit={onSubmit} noValidate className="space-y-4">
      {notice ? (
        <p role="status" className="rounded-md bg-success px-3 py-2 text-sm text-success-foreground">
          {notice}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="rounded-md bg-danger px-3 py-2 text-sm text-danger-foreground">
          {error}
        </p>
      ) : null}

      <div className="space-y-1">
        <label htmlFor="login-email" className="text-sm font-medium text-zinc-900">
          Email
        </label>
        <Input
          id="login-email"
          name="email"
          type="email"
          autoComplete="username"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          required
        />
      </div>

      <div className="space-y-1">
        <label htmlFor="login-password" className="text-sm font-medium text-zinc-900">
          Password
        </label>
        <Input
          id="login-password"
          name="password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          required
        />
      </div>

      <Button type="submit" disabled={pending} className="w-full">
        {pending ? "Signing in…" : "Sign in"}
      </Button>
    </form>
  );
}
