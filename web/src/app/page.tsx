import Link from "next/link";

/**
 * Public landing page. F17 owns the authenticated shell and must not modify this
 * file: `/` stays reachable without a session.
 */
export default function HomePage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col justify-center gap-8 px-6 py-16">
      <header className="space-y-4">
        <p className="text-sm font-medium uppercase tracking-widest text-zinc-500">
          Records office
        </p>
        <h1 className="text-4xl font-semibold tracking-tight sm:text-5xl">
          School Management System
        </h1>
        <p className="max-w-2xl text-lg leading-relaxed text-zinc-700">
          One record for enrollment and tuition. The registrar enrolls a student once and the
          accounting office sees that student&rsquo;s balance immediately — no re-keying, no
          spreadsheet to reconcile.
        </p>
      </header>

      <div className="flex flex-wrap items-center gap-3">
        <Link
          href="/login"
          className="rounded-md bg-zinc-900 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-zinc-700"
        >
          Sign in
        </Link>
        <span className="text-sm text-zinc-500">
          Staff accounts are created by the administrator.
        </span>
      </div>

      <dl className="grid gap-4 border-t border-zinc-200 pt-8 sm:grid-cols-3">
        <div>
          <dt className="text-sm font-semibold">Registrar</dt>
          <dd className="text-sm text-zinc-600">Students, sections and enrollment.</dd>
        </div>
        <div>
          <dt className="text-sm font-semibold">Accounting</dt>
          <dd className="text-sm text-zinc-600">Charges, payments and balances.</dd>
        </div>
        <div>
          <dt className="text-sm font-semibold">Administrator</dt>
          <dd className="text-sm text-zinc-600">Accounts, school years and tuition.</dd>
        </div>
      </dl>
    </main>
  );
}
