"use client";

import { BookOpen, CalendarDays, ChevronRight, Gauge, LayoutGrid, LogOut, PanelLeftClose, PanelLeftOpen, Route, Settings, UserRound } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { usePhoto } from "@/features/profile/photo";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import type { User } from "@/types/core";
import { useSidebar } from "./use-sidebar";

const LINK = "group relative flex h-11 items-center justify-center gap-3 rounded-[10px] px-3 text-base wide:justify-start";

const HOME = { href: ROUTES.dashboard, label: "Dashboard", icon: LayoutGrid };
const LEARN = [
  { href: ROUTES.roadmap, label: "Goals", icon: Route },
  { href: ROUTES.timeline, label: "Timeline", icon: CalendarDays },
  { href: ROUTES.workbook, label: "Workbook", icon: BookOpen },
  { href: ROUTES.progress, label: "Progress", icon: Gauge },
];

/** Hover and focus label for the icon rail. Hidden when the sidebar is wide. */
function Tip({ children }: { children: React.ReactNode }) {
  return (
    <span aria-hidden className="pointer-events-none absolute left-full z-50 ml-4 -translate-x-1 rounded-md bg-ink px-2.5 py-1 text-xs font-semibold whitespace-nowrap text-white opacity-0 shadow-lg transition group-hover:translate-x-0 group-hover:opacity-100 group-focus-visible:translate-x-0 group-focus-visible:opacity-100 wide:hidden">
      {children}
    </span>
  );
}

/** Tip for the three bottom buttons: beside the rail when narrow, above the button when wide (it is always shown on hover or focus). */
function ButtonTip({ children }: { children: React.ReactNode }) {
  return (
    <span aria-hidden className="pointer-events-none absolute top-1/2 left-full z-50 ml-3 -translate-y-1/2 rounded-md bg-ink px-2.5 py-1 text-xs font-semibold whitespace-nowrap text-white opacity-0 shadow-lg transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100 wide:top-auto wide:bottom-full wide:left-1/2 wide:mb-2 wide:ml-0 wide:-translate-x-1/2 wide:translate-y-0">
      {children}
    </span>
  );
}

const ICON_BUTTON = "group relative grid size-10 shrink-0 place-items-center rounded-full text-sub hover:bg-hover hover:text-ink focus-visible:ring-2 focus-visible:ring-accent focus-visible:outline-none";

function NavLink({ href, label, icon: Icon, path }: { href: string; label: string; icon: typeof Route; path: string }) {
  // The overview shown right after onboarding is the Goals tab's first view.
  const active = path.startsWith(href) || (href === ROUTES.roadmap && path === ROUTES.onboard.roadmap);
  return (
    <li>
      <Link href={href} aria-current={active ? "page" : undefined}
        className={cn(LINK, active ? "font-bold text-ink" : "text-text hover:bg-fill hover:text-ink")}>
        <Icon data-nav-icon className="size-5 shrink-0" />
        <span className="sr-only wide:not-sr-only">{label}</span>
        <Tip>{label}</Tip>
      </Link>
    </li>
  );
}

/** Ends the session; a full load so no other student's data stays in the page. */
export async function logOut() {
  await fetch("/api/auth/logout", { method: "POST" });
  sessionStorage.clear();
  window.location.assign(ROUTES.login);
}

/** Wide or icon rail. The user's choice is remembered; with no choice it follows the screen width. */
export function Sidebar() {
  const pathname = usePathname();
  const { data: user, failure: meFailed, retry: retryMe } = useApi<User>("/api/me");
  // One failed read (the backend still starting, a dropped request) used to leave a blank avatar for the whole session.
  useEffect(() => {
    if (!meFailed) return;
    const t = window.setTimeout(retryMe, 3000);
    return () => window.clearTimeout(t);
  }, [meFailed, retryMe]);
  const photo = usePhoto(user?.studentId);
  const { preference, open, setOpen } = useSidebar();
  const toggleLabel = open ? "Collapse sidebar" : "Expand sidebar";
  // The soft highlight travels to the current page instead of jumping.
  const list = useRef<HTMLUListElement>(null);
  const [mark, setMark] = useState<{ top: number; height: number } | null>(null);
  const [glide, setGlide] = useState(false);
  useLayoutEffect(() => {
    const measure = () => {
      const el = list.current?.querySelector<HTMLElement>('a[aria-current="page"]');
      setMark(el ? { top: el.offsetTop, height: el.offsetHeight } : null);
    };
    measure();
    // Measured again when the list changes size, e.g. it reappears after a resize through phone width.
    const sized = new ResizeObserver(measure);
    if (list.current) sized.observe(list.current);
    const t = requestAnimationFrame(() => setGlide(true));
    return () => { sized.disconnect(); cancelAnimationFrame(t); };
  }, [pathname, open]);

  return (
    <nav aria-label="Main" data-sidebar={preference}
      className="sticky top-16 z-30 hidden h-[calc(var(--screen-h)-4rem)] w-[76px] [@media(max-height:700px)]:gap-2 [@media(max-height:700px)]:overflow-y-auto [@media(max-height:700px)]:pb-1 shrink-0 flex-col gap-5 bg-surface px-3 pt-1 pb-4 transition-[width] md:flex duration-200 wide-self:w-[248px] wide-self:px-4">
      <ul ref={list} className="relative grid gap-0.5">
        {mark && (
          <span aria-hidden data-no-motion className={cn("absolute right-0 left-0 rounded-[10px] bg-hover", glide && "transition-transform duration-300 ease-[cubic-bezier(0.2,0.7,0.3,1)]")}
            style={{ top: 0, height: mark.height, transform: `translateY(${mark.top}px)` }} />
        )}
        <NavLink {...HOME} path={pathname} />
        <li aria-hidden className="hidden px-3 pt-4 pb-1.5 text-xs font-bold tracking-[0.06em] text-muted wide:block">LEARN</li>
        {LEARN.map((item) => <NavLink key={item.href} {...item} path={pathname} />)}
      </ul>

      {/* The user tile (links to the profile), then three equal round buttons. Narrow rail: tile is just the picture, buttons stack. */}
      <div className="mt-auto flex flex-col items-center gap-3 wide:items-stretch">
        <Link href={ROUTES.profile} aria-label={user ? `Profile, ${user.name}` : "Profile"} title={user ? `${user.name}\n${user.email}` : undefined}
          className="group relative flex min-w-0 items-center gap-2.5 rounded-2xl bg-hover p-1.5 text-left hover:bg-line focus-visible:ring-2 focus-visible:ring-accent focus-visible:outline-none">
          <span className="grid size-9 shrink-0 place-items-center overflow-hidden rounded-[11px] bg-[#201c72] text-sm font-extrabold text-[#a49cff]">
            {/* eslint-disable-next-line @next/next/no-img-element -- a small data URL kept in this browser */}
            {photo ? <img src={photo} alt="" className="size-full object-cover" /> : user?.initials ? user.initials : <UserRound aria-hidden className="size-[18px]" />}
          </span>
          <span className="hidden min-w-0 flex-1 wide:block">
            <span className="block truncate text-sm font-bold text-ink">{user?.name}</span>
            <span className="block truncate text-xs text-sub">{user?.email}</span>
          </span>
          <ChevronRight aria-hidden className="mr-1 hidden size-4 shrink-0 text-muted wide:block" />
          <Tip>{user?.name ?? "Profile"}</Tip>
        </Link>
        <div className="flex flex-col items-center gap-1 [@media(max-height:700px)]:gap-0 wide:grid wide:grid-cols-3 wide:justify-items-center wide:gap-0">
          <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-label={toggleLabel} className={ICON_BUTTON}>
            {open ? <PanelLeftClose className="size-[18px]" /> : <PanelLeftOpen className="size-[18px]" />}
            <ButtonTip>{toggleLabel}</ButtonTip>
          </button>
          <Link href={ROUTES.settings} aria-label="Settings" className={ICON_BUTTON}>
            <Settings className="size-[18px]" />
            <ButtonTip>Settings</ButtonTip>
          </Link>
          <button type="button" aria-label="Log out" onClick={logOut} className={cn(ICON_BUTTON, "hover:bg-red-soft hover:text-red")}>
            <LogOut className="size-[18px]" />
            <ButtonTip>Log out</ButtonTip>
          </button>
        </div>
      </div>
    </nav>
  );
}
