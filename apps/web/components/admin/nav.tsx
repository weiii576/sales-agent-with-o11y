"use client";

import { cn } from "cn";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { FOCUS_RING } from "./parts";

const ITEMS = [
  { href: "/admin", label: "總覽" },
  { href: "/admin/reviews", label: "待審核" },
  { href: "/admin/cases", label: "案例" },
  { href: "/admin/answers", label: "問答" },
] as const;

function isCurrent(pathname: string, href: string): boolean {
  return href === "/admin" ? pathname === href : pathname.startsWith(href);
}

export function AdminNav() {
  const pathname = usePathname();
  return (
    <nav aria-label="後台" className="order-last w-full sm:order-none sm:w-auto">
      <ul className="flex gap-1">
        {ITEMS.map((item) => {
          const current = isCurrent(pathname, item.href);
          return (
            <li key={item.href}>
              <Link
                href={item.href}
                aria-current={current ? "page" : undefined}
                className={cn(
                  "inline-flex h-8 items-center rounded-md px-3 text-sm",
                  FOCUS_RING,
                  current
                    ? "bg-secondary font-medium text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {item.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
