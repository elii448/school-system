import { describe, expect, it } from "vitest";

import {
  formatDate,
  formatDateTime,
  formatGrade,
  formatMinorForInput,
  formatMoney,
  majorToMinor,
  yearOf,
} from "@/lib/format";

describe("formatMoney", () => {
  it("renders pesos from integer minor units", () => {
    expect(formatMoney(123450)).toBe("\u20b11,234.50");
    expect(formatMoney(0)).toBe("\u20b10.00");
    expect(formatMoney(5)).toBe("\u20b10.05");
  });

  it("supports an explicit currency", () => {
    expect(formatMoney(100, "USD")).toContain("1.00");
  });
});

describe("minor <-> major", () => {
  it("renders an input value without a symbol", () => {
    expect(formatMinorForInput(123450)).toBe("1234.50");
    expect(formatMinorForInput(-5)).toBe("-0.05");
  });

  it("parses major input back to minor units", () => {
    expect(majorToMinor("1,234.50")).toBe(123450);
    expect(majorToMinor("0.05")).toBe(5);
    expect(majorToMinor(12.5)).toBe(1250);
  });

  it("rejects a non-numeric amount", () => {
    expect(() => majorToMinor("abc")).toThrow(TypeError);
  });
});

describe("dates in Asia/Manila", () => {
  it("formats a date", () => {
    expect(formatDate("2026-12-02")).toBe("Dec 02, 2026");
    expect(formatDate(null)).toBe("\u2014");
  });

  it("formats a timestamp in Manila time", () => {
    // 00:30 UTC is 08:30 the same day in Manila (UTC+8).
    expect(formatDateTime("2026-12-02T00:30:00Z")).toBe("Dec 02, 2026, 08:30");
  });

  it("extracts the year", () => {
    expect(yearOf("2026-06-01")).toBe("2026");
  });
});

describe("formatGrade", () => {
  it("renders two decimals or a dash", () => {
    expect(formatGrade(87.5)).toBe("87.50");
    expect(formatGrade(null)).toBe("\u2014");
  });
});
