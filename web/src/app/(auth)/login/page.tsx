import type { Metadata } from "next";

import { LoginForm } from "@/components/auth/LoginForm";

export const metadata: Metadata = { title: "Sign in" };

/**
 * `/login` reads `?next=` on the server and passes it down, so the client never
 * calls `useSearchParams` (which would need a Suspense boundary to build).
 *
 * A repeated parameter arrives as `string[]`; take the first value rather than
 * handing an array to a guard that expects a string.
 */
export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string | string[]; expired?: string | string[] }>;
}) {
  const { next, expired } = await searchParams;
  const target = Array.isArray(next) ? next[0] : next;

  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-12">
      <div className="w-full max-w-sm rounded-lg border border-zinc-200 bg-white p-6 shadow-sm">
        <div className="mb-6 space-y-1 text-center">
          <p className="text-xs font-medium uppercase tracking-widest text-zinc-500">
            Records office
          </p>
          <h1 className="text-xl font-semibold tracking-tight">School Management System</h1>
          <p className="text-sm text-zinc-600">Staff sign in to continue.</p>
        </div>
        {expired ? (
          <p role="status" className="mb-4 rounded-md bg-warning px-3 py-2 text-sm text-warning-foreground">
            Your session expired. Sign in again.
          </p>
        ) : null}
        <LoginForm next={target} />
      </div>
    </main>
  );
}
