"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { type NavItem, visibleNav } from "@/lib/nav";
import type { Role } from "@/lib/session";
import { cn } from "@/lib/utils";

/**
 * A parent with children is a section heading, so only leaves (and standalone
 * links) can be the current page — otherwise /admin/users would mark both the
 * child and its parent as `aria-current="page"`.
 */
function isActive(pathname: string, item: NavItem): boolean {
  if (item.children && item.children.length > 0) return pathname === item.href;
  return pathname === item.href || pathname.startsWith(`${item.href}/`);
}

function NavLink({
  item,
  pathname,
  depth,
}: {
  item: NavItem;
  pathname: string;
  depth: number;
}) {
  const active = isActive(pathname, item);

  return (
    <li>
      <Link
        href={item.href}
        aria-current={active ? "page" : undefined}
        className={cn(
          "block rounded-md px-2 py-1.5 text-sm",
          depth > 0 ? "text-zinc-600" : "font-medium text-zinc-800",
          active ? "bg-zinc-100 text-zinc-900" : "hover:bg-zinc-50",
        )}
      >
        {item.label}
      </Link>
      {item.children && item.children.length > 0 ? (
        <ul className="mt-1 space-y-1">
          {item.children.map((child) => (
            <NavLink key={child.href} item={child} pathname={pathname} depth={depth + 1} />
          ))}
        </ul>
      ) : null}
    </li>
  );
}

/** Hides what the role may not use; the API still decides access. */
export function RoleNav({ role }: { role: Role }) {
  const pathname = usePathname() ?? "";
  const items = visibleNav(role);

  return (
    <nav aria-label="Main" className="px-3 py-4">
      <ul className="space-y-1">
        {items.map((item) => (
          <NavLink key={item.href} item={item} pathname={pathname} depth={0} />
        ))}
      </ul>
    </nav>
  );
}
