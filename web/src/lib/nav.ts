/**
 * The route table. Every route in the product is listed once, with the roles
 * allowed to see it. Later UI features build the pages these links point at;
 * until they exist a link may 404, which is expected.
 *
 * The table is deeply frozen: navigation is a render input, so a component that
 * mutated it could hide a route from every other role in the same tab.
 */

import type { Role } from "./session";

export type NavItem = {
  href: string;
  label: string;
  roles: Role[];
  children?: NavItem[];
};

const RAW_NAV: NavItem[] = [
  {
    href: "/dashboard",
    label: "Dashboard",
    roles: ["administrator", "registrar", "accounting"],
  },
  {
    href: "/students",
    label: "Students",
    roles: ["administrator", "registrar", "accounting"],
  },
  { href: "/enrollment", label: "Enrollment", roles: ["registrar"] },
  { href: "/accounting", label: "Accounting", roles: ["accounting"] },
  { href: "/reports", label: "Reports", roles: ["administrator", "accounting"] },
  {
    href: "/admin",
    label: "Administration",
    roles: ["administrator"],
    children: [
      { href: "/admin/users", label: "Users", roles: ["administrator"] },
      { href: "/admin/school-years", label: "School years", roles: ["administrator"] },
      { href: "/admin/levels", label: "Levels", roles: ["administrator"] },
      { href: "/admin/sections", label: "Sections", roles: ["administrator"] },
      { href: "/admin/subjects", label: "Subjects", roles: ["administrator"] },
      { href: "/admin/teachers", label: "Teachers", roles: ["administrator"] },
      { href: "/admin/system", label: "System & backups", roles: ["administrator"] },
    ],
  },
];

function deepFreeze(items: NavItem[]): NavItem[] {
  for (const item of items) {
    Object.freeze(item.roles);
    if (item.children) {
      deepFreeze(item.children);
      Object.freeze(item.children);
    }
    Object.freeze(item);
  }
  return Object.freeze(items) as NavItem[];
}

export const NAV: NavItem[] = deepFreeze(RAW_NAV);

/**
 * The links `role` may see, filtered recursively and in table order.
 *
 * This hides links only. It never decides access: the API authorises every
 * request, so a hidden route is still protected and a visible one still checks.
 */
export function visibleNav(role: Role, items: readonly NavItem[] = NAV): NavItem[] {
  return items
    .filter((item) => item.roles.includes(role))
    .map((item) => (item.children ? { ...item, children: visibleNav(role, item.children) } : item));
}
