"use client";

import { useSession } from "@/lib/session";

/** Placeholder only: the role's work arrives in F18–F22. */
export default function DashboardPage() {
  const { session } = useSession();

  if (!session) return null;

  return (
    <section className="space-y-2">
      <h1 className="text-2xl font-semibold tracking-tight">Dashboard</h1>
      <p className="text-sm text-zinc-600">Signed in as {session.full_name}.</p>
      <p className="text-sm text-zinc-600">Role: {session.role}.</p>
    </section>
  );
}
