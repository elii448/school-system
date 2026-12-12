"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import type { Session } from "@/lib/session";
import { cn } from "@/lib/utils";

import { RoleNav } from "./RoleNav";
import { UserMenu } from "./UserMenu";

/**
 * The authenticated frame: a sidebar that becomes a disclosure under `md`, a
 * header that always carries the user menu, and one `<main>` landmark.
 */
export function AppShell({ session, children }: { session: Session; children: React.ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false);

  return (
    <div className="min-h-screen md:flex">
      <aside
        id="app-sidebar"
        className={cn(
          "shrink-0 border-b border-zinc-200 bg-white md:w-64 md:border-b-0 md:border-r",
          menuOpen ? "block" : "hidden md:block",
        )}
      >
        <div className="hidden px-4 py-4 md:block">
          <p className="text-xs font-medium uppercase tracking-widest text-zinc-500">Records office</p>
          <p className="text-sm font-semibold">School Management System</p>
        </div>
        <RoleNav role={session.role} />
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 border-b border-zinc-200 bg-white px-4 py-3">
          <Button
            variant="secondary"
            size="sm"
            className="md:hidden"
            aria-expanded={menuOpen}
            aria-controls="app-sidebar"
            onClick={() => setMenuOpen((open) => !open)}
          >
            {menuOpen ? "Hide menu" : "Menu"}
          </Button>
          <span className="text-sm font-semibold md:hidden">School Management System</span>
          <div className="ml-auto">
            <UserMenu session={session} />
          </div>
        </header>

        <main className="flex-1 px-4 py-6 md:px-8">{children}</main>
      </div>
    </div>
  );
}
