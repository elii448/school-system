"use client";

import { type FormEvent, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { apiFetch, isApiError } from "@/lib/api-client";

/** The server's floor and its field message, kept identical on purpose. */
export const MIN_PASSWORD_LENGTH = 12;
export const PASSWORD_TOO_SHORT = `String should have at least ${MIN_PASSWORD_LENGTH} characters`;

const PASSWORDS_DO_NOT_MATCH = "The passwords do not match.";
const TICKET_EXPIRED = "Your password change window has expired. Sign in again.";
const CHANGE_FAILED = "Could not change the password. Try again.";

export function RotatePasswordForm({
  ticket,
  onDone,
}: {
  ticket: string;
  onDone: (updated: boolean) => void;
}) {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setError(null);

    if (newPassword.length < MIN_PASSWORD_LENGTH) {
      setError(PASSWORD_TOO_SHORT);
      return;
    }
    if (newPassword !== confirmation) {
      setError(PASSWORDS_DO_NOT_MATCH);
      return;
    }

    setPending(true);
    try {
      await apiFetch("/auth/change-password", {
        method: "POST",
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
          rotation_ticket: ticket,
        }),
      });
      onDone(true);
    } catch (caught) {
      // A lost ticket means requesting the password again; say so rather than
      // leaving the user in a form that can only fail.
      if (isApiError(caught) && caught.status === 401) {
        setError(TICKET_EXPIRED);
        return;
      }
      setError(isApiError(caught) ? caught.detail || CHANGE_FAILED : CHANGE_FAILED);
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate className="space-y-4">
      <div className="space-y-1">
        <h2 className="text-lg font-semibold tracking-tight">Change your password</h2>
        <p className="text-sm text-zinc-600">
          This account uses a temporary password. Replace it before signing in.
        </p>
      </div>

      {error ? (
        <p role="alert" className="rounded-md bg-danger px-3 py-2 text-sm text-danger-foreground">
          {error}
        </p>
      ) : null}

      <div className="space-y-1">
        <label htmlFor="rotate-current" className="text-sm font-medium text-zinc-900">
          Temporary password
        </label>
        <Input
          id="rotate-current"
          name="current_password"
          type="password"
          autoComplete="current-password"
          value={currentPassword}
          onChange={(event) => setCurrentPassword(event.target.value)}
          required
        />
      </div>

      <div className="space-y-1">
        <label htmlFor="rotate-new" className="text-sm font-medium text-zinc-900">
          New password
        </label>
        <Input
          id="rotate-new"
          name="new_password"
          type="password"
          autoComplete="new-password"
          value={newPassword}
          onChange={(event) => setNewPassword(event.target.value)}
          required
        />
        <p className="text-xs text-zinc-500">At least {MIN_PASSWORD_LENGTH} characters.</p>
      </div>

      <div className="space-y-1">
        <label htmlFor="rotate-confirm" className="text-sm font-medium text-zinc-900">
          Confirm new password
        </label>
        <Input
          id="rotate-confirm"
          name="confirm_password"
          type="password"
          autoComplete="new-password"
          value={confirmation}
          onChange={(event) => setConfirmation(event.target.value)}
          required
        />
      </div>

      <Button type="submit" disabled={pending} className="w-full">
        {pending ? "Updating…" : "Update password"}
      </Button>
      <Button type="button" variant="ghost" className="w-full" onClick={() => onDone(false)}>
        Back to sign in
      </Button>
    </form>
  );
}
