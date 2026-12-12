"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api-client";
import type { Role, Session } from "@/lib/session";

const ROLE_LABELS: Record<Role, string> = {
  administrator: "Administrator",
  registrar: "Registrar",
  accounting: "Accounting",
};

const SIGN_OUT_FAILED = "Could not sign out. Try again.";

export function UserMenu({ session }: { session: Session }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function signOut(): Promise<void> {
    setPending(true);
    setError(null);
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch {
      // The cookie is httpOnly, so only the server can clear it. If the call
      // failed the session is still live: stay put and say so, rather than
      // navigating to /login and being bounced straight back here.
      setError(SIGN_OUT_FAILED);
      return;
    } finally {
      setPending(false);
    }
    queryClient.clear();
    router.replace("/login");
  }

  return (
    <div className="flex items-center gap-3">
      {error ? (
        <p role="alert" className="text-xs text-danger">
          {error}
        </p>
      ) : null}
      <div className="text-right">
        <p className="text-sm font-semibold leading-tight">{session.full_name}</p>
        <p className="text-xs text-zinc-500">{ROLE_LABELS[session.role]}</p>
      </div>
      <Button variant="ghost" size="sm" disabled={pending} onClick={() => void signOut()}>
        Sign out
      </Button>
    </div>
  );
}
