"use client";

import { BookOpen, CalendarDays, Gauge, LayoutGrid, Route } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";

const TABS = [
  { href: ROUTES.dashboard, label: "Home", icon: LayoutGrid },
  { href: ROUTES.roadmap, label: "Goals", icon: Route },
  { href: ROUTES.timeline, label: "Timeline", icon: CalendarDays },
  { href: ROUTES.workbook, label: "Workbook", icon: BookOpen },
  { href: ROUTES.progress, label: "Progress", icon: Gauge },
];

/** The main places on a phone: five labelled tabs along the bottom, each at least 44px tall. Replaces the sidebar below 768px. */
export function BottomTabs() {
  const path = usePathname();
  return (
    <nav aria-label="Main" className="sticky bottom-0 z-30 grid h-16 shrink-0 grid-cols-5 border-t border-line bg-surface md:hidden">
      {TABS.map(({ href, label, icon: Icon }) => {
        const active = path.startsWith(href) || (href === ROUTES.roadmap && path === ROUTES.onboard.roadmap);
        return (
          <Link key={href} href={href} aria-current={active ? "page" : undefined}
            className={cn("flex min-h-11 flex-col items-center justify-center gap-0.5 text-[12px]", active ? "font-bold text-ink" : "text-sub")}>
            <Icon aria-hidden className={cn("size-[22px]", active && "text-accent")} />
            {label}
          </Link>
        );
      })}
    </nav>
  );
}
