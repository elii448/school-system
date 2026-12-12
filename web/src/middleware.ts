import type { NextRequest } from "next/server";

/**
 * Route guard.
 *
 * Presence of the session cookie only — this file never decodes, validates or
 * trusts the value. The API is the authority: a forged cookie gets past this
 * guard and straight into a 401, which is exactly the intended trade.
 *
 * Edge runtime: no Node APIs here, and no local imports. The cookie name is a
 * literal, repeated from `lib/session.ts`; a guard test builds the cookie from
 * `SESSION_COOKIE_NAME`, so a rename fails the suite instead of production.
 */
const SESSION_COOKIE = "sms_session";

const PUBLIC_PREFIXES = ["/login", "/api", "/_next"] as const;

/**
 * An allow-list, not "the last segment has a dot": a future route named
 * `/students.json` or `/admin/users.csv` must not be mistaken for an asset and
 * skip the guard.
 */
const STATIC_ASSET =
  /\.(?:ico|png|jpe?g|gif|svg|webp|avif|css|js|mjs|map|txt|xml|webmanifest|woff2?|ttf|otf)$/i;

function isPublic(pathname: string): boolean {
  if (pathname === "/") return true;
  if (PUBLIC_PREFIXES.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`))) {
    return true;
  }
  return STATIC_ASSET.test(pathname);
}

function redirect(request: NextRequest, pathname: string, next?: string): Response {
  const url = request.nextUrl.clone();
  url.pathname = pathname;
  url.search = "";
  if (next !== undefined) url.searchParams.set("next", next);
  return Response.redirect(url, 307);
}

export function middleware(request: NextRequest): Response | undefined {
  const { pathname, searchParams } = request.nextUrl;
  const signedIn = request.cookies.get(SESSION_COOKIE) !== undefined;
  // `?expired=1` is set by `useSession` after a 401; letting it through is what
  // stops a revoked cookie from pinballing between /login and /dashboard.
  const expired = searchParams.get("expired") !== null;

  if (signedIn && pathname === "/login" && !expired) return redirect(request, "/dashboard");
  if (signedIn && pathname === "/") return redirect(request, "/dashboard");
  if (!isPublic(pathname) && !signedIn) return redirect(request, "/login", pathname);
  return undefined;
}

export const config = {
  // Assets and the API never need the guard; the in-code predicate is still
  // authoritative for everything that does reach this function. The `(?:/|$)`
  // boundary matters: without it `/apidocs` would never reach the guard.
  matcher: ["/((?!api(?:/|$)|_next/static|_next/image|favicon\\.ico$).*)"],
};
