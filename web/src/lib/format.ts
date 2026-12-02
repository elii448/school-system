/** Display formatting. Money arrives as integer minor units and stays integer. */

export const LOCALE = "en-PH";
export const TIMEZONE = "Asia/Manila";

/** 123450 -> "₱1,234.50" (matches the backend's `money.format_minor`). */
export function formatMoney(minor: number, currency = "PHP"): string {
  return new Intl.NumberFormat(LOCALE, { style: "currency", currency }).format(minor / 100);
}

/** 123450 -> "1234.50" for a form input; no symbol, no grouping. */
export function formatMinorForInput(minor: number): string {
  const sign = minor < 0 ? "-" : "";
  const absolute = Math.abs(Math.trunc(minor));
  const whole = Math.floor(absolute / 100);
  const fraction = absolute % 100;
  return `${sign}${whole}.${String(fraction).padStart(2, "0")}`;
}

/** "1,234.50" -> 123450. Rounding is explicit; NaN is rejected loudly. */
export function majorToMinor(value: string | number): number {
  const normalised = typeof value === "number" ? value : Number(value.replace(/[,\s₱$]/g, ""));
  if (!Number.isFinite(normalised)) throw new TypeError(`not an amount: ${String(value)}`);
  return Math.round(normalised * 100);
}

function toDate(value: string | Date | null | undefined): Date | null {
  if (value === null || value === undefined || value === "") return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** "2026-12-02" -> "Dec 02, 2026" in Asia/Manila. */
export function formatDate(value: string | Date | null | undefined): string {
  const date = toDate(value);
  if (!date) return "—";
  return new Intl.DateTimeFormat(LOCALE, {
    timeZone: TIMEZONE,
    year: "numeric",
    month: "short",
    day: "2-digit",
  }).format(date);
}

/** UTC instant -> "Dec 02, 2026, 08:15" in Asia/Manila. */
export function formatDateTime(value: string | Date | null | undefined): string {
  const date = toDate(value);
  if (!date) return "—";
  return new Intl.DateTimeFormat(LOCALE, {
    timeZone: TIMEZONE,
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
}

/** 87.5 -> "87.50"; null -> "—". */
export function formatGrade(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toFixed(2);
}

/** "2026-07-01" -> "2026" (school-year labels, transcript headings). */
export function yearOf(value: string | Date | null | undefined): string {
  const date = toDate(value);
  if (!date) return "—";
  return new Intl.DateTimeFormat("en-PH", { timeZone: TIMEZONE, year: "numeric" }).format(date);
}
