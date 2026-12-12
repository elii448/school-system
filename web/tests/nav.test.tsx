import { describe, expect, it } from "vitest";

import { NAV, type NavItem, visibleNav } from "@/lib/nav";

const hrefsOf = (items: NavItem[]): string[] =>
  items.flatMap((item) => [item.href, ...(item.children ? hrefsOf(item.children) : [])]);

describe("visibleNav", () => {
  it("gives the registrar the shared links and no accounting link", () => {
    expect(visibleNav("registrar").map((item) => item.href)).toEqual([
      "/dashboard",
      "/students",
      "/enrollment",
    ]);
  });

  it("gives accounting the shared links, reports and no administration link", () => {
    expect(visibleNav("accounting").map((item) => item.href)).toEqual([
      "/dashboard",
      "/students",
      "/accounting",
      "/reports",
    ]);
  });

  // The table — not the role name — decides: /enrollment is registrar-only and
  // /accounting is accounting-only, so the administrator does not get them.
  it("gives the administrator the shared links, reports and the administration block", () => {
    const administrator = visibleNav("administrator");
    expect(administrator.map((item) => item.href)).toEqual([
      "/dashboard",
      "/students",
      "/reports",
      "/admin",
    ]);
    expect(administrator.map((item) => item.href)).not.toContain("/enrollment");
    expect(administrator.map((item) => item.href)).not.toContain("/accounting");

    const admin = administrator.find((item) => item.href === "/admin");
    expect(admin?.children?.map((child) => child.href)).toEqual([
      "/admin/users",
      "/admin/school-years",
      "/admin/levels",
      "/admin/sections",
      "/admin/subjects",
      "/admin/teachers",
      "/admin/system",
    ]);
  });

  // Adversarial: the shipped table cannot prove the recursion (no parent is
  // visible to a role that cannot see all of its children), so prove it on a
  // tree where the parent is visible and only one child is.
  it("filters nested children for a role even when the parent link is visible", () => {
    const tree: NavItem[] = [
      {
        href: "/settings",
        label: "Settings",
        roles: ["administrator", "registrar"],
        children: [
          { href: "/settings/profile", label: "Profile", roles: ["registrar"] },
          { href: "/settings/billing", label: "Billing", roles: ["accounting"] },
        ],
      },
    ];

    const registrar = visibleNav("registrar", tree);
    expect(registrar.map((item) => item.href)).toEqual(["/settings"]);
    expect(registrar[0]?.children?.map((child) => child.href)).toEqual(["/settings/profile"]);

    expect(visibleNav("accounting", tree)).toEqual([]);
  });

  // Adversarial: a duplicate href is the route-table analogue of a duplicate key.
  it("lists every route exactly once", () => {
    const all = hrefsOf(NAV);
    expect(all).toHaveLength(13);
    expect(new Set(all).size).toBe(all.length);
  });

  it("is frozen so a render cannot mutate the route table", () => {
    expect(Object.isFrozen(NAV)).toBe(true);
    for (const item of NAV) {
      expect(Object.isFrozen(item.roles)).toBe(true);
      if (item.children) {
        expect(Object.isFrozen(item.children)).toBe(true);
        for (const child of item.children) {
          expect(Object.isFrozen(child)).toBe(true);
        }
      }
    }
  });
});
