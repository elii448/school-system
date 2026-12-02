/**
 * The single HTTP transport for every screen. It never re-declares a payload
 * shape: response types come from the generated contract (`@/api/generated/schema`).
 *
 * Contract details that later features depend on:
 *  - the browser sends the session cookie (`credentials: "include"`);
 *  - `X-Requested-With` is always present (the API's CSRF check requires it);
 *  - caller headers are passed through untouched, so `Idempotency-Key` is never
 *    invented or overwritten here;
 *  - every non-2xx becomes an `ApiError` carrying the problem+json `status`,
 *    `code`, `detail`, `errors` and any extra member (`retry_after_seconds`,
 *    `rotation_ticket`, `required_roles`, ...).
 */

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "/api/v1";

export interface ApiFieldError {
  loc?: (string | number)[];
  message?: string;
  [key: string]: unknown;
}

export interface ProblemDetails {
  type?: string;
  title: string;
  status: number;
  detail: string;
  code: string;
  errors?: ApiFieldError[];
  [key: string]: unknown;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly title: string;
  readonly detail: string;
  readonly errors?: ApiFieldError[];
  readonly problem: ProblemDetails;

  constructor(problem: ProblemDetails) {
    super(problem.detail || problem.title);
    this.name = "ApiError";
    this.status = problem.status;
    this.code = problem.code;
    this.title = problem.title;
    this.detail = problem.detail;
    this.errors = problem.errors;
    this.problem = problem;
  }

  /** 423 carry this so the lock screen can count down. */
  get retryAfterSeconds(): number | undefined {
    const value = this.problem.retry_after_seconds;
    return typeof value === "number" ? value : undefined;
  }

  /** Field-level messages keyed by the last element of `errors[].loc`. */
  get fieldErrors(): Record<string, string> {
    const result: Record<string, string> = {};
    for (const error of this.errors ?? []) {
      const loc = error.loc ?? [];
      const key = loc.length > 0 ? String(loc[loc.length - 1]) : undefined;
      if (key && typeof error.message === "string") result[key] = error.message;
    }
    return result;
  }
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError;
}

function isProblemBody(value: unknown): value is ProblemDetails {
  if (value === null || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return typeof candidate.status === "number" && typeof candidate.title === "string";
}

async function readBody(response: Response): Promise<unknown> {
  if (response.status === 204 || response.status === 205) return undefined;
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

export function toProblem(response: Response, body: unknown): ProblemDetails {
  if (isProblemBody(body)) {
    const problem = body as ProblemDetails;
    return { ...problem, code: problem.code ?? `http_${response.status}` };
  }
  return {
    type: "about:blank",
    title: response.statusText || "Request failed",
    status: response.status,
    detail: typeof body === "string" && body ? body : `HTTP ${response.status}`,
    code: `http_${response.status}`,
  };
}

function buildUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  const base = API_BASE.replace(/\/+$/, "");
  return `${base}${path.startsWith("/") ? "" : "/"}${path}`;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (!headers.has("Accept")) headers.set("Accept", "application/json, application/problem+json");
  if (init.body !== undefined && init.body !== null && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (!headers.has("X-Requested-With")) headers.set("X-Requested-With", "XMLHttpRequest");

  const response = await fetch(buildUrl(path), {
    ...init,
    credentials: init.credentials ?? "include",
    headers,
  });

  const body = await readBody(response);
  if (!response.ok) throw new ApiError(toProblem(response, body));
  return body as T;
}
