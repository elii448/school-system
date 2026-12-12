"use client";

import { Button } from "@/components/ui/button";
import { AppShell } from "@/components/layout/AppShell";
import { useSession } from "@/lib/session";

const LOAD_FAILED = "Could not load your session.";

/**
 * Every screen behind the guard renders here. A 401 is handled inside
 * `useSession` (cache cleared, redirect to the login page), so this layout only
 * distinguishes loading, a real failure, and "signed in".
 */
export default function AppLayout({ children }: { children: React.ReactNode }) {
  const { session, isLoading, isError } = useSession();

  if (isLoading) {
    return (
      <div
        role="status"
        aria-live="polite"
        className="flex min-h-screen items-center justify-center"
      >
        <p className="text-sm text-zinc-500">Loading…</p>
      </div>
    );
  }

  if (isError) {
    return (
      <main className="flex min-h-screen items-center justify-center px-4">
        <div role="alert" className="space-y-3 text-center">
          <p className="text-sm text-zinc-700">{LOAD_FAILED}</p>
          <Button variant="secondary" size="sm" onClick={() => window.location.reload()}>
            Try again
          </Button>
        </div>
      </main>
    );
  }

  if (!session) return null;

  return <AppShell session={session}>{children}</AppShell>;
}
