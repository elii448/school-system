"use client";

/**
 * The session, read from the API on every load. The session cookie is httpOnly,
 * so the browser never holds the token and this hook is the only source of
 * "who am I". Nothing here is persisted: a refresh asks the API again.
 */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";

import { apiFetch, isApiError } from "./api-client";
import { queryKeys } from "./query-keys";

export type Role = "administrator" | "registrar" | "accounting";

export type Session = {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  must_change_password: boolean;
  last_login_at: string | null;
};

/** What `POST /auth/login` returns: a session without the login timestamp. */
export type AuthUser = Omit<Session, "last_login_at">;

export type LoginResponse = { user: AuthUser };

/**
 * Mirrors `settings.session_cookie_name` (`backend/app/config.py`). Kept as a
 * literal in `middleware.ts` too, because the Edge bundle must not import this
 * module (it pulls React Query and `next/navigation`).
 */
export const SESSION_COOKIE_NAME = "sms_session";

/**
 * Where a 401 is redirected to. The `expired` flag matters: a revoked-but-present
 * cookie would otherwise bounce `/login` -> `/dashboard` -> 401 -> `/login`
 * forever, because middleware sends a cookie-bearing request on `/login` to the
 * dashboard. The flag is static and carries no secret — the rotation ticket,
 * which does, never travels in the URL.
 */
export const SESSION_EXPIRED_PATH = "/login?expired=1";

/**
 * The single-shot 401 rule. Split out because clearing the cache detaches the
 * query, so an end-to-end test cannot produce a *second* 401 for the same mount —
 * the guard itself has to be assertable on its own.
 */
export function shouldRedirectToLogin(error: unknown, alreadyRedirected: boolean): boolean {
  if (alreadyRedirected) return false;
  return isApiError(error) && error.status === 401;
}

export function useSession(): {
  session: Session | undefined;
  isLoading: boolean;
  isError: boolean;
} {
  const router = useRouter();
  const queryClient = useQueryClient();
  const redirected = useRef(false);

  const query = useQuery<Session>({
    queryKey: queryKeys.session(),
    queryFn: () => apiFetch<Session>("/auth/me"),
    retry: false,
  });

  const error = query.error;
  // "Not signed in" is not an error state: it is a redirect in progress. Only a
  // failure that leaves the user nowhere to go is reported as one.
  const unauthorized = isApiError(error) && error.status === 401;

  useEffect(() => {
    // TanStack Query v5 has no `onError` on `useQuery`; a 401 is handled here.
    if (!shouldRedirectToLogin(error, redirected.current)) return;
    redirected.current = true;
    queryClient.removeQueries({ queryKey: queryKeys.session() });
    router.replace(SESSION_EXPIRED_PATH);
  }, [error, queryClient, router]);

  return {
    session: query.data,
    isLoading: query.isPending,
    isError: query.isError && !unauthorized,
  };
}
